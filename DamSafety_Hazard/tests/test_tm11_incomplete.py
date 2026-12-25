# -*- coding: utf-8 -*-
"""A TM 11 class made without the structure or the road layer, or with structures whose
evaluation failed, is a minimum: classify_tm11 says so ("incomplete" and a note) and the
summary, the report, the scenario table, the sensitivity table and the form fill show it. The
class, the lives in jeopardy and every existing key keep their values, and the summary of a
fully evaluated run is unchanged. Synthetic structures only.

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Hazard/tests/test_tm11_incomplete.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import QgsApplication, QgsCoordinateTransformContext  # noqa: E402
_app = QgsApplication.instance() or QgsApplication([], True)
_app.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/home/box/miniforge3/envs/qgis334"), True)
_app.initQgis()

from DamSafety_Hazard import classification as CL  # noqa: E402
from DamSafety_Hazard import ensemble as EN  # noqa: E402
from DamSafety_Hazard import formfill as FF  # noqa: E402
from DamSafety_Hazard import portfolio as PF  # noqa: E402
from DamSafety_Hazard import processing_provider as PP  # noqa: E402
from DamSafety_Hazard import scenarios as SC  # noqa: E402
from DamSafety_Hazard import sensitivity as SE  # noqa: E402
from DamSafety_Hazard.constants import CLASS_HIGH  # noqa: E402
from DamSafety_Hazard.structures import OUT_FAILED, OUT_PROBABLE  # noqa: E402

HOUSE = "House on foundation"
HEAD = "ACER TM 11 CLASSIFICATION: "


def _house(sid=1, persons=3):
    return {"id": sid, "habitable": "Yes", "acer_type": HOUSE, "persons": persons,
            "max_depth": 6.0, "max_vel": 6.0, "margin_judg": -4.0, "margin_high": -2.0,
            "zone": CLASS_HIGH, "outcome": OUT_PROBABLE}


def _failed(sid=9):
    return {"id": sid, "habitable": "Yes", "acer_type": HOUSE, "persons": 3, "zone": None,
            "outcome": OUT_FAILED, "eval_failed": True}


def _road():
    return {"name": "Farm Rd", "road_class": "Local", "aadt": 100, "aadt_year": 2024,
            "nd_class": "Low", "nd_judgment": False, "nd_basis": "AADT < 500",
            "vehicle_zone": None, "bridge": False, "length_ft": 100.0, "persons": None}


def _both(structs, roads, structs_on=True, roads_on=True, rail_on=True, failed=0):
    nd = CL.classify_nd(structs, roads, [], structs_evaluated=structs_on,
                        roads_evaluated=roads_on, rail_evaluated=rail_on, structs_failed=failed)
    tm = CL.classify_tm11(structs, roads, structs_evaluated=structs_on,
                          roads_evaluated=roads_on, structs_failed=failed)
    return nd, tm


def _summary(nd, tm, structs, roads):
    return CL.summary_lines(nd, tm, structs, roads, [], "Dam", [], False)


def _head(lines):
    return [x for x in lines if x.startswith(HEAD)][0]


def _same_but_mark(structs, roads, tm):
    """Every key a plain call gives has the value it has there (the notes only gain one)."""
    plain = CL.classify_tm11(structs, roads)
    for k, v in plain.items():
        if k not in ("notes", "incomplete"):
            assert tm[k] == v, (k, tm[k], v)
    assert tm["notes"][1:] == plain["notes"], tm["notes"]


def test_empty_inventory():
    nd, tm = _both([], [], structs_on=False, roads_on=False, rail_on=False)
    assert tm["cls"] == "Low" and tm["lij"] == 0.0
    assert tm["incomplete"] == ["structures", "roads"], tm["incomplete"]      # no railroads
    _same_but_mark([], [], tm)
    note = tm["notes"][0]
    assert "INCOMPLETE (structures, roads)" in note and "are a minimum" in note, note
    lines = _summary(nd, tm, [], [])
    assert _head(lines) == HEAD + "LOW  (lives in jeopardy = 0.0)  |  INCOMPLETE (structures, " \
        "roads)", _head(lines)
    assert "  Note: " + note in lines


def test_one_road_and_no_structures():
    nd, tm = _both([], [_road()], structs_on=False)
    assert nd["cls"] == "Low" and tm["cls"] == "Low"
    assert tm["incomplete"] == ["structures"] == nd["incomplete"]
    assert _head(_summary(nd, tm, [], [_road()])).endswith("  |  INCOMPLETE (structures)")


def test_failed_structures():
    structs = [_failed()]
    for failed in (0, 1):                       # the records carry the marker themselves
        nd, tm = _both(structs, [], failed=failed)
        assert tm["incomplete"] == ["structures (1 could not be evaluated)"] == nd["incomplete"]
        assert "structures (1 could not be evaluated)" in _head(_summary(nd, tm, structs, []))


def test_roads_not_evaluated_and_high_class():
    structs = [_house(persons=9)]
    nd, tm = _both(structs, [], roads_on=False)
    assert tm["cls"] == "High" and tm["incomplete"] == ["roads"]
    _same_but_mark(structs, [], tm)
    assert _head(_summary(nd, tm, structs, [])) == \
        HEAD + "HIGH  (lives in jeopardy = 9.0)  |  INCOMPLETE (roads)"


def test_railroads_do_not_mark_tm11():
    nd, tm = _both([_house()], [], rail_on=False)
    assert nd["incomplete"] == ["railroads"] and tm["incomplete"] == []
    assert tm["notes"] == CL.classify_tm11([_house()], [])["notes"]


def test_fully_evaluated_text_is_unchanged():
    structs = [_house()]
    nd, tm = _both(structs, [_road()])
    lines = _summary(nd, tm, structs, [_road()])
    assert _head(lines) == HEAD + "SIGNIFICANT  (lives in jeopardy = 3.0)"
    old = dict(tm)
    old.pop("incomplete")                       # a result as before the field
    strip = [x for x in _summary(nd, old, structs, [_road()]) if "enerated" not in x]
    assert [x for x in lines if "enerated" not in x] == strip
    assert not any("INCOMPLETE" in x for x in lines), lines
    assert len(CL.tm11_rows(tm)) == len(CL.tm11_rows(old))


def test_portfolio_reads_the_written_summary():
    nd, tm = _both([], [_road()], structs_on=False)
    f = PF.summary_facts(PF.parse_summary("\n".join(_summary(nd, tm, [], [_road()]))))
    assert f["tm11"] == "Low" and f["lij"] == 0.0, f
    assert f["tm11_incomplete"] == ["structures"] == f["incomplete"], f


def test_report_rows_and_scenario_table():
    nd, tm = _both([], [], structs_on=False)
    rows = CL.tm11_rows(tm)
    assert any("INCOMPLETE (structures)" in r[0] for r in rows), rows
    assert ("Table 1: Low 0 / Significant 1 - 6 / High > 6", "LOW") in rows
    row = SC.comparison_rows({"PMF": {"nd": nd, "tm11": tm}})[0]
    assert row["TM 11 class"] == "Low - INCOMPLETE (structures)", row
    nd, tm = _both([_house()], [])
    row = SC.comparison_rows({"PMF": {"nd": nd, "tm11": tm}})[0]
    assert (row["ND class"], row["TM 11 class"]) == ("High", "Significant"), row


def test_summary_table_keeps_the_class_word():
    folder = tempfile.mkdtemp()
    try:
        nd, tm = _both([], [], structs_on=False)
        CL.write_summary(folder, ["x"], nd, tm, QgsCoordinateTransformContext())
        path = [os.path.join(b, f) for b, _d, fs in os.walk(folder) for f in fs
                if f.lower().endswith(".csv")][0]
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read()
        line = [x for x in text.splitlines() if "TM 11 classification (ACER" in x][0]
        assert line.rstrip('"').endswith("Low"), line
        assert "TM 11 not evaluated" in text and "INCOMPLETE (structures)" in text, text
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_sensitivity_passes_the_flags():
    opts = {"judgment": False, "one_d": False, "tm11_judgment": True,
            "roads_evaluated": False, "rail_evaluated": True, "structs_evaluated": True,
            "structs_failed": 2, "incremental": False, "res": None, "cfg": {}}
    nd, tm = SE._classify([_house()], [], [], opts)
    want = ["roads", "structures (2 could not be evaluated)"]
    assert sorted(tm["incomplete"]) == want and sorted(nd["incomplete"]) == want, tm


def test_ensemble_and_batch_messages():
    nd, tm = _both([], [], structs_on=False)
    got = EN.extract_result({"nd": nd, "tm11": tm})
    assert got["tm11"] == "Low" and got["tm11_incomplete"] == ["structures"], got
    assert "1 of 1 classified run(s) are a minimum: ND INCOMPLETE (structures), TM 11 " \
        "INCOMPLETE (structures)" in EN._incomplete_note([got])
    assert EN._incomplete_note([{"nd": "Low", "tm11": "Low"}]) == ""
    row = dict.fromkeys(PP.BATCH_FIELDS, "")
    PP._classified(row, "Low", "Low", 0.0, ["r"], 0, None, False,
                   incomplete=nd["incomplete"], tm11_incomplete=tm["incomplete"])
    assert row["TM11_Class"] == "Low", row
    assert row["Message"] == "ND INCOMPLETE (structures), TM 11 INCOMPLETE (structures)", row
    PP._classified(row, "Low", "Low", 0.0, ["r"], 0, None, False)
    assert row["Message"] == "", row


def test_form_fill_marks_the_class():
    folder = tempfile.mkdtemp()
    try:
        for on, want in ((False, "Low - INCOMPLETE (structures)"), (True, "Low")):
            nd, tm = _both([], [], structs_on=on)
            with open(os.path.join(folder, "Hazard_Classification_Summary.txt"), "w",
                      encoding="utf-8") as fh:
                fh.write("\n".join(_summary(nd, tm, [], [])))
            assert FF.available_values(folder)["TM11_CLASS"] == want
    finally:
        shutil.rmtree(folder, ignore_errors=True)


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
    rc = 1 if _run() else 0
    sys.stdout.flush()
    os._exit(rc)
