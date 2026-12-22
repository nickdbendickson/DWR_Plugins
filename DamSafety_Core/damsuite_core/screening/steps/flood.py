"""Breach flood simulation. One chain step, no QGIS.

Copied from ``DamSafety_Screening/algorithms/run_breach_sim.py`` in DWR_Plugins
``7e7a1cc0d270059fed43919092762d06028b4fb9``.

* Output fields ``NEW_FIELDS``: lines 20-34. ``clip_edge_warning`` and the
  constants: lines 109-141.
* ``write_sim_meta`` / ``read_sim_meta`` / ``previous_sim_rows``: lines 144-231.
* ``_structures_gate``: lines 274-312. ``_write_flood_polygons``: lines 316-387.
  ``_write_us_rasters``: lines 391-431.
* ``processAlgorithm``: lines 569-1003. Inputs as ``core/workflow.py`` step "7".

The per-dam driver is ``screening/runner.simulate`` and the batch
``runner.run_batch``, the ported core/runner.py. The pre-run checks are
``science/solve_gate``, unchanged.

Differences from the tool, on purpose:

* Engine: the built-in engine (``science/fv_engine``) unless the dam dict sets
  ``engine``. The tool's default is the GPU engine. LISFLOOD-FP needs
  ``exe``; the GPU engine needs the plugin's metalflood, which this package
  does not ship (runner.simulate then fails the dam and says so).
* Terrain for larger clips: USGS 3DEP by default (Nick, 2026-12-16), as the
  tool's H3 default, requested at the run's terrain resolution (the tool-2
  clip's cell) and averaged onto the model grid. ``larger_clips = "cache"``
  keeps cached clips only (offline); if 3DEP does not answer, the cached clip
  is used as far as it reaches. A flood that reaches the cached
  clip edge gets the tool's CLIP_EDGE_WARNING in sim_notes.
* The largest clip half-width is the chain's ``reach`` (max extent, miles)
  unless the dam dict sets ``rmax_ft``. The chain passes the reach limit the
  same way (workflow.py, RMAX_FT from reach_limit_ft).
* Dams at once: 1 unless the dam dict sets ``workers`` (the tool: CPUs - 1).
* Simulated time 4 h and longest 12 h, cell 10 m: the workflow.py values for
  the chain (the Processing dialog shows 12 h / 96 h).
* ``fetch=`` replaces terrain.fetch_3dep for the 3DEP source.
* Structures are read only with a buildings mode, as workflow.py step "7"
  passes BLD; the chain's dam dict names them for triage and classify. With
  BLD given and every dam skipped (all triage clears), the tool's structures
  gate (lines 274-312) fails the run as an "extent mismatch", because no
  dam is left to test; that is unchanged here and reported.
"""
import hashlib
import json
import os
import sqlite3

import numpy as np

from damsuite_core import __version__ as CORE_VERSION
from damsuite_core.screening import runner as rn
from damsuite_core.screening.science import domain as dm
from damsuite_core.screening.science import gridutil as gu
from damsuite_core.screening.science import solve_gate as sg
from damsuite_core.screening.science import solver_io as sio
from damsuite_core.screening.science import terrain as terr
from damsuite_core.screening.science.proposed import PHRASE as PROPOSED_PHRASE
from damsuite_core.screening.steps import common as cm
from damsuite_core.screening.steps import gis
from damsuite_core.screening.steps import io

FT = 0.3048
MI_M = 1609.344
NEW_FIELDS = [("scenario", "string"), ("sim_status", "string"),
              ("sim_engine", "string"), ("sim_cell_m", "real"),
              ("sim_h", "real"), ("sim_run_s", "real"),
              ("edge_flag", "string"), ("max_depth_m", "real"),
              ("max_vel_ms", "real"), ("max_dv_m2s", "real"),
              ("area_ha", "real"), ("depth_tif", "string"),
              ("vel_tif", "string"), ("dv_tif", "string"),
              ("arrive_tif", "string"), ("dv_kind", "string"),
              ("attempts", "int"), ("radius_m", "real"),
              ("res_in_grid", "string"), ("cascade", "string"),
              ("n_cascade", "int"), ("sim_notes", "string"),
              ("base_run", "string"), ("base_cfs", "real"),
              ("base_max_m", "real"), ("incr_max_m", "real"),
              ("incr_tif", "string"), ("buildings", "string")]
CLIP_EDGE_WARNING = ("flood reached the edge of the cached clip and 'Terrain for larger clips' is "
                     "'Cached clips only', so the clip could not grow: the flood extent, depths "
                     "and consequences may be TRUNCATED (hazard can be understated). Re-run with "
                     "'USGS 3DEP service' or 'Local DEM folder'")
BASE_KEYS = ("base_depth", "base_vel", "incr_depth")
SIM_META_KEYS = ("edge_flag", "cascade", "sim_s", "run_s", "radius_m", "attempts", "dv_kind", "reservoir_in_grid",
                 "buildings", "baseline_cfs", "corridor_hw_m",
                 "buildings_text", "cascade_text", "n_cascade",
                 "inputs")                     # input_digest of the run that wrote the rasters
_TOOL_NOTES = ("US rasters", "US raster write failed", "polygon write failed")
SCENARIOS = ("td", "sd")
TERRAIN_SOURCES = ("cache", "3dep", "local")
CASCADE = ("off", "flag", "breach")
DEFAULTS = dict(engine="builtin", scenario="td", grid_m=10.0, simh=4.0, simmax=12.0, corridor=True,
                corrw_ft=5280.0, cascade="flag", ndef=0.05, nmult=1.0, workers=1, tmo_min=120.0,
                skiptri=True, keep=False, baseline=False, baseline_cfs=0.0, buildings="none",
                building_raise_ft=10.0, building_n=0.15, lid="structure_id")


# What one dam's flood is computed from, besides the terrain and the options (input_digest).
CASE_KEYS = ("breach_xy", "flow_az", "t", "q", "hb_m", "bb_m", "bavg_m", "vw_m3", "tf_s", "start_elev",
             "invert", "dam_line_xy", "pool_elev", "v_below_m3", "others", "_streams", "_protect", "_roads",
             "_bld")
_OPTS_NOT_HASHED = ("workdir", "keep", "threads_per_run")


def _file_stamp(path):
    """[path, size, mtime_ns] of a file, or None."""
    try:
        st = os.stat(path)
    except (OSError, TypeError, ValueError):
        return None
    return [os.path.abspath(path), st.st_size, st.st_mtime_ns]


def _digestable(o):
    if isinstance(o, np.ndarray):
        a = np.ascontiguousarray(o)
        return ["ndarray", str(a.dtype), list(a.shape), hashlib.sha256(a.tobytes()).hexdigest()]
    if hasattr(o, "item"):
        return o.item()
    if hasattr(o, "tolist"):
        return o.tolist()
    return str(o)


def input_digest(rec, opts, tsrc, clip_path):
    """sha256 of what one dam's flood is computed from.

    The case (hydrograph, breach point, direction and parameters, dam line,
    pool and storage below it, the nearby streams, protected lines, roads and
    buildings, the cascade candidates), the run options, the terrain source,
    the cached clip's size and mtime, and the core version. Written to
    <id>_<scen>_sim.json as "inputs"; the cached rasters are reused only
    while it matches, so a rerun after a changed hydrograph, terrain or
    breach parameter simulates again instead of reporting the old flood as
    "cached" (#48).
    """
    payload = {
        "case": {k: rec.get(k) for k in CASE_KEYS},
        "opts": {k: v for k, v in opts.items() if k not in _OPTS_NOT_HASHED},
        "terrain_source": tsrc,
        "clip": _file_stamp(clip_path) if clip_path else None,
        "core_version": CORE_VERSION,
    }
    raw = json.dumps(payload, sort_keys=True, default=_digestable).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def clip_edge_warning(edge, tsrc):
    """run_breach_sim.py lines 115-119."""
    return CLIP_EDGE_WARNING if edge and tsrc == "cache" else None


def _sim_meta_path(outdir, dam_id, scen):
    return os.path.join(outdir, "{}_{}_sim.json".format(dam_id, scen))


def _jsonable(o):
    if hasattr(o, "item"):
        return o.item()
    if hasattr(o, "tolist"):
        return o.tolist()
    return str(o)


def write_sim_meta(path, r):
    """run_breach_sim.py lines 156-167, plus the core version that wrote it."""
    try:
        meta = {k: r.get(k) for k in SIM_META_KEYS if r.get(k) is not None}
        meta["notes"] = [n for n in r.get("notes") or [] if not str(n).startswith(_TOOL_NOTES)]
        meta["core_version"] = CORE_VERSION
        tmp = path + ".part"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, default=_jsonable)
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - the rasters are the result
        pass


def read_sim_meta(path):
    """run_breach_sim.py lines 170-178."""
    try:
        with open(path, encoding="utf-8") as fh:
            meta = json.load(fh)
        return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError):
        return {}


def previous_sim_rows(dest, scen):
    """run_breach_sim.py lines 181-231. Pure sqlite3."""
    path = str(dest or "").split("|")[0]
    if not path.lower().endswith(".gpkg") or not os.path.isfile(path):
        return {}
    out = {}
    try:
        con = sqlite3.connect("file:{}?mode=ro".format(path), uri=True)
    except sqlite3.Error:
        return {}
    try:
        for (table,) in con.execute("SELECT table_name FROM gpkg_contents WHERE data_type = 'features'").fetchall():
            q = '"{}"'.format(table.replace('"', '""'))
            cols = [c[1] for c in con.execute("PRAGMA table_info({})".format(q))]
            if not {"dam_id", "sim_status"} <= set(cols):
                continue
            want = [c for c in ("dam_id", "sim_status", "scenario", "edge_flag", "sim_h", "sim_run_s", "dv_kind",
                                "attempts", "radius_m", "res_in_grid", "buildings", "n_cascade", "cascade",
                                "sim_notes") if c in cols]
            for row in con.execute("SELECT {} FROM {}".format(", ".join('"{}"'.format(c) for c in want), q)):
                v = dict(zip(want, row))
                if str(v.get("sim_status")) not in ("ok", "cached") or (v.get("scenario") or scen) != scen:
                    continue
                r = {}
                if v.get("edge_flag") in ("YES", "no"):
                    r["edge_flag"] = v["edge_flag"] == "YES"
                if v.get("sim_h"):
                    r["sim_s"] = float(v["sim_h"]) * 3600.0
                for src, dst in (("sim_run_s", "run_s"), ("dv_kind", "dv_kind"), ("attempts", "attempts"),
                                 ("radius_m", "radius_m")):
                    if v.get(src) not in (None, ""):
                        r[dst] = v[src]
                if v.get("res_in_grid") in ("yes", "no"):
                    r["reservoir_in_grid"] = v["res_in_grid"] == "yes"
                if v.get("buildings"):
                    r["buildings_text"] = v["buildings"]
                if v.get("cascade"):
                    r["cascade_text"], r["n_cascade"] = v["cascade"], v.get("n_cascade")
                r["notes"] = [n for n in str(v.get("sim_notes") or "").split("; ")
                              if n and not n.startswith(_TOOL_NOTES)]
                out[str(v["dam_id"])] = r
            break
    except sqlite3.Error:
        return {}
    finally:
        con.close()
    return out


def _xy_in_crs(xy, epsg):
    """run_breach_sim.py lines 264-271: breach points are EPSG:5070; a tile is tested in its own CRS."""
    if not xy or not epsg or epsg == "EPSG:5070":
        return xy
    code = int(str(epsg).split(":")[-1])
    ct = io.transformer(io.epsg_srs(io.ALBERS), code)
    if ct is None:
        return xy
    p = ct.TransformPoint(float(xy[0]), float(xy[1]))
    return (p[0], p[1])


def _structures_gate(bld, cases, radius_m):
    """run_breach_sim.py lines 274-312."""
    title = "Structures in the study extent"
    if bld is None:
        return sg.check("ok", title, "no structure layer")
    if not io.known_srs(bld.srs):
        return sg.check("fail", title,
                        "the structure layer has no CRS, so its coordinates cannot be "
                        "compared with the study extent",
                        "Set the layer CRS. This is a missing CRS, not an extent mismatch.")
    # Every dam skipped (all triage clears) or without a breach point: no dam is
    # simulated, so there is no study extent to compare the structures with.
    if not any(not rec.get("skip") and rec.get("breach_xy") for rec in cases):
        return sg.check("ok", title, "no dam is simulated (every dam is skipped), so no study extent is checked")
    inside = False
    fa = gis.from_albers(bld)
    for rec in cases:
        if rec.get("skip") or not rec.get("breach_xy"):
            continue
        x, y = rec["breach_xy"]
        for _f in gis.features_in_albers_box(bld, (x - radius_m, y - radius_m, x + radius_m, y + radius_m), fa):
            inside = True
            break
        if inside:
            break
    if inside:
        return sg.check("ok", title, "at least one structure falls in a dam study extent")
    if not bld.featureCount():
        return sg.check("ok", title, "the structure layer is empty")
    return sg.check("fail", title,
                    "structures were supplied and none fall in the study extent "
                    "(this is an extent mismatch, not a missing CRS)",
                    "Use the structures that fall in this dam's flood extent.")


def _write_flood_polygons(outdir, dam_id, scen, r):
    """run_breach_sim.py lines 316-387."""
    from osgeo import gdal, ogr, osr
    gt = r["gt"]
    depth = np.asarray(r["depth"], float)
    wet = np.isfinite(depth) & (depth >= 0.3048)

    def polygonize(mask, path, field, value):
        if not np.any(mask):
            return
        drv = gdal.GetDriverByName("MEM")
        ds = drv.Create("", mask.shape[1], mask.shape[0], 1, gdal.GDT_Byte)
        if ds is None:
            raise RuntimeError("GDAL could not make a mask raster: " + (gdal.GetLastErrorMsg() or "unknown error"))
        ds.SetGeoTransform(gt)
        ds.SetProjection("EPSG:5070")
        m8 = np.ascontiguousarray(mask.astype("uint8"))
        ds.GetRasterBand(1).WriteRaster(0, 0, mask.shape[1], mask.shape[0], m8.tobytes())
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(5070)
        mdrv = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
        mds = mdrv.CreateDataSource("")
        mlyr = mds.CreateLayer("poly", srs, ogr.wkbPolygon)
        mlyr.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))
        if gdal.Polygonize(ds.GetRasterBand(1), ds.GetRasterBand(1), mlyr, 0, [], callback=None) != 0:
            raise RuntimeError("GDAL could not polygonize {}: {}".format(path, gdal.GetLastErrorMsg() or "unknown error"))
        vdrv = ogr.GetDriverByName("GeoJSON")
        if os.path.exists(path):
            vdrv.DeleteDataSource(path)
        vds = vdrv.CreateDataSource(path)
        if vds is None:
            raise RuntimeError("GDAL could not write {}: {}".format(path, gdal.GetLastErrorMsg() or "unknown error"))
        lyr = vds.CreateLayer("flood", srs, ogr.wkbPolygon)
        lyr.CreateField(ogr.FieldDefn(field, ogr.OFTString))
        lyr.CreateField(ogr.FieldDefn("dam_id", ogr.OFTString))
        defn = lyr.GetLayerDefn()
        for mfeat in mlyr:
            geom = mfeat.GetGeometryRef()
            if geom is None:
                continue
            f = ogr.Feature(defn)
            f.SetGeometry(geom.Clone())
            f.SetField(field, value)
            f.SetField("dam_id", dam_id)
            if lyr.CreateFeature(f) != 0:
                raise RuntimeError("GDAL could not write a feature to {}: {}".format(
                    path, gdal.GetLastErrorMsg() or "unknown error"))
            f = None
        vds = None
        mds = None
        ds = None

    stem = os.path.join(outdir, "{}_{}".format(dam_id, scen))
    polygonize(wet, stem + "_extent.geojson", "kind", "extent")
    vel = r.get("vel")
    if vel is not None:
        vel = np.asarray(vel, float)
        for lo, hi, label in ((0.0, 0.61, "0-2 ft/s"), (0.61, 1.52, "2-5 ft/s"), (1.52, 1e9, "over 5 ft/s")):
            polygonize(wet & np.isfinite(vel) & (vel >= lo) & (vel < hi),
                       stem + "_vel_" + label.split()[0] + ".geojson", "class", label)
    arr = r.get("arrive_h")
    if arr is not None:
        arr = np.asarray(arr, float)
        for h in (0.5, 1, 2, 4, 8):
            polygonize(np.isfinite(arr) & (arr >= 0) & (arr <= h),
                       stem + "_arrive_{:g}h.geojson".format(h), "within_hr", str(h))


def _write_us_rasters(outdir, dam_id, r):
    """run_breach_sim.py lines 394-431: feet / ft/s copies with the Runner's names, for Hazard."""
    if r.get("depth") is None or r.get("gt") is None:
        return None
    dest = os.path.join(outdir, str(dam_id))
    os.makedirs(dest, exist_ok=True)
    gt = r["gt"]
    names = (
        ("depth", "Depth (Max).tif", 1.0 / FT),
        ("vel", "Velocity (Max).tif", 1.0 / FT),
        ("dv", "D x V (Max).tif", 1.0 / (FT * FT)),
        ("arrive_h", "Arrival Time.tif", 1.0),
    )
    wrote = []
    for key, name, scale in names:
        a = r.get(key)
        if a is None:
            continue
        arr = np.asarray(a, float)
        if key != "arrive_h":
            arr = np.where(np.isfinite(arr) & (arr > -9000), arr * scale, np.nan)
        gis.write_tif(os.path.join(dest, name), arr, gt, nodata=gu.NODATA if key == "arrive_h" else None)
        wrote.append(name)
    if wrote:
        with open(os.path.join(dest, "UNITS.txt"), "w", encoding="utf-8") as f:
            f.write("Depth (Max).tif: feet\n"
                    "Velocity (Max).tif: ft/s\n"
                    "D x V (Max).tif: ft^2/s\n"
                    "Arrival Time.tif: hours\n"
                    "The *_depth.tif working grids in the parent folder are metres.\n")
    return dest if wrote else None


def _opt(dam, key, default):
    value = dam.get(key)
    return default if value is None or value == "" else value


def run(dam, work, reach, fetch=None):
    """Write 7_simulations.gpkg and the rasters in 7_simulations/."""
    from damsuite_core.screening.chain import ChainError

    dam = dam or {}
    log = cm.Log()
    dams_uri = dam.get("dams") or io.output_file(work, "6", "OUT") or io.output_file(work, "5", "OUT")
    if not dams_uri:
        raise ChainError("no dams layer for the flood step (step 6 or 5 output)")
    bpts_uri = dam.get("breach_points") or io.output_file(work, "4", "OUTP")
    if not bpts_uri:
        raise ChainError("no breach points for the flood step (step 4 output)")
    dams = io.read_layer(dams_uri)
    bpts = io.read_layer(bpts_uri)
    demdir = dam.get("demdir") or io.output_path(work, "2", "OUT")
    local = dam.get("local_dem") or ""
    # Nick, 2026-12-16: larger clips download USGS 3DEP (as the plugin tool's H3 default does),
    # at the run's terrain resolution. "cache" stays available as the offline choice.
    tsrc = str(dam.get("larger_clips") or ("local" if local else "3dep")).lower()
    if tsrc not in TERRAIN_SOURCES:
        raise ChainError("larger_clips must be one of {}".format(", ".join(TERRAIN_SOURCES)))
    engine = str(_opt(dam, "engine", DEFAULTS["engine"]))
    if engine not in rn.ENGINES:
        raise ChainError("engine must be one of {}".format(", ".join(rn.ENGINES)))
    exe = dam.get("exe") or None
    scen = str(_opt(dam, "scenario", DEFAULTS["scenario"]))
    if scen not in SCENARIOS:
        raise ChainError("scenario must be td or sd")
    curves = dam.get("curves") or io.output_path(work, "3", "CURVES")
    if not os.path.isdir(curves):
        curves = ""
    cell = float(_opt(dam, "grid_m", DEFAULTS["grid_m"]))
    simh = float(_opt(dam, "simh", DEFAULTS["simh"]))
    simmax = float(_opt(dam, "simmax", DEFAULTS["simmax"]))
    corr = bool(_opt(dam, "corridor_sim", DEFAULTS["corridor"]))
    corrw = io.feet_or_metres(dam, "corrw_ft", "corrw_m", DEFAULTS["corrw_ft"])
    if dam.get("rmax_ft") not in (None, ""):
        rmax = float(dam["rmax_ft"]) * FT
    else:
        rmax = float(reach) * MI_M
    streams = gis.open_optional(dam, work, "streams", ("streams.gpkg",), "streams")
    roadcut = io.read_layer(dam["roadcut"]) if dam.get("roadcut") else None
    damlines = gis.open_optional(dam, work, "dam_lines", ("dam_lines.gpkg",), "dam_lines")
    keep = gis.open_optional(dam, work, "finder_dams", (), None)
    lid = dam.get("line_id_field") or DEFAULTS["lid"]
    cascade = str(_opt(dam, "cascade", DEFAULTS["cascade"]))
    if cascade not in CASCADE:
        raise ChainError("cascade must be off, flag or breach")
    nlcd_src = dam.get("nlcd") or None
    ndef = float(_opt(dam, "manning_n", DEFAULTS["ndef"]))
    nmult = float(_opt(dam, "n_mult", DEFAULTS["nmult"]))
    workers = int(_opt(dam, "workers", DEFAULTS["workers"]))
    tmo = float(_opt(dam, "tmo_min", DEFAULTS["tmo_min"])) * 60.0
    skiptri = bool(_opt(dam, "skip_triage", DEFAULTS["skiptri"]))
    keep_raw = bool(_opt(dam, "keep_raw", DEFAULTS["keep"]))
    baseline = bool(_opt(dam, "baseline", DEFAULTS["baseline"]))
    base_cfs = float(_opt(dam, "baseline_cfs", DEFAULTS["baseline_cfs"]))
    bmode = str(_opt(dam, "buildings", DEFAULTS["buildings"]))
    if bmode not in rn.BUILDING_MODES:
        raise ChainError("buildings must be one of {}".format(", ".join(rn.BUILDING_MODES)))
    # workflow.py step "7" passes BLD only with a buildings mode. The chain's dam dict
    # carries structures for triage and classify, so they are not read here otherwise.
    bld = gis.open_optional(dam, work, "structures", ("structures.gpkg",), "structures") if (
        bmode != "none") else None
    raise_m = float(_opt(dam, "building_raise_ft", DEFAULTS["building_raise_ft"])) * rn.FT
    bld_n = float(_opt(dam, "building_n", DEFAULTS["building_n"]))
    outdir = dam.get("sim_dir") or io.output_path(work, "7", "OUTDIR")
    if bmode != "none" and bld is None:
        log.reportError("Buildings: no footprint layer (BLD) given - bare terrain is used.")
        bmode = "none"
    if bmode != "none" and not any(f.geometry().kind() == "polygon" for f in bld.features[:50]):
        log.reportError("Buildings: the footprint layer is not a polygon layer - points/lines are "
                        "ignored; bare terrain is used.")
        bmode = "none"
    if baseline:
        log.pushInfo("No-breach baseline on: steady ambient flow {:g} cfs at the dam site".format(base_cfs))
    if engine.startswith("lisflood") and not (exe and os.path.exists(exe)):
        raise ChainError("The LISFLOOD-FP engines need the LISFLOOD-FP executable; "
                         "choose a built-in engine or give the executable.")
    os.makedirs(outdir, exist_ok=True)
    workdir = os.path.join(outdir, "_work")
    os.makedirs(workdir, exist_ok=True)
    loader = gis.TerrainLoader(demdir, tsrc, local, workdir, log=log.pushInfo, fetch=fetch)

    names = dams.fields().names()

    def get(f, k, c=None):
        return cm.fval(f, names, k, c)
    b2a = gis.to_albers(bpts)
    bmap = {}
    for b in bpts.features:
        g = b.geometry()
        g.transform(b2a)
        p = gis.rep_point(g)
        if p is None:
            continue
        az = b["flow_az"]
        bmap[str(b["dam_id"])] = (p, None if az in (None, "") else float(az))
    if lid and damlines is not None and lid not in damlines.fields().names():
        lid = None

    out_defs = list(dams.field_defs) + [(nm, kind) for nm, kind in NEW_FIELDS if nm not in names]
    dest = dam.get("sim_out") or io.output_path(work, "7", "OUT")
    earlier = previous_sim_rows(dest, scen)

    feats, cases, hydro = {}, [], {}
    for f in dams.features:
        dam_id = str(get(f, "dam_id") or f.id())
        feats[dam_id] = f
        csvp = get(f, "{}_csv".format(scen))
        if csvp and os.path.exists(str(csvp)):
            hydro[dam_id] = sio.read_hydrograph_csv(str(csvp))
    for dam_id, f in feats.items():
        rec = {"dam_id": dam_id, "skip": None}
        tri = str(get(f, "tri_result") or "")
        nf, nf_why = cm.no_flood(f, names)
        ex, ex_why = cm.excluded(f, names)
        flag_e, flag_why = cm.flagged(f, names)
        if flag_e:
            rec["skip"] = "flagged"
            rec["why"] = flag_why
        elif ex:
            rec["skip"] = "excluded"
            rec["why"] = ex_why
        elif nf:
            rec["skip"] = "noflood"
            rec["why"] = nf_why
        elif skiptri and tri == "clear" and str(get(f, "tri_audit") or "") != "yes":
            rec["skip"] = "triage"
        elif dam_id not in hydro:
            rec["skip"] = "no {} hydrograph (tool 5 skipped this dam)".format(scen)
        elif dam_id not in bmap or bmap[dam_id][1] is None:
            rec["skip"] = "no breach point / flow direction (tool 4)"
        if rec["skip"]:
            cases.append(rec)
            continue
        bxy, az = bmap[dam_id]
        t, q = hydro[dam_id]
        reach_m = rmax + 500.0
        st = [a for _, arrs in gis.lines_near(streams, bxy, reach_m) for a in arrs] if streams else []
        rc = [a for _, arrs in gis.lines_near(roadcut, bxy, reach_m) for a in arrs] if roadcut else None
        dl = gis.lines_near(damlines, bxy, reach_m, lid) if damlines is not None else []
        own_sid = dam_id[4:] if dam_id.startswith("DWR-") else None
        own, others = None, []
        for key, arrs in dl:
            k = str(key).split(".")[0]
            if own_sid is not None and k == own_sid and own is None:
                own = max(arrs, key=len)
                continue
            od = {"dam_id": "DWR-{}".format(k), "line_xy": max(arrs, key=len)}
            if od["dam_id"] in bmap and od["dam_id"] in hydro and bmap[od["dam_id"]][1] is not None:
                of = feats[od["dam_id"]]
                od.update({"breach_xy": bmap[od["dam_id"]][0], "flow_az": bmap[od["dam_id"]][1],
                           "t": hydro[od["dam_id"]][0], "q": hydro[od["dam_id"]][1],
                           "hb_m": get(of, "{}_hb_m".format(scen), float),
                           "bb_m": get(of, "{}_bb_m".format(scen), float)})
            others.append(od)
        if own is None and dl:
            best = min(((np.min(np.hypot(a[:, 0] - bxy[0], a[:, 1] - bxy[1])), a)
                        for _, arrs in dl for a in arrs), key=lambda x: x[0])
            if best[0] < 300:
                own = best[1]
        protect = [o["line_xy"] for o in others] + ([own] if own is not None else [])
        protect += gis.protect_near(keep, bxy, reach_m)
        pool = get(f, "est_pool_m", float)
        v_below = None
        if curves and pool is not None:
            cp = os.path.join(curves, "curve_{}.csv".format(dam_id))
            if os.path.exists(cp):
                d = np.loadtxt(cp, delimiter=",", skiprows=1, ndmin=2)
                v_below = float(np.interp(pool, d[:, 0], d[:, 1]))
        tf_min = get(f, "{}_tf_min".format(scen), float)
        rec["_bld"] = gis.polys_near(bld, bxy, reach_m) if bmode != "none" else None
        rec.update({"breach_xy": bxy, "flow_az": az, "t": t, "q": q,
                    "hb_m": get(f, "{}_hb_m".format(scen), float), "bb_m": get(f, "{}_bb_m".format(scen), float),
                    "bavg_m": get(f, "{}_bavg_m".format(scen), float), "vw_m3": get(f, "{}_vw_m3".format(scen), float),
                    "tf_s": tf_min * 60.0 if tf_min else None,
                    "start_elev": get(f, "{}_start_m".format(scen), float), "invert": get(f, "base_m", float),
                    "dam_line_xy": own, "pool_elev": pool, "v_below_m3": v_below,
                    "others": others if cascade != "off" else [],
                    "_streams": st, "_protect": protect, "_roads": rc})
        cases.append(rec)

    gate = []
    folder = local or demdir
    tiles = terr.list_local_tiles(folder) if folder and os.path.isdir(folder) else []
    if tiles:
        gate.append(sg.one_crs([sg.raster_info(p)["epsg"] for p in tiles]))
    else:
        gate.append(sg.check("fail", "DEM covers the dam", "no terrain tiles in {}".format(folder or "(none)"),
                             "Point the run at a folder of DEM tiles."))
    if engine.startswith("lisflood"):
        gate.append(sg.lisflood_smoke(exe, os.path.join(workdir, "_smoke")))
    for rec in cases:
        if rec.get("skip"):
            continue
        stats = sg.hydro_stats(rec.get("t"), rec.get("q"))
        log.pushInfo("{}: {}".format(rec["dam_id"], stats["detail"]))
        if stats["status"] == "fail":
            gate.append(stats)
        if tiles:
            epsg = sg.raster_info(tiles[0])["epsg"]
            try:
                xy = _xy_in_crs(rec.get("breach_xy"), epsg)
            except Exception as e:
                cover = sg.check("fail", "DEM covers the dam",
                                 "could not put the dam into {}: {}".format(epsg, e),
                                 "Use one CRS for the dam point and the terrain.")
            else:
                cover = sg.dem_covers_files(tiles, xy)
            log.pushInfo("{}: {}".format(rec["dam_id"], cover["detail"]))
            if cover["status"] == "fail":
                gate.append(cover)
    gate.append(_structures_gate(bld, cases, rmax))
    for item in gate:
        log.pushInfo("{} {}: {}".format(item["status"].upper(), item["title"], item["detail"]))
    try:
        sg.raise_on_fail(gate)
    except RuntimeError as e:
        raise ChainError(str(e))

    opts = dict(engine=engine, exe=exe, cell="auto" if cell <= 0 else cell, corridor=corr,
                corridor_hw_m=corrw, radius_m=None, radius_max_m=rmax,
                sim_s=simh * 3600.0 if simh > 0 else None, sim_max_s=simmax * 3600.0,
                manning_default=ndef, n_mult=nmult, timeout_s=tmo,
                cascade="breach" if cascade == "breach" else "flag", workdir=workdir, keep=keep_raw,
                threads_per_run=1, baseline=baseline, baseline_cfs=base_cfs, buildings=bmode,
                building_raise_m=raise_m, building_n=bld_n)

    def paths(dam_id):
        b = os.path.join(outdir, "{}_{}".format(dam_id, scen))
        return {k: "{}_{}.tif".format(b, k) for k in ("depth", "vel", "dv", "arrive") + BASE_KEYS}

    MAIN = ("depth", "vel", "dv", "arrive")

    def worker(rec):
        dam_id = rec["dam_id"]
        if rec.get("skip"):
            if rec["skip"] == "noflood":
                return {"dam_id": dam_id, "status": "noflood", "notes": ["no breach flood: " + rec.get("why", "")]}
            if rec["skip"] == "excluded":
                return {"dam_id": dam_id, "status": "excluded", "notes": [rec.get("why", "")]}
            if rec["skip"] == "flagged":
                return {"dam_id": dam_id, "status": "flagged",
                        "notes": [rec.get("why", "") + "; breach flood not simulated"]}
            return {"dam_id": dam_id, "status": "triage" if rec["skip"] == "triage" else "FAILED",
                    "notes": [] if rec["skip"] == "triage" else [rec["skip"]]}
        pth = paths(dam_id)
        need = MAIN + (BASE_KEYS if baseline else ())
        digest = input_digest(rec, opts, tsrc, loader._cached(dam_id))
        meta_p = _sim_meta_path(outdir, dam_id, scen)
        meta = read_sim_meta(meta_p) if all(os.path.exists(pth[k]) for k in need) else None
        if meta is not None and not meta and earlier.get(dam_id):
            meta = earlier[dam_id]
            write_sim_meta(meta_p, meta)
        # Rasters from a run that recorded its inputs are reused only while those match;
        # rasters without a record (an older core, the plugin tool) are reused as before.
        stale = bool(meta) and meta.get("inputs") not in (None, digest)
        if stale:
            log.pushInfo("{}: the cached flood rasters were made from other inputs (hydrograph, terrain, "
                         "breach parameters or options); simulating again".format(dam_id))
        if meta is not None and not stale:
            out = {"dam_id": dam_id, "status": "cached", "notes": [], "cascade": [], "base_run": False}
            out.update(meta or {})
            out["notes"] = list(out.get("notes") or [])
            out["cascade"] = list(out.get("cascade") or [])
            for k in MAIN:
                out[k if k != "arrive" else "arrive_h"], out["gt"] = gis.read_tif(pth[k])
            out["cell_m"] = abs(out["gt"][1])
            if all(os.path.exists(pth[k]) for k in BASE_KEYS):
                for k in BASE_KEYS:
                    out[k] = gis.read_tif(pth[k])[0]
                out["base_run"] = True
            try:
                d = _write_us_rasters(outdir, dam_id, out)
                if d:
                    out["notes"].append("US rasters (ft, ft/s) in " + d)
            except Exception as exc:
                out["notes"].append("US raster write failed: {}".format(exc))
            if not (meta or {}).get("inputs"):
                out["notes"].append("cached flood from a run that did not record its inputs; they were not checked")
            return out
        cached_half = None
        cached = loader._cached(dam_id)
        if cached:
            ds = cm.gdal_open(cached)
            g = ds.GetGeoTransform()
            cached_half = 0.5 * min(ds.RasterXSize * g[1], ds.RasterYSize * abs(g[5])) - 50.0
            dem_cell = abs(g[1])
            ds = None
        else:
            dem_cell = 1.0
        radius0 = dm.first_clip_radius_m(rec.get("vw_m3"), rmax, cached_half)
        logs = []

        def note(m):
            logs.append(m)
            log.pushInfo(m)

        def load_dem(center, half, c):
            return loader.load(dam_id, center, half, c, rec["_streams"], rec["_protect"], rec["_roads"], log=note,
                               source_cell=dem_cell)

        def terrain_fetch(case, radius):
            if tsrc == "cache":
                raise RuntimeError("cached clips only; no 3DEP refill")
            loader.load(case["dam_id"], case["breach_xy"], radius, cell,
                        case.get("_streams") or (), case.get("_protect") or (),
                        case.get("_roads"), log=note, source_cell=dem_cell)

        def load_man(gt, shape):
            if nlcd_src is None:
                return None
            return sio.manning_from_nlcd(gis.warp_to_grid(nlcd_src, gt, shape), ndef)
        r0 = min(max(radius0, 300.0), rmax)
        if cached_half is None and r0 > 1500.0 + 1.0:
            note("{}: first clip {:.0f} m (no cached terrain; reservoir above 5,000 ac-ft)".format(dam_id, r0))

        o = dict(opts, radius_m=r0, radius_max_m=rmax if tsrc != "cache" else r0, dem_cell=dem_cell,
                 bld_polys=rec.get("_bld"), terrain_fetch=terrain_fetch if tsrc != "cache" else None)
        r = rn.simulate(rec, load_dem, load_man, o, log=note)
        r["log"] = logs
        r["inputs"] = digest
        if r.get("depth") is not None and r.get("gt") is not None:
            for k, key in (("depth", "depth"), ("vel", "vel"), ("dv", "dv"), ("arrive", "arrive_h")):
                if r.get(key) is None:
                    continue
                gis.write_tif(pth[k], r[key], r["gt"], nodata=gu.NODATA if k == "arrive" else None)
            if r.get("base_run"):
                for k in BASE_KEYS:
                    if r.get(k) is not None:
                        gis.write_tif(pth[k], r[k], r["gt"])
            write_sim_meta(_sim_meta_path(outdir, dam_id, scen), r)
            try:
                _write_flood_polygons(outdir, dam_id, scen, r)
            except Exception as exc:
                r.setdefault("notes", []).append("polygon write failed: {}".format(exc))
            try:
                d = _write_us_rasters(outdir, dam_id, r)
                if d:
                    r.setdefault("notes", []).append("US rasters (ft, ft/s) in " + d)
            except Exception as exc:
                r.setdefault("notes", []).append("US raster write failed: {}".format(exc))
        return r

    counts = {"ok": 0, "cached": 0, "triage": 0, "noflood": 0, "excluded": 0, "flagged": 0, "FAILED": 0,
              "cancelled": 0}
    rows = []
    summary = {}

    def on_done(rec, r):
        f = feats[rec["dam_id"]]
        a = {nm: f[nm] for nm in names}
        st = r.get("status", "FAILED")
        counts[st] = counts.get(st, 0) + 1
        a["scenario"] = scen
        a["sim_status"] = st
        a["sim_engine"] = engine if st in ("ok", "cached") else None
        notes = list(dict.fromkeys(r.get("notes") or []))
        carried = " ".join(str(get(f, k) or "") for k in ("stor_notes", "status", "source", "brch_notes"))
        if PROPOSED_PHRASE in carried and PROPOSED_PHRASE not in " ".join(notes):
            notes.insert(0, PROPOSED_PHRASE)
        a["sim_notes"] = "; ".join(notes)
        one = {"status": st, "notes": notes}
        if st in ("ok", "cached"):
            pth = paths(rec["dam_id"])
            depth, vel, dv = r["depth"], r["vel"], r["dv"]
            cellm = r.get("cell_m") or abs(r["gt"][1])
            valid = depth > gu.NODATA + 1
            edge = r.get("edge_flag")
            if edge is None:
                edge = bool(sio.edge_flooded(np.where(valid, depth, 0)))
            a["sim_cell_m"] = cellm
            a["sim_h"] = (r.get("sim_s") or 0) / 3600.0 or None
            a["sim_run_s"] = r.get("run_s")
            a["edge_flag"] = "YES" if edge else "no"
            cw = clip_edge_warning(edge, tsrc)
            if cw:
                log.pushWarning("dam {}: {}".format(rec["dam_id"], cw))
                if cw not in notes:
                    notes.append(cw)
                a["sim_notes"] = "; ".join(notes)
            a["max_depth_m"] = float(np.max(depth))
            a["max_vel_ms"] = float(np.max(vel))
            a["max_dv_m2s"] = float(np.max(dv))
            a["area_ha"] = float((depth > 0.05).sum() * cellm * cellm / 1e4)
            for k in ("depth", "vel", "dv", "arrive"):
                a["{}_tif".format(k)] = pth[k]
            a["dv_kind"] = r.get("dv_kind")
            a["attempts"] = r.get("attempts")
            a["radius_m"] = r.get("radius_m")
            a["res_in_grid"] = "yes" if r.get("reservoir_in_grid") else "no"
            if r.get("base_run"):
                a["base_run"] = "yes"
                a["base_cfs"] = r.get("baseline_cfs", base_cfs if baseline else None)
                a["base_max_m"] = float(np.max(r["base_depth"]))
                a["incr_max_m"] = float(np.max(r["incr_depth"]))
                a["incr_tif"] = pth["incr_depth"]
            else:
                a["base_run"] = "no"
            b_ = r.get("buildings")
            a["buildings"] = ("{}: {} cells".format(b_["mode"], b_["cells"]) if b_ and b_["mode"] != "none"
                              else "none") if st == "ok" or b_ else r.get("buildings_text")
            cas = r.get("cascade") or []
            if not cas and r.get("cascade_text"):
                a["n_cascade"] = r.get("n_cascade")
                a["cascade"] = r["cascade_text"]
            else:
                a["n_cascade"] = len(cas)
                a["cascade"] = "; ".join(
                    "{} overtopped {:.2f} m at {:.2f} h{}".format(
                        c["dam_id"], c["depth_over_crest_m"], (c["arrival_h"] or 0),
                        " (breached)" if c["breached"] else "") for c in cas)
            one.update({k: a.get(k) for k in ("max_depth_m", "max_vel_ms", "max_dv_m2s", "area_ha", "edge_flag",
                                               "sim_cell_m", "sim_h", "radius_m", "attempts", "dv_kind")})
        elif st == "FAILED":
            log.reportError("dam {}: {}".format(rec["dam_id"], "; ".join(r.get("notes") or [])))
        rows.append((f.geometry(), a))
        summary[rec["dam_id"]] = one

    reach_ft = rmax / FT
    log.pushInfo("Step 7: each dam starts on its cached clip, or 1,500 m when it has none. "
                 "The clip can grow to {:.0f} ft ({:.1f} mi). Time limit {:.0f} min per dam.".format(
                     reach_ft, reach_ft / 5280.0, tmo / 60.0))
    log.pushInfo("{} dams, engine {}, {} at a time".format(len(cases), engine, workers))
    rn.run_batch(cases, worker, workers=workers, on_done=on_done)
    log.pushInfo("simulations: " + ", ".join("{} {}".format(k, v) for k, v in counts.items() if v))
    order = {d: i for i, d in enumerate(feats)}
    rows.sort(key=lambda row: order.get(str(row[1].get("dam_id")), 0))
    io.write_layer(dest, "dams", dams.srs, "point", out_defs, rows)
    return {"out": dest, "outdir": outdir, "n": len(rows), "counts": {k: v for k, v in counts.items() if v},
            "dams": summary, "engine": engine, "terrain": tsrc, "log": log.lines}


def make(fetch=None):
    """A flood step that uses ``fetch`` for 3DEP clips (default_steps(flood=make(f)))."""

    def step(dam, work, reach):
        return run(dam, work, reach, fetch=fetch)

    return step
