"""Run the dam-break flood model for every dam (several at once), with automatic domain handling."""
import os

import numpy as np
from qgis.core import (QgsProcessingParameterFeatureSource,
                       QgsProcessingParameterFile, QgsProcessingParameterString, QgsProcessingParameterEnum,
                       QgsProcessingParameterNumber, QgsProcessingParameterBoolean,
                       QgsProcessingParameterRasterLayer, QgsProcessingParameterFolderDestination,
                       QgsProcessingParameterFeatureSink, QgsProcessingParameterField,
                       QgsFeature, QgsProcessingException, QgsWkbTypes,
                       QgsFeatureRequest, QgsRectangle, QgsCoordinateReferenceSystem,
                       QgsCoordinateTransform, QgsPointXY)

from ..core import solver_io as sio, runner as rn, gridutil as gu, domain as dm
from ..core.proposed import PHRASE as PROPOSED_PHRASE
from . import _common as cm
from ..compat import (FILE_FOLDER, FT_DOUBLE, FT_INT, FT_STRING, GEOM_POLYGON, NUM_DOUBLE, NUM_INT, SRC_LINE, SRC_POINT, SRC_POLYGON)
from ._common import UnitAlgorithm

NEW_FIELDS = [("scenario", FT_STRING), ("sim_status", FT_STRING),
              ("sim_engine", FT_STRING), ("sim_cell_m", FT_DOUBLE),
              ("sim_h", FT_DOUBLE), ("sim_run_s", FT_DOUBLE),
              ("edge_flag", FT_STRING), ("max_depth_m", FT_DOUBLE),
              ("max_vel_ms", FT_DOUBLE), ("max_dv_m2s", FT_DOUBLE),
              ("area_ha", FT_DOUBLE), ("depth_tif", FT_STRING),
              ("vel_tif", FT_STRING), ("dv_tif", FT_STRING),
              ("arrive_tif", FT_STRING), ("dv_kind", FT_STRING),
              ("attempts", FT_INT), ("radius_m", FT_DOUBLE),
              ("res_in_grid", FT_STRING), ("cascade", FT_STRING),
              ("n_cascade", FT_INT), ("sim_notes", FT_STRING),
              # v0.11: no-breach baseline / incremental flood, buildings as obstructions
              ("base_run", FT_STRING), ("base_cfs", FT_DOUBLE),
              ("base_max_m", FT_DOUBLE), ("incr_max_m", FT_DOUBLE),
              ("incr_tif", FT_STRING), ("buildings", FT_STRING)]

def _unsafe_dir(path):
    """The first folder of `path`'s ancestry that another local user could write into (and so
    swap the program): the program's own folder world-writable at all, or any ancestor
    world-writable without the sticky bit. None when the chain is safe (or on Windows, where
    POSIX modes say nothing)."""
    import stat
    if os.name == "nt":
        return None
    d = os.path.dirname(path)
    first = True
    while True:
        try:
            m = os.stat(d).st_mode
        except OSError:
            return d
        if m & stat.S_IWOTH and (first or not m & stat.S_ISVTX):
            return d
        first = False
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def vet_lisflood(path):
    """(absolute real path, None) when `path` is a real, executable file outside any
    world-writable folder, else (None, reason). Audit 2026-10-15: a lisflood found on PATH
    or in a well-known folder was run silently."""
    if not path:
        return None, "no path"
    real = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    if not os.path.isfile(real):
        return None, "{} is not a file".format(real)
    if os.name != "nt" and not os.access(real, os.X_OK):
        return None, "{} is not executable".format(real)
    bad = _unsafe_dir(real)
    if bad:
        return None, "{} is inside a world-writable folder ({})".format(real, bad)
    return real, None


def _find_lisflood(exe, log=None):
    """The configured path (the EXE parameter, else NDBREACH_LISFLOOD) when it is a file;
    else, as a fallback, the first LISFLOOD-FP on PATH or in the usual install folders that
    passes vet_lisflood. Every choice is logged with its resolved absolute path; nothing is run
    silently. Returns the path, or `exe` unchanged when nothing qualifies."""
    log = log or (lambda m: None)
    for given, how in ((exe, "the LISFLOOD-FP executable parameter"),
                       (os.environ.get("NDBREACH_LISFLOOD"), "NDBREACH_LISFLOOD")):
        if given and os.path.isfile(given):
            real = os.path.realpath(os.path.abspath(given))
            log("LISFLOOD-FP: {} (configured by {})".format(real, how))
            return real
        if given:
            log("LISFLOOD-FP: {} from {} is not a file".format(given, how))
    cands = []
    for folder in (os.environ.get("PATH") or "").split(os.pathsep):   # every PATH entry, in order
        for name in ("lisflood", "lisflood.exe"):
            if folder:
                cands.append(os.path.join(folder, name))
    cands += ["/usr/local/bin/lisflood", os.path.expanduser("~/.ndbreach/bin/lisflood")]
    for c in cands:
        if not c or not os.path.exists(c):
            continue
        real, why = vet_lisflood(c)
        if real:
            log("LISFLOOD-FP: not configured; using {} found at {} (set the LISFLOOD-FP "
                "executable to choose it explicitly)".format(real, c))
            return real
        log("LISFLOOD-FP: refused {}: {}".format(c, why))
    return exe


CLIP_EDGE_WARNING = ("flood reached the edge of the cached clip and 'Terrain for larger clips' is "
                     "'Cached clips only', so the clip could not grow: the flood extent, depths "
                     "and consequences may be TRUNCATED (hazard can be understated). Re-run with "
                     "'USGS 3DEP service' or 'Local DEM folder'")


def clip_edge_warning(edge, tsrc):
    """The warning for a run whose flood touched the clip edge with no terrain to grow into
    (tsrc 'cache'), else None. Audit 2026-10-15: the cached-only default stopped such floods at
    the clip edge and the run looked finished."""
    return CLIP_EDGE_WARNING if edge and tsrc == "cache" else None


ENGINES = ["LISFLOOD-FP ACC (fast, local inertial)", "LISFLOOD-FP FV1 (full shallow water)",
           "Built-in (no install; hydrograph injection)",
           "Built-in, reservoir in the grid (gradual breach, like DSS-WISE)",
           # 0.21.0, appended (indices 0-3 unchanged)
           "Boann, fast (ACC; Mac GPU, Intel Arc on Windows, or CPU)"]
TERRAIN = ["Cached clips only (tool 2)", "USGS 3DEP service", "Local DEM folder"]
SCENARIOS = ["td - top of dam (ND standard)", "sd - sunny day"]
EXE_FILTER = "All files (*)"     # the LISFLOOD-FP binary has no extension on macOS / Linux
BUILDINGS = ["Not represented (bare terrain)", "Raise the DEM at building footprints",
             "Manning's n at building footprints"]                  # order = rn.BUILDING_MODES
BASE_KEYS = ("base_depth", "base_vel", "incr_depth")                 # extra rasters when BASELINE is on


#: 0.66.0: what a successful flood knew beyond its rasters, kept beside them as <dam>_<scen>_sim.json, so a dam that
#: comes back 'cached' (a re-run of step 7, e.g. the chain re-running it for another dam's failed flood) keeps its
#: terrain-edge flag, cascade, notes, run times and clip radius instead of a blank row (steps 8 and 10 read them).
SIM_META_KEYS = ("edge_flag", "cascade", "sim_s", "run_s", "radius_m", "attempts", "dv_kind", "reservoir_in_grid",
                 "buildings", "baseline_cfs", "corridor_hw_m",
                 "sim_engine", "boann_version", "boann_device",      # what made the flood (the last two: Boann only)
                 "buildings_text", "cascade_text", "n_cascade",      # these three: carried from an earlier layer
                 "inputs")                                           # flood_inputs of the run that made the rasters
BOANN_NOTE = "flood by Boann"                                  # sim_notes: the version and device of a Boann flood
CACHED_NOTE = "stored flood, not run again"                     # sim_notes: see cached_flood_note
DEEP_NOTE = "water over 10 m deep"                              # sim_notes: see deep_acc_note
DEVICE_SEP = ", then "                  # between the devices of a dam whose runs did not all use the same one
_TOOL_NOTES = ("US rasters", "US raster write failed", "polygon write failed",
               BOANN_NOTE, CACHED_NOTE, DEEP_NOTE)              # written again by each run


def _sim_meta_path(outdir, dam_id, scen):
    return os.path.join(outdir, "{}_{}_sim.json".format(dam_id, scen))


def _jsonable(o):
    if hasattr(o, "item"):                   # numpy scalars
        return o.item()
    if hasattr(o, "tolist"):
        return o.tolist()
    return str(o)


def write_sim_meta(path, r):
    """Keep SIM_META_KEYS and the run's own notes of a flooded dam beside its rasters (never raises)."""
    try:
        import json
        meta = {k: r.get(k) for k in SIM_META_KEYS if r.get(k) is not None}
        meta["notes"] = [n for n in r.get("notes") or [] if not str(n).startswith(_TOOL_NOTES)]
        tmp = path + ".part"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, default=_jsonable)
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - the rasters are the result; this only helps a later re-run
        pass


def read_sim_meta(path):
    """The dict write_sim_meta kept, or {} (no file: rasters made before 0.66.0)."""
    try:
        import json
        with open(path, encoding="utf-8") as fh:
            meta = json.load(fh)
        return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError):
        return {}


def _plain(o):
    if isinstance(o, np.ndarray):
        import hashlib
        return [str(o.dtype), list(o.shape), hashlib.sha256(np.ascontiguousarray(o).tobytes()).hexdigest()]
    return _jsonable(o)


def _digest(what):
    """A short SHA-256 of numbers, texts and arrays."""
    import hashlib
    import json
    return hashlib.sha256(json.dumps(what, sort_keys=True, default=_plain).encode("utf-8")).hexdigest()[:16]


def _content(path):
    """The SHA-256 of a file's content; what is not a file (another kind of layer source) as it is named."""
    from ..damsuite import chain
    name = str(path or "")
    return chain.file_digest(name.split("|")[0]).get("sha256") or name


def flood_inputs(rec, opts, tsrc, clip, mosaic, nlcd):
    """0.84.0: {what: digest} of what one dam's flood is made from. Kept in <dam>_<scen>_sim.json; a stored flood is
    reused only while every digest is the same. `clip`: the dam's cached terrain (by content), `mosaic`: the name of
    the local DEM folder's mosaic (it changes with the folder's files), `nlcd`: the land cover file (by content).
    Left out, as they do not change what was asked for: the engine and its version (cached_flood_note says when they
    differ), the time limit, how many dams run at once, the baseline (its flow is kept as baseline_cfs)."""
    others = rec.get("others") or []
    if opts["cascade"] != "breach":                    # only listed: their own breach does not matter
        others = [{k: od.get(k) for k in ("dam_id", "line_xy")} for od in others]
    built = opts["buildings"] != "none"
    return {
        "breach and hydrograph": _digest([rec.get(k) for k in (
            "breach_xy", "flow_az", "t", "q", "hb_m", "bb_m", "bavg_m", "vw_m3", "tf_s", "start_elev", "invert",
            "pool_elev", "v_below_m3")]),
        "terrain": _digest([_content(clip), tsrc, mosaic]),
        "roughness": _digest([opts["manning_default"], opts["n_mult"], _content(nlcd)]),
        "grid, time and extent": _digest([opts[k] for k in (
            "cell", "sim_s", "sim_max_s", "corridor", "corridor_hw_m", "radius_max_m")]),
        "streams, roads and dam lines": _digest([rec.get(k) for k in (
            "_streams", "_protect", "_roads", "dam_line_xy")] + [opts["cascade"], others]),
        "buildings": _digest([opts[k] for k in ("buildings", "building_raise_m", "building_n")] + [rec.get("_bld")]
                             if built else None)}


def changed_flood_inputs(meta, now, baseline_cfs=None):
    """What a stored flood (`meta`: read_sim_meta) was made from that is not so `now` (flood_inputs), as a list; None
    when it has no record. `baseline_cfs`: the flow of the no-breach baseline when one is asked for."""
    made = meta.get("inputs")
    if not isinstance(made, dict):
        return None
    out = [k for k in now if made.get(k) != now[k]]
    if baseline_cfs is not None and abs((meta.get("baseline_cfs") or 0.0) - baseline_cfs) > 1e-9:
        out.append("baseline flow")
    return out


def _listed(ids):
    return ", ".join(ids[:12]) + (" ..." if len(ids) > 12 else "")


def previous_sim_rows(dest, scen):
    """{dam_id: what step 7's earlier layer at `dest` said about a dam it flooded (sim_status ok / cached) in
    scenario `scen`}, as the keys a worker result carries, for 'cached' dams whose rasters have no
    <dam>_<scen>_sim.json (made before 0.66.0). {} when there is no such GeoPackage. Pure sqlite3, read before
    the new layer replaces the file."""
    import sqlite3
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
            want = [c for c in ("dam_id", "sim_status", "scenario", "sim_engine", "depth_tif", "edge_flag", "sim_h",
                                "sim_run_s", "dv_kind", "attempts", "radius_m", "res_in_grid", "buildings",
                                "n_cascade", "cascade", "sim_notes") if c in cols]
            for row in con.execute("SELECT {} FROM {}".format(", ".join('"{}"'.format(c) for c in want), q)):
                v = dict(zip(want, row))
                if str(v.get("sim_status")) not in ("ok", "cached") or (v.get("scenario") or scen) != scen:
                    continue
                r = {}
                # a 'cached' row written before the engine was kept names the engine chosen for that re-run, not
                # the one that made the rasters: only an 'ok' row says who made the raster it names
                if v["sim_status"] == "ok" and v.get("sim_engine") and v.get("depth_tif"):
                    r["sim_engine"], r["depth_tif"] = v["sim_engine"], v["depth_tif"]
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


def with_earlier_row(meta, row, depth_tif):
    """`meta` (read_sim_meta) filled from the earlier layer's `row` (previous_sim_rows): the whole row when there
    is no meta, else only a missing sim_engine. The row's engine counts only when the row names this very
    `depth_tif`; the layer may be of a run with another output folder."""
    row = dict(row or {})
    made = row.pop("depth_tif", None)
    if not made or os.path.normcase(os.path.abspath(made)) != os.path.normcase(os.path.abspath(depth_tif)):
        row.pop("sim_engine", None)
    if not meta:
        return row
    if not meta.get("sim_engine") and row.get("sim_engine"):
        return dict(meta, sim_engine=row["sim_engine"])
    return meta


def device_kind(device):
    """'CPU', 'CPU (float32)', 'OpenCL GPU', 'OpenCL GPU (float64)' or 'Apple GPU' for a Boann device text: another
    computer's core count is not another device."""
    d = str(device)
    if d.startswith("CPU"):
        return "CPU" if "float64" in d else "CPU (float32)"
    if "(OpenCL" in d:
        return "OpenCL GPU (float64)" if "double precision" in d else "OpenCL GPU"
    return "Apple GPU"


def present_device_kind(available_text):
    """The device_kind Boann ACC would use now: the DAMSAFETY_MF_BACKEND word, else what metalflood.available()
    says of this computer, in the precision DAMSAFETY_MF_PRECISION asks for."""
    word = (os.environ.get("DAMSAFETY_MF_BACKEND") or "auto").lower()
    prec = boann_precision()
    cpu = "CPU (float32)" if prec == "single" else "CPU"
    gpu = "OpenCL GPU (float64)" if prec == "double" else "OpenCL GPU"
    asked = {"cpu": cpu, "cpu32": "CPU (float32)", "opencl": gpu, "metal": "Apple GPU"}.get(word)
    if asked:
        return asked
    if available_text.startswith("Apple GPU"):
        return cpu if prec == "double" else "Apple GPU"          # an Apple GPU has no double
    return gpu if "through OpenCL" in available_text else cpu


def boann_precision():
    """'auto', 'single' or 'double': DAMSAFETY_MF_PRECISION as Boann reads it (Boann 16.1.0), together with the
    device word. ValueError for a word Boann does not know, or a device that has no such precision."""
    from ..core.metalflood import backends as mfb
    try:
        return mfb.choose("auto")[1]
    except mfb.BackendError as e:
        raise ValueError(str(e))


def maybe_old_acc(r):
    """True when a stored flood is, or may be, a Boann ACC run from before 15.0.0 (its depths can be metres too
    high on fine grids, seen at 8 and 10 m cells)."""
    if r.get("sim_engine") not in (None, "gpu"):
        return False
    try:
        return int(str(r.get("boann_version")).split(".")[0]) < 15
    except ValueError:
        return True                              # not recorded


def deep_acc_note(r):
    """The sim_notes entry of a Boann ACC flood over 10 m deep, else "" (Boann puts its own warning only into its
    command line's run.json)."""
    if r.get("sim_engine") != "gpu" or not np.max(r["depth"]) > 10.0:
        return ""
    return (DEEP_NOTE + ": Boann ACC can pile a fast front up far too deep (valleys that fall about 1 in 100 or more, "
            "or a sudden failure), check with Boann FV1 in the Runner before using the depths or a class from them")


def maybe_limited_acc(r):
    """True when a stored flood is a Boann ACC run from 15.0.0 up to 18.0.0 with water over 10 m deep, which those
    versions moved as if it were 10 m deep (maybe_old_acc has the older ones)."""
    return bool(deep_acc_note(r)) and not maybe_old_acc(r) and int(str(r["boann_version"]).split(".")[0]) < 18


def cached_flood_note(r, engine, version=None, kind=None):
    """What a cached dam's stored engine, Boann version and device (`r`) lack or have different from this run's
    (`engine`; for Boann its `version` and device_kind `kind`), as one sim_notes entry; "" when all match."""
    made = r.get("sim_engine")
    diff = []
    if not made:
        diff.append("engine not recorded")
    elif made != engine:
        diff.append("made with engine {}, this run is set to {}".format(made, engine))
    if made == "gpu":
        ver, dev = r.get("boann_version"), r.get("boann_device")
        if not ver:
            diff.append("Boann version not recorded")
        elif engine == "gpu" and ver != version:
            diff.append("made with Boann {}, this is Boann {}".format(ver, version))
        if not dev:
            diff.append("device not recorded")
        elif engine == "gpu" and {device_kind(d) for d in dev.split(DEVICE_SEP)} != {kind}:
            diff.append("ran on {}, a run now would use {}".format(dev, kind))
    return "{} ({})".format(CACHED_NOTE, ", ".join(diff)) if diff else ""


def cached_floods_warning(ids, n_old, outdir, scen, n_limited=0):
    """The one warning for the cached dams `ids` that have a cached_flood_note, `n_old` of them maybe_old_acc and
    `n_limited` maybe_limited_acc."""
    text = ("{} dam(s) kept their stored flood, and its engine, Boann version or device is not this run's or was not "
            "recorded (see sim_notes): {}{}.".format(len(ids), ", ".join(ids[:12]), " ..." if len(ids) > 12 else ""))
    if n_old:
        text += (" {} of them may be from Boann ACC before 15.0.0, whose depths on fine grids (seen at 8 and 10 m "
                 "cells) can be metres too high: run those again.".format(n_old))
    if n_limited:
        text += (" {} of them are from Boann ACC before 18.0.0 and over 10 m deep: they can be too deep near the dam, "
                 "and too shallow and late further down: run those again.".format(n_limited))
    return text + (" Nothing is run again for that alone. To run a dam again, delete its <dam_id>_{}_depth.tif in {} and run "
                   "step 7 again. To run every dam again, choose step 7 under 'Run again from this step' in the "
                   "Screening window, or give a new output folder.".format(scen, outdir))


def _polys_near(source, xy, radius):
    """Exterior rings (EPSG:5070 point lists) of the polygon features of `source` within
    `radius` of xy; point / line features are skipped.  QGIS objects: main thread only."""
    if source is None:
        return []
    ta, fa = cm.to_albers(source), cm.from_albers(source)
    box = fa.transformBoundingBox(QgsRectangle(xy[0] - radius, xy[1] - radius,
                                               xy[0] + radius, xy[1] + radius))
    out = []
    for f in source.getFeatures(QgsFeatureRequest().setFilterRect(box)):
        kind, parts = cm.albers_parts(f, ta)
        if kind == "polygon":
            out.extend(parts)
    return out


def _layer_has_features(source):
    try:
        n = source.featureCount()
    except Exception:
        n = -1
    if n > 0:
        return True
    if n == 0:
        return False
    for _f in source.getFeatures():
        return True
    return False


def _xy_in_crs(xy, epsg, context):
    """Breach points are EPSG:5070. A 26914 tile is tested in its own CRS."""
    if not xy or not epsg or epsg == "EPSG:5070":
        return xy
    tf = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:5070"),
                                QgsCoordinateReferenceSystem(epsg), context.transformContext())
    p = tf.transform(QgsPointXY(xy[0], xy[1]))
    return (p.x(), p.y())


def _structures_gate(bld, cases, radius_m):
    """Fail when a structure layer was given and none of it meets a dam's study box.

    A layer with no CRS is reported as a missing CRS. A layer that has a CRS
    but misses the study box is an extent mismatch, not a CRS problem.
    """
    from ..core import solve_gate as sg
    title = "Structures in the study extent"
    if bld is None:
        return sg.check("ok", title, "no structure layer")
    crs = bld.sourceCrs()
    if crs is None or not crs.isValid():
        return sg.check("fail", title,
                        "the structure layer has no CRS, so its coordinates cannot be "
                        "compared with the study extent",
                        "Set the layer CRS. This is a missing CRS, not an extent mismatch.")
    # Every dam skipped (all triage clears) or without a breach point: no dam is
    # simulated, so there is no study extent to compare the structures with.
    if not any(not rec.get("skip") and rec.get("breach_xy") for rec in cases):
        return sg.check("ok", title, "no dam is simulated (every dam is skipped), so no study extent is checked")
    inside = False
    for rec in cases:
        if rec.get("skip") or not rec.get("breach_xy"):
            continue
        x, y = rec["breach_xy"]
        try:
            box = cm.from_albers(bld).transformBoundingBox(
                QgsRectangle(x - radius_m, y - radius_m, x + radius_m, y + radius_m))
        except Exception:
            continue
        for _f in bld.getFeatures(QgsFeatureRequest().setFilterRect(box)):
            inside = True
            break
        if inside:
            break
    if inside:
        return sg.check("ok", title, "at least one structure falls in a dam study extent")
    if not _layer_has_features(bld):
        return sg.check("ok", title, "the structure layer is empty")
    return sg.check("fail", title,
                    "structures were supplied and none fall in the study extent "
                    "(this is an extent mismatch, not a missing CRS)",
                    "Use the structures that fall in this dam's flood extent.")



def _write_flood_polygons(outdir, dam_id, scen, r):
    """Extent, velocity class, and arrival polygons next to the screener rasters."""
    import numpy as np
    from osgeo import gdal, ogr, osr
    # no process-wide GDAL exception switch: the results are checked below instead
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
        ds.GetRasterBand(1).WriteArray(mask.astype("uint8"))
        srs = osr.SpatialReference(); srs.ImportFromEPSG(5070)
        # M22: the GeoJSON write layer buffers features and supports neither GetNextFeature nor
        # SetFeature, so the old in-place loop never ran, and gdal.Polygonize (iPixValField=0)
        # wrote the pixel value "1" into the label field - every kind/class/within_hr came out
        # "1" and dam_id was absent. Polygonize into an in-memory OGR layer (with a throwaway
        # value field as the pixel sink), then build the output features with their real
        # attributes set before writing, checking each CreateFeature.
        mdrv = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
        mds = mdrv.CreateDataSource("")
        mlyr = mds.CreateLayer("poly", srs, ogr.wkbPolygon)
        mlyr.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))      # pixel-value sink for Polygonize
        if gdal.Polygonize(ds.GetRasterBand(1), ds.GetRasterBand(1), mlyr, 0, [],
                           callback=None) != 0:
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

    import glob
    stem = os.path.join(outdir, "{}_{}".format(dam_id, scen))
    for p in glob.glob(glob.escape(stem) + "_*.geojson"):     # an earlier flood's: a class this one lacks stays else
        os.remove(p)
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



FT = 0.3048   # metres per foot. The engines stay in metres; this is the hand-off only.


def _write_us_rasters(outdir, dam_id, r):
    """Second raster set, Runner names, US units, for Hazard.

    The working grids (*_depth.tif and the rest) stay metres, m/s and hours.
    These copies are feet, ft/s, ft^2/s and hours, written into a per-dam
    folder so a county run does not overwrite them. Hazard ranks a name with
    "Max" above the metric grids.
    """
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
        cm.write_tif(os.path.join(dest, name), arr, gt,
                     nodata=gu.NODATA if key == "arrive_h" else None)
        wrote.append(name)
    if wrote:
        with open(os.path.join(dest, "UNITS.txt"), "w", encoding="utf-8") as f:
            f.write("Depth (Max).tif: feet\n"
                    "Velocity (Max).tif: ft/s\n"
                    "D x V (Max).tif: ft^2/s\n"
                    "Arrival Time.tif: hours\n"
                    "The *_depth.tif working grids in the parent folder are metres.\n")
    return dest if wrote else None


class RunBreachSim(UnitAlgorithm):
    # Core 1.2.0: SCEN option IDs for the shared defaults file (sunny_day_start_pool)
    SHARED_OPTION_IDS = {"SCEN": ["td", "sd"]}
    def name(self): return "runbreachsim"
    def displayName(self): return "7 - Run breach flood simulations"
    def group(self): return "Dam screening"
    def groupId(self): return "dams"
    def createInstance(self): return RunBreachSim()

    def shortHelpString(self):
        return ("Fill in the dams (tool 5 or tool 6), the breach points (tool 4) and the folder of "
                "cached dam DEMs (tool 2). A fresh run uses Boann (engine index 4, code gpu). "
                "With no cached terrain the first clip is 1,500 m up to 5,000 ac-ft, 3,000 m above that, "
                "and 6,000 m above 20,000 ac-ft, never past the 42,240 ft cap. "
                "ND00199 / DWR-2801 (1,615.5 ac-ft) stays at 1,500 m. A cached clip is used as it is. "
                "The time limit is 120 minutes per dam.\n"
                "Runs a 2D dam-break flood for every dam, several dams at once.\n"
                "ENGINES: LISFLOOD-FP ACC (fastest; needs the LISFLOOD-FP program), LISFLOOD-FP FV1, "
                "Boann, fast (LISFLOOD-FP 8.3's ACC scheme as GPU kernels: on the Apple GPU of a Mac, on an "
                "Intel Arc GPU on Windows, elsewhere on the CPU build of the same kernels, which may need a "
                "C++ compiler; nothing to download; set DAMSAFETY_MF_BACKEND=cpu before starting QGIS to use "
                "the CPU, and DAMSAFETY_MF_PRECISION=double or single to choose its precision), "
                "the built-in engine (nothing to install; explicit finite-volume shallow-water "
                "solver like DSS-WISE, exact maximum depth x velocity), or the built-in engine with "
                "the reservoir in the grid: the reservoir starts full at the top of dam, its bed "
                "under the LiDAR water surface is estimated and calibrated to the tool-3 storage, "
                "and the breach cells are lowered over the formation time. The first three inject "
                "the tool-5 hydrograph just below the dam.\n"
                "AUTOMATIC DOMAIN: cell size by reservoir size (0 = auto); only a corridor along the "
                "downstream flow path is modelled; if the flood reaches the corridor wall it is "
                "widened, if it reaches the terrain edge a larger clip is loaded (from 3DEP or the "
                "local folder when selected); if the flood is still spreading at the end, the run "
                "is extended.\n"
                "ROAD CROSSINGS: with stream lines (3DHP flowlines) supplied, short road fills that "
                "block a stream are cut at the model resolution (culvert gap); DWR dam lines are "
                "never cut.\n"
                "CASCADE: other DWR dams reached by the flood are listed with the depth over their "
                "crest; with 'breach', an overtopped dam that is also in this batch fails too, its "
                "own hydrograph starting when the flood reaches it.\n"
                "Dams cleared by tool 6 (triage) are skipped unless picked for the audit. "
                "Resumes: a dam's result rasters are read, not re-run (sim_status 'cached'), when they were made from "
                "the same hydrograph, breach point, terrain, roughness, grid, times, stream, road and dam lines and "
                "buildings (kept in <dam_id>_<scenario>_sim.json); else the dam is run again and the log says what "
                "changed. Rasters made before Screening 0.84.0 have no such record and are run again. The engine and "
                "the Boann version do not count: sim_engine and sim_notes give the engine, Boann version and "
                "device that made each flood, and the log warns when they are not this run's or were not "
                "recorded. To run a dam again all the same, delete its <dam_id>_<scenario>_depth.tif in the output folder "
                "first, or give a new output folder; 'Run again from this step' in the Screening window clears "
                "the whole step.\nA second set, Runner names, is written into <dam_id>/: Depth (Max).tif in feet, Velocity (Max).tif in ft/s, D x V (Max).tif in ft^2/s, Arrival Time.tif in hours. The *_depth.tif working grids stay metres.\n"
                "NO-BREACH BASELINE (v0.11, off by default): screening models the breach flood only. "
                "With BASELINE on, a second run of the same domain releases only a steady ambient flow "
                "of BASELINE_CFS (a value YOU choose - the tool does not know the spillway or stream "
                "flow; 0 = dry baseline) at the breach site, with the dam intact, and writes "
                "<dam>_<scenario>_base_depth.tif (m), _base_vel.tif (m/s) and the increment "
                "_incr_depth.tif = breach depth - baseline depth (m, clipped at 0). Fields base_run, "
                "base_cfs, base_max_m, incr_max_m, incr_tif. Tool 8 can then count impacts from the "
                "increment (INCREMENTAL). This is a screening approximation of ND's flood-scenario "
                "comparison (breach vs no-breach flood); the real design-flood (PMF) routing is the "
                "Runner's / the engineer's. The baseline roughly doubles the run time of a dam.\n"
                "BUILDINGS (v0.11, off by default): LiDAR bare-earth terrain has no buildings. "
                "Optionally the cells whose centre lies inside a building footprint polygon (BLD; a "
                "point layer is ignored with a message) are raised by BUILDING_RAISE_FT (default 10 "
                "ft, YOUR value; water flows around the block) or get Manning's n = BUILDING_N "
                "(default 0.15, YOUR value, times the n multiplier; water passes, slowed). Breach "
                "injection cells, the modelled reservoir and the dam are never changed. Written to "
                "sim_notes and the 'buildings' field. Screening approximation; not run in a real QGIS.")

    def initAlgorithm(self, config=None):
        P = self.addParameter
        P(QgsProcessingParameterFeatureSource("DAMS", "Dams (output of tool 5 or tool 6)",
                                              [SRC_POINT]))
        P(QgsProcessingParameterFeatureSource("BPTS", "Breach points (output of tool 4)",
                                              [SRC_POINT]))
        P(QgsProcessingParameterFile("DEMDIR", "Folder of cached dam DEMs (tool 2)",
                                     behavior=FILE_FOLDER))
        # H3 (2026-10-18): default USGS 3DEP, not "Cached clips only" (index 0). With cache only a
        # flood that reaches the edge of the step-2 clip stops there and the run looks finished, so
        # the dam is under-classified; cache-only is now a deliberate choice, not the default.
        P(QgsProcessingParameterEnum("TSRC", "Terrain for larger clips", TERRAIN, defaultValue=1))
        P(QgsProcessingParameterFile("LOCAL", "Local DEM folder (if selected above)",
                                     behavior=FILE_FOLDER, optional=True))
        P(QgsProcessingParameterEnum("ENGINE", "Flood engine", ENGINES, defaultValue=4))
        P(QgsProcessingParameterString("EXE", "LISFLOOD-FP executable (LISFLOOD engines only)",
                                     optional=True))
        P(QgsProcessingParameterEnum("SCEN", "Scenario", SCENARIOS, defaultValue=0))
        P(QgsProcessingParameterFile("CURVES", "Stage-storage curve folder (tool 3; reservoir-in-grid "
                                     "bed calibration)", behavior=FILE_FOLDER,
                                     optional=True))
        P(QgsProcessingParameterNumber("CELL", "Model cell size (m), 0 = automatic by reservoir size",
                                       NUM_DOUBLE, 10.0, minValue=0.0))
        P(QgsProcessingParameterNumber("SIMH", "Simulated time (h), 0 = automatic",
                                       NUM_DOUBLE, 12.0, minValue=0.0))
        P(QgsProcessingParameterNumber("SIMMAX", "Longest allowed simulated time (h)",
                                       NUM_DOUBLE, 96.0, minValue=1.0))
        P(QgsProcessingParameterBoolean("CORR", "Model only a corridor along the flow path",
                                        defaultValue=True))
        cm.distance_params(P, "CORRW_FT", "CORRW", "Starting corridor half-width (ft)", 5280.0, min_ft=150.0)
        cm.distance_params(P, "RMAX_FT", "RMAX", "Largest terrain clip half-width (ft)", 42240.0, min_ft=1500.0)
        P(QgsProcessingParameterFeatureSource("STREAMS", "Stream lines for road-crossing cuts "
                                              "(3DHP flowlines, optional)", [SRC_LINE],
                                              optional=True))
        P(QgsProcessingParameterFeatureSource("ROADCUT", "Only cut where these roads cross (optional)",
                                              [SRC_LINE], optional=True))
        P(QgsProcessingParameterFeatureSource("DAMLINES", "DWR dam lines (protect from cuts; cascade; "
                                              "reservoir-in-grid)", [SRC_LINE],
                                              optional=True))
        P(QgsProcessingParameterFeatureSource("PROTECT", "More fills to leave uncut (points, lines or polygons; e.g. the Finder's screening_dams)",
                                              [SRC_POINT, SRC_LINE, SRC_POLYGON], optional=True))
        P(QgsProcessingParameterField("LID", "Dam lines: structure ID field", defaultValue="structure_id",
                                      parentLayerParameterName="DAMLINES", optional=True))
        P(QgsProcessingParameterEnum("CASCADE", "Downstream dams reached by the flood",
                                     ["ignore", "flag only", "flag and breach them too"], defaultValue=1))
        P(QgsProcessingParameterRasterLayer("NLCD", "NLCD land cover for Manning n (optional)",
                                            optional=True))
        P(QgsProcessingParameterNumber("NDEF", "Default Manning n", NUM_DOUBLE,
                                       0.05, minValue=0.01, maxValue=0.3))
        P(QgsProcessingParameterNumber("NMULT", "Manning n multiplier (sensitivity)",
                                       NUM_DOUBLE, 1.0, minValue=0.2, maxValue=5))
        P(QgsProcessingParameterNumber("WORKERS", "Dams to run at the same time",
                                       NUM_INT,
                                       max((os.cpu_count() or 2) - 1, 1), minValue=1, maxValue=64))
        P(QgsProcessingParameterNumber("TMO", "Time limit per dam (minutes)",
                                       NUM_DOUBLE, 120.0, minValue=1.0))
        P(QgsProcessingParameterBoolean("SKIPTRI", "Skip dams cleared by triage (tool 6)",
                                        defaultValue=True))
        P(QgsProcessingParameterBoolean("KEEP", "Keep raw solver files", defaultValue=False))
        P(QgsProcessingParameterBoolean("BASELINE", "Also run a no-breach baseline (steady ambient flow, "
                                        "dam intact) and write the incremental depth", defaultValue=False))
        P(QgsProcessingParameterNumber("BASELINE_CFS", "Baseline: steady ambient flow through the dam site "
                                       "(cfs; YOUR value, 0 = dry baseline)",
                                       NUM_DOUBLE, 0.0, minValue=0.0))
        P(QgsProcessingParameterEnum("BUILDINGS", "Buildings in the terrain", BUILDINGS, defaultValue=0))
        P(QgsProcessingParameterFeatureSource("BLD", "Building footprints (polygons; points are ignored)",
                                              [SRC_POLYGON, SRC_POINT],
                                              optional=True))
        P(QgsProcessingParameterNumber("BUILDING_RAISE_FT", "Buildings: raise the DEM by (ft; YOUR value)",
                                       NUM_DOUBLE, 10.0, minValue=0.0))
        P(QgsProcessingParameterNumber("BUILDING_N", "Buildings: Manning's n at footprints (YOUR value)",
                                       NUM_DOUBLE, 0.15, minValue=0.01, maxValue=1.0))
        P(QgsProcessingParameterFolderDestination("OUTDIR", "Output folder for result rasters"))
        P(QgsProcessingParameterFeatureSink("OUT", "Simulation results", SRC_POINT))

    # ------------------------------------------------------------------
    # Screener builds its own hydrograph from the storage curve. A runner hydrograph is not an input.
    def processAlgorithm(self, params, context, feedback):
        dams = self.parameterAsSource(params, "DAMS", context)
        bpts = self.parameterAsSource(params, "BPTS", context)
        demdir = self.parameterAsString(params, "DEMDIR", context)
        tsrc = ["cache", "3dep", "local"][self.parameterAsEnum(params, "TSRC", context)]
        local = self.parameterAsString(params, "LOCAL", context)
        engine = rn.ENGINES[self.parameterAsEnum(params, "ENGINE", context)]
        exe = self.parameterAsString(params, "EXE", context)
        exe = _find_lisflood(exe, feedback.pushInfo)
        scen = ["td", "sd"][self.parameterAsEnum(params, "SCEN", context)]
        curves = self.parameterAsString(params, "CURVES", context)
        cell = self.parameterAsDouble(params, "CELL", context)
        simh = self.parameterAsDouble(params, "SIMH", context)
        simmax = self.parameterAsDouble(params, "SIMMAX", context)
        corr = self.parameterAsBool(params, "CORR", context)
        corrw = cm.distance_m(self, params, context, "CORRW_FT", "CORRW", 5280.0)
        rmax = cm.distance_m(self, params, context, "RMAX_FT", "RMAX", 42240.0)
        streams = self.parameterAsSource(params, "STREAMS", context)
        roadcut = self.parameterAsSource(params, "ROADCUT", context)
        damlines = self.parameterAsSource(params, "DAMLINES", context)
        keep = self.parameterAsSource(params, "PROTECT", context)
        lid = self.parameterAsString(params, "LID", context) or None
        cascade = ["off", "flag", "breach"][self.parameterAsEnum(params, "CASCADE", context)]
        nlcd = self.parameterAsRasterLayer(params, "NLCD", context)
        ndef = self.parameterAsDouble(params, "NDEF", context)
        nmult = self.parameterAsDouble(params, "NMULT", context)
        workers = self.parameterAsInt(params, "WORKERS", context)
        tmo = self.parameterAsDouble(params, "TMO", context) * 60.0
        skiptri = self.parameterAsBool(params, "SKIPTRI", context)
        keep = self.parameterAsBool(params, "KEEP", context)
        baseline = self.parameterAsBool(params, "BASELINE", context)
        base_cfs = self.parameterAsDouble(params, "BASELINE_CFS", context)
        bmode = rn.BUILDING_MODES[self.parameterAsEnum(params, "BUILDINGS", context)]
        bld = self.parameterAsSource(params, "BLD", context)
        raise_m = self.parameterAsDouble(params, "BUILDING_RAISE_FT", context) * rn.FT
        bld_n = self.parameterAsDouble(params, "BUILDING_N", context)
        outdir = self.parameterAsString(params, "OUTDIR", context)
        if bmode != "none" and bld is None:
            feedback.reportError("Buildings: no footprint layer (BLD) given - bare terrain is used.")
            bmode = "none"
        if bmode != "none" and QgsWkbTypes.geometryType(bld.wkbType()) != GEOM_POLYGON:
            feedback.reportError("Buildings: the footprint layer is not a polygon layer - points/lines are "
                                 "ignored; bare terrain is used.")
            bmode = "none"
        if baseline:
            feedback.pushInfo(f"No-breach baseline on: steady ambient flow {base_cfs:g} cfs at the dam site "
                              "(screening approximation of ND's flood-scenario comparison; roughly doubles "
                              "the run time)")
        boann_version = boann_kind = None
        if engine == "gpu":
            from ..core import metalflood as _mf
            _ok, _why = _mf.available()
            if not _ok:
                raise QgsProcessingException("The GPU engine cannot run here: {}. Choose another "
                                             "engine.".format(_why))
            try:                                 # before any dam: a bad word would fail every one of them
                boann_kind = present_device_kind(_why)
            except ValueError as e:
                raise QgsProcessingException("Boann cannot run as asked: {}.".format(e))
            feedback.pushInfo("GPU engine: {}; a run here uses: {}".format(_why, boann_kind))
            boann_version = _mf.BOANN_VERSION
        if engine.startswith("lisflood") and not (exe and os.path.exists(exe)):
            raise QgsProcessingException("The LISFLOOD-FP engines need the LISFLOOD-FP executable; "
                                         "choose a built-in engine or give the executable.")
        os.makedirs(outdir, exist_ok=True)
        work = os.path.join(outdir, "_work"); os.makedirs(work, exist_ok=True)
        loader = cm.TerrainLoader(demdir, tsrc, local, work, log=feedback.pushInfo)  # finding 3.2
        nlcd_src = nlcd.source() if nlcd is not None else None

        names = dams.fields().names()
        get = lambda f, k, c=None: cm.fval(f, names, k, c)
        b2a = cm.to_albers(bpts)
        bmap = {}
        for b in bpts.getFeatures():
            g = b.geometry(); g.transform(b2a); p = cm.rep_point(g)
            if p is None:
                continue
            az = b["flow_az"]
            bmap[str(b["dam_id"])] = (p, None if az in (None, "") else float(az))
        if lid and damlines is not None and lid not in damlines.fields().names():
            lid = None

        fields, put = cm.extend_fields(dams.fields(), NEW_FIELDS)
        out_def = params.get("OUT")
        out_def = getattr(getattr(out_def, "sink", None), "staticValue", lambda: out_def)()
        earlier = previous_sim_rows(out_def if isinstance(out_def, str) else "", scen)   # 0.66.0, before the sink
        sink, dest = self.parameterAsSink(params, "OUT", context, fields, dams.wkbType(),
                                          dams.sourceCrs())

        # ---- gather everything each worker needs (QGIS objects stay on this thread)
        feats, cases, hydro = {}, [], {}
        for f in dams.getFeatures():
            dam_id = str(get(f, "dam_id") or f.id())
            feats[dam_id] = f
            csvp = get(f, f"{scen}_csv")
            if csvp and os.path.exists(str(csvp)):
                hydro[dam_id] = sio.read_hydrograph_csv(str(csvp))
        for dam_id, f in feats.items():
            rec = {"dam_id": dam_id, "skip": None}
            tri = str(get(f, "tri_result") or "")
            nf, nf_why = cm.no_flood(f, dams.fields().names())
            ex, ex_why = cm.excluded(f, dams.fields().names())
            flag_e, flag_why = cm.flagged(f, dams.fields().names())
            if flag_e:                         # 0.17.26: a flagged structure: no breach flood
                rec["skip"] = "flagged"; rec["why"] = flag_why
            elif ex:                       # 0.13: the Review tab excluded this dam
                rec["skip"] = "excluded"; rec["why"] = ex_why
            elif nf:                       # tool 16: nothing above the natural ground -> nothing floods
                rec["skip"] = "noflood"; rec["why"] = nf_why
            elif skiptri and tri == "clear" and str(get(f, "tri_audit") or "") != "yes":
                rec["skip"] = "triage"
            elif dam_id not in hydro:
                rec["skip"] = f"no {scen} hydrograph (tool 5 skipped this dam)"
            elif dam_id not in bmap or bmap[dam_id][1] is None:
                rec["skip"] = "no breach point / flow direction (tool 4)"
            if rec["skip"]:
                cases.append(rec); continue
            bxy, az = bmap[dam_id]
            t, q = hydro[dam_id]
            reach = rmax + 500.0
            st = [a for _, arrs in cm.lines_near(streams, bxy, reach) for a in arrs] if streams else []
            rc = [a for _, arrs in cm.lines_near(roadcut, bxy, reach) for a in arrs] if roadcut else None
            dl = cm.lines_near(damlines, bxy, reach, lid) if damlines is not None else []
            own_sid = dam_id[4:] if dam_id.startswith("DWR-") else None
            own, others = None, []
            for key, arrs in dl:
                k = str(key).split(".")[0]
                if own_sid is not None and k == own_sid and own is None:
                    own = max(arrs, key=len)
                    continue
                od = {"dam_id": f"DWR-{k}", "line_xy": max(arrs, key=len)}
                if od["dam_id"] in bmap and od["dam_id"] in hydro and bmap[od["dam_id"]][1] is not None:
                    of = feats[od["dam_id"]]
                    od.update({"breach_xy": bmap[od["dam_id"]][0], "flow_az": bmap[od["dam_id"]][1],
                               "t": hydro[od["dam_id"]][0], "q": hydro[od["dam_id"]][1],
                               "hb_m": get(of, f"{scen}_hb_m", float), "bb_m": get(of, f"{scen}_bb_m", float)})
                others.append(od)
            if own is None and dl:                  # no ID match: nearest line within 300 m
                best = min(((np.min(np.hypot(a[:, 0] - bxy[0], a[:, 1] - bxy[1])), a)
                            for _, arrs in dl for a in arrs), key=lambda x: x[0])
                if best[0] < 300: own = best[1]
            protect = [o["line_xy"] for o in others] + ([own] if own is not None else [])
            protect += cm.protect_near(keep, bxy, reach)         # 0.19.4: Finder dams, not cut
            pool = get(f, "est_pool_m", float)
            v_below = None
            if curves and pool is not None:
                cp = os.path.join(curves, f"curve_{dam_id}.csv")
                if os.path.exists(cp):
                    d = np.loadtxt(cp, delimiter=",", skiprows=1, ndmin=2)
                    v_below = float(np.interp(pool, d[:, 0], d[:, 1]))
            tf_min = get(f, f"{scen}_tf_min", float)
            rec["_bld"] = _polys_near(bld, bxy, reach) if bmode != "none" else None
            rec.update({"breach_xy": bxy, "flow_az": az, "t": t, "q": q,
                        "hb_m": get(f, f"{scen}_hb_m", float), "bb_m": get(f, f"{scen}_bb_m", float),
                        "bavg_m": get(f, f"{scen}_bavg_m", float), "vw_m3": get(f, f"{scen}_vw_m3", float),
                        "tf_s": tf_min * 60.0 if tf_min else None,
                        "start_elev": get(f, f"{scen}_start_m", float), "invert": get(f, "base_m", float),
                        "dam_line_xy": own, "pool_elev": pool, "v_below_m3": v_below,
                        "others": others if cascade != "off" else [],
                        "_streams": st, "_protect": protect, "_roads": rc})
            cases.append(rec)

        from ..core import solve_gate as sg
        from ..core import terrain as terr
        gate = []
        folder = local or demdir
        tiles = terr.list_local_tiles(folder) if folder and os.path.isdir(folder) else []
        if tiles:
            gate.append(sg.one_crs([sg.raster_info(p)["epsg"] for p in tiles]))
        else:
            gate.append(sg.check("fail", "DEM covers the dam", "no terrain tiles in {}".format(folder or "(none)"),
                                 "Point the run at a folder of DEM tiles."))
        if engine.startswith("lisflood"):
            gate.append(sg.lisflood_smoke(exe, os.path.join(work, "_smoke")))
        for rec in cases:
            if rec.get("skip"):
                continue
            stats = sg.hydro_stats(rec.get("t"), rec.get("q"))
            feedback.pushInfo("{}: {}".format(rec["dam_id"], stats["detail"]))
            if stats["status"] == "fail":
                gate.append(stats)
            if tiles:
                epsg = sg.raster_info(tiles[0])["epsg"]
                try:
                    xy = _xy_in_crs(rec.get("breach_xy"), epsg, context)
                except Exception as e:
                    cover = sg.check("fail", "DEM covers the dam",
                                     "could not put the dam into {}: {}".format(epsg, e),
                                     "Use one CRS for the dam point and the terrain.")
                else:
                    cover = sg.dem_covers_files(tiles, xy)
                feedback.pushInfo("{}: {}".format(rec["dam_id"], cover["detail"]))
                if cover["status"] == "fail":
                    gate.append(cover)
        gate.append(_structures_gate(bld, cases, rmax))
        for item in gate:
            feedback.pushInfo("{} {}: {}".format(item["status"].upper(), item["title"], item["detail"]))
        try:
            sg.raise_on_fail(gate)
        except RuntimeError as e:
            raise QgsProcessingException(str(e))

        opts = dict(engine=engine, exe=exe, cell="auto" if cell <= 0 else cell, corridor=corr,
                    corridor_hw_m=corrw, radius_m=None, radius_max_m=rmax,
                    sim_s=simh * 3600.0 if simh > 0 else None, sim_max_s=simmax * 3600.0,
                    manning_default=ndef, n_mult=nmult, timeout_s=tmo,
                    cascade="breach" if cascade == "breach" else "flag", workdir=work, keep=keep,
                    threads_per_run=1 if workers > 1 else max((os.cpu_count() or 2) - 1, 1),
                    baseline=baseline, baseline_cfs=base_cfs, buildings=bmode,
                    building_raise_m=raise_m, building_n=bld_n)

        
        def paths(dam_id):
            b = os.path.join(outdir, f"{dam_id}_{scen}")
            return {k: f"{b}_{k}.tif" for k in ("depth", "vel", "dv", "arrive") + BASE_KEYS}

        MAIN = ("depth", "vel", "dv", "arrive")

        # 0.84.0: a stored flood is read back only when it was made from what this run would make it from
        need = MAIN + (BASE_KEYS if baseline else ())
        no_record, moved = [], []
        for rec in cases:
            if feedback.isCanceled():
                break
            if rec.get("skip"):
                continue
            dam_id = rec["dam_id"]
            rec["_inputs"] = flood_inputs(rec, opts, tsrc, loader._cached(dam_id),
                                          os.path.basename(loader.vrt or ""), nlcd_src)
            if all(os.path.exists(paths(dam_id)[k]) for k in need):
                changed = changed_flood_inputs(read_sim_meta(_sim_meta_path(outdir, dam_id, scen)), rec["_inputs"],
                                               base_cfs if baseline else None)
                rec["_reuse"] = changed == []
                if changed is None:
                    no_record.append(dam_id)
                elif changed:
                    moved.append("{} ({})".format(dam_id, "; ".join(changed)))
        if no_record:
            feedback.pushWarning(
                "{} dam(s) have a stored flood with no record of what it was made from (made before Screening 0.84.0, "
                "or stopped while it was written). It cannot be shown to belong to the present breach, terrain and "
                "settings, so it is not used and these dams are run again: {}. To keep the old rasters, stop this run "
                "and give another output folder.".format(len(no_record), _listed(no_record)))
        if moved:
            feedback.pushInfo("{} dam(s) are run again: what their stored flood was made from has changed: {}".format(
                len(moved), _listed(moved)))

        def worker(rec):
            dam_id = rec["dam_id"]
            if rec.get("skip"):
                if rec["skip"] == "noflood":
                    return {"dam_id": dam_id, "status": "noflood",
                            "notes": ["no breach flood: " + rec.get("why", "")]}
                if rec["skip"] == "excluded":
                    return {"dam_id": dam_id, "status": "excluded", "notes": [rec.get("why", "")]}
                if rec["skip"] == "flagged":
                    return {"dam_id": dam_id, "status": "flagged",
                            "notes": [rec.get("why", "") + "; breach flood not simulated"]}
                return {"dam_id": dam_id, "status": "triage" if rec["skip"] == "triage" else "FAILED",
                        "notes": [] if rec["skip"] == "triage" else [rec["skip"]]}
            pth = paths(dam_id)
            if rec.get("_reuse"):
                out = {"dam_id": dam_id, "status": "cached", "notes": [], "cascade": [], "base_run": False}
                # 0.66.0: what the run that made these rasters knew (else the earlier layer's row for this dam)
                meta_p = _sim_meta_path(outdir, dam_id, scen)
                kept = read_sim_meta(meta_p)
                meta = with_earlier_row(kept, earlier.get(dam_id), pth["depth"])
                if meta != kept:
                    write_sim_meta(meta_p, meta)     # made before 0.66.0, or before the engine was kept: keep the carry
                out.update(meta)
                out["notes"] = list(out.get("notes") or [])
                out["cascade"] = list(out.get("cascade") or [])
                for k in MAIN:
                    out[k if k != "arrive" else "arrive_h"], out["gt"] = cm.read_tif(pth[k])
                out["cell_m"] = abs(out["gt"][1])
                if all(os.path.exists(pth[k]) for k in BASE_KEYS):      # baseline rasters of an earlier run
                    for k in BASE_KEYS:
                        out[k] = cm.read_tif(pth[k])[0]
                    out["base_run"] = True
                try:
                    dest = _write_us_rasters(outdir, dam_id, out)
                    if dest:
                        out["notes"].append("US rasters (ft, ft/s) in " + dest)
                except Exception as exc:
                    out["notes"].append("US raster write failed: {}".format(exc))
                return out
            radius0 = 1500.0
            cached_half = None
            cached = loader._cached(dam_id)
            if cached:
                ds = cm.gdal_open(cached); g = ds.GetGeoTransform()
                cached_half = 0.5 * min(ds.RasterXSize * g[1], ds.RasterYSize * abs(g[5])) - 50.0
                dem_cell = abs(g[1])
            else:
                dem_cell = 1.0
            radius0 = dm.first_clip_radius_m(rec.get("vw_m3"), rmax, cached_half)

            logs = []                       # a parallel dam must not touch feedback itself
            def note(m):
                logs.append(m)
                if workers <= 1:
                    feedback.pushInfo(m)
                else:
                    log_q.put(m)

            def on_progress(sim_s, sim_max_s, _dam=dam_id):
                with prog_lock:
                    prog["cap"] = float(sim_max_s or prog["cap"] or 1.0)
                    cap = prog["cap"] or 1.0
                    prog["live"][_dam] = min(1.0, max(0.0, float(sim_s or 0.0) / cap))
                    done_n, live = prog["done"], dict(prog["live"])
                if workers <= 1:
                    feedback.setProgress(_bar(done_n, live, cap))

            def load_dem(center, half, c):
                return loader.load(dam_id, center, half, c, rec["_streams"], rec["_protect"], rec["_roads"],
                                   log=note, cancel=feedback.isCanceled)

            def load_man(gt, shape):
                if nlcd_src is None:
                    return None
                return sio.manning_from_nlcd(cm.warp_to_grid(nlcd_src, gt, shape), ndef)
            r0 = min(max(radius0, 300.0), rmax)
            if cached_half is None and r0 > 1500.0 + 1.0:
                note("{}: first clip {:.0f} m (no cached terrain; reservoir above 5,000 ac-ft)".format(
                    dam_id, r0))
            # with cached clips only there is no terrain beyond the clip: do not try to grow
            def terrain_fetch(case, radius):
                # One refill: ask the loader for this clip again. 3DEP source fetches
                # tiles the cache does not cover. Cached-only has nothing to ask for.
                if tsrc == "cache":
                    raise RuntimeError("cached clips only; no 3DEP refill")
                loader.load(case["dam_id"], case["breach_xy"], radius, cell,
                            case.get("_streams") or (), case.get("_protect") or (),
                            case.get("_roads"), log=note, cancel=feedback.isCanceled)
            o = dict(opts, radius_m=r0, radius_max_m=rmax if tsrc != "cache" else r0, dem_cell=dem_cell,
                     bld_polys=rec.get("_bld"),
                     terrain_fetch=terrain_fetch if tsrc != "cache" else None)
            rn.take_boann_devices()                 # this thread's earlier dam (a failed one leaves its own)
            r = rn.simulate(rec, load_dem, load_man, o, log=note, cancel=feedback.isCanceled,
                            progress=on_progress)
            r["sim_engine"] = engine
            if engine == "gpu":
                r["boann_version"] = boann_version
                r["boann_device"] = DEVICE_SEP.join(rn.take_boann_devices()) or None
            r["log"] = logs
            r["inputs"] = rec["_inputs"]
            if r.get("depth") is not None and r.get("gt") is not None:
                # an earlier flood's record goes first (a stop between the rasters leaves none, so the dam runs again)
                # and its baseline, which does not belong to this flood
                for p in [_sim_meta_path(outdir, dam_id, scen)] + [pth[k] for k in BASE_KEYS]:
                    if os.path.exists(p):
                        os.remove(p)
                for k, key in (("depth", "depth"), ("vel", "vel"), ("dv", "dv"), ("arrive", "arrive_h")):
                    if r.get(key) is None:
                        continue
                    cm.write_tif(pth[k], r[key], r["gt"], nodata=gu.NODATA if k == "arrive" else None)
                if r.get("base_run"):
                    for k in BASE_KEYS:
                        if r.get(k) is not None:
                            cm.write_tif(pth[k], r[k], r["gt"])
                write_sim_meta(_sim_meta_path(outdir, dam_id, scen), r)
                try:
                    _write_flood_polygons(outdir, dam_id, scen, r)
                except Exception as exc:
                    r.setdefault("notes", []).append("polygon write failed: {}".format(exc))
                try:
                    dest = _write_us_rasters(outdir, dam_id, r)
                    if dest:
                        r.setdefault("notes", []).append("US rasters (ft, ft/s) in " + dest)
                except Exception as exc:
                    r.setdefault("notes", []).append("US raster write failed: {}".format(exc))
            return r

        total = len(cases) or 1
        done = [0]
        counts = {"ok": 0, "cached": 0, "triage": 0, "noflood": 0, "excluded": 0, "flagged": 0, "FAILED": 0,
                  "cancelled": 0}
        import queue
        import threading
        log_q = queue.Queue()
        prog_lock = threading.Lock()
        prog = {"cap": float(opts.get("sim_max_s") or 1.0), "done": 0, "live": {}}

        def _bar(done_n, live, cap):
            cap = cap or 1.0
            frac = done_n + sum(min(1.0, v) for v in live.values())
            return min(100.0, 100.0 * frac / total)

        def tick():
            while True:
                try:
                    msg = log_q.get_nowait()
                except queue.Empty:
                    break
                feedback.pushInfo(msg)
            with prog_lock:
                done_n, live, cap = prog["done"], dict(prog["live"]), prog["cap"] or 1.0
            feedback.setProgress(_bar(done_n, live, cap))

        stale = []          # (dam id, maybe_old_acc, maybe_limited_acc) of the cached dams with a cached_flood_note
        floods = {}                             # for the run manifest: what made each dam's flood

        def on_done(rec, r):
            done[0] += 1
            with prog_lock:
                prog["done"] = done[0]
                prog["live"].pop(rec["dam_id"], None)
                done_n, live, cap = prog["done"], dict(prog["live"]), prog["cap"] or 1.0
            feedback.setProgress(_bar(done_n, live, cap))
            f = feats[rec["dam_id"]]
            a = cm.blank_attrs(fields, f)
            st = r.get("status", "FAILED")
            counts[st] = counts.get(st, 0) + 1
            put(a, "scenario", scen); put(a, "sim_status", st)
            put(a, "sim_engine", r.get("sim_engine") if st in ("ok", "cached") else None)
            notes = list(dict.fromkeys(r.get("notes") or []))   # 0.66.0: a cached dam may repeat one
            carried = " ".join(str(get(f, k) or "") for k in (
                "stor_notes", "status", "source", "brch_notes"))
            if PROPOSED_PHRASE in carried and PROPOSED_PHRASE not in " ".join(notes):
                notes.insert(0, PROPOSED_PHRASE)
            if st in ("ok", "cached"):
                floods[rec["dam_id"]] = {"sim_status": st, **{k: r.get(k) for k in (
                    "sim_engine", "boann_version", "boann_device")}}
                if r.get("boann_version"):
                    notes.append("{} {} (ACC) on {}".format(
                        BOANN_NOTE, r["boann_version"], r.get("boann_device") or "a device not recorded"))
                deep = deep_acc_note(r)
                if deep:
                    notes.append(deep)
            old = cached_flood_note(r, engine, boann_version, boann_kind) if st == "cached" else ""
            if old:
                notes.append(old)
                stale.append((rec["dam_id"], maybe_old_acc(r), maybe_limited_acc(r)))
            put(a, "sim_notes", "; ".join(notes))
            if st in ("ok", "cached"):
                pth = paths(rec["dam_id"])
                depth, vel, dv = r["depth"], r["vel"], r["dv"]
                cellm = r.get("cell_m") or abs(r["gt"][1])
                valid = depth > gu.NODATA + 1
                edge = r.get("edge_flag")
                if edge is None:
                    edge = bool(sio.edge_flooded(np.where(valid, depth, 0)))
                put(a, "sim_cell_m", cellm); put(a, "sim_h", (r.get("sim_s") or 0) / 3600.0 or None)
                put(a, "sim_run_s", r.get("run_s")); put(a, "edge_flag", "YES" if edge else "no")
                cw = clip_edge_warning(edge, tsrc)
                if cw:
                    feedback.pushWarning("dam {}: {}".format(rec["dam_id"], cw))
                    if cw not in notes:
                        notes.append(cw)
                    put(a, "sim_notes", "; ".join(notes))
                put(a, "max_depth_m", float(np.max(depth))); put(a, "max_vel_ms", float(np.max(vel)))
                put(a, "max_dv_m2s", float(np.max(dv)))
                put(a, "area_ha", float((depth > 0.05).sum() * cellm * cellm / 1e4))
                for k in ("depth", "vel", "dv", "arrive"):
                    put(a, f"{k}_tif", pth[k])
                put(a, "dv_kind", r.get("dv_kind")); put(a, "attempts", r.get("attempts"))
                put(a, "radius_m", r.get("radius_m"))
                put(a, "res_in_grid", "yes" if r.get("reservoir_in_grid") else "no")
                # v0.11 no-breach baseline / increment (screening approximation of ND's flood-scenario
                # comparison) and buildings
                if r.get("base_run"):
                    put(a, "base_run", "yes")
                    put(a, "base_cfs", r.get("baseline_cfs", base_cfs if baseline else None))
                    put(a, "base_max_m", float(np.max(r["base_depth"])))
                    put(a, "incr_max_m", float(np.max(r["incr_depth"])))
                    put(a, "incr_tif", pth["incr_depth"])
                else:
                    put(a, "base_run", "no")
                b_ = r.get("buildings")
                put(a, "buildings", (f"{b_['mode']}: {b_['cells']} cells" if b_ and b_["mode"] != "none"
                                     else "none") if st == "ok" or b_ else r.get("buildings_text"))
                cas = r.get("cascade") or []
                if not cas and r.get("cascade_text"):           # 0.66.0: a cached dam, from the earlier layer
                    put(a, "n_cascade", r.get("n_cascade")); put(a, "cascade", r["cascade_text"])
                else:
                    put(a, "n_cascade", len(cas))
                    put(a, "cascade", "; ".join(
                        f"{c['dam_id']} overtopped {c['depth_over_crest_m']:.2f} m at "
                        f"{(c['arrival_h'] or 0):.2f} h{' (breached)' if c['breached'] else ''}" for c in cas))
            elif st == "FAILED":
                feedback.reportError(f"dam {rec['dam_id']}: {'; '.join(r.get('notes') or [])}")
            o = QgsFeature(fields); o.setGeometry(f.geometry()); o.setAttributes(a)
            sink.addFeature(o)

        reach_ft = rmax * 3.280839895
        feedback.pushInfo(
            "Step 7: each dam starts on its cached clip, or 1,500 m when it has none. "
            "The clip can grow to {:.0f} ft ({:.1f} mi). Time limit {:.0f} min per dam. "
            "A dam's lines are written while that dam runs.".format(
                reach_ft, reach_ft / 5280.0, tmo / 60.0))
        feedback.pushInfo("{} dams, engine {}, {} at a time".format(len(cases), engine, workers))
        rn.run_batch(cases, worker, workers=workers, cancel=feedback.isCanceled, on_done=on_done,
                     tick=tick)
        if stale:
            feedback.pushWarning(cached_floods_warning([s[0] for s in stale], sum(s[1] for s in stale), outdir, scen,
                                                       sum(s[2] for s in stale)))
        self.manifest_extra = {"boann_version": boann_version, "floods": dict(sorted(floods.items()))}
        feedback.pushInfo("simulations: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v))
        return {"OUT": dest}
