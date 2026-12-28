"""The logic of the guided wizard (wizard.py), with no Qt and no QGIS so it can be tested.

The wizard collects `answers` (a plain dict, see default_answers), checks each page
(validate_page), turns them into the parameters of the "Run breach model for one dam" tool
(build_rundam_params) and keeps a live run-time estimate (EstimateCache). Choices are stored
as the ids core uses ("piping", "lisflood", "sunny", "meters", "peak"); the index the
Processing enum parameters need is looked up in the same tuples the algorithms are built from,
and tests/test_wizard_logic.py checks that both stay in step.
"""
import copy
import json
import math
import os
import re

from .core import breach as brmod
from .core import damjson
from .core import estimate as estmod
from .core import flood as floodmod
from .core import gdal_io
from .core import nd_data
from .damsuite.suite_config import in_suite_pack as _in_suite_pack
from .core import workflow

ALGORITHM_ID = "ndbreach:rundam"

# enum parameters of the tool, in the order of their options
METHOD_IDS = tuple(brmod.METHODS)
TIER_IDS = tuple(workflow.TIERS)
SCENARIO_IDS = (workflow.SCENARIO_SUNNY, workflow.SCENARIO_FLOOD,
                workflow.SCENARIO_FLOOD_NO_BREACH)          # the tool's SCENARIO order
START_POOL_IDS = tuple(brmod.START_POOLS)                   # the tool's START_POOL order
START_POOL_LABELS = {brmod.START_TOP: "Top of dam (ND 5.1.1; the default)",
                     brmod.START_NORMAL: "Normal pool",
                     brmod.START_STATED: "An elevation I state"}
Z_IDS = tuple(gdal_io.Z_CHOICES)
TRIGGER_IDS = tuple(floodmod.TRIGGERS)

# 3.168.0: the wizard names the flood engine on its own line (ENGINE_CHOICES), so the tiers no
# longer say LISFLOOD-FP; the tool's TIERS keep their text (Crest hands --TIER over by text)
TIER_LABELS = {workflow.TIER_LISFLOOD: "One flood model: the engine below",
               workflow.TIER_BOTH: "The engine below for the extent, then ANUGA for the final "
                                   "results",
               workflow.TIER_HECRAS: "The engine below, then HEC-RAS 2D for the final results "
                                     "(needs HEC-RAS 6.6)"}
# 3.168.0: the wizard's engine choice, as the run tool's FLOOD_ENGINE index (algorithms.
# FLOOD_ENGINES): the everyday choices only; the full tool lists the research solvers
ENGINE_CHOICES = ((1, "Boann, fast (ACC): everyday runs, Mac GPU, OpenCL GPU or any CPU"),
                  (2, "Boann, shock-capturing (FV1): sharper fronts, slower"),
                  (7, "Recommended (auto): picks for this computer"),
                  (0, "LISFLOOD-FP (needs the LISFLOOD-FP program)"))
SCENARIO_LABELS = {workflow.SCENARIO_SUNNY: "Sunny day: no inflow, breach at the top of dam",
                   workflow.SCENARIO_FLOOD: "Flood (PMF): inflow with and without the breach",
                   workflow.SCENARIO_FLOOD_NO_BREACH:
                       "Flood (PMF), NO breach: through the spillways and over the crest"}
# the tool's DEM_Z text; 3.10.89 review round 3 appended the "(the raster's unit tag is wrong)"
# choices after Meters, so the DEM_Z index of each id is unchanged
Z_LABELS = dict(gdal_io.Z_CHOICE_LABELS)
TRIGGER_LABELS = {floodmod.TRIGGER_PEAK: "at the highest pool level",
                  floodmod.TRIGGER_TIME: "at a set time (hours after the inflow starts)",
                  floodmod.TRIGGER_WSE: "when the pool reaches an elevation (ft)"}

# (nd_data field key, tool parameter, label, kind, required)
DAM_FIELDS = (
    ("F_ID", "DAM_ID", "Dam ID (names the dam folder)", "text", True),
    ("F_NAME", "DAM_NAME", "Dam name", "text", False),
    ("F_HEIGHT", "HEIGHT_FT", "Dam height (ft)", "number", True),
    ("F_STORAGE", "STORAGE_ACFT", "Storage at the top of dam (ac-ft)", "number", True),
    ("F_TOP", "TOP_FT", "Top of dam elevation (ft; empty = from the DEM)", "number", False),
    ("F_AREA", "AREA_AC", "Surface area at the top of dam (ac)", "number", False),
    ("F_PMF", "PMF_FT", "Maximum reservoir level in the PMF (ft)", "number", False),
    ("F_BOTTOM", "BOTTOM_FT", "Breach bottom elevation (ft)", "number", False),
    ("F_CREST", "CREST_WIDTH", "Crest width (ft)", "number", False),
    ("F_US", "US_SLOPE", "Upstream slope (H in H:1V)", "number", False),
    ("F_DS", "DS_SLOPE", "Downstream slope (H in H:1V)", "number", False),
    ("F_LENGTH", "CREST_LENGTH", "Crest length (ft)", "number", False),
)
FIELD_KEYS = tuple(f[0] for f in DAM_FIELDS)
PARAM_OF = dict((f[0], f[1]) for f in DAM_FIELDS)
NUMERIC_PARAMS = tuple(f[1] for f in DAM_FIELDS if f[3] == "number")
STRICTLY_POSITIVE = ("HEIGHT_FT", "STORAGE_ACFT")
NON_NEGATIVE = ("AREA_AC", "CREST_WIDTH", "US_SLOPE", "DS_SLOPE", "CREST_LENGTH")

PAGES = ("dam", "terrain", "scenario", "model")


# ------------------------------------------------------------------------------- reading a dam
def clean_number(v, default=None):
    """A layer attribute or typed text as a float; NULL, empty, text and NaN give `default`."""
    if v is None:
        return default
    if hasattr(v, "isNull"):
        try:
            if v.isNull():
                return default
        except Exception:
            pass
    if isinstance(v, str):
        t = v.strip().replace(",", "")
        if not t or t.lower() in ("null", "none", "nan", "na", "n/a"):
            return default
        v = t
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return default if (math.isnan(x) or math.isinf(x)) else x


def field_mapping(field_names):
    """Match a layer's fields to the dam data by name (core.nd_data.suggest_fields).

    Returns {"mapping": {F_KEY: field}, "how": [text], "missing": [labels of required data
    with no field]}."""
    found, how = nd_data.suggest_fields(list(field_names))
    mapping = dict((k, v) for k, v in found.items() if k in PARAM_OF)
    missing = [f[2] for f in DAM_FIELDS if f[4] and f[0] not in mapping]
    return {"mapping": mapping, "how": list(how), "missing": missing}


def _get(attrs, name):
    try:
        return attrs[name]
    except (KeyError, IndexError, TypeError):
        pass
    getter = getattr(attrs, "get", None)
    return getter(name) if getter else None


def dam_values_from_attrs(attrs, mapping):
    """{tool parameter: value} for the mapped fields of one feature's attributes. Numbers
    that are missing, NULL or text are left out; the ID and name are trimmed text."""
    out = {}
    for key, param, _label, kind, _req in DAM_FIELDS:
        field = mapping.get(key)
        if not field:
            continue
        raw = _get(attrs, field)
        if kind == "text":
            if raw is None or (hasattr(raw, "isNull") and raw.isNull()):
                continue
            t = str(raw).strip()
            if t and t.lower() != "null":
                out[param] = t
        else:
            x = clean_number(raw)
            if x is not None:
                out[param] = x
    return out


def dem_cell_note(dem_cell_m, cell_m):
    """3.168.0: a line for the Models page when the model cell is finer than the DEM (a 10 m
    download under 4 m cells: about 6 times the cells and no more ground detail), else ''."""
    try:
        d, c = float(dem_cell_m), float(cell_m)
    except (TypeError, ValueError):
        return ""
    if d <= 0 or c <= 0 or c >= d * 0.9:
        return ""
    return ("The DEM has {:g} m cells, coarser than the {:g} m model cell: the run takes about "
            "{:.0f} times the cells of a {:g} m run and gains no ground detail. Go Back and "
            "download the 1 m DEM (Terrain page: pick 1 m beside Download DEM for this dam), "
            "or use {:g} m cells.".format(
                round(d, 1), c, (d / c) ** 2, round(d, 1), round(d, 1)))


def _to_international_feet(value, unit_text, z_units):
    """value in the raster's stated unit -> international feet. None when auto has no unit."""
    from .core.gdal_io import Z_FEET, Z_METERS, Z_US_FEET, Z_TAG_WRONG
    from .core.units import FT, US_FT
    choice = Z_TAG_WRONG.get(z_units or "auto", z_units or "auto")
    if choice == Z_FEET:
        return float(value)
    if choice == Z_US_FEET:
        return float(value) * US_FT / FT
    if choice == Z_METERS:
        return float(value) / FT
    unit = (unit_text or "").lower()
    if not unit.strip():
        return None
    if "us" in unit and ("ft" in unit or "foot" in unit or "feet" in unit or "survey" in unit):
        return float(value) * US_FT / FT
    if "ft" in unit or "foot" in unit or "feet" in unit:
        return float(value)
    return float(value) / FT


def cell_finer_than_dem(dem_cell_m, cell_m):
    """True when the model cell is finer than the DEM (the note dem_cell_note returns)."""
    return bool(dem_cell_note(dem_cell_m, cell_m))


def _map_unit_m(ds, gt, osr):
    """(x, y) metres per map unit of a raster, read the way core/gdal_io.native_cell_m reads
    them: a projected CRS's linear units (1.0 m, 0.3048 for a State-Plane-foot DEM), a
    geographic CRS's degrees at the raster's centre latitude."""
    try:
        wkt = ds.GetProjection() or ""
        if not wkt:
            return (1.0, 1.0)
        srs = osr.SpatialReference()
        srs.ImportFromWkt(wkt)
        if srs.IsGeographic():
            lat = gt[3] + gt[5] * ds.RasterYSize / 2.0
            return (111320.0 * max(math.cos(math.radians(lat)), 0.1), 111320.0)
        unit = float(srs.GetLinearUnits() or 1.0)
        return (unit, unit)
    except Exception:                                            # noqa: BLE001
        return (1.0, 1.0)


def crest_ft_from_dem(path, x, y, authid="", radius_m=30.0, z_units="auto"):
    """Highest ground within radius_m of (x, y), in international feet, or None.

    authid is the point's CRS (EPSG:4326 for a lon/lat dam point). z_units is the Terrain
    page's elevation choice (auto, feet, us survey feet, metres, or a "tag is wrong"
    choice). An explicit choice wins over the band's unit tag. Auto with no unit tag
    returns None, so a feet file that records no unit is not treated as metres.
    """
    try:
        from osgeo import gdal, osr
        import numpy as np
    except ImportError:
        return None
    ds = gdal.Open(str(path))
    if ds is None:
        return None
    try:
        gt = ds.GetGeoTransform()
        band = ds.GetRasterBand(1)
        if gt is None or band is None or not gt[1]:
            return None
        px, py = float(x), float(y)
        src_auth = (authid or "").strip()
        if not src_auth and abs(px) <= 180 and abs(py) <= 90:
            src_auth = "EPSG:4326"
        if src_auth:
            src, dst = osr.SpatialReference(), osr.SpatialReference()
            src.SetFromUserInput(src_auth)
            wkt = ds.GetProjection() or ""
            if wkt:
                dst.ImportFromWkt(wkt)
            else:
                dst.ImportFromEPSG(5070)
            src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            px, py, _z = osr.CoordinateTransformation(src, dst).TransformPoint(px, py)
        col = int(round((px - gt[0]) / gt[1]))
        row = int(round((py - gt[3]) / gt[5])) if gt[5] else 0
        # radius_m is metres; the grid is in map units (feet, degrees) until converted
        mx, my = _map_unit_m(ds, gt, osr)
        radx = max(1, int(math.ceil(float(radius_m) / (abs(gt[1]) * mx))))
        rady = max(1, int(math.ceil(float(radius_m) / (abs(gt[5]) * my)))) if gt[5] else radx
        xoff = max(0, col - radx)
        yoff = max(0, row - rady)
        xsize = min(ds.RasterXSize - xoff, radx * 2 + 1)
        ysize = min(ds.RasterYSize - yoff, rady * 2 + 1)
        if xsize < 1 or ysize < 1:
            return None
        arr = band.ReadAsArray(xoff, yoff, xsize, ysize)
        if arr is None:
            return None
        nodata = band.GetNoDataValue()
        vals = np.array(arr, dtype=float)
        if nodata is not None:
            vals[vals == nodata] = np.nan
        # cells whose centre is within radius_m of the point
        cols = xoff + np.arange(xsize) + 0.5
        rows = yoff + np.arange(ysize) + 0.5
        xx = gt[0] + cols * gt[1]
        yy = gt[3] + rows * gt[5]
        gx, gy = np.meshgrid(xx, yy)
        near = np.hypot((gx - px) * mx, (gy - py) * my) <= float(radius_m)
        picked = vals[near]
        picked = picked[np.isfinite(picked)]
        if picked.size == 0:
            return None
        high = float(np.nanmax(picked))
        return _to_international_feet(high, band.GetUnitType() or "", z_units)
    except Exception:
        return None
    finally:
        ds = None


def dwr_dam_id(structure_id):
    """3.168.0: 'DWR-2801' for a DWR structure number (2801, '02801', 2801.0), the Dam ID the
    sample dam, the batch and Screening give it; anything else is returned as text."""
    t = "" if structure_id is None else str(structure_id).strip()
    m = re.match(r"^(?:DWR[-_ ]?)?0*(\d+)(?:\.0+)?$", t, re.I)
    return "DWR-{}".format(m.group(1) or "0") if m else t


def point_text(x, y, authid=""):
    """A point as a Processing point parameter's text: 'x,y [EPSG:26914]'."""
    geographic = abs(x) <= 180.0 and abs(y) <= 90.0
    fmt = "{:.8f},{:.8f}" if geographic else "{:.3f},{:.3f}"
    text = fmt.format(x, y)
    return "{} [{}]".format(text, authid) if authid else text


def parse_point(text):
    """(x, y) from 'x, y' or 'x,y [EPSG:xxxx]' (as typed in the wizard), or None."""
    t = str(text or "").split("[")[0].replace(";", ",").strip()
    parts = [p for p in t.replace(",", " ").split() if p]
    if len(parts) != 2:
        return None
    x, y = clean_number(parts[0]), clean_number(parts[1])
    return None if x is None or y is None else (x, y)


# ------------------------------------------------------------------------------- dam.json
def dam_record_values(dams_folder, dam_id):
    """v3.2.0: what <Dams folder>/<Dam ID>/dam.json offers the wizard: ({tool parameter:
    value} for height, storage, surface area, top of dam and name; the point as (x, y, crs)
    or None; log lines). Nothing when the folder or ID is not known yet."""
    dam_id = str(dam_id or "").strip()
    if not dams_folder or not dam_id:
        return {}, None, []
    rec, problem = damjson.load(os.path.join(dams_folder, damjson.folder_name(dam_id)))
    empty = dict((param, None) for param, _f, _l in damjson.PARAM_FIELDS
                 if param in PARAM_OF.values())
    vals, notes, used = damjson.fill(empty, rec)
    got = dict((k, v) for k, v in vals.items() if k in used)
    pt, note = damjson.point_from_record(rec)
    point = (pt[1], pt[2], pt[3]) if pt else None
    if note:
        notes.append(note)
    if problem:
        notes.insert(0, problem)
    return got, point, notes


def apply_dam_record(a):
    """Fill the wizard's EMPTY dam values and location from dam.json once the Dams folder and
    the dam ID are known (the terrain page calls it). Values given in the wizard win. The
    lines of what was taken are kept in a["record_notes"] and returned."""
    dam = a.setdefault("dam", {})
    got, point, notes = dam_record_values(a.get("dams_folder"), dam.get("DAM_ID"))
    labels = dict((param, label) for param, _f, label in damjson.PARAM_FIELDS)
    by_label = dict((n.split(" from dam.json")[0], n) for n in notes if " from dam.json" in n)
    lines = [n for n in notes if " from dam.json" not in n]       # problems, local datum
    for param, v in sorted(got.items()):
        if dam.get(param) in (None, ""):
            dam[param] = v
            lines.append(by_label.get(labels.get(param), "{} from dam.json: {}".format(
                labels.get(param, param), v)))
    if point and not a.get("point"):
        a["point"] = point
        lines.append(by_label.get("Dam point", "Dam point from dam.json"))
    a["record_notes"] = lines
    return lines


# ------------------------------------------------------------------------------- the answers
DEM_SUFFIXES = ("_10m_5070.tif", "_1m_5070.tif")     # what 'Download DEM' writes


def bad_dams_folder(folder):
    """Why `folder` cannot be the Dams folder, or "" when it can. A filesystem root or a
    path of only slashes ('/', '//', '\\', 'C:\\') is refused: a search there walks every
    dam's folder (and the whole disk) and picked up another dam's rasters."""
    text = str(folder or "").strip()
    if not text:
        return "Choose the Dams folder: each dam gets a folder named after its ID."
    bare = text.rstrip("/\\")
    if not bare or (len(bare) == 2 and bare[1] == ":"):
        return "The Dams folder '{}' is a drive or filesystem root. Choose a folder for the dams.".format(text)
    full = os.path.abspath(os.path.expanduser(text))
    if os.path.dirname(full) == full:
        return "The Dams folder '{}' is a drive or filesystem root. Choose a folder for the dams.".format(text)
    return ""


def dem_stem(dam_id):
    """The file stem 'Download DEM' writes for a dam (Screening core/dem_names.dem_stem)."""
    import re
    return re.sub(r"[^\w\-]+", "_", str(dam_id or "").strip()).strip("_")


def point_dem_stem(point):
    """The stem of an older download named by the point: dam_<lon>_<lat>."""
    if not point or len(point) < 2:
        return ""
    return "dam_{}_{}".format(point[0], point[1])


def dam_dem_candidates(dams_folder, dam_id, limit=12, point_stem=""):
    """DEMs for this dam only: rasters named *_10m_5070.tif / *_1m_5070.tif in
    <Dams folder>/<dam folder>/ (any depth), then <Dams folder>/terrain/<dam ID>_*.
    Another dam's folder is never searched; a bad Dams folder (root, '/') gives none."""
    if not dam_id or bad_dams_folder(dams_folder):
        return []
    base = os.path.abspath(os.path.expanduser(str(dams_folder).strip()))
    if not os.path.isdir(base):
        return []
    hits = []
    own = os.path.join(base, damjson.folder_name(dam_id))
    if os.path.isdir(own):
        for root, dirs, files in os.walk(own):
            dirs.sort()
            hits += [os.path.join(root, fn) for fn in sorted(files) if fn.endswith(DEM_SUFFIXES)]
            if len(hits) >= limit:
                break
    shared = os.path.join(base, "terrain")
    if os.path.isdir(shared):
        stems = {str(dam_id).replace(" ", "_"), damjson.folder_name(dam_id), dem_stem(dam_id)}
        if point_stem:                  # a download named by this dam's own point
            stems.add(point_stem)
        stems.discard("")
        hits += [os.path.join(shared, stem + suf) for stem in sorted(stems) for suf in DEM_SUFFIXES
                 if os.path.isfile(os.path.join(shared, stem + suf))]
    out = []
    for h in hits:
        if h not in out:
            out.append(h)
    return out[:limit]


def _shared_start():
    """Core 1.2.0: the wizard's starting breach method and Manning's n from the shared defaults
    file (damsuite.shared_defaults); the Runner's own values when Core is older or has none."""
    method, n = brmod.METHOD_PIPING, 0.05       # uniform fallback; prefer NLCD (Runner 3.27.0)
    try:
        from .damsuite import shared_defaults as SD
        vals = SD.load().values
        method = SD.runner_method(vals) or method
        n = float(vals.get("manning_n", n))
    except Exception:                                            # noqa
        pass
    return method, n


def _shared_start_pool():
    """3.19.0: the wizard's starting sunny-day pool from the shared defaults file (top of dam
    unless the file says normal pool)."""
    try:
        from .damsuite import shared_defaults as SD
        if SD.load().values.get("sunny_day_start_pool") == "normal_pool":
            return brmod.START_NORMAL
    except Exception:                                            # noqa
        pass
    return brmod.START_TOP


def default_answers(dams_folder=""):
    method, n = _shared_start()
    return {
        "layer_id": "", "feature_id": None, "mapping": {}, "dam": {},
        "point": None,                      # (x, y, authid) of the crest
        "dem_id": "", "z_units": "auto", "nlcd_id": "", "manning_id": "", "manning_n": n,
        "dams_folder": dams_folder,
        "method": method, "scenario": workflow.SCENARIO_SUNNY,
        "inflow_csv": "", "spillway_csv": "", "normal_pool_ft": None,
        "trigger": floodmod.TRIGGER_PEAK, "trigger_value": None,
        # 3.19.0: sunny-day starting pool (top of dam unless changed) and the auxiliary spillway
        "start_pool": _shared_start_pool(), "start_wse_ft": None,
        "aux_crest_ft": None, "aux_length_ft": None,
        "tier": workflow.TIER_LISFLOOD, "cell_m": workflow.DEFAULT_CELL_M,
        # 3.197.0: the first domain and the clock, same starting values as the run tool
        "length_mi": 4.0, "half_width_mi": 1.0, "duration_hr": 0.0,
        "crest_burn": workflow.CREST_BURN_DEFAULT,
    }


def build_rundam_params(a):
    """The parameters of 'Run breach model for one dam' for execAlgorithmDialog. Only what the
    wizard asked is given; every other parameter keeps the tool's default."""
    p = {}
    dam = a.get("dam") or {}
    for _key, param, _label, _kind, _req in DAM_FIELDS:
        if param in dam and dam[param] not in (None, ""):
            p[param] = dam[param]
    pt = a.get("point")
    if pt:
        p["DAM_POINT"] = point_text(pt[0], pt[1], pt[2] if len(pt) > 2 else "")
    p["METHOD"] = METHOD_IDS.index(a.get("method", brmod.METHOD_PIPING))
    p["SCENARIO"] = SCENARIO_IDS.index(a.get("scenario", workflow.SCENARIO_SUNNY))
    if a.get("scenario") in workflow.FLOOD_SCENARIOS:
        if a.get("inflow_csv"):
            p["INFLOW_CSV"] = a["inflow_csv"]
        if a.get("spillway_csv"):
            p["SPILLWAY_CSV"] = a["spillway_csv"]
        if a.get("normal_pool_ft") is not None:
            p["NORMAL_POOL_FT"] = float(a["normal_pool_ft"])
        if a.get("aux_crest_ft") is not None and a.get("aux_length_ft"):
            p["AUX_CREST_FT"] = float(a["aux_crest_ft"])
            p["AUX_LENGTH_FT"] = float(a["aux_length_ft"])
        if a.get("scenario") == workflow.SCENARIO_FLOOD:
            p["TRIGGER"] = TRIGGER_IDS.index(a.get("trigger", floodmod.TRIGGER_PEAK))
            if a.get("trigger_value") is not None:
                p["TRIGGER_VALUE"] = float(a["trigger_value"])
    else:
        sp = a.get("start_pool") or brmod.START_TOP
        if sp != brmod.START_TOP and a.get("start_wse_ft") is not None:
            p["START_POOL"] = START_POOL_IDS.index(sp)
            p["NORMAL_POOL_FT" if sp == brmod.START_NORMAL else "START_WSE_FT"] = \
                float(a["start_wse_ft"])
    if a.get("dem_id"):
        p["DEM"] = a["dem_id"]
    p["DEM_Z"] = Z_IDS.index(a.get("z_units", "auto"))
    if a.get("manning_id"):
        p["MANNING_RASTER"] = a["manning_id"]
    if a.get("nlcd_id"):
        p["NLCD_RASTER"] = a["nlcd_id"]
    p["MANNING"] = float(a.get("manning_n", 0.05))
    p["TIER"] = TIER_IDS.index(a.get("tier", workflow.TIER_LISFLOOD))
    p["CELL"] = float(a.get("cell_m", 4.0))
    # 3.197.0: first domain and clock, asked on the Models page (tool defaults 4 mi / 1 mi / auto)
    p["LENGTH_MI"] = float(a.get("length_mi", 4.0))
    p["HALF_WIDTH_MI"] = float(a.get("half_width_mi", 1.0))
    p["DURATION_HR"] = float(a.get("duration_hr", 0.0) or 0.0)
    p["CREST_BURN"] = bool(a.get("crest_burn", workflow.CREST_BURN_DEFAULT))
    # Boann, fast (algorithms.FLOOD_ENGINES index 1). The wizard does not ask yet; a window
    # that has an engine choice passes it as answers["engine"].
    p["FLOOD_ENGINE"] = int(a["engine"]) if a.get("engine") is not None else 1
    if a.get("dams_folder"):
        p["DAMS_FOLDER"] = a["dams_folder"]
    # 3.168.0: the DWR dam line of the suite data folder (Setup's scan), by structure id
    if a.get("dam_lines"):
        p["DAM_LINES"] = a["dam_lines"]
        if a.get("structure_id"):
            p["STRUCTURE_ID"] = str(a["structure_id"])
    if a.get("final_run"):                     # 3.168.0: the Models page's Final run tick
        p["FINAL_RUN"] = True
    # 3.191.0: inventory vertical_datum -> ELEV_DATUM. Omit "auto" so a saved datum
    # default is not replaced (the Runner window does the same).
    ed = a.get("elev_datum")
    if ed in ("NGVD29", "NAVD88", "local"):
        from . import algorithms as _alg
        ids = [d[0] for d in _alg.ELEV_DATUMS]
        if ed in ids:
            p["ELEV_DATUM"] = ids.index(ed)
    return p


def inspect_dem_z(path, choice="auto"):
    """(status, message) of the Terrain-page DEM unit check.

    status is one of:
      ok            the run's resolve_dem_z accepted this choice
      missing_unit  Detect from the raster found no unit; choose Meters or Feet
      file_problem  no unit choice reads this raster (scale, offset, vertical shift, ...)
      unchecked     the file was not opened (missing path, layer id, no GDAL)

    3.197.0: a unitless VRT used to pass Terrain and fail at Run. resolve_dem_z is the same
    check the run uses. An empty message is not proof the raster records a unit."""
    text = str(path or "").split("|", 1)[0]
    if not text or not os.path.isfile(text):
        return "unchecked", ""
    choice = choice or "auto"
    try:
        gdal_io.resolve_dem_z(text, choice)
    except ValueError as e:
        msg = str(e)
        if "No unit choice reads this file right" in msg:
            return "file_problem", msg
        if choice == "auto" or choice in (None, ""):
            return "missing_unit", (
                "This DEM records no elevation unit that 'Detect from the raster' can use. "
                "Choose Meters or Feet on this page. {}".format(msg))
        return "file_problem", msg
    except Exception:                                            # noqa - GDAL missing / unreadable
        return "unchecked", ""
    return "ok", ""


def auto_z_problem(path, choice="auto"):
    """The Terrain-page error for this DEM and unit choice, or "" when there is none to show.

    Kept for callers that only need the message. Status comes from inspect_dem_z."""
    status, message = inspect_dem_z(path, choice)
    return message if status in ("missing_unit", "file_problem") else ""


def elev_datum_from_inventory(text):
    """Map a DWR / inventory vertical_datum string to an ELEV_DATUMS key (3.191.0).

    'NGVD 29', 'NGVD29', '1929' -> NGVD29 (VERTCON). 'NAVD88', 'DEM', 'LiDAR' -> NAVD88.
    'local' / 'assumed' -> local. Blank / unknown -> auto (assumes NGVD29 when not stated).
    """
    try:
        from .damsuite import vdatum as VD
        kind = VD.classify(text)
    except Exception:
        kind = ""
    if kind == "NGVD29":
        return "NGVD29"
    if kind == "NAVD88":
        return "NAVD88"
    if kind == "local":
        return "local"
    return "auto"


# ------------------------------------------------------------------------------- checking pages
def validate_page(page, a, exists=os.path.isfile, isdir=os.path.isdir, models=None):
    """(errors, warnings) for one page of the wizard. Errors stop the wizard from going on.
    `models` = {"lisflood": bool, "anuga": bool} when the caller knows what is installed."""
    errors, warnings = [], []
    if page == "dam":
        dam = a.get("dam") or {}
        if not str(dam.get("DAM_ID", "")).strip():
            errors.append("Give the dam ID.")
        # v3.2.0: a value the dam's dam.json gives may be left empty (known once the Dams
        # folder is, e.g. when the wizard is gone through again)
        rec_vals, rec_point, _n = dam_record_values(a.get("dams_folder"), dam.get("DAM_ID"))
        for param in STRICTLY_POSITIVE:
            v = dam.get(param)
            label = [f[2] for f in DAM_FIELDS if f[1] == param][0]
            if v is None and rec_vals.get(param) is not None:
                warnings.append("{}: taken from dam.json ({:g}).".format(label,
                                                                      rec_vals[param]))
            elif v is None:
                errors.append("Give the value for: {}.".format(label))
            elif v <= 0:
                errors.append("{} must be greater than 0.".format(label))
        for param in NON_NEGATIVE:
            v = dam.get(param)
            if v is not None and v < 0:
                label = [f[2] for f in DAM_FIELDS if f[1] == param][0]
                errors.append("{} cannot be negative.".format(label))
        if not a.get("point") and rec_point is None:
            errors.append("The dam needs a location (x, y of a point on the crest).")
        elif not a.get("point"):
            warnings.append("Location: taken from dam.json.")
        h, top, bottom = dam.get("HEIGHT_FT"), dam.get("TOP_FT"), dam.get("BOTTOM_FT")
        if top is not None and bottom is not None and h and bottom >= top:
            errors.append("The breach bottom elevation must be below the top of dam.")
        named = bool(a.get("point")) or any(
            dam.get(k) not in (None, "") for k in (
                "DAM_ID", "DAM_NAME", "HEIGHT_FT", "STORAGE_ACFT", "TOP_FT", "AREA_AC"))
        if named and dam.get("TOP_FT") is None:
            warnings.append("No top of dam elevation: the highest DEM point within 30 m of "
                            "the dam point will be used. Check it in the run report.")
        if named and dam.get("AREA_AC") is None:
            warnings.append("No surface area: the breach is taken from storage alone.")
    elif page == "terrain":
        if not a.get("dem_id"):
            errors.append("Choose the DEM (a GeoTIFF or a VRT mosaic loaded in QGIS).")
        folder = str(a.get("dams_folder") or "").strip()
        if bad_dams_folder(folder):
            errors.append(bad_dams_folder(folder))
        elif os.path.exists(folder) and not isdir(folder):
            errors.append("The Dams folder is a file, not a folder: {}".format(folder))
        elif _in_suite_pack(folder):
            errors.append("The Dams folder is inside the read-only ND_Dam_Suite_Pack, which is "
                          "never written to. Choose a folder outside the pack: {}".format(folder))
        n = a.get("manning_n")
        if n is None or not (0.005 <= n <= 1.0):
            errors.append("Manning's n must be between 0.005 and 1.")
        if a.get("manning_id") and a.get("nlcd_id"):
            warnings.append("Both a Manning's n raster and an NLCD raster are set: the n "
                            "raster is used and the NLCD raster ignored.")
        # 3.197.0: check the raster here, including an explicit Meters / Feet choice, so a
        # file no unit can read is not waved through after the user leaves Detect.
        status, problem = inspect_dem_z(a.get("dem_path") or a.get("dem_id") or "",
                                        a.get("z_units") or "auto")
        if problem:
            errors.append(problem)
        elif a.get("z_units") == "auto":
            warnings.append("Elevation units 'detect': only units recorded in the raster are "
                            "trusted; check the units note in the run report.")
    elif page == "scenario":
        if a.get("scenario") not in workflow.FLOOD_SCENARIOS and \
                (a.get("start_pool") or brmod.START_TOP) != brmod.START_TOP:
            dam = a.get("dam") or {}
            top, wse = dam.get("TOP_FT"), a.get("start_wse_ft")
            if wse is None:
                errors.append("Give the starting pool elevation (ft), or choose 'Top of dam'.")
            elif top in (None, ""):
                warnings.append("A starting pool below the top of dam needs the top of dam "
                                "elevation (the pool is taken as its depth below it). None is "
                                "given on the dam page: the run stops unless the dam folder's "
                                "dam.json has one.")
            elif float(wse) > float(top) + 0.005:
                errors.append("The starting pool ({:g} ft) is above the top of dam ({:g} ft). A "
                              "pool above the crest needs the flood scenario.".format(
                                  float(wse), float(top)))
            else:
                warnings.append("The breach starts {:g} ft below the top of dam. ND 5.1.1 has "
                                "the sunny-day breach start at the top of dam; this run is "
                                "not that case.".format(float(top) - float(wse)))
            if a.get("method") in brmod.OVERTOPPING_METHODS \
                    and wse is not None and top not in (None, "") and float(wse) < float(top):
                warnings.append("An overtopping breach with the pool below the crest: water "
                                "cannot overtop from there. Use a flood scenario for an "
                                "overtopping failure.")
        if a.get("scenario") in workflow.FLOOD_SCENARIOS:
            if (a.get("aux_crest_ft") is None) != (not a.get("aux_length_ft")):
                errors.append("The auxiliary spillway needs both its crest elevation (ft) and "
                              "its length (ft); leave both empty for none.")
        if a.get("scenario") in workflow.FLOOD_SCENARIOS:
            inflow = str(a.get("inflow_csv") or "").strip()
            if not inflow:
                errors.append("The flood scenario needs the PMF inflow hydrograph "
                              "(a CSV: time in hours, discharge in cfs).")
            elif not exists(inflow):
                errors.append("The inflow CSV does not exist: {}".format(inflow))
            spill = str(a.get("spillway_csv") or "").strip()
            if spill and not exists(spill):
                errors.append("The spillway CSV does not exist: {}".format(spill))
            if a.get("normal_pool_ft") is None and not spill:
                errors.append("The flood scenario needs the normal pool elevation or a "
                              "spillway rating CSV.")
            if a.get("scenario") == workflow.SCENARIO_FLOOD and \
                    a.get("trigger") != floodmod.TRIGGER_PEAK and a.get("trigger_value") is None:
                errors.append("Give the failure time (hours) or pool elevation (ft) for the "
                              "chosen trigger.")
            dam = a.get("dam") or {}
            if not spill:
                warnings.append("No spillway rating: the only releases are the breach and, "
                                "above the crest, the overtopping flow.")
            if dam.get("CREST_LENGTH") is None:
                warnings.append("No crest length (Dam page): overtopping of the embankment "
                                "cannot be computed without it.")
    elif page == "model":
        if workflow.no_breach_tier_problem(a.get("scenario"), a.get("tier")):
            errors.append(workflow.no_breach_tier_problem(a.get("scenario"), a.get("tier")))
        cell = a.get("cell_m")
        length = a.get("length_mi", 4.0)
        half = a.get("half_width_mi", 1.0)
        dur = a.get("duration_hr", 0.0)
        if length is None or float(length) < 0.25:
            errors.append("The first-domain length must be at least 0.25 mi.")
        if half is None or float(half) < 0.1:
            errors.append("The first-domain half-width must be at least 0.1 mi.")
        if dur is not None and float(dur) < 0.0:
            errors.append("The simulation duration cannot be negative (0 = automatic).")
        if cell is None or cell < 1.0:
            errors.append("The cell size must be at least 1 m.")
        elif cell_finer_than_dem(a.get("dem_cell_m"), cell) and not a.get("fine_cell_ok"):
            errors.append(dem_cell_note(a.get("dem_cell_m"), cell)
                          + " Tick \"Use a cell finer than this DEM\" to continue.")
        elif cell < 5.0:
            warnings.append("A cell size under 5 m makes very large models; use the estimate "
                            "below before running.")
        if models is not None:
            # Boann ships with the suite. A missing LISFLOOD-FP does not stop the page when
            # Boann can run (D14). Pass boann=False to say it cannot.
            boann = models.get("boann", True)
            if not models.get("lisflood") and not boann:
                errors.append("No engine can run. LISFLOOD-FP was not found and Boann is not "
                              "available. Run the suite installer, or set LISFLOOD-FP in "
                              "Processing > Options > Providers > DamSafety Runner.")
            elif not models.get("lisflood"):
                warnings.append("LISFLOOD-FP was not found. This run uses Boann, which needs "
                                "no separate install.")
            if a.get("tier") == workflow.TIER_BOTH and not models.get("anuga"):
                errors.append("The ANUGA tier needs the ANUGA Python environment, which was "
                              "not found.")
        if a.get("tier") == workflow.TIER_BOTH:
            warnings.append("ANUGA adds from a few minutes to several hours to the run.")
    else:
        raise ValueError("unknown page {!r}".format(page))
    return errors, warnings


def validate_all(a, **kw):
    """(errors, warnings) of every page, each message prefixed by its page."""
    errs, warns = [], []
    for page in PAGES:
        e, w = validate_page(page, a, **kw)
        errs += ["{}: {}".format(page, m) for m in e]
        warns += ["{}: {}".format(page, m) for m in w]
    return errs, warns


# ------------------------------------------------------------------------------- the estimate
def rescale_plan(plan, cell_m):
    """The plan of workflow.preview() for another cell size: same domain, cells scale with
    the inverse square (an estimate; the domain snaps to whole cells in a real run)."""
    p = copy.deepcopy(plan)
    old = float(plan["cell_m"])
    p["cells"] = int(round(plan["cells"] * (old / float(cell_m)) ** 2))
    p["cell_m"] = float(cell_m)
    return p


def estimate_lines(plan, rate, tier):
    """The text lines of core.estimate for a plan, the measured rate and the tier id."""
    if not plan.get("breach_occurs", True):
        return ["The dam does not fail in this flood: there is nothing to model."]
    est = estmod.estimate(plan, rate, tier == workflow.TIER_BOTH)
    return estmod.describe(plan, est)


class EstimateError(Exception):
    """The estimate could not be made; the message is for the user."""


class EstimateCache(object):
    """Live run-time estimate for the wizard.

    `make_plan(params)` -> (plan, context) does the expensive setup (workflow.preview through
    the tool's own parameter handling) and `measure_rate(context)` times a test flood; both are
    given by the caller so this class runs without QGIS. The plan is kept while the answers
    that shape it stay the same, and a change of the cell size or the tier only rescales it. The
    measured rate belongs to the context it was timed in (engine and threads): another engine is
    timed again."""
    IGNORED = ("CELL", "TIER", "MANNING", "MANNING_RASTER", "NLCD_RASTER", "DAMS_FOLDER")

    def __init__(self, make_plan, measure_rate):
        self.make_plan, self.measure_rate = make_plan, measure_rate
        self.key = None
        self.plan = None
        self.context = None
        self.rate = None

    @classmethod
    def key_of(cls, answers):
        p = build_rundam_params(answers)
        for k in cls.IGNORED:
            p.pop(k, None)
        return json.dumps(p, sort_keys=True, default=str)

    def has_plan(self, answers):
        return self.plan is not None and self.key == self.key_of(answers)

    def compute(self, answers, force=False):
        """Set up the dam at the answers' cell size and time the test flood if needed.
        Returns the text lines."""
        key = self.key_of(answers)
        if force or self.plan is None or key != self.key:
            params = build_rundam_params(answers)
            try:
                plan, context = self.make_plan(params)
            except EstimateError:
                raise
            except Exception as e:
                raise EstimateError(str(e) or type(e).__name__)
            if context != self.context:         # another engine: the speed is not this one's
                self.rate = None
            self.key, self.plan, self.context = key, plan, context
        if self.plan.get("breach_occurs", True) and self.rate is None:
            try:
                rate = self.measure_rate(self.context)
            except Exception as e:
                raise EstimateError(str(e) or type(e).__name__)
            if not rate:
                raise EstimateError("The LISFLOOD-FP test flood did not run: use 'Check the "
                                    "model installation' from the plugin menu.")
            self.rate = rate
        return self.lines(answers)

    def lines(self, answers):
        """The estimate for the answers' cell size and tier from the cached plan and rate, or
        None when there is no plan for these answers yet."""
        if not self.has_plan(answers):
            return None
        if not self.plan.get("breach_occurs", True):        # nothing to rescale or time
            return estimate_lines(self.plan, None, answers.get("tier"))
        if self.rate is None:
            return None
        plan = rescale_plan(self.plan, answers.get("cell_m", self.plan["cell_m"]))
        return estimate_lines(plan, self.rate, answers.get("tier", workflow.TIER_LISFLOOD))

    def reset(self):
        self.key = self.plan = self.context = self.rate = None


# ------------------------------------------------------------------------------- the review
def review_text(a, estimate=None, warnings=()):
    """The last page: what will be put into the tool's dialog."""
    dam = a.get("dam") or {}
    lines = ["Dam"]
    for _key, param, label, _kind, _req in DAM_FIELDS:
        if param in dam:
            lines.append("  {}: {}".format(label.split(" (")[0], dam[param]))
    pt = a.get("point")
    if pt:
        lines.append("  Location: {}".format(point_text(pt[0], pt[1], pt[2] if len(pt) > 2 else "")))
    lines += ["", "Terrain",
              "  DEM: {}".format(a.get("dem_name") or a.get("dem_id") or "(none)"),
              "  Elevation units: {}".format(Z_LABELS.get(a.get("z_units"), a.get("z_units")))]
    if a.get("manning_id"):
        lines.append("  Manning's n raster: {}".format(a.get("manning_name") or a["manning_id"]))
    elif a.get("nlcd_id"):
        lines.append("  NLCD land cover: {}".format(a.get("nlcd_name") or a["nlcd_id"]))
    lines.append("  Manning's n elsewhere: {:g}".format(a.get("manning_n", 0.05)))
    lines.append("  Dams folder: {}".format(a.get("dams_folder") or "(none)"))
    lines += ["", "Scenario",
              "  Breach: {}".format(brmod.METHOD_LABELS.get(a.get("method"), a.get("method"))),
              "  {}".format(SCENARIO_LABELS.get(a.get("scenario"), a.get("scenario")))]
    if a.get("scenario") in workflow.FLOOD_SCENARIOS:
        lines.append("  Inflow: {}".format(a.get("inflow_csv") or "(none)"))
        if a.get("spillway_csv"):
            lines.append("  Spillway rating: {}".format(a["spillway_csv"]))
        if a.get("normal_pool_ft") is not None:
            lines.append("  Normal pool: {:g} ft".format(a["normal_pool_ft"]))
        if a.get("aux_crest_ft") is not None and a.get("aux_length_ft"):
            lines.append("  Auxiliary spillway: crest {:g} ft, {:g} ft long".format(
                a["aux_crest_ft"], a["aux_length_ft"]))
        if a.get("scenario") == workflow.SCENARIO_FLOOD_NO_BREACH:
            lines.append("  The dam does not fail: the flood is the routed outflow")
        else:
            lines.append("  The dam fails {}{}".format(
                TRIGGER_LABELS.get(a.get("trigger"), a.get("trigger")),
                "" if a.get("trigger_value") is None else " ({:g})".format(a["trigger_value"])))
    elif (a.get("start_pool") or brmod.START_TOP) != brmod.START_TOP \
            and a.get("start_wse_ft") is not None:
        lines.append("  Starting pool: {} at {:g} ft (not the ND 5.1.1 top of dam)".format(
            START_POOL_LABELS.get(a.get("start_pool"), a.get("start_pool")).lower(),
            a["start_wse_ft"]))
    lines += ["", "Models",
              "  {}".format(TIER_LABELS.get(a.get("tier"), a.get("tier"))),
              "  Flood engine: {}".format(engine_text(a)),
              "  Cell size: {:g} m".format(a.get("cell_m", 4.0)),
              "  First domain: {:g} mi downstream, {:g} mi half-width".format(
                  float(a.get("length_mi", 4.0)), float(a.get("half_width_mi", 1.0))),
              "  Duration: {}".format(
                  "automatic" if not a.get("duration_hr") else
                  "{:g} h".format(float(a.get("duration_hr")))),
              "  Crest burn: {}".format(
                  "on" if a.get("crest_burn", workflow.CREST_BURN_DEFAULT) else "off")]
    if estimate:
        lines += ["", "Run time"] + ["  " + ln for ln in estimate]
    if a.get("record_notes"):
        lines += ["", "From the dam's dam.json"] + ["  " + n for n in a["record_notes"]]
    if warnings:
        lines += ["", "Check before running"] + ["  - " + w for w in warnings]
    lines += ["", "'Run now' runs 'Run breach model for one dam' with these values in the "
              "background; the results are added to the map when it ends. Tick 'Open the full "
              "tool instead' for everything else (structures, roads, DEM conditioning, ANUGA "
              "settings): 'Open the tool' then opens its dialog with these values filled in."]
    return "\n".join(lines)


def engine_text(a):
    """3.168.0: the review page's flood engine line."""
    if a.get("final_run"):
        return "Final run (EAP): Boann FV1 on 4 m cells"
    eng = int(a["engine"]) if a.get("engine") is not None else 1
    for i, label in ENGINE_CHOICES:
        if i == eng:
            return label
    return str(eng)


def finish_text(a):
    """3.168.0: the wizard's last button: Run now, or Open the tool... when the full tool is
    asked for."""
    return "Open the tool\u2026" if a.get("open_tool") else "Run now"
