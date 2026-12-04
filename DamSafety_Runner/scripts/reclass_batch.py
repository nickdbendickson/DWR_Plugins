#!/usr/bin/env python3
"""Overnight batch reclassification of inventory dams, from a terminal.

    python reclass_batch.py queue   --work W --desk-data DIR (--pilot | --ids A,B | --hazard High ...)
    python reclass_batch.py terrain --work W [--radius-mi 16]
    python reclass_batch.py run     --work W --qgis-process CMD [--engine boann|lisflood]
    python reclass_batch.py report  --work W
    python reclass_batch.py all     --work W --qgis-process CMD     terrain, run, report

Every step can be stopped and run again: the queue is a file, terrain tiles are cached, the batch
skips dams whose folder already holds a finished run (and the Runner resumes a half-finished
one), and the report is rebuilt from the CSVs each time.

Run it with the Python of the suite's QGIS environment (it has GDAL, needed to write the dams
GeoPackage and the terrain tiles), e.g. on Windows

    call <suite>\\miniforge3\\condabin\\conda.bat activate <suite>\\miniforge3\\envs\\ndqgis
    python -I <plugins>\\DamSafety_Runner\\scripts\\reclass_batch.py all --work D:\\reclass ^
        --qgis-process <suite>\\qgis-process-damsafety.cmd

`queue --desk-data` reads the North Dakota tables bundled with DamIT Desk
(app/src/lib/crest/data: nid_ND.json and nd_dams_dwr.json). `--inventory FILE.csv` takes a CSV
with the queue's own columns instead (dam_id, name, county, lat, lon, height_ft, storage_acft,
top_ft, datum, area_ac, hazard_of_record, ...).

Work folder:  queue.csv, dams.gpkg, terrain/ (tiles + batch_dem.vrt), dams/<ID>/ (one folder
per dam, the Runner's and the Hazard plugin's outputs), logs/, Reclass_Review_Queue.csv/.html.

Exit status: 0 done, 1 a step failed, 2 bad input.
"""
import argparse
import datetime
import importlib.util
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(HERE)
PLUGINS = os.path.dirname(PLUGIN_DIR)
THREEDEP = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


RB = _load(os.path.join(PLUGIN_DIR, "core", "reclass_batch.py"), "reclass_batch_core")


def _core():
    """DamSafety_Core's damsuite (terrain cache, keep-awake), installed next to this plugin."""
    if os.path.isdir(os.path.join(PLUGINS, "DamSafety_Core")) and PLUGINS not in sys.path:
        sys.path.insert(0, PLUGINS)
    from DamSafety_Core.damsuite import keepawake, terrain_cache
    return terrain_cache, keepawake


def log(work, msg):
    line = "{} {}".format(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    if work:
        os.makedirs(os.path.join(work, "logs"), exist_ok=True)
        with open(os.path.join(work, "logs", "reclass_batch.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")


# ------------------------------------------------------------------------------ queue --
def cmd_queue(a):
    if a.inventory:
        rows = {r["dam_id"]: r for r in RB.read_queue(a.inventory)}
    elif a.desk_data:
        rows = RB.desk_inventory(a.desk_data)
    else:
        sys.exit("queue: give --desk-data DIR or --inventory FILE.csv")
    if a.class_of_record:
        log(a.work, "queue: class of record from {} for {} dams".format(
            a.class_of_record, RB.apply_class_of_record(rows, a.class_of_record)))
    ids = list(RB.PILOT_IDS) if a.pilot else [i.strip() for i in (a.ids or "").split(",") if i.strip()]
    try:
        q = RB.select(rows, ids=ids or None, hazards=_split(a.hazard), counties=_split(a.county),
                      max_storage=a.max_storage, limit=a.limit)
    except ValueError as e:
        print("queue: " + str(e), file=sys.stderr)
        return 2
    if not q:
        print("queue: no dam matches", file=sys.stderr)
        return 2
    os.makedirs(a.work, exist_ok=True)
    RB.write_queue(os.path.join(a.work, RB.QUEUE_NAME), q)
    write_gpkg(os.path.join(a.work, RB.DAMS_GPKG), q)
    no_top = [r["dam_id"] for r in q if not r.get("top_ft")]
    log(a.work, "queue: {} dams -> {}{}".format(
        len(q), os.path.join(a.work, RB.QUEUE_NAME),
        "; no NAVD 88 top of dam for {} (the Runner reads the crest from the DEM)".format(
            ", ".join(no_top)) if no_top else ""))
    return 0


def _split(s):
    return [x for x in (s or "").split(",") if x.strip()] or None


def write_gpkg(path, rows):
    """The dams as points (EPSG:4269) with the fields batch_args names."""
    from osgeo import ogr, osr
    ogr.UseExceptions()
    if os.path.exists(path):
        ogr.GetDriverByName("GPKG").DeleteDataSource(path)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(path)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4269)
    lyr = ds.CreateLayer("dams", srs, ogr.wkbPoint)
    text = (("DAM_ID", 32), ("DAM_NAME", 120), ("NIDID", 32), ("COUNTY", 60), ("DATUM", 16),
            ("HAZARD_REC", 24), ("DWR_ID", 32))
    for n, w in text:
        fd = ogr.FieldDefn(n, ogr.OFTString)
        fd.SetWidth(w)
        lyr.CreateField(fd)
    for n in ("HEIGHT_FT", "STORAGE_AC", "TOP_FT", "AREA_AC"):
        lyr.CreateField(ogr.FieldDefn(n, ogr.OFTReal))
    for r in rows:
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("DAM_ID", r["dam_id"])
        f.SetField("DAM_NAME", r.get("name") or "")
        f.SetField("NIDID", r["dam_id"] if str(r["dam_id"])[:2].isalpha() else "")
        f.SetField("COUNTY", r.get("county") or "")
        f.SetField("DATUM", r.get("datum") or "auto")
        f.SetField("HAZARD_REC", r.get("hazard_of_record") or "")
        f.SetField("DWR_ID", r.get("dwr_id") or "")
        for n, k in (("HEIGHT_FT", "height_ft"), ("STORAGE_AC", "storage_acft"),
                     ("TOP_FT", "top_ft"), ("AREA_AC", "area_ac")):
            if r.get(k):
                f.SetField(n, float(r[k]))
        g = ogr.Geometry(ogr.wkbPoint)
        g.AddPoint_2D(float(r["lon"]), float(r["lat"]))
        f.SetGeometry(g)
        lyr.CreateFeature(f)
    ds = None


# ---------------------------------------------------------------------------- terrain --
def http_get(url, tries=30):
    """GET with patient retries: the 3DEP ImageServer answers 502 now and then for hours."""
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=180) as r:
                return r.read()
        except Exception as e:                                   # noqa - retried
            last = e
            time.sleep(min(60, 3 * (i + 1)))
    raise IOError("{} tries failed: {}".format(tries, last))


def threedep_fetcher(TC):
    """fetch_tile for the cache. The ImageServer refuses a whole 2,000 px cache tile at once (502
    in about 2 s, 2026-12-04) and answers 1,000 px in about 20 s: a whole tile is asked for twice,
    then the cache asks for it in quarters (terrain_cache.fetch_split), and those are retried
    patiently."""
    from DamSafety_Core.damsuite import services as SV
    service = {"url": THREEDEP, "name": "USGS 3DEP"}

    def fetch(tb, cell, size, out_path):
        data = http_get(SV.export_image_url(service, tb, size, sr=5070),
                        tries=2 if max(size) > 1200 else 30)
        if data[:4] not in (b"II*\x00", b"MM\x00*"):
            raise TC.TerrainError("not a TIFF: {!r}".format(bytes(data[:80])))
        with open(out_path, "wb") as f:
            f.write(data)
    return fetch


def cmd_terrain(a):
    TC, _ka = _core()
    q = RB.read_queue(os.path.join(a.work, RB.QUEUE_NAME))
    cdir = os.path.join(a.work, "terrain", "usgs_3dep_{}m".format(int(a.cell)))
    fetch = threedep_fetcher(TC)
    boxes, tiles = [], {}
    for i, r in enumerate(q, 1):
        box = RB.terrain_box(r["lon"], r["lat"], a.radius_mi)
        vrt = os.path.join(a.work, "terrain", "dam_{}.vrt".format(r["dam_id"]))
        try:
            res = TC.get(box, a.cell, cdir, fetch, vrt, log=lambda m: log(a.work, "  " + m))
        except TC.TerrainError as e:
            log(a.work, "terrain {} ({}/{}): {}".format(r["dam_id"], i, len(q), e))
            return 1
        boxes.append(res["box"])
        for ix, iy, tb in TC.tiles_for(box, a.cell):
            tiles[(ix, iy)] = (TC.tile_path(cdir, ix, iy), tb)
        log(a.work, "terrain {} ({}/{}): {} cached, {} downloaded".format(
            r["dam_id"], i, len(q), res["cached"], res["fetched"]))
    out = os.path.join(a.work, "terrain", "batch_dem.vrt")
    TC.write_vrt(out, list(tiles.values()), a.cell, RB.union_box(boxes))
    log(a.work, "terrain: {} tiles in {}".format(len(tiles), out))
    return 0


# -------------------------------------------------------------------------------- run --
def cmd_run(a):
    _tc, KA = _core()
    dem = os.path.join(a.work, "terrain", "batch_dem.vrt")
    if not os.path.isfile(dem):
        print("run: no {} - run the terrain step first".format(dem), file=sys.stderr)
        return 2
    extra = dict(kv.split("=", 1) for kv in (a.param or []))
    args = RB.batch_args(a.work, dem, os.path.join(a.work, "dams"), engine=a.engine,
                         lisflood_exe=a.lisflood_exe or "", workers=a.workers,
                         max_extent_mi=a.max_extent_mi, extra=extra)
    os.makedirs(os.path.join(a.work, "dams"), exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(a.work, "logs", "batch_{}.log".format(stamp))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cmd = _launcher(a.qgis_process) + args
    log(a.work, "run: {} (log {})".format(" ".join(cmd), path))
    with KA.keep_awake("the batch reclassification", log=lambda m: log(a.work, m)):
        with open(path, "w", encoding="utf-8", errors="replace") as f:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL)
            for raw in p.stdout:
                line = raw.decode("utf-8", "replace")
                f.write(line)
                f.flush()
            rc = p.wait()
    log(a.work, "run: qgis_process exit {}".format(rc))
    return 0 if rc == 0 else 1


def _launcher(path):
    """A .cmd / .bat launcher runs through cmd.exe; anything else is the program itself."""
    if os.name == "nt" and path.lower().endswith((".cmd", ".bat")):
        return ["cmd.exe", "/d", "/c", path]
    return [path]


# ----------------------------------------------------------------------------- report --
def cmd_report(a):
    q = RB.read_queue(os.path.join(a.work, RB.QUEUE_NAME))
    breach, hazard = RB.load_results(os.path.join(a.work, "dams"))
    rows = RB.review_rows(q, breach, hazard)
    pc, ph = RB.write_review(a.work, rows)
    t = RB.tally(rows)
    log(a.work, "report: {dams} dams, {failed_or_not_run} failed or not run, {up} up, {down} "
                "down, {same} same, {no record} with no record -> ".format(**t) + ph)
    return 0


def cmd_all(a):
    for step in (cmd_terrain, cmd_run):
        rc = step(a)
        if rc:
            cmd_report(a)
            return rc
    return cmd_report(a)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--work", required=True, help="work folder")
        return p

    p = common(sub.add_parser("queue", help="the dams to model"))
    p.add_argument("--desk-data", help="DamIT Desk's app/src/lib/crest/data folder")
    p.add_argument("--inventory", help="a CSV with the queue's columns instead")
    p.add_argument("--class-of-record", help="a CSV with the regulator's class (nid_id or dam_id, "
                   "dwr_hazard_class), e.g. tools/benchmark_known_class/dams.csv")
    p.add_argument("--pilot", action="store_true", help="the 11 pilot dams")
    p.add_argument("--ids", help="dam IDs, comma separated")
    p.add_argument("--hazard", help="hazards of record, e.g. High,Significant")
    p.add_argument("--county", help="counties, comma separated")
    p.add_argument("--max-storage", type=float, help="largest storage (ac-ft)")
    p.add_argument("--limit", type=int)
    p.set_defaults(fn=cmd_queue)

    def terrain_opts(p):
        p.add_argument("--radius-mi", type=float, default=16.0,
                       help="terrain each way from the dam (mi; 16 = a 32 x 32 mi box)")
        p.add_argument("--cell", type=float, default=10.0, help="terrain cell (m)")

    def run_opts(p):
        p.add_argument("--qgis-process", required=True,
                       help="qgis_process, or the suite's qgis-process-damsafety launcher")
        p.add_argument("--engine", choices=sorted(RB.ENGINES), default="boann")
        p.add_argument("--lisflood-exe")
        p.add_argument("--workers", type=int, default=1)
        p.add_argument("--max-extent-mi", type=float, default=32.0)
        p.add_argument("--param", action="append", metavar="KEY=VALUE",
                       help="another ndbreach:batch parameter (repeatable)")

    p = common(sub.add_parser("terrain", help="3DEP terrain for every queued dam"))
    terrain_opts(p)
    p.set_defaults(fn=cmd_terrain)
    p = common(sub.add_parser("run", help="ndbreach:batch with classification"))
    run_opts(p)
    p.set_defaults(fn=cmd_run)
    p = common(sub.add_parser("report", help="the review queue"))
    p.set_defaults(fn=cmd_report)
    p = common(sub.add_parser("all", help="terrain, run, report"))
    terrain_opts(p)
    run_opts(p)
    p.set_defaults(fn=cmd_all)
    a = ap.parse_args(argv)
    a.work = os.path.abspath(a.work)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
