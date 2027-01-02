"""Processing algorithms of the DamSafety Runner provider (id ndbreach)."""
import copy
import csv
import math
import os
import re
import time
import traceback

import numpy as np
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY,
                       QgsProcessingAlgorithm, QgsProcessingContext, QgsProcessingException,
                       QgsProcessingOutputFile, QgsProcessingOutputFolder,
                       QgsProcessingOutputRasterLayer, QgsProcessingOutputString,
                       QgsProcessingParameterBoolean, QgsProcessingParameterCrs,
                       QgsProcessingParameterEnum, QgsProcessingParameterFeatureSource,
                       QgsProcessingParameterField, QgsProcessingParameterFile,
                       QgsProcessingParameterFileDestination, QgsProcessingParameterNumber,
                       QgsProcessingParameterPoint, QgsProcessingParameterRasterLayer,
                       QgsProcessingParameterString)

from . import qgis_io as qio
from .compat import (NUM_DOUBLE, NUM_INT, FILE_FILE, FILE_FOLDER, SOURCE_POINT, SOURCE_LINE,
                     SOURCE_POLYGON, FIELD_NUMERIC, FIELD_ANY, set_advanced)
from .core import (workflow, breach as brmod, flood as floodmod, impacts as impmod,
                   structures as structmod, conditioning as condmod, nd_data, handoff,
                   sensitivity as sensmod, cascade as cascmod, estimate as estmod,
                   outlets as outmod, damjson, stoprule, products as prodmod)
from .core.lisflood import Cancelled, ModelError, check_lisflood
from .core.lisflood import MAIN_SOLVERS as lfmod_order, SOLVER_LABELS as lfmod_labels  # 3.16.0
from .core import lisflood as lfmod_wall        # audit P2: the wall-clock limit defaults
from .core.storm_grid import TEXTURES as STORM_TEXTURES     # 3.147.0
from .core import sgc as sgc_defaults                # 3.26.0: sub-grid channel defaults
from .damsuite import structure_flags as sflags
from .core.anuga_model import check_anuga
from .core.units import FT, MILE, ARRIVAL_DEPTH_FT
from .core import vdatum_run as vdrun
from .core import dwr_slope
from .core import dwr_lines                        # 3.20.13
from .core import batch_workers as bworkers           # 3.20.0: several dams at a time

PROVIDER_ID = "ndbreach"
SET_LISFLOOD = "NDBREACH_LISFLOOD_EXE"
SET_BUILTIN = "NDBREACH_USE_BUILTIN"       # opt in to the built-in screening engine (M5)
SET_ANUGA = "NDBREACH_ANUGA_PYTHON"
SET_THREADS = "NDBREACH_THREADS"
SET_ALLOW_UNPATCHED = "NDBREACH_ALLOW_UNPATCHED"   # opt in to an unpatched LISFLOOD-FP build
SET_SOLVER = "NDBREACH_LISFLOOD_SOLVER"           # 3.16.0: default LISFLOOD-FP solver (text)
# 3.26.0: sub-grid channels (core/sgc.py); labels in sgc.START_MODES order
SGC_START_LABELS = ("Auto (full on hydro-flattened water, else empty)", "Empty", "Full")
SQMI_KM2 = 2.589988110336
SET_CREST_DEM = "NDBREACH_CREST_BURN_DEM"         # 3.15.0: the 1 m DEM (VRT) the crest burn reads

METHODS = [(m, brmod.METHOD_LABELS[m]) for m in brmod.METHODS]


# 3.148.0: the breach weir coefficient choices (BreachOverrides.weir_c, display text)
BREACH_WEIR_C_CHOICES = (
    (None, "Fread broad-crested 3.1 (sides 2.45) - the standing default"),
    (brmod.WEIR_C_TD39, "HEC TD-39: 2.6 widening phase / 3.2 still cutting down, by the "
                        "breach phase at the peak"),
    (2.6, "2.6 (TD-39 broad-crested, large storage)"),
    (3.2, "3.2 (TD-39 sharp-crested, small storage or clay)"))


def _xz_overrides(alg, parameters, context):
    """3.21.0: the Xu & Zhang (2009) dam type and erodibility, when the algorithm has them.
    3.148.0: also the Von Thun & Gillette cohesive switch and the breach weir coefficient."""
    out = {}
    if alg.parameterDefinition("VTG_COHESIVE") is not None:
        out["vtg_cohesive"] = alg.parameterAsBool(parameters, "VTG_COHESIVE", context)
    if alg.parameterDefinition("BREACH_WEIR_C") is not None:
        i = alg.parameterAsEnum(parameters, "BREACH_WEIR_C", context)
        if 0 < i < len(BREACH_WEIR_C_CHOICES):
            out["weir_c"] = BREACH_WEIR_C_CHOICES[i][0]
    if alg.parameterDefinition("XZ_DAM_TYPE") is not None:
        i = alg.parameterAsEnum(parameters, "XZ_DAM_TYPE", context)
        out["xz_dam_type"] = brmod.XZ_DAM_TYPES[i] if 0 <= i < len(brmod.XZ_DAM_TYPES) \
            else brmod.XZ_DAM_TYPES[0]
    if alg.parameterDefinition("XZ_ERODIBILITY") is not None:
        i = alg.parameterAsEnum(parameters, "XZ_ERODIBILITY", context)
        out["xz_erodibility"] = brmod.XZ_ERODIBILITY[i] if 0 <= i < len(brmod.XZ_ERODIBILITY) \
            else "medium"
    return out
from .popup_logic import HECRAS_GMSH_TIP, HECRAS_CREST_TIP   # noqa: E402  v3.10.22
TIERS = [(workflow.TIER_LISFLOOD, "LISFLOOD-FP only"),
         (workflow.TIER_BOTH, "LISFLOOD-FP for the extent, then ANUGA (final results from ANUGA)"),
         # appended (design #68): indices 0 and 1 and the default are unchanged
         (workflow.TIER_HECRAS, "LISFLOOD-FP then HEC-RAS 2D (final results from HEC-RAS; "
                                "needs HEC-RAS 6.6, see help)")]
# 3.22.0: the run tools' flood engine choice. 3.121.0: Boann, fast (index 1, "gpu") is the
# default. LISFLOOD-FP stays index 0. The index order is unchanged: a saved model keeps its engine.
FLOOD_ENGINES = ("lisflood", "gpu", "gpu-fv", "gpu-fv2", "gpu-dg2", "gpu-sgc", "gpu-subfv",
                 "auto", "gpu-subli", "gpu-fvq", "gpu-accq")
# 3.44.0: plain labels (the engine runs on a Mac's GPU or any computer's CPU, so no label says
# "Apple GPU"), research solvers marked Advanced, and "Recommended (auto)" APPENDED so saved
# models and scripts keep their indices. 3.121.0: the default index is 1, Boann fast, not 0.
FLOOD_ENGINES_TEXT = [
    "LISFLOOD-FP (the standard engine)",
    "Boann, fast (ACC local inertial; Mac GPU, OpenCL GPU or any CPU)",
    "Boann, shock-capturing (HLLC; sharp dam-break fronts and jumps)",
    "Advanced: Boann, shock-capturing 2nd order (MUSCL + SSP-RK2)",
    "Advanced: Boann, discontinuous Galerkin 2nd order (RKDG2)",
    # 3.131.0: index 5 (gpu-sgc) is retired but keeps its slot so later indices do not move;
    # choosing it stops with lisflood.SGC_RETIRED_MSG
    "Retired: Boann, sub-grid channels (use sub-grid local inertial instead)",
    "Advanced: Boann, sub-grid finite volume (coarse grid; research, can over-pond narrow channels)",
    "Recommended (auto): picks for this computer",
    # 3.79.0, appended (indices 0-7 unchanged)
    "Advanced: Boann, sub-grid local inertial (coarse cells that keep the DEM's detail; new)",
    # 3.144.0, appended (indices 0-8 unchanged): Boann on a block quadtree
    "Advanced: Boann, shock-capturing on a quadtree (fine cells where the ground needs them; new)",
    "Advanced: Boann, fast on a quadtree (ACC; floodplains, not steep fast fronts; new)"]
DEFAULT_MAX_EXTENT_MI = 20.0     # the run tools' and Setup's default largest domain side
ZUNITS = [("auto", "Detect from the raster"), ("feet", "Feet"),
          ("us_feet", "US survey feet"), ("meters", "Meters"),
          # 3.10.89 review round 3, appended (indices 0-3 unchanged): an explicit unit used
          # although the raster's unit tag says otherwise (gdal_io.Z_TAG_WRONG)
          ("feet_tag_wrong", "Feet (the raster's unit tag is wrong)"),
          ("us_feet_tag_wrong", "US survey feet (the raster's unit tag is wrong)"),
          ("meters_tag_wrong", "Meters (the raster's unit tag is wrong)")]
# v3.2.0: one EAP map (ND Dam Hazard's map book); this tool's SVG is a preview
EAP_MAP_CHOICES = [(c, prodmod.EAP_LABELS[c]) for c in prodmod.EAP_CHOICES]
SCENARIOS = [(workflow.SCENARIO_SUNNY, "Sunny day: no inflow, breach at the top of dam "
                                        "(ND 5.1.1)"),
             (workflow.SCENARIO_FLOOD, "Flood: PMF inflow, with the breach and without it "
                                       "(incremental damage, ND 6.4)"),
             # 3.19.0, appended (indices 0-1 unchanged)
             (workflow.SCENARIO_FLOOD_NO_BREACH,
              "Flood, NO breach: PMF inflow through the spillways and outlets and over the "
              "crest; the dam stands")]
# 3.19.0: where the pool stands when a sunny-day breach starts. Top of dam is ND 5.1.1 and the
# default; the others are the engineer's choice and say so in the report.
START_POOL_CHOICES = [(brmod.START_TOP, "Top of dam (ND 5.1.1; the default)"),
                      (brmod.START_NORMAL, "Normal pool (give the normal pool elevation)"),
                      (brmod.START_STATED, "An elevation I state (give it below)")]
TRIGGERS = [(floodmod.TRIGGER_PEAK, "at the highest pool level"),
            (floodmod.TRIGGER_TIME, "at a set time (hours after the inflow starts)"),
            (floodmod.TRIGGER_WSE, "when the pool reaches an elevation (ft)")]
STRUCT_KINDS = [(structmod.KIND_CULVERT, "Culvert"), (structmod.KIND_BRIDGE, "Bridge"),
                (structmod.KIND_NOTCH, "Open notch / breached road")]
STRUCT_FIELD_SYNONYMS = {
    "S_KIND": ("type", "kind", "structure_type", "structtype"),
    "S_WIDTH": ("width", "span", "width_ft", "diameter", "dia", "span_ft"),
    "S_HEIGHT": ("height", "rise", "height_ft", "rise_ft"),
    "S_BARRELS": ("barrels", "n_barrels", "num_barrels", "cells"),
    "S_SHAPE": ("shape", "culvert_shape"),
    "S_INV_UP": ("invert_up", "inv_up", "upstream_invert", "invert_us"),
    "S_INV_DN": ("invert_dn", "inv_dn", "downstream_invert", "invert_ds"),
    "S_NAME": ("name", "id", "structure_id", "label"),
}


def _setting(key, default=""):
    try:
        from processing.core.ProcessingConfig import ProcessingConfig
        v = ProcessingConfig.getSetting(key)
        return default if v in (None, "") else v
    except Exception:
        return default


def _suite_source_label(key):
    """Where the suite value of `key` comes from, for the self-test report: a project entry, the
    computer setting or the environment variable (suite_config.get reads them in that order)."""
    try:
        from .damsuite import suite_config as _sc
        src = _sc.source(key)
        env = _sc.ENV.get(key, "")
    except Exception:                                            # noqa - a report label only
        src, env = "", ""
    if src == "project":
        return "project setting NDDamSuite/" + key
    if src == "env" and env:
        return "environment variable " + env
    return "suite setting ndsuite/" + key


def _suite_setting(key, default=""):
    """The suite setting DamSafety Setup writes, read through the one suite store: a project
    override, the computer setting (QgsSettings 'ndsuite/<key>') or the environment variable.
    Empty when unset or QGIS is unavailable. Setup writes lisflood_exe / anuga_python here, not
    to the Runner provider's own ProcessingConfig key, so find_lisflood must consult it."""
    try:
        from .damsuite.suite_config import get as _suite_get
        v = _suite_get(key)
        return v if v not in (None, "") else default
    except Exception:
        return default



def _why_not_a_file(path):
    """Why a set engine path cannot be used, in words: a link whose target is gone, a folder, or
    nothing there at all."""
    if os.path.islink(path) and not os.path.exists(path):
        return "is a link to {}, which does not exist".format(os.path.realpath(path))
    if os.path.isdir(path):
        return "is a folder, not a program"
    if os.path.lexists(path) or os.path.exists(os.path.realpath(path)):
        return "is not a file"
    return "does not exist"


def _line_midpoint(part):
    """Point halfway along the line, not the middle vertex."""
    if len(part) == 2:
        return QgsPointXY((part[0].x() + part[1].x()) / 2.0, (part[0].y() + part[1].y()) / 2.0)
    lengths = [0.0]
    for a, b in zip(part, part[1:]):
        lengths.append(lengths[-1] + ((b.x() - a.x()) ** 2 + (b.y() - a.y()) ** 2) ** 0.5)
    half = lengths[-1] / 2.0
    for i in range(1, len(lengths)):
        if lengths[i] >= half:
            span = lengths[i] - lengths[i - 1] or 1.0
            t = (half - lengths[i - 1]) / span
            a, b = part[i - 1], part[i]
            return QgsPointXY(a.x() + t * (b.x() - a.x()), a.y() + t * (b.y() - a.y()))
    return part[len(part) // 2]


def _dams_parent(path):
    """The Dams folder `path`, refused when it is in the read-only ND_Dam_Suite_Pack:
    no run writes there (dam folders, rasters, reports, dam.json)."""
    from .damsuite.suite_config import in_suite_pack, default_dams_folder
    if in_suite_pack(path):
        raise QgsProcessingException(
            "The Dams folder {} is inside the ND_Dam_Suite_Pack, which is read-only and is "
            "never written to. Choose a Dams folder outside the pack (for example {}).".format(
                path, default_dams_folder()))
    return path


def _safe_name(s):
    s = re.sub(r"[^\w\- ]+", "_", str(s)).strip()
    return s or "dam"


def _point_along_line(line, frac):
    """The point `frac` (0-1) of the way along `line`."""
    best = np.asarray(line, float)
    seg = np.hypot(*np.diff(best, axis=0).T)
    total = float(seg.sum())
    if total <= 0:
        return (float(best[0][0]), float(best[0][1]))
    target = min(max(frac, 0.0), 1.0) * total
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    i = int(np.clip(np.searchsorted(cum, target, side="right") - 1, 0, len(seg) - 1))
    t = (target - cum[i]) / seg[i] if seg[i] > 0 else 0.0
    q = best[i] + t * (best[i + 1] - best[i])
    return (float(q[0]), float(q[1]))


def _point_along_nearest(lines, xy, frac):
    """The point `frac` (0-1) of the way along the line nearest `xy`."""
    best, bd = None, None
    for ln in lines:
        p = np.asarray(ln, float)
        d = np.min(np.hypot(p[:, 0] - xy[0], p[:, 1] - xy[1]))
        if bd is None or d < bd:
            best, bd = ln, d
    return _point_along_line(best, frac)


def _crest_line_near(lines, xy, max_m=500.0):
    """Crest line whose midpoint is nearest `xy` within `max_m` m (else None); midpoint like `_crest_from_dam_line`."""
    best, bd = None, None
    for ln in lines:
        mx, my = _point_along_line(ln, 0.5)
        d = ((mx - xy[0]) ** 2 + (my - xy[1]) ** 2) ** 0.5
        if bd is None or d < bd:
            best, bd = ln, d
    if best is None or bd > max_m:
        return None
    return best


CREST_SNAP_M = 500.0      # a crest line farther than this from the dam point is not its line
# 3.20.13: a CREST_LINE matched by structure id that fails the DWR line guard
CREST_REFUSED = "Crest line (CREST_LINE) of structure {} not used: {}"


def _nearest_on_line(line, xy):
    """(distance, (x, y)) of the point of polyline `line` nearest `xy` (segments, not vertices)."""
    p = np.asarray(line, float)
    best = None
    for a, b in zip(p[:-1], p[1:]):
        ab = b - a
        L2 = float(ab @ ab)
        t = 0.0 if L2 <= 0 else min(max(float((np.asarray(xy) - a) @ ab) / L2, 0.0), 1.0)
        q = a + t * ab
        d = float(math.hypot(q[0] - xy[0], q[1] - xy[1]))
        if best is None or d < best[0]:
            best = (d, (float(q[0]), float(q[1])))
    return best


def _dwr_ids(dam_id, rec):
    """The DWR structure numbers a dam may carry: dam.json's dwr_structure_id and the digits of
    a 'DWR-2801' style dam ID. Strings without leading zeros. A Finder candidate id
    (FIND-XXXXXXXX, or find_id / finder_id on the record) is kept whole, the same key
    dwr_lines.sid_key uses, so its crest line matches by id."""
    out = set()
    v = getattr(rec, "get", lambda _k: None)("dwr_structure_id") if rec is not None else None
    for x in (v, ):
        if x not in (None, ""):
            out.add(str(x).strip().split(".")[0].lstrip("0") or "0")
    m = re.match(r"^\s*DWR[-_ ]?0*(\d+)\s*$", str(dam_id or ""), re.I)
    if m:
        out.add(m.group(1).lstrip("0") or "0")
    getter = getattr(rec, "get", lambda _k: None) if rec is not None else (lambda _k: None)
    for x in (dam_id, getter("find_id"), getter("finder_id"), getter("structure_id")):
        s = dwr_lines.sid_key(x)
        if s and not s.isdigit():
            out.add(s)
    return out


def _own_crest_lines(lines_attrs, ids, id_field):
    """The crest lines whose structure id is one of the dam's (dwr_lines.sid_key on both sides:
    2645, '02645', 'DWR-2645' match '2645')."""
    if not (ids and id_field):
        return []
    return [(ln, at) for ln, at in lines_attrs if dwr_lines.sid_key(at.get(id_field)) in ids]


def _pick_crest_line(lines_attrs, center_xy, ids, id_field):
    """(line, distance, how) of the crest line for this dam, or (None, d, reason). The line whose
    structure id matches the dam's DWR number wins; otherwise the line nearest the dam point, and
    only within CREST_SNAP_M. `lines_attrs` is a list of (line, {field: value}). When the dam has
    structure ids and the layer an id field but no line matches, only a line without a structure
    id is taken (3.20.13 review: never another structure's line, which would also block the dam's
    own DWR line). A value that is no structure id (blank, 0, a name such as 'Main dam', a NID)
    counts as none (dwr_lines.sid_key)."""
    if not lines_attrs:
        return None, None, "no crest line near the dam"
    if ids and id_field:
        hit = _own_crest_lines(lines_attrs, ids, id_field)
        if hit:
            # 3.20.13: held to the DWR line guard (core/dwr_lines.guard: nearest point within
            # 500 m, centre within 1000 m, not degenerate); a refused match is never replaced
            # by the nearest line (a neighbour's)
            refused = None
            for ln in sorted((h[0] for h in hit),
                             key=lambda l: _nearest_on_line(l, center_xy)[0]):
                why, _gi = dwr_lines.guard([tuple(map(float, q)) for q in np.asarray(ln)],
                                           center_xy)
                if why is None:
                    return ln, _nearest_on_line(ln, center_xy)[0], "DWR structure {}".format(
                        sorted(ids)[0])
                refused = refused or why
            return None, _nearest_on_line(hit[0][0], center_xy)[0], \
                CREST_REFUSED.format(sorted(ids)[0], refused)
        blank = [(ln, at) for ln, at in lines_attrs
                 if dwr_lines.sid_key(at.get(id_field)) in ("", "0")]
        if not blank:
            ln = min((x[0] for x in lines_attrs), key=lambda l: _nearest_on_line(l, center_xy)[0])
            return None, _nearest_on_line(ln, center_xy)[0], \
                "no crest line for structure {} (the lines near it are other structures')" \
                .format("/".join(sorted(ids)))
        lines_attrs = blank
    ln = min((x[0] for x in lines_attrs), key=lambda l: _nearest_on_line(l, center_xy)[0])
    d = _nearest_on_line(ln, center_xy)[0]
    if d > CREST_SNAP_M:
        return None, d, "the nearest crest line is {:.0f} m from the dam point".format(d)
    return ln, d, "nearest line"


def _floats(text, default=()):
    """'0.7, 1.4' -> (0.7, 1.4)"""
    out = []
    for p in re.split(r"[,;\s]+", str(text or "").strip()):
        if p:
            try:
                out.append(float(p))
            except ValueError:
                raise QgsProcessingException("'{}' is not a number in the list '{}'".format(
                    p, text))
    return tuple(out) if out else tuple(default)


def _source_has_features(source):
    try:
        n = source.featureCount()
    except Exception:
        n = -1
    if n > 0:
        return True
    if n == 0:
        return False
    try:
        for _f in source.getFeatures():
            return True
    except Exception:
        return False
    return False



DEM_RESAMPLE_AUTO = "Automatic"


def qa_maps_param(alg, parameters, context):
    """The QA_MAPS enum as a core.qa_maps mode (the default when the tool has no QA_MAPS)."""
    from .core import qa_maps
    if alg.parameterDefinition("QA_MAPS") is None or parameters.get("QA_MAPS") in (None, ""):
        return qa_maps.DEFAULT_QA_MAPS
    return qa_maps.normalize(int(alg.parameterAsEnum(parameters, "QA_MAPS", context)))


# 3.20.11: DAM_POINT_CHECK (core/dam_point_check.py); the index order is the parameter's
DAM_POINT_CHECK_MODES = ("off", "warn", "move")
DAM_POINT_CHECK_LABELS = (
    "Off (use the dam point as given, as before 3.20.11)",
    "Warn only (check it; never move it)",
    "Move clear cases (use the embankment found; otherwise warn) - the default")
DAM_POINT_CHECK_TIP = (
    "When there is no dam line, crest line, breach inflow point or top of dam, the dam point is "
    "checked against the reservoir and embankment on the DEM (LiDAR, 5 m or finer). When the "
    "point is clearly off the dam (on the water, on high ground beside the pond, or the inflow "
    "would land in the pond) and the embankment is unambiguous (flat water, one pond, the "
    "right height and length, no neighbouring dam), the embankment is used as the dam line and "
    "the run says so first in its warnings; otherwise the point is kept and a REVIEW warning "
    "says why. A point on the embankment but 10 m or more from the centre of the line found "
    "moves along to that centre under the same checks (3.20.13). The other dams of a batch (or "
    "a cascade) are its neighbours; a single dam has none, and the report says the neighbour "
    "check was not made. Move is the default (3.20.13; the hold-out of 43 dams had 2 wrong "
    "moves, both DWR-2713, a side dike of the same pond); a batch dam with a DWR dam line uses "
    "that line instead (USE_DWR_LINES). Warn only never moves: its REVIEW warning says where "
    "the embankment is and whether Move would use it. Off is as before 3.20.11. The "
    "environment variable NDBREACH_DAM_POINT_CHECK (off / warn / move) wins over this.")


def _batch_points(feats, id_field, to_dem, height_field=None):
    """3.20.11: [(index, dam id, point in the DEM CRS, height ft or None)] of a batch's dams (the
    dam point check's neighbours; G7c also reads their height)."""
    out = []
    for j, f in enumerate(feats):
        try:
            g = f.geometry()
            if g is None or g.isEmpty():
                continue
            did = str(f[id_field]).strip() if id_field else str(f.id())
            h = None
            if height_field:
                try:
                    h = qio.num(f[height_field])
                except Exception:                           # noqa: BLE001
                    h = None
            out.append((j, did, to_dem.transform(g.centroid().asPoint()), h))
        except Exception:                                   # noqa: BLE001 - a bad feature
            continue
    return out


def _other_dams_near(points, i, p, to_work, crs, radius_m=3000.0):
    """3.20.11: the other dams of the batch within radius_m of dam i (point p, DEM CRS) as
    [(id, (x, y) work CRS, height ft or None)], or None."""
    try:
        geo = bool(crs.isGeographic())
    except Exception:                                       # noqa: BLE001
        geo = False
    lim = 0.05 if geo else radius_m * 3.5          # a coarse box first (degrees, metres or feet)
    here = to_work.transform(QgsPointXY(p))
    out = []
    for pt in points or ():
        j, did, q = pt[:3]
        h = pt[3] if len(pt) > 3 else None
        if j == i or abs(q.x() - p.x()) > lim or abs(q.y() - p.y()) > lim:
            continue
        try:
            w = to_work.transform(QgsPointXY(q))
        except Exception:                                   # noqa: BLE001
            continue
        d = math.hypot(w.x() - here.x(), w.y() - here.y())
        if 0.0 < d <= radius_m:
            out.append((did, (float(w.x()), float(w.y())), h))
    return out or None


def dam_point_check_param(index):
    """The DAM_POINT_CHECK enum index (or a mode / bool from a settings row) as a mode."""
    from .core import dam_point_check as _dpc
    try:
        i = int(index)
        if 0 <= i < len(DAM_POINT_CHECK_MODES):
            return DAM_POINT_CHECK_MODES[i]
    except (TypeError, ValueError):
        pass
    return _dpc.normalize_mode(index)


def qa_basemap_param(alg, parameters, context):
    """(qa_basemap, qa_basemap_labels) from QA_BASEMAP / QA_BASEMAP_LABELS (3.11.0; the
    defaults auto / on when the tool has no such parameter)."""
    from .core import basemap
    mode, labels = basemap.DEFAULT_MODE, True
    if alg.parameterDefinition("QA_BASEMAP") is not None and \
            parameters.get("QA_BASEMAP") not in (None, ""):
        mode = basemap.MODES[int(alg.parameterAsEnum(parameters, "QA_BASEMAP", context))]
    if alg.parameterDefinition("QA_BASEMAP_LABELS") is not None and \
            parameters.get("QA_BASEMAP_LABELS") not in (None, ""):
        labels = bool(alg.parameterAsBool(parameters, "QA_BASEMAP_LABELS", context))
    return mode, labels


def structure_points(structures):
    """Every vertex of the culvert / bridge lines as (x, y). A Structure's line is an ndarray,
    so it is checked against None, never with `or []` (ValueError: truth value ambiguous)."""
    pts = []
    for s in ([] if structures is None else structures):
        line = getattr(s, "line", None)
        for p in ([] if line is None else line):
            pts.append((float(p[0]), float(p[1])))
    return pts


def dem_resample_param(index):
    """The DEM_RESAMPLE enum index as a GdalTerrain `resample` (None = automatic)."""
    from .core import gdal_io
    i = int(index or 0)
    return gdal_io.RESAMPLE_METHODS[i - 1] if 0 < i <= len(gdal_io.RESAMPLE_METHODS) else None


def _set_help(param, text):
    """The long explanation of a parameter in its help / tooltip (QGIS >= 3.16), so the
    label in the Processing panel stays short (2026-11-03 GUI fix)."""
    try:
        param.setHelp(text)
    except Exception:                                            # noqa - older QGIS / test double
        pass


class _Feedback:
    """Adapts QgsProcessingFeedback to the workflow callbacks."""

    def __init__(self, feedback, lo=0.0, hi=100.0):
        self.fb = feedback
        self.lo, self.hi = lo, hi
        self._last = ""

    def progress(self, p, msg=""):
        self.fb.setProgress(self.lo + (self.hi - self.lo) * max(0.0, min(100.0, p)) / 100.0)
        if msg and msg != self._last:
            self.fb.setProgressText(msg)
            self._last = msg

    def log(self, msg):
        self.fb.pushInfo(msg)

    def cancel(self):
        return self.fb.isCanceled()


def _srs_text(crs):
    """A CRS as text GDAL can read: EPSG code when there is one, else WKT (custom CRSs have
    ids like USER:100000 that GDAL cannot resolve)."""
    a = crs.authid() or ""
    return a if a.upper().startswith(("EPSG:", "ESRI:", "IGNF:")) else crs.toWkt()


try:            # Core 1.1.0: number inputs in the chosen display unit system (SI or US)
    from DamSafety_Core.ui.unit_widgets import UnitParamsMixin as _UnitParams
except Exception:                                                 # noqa - Core older than 1.1.0
    class _UnitParams(object):
        pass


class _Base(_UnitParams, QgsProcessingAlgorithm):
    # Core 1.2.0: the option IDs of the enums the shared defaults file sets (damsuite
    # shared_defaults.BINDINGS; suite_settings_tools.apply_shared_defaults)
    SHARED_OPTION_IDS = {"METHOD": [m[0] for m in METHODS],
                         "START_POOL": [c[0] for c in START_POOL_CHOICES]}     # 3.19.0

    def group(self):
        return "Dam breach modelling"

    def groupId(self):
        return "breach"

    def createInstance(self):
        return type(self)()

    # -- parameter helpers ------------------------------------------------------
    def _num(self, name, desc, default=None, optional=False, minimum=None, maximum=None,
             integer=False, advanced=False, help=None):
        p = QgsProcessingParameterNumber(name, desc, NUM_INT if integer else NUM_DOUBLE,
                                         defaultValue=default, optional=optional)
        if help:
            _set_help(p, help)
        if minimum is not None:
            p.setMinimum(minimum)
        if maximum is not None:
            p.setMaximum(maximum)
        if advanced:
            set_advanced(p)
        self.addParameter(p)

    def _text(self, name, desc, default="", advanced=False, optional=True):
        p = QgsProcessingParameterString(name, desc, default, optional=optional)
        if advanced:
            set_advanced(p)
        self.addParameter(p)

    def _bool(self, name, desc, default=False, advanced=False, help=None):
        p = QgsProcessingParameterBoolean(name, desc, default)
        if help:
            _set_help(p, help)
        if advanced:
            set_advanced(p)
        self.addParameter(p)

    def _file(self, name, desc, ext=None, folder=False, optional=True, advanced=False):
        kw = {"extension": ext} if ext else {}
        p = QgsProcessingParameterFile(name, desc, FILE_FOLDER if folder else FILE_FILE,
                                       optional=optional, **kw)
        if advanced:
            set_advanced(p)
        self.addParameter(p)

    def _layer(self, name, desc, kind, advanced=False, help=None):
        kinds = list(kind) if isinstance(kind, (list, tuple)) else [kind]
        p = QgsProcessingParameterFeatureSource(name, desc, kinds, optional=True)
        if help:
            _set_help(p, help)
        if advanced:
            set_advanced(p)
        self.addParameter(p)

    def _field(self, name, desc, parent, numeric=True, optional=True, advanced=False):
        p = QgsProcessingParameterField(
            name, desc, parentLayerParameterName=parent,
            type=FIELD_NUMERIC if numeric else FIELD_ANY, optional=optional)
        if advanced:
            set_advanced(p)
        self.addParameter(p)

    def add_datum_param(self):
        """3.12.0: ELEV_DATUM, the source datum of the dam elevations (core/vdatum_run.py)."""
        self.addParameter(QgsProcessingParameterEnum(
            "ELEV_DATUM", "Vertical datum of the dam elevations (top of dam, pools, spillway, "
            "breach bottom; the DEM is NAVD88)", [d[1] for d in ELEV_DATUMS], defaultValue=0))

    def _opt(self, parameters, name, context):
        v = parameters.get(name)
        if v is None or v == "" or (hasattr(v, "isNull") and v.isNull()):
            return None
        try:
            return self.parameterAsDouble(parameters, name, context)
        except Exception:
            return None

    def _str(self, parameters, name, context):
        v = parameters.get(name)
        if v is None or (hasattr(v, "isNull") and v.isNull()):
            return ""
        return (self.parameterAsString(parameters, name, context) or "").strip()

    def _fileparam(self, parameters, name, context):
        v = parameters.get(name)
        if v is None or v == "":
            return ""
        return self.parameterAsFile(parameters, name, context) or ""

    # -- parameter groups ------------------------------------------------------------
    def add_breach_params(self, per_dam=True):
        self.addParameter(QgsProcessingParameterEnum(
            "METHOD", "Breach (ND 5.1.1(d))", [m[1] for m in METHODS], defaultValue=0))
        if per_dam:
            self._file("USER_CSV", "Hydrograph CSV (for 'my own hydrograph')", "csv")
            self._num("CREST_WIDTH", "Crest width (ft): TR-60, MacDonald & Langridge-Monopolis",
                      optional=True, minimum=0)
            self._num("US_SLOPE", "Upstream slope, H in H:1V (TR-60, MacDonald)", optional=True,
                      minimum=0)
            self._num("DS_SLOPE", "Downstream slope, H in H:1V (TR-60, MacDonald)",
                      optional=True, minimum=0)
            self._num("CREST_LENGTH", "Crest length (ft), for overtopping in the flood scenario",
                      optional=True, minimum=0)
            self._num("VALLEY_WIDTH", "Valley width at the water surface (ft), for the "
                      "TR-60 narrow-valley limit", optional=True, minimum=0, advanced=True)
            self._num("BREACH_WIDTH", "Override: average breach width (ft)", optional=True,
                      minimum=0, advanced=True)
            self._num("FORMATION_HR", "Override: breach formation time (hr)", optional=True,
                      minimum=0, advanced=True)
            self._num("SIDE_SLOPE", "Override: breach side slope, H in H:1V", optional=True,
                      minimum=0, advanced=True)
            self._num("PIPE_FRACTION", "Pipe phase: share of the formation time as a pipe",
                      0.5, minimum=0.05, maximum=0.95, advanced=True)
            self._num("PIPE_DIA_FT", "Pipe phase: starting pipe diameter (ft; starting value "
                      "0.5 is the engineer's, a screening value you choose)", 0.5,
                      minimum=0.05, advanced=True)
            self._bool("VTG_ERODIBLE", "Von Thun & Gillette: erodible embankment (else "
                       "resistant)", True, advanced=True)
            self._bool("VTG_COHESIVE", "Von Thun & Gillette: cohesive soils", False,
                       advanced=True,
                       help="Breach side slopes 0.5H:1V for cohesive embankments, else 1H:1V "
                            "(HEC TD-39).")                                 # 3.148.0
            p = QgsProcessingParameterEnum(
                "BREACH_WEIR_C", "Breach weir coefficient (3.148.0)",
                [t for _k, t in BREACH_WEIR_C_CHOICES], defaultValue=0)
            set_advanced(p)
            self.addParameter(p)
            for pid, desc, opts in (
                    ("XZ_DAM_TYPE", "Xu & Zhang: dam type",
                     [brmod.XZ_DAM_TYPE_TEXT[k] for k in brmod.XZ_DAM_TYPES]),
                    ("XZ_ERODIBILITY", "Xu & Zhang: embankment erodibility",
                     list(brmod.XZ_ERODIBILITY))):
                p = QgsProcessingParameterEnum(pid, desc, opts, defaultValue=(
                    0 if pid == "XZ_DAM_TYPE" else 1))
                set_advanced(p)
                self.addParameter(p)
            self._num("PARTIAL_DEPTH", "Partial breach: breach depth as a share of the dam "
                      "height (0.1-1; empty = full depth)", optional=True, minimum=0.1,
                      maximum=1.0, advanced=True)

    def add_scenario_params(self, per_dam=True):
        self.addParameter(QgsProcessingParameterEnum(
            "SCENARIO", "Scenario", [s[1] for s in SCENARIOS], defaultValue=0))
        self.addParameter(QgsProcessingParameterEnum(
            "START_POOL", "Sunny day: the pool when the breach starts",
            [c[1] for c in START_POOL_CHOICES], defaultValue=0))
        if per_dam:
            self._num("START_WSE_FT", "Sunny day: starting pool elevation (ft; datum as the top "
                      "of dam), for 'An elevation I state'", optional=True)
        self._file("INFLOW_CSV", "Flood scenario: PMF inflow hydrograph CSV (time hr, "
                   "discharge cfs)", "csv")
        self._file("SPILLWAY_CSV", "Flood scenario: spillway rating CSV (elevation ft, "
                   "discharge cfs; empty = no spillway)", "csv")
        if per_dam:
            self._num("NORMAL_POOL_FT", "Normal pool elevation (ft; datum as the top of dam): "
                      "the flood scenarios start there, and a sunny day from the normal pool",
                      optional=True)
        self.add_aux_params()
        self.addParameter(QgsProcessingParameterEnum(
            "TRIGGER", "Flood scenario: the dam fails", [t[1] for t in TRIGGERS],
            defaultValue=0))
        self._num("TRIGGER_VALUE", "Flood scenario: failure time (hr) or pool elevation (ft)",
                  optional=True)
        if per_dam:
            self._file("BASELINE_CSV", "Flood scenario, own hydrographs: outflow without the "
                       "breach CSV", "csv", advanced=True)
        self._bool("BASELINE", "Flood scenario: also run without the breach (incremental)", True,
                   help="Also run without the breach and write the incremental depth and WSE rise.")
        self._text("INCR_FT", "Incremental depth thresholds (ft), comma separated (starting "
                   "values 1, 2, 3 are the engineer's; compare with ND 6.4 yourself)", "1, 2, 3",
                   advanced=True)
        self._num("AMBIENT_CFS", "Ambient stream flow when the event starts (cfs; added at the "
                  "breach inflow; also gives a sunny-day baseline for incremental results)",
                  optional=True, minimum=0, advanced=True)
        self._num("SPINUP_HR", "Ambient flow: spin-up before the breach hydrograph (hr)", 2.0,
                  minimum=0.0, advanced=True)
        self._text("OUTLETS", "Flood scenario: outlet works, one per line 'name; invert ft; "
                   "diameter ft (or width x height); cd; gate hours:fraction, ...'",
                   advanced=True)
        self._text("SPILLWAY_GATE", "Flood scenario: gate on the spillway rating, hours:fraction "
                   "pairs like '0:1, 6:0.5' (steps)", advanced=True)

    def add_aux_params(self):
        """3.19.0: an auxiliary (emergency) spillway as a weir, for the flood scenarios."""
        self._num("AUX_CREST_FT", "Flood scenario: auxiliary spillway crest elevation (ft; "
                  "datum as the top of dam; empty = none)", optional=True)
        self._num("AUX_LENGTH_FT", "Flood scenario: auxiliary spillway crest length (ft)",
                  optional=True, minimum=0)
        self._num("AUX_C", "Flood scenario: auxiliary spillway weir coefficient C in "
                  "Q = C L H^1.5 (US units; starting value 2.6 is the engineer's)",
                  floodmod.AUX_C_US, minimum=0.1, maximum=4.5, advanced=True)

    def start_pool(self, parameters, context, dam, top_ft, pool_ft=None, log=None):
        """3.19.0: set the dam's sunny-day starting pool from START_POOL. top_ft is the top of
        dam the user gave (the pool is held as its depth below it); pool_ft the normal pool
        when the caller has it from a field."""
        if self.parameterDefinition("START_POOL") is None:
            return
        kind = START_POOL_CHOICES[min(len(START_POOL_CHOICES) - 1, self.parameterAsEnum(
            parameters, "START_POOL", context))][0]
        if kind == brmod.START_TOP:
            return
        if kind == brmod.START_NORMAL:
            wse = pool_ft if pool_ft is not None else (
                self._opt(parameters, "NORMAL_POOL_FT", context)
                if self.parameterDefinition("NORMAL_POOL_FT") is not None else None)
        else:
            wse = self._opt(parameters, "START_WSE_FT", context) \
                if self.parameterDefinition("START_WSE_FT") is not None else None
        brmod.set_start_pool(dam, kind, wse, top_ft)
        if log:
            log("Sunny day starts {:.2f} ft below the top of dam ({}), not at the top of dam "
                "(ND 5.1.1).".format(dam.start_below_top_ft,
                                     brmod.START_POOL_TEXT[kind]))

    def add_feature_params(self):
        """Things in the flow path: receptors, structures, DEM conditioning, gauges."""
        self._layer("RECEPTOR_POINTS", "Structures (points, e.g. NSI, or building footprint "
                    "polygons): decide how far downstream to model and are reported when "
                    "flooded; polygons also serve the 'Buildings' option below",
                    [SOURCE_POINT, SOURCE_POLYGON])
        self._layer("RECEPTOR_ROADS", "Roads (lines)", SOURCE_LINE)
        self._layer("RECEPTOR_RAIL", "Railways (lines)", SOURCE_LINE)
        self._text("RECEPTOR_POINTS_MORE", "More structure GeoPackages, separated by ;; "
                   "(address points, USA Structures, and any other individual file)",
                   advanced=True)
        self._text("RECEPTOR_ROADS_MORE", "More road GeoPackages, separated by ;; "
                   "(county roads and any other individual file)", advanced=True)
        self._num("LOOKAHEAD_MI", "Stop extending the domain when no receptor lies within "
                  "(mi) of the flood's path beyond it", 5.0, minimum=0.1, advanced=True)
        self._layer("STRUCTURES", "Culverts, bridges and notches (lines, upstream end first)",
                    SOURCE_LINE)
        for key, desc in (("S_KIND", "  kind field (culvert / bridge / notch)"),
                          ("S_WIDTH", "  span or diameter field (ft)"),
                          ("S_HEIGHT", "  rise field (ft)"),
                          ("S_BARRELS", "  barrels field"),
                          ("S_SHAPE", "  shape field (box / pipe)"),
                          ("S_INV_UP", "  upstream invert elevation field (ft)"),
                          ("S_INV_DN", "  downstream invert elevation field (ft)"),
                          ("S_NAME", "  name field")):
            self._field(key, "Structures:" + desc, "STRUCTURES", numeric=False, advanced=True)
        self.addParameter(set_advanced(QgsProcessingParameterEnum(
            "S_DEFAULT_KIND", "Structures: kind when there is no kind field",
            [k[1] for k in STRUCT_KINDS], defaultValue=0)))
        self._num("S_DEFAULT_WIDTH_FT", "Structures: span when there is no span field (ft; "
                  "starting value 4 is the engineer's, a screening value you choose)",
                  4.0, minimum=0.5, advanced=True)
        self._num("S_DEFAULT_HEIGHT_FT", "Structures: rise when there is no rise field (ft; "
                  "starting value 4 is the engineer's, a screening value you choose)",
                  4.0, minimum=0.5, advanced=True)
        self._num("S_INVERT_TOL_FT", "Structures: inventory invert tolerance to the LiDAR bed "
                  "(ft; YOUR value)", 3.0, minimum=0.0, advanced=True,
                  help="Inventory inlet / outlet elevations are used when within this of the "
                  "LiDAR bed at each end. Both ends off by the same amount = a datum shift, moved "
                  "to the LiDAR; farther off = the LiDAR inverts are used and the run report says so.")
        self._text("CULVERT_INVENTORY", "Culvert guesses: inventory GeoPackages that size them, "
                   "separated by ;; (NDDOT bridge inventory, NDDOT Center Line Pipes, NTAD NBI; "
                   "NBI item 43B = 19 is a culvert; SARP / USGS stream crossings place and type "
                   "crossings but carry no size)", advanced=True)
        self._layer("USER_CULVERTS", "User culverts (optional; points or lines; empty = off)",
                    [SOURCE_POINT, SOURCE_LINE], advanced=True,
                    help="3.204.0: a layer of culverts you supply, merged with the NBI / NDDOT "
                    "inventory. Empty by default, so current setups do not change. A user "
                    "culvert within CULVERT_MATCH_M (75 m) of an inventory culvert replaces it "
                    "(user wins). Point or line. Size is required: span_ft / width_ft / width / "
                    "span / diameter / S_WIDTH (feet), or span_m / width_m, or diameter_in. "
                    "Rise: rise_ft / height_ft / S_HEIGHT (a pipe uses its span). Shape: box or "
                    "pipe (round / circ / cmp). Barrels: barrels / S_BARRELS (default 1). "
                    "Inverts: invert_up / invert_up_ft / S_INV_UP and invert_dn (feet, or _m). "
                    "Name: name / id / S_NAME. Kind: blank = culvert; a bridge or notch is "
                    "skipped. The Boann shared culvert GeoJSON (span_ft, rise_ft, invert_up_ft) "
                    "is accepted. capacity_cfs is not a barrel size. Listed in the setup log.")
        self._bool("CULVERT_PACK_CROSSINGS", "Culvert guesses: use the pack's SARP / USGS "
                   "stream crossings", True, advanced=True,
                   help="3.138.0: the pack's ABI_small_barriers_surveyed, "
                   "ABI_road_crossings_unsurveyed and USGS_stream_crossings points. A point near "
                   "a road-crossing guess tags it with its type; a point on the flow path with no "
                   "road there becomes a crossing of its own; a crossing typed bridge, ford or "
                   "no crossing is not cut as a culvert (unless an inventory culvert sized it) "
                   "and a bridge is left open by the crest burn. They never give a size.")
        self._bool("CULVERT_XING_TAG", "Crossing points: tag road-crossing guesses", True,
                   advanced=True, help="A SARP / USGS point within the match distance tags a "
                   "road-crossing guess with its source and type. Off: no point tags a guess, so "
                   "no type drops a bridge or a ford.")
        self._bool("CULVERT_XING_ADD", "Crossing points: add crossings where no road line "
                   "crosses", True, advanced=True, help="A SARP / USGS point on the flow path (or "
                   "a CHANNEL_LINES line) with no road-crossing guess near it becomes a guess of "
                   "its own.")
        self._bool("CULVERT_XING_MINOR_TAG", "Crossing points on trails / private roads: tag "
                   "guesses", True, advanced=True, help="USGS points on TIGER classes S1500 and "
                   "S1710-S1830 (4WD trails, walkways, private roads, bike paths ...).")
        self._bool("CULVERT_XING_MINOR_ADD", "Crossing points on trails / private roads: add "
                   "crossings", False, advanced=True, help="USGS points on TIGER classes S1500 "
                   "and S1710-S1830 become crossings of their own where no road line crosses.")
        self._bool("CULVERT_XING_MODEL", "Crossing points: model added crossings as culverts", True,
                   advanced=True, help="Off: the crossings the points add are listed in "
                   "culvert_candidates.csv only, not modelled.")
        self._bool("CULVERT_CUT", "Culvert guesses: allow cutting them into the DEM", True,
                   advanced=True,
                   help="Off: guessed and inventory-matched culverts are never cut through the "
                   "embankment. Boann's ACC engine still models them as culvert links and ANUGA "
                   "as culverts; LISFLOOD-FP and Boann without culvert links leave them out. "
                   "Culverts in the STRUCTURES layer are not affected.")
        self._num("CULVERT_MATCH_M", "Culvert guesses: take the size of an inventory culvert "
                  "within (m; also drops a guess this close to a STRUCTURES line; starting value "
                  "75 is the engineer's, a screening value you choose)", 75.0, minimum=1.0,
                  advanced=True)
        self._bool("CULVERT_BURN_MATCHED", "Culvert inventory: cut matched NBI / NDDOT into the DEM",
                   True, advanced=True,
                   help="Cut inventory-matched culverts into the DEM at the inventory size "
                   "(NBI / NDDOT). On by default since 3.191.0. Saved as a default in the "
                   "Settings window (Dam tab).")
        self._bool("CULVERT_BURN_GUESSES", "Culvert guesses: cut unmatched ones into the DEM", False,
                   advanced=True,
                   help="Cut unmatched culvert guesses into the DEM as guessed, unverified "
                   "1.2 x 0.9 m boxes (off = list them only). Off by default since 3.191.0. "
                   "Saved as a default in the Settings window (Dam tab).")
        self._bool("RAISE_CREST", "Raise dam crest cells to the top of dam in the model grid",
                   False, advanced=True,
                   help="Raise model cells along the dam line to the top of dam. Off by default "
                   "since 3.191.0 (crest fix: zero cells raised when crest burn is off).")
        # v3.4.0: building footprints as obstructions (polygons in the structures layer)
        self.addParameter(set_advanced(QgsProcessingParameterEnum(
            "BUILDINGS", "Buildings: how polygon footprints in the structures layer enter the "
            "model (point structures are ignored for this: bare terrain there)",
            [condmod.BUILDINGS_LABELS[m] for m in condmod.BUILDINGS_MODES], defaultValue=0)))
        self._num("BUILDING_RAISE_FT", "Buildings: raise the DEM inside each footprint by (ft "
                  "above the highest ground inside it; starting value {:g} is the engineer's, "
                  "a screening value you choose)".format(condmod.BUILDING_RAISE_FT_DEFAULT),
                  condmod.BUILDING_RAISE_FT_DEFAULT, minimum=0.1, advanced=True)
        self._num("BUILDING_N", "Buildings: Manning's n inside each footprint (starting value "
                  "{:g} is the engineer's, a screening value you choose)".format(
                      condmod.BUILDING_N_DEFAULT),
                  condmod.BUILDING_N_DEFAULT, minimum=0.01, maximum=5.0, advanced=True)
        self._layer("CHANNEL_LINES", "Channels to burn into the DEM (lines, upstream to "
                    "downstream)", SOURCE_LINE, advanced=True)
        self._num("CH_WIDTH_FT", "Channels: bottom width (ft; starting value 15 is the "
                  "engineer's)", 15.0, minimum=1, advanced=True)
        self._num("CH_DEPTH_FT", "Channels: depth below the enforced falling profile (ft; "
                  "starting value 1 is the engineer's, a screening value you choose)", 1.0,
                  minimum=0, advanced=True)
        self._layer("PONDS", "Ponds and reservoirs that are full when the flood arrives "
                    "(polygons; lowered to their bed, started full)", SOURCE_POLYGON,
                    advanced=True)
        self._num("POND_DEPTH_FT", "Ponds: mean depth below the LiDAR water surface (ft; "
                  "starting value 5 is the engineer's, a screening value you choose)", 5.0,
                  minimum=0.1, advanced=True)
        self._layer("TAILWATER", "Tailwater: river or lake reaches already standing at a stage "
                    "when the flood arrives (polygons; every cell inside lower than the stage "
                    "starts wet, so draw them around the water only)", SOURCE_POLYGON, advanced=True)
        self._num("TW_STAGE_FT", "Tailwater: water surface elevation (ft, DEM datum)",
                  optional=True, advanced=True)
        self._field("TW_STAGE_FIELD", "Tailwater: stage field (ft), instead of the number",
                    "TAILWATER", advanced=True)
        self._layer("CREST_LINE", "Dam crest (line): with a position the breach starts there "
                    "instead of at the dam point", SOURCE_LINE, advanced=True)
        self._num("BREACH_POSITION", "Breach position along the crest line (0 = first vertex, "
                  "1 = last)", optional=True, minimum=0.0, maximum=1.0, advanced=True)
        self._layer("REFINE_LINES", "ANUGA: lines the mesh follows (levees, road embankments, "
                    "channel banks)", SOURCE_LINE, advanced=True)
        self._layer("GAUGE_POINTS", "Discharge gauges: hydrograph past these points "
                    "(points)", SOURCE_POINT, advanced=True)
        self._field("G_NAME", "Gauges: name field", "GAUGE_POINTS", numeric=False,
                    advanced=True)

    def add_model_params(self):
        self.addParameter(QgsProcessingParameterRasterLayer("DEM", "DEM (LiDAR; a VRT mosaic "
                                                            "is fine)"))
        self.addParameter(QgsProcessingParameterEnum("DEM_Z", "DEM elevation units",
                                                     [z[1] for z in ZUNITS], defaultValue=0))
        from .core import gdal_io
        self.addParameter(set_advanced(QgsProcessingParameterEnum(
            "DEM_RESAMPLE", "DEM resampling onto the model grid (Automatic = the {} "
            "environment variable, else {})".format(gdal_io.ENV_RESAMPLE, gdal_io.DEFAULT_RESAMPLE),
            [DEM_RESAMPLE_AUTO] + list(gdal_io.RESAMPLE_METHODS), defaultValue=0, optional=True)))
        from .core import qa_maps
        self.addParameter(set_advanced(QgsProcessingParameterEnum(
            "QA_MAPS", "QA maps written into the dam folder (qa_inflow_map.png, qa_depth_map.png)",
            list(qa_maps.QA_LABELS), defaultValue=qa_maps.QA_MODES.index(qa_maps.DEFAULT_QA_MAPS),
            optional=True)))
        from .core import basemap
        self.addParameter(set_advanced(QgsProcessingParameterEnum(
            "QA_BASEMAP", "QA map base map (aerial photo: ND DWR NAIP 2025, Esri, USGS; offline: "
            "the pack imagery or the hillshade)", list(basemap.MODE_LABELS),
            defaultValue=basemap.MODES.index(basemap.DEFAULT_MODE), optional=True)))
        self.addParameter(set_advanced(QgsProcessingParameterBoolean(
            "QA_BASEMAP_LABELS", "Street and town labels on the QA maps (Esri reference)",
            defaultValue=True, optional=True)))
        from .core import reservoir_carve
        self.addParameter(set_advanced(QgsProcessingParameterEnum(
            "RESERVOIR_CARVE", "Reservoir bottom carved from the storage curve, for a DEM whose "
            "reservoir is a LiDAR water surface (Off = the DEM as it is; Auto = only when the "
            "DEM's pool holds far less than the storage curve; the source DEM is never changed)",
            list(reservoir_carve.LABELS), defaultValue=0, optional=True)))
        from .core import reservoir_bed                                     # 3.113.0
        self.addParameter(set_advanced(QgsProcessingParameterEnum(
            "RESERVOIR_BED", "Reservoir bed under the water (Bowl = the 3.10.20 carve; Valley = "
            "a thalweg from the inflow channel down to the dam invert and spline sections from "
            "the banks, scaled to the storage curve at the top of dam; Valley turns the carve on)",
            list(reservoir_bed.METHOD_LABELS), defaultValue=0, optional=True)))
        self._file("RESERVOIR_WATER", "LiDAR water (ASPRS class 9) for the reservoir shoreline: "
                   "Finder's water_count raster or water polygons (empty = "
                   "NDBREACH_RESERVOIR_WATER, else the DEM's flat water sheet)",
                   optional=True, advanced=True)
        # v3.10.27 (#91): reporting only - masked cells stay in the model
        self._file("WATER_MASK", "Water-body mask for the run report only (polygons of existing "
                   "lakes and ponds; the report gives the area and velocity figures with and "
                   "without them; empty = NDBREACH_WATERBODY_MASK, else the dam's or the suite's "
                   "waterbodies layer when there is one)", optional=True, advanced=True)
        self.addParameter(QgsProcessingParameterEnum("TIER", "Models",
                                                     [t[1] for t in TIERS], defaultValue=0))
        self._bool("FORCE_ANUGA", "Force ANUGA for the final results", False,
                   help="Final results come from ANUGA even when Models is set to LISFLOOD-FP only.")
        # v3.10.22: optional, off by default (core/hecras_seeds.py)
        p = QgsProcessingParameterBoolean(
            "HECRAS_GMSH", "Refine HEC-RAS mesh with Gmsh points (optional)", False, optional=True)
        if hasattr(p, "setHelp"):
            p.setHelp(HECRAS_GMSH_TIP)
        self.addParameter(set_advanced(p))
        # on by default: the HEC-RAS dam line along the crest (core/hecras_crest.py)
        p = QgsProcessingParameterBoolean(
            "HECRAS_CREST", "HEC-RAS dam line follows the crest (recommended)", True, optional=True)
        if hasattr(p, "setHelp"):
            p.setHelp(HECRAS_CREST_TIP)
        self.addParameter(set_advanced(p))
        # 3.136.0: 4 m (was 10 m) is the starting cell: Boann ACC on 4 m cells is the everyday run
        self._num("CELL", "Model cell size (m; 4 m = 13.1 ft default; 10 m is quicker for a first "
                  "look on a big domain; avoid coarser than 10 m)",
                  workflow.DEFAULT_CELL_M, minimum=0.5)
        # 3.15.0: crest-burn terrain prep and the automatic finer grid (both on by default)
        self._bool("CREST_BURN", "Crest burn: keep road and rail embankments (on by default)",
                   workflow.CREST_BURN_DEFAULT, advanced=True, help=(
                       "Raise each model cell a road or railway crosses (the Roads / Railways "
                       "layers) to the highest 1 m ground inside it, so embankments the cell "
                       "average flattens still hold water back. Never lowers a cell; the traced "
                       "main channel, bridges (STRUCTURES, the culvert inventory's and the "
                       "SARP / USGS points') and raises over 5 m are left alone."))
        self._file("CREST_BURN_DEM", "Crest burn: 1 m DEM or VRT (optional)", advanced=True)
        _set_help(self.parameterDefinition("CREST_BURN_DEM"), (
                "Empty = the provider setting, else the run's DEM when 2 m or finer, else the "
                "suite data folder's DEM (USGS 3DEP 1 m for the road cells it does not cover), else "
                "USGS 3DEP 1 m downloaded into the terrain cache."))
        self._bool("GRID_REFINE", "Finer grid automatically on over-spread (on by default)",
                   True, advanced=True, help=(
                       "When a run coarser than 10 m floods a wide, shallow area (at least "
                       "1,000 ac, median depth 1 ft or less), run it again on the same domain "
                       "at 10 m and keep that as the record."))
        self._num("GRID_CHECK_CELL", "Finer grid: check run cell (m; 0 = off, 5 = a 5 m check)",
                  workflow.GRID_CHECK_CELL_M, minimum=0.0, advanced=True)
        # 3.20.11: the dam point checked on the DEM (core/dam_point_check.py)
        p = QgsProcessingParameterEnum(
            "DAM_POINT_CHECK", "Check the dam point on the DEM (move = use the embankment found "
            "when the point is clearly off it)", list(DAM_POINT_CHECK_LABELS),
            defaultValue=DAM_POINT_CHECK_MODES.index(workflow.dpc.DEFAULT_MODE), optional=True)
        _set_help(p, DAM_POINT_CHECK_TIP)
        self.addParameter(set_advanced(p))
        self._num("MANNING", "Manning's n (where there is no n raster)", 0.05, minimum=0.005,
                  maximum=1.0)
        self._num("NEAR_DAM_N", "Manning's n x this just below the dam, back to normal by a "
                  "mile (HEC TD-39 suggests 2; 1 = off)", 1.0, minimum=1.0, maximum=3.0,
                  advanced=True)                                             # 3.148.0
        self.addParameter(QgsProcessingParameterRasterLayer(
            "MANNING_RASTER", "Manning's n raster (values of n)", optional=True))
        self.addParameter(QgsProcessingParameterRasterLayer(
            "NLCD_RASTER", "or an NLCD land-cover raster (class codes; n from the table)",
            optional=True))
        self._text("NLCD_N", "NLCD: your own n for some classes, JSON like {\"82\": 0.05}",
                   advanced=True)
        self._num("ARRIVAL_FT", "Arrival depth (ft): arrival time is when the depth first "
                  "exceeds this; also the depth counted as flooded in the run summary (starting "
                  "value 0.1 is the engineer's: the ND hazard 'any depth', so every wet "
                  "structure gets an arrival time, REG_05.2026 5.4(c))", ARRIVAL_DEPTH_FT,
                  minimum=0.01)
        self._num("EDGE_TOL_FT", "Extend the domain while the flood leaves an edge deeper "
                  "than (ft; starting value 1 is the engineer's, a screening value you choose)",
                  1.0, minimum=0.01)
        # Grok audit 3.1 (3.16.8): the depth rule alone lets a wide sheet under the tolerance
        # leave the model
        self._num("OUTFLOW_EXTEND_PCT", "Also extend the edges the water leaves through "
                  "(under the edge tolerance too) once this % of the breach volume has left the "
                  "model (0 = off; starting value 5 is the engineer's, a screening value you "
                  "choose)",
                  workflow.OUTFLOW_WARN_PCT, minimum=0.0, maximum=100.0, advanced=True)
        # v3.4.0: near-dam refine on a fine FV1 grid (refine.py)
        self._bool("REFINE_NEAR", "Near-dam refine: re-run near the dam on a fine FV1 grid",
                   False, advanced=True,
                   help="Re-run the zone near the dam on a fine grid with the FV1 solver when "
                   "receptors sit within the flagged distance (the ACC velocities there are "
                   "unreliable; LISFLOOD-FP final results only; off by default: FV1 writes no "
                   "max velocity).")
        self._num("REFINE_DIST_MI", "Near-dam refine: flagged distance from the breach point "
                  "(mi; starting value 1 is the engineer's, a screening value you choose)",
                  1.0, minimum=0.05, advanced=True)
        self._num("REFINE_CELL", "Near-dam refine: fine cell size (m; 0 = half the model cell; "
                  "10 m = 32.8 ft)", 0.0, minimum=0.0, advanced=True)
        # 3.16.0: the main run's LISFLOOD-FP solver (ACC stays the default)
        p = QgsProcessingParameterEnum(
            "SOLVER", "LISFLOOD-FP solver (Default = the NDBREACH_LISFLOOD_SOLVER environment "
            "variable, else the provider setting, else ACC)",
            ["Default"] + [lfmod_labels[k] for k in lfmod_order], defaultValue=0, optional=True)
        _set_help(p, "ACC (local inertial) is the default and the fastest. FV2 and MWDG2 solve "
                  "the full shallow-water equations with the slope limiter and are much slower "
                  "(about 100 times ACC). Only solvers that write the maximum velocity and honour "
                  "the arrival-depth patch are offered (FV1 and DG2 are not); before an FV2 / "
                  "MWDG2 run the tool checks that the LISFLOOD-FP build does both, and stops if "
                  "not. FV2 and MWDG2 exist only in the CUDA code of LISFLOOD-FP 8.3, so a "
                  "build without CUDA (every build the build scripts make) is refused: use "
                  "ACC or a Boann engine there. The ACC stability re-run and the near-dam refine apply to ACC runs only.")
        self.addParameter(set_advanced(p))
        # 3.26.0: LISFLOOD-FP sub-grid river channels (core/sgc.py)
        self._bool("SGC", "Sub-grid river channels (LISFLOOD-FP SGC, ACC only)", False,
                   advanced=True,
                   help="Put the creeks and rivers the grid cannot resolve into the model as "
                   "LISFLOOD-FP sub-grid channels: every cell draining at least the smallest "
                   "channel area gets a rectangular channel inside the cell, with bankfull width "
                   "and depth from drainage area (the North Dakota curve from 79 USGS gauges by "
                   "default; see the bankfull width/depth curve option below). The "
                   "channel carries "
                   "water the grid cannot, so depths are reported ABOVE THE BANK and a flood "
                   "that stays in the channel is not flooded ground. Channels on hydro-flattened "
                   "water start full, the rest empty. Needs a LISFLOOD-FP built with the "
                   "Runner's current patch; off by default.")
        self._num("SGC_UPSTREAM_SQMI", "Sub-grid channels: drainage area at the dam (sq mi; 0 = "
                  "not known, the channel below the dam is then sized from the model domain "
                  "only)", 0.0, minimum=0.0, advanced=True)
        self._num("SGC_MIN_AREA_SQMI", "Sub-grid channels: smallest drainage area that has a "
                  "channel (sq mi; starting value 0.77 = 2 km2 is the engineer's, a screening "
                  "value you choose)", round(sgc_defaults.DEFAULT_MIN_AREA_KM2 / SQMI_KM2, 2),
                  minimum=0.01, advanced=True)
        self._num("SGC_N", "Sub-grid channels: channel Manning's n", sgc_defaults.DEFAULT_CHANNEL_N,
                  minimum=0.005, maximum=0.5, advanced=True)
        p = QgsProcessingParameterEnum(
            "SGC_START", "Sub-grid channels: water in the channels at the start",
            list(SGC_START_LABELS), defaultValue=0, optional=True)
        _set_help(p, "Auto: channels on hydro-flattened water (LiDAR shows a water surface there) "
                  "start full to the bank, every other channel starts empty. Empty: all start "
                  "empty (the breach water fills them first). Full: all start full.")
        self.addParameter(set_advanced(p))
        # 3.72.0: the regional hydraulic-geometry curve that sizes the sub-grid channels
        p = QgsProcessingParameterEnum(
            "SGC_CURVE", "Sub-grid channels: bankfull width/depth curve",
            list(sgc_defaults.CURVE_LABELS), defaultValue=0, optional=True)
        _set_help(p, "The regional curve that sizes each sub-grid channel (bankfull width and "
                  "depth from drainage area). North Dakota (79 USGS gauges) is the default; "
                  "Bieger 2015 is the conterminous-US national curve (about twice as wide). A "
                  "project with its own regional curve can set its four coefficients a,b,c,f on "
                  "the command line (model.sgc_curve).")
        self.addParameter(set_advanced(p))
        self._num("POTHOLE_START_FILL", "Potholes: share of each closed depression already full "
                  "at the start (0 = dry, 1 = full)", 0.0, minimum=0.0, maximum=1.0, advanced=True,
                  help="Closed depressions (potholes) of the model DEM start this share full, each to "
                  "one flat level. A dry pothole stores flood water a real, partly full one would "
                  "pass on. 1 = full to the spill level (conservative for a PMF); for a real event "
                  "match the season. The water is initial water: it is taken off the reported and "
                  "classified depths. 0 (default) = dry, no change.")
        self._bool("WRITE_PEAK_DV", "Write peak depth x velocity raster (Boann engines)",
                   False, advanced=True,
                   help="Boann records, in each cell, the largest depth times speed at one moment "
                   "and can write it as 'D x V (Max).tif' (ft2/s) beside the other final rasters. "
                   "The depth is the total water depth, not the depth above the arrival depth, "
                   "and the value is not shifted by the breach-initiation time. "
                   "Off by default: peak depth times peak speed, from different times, is what the "
                   "classification still uses. Other engines write no such grid, so nothing is "
                   "written and the log says so. A near-dam refine does not write it.")
        self._bool("BREACH_IN_TERRAIN",
                   "Breach inside the terrain (dam and reservoir in the model)",
                   False, advanced=True,
                   help="The reservoir starts full behind the dam on the model grid, and a "
                   "trapezoid notch is lowered into the bed while the run goes, instead of "
                   "injecting a breach hydrograph. Sunny-day only, on Boann ACC, FV1, FV2 or "
                   "DG2 (or FV1 / ACC on the quadtree), and only for a routed weir opening. Off by default: the hydrograph is "
                   "injected as before and every result is unchanged.")
        self._bool("STOP_RULE", "Class-stop rule: accept a shallow edge with no receptor beyond",
                   False, advanced=True,
                   help="Accept an edge where the flood's depth (or its rise over the no-breach "
                   "baseline) stays below the threshold along the flow path near it and no "
                   "receptor lies beyond (ND Dam Hazard's termination-point rule; off by default "
                   "so a flood is not cut off).")
        self._num("STOP_THRESHOLD_FT", "Class-stop rule: threshold for the depth or the rise "
                  "(ft; starting value 2 = ND Dam Hazard's default, a screening value you "
                  "choose)", stoprule.DEFAULT_THRESHOLD_FT, minimum=0.01, advanced=True)
        self._num("STOP_CONFIRM", "Class-stop rule: stations that confirm the first station "
                  "below the threshold (starting value 3 = ND Dam Hazard's default)",
                  stoprule.DEFAULT_CONFIRM, minimum=1, maximum=50, integer=True, advanced=True)
        self._num("STOP_STATION_MI", "Class-stop rule: station spacing along the flow path "
                  "(mi; starting value 0.5 = ND Dam Hazard's default)",
                  stoprule.DEFAULT_STATION_MI, minimum=0.02, advanced=True)
        self._num("STOP_SEARCH_FT", "Class-stop rule: a station's value is the deepest wet "
                  "cell within (ft; starting value 150 = ND Dam Hazard's default)",
                  stoprule.DEFAULT_SEARCH_FT, minimum=1.0, advanced=True)
        self._num("LENGTH_MI", "First domain: downstream length (mi)", 4.0, minimum=0.25)
        self._num("HALF_WIDTH_MI", "First domain: half-width either side of the flow path (mi)",
                  1.0, minimum=0.1)
        self._num("STEP_MI", "Extension step (mi)", 3.0, minimum=0.1, advanced=True)
        # Shown in the main dialog (not Advanced): it caps how far downstream the flood is followed.
        self._num("MAX_EXTENT_MI", "Largest domain side (mi)", DEFAULT_MAX_EXTENT_MI, minimum=1.0)
        self._num("MAX_RUNS", "Most LISFLOOD-FP runs", 6, minimum=1, integer=True, advanced=True)
        # audit P2 (2026-11-07): wall-clock limits on the LISFLOOD-FP child and the growth loop
        self._num("LISFLOOD_MAX_WALL_S", "LISFLOOD-FP: longest wall-clock time for one run (s; "
                  "0 = automatic)", 0.0, minimum=0.0, advanced=True, help=(
                      "The LISFLOOD-FP program is stopped and the run fails with a plain "
                      "message when one run takes longer than this. 0 = automatic: {:g} x the "
                      "run-time estimate when this computer's LISFLOOD-FP speed is known (the "
                      "'Estimate the run time' tool measures it), else {:.0f} h. A collapsing "
                      "time step (the solver gone unstable) is logged and warned about as the "
                      "run goes.".format(lfmod_wall.WALL_ESTIMATE_FACTOR,
                                         lfmod_wall.DEFAULT_MAX_WALL_S / 3600.0)))
        self._num("LISFLOOD_MAX_TOTAL_WALL_S", "LISFLOOD-FP: wall-clock budget for all runs "
                  "(s; 0 = automatic)", 0.0, minimum=0.0, advanced=True, help=(
                      "The domain-growth loop (every run and clock extension together) stops "
                      "with a plain message, keeping the last finished run's results, when its "
                      "wall time has used this budget. 0 = automatic: 'Most LISFLOOD-FP runs' "
                      "x the per-run limit."))
        self._num("DURATION_HR", "Simulation duration (hr), 0 = automatic", 0.0, minimum=0.0)
        self._num("DURATION_MAX_HR", "Longest simulated time (hr): the clock is lengthened "
                  "up to this while the flood is still spreading (v3.20.9: by area, at most 4 "
                  "times per domain run)", 96.0, minimum=1.0)
        self.addParameter(set_advanced(QgsProcessingParameterCrs(
            "WORK_CRS", "Model CRS (metric; empty = NAD83 UTM zone of the dam)", optional=True)))
        self._bool("ANUGA_KEEP_FINE_MAXIMA", "ANUGA: keep native triangle maxima and fine GeoTIFFs", False,
                   help="Keep mesh + triangle max depth, speed and WSE in NPZ and depth/speed GeoTIFFs "
                        "at the fine elevation cell size. Skipped if estimated free space falls below 18 GiB.")
        self._bool("ANUGA_KEEP_FINE_SUPPORT", "ANUGA: also keep fine elevation and checkpoints", False,
                   help="Only with Keep native triangle maxima. Retain existing fine elevation, "
                        "checkpoints and partial results on success; does not enable checkpointing.")
        self._num("ANUGA_FINE", "ANUGA: largest triangle near the dam (m²; 100 m² = 1,076 ft²)",
                  100.0, minimum=1.0, advanced=True)
        self._num("ANUGA_COARSE", "ANUGA: largest triangle elsewhere (m²; 1,000 m² = 10,764 "
                  "ft², about a quarter acre)", 1000.0, minimum=1.0, advanced=True)
        self._num("ANUGA_NEAR_MI", "ANUGA: refined area radius from the dam (mi)", 1.0,
                  minimum=0.0, advanced=True)
        self._num("ANUGA_BUFFER", "ANUGA: mesh margin around the LISFLOOD-FP extent (m; 500 m "
                  "= 1,640 ft)", 500.0, minimum=0.0, advanced=True)
        self._num("THREADS", "Threads (0 = the provider setting, then automatic: LISFLOOD-FP "
                  "all cores; ANUGA NDBREACH_ANUGA_THREADS, else Apple performance cores, else CPUs - 2, at most 4)", 0,
                  minimum=0, integer=True, advanced=True)
        self._text("LISFLOOD_EXE", "LISFLOOD-FP executable (empty = provider setting or an "
                   "installed LISFLOOD-FP; type 'builtin' to use the built-in screening engine "
                   "- a numpy approximation, NOT LISFLOOD-FP)", advanced=True)
        # 3.121.0: Boann, fast is the default (index 1). Index 0 stays LISFLOOD-FP so a saved
        # model that stored 0 still runs LISFLOOD-FP. Do not reorder this list.
        p = QgsProcessingParameterEnum("FLOOD_ENGINE", "Flood engine", FLOOD_ENGINES_TEXT,
                                       defaultValue=1, optional=True)
        _set_help(p, "Starting choice: Boann, fast (ACC / local inertial), the same scheme as "
                  "LISFLOOD-FP's ACC. LISFLOOD-FP: the executable below, else the provider setting, else an "
                  "installed one. Boann (GPU engine): LISFLOOD-FP 8.3's ACC (local inertial) scheme "
                  "rewritten as GPU kernels; it runs on the Apple GPU through Metal, on an Intel "
                  "Arc on Windows through OpenCL, and on other computers on the CPU build of the "
                  "same kernels (shipped prebuilt for "
                  "Windows, Linux and macOS, else compiled once with a C++ compiler; every core). "
                  "On Windows with an Intel Arc the sub-grid local inertial and quadtree solvers "
                  "still run on the CPU. To use the CPU for every solver, set the environment "
                  "variable DAMSAFETY_MF_BACKEND=cpu before starting QGIS (the ACC solvers then "
                  "run in double precision). "
                  "It matched LISFLOOD-FP 8.3 within millimetres on the test cases where the water "
                  "is under 10 m (33 ft) deep; LISFLOOD-FP limits the flow of deeper water and Boann "
                  "does not; "
                  "the run report says which engine ran, and its 'Boann ran on' row which device. "
                  "'Boann, shock-capturing' is its HLLC "
                  "finite-volume solver (the analogue of LISFLOOD-FP's FV1). Typing 'gpu' or "
                  "'shock' in the LISFLOOD-FP field does the same. 'Recommended (auto)' picks for this "
                  "computer: Boann's fast ACC on a Mac with an Apple GPU, else LISFLOOD-FP when "
                  "installed, else Boann (on an Intel Arc on Windows, else on the CPU); the report "
                  "names the engine that ran. "
                  "Where it runs Boann and the model cell is 3 m or finer, it runs Boann's "
                  "sub-grid local inertial (r = 4: solver cells 4 times the model cell that keep "
                  "the fine ground; within about 0.1 ft of the fine run at a fraction of the time). "
                  "'Advanced' solvers are for research and special cases. Recommended: "
                  "Boann, fast on 4 m cells for everyday runs; the Final run (EAP) switch below "
                  "for a result you sign.")
        self.addParameter(p)
        # 3.136.0: the "Final run (EAP)" preset (workflow.apply_final_run). Appended and off by
        # default, so a saved model or a script keeps the engine and cell it names.
        self._bool("FINAL_RUN", "Final run (EAP): Boann FV1 on 4 m cells", False, help=(
                       "Overrides the flood engine; a finer model cell is kept. "
                       "For a result you sign (EAP, a contested class): runs Boann's HLLC "
                       "finite-volume solver (FV1), the engine every outside check of Boann "
                       "measured, on 4 m cells or the model cell when that is finer. Slower "
                       "than Boann, fast; its velocities feed the depth x velocity hazard."))
        # 3.147.0: a storm on the model grid with Boann's losses (core/storm_grid.py). Appended,
        # advanced and empty by default, so a saved model or a script runs as before.
        self._file("STORM_RAIN", "Storm on the model grid: CSV of hour, mm/h (or a .rain file; "
                   "Boann engines only)", advanced=True)
        for name, desc, opts in (
                ("STORM_LOSSES", "Storm losses (the ground soaks up part of the rain)",
                 ["None (all of it runs off)", "SCS curve number", "Green-Ampt (soil texture)"]),
                ("STORM_TEXTURE", "Green-Ampt soil texture (Rawls et al. 1983)",
                 list(STORM_TEXTURES))):
            p = QgsProcessingParameterEnum(name, desc, options=opts, defaultValue=0 if
                                           name == "STORM_LOSSES" else 3)
            set_advanced(p)
            self.addParameter(p)
        self._num("STORM_CN", "Storm losses: curve number (SCS)", 75.0, minimum=1.0,
                  maximum=100.0, advanced=True)
        self._bool("STORM_RUNON", "Storm losses (Green-Ampt): ponded water soaks in too", False,
                   advanced=True)
        self._num("STORM_RETURN", "Storm losses: share of the soaked-in water that comes back "
                  "(return flow, 0 = none)", 0.0, minimum=0.0, maximum=1.0, advanced=True)
        self._num("STORM_RETURN_HOURS", "Storm losses: return flow time constant (hours)", 12.0,
                  minimum=0.01, advanced=True)
        # 3.210.0: the losses of every cell from the offline pack's soils and land cover
        self._bool("STORM_SOILS", "Storm losses: from the pack's USDA soils layers",
                   False, advanced=True, help=(
                       "Each cell gets its own curve number (land cover and soil group) or "
                       "Green-Ampt values (soil texture) from the offline pack. The single "
                       "curve number or texture above fills cells with no soils value."))
        # 3.39.0: the solver's Courant number and theta, exposed (were .par / env only). Empty =
        # each engine's stable default. Both reach LISFLOOD-FP and Boann through the .par; every
        # Boann solver caps the Courant number at its own stability ceiling, and a run that loses
        # its mass balance still falls back to the stable settings regardless of what is set here.
        # 3.114.0: the ACC-family default is 0.6 since 3.105.0 / Boann 8.0.0 (was "~0.7")
        self._num("CFL", "Courant number for the flood solver (empty = each engine's stable "
                  "default: 0.6 ACC, sub-grid channels and sub-grid local inertial, 0.45 "
                  "shock-capturing, 1/3 discontinuous Galerkin). Lower = more robust and slower; "
                  "the engine caps it at its own stability limit.", optional=True, minimum=0.05,
                  maximum=1.0, advanced=True)
        self._num("THETA", "Momentum weighting theta for the local-inertial solver (ACC / "
                  "sub-grid channels; empty = 1.0, LISFLOOD-FP's default). 0.7 adds the "
                  "de Almeida et al. 2012 numerical diffusion that steadies a flashy inflow. "
                  "Ignored by the shock-capturing and Galerkin solvers.", optional=True,
                  minimum=0.5, maximum=1.0, advanced=True)
        # 3.42.0: the sub-grid finite-volume coarsening factor r. Only the 'Boann, sub-grid finite
        # volume' engine reads it: it runs on a grid of r x the DEM cell and keeps each cell's r x r
        # DEM sub-cells as stage tables, so the run is r*r cheaper but still writes a full-resolution
        # map. Empty = 4. Ignored by every other engine.
        self._num("SUBGRID_R", "Sub-grid coarsening factor r (the 'Boann, sub-grid finite volume' "
                  "and 'Boann, sub-grid local inertial' engines only): the run uses cells r x the "
                  "DEM resolution, keeping each cell's r x r DEM sub-cells, so it is r*r cheaper "
                  "and still writes a full-resolution map. Empty = 4; 1 to 8. Ignored by the "
                  "other engines.", optional=True,
                  minimum=1, maximum=8, advanced=True)
        # 3.189.0 (Boann 16.1.0): single or double precision, every Boann solver
        p = QgsProcessingParameterEnum(
            "BOANN_PRECISION", "Boann precision (the Boann engines only)",
            options=["Automatic (as before)", "Single (32-bit)", "Double (64-bit)"], defaultValue=0)
        set_advanced(p)
        _set_help(p, "The numbers Boann computes in. Automatic: double for ACC, quadtree ACC and "
                  "sub-grid local inertial on the CPU, single for everything else. Single is right "
                  "for most flood maps. Double is for a small inflow or light rain on deep water, "
                  "for a volume balance that must close, and to check whether a result depends on "
                  "rounding. It costs little on the CPU and makes a run 1.3 to 4 times longer on an "
                  "Intel Arc. An Apple GPU has no double: such a run goes to the CPU. Automatic "
                  "also follows the environment variable DAMSAFETY_MF_PRECISION (single or double).")
        self.addParameter(p)
        self._text("ANUGA_PYTHON", "ANUGA Python interpreter (a path; a symlink is resolved "
                   "to the real file). Empty = provider setting or auto-detected",
                   advanced=True)
        self._bool("KEEP_FILES", "Keep the model input and output files", True, advanced=True)
        self._bool("PRODUCTS", "Write the flood products and the HTML report", True, advanced=True,
                   help="Write flood polygons, arrival zones, a GeoPackage, the EAP inundation "
                   "map preview and the HTML report.")
        self.addParameter(set_advanced(QgsProcessingParameterEnum(
            "EAP_MAP", "EAP map (the EAP map is ND Dam Hazard's map book on aerial imagery)",
            [c[1] for c in EAP_MAP_CHOICES], defaultValue=0)))
        self._text("CONTOURS_HR", "Arrival zones (hours after breach initiation), comma "
                   "separated", "0.25, 0.5, 1, 2, 4, 8", advanced=True)
        self._bool("RESUME", "Resume: reuse finished LISFLOOD-FP runs (same settings)", False,
                   advanced=True,
                   help="Reuse LISFLOOD-FP runs already finished for the same settings (an ANUGA "
                   "run that went on after QGIS closed is used in any case when the settings "
                   "are the same).")
        self._bool("ANIMATE", "Animation: depth snapshots as GIF / MP4 and GeoTIFFs", False,
                   advanced=True,
                   help="Save depth snapshots and render a GIF / MP4 and one GeoTIFF per frame "
                   "(Animation folder).")
        self._num("ANIM_FRAMES", "Animation: about this many frames", 24, minimum=4,
                  maximum=240, integer=True, advanced=True)
        self._file("DAMS_FOLDER", "Dams folder (each dam gets a folder named after its ID)",
                   folder=True, optional=False)

    # -- reading parameters ------------------------------------------------------
    def find_lisflood(self, parameters, context):
        # The suite setting (what DamSafety Setup writes) wins over the provider's own
        # ProcessingConfig key, which may hold a first-run auto-detected default; then detect.
        exe = (self._str(parameters, "LISFLOOD_EXE", context)
               or _suite_setting("lisflood_exe") or _setting(SET_LISFLOOD))
        from .core import lisflood as lfmod
        # 3.91.0: "Recommended (auto)" runs Boann sub-grid local inertial on a 3 m or finer cell
        _cell = (self.parameterAsDouble(parameters, "CELL", context)
                 if self.parameterDefinition("CELL") is not None else None)
        if self.parameterDefinition("FLOOD_ENGINE") is not None and \
                parameters.get("FLOOD_ENGINE") not in (None, ""):
            _eng = FLOOD_ENGINES[self.parameterAsEnum(parameters, "FLOOD_ENGINE", context)]
            # Delegate to resolve_exe so every Boann engine the dropdown offers (gpu / gpu-fv /
            # gpu-fv2 / gpu-dg2 / gpu-subfv / gpu-subli) maps from one list. Inlining the branches
            # here once left an engine unreachable from the dropdown (Runner 3.38.0). 3.128.0: the
            # retired gpu-sgc slot raises ModelError, shown as a Processing error.
            if _eng == "auto":
                _lf = exe if exe and os.path.isfile(exe) else nd_data.detect_lisflood()
                return lfmod.choose_auto(_lf, _cell)[0]
            if _eng != "lisflood":
                try:
                    return lfmod.resolve_exe(_eng)
                except ModelError as e:
                    raise QgsProcessingException(str(e))
        # Opt in to the built-in screening engine ONLY by an explicit act: the word "builtin" in
        # the field, or the provider flag. It is never selected just because the field is empty,
        # so the numpy approximation can never silently stand in for LISFLOOD-FP (M5 safety).
        # 3.22.0: an engine named by word in the executable field (builtin, or a Boann engine:
        # gpu / gpu-fv / gpu-fv2 / gpu-dg2 / gpu-subfv / gpu-subli). resolve_exe owns the one
        # word->engine list, so a new engine never has to be added here too. An empty field stays empty (resolve_exe
        # returns it unchanged), so the built-in numpy approximation is never silently selected
        # (M5 safety) and a real path falls through to the file check below.
        if exe and lfmod.is_auto_word(exe):
            return lfmod.choose_auto(nd_data.detect_lisflood(), _cell)[0]
        if exe:
            try:
                _resolved = lfmod.resolve_exe(exe)
            except ModelError as e:                 # 3.131.0: the retired gpu-sgc engine
                raise QgsProcessingException(str(e))
            if _resolved != str(exe).strip():
                return _resolved
        if not exe or not os.path.isfile(exe):
            found = nd_data.detect_lisflood()
            if found:
                exe = found
            elif str(_setting(SET_BUILTIN, "") or "").strip().lower() in ("1", "true", "yes", "on"):
                return lfmod.BUILTIN_EXE
        return exe

    def find_anuga(self, parameters, context):
        py = self._str(parameters, "ANUGA_PYTHON", context) or _setting(SET_ANUGA)
        if py:
            py = os.path.realpath(py)
        if not py or not os.path.isfile(py):
            found = nd_data.detect_anuga_python()
            if found:
                py = os.path.realpath(found)
        return py

    def engine_sources(self, parameters, context, exe, py):
        """3.20.7: where the LISFLOOD-FP and ANUGA paths in use came from, for the self-test report
        and the installation check: (lisflood source, anuga source, problems). find_lisflood /
        find_anuga take the first set path (this tool's field, then the suite setting, then the
        Processing option) and auto-detect another one when it is not a file, silently. On a Mac
        with an older install the report showed the old LISFLOOD-FP and ANUGA env "used" while the
        settings named the new ones, with no hint which source had won. `problems` has one line
        for each set path that was NOT used because it is not a file on this computer."""
        from .core import lisflood as lfmod
        problems = []
        lf_set = [(self._str(parameters, "LISFLOOD_EXE", context), "this tool's LISFLOOD-FP field"),
                  (_suite_setting("lisflood_exe"), _suite_source_label("lisflood_exe")),
                  (_setting(SET_LISFLOOD), "Processing option " + SET_LISFLOOD)]
        an_set = [(self._str(parameters, "ANUGA_PYTHON", context), "this tool's ANUGA field"),
                  (_setting(SET_ANUGA), "Processing option " + SET_ANUGA)]
        flag = "Processing option {} (built-in engine)".format(SET_BUILTIN)

        def builtin(used):
            return bool(used) and os.path.abspath(used) == os.path.abspath(lfmod.BUILTIN_EXE)

        def source(pairs, used, real):
            first = next(((v, w) for v, w in pairs if v), None)
            if first is None:
                if real and builtin(used):                   # review: the flag, not detection
                    return flag
                return "auto-detected (no path set)" if used else "none set, none found"
            v, w = first
            if real and str(v).strip().lower() in lfmod.BUILTIN_WORDS:
                return w + " (built-in engine)"
            if real and str(v).strip().lower() in lfmod.GPU_FV_WORDS:
                return w + " (Boann, shock-capturing)"
            if real and str(v).strip().lower() in lfmod.GPU_WORDS:
                return w + " (Boann)"
            ok = os.path.isfile(v if real else os.path.realpath(v))
            if ok:
                return w
            name = "LISFLOOD-FP" if real else "ANUGA Python"
            same = used == (v if real else os.path.realpath(v))
            if not used or same:
                # review: find_lisflood / find_anuga hand the set path back when nothing else is
                # found, so it is still the one in use; it was not auto-detected
                problems.append("{} set to {} ({}) {}; nothing else was found, so the runs still "
                                "use this path and will fail.".format(name, v, w, _why_not_a_file(v)))
                return "{} (path is not a file; nothing auto-detected)".format(w)
            problems.append("{} set to {} ({}) {}; using {} instead.".format(
                name, v, w, _why_not_a_file(v), used))
            if real and builtin(used):
                return flag + ": the {} path is not a file".format(w)
            return "auto-detected: the {} path is not a file".format(w)
        return source(lf_set, exe, True), source(an_set, py, False), problems

    def run_settings(self, parameters, context, method=None, need_models=True, feedback=None):
        g = lambda n: self.parameterAsDouble(parameters, n, context)
        exe = self.find_lisflood(parameters, context)
        py = self.find_anuga(parameters, context)
        threads = int(g("THREADS")) or int(_setting(SET_THREADS, 0) or 0)
        tier = TIERS[self.parameterAsEnum(parameters, "TIER", context)][0]
        if (self.parameterDefinition("FORCE_ANUGA") is not None
                and self.parameterAsBool(parameters, "FORCE_ANUGA", context)):
            tier = workflow.TIER_BOTH
        if need_models and (not exe or not os.path.isfile(exe)):
            raise QgsProcessingException(
                "Set the LISFLOOD-FP executable in Processing > Options > Providers > "
                "DamSafety Runner (or in the advanced parameters); none was found on this "
                "computer. Found: '{}'".format(exe))
        if need_models and tier == workflow.TIER_BOTH and (not py or not os.path.isfile(py)):
            raise QgsProcessingException(
                "Set the ANUGA Python interpreter in Processing > Options > Providers > "
                "DamSafety Runner; none was found on this computer. Found: '{}'".format(py))
        if need_models and tier == workflow.TIER_HECRAS:
            from .core import hecras_engine
            d = hecras_engine.detect()
            if not d["available"]:
                raise QgsProcessingException(d["reason"] + " Nothing was run. Choose "
                                             "'LISFLOOD-FP only' or set up HEC-RAS (see help).")
        dur = g("DURATION_HR")
        sim_max = g("DURATION_MAX_HR") if self.parameterDefinition("DURATION_MAX_HR") is not None else 0.0
        scen = SCENARIOS[min(len(SCENARIOS) - 1,
                             self.parameterAsEnum(parameters, "SCENARIO", context))][0] \
            if self.parameterDefinition("SCENARIO") is not None else workflow.SCENARIO_SUNNY
        if workflow.no_breach_tier_problem(scen, tier):      # 3.19.0
            raise QgsProcessingException(workflow.no_breach_tier_problem(scen, tier))
        st = workflow.RunSettings(
            tier=tier, breach_method=method or METHODS[self.parameterAsEnum(
                parameters, "METHOD", context)][0],
            cell_size_m=g("CELL"), manning_n=g("MANNING"), arrival_depth_ft=g("ARRIVAL_FT"),
            edge_tolerance_ft=g("EDGE_TOL_FT"), outflow_extend_pct=g("OUTFLOW_EXTEND_PCT"),
            initial_length_mi=g("LENGTH_MI"),
            half_width_mi=g("HALF_WIDTH_MI"), expand_step_mi=g("STEP_MI"),
            max_extent_mi=g("MAX_EXTENT_MI"), max_iterations=int(g("MAX_RUNS")),
            qa_maps=qa_maps_param(self, parameters, context),
            qa_basemap=qa_basemap_param(self, parameters, context)[0],
            qa_basemap_labels=qa_basemap_param(self, parameters, context)[1],
            sim_time_hr=dur if dur > 0 else None,
            sim_max_hr=sim_max if sim_max > 0 else None, lisflood_exe=exe, anuga_python=py,
            threads=threads, anuga_fine_area_m2=g("ANUGA_FINE"),
            anuga_coarse_area_m2=g("ANUGA_COARSE"), anuga_near_field_mi=g("ANUGA_NEAR_MI"),
            anuga_keep_fine_maxima=self.parameterAsBool(parameters, "ANUGA_KEEP_FINE_MAXIMA", context),
            anuga_keep_fine_support=self.parameterAsBool(parameters, "ANUGA_KEEP_FINE_SUPPORT", context),
            anuga_buffer_m=g("ANUGA_BUFFER"), scenario=scen,
            keep_model_files=self.parameterAsBool(parameters, "KEEP_FILES", context),
            products=self.parameterAsBool(parameters, "PRODUCTS", context),
            arrival_contours_hr=_floats(self._str(parameters, "CONTOURS_HR", context),
                                        (0.25, 0.5, 1, 2, 4, 8)),
            resume=self.parameterAsBool(parameters, "RESUME", context),
            impact_look_ahead_mi=g("LOOKAHEAD_MI") if self.parameterDefinition("LOOKAHEAD_MI") is not None else 5.0)
        st.planning_cell_m = max(30.0, st.cell_size_m)
        if self.parameterDefinition("FINAL_RUN") is not None and \
                self.parameterAsBool(parameters, "FINAL_RUN", context):
            workflow.apply_final_run(st)                   # 3.136.0
            if feedback is not None:
                feedback.pushInfo("Final run (EAP): Boann FV1 on {:g} m cells".format(
                    st.cell_size_m))
        if self.parameterDefinition("STORM_RAIN") is not None:          # 3.147.0
            st.storm_rain = self._fileparam(parameters, "STORM_RAIN", context)
            k = self.parameterAsEnum(parameters, "STORM_LOSSES", context)
            if st.storm_rain and k:
                st.storm_losses = {
                    "method": ("none", "scs", "greenampt")[k],
                    "cn": self.parameterAsDouble(parameters, "STORM_CN", context),
                    "texture": STORM_TEXTURES[self.parameterAsEnum(parameters, "STORM_TEXTURE",
                                                                   context)],
                    "runon": self.parameterAsBool(parameters, "STORM_RUNON", context)}
                if self.parameterDefinition("STORM_SOILS") is not None and k in (1, 2) and \
                        self.parameterAsBool(parameters, "STORM_SOILS", context):
                    st.storm_losses["soils"] = True             # 3.210.0
                if self.parameterDefinition("STORM_RETURN") is not None:
                    b = self.parameterAsDouble(parameters, "STORM_RETURN", context)
                    if b > 0.0:
                        st.storm_losses["return_frac"] = b
                        st.storm_losses["return_hours"] = self.parameterAsDouble(
                            parameters, "STORM_RETURN_HOURS", context)
        st.allow_unpatched = str(_setting(SET_ALLOW_UNPATCHED, False)).lower() in (
            "true", "1", "yes", "on")
        # 3.39.0: user Courant / theta from the run tool (None = each engine's stable default).
        # Threaded into the solver settings in workflow (and overridden by the stability fallback).
        if self.parameterDefinition("CFL") is not None:
            st.user_cfl = self._opt(parameters, "CFL", context)
        if self.parameterDefinition("THETA") is not None:
            st.user_theta = self._opt(parameters, "THETA", context)
        if self.parameterDefinition("SUBGRID_R") is not None:
            _sr = self._opt(parameters, "SUBGRID_R", context)
            st.user_subgrid_r = int(_sr) if _sr is not None else None
        if self.parameterDefinition("BOANN_PRECISION") is not None:         # 3.189.0
            _bp = lfmod_wall.BOANN_PRECISIONS[self.parameterAsEnum(parameters, "BOANN_PRECISION", context)]
            if _bp != "auto":
                st.boann_precision = _bp
        if self.parameterDefinition("NEAR_DAM_N") is not None:              # 3.148.0
            st.near_dam_n_factor = float(g("NEAR_DAM_N") or 1.0)
        if self.parameterDefinition("PIPE_FRACTION") is not None:
            st.overrides = brmod.BreachOverrides(
                self._opt(parameters, "BREACH_WIDTH", context),
                self._opt(parameters, "FORMATION_HR", context),
                self._opt(parameters, "SIDE_SLOPE", context),
                pipe_time_fraction=g("PIPE_FRACTION"), pipe_initial_dia_ft=g("PIPE_DIA_FT"),
                vtg_erodible=self.parameterAsBool(parameters, "VTG_ERODIBLE", context),
                **_xz_overrides(self, parameters, context))
        if self.parameterDefinition("BASELINE") is not None:
            st.baseline = self.parameterAsBool(parameters, "BASELINE", context)
            st.incr_thresholds_ft = _floats(self._str(parameters, "INCR_FT", context),
                                            (1.0, 2.0, 3.0))
        st.user_hydrograph = self._fileparam(parameters, "USER_CSV", context) or None
        if self.parameterDefinition("PARTIAL_DEPTH") is not None:
            st.overrides.depth_fraction = self._opt(parameters, "PARTIAL_DEPTH", context)
        if self.parameterDefinition("AMBIENT_CFS") is not None:
            st.ambient_cfs = self._opt(parameters, "AMBIENT_CFS", context) or 0.0
            st.spinup_hr = g("SPINUP_HR")
        if self.parameterDefinition("ANIMATE") is not None and \
                self.parameterAsBool(parameters, "ANIMATE", context):
            st.animation = True
            st.snapshot_frames = int(g("ANIM_FRAMES"))
        if self.parameterDefinition("STOP_RULE") is not None:
            st.class_stop = self.parameterAsBool(parameters, "STOP_RULE", context)
            st.class_stop_threshold_ft = g("STOP_THRESHOLD_FT")
            st.class_stop_confirm = int(g("STOP_CONFIRM"))
            st.class_stop_station_mi = g("STOP_STATION_MI")
            st.class_stop_search_ft = g("STOP_SEARCH_FT")
        if self.parameterDefinition("EAP_MAP") is not None:
            st.eap_map = EAP_MAP_CHOICES[min(len(EAP_MAP_CHOICES) - 1, self.parameterAsEnum(
                parameters, "EAP_MAP", context))][0]
        if self.parameterDefinition("RESERVOIR_CARVE") is not None and \
                parameters.get("RESERVOIR_CARVE") not in (None, ""):          # v3.10.20
            from .core import reservoir_carve
            st.reservoir_carve = reservoir_carve.normalize(
                int(self.parameterAsEnum(parameters, "RESERVOIR_CARVE", context)))
        if self.parameterDefinition("RESERVOIR_BED") is not None and \
                parameters.get("RESERVOIR_BED") not in (None, ""):            # 3.113.0
            from .core import reservoir_bed
            st.reservoir_bed = reservoir_bed.normalize_method(
                int(self.parameterAsEnum(parameters, "RESERVOIR_BED", context)))
        if self.parameterDefinition("RESERVOIR_WATER") is not None and \
                parameters.get("RESERVOIR_WATER") not in (None, ""):
            st.reservoir_water = self.parameterAsFile(parameters, "RESERVOIR_WATER",
                                                      context) or None
        if (self.parameterDefinition("HECRAS_GMSH") is not None and parameters.get(
                "HECRAS_GMSH") not in (None, "") and self.parameterAsBool(
                parameters, "HECRAS_GMSH", context)):                       # v3.10.22
            st.hecras_mesh_seeds = "gmsh"
        if (self.parameterDefinition("HECRAS_CREST") is not None and parameters.get(
                "HECRAS_CREST") not in (None, "") and not self.parameterAsBool(
                parameters, "HECRAS_CREST", context)):
            st.hecras_dam_axis = "straight"
        if self.parameterDefinition("WATER_MASK") is not None:         # v3.10.27 (#91)
            wm = self._fileparam(parameters, "WATER_MASK", context)
            if wm:
                st.water_mask = wm
        if self.parameterDefinition("CREST_BURN") is not None:         # 3.15.0
            st.crest_burn = self.parameterAsBool(parameters, "CREST_BURN", context)
            st.crest_burn_dem = (self._fileparam(parameters, "CREST_BURN_DEM", context) or
                                 str(_setting(SET_CREST_DEM, "") or "")).strip()
            st.grid_refine = self.parameterAsBool(parameters, "GRID_REFINE", context)
            st.grid_check_cell_m = g("GRID_CHECK_CELL") or 0.0
            try:
                from .damsuite import suitedata as _SD
                st.crest_burn_data_folder = _SD.data_folder() or ""
            except Exception:                                    # noqa - the burn says why
                pass
        if self.parameterDefinition("DAM_POINT_CHECK") is not None and \
                parameters.get("DAM_POINT_CHECK") not in (None, ""):         # 3.20.11
            st.dam_point_check = dam_point_check_param(self.parameterAsEnum(
                parameters, "DAM_POINT_CHECK", context))
        if self.parameterDefinition("LISFLOOD_MAX_WALL_S") is not None:   # audit P2
            st.max_wall_s = max(0.0, float(g("LISFLOOD_MAX_WALL_S") or 0.0))
            st.max_total_wall_s = max(0.0, float(g("LISFLOOD_MAX_TOTAL_WALL_S") or 0.0))
        if self.parameterDefinition("SOLVER") is not None:             # 3.16.0
            from .core import lisflood as _lf
            i = self.parameterAsEnum(parameters, "SOLVER", context) or 0
            if i > 0:
                st.lisflood_solver = _lf.MAIN_SOLVERS[i - 1]
            elif not os.environ.get(_lf.SOLVER_ENV, "").strip():
                st.lisflood_solver = _lf.solver_from_text(_setting(SET_SOLVER, ""))
        if self.parameterDefinition("SGC") is not None:                # 3.26.0
            st.lisflood_sgc = self.parameterAsBool(parameters, "SGC", context)
            st.sgc_upstream_sqmi = float(g("SGC_UPSTREAM_SQMI") or 0.0)
            if g("SGC_MIN_AREA_SQMI"):
                st.sgc_min_area_km2 = float(g("SGC_MIN_AREA_SQMI")) * SQMI_KM2
            if g("SGC_N"):
                st.sgc_channel_n = float(g("SGC_N"))
            if parameters.get("SGC_START") not in (None, ""):
                st.sgc_start = sgc_defaults.START_MODES[min(2, max(0, self.parameterAsEnum(
                    parameters, "SGC_START", context)))]
            if self.parameterDefinition("SGC_CURVE") is not None and \
                    parameters.get("SGC_CURVE") not in (None, ""):      # 3.72.0
                st.sgc_curve = list(sgc_defaults.CURVES[min(len(sgc_defaults.CURVES) - 1, max(0,
                    self.parameterAsEnum(parameters, "SGC_CURVE", context)))][2])
        if self.parameterDefinition("POTHOLE_START_FILL") is not None:  # 3.35.0
            st.pothole_start_fill = min(1.0, max(0.0, float(g("POTHOLE_START_FILL") or 0.0)))
        if self.parameterDefinition("WRITE_PEAK_DV") is not None:
            st.write_peak_dv = self.parameterAsBool(parameters, "WRITE_PEAK_DV", context)
        if self.parameterDefinition("BREACH_IN_TERRAIN") is not None:
            st.breach_in_terrain = self.parameterAsBool(parameters, "BREACH_IN_TERRAIN", context)
        if self.parameterDefinition("REFINE_NEAR") is not None:        # v3.4.0
            st.refine_near = self.parameterAsBool(parameters, "REFINE_NEAR", context)
            st.refine_dist_mi = g("REFINE_DIST_MI") or 1.0
            st.refine_cell_m = g("REFINE_CELL") or 0.0
        if self.parameterDefinition("ELEV_DATUM") is not None and \
                parameters.get("ELEV_DATUM") not in (None, ""):               # 3.12.0
            st.elev_datum = ELEV_DATUMS[min(len(ELEV_DATUMS) - 1, max(0, self.parameterAsEnum(
                parameters, "ELEV_DATUM", context)))][0]
        self._cfl_workbook_warning(st, feedback)
        # 3.191.0: RAISE_CREST before prepare() logs the dam line (default off)
        if self.parameterDefinition("RAISE_CREST") is not None:
            st.raise_crest = self.parameterAsBool(parameters, "RAISE_CREST", context)
        self._inputs = {}
        st.input_files = self._inputs        # filled as the inputs are read; see _record
        return st

    def _cfl_workbook_warning(self, st, feedback=None):
        """3.114.0: warn (run log and the QGIS message log, never an error) when the suite settings
        workbook set this tool's CFL to lisflood.WORKBOOK_CFL_WARN or more and the run is ACC
        family: the workbook overrides the 0.6 default. Returns the warning or None; never raises."""
        try:
            from .core import lisflood as _lf
            try:
                from .damsuite import settings as _DS
                wb = _DS.current_path()
            except Exception:                                    # noqa
                wb = ""
            note = _lf.workbook_cfl_warning(
                getattr(self, "_nd_applied", None), getattr(st, "user_cfl", None),
                getattr(st, "lisflood_exe", None),
                getattr(st, "lisflood_solver", _lf.SOLVER_ACC), wb)
        except Exception:                                        # noqa - a hint, never a stop
            return None
        self._cfl_note = note
        if not note:
            return None
        try:
            from .suite_settings_tools import _log_warning
            _log_warning(note)
        except Exception:                                        # noqa
            pass
        if feedback is not None:
            try:
                (getattr(feedback, "pushWarning", None) or feedback.pushInfo)("Check: " + note)
            except Exception:                                    # noqa
                pass
        return note

    def _record(self, label, path):
        """Remember an input file for the run manifest (hashes are taken at the end of the run)."""
        if path and os.path.isfile(str(path).split("|")[0]):
            self.__dict__.setdefault("_inputs", {})[label] = str(path).split("|")[0]

    def _vector_path(self, parameters, name, context):
        try:
            lyr = self.parameterAsVectorLayer(parameters, name, context)
            return lyr.source().split("|")[0] if lyr is not None else ""
        except Exception:
            return ""

    def flood_inputs(self, parameters, context, dam, files=None, pool_ft=None):
        """FloodInputs for the flood scenario. `files` (a dam folder's inputs)
        win over the parameters."""
        files = files or {}
        inflow = files.get("pmf_inflow") or self._fileparam(parameters, "INFLOW_CSV", context)
        if not inflow:
            raise brmod.BreachInputError("the flood scenario needs the PMF inflow hydrograph "
                                         "(a CSV: time hr, discharge cfs)")
        spill = files.get("spillway") or self._fileparam(parameters, "SPILLWAY_CSV", context)
        pool = pool_ft if pool_ft is not None else self._opt(parameters, "NORMAL_POOL_FT",
                                                             context)
        trig = TRIGGERS[self.parameterAsEnum(parameters, "TRIGGER", context)][0]
        val = self._opt(parameters, "TRIGGER_VALUE", context)
        if trig != floodmod.TRIGGER_PEAK and val is None:
            raise brmod.BreachInputError("give the failure time or pool elevation for the "
                                         "chosen trigger")
        base = files.get("baseline") or self._fileparam(parameters, "BASELINE_CSV", context)
        self._record("PMF inflow hydrograph", inflow)
        self._record("Spillway rating", spill)
        self._record("Baseline outflow", base)
        fi = floodmod.FloodInputs.from_files(
            inflow, spill or None, normal_pool_ft=pool, crest_length_ft=dam.crest_length_ft,
            trigger=trig, trigger_value=val, baseline_csv=base or None)
        if self.parameterDefinition("OUTLETS") is not None:
            fi.outlets = outmod.parse_outlets(self._str(parameters, "OUTLETS", context))
            fi.spillway_schedule = outmod.parse_schedule(
                self._str(parameters, "SPILLWAY_GATE", context))
        if self.parameterDefinition("AUX_CREST_FT") is not None:      # 3.19.0
            fi.set_aux_weir(self._opt(parameters, "AUX_CREST_FT", context),
                            self._opt(parameters, "AUX_LENGTH_FT", context),
                            self._opt(parameters, "AUX_C", context))
        return fi

    def gis(self, parameters, context, sample_point_crs, sample_point):
        """Terrain source, writer and the model CRS for a dam at sample_point."""
        from .core import gdal_io
        dem = self.parameterAsRasterLayer(parameters, "DEM", context)
        if dem is None:
            raise QgsProcessingException("No DEM")
        work = self.parameterAsCrs(parameters, "WORK_CRS", context) \
            if self.parameterDefinition("WORK_CRS") is not None else QgsCoordinateReferenceSystem("")
        dem_crs = dem.crs()
        dem_unit = gdal_io.linear_unit_m(dem_crs.toWkt()) if dem_crs.isValid() else None
        # The flood grid stays in the DEM's horizontal CRS. A named working CRS
        # is used only when the DEM has no projected metre CRS.
        if dem_crs.isValid() and not dem_crs.isGeographic() and dem_unit == 1.0:
            work = dem_crs
        elif not work.isValid():
            to_geo = QgsCoordinateTransform(sample_point_crs,
                                            QgsCoordinateReferenceSystem("EPSG:4269"),
                                            context.transformContext())
            ll = to_geo.transform(QgsPointXY(sample_point))
            work = QgsCoordinateReferenceSystem("EPSG:{}".format(gdal_io.utm_epsg(ll.x(),
                                                                                  ll.y())))
        work_srs = _srs_text(work)
        if gdal_io.linear_unit_m(work.toWkt()) != 1.0:
            raise QgsProcessingException("The model CRS must be projected in metres ({} is "
                                         "not)".format(work.authid()))
        has = lambda n: self.parameterDefinition(n) is not None
        man = self.parameterAsRasterLayer(parameters, "MANNING_RASTER", context) \
            if has("MANNING_RASTER") else None
        nlcd = self.parameterAsRasterLayer(parameters, "NLCD_RASTER", context) \
            if has("NLCD_RASTER") else None
        zc = ZUNITS[self.parameterAsEnum(parameters, "DEM_Z", context)][0] \
            if has("DEM_Z") else "auto"
        z_how = ""
        # 3.10.88: 'Detect from the raster' uses the unit the DEM records (band unit type,
        # vertical CRS, the Download DEM record); a DEM with none still stops here, naming the
        # setting. 3.10.89: how it was detected goes into the units note (z_note) below, and an
        # explicit Feet / Meters that the DEM's record contradicts stops (gdal_io.resolve_dem_z).
        try:
            zc, z_how = gdal_io.resolve_dem_z(dem.source(), zc)
        except ValueError as e:
            raise QgsProcessingException(str(e))
        except Exception as e:                           # noqa - unreadable DEM
            if zc == "auto":                             # say which setting
                raise QgsProcessingException("Could not read the DEM's elevation unit ({}). {}".format(
                    e, gdal_io.DEM_Z_HELP))
            z_how = "chosen"                             # GdalTerrain reports the read error
        # review round 3: "chosen: <why>" - an explicit unit used against the DEM's record (its
        # values fit North Dakota ground only in that unit, or 'the raster's unit tag is wrong'
        # was chosen): the run goes on, and the warning goes into the run report
        z_how, z_warn = gdal_io.z_how_parts(z_how)
        # ND ground is about 250-600 m. A units flip puts the median far outside that.
        # 3.10.89: sampled over the whole DEM (gdal_io.sample_median), not the top-left 200 x
        # 200 cells only - nodata there (a 1 m DEM clipped or warped to EPSG:5070) skipped the
        # check without a word; a DEM where no valid cell is found says so in the run report.
        z_check = z_warn
        try:
            from osgeo import gdal
            ds = gdal.Open(gdal_io._file(dem.source()))  # a QGIS 'x.tif|option:...' source
            if ds is not None:
                med, _cells = gdal_io.sample_median(ds)
                ds = None
                if med is None:
                    z_check = "; ".join(w for w in (z_warn, gdal_io.NO_SAMPLE) if w)
                else:
                    problem = gdal_io.median_unit_problem(med, zc, z_how)
                    if problem:
                        raise QgsProcessingException(problem)
        except QgsProcessingException:
            raise
        except Exception:
            pass
        n_default = self.parameterAsDouble(parameters, "MANNING", context) \
            if has("MANNING") else 0.05
        kw = {}
        if man is None and nlcd is not None:
            try:
                kw["manning_lut"] = nd_data.manning_lut(self._str(parameters, "NLCD_N", context),
                                                        n_default)
            except ValueError as e:
                raise QgsProcessingException(str(e))
        self._record("DEM", dem.source())
        self._record("Manning / NLCD raster", (man or nlcd).source() if (man or nlcd) else "")
        kw["resample"] = dem_resample_param(self.parameterAsEnum(parameters, "DEM_RESAMPLE", context)
                                            if has("DEM_RESAMPLE") else 0)
        try:
            src = gdal_io.GdalTerrain(dem.source(), work_srs, zc,
                                      (man or nlcd).source() if (man or nlcd) else None,
                                      n_default, **kw)
        except ValueError as e:                       # a bad NDBREACH_DEM_RESAMPLE value
            raise QgsProcessingException(str(e))
        if z_how:                                     # detected, not chosen (3.10.89)
            src.z_note = gdal_io.detected_z_note(zc, z_how)
        if z_check:                                   # 3.10.89: a warning in the run report
            src.z_check = z_check
        self._record("DEM resampling", "{} (from {})".format(src.resample, src.resample_source))
        dem_wkt = dem.crs().toWkt()
        target, res = None, None
        unit = gdal_io.linear_unit_m(dem_wkt) if dem.crs().isValid() else None
        if unit and not gdal_io.same_crs(dem_wkt, work.toWkt()):
            target = _srs_text(dem.crs()) or dem_wkt
            res = (self.parameterAsDouble(parameters, "CELL", context) if has("CELL")
                   else 10.0) / unit
        writer = gdal_io.GeoTiffWriter(work_srs, target, res)
        to_work = QgsCoordinateTransform(sample_point_crs, work, context.transformContext())
        return src, writer, to_work, work

    def _more_receptors(self, parameters, context, tf, center_xy, radius, rec, footprints,
                        road_lines, notes):
        """Individual GeoPackages named in RECEPTOR_POINTS_MORE / RECEPTOR_ROADS_MORE."""
        from .core import impacts as impmod
        jobs = ((parameters.get("RECEPTOR_POINTS_MORE"), impmod.KIND_STRUCTURE),
                (parameters.get("RECEPTOR_ROADS_MORE"), impmod.KIND_ROAD))
        for text, kind in jobs:
            for uri in str(text or "").split(";;"):
                uri = uri.strip()
                if not uri:
                    continue
                from qgis.core import QgsVectorLayer
                stem = os.path.splitext(os.path.basename(uri.split("|", 1)[0]))[0] or "layer"
                lyr = QgsVectorLayer(uri, stem, "ogr")
                try:
                    ok = bool(lyr.isValid())
                except Exception:
                    ok = False
                if not ok:
                    notes.append("Could not open extra receptor file: {}".format(uri))
                    continue
                a, b = tf(lyr)
                if kind == impmod.KIND_STRUCTURE:
                    xy, ids, foot, gc = qio.points_and_footprints(lyr, a, b, center_xy, radius)
                    rec.add_points(xy, kind, [stem + ":" + i for i in ids])
                    footprints.extend(foot)
                    notes.append("Extra structures {}: {} point(s), {} polygon(s)".format(
                        stem, gc["points"], gc["polygons"]))
                else:
                    ln = qio.lines(lyr, a, b, center_xy, radius)
                    rec.add_lines([x[0] for x in ln], kind)
                    road_lines.extend(x[0] for x in ln)
                    notes.append("Extra roads {}: {} line(s) within the search".format(stem, len(ln)))

    def apply_features(self, st, parameters, context, work, center_xy):
        """Read the flow-path layers around the dam into `st`. Returns notes."""
        if self.parameterDefinition("STRUCTURES") is None:
            return []
        notes = []
        radius = 0.75 * st.max_extent_mi * MILE
        tf = lambda src: (QgsCoordinateTransform(src.sourceCrs(), work, context.transformContext()),
                          QgsCoordinateTransform(work, src.sourceCrs(),
                                                 context.transformContext()))
        rec = impmod.Receptors()
        footprints = []                 # v3.4.0: building outlines from a polygon layer
        road_lines = []
        rail_lines = []                 # gmsh ANUGA mesh: rail embankments become mesh lines
        for name, kind in (("RECEPTOR_POINTS", impmod.KIND_STRUCTURE),
                           ("RECEPTOR_ROADS", impmod.KIND_ROAD),
                           ("RECEPTOR_RAIL", impmod.KIND_RAIL)):
            src = self.parameterAsSource(parameters, name, context)
            if src is None:
                continue
            a, b = tf(src)
            if kind == impmod.KIND_STRUCTURE:
                xy, ids, foot, gc = qio.points_and_footprints(src, a, b, center_xy, radius)
                rec.add_points(xy, kind, ids)
                footprints.extend(foot)
                if gc["polygons"]:
                    notes.append("Structures layer: {} polygon footprint(s) (centroids are the "
                                 "receptor points) and {} point(s)".format(gc["polygons"],
                                                                           gc["points"]))
            else:
                ln = qio.lines(src, a, b, center_xy, radius)
                rec.add_lines([x[0] for x in ln], kind)
                if kind == impmod.KIND_ROAD:
                    road_lines.extend(x[0] for x in ln)
                elif kind == impmod.KIND_RAIL:
                    rail_lines.extend(x[0] for x in ln)
        self._more_receptors(parameters, context, tf, center_xy, radius, rec, footprints,
                             road_lines, notes)
        for name in ("RECEPTOR_POINTS", "RECEPTOR_ROADS", "RECEPTOR_RAIL", "STRUCTURES",
                     "CHANNEL_LINES", "PONDS", "TAILWATER", "CREST_LINE", "REFINE_LINES",
                     "GAUGE_POINTS"):
            self._record("Layer " + name, self._vector_path(parameters, name, context))
        st.receptors = rec if len(rec) else None
        st.road_lines = road_lines
        st.rail_lines = rail_lines
        # 3.191.0: Boann breaklines. Receptor roads stay consequence inputs. When no
        # breakline layer was given, load the offline pack's NG911 / county roads / NARN
        # rail (Absaraka: breaklines on without a hand-picked layer). A missing QGIS
        # layer class (the stub suite) leaves breaklines empty and does not fail the run.
        if not getattr(st, "boann_breaklines", None):
            st.boann_breaklines = []
        if not st.boann_breaklines:
            try:
                from .core.culvert_guess import pack_breakline_files
                paths = pack_breakline_files()
            except Exception:
                paths = []
            if paths:
                try:
                    from qgis.core import QgsVectorLayer
                except Exception:
                    QgsVectorLayer = None
                    notes.append("Pack breaklines not loaded: QGIS vector layers are not available")
                if QgsVectorLayer is not None:
                    named = []
                    n = 0
                    for path in paths:
                        try:
                            lyr = QgsVectorLayer(
                                path, os.path.splitext(os.path.basename(path))[0], "ogr")
                            ok = bool(lyr.isValid())
                        except Exception:
                            ok = False
                            lyr = None
                        if not ok:
                            notes.append("Pack breaklines {} not opened".format(
                                os.path.basename(path)))
                            continue
                        a, b = tf(lyr)
                        ln = qio.lines(lyr, a, b, center_xy, radius)
                        for x in ln:
                            n += 1
                            named.append((os.path.splitext(os.path.basename(path))[0] +
                                          " {}".format(n), x[0]))
                        notes.append("Pack breaklines {}: {} line(s) within the search".format(
                            os.path.basename(path), len(ln)))
                    st.boann_breaklines = named
                    if named:
                        notes.append("Boann breaklines: {} line(s)".format(len(named)))
                        self._record("Boann breaklines (pack)", str(len(named)))
        self._receptor_gate = None
        psrc = self.parameterAsSource(parameters, "RECEPTOR_POINTS", context)
        if psrc is not None and _source_has_features(psrc):
            pcrs = psrc.sourceCrs()
            n_in = 0
            if st.receptors is not None:
                n_in = int((st.receptors.kind == impmod.KIND_STRUCTURE).sum())
            if pcrs is None or not pcrs.isValid():
                self._receptor_gate = "nocrs"
            elif n_in == 0:
                self._receptor_gate = "outside"
        if st.receptors is not None:
            notes.append("Receptors within {:.0f} mi of the dam: {}".format(
                radius / MILE, impmod.count_text(rec, np.ones(len(rec), bool))))
        # culvert matching: inventory points that size the road-crossing guesses
        match_m = (self.parameterAsDouble(parameters, "CULVERT_MATCH_M", context)
                   if self.parameterDefinition("CULVERT_MATCH_M") is not None else 75.0) or 75.0
        burn_matched = bool(self.parameterDefinition("CULVERT_BURN_MATCHED") is not None and
                            self.parameterAsBool(parameters, "CULVERT_BURN_MATCHED", context))
        # 3.191.0: default off; when the parameter is absent keep RunSettings default (False)
        burn_guesses = bool(self.parameterDefinition("CULVERT_BURN_GUESSES") is not None and
                            self.parameterAsBool(parameters, "CULVERT_BURN_GUESSES", context))
        inventory = []

        def _mk(srs_id, _work=work):
            ct = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:{}".format(srs_id)),
                                        _work, context.transformContext())

            def _f(x, y):
                q = ct.transform(QgsPointXY(x, y))
                return q.x(), q.y()
            return _f

        def _bb(srs_id, _work=work):
            from qgis.core import QgsRectangle
            # the search square around the dam, in the layer's CRS (filter before parsing)
            ct = QgsCoordinateTransform(_work, QgsCoordinateReferenceSystem(
                "EPSG:{}".format(srs_id)), context.transformContext())
            r = QgsRectangle(center_xy[0] - radius, center_xy[1] - radius,
                             center_xy[0] + radius, center_xy[1] + radius)
            q = ct.transformBoundingBox(r)
            return (q.xMinimum(), q.yMinimum(), q.xMaximum(), q.yMaximum())

        named = [p.strip().split("|", 1)[0] for p in
                 str(parameters.get("CULVERT_INVENTORY") or "").split(";;") if p.strip()]
        # 3.191.0: when the engineer leaves CULVERT_INVENTORY blank, size guesses from the
        # offline pack's NBI / NDDOT inventories (Absaraka: real spans, not 1.2 x 0.9 guesses).
        from .core.culvert_guess import (read_inventory_gpkg, pack_crossing_files,
                                         pack_inventory_files)
        inv_paths = list(named)
        pack_inv = []
        if not inv_paths:
            pack_inv = [p for p in pack_inventory_files() if p not in inv_paths]
            inv_paths.extend(pack_inv)
        for path in inv_paths:
            path = path.strip().split("|", 1)[0]
            if not path:
                continue
            try:
                recs = read_inventory_gpkg(path, _mk, _bb)
            except Exception as e:                               # noqa
                notes.append("Culvert inventory {} not read: {}".format(path, e))
                continue
            recs = [r for r in recs if math.hypot(r["x"] - center_xy[0],
                                                  r["y"] - center_xy[1]) <= radius]
            inventory.extend(recs)
            tag = " (offline pack)" if path in pack_inv else ""
            notes.append("Culvert inventory {}{}: {} record(s) within the search ({} culverts{})".format(
                os.path.basename(path), tag, len(recs),
                sum(r["kind"] == "culvert" for r in recs),
                ", {} crossing points".format(sum(r["kind"] == "crossing" for r in recs))
                if any(r["kind"] == "crossing" for r in recs) else ""))
        # 3.138.0: the offline pack's SARP / USGS crossing points (culvert_guess.crossing_record)
        use_pack = bool(self.parameterDefinition("CULVERT_PACK_CROSSINGS") is None or
                        self.parameterAsBool(parameters, "CULVERT_PACK_CROSSINGS", context))
        pack_x = []
        if use_pack:
            pack_x = [p for p in pack_crossing_files() if p not in inv_paths]
        for path in pack_x:
            try:
                recs = read_inventory_gpkg(path, _mk, _bb)
            except Exception as e:                               # noqa
                notes.append("Crossing points {} not read: {}".format(path, e))
                continue
            recs = [r for r in recs if math.hypot(r["x"] - center_xy[0],
                                                  r["y"] - center_xy[1]) <= radius]
            inventory.extend(recs)
            notes.append("Crossing points {} (offline pack): {} within the search".format(
                os.path.basename(path), len(recs)))
        self._record("Culvert inventory",
                     parameters.get("CULVERT_INVENTORY") or ";;".join(pack_inv) or "")
        self._record("Culvert crossing points (pack)", ";;".join(pack_x))
        # structures
        src = self.parameterAsSource(parameters, "STRUCTURES", context)
        structs = []
        if src is not None:
            names = qio.field_names(src)
            fld = {}
            for key, syns in STRUCT_FIELD_SYNONYMS.items():
                chosen = self._str(parameters, key, context)
                if not chosen:
                    low = {n.lower(): n for n in names}
                    chosen = next((low[s] for s in syns if s in low), "")
                fld[key] = chosen
            dk = STRUCT_KINDS[self.parameterAsEnum(parameters, "S_DEFAULT_KIND", context)][0]
            dw = self.parameterAsDouble(parameters, "S_DEFAULT_WIDTH_FT", context)
            dh = self.parameterAsDouble(parameters, "S_DEFAULT_HEIGHT_FT", context)
            a, b = tf(src)
            nbi43b = {n.lower(): n for n in names}.get("structure_type_043b", "")
            # 3.10.90: the facility a bridge carries (road / rail) for the bridge check
            from .core.bridge_snap import FACILITY_FIELDS, facility_kind
            fac = [n for n in names if n.lower() in FACILITY_FIELDS]
            want = list(fld.values()) + ([nbi43b] if nbi43b else []) + fac
            # 3.10.96: an optional per-structure loss coefficient (ANUGA's Boyd operator
            # `losses`; 1.0 when absent) - structures.LOSSES_FIELDS
            loss_f = structmod.losses_field(names)
            if loss_f:
                want.append(loss_f)
            # 3.14.1: ND Dam Hazard's source / src_id, for OSM (mapped, not surveyed) labels
            want += [n for n in names if n.lower() in ("source", "src_id") and n not in want]
            bad_losses = []
            for i, (line, at) in enumerate(qio.lines(src, a, b, center_xy, radius,
                                                    fields=want)):
                ktxt = str(at.get(fld["S_KIND"]) or "").lower()
                if nbi43b and at.get(nbi43b) not in (None, ""):
                    # NBI item 43B = 19 is a culvert, any other type a bridge
                    from .core.culvert_guess import nbi_is_culvert
                    ktxt = "culvert" if nbi_is_culvert(at.get(nbi43b)) else "bridge"
                kind = (structmod.KIND_BRIDGE if "bridge" in ktxt else
                        structmod.KIND_NOTCH if any(w in ktxt for w in ("notch", "breach", "open"))
                        else structmod.KIND_CULVERT if ktxt else dk)
                shape_txt = str(at.get(fld["S_SHAPE"]) or "").lower()
                shape = "pipe" if any(w in shape_txt for w in ("pipe", "round", "circ", "cmp")) \
                    else "box"
                w_ft = qio.num(at.get(fld["S_WIDTH"]), dw)
                h_ft = w_ft if shape == "pipe" else qio.num(at.get(fld["S_HEIGHT"]), dh)
                inv_u = qio.num(at.get(fld["S_INV_UP"]))
                inv_d = qio.num(at.get(fld["S_INV_DN"]))
                structs.append(structmod.Structure(
                    kind, line, w_ft * FT, h_ft * FT,
                    int(qio.num(at.get(fld["S_BARRELS"]), 1) or 1), shape,
                    inv_u * FT if inv_u is not None else None,
                    inv_d * FT if inv_d is not None else None,
                    name=str(at.get(fld["S_NAME"]) or "{} {}".format(kind, i + 1))))
                s = structmod.label_source(structs[-1], at)       # 3.14.1: OSM = mapped only
                s.carries = facility_kind({n: at.get(n) for n in fac})
                if loss_f:
                    lv, ok = structmod.losses_value(qio.num(at.get(loss_f)))
                    if lv is not None:
                        s.losses = lv
                    elif not ok:
                        bad_losses.append(s.name)
            if loss_f and bad_losses:
                notes.append("Structures: '{}' outside {:g}-{:g} or not a number for {} "
                             "structure(s) ({}); 1.0 used.".format(
                                 loss_f, structmod.LOSSES_RANGE[0], structmod.LOSSES_RANGE[1],
                                 len(bad_losses), ", ".join(bad_losses[:5])))
        self._structure_gate = None
        if src is not None:
            scrs = src.sourceCrs()
            if scrs is None or not scrs.isValid():
                self._structure_gate = "nocrs"
            elif not structs and _source_has_features(src):
                self._structure_gate = "outside"
        # 3.204.0: optional user culverts (empty = off; merged with inventory in the workflow)
        user_rows = []
        if self.parameterDefinition("USER_CULVERTS") is not None:
            usrc = self.parameterAsSource(parameters, "USER_CULVERTS", context)
            if usrc is not None:
                from .core.culvert_guess import parse_user_features
                names = qio.field_names(usrc)
                a, b = tf(usrc)
                items = []
                for line, at in qio.lines(usrc, a, b, center_xy, radius, fields=names):
                    mid = (float(line[0][0] + line[-1][0]) / 2.0,
                           float(line[0][1] + line[-1][1]) / 2.0)
                    items.append((at, mid, [(float(p[0]), float(p[1])) for p in line]))
                for xy, at in qio.points_attrs(usrc, a, b, center_xy, radius, fields=names):
                    items.append((at, (float(xy[0]), float(xy[1])), None))
                user_rows, unotes = parse_user_features(items)
                notes.extend(unotes)
                self._record("User culverts", self._vector_path(parameters, "USER_CULVERTS",
                                                                context) or "")
        if road_lines:
            csrc = self.parameterAsSource(parameters, "CHANNEL_LINES", context)
            chans = []
            if csrc is not None:
                a, b = tf(csrc)
                chans = [x[0] for x in qio.lines(csrc, a, b, center_xy, radius)]
            st.culvert_channel_lines = chans
            if chans:
                from .core.culvert_guess import guess_crossings
                rows = guess_crossings(
                    [[(float(p[0]), float(p[1])) for p in ln] for ln in road_lines],
                    [[(float(p[0]), float(p[1])) for p in ln] for ln in chans])
                if structs:
                    from .core.culvert_guess import drop_near_structures
                    rows, _dropped = drop_near_structures(rows, structs, match_m)
                # 3.204.0: a user culvert can replace an inventory record, so with user culverts
                # the run sizes these once those are placed (workflow), not here
                late = bool(user_rows)
                if rows and inventory and not late:
                    from .core.culvert_guess import match_inventory
                    rows, mnotes = match_inventory(rows, inventory, match_m)
                    notes.extend(mnotes)
                st.culvert_candidates = rows
                if rows:
                    n_m = sum(1 for r in rows if r.get("match_m") is not None)
                    notes.append("{} culvert candidate(s) where a road crosses a channel, {} "
                                 "from the inventory. Listed in culvert_candidates.csv. "
                                 "Matched: {}. Unmatched: {}.".format(
                                     len(rows), "to be sized during the run" if late and inventory
                                     else "{} sized".format(n_m),
                                     "cut into the DEM" if burn_matched else
                                     "not cut into the DEM",
                                     "cut into the DEM as guessed, unverified culverts" if
                                     burn_guesses else "not cut into the DEM"))
        st.structures = structs
        st.culvert_inventory = inventory
        st.culvert_match_m = match_m
        st.culvert_burn_matched = burn_matched
        st.culvert_burn_guesses = burn_guesses
        st.user_culverts = user_rows
        # 3.191.0: RAISE_CREST (default off)
        if self.parameterDefinition("RAISE_CREST") is not None:
            st.raise_crest = self.parameterAsBool(parameters, "RAISE_CREST", context)
        for key, attr in (("CULVERT_XING_TAG", "culvert_xing_tag"),       # 3.138.0
                          ("CULVERT_XING_ADD", "culvert_xing_add"),
                          ("CULVERT_XING_MINOR_TAG", "culvert_xing_minor_tag"),
                          ("CULVERT_XING_MINOR_ADD", "culvert_xing_minor_add"),
                          ("CULVERT_XING_MODEL", "culvert_xing_model"),
                          ("CULVERT_CUT", "culvert_cut")):
            if self.parameterDefinition(key) is not None and parameters.get(key) is not None:
                setattr(st, attr, self.parameterAsBool(parameters, key, context))
        try:
            st.invert_tol_m = float(self.parameterAsDouble(parameters, "S_INVERT_TOL_FT", context)) * FT
        except Exception:                                        # noqa
            st.invert_tol_m = 3.0 * FT
        # DEM conditioning
        ed = condmod.Edits()
        src = self.parameterAsSource(parameters, "CHANNEL_LINES", context)
        if src is not None:
            a, b = tf(src)
            w = self.parameterAsDouble(parameters, "CH_WIDTH_FT", context) * FT
            d = self.parameterAsDouble(parameters, "CH_DEPTH_FT", context) * FT
            for i, (line, _at) in enumerate(qio.lines(src, a, b, center_xy, radius)):
                ed.channels.append(condmod.ChannelBurn(line, w, d, name="channel {}".format(i + 1)))
        src = self.parameterAsSource(parameters, "PONDS", context)
        if src is not None:
            a, b = tf(src)
            d = self.parameterAsDouble(parameters, "POND_DEPTH_FT", context) * FT
            for i, (poly, _at) in enumerate(qio.polygons(src, a, b, center_xy, radius)):
                ed.ponds.append(condmod.PondLower(poly, d, name="pond {}".format(i + 1)))
        src = self.parameterAsSource(parameters, "TAILWATER", context)
        if src is not None:
            a, b = tf(src)
            stage = self._opt(parameters, "TW_STAGE_FT", context)
            sfld = self._str(parameters, "TW_STAGE_FIELD", context)
            for i, (poly, at) in enumerate(qio.polygons(src, a, b, center_xy, radius,
                                                        fields=[sfld] if sfld else ())):
                v = qio.num(at.get(sfld)) if sfld else None
                v = v if v is not None else stage
                if v is None:
                    raise QgsProcessingException(
                        "Tailwater polygon {} has no stage: give the stage number or a stage "
                        "field".format(i + 1))
                ed.stages.append(condmod.TailwaterStage(poly, v * FT, None,
                                                        "tailwater {}".format(i + 1)))
        # v3.4.0: buildings as obstructions (polygon footprints only)
        if self.parameterDefinition("BUILDINGS") is not None:
            mode = condmod.BUILDINGS_MODES[min(len(condmod.BUILDINGS_MODES) - 1,
                                               self.parameterAsEnum(parameters, "BUILDINGS",
                                                                    context))]
            if mode != condmod.BUILDINGS_NONE:
                if footprints:
                    ed.buildings = condmod.building_edits(
                        footprints, mode,
                        self.parameterAsDouble(parameters, "BUILDING_RAISE_FT", context),
                        self.parameterAsDouble(parameters, "BUILDING_N", context))
                    notes.append(condmod.describe_buildings(ed))
                else:
                    notes.append("Buildings: '{}' was chosen but the structures layer has no "
                                 "polygon footprints (points cannot be used for this); the "
                                 "model keeps bare terrain.".format(condmod.BUILDINGS_LABELS[mode]))
        st.edits = None if ed.empty() else ed
        st.breach_xy = None
        st.midcrest_line = None
        st.dam_point_lines = None
        self._crest_refused = None
        src = self.parameterAsSource(parameters, "CREST_LINE", context)
        if src is not None:
            a, b = tf(src)
            # Pick this dam's crest line by its DWR structure id when the layer carries one
            # (else the nearest line within CREST_SNAP_M), so the breach is never placed on a
            # neighbouring dam's line that merely happens to be closer in the search box.
            id_field = dwr_lines.id_field_of(qio.field_names(src)) or next(
                (n for n in qio.field_names(src) if n.lower() == "structure"), "")
            ids = getattr(self, "_crest_ids", None) or set()
            self._crest_ids = None
            clines = qio.lines(src, a, b, center_xy, radius,
                               fields=[id_field] if id_field else ())
            crest, _dist, how = _pick_crest_line(clines, center_xy, ids, id_field)
            if crest is None and how.startswith(CREST_REFUSED.split("{")[0]):
                # 3.20.13: the run warns (workflow), saying what placed the dam instead
                self._crest_refused = how
            # 3.20.11: the other dams' crest lines, so the dam point check never moves this dam
            # onto one of them (3.20.13 review: never this dam's own line, even when refused)
            own = [ln for ln, _at in _own_crest_lines(clines, ids, id_field)]
            st.dam_point_lines = [[(float(p[0]), float(p[1])) for p in np.asarray(ln)]
                                  for ln, _at in clines
                                  if ln is not crest and not any(ln is o for o in own)] or None
            if crest is not None:
                # 3.12.5: the line also places the dam point at mid-crest (workflow.place_midcrest)
                st.midcrest_line = [(float(p[0]), float(p[1])) for p in np.asarray(crest)]
            has_pos = parameters.get("BREACH_POSITION") not in (None, "")
            frac = self.parameterAsDouble(parameters, "BREACH_POSITION", context) if has_pos else None
            if crest is not None and has_pos:
                st.breach_xy = _point_along_line(crest, frac)
                notes.append("Breach starts at {:.0f}% along the crest line ({}).".format(
                    100 * frac, how))
            elif clines and has_pos:
                notes.append("Breach position along the crest was not used: {}.".format(how))
        src = self.parameterAsSource(parameters, "REFINE_LINES", context)
        st.refine_lines = []
        if src is not None:
            a, b = tf(src)
            st.refine_lines = [x[0] for x in qio.lines(src, a, b, center_xy, radius)]
        src = self.parameterAsSource(parameters, "GAUGE_POINTS", context)
        st.gauges = []
        if src is not None:
            gname = self._str(parameters, "G_NAME", context)
            a, b = tf(src)
            xy, ids = qio.points(src, a, b, center_xy, radius, id_field=gname or None)
            st.gauges = [{"name": ids[i] if gname else "gauge {}".format(i + 1),
                          "xy": (float(xy[i][0]), float(xy[i][1]))} for i in range(len(xy))]
        if st.structures:
            notes.append("{} culvert/bridge/notch structure(s) read".format(len(st.structures)))
        return notes

    def load(self, context, path, name):
        if path and os.path.exists(path):
            context.addLayerToLoadOnCompletion(
                path, QgsProcessingContext.LayerDetails(name, context.project(), name))
            try:                 # 3.168.0: the suite's depth / velocity / arrival styles, not grey
                from . import suite_styles
                suite_styles.attach(context, path, path_hint=path)
            except Exception:                                     # noqa: BLE001 - a look only
                pass

    def point_info(self, pt, crs, work, dam_xy, context):
        """{"lon", "lat", "x", "y", "crs"} of the dam point for dam.json. x / y / crs are left
        out when the record keeps its point in another CRS (they would not compare)."""
        info = {}
        try:
            geo = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"),
                                         context.transformContext()).transform(QgsPointXY(pt))
            if -180.0 <= geo.x() <= 180.0 and -90.0 <= geo.y() <= 90.0:
                info.update({"lon": round(geo.x(), 7), "lat": round(geo.y(), 7)})
        except Exception:
            pass
        rec = getattr(self, "_dam_rec", None)
        wid = work.authid() if work is not None else ""
        if wid and (rec is None or not rec.get("crs") or str(rec.get("crs")) == wid):
            info.update({"x": round(float(dam_xy[0]), 2), "y": round(float(dam_xy[1]), 2),
                         "crs": wid})
        return info

    def load_results(self, context, res, dam_id):
        names = {"depth": "Depth (Max)", "velocity": "Velocity (Max)",
                 "arrival": "Arrival Time", "wse": "WSE (Max)",
                 "dv": "D x V (Max)"}
        for k, p in res.final.items():
            self.load(context, p, "{} {}".format(dam_id, names.get(k, k)))
        if res.increment.get("depth"):
            self.load(context, res.increment["depth"], "{} Incremental Depth (Max)".format(dam_id))
        for k in ("depth_polygons", "arrival_zones"):
            self.load(context, res.vectors.get(k), "{} {}".format(dam_id, k.replace("_", " ")))


HecRasTierError = workflow.HecRasStageError      # 3.10.66: shared with the CLI
hecras_tier_stage = workflow.run_hecras_stage


def _hecras_batch_limit_text():
    """audit R6: the wall-clock limit an unattended HEC-RAS stage gets, for the batch log."""
    try:
        from .core import hecras_engine as HE
        return HE.limit_text(HE.timeout_setting(None, HE.BATCH_TIMEOUT_S)[0])
    except Exception:                                            # noqa - a log line only
        return "12 h"
hecras_done = workflow.hecras_done


class RunDamAlgorithm(_Base):
    # 3.10.23: a flagged structure (damsuite/structure_flags.py) is refused unless allowed
    FLAG_GATE = True

    def name(self):
        return "rundam"

    def displayName(self):
        return "Run breach model for one dam"

    def shortHelpString(self):
        return ("What to fill in for an everyday run: the Dam ID, the dam point (or let the dam "
                "folder's dam.json give it), the DEM and the Dams folder. Keep the rest. The flood "
                "engine is Boann, fast (ACC) on 4 m cells, on a Mac's GPU, an Intel Arc on Windows or "
                "every CPU core; nothing else needs installing. Tick 'Final run (EAP)' for an EAP map or "
                "a class you sign. With no dam line given, the DWR dam line comes from the "
                "offline pack (3.168.0).\n\n"
                "Dam breach flood for one dam per the North Dakota Dam Safety Standards Policy "
                "(REG_05.2026, Section 5.1). Sunny day: starting at the top of dam or the PMF "
                "maximum level if lower, no inflow. Flood: the PMF inflow is routed through the "
                "reservoir with and without the breach and the flood is modelled both ways, "
                "giving the incremental depth and WSE rise (Section 6.4). The breach comes "
                "from Froehlich (2008 or 1995), MacDonald & Langridge-Monopolis, Von Thun & "
                "Gillette, TR-60 or your CSV. The flood engine (Boann unless you pick LISFLOOD-FP) "
                "runs on the DEM and the domain grows "
                "until the flood no longer leaves it deeper than the tolerance, or until no "
                "structure, road or rail lies in its path if you give those layers; ANUGA "
                "can then re-run it on a mesh refined near the dam.\n\n"
                "Models = 'LISFLOOD-FP then HEC-RAS 2D' (optional, off by default): after "
                "LISFLOOD-FP, the run is built as a HEC-RAS 6.6 2D model (breach hydrograph at "
                "the inflow point, culverts and bridges as SA/2D connections, subgrid terrain "
                "from the DEM), run, and its maxima replace the final rasters (same names, "
                "grid and units). Linux only for now: Windows HEC-RAS 6.6 in a Wine prefix "
                "(NDBREACH_HECRAS_WINEPREFIX) with the RasMapperLib drivers, the official "
                "Linux RasUnsteady (NDBREACH_HECRAS_LINUX_DIR) and h5py; HEC's Terms and "
                "Conditions must be accepted by the user (NDBREACH_HECRAS_TCU_HOOK). See "
                "tools/hecras_wine/README.md. Results are preliminary until compared with "
                "LISFLOOD-FP / ANUGA for the dam.\n\n"
                "Results go to <Dams folder>/<Dam ID>/ as 'Depth (Max).tif' (ft), "
                "'Velocity (Max).tif' (ft/s), 'Arrival Time.tif' (hours after breach "
                "initiation) and 'WSE (Max).tif' (ft), ready for the ND hazard classification, "
                "with 'Baseline \u2026' and 'Incremental \u2026' rasters for the flood scenario, flood "
                "polygons, arrival zones, a GeoPackage and an EAP inundation map preview (the "
                "EAP map is ND Dam Hazard's map book; see 'EAP map'). The run report "
                "(Markdown, JSON and HTML) is in the _breach_model subfolder.\n\n"
                "dam.json (v3.2.0): a height, storage, surface area, top of dam, name, NID ID "
                "or dam point left empty is taken from <Dams folder>/<Dam ID>/dam.json (the "
                "log says which, set by which tool and when); after the run the values used "
                "are written there (tool 'ndbreach') with a 'modelled' status. Another tool's "
                "value is never overwritten: a difference is listed as a warning in the run "
                "report with both values.\n\n"
                "Class-stop rule (advanced, off by default): an edge the flood leaves deeper "
                "than the tolerance is accepted when the breach flood's depth (or its rise "
                "over the no-breach baseline) stays below the threshold along the flow path "
                "near it, as ND Dam Hazard's termination point, and no receptor lies beyond "
                "it; each decision is in the run report.\n\n"
                "v3.4.0 (both off by default, engineer's screening values): 'Near-dam refine' "
                "re-runs the first stretch below the breach on a fine grid with LISFLOOD-FP's "
                "FV1 solver when a structure, road, rail or crossing lies within the flagged "
                "distance and the final rasters come from the ACC run (its velocities there are "
                "unreliable), and merges the fine results in as the nested tool does; the run "
                "report, manifest and log say what was done. 'Buildings' raises the DEM or "
                "sets Manning's n inside polygon footprints of the structures layer (points "
                "cannot be used). Neither has been run against a real LISFLOOD-FP or in a real "
                "QGIS.\n\n"
                "Flagged structures (v3.10.23): a record the suite lists as not a dam to breach "
                "(damsuite/structure_flags.py, e.g. DWR-3161 / ND00597, a road fill over "
                "backwater, hazard Low from the DWR record) is refused with the reason; 'Run a "
                "flagged structure anyway' (advanced) or ALLOW_FLAGGED_STRUCTURE=1 runs it, for "
                "information only, and the log and run report say so.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterString("DAM_ID", "Dam ID (names the dam folder, e.g. DWR-2801)"))
        self._text("DAM_NAME", "Dam name (for the map title; empty = from dam.json)",
                   optional=True)
        self._text("NID_ID", "NID ID, when it differs from the dam ID (empty = from dam.json)",
                   optional=True, advanced=True)
        self.addParameter(QgsProcessingParameterPoint(
            "DAM_POINT", "Dam (point on the crest; empty = from the dam folder's dam.json)",
            optional=True))
        self.addParameter(QgsProcessingParameterFeatureSource(
            "DAM_LINES", "DWR dam lines (crest; used instead of the inventory point)",
            [SOURCE_LINE], optional=True))
        self._text("STRUCTURE_ID", "DWR structure id for the dam line (empty = the DWR number in the Dam ID or dam.json, else the NID looked up in the DWR dams)",
                   optional=True)
        self._num("HEIGHT_FT", "Dam height (ft; empty = from dam.json)", optional=True,
                  minimum=0.1)
        self._num("STORAGE_ACFT", "Storage at the top of dam (ac-ft; empty = from dam.json)",
                  optional=True, minimum=0.01)
        self._num("TOP_FT", "Top of dam elevation ({}; empty = from dam.json, else "
                  "the highest DEM point within 30 m)".format(ELEV_NOTE), optional=True)
        self._num("AREA_AC", "Surface area at the top of dam (ac; empty = from dam.json)",
                  optional=True, minimum=0)
        self._num("PMF_FT", "Maximum reservoir level in the PMF (ft; used if lower than the "
                  "top of dam)", optional=True)
        self._num("BOTTOM_FT", "Breach bottom elevation (ft; empty = top of dam - height)",
                  optional=True)
        self.add_datum_param()
        self.addParameter(QgsProcessingParameterPoint(
            "INFLOW_POINT", "Breach inflow point below the dam (empty = found from the DEM)",
            optional=True))
        self.add_breach_params(per_dam=True)
        self.add_scenario_params(per_dam=True)
        self.add_feature_params()
        self.add_model_params()
        self._bool("ALLOW_FLAGGED_STRUCTURE", "Run a flagged structure anyway (information only)",
                   False, advanced=True,
                   help="E.g. a road fill over backwater (docs/Flagged_structures.md); the results "
                   "are for information only and the hazard of record stays.")
        self.addOutput(QgsProcessingOutputRasterLayer("DEPTH", "Depth (Max)"))
        self.addOutput(QgsProcessingOutputRasterLayer("VELOCITY", "Velocity (Max)"))
        self.addOutput(QgsProcessingOutputRasterLayer("ARRIVAL", "Arrival Time"))
        self.addOutput(QgsProcessingOutputRasterLayer("WSE", "WSE (Max)"))
        self.addOutput(QgsProcessingOutputFile("REPORT", "Run report"))
        self.addOutput(QgsProcessingOutputFile("REPORT_HTML", "Run report (HTML)"))
        self.addOutput(QgsProcessingOutputFile("EAP_MAP", "EAP inundation map"))
        self.addOutput(QgsProcessingOutputFolder("FOLDER", "Dam folder"))

    def dam_folder(self, parameters, context, dam_id):
        parent = self._fileparam(parameters, "DAMS_FOLDER", context) \
            if self.parameterDefinition("DAMS_FOLDER") is not None else ""
        parent = _dams_parent(parent)
        return os.path.join(parent, _safe_name(dam_id)) if parent else ""

    def dam_from_params(self, parameters, context):
        """The dam from the parameters; v3.2.0: an empty height, storage, surface area, top of
        dam, name or NID ID is taken from <Dams folder>/<Dam ID>/dam.json (logged). Leaves
        self._dam_rec (the record or None) and self._rec_info (for st.dam_record)."""
        o = lambda n: self._opt(parameters, n, context)
        dam_id = self.parameterAsString(parameters, "DAM_ID", context).strip()
        if not dam_id:
            raise QgsProcessingException("Dam ID is required")
        rec, problem = damjson.load(self.dam_folder(parameters, context, dam_id))
        vals = {"HEIGHT_FT": o("HEIGHT_FT"), "STORAGE_ACFT": o("STORAGE_ACFT"),
                "AREA_AC": o("AREA_AC"), "TOP_FT": o("TOP_FT"),
                "DAM_NAME": self._str(parameters, "DAM_NAME", context) or None,
                "NID_ID": (self._str(parameters, "NID_ID", context) or None)
                if self.parameterDefinition("NID_ID") is not None else None}
        vals, notes, used = damjson.fill(vals, rec)
        flag_note = self.flag_gate(parameters, context, dam_id, vals.get("NID_ID"), rec)
        if flag_note:
            notes.insert(0, flag_note)
        crest_len = o("CREST_LENGTH")
        if crest_len in (None, "") and rec is not None and rec.get("dam_length_ft"):
            crest_len = rec.get("dam_length_ft")
            notes.append("Crest length (ft) from dam.json ({}): {}".format(
                damjson.source_text(rec, "dam_length_ft"), crest_len))
        if problem:
            notes.insert(0, problem)
        stated, dnote = vdrun.stated_from_record(rec)        # 3.12.0
        if dnote:
            notes.append(dnote)
        top_source = "record" if "TOP_FT" in used else "parameter"
        if vals.get("TOP_FT") is None:
            inv = self._inventory_top(parameters, context, dam_id, vals.get("NID_ID"), rec)
            if inv is not None:
                vals["TOP_FT"] = inv["crest_ft"]
                top_source = "inventory"
                if not stated and inv.get("vertical_datum"):
                    stated = inv["vertical_datum"]
                notes.append(
                    "Top of dam from the DWR inventory (structure {}, {}): {:.2f} ft {}; "
                    "converted to NAVD88 below when not NAVD88.".format(
                        inv["structure_id"], inv["field"], inv["crest_ft"],
                        inv.get("vertical_datum") or "(datum not stated)"))
        self._dam_rec = rec
        self._rec_info = {"read": notes, "nid_id": vals.get("NID_ID"),
                          "top_source": top_source, "elev_datum_stated": stated}
        for key, label in (("HEIGHT_FT", "Dam height"), ("STORAGE_ACFT", "Storage at the top "
                                                                         "of dam")):
            if vals.get(key) is None:
                raise QgsProcessingException(
                    "{} is required: give it, or record it in the dam folder's dam.json "
                    "({}).".format(label, "none found" if rec is None else
                                   "it has no value for it"))
        return brmod.DamData(
            dam_id=dam_id, dam_height_ft=vals["HEIGHT_FT"], storage_top_acft=vals["STORAGE_ACFT"],
            top_of_dam_ft=vals["TOP_FT"], surface_area_top_ac=vals["AREA_AC"],
            pmf_max_wse_ft=o("PMF_FT"), breach_bottom_ft=o("BOTTOM_FT"),
            crest_width_ft=o("CREST_WIDTH"), us_slope_h=o("US_SLOPE"), ds_slope_h=o("DS_SLOPE"),
            valley_width_ft=o("VALLEY_WIDTH"), crest_length_ft=crest_len,
            name=vals.get("DAM_NAME") or "")


    def _inventory_top(self, parameters, context, dam_id, nid_id=None, rec=None):
        """3.192.0: the DWR inventory crest of the dam (dwr_lines.inventory_crest: a crest
        field, else max_pool_elev, with its vertical_datum) for a blank top of dam - the value
        the wizard fills - so the Runner tool no longer takes the highest DEM point near the
        dam point. None without a DWR dams file or a record for the dam. Never raises."""
        try:
            sid = (self._str(parameters, "STRUCTURE_ID", context)
                   if self.parameterDefinition("STRUCTURE_ID") is not None else "")
            attrs = {}
            if sid:
                attrs["structure_id"] = sid
            if nid_id:
                attrs["nid_id"] = nid_id
            path = dwr_lines.dams_source() if not dwr_lines.env_off() else ""

            def nid(v):
                found = dwr_lines.nid_lookup_for(path)
                return found(v) if found else ""
            ids = dwr_lines.structure_ids(dam_id, attrs, rec, nid_lookup=nid)
            return dwr_lines.inventory_crest(ids, path) if path else None
        except Exception:                                     # noqa: BLE001 - never fail a run
            return None

    def flag_gate(self, parameters, context, dam_id, nid_id=None, rec=None):
        """3.10.23: a flagged structure (damsuite/structure_flags.py: e.g. DWR-3161, a road fill
        over backwater, hazard Low from the DWR record) is not a dam to breach. Refused with
        the reason unless ALLOW_FLAGGED_STRUCTURE (parameter) or ALLOW_FLAGGED_STRUCTURE=1
        (environment); allowed, the note returned goes to the log and the run report."""
        sid = self._str(parameters, "STRUCTURE_ID", context) \
            if self.parameterDefinition("STRUCTURE_ID") is not None else ""
        ids = [dam_id, nid_id, sid]
        if rec is not None:
            ids += [rec.get("dam_id"), rec.get("nid_id")]
        entry = None
        for i, v in enumerate(ids):
            entry = sflags.lookup(structure_id=v) if i == 2 else sflags.lookup(v)
            if entry:
                break
        if not entry:
            return ""
        opt = (self.parameterDefinition("ALLOW_FLAGGED_STRUCTURE") is not None and
               self.parameterAsBool(parameters, "ALLOW_FLAGGED_STRUCTURE", context))
        if not self.FLAG_GATE:
            return "Flagged structure: " + sflags.note(entry) + " (" + sflags.short_ref(entry) + ")"
        if not sflags.allowed(opt):
            raise QgsProcessingException(sflags.refusal(
                entry, "breach run", dam_id, "'Run a flagged structure anyway' "
                "(ALLOW_FLAGGED_STRUCTURE) or the environment variable {}=1".format(
                    sflags.ENV_ALLOW)))
        return sflags.overridden_text(entry, dam_id)

    def _dwr_dam_line(self, dam, parameters, context, work, dam_xy, log):
        """3.168.0: the dam line of a one-dam run, found the way the batch finds it
        (core/dwr_lines: resolve, find, find_in_lines). From the DAM_LINES layer when one is
        given, else from the offline pack's DWR dam lines (not when a CREST_LINE is given or
        NDBREACH_DWR_LINES is off). The line is the one of the dam's structure id (STRUCTURE_ID,
        the DWR number of the Dam ID or dam.json, or the NID looked up in the DWR dams); a dam
        with no line of its own gets none, never a neighbour's. A line is used only when it
        passes the guard (its nearest point within NEAR_M of the dam point, its centre within
        CENTRE_M); parts that meet are one line. Returns the new dam point (the line's length
        midpoint; dam.crest_line_xy is set) or None; dam._dam_line_info is the record
        (run_report.json: dam_line). Never raises for a missing or unreadable pack."""
        layer = index = to_work = None
        why = ""
        tctx = context.transformContext()
        if self.parameterDefinition("DAM_LINES") is not None and parameters.get("DAM_LINES"):
            lay = self.parameterAsSource(parameters, "DAM_LINES", context)
            if lay is None:
                return None
            try:
                fid = dwr_lines.id_field_of(qio.field_names(lay))
                to_lay = QgsCoordinateTransform(lay.sourceCrs(), work, tctx)
                to_src = QgsCoordinateTransform(work, lay.sourceCrs(), tctx)
                layer = (qio.lines(lay, to_lay, to_src, dam_xy, dwr_lines.LAYER_RADIUS_M,
                                   fields=[fid] if fid else ()), fid)
            except Exception as e:                            # noqa: BLE001 - never fail the run
                dwr_lines.not_used(dam, "DWR dam lines layer not read ({}: {})".format(
                    type(e).__name__, e))
                log("DWR dam lines: not used ({}).".format(dam._dam_line_info["why"]))
                return None
        else:
            if self.parameterDefinition("CREST_LINE") is not None and parameters.get("CREST_LINE"):
                dwr_lines.not_used(dam, "a crest line (CREST_LINE) is given")
                return None
            if dwr_lines.env_off():
                dwr_lines.not_used(dam, "off ({})".format(dwr_lines.ENV))
                log("DWR dam lines: not used ({}).".format(dam._dam_line_info["why"]))
                return None
            index, path, label = dwr_lines.open_lines()                    # never raises
            if index is not None:
                crs = QgsCoordinateReferenceSystem(index.crs) if index.crs else None
                if crs is None or not crs.isValid():
                    index, label = None, dwr_lines.unknown_crs_text(path, index.crs)
            if index is None:
                dwr_lines.not_used(dam, label)
                log("DWR dam lines: not used ({}).".format(label))
                return None
            ct = QgsCoordinateTransform(crs, work, tctx)

            def to_work(pts, ct=ct):
                out = []
                for x, y in pts:
                    q = ct.transform(QgsPointXY(float(x), float(y)))
                    out.append((q.x(), q.y()))
                return out
            why = label
        sid = (self._str(parameters, "STRUCTURE_ID", context)
               if self.parameterDefinition("STRUCTURE_ID") else "")

        def nid(v):
            found = dwr_lines.nid_lookup_for(dwr_lines.dams_source())
            return found(v) if found else ""
        nid_id = (self._str(parameters, "NID_ID", context)
                  if self.parameterDefinition("NID_ID") is not None else "")
        attrs = {}
        if sid:
            attrs["structure_id"] = sid
        if nid_id:
            attrs["nid_id"] = nid_id
        ids = dwr_lines.structure_ids(dam.dam_id, attrs, getattr(self, "_dam_rec", None),
                                      nid_lookup=nid)
        new, info, warn = dwr_lines.resolve(dam, dam_xy, ids, index, to_work, layer, why)
        if info and info.get("used"):
            log("Dam line: " + info.get("text", ""))
            return new
        if warn:
            log(warn)
        elif info and info.get("why"):
            log("DWR dam lines: not used ({}).".format(info["why"]))
        return None

    def dam_point(self, parameters, context, crs):
        """The dam point in `crs`: the parameter, else dam.json's point (v3.2.0)."""
        if parameters.get("DAM_POINT"):
            return self.parameterAsPoint(parameters, "DAM_POINT", context, crs)
        got, note = damjson.point_from_record(getattr(self, "_dam_rec", None))
        if got is None:
            raise QgsProcessingException("Give the dam point (on the crest): it is empty and "
                                         "the dam folder's dam.json has no location.")
        _kind, x, y, rcrs = got
        tf = QgsCoordinateTransform(QgsCoordinateReferenceSystem(rcrs), crs,
                                    context.transformContext())
        self.__dict__.setdefault("_rec_info", {}).setdefault("read", []).append(note)
        return tf.transform(QgsPointXY(x, y))

    def prepare(self, parameters, context, feedback):
        """(dam, st, src, writer, dam_xy, inflow_xy, folder) for one dam."""
        dam = self.dam_from_params(parameters, context)
        st = self.run_settings(parameters, context, feedback=feedback)
        dem = self.parameterAsRasterLayer(parameters, "DEM", context)
        pt = self.dam_point(parameters, context, dem.crs())
        src, writer, to_work, work = self.gis(parameters, context, dem.crs(), pt)
        dam_xy = to_work.transform(QgsPointXY(pt))
        # 3.12.5: the point as given, before the snap to the dam line and the mid-crest move
        # (workflow.place_midcrest records it and the move)
        dam._point_original = (dam_xy.x(), dam_xy.y())
        snapped = self._dwr_dam_line(dam, parameters, context, work, (dam_xy.x(), dam_xy.y()),
                                     feedback.pushInfo)
        if snapped is not None:
            dam_xy = QgsPointXY(snapped[0], snapped[1])
            # 3.191.0: only say "raised" when RAISE_CREST is on (Nick crest fix: the line is
            # still used for mid-crest / toe inflow with raise off; the old wording made a
            # raise-off run look like it would burn the dam line to the inventory crest).
            nvert = len(getattr(dam, "crest_line_xy", ()) or ())
            if getattr(st, "raise_crest", False):
                feedback.pushInfo(
                    "Dam line will be raised to the inventory crest ({} vertices).".format(nvert))
            else:
                feedback.pushInfo(
                    "Dam line used for mid-crest and toe inflow ({} vertices); "
                    "crest raise is off (RAISE_CREST).".format(nvert))
        info = self.__dict__.setdefault("_rec_info", {})
        info["point"] = self.point_info(pt, dem.crs(), work, (dam_xy.x(), dam_xy.y()), context)
        for n in info.get("read") or []:
            feedback.pushInfo(n)
        inflow = None
        if parameters.get("INFLOW_POINT"):
            ip = self.parameterAsPoint(parameters, "INFLOW_POINT", context, dem.crs())
            q = to_work.transform(QgsPointXY(ip))
            inflow = (q.x(), q.y())
        folder = os.path.join(_dams_parent(self.parameterAsFile(parameters, "DAMS_FOLDER",
                                                                  context)),
                              _safe_name(dam.dam_id))
        feedback.pushInfo("Model CRS {}; DEM elevations in {}".format(work.authid(), src.z_note))
        self._crest_ids = _dwr_ids(dam.dam_id, getattr(self, "_dam_rec", None))
        # v3.13.0 (PierreD): the toe band's downstream slope from the DWR record when DS_SLOPE is empty
        n = dwr_slope.apply_to_dam(dam, folder, getattr(self, "_dam_rec", None))
        if n:
            feedback.pushInfo(n)
        for n in self.apply_features(st, parameters, context, work, (dam_xy.x(), dam_xy.y())):
            feedback.pushInfo(n)
        if getattr(self, "_crest_refused", None):                     # 3.20.13
            dam._crest_line_refused = self._crest_refused
        try:
            if st.scenario in workflow.FLOOD_SCENARIOS:
                st.flood = self.flood_inputs(parameters, context, dam,
                                             nd_data.dam_input_files(folder))
            else:                                            # 3.19.0: sunny-day starting pool
                self.start_pool(parameters, context, dam, dam.top_of_dam_ft,
                                log=feedback.pushInfo)
        except brmod.BreachInputError as e:
            raise QgsProcessingException(str(e))
        xy = (dam_xy.x(), dam_xy.y()) if hasattr(dam_xy, "x") else dam_xy
        self.apply_datum(dam, st, info, feedback)
        return dam, st, src, writer, xy, inflow, folder

    def apply_datum(self, dam, st, info, feedback):
        """3.12.0: the dam elevations to NAVD88 (core/vdatum_run.py) before the DEM checks
        and the DEM top-of-dam fill: once per run (run_dam does not convert them again)."""
        st.elev_datum_stated = (info or {}).get("elev_datum_stated") or ""
        pt = (info or {}).get("point") or {}
        rec = vdrun.apply(dam, st, pt.get("lon"), pt.get("lat"),
                          top_is_dem=dam.top_of_dam_ft is None, log=feedback.pushInfo)
        warn = getattr(feedback, "pushWarning", None) or feedback.pushInfo
        for w in rec.get("warnings") or []:
            warn("Elevation datum: " + w)
        return rec

    def processAlgorithm(self, parameters, context, feedback):
        dam, st, src, writer, dam_xy, inflow, folder = self.prepare(parameters, context,
                                                                    feedback)
        from .core import solve_gate as sg
        dem = self.parameterAsRasterLayer(parameters, "DEM", context)
        dem_path = (dem.source() or "").split("|")[0]
        gate = []
        pt = self.dam_point(parameters, context, dem.crs())
        if dem_path and os.path.isfile(dem_path):
            gate.append(sg.dem_covers_files([dem_path], (pt.x(), pt.y())))
        else:
            gate.append(sg.check("fail", "DEM covers the dam", "no DEM file",
                                 "Choose the terrain raster."))
        try:
            if dam.top_of_dam_ft is None:
                # the solve fills this from the DEM, but the hydrograph check
                # runs first and used to stop the run before that fill
                local = src.read((dam_xy[0] - 40, dam_xy[1] - 40,
                                  dam_xy[0] + 40, dam_xy[1] + 40), 10.0)
                zz = local.masked()
                xx, yy = np.meshgrid(local.x_centers(), local.y_centers())
                sel = (np.hypot(xx - dam_xy[0], yy - dam_xy[1]) <= 30.0) & np.isfinite(zz)
                if sel.any():
                    dam.top_of_dam_ft = float(np.nanmax(zz[sel])) / FT
                    # 3.20.11: a DEM fill, not a top given (the dam point check still runs)
                    dam._top_from_dem = True
                    feedback.pushInfo(
                        "Top of dam not given: {:.1f} ft, the highest DEM point within "
                        "30 m of the dam point.".format(dam.top_of_dam_ft))
                    # 3.20.11 (review 2026-11-17): the dam point check before this fill
                    # decides the solve gate; a move gives the mid-crest top of the
                    # embankment found (run_dam reuses the result)
                    rec = workflow.precheck_dam_point(
                        dam, st, dam_xy, inflow, src, out_folder=folder,
                        crs=getattr(writer, "work_srs", None), log=feedback.pushInfo)
                    if rec is not None and rec.get("outcome") == "moved":
                        feedback.pushInfo(
                            "Dam point check: moved to the embankment found; top of dam "
                            "{:.1f} ft at its mid-crest.".format(dam.top_of_dam_ft))
            if st.scenario in workflow.FLOOD_SCENARIOS:
                hy, _nb, _fr = workflow._flood_hydrographs(dam, st, [])
            else:
                hy = brmod.make_hydrograph(dam, st.breach_method, st.overrides,
                                           st.user_hydrograph)
            if hy is None:
                stats = sg.check("fail", "Hydrograph", "the flood does not cause a breach",
                                 "Check the inflow and the failure trigger.")
            else:
                stats = sg.hydro_stats(list(hy.t_s), list(hy.q_cms))
            feedback.pushInfo("{} hydrograph: {}".format(dam.dam_id, stats["detail"]))
            if stats["status"] == "fail":
                gate.append(stats)
        except brmod.BreachInputError as e:
            gate.append(sg.check("fail", "Hydrograph", str(e),
                                 "Check storage, height, and the breach parameters."))
        if st.lisflood_exe:
            gate.append(sg.lisflood_smoke(st.lisflood_exe, os.path.join(folder, "_smoke")))
        cap = float(st.max_extent_mi) * 1609.344
        box = (dam_xy[0] - cap, dam_xy[1] - cap, dam_xy[0] + cap, dam_xy[1] + cap)
        pts = structure_points(getattr(st, "structures", None))
        if pts:
            gate.append(sg.structures_in_extent(pts, box))
        sg_flag = getattr(self, "_structure_gate", None)
        if sg_flag == "nocrs":
            gate.append(sg.check("fail", "Structures in the study extent",
                                 "the culvert layer has no CRS",
                                 "Set the layer CRS. This is a missing CRS, not an extent mismatch."))
        elif sg_flag == "outside":
            gate.append(sg.check(
                "fail", "Structures in the study extent",
                "culverts were supplied and none fall in the study extent "
                "(this is an extent mismatch, not a missing CRS)",
                "Use the culverts that cross this dam's flood path."))
        rg = getattr(self, "_receptor_gate", None)
        if rg == "nocrs":
            gate.append(sg.check("fail", "Structures in the study extent",
                                 "the structure layer has no CRS",
                                 "Set the layer CRS. This is a missing CRS, not an extent mismatch."))
        elif rg == "outside":
            gate.append(sg.check(
                "fail", "Structures in the study extent",
                "structure points were supplied and none fall in the study extent "
                "(this is an extent mismatch, not a missing CRS)",
                "Use the structures that fall in this dam's flood extent."))
        for item in gate:
            feedback.pushInfo("{} {}: {}".format(item["status"].upper(), item["title"], item["detail"]))
        try:
            sg.raise_on_fail(gate)
        except RuntimeError as e:
            raise QgsProcessingException(str(e))
        st.dam_record = dict(getattr(self, "_rec_info", None) or {})   # v3.2.0: dam.json
        if self.name() == "rundam":
            save_run_params(self, parameters, context, folder)          # 3.12.2
        fb = _Feedback(feedback)
        try:
            res = workflow.run_dam(dam, dam_xy, st, src, writer, folder, inflow,
                                   fb.progress, fb.log, fb.cancel)
        except Cancelled:
            raise QgsProcessingException("Cancelled")
        except (ModelError, brmod.BreachInputError) as e:
            raise QgsProcessingException(str(e))
        if st.tier == workflow.TIER_HECRAS:          # design #68; never for TIER 0 / 1
            feedback.pushWarning("Models = LISFLOOD-FP then HEC-RAS 2D: the final rasters come "
                                 "from HEC-RAS 2D; the LISFLOOD-FP ones are kept as "
                                 "'LISFLOOD-FP \u2026'.")
            # 3.20.11 (critique 7): the modelled point when the dam point check moved it
            dam_xy = workflow.hecras_dam_xy(res, dam_xy)
            try:                                     # audit M18: Cancel stops HEC-RAS too
                hecras_tier_stage(folder, res, writer, st, dam_xy, fb.log, cancel=fb.cancel)
            except Cancelled:
                raise QgsProcessingException("Cancelled")
            except HecRasTierError as e:
                raise QgsProcessingException(str(e))
        for w in res.warnings:
            feedback.pushWarning("Check: " + w)
        for k, v in res.summary.items():
            feedback.pushInfo("{}: {}".format(k, v))
        self.load_results(context, res, dam.dam_id)
        return {"DEPTH": res.final.get("depth"), "VELOCITY": res.final.get("velocity"),
                "ARRIVAL": res.final.get("arrival"), "WSE": res.final.get("wse"),
                "REPORT": res.report_md, "REPORT_HTML": res.report_html,
                "EAP_MAP": res.eap_map, "FOLDER": folder}


class SensitivityAlgorithm(RunDamAlgorithm):
    def name(self):
        return "sensitivity"

    def displayName(self):
        return "Sensitivity of the breach model for one dam"

    def shortHelpString(self):
        return ("Runs the base breach model and then variations of the breach width, formation "
                "time and Manning's n, and the other breach parameter methods, all on the same "
                "domain (LISFLOOD-FP only). Writes low / median / high depth envelope rasters, "
                "the fastest water and the earliest arrival over all cases, a per-case table, "
                "and says whether the spread changes what is flooded (with receptor layers) or "
                "the hazard class (with the ND hazard classification plugin installed).\n\n"
                "Everything is written to <Dam folder>/Sensitivity/, the base run's rasters and "
                "report to Sensitivity/Base. The flood results in the dam folder itself are not "
                "changed; to make those, use 'Run breach model for one dam'.\n\n"
                "It takes as many runs as there are cases, so use a coarser cell size for a "
                "first look.\n\n"
                "Cell-size convergence check (v3.4.0, on by default): the base case runs again "
                "at half the cell size on the same domain (or at the next coarser factor that "
                "fits the cell budget, and the report says so). The table gets the fit index F "
                "between the two depth rasters (on the coarse grid), the class of the Runner's "
                "own ND 5.2 preview for every run, the deepest and fastest water at the "
                "receptors, and 'class_stable_grid: yes/no'. The preview has no structure "
                "attributes and can over-classify; the official classification is ND DWR's. "
                "Nothing here has been run in a real QGIS or against a real LISFLOOD-FP.")

    def initAlgorithm(self, config=None):
        super().initAlgorithm(config)
        self._text("SENS_WIDTH", "Breach width factors", "0.7, 1.4")
        self._text("SENS_TIME", "Formation time factors", "0.5, 2")
        self._text("SENS_N", "Manning's n factors", "0.75, 1.3")
        # 3.14.6 (GUI check 2026-11-04): short labels, the detail in the help (1270-1400 px wide)
        self._bool("SENS_METHODS", "Also run the other parameter methods", True,
                   help="Also run the other parameter methods: Froehlich 2008 overtopping, "
                   "Froehlich 1995, MacDonald, Von Thun & Gillette, Xu & Zhang piping, TR-60.")
        self._bool("SENS_CELL", "Cell-size convergence check (half the cell size)", True,
                   help="Run the base case again at half the cell size on the same domain and "
                   "report the fit index between the two depth rasters and whether the Runner's "
                   "ND 5.2 preview class holds (class_stable_grid).")
        self._num("SENS_MAX_CELLS", "Cell-size check: most cells in the finer run (the budget; "
                  "when half the cell size needs more, the next coarser factor that fits is "
                  "run and the report says so; starting value {:,} is the engineer's)".format(
                      sensmod.DEFAULT_MAX_CELLS),
                  sensmod.DEFAULT_MAX_CELLS, minimum=1000, integer=True, advanced=True)
        self._num("SENS_MAX", "Most cases (0 = all)", 0, minimum=0, integer=True, advanced=True)
        self._bool("CLASSIFY", "Classify every case with the ND hazard classification plugin",
                   False, advanced=True)
        self._text("CLASS_ALG", "Classification algorithm ID (empty = ndhazard:classify)",
                   advanced=True)
        self._text("CLASS_MAP", "Classification parameters, JSON (see the README)",
                   advanced=True)
        self.addOutput(QgsProcessingOutputFile("SUMMARY", "Sensitivity_Summary.csv"))
        self.addOutput(QgsProcessingOutputFile("SENS_REPORT", "Sensitivity report (HTML)"))

    def processAlgorithm(self, parameters, context, feedback):
        dam, st, src, writer, dam_xy, inflow, folder = self.prepare(parameters, context,
                                                                    feedback)
        st.tier = workflow.TIER_LISFLOOD
        has_geom = bool(dam.crest_width_ft and dam.us_slope_h and dam.ds_slope_h)
        cases = sensmod.default_cases(
            st.breach_method, _floats(self._str(parameters, "SENS_WIDTH", context), ()),
            _floats(self._str(parameters, "SENS_TIME", context), ()),
            _floats(self._str(parameters, "SENS_N", context), ()),
            self.parameterAsBool(parameters, "SENS_METHODS", context), has_geom)
        classify = None
        if self.parameterAsBool(parameters, "CLASSIFY", context):
            try:
                classify = handoff.make_classifier(
                    self._str(parameters, "CLASS_ALG", context),
                    handoff.load_mapping(self._str(parameters, "CLASS_MAP", context)),
                    feedback)
            except handoff.HandoffError as e:
                feedback.reportError("Classification skipped: {}".format(e), fatalError=False)
        fb = _Feedback(feedback)
        try:
            out = sensmod.run_sensitivity(
                dam, dam_xy, st, src, writer, folder, inflow, cases, fb.progress, fb.log,
                fb.cancel, classify, int(self.parameterAsInt(parameters, "SENS_MAX", context))
                or None,
                cell_check=self.parameterAsBool(parameters, "SENS_CELL", context),
                max_cells=int(self.parameterAsInt(parameters, "SENS_MAX_CELLS", context))
                or sensmod.DEFAULT_MAX_CELLS)
        except Cancelled:
            raise QgsProcessingException("Cancelled")
        except (ModelError, brmod.BreachInputError) as e:
            raise QgsProcessingException(str(e))
        for w in out.warnings:
            feedback.pushWarning("Check: " + w)
        for f in out.flags:
            feedback.pushInfo(f)
        for n, p in out.envelope.items():
            self.load(context, p, "{} {}".format(dam.dam_id, n[:-4]))
        return {"SUMMARY": out.summary_csv, "SENS_REPORT": out.report_html, "FOLDER": folder,
                "REPORT": out.base.report_md if out.base else "",
                "REPORT_HTML": out.base.report_html if out.base else "", "DEPTH": "",
                "VELOCITY": "", "ARRIVAL": "", "WSE": "", "EAP_MAP": ""}


BATCH_FIELDS = ("Dam", "Folder", "Status", "Scenario", "Final_Model", "Peak_Breach_cfs",
                "Storage_At_Failure_acft", "Flooded_ac", "Max_Depth_ft", "Max_Velocity_fps",
                "Latest_Arrival_hr", "Receptors_Flooded", "Runs", "Domain_mi", "Minutes",
                "Warnings", "Message", "Structure_Flag", "Hazard_Of_Record",
                # v3.10.27 (#91): appended after 3.10.23's flag columns, so the columns above keep their places
                "Flooded_ge_0_1ft_ac", "Flooded_ge_1ft_ac", "Flooded_ge_2ft_ac",
                "Velocity_P95_fps", "Velocity_P99_fps", "Max_Velocity_Depth_ft",
                "Flooded_Masked_ac", "Flooded_ge_1ft_Masked_ac",
                # 3.20.11: appended, so the columns above keep their places
                "Dam_Point_Check",
                # 3.20.13: appended - the dam's DWR dam line (core/dwr_lines.py)
                "Dam_Line")


BATCH_SCENARIOS = [SCENARIOS[0][1], SCENARIOS[1][1],
                   "Per dam: flood if its folder has inputs/pmf_inflow.csv, else sunny day",
                   SCENARIOS[2][1]]            # 3.19.0, appended (indices 0-2 unchanged)
# 3.19.0: the batch has no per-dam elevation to state, so the choice is the rule or the field
BATCH_START_POOLS = [START_POOL_CHOICES[0],
                     (brmod.START_NORMAL, "Normal pool (the normal pool elevation field)")]
# 3.12.0: the source datum of the dam elevations (core/vdatum_run.py; damsuite/vdatum.py)
ELEV_DATUMS = (("auto", "Auto: as stated in dam.json / the inventory (NGVD29 when not stated, "
                        "with a warning; a local datum such as a 100 ft top is detected and "
                        "taken from the DEM)"),
               ("NAVD88", "NAVD88 (the DEM's datum): used as given"),
               ("NGVD29", "NGVD29: converted to NAVD88 with VERTCON at the dam"),
               ("local", "Local (use DEM): top of dam from the DEM, the other elevations kept "
                         "relative to it"))
ELEV_NOTE = "ft; converted NGVD29 -> NAVD88 unless stated as NAVD88"


BATCH_FIELD_KEYS = (("F_ID", "Dam ID field", False), ("F_NAME", "Dam name field", False),
                    ("F_HEIGHT", "Dam height field (ft)", True),
                    ("F_STORAGE", "Storage at the top of dam field (ac-ft)", True),
                    ("F_TOP", "Top of dam elevation field (ft)", True),
                    ("F_AREA", "Surface area field (ac)", True),
                    ("F_PMF", "PMF maximum reservoir level field (ft)", True),
                    ("F_BOTTOM", "Breach bottom elevation field (ft)", True),
                    ("F_CREST", "Crest width field (ft)", True),
                    ("F_US", "Upstream slope field (H)", True),
                    ("F_DS", "Downstream slope field (H)", True),
                    ("F_LENGTH", "Crest length field (ft)", True),
                    ("F_POOL", "Normal pool elevation field (ft), flood scenario", True),
                    ("F_DATUM", "Vertical datum field of the elevations (text, e.g. NGVD29 / "
                                "NAVD88; 3.12.0)", False))


# 3.10.23: the dams-layer fields that can carry an NID id or a DWR structure id
FLAG_NID_FIELDS = ("NIDID", "nidid", "nid_id", "NID_ID", "national_id", "national_i",
                   "FEDERAL_ID", "federal_id")
FLAG_SID_FIELDS = ("structure_id", "structure_", "STRUCTURE_ID", "STRUCTURE_",
                   "find_id", "finder_id", "FIND_ID", "FINDER_ID")


def batch_flag(dam_id, feat=None):
    """The structure_flags entry of a batch dam: its dam ID, else an NID / structure id field
    of its feature. None when not flagged."""
    e = sflags.lookup(dam_id)
    if e or feat is None:
        return e
    try:
        names = feat.fields().names()
    except Exception:                                     # noqa
        return None
    for f in FLAG_NID_FIELDS:
        if f in names:
            e = sflags.lookup(nid_id=feat[f])
            if e:
                return e
    for f in FLAG_SID_FIELDS:
        if f in names:
            e = sflags.lookup(structure_id=feat[f])
            if e:
                return e
    return None


def _feature_attrs(feat):
    """3.20.13: {field: value} of a feature (NULL as None)."""
    out = {}
    try:
        names = feat.fields().names()
    except Exception:                                     # noqa: BLE001
        return out
    for n in names:
        try:
            v = feat[n]
        except Exception:                                 # noqa: BLE001
            continue
        out[n] = None if v is None or (hasattr(v, "isNull") and v.isNull()) else v
    return out


WORKER_FILE_PROVIDERS = ("ogr", "gdal")


def worker_layer_source(v, context):
    """(text a qgis_process worker can open, '') or (None, why it cannot). 3.20.0."""
    src = getattr(v, "source", None)
    if src is not None and not callable(src):          # QgsProcessingFeatureSourceDefinition
        sv = getattr(src, "staticValue", None)
        v = sv() if callable(sv) else src
    lyr = v if callable(getattr(v, "source", None)) else None
    if lyr is None:
        text = str(v or "").strip()
        if not text:
            return "", ""
        try:
            from qgis.core import QgsProcessingUtils
            lyr = QgsProcessingUtils.mapLayerFromString(text, context, False)
        except Exception:                                         # noqa: BLE001
            lyr = None
        if lyr is None:
            return text, ""                              # a path: the worker opens it
    try:
        prov = str(lyr.providerType() or "")
    except Exception:                                             # noqa: BLE001
        prov = ""
    if prov == "memory":
        return None, "is a temporary layer: save it to a file first"
    if prov == "delimitedtext":
        return "delimitedtext://" + str(lyr.source()), ""
    if prov and prov not in WORKER_FILE_PROVIDERS:
        return None, "comes from '{}', and the workers need a file layer".format(prov)
    return str(lyr.source()), ""


def project_only_settings():
    """Suite settings this project overrides (a worker has no project, so it would use the
    computer's value instead)."""
    try:
        from .damsuite import suite_config as sc
        return sorted(k for k in getattr(sc, "ENV", {})
                      if k not in ("lisflood_exe", "anuga_python")      # handed over as values
                      and sc.source(k) == "project")
    except Exception:                                             # noqa: BLE001
        return []


def qgis_settings_dir():
    try:
        from qgis.core import QgsApplication
        return QgsApplication.qgisSettingsDirPath()
    except Exception:                                             # noqa: BLE001
        return ""


class BatchAlgorithm(_Base):
    # 3.19.0: the batch's START_POOL has two options (no elevation to state per dam)
    SHARED_OPTION_IDS = dict(_Base.SHARED_OPTION_IDS,
                             START_POOL=[c[0] for c in BATCH_START_POOLS])

    def name(self):
        return "batch"

    def displayName(self):
        return "Run breach models for a layer of dams (batch)"

    def shortHelpString(self):
        return ("Runs 'Run breach model for one dam' for every dam point in a layer (or the "
                "selected ones), taking the dam values from its fields. Fields you leave empty "
                "are matched by name (NID / ND inventory names such as NIDID, DAM_HEIGHT, "
                "MAX_STORAGE); the log lists what was matched. Each dam gets "
                "<Dams folder>/<Dam ID>/ with the rasters the ND hazard classification's batch "
                "tool looks for, and Batch_Breach_Runs.csv lists every dam. The table is "
                "written after each dam and keeps the rows of earlier batches: a dam run again "
                "replaces its row, and a dam skipped as already run is listed with the numbers "
                "of its run report. When the table is open in another program the log says so "
                "and the batch goes on.\n\n"
                "For the flood scenario put each dam's inputs in <Dams folder>/<Dam ID>/inputs/: "
                "pmf_inflow.csv, spillway_rating.csv (optional), baseline_outflow.csv and "
                "breach_hydrograph.csv (own-hydrograph method only). A dam that fails is "
                "reported and skipped. With Models = LISFLOOD-FP then HEC-RAS 2D every dam "
                "also gets the HEC-RAS 2D stage (_hecras/); a dam whose HEC-RAS run fails is "
                "listed as failed (its LISFLOOD-FP results stay in its folder) and the batch "
                "goes on. A flagged structure (docs/Flagged_structures.md, e.g. a "
                "road fill over backwater) is not run: Status 'flagged' with the reason, "
                "Structure_Flag and Hazard_Of_Record (ALLOW_FLAGGED_STRUCTURE=1 in the "
                "environment runs it anyway). With 'classify afterwards' the ND hazard batch "
                "classification is run on the dams folder and its result is merged into "
                "Batch_Breach_Runs.csv.\n\n"
                "'Dams run at the same time' above 1 runs that many dams side by side, each in "
                "its own qgis_process worker with an equal share of the cores (or your own "
                "Threads value each). One dam gains little from more threads, so this is "
                "what shortens a long batch. Each worker's log and one-row summary are kept "
                "in <Dams folder>/_batch_workers/. It needs qgis_process (set "
                "NDBREACH_QGIS_PROCESS to its full path if it is not found) and layers that "
                "are files; when workers cannot be used the log says why and the dams run "
                "one after another.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource("DAMS", "Dams (points)",
                                                              [SOURCE_POINT]))
        for key, desc, num in BATCH_FIELD_KEYS:
            self._field(key, desc + " (empty = match by name)", "DAMS", numeric=num,
                        optional=True)
        # 3.20.13 (PierreD 2026-11-17): each dam's DWR dam line, its point at the line's centre
        self._bool("USE_DWR_LINES", "Use each dam's DWR dam line (from the DWR dam lines "
                   "layer, else the offline pack) and put the dam point at its centre", True,
                   help="The dam's line is found by its DWR structure id (the structure id "
                   "field, a DWR-NNNN dam ID, dam.json, or its NID in the DWR dams) and used "
                   "as the dam line, exactly as DAM_LINES in the single-dam tool. A crest line "
                   "(CREST_LINE) wins; a line more than 500 m from the dam point (its centre "
                   "1000 m) or degenerate is not used, with a warning. A Use_DWR_Line field of "
                   "0 turns it off for one dam.")
        self.addParameter(QgsProcessingParameterFeatureSource(
            "DAM_LINES", "DWR dam lines (empty = the offline pack's DWR_dam_lines)",
            [SOURCE_LINE], optional=True))
        self._field("F_STRUCTURE", "DWR structure id field (empty = structure_id, a DWR-NNNN "
                    "dam ID, dam.json, or the NID in the DWR dams)", "DAMS", numeric=False,
                    optional=True, advanced=True)
        self.addParameter(QgsProcessingParameterEnum(
            "METHOD", "Breach (ND 5.1.1(d))", [m[1] for m in METHODS], defaultValue=0))
        self.addParameter(QgsProcessingParameterEnum(
            "SCENARIO", "Scenario", BATCH_SCENARIOS, defaultValue=0))
        self.addParameter(QgsProcessingParameterEnum(
            "START_POOL", "Sunny day: the pool when the breach starts",
            [c[1] for c in BATCH_START_POOLS], defaultValue=0))
        self._file("INFLOW_CSV", "Flood scenario: PMF inflow CSV for dams without their own "
                   "inputs/pmf_inflow.csv", "csv")
        self._file("SPILLWAY_CSV", "Flood scenario: spillway rating CSV for dams without their "
                   "own", "csv")
        self.addParameter(QgsProcessingParameterEnum(
            "TRIGGER", "Flood scenario: the dam fails", [t[1] for t in TRIGGERS],
            defaultValue=0))
        self._num("TRIGGER_VALUE", "Flood scenario: failure time (hr) or pool elevation (ft)",
                  optional=True)
        self._bool("BASELINE", "Flood scenario: also run without the breach", True)
        self.add_aux_params()
        self._text("INCR_FT", "Incremental depth thresholds (ft; starting values 1, 2, 3 are "
                   "the engineer's)", "1, 2, 3", advanced=True)
        self.add_datum_param()
        self.add_feature_params()
        self.add_model_params()
        self._bool("SKIP_DONE", "Skip dams whose folder already holds a finished run", True)
        self._num("WORKERS", "Dams run at the same time (1 = one after another; more = each "
                  "dam in its own worker process, the cores shared between them)", 1,
                  minimum=1, maximum=bworkers.MAX_WORKERS, integer=True)        # 3.20.0
        self._num("WORKER_TIMEOUT_MIN", "Workers: stop a dam's worker after this many minutes "
                  "(0 = no limit)", 0, minimum=0, advanced=True)
        self._text("ONLY_IDS", "Only these dam IDs (comma separated; empty = every dam; the "
                   "workers use it)", advanced=True)
        self._text("SUMMARY_FILE", "Write the summary to this CSV instead of "
                   "Batch_Breach_Runs.csv (the workers use it)", advanced=True)
        self._bool("CLASSIFY", "Classify afterwards with the ND hazard plugin's batch tool "
                   "and merge the result", False)
        self._text("CLASS_ALG", "Classification batch algorithm ID (empty = ndhazard:batch)",
                   advanced=True)
        self._text("CLASS_MAP", "Classification parameters, JSON (see the README)",
                   advanced=True)
        self.addOutput(QgsProcessingOutputFile("SUMMARY", "Batch_Breach_Runs.csv"))
        self.addOutput(QgsProcessingOutputString("COUNTS", "Counts"))
        self.addOutput(QgsProcessingOutputString("MODE", "How the dams were run"))

    def _mapping(self, parameters, context, src_layer, feedback):
        names = qio.field_names(src_layer)
        auto, how = nd_data.suggest_fields(names)
        fld, used = {}, []
        for key, _d, _n in BATCH_FIELD_KEYS:
            chosen = self._str(parameters, key, context)
            if chosen:
                fld[key] = chosen
            elif key in auto:
                fld[key] = auto[key]
                used.append(key)
            else:
                fld[key] = ""
        if used:
            feedback.pushInfo("Fields matched by name: " + "; ".join(
                "{} -> {}".format(k, fld[k]) for k in used))
        note = nd_data.normal_area_note(names, fld)              # 3.190.0
        if note:
            feedback.pushInfo(note)
        return fld

    # -- 3.20.0: several dams at the same time (core/batch_workers.py) ------------------
    WORKER_OWN = ("ONLY_IDS", "SUMMARY_FILE", "WORKERS", "WORKER_TIMEOUT_MIN", "CLASSIFY",
                  "CLASS_ALG", "CLASS_MAP", "THREADS", "LISFLOOD_EXE", "ANUGA_PYTHON")

    def worker_params(self, parameters, context):
        """This run's parameters as plain values a qgis_process worker can read: layers as
        their data sources, a CRS as its code. Raises WorkersUnavailable when a value cannot
        be handed over (a temporary layer, a database layer, a project-only setting)."""
        from .core import run_params
        out = {}
        for d in self.parameterDefinitions():
            name = d.name()
            v = parameters.get(name)
            if name in self.WORKER_OWN or v is None or v == "":
                continue
            try:
                kind = d.type()
            except Exception:                                     # noqa: BLE001
                kind = ""
            if kind in LAYER_PARAM_TYPES or callable(getattr(v, "providerType", None)):
                text, problem = worker_layer_source(v, context)
                if problem:
                    desc = getattr(d, "description", "")
                    desc = str(desc() if callable(desc) else desc)
                    raise bworkers.WorkersUnavailable("the layer '{}' {}".format(
                        desc.split(":")[0].split("(")[0].strip() or name, problem))
                if text:
                    out[name] = text
            elif kind == "crs":
                crs = self.parameterAsCrs(parameters, name, context)
                if crs is not None and crs.isValid():
                    out[name] = crs.authid() or crs.toWkt()
            else:
                out[name] = run_params.jsonable(v)
        keys = project_only_settings()
        if keys:
            raise bworkers.WorkersUnavailable(
                "this project overrides the suite setting(s) {}, which a worker process "
                "would not see".format(", ".join(keys)))
        exe = self.find_lisflood(parameters, context)
        from .core import lisflood as lfmod
        out["LISFLOOD_EXE"] = ("builtin" if exe == lfmod.BUILTIN_EXE else
                               "gpu" if exe == lfmod.GPU_EXE else (exe or ""))
        out["ANUGA_PYTHON"] = self.find_anuga(parameters, context) or ""
        out.update({"WORKERS": 1, "CLASSIFY": False})
        return out

    def run_queue(self, parameters, context, feedback, parent, queue, workers, run_one, save):
        """Run the queued dams in worker processes; returns the text that says how they were
        run. When workers cannot be used the reason is logged and the dams run here, one
        after another, exactly as with WORKERS = 1."""
        def here(why):
            if why:
                feedback.reportError("Workers are not used: {}. The dams run one after "
                                     "another.".format(why), fatalError=False)
            for job in queue:
                if feedback.isCanceled() or run_one(*job):
                    break
            return "one dam after another in this session" + (
                " (workers were asked for, but {})".format(why) if why else "")
        if len(queue) < 2:
            return here("")
        try:
            exe, why = bworkers.find_qgis_process()
            if not exe:
                raise bworkers.WorkersUnavailable(why)
            params = self.worker_params(parameters, context)
            threads = int(self.parameterAsDouble(parameters, "THREADS", context) or 0) \
                or int(_setting(SET_THREADS, 0) or 0)
            used, each, text = bworkers.plan(workers, len(queue), threads)
            work = bworkers.work_folder(parent)
            env, note = bworkers.profile_env(os.environ, qgis_settings_dir(), work)
            env.setdefault("PYTHONUNBUFFERED", "1")
            alg_id = "{}:{}".format(PROVIDER_ID, self.name())
            feedback.pushInfo("Workers: checking that qgis_process can run {}…".format(
                alg_id))
            bworkers.probe(exe, alg_id, env)
        except bworkers.WorkersUnavailable as e:
            return here(str(e))
        params["THREADS"] = each
        if note:
            feedback.pushInfo("Workers: " + note)
        feedback.pushInfo("Workers: {}; logs in {}".format(text, work))
        jobs, files = [], {}
        for i, _feat, dam_id, _folder, _row, _fb in queue:
            out_csv, log = bworkers.job_paths(work, i + 1, _safe_name(dam_id))
            for stale in (out_csv,):
                try:
                    os.remove(stale)
                except OSError:
                    pass
            files[i] = (out_csv, log)
            jobs.append({"key": i, "name": dam_id, "log": log,
                         "cmd": [exe, "run", alg_id, "-"],
                         "stdin": bworkers.stdin_json(dict(params, ONLY_IDS=dam_id,
                                                           SUMMARY_FILE=out_csv))})
        limit = self.parameterAsDouble(parameters, "WORKER_TIMEOUT_MIN", context) \
            if parameters.get("WORKER_TIMEOUT_MIN") not in (None, "") else 0
        dams = {i: (dam_id, row) for i, _feat, dam_id, _folder, row, _fb in queue}

        def ended(i, result):
            dam_id, row = dams[i]
            bworkers.fill_row(row, BATCH_FIELDS, result, *files[i])
            if row["Status"] == "failed":
                feedback.reportError("{}: {}".format(dam_id, row["Message"]), fatalError=False)
            for w in [x for x in str(row.get("Warnings") or "").split(" | ") if x]:
                feedback.reportError("{}: {}".format(dam_id, w), fatalError=False)
            save()
        bworkers.run_children(
            jobs, used, log=feedback.pushInfo, progress=feedback.setProgress,
            cancelled=feedback.isCanceled, timeout_s=60.0 * (limit or 0), env=env, ended=ended)
        return "in worker processes, " + text

    def _dwr_line_sources(self, parameters, context, feedback):
        """3.20.13: where the batch's DWR dam lines come from (core/dwr_lines.py): the
        DAM_LINES layer, else the offline pack's DWR_dam_lines (through its manifest)."""
        out = {"on": True, "layer": None, "layer_id": "", "index": None, "why": "",
               "field": "", "nid": None}
        if self.parameterDefinition("USE_DWR_LINES") is not None and \
                parameters.get("USE_DWR_LINES") not in (None, ""):
            out["on"] = self.parameterAsBool(parameters, "USE_DWR_LINES", context)
        if self.parameterDefinition("F_STRUCTURE") is not None:
            out["field"] = self._str(parameters, "F_STRUCTURE", context)
        out["off_why"] = "off (USE_DWR_LINES)"
        if out["on"] and dwr_lines.env_off():
            out["on"], out["off_why"] = False, "off ({})".format(dwr_lines.ENV)
        if not out["on"]:
            feedback.pushInfo("DWR dam lines: not used ({})".format(out["off_why"]))
            return out
        if self.parameterDefinition("DAM_LINES") is not None and parameters.get("DAM_LINES"):
            lay = self.parameterAsSource(parameters, "DAM_LINES", context)
            if lay is not None:
                out["layer"] = lay
                out["layer_id"] = dwr_lines.id_field_of(qio.field_names(lay))
                feedback.pushInfo("DWR dam lines: the DWR dam lines layer ({})".format(
                    "matched by {}".format(out["layer_id"]) if out["layer_id"] else
                    "no structure id field: the nearest line within {:.0f} m".format(
                        dwr_lines.NEAR_M)))
        if out["layer"] is None:
            idx, path, label = dwr_lines.open_lines()      # never raises
            crs = None
            if idx is not None:
                # 3.20.13 review: a CRS QGIS cannot read is said once here, not as a distance
                # refusal for every dam (an invalid transform passes the coordinates through)
                crs = QgsCoordinateReferenceSystem(idx.crs) if idx.crs else None
                if crs is None or not crs.isValid():
                    idx, label = None, dwr_lines.unknown_crs_text(path, idx.crs)
            if idx is not None:
                out["index"], out["crs"] = idx, crs
                feedback.pushInfo("DWR dam lines: {} lines from {} ({})".format(
                    idx.count, label, path))
            else:
                out["why"] = label
                feedback.pushInfo("DWR dam lines: none ({}); the dam points are used as "
                                  "given".format(out["why"]))
        cache = {}

        def nid(v):
            if "f" not in cache:
                cache["f"] = dwr_lines.nid_lookup_for(dwr_lines.dams_source())
            return cache["f"](v) if cache["f"] else ""
        out["nid"] = nid

        def record(sid):                       # 3.73.0: the DWR record's x_coord / y_coord
            if "r" not in cache:
                cache["r"] = dwr_lines.record_lookup_for(dwr_lines.dams_source())
            return cache["r"](sid) if cache["r"] else None
        out["record"] = record
        return out

    def _dwr_line(self, dam, st, dwr, attrs, ids, work, xy, context, dam_id, feedback):
        """3.20.13: the dam's DWR dam line as its dam line (dwr_lines.resolve); the new dam
        point (the line's centre) or None."""
        if st.midcrest_line is not None:
            if dwr["on"]:
                dwr_lines.not_used(dam, "a crest line (CREST_LINE) is given")
            return None
        if not dwr["on"]:
            dwr_lines.not_used(dam, dwr["off_why"])
            return None
        if dwr_lines.row_switch(attrs) is False:
            dwr_lines.not_used(dam, "off (Use_DWR_Line = 0)")
            feedback.pushInfo("{}: DWR dam line not used (Use_DWR_Line = 0)".format(dam_id))
            return None
        layer = to_work = None
        if dwr["layer"] is not None:
            lay = dwr["layer"]
            try:
                a = QgsCoordinateTransform(lay.sourceCrs(), work, context.transformContext())
                b = QgsCoordinateTransform(work, lay.sourceCrs(), context.transformContext())
                layer = (qio.lines(lay, a, b, xy, dwr_lines.LAYER_RADIUS_M,
                                   fields=[dwr["layer_id"]] if dwr["layer_id"] else ()),
                         dwr["layer_id"])
            except Exception as e:                       # noqa: BLE001 - never fail the dam
                why = "DWR dam lines layer not read ({}: {})".format(type(e).__name__, e)
                dwr_lines.not_used(dam, why)
                feedback.pushInfo("{}: {}".format(dam_id, why))
                return None
        elif dwr["index"] is not None:
            ct = QgsCoordinateTransform(dwr.get("crs") or QgsCoordinateReferenceSystem(
                dwr["index"].crs), work, context.transformContext())

            def to_work(pts, ct=ct):
                out = []
                for x, y in pts:
                    q = ct.transform(QgsPointXY(float(x), float(y)))
                    out.append((q.x(), q.y()))
                return out
        new, info, warn = dwr_lines.resolve(dam, xy, ids, dwr["index"], to_work, layer,
                                            dwr["why"], record=dwr.get("record"))
        if info and info.get("used"):
            feedback.pushInfo("{}: {}".format(dam_id, info.get("text")))
            return new
        if warn:
            feedback.pushInfo("{}: {}".format(dam_id, warn))
        if getattr(dam, "_record_point", None):           # 3.73.0: moved to the DWR record x/y
            return new
        return None

    def processAlgorithm(self, parameters, context, feedback):
        from .core import chain as _chain                    # 3.24.1: many dams, one process
        note = _chain.open_files_note(_chain.raise_open_files())
        if note:
            feedback.pushInfo(note)
        src_layer = self.parameterAsSource(parameters, "DAMS", context)
        if src_layer is None:
            raise QgsProcessingException("No dams layer")
        base_st = self.run_settings(parameters, context,
                                    METHODS[self.parameterAsEnum(parameters, "METHOD",
                                                                 context)][0], feedback=feedback)
        scen_i = self.parameterAsEnum(parameters, "SCENARIO", context)
        fld = self._mapping(parameters, context, src_layer, feedback)
        if not fld.get("F_ID"):
            raise QgsProcessingException(
                "No field was found for '{}'; choose it in the parameters.".format(
                    dict((k, d) for k, d, _n in BATCH_FIELD_KEYS)["F_ID"]))
        for need in ("F_HEIGHT", "F_STORAGE"):      # v3.2.0: dam.json can give them
            if not fld.get(need):
                feedback.reportError(
                    "No field was found for '{}': each dam's dam.json must give it (choose "
                    "the field in the parameters otherwise).".format(
                        dict((k, d) for k, d, _n in BATCH_FIELD_KEYS)[need]), fatalError=False)
        parent = _dams_parent(self.parameterAsFile(parameters, "DAMS_FOLDER", context))
        skip = self.parameterAsBool(parameters, "SKIP_DONE", context)
        dem = self.parameterAsRasterLayer(parameters, "DEM", context)
        to_dem = QgsCoordinateTransform(src_layer.sourceCrs(), dem.crs(),
                                        context.transformContext())
        feats = list(src_layer.getFeatures())
        others_dem = _batch_points(feats, fld.get("F_ID"), to_dem,          # 3.20.11
                                   fld.get("F_HEIGHT"))
        dwr = self._dwr_line_sources(parameters, context, feedback)         # 3.20.13
        n = max(1, len(feats))
        rows = []
        only = set(x.strip() for x in self._str(parameters, "ONLY_IDS", context).split(",")
                   if x.strip())                         # 3.20.0
        workers = 1 if only else bworkers.clamp_workers(
            self.parameterAsInt(parameters, "WORKERS", context)
            if parameters.get("WORKERS") not in (None, "") else 1)
        queue, seen = [], set()
        own = self._str(parameters, "SUMMARY_FILE", context)
        path = own or os.path.join(parent, "Batch_Breach_Runs.csv")
        if own and os.path.isfile(own):
            os.remove(own)               # a worker's or the chain's file: this run's rows only

        def save():
            """The rows so far into the table, after each dam that ran: a stop loses none and
            the rows of other dams stay. True when it was written."""
            try:
                _chain.merge_batch_rows(path, [r for r in rows if r["Status"]], BATCH_FIELDS)
                return True
            except (OSError, ValueError, csv.Error) as e:
                feedback.reportError(_chain.BATCH_NOT_WRITTEN.format(path, e), fatalError=False)
                return False

        def val(feat, key):
            name = fld.get(key)
            if not name:
                return None
            v = qio.num(feat[name])
            return (v or None) if key == "F_AREA" else v     # the DWR's 0 ac: not recorded

        def run_one(i, feat, dam_id, folder, row, fb):
            """One dam in this session; True when the run was cancelled. 3.20.0: the body of
            the loop, so the dams a worker run could not take are run here afterwards."""
            feedback.pushInfo("=== {} ({}/{})".format(dam_id, i + 1, len(feats)))
            t0 = time.time()
            try:
                g = feat.geometry()
                if g is None or g.isEmpty():
                    raise brmod.BreachInputError("no geometry")
                p = to_dem.transform(g.centroid().asPoint())
                # v3.2.0: values the layer leaves empty come from the dam's dam.json
                rec, problem = damjson.load(folder)
                name = str(feat[fld["F_NAME"]]) if fld.get("F_NAME") else ""
                vals, notes, used = damjson.fill(
                    {"HEIGHT_FT": val(feat, "F_HEIGHT"), "STORAGE_ACFT": val(feat, "F_STORAGE"),
                     "AREA_AC": val(feat, "F_AREA"), "TOP_FT": val(feat, "F_TOP"),
                     "DAM_NAME": name if name.strip() and name.upper() != "NULL" else None},
                    rec)
                if problem:
                    notes.insert(0, problem)
                for n_ in notes:
                    feedback.pushInfo("{}: {}".format(dam_id, n_))
                for key, label in (("HEIGHT_FT", "height"), ("STORAGE_ACFT", "storage")):
                    if vals.get(key) is None:
                        raise brmod.BreachInputError(
                            "no dam {}: the layer has no value and dam.json {}".format(
                                label, "has none" if rec is not None else "does not exist"))
                dam = brmod.DamData(
                    dam_id=dam_id, dam_height_ft=vals["HEIGHT_FT"],
                    storage_top_acft=vals["STORAGE_ACFT"], top_of_dam_ft=vals["TOP_FT"],
                    surface_area_top_ac=vals["AREA_AC"], pmf_max_wse_ft=val(feat, "F_PMF"),
                    breach_bottom_ft=val(feat, "F_BOTTOM"), crest_width_ft=val(feat, "F_CREST"),
                    us_slope_h=val(feat, "F_US"), ds_slope_h=val(feat, "F_DS"),
                    crest_length_ft=val(feat, "F_LENGTH"), name=vals.get("DAM_NAME") or "")
                n_ = dwr_slope.apply_to_dam(dam, folder, rec)     # v3.13.0: F_DS empty
                if n_:
                    feedback.pushInfo("{}: {}".format(dam_id, n_))
                files = nd_data.dam_input_files(folder)
                st = copy.copy(base_st)
                flood = scen_i in (1, 3) or (scen_i == 2 and "pmf_inflow" in files)
                st.scenario = (workflow.SCENARIO_FLOOD_NO_BREACH if scen_i == 3 else
                               workflow.SCENARIO_FLOOD if flood else workflow.SCENARIO_SUNNY)
                if workflow.no_breach_tier_problem(st.scenario, st.tier):
                    raise brmod.BreachInputError(
                        workflow.no_breach_tier_problem(st.scenario, st.tier))
                if not flood:                                # 3.19.0: sunny-day starting pool
                    self.start_pool(parameters, context, dam, vals["TOP_FT"],
                                    pool_ft=val(feat, "F_POOL"),
                                    log=lambda m, i=dam_id: feedback.pushInfo("{}: {}".format(i, m)))
                if files.get("breach"):
                    st.user_hydrograph = files["breach"]
                if st.breach_method == brmod.METHOD_USER and not st.user_hydrograph:
                    raise brmod.BreachInputError(
                        "own-hydrograph method: no inputs/breach_hydrograph.csv in the dam "
                        "folder")
                src, writer, to_work, work = self.gis(parameters, context, dem.crs(), p)
                xy = to_work.transform(QgsPointXY(p))
                self._dam_rec = rec
                stated, dnote = vdrun.stated_from_record(rec)    # 3.12.0
                if fld.get("F_DATUM"):
                    dv = feat[fld["F_DATUM"]]
                    if dv not in (None, "") and str(dv).strip().upper() != "NULL":
                        stated = str(dv).strip()
                        dnote = ""
                if dnote:
                    notes.append(dnote)
                st.elev_datum_stated = stated
                st.vertical_datum = None                 # each dam gets its own conversion
                st.dam_record = {"read": notes, "top_source": "record" if "TOP_FT" in used
                                 else "parameter",
                                 "point": self.point_info(p, dem.crs(), work, (xy.x(), xy.y()),
                                                          context)}
                # 3.20.13: the dam's DWR structure id(s): CREST_LINE matches its line by them
                # (it took the nearest line in a batch before) and so does the DWR dam line
                attrs = _feature_attrs(feat)
                ids = dwr_lines.structure_ids(dam_id, attrs, rec, field=dwr["field"],
                                              nid_lookup=dwr["nid"])
                self._crest_ids = set(s_ for s_, _h in ids)
                self.apply_features(st, parameters, context, work, (xy.x(), xy.y()))
                new_xy = self._dwr_line(dam, st, dwr, attrs, ids, work, (xy.x(), xy.y()),
                                        context, dam_id, feedback)
                if new_xy is not None:
                    xy = QgsPointXY(new_xy[0], new_xy[1])
                if getattr(self, "_crest_refused", None):                 # 3.20.13
                    dam._crest_line_refused = self._crest_refused
                    # worded from what placed the dam instead (the DWR line or the point)
                    feedback.pushInfo("{}: {}".format(dam_id, workflow.crest_refused_text(
                        dam, self._crest_refused)))
                # 3.20.11: the other dams of this batch near this one, for the dam point check
                # (it never moves a dam onto its neighbour's embankment)
                st.dam_point_others = _other_dams_near(others_dem, i, p, to_work, dem.crs())
                if flood:
                    st.flood = self.flood_inputs(parameters, context, dam, files,
                                                 pool_ft=val(feat, "F_POOL"))
                row["Scenario"] = st.scenario
                res = workflow.run_dam(dam, (xy.x(), xy.y()), st, src, writer, folder, None,
                                       fb.progress, fb.log, fb.cancel)
                # 3.10.66: Models = LISFLOOD-FP then HEC-RAS 2D runs the HEC-RAS stage here
                # too (it was skipped: the batch gave LISFLOOD-FP results without a word)
                if st.tier == workflow.TIER_HECRAS and \
                        res.summary.get("breach_occurs", True):
                    feedback.pushInfo("{}: HEC-RAS 2D stage\u2026 (unattended: wall-clock "
                                      "limit {} per compute and preprocess step unless "
                                      "NDBREACH_HECRAS_TIMEOUT_S says otherwise)".format(
                                          dam_id, _hecras_batch_limit_text()))
                    try:                                 # audit R6: unattended -> 12 h default
                        hecras_tier_stage(folder, res, writer, st,  # 3.20.11: a moved point
                                          workflow.hecras_dam_xy(res, (xy.x(), xy.y())), fb.log,
                                          unattended=True, cancel=fb.cancel)   # audit M18
                    except HecRasTierError as e:
                        raise QgsProcessingException(str(e))
                s = res.summary
                row["Dam_Point_Check"] = s.get("dam_point_check", "")     # 3.20.11
                row["Dam_Line"] = s.get("dam_line", "")                    # 3.20.13
                if not s.get("breach_occurs", True) and not s.get("no_breach_scenario"):
                    row.update({"Status": "no breach", "Message": "the dam does not fail in "
                                                                  "this flood"})
                else:
                    row.update(_chain.batch_numbers(s, res.warnings), Status="done")
                    if s.get("no_breach_scenario"):          # 3.19.0
                        row["Message"] = ("no breach modelled: the flood is the routed PMF "
                                          "outflow; Peak_Breach_cfs is its peak")
                for w in res.warnings:
                    feedback.reportError("{}: {}".format(dam_id, w), fatalError=False)
            except Cancelled:
                row.update({"Status": "cancelled"})
                return True
            except (ModelError, brmod.BreachInputError, QgsProcessingException) as e:
                row.update({"Status": "failed", "Message": str(e)[:500]})
                feedback.reportError("{}: {}".format(dam_id, e), fatalError=False)
            except Exception as e:
                row.update({"Status": "failed", "Message": "{}: {}".format(type(e).__name__, e)})
                feedback.reportError("{}: {}".format(dam_id, traceback.format_exc()),
                                     fatalError=False)
            row["Minutes"] = round((time.time() - t0) / 60.0, 1)
            save()
            return False

        for i, feat in enumerate(feats):
            if feedback.isCanceled():
                break
            dam_id = str(feat[fld["F_ID"]]).strip() if fld["F_ID"] else str(feat.id())
            folder = os.path.join(parent, _safe_name(dam_id))
            if only and dam_id not in only:              # 3.20.0: a worker's one dam
                continue
            row = dict.fromkeys(BATCH_FIELDS, "")
            row.update({"Dam": dam_id, "Folder": folder})
            fb = _Feedback(feedback, 100.0 * i / n, 100.0 * (i + 1) / n)
            flag = batch_flag(dam_id, feat)            # 3.10.23: a flagged structure is skipped
            if flag and not sflags.allowed():
                row.update({"Status": "flagged", "Message": sflags.refusal(
                    flag, "breach run", dam_id, "the environment variable {}=1".format(
                        sflags.ENV_ALLOW))[:500],
                    "Structure_Flag": sflags.note(flag), "Hazard_Of_Record": "{} ({})".format(
                        flag.get("hazard"), flag.get("hazard_source"))})
                feedback.pushInfo("{}: skipped, flagged structure: {}".format(
                    dam_id, sflags.note(flag)))
                rows.append(row)
                continue
            if flag:
                row.update({"Structure_Flag": sflags.note(flag) + " (run allowed)",
                            "Hazard_Of_Record": "{} ({})".format(flag.get("hazard"),
                                                                 flag.get("hazard_source"))})
            done = skip and workflow.run_finished(folder) \
                and (base_st.tier != workflow.TIER_HECRAS or hecras_done(folder))
            if done and folder not in seen:
                row.update(_chain.finished_numbers(folder), Status="skipped",
                           Message="already run (finished)" + (
                               " and _hecras/hecras_stage.json"
                               if base_st.tier == workflow.TIER_HECRAS else ""))
                seen.add(folder)
                rows.append(row)
                continue
            if (done or workers > 1) and folder in seen:   # 3.20.0: two workers, one folder
                row.update({"Status": "skipped", "Message": "the same dam ID as an earlier "
                                                            "row of the layer"})
                rows.append(row)
                continue
            seen.add(folder)
            rows.append(row)
            if workers > 1:                              # run after the list is known
                queue.append((i, feat, dam_id, folder, row, fb))
            elif run_one(i, feat, dam_id, folder, row, fb):
                break
        mode = "one dam after another in this session"
        if queue:
            mode = self.run_queue(parameters, context, feedback, parent, queue, workers,
                                  run_one, save)
        rows = [r for r in rows if r["Status"]]          # cancelled before its turn: no row
        feedback.pushInfo("Dams were run: " + mode)
        saved = save()
        counts = {k: sum(1 for r in rows if r["Status"] == k)
                  for k in ("done", "failed", "skipped", "cancelled", "no breach", "flagged")}
        msg = "{done} run, {failed} failed, {skipped} skipped, {no breach} with no breach".format(
            **counts)
        if counts["flagged"]:
            msg += ", {} flagged structure(s) not run".format(counts["flagged"])
        feedback.pushInfo(msg)
        if self.parameterAsBool(parameters, "CLASSIFY", context) and counts["done"] \
                and not counts["cancelled"] and not feedback.isCanceled():
            try:
                r = handoff.classify_batch(
                    parent, self._str(parameters, "CLASS_ALG", context),
                    handoff.load_mapping(self._str(parameters, "CLASS_MAP", context)), feedback)
                csvs = [v for v in r["outputs"].values() if isinstance(v, str)
                        and v.lower().endswith(".csv") and os.path.exists(v)]
                if csvs and not saved:
                    feedback.reportError(
                        "The classification is in {}; it was not merged, because {} is not up "
                        "to date. Run the batch again, then 'Hand the results to the ND hazard "
                        "classification' on the dams folder.".format(csvs[0], path),
                        fatalError=False)
                elif csvs:
                    out = os.path.join(parent, "Batch_Breach_Runs_Classified.csv")
                    handoff.merge_csv(path, csvs[0], out)
                    feedback.pushInfo("Classification merged into " + out)
                    path = out
                else:
                    feedback.pushInfo("The classification ran; it returned no CSV to merge.")
            except handoff.HandoffError as e:
                feedback.reportError("Classification: {}".format(e), fatalError=False)
            except Exception as e:
                feedback.reportError("Classification failed: {}".format(e), fatalError=False)
        return {"SUMMARY": path, "COUNTS": msg, "MODE": mode}


class CascadeAlgorithm(_Base):
    def name(self):
        return "cascade"

    def displayName(self):
        return "Cascade failure of dams in a chain"

    def shortHelpString(self):
        return ("Models an upstream dam's failure and follows the flood to the next dam down "
                "the valley. The flood's discharge is measured just upstream of the next dam; "
                "if it overtops that dam (or you assume the failure) the next dam is modelled "
                "failing, with the wave added to its own inflow when its normal pool level (and "
                "PMF inflow / spillway files in <Dams folder>/<Dam ID>/inputs/) are given. "
                "Reservoirs listed in the Ponds layer are treated as full for the upstream "
                "flood (tailwater). Writes 'Cascade \u2026' rasters: the deepest and fastest water "
                "of all runs and the earliest arrival after the first dam's breach.\n\n"
                "Dams are ordered upstream first by the order field (or the layer order).")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource("DAMS", "Dams in the chain "
                                                              "(points)", [SOURCE_POINT]))
        for key, desc, num in BATCH_FIELD_KEYS:
            self._field(key, desc + " (empty = match by name)", "DAMS", numeric=num)
        self._field("F_ORDER", "Order field (1 = most upstream; empty = layer order)", "DAMS")
        self.addParameter(QgsProcessingParameterEnum(
            "FAIL_RULE", "A downstream dam fails", [
                "only if the flood from upstream overtops it",
                "always (assumed)"], defaultValue=0))
        self.addParameter(QgsProcessingParameterEnum(
            "METHOD", "Breach (ND 5.1.1(d))", [m[1] for m in METHODS], defaultValue=0))
        self.add_feature_params()
        self.add_model_params()
        self.addOutput(QgsProcessingOutputFile("REPORT", "Cascade report"))
        self.addOutput(QgsProcessingOutputFolder("FOLDER", "Cascade folder"))

    def processAlgorithm(self, parameters, context, feedback):
        src_layer = self.parameterAsSource(parameters, "DAMS", context)
        if src_layer is None:
            raise QgsProcessingException("No dams layer")
        st = self.run_settings(parameters, context,
                               METHODS[self.parameterAsEnum(parameters, "METHOD", context)][0],
                               feedback=feedback)
        st.scenario = workflow.SCENARIO_SUNNY
        names = qio.field_names(src_layer)
        auto, _how = nd_data.suggest_fields(names)
        fld = {k: (self._str(parameters, k, context) or auto.get(k, ""))
               for k, _d, _n in BATCH_FIELD_KEYS}
        used = [k for k in fld if fld[k] and not self._str(parameters, k, context)]
        if used:                                     # 3.190.0: as the batch says it
            feedback.pushInfo("Fields matched by name: " + "; ".join(
                "{} -> {}".format(k, fld[k]) for k in used))
        note = nd_data.normal_area_note(names, fld)
        if note:
            feedback.pushInfo(note)
        order = self._str(parameters, "F_ORDER", context)
        feats = list(src_layer.getFeatures())
        if order:
            feats.sort(key=lambda f: qio.num(f[order], 1e9))
        if len(feats) < 2:
            raise QgsProcessingException("A cascade needs at least two dams")
        parent = _dams_parent(self.parameterAsFile(parameters, "DAMS_FOLDER", context))
        dem = self.parameterAsRasterLayer(parameters, "DEM", context)
        to_dem = QgsCoordinateTransform(src_layer.sourceCrs(), dem.crs(),
                                        context.transformContext())
        val = lambda f, k: qio.num(f[fld[k]]) if fld.get(k) else None
        chain, src, writer, work = [], None, None, None
        for f in feats:
            dam_id = str(f[fld["F_ID"]]).strip() if fld.get("F_ID") else str(f.id())
            g = f.geometry()
            p = to_dem.transform(g.centroid().asPoint())
            if src is None:
                src, writer, to_work, work = self.gis(parameters, context, dem.crs(), p)
            xy = to_work.transform(QgsPointXY(p))
            dam = brmod.DamData(
                dam_id=dam_id, dam_height_ft=val(f, "F_HEIGHT"),
                storage_top_acft=val(f, "F_STORAGE"), top_of_dam_ft=val(f, "F_TOP"),
                surface_area_top_ac=val(f, "F_AREA") or None, pmf_max_wse_ft=val(f, "F_PMF"),
                breach_bottom_ft=val(f, "F_BOTTOM"), crest_width_ft=val(f, "F_CREST"),
                us_slope_h=val(f, "F_US"), ds_slope_h=val(f, "F_DS"),
                crest_length_ft=val(f, "F_LENGTH"),
                name=str(f[fld["F_NAME"]]) if fld.get("F_NAME") else "")
            if fld.get("F_DATUM"):                       # 3.12.0: the dam's stated datum
                dv = f[fld["F_DATUM"]]
                if dv not in (None, "") and str(dv).strip().upper() != "NULL":
                    dam.elev_datum_stated = str(dv).strip()
            fi = None
            n_ = dwr_slope.apply_to_dam(dam, os.path.join(parent, _safe_name(dam_id)))  # 3.13.0
            if n_:
                feedback.pushInfo("{}: {}".format(dam_id, n_))
            files = nd_data.dam_input_files(os.path.join(parent, _safe_name(dam_id)))
            pool = val(f, "F_POOL")
            if pool is not None or files.get("pmf_inflow"):
                try:
                    fi = floodmod.FloodInputs.from_files(
                        files["pmf_inflow"], files.get("spillway"), normal_pool_ft=pool,
                        crest_length_ft=dam.crest_length_ft) if files.get("pmf_inflow") \
                        else floodmod.FloodInputs.triangle(0.0, 1.0, 2.0, normal_pool_ft=pool,
                                                           crest_length_ft=dam.crest_length_ft)
                    if files.get("spillway") and not files.get("pmf_inflow"):
                        fi.spillway = floodmod.Spillway.from_csv(files["spillway"])
                except brmod.BreachInputError as e:
                    raise QgsProcessingException("{}: {}".format(dam_id, e))
            chain.append(cascmod.CascadeDam(dam, (xy.x(), xy.y()), None, fi))
        for n in self.apply_features(st, parameters, context, work, chain[0].xy):
            feedback.pushInfo(n)
        rule = ("overtop", "assume")[self.parameterAsEnum(parameters, "FAIL_RULE", context)]
        fb = _Feedback(feedback)
        try:
            out = cascmod.run_cascade(chain, st, src, writer, parent, rule, fb.progress, fb.log,
                                      fb.cancel)
        except Cancelled:
            raise QgsProcessingException("Cancelled")
        except (ModelError, brmod.BreachInputError) as e:
            raise QgsProcessingException(str(e))
        for w in out.warnings:
            feedback.pushWarning("Check: " + w)
        for d in out.decisions:
            feedback.pushInfo("{}: {} ({})".format(d["dam"], "fails" if d["fails"] else "holds",
                                                   d["reason"]))
        for n, p in out.combined.items():
            self.load(context, p, n[:-4])
        return {"REPORT": out.report_md, "FOLDER": out.folder}


class HydrographAlgorithm(_Base):
    def name(self):
        return "hydrograph"

    def displayName(self):
        return "Breach hydrograph only"

    def shortHelpString(self):
        return ("Computes the ND 5.1.1 breach hydrograph without running a flood model, for "
                "checking the breach parameters. Writes the hydrograph CSV and a plot and prints "
                "the parameters, the routed peak, the Froehlich (1995) peak and, when the "
                "embankment geometry is given, the TR-60 peak.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterString("DAM_ID", "Dam ID", "dam"))
        self._num("HEIGHT_FT", "Dam height (ft)", minimum=0.1)
        self._num("STORAGE_ACFT", "Storage at the top of dam (ac-ft)", minimum=0.01)
        self._num("TOP_FT", "Top of dam elevation (ft; empty = equal to the height)",
                  optional=True)
        self._num("AREA_AC", "Surface area at the top of dam (ac)", optional=True, minimum=0)
        self._num("PMF_FT", "Maximum reservoir level in the PMF (ft)", optional=True)
        self._num("BOTTOM_FT", "Breach bottom elevation (ft)", optional=True)
        self._num("START_WSE_FT", "Starting pool elevation (ft; empty = top of dam, ND 5.1.1)",
                  optional=True)                             # 3.19.0
        self.add_breach_params(per_dam=True)
        self.addParameter(QgsProcessingParameterFileDestination(
            "OUTPUT", "Hydrograph CSV", "CSV files (*.csv)"))

    def processAlgorithm(self, parameters, context, feedback):
        o = lambda n: self._opt(parameters, n, context)
        h = o("HEIGHT_FT")
        dam = brmod.DamData(
            dam_id=self.parameterAsString(parameters, "DAM_ID", context) or "dam",
            dam_height_ft=h, storage_top_acft=o("STORAGE_ACFT"),
            top_of_dam_ft=o("TOP_FT") if o("TOP_FT") is not None else h,
            surface_area_top_ac=o("AREA_AC"), pmf_max_wse_ft=o("PMF_FT"),
            breach_bottom_ft=o("BOTTOM_FT"), crest_width_ft=o("CREST_WIDTH"),
            us_slope_h=o("US_SLOPE"), ds_slope_h=o("DS_SLOPE"), valley_width_ft=o("VALLEY_WIDTH"),
            crest_length_ft=o("CREST_LENGTH"))
        ov = brmod.BreachOverrides(
            o("BREACH_WIDTH"), o("FORMATION_HR"), o("SIDE_SLOPE"),
            pipe_time_fraction=self.parameterAsDouble(parameters, "PIPE_FRACTION", context),
            pipe_initial_dia_ft=self.parameterAsDouble(parameters, "PIPE_DIA_FT", context),
            vtg_erodible=self.parameterAsBool(parameters, "VTG_ERODIBLE", context),
            **_xz_overrides(self, parameters, context))
        method = METHODS[self.parameterAsEnum(parameters, "METHOD", context)][0]
        try:
            if o("START_WSE_FT") is not None:                # 3.19.0
                brmod.set_start_pool(dam, brmod.START_STATED, o("START_WSE_FT"))
            hy = brmod.make_hydrograph(dam, method, ov,
                                       self.parameterAsFile(parameters, "USER_CSV", context))
        except brmod.BreachInputError as e:
            raise QgsProcessingException(str(e))
        out = self.parameterAsFileOutput(parameters, "OUTPUT", context)
        hy.to_csv(out)
        try:
            from .core import products
            svg = os.path.splitext(out)[0] + ".svg"
            with open(svg, "w", encoding="utf-8", newline="") as f:
                f.write(products.hydrograph_plot(hy))
            feedback.pushInfo("Plot: " + svg)
        except Exception as e:
            feedback.pushInfo("No plot: {}".format(e))
        for k, v in hy.summary().items():
            feedback.pushInfo("{}: {}".format(k, v))
        for n in hy.notes:
            feedback.pushWarning("Check: " + n)
        return {"OUTPUT": out}


class EstimateAlgorithm(RunDamAlgorithm):
    FLAG_GATE = False          # a time estimate is not a breach run: the flag is only noted

    def name(self):
        return "estimate"

    def displayName(self):
        return "Estimate the run time for one dam"

    def shortHelpString(self):
        return ("Sets up the dam as 'Run breach model for one dam' would (breach hydrograph, "
                "inflow point, first domain) without running the flood, times a small "
                "LISFLOOD-FP test flood on this computer and estimates how long the run will "
                "take. An estimate, good to within a factor of two or so; deep floods from "
                "tall dams are slower than the test flood.")

    def initAlgorithm(self, config=None):
        super().initAlgorithm(config)

    def processAlgorithm(self, parameters, context, feedback):
        import tempfile
        from .core import lisflood as lfmod
        dam, st, src, writer, dam_xy, inflow, folder = self.prepare(parameters, context,
                                                                    feedback)
        try:
            plan = workflow.preview(dam, dam_xy, st, src, inflow, folder)
        except brmod.BreachInputError as e:
            raise QgsProcessingException(str(e))
        if not plan.get("breach_occurs"):
            msg = "The dam does not fail in this flood: there is nothing to model."
            feedback.pushInfo(msg)
            return {"REPORT": msg}
        feedback.pushInfo("Timing a test flood...")
        with tempfile.TemporaryDirectory(prefix="ndbreach_cal_") as tmp:
            try:
                rate = lfmod.calibrate(st.lisflood_exe, tmp, st.threads,
                                       boann_precision=st.boann_precision)
            except lfmod.ModelError as e:
                raise QgsProcessingException("The test flood did not run: {}".format(e))
        if not rate:
            raise QgsProcessingException("The LISFLOOD-FP test flood did not run; use 'Check "
                                         "the model installation'.")
        est = estmod.estimate(plan, rate, st.tier == workflow.TIER_BOTH)
        lines = estmod.describe(plan, est)
        for ln in lines:
            feedback.pushInfo(ln)
        return {"REPORT": " ".join(lines)}


class CheckAlgorithm(_Base):
    def name(self):
        return "check"

    def displayName(self):
        return "Check the model installation"

    def shortHelpString(self):
        return ("Looks for LISFLOOD-FP and the ANUGA conda environment (using the paths below "
                "or the provider settings, then the usual install places), runs LISFLOOD-FP on "
                "a tiny synthetic channel (confirming the arrival-depth patch is built in) and "
                "imports ANUGA in its Python environment. Prints what it found so the "
                "provider settings can be filled in.")

    def initAlgorithm(self, config=None):
        self._text("LISFLOOD_EXE", "LISFLOOD-FP executable (empty = provider setting or an "
                   "installed LISFLOOD-FP; type 'builtin' to use the built-in screening engine "
                   "- a numpy approximation, NOT LISFLOOD-FP)")
        self._text("ANUGA_PYTHON", "ANUGA Python interpreter (a path; a symlink is resolved "
                   "to the real file). Empty = provider setting or auto-detected")
        self.addOutput(QgsProcessingOutputString("RESULT", "Result"))

    def processAlgorithm(self, parameters, context, feedback):
        import tempfile
        exe = self.find_lisflood(parameters, context)
        py = self.find_anuga(parameters, context)
        lf_src, an_src, problems = self.engine_sources(parameters, context, exe, py)
        lines = ["PROBLEM " + n for n in problems]
        with tempfile.TemporaryDirectory(prefix="ndbreach_check_") as tmp:
            if not exe:
                lines.append("PROBLEM LISFLOOD-FP not found. Build it with "
                             "scripts/build_lisflood_linux.sh on Linux or scripts/build_lisflood_macos.sh on macOS (both "
                             "apply the arrival-depth patch, scripts/patch_lisflood.py) and set its path in Processing > "
                             "Options > Providers > DamSafety Runner.")
            else:
                r = check_lisflood(exe, os.path.join(tmp, "lisflood"))
                lines.append(("OK " if r["ok"] and r.get("patched") else "PROBLEM ") +
                             "LISFLOOD-FP ({}): {}".format(exe, r["message"]))
                if r["ok"] and not r.get("velocity"):       # M21: a build that writes no .maxVc
                    lines.append("PROBLEM LISFLOOD-FP ({}): the test run wrote no maximum velocity "
                                 "(.maxVc) - the ACER depth-velocity hazard needs it, and a run on "
                                 "this build would report velocity-driven HIGH cells as low. Use a "
                                 "patched build (scripts/build_lisflood_*.sh) or the built-in "
                                 "engine.".format(exe))
            if py:
                a = check_anuga(py, tmp)
                lines.append(("OK " if a["ok"] else "PROBLEM ") +
                             "ANUGA ({}): {}".format(py, a["message"]))
            else:
                lines.append("ANUGA: no conda environment named like 'anuga' found (only needed "
                             "for the ANUGA tier)")
        for ln in lines:
            if ln.startswith(("OK", "ANUGA: no")):
                feedback.pushInfo(ln)
            else:
                feedback.reportError(ln, fatalError=False)
        return {"RESULT": "\n".join(lines)}


LAYER_PARAM_TYPES = ("raster", "vector", "source", "layer", "mesh", "pointcloud", "multilayer")


def save_run_params(alg, parameters, context, folder):
    """3.12.2: <dam folder>/_breach_model/run_params.json (core/run_params.py), project layers
    written as their data sources so qgis_process can open them."""
    from .core import run_params

    def resolve(text):
        try:
            from qgis.core import QgsProcessingUtils
            lyr = QgsProcessingUtils.mapLayerFromString(text, context, False)
        except Exception:                                         # noqa: BLE001
            lyr = None
        return lyr.source() if lyr is not None else None
    layers = set()
    for d in alg.parameterDefinitions():
        try:
            if d.type() in LAYER_PARAM_TYPES:
                layers.add(d.name())
        except Exception:                                         # noqa: BLE001
            pass
    return run_params.save(folder, "{}:{}".format(PROVIDER_ID, alg.name()), parameters,
                           resolve=resolve, layer_params=layers)


class FinishAnugaAlgorithm(_Base):
    """3.12.2 (DWR-2801): finish a dam whose QGIS session ended while ANUGA ran."""

    def name(self):
        return "finishanuga"

    def displayName(self):
        return "Finish an ANUGA run after QGIS closed"

    def shortHelpString(self):
        return ("Since 3.12.2 ANUGA runs detached from QGIS: it writes its own log "
                "(_breach_model/anuga/anuga.log) and status (anuga_worker.json), and it goes on "
                "when QGIS closes or crashes, then writes anuga_result.npz. This tool runs "
                "'Run breach model for one dam' again with the parameters that run saved "
                "(_breach_model/run_params.json) and Resume on: LISFLOOD-FP is reused, a worker "
                "still running is waited for, a finished result is used, and the rasters, "
                "products, run_report.json and the report are written as usual. It works the "
                "same from qgis_process:\n\n"
                "qgis_process run ndbreach:finishanuga -- DAM_FOLDER=/path/to/Dams/DWR-2801")

    def initAlgorithm(self, config=None):
        self._file("DAM_FOLDER", "Dam folder (the run's output folder, with _breach_model)",
                   folder=True, optional=False)
        self._bool("REQUIRE_WORKER", "Only when an ANUGA run is waiting (stop otherwise)", False)
        self.addOutput(QgsProcessingOutputString("RESULT", "Result"))

    def processAlgorithm(self, parameters, context, feedback):
        from .core import run_params, anuga_detach
        folder = self.parameterAsFile(parameters, "DAM_FOLDER", context)
        if not folder or not os.path.isdir(folder):
            raise QgsProcessingException("Choose the dam folder (it has a _breach_model folder).")
        waiting = run_params.pending_workers(folder)
        for sub, w in waiting:
            stt = w["status"] or {}
            lp = anuga_detach.last_progress(stt.get("log") or "")
            feedback.pushInfo("ANUGA ({}): {} (pid {}, started {}){}".format(
                sub, w["state"], stt.get("pid"), stt.get("started_utc"),
                ", last progress {:.1f} %".format(lp[0]) if lp else ""))
        if not waiting:
            msg = "No ANUGA run is waiting in {}.".format(folder)
            if self.parameterAsBool(parameters, "REQUIRE_WORKER", context):
                raise QgsProcessingException(msg)
            feedback.pushInfo(msg + " Running the dam again with Resume on.")
        alg_id, params = run_params.load(folder)
        if not params:
            raise QgsProcessingException(
                "{} has no _breach_model/run_params.json (written by 'Run breach model for one "
                "dam' from 3.12.2). Run that tool with the same settings as before and Resume "
                "on.".format(folder))
        params["RESUME"] = True
        try:
            import processing
        except ImportError:                                       # noqa
            from qgis import processing
        out = processing.run(alg_id or "{}:rundam".format(PROVIDER_ID), params, context=context,
                             feedback=feedback, is_child_algorithm=True)
        out = dict(out or {})
        out["RESULT"] = "Finished: {}".format(folder)
        return out


CORE_ALGORITHMS = (RunDamAlgorithm, BatchAlgorithm, SensitivityAlgorithm, CascadeAlgorithm,
                   HydrographAlgorithm, EstimateAlgorithm, CheckAlgorithm, FinishAnugaAlgorithm)
from .algorithms_tools import TOOL_ALGORITHMS      # noqa: E402  (they build on _Base)
from .algorithms_hydrology import HYDROLOGY_ALGORITHMS          # noqa: E402
from .algorithms_adequacy import ADEQUACY_ALGORITHMS          # noqa: E402
from .algorithms_consequences import CONSEQUENCE_ALGORITHMS     # noqa: E402
from .algorithms_ndhazard import NDHAZARD_ALGORITHMS           # noqa: E402
from .algorithms_report import REPORT_ALGORITHMS                # noqa: E402
from .algorithms_hecras import HECRAS_ALGORITHMS                # noqa: E402
from .algorithms_probabilistic import PROBABILISTIC_ALGORITHMS  # noqa: E402
from .algorithms_animation import ANIMATION_ALGORITHMS          # noqa: E402
from .algorithms_verification import VERIFICATION_ALGORITHMS    # noqa: E402
from .algorithms_provenance import PROVENANCE_ALGORITHMS        # noqa: E402
from .algorithms_selftest import SELFTEST_ALGORITHMS            # noqa: E402
from .algorithms_nested import NESTED_ALGORITHMS                # noqa: E402
from .algorithms_chain import CHAIN_ALGORITHMS                  # noqa: E402  3.10.67
from .algorithms_dem import DEM_ALGORITHMS                      # noqa: E402
ALGORITHMS = (CORE_ALGORITHMS + NESTED_ALGORITHMS + PROBABILISTIC_ALGORITHMS + TOOL_ALGORITHMS + HYDROLOGY_ALGORITHMS + ADEQUACY_ALGORITHMS
              + CONSEQUENCE_ALGORITHMS + NDHAZARD_ALGORITHMS + ANIMATION_ALGORITHMS + REPORT_ALGORITHMS
              + HECRAS_ALGORITHMS + PROVENANCE_ALGORITHMS + VERIFICATION_ALGORITHMS
              + SELFTEST_ALGORITHMS + CHAIN_ALGORITHMS + DEM_ALGORITHMS)
