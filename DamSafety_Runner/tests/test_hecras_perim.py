"""Unit tests for core/hecras_perim (the 2D-area perimeter corner chamfer, Runner 3.176.0).

Pure numpy + stdlib: no GDAL, no HEC-RAS. Run in the suite (python3 -m
nd_breach_runner.tests.run_tests) or directly (python3 -m nd_breach_runner.tests.test_hecras_perim).
"""
import numpy as np

from nd_breach_runner.core import hecras_perim as hp
from nd_breach_runner.tests.registry import test


def _ring_area(ring):
    r = np.asarray(ring, float).reshape(-1, 2)
    if len(r) > 1 and np.allclose(r[0], r[-1]):
        r = r[:-1]
    x, y = r[:, 0], r[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _spike_triangle():
    # one very acute vertex (idx 1, ~3.8 deg) between two ~88 deg vertices
    return np.array([[0.0, 0.0], [300.0, 10.0], [0.0, 20.0]])


# 1. A corner sharper than the threshold is blunted into two vertices that open the angle.
@test
def test_perim_chamfer_blunts_sharp_corner():
    ring = _spike_triangle()
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
    assert len(info["candidates"]) == 1, info["candidates"]
    assert len(info["chamfered"]) == 1, info["chamfered"]
    assert info["sharpest_deg"] < 40.0
    assert len(new) == len(ring) + 1, "each chamfer adds one vertex"
    # the original sharp vertex is gone
    assert not np.any(np.all(np.isclose(new, ring[1]), axis=1)), "sharp vertex still present"
    # re-scanning the new ring: the sharpest corner has opened well past the old tip angle
    _, after = hp.chamfer_ring(new, min_deg=40.0, setback=40.0)
    assert after["sharpest_deg"] > info["sharpest_deg"] + 30.0, (info["sharpest_deg"],
                                                                  after["sharpest_deg"])


# 2. With no corner sharper than the threshold, the ring is returned unchanged (byte-identical).
@test
def test_perim_chamfer_noop_when_blunt():
    per = np.array([[0.0, 0.0], [100.0, 0.0], [100.0, 100.0], [0.0, 100.0]])  # all 90 deg
    new, info = hp.chamfer_ring(per, min_deg=40.0, setback=40.0)
    assert info["candidates"] == [] and info["chamfered"] == []
    assert np.array_equal(new, per), "a ring with no sharp corner must be unchanged"
    assert abs(info["sharpest_deg"] - 90.0) < 1e-6


# 3. A sharp corner near a protected feature (dam / breach) is left alone.
@test
def test_perim_chamfer_protects_dam_corner():
    ring = _spike_triangle()
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0,
                                protect_pts=[ring[1]], protect_tol=25.0)
    assert len(info["candidates"]) == 1
    assert info["chamfered"] == [], "a protected corner must not be blunted"
    assert len(info["left"]) == 1 and "dam or breach" in info["left"][0]["why"]
    assert np.array_equal(new, ring), "protected-only case leaves the ring unchanged"


# 4. Chamfering keeps the flooded footprint almost unchanged (only a small corner triangle goes).
@test
def test_perim_chamfer_preserves_footprint():
    ring = _spike_triangle()
    a0 = _ring_area(ring)
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
    a1 = _ring_area(new)
    assert a1 <= a0, "chamfer only removes a sliver, never adds area"
    assert (a0 - a1) / a0 < 0.05, "footprint changed by more than 5 percent: {} -> {}".format(a0, a1)


# 5. The set-back is clamped so it never overshoots a short adjacent edge.
@test
def test_perim_chamfer_clamps_setback_on_short_edge():
    # a sharp vertex (idx 1) whose adjacent edges are short; setback 40 must clamp to 0.45*edge
    ring = np.array([[0.0, 0.0], [20.0, 1.0], [0.0, 2.0], [-40.0, 1.0]])
    la = float(np.hypot(*(ring[0] - ring[1])))   # edge idx1->idx0
    lc = float(np.hypot(*(ring[2] - ring[1])))   # edge idx1->idx2
    new, info = hp.chamfer_ring(ring, min_deg=40.0, setback=40.0)
    assert len(info["chamfered"]) >= 1
    da, dc = info["chamfered"][0]["setback"]
    assert da < 40.0 and dc < 40.0, "setback not clamped below the request"
    assert da <= 0.45 * la + 0.01 and dc <= 0.45 * lc + 0.01, (da, dc, la, lc)


# 6. settings(): defaults, environment parsing, build-option override, and validation.
@test
def test_perim_chamfer_settings():
    s = hp.settings(environ={})
    assert s == {"mode": None, "deg": 40.0, "setback_ft": 40.0}
    assert hp.settings(environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "on"})["mode"] is True
    assert hp.settings(environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "off"})["mode"] is False
    assert hp.settings(environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "auto"})["mode"] is None
    # build option wins over the environment
    assert hp.settings({"perim_chamfer": False},
                       environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "on"})["mode"] is False
    # deg / ft from the environment
    s2 = hp.settings(environ={"NDBREACH_HECRAS_PERIM_CHAMFER_DEG": "35",
                              "NDBREACH_HECRAS_PERIM_CHAMFER_FT": "25"})
    assert s2["deg"] == 35.0 and s2["setback_ft"] == 25.0
    for bad in ({"perim_chamfer": "maybe"}, {"perim_chamfer_deg": "100"},
                {"perim_chamfer_deg": "x"}):
        try:
            hp.settings(bad, environ={})
        except hp.PerimChamferError:
            pass
        else:
            raise AssertionError("expected PerimChamferError for {!r}".format(bad))


# 7. note(): describes what was blunted, and is None when the step did nothing.
@test
def test_perim_chamfer_note():
    _, info = hp.chamfer_ring(_spike_triangle(), min_deg=40.0, setback=40.0)
    n = hp.note(info, "ft")
    assert n and "blunted" in n and "face errors" in n
    _, empty = hp.chamfer_ring(
        np.array([[0.0, 0.0], [100.0, 0.0], [100.0, 100.0], [0.0, 100.0]]), min_deg=40.0)
    assert hp.note(empty, "ft") is None


if __name__ == "__main__":
    import sys
    from nd_breach_runner.tests.registry import TESTS
    mine = [t for t in TESTS if t.__module__ == __name__]
    fails = 0
    for t in mine:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:  # noqa: BLE001
            fails += 1
            import traceback
            print("FAIL", t.__name__, "->", e)
            traceback.print_exc()
    print("\n{} passed, {} failed, of {}".format(len(mine) - fails, fails, len(mine)))
    sys.exit(1 if fails else 0)
