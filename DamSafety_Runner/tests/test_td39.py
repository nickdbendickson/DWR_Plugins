"""3.147.0: HEC TD-39 (Using HEC-RAS for Dam Break Studies, 2014) items: the breach weir
coefficient by breach phase, the end-of-formation check, MLM / VTG side slopes, Fread's
level-pool error, the near-dam roughness, the base flow share, the dry-structure test and the
breach weir sensitivity cases."""
import math

import numpy as np

from nd_breach_runner.core import breach as br
from nd_breach_runner.core import td39
from nd_breach_runner.core import sensitivity as sens
from nd_breach_runner.core import hecras_engine as he
from nd_breach_runner.core import hecras_structures as hstr
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core.units import ACFT, FT
from nd_breach_runner.tests.registry import test


def _abs():
    return br.DamData(dam_id="DWR-2801", name="x", dam_height_ft=28.0,
                      storage_top_acft=1615.496, top_of_dam_ft=1069.117,
                      surface_area_top_ac=154.5)


@test
def td39_default_breach_weir_is_freads_and_unchanged():
    h0 = br.make_hydrograph(_abs(), br.METHOD_PIPING)
    h1 = br.make_hydrograph(_abs(), br.METHOD_PIPING, br.BreachOverrides(weir_c=3.1))
    assert h0.params["breach_weir_c"] == 3.1
    assert h0.params["breach_weir_c_basis"].startswith("Fread")
    assert abs(h0.peak_cfs - h1.peak_cfs) < 1e-6 * h0.peak_cfs


@test
def td39_breach_weir_by_phase_and_given_values():
    lo = br.make_hydrograph(_abs(), br.METHOD_PIPING, br.BreachOverrides(weir_c=2.6))
    hi = br.make_hydrograph(_abs(), br.METHOD_PIPING, br.BreachOverrides(weir_c=3.2))
    assert lo.peak_cfs < hi.peak_cfs
    # Absaraka peaks when the breach is fully formed (widening phase) -> 2.6
    a = br.make_hydrograph(_abs(), br.METHOD_PIPING, br.BreachOverrides(weir_c="td39"))
    assert a.params["breach_weir_c"] == 2.6 and abs(a.peak_cfs - lo.peak_cfs) < 1.0
    assert any("TD-39" in n and "widening" in n for n in a.notes)
    # a small pool on a tall dam with a slow breach drains before it is formed -> 3.2
    d = br.DamData(dam_id="s", name="s", dam_height_ft=30.0, storage_top_acft=50.0,
                   top_of_dam_ft=1000.0, surface_area_top_ac=6.0)
    b = br.make_hydrograph(d, br.METHOD_VTG, br.BreachOverrides(weir_c="td39"))
    assert b.params["breach_weir_c"] == 3.2, b.params
    for bad in ("x", 1.0, 5.0):
        try:
            br.make_hydrograph(_abs(), br.METHOD_PIPING, br.BreachOverrides(weir_c=bad))
        except br.BreachInputError:
            continue
        raise AssertionError(bad)


@test
def td39_formation_end_check_flags_only_the_two_cases():
    a = br.make_hydrograph(_abs(), br.METHOD_PIPING)
    assert a.params["formation_end_q_frac"] >= 0.98
    assert a.params["formation_end_released_frac"] > 0.1
    assert not [n for n in a.notes if n.startswith("Breach check")]
    # a slow breach on a small pool: the flow is nearly gone before it is fully formed
    d = br.DamData(dam_id="s", name="s", dam_height_ft=30.0, storage_top_acft=50.0,
                   top_of_dam_ft=1000.0, surface_area_top_ac=6.0)
    b = br.make_hydrograph(d, br.METHOD_VTG)
    assert b.params["formation_end_q_frac"] <= 0.10
    assert any("too large or form too slowly" in n for n in b.notes)
    # a fast breach on a big pool: full size with little out -> too small / too fast
    p, n = {}, []
    t = np.linspace(0, 10 * 3600.0, 1001)
    q = np.minimum(t / 3600.0, 1.0)                  # rises for 1 h, then holds
    br._formation_end_check(t, q, 3600.0, p, n)
    assert p["formation_end_q_frac"] == 1.0 and p["formation_end_released_frac"] < 0.1
    assert n and "too small" in n[0]


@test
def td39_mlm_side_slopes_and_washington_width():
    vw, hw, hb = 2e6, 8.0, 8.0
    ver = 0.0261 * (vw * hw) ** 0.769
    c, z3 = 3.66, 6.0
    b, tf, z = br.mlm_1984(vw, hw, 100.0, hb_m=hb, crest_m=c, z3=z3)
    wb = (ver - hb ** 2 * (c * 0.5 + hb * 0.5 * z3 / 3.0)) / (hb * (c + hb * z3 / 2.0))
    assert z == 0.5 and abs(b - (wb + 0.5 * hb)) < 1e-9
    # the eroded volume of that trapezoid through the embankment is Ver
    vol = wb * hb * (c + z3 * hb / 2.0) + 0.5 * hb ** 2 * (c + z3 * hb / 3.0)
    assert abs(vol - ver) < 1e-6 * ver
    # without the geometry: Ver over the cross-section, 0.5 sides
    b2, _, z2 = br.mlm_1984(vw, hw, 100.0)
    assert abs(b2 - ver / 100.0) < 1e-9 and z2 == 0.5
    h = br.make_hydrograph(_abs(), br.METHOD_MLM)
    assert h.params["side_slope_h"] == 0.5
    assert any("0.5H:1V sides" in n for n in h.notes)


@test
def td39_vtg_cohesive_switch():
    h = br.make_hydrograph(_abs(), br.METHOD_VTG)
    hc = br.make_hydrograph(_abs(), br.METHOD_VTG, br.BreachOverrides(vtg_cohesive=True))
    assert h.params["side_slope_h"] == 1.0 and hc.params["side_slope_h"] == 0.5
    assert h.params["avg_breach_width_ft"] == hc.params["avg_breach_width_ft"] == 130.0


@test
def td39_level_pool_error_reads_figure_1():
    # sigma_l = 0.002, sigma_t = 0.5 -> the 0.002 curve at 0.5: 10 %
    dr = 20.0
    lr = dr / 0.002
    tr = lr / (3600.0 * 0.5 * math.sqrt(td39.G_FT * dr))
    r = td39.level_pool_error(dr, lr, tr, 0.5)
    assert abs(r["eq_pct"] - 10.0) < 0.05 and not r["outside"], r
    # sigma_l 0.0004 spreads with sigma_v: 0.1 -> 45 %, 0.8 -> 30 % at sigma_t 1
    lr = dr / 0.0004
    tr = lr / (3600.0 * 1.0 * math.sqrt(td39.G_FT * dr))
    assert abs(td39.level_pool_error(dr, lr, tr, 0.1)["eq_pct"] - 45.0) < 0.05
    assert abs(td39.level_pool_error(dr, lr, tr, 0.8)["eq_pct"] - 30.0) < 0.05
    # outside the chart: held at the edge and said so
    r = td39.level_pool_error(dr, lr, tr / 3.0, 0.5)
    assert r["sigma_t"] > 1 and r["outside"]
    assert td39.level_pool_error(0, 1, 1, 1) is None
    assert "sigma_l" in td39.level_pool_text(r) and "not computed" in td39.level_pool_text(None)


@test
def td39_near_dam_roughness_doubles_then_tapers():
    f = td39.near_dam_factor([0, 1000, 3140, 5280, 9000], 2.0)
    assert list(np.round(f, 3)) == [2.0, 2.0, 1.5, 1.0, 1.0]
    assert list(td39.near_dam_factor([0, 100], 1.0)) == [1.0, 1.0]
    g = Grid(np.zeros((3, 400)), 0.0, 30.0, 10.0)          # 4 km east of the dam at (0, 15)
    m = td39.near_dam_manning(g, 0.05, (0.0, 15.0), 2.0)
    assert abs(m.data[1, 0] - 0.10) < 1e-12 and abs(m.data[1, -1] - 0.05) < 1e-12
    base = g.like(np.full((3, 400), 0.04))
    m2 = td39.near_dam_manning(g, base, (0.0, 15.0), 2.0)
    assert abs(m2.data[1, 0] - 0.08) < 1e-12


@test
def td39_base_flow_share_of_the_peak():
    class H:
        peak_cfs = 28000.0
    assert he.base_flow_value("1%", H())[0] == 280.0
    assert he.base_flow_value(None, H()) == (0.0, "")
    assert he.base_flow_value("50", H())[0] == 50.0
    v, how = he.base_flow_value("5000", H())
    assert v == 5000.0 and "over 10 %" in how
    for bad in ("11%", "x%", "abc"):
        try:
            he.base_flow_value(bad, H())
        except he.HecRasEngineError:
            continue
        raise AssertionError(bad)


@test
def td39_dry_structure_test():
    wet = np.zeros((10, 10), bool)
    wet[2, 2] = True
    mask = (wet, 0.0, 100.0, 10.0)                 # cell (2, 2) spans x 20-30, y 70-80
    assert not hstr.is_dry(np.array([[25.0, 75.0], [90.0, 5.0]]), mask)
    assert hstr.is_dry(np.array([[85.0, 15.0], [95.0, 5.0]]), mask)
    assert not hstr.is_dry(np.array([[85.0, 15.0], [95.0, 5.0]]), None)


@test
def td39_sensitivity_adds_breach_weir_cases():
    cs = sens.default_cases(br.METHOD_PIPING)
    w = [c for c in cs if c.group == sens.GROUP_WEIR]
    assert [c.weir_c for c in w] == [2.6, 3.2]
    assert not [c for c in sens.default_cases(br.METHOD_TR60) if c.group == sens.GROUP_WEIR]
    # with the method cases off (the tool's SENS_METHODS) there are none
    assert not [c for c in sens.default_cases(br.METHOD_PIPING, methods=False)
                if c.group == sens.GROUP_WEIR]
