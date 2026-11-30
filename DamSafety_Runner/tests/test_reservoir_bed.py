"""3.113.0: the valley reservoir bed (core/reservoir_bed.py; RESERVOIR_BED = bowl | valley) and
its report: the fitted elevation-storage curve beside the storage curve, the run health
"reservoir storage" check.

Synthetic data as test_reservoir_carve (a valley reservoir behind a dam at x = 0, downstream
+x, seen by the 'LiDAR' as a flat water surface), plus a WINDING valley whose thalweg swings
across the lake: a shoreline-distance bowl puts its deepest water in the middle of the lake,
the valley bed follows the drowned channel."""
import numpy as np

from nd_breach_runner.core import breach as br
from nd_breach_runner.core import reservoir_bed as rb
from nd_breach_runner.core import reservoir_carve as rc
from nd_breach_runner.core import run_health
from nd_breach_runner.core import workflow
from nd_breach_runner.core.units import ACFT, ACRE, FT
from nd_breach_runner.tests import test_reservoir_carve as base
from nd_breach_runner.tests.registry import test

X0, Y0, TOP, H = base.X0, base.Y0, base.TOP, base.H
WATER = TOP - 1.0


def _wind_true(X, Y):
    """A winding valley: thalweg y = 150 sin(x / 300) upstream, falling 0.004 to the dam at
    92 m, V-ish sides (|offset| / 180)^1.5 x 10 m; embankment at 0 <= x <= 25 m."""
    x, y = X - X0, Y - Y0
    yc = np.where(x < 0, 150.0 * np.sin(np.clip(-x, 0, None) / 300.0), 0.0)
    off = np.abs(y - yc)
    up = 92.0 + 0.004 * np.clip(-x, 0, None) + 10.0 * (off / 180.0) ** 1.5
    down = 91.0 - 0.001 * np.clip(x, 0, None) + 10.0 * (np.abs(y) / 180.0) ** 1.5
    z = np.where(x < 0, up, down)
    emb = (x >= 0) & (x <= 25.0) & (np.abs(y) <= 500.0)
    return np.where(emb, np.maximum(z, TOP + 0.5), z)


def _wind_lidar(X, Y):
    z = _wind_true(X, Y)
    return np.where((X - X0 < 0) & (z < WATER), WATER, z)


def _wind_dam():
    g = base._grid(_wind_true)
    F, _ = rc.footprint(g, (X0, Y0), (1.0, 0.0), TOP, rc.RADIUS_MAX_M)
    a = g.dx ** 2
    z = g.masked()
    return br.DamData(dam_id="BED-1", dam_height_ft=H / FT,
                      storage_top_acft=rc.dem_volume(z, F, a, TOP) / ACFT,
                      top_of_dam_ft=TOP / FT,
                      surface_area_top_ac=rc.dem_area(z, F, a, TOP) / ACRE, name="Winding")


def _rmse(res, truth):
    C = res["masks"]["carve"]
    e = (res["carved"].data - truth.data)[C]
    return float(np.sqrt(np.mean(e ** 2)))


@test
def reservoir_bed_valley_matches_the_curve_and_beats_the_bowl_in_a_winding_valley():
    dam = _wind_dam()
    g, truth = base._grid(_wind_lidar), base._grid(_wind_true)
    bowl = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON)
    val = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON, method="valley")
    rep = val["report"]
    assert val["applied"] and rep["bed_method"] == "valley", rep.get("why")
    assert rep["valley"]["applied"] and rep["valley"]["thalweg_drains_to_dam"], rep["valley"]
    assert abs(rep["after"]["volume_error_pct"]) <= 2.0 and rep["volume_within_tolerance"]
    z0, z1 = g.masked(), val["carved"].data
    F, C = val["masks"]["footprint"], val["masks"]["carve"]
    ok = np.isfinite(z0)
    assert np.all(z1[ok] <= z0[ok] + 1e-9), "raised ground"
    assert rep["cells_lowered_outside_footprint"] == 0
    assert np.array_equal(z1[F & ~C], z0[F & ~C]), "the dry banks moved"
    assert np.nanmin(z1[F]) >= TOP - H - 1e-6, "below the floor"
    # the drowned channel: the valley bed is much closer to the true ground than the bowl
    rv, rbw = _rmse(val, truth), _rmse(bowl, truth)
    assert rv < 0.75 * rbw, (rv, rbw)
    # its deepest water follows the true thalweg: at x = -900 m the lowest carved cell is
    # within 60 m of y = 150 sin(3) (not mid-lake)
    xs = g.x_centers()
    col = int(np.argmin(np.abs(xs - (X0 - 900.0))))
    colz = np.where(C[:, col], z1[:, col], np.inf)
    y_low = g.y_centers()[int(np.argmin(colz))] - Y0
    assert abs(y_low - 150.0 * np.sin(3.0)) < 60.0, y_low
    # the fitted curve sits beside the storage curve, top row exact
    ss = rep["stage_storage"]
    assert len(ss) >= 10 and ss[-1]["elev_ft"] == round(TOP / FT, 2)
    assert abs(ss[-1]["fitted_vs_curve_pct"]) <= 2.0
    assert all(r["fitted_acft"] >= r["dem_acft"] - 1e-6 for r in ss)


@test
def reservoir_bed_valley_on_the_straight_valley_is_closer_than_the_bowl():
    dam = base._dam()
    g, truth = base._grid(base._lidar), base._grid(base._true)
    bowl = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON)
    val = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON, method="valley")
    assert val["report"]["valley"]["applied"]
    assert abs(val["report"]["after"]["volume_error_pct"]) <= 2.0
    assert _rmse(val, truth) < _rmse(bowl, truth)


@test
def reservoir_bed_class9_water_mask_sets_the_shoreline():
    dam = _wind_dam()
    g = base._grid(_wind_lidar)
    X, Y = np.meshgrid(g.x_centers(), g.y_centers())
    # the class-9 water: the true water area, but drawn 1 cell inside the flat sheet's edge
    water = (X - X0 < 0) & (_wind_true(X, Y) < WATER - 0.05)
    r = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON, method="valley",
                      water_mask=water, water_source="test class 9")
    rep = r["report"]
    assert r["applied"] and rep["shoreline_from"] == "test class 9", rep
    assert rep["flat_water"]["source"] == "test class 9"
    C = r["masks"]["carve"]
    assert not np.any(C & ~water), "carved outside the class-9 water"
    # a mask that misses the footprint falls back to the flat sheet, with a note
    r2 = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON, method="valley",
                       water_mask=np.zeros_like(water))
    assert r2["applied"] and "flat water" in r2["report"]["shoreline_from"]
    assert "water_mask_note" in r2["report"]


@test
def reservoir_bed_falls_back_to_the_bowl_when_no_thalweg():
    # a water sheet too short to carry a thalweg: the bowl, and the report says why
    dam = base._dam()
    g = base._grid(base._lidar)
    z = g.masked()
    C = np.zeros(z.shape, bool)
    bed, why = rb.unit_bed(z, C, C, g.dx, WATER, TOP - H, C)
    assert bed is None and "does not reach the dam" in why
    # the hermite pieces are monotone for end slopes in [0, 3]
    u = np.linspace(0, 1, 101)
    for m0 in (0.0, 1.0, 3.0):
        for m1 in (0.0, 3.0):
            p = rb.hermite01(u, m0, m1)
            assert np.all(np.diff(p) >= -1e-12) and abs(p[0]) < 1e-12 and abs(p[-1] - 1) < 1e-12
    assert dam.storage_top_acft > 0


@test
def reservoir_bed_settings_cli_and_run_hook():
    assert rb.normalize_method(None) == "bowl" and rb.normalize_method(1) == "valley"
    assert rb.normalize_method("Valley: thalweg") == "valley"
    assert rb.env_method({}) == "bowl" and rb.env_method({rb.ENV_METHOD: "valley"}) == "valley"
    st = workflow.RunSettings()
    assert st.reservoir_bed == "bowl" and st.reservoir_water is None
    d = st.as_dict()
    assert "reservoir_bed" not in d and "reservoir_water" not in d, "default changed the report"
    st.reservoir_bed = "valley"
    assert st.as_dict()["reservoir_bed"] == "valley"
    from nd_breach_runner.scripts import ndbreach_cli as cli
    assert cli.MODEL_KEYS["reservoir_bed"][1] == ("enum", ("bowl", "valley"))
    # valley with the carve left off turns the carve on
    dam = _wind_dam()
    st = workflow.RunSettings(reservoir_bed="valley")
    assert st.reservoir_carve == "off"
    rep, warns = {}, []
    t = base._Terrain(_wind_lidar)
    import tempfile
    import shutil
    tmp = tempfile.mkdtemp()
    try:
        _t2, _raw = rc.run_hook(st, dam, (X0, Y0), (X0 + 60.0, Y0), t, t, tmp, rep, warns,
                               downstream=(1.0, 0.0))
        r = rep["reservoir_carve"]
        assert r["applied"] and r["bed_method"] == "valley" and r["mode"] == "on", r.get("why")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@test
def reservoir_bed_health_check_and_report_table():
    rep = {"reservoir_carve": {
        "applied": True, "bed_method": "valley", "shoreline_from": "the LiDAR water mask",
        "water_surface_ft": 1488.0, "floor_ft": 1460.0,
        "curve": {"storage_top_acft": 1116.0, "area_top_ac": 90.0, "exponent_m": 2.4},
        "after": {"volume_top_acft": 1100.0, "volume_error_pct": -1.4},
        "valley": {"applied": True, "thalweg_length_m": 2400.0, "entry_bed_ft": 1487.0,
                   "upstream_slope": 0.003, "thalweg_dam_end_ft": 1460.0,
                   "thalweg_drains_to_dam": True, "depth_scale_k": 1.02,
                   "section_fullness_q": 1.0},
        "stage_storage": [{"elev_ft": 1490.7, "curve_acft": 1116.0, "fitted_acft": 1100.0,
                           "dem_acft": 300.0, "fitted_vs_curve_pct": -1.4}]}}
    h = run_health.assess(rep)
    c = [x for x in h["checks"] if x["name"] == "reservoir storage"][0]
    assert c["status"] == "pass" and "valley bed holds 1,100" in c["text"], c
    assert "reservoir storage" not in h["flags"]
    lines = run_health.reservoir_lines(rep)
    assert lines[0].startswith("### Reservoir bed (valley") and any("1,116.0" in x for x in lines)
    rep["reservoir_carve"]["after"]["volume_error_pct"] = -12.0
    h = run_health.assess(rep)
    assert "reservoir storage" in h["flags"] and run_health.banner_lines(h)
    assert run_health.reservoir_lines({}) == []
    assert not [x for x in run_health.assess({})["checks"] if x["name"] == "reservoir storage"]


@test
def reservoir_bed_target_below_the_water_surface_and_a_given_curve():
    # a normal storage scaled below the water surface (DamIT: NID normal storage)
    dam = _wind_dam()
    g = base._grid(_wind_lidar)
    z = g.masked()
    F, _ = rc.footprint(g, (X0, Y0), (1.0, 0.0), TOP, rc.RADIUS_MAX_M)
    tr = base._grid(_wind_true).masked()
    v_normal = rc.dem_volume(tr, F, g.dx ** 2, WATER) / ACFT        # the true normal storage
    curve = [[(TOP - H) / FT, 0.0], [WATER / FT, v_normal], [TOP / FT, dam.storage_top_acft]]
    r = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON, method="valley",
                      target={"acft": v_normal, "at": "water", "source": "NID normal storage",
                              "curve": curve, "normal_acft": v_normal,
                              "max_acft": dam.storage_top_acft})
    rep = r["report"]
    assert r["applied"] and rep["target"]["at"] == "water" and rep["target"]["curve_given"]
    assert abs(rep["after"]["volume_target_acft"] - v_normal) <= 0.02 * v_normal, rep["after"]
    assert abs(rc.dem_volume(r["carved"].data, F, g.dx ** 2, WATER) / ACFT - v_normal) \
        <= 0.02 * v_normal
    row = [x for x in rep["stage_storage"] if abs(x["elev_ft"] - WATER / FT) < 0.01][0]
    assert abs(row["curve_acft"] - v_normal) < 0.2, row          # the given curve, not the law
    assert rep["red_flags"] == [], rep["red_flags"]
    lines = run_health.reservoir_lines({"reservoir_carve": rep})
    assert any("Stage-storage table" in x for x in lines)
    assert any("NID normal storage" in x and "below the water surface" in x for x in lines)
    h = run_health.assess({"reservoir_carve": rep})
    c = [x for x in h["checks"] if x["name"] == "reservoir storage"][0]
    assert "NID normal storage" in c["text"] and "water surface" in c["text"], c
    # red flags: normal above max, a pool far from the surface area
    r2 = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON, method="valley",
                       target={"acft": dam.storage_top_acft, "source": "NID max storage",
                               "normal_acft": 2.0 * dam.storage_top_acft,
                               "max_acft": dam.storage_top_acft,
                               "area_ac": 3.0 * dam.surface_area_top_ac})
    fl = r2["report"]["red_flags"]
    assert any("normal storage" in f for f in fl) and any("surface area" in f for f in fl), fl
    h2 = run_health.assess({"reservoir_carve": r2["report"]})
    assert "reservoir storage" in h2["flags"]


@test
def reservoir_bed_masks_in_order_and_dem_first():
    dam = _wind_dam()
    g = base._grid(_wind_lidar)
    X, Y = np.meshgrid(g.x_centers(), g.y_centers())
    water = (X - X0 < 0) & (_wind_true(X, Y) < WATER - 0.05)
    empty = np.zeros_like(water)
    pairs = [(empty, "NHD waterbody"), (water, "Global Surface Water")]
    r = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON, method="valley",
                      water_mask=pairs)
    assert r["report"]["shoreline_from"] == "Global Surface Water", r["report"]
    assert "NHD waterbody has 0 cells" in r["report"]["water_mask_note"]
    # DEM first (DamIT): the flat sheet is there, so the masks are not used
    r = rc.plan_carve(g, dam, (X0, Y0), (1.0, 0.0), rc.MODE_ON, method="valley",
                      water_mask=pairs, water_order=rc.WATER_DEM_FIRST)
    assert "flat water" in r["report"]["shoreline_from"]
