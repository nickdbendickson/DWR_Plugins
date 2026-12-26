"""0.84.0: steps 7 and 12 read the quick screen's layer (6_triage.gpkg) only when step 6 is part of the run and up to
date. Before, one left from an earlier run was always read: a dam it had cleared got no flood and the class Low,
with step 6 unticked, in 'Run one dam' after 'Quick screen', and after step 5 had made another breach.

    PYTHONPATH=tests/qgis_mock:<parent of the plugin> python3 tests/test_quick_screen_used.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from nd_dam_screening.core import manifest as mf, workflow as wf  # noqa: E402
import _gpkg  # noqa: E402

base = tempfile.mkdtemp(prefix="quick_")
OWN = {"dwr": "dwr_layer", "waterbodies": "wb_layer", "dam_lines": "dl_layer", "structures": "bld_layer"}
FIELDS = [("dam_id", "TEXT"), ("breach", "TEXT"), ("tri_aadt", "TEXT"), ("tri_result", "TEXT"),
          ("sim_status", "TEXT"), ("sim_notes", "TEXT")]
breach, runs = {"now": "small"}, [0]
calls = []


def start(step, aid, params, on_done):
    """Every step writes its layers and its manifest; of the two dams step 6 clears DWR-1 while its breach is
    small; step 7 leaves a cleared dam out."""
    calls.append((step, dict(params)))
    result = {}
    for k, rel in wf.LAYOUT[step].items():
        p = params.get(k)
        if not p or k == "DAMS_FOLDER":
            continue
        result[k] = p
        if not os.path.splitext(p)[1]:
            os.makedirs(p, exist_ok=True)
            with open(os.path.join(p, "index.html" if step == "10" else "f.txt"), "w") as fh:
                fh.write(breach["now"])
            continue
        os.makedirs(os.path.dirname(p), exist_ok=True)
        cleared = breach["now"] == "small" and (step == "6" or params.get("DAMS", "").endswith("6_triage.gpkg"))
        runs[0] += 1                                       # a tool never writes the same bytes twice
        row = {"dam_id": "DWR-1", "breach": "{} {}".format(breach["now"], runs[0]),
               "tri_result": "clear" if cleared else "needs 2D", "sim_status": "triage" if cleared else "ok"}
        other = dict(row, dam_id="DWR-2", tri_result="needs 2D", sim_status="ok")
        _gpkg.write(p, {"t": ("Point", FIELDS, [(("Point", (0.0, 0.0)), row), (("Point", (9.0, 0.0)), other)])})
    mf.record("nddam:" + wf.ALG[step], params, result, version="0.84.0")
    on_done(True, "")


def chain(work, include=(), settings=None, **kw):
    del calls[:]
    ch = wf.Chain(work, lambda: dict(OWN, **(settings or {})), include, start, **kw)
    ch.begin()
    return ch


def given(step):
    return [os.path.basename(p["DAMS"]) for s, p in calls if s == step]


try:
    # 1. 'Quick screen', then 'Run one dam' in the same folder (step 6 never in that run): the flood is run
    w = os.path.join(base, "one")
    os.makedirs(w)
    chain(w, ("6",), stop_after="6")
    assert calls[-1][0] == "6" and wf.triage_rows(w)[0][3] == "clear"
    ch = chain(w, ())
    assert ch.ran == ["7", "8", "10"] and given("7") == ["5_dams_breach.gpkg"], (ch.ran, given("7"))
    assert wf.sim_status_counts(w) == {"ok": ["DWR-1", "DWR-2"]}

    # 2. a run with the quick screen reads it; the next run with it unticked simulates every dam
    w = os.path.join(base, "county")
    os.makedirs(w)
    ch = chain(w, ("6",))
    assert given("7") == ["6_triage.gpkg"], ch.result
    assert wf.sim_status_counts(w) == {"triage": ["DWR-1"], "ok": ["DWR-2"]}, ch.result
    ch = chain(w, ("6",))
    assert ch.ok and ch.ran == [], (ch.ran, ch.result)                # nothing changed: nothing runs
    off = dict(OWN, chain=[])
    rows = {k: (st, note) for k, _t, st, note in wf.statuses(w, off)}
    assert rows["7"][0] == "stale" and "quick screen" in rows["7"][1], rows["7"]
    assert {k: st for k, _t, st, _n in wf.statuses(w, OWN)}["7"] == "done"      # ticked (the default): done
    assert wf.chain_plan(w, OWN, ()) == ["7", "8", "10"], wf.chain_plan(w, OWN, ())
    ch = chain(w, ())
    assert ch.ran == ["7", "8", "10"] and given("7") == ["5_dams_breach.gpkg"], (ch.ran, given("7"))
    ch = chain(w, ())
    assert ch.ok and ch.ran == [], ch.ran                             # and that settles it

    # 3. step 5 run again with a larger breach: the old 'clear' is not used
    w = os.path.join(base, "moved")
    os.makedirs(w)
    chain(w, ("6",))
    breach["now"] = "large"
    start("5", "", wf.defaults("5", w, OWN), lambda ok, m: None)
    rows = {k: st for k, _t, st, _n in wf.statuses(w, OWN)}
    assert rows["6"] == "stale" and rows["7"] == "stale", rows
    for step in ("7", "12"):                                          # step 7 or 12 opened from the window
        assert wf.defaults(step, w, OWN)["DAMS"].endswith("5_dams_breach.gpkg"), step
    ch = chain(w, ())
    assert ch.ran == ["7", "8", "10"] and given("7") == ["5_dams_breach.gpkg"], (ch.ran, given("7"))
    # with step 6 in the run, it goes first and is read
    chain(w, ("6",))
    assert wf.triage_rows(w)[0][3] == "needs 2D"
    assert wf.defaults("7", w, OWN)["DAMS"].endswith("6_triage.gpkg")
    assert wf.defaults("7", w, OWN, include=())["DAMS"].endswith("5_dams_breach.gpkg")
    print("OK (an old or unticked quick screen is not used)")
finally:
    shutil.rmtree(base, ignore_errors=True)
