"""0.20.4 (install test 2026-11-18): the run-in-order chain (window and tool 15) fails when step 7
failed or skipped dams, instead of saying OK because step 7 still wrote its layer."""
import os, shutil, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from nd_dam_screening.core import workflow as wf  # noqa: E402
import _gpkg  # noqa: E402

base = tempfile.mkdtemp(prefix="chainflood_")


NET = "3DEP request failed: HTTP Error 502: Bad Gateway"          # step 7's note for a download failure


def sim_layer(work, statuses, notes=None):
    """step 7's layer: one dam per status, DWR-0, DWR-1 ...; notes = their sim_notes (default: a FAILED dam
    failed on the terrain download, the case a re-run can change)."""
    p = wf.path(work, "7", "OUT")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    notes = notes or [NET if st == "FAILED" else "" for st in statuses]
    rows = [(("Point", (float(i), 0.0)), {"dam_id": "DWR-{}".format(i), "sim_status": st, "sim_notes": n})
            for i, (st, n) in enumerate(zip(statuses, notes))]
    _gpkg.write(p, {"sims": ("Point", [("dam_id", "TEXT"), ("sim_status", "TEXT"), ("sim_notes", "TEXT")], rows)})


try:
    w = os.path.join(base, "w")
    os.makedirs(w)
    assert wf.sim_status_counts(w) is None and wf.flood_problem(w) == ""      # no layer: no opinion
    sim_layer(w, ["ok", "cached", "triage"])
    assert wf.flood_problem(w) == "", wf.flood_problem(w)
    sim_layer(w, ["ok", "FAILED", "triage"])
    msg = wf.flood_problem(w)
    assert "1 of 3" in msg and "DWR-1" in msg, msg
    assert wf.failed_floods(w) == ["DWR-1"] == wf.failed_floods(w, retry_only=True)
    # 0.66.0: only a failure a new run can change re-runs step 7: the download, a lost connection, a stop
    for note in ("dam DWR-1: 3DEP request failed: <urlopen error [Errno 8] nodename nor servname provided, or not known>",
                 "no answer from the USGS 3DEP service for DWR-1: check the internet connection",
                 "3DEP request failed: The read operation timed out"):
        sim_layer(w, ["ok", "FAILED"], ["", note])
        assert wf.failed_floods(w, retry_only=True) == ["DWR-1"], note
    sim_layer(w, ["ok", "cancelled"], ["", "cancelled"])
    assert wf.failed_floods(w, retry_only=True) == ["DWR-1"]
    for note in ("no td hydrograph (tool 5 skipped this dam)", "Boann exceeded 120 min",
                 "less than half of the terrain clip has data", "LISFLOOD-FP executable not found",
                 "the service refused the request (error 400: Invalid bbox)",
                 "the service refused the request (HTTP 403 Forbidden)", ""):
        sim_layer(w, ["ok", "FAILED"], ["", note])
        assert wf.failed_floods(w) == ["DWR-1"] and wf.failed_floods(w, retry_only=True) == [], note
        rows = {k: st for k, _t, st, _n in wf.statuses(w, {})}
        assert rows["7"] != "stale", (note, rows["7"])
    sim_layer(w, ["triage", "noflood"])
    assert "flooded none" in wf.flood_problem(w)
    assert wf.failed_floods(w) == []                                        # left out on purpose: not re-run
    with open(wf.path(w, "7", "OUT"), "w") as fh:                           # not a GeoPackage
        fh.write("x")
    assert wf.sim_status_counts(w) is None and wf.flood_problem(w) == ""

    # the chain: every step "runs" by writing its output; step 7 writes a layer with a failed dam
    statuses = {"v": ["ok", "FAILED"]}

    def start(step, aid, params, on_done):
        if step == "7":
            sim_layer(w2, statuses["v"])
            sims = wf.path(w2, "7", "OUTDIR")       # 0.84.0: the record of what a flood was made from, as step 7 writes it
            os.makedirs(sims, exist_ok=True)
            with open(os.path.join(sims, "DWR-1_td_sim.json"), "w") as fh:
                fh.write('{"inputs": {"terrain": "x"}}')
        else:
            for k, rel in wf.LAYOUT[step].items():
                if k != wf.DONE_MARK.get(step):
                    continue
                p = os.path.join(w2, rel)
                if os.path.splitext(p)[1]:
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    open(p, "w").write("x")
                else:
                    os.makedirs(p, exist_ok=True)
                    open(os.path.join(p, "f.txt"), "w").write("x")
            if step == "10":
                p = os.path.join(w2, wf.REPORT_INDEX)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "w").write("x")
        on_done(True, "")

    own = {"dwr": "dwr_layer", "waterbodies": "wb_layer", "dam_lines": "dl_layer", "structures": "bld_layer"}
    w2 = os.path.join(base, "w2")
    os.makedirs(w2)
    ch = wf.Chain(w2, lambda: own, (), start)
    ch.begin()
    assert not ch.ok and "8" in ch.ran and "1 of 2" in ch.result and "DWR-1" in ch.result, (ch.ran, ch.result)
    # 0.66.0: the old step 7 layer still has a failure, so step 7 is out of date and runs again (the steps
    # after it are planned too; they run when step 7's new layer changes their inputs, by the manifests,
    # which these stand-in outputs do not have); it fails again here, so the chain is not OK either
    rows = {k: (st, note) for k, _t, st, note in wf.statuses(w2, own)}
    assert rows["7"][0] == "stale" and "DWR-1" in rows["7"][1] and "download" in rows["7"][1], rows["7"]
    assert "7" in wf.chain_plan(w2, own) and "8" in wf.chain_plan(w2, own), wf.chain_plan(w2, own)
    ch = wf.Chain(w2, lambda: own, (), start)
    ch.begin()
    assert not ch.ok and ch.ran[0] == "7" and "failed or was skipped" in ch.result, (ch.ran, ch.result)
    # this time every dam floods: the chain re-runs step 7 and the steps after it, and ends OK
    statuses["v"] = ["ok", "cached"]
    ch = wf.Chain(w2, lambda: own, (), start)
    ch.begin()
    assert ch.ok and ch.ran[0] == "7", (ch.ran, ch.result)
    assert wf.failed_floods(w2) == [] and "7" not in wf.chain_plan(w2, own)
    # and the next chain has nothing to run
    ch = wf.Chain(w2, lambda: own, (), start)
    ch.begin()
    assert ch.ok and ch.ran == [], (ch.ran, ch.result)

    # a failure a new run cannot change (no hydrograph): step 7 is not run again, the chain still ends failed
    w2 = os.path.join(base, "w4")
    os.makedirs(w2)
    statuses["v"] = ["ok", "FAILED"]
    ch = wf.Chain(w2, lambda: own, (), start)
    ch.begin()
    sim_layer(w2, ["ok", "FAILED"], ["", "no td hydrograph (tool 5 skipped this dam)"])
    ch = wf.Chain(w2, lambda: own, (), start)
    ch.begin()
    assert not ch.ok and ch.ran == [] and "failed or was skipped" in ch.result, (ch.ran, ch.result)

    # every dam left out: the chain stops right after step 7
    w2 = os.path.join(base, "w3")
    os.makedirs(w2)
    statuses["v"] = ["triage", "noflood"]
    ch = wf.Chain(w2, lambda: own, (), start)
    ch.begin()
    assert not ch.ok and ch.ran[-1] == "7" and "flooded none" in ch.result, (ch.ran, ch.result)
    rows = {k: st for k, _t, st, _n in wf.statuses(w2, own)}
    assert rows["7"] == "done", rows["7"]                                  # nothing failed: not out of date
    print("OK")
finally:
    shutil.rmtree(base, ignore_errors=True)
