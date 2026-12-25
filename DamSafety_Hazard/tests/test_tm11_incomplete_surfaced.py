# -*- coding: utf-8 -*-
"""The ACER TM 11 class of a run that did not evaluate structures or roads is marked INCOMPLETE
in the files read back later: the snapshot, the comparison with the last run, the portfolio's
reading of the summary, the submittal letter and the creep-watch message. The class word stays
first and the machine fields keep the bare word; a snapshot without the new field still loads
and compares without a "changed" row (tests/test_m2_incomplete_surfaced.py is the ND twin,
tests/test_tm11_incomplete.py the classification itself).

These modules import without PyQGIS, so this runs in the sandbox:

    python3 DamSafety_Hazard/tests/test_tm11_incomplete_surfaced.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from DamSafety_Hazard import constants as C        # noqa: E402
from DamSafety_Hazard import history as HIS        # noqa: E402
from DamSafety_Hazard import portfolio as PF       # noqa: E402
from DamSafety_Hazard import submittal as SUB      # noqa: E402
from DamSafety_Hazard import watch as W            # noqa: E402
from DamSafety_Hazard.constants import OUTPUT_FOLDER_NAME, SUBDIR_QA   # noqa: E402


def _snap(nd_inc=(), tm_inc=(), nd="Low", tm11="Low", old=False, very_old=False):
    """A snapshot; old: as written before the TM 11 field, very_old: before both."""
    s = HIS.make_snapshot({"cls": nd, "reasons": ["r"], "incomplete": list(nd_inc)},
                          {"cls": tm11, "lij": 0.0, "incomplete": list(tm_inc)}, [], [], [],
                          "EPSG:1", "MyDam", {}, {}, governing="PMF")
    if old or very_old:
        s.pop("tm11_incomplete")
    if very_old:
        s.pop("incomplete")
    return json.loads(json.dumps(s))


def _dam(snap):
    dam = os.path.join(tempfile.mkdtemp(), "MyDam")
    qa = os.path.join(dam, OUTPUT_FOLDER_NAME, SUBDIR_QA)
    os.makedirs(qa)
    with open(os.path.join(qa, HIS.SNAPSHOT_FILE), "w", encoding="utf-8") as fh:
        json.dump(snap, fh)
    return dam


def test_one_wording():
    assert C.incomplete_text(["structures", "roads"]) == "INCOMPLETE (structures, roads)"
    assert C.marked_class("Low", ["roads"]) == "Low - INCOMPLETE (roads)"
    assert C.classes_text("Low", "Low", ["roads", "railroads"], ["roads"]) == \
        "ND Low - INCOMPLETE (roads, railroads) / TM 11 Low - INCOMPLETE (roads)"
    assert C.incomplete_marks(["railroads"], []) == "ND INCOMPLETE (railroads)"
    for nothing in (None, [], ()):               # complete, or not known: the text as before
        assert C.incomplete_text(nothing) == "" and C.incomplete_marks(nothing, nothing) == ""
        assert C.marked_class("Low", nothing) == "Low"
        assert C.classes_text("Low", "High", nothing, nothing) == "ND Low / TM 11 High"
    assert C.marked_class(None, ["roads"]) is None


def test_snapshot_field_and_bare_class():
    s = _snap(["structures", "railroads"], ["structures"])
    assert s["tm11"] == "Low" and s["tm11_incomplete"] == ["structures"], s
    assert HIS.tm11_incomplete(s) == ["structures"]
    # older snapshots: from the ND list less the railroads, or not known
    assert HIS.tm11_incomplete(_snap(["roads", "railroads"], old=True)) == ["roads"]
    assert HIS.tm11_incomplete(_snap(very_old=True)) is None


def test_comparison_shows_the_marks():
    lines, rows = HIS.diff(_snap(), _snap(["roads"], ["roads"]), HIS.MATCH_FT)
    assert "TM 11 Low -> Low - INCOMPLETE (roads) (LIJ" in lines[0], lines[0]
    assert "ND Low -> Low - INCOMPLETE (roads)," in lines[0], lines[0]
    got = {r[0]: r[1:4] for r in rows}
    assert got == {"ND not evaluated": ["dam", "-", "roads"],
                   "TM 11 not evaluated": ["dam", "-", "roads"]}, rows


def test_old_snapshot_gives_no_false_change():
    for before in (_snap(["roads"], ["roads"], old=True), _snap(very_old=True),
                   _snap(["roads"], ["roads"])):
        lines, rows = HIS.diff(before, _snap(["roads"], ["roads"]), HIS.MATCH_FT)
        assert rows == [], rows
        assert "No differences." in "\n".join(lines), lines
    # and a complete pair reads as before
    lines, rows = HIS.diff(_snap(old=True), _snap(), HIS.MATCH_FT)
    assert rows == [] and "ND Low -> Low, TM 11 Low -> Low (LIJ 0.0 -> 0.0)" in lines[0], lines


def test_old_snapshot_loads():
    dam = _dam(_snap(["roads"], old=True))
    try:
        s = HIS.read_snapshot(os.path.join(dam, OUTPUT_FOLDER_NAME, SUBDIR_QA))
        assert s is not None and s["tm11"] == "Low"
        row = PF.dam_row(dam)
        assert row["TM11_Class"] == "Low" and "INCOMPLETE (roads)" in row["Notes"], row
    finally:
        shutil.rmtree(os.path.dirname(dam), ignore_errors=True)


SUMMARY = ("Hazard v3.0.0\n"
           "ND HAZARD CLASSIFICATION (screening): LOW  |  2 borderline; INCOMPLETE (structures "
           "(1 could not be evaluated), railroads); verify (x)\n"
           "  - LOW - r\n"
           "ACER TM 11 CLASSIFICATION: LOW  (lives in jeopardy = 0.0){}\n"
           "  Basis: b\n")


def test_portfolio_reads_the_marked_line():
    mark = "  |  INCOMPLETE (structures (1 could not be evaluated))"
    f = PF.summary_facts(PF.parse_summary(SUMMARY.format(mark)))
    assert f["tm11"] == "Low" and f["lij"] == 0.0, f
    assert f["tm11_incomplete"] == ["structures (1 could not be evaluated)"], f
    assert f["incomplete"] == ["structures (1 could not be evaluated)", "railroads"], f
    f = PF.summary_facts(PF.parse_summary(SUMMARY.format("")))     # a summary as before
    assert f["tm11"] == "Low" and f["lij"] == 0.0 and f["tm11_incomplete"] is None, f


def test_submittal_letter_says_it():
    dam = _dam(_snap(["structures", "railroads"], ["structures"]))
    try:
        res = SUB.read_result(os.path.join(dam, OUTPUT_FOLDER_NAME))
        assert res["tm11"] == "Low" and res["tm11_incomplete"] == ["structures"], res
        text = SUB.cover_letter(res, "MyDam", [])
        text = text if isinstance(text, str) else "\n".join(text)
        assert "LOW - INCOMPLETE (structures, railroads)" in text, text
        assert "LOW - INCOMPLETE (structures)" in text, text
    finally:
        shutil.rmtree(os.path.dirname(dam), ignore_errors=True)


def test_watch_message_says_it():
    row = W.summarise("MyDam", "f", _snap(), _snap(["roads"], ["roads"]))
    assert row["TM11_Now"] == "Low", row                       # the column stays the bare word
    assert "this run: ND INCOMPLETE (roads), TM 11 INCOMPLETE (roads)" in row["Message"], row
    assert "INCOMPLETE" not in W.summarise("MyDam", "f", _snap(), _snap())["Message"]


def _run():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        try:
            t()
            print("PASS {}".format(t.__name__))
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print("FAIL {}: {}".format(t.__name__, e))
            traceback.print_exc()
    print("\n{} passed, {} failed".format(len(tests) - failed, failed))
    return failed


if __name__ == "__main__":
    sys.exit(1 if _run() else 0)
