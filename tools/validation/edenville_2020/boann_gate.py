#!/usr/bin/env python3
"""Boann's Edenville gate: the 2020 Edenville -> Sanford cascade (cascade_case.py) run through
Boann's FV1 and DG2 engines (the CPU build of the GPU kernels) must stay within a band of the
recorded baseline at the Midland gauge.

    <QGIS python> tools/validation/edenville_2020/boann_gate.py make BUILT ROOT [--full]
        BUILT is cascade_case.py build's folder (built with --buffer 7000: at the default buffer
        the Edenville model's north edge is all NoData, which Boann refuses); writes ROOT/<run>/
        (its cascade.json and dem.asc, and leg.json: the engine, the model cell and the clock)
        for each pull-request run, or with --full for each by-hand run
    <QGIS python> tools/validation/edenville_2020/boann_gate.py run ROOT/<run> [--threads N]
        runs that leg with cascade_case.py run
    <QGIS python> tools/validation/edenville_2020/boann_gate.py check ROOT [--full]
        reads ROOT/<run>/result.json and boann_baseline.json here

A run FAILS the gate when the modelled flood does not reach the Midland gauge, its peak stage there
moves further from the gauge's 614.61 ft NAVD88 than the baseline by more than band_ft, Sanford's
fail-or-hold decision changes, the Edenville breach peak moves more than peak_band, or the peak flow
at Midland moves more than flow_band. Getting closer to the gauge by more than the band passes with
a note to re-record the baseline.

DG2 at the case's 30 m takes hours on one core, so the pull-request legs (RUNS) are FV1 and DG2 on
90 m cells with a 24 h clock (the peak passes Midland well inside a day); FV1 and DG2 at 30 m over
48 h (FULL_RUNS, --full) are the by-hand leg. Not LISFLOOD-FP: that run is the study in
edenville-2020.yml's cascade job."""
import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASELINE = os.path.join(HERE, "boann_baseline.json")
RUNS = {
    "boann_fv1_90": {"engine": "gpu-fv", "cell_m": 90.0, "hours": 24.0},
    "boann_dg2_90": {"engine": "gpu-dg2", "cell_m": 90.0, "hours": 24.0},
}
FULL_RUNS = {
    "boann_fv1": {"engine": "gpu-fv", "cell_m": 30.0, "hours": 48.0},
    "boann_dg2": {"engine": "gpu-dg2", "cell_m": 30.0, "hours": 48.0},
}


def runs(full=False):
    """The runs of one leg: the pull-request runs, or with full the by-hand 30 m runs."""
    return dict(FULL_RUNS if full else RUNS)


def make(built, root, full=False):
    out = []
    for name, leg in runs(full).items():
        d = os.path.join(root, name)
        os.makedirs(d, exist_ok=True)
        for f in ("cascade.json", "dem.asc"):
            shutil.copyfile(os.path.join(built, f), os.path.join(d, f))
        with open(os.path.join(d, "leg.json"), "w", encoding="utf-8") as f:
            json.dump(dict(leg, run=name), f, indent=1)
        out.append(d)
    return out


def run_leg(folder, threads=1):
    sys.path.insert(0, HERE)
    import cascade_case as C
    with open(os.path.join(folder, "leg.json"), encoding="utf-8") as f:
        leg = json.load(f)
    return C.run(folder, leg["engine"], threads, "overtop", leg["hours"], cell=leg["cell_m"])


def _sanford_fails(res):
    for d in res.get("decisions") or []:
        if d.get("dam") == "Sanford":
            return bool(d.get("fails"))
    return None


def _no_baseline(name, allowed, ran):
    """A by-hand run with no recorded baseline: a failure, unless the caller asked for the skip
    by name and the run produced its result (ok None: nothing was gated, and the report says so)."""
    if allowed and not ran:
        return (name, False, ["no result for this run (did it finish?); with no baseline "
                              "either, nothing was checked"])
    if allowed:
        return (name, None, ["SKIPPED, NOT GATED: no baseline recorded in boann_baseline.json "
                             "(--allow-missing-baseline); record one from this run"])
    return (name, False, ["no baseline recorded in boann_baseline.json, so nothing was gated: "
                          "record one from a run, or pass --allow-missing-baseline to skip it "
                          "explicitly"])


def check(results, baseline, full=False, allow_missing_baseline=False):
    """[(run, ok, lines)] for every baseline run of the leg (the pull-request runs, or with full
    the by-hand runs); results maps run -> result.json, and a run without one fails. A by-hand run
    with no baseline yet fails, or with allow_missing_baseline is listed with ok None (skipped,
    not gated)."""
    band = float(baseline.get("band_ft", 0.5))
    res = []
    if full:
        for name in FULL_RUNS:
            if name not in baseline["runs"]:
                res.append(_no_baseline(name, allow_missing_baseline, name in results))
    for name, b in baseline["runs"].items():
        if (b.get("leg") == "full") != bool(full):
            continue
        r = results.get(name)
        if r is None:
            res.append((name, False, ["no result.json for this run (did it finish?)"]))
            continue
        ok, lines = True, []
        got, want = r.get("midland_diff_ft"), b["midland_diff_ft"]
        if got is None:
            ok = False
            lines.append("the flood did not reach the Midland gauge")
        else:
            d = abs(got) - abs(want)
            if d > band:
                ok = False
                lines.append("Midland stage {:+.2f} ft vs baseline {:+.2f} ft: further from the "
                             "gauge by {:.2f} ft (band {:.2f})".format(got, want, d, band))
            elif d < -band:
                lines.append("Midland stage {:+.2f} ft vs baseline {:+.2f} ft: closer to the gauge "
                             "by {:.2f} ft; re-record boann_baseline.json".format(got, want, -d))
            else:
                lines.append("Midland stage {:+.2f} ft (baseline {:+.2f})".format(got, want))
        fails = _sanford_fails(r)
        if fails != b["sanford_fails"]:
            ok = False
            lines.append("Sanford {} (baseline: {})".format(
                "fails" if fails else "holds" if fails is not None else "not decided",
                "fails" if b["sanford_fails"] else "holds"))
        eden = (r.get("dams") or {}).get("Edenville") or {}
        for key, val, want, lim in (
                ("Edenville breach peak", eden.get("peak_breach_cfs"), b["edenville_peak_cfs"],
                 float(baseline.get("peak_band", 0.05))),
                ("peak flow at Midland", r.get("midland_peak_cfs"), b.get("midland_peak_cfs"),
                 float(baseline.get("flow_band", 0.15)))):
            if not want:
                continue
            if not val:
                ok = False
                lines.append("{}: not recorded".format(key))
                continue
            rel = abs(val - want) / want
            if rel > lim:
                ok = False
                lines.append("{} {:,.0f} cfs vs baseline {:,.0f} ({:.0%} apart, band {:.0%})"
                             .format(key, val, want, rel, lim))
            else:
                lines.append("{} {:,.0f} cfs (baseline {:,.0f})".format(key, val, want))
        res.append((name, ok, lines))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="action", required=True)
    m = sub.add_parser("make")
    m.add_argument("built")
    m.add_argument("root")
    m.add_argument("--full", action="store_true",
                   help="the by-hand leg instead: FV1 and DG2 at 30 m over 48 h")
    r = sub.add_parser("run")
    r.add_argument("folder")
    r.add_argument("--threads", type=int, default=1)
    c = sub.add_parser("check")
    c.add_argument("root")
    c.add_argument("--full", action="store_true")
    c.add_argument("--allow-missing-baseline", action="store_true",
                   help="list a by-hand run with no baseline as SKIP (not gated) instead of FAIL")
    a = ap.parse_args(argv)
    if a.action == "make":
        for p in make(a.built, a.root, a.full):
            print("wrote", p)
        return 0
    if a.action == "run":
        run_leg(a.folder, a.threads)
        return 0
    with open(BASELINE, encoding="utf-8") as f:
        baseline = json.load(f)
    results = {}
    for name in runs(a.full):
        p = os.path.join(a.root, name, "result.json")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                results[name] = json.load(f)
    bad = 0
    for name, ok, lines in check(results, baseline, a.full, a.allow_missing_baseline):
        print("{} {}".format("SKIP" if ok is None else "PASS" if ok else "FAIL", name))
        for ln in lines:
            print("    " + ln)
        bad += ok is False
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
