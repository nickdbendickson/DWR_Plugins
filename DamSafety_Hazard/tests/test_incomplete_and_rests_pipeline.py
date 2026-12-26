# -*- coding: utf-8 -*-
"""Whole classification runs, offline on the self-test rasters, for the two messages the other
tests check on the functions alone:

1. a run without a structure layer: the ACER TM 11 class carries its INCOMPLETE mark in the
   summary, the report, the result rows, the run log, the snapshot and the sensitivity table;
2. a run whose ND class is held at Medium by a sole-access cut-off: no "without them Low" for a
   flooded 911 point with no building, and the three "class rests on" checks get the results,
   the settings and the records of the run.

And the dams-in-series row, where the mark stands beside the explanation, not in its place, and
the ensemble's reference run, which is not "the same" when it evaluated other layers.

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Hazard/tests/test_incomplete_and_rests_pipeline.py
"""
import glob
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsFeature,  # noqa: E402
                       QgsField)
_app = QgsApplication.instance() or QgsApplication([], True)
_app.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/home/box/miniforge3/envs/qgis334"), True)
_app.initQgis()

from DamSafety_Hazard import pipeline as PL, report as RP, selftest as T  # noqa: E402
from DamSafety_Hazard import ensemble as EN, history as HIS, series as SR  # noqa: E402
from DamSafety_Hazard.compat import FT_INT, FT_STRING, WKB_POLYGON  # noqa: E402
from DamSafety_Hazard.helpers import create_memory_layer  # noqa: E402
from DamSafety_Hazard.scenarios import Scenario  # noqa: E402

FAILS = []
MARK = "INCOMPLETE (structures)"
CHECKS = ("lone_point_judgment", "ms_rule_judgment", "velocity_hinge_judgment")


def check(what, ok, got=""):
    print("{:4} {}{}".format("ok" if ok else "FAIL", what, "" if ok else "  -> {!r}".format(got)))
    if not ok:
        FAILS.append(what)


def _text(folder, name):
    got = glob.glob(os.path.join(folder, "**", name), recursive=True)
    if not got:
        return ""
    with open(got[0], encoding="utf-8-sig") as fh:
        return fh.read()


def _crs():
    return QgsCoordinateReferenceSystem("EPSG:{}".format(T.EPSG))


def _roads(rows):
    return T._line_layer("Roads", _crs(), [QgsField("NAME", FT_STRING), QgsField("AADT", FT_INT)],
                         rows)


def _run(tmp, name, **kw):
    """(result, output folder, log, the report's labels, the checks' arguments)."""
    dam = os.path.join(tmp, name)
    out = os.path.join(dam, "outputs")
    os.makedirs(out)
    paths, _layers = T._make_rasters(dam)
    cfg = dict({k: False for k in PL.DEFAULTS if k.startswith("download_")},
               output_folder=out, dam_folder=dam, dam_name=name, add_to_project=False,
               scenarios=[Scenario(n, paths["depth"], paths["vel"], paths["arr"])
                          for n in ("Breach A", "Breach B")],
               report_imagery=False, naip_flight_dates=False, naip_clips=False, eap=False,
               eap_travel=False, evac_routes=False, sensitivity=True, basemap_labels=False,
               osm_layer=None)
    cfg.update(kw)
    log, labels, seen = [], [], {}
    label, checks = RP._label, {n: getattr(PL, n) for n in CHECKS}

    def spy_label(layout, text, *a, **k):
        labels.append(str(text))
        return label(layout, text, *a, **k)

    def spy(n):
        def call(nd, tm11, structs, *a, **k):
            seen.setdefault(n, []).append(k)
            return checks[n](nd, tm11, structs, *a, **k)
        return call
    RP._label = spy_label
    for n in CHECKS:
        setattr(PL, n, spy(n))
    try:
        res = PL.run_classification(PL.config(**cfg), log=log.append)
    finally:
        RP._label = label
        for n in CHECKS:
            setattr(PL, n, checks[n])
    return res, out, "\n".join(str(x) for x in log), labels, seen


def incomplete_run(tmp):
    x, y = T.X0, T.Y0
    res, out, log, labels, _seen = _run(
        tmp, "NoStructures",
        road_layer=_roads([([(x + 5, y - 50), (x + 115, y - 50)], ("Farm Rd", 100))]))
    tm = res["tm11"]
    check("TM 11 says that structures were not evaluated", tm["incomplete"] == ["structures"],
          tm["incomplete"])
    head = [ln for ln in _text(out, "Hazard_Classification_Summary.txt").splitlines()
            if ln.startswith("ACER TM 11 CLASSIFICATION")]
    check("summary headline: class first, then the mark",
          len(head) == 1 and head[0].startswith(
              "ACER TM 11 CLASSIFICATION: {}  (".format(tm["cls"].upper()))
          and head[0].endswith(MARK), head)
    row = [r for r in res["result_items"] if r["item"].startswith("ACER TM 11")]
    check("result row", len(row) == 1 and row[0]["result"].endswith(MARK), row)
    check("run log: a warning", any("WARNING" in ln and "TM 11" in ln and MARK in ln
                                    for ln in log.splitlines()), log[-600:])
    top = [t for t in labels if "ACER TM 11:" in t]
    check("report headline", bool(top) and all(t.count(MARK) >= 1 and "INCOMPLETE (" in
                                               t.split("ACER TM 11:")[1] for t in top), top)
    snap = json.loads(_text(out, "Last_Run_Snapshot.json") or "{}")
    check("snapshot: bare class word and its own list",
          (snap.get("tm11"), snap.get("tm11_incomplete")) == (tm["cls"], ["structures"]),
          (snap.get("tm11"), snap.get("tm11_incomplete")))
    sens = _text(out, "Sensitivity.csv")
    check("sensitivity table", "TM 11 " + MARK in sens, sens[:600])


def held_run(tmp):
    """A dry house at the edge whose only road runs into the flood, and one flooded 911 point
    with no building."""
    x, y = T.X0, T.Y0
    house = create_memory_layer("Outlines", WKB_POLYGON, _crs(), [QgsField("building", FT_STRING)])
    f = QgsFeature(house.fields())
    f.setGeometry(T._square(x + 14, y - 4.5, x + 17, y - 1.5))
    f.setAttributes(["house"])
    house.dataProvider().addFeatures([f])
    pts = T._point_layer(
        "NDGISHUB_address_points", _crs(),
        [QgsField("Add_Number", FT_INT), QgsField("St_Name", FT_STRING),
         QgsField("Placement", FT_STRING), QgsField("Place_Type", FT_STRING)],
        [((x + 15.5, y - 3), (1, "DRY", "Structure", "Residence")),
         ((x + 60.5, y - 60.5), (2, "WET", "Structure", "Residence"))])
    res, _out, _log, _labels, seen = _run(
        tmp, "Held", osm_layer=house, point_sources=[("NDGISHUB", pts)],
        road_layer=_roads([([(x + 20, y - 6.5), (x + 20, y - 90)], ("Farm Rd", 100))]))
    nd = res["nd"]
    cut = [s for s in res["structs"] if s.get("cut_off") and not s.get("max_depth")]
    lone = [s for s in res["structs"] if s.get("lone_address")]
    check("the case: a cut-off house holds ND at Medium, one lone 911 point is flooded",
          nd["cls"] == "Medium" and len(cut) == 1 and not cut[0].get("lone_address")
          and len(lone) == 1 and (lone[0].get("max_depth") or 0) > 0,
          (nd["cls"], nd["reasons"], [(s["id"], s.get("lone_address"), s.get("cut_off"),
                                       s.get("outcome"), s.get("habitable"),
                                       s.get("access_note")) for s in res["structs"]]))
    said = [t for t in nd["judgment"] if "911 address point(s) with no" in t]
    check("the lone 911 point is reported", bool(said), nd["judgment"])
    check("but not as holding the ND class", not any("ND Medium (without them" in t
                                                     for t in said), said)
    for n in CHECKS:
        calls = seen.get(n) or []
        check("{} gets the results and the settings".format(n), bool(calls) and all(
            isinstance(k.get("res"), dict) and "roads" in k["res"] and k.get("cfg")
            for k in calls), [sorted(k) for k in calls])
    calls = seen.get("velocity_hinge_judgment") or [{}]
    check("velocity_hinge_judgment gets the records extra_criteria had",
          all(k.get("view") is not None for k in calls), [sorted(k) for k in calls])


def _house_and_its_address(house_at, address_at):
    """An NSI house (point) and a 911 point with no building of the same dwelling."""
    x, y = T.X0, T.Y0
    far = create_memory_layer("Outlines", WKB_POLYGON, _crs(), [QgsField("building", FT_STRING)])
    f = QgsFeature(far.fields())
    f.setGeometry(T._square(x + 4, y - 4, x + 5, y - 3))
    f.setAttributes(["shed"])
    far.dataProvider().addFeatures([f])
    nsi = T._point_layer("NSI", _crs(), [QgsField("fd_id", FT_INT), QgsField("occtype", FT_STRING),
                                         QgsField("val_struct", FT_INT)],
                         [((x + house_at[0], y - house_at[1]), (1, "RES1-1SNB", 100000))])
    pts = T._point_layer(
        "NDGISHUB_address_points", _crs(),
        [QgsField("Add_Number", FT_INT), QgsField("St_Name", FT_STRING),
         QgsField("Placement", FT_STRING), QgsField("Place_Type", FT_STRING)],
        [((x + address_at[0], y - address_at[1]), (77, "ELM", "Unknown", "Unknown"))])
    return dict(osm_layer=far, point_sources=[("NSI", nsi), ("NDGISHUB", pts)])


def hidden_address_run(tmp):
    """2.30.0: the house is dry and its 911 address is 7 ft deep in the high danger zone."""
    res, out, _log, _labels, _seen = _run(tmp, "Hidden",
                                          **_house_and_its_address((80.5, 0.5), (90.5, 20.5)))
    lone = [s for s in res["structs"] if s.get("lone_address")]
    host = [s for s in res["structs"] if any(q.get("nsi") for q in s["sources"])]
    check("the case: one dwelling, dry at the house, deep at its 911 point",
          len(lone) == 1 and len(host) == 1 and not host[0].get("max_depth")
          and (lone[0].get("dup_of") or [None])[0] == host[0]["id"]
          and lone[0].get("max_depth") == 7.0, [(s["id"], s.get("dup_of"), s.get("max_depth"))
                                                for s in res["structs"]])
    nd, tm = res["nd"], res["tm11"]
    check("it is counted once, where it floods",
          (nd["cls"], nd["counts"]["habitable_probable"], tm["lij"], tm["cls"])
          == ("High", 1, 3, "Significant"), (nd["cls"], nd["counts"], tm["lij"], tm["cls"]))
    row = [r for r in _text(out, "Habitable_Structures*.csv").splitlines()
           if "flooded worse" in r or "counted here, once" in r]
    check("the notes say which record counts", len(row) >= 1, row)


def increment_run(tmp):
    """2.30.0: the 911 point floods as deep without the breach, the house only with it."""
    import numpy as np
    from osgeo import gdal
    folder = os.path.join(tmp, "base")
    os.makedirs(folder)
    paths, _layers = T._make_rasters(folder)
    ds = gdal.Open(paths["depth"], gdal.GA_Update)
    a = ds.GetRasterBand(1).ReadAsArray()
    a[:, :80] = np.where(a[:, :80] > 0, 0.0, a[:, :80])
    ds.GetRasterBand(1).WriteArray(a)
    ds = None
    breach = os.path.join(tmp, "br")
    os.makedirs(breach)
    bp, _layers = T._make_rasters(breach)
    res, _out, _log, _labels, _seen = _run(
        tmp, "Increment", **dict(
            _house_and_its_address((60.5, 20.5), (90.5, 20.5)),
            scenarios=[Scenario("No breach", paths["depth"], paths["vel"], None,
                                role="baseline"),
                       Scenario("Breach", bp["depth"], bp["vel"], bp["arr"],
                                baseline="No breach")]))
    tm, total = res["tm11"], res["results"]["Breach"].get("tm11_total") or {}
    check("the breach is charged with the house it floods",
          (tm["lij_structures_high"], tm["lij_structures_judgment"]) == (0, 3), tm)
    check("the total counts the dwelling at its worse place",
          (total.get("lij_structures_high"), total.get("lij_structures_judgment")) == (3, 0),
          total)
    host = [s for s in res["structs"] if any(q.get("nsi") for q in s["sources"])][0]
    conseq = res["results"]["Breach"]["conseq"]
    check("its loss of life is the house's", (host.get("par"), host.get("persons")) == (3.0, 3)
          and conseq["par"] == 3.0, (host.get("par"), host.get("persons"), conseq))


def series_row():
    dams = [{"name": n, "arrival": True, "class": {
        "nd": "Low", "tm11": "Low", "lij": 0.0, "time": "", "plugin_version": "",
        "incomplete": ["roads"], "tm11_incomplete": ["roads"]}} for n in ("Up", "Down")]
    got = {"depth": 1.0, "max_depth": 1.0, "arrival": 1.0, "velocity": 1.0, "dist_ft": 0.0}
    msg = SR._row(dams[0], dams[1], got, 3.0, "point")["Message"]
    check("dams in series: the explanation and the marks", msg.startswith(
        "Down is inside Up's breach flood; depth below the screening threshold")
        and "Down's classes are a minimum: ND INCOMPLETE (roads), TM 11 INCOMPLETE (roads)" in msg,
        msg)


def ensemble_reference(tmp):
    """The dam's last run evaluated everything but the railroads; the reference run varies."""
    dam = os.path.join(tmp, "Ref")
    os.makedirs(EN._qa(dam))
    depth = os.path.join(dam, "depth.tif")
    open(depth, "w").close()
    keep = EN.classify_run, EN.run_config
    EN.run_config = lambda *a, **k: ({}, None)
    try:
        for snap_inc, inc, tm_inc, same in (
                (["railroads"], ["railroads"], [], True),
                (["railroads"], ["roads", "railroads"], ["roads"], False),
                (None, ["roads"], ["roads"], True)):            # an old snapshot: not known
            snap = {"version": HIS.SNAPSHOT_VERSION, "nd": "Low", "tm11": "Low", "lij": 0.0,
                    "time": "2026-12-01 10:00"}
            if snap_inc is not None:
                snap["incomplete"] = snap_inc
            with open(os.path.join(EN._qa(dam), HIS.SNAPSHOT_FILE), "w") as fh:
                json.dump(snap, fh)
            EN.classify_run = lambda *a, **k: {
                "status": "done", "nd": "Low", "tm11": "Low", "lij": 0.0, "incomplete": inc,
                "tm11_incomplete": tm_inc}
            ref = EN._reference(dam, {"dam_scenario": {"depth": depth}}, {}, tmp, None, False,
                                None, None)
            text = EN.render_html(dam, None, [], [], ref, "", {})
            check("ensemble reference run, last run {} / reference {}".format(snap_inc, inc),
                  not ref["mismatch"] and same == ("the same as the dam's last run" in text)
                  and same != ("did not evaluate the same layers" in text), (ref, text[-900:]))
    finally:
        EN.classify_run, EN.run_config = keep


def main():
    tmp = tempfile.mkdtemp(prefix="hazrun_")
    try:
        incomplete_run(tmp)
        held_run(tmp)
        hidden_address_run(tmp)
        increment_run(tmp)
        series_row()
        ensemble_reference(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n{} failure(s)".format(len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    rc = main()
    sys.stdout.flush()
    os._exit(rc)
