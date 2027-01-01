"""Runner 3.210.0: the storm's curve numbers or soil textures from the soils and land cover layers
(core/storm_grid.py, storm_losses "soils").

Off by default. On, every cell's value is the one Boann's own tables give for the layers at that
place, the single value fills the gaps, open water takes no water in, a missing layer stops the
run at its start, and Boann reads the grids: a uniform layer gives the flood of the single value."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import lisflood as lfmod
from nd_breach_runner.core import storm_grid as sg
from nd_breach_runner.core import workflow
from nd_breach_runner.core.breach import Hydrograph
from nd_breach_runner.core.lisflood import ModelError
from nd_breach_runner.tests.registry import need_osgeo, test
from nd_breach_runner.tests.test_v3147_storm_grid import _csv, _valley, X0, Y0

try:
    from osgeo import gdal, osr
except ImportError:
    gdal = osr = None                 # the tests that need them skip (need_osgeo)


def _wkt(epsg=32614):
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    return s.ExportToWkt()


def _layer(folder, name, a, cell=30.0):
    """A byte raster (0 = none) over the valley of _valley, in its coordinates."""
    p = os.path.join(folder, name + ".tif")
    ds = gdal.GetDriverByName("GTiff").Create(p, a.shape[1], a.shape[0], 1, gdal.GDT_Byte)
    ds.SetGeoTransform((X0, cell, 0, Y0 + 200.0, 0, -cell))
    ds.SetProjection(_wkt())
    ds.GetRasterBand(1).SetNoDataValue(0)
    ds.GetRasterBand(1).WriteArray(a.astype(np.uint8))
    ds = None
    return p


def _dem():
    dem = _valley()
    dem.crs_wkt = _wkt()
    return dem


def _grid(folder, line):
    from nd_breach_runner.core.grid import Grid
    g = Grid.read_asc(os.path.join(folder, line.split()[1]))
    return np.where(g.data == -9999.0, np.nan, g.data)


@test
def runner_storm_soils_off_and_checked():
    base = {"method": "scs", "cn": 80}
    assert sg.losses_words("/tmp", "run", dict(base, soils=False)) == \
        sg.losses_words("/tmp", "run", base) == ["losses scs", "cn 80"]
    for bad in ({"method": "none", "soils": True}, {"method": "scs", "soils": "pack"},
                {"method": "scs", "soils": {"group": "x.tif"}}):
        try:
            sg.check_losses(bad)
        except ModelError:
            pass
        else:
            raise AssertionError(bad)
    st = workflow.RunSettings()
    sg.prepare(st)                                   # no storm: nothing looked for
    assert st.storm_losses == {}


@test
def runner_storm_soils_missing_layer_stops_the_run_at_its_start():
    d = tempfile.mkdtemp()
    from nd_breach_runner.damsuite import suitedata as SD
    was = SD.nlcd_raster, SD.pack_file
    SD.nlcd_raster, SD.pack_file = (lambda *a, **k: ""), (lambda *a, **k: "")
    try:
        st = workflow.RunSettings()
        st.storm_rain = _csv(d, ((0, 30), (1, 30)))
        for m, words in (("scs", ("hydrologic soil groups", "land cover")),
                         ("greenampt", ("soil texture",))):
            st.storm_losses = {"method": m, "soils": True}
            try:
                sg.prepare(st)
            except ModelError as e:
                assert all(w in str(e) for w in words) and "Build offline pack" in str(e), e
            else:
                raise AssertionError(m)
        SD.pack_file = lambda name, *a, **k: st.storm_rain if name == \
            "SSURGO_soil_texture" and k.get("kind") == "rasters" else ""
        sg.prepare(st)
        assert st.storm_losses["soils"]["texture"] == st.storm_rain, st.storm_losses
        first = dict(st.storm_losses)
        sg.prepare(st)                               # a second run of the same settings
        assert st.storm_losses == first
    finally:
        SD.nlcd_raster, SD.pack_file = was
        shutil.rmtree(d, True)


@test
def runner_storm_soils_grids():
    """Curve numbers: land cover x group by Boann's TR-55 table; open water and wetland need no
    group; a gap is no-data (Boann fills it with the single value). Green-Ampt: the texture's
    values, and nothing soaks in on open water."""
    need_osgeo()
    d = tempfile.mkdtemp()
    try:
        dem = _dem()
        lc = np.repeat([[82, 71, 11, 95, 82, 0, 82]], 7, 0).repeat(3, 1)[:, :20]
        g = np.repeat([[2, 6, 0, 0, 0, 3, 7]], 7, 0).repeat(3, 1)[:, :20]
        t = np.repeat([[4, 3, 0, 11, 0, 5, 1]], 7, 0).repeat(3, 1)[:, :20]
        so = {"landcover": _layer(d, "lc", lc), "hsg": _layer(d, "hsg", g),
              "texture": _layer(d, "tex", t)}
        said = []
        w = sg.losses_words(d, "run", {"method": "scs", "cn": 77, "soils": so}, dem, said.append)
        assert w[:2] == ["losses scs", "cn 77"] and w[2] == "cnfile run.cn.asc", w
        a = _grid(d, w[2])
        assert a.shape == dem.data.shape
        at = [a[10, 9 * k + 4] for k in range(6)]
        assert np.allclose(at, [78, 80, 100, 98, np.nan, np.nan], equal_nan=True), at
        assert "curve number 78 to 100" in said[0] and "take curve number 77" in said[0], said
        w = sg.losses_words(d, "run", {"method": "greenampt", "texture": "clay", "saturation": 0.0,
                                       "soils": so}, dem, said.append)
        assert w[1] == "ga_ks 0.3" and [x.split()[0] for x in w[4:]] == [
            "ga_ksfile", "ga_psifile", "ga_dthetafile"], w
        ks, psi, dth = (_grid(d, x) for x in w[4:])
        at = [ks[10, 9 * k + 4] for k in range(6)]
        assert np.allclose(at, [3.4, 10.9, 0, 0.3, np.nan, 6.5], equal_nan=True), at
        assert np.isfinite(psi[10, 22]) and dth[10, 22] == 0 and "take clay" in said[1], said
        # layers that do not reach the model
        far = _valley()
        far.x0, far.crs_wkt = X0 + 50000.0, dem.crs_wkt
        for grid, word in ((far, "do not cover"), (_valley(), "coordinate system")):
            try:
                sg.losses_words(d, "run", {"method": "scs", "soils": so}, grid)
            except ModelError as e:
                assert word in str(e), e
            else:
                raise AssertionError(word)
    finally:
        shutil.rmtree(d, True)


@test
def runner_storm_soils_run_on_boann():
    """Boann ACC on the CPU: a uniform soils layer gives the flood of its single value, and half a
    model on tighter ground loses less."""
    need_osgeo()
    from nd_breach_runner.core.metalflood import engine_acc9 as e9
    dem = _dem()
    hy = Hydrograph(np.array([0.0, 5400.0]), np.array([2.0, 2.0]), "t")
    d = tempfile.mkdtemp()
    try:
        rain = _csv(d, ((0, 30), (1, 30), (1.001, 0), (2, 0)))
        crop = np.full((7, 20), 82)
        lost = {}
        mixed = np.where(np.arange(20) < 10, 2, 4) * np.ones((7, 1), int)
        for name, lo in (
                ("single", {"method": "scs", "cn": 78}),
                ("layer", {"method": "scs", "cn": 50, "soils": {
                    "landcover": _layer(d, "lc", crop), "hsg": _layer(d, "b", crop * 0 + 2)}}),
                ("mixed", {"method": "scs", "cn": 50, "soils": {
                    "landcover": _layer(d, "lc2", crop), "hsg": _layer(d, "m", mixed)}})):
            st = lfmod.LisfloodSettings(lfmod.GPU_EXE, sim_time_s=5400.0, massint_s=60.0,
                                        initial_tstep_s=1.0, storm={"rain": rain, "losses": lo})
            par = lfmod.write_inputs(os.path.join(d, name), dem, (X0 + 5, Y0 + 100), hy, st)
            s = e9.run_par(par, backend="cpu", log=lambda *a, **k: None)
            assert abs(s["mass_error_m3"]) < 1e-3 * s["rain_gross_m3"], (name, s)
            lost[name] = s["loss_m3"]
        assert abs(lost["layer"] - lost["single"]) < 1e-6 * lost["single"], lost
        assert 0 < lost["mixed"] < 0.95 * lost["single"], lost
    finally:
        shutil.rmtree(d, True)
