"""3.190.0: the surface area matched by name is the area at the top of dam (the DWR's
max_pool_area), never the normal-pool area. With normal_area matched, the reservoir curve put a
normal-pool area at the top-of-dam storage and the breach peak came out 17 to 36 % low."""
import sys

from nd_breach_runner import wizard_logic as wl
from nd_breach_runner.core import breach as br, nd_data, workflow
from nd_breach_runner.tests.registry import test

DWR = ["fid", "structure_id", "dam_name", "national_id", "max_dam_height", "normal_vol",
       "max_pool_vol", "normal_area", "max_pool_area", "dam_length", "top_width"]
DWR_SHP = ["structure_", "dam_name", "national_i", "max_dam_he", "max_pool_v", "normal_are",
           "max_pool_a"]


@test
def the_area_field_is_the_maximum_pool_area():
    for names, want in ((DWR, "max_pool_area"), (DWR_SHP, "max_pool_a"),
                        (["NIDID", "SURFACE_AREA"], "SURFACE_AREA"),
                        (["normal_area", "MAX_SURFACE_AREA", "surface_area"],
                         "MAX_SURFACE_AREA")):
        for order in (names, names[::-1]):
            m, _how = nd_data.suggest_fields(order)
            assert m.get("F_AREA") == want, (order, m)
            assert nd_data.normal_area_note(order, m) == "", order
    for only in ("normal_area", "normal_are", "Normal_Surface_Area", "NORMAL_POOL_AREA"):
        m, how = nd_data.suggest_fields(["NIDID", "max_dam_height", "max_pool_vol", only])
        assert "F_AREA" not in m, (only, m)
        note = nd_data.normal_area_note(["NIDID", only], m)
        assert only in note and "normal pool" in note and "blank" in note, note
        assert note in how, how
    # the wizard's guess goes the same way and says so
    g = wl.field_mapping(["national_id", "max_dam_height", "max_pool_vol", "normal_area"])
    assert "F_AREA" not in g["mapping"] and any("normal pool" in h for h in g["how"]), g
    # what it costs: 27.5 ft, 1,615.5 ac-ft, 154.5 ac at the maximum pool, 90 ac at the normal
    def peak(ac):
        return br.make_hydrograph(br.DamData(
            dam_id="X", dam_height_ft=27.5, storage_top_acft=1615.5, top_of_dam_ft=100.0,
            surface_area_top_ac=ac),
            br.METHOD_PIPING).peak_cfs
    assert peak(90.0) < 0.95 * peak(None) < 0.9 * peak(154.5), (
        peak(90.0), peak(None), peak(154.5))


def _run(tool, feats, **params):
    """The batch or the cascade on `feats` with the GIS side stubbed; (areas, log)."""
    from nd_breach_runner.tests.preflight_stub import without_dem_and_smoke_checks
    from nd_breach_runner.tests.run_tests import _patched_algs
    from nd_breach_runner.tests.test_cli import _FakeResult, Tmp
    from nd_breach_runner.tests.test_v320 import _FakeRaster
    algs, fq = _patched_algs()
    areas = {}

    def fake_run_dam(dam, *a, **k):
        areas[dam.dam_id] = dam.surface_area_top_ac
        r = _FakeResult(dam.dam_id)
        r.modelled_dam_xy = None
        return r

    def fake_cascade(chain, *a, **k):
        areas.update((c.dam.dam_id, c.dam.surface_area_top_ac) for c in chain)
        raise br.BreachInputError("stop here")
    keep = workflow.run_dam, algs.cascmod.run_cascade
    workflow.run_dam, algs.cascmod.run_cascade = fake_run_dam, fake_cascade
    fb = fq.QgsProcessingFeedback()
    try:
        with Tmp() as d:
            @without_dem_and_smoke_checks
            def go():
                a = getattr(algs, tool)()
                a.initAlgorithm()
                p = {"DEM": _FakeRaster(), "CELL": 20.0, "LENGTH_MI": 1.0, "HALF_WIDTH_MI": 0.5,
                     "MAX_RUNS": 1, "LISFLOOD_EXE": sys.executable, "DAMS_FOLDER": d,
                     "DAMS": fq.FakeSource([fq.FakeFeature(fq.FakeGeometry(
                         "point", [[(100.0 * i, 0.0)]]), **f) for i, f in enumerate(feats)])}
                p.update(params)
                return a.processAlgorithm(p, fq.QgsProcessingContext(), fb)
            try:
                go()
            except Exception as e:                               # noqa: BLE001
                assert "stop here" in str(e), e
    finally:
        workflow.run_dam, algs.cascmod.run_cascade = keep
    return areas, "\n".join(str(x) for x in fb.info)


@test
def batch_and_cascade_never_take_the_normal_pool_area():
    def dam(i, **k):
        return dict(national_id="ND{}".format(i), max_dam_height=27.5, max_pool_vol=1615.5, **k)
    both = [dam(1, normal_area=90.0, max_pool_area=154.5),
            dam(2, normal_area=90.0, max_pool_area=None)]
    normal = [dam(1, normal_area=90.0), dam(2, normal_area=70.0)]
    for tool in ("BatchAlgorithm", "CascadeAlgorithm"):
        areas, log = _run(tool, both)
        assert areas == {"ND1": 154.5, "ND2": None}, (tool, areas)
        assert "F_AREA -> max_pool_area" in log, (tool, log)
        areas, log = _run(tool, normal)
        assert areas == {"ND1": None, "ND2": None}, (tool, areas)
        assert "normal_area" in log and "normal pool" in log, (tool, log)
        # a field the user picks is the user's
        areas, log = _run(tool, normal, F_AREA="normal_area")
        assert areas == {"ND1": 90.0, "ND2": 70.0} and "normal pool" not in log, (tool, areas)
