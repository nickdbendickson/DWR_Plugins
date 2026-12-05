#!/usr/bin/env python3
"""Offline checks of the embankment-rain deck builder and scorer (no lidar, no solver)."""
import json
import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_deck  # noqa: E402
import overtop_1d  # noqa: E402
import score  # noqa: E402


def two_carriageways(ny=40, nx=30):
    """Flat fields at 0 m, two parallel fills (rows 18 and 22) with a median between, the
    north fill 3 m with a 2.4 m dip at column 20, the south fill 2.5 m."""
    z = np.zeros((ny, nx))
    z[18, :] = 3.0
    z[18, 20] = 2.4
    z[22, :] = 2.5
    return z


def test_spill_is_the_lowest_pass_over_both_fills():
    z = two_carriageways()
    lab, spill, where, crest = build_deck.sides(z, 15, 25)
    # Over the dip (2.4) into the median, then over the south fill (2.5): the pass is 2.5.
    assert abs(spill - 2.5) < 1e-12, spill
    assert lab[0].min() == 1 and lab[-1].max() == 2
    # The median drains through the dip to the north (2.4 < 2.5), so it is pond side.
    assert (lab[19:22] == 1).all()
    assert crest[22].all() or crest[23].all()


def test_pond_stays_north_and_off_the_median():
    z = two_carriageways()
    lab, spill, _w, _c = build_deck.sides(z, 15, 25)
    pond = build_deck.pond_below(z, lab, spill - 0.3)
    assert pond[:18].all() and not pond[18:].any()     # 2.2 < 2.4: the dip holds, median dry


def test_scorer_counts_a_crossing():
    z = two_carriageways()
    lab, spill, _w, crest = build_deck.sides(z, 15, 25)
    with tempfile.TemporaryDirectory() as d:
        res = os.path.join(d, "r", "results")
        os.makedirs(res)

        def asc(path, a, fmt="%.7f"):
            with open(path, "w") as f:
                f.write("ncols {}\nnrows {}\nxllcorner 0\nyllcorner 0\ncellsize 1\n"
                        "NODATA_value -9999\n".format(a.shape[1], a.shape[0]))
                np.savetxt(f, a, fmt=fmt)
        asc(os.path.join(d, "dem.asc"), z)
        asc(os.path.join(d, "side.asc"), lab + 2 * crest, "%d")
        h0 = np.where(lab == 1, np.maximum(2.2 - z, 0), 0.0)
        h1 = h0.copy()
        h1[30, 5] = 0.5                                  # 0.5 m3 appeared on the dry side
        h1[5, 5] -= 0.5
        asc(os.path.join(res, "run-0000.wd"), h0)
        asc(os.path.join(res, "run-0001.wd"), h1)
        asc(os.path.join(res, "run.max"), np.maximum(h0, h1))
        asc(os.path.join(res, "run.maxVc"), np.zeros_like(z))
        meta = dict(case="A", dx=1.0, saveint=60.0, crest_min=spill, level=2.2)
        with open(os.path.join(d, "crest.json"), "w") as f:
            json.dump(meta, f)
        r = score.score_run(d, meta, "r", z)
        assert abs(r["south_gain"] - 0.5) < 1e-9 and abs(r["north_loss"] - 0.5) < 1e-9, r
        assert abs(r["vol_err"]) < 1e-9
        v = score.verdicts(meta, {"r": r}, None, None)
        assert not v["r"]["no_crossing"]


def test_rain_file_steps():
    with tempfile.TemporaryDirectory() as d:
        build_deck.write_rain(os.path.join(d, "case.rain"), [(50.0, 0.0, 2.0)], 4 * 3600.0)
        ts, rs = score.rain_series(d)
        assert abs(score.rain_depth(ts, rs, 7200.0) - 0.1) < 1e-12
        assert abs(score.rain_depth(ts, rs, 14400.0) - 0.1) < 1e-5     # the 1 s ramp down


def test_overtop_reference_is_critical_flow_without_friction():
    """n -> 0: the energy integration gives the broad-crested weir q = sqrt(g) (2E/3)^1.5."""
    for head in (0.02, 0.1):
        q0 = overtop_1d.q_for_level(overtop_1d.ZC + head, 0.0)
        qs = overtop_1d.q_for_level(overtop_1d.ZC + head, 1e-4)
        assert abs(qs / q0 - 1) < 2e-3, (head, qs, q0)


def test_overtop_reference_inverts_and_friction_holds_water_back():
    q = overtop_1d.q_for_level(2.02, 0.05)
    assert abs(overtop_1d.level_for_q(q, 0.05) - 2.02) < 1e-6
    assert q < 0.1 * overtop_1d.q_for_level(2.02, 0.0)       # a 40 m crest at 2 cm: friction rules
    assert 3.0e-4 < q < 3.3e-4


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok    ", name)
            except Exception:
                import traceback
                fails += 1
                print("FAIL  ", name)
                traceback.print_exc()
    sys.exit(1 if fails else 0)
