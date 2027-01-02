# -*- coding: utf-8 -*-
"""Road / rail overtopping on the centreline crown (DWR-2801 review, Hazard 2.18.65).

REG_05.2026 5.2.1.2 / 5.2.1.3 count a road or railroad that is OVERTOPPED. Up to 2.18.64 a
stretch counted wherever the 30 m 'Depth (Max)' raster was wet under the line, so a cell
holding the embankment toe, or a bridge cut, counted as the track or road being overtopped:
in DWR-2801 all 9 BNSF stretches were toe cells 2.6 - 8.7 ft below the 1 m track crest, or
bridge cuts, and a 0.03 ft cell with no arrival time counted as well.

A wet stretch is now overtopped only where the maximum water surface is above the CROWN on
the line's centreline (the L13 rule: WSE (Max) - the 1 m DEM on the centreline), read with the
Runner's road_profile (vendored here, Runner 3.10.90 / PR #198):

* the centreline of the wet stretch, plus EXTEND_M of the line past each end (so the deck
  stand-in has its approaches and an opening its shoulders), at 1 m steps;
* crown = the run's own 1 m DEM (run_report.json settings.input_files.DEM, in its recorded
  elevation unit), WSE = 'WSE (Max).tif' next to the depth raster;
* bridges and notches of the run (structures.json, cut through the embankment as open
  channels) are read against a deck stand-in from the approaches, as the Runner's ND 5.2
  road check (cut_corridors / deck_standin); culverts are not masked (buried: the DEM is the
  road over them);
* wet points with no 1 m surface or no WSE take the depth raster there.

Before that, a stretch is skipped when its deepest grid depth is below ARRIVAL_FT (0.1 ft,
the Runner's arrival depth) or, when an arrival raster is given, it has no arrival time (the
flood never reached the arrival depth there).

When the run has no WSE raster or no 1 m DEM with a recorded unit (a HEC-RAS plan, user
rasters, an older run, a geographic analysis CRS), the depth raster is used as before and
every stretch's Depth_Basis / Notes say so.

Pure GDAL + numpy (no QGIS): the callers give the depth reader for the fallback points."""
import json
import math
import os
import re

import numpy as np

from . import road_profile as RP

FT = 0.3048
US_FT = 1200.0 / 3937.0
ARRIVAL_FT = 0.1             # Runner ARRIVAL_FT: shallower grid depth is not counted
EXTEND_M = 60.0              # centreline read this far past each end of a wet stretch
WSE_NAME = "WSE (Max).tif"

BASIS_CROWN = "WSE - 1 m centreline crown"
BASIS_RASTER = "depth raster (centreline points with no 1 m crown / WSE)"
BASIS_GRID = "depth raster (no crown check)"

DECISION_COUNTED = "counted"
DECISION_SHALLOW = "skipped: grid depth below {:g} ft".format(ARRIVAL_FT)
DECISION_NO_ARRIVAL = "skipped: no arrival time"   # no longer returned (2.22.2), kept for imports
# 2.22.2 (fulltest 2026-10-30, ND00199): a wet stretch the arrival raster has no value on is
# no longer skipped. A partial arrival raster (DWR-2801: ~14 % of the wet cells) dropped every
# such road, and ndhazard:classify fell to Low where the reference is High. It is now decided on
# depth / velocity (and the crown check) like any other stretch and flagged 'arrival unknown'.
NOTE_ARRIVAL_UNKNOWN = ("arrival unknown: the arrival raster has no value on this wet stretch; "
                        "counted on depth / velocity with no warning time (conservative)")
DECISION_BELOW_CROWN = "skipped: WSE not above the centreline crown"
# 2.31.0 (DWR-2801): channel water under a rail / road bridge is not inundation of the
# track or deck. Reported so the engineer can see the wet sample.
DECISION_UNDER_BRIDGE = "under bridge, dry deck"
NOTE_UNDER_BRIDGE = ("under bridge, dry deck: channel water under the bridge; the water "
                     "surface does not reach the deck or approach crown")
NOTE_UNDER_BRIDGE_NO_CROWN = ("under bridge, dry deck: mapped bridge and no WSE / 1 m DEM "
                              "to compare the deck - not counted as inundation; verify the "
                              "deck is dry")
# OSM / NBI / NARN bridge match: samples this close to a mapped bridge point (or half the
# structure length, whichever is larger) lie on the bridge.
BRIDGE_MATCH_FT = 200.0
BRIDGE_MATCH_PAD_FT = 30.0
BRIDGE_SNAP_FT = 50.0        # the line itself must pass this close to the mapped point
DEG_M = 111320.0             # metres per degree of latitude
# #791 follow-up: a run of nodata_dry_review samples with no wet run beside it on the line is
# not a wet stretch (depth NoData scored dry) but it is shown in Line_Crown_Check, since the
# hole - the channel cut under a bridge / culvert, typically - is where the line may actually
# be overtopped. Not counted; the row is the reviewer's pointer.
DECISION_NODATA_DRY = "not sampled: depth NoData scored dry (nodata_dry_review)"


def _json(path):
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
        return got
    except (OSError, ValueError):
        return None


def dem_unit(rep):
    """Metres per unit of the run's DEM from run_report.json (dem_z_to_m, else its units
    note), or None: no guess (the caller falls back to the depth raster)."""
    try:
        if rep.get("dem_z_to_m"):
            return float(rep["dem_z_to_m"])
    except (TypeError, ValueError):
        return None
    note = str(rep.get("dem_elevation_units") or "").strip().lower()
    if note.startswith("us survey feet"):
        return US_FT
    if note.startswith("feet"):
        return FT
    if note.startswith("metres") or note.startswith("meters"):
        return 1.0
    return None


def _srs(text):
    from osgeo import osr
    sr = osr.SpatialReference()
    t = str(text or "")
    if t.upper().startswith("EPSG:"):
        sr.ImportFromEPSG(int(t.split(":")[1].split()[0]))
    else:
        sr.SetFromUserInput(t)
    try:
        sr.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    except AttributeError:
        pass
    return sr


def structures_in_crs(structs, work_crs, crs_wkt):
    """(structures.json dicts with their lines moved from the run's work CRS to `crs_wkt`,
    note) - as the Runner's algorithms_ndhazard.structures_in_raster_crs."""
    structs = [s for s in structs or [] if isinstance(s, dict)]
    if not structs or not work_crs or not crs_wkt:
        return structs, ""
    try:
        from osgeo import osr
        src, dst = _srs(work_crs), _srs(crs_wkt)
        if src.IsSame(dst):
            return structs, ""
        tf = osr.CoordinateTransformation(src, dst)
        out = []
        for s in structs:
            d = dict(s)
            line = np.asarray(s.get("line") or [], dtype=float).reshape(-1, 2)
            d["line"] = [list(p[:2]) for p in tf.TransformPoints(line.tolist())] \
                if len(line) else []
            out.append(d)
        return out, "structures.json lines moved from {} into the analysis CRS".format(
            str(work_crs)[:40])
    except Exception as ex:                                     # noqa - reported
        return [], "structures.json lines could not be moved ({}); no bridge cut used".format(ex)


class CrownSource(object):
    """The run's WSE (Max) (ft) and 1 m DEM (m) read at analysis-CRS points, and its bridge /
    notch cut corridors in the analysis CRS. close() releases the rasters."""

    def __init__(self, wse, dem, cuts, unit_m, info):
        self.wse, self.dem, self.cuts, self.unit_m, self.info = wse, dem, cuts, unit_m, info

    def close(self):
        for r in (self.wse, self.dem):
            try:
                r.cache.clear()
                r.band = r.ds = None
            except Exception:
                pass

    def wse_ft(self, xy):
        w = np.asarray(self.wse(xy), dtype=float)
        return np.where(w > -9990.0, w, np.nan)


def _unit_m(crs_wkt):
    sr = _srs(crs_wkt)
    if not sr.IsProjected():
        return None
    return float(sr.GetLinearUnits() or 1.0)


def metres_per_unit(crs_wkt, lat=None):
    """Metres per CRS unit. Projected: the linear unit. Geographic: metres per degree of
    longitude at `lat` (default 45 deg), so a 200 ft bridge radius is not 61 degrees."""
    mx, _my = ground_scales(crs_wkt, lat)
    return mx


def _is_web_mercator(sr, crs_wkt):
    try:
        auth = (sr.GetAuthorityName() or "") + ":" + (sr.GetAuthorityCode() or "")
        if auth.upper() in ("EPSG:3857", "EPSG:900913", "EPSG:102100", "EPSG:102113",
                            "EPSG:3785"):
            return True
    except Exception:
        pass
    t = str(crs_wkt or "").lower()
    return "pseudo-mercator" in t or "pseudo mercator" in t or "web mercator" in t \
        or "3857" in t


def ground_scales(crs_wkt, lat=None):
    """(mx, my) ground metres per CRS unit in x and y.

    Geographic: x shrinks with cos(latitude), y is ~111320 m/deg. Web Mercator map
    metres are stretched by 1/cos(latitude). Other projected CRS: the linear unit."""
    try:
        lat = 45.0 if lat is None else float(lat)
    except (TypeError, ValueError):
        lat = 45.0
    c = max(0.2, abs(math.cos(math.radians(lat))))
    sr = _srs(crs_wkt)
    if sr.IsGeographic():
        return DEG_M * c, DEG_M
    u = float(sr.GetLinearUnits() or 1.0)
    if _is_web_mercator(sr, crs_wkt):
        return u * c, u * c
    return u, u


def relocate_in_folder(path, folder):
    """`path` as recorded by another machine (or a moved run folder), found under the dam
    folder: the longest tail of the recorded path (split at '/' and '\\', so a Windows path is
    read on Linux / macOS too) that exists under the folder. None when none does. The Runner's
    algorithms_ndhazard.relocate_in_folder (Runner 3.10.90, PR #198 review)."""
    if not path or not folder:
        return None
    parts = [p for p in re.split(r"[\\/]+", str(path)) if p and not p.endswith(":")]
    for i in range(len(parts)):
        cand = os.path.join(folder, *parts[i:])
        if os.path.isfile(cand):
            return cand
    return None


def run_dem(rep, folder):
    """(DEM path or None, note) of the run's own 1 m DEM (run_report.json
    settings.input_files.DEM). When the recorded path does not exist here (the run folder was
    copied from another computer, or moved), the DEM is looked for under the dam folder, as the
    Runner's road_dem_of does, and the note says so."""
    dem = ((rep.get("settings") or {}).get("input_files") or {}).get("DEM")
    if not dem:
        return None, ""
    if os.path.exists(dem):
        return dem, ""
    found = relocate_in_folder(dem, folder)
    if found is None:
        return None, ""
    return found, "the recorded DEM {} does not exist here: read {} (relative to the dam " \
        "folder)".format(dem, found)


def open_source(depth_path, crs_wkt, wse_path=None):
    """(CrownSource or None, note). The run is the Runner result next to the depth raster:
    WSE (Max).tif (or `wse_path`) and _breach_model/run_report.json's DEM / structures.json.
    None with the reason when anything needed is missing (the depth raster is used)."""
    if not depth_path:
        return None, "no depth raster path"
    folder = os.path.dirname(os.path.abspath(str(depth_path)))
    wse = wse_path or os.path.join(folder, WSE_NAME)
    if not os.path.isfile(wse):
        return None, "no '{}' next to the depth raster".format(WSE_NAME)
    rep = _json(os.path.join(folder, "_breach_model", "run_report.json"))
    if not isinstance(rep, dict):
        return None, "no Runner run_report.json (_breach_model) next to the depth raster"
    st = rep.get("settings") or {}
    dem, dnote = run_dem(rep, folder)
    if dem is None:
        rec = (st.get("input_files") or {}).get("DEM")
        return None, "the run's 1 m DEM ({}) is not on this computer".format(rec or "none recorded")
    z = dem_unit(rep)
    if z is None:
        return None, "run_report.json records no DEM elevation unit (a run before Runner 3.10.16)"
    unit_m = _unit_m(crs_wkt)
    if unit_m is None:
        return None, "the analysis CRS is not projected"
    try:
        wr = RP.PointDEM(wse, 1.0, crs_wkt)
        dr = RP.PointDEM(dem, z, crs_wkt)
    except Exception as ex:                                     # noqa - reported
        return None, "WSE / DEM could not be opened ({})".format(ex)
    structs = _json(os.path.join(folder, "_breach_model", "structures.json"))
    structs, snote = structures_in_crs(structs if isinstance(structs, list) else [],
                                       rep.get("work_crs"), crs_wkt)
    cell = st.get("cell_size_m") or 30.0
    cuts = RP.cut_corridors(structs, float(cell), unit_m=unit_m)
    snote = "; ".join(n for n in (dnote, snote) if n)
    info = {"wse": wse, "dem": dem, "dem_z_to_m": z, "cuts": len(cuts),
            "structures_note": snote, "cell_m": cell}
    return CrownSource(wr, dr, cuts, unit_m, info), \
        "centreline crown check: WSE '{}' - 1 m DEM '{}' (x{:g} m), {} bridge / notch cut(s)" \
        "{}".format(os.path.basename(wse), os.path.basename(dem), z, len(cuts),
                    "; " + snote if snote else "")


def _along(line):
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(line, axis=0).T))]) \
        if len(line) > 1 else np.zeros(1)


def _mask_runs(mask):
    """(start, end) inclusive index pairs of True runs in `mask`."""
    runs, start = [], None
    for i, w in enumerate(mask):
        if w and start is None:
            start = i
        elif not w and start is not None:
            runs.append((start, i - 1))
            start = None
    if start is not None:
        runs.append((start, len(mask) - 1))
    return runs


def point_cut(x, y, half, name=""):
    """A cut corridor around one point (a mapped bridge with no channel line)."""
    return (np.array([[float(x), float(y)]], dtype=float), float(half), str(name or "bridge"))


def bridge_radius(unit_m, span_ft=None, match_ft=BRIDGE_MATCH_FT, pad_ft=BRIDGE_MATCH_PAD_FT):
    """Match / cut radius in CRS units: at least `match_ft`, or half the structure length
    plus `pad_ft` when the length is known."""
    u = float(unit_m or 1.0)
    half_ft = float(match_ft)
    try:
        span = float(span_ft)
        if math.isfinite(span) and span > 0:
            half_ft = max(half_ft, 0.5 * span + float(pad_ft))
    except (TypeError, ValueError):
        pass
    return (half_ft * FT) / u


def _scales(unit_m, scales):
    if scales is not None:
        return float(scales[0]), float(scales[1])
    u = float(unit_m or 1.0)
    return u, u


def _min_dist_m(xs, ys, bx, by, mx, my):
    """Ground-metre distance from point (bx, by) to the polyline (xs, ys)."""
    xs = np.asarray(xs, dtype=float) * mx
    ys = np.asarray(ys, dtype=float) * my
    bx, by = float(bx) * mx, float(by) * my
    if not len(xs):
        return float("inf")
    if len(xs) == 1:
        return float(np.hypot(xs[0] - bx, ys[0] - by))
    best = float("inf")
    for i in range(len(xs) - 1):
        x0, y0, x1, y1 = xs[i], ys[i], xs[i + 1], ys[i + 1]
        dx, dy = x1 - x0, y1 - y0
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 <= 0 else max(0.0, min(1.0, ((bx - x0) * dx + (by - y0) * dy) / L2))
        best = min(best, float(np.hypot(x0 + t * dx - bx, y0 + t * dy - by)))
    return best


def _line_snaps_to_bridge(b, unit_m, line_xy, xs, ys, scales=None):
    """True when this line (or, with no line, the wet samples) passes within
    BRIDGE_SNAP_FT of the mapped bridge point. A parallel line farther away is not
    on the bridge."""
    mx, my = _scales(unit_m, scales)
    snap_m = BRIDGE_SNAP_FT * FT
    try:
        bx, by = float(b["x"]), float(b["y"])
    except (KeyError, TypeError, ValueError):
        return False
    if line_xy is not None:
        line_xy = np.asarray(line_xy, dtype=float).reshape(-1, 2)
        return _min_dist_m(line_xy[:, 0], line_xy[:, 1], bx, by, mx, my) <= snap_m + 1e-9
    return _min_dist_m(xs, ys, bx, by, mx, my) <= snap_m + 1e-9


def stretch_on_bridge(xs, ys, bridges, carries, unit_m=1.0, line_xy=None, scales=None):
    """True when any sample (xs, ys) lies on a mapped bridge that carries `carries`
    ('rail' or 'road'). The line must pass within BRIDGE_SNAP_FT of the mapped point
    so a parallel road or rail is not taken for the bridge. `bridges`: dicts with x, y,
    carries ('rail' / 'road' / 'any'), optional span_ft / radius (CRS units)."""
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    if not len(xs) or not bridges:
        return False
    want = str(carries or "").lower()
    for b in bridges:
        kind = str(b.get("carries") or "any").lower()
        if kind not in (want, "any", ""):
            continue
        if not _line_snaps_to_bridge(b, unit_m, line_xy, xs, ys, scales):
            continue
        try:
            bx, by = float(b["x"]), float(b["y"])
        except (KeyError, TypeError, ValueError):
            continue
        mx, my = _scales(unit_m, scales)
        r_m = b.get("radius_m")
        if r_m is None:
            r_m = bridge_radius(1.0, b.get("span_ft"))
        d = np.hypot((xs - bx) * mx, (ys - by) * my)
        if np.any(d <= float(r_m) + 1e-9):
            return True
    return False


def cuts_for_bridges(bridges, carries, unit_m=1.0, line_xy=None, scales=None):
    """Cut corridors of the mapped bridges that carry `carries`. With `line_xy`, only
    bridges this line snaps to."""
    out = []
    want = str(carries or "").lower()
    dummy = np.zeros(0)
    for b in bridges or []:
        kind = str(b.get("carries") or "any").lower()
        if kind not in (want, "any", ""):
            continue
        if line_xy is not None and not _line_snaps_to_bridge(
                b, unit_m, line_xy, dummy, dummy, scales):
            continue
        try:
            bx, by = float(b["x"]), float(b["y"])
        except (KeyError, TypeError, ValueError):
            continue
        mx, my = _scales(unit_m, scales)
        r_m = bridge_radius(1.0, b.get("span_ft"))
        # CRS radius that covers r_m on the ground on both axes
        r = r_m / max(min(mx, my), 1e-12)
        out.append(point_cut(bx, by, r, b.get("id") or b.get("name") or "bridge"))
    return out


def rail_opening_cuts(src, seg):
    """Cut corridors of bare-earth openings on a rail centreline (deck stripped from the
    1 m DEM). A rail opening with high approaches is a bridge even when OSM / NBI /
    structures.json do not name it; a road sag over a coulee is left to the mapped-bridge
    test, because that sag is the road."""
    if src is None:
        return []
    seg = np.asarray(seg, dtype=float).reshape(-1, 2)
    if len(seg) < 3:
        return []
    u = float(src.unit_m or 1.0)
    pts = RP.densify(seg, RP.STEP_M / u)
    if len(pts) < 3:
        return []
    try:
        z = np.asarray(src.dem(pts), dtype=float)
    except Exception:                                           # noqa - no opening mask
        return []
    s = _along(pts) * u
    px = float(getattr(src.dem, "pixel_m", None) or 1.0)
    mask, _runs = RP.openings(s, z, baseline_m=max(RP.OPENING_BASELINE_M, 2.0 * px))
    cuts = []
    pad = RP.OPENING_PAD_M / u
    for i, j in _mask_runs(mask):
        piece = pts[i:j + 1]
        if len(piece) == 1:
            piece = np.vstack([piece, piece])
        cuts.append((piece, pad, "rail opening"))
    return cuts


def bridges_from_records(records, unit_m=1.0):
    """Mapped bridges from Hazard facility crossing records (analysis CRS). Culverts and
    fords are left out: the DEM is the road over a culvert, and a ford is meant to be wet."""
    out = []
    u = float(unit_m or 1.0)
    for r in records or []:
        if not isinstance(r, dict):
            continue
        cat = str(r.get("category") or "").lower()
        if "culvert" in cat or "ford" in cat or "low-water" in cat or "low water" in cat:
            continue
        carries = str(r.get("carries") or "").lower()
        if not carries:
            if "rail" in cat:
                carries = "rail"
            elif "bridge" in cat:
                carries = "road"
            else:
                continue
        if "bridge" not in cat and carries not in ("rail", "road"):
            continue
        x = r.get("x")
        y = r.get("y")
        g = r.get("geom")
        if (x is None or y is None) and g is not None:
            try:
                pt = g.asPoint()
                x, y = pt.x(), pt.y()
            except Exception:
                try:
                    c = g.centroid().asPoint()
                    x, y = c.x(), c.y()
                except Exception:
                    continue
        try:
            x, y = float(x), float(y)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        span = r.get("span_ft") or r.get("struct_len_ft")
        out.append({"x": x, "y": y, "carries": carries, "span_ft": span,
                    "radius": bridge_radius(u, span),
                    "id": r.get("struct_no") or r.get("name") or "",
                    "name": r.get("name") or ""})
    return out


def check_stretch(src, pts, i0, i1, depth_ft=None, extend_m=EXTEND_M, extra_cuts=(),
                  rail=False, on_bridge=False, hole_beside=False):
    """Centreline crown check of the wet run pts[i0..i1] of the densified line part `pts`
    (analysis CRS). Returns a dict: basis, overtop_ft (>= 0), freeboard_ft (crown - WSE at the
    least-freeboard point; negative when overtopped), crown_ft / wse_ft there, x, y, n_cut,
    n_opening_unmatched, how; basis BASIS_GRID with a note when nothing could be read.

    2.31.0: `extra_cuts` are mapped OSM / NBI / NARN bridges; on a railroad, bare-earth
    openings are read on the approach crown as well. On a mapped bridge the depth raster
    is not used (it is the channel under the deck): the stretch is overtopped where any point
    shows it, and dry only when every wet point has a crown and a WSE and no NoData hole may
    lie next to the stretch (`hole_beside`). The half steps past the wet samples lie in dry
    cells (no WSE) and are left out, except beside such a hole.

    `on_bridge` with no mapped bridge (the feature itself is tagged): the deck is read over the
    bare-earth openings. With none found the DEM may be the channel bed, so every point of the
    stretch, half steps included, must have a WSE before water over it counts."""
    pts = np.asarray(pts, dtype=float).reshape(-1, 2)
    s = _along(pts)
    u = src.unit_m
    ext = extend_m / u
    a = int(np.searchsorted(s, s[i0] - ext, side="left"))
    b = int(np.searchsorted(s, s[i1] + ext, side="right")) - 1
    seg = pts[max(0, a):max(b, i1) + 1]
    seg_s = s[max(0, a):max(b, i1) + 1]
    # the stretch: from half-way to the dry sample before it to half-way to the one after
    lo = 0.5 * (s[i0] + s[i0 - 1]) if i0 > 0 else s[i0]
    hi = 0.5 * (s[i1] + s[i1 + 1]) if i1 + 1 < len(s) else s[i1]
    base = seg_s[0]

    def wet(xy):
        _d, al = RP.cond.polyline_distance(xy[:, 0], xy[:, 1], seg)
        al = al + base
        inside = (al >= lo - 1e-9) & (al <= hi + 1e-9)
        if deck_like and not hole_beside and not no_deck:
            inside &= ((al >= s[i0]) & (al <= s[i1])) | np.isfinite(src.wse_ft(xy))
        return inside

    cuts = list(src.cuts or []) + list(extra_cuts or [])

    def no_cut():
        return not (cuts and np.any(RP.corridor_gap(pts[i0:i1 + 1], cuts) <= 0.0))

    opening_cuts = rail_opening_cuts(src, seg) if rail or (on_bridge and no_cut()) else []
    cuts.extend(opening_cuts)
    no_deck = on_bridge and no_cut()
    # Channel water under a deck must not be taken from the depth raster.
    deck_like = bool(on_bridge or opening_cuts)
    try:
        res = RP.road_crown_depth([seg], src.wse_ft, src.dem, wet=wet, cuts=cuts,
                                  depth_ft=(lambda xy: np.zeros(len(xy))) if deck_like
                                  else depth_ft, unit_m=u)
    except Exception as ex:                                     # noqa - reported
        return {"basis": BASIS_GRID, "note": "crown check failed ({})".format(ex)}
    unread = (on_bridge and hole_beside) or (
        res and res["n_nowse"] + res["n_nodem"] + res["n_no_approach"])
    if res is None or res.get("freeboard_ft") is None or (
            deck_like and unread and (no_deck or not res["depth_ft"] > 0.0)):
        return {"basis": BASIS_GRID,
                "note": "no wet centreline point with both a 1 m crown and a WSE"}
    out = {"overtop_ft": float(res["depth_ft"]), "freeboard_ft": float(res["freeboard_ft"]),
           "x": res["x"], "y": res["y"], "n_cut": res["n_cut"], "n_opening": res["n_opening"],
           "n_opening_unmatched": res["n_opening_unmatched"],
           "how": res["how"].replace("from the depth raster", "left out") if deck_like
           else res["how"],
           "crown_ft": None, "wse_ft": None}
    rp = res.get("raster_points_ft")
    # the depth raster governs only where it gives water over the line that the crown does not
    # On a bridge / railroad the raster is the channel under the deck: keep the crown.
    use_raster = (not deck_like and rp is not None and rp > 0.0
                  and rp > -res["freeboard_ft"])
    out["basis"] = BASIS_RASTER if use_raster else BASIS_CROWN
    # crown / WSE at the least-freeboard centreline point (the crown is the road surface
    # there: the DEM, or the deck stand-in inside a bridge / notch cut)
    bx, by = res.get("best_x", res["x"]), res.get("best_y", res["y"])
    w = float(src.wse_ft(np.array([[bx, by]], dtype=float))[0])
    if math.isfinite(w):
        out["wse_ft"] = w
        out["crown_ft"] = w + float(res["freeboard_ft"])
        out["x"], out["y"] = (res["x"], res["y"]) if out["basis"] == BASIS_RASTER else (bx, by)
    # A structures.json cut on an intact embankment is still a crown check (toe cells),
    # not a dry deck. Dry deck: mapped bridge, or a rail opening whose DEM is the channel.
    out["rail_opening"] = bool(opening_cuts)
    out["under_bridge"] = bool(on_bridge or opening_cuts) and not out["overtop_ft"] > 0.0
    return out


def line_check(st, arrival_ok, src=None, pts=None, i0=0, i1=0, depth_ft=None,
               on_bridge=False, extra_cuts=(), rail=False):
    """(decision, crown dict or None) of one wet stretch (a linear._stretches dict, before it
    is counted): below ARRIVAL_FT -> skipped; else, with a CrownSource, counted only when the
    centreline overtopping is above 0. A stretch with no arrival time (when there is an arrival
    raster) is decided the same way (2.22.2); see arrival_unknown().

    2.31.0: a sample on a bridge (mapped OSM / NBI / NARN, or a rail crown / deck check) is
    counted only when the water surface reaches the deck or approach crown; otherwise the
    decision is DECISION_UNDER_BRIDGE."""
    if not (st.get("max_depth") or 0.0) >= ARRIVAL_FT:
        return DECISION_SHALLOW, None
    if src is None or pts is None:
        if on_bridge:
            return DECISION_UNDER_BRIDGE, {"basis": BASIS_GRID, "note": NOTE_UNDER_BRIDGE_NO_CROWN,
                                           "under_bridge": True}
        return DECISION_COUNTED, None
    c = check_stretch(src, pts, i0, i1, depth_ft, extra_cuts=extra_cuts, rail=rail,
                      on_bridge=on_bridge, hole_beside=bool(st.get("hole_beside")))
    dry_deck = bool(on_bridge or c.get("under_bridge") or c.get("rail_opening"))
    if c.get("basis") in (BASIS_CROWN, BASIS_RASTER) and not c.get("overtop_ft", 0.0) > 0.0:
        if dry_deck:
            c["note"] = NOTE_UNDER_BRIDGE + (("; " + c["note"]) if c.get("note") else "")
            return DECISION_UNDER_BRIDGE, c
        return DECISION_BELOW_CROWN, c
    if (on_bridge or c.get("rail_opening")) and c.get("basis") == BASIS_GRID:
        c["note"] = NOTE_UNDER_BRIDGE_NO_CROWN
        c["under_bridge"] = True
        return DECISION_UNDER_BRIDGE, c
    return DECISION_COUNTED, c


def arrival_unknown(st, arrival_ok):
    """True when there is an arrival raster but it has no value on the wet stretch `st`."""
    return bool(arrival_ok) and st.get("arrival") is None


# --- 2.18.69 (DWR-3034 review, item 8): crossing depth in the channel on the 1 m DEM --------
CHANNEL_STEP_M = 1.0         # the 1 m DEM is read on this grid around the crossing point
BASIS_CHANNEL = "WSE (Max) - lowest 1 m ground within {:g} ft"
BASIS_CHANNEL_NONE = "no 1 m channel depth: {}"


def channel_depth(src, x, y, radius_ft, step_m=CHANNEL_STEP_M):
    """Depth in the channel at a crossing point (x, y in the analysis CRS) on the run's 1 m
    DEM: the deepest WSE (Max) - 1 m ground over a step_m grid within radius_ft of the point
    (the thalweg the 30 m 'Depth (Max)' cell averages away - DWR-3034: a ford read 3.24 ft on
    its 30 m cell, ~9.4 ft over the 1 m channel bed). For a ford or a culvert road it is the
    water over the crossing; under a bridge it is the channel below the deck, not overtopping.
    Returns {"depth_ft", "bed_ft", "wse_ft", "x", "y", "n"} or None when no point inside the
    radius has both a 1 m ground and a WSE with water above the ground."""
    if src is None or x is None or y is None:
        return None
    u = float(src.unit_m or 1.0)
    r = float(radius_ft) * FT / u
    st = float(step_m) / u
    n = int(math.floor(r / st))
    off = np.arange(-n, n + 1, dtype=float) * st
    gx, gy = np.meshgrid(off, off)
    keep = gx * gx + gy * gy <= r * r + 1e-9
    xy = np.column_stack([gx[keep] + float(x), gy[keep] + float(y)])
    ground = np.asarray(src.dem(xy), dtype=float) / FT
    wse = src.wse_ft(xy)
    d = wse - ground
    ok = np.isfinite(d) & (d > 0.0)
    if not ok.any():
        return None
    i = int(np.flatnonzero(ok)[np.argmax(d[ok])])
    return {"depth_ft": float(d[i]), "bed_ft": float(ground[i]), "wse_ft": float(wse[i]),
            "x": float(xy[i, 0]), "y": float(xy[i, 1]), "n": int(ok.sum())}
