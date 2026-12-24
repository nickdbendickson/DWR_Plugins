# -*- coding: utf-8 -*-
"""The judgment items "The class rests on ... (without them Low)" compare FINAL classes: a sole-
access cut-off (5.2.1.2) or a lifeline facility (5.2.2) that holds the ND class at Medium holds
it without the lone 911 points, or on another velocity basis, too. A class that really drops is
still reported in the same words. Covers classification.lone_point_judgment,
velocity_hinge_judgment (with nd["velocity_hinge"]) and ms_rule_judgment. Nothing passed in is
changed. Synthetic records only.

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Hazard/tests/test_class_rests_final.py
"""
import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import QgsApplication  # noqa: E402
_app = QgsApplication.instance() or QgsApplication([], True)
_app.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/home/box/miniforge3/envs/qgis334"), True)
_app.initQgis()

from DamSafety_Hazard import classification as CL  # noqa: E402
from DamSafety_Hazard import dvchart as DVC  # noqa: E402
from DamSafety_Hazard import facilities as FAC  # noqa: E402
from DamSafety_Hazard import structures as ST  # noqa: E402
from DamSafety_Hazard.constants import CLASS_HIGH, CLASS_JUDGMENT, CLASS_LOW  # noqa: E402

HOUSE = ST.TYPE_HOUSE


def _rec(sid, outcome=ST.OUT_JUDGMENT, zone=CLASS_JUDGMENT, **kw):
    r = {"id": sid, "habitable": "Yes", "acer_type": HOUSE, "persons": 3, "zone": zone,
         "outcome": outcome, "max_depth": 3.0, "max_vel": 1.0, "margin_judg": -1.0,
         "margin_high": 1.0, "footprint": False, "area_ft2": None,
         "sources": [{"family": "NDGISHUB", "addr_text": "1 FAR RD", "texts": []}]}
    r.update(kw)
    return r


def _lone(sid=1, **kw):
    return _rec(sid, lone_address=True, **kw)


def _cut_off(sid=50):
    """A dry house that loses its only road."""
    return _rec(sid, outcome=ST.OUT_DRY, zone=None, cut_off=True, max_depth=None)


def _hinge(sid=1):
    """0.05 ft deep, judgment zone at its peak velocity only: below the consequence depth on
    any other basis, so without the velocity it counts for nothing."""
    t = {"zone": CLASS_JUDGMENT, "zone_p95": CLASS_LOW, "zone_dep": CLASS_LOW, "has_vel": True,
         "margin_high": 1.0, "margin_judg": -0.1, "loc": None}
    r = _rec(sid, max_depth=0.05, max_vel=60.0, vel_p95=1.0,
             _types={ST.TYPE_HOUSE: t, ST.TYPE_MOBILE: dict(t)})
    ST.apply_type(r)
    assert r["vel_hinge"] and r["outcome"] == ST.OUT_JUDGMENT, r
    assert ST.velocity_view(r, ST.VEL_DEPTH)["outcome"] == ST.OUT_TRACE
    return r


def _lifeline():
    """(res) with one flooded hospital."""
    return {"facility_records": [{"id": "F1", "kind": FAC.KIND_LIFELINE, "name": "Hospital",
                                  "category": "Hospital", "lifeline": True}],
            "fac_eval": {"F1": {"depth": 2.0}}, "lifelines_evaluated": True}


def _run(structs, res=None, cfg=None, view=None, **kw):
    """The class as the pipeline makes it: (nd, tm11, res, cfg)."""
    res, cfg = res if res is not None else {}, cfg if cfg is not None else {}
    nd = CL.classify_nd(structs, [], [], **kw)
    tm = CL.classify_tm11(structs, [])
    CL.extra_criteria(nd, structs if view is None else view, res, cfg)
    return nd, tm, res, cfg


# the cases that hold the class at Medium whatever the points / the velocity do
def _held(first):
    return (([first, _cut_off()], {}), ([first], _lifeline()))


def test_lone_points_do_not_carry_a_held_class():
    for structs, res in _held(_lone()):
        nd, tm, res, cfg = _run(structs, res)
        assert nd["cls"] == "Medium"
        msg = CL.lone_point_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
        assert "ND Medium (without them" not in msg, msg
        assert "TM 11 Significant (without them Low, LIJ 0.0)" in msg, msg      # that one does


def test_lone_points_true_drop_word_for_word():
    structs = [_lone()]
    nd, tm, res, cfg = _run(structs + [_rec(2, outcome=ST.OUT_DRY, zone=None)])
    structs.append(_rec(2, outcome=ST.OUT_DRY, zone=None))
    msg = CL.lone_point_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
    assert msg == (
        "The class rests on 1 911 address point(s) with no building (H1 default - counted "
        "habitable by the ND site address rule): ND Medium (without them Low) and TM 11 "
        "Significant (without them Low, LIJ 0.0) - structure 1 (1 FAR RD, {}, 3.0 ft); confirm "
        "on imagery that these are dwellings".format(ST.OUT_JUDGMENT)), msg
    # High that would be Medium: reported with a cut-off house that holds only Medium
    structs = [_lone(outcome=ST.OUT_PROBABLE, zone=CLASS_HIGH), _cut_off()]
    nd, tm, res, cfg = _run(structs)
    assert "ND High (without them Medium)" in CL.lone_point_judgment(
        nd, tm, structs, [], [], res=res, cfg=cfg)
    # with the raise switched off (access_as_medium) the cut-off holds nothing
    structs = [_lone(), _cut_off()]
    nd, tm, res, cfg = _run(structs, cfg={"access_as_medium": False})
    assert "ND Medium (without them Low)" in CL.lone_point_judgment(
        nd, tm, structs, [], [], res=res, cfg=cfg)


def test_a_cut_off_lone_point_does_not_hide_the_drop():
    """The cut-off that holds the class is itself a dry 911 point with no building: the class
    rests on 911 points alone, and the message names both."""
    dry = _lone(2, outcome=ST.OUT_DRY, zone=None, cut_off=True, max_depth=None)
    for wet in (_lone(1), _lone(1, outcome=ST.OUT_ECONOMIC, zone=CLASS_LOW, max_depth=1.0)):
        structs = [wet, dry, _rec(3, outcome=ST.OUT_DRY, zone=None)]
        nd, tm, res, cfg = _run(structs)
        assert nd["cls"] == "Medium"
        msg = CL.lone_point_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
        assert "rests on 2 911 address point(s)" in msg, msg
        assert "ND Medium (without them Low)" in msg, msg
        assert "structure 2 (1 FAR RD, dry, loses all mapped road access)" in msg, msg
        # a cut-off house with a building holds the class without any of them
        structs = [wet, dry, _cut_off()]
        nd, tm, res, cfg = _run(structs)
        msg = CL.lone_point_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
        assert "ND Medium (without them" not in msg and "structure 2" not in msg, msg


def test_a_caller_without_res_and_cfg_works_as_before():
    structs = [_lone(), _rec(2, outcome=ST.OUT_DRY, zone=None)]
    nd, tm, _res, _cfg = _run(structs)
    assert "ND Medium (without them Low)" in CL.lone_point_judgment(nd, tm, structs, [], [])


def test_velocity_does_not_carry_a_held_class():
    for structs, res in _held(_hinge()):
        nd, tm, res, cfg = _run(structs, res)
        assert nd["cls"] == "Medium"
        msg = CL.velocity_hinge_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
        assert "ND LOW" not in msg, msg
        for key in (CL.VEL_KEY_P95, CL.VEL_KEY_DEPTH):
            assert nd["velocity_hinge"][key]["nd"] == "Medium", nd["velocity_hinge"]
            assert nd["velocity_hinge"][key]["nd_lower"] is False, nd["velocity_hinge"]
        assert nd["velocity_hinge"]["rests"] is True                    # the TM 11 class does
        assert tm["cls"] == "Significant" and "TM 11 Low" in msg, msg


def test_velocity_rests_false_when_nothing_drops():
    # TM 11 without the judgment zone is Low on every basis; ND is held by the cut-off alone
    structs = [_hinge(), _cut_off()]
    nd, _tm, res, cfg = _run(structs)
    tm = CL.classify_tm11(structs, [], judgment_as_probable=False)
    assert (nd["cls"], tm["cls"]) == ("Medium", "Low")
    msg = CL.velocity_hinge_judgment(nd, tm, structs, [], [], res=res, cfg=cfg,
                                     tm11_judgment=False)
    assert nd["velocity_hinge"]["rests"] is False, msg
    assert "the ND and TM 11 classes are the same" in msg, msg


def test_velocity_true_drop_is_reported():
    structs = [_hinge(), _rec(2, outcome=ST.OUT_DRY, zone=None)]
    nd, tm, res, cfg = _run(structs)
    msg = CL.velocity_hinge_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
    assert msg.startswith(
        "The class rests on velocity: ND MEDIUM / TM 11 Significant as run (peak velocity at "
        "each structure); with the 95th-percentile velocity of each structure's cells: ND LOW / "
        "TM 11 Low; with depth alone (velocity 0): ND LOW / TM 11 Low. 1 structure(s)"), msg
    for key in (CL.VEL_KEY_P95, CL.VEL_KEY_DEPTH):
        assert nd["velocity_hinge"][key] == {"nd": "Low", "tm11": "Low", "nd_lower": True,
                                             "tm11_differs": True}, nd["velocity_hinge"]


def test_ms_rule_compares_final_with_final():
    drop = _rec(1, habitable="Unverified", lone_address=True,
                ms_dropped={"upd": "2020-01-01", "img": "2021-01-01", "basis": "NAIP"})
    real = ST.ms_rule_counted_copy
    try:
        # the copy still counts for nothing (a second record of a counted site)
        ST.ms_rule_counted_copy = lambda r: dict(r, habitable="Yes", dwelling_extra=True)
        for structs, res in _held(drop):
            nd, tm, res, cfg = _run(structs, res)
            assert nd["cls"] == "Medium"
            msg = CL.ms_rule_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
            assert "Counted, they would give ND Medium / TM 11 " in msg, msg
            assert "now ND Medium / TM 11 " in msg, msg
        # and a point that does change the class says so
        ST.ms_rule_counted_copy = lambda r: dict(r, habitable="Yes", zone=CLASS_HIGH,
                                                 outcome=ST.OUT_PROBABLE)
        structs = [drop, _cut_off()]
        nd, tm, res, cfg = _run(structs)
        msg = CL.ms_rule_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
        assert "they would give ND High / TM 11 Significant (LIJ 3.0); now ND Medium" in msg, msg
    finally:
        ST.ms_rule_counted_copy = real


def test_nothing_passed_in_is_changed():
    structs = [_lone(1), _hinge(2), _cut_off(), _rec(
        4, habitable="Unverified", lone_address=True,
        ms_dropped={"upd": "2020-01-01", "img": "2021-01-01", "basis": "NAIP"})]
    nd, tm, res, cfg = _run(structs, _lifeline(), {"near_ft": 0.5, "borderline_higher": False})
    before = copy.deepcopy((structs, res, cfg, nd["cls"], tm["cls"], tm["lij"], nd["reasons"]))
    CL.lone_point_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
    CL.ms_rule_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
    CL.velocity_hinge_judgment(nd, tm, structs, [], [], res=res, cfg=cfg)
    CL.nd_class_without_judgment(structs, [], [], res, cfg)
    assert (structs, res, cfg, nd["cls"], tm["cls"], tm["lij"], nd["reasons"]) == before


def test_reviewed_habitability_rule_gives_no_false_message():
    """habitable_rule 'reviewed': the class counts the reviewed records while the two lone-point
    checks are given the records before the rule. House 2 (no 911 point) counts only by the
    engineer's review, and it holds both classes."""
    cfg = {"habitable_rule": DVC.RULE_REVIEWED}
    view = [_lone(1), _rec(2, habitable="Unverified", persons=3, reviewed="yes",
                           reviewed_habitable="yes",
                           sources=[{"family": "MS", "addr_text": ""}])]
    ruled = DVC.structs_for_rule(view, DVC.RULE_REVIEWED)
    assert [r["habitable"] for r in ruled] == ["Yes", "Yes"], ruled
    nd, tm, res, cfg = _run(ruled, {}, cfg, view=view)
    assert (nd["cls"], tm["cls"]) == ("Medium", "Significant")
    msg = CL.lone_point_judgment(nd, tm, view, [], [], res=res, cfg=cfg)
    assert "The class rests on" not in msg and "the class is the same without them" in msg, msg
    assert view[1]["habitable"] == "Unverified"                 # the records are not changed


def test_reviewed_rule_velocity_and_300_ft():
    """The same rule in the other two checks: the cut-offs are read in the records before the
    rule (view), and the 300 ft check counts what the rule counts."""
    cfg = {"habitable_rule": DVC.RULE_REVIEWED}
    view = [_hinge(1), dict(_cut_off(2), reviewed_habitable="no")]
    ruled = DVC.structs_for_rule(view, DVC.RULE_REVIEWED)
    assert [r["habitable"] for r in ruled] == ["Yes", "No"], ruled
    nd, tm, res, cfg = _run(ruled, {}, cfg, view=view)
    assert nd["cls"] == "Medium"
    msg = CL.velocity_hinge_judgment(nd, tm, ruled, [], [], res=res, cfg=cfg, view=view)
    assert msg and "ND LOW" not in msg, msg
    view = [_rec(1, habitable="Unverified", lone_address=True,
                 ms_dropped={"upd": "2020-01-01", "img": "2021-01-01", "basis": "NAIP"}),
            _rec(2, habitable="Unverified", reviewed_habitable="yes",
                 sources=[{"family": "MS", "addr_text": ""}])]
    want = DVC.structs_for_rule([ST.ms_rule_counted_copy(view[0]), view[1]], DVC.RULE_REVIEWED)
    lij = CL.classify_tm11(want, [])["lij"]
    assert lij >= 3.0, want                                     # the reviewed house counts
    nd, tm, res, cfg = _run(DVC.structs_for_rule(view, DVC.RULE_REVIEWED), {}, cfg, view=view)
    msg = CL.ms_rule_judgment(nd, tm, view, [], [], res=res, cfg=cfg)
    assert "they would give ND Medium / TM 11 Significant (LIJ {:.1f})".format(lij) in msg, msg


def _main():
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
    rc = 1 if _main() else 0
    sys.stdout.flush()
    os._exit(rc)
