"""0.76.0: the fixes from the Absaraka quick-screen UI test.

  1. dam_choices reads the pack's structure_id (and structure_, any case) and the chosen county only
  2. a quick screen (step 6) alone is read from 6_triage.gpkg (triage_rows / triage_text)
  3. Chain(stop_after="6") ends well after step 6, chain order (0, 16, 19, 1 ...), not number order
  5. the preflight disk estimate counts the chosen county's dams
  6. the progress line names the running step
  9. an HTTP error answer is closed (no unclosed connection)

Run: FAKE_QGIS_FLAVOR=3.40 PYTHONPATH=tests/qgis_mock:<parent of the plugin> python3 tests/test_ui_fixes_076.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import _gpkg  # noqa: E402
from nd_dam_screening.core import workflow as wf, preflight as pf, settings_groups as SG  # noqa: E402
from nd_dam_screening.damsuite import settings as DS  # noqa: E402
from nd_dam_screening.dialog import NDDamScreeningDialog  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="uifix076_")
DS.set_current_path("", remember=True)
REAL_URL_OK = pf.Env.url_ok
pf.Env.url_ok = lambda self, url: (True, "stubbed")


def dwr_layer(name, id_field, extra_county=True):
    fields = [(id_field, "INTEGER"), ("dam_name", "TEXT")] + ([("county", "TEXT")] if extra_county else [])
    rows = [(5289, "Alpha", "Cass"), (5290, "Beta", "cass"), (77, "Gamma", "Barnes"), (88, "Delta", None)]
    feats = []
    for i, (sid, nm, co) in enumerate(rows):
        a = {id_field: sid, "dam_name": nm}
        if extra_county:
            a["county"] = co
        feats.append((("Point", (float(i), 0.0)), a))
    return _gpkg.write(os.path.join(ROOT, name + ".gpkg"), {"dams": ("Point", fields, feats)})


dlg = NDDamScreeningDialog()

# ---- 1. dam_choices: every id spelling, a county, a layer with no county field
# Numbered folders and packs: "structure_id" and "STRUCTURE_ID" are one name on a case-insensitive
# file system (macOS, Windows), where os.makedirs failed with FileExistsError (release run of
# v2026.12.05, macOS os-tests).
for k, idf in enumerate(("structure_id", "structure_", "STRUCTURE_ID", "structure_i")):
    W = os.path.join(ROOT, "w{}_{}".format(k, idf))
    os.makedirs(W)
    S = dict(wf.DEFAULT_SETTINGS)
    S["dwr"] = dwr_layer("dwr{}_{}".format(k, idf), idf)
    S["inventory_county"] = ""
    got = wf.dam_choices(W, S, dlg._read_rows)
    assert [d for d, _l in got] == ["DWR-5289", "DWR-5290", "DWR-77", "DWR-88"], (idf, got)
    assert got[0][1] == "DWR-5289 Alpha", got[0]
    S["inventory_county"] = "Cass"
    got = wf.dam_choices(W, S, dlg._read_rows)
    assert [d for d, _l in got] == ["DWR-5289", "DWR-5290", "DWR-88"], (idf, got)     # Barnes left out, no county kept
W = os.path.join(ROOT, "w_nocounty")
os.makedirs(W)
S = dict(wf.DEFAULT_SETTINGS)
S["dwr"] = dwr_layer("dwr_nocounty", "structure_id", extra_county=False)
S["inventory_county"] = "Cass"
assert len(wf.dam_choices(W, S, dlg._read_rows)) == 4                                # no county field: nothing dropped

# ---- 2. the quick screen's answer from 6_triage.gpkg
Wt = os.path.join(ROOT, "w_triage")
os.makedirs(Wt)
assert wf.triage_rows(Wt) == [] and wf.triage_text([]) == ""
fields = [("dam_id", "TEXT"), ("name", "TEXT"), ("haz_existing", "TEXT"), ("tri_result", "TEXT"), ("tri_reason", "TEXT")]
_gpkg.write(wf.path(Wt, "6", "OUT"), {"6_triage": ("Point", fields, [
    (("Point", (0.0, 0.0)), {"dam_id": "DWR-2801", "name": "Absaraka", "haz_existing": "High",
                             "tri_result": "needs 2D", "tri_reason": "storage 1,615 ac-ft"}),
    (("Point", (1.0, 0.0)), {"dam_id": "DWR-5", "name": "Pond", "haz_existing": "Low",
                             "tri_result": "clear", "tri_reason": "no habitable structure"})])})
rows = wf.triage_rows(Wt)
assert rows[0] == ("DWR-2801", "Absaraka", "High", "needs 2D", "storage 1,615 ac-ft"), rows
txt = wf.triage_text(rows)
assert "2 dam(s), 1 cleared, 1 need the 2D flood model" in txt and "not a hazard class" in txt, txt
open(wf.path(Wt, "6", "OUT"), "wb").close()                                         # an empty file reads as nothing
assert wf.triage_rows(Wt) == []
# the Results tab shows it, and the status line stops saying "No report yet"
Wd = os.path.join(ROOT, "w_dialog")
os.makedirs(Wd)
_gpkg.write(wf.path(Wd, "6", "OUT"), {"6_triage": ("Point", fields, [
    (("Point", (0.0, 0.0)), {"dam_id": "DWR-2801", "name": "Absaraka", "haz_existing": "High",
                             "tri_result": "needs 2D", "tri_reason": "storage 1,615 ac-ft"})])})
dlg.work_edit.setText(Wd)
dlg.refresh()
assert "Quick screen (step 6): 1 dam(s)" in dlg.counts_label.text() and "No report yet" not in dlg.counts_label.text()
assert dlg.triage_table.rowCount() == 1 and dlg.triage_table.item(0, 3).text() == "needs 2D"
assert dlg.triage_table.item(0, 4).text() == "storage 1,615 ac-ft" and dlg.triage_table.item(0, 2).text() == "High"

# ---- 3. Chain(stop_after): chain order, not number order (16 and 19 run before 1)
real = (wf.chain_next, wf.chain_problems, wf.defaults)
order = ["16", "1", "6", "7", "8"]
wf.chain_next = lambda work, S, include, ran: ((next((k for k in order if k not in ran), None)), None)
wf.chain_problems = lambda *a, **k: []
wf.defaults = lambda *a, **k: {}
try:
    Wc = os.path.join(ROOT, "w_chain")
    os.makedirs(Wc)
    started = []

    def start(step, aid, params, on_done):
        started.append(step)
        for k, rel in wf.LAYOUT[step].items():
            if k == wf.DONE_MARK.get(step):
                p = os.path.join(Wc, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "w").write("x")
        on_done(True, "")

    ch = wf.Chain(Wc, lambda: {}, (), start, stop_after="6")
    ch.begin()
    assert started == ["16", "1", "6"] and ch.ok and not ch.active, (started, ch.result)
    assert "stopped before step 7" in ch.result, ch.result
    del started[:]
    ch = wf.Chain(Wc, lambda: {}, (), start)                                          # no stop_after: unchanged
    ch.begin()
    assert started[-1] == "8" or "7" in started, started
finally:
    wf.chain_next, wf.chain_problems, wf.defaults = real

# ---- 5. the disk estimate is the chosen county's dams
ref = dwr_layer("dwr_scope", "structure_id")
env = pf.Env()
assert pf.dams_in_scope(env, ref, {"inventory_county": ""}, 4) == 4
assert pf.dams_in_scope(env, ref, {"inventory_county": "Cass"}, 4) == 3               # Alpha, Beta, Delta (no county)
assert pf.dams_in_scope(env, ref, {"inventory_county": "barnes"}, 4) == 2             # Gamma + Delta
assert pf.dams_in_scope(env, ref, {"inventory_county": "Cass"}, None) is None
nocounty = dwr_layer("dwr_scope2", "structure_id", extra_county=False)
assert pf.dams_in_scope(env, nocounty, {"inventory_county": "Cass"}, 4) == 4          # no county field: all
assert pf.dams_in_scope(env, "/nonexistent.gpkg", {"inventory_county": "Cass"}, 4) == 4
# end to end: the estimate for county Cass is 3/4 of the state's
big = {}
for county in ("", "Cass"):
    S = dict(wf.DEFAULT_SETTINGS)
    S["dwr"] = ref
    S["inventory_county"] = county
    checks = pf.run_checks(ROOT, S, env=env, steps=["1", "2", "5"])
    disk = [c for c in checks if c["title"] == "Disk space"][0]
    big[county] = disk["detail"]
assert big[""] != big["Cass"] or "dam" not in big[""], big      # the text differs when the dam count does

# ---- 6. the progress line names the running step
class FakeChain(object):
    current = "7"
    active = True


dlg.chain = FakeChain()
assert dlg._progress_text(40.4) == "{} is running: 40%".format(SG.plain("7", wf.TITLE["7"])), dlg._progress_text(40.4)
FakeChain.current = "2"
assert "Cache terrain" in dlg._progress_text(5) or SG.plain("2", wf.TITLE["2"]) in dlg._progress_text(5)
FakeChain.current = "6"
assert "Cache terrain" not in dlg._progress_text(5) and "Quick screen" in dlg._progress_text(5), dlg._progress_text(5)
dlg.chain = None
assert dlg._progress_text(5) == "The step is running: 5%"

# ---- 7. the hint says "Screen done" only when a result exists; the Run tab columns reflow
Wh = os.path.join(ROOT, "w_hint")
os.makedirs(os.path.join(Wh, "one_dam", "DWR-1"))
open(os.path.join(Wh, "one_dam", "DWR-1", "1_dams.gpkg"), "wb").write(b"x")            # steps run so far, no result
dlg.work_edit.setText(Wh)
dlg.refresh()
assert "Screen done" not in dlg.next_hint.text(), dlg.next_hint.text()
assert not dlg._one_dam_has_result(Wh)
_gpkg.write(wf.path(os.path.join(Wh, "one_dam", "DWR-1"), "6", "OUT"), {"6_triage": ("Point", fields, [
    (("Point", (0.0, 0.0)), {"dam_id": "DWR-1", "name": "A", "haz_existing": "Low", "tri_result": "clear",
                             "tri_reason": "no habitable structure"})])})
dlg.refresh()
assert dlg._one_dam_has_result(Wh) and "Quick screen (step 6): 1 dam(s), 1 cleared" in dlg.next_hint.text(), dlg.next_hint.text()
os.makedirs(os.path.join(Wh, "one_dam", "DWR-2"))
os.makedirs(os.path.join(Wh, "one_dam", "DWR-2", os.path.dirname(wf.REPORT_INDEX)), exist_ok=True)
open(os.path.join(Wh, "one_dam", "DWR-2", wf.REPORT_INDEX), "w").write("x")
assert dlg._one_dam_has_result(Wh)
try:
    from qgis.PyQt.QtWidgets import QBoxLayout
except ImportError:                                                                    # the mock has no layouts to stack
    QBoxLayout = None
row = getattr(dlg, "_run_columns", (None,))[0]
if QBoxLayout is not None and row is not None and hasattr(row, "direction"):
    dlg._reflow_run(300)
    assert row.direction() == QBoxLayout.Direction.TopToBottom
    dlg._reflow_run(5000)
    assert row.direction() == QBoxLayout.Direction.LeftToRight

# ---- 3b. the full one-dam question says what it costs, names the engine, and points to the quick screen
S = dict(wf.DEFAULT_SETTINGS)
S["engine"] = 4
q = dlg._one_dam_confirm_text("DWR-2801", "/w/one_dam/DWR-2801", ["1", "2", "5", "7", "8"], S)
assert "2D" in q and "Boann" in q and "hour or more" in q and "Quick screen\u2026" in q, q
S["engine"] = 2
assert "Built-in" in dlg._one_dam_confirm_text("DWR-2801", "/w", ["7"], S)
assert "flood" in dlg.one_dam_btn.toolTip() and "Quick screen" in dlg.one_dam_btn.toolTip()

# ---- 9. an HTTP error answer is closed (it holds the open connection, which is what an unclosed
#         SSLSocket ResourceWarning reports). A stand-in answer records that its connection was closed.
import io  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
from nd_dam_screening.core import terrain  # noqa: E402


class Conn(io.BytesIO):
    pass


def http_error(code):
    conn = Conn(b"no")
    return urllib.error.HTTPError("https://example.invalid/x", code, "Nope", {}, conn), conn


real_urlopen = urllib.request.urlopen
try:
    for code in (404, 503):
        err, conn = http_error(code)

        def fake(*a, **k):
            raise err
        urllib.request.urlopen = fake
        pf.Env.url_ok = REAL_URL_OK
        env9 = pf.Env()
        env9.timeouts, env9.retry_waits = (1,), ()
        ok, why = env9.url_ok("https://example.invalid/x")
        assert not ok and str(code) in why and conn.closed, (code, ok, why, conn.closed)
    for code in (400, 503):
        err, conn = http_error(code)

        def fake2(*a, **k):
            raise err
        urllib.request.urlopen = fake2
        try:
            terrain.fetch_3dep_tile((0, 0, 100, 100), 10, os.path.join(ROOT, "t.tif"), waits=(), timeout=5)
        except Exception as e:                                                        # noqa - refused / failed: expected
            assert str(code) in str(e), (code, e)
        assert conn.closed, code
    # 0.76.0: the TNM client closes an HTTP error answer too, and the error is still raised with its code
    from nd_dam_screening.core import lidar_tnm  # noqa: E402
    for code in (404, 500):
        err, conn = http_error(code)

        def fake3(*a, **k):
            raise err
        urllib.request.urlopen = fake3
        try:
            lidar_tnm.UrlHttp()._open("https://example.invalid/x")
            raise AssertionError("no error")
        except urllib.error.HTTPError as e:
            assert e.code == code and conn.closed, (code, conn.closed)
finally:
    urllib.request.urlopen = real_urlopen
print("ok")
