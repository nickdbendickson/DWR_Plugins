"""3.191.1–3.205.0: Cancel during priority_flood / trace_downstream, DEM warp, remaining hot paths."""
import inspect
import os
import shutil
import tempfile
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
    src = inspect.getsource(gdal_io.GdalTerrain._warp)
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
    # 3.205.0: the three earlier except Exception around DEM / toe reads re-raise too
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
        src_txt = inspect.getsource(gdal_io.GdalTerrain._warp)
        assert "callback" in src_txt and "Cancelled" in src_txt, src_txt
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
    gdal_io.apply_cancel(outer, None)
    assert outer._cancel is None and inner._cancel is None and patch._cancel is None


@register
def apply_cancel_ignores_lambda_false():
    """run_dam's `cancel or (lambda: False)` must not force a single-thread Warp."""
    inner = type("T", (), {})()
    from nd_breach_runner.core import gdal_io
    gdal_io.apply_cancel(inner, lambda: False)
    assert getattr(inner, "_cancel", None) is None
    fn = lambda: True
    gdal_io.apply_cancel(inner, fn)
    assert inner._cancel is fn
    src = inspect.getsource(gdal_io.GdalTerrain._warp)
    assert "GDAL error at Cancel" in src, src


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
