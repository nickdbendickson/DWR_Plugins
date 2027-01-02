"""3.191.1–3.215.0: Cancel during priority_flood / trace_downstream, DEM warp, remaining hot paths."""
import inspect
import os
import shutil
import tempfile
import threading
import time
from unittest.mock import MagicMock, patch

import numpy as np

from nd_breach_runner.core import impacts, stoprule, workflow
from nd_breach_runner.core import anuga_model as anuga_model
from nd_breach_runner.core import terrain
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core.lisflood import Cancelled
from nd_breach_runner.tests.registry import need_osgeo, test as register


@register
def priority_flood_honours_cancel():
    """A cancel mid-fill raises Cancelled and does not finish the heap."""
    # Large enough that the fill runs past the second cancel poll (_CANCEL_EVERY).
    z = np.full((200, 200), 10.0)
    z[20:180, 20:180] = 5.0
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] >= 2          # first poll continues; second aborts

    try:
        terrain.priority_flood(z, cancel=cancel)
    except Cancelled:
        assert calls["n"] >= 2
        return
    raise AssertionError("priority_flood ignored cancel")


@register
def priority_flood_without_cancel_still_fills():
    z = np.full((20, 20), 10.0)
    z[5:15, 5:15] = 5.0
    f = terrain.priority_flood(z)
    assert f[10, 10] >= 10.0 - 1e-9


@register
def trace_downstream_honours_cancel_before_walk():
    """Cancel that trips during the fill aborts before a path is returned."""
    from nd_breach_runner.core.grid import Grid

    z = np.linspace(50.0, 0.0, 80).reshape(1, -1).repeat(40, axis=0)
    g = Grid(z, 0.0, 40.0 * 10.0, 10.0)
    # Cancel on the first poll inside priority_flood.
    try:
        terrain.trace_downstream(g, (5.0, 200.0), 500.0, cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("trace_downstream ignored cancel")


@register
def downstream_trace_propagates_cancel():
    """Bare except in _downstream_trace must not swallow Cancelled."""
    z = np.linspace(50.0, 0.0, 80).reshape(1, -1).repeat(40, axis=0)
    g = Grid(z, 0.0, 40.0 * 10.0, 10.0)
    try:
        terrain._downstream_trace(g, (5.0, 200.0), 500.0, None, cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("_downstream_trace swallowed cancel")


@register
def trace_downstream_honours_cancel_during_the_walk():
    """Cancel after the depression fill must still abort the steepest-descent walk.
    A 1 m VRT warp is the other long step; this covers the inner loop the user
    clicks Cancel during 'tracing the flow path'."""
    z = np.linspace(80.0, 0.0, 300).reshape(1, -1).repeat(12, axis=0)
    g = Grid(z, 0.0, 12.0 * 10.0, 10.0)
    n = {"n": 0}

    def cancel():
        n["n"] += 1
        # Fill of 12×300 cells polls every 256 pops (~15 times). Stay False
        # through that so this test is the walk, not the fill.
        return n["n"] >= 18

    try:
        terrain.trace_downstream(g, (5.0, 60.0), 2500.0, cancel=cancel)
    except Cancelled:
        assert n["n"] >= 18, n["n"]
        return
    raise AssertionError("trace_downstream walk ignored cancel")


@register
def gdal_terrain_warp_passes_callback_to_gdal_warp():
    """QGIS 3.34 SWIG WarpOptions can drop the progress pointer. The live-cancel
    path must pass callback= into gdal.Warp itself so Cancel lands in 1-2 s."""
    from nd_breach_runner.core import gdal_io
    src = inspect.getsource(gdal_io.GdalTerrain._warp_window)
    assert "callback=cb" in src, src


@register
def stoprule_flow_path_honours_cancel():
    z = np.linspace(50.0, 0.0, 80).reshape(1, -1).repeat(40, axis=0)
    g = Grid(z, 0.0, 40.0 * 10.0, 10.0)
    try:
        stoprule.flow_path(g, (5.0, 200.0), cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("stoprule.flow_path ignored cancel")


@register
def edge_decisions_propagates_cancel():
    z = np.linspace(0.0, 10.0, 20).reshape(1, -1).repeat(20, axis=0)
    g = Grid(z, 0.0, 200.0, 10.0)
    depth = np.zeros_like(z)
    depth[:, -1] = 5.0
    rec = impacts.Receptors()
    rec.add_points([(150.0, 100.0)], ids=["s1"])
    src = MagicMock()
    src.read.return_value = g
    with patch.object(impacts.terrain, "trace_downstream", side_effect=Cancelled("cancelled")):
        try:
            impacts.edge_decisions(rec, src, g, depth, ["E"], 0.1, 1000.0, cancel=lambda: False)
        except Cancelled:
            return
    raise AssertionError("edge_decisions swallowed cancel")


@register
def gmsh_spec_propagates_cancel():
    z = np.ones((12, 12), float) * 5.0
    g = Grid(z, 0.0, 120.0, 10.0)
    outer = [[0.0, 0.0], [120.0, 0.0], [120.0, 120.0], [0.0, 120.0]]
    st = type("St", (), {"threads": 0, "gmsh": {}})()
    inlet = [[40.0, 60.0], [80.0, 60.0]]
    try:
        anuga_model.gmsh_spec(g, outer, (60.0, 60.0), inlet, [], [], st, cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("gmsh_spec swallowed cancel")


@register
def flip_blocked_honours_cancel():
    z = np.full((40, 40), 10.0)
    z[8:32, 8:32] = 5.0
    pg = Grid(z, 0.0, 400.0, 10.0)
    try:
        workflow._flip_blocked(pg, None, terrain.SIDE_LOWER, None, (0.0, 0.0), (100.0, 100.0),
                               8.0, cancel=lambda: True)
    except Cancelled:
        return
    raise AssertionError("_flip_blocked ignored cancel")


@register
def inflow_water_check_does_not_swallow_cancel():
    """_inflow_water_check's broad except around _flip_blocked must re-raise Cancelled."""
    src = inspect.getsource(workflow._inflow_water_check)
    i = src.index("_flip_blocked(")
    tail = src[i:i + 400]
    assert "except lfmod.Cancelled" in tail and tail.index("except lfmod.Cancelled") < \
        tail.index("except Exception"), tail
    # 3.206.0: the three earlier except Exception around DEM / toe reads re-raise too
    for needle in ("inflow_water_hit(g, toe_line, direction",
                   "_toe_inflow(terrain_src, toe_line, flip",
                   "inflow_water_hit(g2, toe_line, flip"):
        j = src.index(needle)
        block = src[j:j + 500]
        assert "except lfmod.Cancelled" in block and block.index("except lfmod.Cancelled") < \
            block.index("except Exception"), (needle, block)


@register
def old_side_trace_dir_does_not_swallow_cancel():
    """_old_side's trace_dir except Exception must re-raise Cancelled."""
    src = inspect.getsource(terrain._old_side)
    i = src.index("def trace_dir")
    block = src[i:i + 600]
    assert "_reraise_cancelled" in block, block


@register
def gdal_terrain_warp_abort_is_cancelled_not_execution_failed():
    """A cancelled Warp (callback 0 / Warp returns None) raises Cancelled, not RuntimeError.
    QGIS showed the latter as 'Execution failed after 218 s' on DWR-2801's 1 m VRT."""
    need_osgeo()
    from osgeo import gdal, osr
    from nd_breach_runner.core import gdal_io
    d = tempfile.mkdtemp(prefix="warp_cancel_")
    try:
        path = os.path.join(d, "dem.tif")
        s = osr.SpatialReference()
        s.ImportFromEPSG(26914)
        ds = gdal.GetDriverByName("GTiff").Create(path, 8, 8, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((500000.0, 10.0, 0.0, 5200000.0, 0.0, -10.0))
        ds.SetProjection(s.ExportToWkt())
        ds.GetRasterBand(1).WriteArray(np.full((8, 8), 300.0, np.float32))
        ds = None
        src = gdal_io.GdalTerrain(path, s.ExportToWkt(), z_choice=gdal_io.Z_METERS)
        gdal_io.apply_cancel(src, lambda: True)
        with patch.object(gdal, "Warp", return_value=None):
            try:
                src.read((500000.0, 5199920.0, 500080.0, 5200000.0), 10.0)
            except Cancelled:
                pass
            else:
                raise AssertionError("cancelled Warp did not raise Cancelled")
        src_txt = inspect.getsource(gdal_io.GdalTerrain._warp_window)
        assert "callback" in src_txt and "_raise_cancelled" in src_txt, src_txt
        # a Warp callback that is asked to stop returns 0
        seen = []
        def warp_calls_cb(dest, src_path, options=None):
            cb = None
            for attr in ("callback", "pfnProgress"):
                cb = getattr(options, attr, None)
                if cb:
                    break
            if cb is None and options is not None:
                # WarpOptions is opaque; the keyword was accepted if we got here
                seen.append("opts")
                return None
            seen.append(cb(0.1, "", None) if cb else "no-cb")
            return None
        gdal_io.apply_cancel(src, lambda: True)
        with patch.object(gdal, "Warp", side_effect=warp_calls_cb):
            try:
                src._warp(path, (500000.0, 5199920.0, 500080.0, 5200000.0), 10.0, "near")
            except Cancelled:
                pass
            else:
                raise AssertionError("callback-abort Warp did not raise Cancelled")
    finally:
        shutil.rmtree(d, True)


@register
def apply_cancel_walks_wrapped_terrain():
    """Crest-burn / conditioned / patched wrappers forward _cancel to inner and patch."""
    inner = type("T", (), {})()
    patch = type("P", (), {})()
    mid = type("W", (), {})()
    mid.base = inner
    outer = type("W", (), {})()
    outer.inner = mid
    outer.patch = patch
    from nd_breach_runner.core import gdal_io
    fn = lambda: True
    gdal_io.apply_cancel(outer, fn)
    assert outer._cancel is fn and mid._cancel is fn and inner._cancel is fn
    assert patch._cancel is fn
    assert outer._cancel_tiles and inner._cancel_tiles and patch._cancel_tiles
    gdal_io.apply_cancel(outer, None)
    assert outer._cancel is None and inner._cancel is None and patch._cancel is None
    assert not outer._cancel_tiles and not inner._cancel_tiles


@register
def apply_cancel_ignores_lambda_false():
    """run_dam's `cancel or (lambda: False)` must not force a single-thread Warp."""
    inner = type("T", (), {})()
    from nd_breach_runner.core import gdal_io
    gdal_io.apply_cancel(inner, lambda: False)
    assert getattr(inner, "_cancel", None) is None
    assert not getattr(inner, "_cancel_tiles", False)
    fn = lambda: True
    gdal_io.apply_cancel(inner, fn)
    assert inner._cancel is fn
    assert inner._cancel_tiles is True
    src = inspect.getsource(gdal_io.GdalTerrain._warp_window)
    assert "GDAL error at Cancel" in src, src


@register
def apply_cancel_headless_feedback_does_not_tile():
    """Processing `_Feedback.cancel` and CLI `Progress.cancel` are live bound
    methods. Without iface they must not tile: that was the 3.211.0 headless
    hang (thousands of 17-cell Warps of the planning window)."""
    inner = type("T", (), {})()
    from nd_breach_runner.core import gdal_io

    class Fb(object):
        def cancel(self):
            return False

    with patch.object(gdal_io, "_interactive_qgis", return_value=False):
        gdal_io.apply_cancel(inner, Fb().cancel)
    assert inner._cancel is not None
    assert inner._cancel_tiles is False
    with patch.object(gdal_io, "_interactive_qgis", return_value=True):
        gdal_io.apply_cancel(inner, Fb().cancel)
    assert inner._cancel_tiles is True
    # an explicit lambda still tiles with no GUI (the Cancel tests)
    gdal_io.apply_cancel(inner, lambda: True)
    assert inner._cancel_tiles is True


@register
def patched_terrain_read_does_not_swallow_cancel():
    """PatchedTerrain.read's except Exception must re-raise Cancelled from the patch."""
    from nd_breach_runner.core.dem_refill import PatchedTerrain
    from nd_breach_runner.core.grid import Grid

    z = np.ones((4, 4), float)
    g = Grid(z, 0.0, 40.0, 10.0)
    inner = type("I", (), {"read": lambda self, bounds, cell: g})()
    patch = type("P", (), {"read": lambda self, bounds, cell: (_ for _ in ()).throw(
        Cancelled("cancelled"))})()
    src = inspect.getsource(PatchedTerrain.read)
    assert "Cancelled" in src and "raise" in src, src
    try:
        PatchedTerrain(inner, patch).read((0.0, 0.0, 40.0, 40.0), 10.0)
    except Cancelled:
        return
    raise AssertionError("PatchedTerrain.read swallowed Cancelled")


def _pam_off():
    """GDAL_PAM_ENABLED=NO: tests never write .aux.xml sidecars."""
    from osgeo import gdal
    os.environ["GDAL_PAM_ENABLED"] = "NO"
    gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")


def _write_dem(path, nx, ny, x0=500000.0, y0=5200000.0, dx=10.0, z=300.0, epsg=26914,
               data=None):
    from osgeo import gdal, osr
    _pam_off()
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    ds = gdal.GetDriverByName("GTiff").Create(path, nx, ny, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((x0, dx, 0.0, y0, 0.0, -dx))
    ds.SetProjection(s.ExportToWkt())
    if data is None:
        arr = np.full((ny, nx), z, np.float32)
    else:
        arr = np.asarray(data, np.float32)
        if arr.shape != (ny, nx):
            raise ValueError("data shape {} is not ({}, {})".format(arr.shape, ny, nx))
    ds.GetRasterBand(1).WriteArray(arr)
    ds = None
    return path


@register
def tracing_progress_names_the_dem_read_then_the_walk():
    """The planning-window warp used to sit under 'tracing the flow path', so a
    cold 1 m VRT read looked like the walk. The text must name the step that is
    actually running."""
    src = inspect.getsource(workflow._run_dam_once)
    i_class = src.index("classifying the terrain")
    i_read = src.index("reading the planning DEM")
    i_trace = src.rindex("tracing the flow path")
    assert i_class < i_read < i_trace, (i_class, i_read, i_trace)
    i_pl = src.index("pl = terrain_src.read")
    assert i_read < i_pl < i_trace, (i_read, i_pl, i_trace)
    assert "apply_cancel(terrain_src, cancel)" in src
    # from_terrain's classify warp must not swallow Cancelled
    tg = inspect.getsource(workflow._run_dam_once)
    block = tg[tg.index("from_terrain"):tg.index("crest-burn terrain prep")]
    assert "except lfmod.Cancelled" in block, block
    # a supplied plan skips the planning warp; Cancel armed at classify must still clear
    plan = src[src.index('path, direction, bounds = plan["path"]'):
               src.index("reading the planning DEM")]
    assert "apply_cancel(terrain_src, None)" in plan, plan


@register
def setup_dem_reads_do_not_swallow_cancel():
    """Cancel stays armed from classify through the planning read, so the setup
    DEM checks that catch Exception must re-raise Cancelled (Bugbot on #858)."""
    for fn in (workflow.place_midcrest, workflow.snap_dam_line, workflow._toe_breach_site,
               workflow._dam_point_check):
        src = inspect.getsource(fn)
        assert "except lfmod.Cancelled" in src, fn.__name__
        assert src.index("except lfmod.Cancelled") < src.index("except Exception"), fn.__name__
    once = inspect.getsource(workflow._run_dam_once)
    inv = once[once.index("reconcile_inverts"):once.index("struct_local")]
    assert "except lfmod.Cancelled" in inv, inv
    assert inv.index("except lfmod.Cancelled") < inv.index("except Exception"), inv


@register
def gdal_terrain_tiled_warp_honours_cancel_between_tiles():
    """A live Cancel on an output larger than WARP_TILE_CELLS must abort after
    the current tile, not after the whole window. That is the DWR-2801 cold
    path: one GDAL chunk of a 1 m VRT onto ~500 planning cells, ~100 s."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_tiles_")
    try:
        path = _write_dem(os.path.join(d, "dem.tif"), 160, 160)
        src = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                  cache_entries=0)
        warps = {"n": 0}
        real = gdal.Warp

        def counting(*a, **k):
            warps["n"] += 1
            return real(*a, **k)

        gdal_io.apply_cancel(src, lambda: warps["n"] >= 1)
        with patch.object(gdal, "Warp", side_effect=counting):
            try:
                src.read((500000.0, 5200000.0 - 1600.0, 500000.0 + 1600.0, 5200000.0), 10.0)
            except Cancelled:
                pass
            else:
                raise AssertionError("tiled warp did not raise Cancelled")
        assert warps["n"] == 1, warps["n"]          # first tile only
        assert warps["n"] < 4                       # 160 cells / 64 is 9 tiles
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_headless_feedback_is_one_untiled_warp():
    """Headless `_Feedback.cancel` on a window that would tile must be one
    multithreaded Warp of the original path (the Absaraka 3.211.0 hang)."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_headless_")
    try:
        path = _write_dem(os.path.join(d, "dem.tif"), 160, 160)
        src = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                  cache_entries=0)
        warps = {"n": 0, "multi": [], "src": []}
        real = gdal.Warp

        def counting(*a, **k):
            warps["n"] += 1
            opts = k.get("options")
            warps["multi"].append(getattr(opts, "multithread", None) if opts is not None
                                  else k.get("multithread"))
            warps["src"].append(a[1] if len(a) > 1 else k.get("srcDSOrSrcDSTab"))
            return real(*a, **k)

        class Fb(object):
            def cancel(self):
                return False

        with patch.object(gdal_io, "_interactive_qgis", return_value=False):
            gdal_io.apply_cancel(src, Fb().cancel)
            with patch.object(gdal, "Warp", side_effect=counting):
                g = src.read((500000.0, 5200000.0 - 1600.0, 500000.0 + 1600.0, 5200000.0),
                             10.0)
        assert g.data.shape == (160, 160)
        assert warps["n"] == 1, warps["n"]
        assert src._cancel_tiles is False
        for s in warps["src"]:
            sl = str(s).replace("\\", "/")
            assert "/vsimem/" not in sl, warps["src"]
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_gui_feedback_tiles_and_stays_bounded():
    """Interactive QGIS (`iface`) still tiles a bound-method Cancel, but the
    tile count is capped so a big window is not thousands of Warps."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_gui_cap_")
    try:
        path = _write_dem(os.path.join(d, "dem.tif"), 40, 40)
        src = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                  cache_entries=0)
        warps = {"n": 0}
        real = gdal.Warp

        def counting(*a, **k):
            warps["n"] += 1
            return real(*a, **k)

        class Fb(object):
            def cancel(self):
                return False

        def never():
            return 1 == 0

        # Force 1-cell tiles so 40×40 would be 1,600 Warps without the cap.
        with patch.object(gdal_io, "warp_tile_cells", return_value=1), \
                patch.object(gdal_io, "_interactive_qgis", return_value=True):
            gdal_io.apply_cancel(src, Fb().cancel)
            with patch.object(gdal, "Warp", side_effect=counting):
                g = src.read((500000.0, 5200000.0 - 400.0, 500000.0 + 400.0, 5200000.0),
                             10.0)
        assert g.data.shape == (40, 40)
        assert 1 < warps["n"] <= gdal_io.WARP_MAX_TILES, warps["n"]
        # explicit lambda, same cap, no iface
        src2 = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                   cache_entries=0)
        warps["n"] = 0
        with patch.object(gdal_io, "warp_tile_cells", return_value=1), \
                patch.object(gdal_io, "_interactive_qgis", return_value=False):
            gdal_io.apply_cancel(src2, never)
            with patch.object(gdal, "Warp", side_effect=counting):
                g2 = src2.read((500000.0, 5200000.0 - 400.0, 500000.0 + 400.0, 5200000.0),
                               10.0)
        assert g2.data.shape == (40, 40)
        assert 1 < warps["n"] <= gdal_io.WARP_MAX_TILES, warps["n"]
        assert np.allclose(g.data, g2.data, equal_nan=True, atol=1e-5, rtol=0)
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_tiled_warp_matches_a_single_warp():
    """Tiling is cancel-only; a live always-false Cancel must not move the DEM.
    A ramp (not a constant) would show a bilinear tile-edge drift if one existed."""
    need_osgeo()
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_same_")
    try:
        ramp = (300.0 + np.arange(128, dtype=np.float32)[None, :]
                + 0.25 * np.arange(128, dtype=np.float32)[:, None])
        path = _write_dem(os.path.join(d, "dem.tif"), 128, 128, data=ramp)
        a = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                cache_entries=0)
        b = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                cache_entries=0)
        box = (500000.0, 5200000.0 - 1280.0, 500000.0 + 1280.0, 5200000.0)
        g1 = a.read(box, 10.0)                       # no cancel: one Warp
        def never():
            return 1 == 0
        gdal_io.apply_cancel(b, never)               # live, tiles, never trips
        g2 = b.read(box, 10.0)
        assert g1.data.shape == g2.data.shape == (128, 128)
        assert np.allclose(g1.data, g2.data, equal_nan=True, atol=1e-5, rtol=0)
        assert abs(float(g1.data[0, 0]) - 300.0) < 1e-3
        assert abs(float(g1.data[-1, -1]) - float(ramp[-1, -1])) < 1e-3
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_vrt_source_opens_honour_cancel():
    """Cold first read of a VRT must Cancel between tiles without warping the
    rest. 3.210.0 resolves overlapping sources without Open; Warp uses a
    private source per tile, so Cancel is the tile boundary (Job R)."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="vrt_cancel_")
    try:
        tiles = []
        for i in range(3):
            tiles.append(_write_dem(os.path.join(d, "t{}.tif".format(i)), 80, 80,
                                    x0=500000.0 + i * 800.0, y0=5200000.0))
        vrt = os.path.join(d, "mosaic.vrt")
        _v = gdal.BuildVRT(vrt, tiles)
        _v = None
        src = gdal_io.GdalTerrain(vrt, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                  cache_entries=0)
        warps = {"n": 0}
        real = gdal.Warp

        def counting(*a, **k):
            warps["n"] += 1
            return real(*a, **k)

        gdal_io.apply_cancel(src, lambda: warps["n"] >= 1)
        with patch.object(gdal, "Warp", side_effect=counting):
            try:
                src.read((500000.0, 5200000.0 - 800.0, 500000.0 + 2400.0, 5200000.0), 10.0)
            except Cancelled:
                pass
            else:
                raise AssertionError("VRT tiled warp did not raise Cancelled")
        assert warps["n"] == 1, warps["n"]
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_warm_cache_cancels_before_a_second_warp():
    """Warm repeats hit WarpCache; Cancel then returns without another Warp.
    Clearing the cache restores the cold miss that has to poll again."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_warm_")
    try:
        path = _write_dem(os.path.join(d, "dem.tif"), 40, 40)
        src = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS)
        box = (500000.0, 5200000.0 - 400.0, 500000.0 + 400.0, 5200000.0)
        g1 = src.read(box, 10.0)
        assert g1.data.shape == (40, 40)
        warps = {"n": 0}
        real = gdal.Warp

        def counting(*a, **k):
            warps["n"] += 1
            return real(*a, **k)

        gdal_io.apply_cancel(src, lambda: True)
        with patch.object(gdal, "Warp", side_effect=counting):
            try:
                src.read(box, 10.0)                  # cache hit: no Warp, then
            except Cancelled:                        # workflow would poll next
                raise AssertionError("cache hit raised Cancelled")
        assert warps["n"] == 0, warps["n"]
        src.cache.clear()                            # simulate a fresh session
        with patch.object(gdal, "Warp", side_effect=counting):
            try:
                src.read(box, 10.0)
            except Cancelled:
                pass
            else:
                raise AssertionError("cleared cache ignored Cancel")
        assert warps["n"] == 0                       # _open_sources / _cancelled first
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_vrt_sources_overlapping_drops_tiles_outside_the_window():
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="vrt_ov_")
    try:
        tiles = [_write_dem(os.path.join(d, "t{}.tif".format(i)), 40, 40,
                            x0=500000.0 + i * 400.0) for i in range(3)]
        vrt = os.path.join(d, "m.vrt")
        _v = gdal.BuildVRT(vrt, tiles)
        _v = None
        got = gdal_io.vrt_sources_overlapping(
            vrt, (500000.0, 5200000.0 - 400.0, 500000.0 + 400.0, 5200000.0))
        names = [os.path.basename(p) for p in got]
        assert "t0.tif" in names and "t2.tif" not in names, names
        assert "src_srs=self.work_srs" in inspect.getsource(gdal_io.GdalTerrain._open_sources)
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_vrt_sources_overlapping_maps_work_crs_bounds():
    """_warp passes bounds in the work CRS; overlap must not treat those as VRT
    pixels when the DEM CRS differs (Bugbot on #858)."""
    need_osgeo()
    from osgeo import gdal, osr
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="vrt_crs_")
    try:
        tiles = [_write_dem(os.path.join(d, "t{}.tif".format(i)), 40, 40,
                            x0=500000.0 + i * 400.0) for i in range(3)]
        vrt = os.path.join(d, "m.vrt")
        _v = gdal.BuildVRT(vrt, tiles)
        _v = None
        utm = osr.SpatialReference()
        utm.ImportFromEPSG(26914)
        utm.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        ll = osr.SpatialReference()
        ll.ImportFromEPSG(4326)
        ll.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        to_ll = osr.CoordinateTransformation(utm, ll)
        xmin, ymin, xmax, ymax = 500000.0, 5200000.0 - 400.0, 500000.0 + 400.0, 5200000.0
        xs, ys = [], []
        for x, y in ((xmin, ymin), (xmin, ymax), (xmax, ymin), (xmax, ymax)):
            p = to_ll.TransformPoint(x, y)
            xs.append(p[0])
            ys.append(p[1])
        ll_bounds = (min(xs), min(ys), max(xs), max(ys))
        got = gdal_io.vrt_sources_overlapping(vrt, ll_bounds, src_srs="EPSG:4326")
        names = [os.path.basename(p) for p in got]
        assert "t0.tif" in names and "t2.tif" not in names, names
        # lon/lat treated as metres in the VRT CRS cannot pick tile 0
        raw = gdal_io.vrt_sources_overlapping(vrt, ll_bounds)
        raw_names = [os.path.basename(p) for p in raw]
        assert "t0.tif" not in raw_names, raw_names
    finally:
        shutil.rmtree(d, True)


@register
def warp_tile_cells_caps_by_source_pixels():
    """64 output cells at 30 m is ~1.9 km of 1 m source; Job R caps that at
    one USGS 3DEP 512-pixel block (~17 cells). Same-resolution warps keep 64."""
    from nd_breach_runner.core import gdal_io
    assert gdal_io.warp_tile_cells(30.0, 1.0) == 17
    assert gdal_io.warp_tile_cells(10.0, 10.0) == 64
    assert gdal_io.warp_tile_cells(30.0, 30.0) == 64
    assert gdal_io.warp_tile_cells(30.0, 0.0) == 64
    assert gdal_io.WARP_TILE_SRC_PX == 512
    assert gdal_io.WARP_MAX_TILES == 1024
    # Default first-domain window (~16 km / 540 cells at 30 m from 1 m): keep
    # the 17-cell Cancel tile (32×32 = 1,024 Warps, at the cap).
    assert gdal_io.warp_tile_step(540, 540, 30.0, 1.0) == 17
    # Absaraka-scale planning window: 46.8 km at 30 m from 1 m (~1,560 cells)
    step = gdal_io.warp_tile_step(1560, 1560, 30.0, 1.0)
    n = ((1560 + step - 1) // step) ** 2
    assert n <= gdal_io.WARP_MAX_TILES, (step, n)
    assert step >= gdal_io.warp_tile_cells(30.0, 1.0)
    assert step < 1560  # still tiled, just larger than 17
    src = inspect.getsource(gdal_io.GdalTerrain._warp)
    assert "warp_tile_step" in src
    assert "_cancel_tiles" in src
    assert "_unshared_raster" in src
    assert "run_off_gui_thread" in src
    assert "_offload_gui_warp" in src
    tiles = inspect.getsource(gdal_io.GdalTerrain._warp_tiles)
    assert "pump_gui_events" in tiles
    body = inspect.getsource(gdal_io)
    assert "GDAL_DISABLE_READDIR_ON_OPEN" in body
    assert "EMPTY_DIR" in body
    assert "/vsimem/dwr_plan_" in body
    assert "FileFromMemBuffer" in body
    assert "GDAL_PAM_ENABLED" in inspect.getsource(gdal_io._gdal_cancel_config)
    cfg = inspect.getsource(gdal_io._gdal_cancel_config)
    assert "/vsimem/" in cfg and ".vrt" in cfg
    window = inspect.getsource(gdal_io.GdalTerrain._warp_window)
    assert "if cb is not None else contextlib.nullcontext()" in window
    assert "_cancel_tiles" in window
    assert "processEvents" in inspect.getsource(gdal_io.pump_gui_events)


@register
def gdal_terrain_live_cancel_warps_a_private_source():
    """A live Cancel must not Warp the mosaic VRT path QGIS's canvas already
    opened (gdal.Open is shared). The private source is a /vsimem/ copy of
    that VRT (same mosaic grid), not a subset of GeoTIFFs (Bugbot on #862)."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="vrt_priv_")
    try:
        tiles = [_write_dem(os.path.join(d, "t{}.tif".format(i)), 80, 80,
                            x0=500000.0 + i * 800.0) for i in range(3)]
        vrt = os.path.join(d, "mosaic.vrt")
        _v = gdal.BuildVRT(vrt, tiles)
        _v = None
        src = gdal_io.GdalTerrain(vrt, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                  cache_entries=0)
        seen = []
        real = gdal.Warp

        def spy(*a, **k):
            seen.append(a[1] if len(a) > 1 else k.get("srcDSOrSrcDSTab"))
            return real(*a, **k)

        def never():
            return 1 == 0
        gdal_io.apply_cancel(src, never)
        with patch.object(gdal, "Warp", side_effect=spy):
            g = src.read((500000.0, 5200000.0 - 800.0, 500000.0 + 2400.0, 5200000.0), 10.0)
        assert g.data.shape == (80, 240)
        vrt_abs = os.path.abspath(vrt)
        assert seen, "Warp was not called"
        for s in seen:
            sl = str(s).replace("\\", "/")
            assert sl != vrt_abs and sl != vrt, seen
            assert sl.startswith("/vsimem/dwr_plan_"), seen
        sidecars = [f for f in os.listdir(d) if f.endswith(".aux.xml")]
        assert sidecars == [], sidecars
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_source_pixel_tiles_match_a_single_warp():
    """1 m source onto 30 m output tiles at 17 cells; values must match a
    single Warp (no live Cancel)."""
    need_osgeo()
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_1m_")
    try:
        nx = ny = 600
        ramp = (300.0 + 0.01 * np.arange(nx, dtype=np.float32)[None, :]
                + 0.02 * np.arange(ny, dtype=np.float32)[:, None])
        path = _write_dem(os.path.join(d, "dem.tif"), nx, ny, dx=1.0, data=ramp)
        a = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                cache_entries=0)
        b = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                cache_entries=0)
        box = (500000.0, 5200000.0 - 600.0, 500000.0 + 600.0, 5200000.0)
        g1 = a.read(box, 30.0)
        def never():
            return 1 == 0
        gdal_io.apply_cancel(b, never)
        g2 = b.read(box, 30.0)
        assert g1.data.shape == g2.data.shape == (20, 20)
        assert np.allclose(g1.data, g2.data, equal_nan=True, atol=1e-4, rtol=0)
        sidecars = [f for f in os.listdir(d) if f.endswith(".aux.xml")]
        assert sidecars == [], sidecars
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_headless_and_tiled_gui_match_a_single_warp():
    """3.213.1 regression: headless bound-method Cancel (one Warp) and GUI
    tiled Cancel must match a single untiled Warp numerically, including a
    1 m → 30 m bilinear-style ramp."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_id_")
    try:
        nx = ny = 600
        ramp = (300.0 + 0.01 * np.arange(nx, dtype=np.float32)[None, :]
                + 0.02 * np.arange(ny, dtype=np.float32)[:, None])
        path = _write_dem(os.path.join(d, "dem.tif"), nx, ny, dx=1.0, data=ramp)
        box = (500000.0, 5200000.0 - 600.0, 500000.0 + 600.0, 5200000.0)
        plain = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                    cache_entries=0)
        g0 = plain.read(box, 30.0)

        class Fb(object):
            def cancel(self):
                return False

        headless = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                       cache_entries=0)
        warps = {"n": 0}
        real = gdal.Warp

        def counting(*a, **k):
            warps["n"] += 1
            return real(*a, **k)

        with patch.object(gdal_io, "_interactive_qgis", return_value=False):
            gdal_io.apply_cancel(headless, Fb().cancel)
            with patch.object(gdal, "Warp", side_effect=counting):
                g1 = headless.read(box, 30.0)
        assert warps["n"] == 1, warps["n"]

        tiled = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                    cache_entries=0)
        warps["n"] = 0
        with patch.object(gdal_io, "_interactive_qgis", return_value=True):
            gdal_io.apply_cancel(tiled, Fb().cancel)
            with patch.object(gdal, "Warp", side_effect=counting):
                g2 = tiled.read(box, 30.0)
        assert warps["n"] >= 1
        assert g0.data.shape == g1.data.shape == g2.data.shape == (20, 20)
        assert np.allclose(g0.data, g1.data, equal_nan=True, atol=1e-4, rtol=0)
        assert np.allclose(g0.data, g2.data, equal_nan=True, atol=1e-4, rtol=0)
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_vrt_tiled_bilinear_matches_a_single_warp():
    """Live-Cancel tiles of a VRT mosaic must match one Warp of that VRT,
    including bilinear samples on a seam (Bugbot: subset GeoTIFFs dropped
    resampling neighbours)."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="vrt_seam_")
    try:
        tiles = []
        for i in range(3):
            ramp = (300.0 + 0.5 * (np.arange(80) + i * 80)[None, :]
                    + 0.25 * np.arange(80)[:, None]).astype(np.float32)
            tiles.append(_write_dem(os.path.join(d, "t{}.tif".format(i)), 80, 80,
                                    x0=500000.0 + i * 800.0, data=ramp))
        vrt = os.path.join(d, "mosaic.vrt")
        _v = gdal.BuildVRT(vrt, tiles)
        _v = None
        a = gdal_io.GdalTerrain(vrt, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                cache_entries=0, resample="bilinear")
        b = gdal_io.GdalTerrain(vrt, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                cache_entries=0, resample="bilinear")
        box = (500000.0, 5200000.0 - 800.0, 500000.0 + 2400.0, 5200000.0)
        g1 = a.read(box, 10.0)
        def never():
            return 1 == 0
        gdal_io.apply_cancel(b, never)
        g2 = b.read(box, 10.0)
        assert g1.data.shape == g2.data.shape == (80, 240)
        assert np.allclose(g1.data, g2.data, equal_nan=True, atol=1e-4, rtol=0)
    finally:
        shutil.rmtree(d, True)


@register
def vrt_abs_source_keeps_virtual_paths_and_sourcedataset():
    """Bugbot on #862: /vsicurl/ must not go through os.path.abspath; warped
    VRTs use SourceDataset; a non-UTF-8 VRT must not raise out of _warp."""
    from nd_breach_runner.core import gdal_io
    d = "/tmp/vrt_dir"
    assert gdal_io._gdal_virtual_source("/vsicurl/http://example/a.tif")
    assert gdal_io._vrt_abs_source("/vsicurl/http://example/a.tif", d, "1") == \
        "/vsicurl/http://example/a.tif"
    assert gdal_io._vrt_abs_source("https://example/a.tif", d, "0") == \
        "https://example/a.tif"
    # relativeToVRT 0 / omitted is CWD-relative, not VRT-directory (Bugbot #862).
    assert gdal_io._vrt_abs_source("other.tif", d, "0") == "other.tif"
    assert gdal_io._vrt_abs_source("other.tif", d, None) == "other.tif"
    assert gdal_io._vrt_abs_source("other.tif", d, "1") == \
        os.path.abspath(os.path.normpath(os.path.join(d, "other.tif")))
    tmp = tempfile.mkdtemp(prefix="vrt_xml_")
    try:
        tif = os.path.join(tmp, "dem.tif")
        vrt = os.path.join(tmp, "w.vrt")
        xml = (
            '<?xml version="1.0"?>\n'
            '<VRTDataset rasterXSize="2" rasterYSize="2">\n'
            '  <VRTRasterBand dataType="Float32" band="1">\n'
            '    <SimpleSource>\n'
            '      <SourceDataset relativeToVRT="1">dem.tif</SourceDataset>\n'
            '    </SimpleSource>\n'
            '  </VRTRasterBand>\n'
            '</VRTDataset>\n'
        )
        with open(vrt, "w", encoding="utf-8") as fh:
            fh.write(xml)
        out = gdal_io._vrt_xml_absolute_sources(vrt)
        assert out is not None
        text = out.decode("utf-8") if isinstance(out, bytes) else out
        assert "SourceDataset" in text
        assert os.path.abspath(tif) in text.replace("\\", "/") or \
            os.path.abspath(tif) in text
        assert 'relativeToVRT="0"' in text or "relativeToVRT='0'" in text
        latin = xml.replace("<?xml version=\"1.0\"?>",
                            "<?xml version=\"1.0\"?>\n<!-- café -->".replace("é", "\xe9"))
        latin_path = os.path.join(tmp, "latin.vrt")
        with open(latin_path, "wb") as fh:
            fh.write(latin.encode("latin-1"))
        out2 = gdal_io._vrt_xml_absolute_sources(latin_path)
        assert out2 is not None
        cwd_xml = xml.replace('relativeToVRT="1">dem.tif',
                              'relativeToVRT="0">cwd.tif')
        cwd_path = os.path.join(tmp, "cwd.vrt")
        with open(cwd_path, "w", encoding="utf-8") as fh:
            fh.write(cwd_xml)
        out3 = gdal_io._vrt_xml_absolute_sources(cwd_path)
        text3 = out3.decode("utf-8") if isinstance(out3, bytes) else out3
        assert ">cwd.tif<" in text3.replace(" ", "")
        assert os.path.abspath(os.path.join(tmp, "cwd.tif")) not in text3
    finally:
        shutil.rmtree(tmp, True)


@register
def off_gui_warp_cancel_returns_within_two_seconds():
    """A Warp that ignores Cancel (cold first VRT Open: no GDAL callback) must
    not pin the caller for the whole Warp. 3.215.0 runs it off the GUI thread
    and abandons the worker."""
    from nd_breach_runner.core import gdal_io
    started = time.monotonic()

    def slow():
        time.sleep(5.0)
        return "done"

    def cancel():
        return time.monotonic() - started > 0.05

    t0 = time.monotonic()
    try:
        gdal_io.run_off_gui_thread(slow, cancel, join_s=0.2, poll_s=0.02)
    except Cancelled:
        dt = time.monotonic() - t0
        assert dt < 2.0, "Cancel took {:.3f} s; worker was not abandoned".format(dt)
        assert dt >= 0.05
        return
    raise AssertionError("slow warp was not abandoned on Cancel")


@register
def off_gui_warp_cleanup_runs_when_the_worker_is_abandoned():
    """Cancel must unlink the worker's temp /vsimem (or temp file) instead of
    leaving it for process exit."""
    from nd_breach_runner.core import gdal_io
    d = tempfile.mkdtemp(prefix="warp_offload_clean_")
    path = os.path.join(d, "owned.bin")
    try:
        with open(path, "wb") as fh:
            fh.write(b"x")
        cleaned = []

        def slow():
            time.sleep(5.0)

        def cleanup():
            cleaned.append(path)
            if os.path.exists(path):
                os.remove(path)

        try:
            gdal_io.run_off_gui_thread(slow, lambda: True, cleanup=cleanup,
                                       join_s=0.15, poll_s=0.02)
        except Cancelled:
            pass
        else:
            raise AssertionError("abandoned warp did not raise Cancelled")
        assert cleaned, "cleanup was not called"
        assert not os.path.exists(path)
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_offload_cancel_with_a_slow_fake_warp():
    """GdalTerrain.read with a Warp that sleeps (no callback) must Cancel in
    under 2 s when the GUI offload path is on. That is the remaining Job Q/R
    stall: first cold VRT Warp on the GUI thread."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_slow_")
    try:
        path = _write_dem(os.path.join(d, "dem.tif"), 32, 32)
        src = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                  cache_entries=0)
        real = gdal.Warp
        started = {"t": None}

        def slow(*a, **k):
            time.sleep(4.0)
            return real(*a, **k)

        def cancel():
            return started["t"] is not None and time.monotonic() - started["t"] > 0.08

        gdal_io.apply_cancel(src, cancel)
        started["t"] = time.monotonic()
        with patch.object(gdal_io, "_FORCE_WARP_OFFLOAD", True), \
                patch.object(gdal, "Warp", side_effect=slow):
            try:
                src.read((500000.0, 5200000.0 - 320.0, 500000.0 + 320.0, 5200000.0),
                         10.0)
            except Cancelled:
                dt = time.monotonic() - started["t"]
                assert dt < 2.0, "Cancel took {:.3f} s on a 4 s fake Warp".format(dt)
                return
            raise AssertionError("slow fake Warp was not cancelled")
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_offload_matches_in_process_warp():
    """Worker-thread Warp of a live-Cancel terrain must match the in-process
    Warp of the same window (current tiled path and the no-Cancel Warp)."""
    need_osgeo()
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_offload_id_")
    try:
        nx = ny = 80
        ramp = (300.0 + 0.01 * np.arange(nx, dtype=np.float32)[None, :]
                + 0.02 * np.arange(ny, dtype=np.float32)[:, None])
        path = _write_dem(os.path.join(d, "dem.tif"), nx, ny, dx=1.0, data=ramp)
        box = (500000.0, 5200000.0 - 80.0, 500000.0 + 80.0, 5200000.0)
        plain = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                    cache_entries=0)
        g0 = plain.read(box, 4.0)
        tiled = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                    cache_entries=0)
        off = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                  cache_entries=0)

        def never():
            return 1 == 0

        gdal_io.apply_cancel(tiled, never)
        g_tiled = tiled.read(box, 4.0)
        gdal_io.apply_cancel(off, never)
        with patch.object(gdal_io, "_FORCE_WARP_OFFLOAD", True):
            g1 = off.read(box, 4.0)
        assert g0.data.shape == g_tiled.data.shape == g1.data.shape
        assert np.allclose(g0.data, g1.data, equal_nan=True, atol=1e-4, rtol=0)
        assert np.array_equal(
            np.nan_to_num(g_tiled.data, nan=-9999.0),
            np.nan_to_num(g1.data, nan=-9999.0))
    finally:
        shutil.rmtree(d, True)


@register
def gdal_terrain_headless_does_not_offload_the_warp():
    """Headless `_Feedback.cancel` must stay one in-process multithreaded Warp
    (3.213.1 / #868). The GUI worker is not started."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="warp_no_offload_")
    try:
        path = _write_dem(os.path.join(d, "dem.tif"), 80, 80)
        src = gdal_io.GdalTerrain(path, "EPSG:26914", z_choice=gdal_io.Z_METERS,
                                  cache_entries=0)
        warps = {"n": 0}
        real = gdal.Warp
        offloads = {"n": 0}

        def counting(*a, **k):
            warps["n"] += 1
            return real(*a, **k)

        def spy_offload(*a, **k):
            offloads["n"] += 1
            return gdal_io.run_off_gui_thread(*a, **k)

        class Fb(object):
            def cancel(self):
                return False

        with patch.object(gdal_io, "_interactive_qgis", return_value=False), \
                patch.object(gdal_io, "_FORCE_WARP_OFFLOAD", False), \
                patch.object(gdal_io, "run_off_gui_thread", side_effect=spy_offload), \
                patch.object(gdal, "Warp", side_effect=counting):
            gdal_io.apply_cancel(src, Fb().cancel)
            g = src.read((500000.0, 5200000.0 - 800.0, 500000.0 + 800.0, 5200000.0),
                         10.0)
        assert g.data.shape == (80, 80)
        assert warps["n"] == 1, warps["n"]
        assert offloads["n"] == 0, offloads["n"]
        assert gdal_io._offload_gui_warp(False) is False
    finally:
        shutil.rmtree(d, True)


@register
def off_gui_warp_stop_survives_cleared_cancel():
    """workflow finally apply_cancel(..., None) must not let an abandoned
    worker resume tiles (Bugbot on 3.215.0). The stop Event is closed over."""
    from nd_breach_runner.core import gdal_io
    seen = []
    stop = threading.Event()

    def body():
        for _ in range(80):
            if stop.is_set():
                seen.append("stop")
                return
            time.sleep(0.02)
        seen.append("ran_out")

    started = time.monotonic()
    cancel_fn = {"fn": lambda: False}

    def cancelled():
        if time.monotonic() - started > 0.05:
            cancel_fn["fn"] = lambda: False
            return True
        return cancel_fn["fn"]()

    try:
        gdal_io.run_off_gui_thread(body, cancelled, stop=stop, join_s=0.4,
                                   poll_s=0.02)
    except Cancelled:
        pass
    else:
        raise AssertionError("did not raise Cancelled")
    deadline = time.monotonic() + 1.0
    while "stop" not in seen and time.monotonic() < deadline:
        time.sleep(0.02)
    assert "stop" in seen, seen
    assert "ran_out" not in seen, seen


@register
def unshared_vrt_paths_are_unique_across_calls():
    """An abandoned /vsimem/ copy must not reuse the next Warp's name
    (Bugbot: id(self)+pid collided on rerun)."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    _pam_off()
    d = tempfile.mkdtemp(prefix="vrt_uniq_")
    try:
        tif = _write_dem(os.path.join(d, "t0.tif"), 16, 16)
        vrt = os.path.join(d, "m.vrt")
        _v = gdal.BuildVRT(vrt, [tif])
        _v = None
        a, oa = gdal_io._unshared_raster(vrt, "same")
        b, ob = gdal_io._unshared_raster(vrt, "same")
        assert oa and ob, (oa, ob)
        assert a != b, (a, b)
        assert a.startswith("/vsimem/dwr_plan_") and b.startswith("/vsimem/dwr_plan_")
        gdal_io._unlink_vsimem(a)
        gdal_io._unlink_vsimem(b)
    finally:
        shutil.rmtree(d, True)


@register
def gdal_cancel_config_off_gui_does_not_change_process_options():
    """A worker Warp must not set process-wide GDAL_PAM_ENABLED (Bugbot:
    canvas opens while the GUI pumps events)."""
    need_osgeo()
    from osgeo import gdal
    from nd_breach_runner.core import gdal_io
    old = gdal.GetConfigOption("GDAL_PAM_ENABLED")
    box = {"main": None}

    def work():
        with gdal_io._gdal_cancel_config(gdal, "/vsimem/x.vrt"):
            time.sleep(0.25)

    t = threading.Thread(target=work)
    t.start()
    time.sleep(0.05)
    box["main"] = gdal.GetConfigOption("GDAL_PAM_ENABLED")
    t.join()
    assert box["main"] == old, (box["main"], old)
    setter = inspect.getsource(gdal_io._gdal_config_fns)
    assert "SetThreadLocalConfigOption" in setter
