"""2026-12-04: the overnight batch reclassification (core/reclass_batch.py, scripts/reclass_batch.py).

* The desk's NID + DWR tables become queue records: DWR's height, storage, area and NAVD 88 top
  win over the NID's; a dam without a DWR top gets datum 'auto'.
* select keeps the order of the IDs given, refuses an unknown ID, filters by hazard and county.
* albers matches PROJ's EPSG:5070 for North Dakota points (to the millimetre).
* batch_args names the GeoPackage fields the script writes and skips finished dams.
* The review queue puts failures first, then a class above the record, below it, no record,
  open judgment items, the same class; it maps ND's Medium to Significant.
* The script's queue and report steps run end to end on a fake inventory and fake batch CSVs."""
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile

from nd_breach_runner.core import reclass_batch as RB
from nd_breach_runner.tests.registry import test

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "scripts", "reclass_batch.py")


def _desk_data(folder):
    nid_cols = ["nid", "name", "county", "lat", "lon", "nidHeightFt", "damHeightFt",
                "nidStorageAcFt", "maxStorageAcFt", "surfaceAreaNormalAc", "nidHazard", "eap"]
    nid_rows = [["ND1", "One", "Cass", 46.98, -97.39, 28, 28, 1615.5, None, 100, "Significant", "Yes"],
                ["ND2", "Two", "Stark", 46.87, -102.8, 34, 16, 360, None, 20, "High", "No"],
                ["ND3", "Three", "Ward", 48.1, -101.3, 10, None, 50, None, 5, "Low", "Not Required"]]
    dwr_cols = ["nid", "dwrId", "heightFt", "maxPoolStorageAcFt", "maxPoolAreaAc", "topNavdFt"]
    dwr_rows = [["ND1", 2801, 27.5, 1612.59, 154.5, 1071.09],
                ["ND2", 2636, 16.2, None, None, 2413.77]]
    with open(os.path.join(folder, "nid_ND.json"), "w") as f:
        json.dump({"cols": nid_cols, "rows": nid_rows}, f)
    with open(os.path.join(folder, "nd_dams_dwr.json"), "w") as f:
        json.dump({"cols": dwr_cols, "rows": dwr_rows}, f)


@test
def reclass_desk_inventory_prefers_dwr_values():
    d = tempfile.mkdtemp()
    try:
        _desk_data(d)
        inv = RB.desk_inventory(d)
        one, two, three = inv["ND1"], inv["ND2"], inv["ND3"]
        assert (one["height_ft"], one["storage_acft"], one["area_ac"], one["top_ft"],
                one["datum"]) == (27.5, 1612.59, 154.5, 1071.09, "NAVD88"), one
        assert (two["height_ft"], two["storage_acft"], two["area_ac"]) == (16.2, 360, 20), two
        assert three["top_ft"] is None and three["datum"] == "auto", three
        assert three["height_ft"] == 10 and three["hazard_of_record"] == "Low"
    finally:
        shutil.rmtree(d, True)


@test
def reclass_class_of_record_from_dwr():
    d = tempfile.mkdtemp()
    try:
        _desk_data(d)
        inv = RB.desk_inventory(d)
        assert inv["ND1"]["record_source"] == "NID"
        p = os.path.join(d, "cor.csv")
        with open(p, "w", newline="") as f:
            f.write("dam_id,nid_id,dwr_hazard_class,expected_nd_class\n"
                    "DWR-1,ND1,High,High\nDWR-3,ND3,,Medium\nDWR-9,ND9,Low,Low\n")
        assert RB.apply_class_of_record(inv, p) == 2
        assert (inv["ND1"]["hazard_of_record"], inv["ND1"]["record_source"]) == ("High", "DWR")
        assert inv["ND3"]["hazard_of_record"] == "Significant"
        assert inv["ND2"]["hazard_of_record"] == "High" and inv["ND2"]["record_source"] == "NID"
    finally:
        shutil.rmtree(d, True)


@test
def reclass_select_order_and_filters():
    recs = {i: {"dam_id": i, "hazard_of_record": h, "county": c, "lat": 47, "lon": -100,
                "storage_acft": s}
            for i, h, c, s in (("A", "Low", "Cass", 10), ("B", "High", "Ward", 5000),
                               ("C", "Significant", "Cass", 200), ("D", "High", "Cass", 100))}
    assert [r["dam_id"] for r in RB.select(recs, ids=["C", "A"])] == ["C", "A"]
    assert [r["dam_id"] for r in RB.select(recs)] == ["B", "D", "C", "A"]
    assert [r["dam_id"] for r in RB.select(recs, hazards=["high"], counties=["cass"])] == ["D"]
    assert [r["dam_id"] for r in RB.select(recs, max_storage=1000, limit=2)] == ["D", "C"]
    try:
        RB.select(recs, ids=["A", "ZZ"])
    except ValueError as e:
        assert "ZZ" in str(e)
    else:
        raise AssertionError("an unknown ID must be refused")


@test
def reclass_albers_matches_proj():
    # PROJ 9 (EPSG:4269 -> EPSG:5070) values for the reference dam and the state's north-west
    for (lon, lat), (x, y) in (((-97.39113, 46.98337), (-106315.86435877118, 2666628.5661631376)),
                               ((-103.5, 48.9), (-555941.2172611934, 2899184.939845381))):
        ax, ay = RB.albers(lon, lat)
        assert abs(ax - x) < 1e-3 and abs(ay - y) < 1e-3, (ax, ay, x, y)
    b = RB.terrain_box(-97.39113, 46.98337, 16)
    assert abs((b[2] - b[0]) - 32 * 1609.344) < 1e-6
    assert RB.union_box([(0, 0, 1, 1), (-1, 2, 0.5, 3)]) == (-1, 0, 1, 3)


@test
def reclass_batch_args():
    a = RB.batch_args("W", "W/t.vrt", "W/dams", engine="lisflood", lisflood_exe="lf.exe",
                      extra={"CELL": 5, "QA_MAPS": 0})
    assert a[:2] == ["run", "ndbreach:batch"]
    kv = dict(x[2:].split("=", 1) for x in a[2:])
    assert kv["DAMS"] == os.path.join("W", RB.DAMS_GPKG)
    assert (kv["F_ID"], kv["F_TOP"], kv["F_DATUM"]) == ("DAM_ID", "TOP_FT", "DATUM")
    assert (kv["SKIP_DONE"], kv["CLASSIFY"], kv["RESUME"]) == ("1", "1", "1")
    assert (kv["FLOOD_ENGINE"], kv["LISFLOOD_EXE"], kv["CELL"], kv["QA_MAPS"]) == \
        ("0", "lf.exe", "5", "0")
    kv = dict(x[2:].split("=", 1) for x in RB.batch_args("W", "d", "f")[2:])
    assert kv["FLOOD_ENGINE"] == "1" and "LISFLOOD_EXE" not in kv


@test
def reclass_change_and_class_words():
    assert RB.class_word("HIGH") == "High" and RB.class_word("MEDIUM") == "Significant"
    assert RB.class_word("Low (screening)") == "Low" and RB.class_word("") == ""
    assert RB.change("Significant", "HIGH") == "up"
    assert RB.change("High", "MEDIUM") == "down"
    assert RB.change("Significant", "MEDIUM") == "same"
    assert RB.change("Undetermined", "LOW") == "no record"
    assert RB.change("High", "") == ""


def _queue():
    return [{"dam_id": d, "name": d, "county": "Cass", "hazard_of_record": h, "eap": ""}
            for d, h in (("A", "Significant"), ("B", "High"), ("C", "Low"), ("D", "Low"),
                         ("E", "Undetermined"), ("F", "High"), ("G", "High"))]


def _results():
    breach = [{"Dam": d, "Status": s, "Folder": "f/" + d, "Flooded_ac": "10", "Message": m}
              for d, s, m in (("A", "done", ""), ("B", "done", ""), ("C", "done", ""),
                              ("D", "done", ""), ("E", "done", ""), ("F", "failed", "DEM short"))]
    hazard = [{"Dam": d, "Status": "done", "ND_Class": c, "TM11_Class": c, "Judgment_Items": j,
               "Report": "", "Message": ""}
              for d, c, j in (("A", "HIGH", "3"), ("B", "MEDIUM", "0"), ("C", "LOW", "2"),
                              ("D", "LOW", "0"), ("E", "LOW", "0"))]
    return breach, hazard


@test
def reclass_review_order():
    breach, hazard = _results()
    rows = RB.review_rows(_queue(), breach, hazard)
    assert [(r["dam_id"], r["priority"]) for r in rows] == [
        ("F", 1), ("G", 1), ("A", 2), ("B", 3), ("E", 4), ("C", 5), ("D", 6)], rows
    f, g = rows[0], rows[1]
    assert f["run_status"] == "failed" and "DEM short" in f["note"], f
    assert g["run_status"] == "not run", g
    assert rows[3]["nd_class"] == "Significant" and rows[3]["change"] == "down"
    t = RB.tally(rows)
    assert (t["failed_or_not_run"], t["up"], t["down"], t["same"], t["no record"]) == \
        (2, 1, 1, 2, 1), t


@test
def reclass_script_queue_and_report_end_to_end():
    d = tempfile.mkdtemp()
    try:
        _desk_data(d)
        work = os.path.join(d, "work")
        os.makedirs(os.path.join(work, "dams"))
        inv = RB.desk_inventory(d)
        RB.write_queue(os.path.join(work, RB.QUEUE_NAME), RB.select(inv, ids=["ND2", "ND1"]))
        q = RB.read_queue(os.path.join(work, RB.QUEUE_NAME))
        assert [r["dam_id"] for r in q] == ["ND2", "ND1"] and q[1]["top_ft"] == 1071.09
        with open(os.path.join(work, "dams", RB.BREACH_CSV), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["Dam", "Status", "Folder", "Message"])
            w.writeheader()
            w.writerow({"Dam": "ND1", "Status": "done", "Folder": "x", "Message": ""})
        with open(os.path.join(work, "dams", RB.HAZARD_CSV), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["Dam", "Status", "ND_Class", "TM11_Class",
                                              "Judgment_Items", "Report", "Message"])
            w.writeheader()
            w.writerow({"Dam": "ND1", "Status": "done", "ND_Class": "HIGH",
                        "TM11_Class": "HIGH", "Judgment_Items": "5",
                        "Report": os.path.join(d, "a b", "r.pdf"), "Message": ""})
        r = subprocess.run([sys.executable, "-I", SCRIPT, "report", "--work", work],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        with open(os.path.join(work, RB.REVIEW_CSV), newline="") as f:
            rows = list(csv.DictReader(f))
        assert [(x["dam_id"], x["priority"], x["change"]) for x in rows] == [
            ("ND2", "1", ""), ("ND1", "2", "up")], rows
        page = open(os.path.join(work, RB.REVIEW_HTML), encoding="utf-8").read()
        assert "a%20b/r.pdf" in page and "1 modelled above the class of record" in page
        bad = subprocess.run([sys.executable, "-I", SCRIPT, "queue", "--work", work,
                              "--desk-data", d, "--ids", "ND1,NOPE"],
                             capture_output=True, text=True, timeout=120)
        assert bad.returncode == 2 and "NOPE" in bad.stderr, bad.stdout + bad.stderr
    finally:
        shutil.rmtree(d, True)
