"""3.138.0 (Absaraka 12-07, HEC-RAS 7.0.2): no computation point within CULVERT_CLEAR_FRAC x a
culvert's total opening of its barrels, so the cells a culvert discharges into are not smaller
than the opening (NBI 9122230: two 9.8 ft boxes into 20 ft band cells sat at the iteration
limit with a 1 ft water-surface error every step)."""
import numpy as np

from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.tests.registry import test


@test
def hecras_culvert_footprint_is_the_barrel_middle_and_total_opening():
    line = [(0.0, 0.0), (0.0, 1000.0)]
    f = hm.culvert_footprint(line, {"stations": [494.6, 505.4], "span": 9.84})
    assert abs(f[0]) < 1e-9 and abs(f[1] - 500.0) < 1e-9, f
    assert abs(f[2] - (10.8 + 9.84)) < 1e-9, f
    assert hm.culvert_footprint(line, None) is None
    assert hm.culvert_footprint(line, {"stations": [], "span": 3}) is None
    # a station past the end is clamped to it
    g = hm.culvert_footprint([(0, 0), (100, 0), (100, 100)], {"stations": [150.0], "span": 4})
    assert np.allclose(g[:2], (100.0, 50.0)), g


@test
def hecras_culvert_room_drops_points_near_the_barrels_only():
    xs, ys = np.meshgrid(np.arange(0.0, 400.0, 20.0), np.arange(0.0, 400.0, 20.0))
    pts = np.column_stack([xs.ravel(), ys.ravel()])
    prot = np.zeros(len(pts), bool)
    keep = np.zeros(len(pts), bool)
    keep[np.hypot(pts[:, 0] - 200, pts[:, 1] - 200) < 1] = True     # e.g. a dam-row point
    out, pr, n, ncl = hm.clear_culverts(pts, prot, [(200.0, 200.0, 20.0)], 1.25, keep)
    assert ncl == 1 and n > 0 and len(out) == len(pts) - n and len(pr) == len(out)
    d = np.hypot(out[:, 0] - 200, out[:, 1] - 200)
    assert ((d >= 25.0) | (d < 1)).all()               # cleared to 1.25 x 20 ft, kept point stays
    assert (np.hypot(pts[:, 0] - 200, pts[:, 1] - 200) >= 25.0).sum() == (d >= 25.0).sum()
    # off: nothing moves
    out0, _, n0, _ = hm.clear_culverts(pts, prot, [(200.0, 200.0, 20.0)], 0.0)
    assert n0 == 0 and len(out0) == len(pts)


@test
def hecras_culvert_room_setting():
    assert hm.culvert_clear_frac({}) == hm.CULVERT_CLEAR_FRAC
    assert hm.culvert_clear_frac({hm.CULVERT_CLEAR_ENV: "0"}) == 0.0
    assert hm.culvert_clear_frac({hm.CULVERT_CLEAR_ENV: " 2 "}) == 2.0
    for bad in ("x", "-1", "11"):
        try:
            hm.culvert_clear_frac({hm.CULVERT_CLEAR_ENV: bad})
            raise AssertionError(bad)
        except hm.HecRasModelError as e:
            assert hm.CULVERT_CLEAR_ENV in str(e)
