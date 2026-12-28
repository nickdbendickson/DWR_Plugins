"""Runner 3.197.0: Job F GUI setup findings (DWR-2801, macOS).

1. Detect from the raster on a unitless VRT is refused on the Terrain page.
2. Crest burn defaults on in the GUI, Processing, RunSettings and the CLI.
3. The wizard asks for first-domain length, half-width and duration.
4. Cancel during breakline crest sampling / deck writing stops promptly.
"""
import os
import tempfile
import time

import numpy as np

from nd_breach_runner import wizard_logic as wl
from nd_breach_runner.core import boann_breaklines as bl
from nd_breach_runner.core import workflow
from nd_breach_runner.core.lisflood import Cancelled
from nd_breach_runner.tests.registry import need_osgeo, test
from nd_breach_runner.tests.test_cli import Tmp, base_config, cli, dump
from nd_breach_runner.tests.test_wizard_logic import valid_answers, _msgs


def _unitless_tif(folder, name="unitless.tif", unit=None):
    need_osgeo()
    from osgeo import gdal, osr
    path = os.path.join(folder, name)
    ds = gdal.GetDriverByName("GTiff").Create(path, 8, 8, 1, gdal.GDT_Float32)
    ds.SetGeoTransform([500000.0, 1.0, 0.0, 5200000.0, 0.0, -1.0])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(26914)
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    band.WriteArray(np.full((8, 8), 320.0, dtype=np.float32))
    if unit:
        band.SetUnitType(unit)
    ds = None
    return path


@test
def wizard_terrain_refuses_detect_on_a_unitless_raster():
    """A VRT / GeoTIFF with no vertical unit used to pass Terrain and fail at Run."""
    with Tmp() as d:
        path = _unitless_tif(d)
        problem = wl.auto_z_problem(path)
        assert problem, "unitless raster was accepted"
        assert "Meters or Feet" in problem
        e, w = _msgs("terrain", valid_answers(dams_folder=d, dem_id=path, dem_path=path,
                                              z_units="auto"))
        assert e, "Terrain page let Detect from the raster through"
        assert "Meters or Feet" in e
        tagged = _unitless_tif(d, "metres.tif", unit="m")
        assert wl.inspect_dem_z(tagged) == ("ok", "")
        assert wl.auto_z_problem(tagged) == ""
        e2, _w = _msgs("terrain", valid_answers(dams_folder=d, dem_id=tagged, dem_path=tagged,
                                                z_units="auto"))
        assert e2 == ""
        e3, _w = _msgs("terrain", valid_answers(dams_folder=d, dem_id=path, dem_path=path,
                                                z_units="meters"))
        assert e3 == ""
        scaled = _unitless_tif(d, "scaled.tif", unit="m")
        from osgeo import gdal
        ds = gdal.Open(scaled, gdal.GA_Update)
        ds.GetRasterBand(1).SetScale(0.3048)
        ds = None
        status, problem = wl.inspect_dem_z(scaled, "auto")
        assert status == "file_problem", (status, problem)
        assert "Meters or Feet" not in problem
        assert "No unit choice reads this file right" in problem
        e4, _w = _msgs("terrain", valid_answers(dams_folder=d, dem_id=scaled, dem_path=scaled,
                                                z_units="meters"))
        assert e4 and "No unit choice reads this file right" in e4


@test
def wizard_auto_z_skips_a_layer_id_it_cannot_open():
    """Stub tests pass dem_id 'dem_1'; the run still checks the real file."""
    assert wl.inspect_dem_z("dem_1") == ("unchecked", "")
    assert wl.inspect_dem_z("") == ("unchecked", "")
    assert wl.auto_z_problem("dem_1") == ""
    assert wl.auto_z_problem("") == ""


@test
def crest_burn_defaults_agree_across_gui_processing_and_cli():
    assert workflow.CREST_BURN_DEFAULT is True
    assert workflow.RunSettings().crest_burn is True
    c = cli()
    tmpl = __import__("json").loads(c.template_text())
    assert tmpl["model"]["crest_burn"] is True
    with Tmp() as d:
        p, cfg = base_config(d)
        cfg["model"].pop("crest_burn", None)
        dump(p, cfg)
        opts = c.build_parser().parse_args(["preflight", p, "--lisflood", "builtin"])
        st = c.build_settings(c.load_config(p), opts, need_models=False)
        assert st.crest_burn is True
        cfg["model"]["crest_burn"] = None
        dump(p, cfg)
        st = c.build_settings(c.load_config(p), opts, need_models=False)
        assert st.crest_burn is True
        cfg["model"]["crest_burn"] = False
        dump(p, cfg)
        st = c.build_settings(c.load_config(p), opts, need_models=False)
        assert st.crest_burn is False
    from nd_breach_runner.tests.test_wizard_logic import _algorithms
    algs = _algorithms()
    a = algs.RunDamAlgorithm()
    a.initAlgorithm()
    default = a.parameterDefinition("CREST_BURN").defaultValue()
    assert bool(default) is True
    p = wl.build_rundam_params(valid_answers())
    assert p["CREST_BURN"] is True
    assert wl.build_rundam_params(valid_answers(crest_burn=False))["CREST_BURN"] is False


@test
def wizard_asks_for_length_half_width_and_duration():
    a = wl.default_answers("/tmp/dams")
    assert a["length_mi"] == 4.0 and a["half_width_mi"] == 1.0 and a["duration_hr"] == 0.0
    p = wl.build_rundam_params(valid_answers())
    assert p["LENGTH_MI"] == 4.0 and p["HALF_WIDTH_MI"] == 1.0 and p["DURATION_HR"] == 0.0
    p2 = wl.build_rundam_params(valid_answers(length_mi=10.0, half_width_mi=4.5, duration_hr=34.0))
    assert p2["LENGTH_MI"] == 10.0 and p2["HALF_WIDTH_MI"] == 4.5 and p2["DURATION_HR"] == 34.0
    e, _w = _msgs("model", valid_answers(length_mi=0.1))
    assert "0.25" in e
    e, _w = _msgs("model", valid_answers(half_width_mi=0.05))
    assert "0.1" in e
    text = wl.review_text(valid_answers(length_mi=10.0, half_width_mi=4.5, duration_hr=34.0))
    assert "10 mi" in text and "4.5 mi" in text and "34 h" in text
    from nd_breach_runner.tests.test_wizard_logic import _algorithms
    alg = _algorithms().RunDamAlgorithm()
    alg.initAlgorithm()
    defined = set(p.name() for p in alg.parameterDefinitions())
    for key in ("LENGTH_MI", "HALF_WIDTH_MI", "DURATION_HR", "CREST_BURN"):
        assert key in defined, key


class _FakeSrc(object):
    cell_m = 1.0
    path = "fake.tif"

    def __init__(self, on_window=None):
        self.on_window = on_window
        self.windows = 0

    def window_max(self, pts):
        self.windows += 1
        if self.on_window:
            self.on_window(self.windows)
        return np.ones(pts.shape[0])


def _long_lines(n=40, length=80.0):
    out = []
    for i in range(n):
        y = float(i)
        out.append(("L{}".format(i), np.array([[0.0, y], [length, y]], float)))
    return out


@test
def breakline_build_honours_cancel_promptly():
    src = _FakeSrc()
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] >= 2

    t0 = time.time()
    try:
        bl.build(_long_lines(), src, cancel=cancel)
    except Cancelled:
        assert time.time() - t0 < 1.0
        assert calls["n"] >= 2
        return
    raise AssertionError("breakline build ignored cancel")


@test
def breakline_write_and_on_grid_honour_cancel():
    lines = [("a", np.array([[0.0, 0.0, 1.0], [10.0, 0.0, 1.0]]))] * 20
    try:
        bl.on_grid(lines, (-1.0, -1.0, 20.0, 20.0), cancel=lambda: True)
    except Cancelled:
        pass
    else:
        raise AssertionError("on_grid ignored cancel")
    folder = tempfile.mkdtemp()
    try:
        path = os.path.join(folder, "x.breakline")
        try:
            bl.write(path, lines, 0.0, 0.0, cancel=lambda: True)
        except Cancelled:
            assert not os.path.exists(path)
            return
        raise AssertionError("write ignored cancel")
    finally:
        try:
            os.remove(os.path.join(folder, "x.breakline"))
        except OSError:
            pass
        os.rmdir(folder)


@test
def breakline_build_without_cancel_still_samples():
    src = _FakeSrc()
    out = bl.build(_long_lines(3, 10.0), src)
    assert len(out) == 3 and src.windows >= 3


@test
def cancelled_is_not_wrapped_as_a_breakline_model_error():
    """Cancelled is a RuntimeError; the old except turned it into ModelError."""
    assert issubclass(Cancelled, RuntimeError)
    src = open(os.path.join(os.path.dirname(workflow.__file__), "workflow.py"),
               encoding="utf-8").read()
    block = src.split("def breaklines_for", 1)[1].split("def bridge_culvert_cuts", 1)[0]
    assert "except lfmod.Cancelled" in block
    assert block.find("except lfmod.Cancelled") < block.find("except (ValueError, RuntimeError")
