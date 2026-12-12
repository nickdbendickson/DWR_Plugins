"""Runner 3.153.0: road / rail / levee breaklines for Boann (core/boann_breaklines.py) and the
opt-in culvert links for Boann FV1 (NDBREACH_BOANN_CULVERT_LINKS=all).

Off unless lines are given; the crest of each line is the highest ground of a finer raster across
a transect, in the model CRS, in metres; the deck gets the lines in its local coordinates for the
engines that take them (Boann ACC, FV1, fvq, accq) and nothing for the others. On a valley with a
road fill thinner than the 10 m cell, the fill averaged into its cell lets a breach flood across;
the breakline holds it (Boann ACC and FV1 on the quadtree)."""
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import boann_breaklines as bl
from nd_breach_runner.core import lisflood as lfmod
from nd_breach_runner.core import structures as structmod
from nd_breach_runner.core import workflow
from nd_breach_runner.core.breach import Hydrograph
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.tests.registry import Skip
from nd_breach_runner.tests.registry import test

X0, Y0, DX = 512000.0, 5200000.0, 10.0
NX, NY = 60, 20
FILL_X, FILL_W, FILL_H = 300.0, 4.0, 2.0       # the road fill: x from the west edge, m


def _ground(x, y):
    """The fine ground: a valley sloping east 0.002, sides 0.5 m up, a road fill across it."""
    z = 10.0 - 0.002 * x + 0.5 * np.minimum(np.abs(y - 100.0) / 100.0, 1.0)
    return z + np.where(np.abs(x - FILL_X) <= 0.5 * FILL_W, FILL_H, 0.0)


def _gdal():
    try:
        from osgeo import gdal, osr
    except ImportError:
        raise Skip("no GDAL Python bindings")
    return gdal, osr


def _fine_tif(folder, feet=False):
    """The fine ground as a 1 m GeoTIFF in EPSG:26914 (z in feet when asked)."""
    gdal, osr = _gdal()
    n_x, n_y = int(NX * DX), int(NY * DX)
    xc = np.arange(n_x) + 0.5
    yc = n_y - (np.arange(n_y) + 0.5)
    X, Y = np.meshgrid(xc, yc)
    z = _ground(X, Y)
    if feet:
        z = z / 0.3048
    p = os.path.join(folder, "fine_ft.tif" if feet else "fine.tif")
    ds = gdal.GetDriverByName("GTiff").Create(p, n_x, n_y, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((X0, 1.0, 0.0, Y0 + n_y, 0.0, -1.0))
    s = osr.SpatialReference()
    s.ImportFromEPSG(26914)
    ds.SetProjection(s.ExportToWkt())
    ds.GetRasterBand(1).WriteArray(z)
    ds.GetRasterBand(1).SetNoDataValue(-9999.0)
    ds = None
    return p, s.ExportToWkt()


def _model_dem(wkt=None):
    """The 10 m model DEM: the mean of the fine ground in each cell (the fill averaged away)."""
    xc = np.arange(int(NX * DX)) + 0.5
    yc = NY * DX - (np.arange(int(NY * DX)) + 0.5)
    X, Y = np.meshgrid(xc, yc)
    f = _ground(X, Y)
    z = f.reshape(NY, 10, NX, 10).mean(axis=(1, 3))
    return Grid(z, X0, Y0 + NY * DX, DX, crs_wkt=wkt)


def _line():
    return [("road fill", np.array([[X0 + FILL_X + 1.0, Y0 - 5.0],
                                    [X0 + FILL_X + 1.0, Y0 + NY * DX + 5.0]]))]


@test
def runner_breaklines_off_by_default():
    """No lines: RunSettings reports and keys nothing new; the deck has no breakline file."""
    st = workflow.RunSettings()
    d = st.as_dict()
    for k in ("boann_breaklines", "breakline_dem", "breakline_dem_z", "breakline_width_m",
              "boann_culvert_links_fv"):
        assert k not in d, (k, d.get(k))
    dem = _model_dem()
    hy = Hydrograph(np.array([0.0, 600.0]), np.array([5.0, 5.0]), "t")
    t = tempfile.mkdtemp()
    try:
        par = lfmod.write_inputs(t, dem, (X0 + 5, Y0 + 100), hy,
                                 lfmod.LisfloodSettings(lfmod.GPU_EXE, sim_time_s=600.0))
        assert "breakline" not in open(par).read()
    finally:
        shutil.rmtree(t, True)


@test
def runner_breaklines_crest_from_a_finer_raster():
    """The crest along a line drawn 1 m off the fill's centre is the fill's top (the transect
    finds it), in metres from a feet raster too; written in the deck's local coordinates."""
    t = tempfile.mkdtemp()
    try:
        p, wkt = _fine_tif(t)
        pf, _w = _fine_tif(t, feet=True)
        for path, zf in ((p, 1.0), (pf, 0.3048)):
            src = bl.CrestSource(path, wkt, zf)
            assert abs(src.cell_m - 1.0) < 1e-9
            out = bl.build(_line(), src)
            assert len(out) == 1
            c = out[0][1]
            inside = (c[:, 1] > Y0 + 1) & (c[:, 1] < Y0 + NY * DX - 1)
            want = _ground(np.full(inside.sum(), FILL_X), c[inside, 1] - Y0)
            assert np.abs(c[inside, 2] - want).max() < 0.01, np.abs(c[inside, 2] - want).max()
        # a line off the raster is left out
        far = [("far", np.array([[X0 - 5000.0, Y0], [X0 - 4000.0, Y0]]))]
        assert bl.build(far, bl.CrestSource(p, wkt, 1.0)) == []
        f = bl.write(os.path.join(t, "x.breakline"), out, X0, Y0)
        g = json.load(open(f))
        xyz = np.array(g["features"][0]["geometry"]["coordinates"])
        assert abs(xyz[:, 0] - (FILL_X + 1.0)).max() < 1e-3 and xyz[:, 1].min() < 0.0
        assert bl.key(out)["lines"] == 1
    finally:
        shutil.rmtree(t, True)


@test
def runner_breaklines_go_to_the_engines_that_take_them():
    """Boann ACC, FV1, DG2, fvq, accq, FV2 and sub-grid FV get the breakline file; NIT and
    LISFLOOD-FP do not."""
    dem = _model_dem()
    hy = Hydrograph(np.array([0.0, 600.0]), np.array([5.0, 5.0]), "t")
    lines = [("l", np.array([[X0 + 301.0, Y0, 12.0], [X0 + 301.0, Y0 + 200.0, 12.0]]))]
    t = tempfile.mkdtemp()
    try:
        for k, exe in enumerate((lfmod.GPU_EXE, lfmod.GPU_FV_EXE, lfmod.GPU_DG2_EXE,
                                 lfmod.GPU_FVQ_EXE, lfmod.GPU_ACCQ_EXE, lfmod.GPU_FV2_EXE,
                                 lfmod.GPU_SUBFV_EXE, lfmod.GPU_SUBLI_EXE, "lisflood")):
            par = lfmod.write_inputs(os.path.join(t, str(k)), dem, (X0 + 5, Y0 + 100), hy,
                                     lfmod.LisfloodSettings(exe, sim_time_s=600.0,
                                                            breaklines=lines))
            has = "breaklinefile run.breakline" in open(par).read()
            assert has == bl.takes(exe) == (k < 7), (exe, has)
            if has:
                g = json.load(open(os.path.join(t, str(k), "run.breakline")))
                xyz = g["features"][0]["geometry"]["coordinates"]
                assert xyz[0] == [301.0, 0.0, 12.0], xyz[0]
    finally:
        shutil.rmtree(t, True)


@test
def runner_fv1_culvert_links_opt_in():
    """NDBREACH_BOANN_CULVERT_LINKS=all gives Boann FV1, fvq and DG2 culvert links; unset or 1,
    they keep their cuts, as before; ACC and accq take links either way. FV2 (Boann 14.10.0) and
    sub-grid FV (14.11.0) join the opt-in."""
    for exe, base in ((lfmod.GPU_EXE, True), (lfmod.GPU_ACCQ_EXE, True),
                      (lfmod.GPU_FV_EXE, False), (lfmod.GPU_FVQ_EXE, False),
                      (lfmod.GPU_DG2_EXE, False), (lfmod.GPU_FV2_EXE, False),
                      (lfmod.GPU_SUBFV_EXE, False)):
        assert lfmod.takes_culvert_links(exe) == base, exe
        assert lfmod.takes_culvert_links(exe, fv=True) == (base or exe in (
            lfmod.GPU_FV_EXE, lfmod.GPU_FVQ_EXE, lfmod.GPU_DG2_EXE, lfmod.GPU_FV2_EXE,
            lfmod.GPU_SUBFV_EXE)), exe
    assert structmod.boann_links_fv_setting({}) is False
    assert structmod.boann_links_fv_setting({"NDBREACH_BOANN_CULVERT_LINKS": "1"}) is False
    assert structmod.boann_links_fv_setting({"NDBREACH_BOANN_CULVERT_LINKS": "all"}) is True
    assert structmod.boann_links_setting(True, {"NDBREACH_BOANN_CULVERT_LINKS": "all"}) is True


@test
def runner_breaklines_from_the_command_line():
    """layers.breaklines reaches RunSettings.boann_breaklines (named, model CRS); a relative
    model.breakline_dem is taken relative to the configuration file, a /vsi path as given; a
    configuration without them keys as before."""
    import importlib
    import sys
    import types
    ncli = importlib.import_module("nd_breach_runner.scripts.ndbreach_cli")
    opts = type("O", (), {"lisflood": sys.executable})()
    t = tempfile.mkdtemp()
    try:
        st = ncli.build_settings(ncli.Config({"model": {"breakline_dem": "fine.vrt",
                                                        "breakline_width_m": 6.0}},
                                             os.path.join(t, "c.json")), opts,
                                 need_models=False)
        assert st.breakline_dem == os.path.join(t, "fine.vrt") and st.breakline_width_m == 6.0
        st = ncli.build_settings(ncli.Config({"model": {"breakline_dem": "/vsicurl/http://x/y.tif"}},
                                             t), opts, need_models=False)
        assert st.breakline_dem == "/vsicurl/http://x/y.tif"
        plain = ncli.build_settings(ncli.Config({"model": {}}, t), opts, need_models=False)
        ks = workflow.key_settings(plain)
        assert not [k for k in ks if "breakline" in k or k == "boann_culvert_links_fv"], ks
        gj = os.path.join(t, "lines.geojson")
        with open(gj, "w") as f:
            json.dump({"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {"name": "CR 10"},
                 "geometry": {"type": "LineString",
                              "coordinates": [[X0 + 301, Y0], [X0 + 301, Y0 + 200]]}},
                {"type": "Feature", "properties": {},
                 "geometry": {"type": "MultiLineString",
                              "coordinates": [[[X0 + 100, Y0], [X0 + 100, Y0 + 50]],
                                              [[X0 + 200, Y0], [X0 + 200, Y0 + 50]]]}}]}, f)
        cfg = ncli.Config({"layers": {"breaklines": "lines.geojson"}}, os.path.join(t, "c.json"))
        st = workflow.RunSettings()
        setup = types.SimpleNamespace(frame=ncli.Frame(), work_srs=None)
        ncli.apply_layers(st, cfg, setup, (X0 + 150, Y0 + 100), ncli.LayerCache(),
                          dem_projected=True)
        names = [n for n, _xy in st.boann_breaklines]
        assert names[0] == "CR 10" and len(names) == 3, names
        assert np.allclose(st.boann_breaklines[0][1], [[X0 + 301, Y0], [X0 + 301, Y0 + 200]])
        assert "boann_breaklines" in workflow.key_settings(st)
    finally:
        shutil.rmtree(t, True)


def _downstream_volume(par, dem):
    res = os.path.join(os.path.dirname(par), "results")
    m = np.loadtxt(os.path.join(res, "run.max"), skiprows=6)
    cols = np.arange(dem.nx) * DX + 0.5 * DX > FILL_X + 10.0
    return float(m[:, cols].sum()) * DX * DX


@test
def runner_breakline_holds_a_breach_behind_a_thin_fill():
    """A 15 m3/s breach for 30 min on the valley with a 2 m road fill 4 m wide, averaged into its
    10 m cell (0.8 m): without the breakline the flood crosses it; with the line and its crest
    from the 1 m raster, Boann ACC and FV1 on the quadtree keep it upstream (downstream peak
    volume under 5 % of the run without the line)."""
    _need = __import__("nd_breach_runner.tests.test_boann_accq", fromlist=["_need_cpu_build"])
    _need._need_cpu_build()
    from nd_breach_runner.core.metalflood import engine_acc9 as e9
    from nd_breach_runner.core.metalflood import engine_fvq as efq
    t = tempfile.mkdtemp()
    try:
        p, wkt = _fine_tif(t)
        dem = _model_dem(wkt)
        lines = bl.build(_line(), bl.CrestSource(p, wkt, 1.0))
        hy = Hydrograph(np.array([0.0, 1800.0]), np.array([15.0, 15.0]), "t")
        for name, exe, run in (("ACC", lfmod.GPU_EXE, e9.run_par),
                               ("fvq", lfmod.GPU_FVQ_EXE, efq.run_par)):
            vol = {}
            for on in (False, True):
                st = lfmod.LisfloodSettings(exe, sim_time_s=1800.0, massint_s=60.0,
                                            initial_tstep_s=1.0,
                                            breaklines=lines if on else None)
                par = lfmod.write_inputs(os.path.join(t, name + str(on)), dem,
                                         (X0 + 5, Y0 + 100), hy, st)
                s = run(par, backend="cpu", log=lambda *a, **k: None)
                if on and not s.get("breaklines"):
                    raise AssertionError("{}: no breakline summary in the stats".format(name))
                vol[on] = _downstream_volume(par, dem)
            if not vol[False] > 100.0 or not vol[True] < 0.05 * vol[False]:
                raise AssertionError("{}: downstream volume without / with the line: {} / "
                                     "{}".format(name, vol[False], vol[True]))
    finally:
        shutil.rmtree(t, True)


if __name__ == "__main__":
    for fn in (runner_breaklines_off_by_default, runner_breaklines_crest_from_a_finer_raster,
               runner_breaklines_go_to_the_engines_that_take_them,
               runner_fv1_culvert_links_opt_in, runner_breakline_holds_a_breach_behind_a_thin_fill):
        fn()
        print("ok  ", fn.__name__)
