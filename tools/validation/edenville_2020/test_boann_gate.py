"""The Edenville Boann gate's rules on made-up results (no terrain, no runs).

    python tools/validation/edenville_2020/test_boann_gate.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boann_gate as G  # noqa: E402

BASE = {"band_ft": 0.5, "peak_band": 0.05, "flow_band": 0.15,
        "runs": {"boann_dg2_90": {"midland_diff_ft": -2.0, "sanford_fails": True,
                                  "edenville_peak_cfs": 221000, "midland_peak_cfs": 40000}}}


def result(diff=-2.0, fails=True, peak=221000, q=40000):
    return {"midland_diff_ft": diff, "midland_peak_cfs": q,
            "decisions": [{"dam": "Sanford", "fails": fails, "reason": "r"}],
            "dams": {"Edenville": {"modelled": True, "peak_breach_cfs": peak}}}


def ok(r, base=BASE, full=False):
    return G.check({"boann_dg2_90": r} if r is not None else {}, base, full)[0][1]


def test_rules():
    assert ok(result())                                  # the baseline itself
    assert ok(result(diff=-2.45, q=34500))               # inside the bands
    assert ok(result(diff=+2.4))                         # the size counts, not the side
    assert not ok(result(diff=-2.6))                     # 0.6 ft further from the gauge
    assert not ok(result(diff=None))                     # did not reach the gauge
    assert not ok(result(fails=False))                   # Sanford holds now
    assert not ok(result(peak=240000))                   # the breach moved 9%
    assert not ok(result(q=30000))                       # Midland flow moved 25%
    assert not ok(None)                                  # no result.json
    better = G.check({"boann_dg2_90": result(diff=-1.0)}, BASE)[0]
    assert better[1] and any("re-record" in ln for ln in better[2]), better


def test_full_leg_runs_only_with_full():
    base = json.loads(json.dumps(BASE))
    base["runs"]["boann_dg2"] = dict(base["runs"]["boann_dg2_90"], leg="full")
    rs = {"boann_dg2_90": result()}
    assert [r[0] for r in G.check(rs, base)] == ["boann_dg2_90"]
    res = G.check(rs, base, full=True)
    got = dict((r[0], r[1]) for r in res)
    assert got == {"boann_fv1": False, "boann_dg2": False}, got   # no baseline fails; DG2 must have run
    assert any("no baseline" in ln for r in res if r[0] == "boann_fv1" for ln in r[2])
    # an explicit skip, and only for a run that produced a result
    skip = dict((r[0], r) for r in G.check(rs, base, full=True, allow_missing_baseline=True))
    assert skip["boann_fv1"][1] is False and any("did it finish" in ln for ln in skip["boann_fv1"][2])
    rs2 = dict(rs, boann_fv1=result())
    skip = dict((r[0], r) for r in G.check(rs2, base, full=True, allow_missing_baseline=True))
    assert skip["boann_fv1"][1] is None and any("SKIPPED" in ln for ln in skip["boann_fv1"][2])
    assert skip["boann_dg2"][1] is False


def test_main_exit_codes():
    root = tempfile.mkdtemp(prefix="eden_main_")
    for name in G.FULL_RUNS:
        os.makedirs(os.path.join(root, name))
        with open(os.path.join(root, name, "result.json"), "w") as f:
            json.dump(result(), f)
    # the recorded file may hold by-hand baselines by now; this test needs a file with none
    pr_only = {k: v for k, v in BASE.items() if k != "runs"}
    pr_only["runs"] = dict(BASE["runs"])
    bl = os.path.join(root, "baseline_pr_only.json")
    with open(bl, "w") as f:
        json.dump(pr_only, f)
    saved, G.BASELINE = G.BASELINE, bl
    try:
        assert G.main(["check", root, "--full"]) == 1                              # no baseline: red
        assert G.main(["check", root, "--full", "--allow-missing-baseline"]) == 0  # explicit skip
        os.remove(os.path.join(root, "boann_dg2", "result.json"))
        assert G.main(["check", root, "--full", "--allow-missing-baseline"]) == 1  # a run that died
    finally:
        G.BASELINE = saved


def test_make_and_baseline_file():
    built = tempfile.mkdtemp(prefix="eden_built_")
    for f in ("cascade.json", "dem.asc"):
        with open(os.path.join(built, f), "w") as fh:
            fh.write("{}" if f.endswith(".json") else "ncols 1\n")
    root = tempfile.mkdtemp(prefix="eden_gate_")
    dirs = G.make(built, root)
    assert [os.path.basename(d) for d in dirs] == list(G.RUNS)
    with open(os.path.join(root, "boann_dg2_90", "leg.json")) as f:
        leg = json.load(f)
    assert leg["engine"] == "gpu-dg2" and leg["cell_m"] == 90.0 and leg["hours"] == 24.0
    assert os.path.isfile(os.path.join(root, "boann_dg2_90", "dem.asc"))
    full = G.make(built, root, full=True)
    assert [os.path.basename(d) for d in full] == list(G.FULL_RUNS)
    with open(G.BASELINE) as f:
        b = json.load(f)
    assert set(G.RUNS) <= set(b["runs"]) <= set(G.RUNS) | set(G.FULL_RUNS), b["runs"].keys()
    for name, r in b["runs"].items():
        assert r["midland_diff_ft"] is not None and r["edenville_peak_cfs"] > 0, name
        assert isinstance(r["sanford_fails"], bool), name
        assert (r.get("leg") == "full") == (name in G.FULL_RUNS), name


if __name__ == "__main__":
    test_rules()
    test_full_leg_runs_only_with_full()
    test_main_exit_codes()
    test_make_and_baseline_file()
    print("ok")
