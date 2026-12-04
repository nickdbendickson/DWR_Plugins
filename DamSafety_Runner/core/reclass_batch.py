"""Runner, 2026-12-04: the overnight batch reclassification of a list of inventory dams.

The pieces already exist one dam at a time (ndbreach:rundam, ndhazard:classify) and for a layer
of dams (ndbreach:batch with CLASSIFY, which runs ndhazard:batch afterwards and merges its CSV).
What was missing is the part around them, which this module holds and scripts/reclass_batch.py
drives from a terminal:

  queue    inventory records (the desk's bundled NID + DWR tables, or a CSV) -> queue.csv, the
           dams to model, each with its hazard of record
  terrain  one 10 m 3DEP box around each queued dam, downloaded once into the suite's shared
           terrain tile cache (damsuite.terrain_cache), and one VRT over every cached tile for
           ndbreach:batch's single DEM parameter
  run      ndbreach:batch (SKIP_DONE, CLASSIFY) through qgis_process, the computer kept awake
  report   Reclass_Review_Queue.csv / .html: the hazard of record next to the modelled ND and
           TM 11 classes, what changed, the judgment items, and the order to review them in

No QGIS and no GDAL here (the terminal script imports GDAL only to write the dams GeoPackage):
everything below is plain data in and out, so it is tested without either.
"""
import csv
import html
import json
import math
import os

QUEUE_NAME = "queue.csv"
DAMS_GPKG = "dams.gpkg"
REVIEW_CSV = "Reclass_Review_Queue.csv"
REVIEW_HTML = "Reclass_Review_Queue.html"
BREACH_CSV = "Batch_Breach_Runs.csv"
CLASSIFIED_CSV = "Batch_Breach_Runs_Classified.csv"
HAZARD_CSV = "Batch_Hazard_Classification.csv"

QUEUE_FIELDS = ("dam_id", "name", "county", "lat", "lon", "height_ft", "storage_acft", "top_ft",
                "datum", "area_ac", "hazard_of_record", "record_source", "eap", "dwr_id",
                "source")

# The pilot of 2026-12-04: ND00199 (the reference dam) and ten NID dams of all three hazards,
# each with a DWR top of dam in NAVD 88 and a storage under 2,100 ac-ft (a night's work).
PILOT_IDS = ("ND00199",
             "ND00023", "ND00028", "ND00029", "ND00493",        # High of record
             "ND00020", "ND00190", "ND00459", "ND01157",        # Significant of record
             "ND00242", "ND00303")                              # Low of record

# NID hazard words and the ND REG_05.2026 class words on one scale (ND's Medium is the
# Significant of NID / TM 11).
_RANK = {"low": 0, "significant": 1, "medium": 1, "high": 2}

REVIEW_FIELDS = ("priority", "dam_id", "name", "county", "hazard_of_record", "nd_class",
                 "tm11_class", "change", "lives_in_jeopardy", "governing_reason",
                 "judgment_items", "run_status", "classify_status", "flooded_ac",
                 "latest_arrival_hr", "domain_mi", "minutes", "eap", "folder", "report", "note")

PRIORITY_TEXT = {1: "Failed: run again or look at the log",
                 2: "Class higher than the record",
                 3: "Class lower than the record",
                 4: "No class of record to compare",
                 5: "Same class, judgment items open",
                 6: "Same class"}


# --------------------------------------------------------------------------- inventory --
def _table(path):
    """[{col: value}] of the desk's packed table files ({"cols": [...], "rows": [[...]]})."""
    with open(path, encoding="utf-8") as f:
        t = json.load(f)
    cols = t["cols"]
    return [dict(zip(cols, r)) for r in t["rows"]]


def _first(*vals):
    for v in vals:
        if v not in (None, ""):
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if f > 0 and math.isfinite(f):
                return f
    return None


def desk_inventory(data_dir):
    """{NID id: queue record} from the desk's bundled North Dakota tables (damit-desk
    app/src/lib/crest/data: nid_ND.json joined with nd_dams_dwr.json on the NID id).

    Height, storage and area: DWR's (the state's dam file: its height is its top minus its
    streambed), else the NID dam height / NID height, NID storage and NID normal area. Top of dam: DWR's top in NAVD 88
    (VERTCON-converted when the build did so), with datum NAVD88; a dam with no such top gets
    an empty top and datum 'auto', and the Runner takes the crest from the DEM."""
    nid = _table(os.path.join(data_dir, "nid_ND.json"))
    dwr = {r["nid"]: r for r in _table(os.path.join(data_dir, "nd_dams_dwr.json")) if r.get("nid")}
    out = {}
    for n in nid:
        w = dwr.get(n["nid"]) or {}
        top = _first(w.get("topNavdFt"))
        out[n["nid"]] = {
            "dam_id": n["nid"], "name": n.get("name") or "", "county": n.get("county") or "",
            "lat": n.get("lat"), "lon": n.get("lon"),
            "height_ft": _first(w.get("heightFt"), n.get("damHeightFt"), n.get("nidHeightFt")),
            "storage_acft": _first(w.get("maxPoolStorageAcFt"), n.get("nidStorageAcFt"),
                                   n.get("maxStorageAcFt")),
            "top_ft": top, "datum": "NAVD88" if top else "auto",
            "area_ac": _first(w.get("maxPoolAreaAc"), n.get("surfaceAreaNormalAc")),
            "hazard_of_record": n.get("nidHazard") or "",
            "record_source": "NID" if n.get("nidHazard") else "", "eap": n.get("eap") or "",
            "dwr_id": w.get("dwrId") or "", "source": "NID + DWR (desk tables)"}
    return out


def apply_class_of_record(records, path):
    """Take the class of record from a CSV that has it from the regulator, e.g. the known-class
    benchmark's tools/benchmark_known_class/dams.csv (DWR's class: dwr_hazard_class, else
    expected_nd_class), matched on nid_id or dam_id. DWR's review is the class of record where it
    and the NID disagree (Crown Butte ND00190: DWR High 2023, NID Significant). Returns the number
    of records changed."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    n = 0
    for r in rows:
        cls = (r.get("dwr_hazard_class") or r.get("expected_nd_class") or "").strip()
        if not cls:
            continue
        for key in (r.get("nid_id"), r.get("dam_id")):
            rec = records.get((key or "").strip())
            if rec is not None:
                rec["hazard_of_record"] = "Significant" if cls.lower() == "medium" else cls
                rec["record_source"] = "DWR"
                n += 1
                break
    return n


def select(records, ids=None, hazards=None, counties=None, max_storage=None, limit=None):
    """The queued records, in the order of `ids` when given, else by hazard of record (High
    first) then ID. Unknown ids raise ValueError (a typo must not silently shrink the queue)."""
    if ids:
        missing = [i for i in ids if i not in records]
        if missing:
            raise ValueError("not in the inventory: " + ", ".join(missing))
        rows = [records[i] for i in ids]
    else:
        rows = sorted(records.values(), key=lambda r: (
            -_RANK.get(str(r.get("hazard_of_record")).lower(), -1), r["dam_id"]))
    if hazards:
        want = {h.strip().lower() for h in hazards}
        rows = [r for r in rows if str(r.get("hazard_of_record")).lower() in want]
    if counties:
        want = {c.strip().lower() for c in counties}
        rows = [r for r in rows if str(r.get("county")).lower() in want]
    if max_storage:
        rows = [r for r in rows if (r.get("storage_acft") or 0) <= max_storage]
    rows = [r for r in rows if r.get("lat") is not None and r.get("lon") is not None]
    return rows[:limit] if limit else rows


def write_queue(path, rows):
    tmp = path + ".part"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=QUEUE_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in QUEUE_FIELDS})
    os.replace(tmp, path)
    return path


def read_queue(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for k in ("lat", "lon", "height_ft", "storage_acft", "top_ft", "area_ac"):
            r[k] = _first(r.get(k)) if k not in ("lat", "lon") else float(r[k])
    return rows


# ----------------------------------------------------------------------------- terrain --
def albers(lon, lat):
    """EPSG:5070 (NAD83 Conus Albers) x, y in metres of a NAD83/WGS84 lon, lat (the closed
    ellipsoidal formulas, GRS80; within a few cm of PROJ, far below a 10 m cell)."""
    a, f = 6378137.0, 1 / 298.257222101
    e2 = f * (2 - f)
    e = math.sqrt(e2)
    lat0, lon0, p1, p2 = (math.radians(v) for v in (23.0, -96.0, 29.5, 45.5))

    def q(phi):
        s = math.sin(phi)
        return (1 - e2) * (s / (1 - e2 * s * s) - math.log((1 - e * s) / (1 + e * s)) / (2 * e))

    def m(phi):
        s = math.sin(phi)
        return math.cos(phi) / math.sqrt(1 - e2 * s * s)

    m1, m2 = m(p1), m(p2)
    q0, q1, q2 = q(lat0), q(p1), q(p2)
    n = (m1 * m1 - m2 * m2) / (q2 - q1)
    c = m1 * m1 + n * q1
    rho0 = a * math.sqrt(c - n * q0) / n
    rho = a * math.sqrt(c - n * q(math.radians(lat))) / n
    th = n * (math.radians(lon) - lon0)
    return rho * math.sin(th), rho0 - rho * math.cos(th)


def terrain_box(lon, lat, radius_mi):
    """(xmin, ymin, xmax, ymax) in EPSG:5070 of a square `radius_mi` each way from the dam."""
    x, y = albers(lon, lat)
    r = radius_mi * 1609.344
    return (x - r, y - r, x + r, y + r)


def union_box(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


# --------------------------------------------------------------------------------- run --
ENGINES = {"boann": "1", "lisflood": "0"}


def batch_args(work, dem_vrt, dams_folder, engine="boann", lisflood_exe="", workers=1,
               max_extent_mi=32, max_runs=6, duration_max_hr=96, extra=None):
    """qgis_process arguments for ndbreach:batch over the queue's GeoPackage: piping breach,
    sunny day, LISFLOOD-FP/Boann tier, 10 m cells, skip dams already done, classify afterwards.
    `extra` ({KEY: value}) adds or replaces parameters (the tool's own names)."""
    p = {"DAMS": os.path.join(work, DAMS_GPKG), "F_ID": "DAM_ID", "F_NAME": "DAM_NAME",
         "F_HEIGHT": "HEIGHT_FT", "F_STORAGE": "STORAGE_AC", "F_TOP": "TOP_FT",
         "F_AREA": "AREA_AC", "F_DATUM": "DATUM", "DEM": dem_vrt, "DEM_Z": "3",
         "METHOD": "0", "SCENARIO": "0", "TIER": "0", "FLOOD_ENGINE": ENGINES[engine],
         "CELL": "10", "MAX_RUNS": str(max_runs), "MAX_EXTENT_MI": str(max_extent_mi),
         "DURATION_HR": "0", "DURATION_MAX_HR": str(duration_max_hr), "RESUME": "1",
         "DAMS_FOLDER": dams_folder, "SKIP_DONE": "1", "WORKERS": str(workers),
         "CLASSIFY": "1"}
    if engine == "lisflood" and lisflood_exe:
        p["LISFLOOD_EXE"] = lisflood_exe
    p.update({k: str(v) for k, v in (extra or {}).items()})
    return ["run", "ndbreach:batch"] + ["--{}={}".format(k, v) for k, v in p.items()]


# ------------------------------------------------------------------------------ report --
def _read_csv(path):
    if not path or not os.path.isfile(path):
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def class_word(s):
    """'HIGH' / 'High (screening)' / 'MEDIUM' -> 'High' / 'Significant' ... ('' when none)."""
    t = str(s or "").strip().lower()
    for w in ("high", "significant", "medium", "low"):
        if t.startswith(w):
            return "Significant" if w == "medium" else w.capitalize()
    return ""


def change(record, modelled):
    """'up', 'down', 'same', 'no record' (Undetermined / blank) or '' (no modelled class)."""
    m = _RANK.get(class_word(modelled).lower())
    if m is None:
        return ""
    r = _RANK.get(class_word(record).lower())
    if r is None:
        return "no record"
    return "up" if m > r else "down" if m < r else "same"


def _num(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def review_rows(queue, breach_rows, hazard_rows):
    """One review row per queued dam, ordered by PRIORITY_TEXT then dam ID. A dam with no row
    in either CSV yet is 'not run'."""
    by_b = {r.get("Dam"): r for r in breach_rows}
    by_h = {r.get("Dam"): r for r in hazard_rows}
    out = []
    for q in queue:
        d = q["dam_id"]
        b, h = by_b.get(d, {}), by_h.get(d, {})
        run_status = b.get("Status", "") or "not run"
        cls_status = h.get("Status", "") or ("" if run_status != "done" else "not classified")
        nd = class_word(h.get("ND_Class"))
        ch = change(q.get("hazard_of_record"), nd)
        try:
            judg = int(float(h.get("Judgment_Items") or 0))
        except ValueError:
            judg = 0
        if run_status != "done" or (cls_status and cls_status != "done") or not nd:
            pri = 1
        else:
            pri = {"up": 2, "down": 3, "no record": 4}.get(ch, 5 if judg else 6)
        note = PRIORITY_TEXT[pri]
        if pri == 1:
            msg = (h.get("Message") or b.get("Message") or "").strip()
            note = "{}: {}".format(run_status if run_status != "done" else cls_status or
                                   "no class", msg or "see the batch log")[:300]
        out.append({
            "priority": pri, "dam_id": d, "name": q.get("name", ""),
            "county": q.get("county", ""), "hazard_of_record": q.get("hazard_of_record", ""),
            "nd_class": nd, "tm11_class": class_word(h.get("TM11_Class")), "change": ch,
            "lives_in_jeopardy": h.get("Lives_In_Jeopardy", ""),
            "governing_reason": h.get("Governing_Reason", ""), "judgment_items": judg or "",
            "run_status": run_status, "classify_status": cls_status,
            "flooded_ac": b.get("Flooded_ac", ""), "latest_arrival_hr": b.get("Latest_Arrival_hr", ""),
            "domain_mi": b.get("Domain_mi", ""), "minutes": b.get("Minutes", ""),
            "eap": q.get("eap", ""), "folder": b.get("Folder") or h.get("Folder", ""),
            "report": h.get("Report", ""), "note": note})
    out.sort(key=lambda r: (r["priority"], r["dam_id"]))
    return out


def load_results(dams_folder):
    """(breach rows, hazard rows) of a batch's dams folder: the merged classified CSV's own
    rows when there is no separate hazard CSV."""
    breach = _read_csv(os.path.join(dams_folder, BREACH_CSV)) or \
        _read_csv(os.path.join(dams_folder, CLASSIFIED_CSV))
    hazard = _read_csv(os.path.join(dams_folder, HAZARD_CSV))
    return breach, hazard


def tally(rows):
    t = {"dams": len(rows), "failed_or_not_run": 0, "up": 0, "down": 0, "same": 0,
         "no record": 0}
    for r in rows:
        if r["priority"] == 1:
            t["failed_or_not_run"] += 1
        elif r["change"] in t:
            t[r["change"]] += 1
    return t


def write_review(work, rows, title="Batch reclassification: review queue"):
    """REVIEW_CSV and REVIEW_HTML in `work`; returns their paths."""
    pc = os.path.join(work, REVIEW_CSV)
    with open(pc + ".part", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=REVIEW_FIELDS)
        w.writeheader()
        w.writerows(rows)
    os.replace(pc + ".part", pc)
    t = tally(rows)
    e = html.escape
    head = ("<tr>" + "".join("<th>{}</th>".format(e(c)) for c in (
        "#", "Dam", "Name", "County", "Of record", "ND class", "TM 11", "Change", "LIJ",
        "Judgment items", "Governing reason", "Flooded ac", "Latest arrival h", "Minutes",
        "Review")) + "</tr>")
    body = []
    for i, r in enumerate(rows, 1):
        link = e(r["dam_id"])
        if r["report"]:
            link = '<a href="{}">{}</a>'.format(e(_file_url(r["report"])), link)
        body.append("<tr class=\"p{}\">".format(r["priority"]) + "".join(
            "<td>{}</td>".format(v) for v in (
                i, link, e(r["name"]), e(r["county"]), e(r["hazard_of_record"]),
                e(r["nd_class"]), e(r["tm11_class"]), e(r["change"]),
                e(str(r["lives_in_jeopardy"])), e(str(r["judgment_items"])),
                e(r["governing_reason"])[:200], e(str(r["flooded_ac"])),
                e(str(r["latest_arrival_hr"])), e(str(r["minutes"])), e(r["note"]))) + "</tr>")
    page = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{t}</title><style>
body{{font:14px system-ui,sans-serif;margin:24px;color:#1b1f24}}
table{{border-collapse:collapse}}th,td{{border:1px solid #c8ccd1;padding:4px 8px;text-align:left;vertical-align:top}}
th{{background:#eef1f4}}tr.p1 td{{background:#fde8e8}}tr.p2 td{{background:#fff3d6}}
tr.p3 td,tr.p4 td{{background:#e8f0fd}}
</style></head><body><h1>{t}</h1>
<p>{n} dams: {f} failed or not run, {up} modelled above the class of record, {down} below,
{same} the same, {nr} with no class of record. Screening classes from the batch run: an engineer
confirms every class before it is used.</p>
<table>{head}{body}</table></body></html>
""".format(t=e(title), n=t["dams"], f=t["failed_or_not_run"], up=t["up"], down=t["down"],
           same=t["same"], nr=t["no record"], head=head, body="".join(body))
    ph = os.path.join(work, REVIEW_HTML)
    with open(ph + ".part", "w", encoding="utf-8") as f:
        f.write(page)
    os.replace(ph + ".part", ph)
    return pc, ph


def _file_url(path):
    p = os.path.abspath(path).replace("\\", "/")
    return ("file:///" + p.lstrip("/")).replace(" ", "%20")
