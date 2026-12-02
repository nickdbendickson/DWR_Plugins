"""Hazard 2.21.1 (DWR-4031 review): the summary's "Without judgment-zone items" line
gives the ND class as well as TM 11's, and the 5.3(f) borderline rule is cited only
when the borderline count is above 0. 2.22.1: only borderline structures that were
actually moved to the higher class count for the 5.3(f) citation (DWR-2801 house 4026,
QA re-test of #241). The judgment-zone house is Struct_ID 9953 in the DWR-4031 toe-run
folder (the review notes called it 16775; Struct_IDs differ by footprint set).
Synthetic structures, no rasters.

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Hazard/tests/test_summary_judgment_4031.py
"""
import copy
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import (  # noqa: E402
    QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsGeometry,
    QgsPointXY,
)
_app = QgsApplication.instance() or QgsApplication([], True)
_app.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/home/box/miniforge3/envs/qgis334"), True)
_app.initQgis()

from DamSafety_Hazard import classification as CL  # noqa: E402
from DamSafety_Hazard import facilities as FAC  # noqa: E402
from DamSafety_Hazard import facility_review as FR  # noqa: E402
from DamSafety_Hazard import formfill as FF  # noqa: E402
from DamSafety_Hazard.constants import CLASS_JUDGMENT, ND_HIGH, ND_MEDIUM  # noqa: E402
from DamSafety_Hazard.structures import OUT_JUDGMENT, OUT_ECONOMIC, OUT_DRY  # noqa: E402

HOUSE = "House on foundation"


def _structs(near=None):
    """Like DWR-4031: one judgment-zone house 0.053 ft past the ACER line (Struct_ID 9953
    in the toe-run folder, 2.111 ft at 6.95 ft/s), one more wet house (5.2.2) and one dry
    house cut off (5.2.1.2)."""
    # max_vel / margin_high are set because the DWR-4031 toe-run had a velocity raster (the house
    # is "2.111 ft at 6.95 ft/s" and its ACER margin is velocity-derived); a real with-velocity
    # run populates both. Without them the M11 no-Vmax relabel (classification.extra_criteria)
    # would treat this scenario as velocity-0 and the 5.3(f) row would read "not evaluated".
    j = {"id": 9953, "habitable": "Yes", "acer_type": HOUSE, "persons": 3,
         "zone": CLASS_JUDGMENT, "outcome": OUT_JUDGMENT, "margin_judg": -0.053,
         "margin_high": 3.86, "max_vel": 6.95, "damage_usd": 60000.0, "max_depth": 2.11}
    if near:
        j["near"] = near
    e = {"id": 2, "habitable": "Yes", "acer_type": HOUSE, "persons": 3, "zone": 3,
         "outcome": OUT_ECONOMIC, "margin_high": 5.17, "max_vel": 1.5,
         "damage_usd": 43090.0, "max_depth": 0.8}
    c = {"id": 7937, "habitable": "Yes", "acer_type": HOUSE, "persons": 3, "zone": None,
         "outcome": OUT_DRY, "cut_off": True}
    return [j, e, c]


def _classify(structs, cfg=None):
    nd = CL.classify_nd(structs, [], [], judgment_as_probable=True)
    tm = CL.classify_tm11(structs, [], judgment_as_probable=True)
    CL.extra_criteria(nd, structs, {}, dict(cfg or {}))
    return nd, tm


def _text(nd):
    return "\n".join(nd["reasons"] + nd["judgment"])


def test_no_borderline_no_5_3f():
    structs = _structs()
    nd, tm = _classify(structs)
    assert nd["cls"] == ND_HIGH and nd.get("provisional"), nd
    row = [c for c in nd["criteria"] if c["section"] == "5.3(f)"][0]
    assert row["found"] == "0" and row["result"] == "not met", row
    assert "5.3(f)" not in _text(nd), _text(nd)
    assert "judgment zone is counted as probable loss of life" in nd["reasons"][0]
    assert "(conservative judgment-zone setting)" in _text(nd)
    print("ok no borderline -> no 5.3(f) citation")


def test_borderline_cites_5_3f():
    # 2.22.1: cited only when the borderline structure was moved up (setting on)
    nd, _tm = _classify(_structs(near="High"), {"borderline_higher": True})
    row = [c for c in nd["criteria"] if c["section"] == "5.3(f)"][0]
    assert row["found"] == "1" and row["result"] == "counted higher", row
    assert nd["borderline_moved"] == 1
    t = _text(nd)
    assert "borderline goes to the higher class, 5.3(f): 1 borderline structure(s)" in t, t
    assert "(conservative judgment-zone setting; borderline rule 5.3(f))" in t, t
    print("ok borderline moved up -> 5.3(f) cited")


def test_borderline_not_moved_no_5_3f():
    """2.22.1 (DWR-2801 house 4026): a house 0.12 ft below the judgment line stays in
    the low zone (borderline setting off) - it is listed in the 5.3(f) row but did not
    change the class, so the old-option HIGH must not cite 5.3(f) or count it."""
    structs = _structs()
    structs.append({"id": 4026, "habitable": "Yes", "acer_type": HOUSE, "persons": 3,
                    "zone": 3, "outcome": OUT_ECONOMIC, "near": "Judgment",
                    "margin_judg": 0.12, "damage_usd": 20000.0, "max_depth": 1.2})
    nd, _tm = _classify(structs, {"borderline_higher": False})
    assert nd["cls"] == ND_HIGH and nd.get("provisional"), nd
    row = [c for c in nd["criteria"] if c["section"] == "5.3(f)"][0]
    assert row["found"] == "1" and row["result"] == "Judgment", row    # still listed
    assert nd["borderline_moved"] == 0
    reasons = "\n".join(nd["reasons"])
    assert "5.3(f)" not in reasons, reasons
    assert "borderline structure(s)" not in _text(nd), _text(nd)
    assert "the judgment zone is counted as probable loss of life" in reasons, reasons
    print("ok borderline not moved up (4026) -> no 5.3(f) citation or count")


def test_nd_without_judgment_is_medium():
    structs = _structs()
    before = copy.deepcopy(structs)
    ndw = CL.nd_class_without_judgment(structs, [], [], {}, {})
    assert ndw == ND_MEDIUM, ndw
    assert structs == before                        # nothing passed in is changed
    nd, tm = _classify(structs)
    assert str(tm["cls_without_judgment"]).lower() == "low", tm
    nd["cls_without_judgment"] = ndw
    L = CL.summary_lines(nd, tm, structs, [], [], "D4031", [], False)
    line = [x for x in L if x.strip().startswith("Without judgment-zone items:")]
    assert line == ["  Without judgment-zone items: {} (TM 11 Table 1); ND class: MEDIUM".format(
        tm["cls_without_judgment"])], line
    # without the helper's value (older callers) only the TM 11 class, labelled
    nd2 = dict(nd)
    nd2.pop("cls_without_judgment")
    assert CL.without_judgment_text(nd2, tm) == "{} (TM 11 Table 1)".format(
        tm["cls_without_judgment"])
    # no judgment zone at all: the ND class is the class
    assert CL.nd_class_without_judgment(structs[1:], [], [], {}, {}) == ND_MEDIUM
    print("ok ND without judgment-zone items = Medium, TM 11 = Low, both labelled")
    return L


def test_formfill_reads_both(lines):
    d = tempfile.mkdtemp(prefix="hz4031_")
    try:
        with open(os.path.join(d, "Hazard_Classification_Summary.txt"), "w") as f:
            f.write("\n".join(lines) + "\n")
        v = FF.available_values(d)
        assert v["TM11_WITHOUT_JUDGMENT"].lower() == "low", v["TM11_WITHOUT_JUDGMENT"]
        assert v["ND_WITHOUT_JUDGMENT"] == "Medium", v["ND_WITHOUT_JUDGMENT"]
        with open(os.path.join(d, "Hazard_Classification_Summary.txt"), "w") as f:
            f.write("\n".join(x.replace(" (TM 11 Table 1); ND class: MEDIUM", "")
                              for x in lines) + "\n")     # a 2.21.0 summary
        v = FF.available_values(d)
        assert v["TM11_WITHOUT_JUDGMENT"].lower() == "low" and v["ND_WITHOUT_JUDGMENT"] is None
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("ok formfill: TM11_WITHOUT_JUDGMENT and ND_WITHOUT_JUDGMENT")


def _nd():
    return {"cls": "Low", "judgment": [], "criteria": [], "reasons": [], "struct_items": 0}


def test_dismissed_dam_drops_from_5_3c():
    """Feature 1 (desk hookup): a dismissed, wet dam in series must drop out of
    the ND REG 5.3(c) dams-in-series count and judgment, exactly as the subject
    dam does - the flag funnels through facilities.flooded()."""
    recs = [{"kind": FAC.KIND_DAM, "id": 1, "nid": "ND00001", "name": "Upstream A",
             "hazard": "High"},
            {"kind": FAC.KIND_DAM, "id": 2, "nid": "ND00002", "name": "Upstream B",
             "hazard": "Significant"}]
    ev = {1: {"depth": 3.0}, 2: {"depth": 2.0}}
    base = {"facility_records": recs, "fac_eval": ev, "dams_evaluated": True}

    nd = _nd()
    CL.facility_criteria(nd, base, {})
    row = [c for c in nd["criteria"] if c["section"] == "5.3(c)"][0]
    assert row["found"].startswith("2 "), row                 # both counted before dismissal
    assert any("other dam(s) in the inundated area" in j for j in nd["judgment"])

    # the desk dismissed Upstream B; mark_dismissed_dams mirrors the subject flag
    n = FAC.mark_dismissed_dams(recs, {"ND00002"})
    assert n == 1 and recs[1].get("dismissed")
    nd2 = _nd()
    CL.facility_criteria(nd2, dict(base), {})
    row2 = [c for c in nd2["criteria"] if c["section"] == "5.3(c)"][0]
    assert row2["found"].startswith("1 "), row2               # dismissed dam no longer counted
    joined = "\n".join(nd2["judgment"])
    assert "Upstream B" not in joined, joined                 # dropped from the judgment list
    assert "1 other dam(s) in the inundated area" in joined, joined
    print("ok dismissed wet dam drops from the 5.3(c) count and judgment")


def test_washed_out_distinct_judgment_no_class_change():
    """Feature 2 (Option 1 only): 'Overtopped: washed out' is a distinct state.
    apply_facility_decisions sets washed_out/overtopped; classification adds a
    distinct washed-out judgment line and does NOT change the class."""
    acrs = QgsCoordinateReferenceSystem("EPSG:32614")
    ctx = QgsCoordinateTransformContext()
    x, y = 500000.0, 5000000.0
    rec = {"kind": FAC.KIND_CROSSING, "id": 1, "name": "Bridge 1", "category": "Road bridge",
           "struct_no": "X1", "crosses": "Creek", "adt": 1000, "source": "NBI",
           "geom": QgsGeometry.fromPointXY(QgsPointXY(x, y))}
    res = {"roads": [], "rails": [], "facility_records": [rec]}

    store = FR.FacilityReviewStore(os.path.join(tempfile.gettempdir(), "no_such_review.csv"))
    store.rows.append({"Kind": "Crossing", "Name": "Bridge 1",
                       "Decision": FR.DEC_OVERTOPPED_WASHED, "Value": "", "Note": "",
                       "X": "{:.3f}".format(x), "Y": "{:.3f}".format(y),
                       "CRS": acrs.authid()})
    summary, _lines = FR.apply_facility_decisions(res, store, acrs, ctx)
    assert summary["counts"].get("crossing_washed") == 1, summary["counts"]
    new = res["facility_records"][0]
    assert new.get("washed_out") == "Yes" and new.get("overtopped") == "Yes", new

    nd = _nd()
    res["fac_eval"] = {1: {"depth": 2.0}}
    res["crossings_evaluated"] = True
    CL.facility_criteria(nd, res, {})
    assert nd["cls"] == "Low", nd["cls"]                      # Option 1: NO class change
    washed = [j for j in nd["judgment"] if "confirmed washed out" in j]
    overt = [j for j in nd["judgment"] if "overtopped or washed" in j]
    assert len(washed) == 1, nd["judgment"]                  # the distinct washed-out line
    assert len(overt) == 1, nd["judgment"]                   # separate from the general line
    print("ok washed-out crossing -> distinct judgment line, no class change")


def test_washed_decision_code_and_backcompat():
    """'Overtopped: washed out' and its shorthands map to the washed decision;
    old 'Overtopped: yes' files still read as plain overtopped (no regression)."""
    assert FR.decision_code("Overtopped: washed out") == FR.DEC_OVERTOPPED_WASHED
    assert FR.decision_code("washed out") == FR.DEC_OVERTOPPED_WASHED
    assert FR.decision_code("washed") == FR.DEC_OVERTOPPED_WASHED
    assert FR.decision_code("Overtopped: yes") == FR.DEC_OVERTOPPED_YES
    assert FR.decision_code("Overtopped: no") == FR.DEC_OVERTOPPED_NO
    assert FR.DEC_OVERTOPPED_WASHED in FR.ALLOWED[FR.KIND_CROSSING]
    print("ok washed-out decision code + Overtopped: yes back-compat")


if __name__ == "__main__":
    test_dismissed_dam_drops_from_5_3c()
    test_washed_out_distinct_judgment_no_class_change()
    test_washed_decision_code_and_backcompat()
    test_no_borderline_no_5_3f()
    test_borderline_cites_5_3f()
    test_borderline_not_moved_no_5_3f()
    L = test_nd_without_judgment_is_medium()
    test_formfill_reads_both(L)
    print("all ok")
