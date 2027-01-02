"""Culverts the model can use.

A county inventory is surveyed. A road crossing a channel or a depression is
only a guess: the name starts with 'guess:' and surveyed is false. A guess is
not a culvert that was measured.

Inventory matching (3.x, culvert matching): a guess within MATCH_M (75 m by default,
an engineer's screening value) of an inventory culvert takes that culvert's real size:
span, rise, barrels and shape are copied, source becomes "NDDOT <BRIDGE_ID>" (or
"NBI <structure number>"), surveyed becomes True and match_m records the distance.
The NDDOT bridge inventory's CULVERT text ("DOUBLE, 10X7X88' RCB") is read with ND Dam
Hazard's parser (nddot_text.py, a verbatim copy). NBI records are culverts when item
43B (STRUCTURE_TYPE_043B) is 19 and bridges otherwise; bridges never size a guess.
NDDOT Center Line Pipes (CLP; every pipe under a state highway, NAD83 lon/lat; download
https://www.dot.nd.gov/gis/downloads/centerlinepipes.gdb.zip, refreshed weekly, convert the
FileGDB to a GeoPackage, e.g. ogr2ogr -f GPKG clp.gpkg centerlinepipes.gdb) are detected by
their fields (DIAMETER_E with PIPE_DESC / ROUTE_MEASURE / LEFT_ELEV_E); see clp_record.
Priority when several records are within the match distance: NDDOT bridge inventory, then
CLP, then NBI (no rise, no shape), then CLP records whose LOC_ERROR is not "NO ERROR" (their
position is not trusted); distance decides within a rank.
A guess near a structure from the STRUCTURES layer is dropped: that crossing is
already modelled. Matched guesses are cut into the DEM only when the engineer asks
for it (Settings.culvert_burn_matched).

3.204.0: an optional user culvert layer (USER_CULVERTS / layers.user_culverts /
RunSettings.user_culverts) is merged with the inventory. Empty by default, so a run
that does not name one is unchanged. User records within USER_DEDUP_M (the same 75 m
as CULVERT_MATCH_M unless the run sets another match distance) of an inventory
culvert replace that inventory record. See user_record for the attribute schema.

3.14.0 (DWR-10554 run on main 33a93c0; PierreD, 2026-11-03): unmatched guesses are cut into the
DEM too, as GUESSED / UNVERIFIED culverts (Settings.culvert_burn_guesses, on by default; the
Processing tool's CULVERT_BURN_GUESSES). They use the same cut as a matched guess - the line
along the channel through the crossing (burn_line), lengthened to BURN_MIN_CELLS model cells,
inverts from the lowest LiDAR ground at each end (lidar_inverts) - at the guess size (one
1.2 x 0.9 m box). guess_structures returns them with source "guess", surveyed False and the
name still starting with 'guess:'. Before 3.14.0 they were only listed in
culvert_candidates.csv and had no effect on the flow.
"""

import math

from . import nddot_text as _nt
# Boann 10.10.0: the crossing finder and the barrel line live in Boann's grid package
# (crossings.py), the one copy a standalone Boann case, this Runner and the HEC-RAS export share
from .metalterrain import crossings as _X
from .metalterrain.crossings import (guess_crossings, burn_line, BURN_MARGIN_M,
                                     dist_to_line as _dist_to_line, mid as _mid)
_SHARED = (guess_crossings, BURN_MARGIN_M)       # kept as this module's names

FT = 0.3048
MATCH_M = 75.0                 # default guess-to-inventory match distance (m)
USER_DEDUP_M = MATCH_M         # 3.204.0: user vs inventory, same crossing; user wins
USER_SOURCE = "user"
NBI_CULVERT_43B = "19"         # NBI item 43B: 19 = culvert


def write_candidates_csv(path, rows):
    """Write road-crossing guesses. They are not surveyed and are not model structures.
    3.138.0: crossing_source / crossing_type / crossing_m say which SARP / USGS crossing point
    placed or typed the row (blank when none)."""
    import os
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("name,kind,shape,width_m,height_m,barrels,source,surveyed,match_m,"
                 "x1,y1,x2,y2,note,on_dam,crossing_source,crossing_type,crossing_m\n")
        for s in rows or []:
            line = [] if s.get("line") is None else list(s.get("line"))  # may be an ndarray
            a = line[0] if line else ("", "")
            b = line[-1] if line else ("", "")
            fh.write("{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}\n".format(
                (s.get("name") or "").replace(",", ";"), s.get("kind") or "culvert",
                s.get("shape") or "", s.get("width_m"), s.get("height_m"),
                s.get("barrels") or "", s.get("source") or "guess",
                "yes" if s.get("surveyed") else "no",
                "" if s.get("match_m") is None else round(float(s["match_m"]), 1),
                a[0], a[1], b[0], b[1],
                (s.get("note") or "not surveyed").replace(",", ";"),
                "yes" if s.get("on_dam") else "no",
                (s.get("crossing_source") or "").replace(",", ";"), s.get("crossing_type") or "",
                "" if s.get("crossing_m") is None else s["crossing_m"]))
    return path


def from_inventory(rows):
    """Mark inventory culverts as surveyed. Rows are dicts with a line."""
    out = []
    for i, row in enumerate(rows or []):
        item = dict(row)
        item["kind"] = item.get("kind") or "culvert"
        item["source"] = "inventory"
        item["surveyed"] = True
        item["name"] = item.get("name") or "inventory culvert {}".format(i + 1)
        out.append(item)
    return out


# ---------------------------------------------------------------- inventory --
def _low(props):
    return {str(k).lower(): v for k, v in (props or {}).items()}


def _runner_shape(shape):
    """The Runner models box and pipe; an arch is a box of its span and rise."""
    return "pipe" if shape == "pipe" else "box"


def nbi_is_culvert(design_43b):
    """NBI item 43B = 19 is a culvert; every other main structure type is a bridge."""
    return str(design_43b or "").strip().strip("'").lstrip("0") == NBI_CULVERT_43B


def inventory_record(props, xy):
    """One inventory point as {"x", "y", "id", "source", "kind", "span_ft", "rise_ft",
    "barrels", "shape", "notes"} from NDDOT bridge inventory fields (BRIDGE_ID,
    DESIGNMAINDESC, CULVERT, TOTAL_SPANS, LENGTH_ENG) or NBI fields (STRUCTURE_NUMBER_008,
    STRUCTURE_TYPE_043B, MAIN_UNIT_SPANS_045, MAX_SPAN_LEN_MT_048, SERVICE_UND_042B); a SARP
    (sarpid) or USGS (stream_crossing_id) crossing point is a crossing_record (kind "crossing",
    no size); None for anything else."""
    p = _low(props)
    if "sarpid" in p or "stream_crossing_id" in p:
        return crossing_record(props, xy)               # 3.138.0: SARP / USGS crossing points
    rec = {"x": float(xy[0]), "y": float(xy[1]), "span_ft": None, "rise_ft": None,
           "barrels": None, "shape": None, "notes": []}
    if "diameter_e" in p and ("pipe_desc" in p or "route_measure" in p or "left_elev_e" in p):
        return clp_record(props, xy)
    if "bridge_id" in p:
        bid = _nt._txt(p.get("bridge_id"))
        design = _nt._txt(p.get("designmaindesc"))
        ctext = _nt._txt(p.get("culvert"))
        is_culv = "culvert" in design.lower() or (not design and bool(ctext))
        rec.update(id=bid, source="NDDOT", kind="culvert" if is_culv else "bridge")
        if is_culv:
            c = _nt.parse_culvert_text(ctext)
            rec.update(span_ft=c["span_ft"], rise_ft=c["rise_ft"], shape=c["shape"],
                       barrels=c["barrels"], barrel_len_ft=c["barrel_len_ft"])
            rec["notes"] += c["notes"]
            if not rec["barrels"]:
                n = _nt._pos(p.get("total_spans"))
                rec["barrels"] = int(round(n)) if n else None
        else:
            rec["length_ft"] = _nt._pos(p.get("length_eng"))      # ft, as NBI item 49
        return rec
    if "structure_number_008" in p or "structure_type_043b" in p:
        no = _nt._txt(p.get("structure_number_008"))
        is_culv = nbi_is_culvert(p.get("structure_type_043b"))
        rec.update(id=no.lstrip("0") or no, source="NBI",
                   kind="culvert" if is_culv else "bridge")
        span = _nt._pos(p.get("max_span_len_mt_048"))
        main = _nt._pos(p.get("main_unit_spans_045"))
        rec["span_ft"] = round(span / FT, 2) if span else None
        rec["barrels"] = int(round(main)) if main else None
        # 3.162.0: item 49, the structure length (the HEC-RAS export's bridge opening width,
        # hecras_bridges.opening_ft); not used for matching or sizing
        slen = _nt._pos(p.get("structure_len_mt_049"))
        rec["length_ft"] = round(slen / FT, 2) if slen else None
        # item 42B 1-4: only a road, railway or path under it, no water (9 = relief for waterway)
        rec["over_land"] = _nt._num(p.get("service_und_042b")) in (1, 2, 3, 4)
        return rec
    return None


CLP_CATTLE_FT_BELOW = 12.0     # a cattle pass "diameter" below this is feet (4 = 4 ft box)


def _clp_elev(v):
    x = _nt._num(v)
    return round(x, 2) if x is not None and 500.0 <= x <= 4000.0 else None


def clp_record(props, xy):
    """An NDDOT Center Line Pipes point: PIPE_DESC -> shape and barrels (DOUBLE / TRIPLE /
    FOUR ROW ... = 2 / 3 / 4), DIAMETER_E (inches) -> span and rise; an arch / elliptical pipe
    takes ARCH_E (inches) as the other size (span = the larger); a cattle pass is a box when
    it has a size (a DIAMETER_E below 12 is feet - how NDDOT records them - ARCH_E the rise),
    else skipped (None). LENGTH_E (ft) is the barrel length. LEFT_ELEV_E / RIGHT_ELEV_E (ft) are
    kept as plan-datum inverts (clp_inverts_ft, invert_datum "plan"): NDDOT says they come
    from the original grading plans, possibly an old vertical datum, so the burn uses the
    LiDAR inverts (lidar_inverts) and these are only reported. LOC_ERROR other than
    "NO ERROR" -> loc_error set (lower priority in match_inventory)."""
    p = _low(props)
    desc = _nt._norm_text(p.get("pipe_desc"))
    rid, meas = _nt._num(p.get("route_id")), _nt._num(p.get("route_measure"))
    rid_t = "{:g}".format(rid) if rid is not None else "?"
    meas_t = "{:.4f}".format(meas).rstrip("0").rstrip(".") if meas is not None else "?"
    rec = {"x": float(xy[0]), "y": float(xy[1]), "source": "NDDOT CLP",
           "id": "{}:{}".format(rid_t, meas_t), "kind": "culvert", "span_ft": None,
           "rise_ft": None, "barrels": None, "shape": None, "notes": [], "material": desc}
    loc = _nt._txt(p.get("loc_error")).upper()
    rec["loc_error"] = bool(loc) and loc != "NO ERROR"
    if rec["loc_error"]:
        rec["notes"].append("NDDOT LOC_ERROR: {}".format(loc))
    d_in = _nt._pos(p.get("diameter_e"))
    a_in = _nt._pos(p.get("arch_e"))
    n, _at = _nt._count_prefix(desc)
    rec["barrels"] = n or 1
    cattle = "CATTLE" in desc
    if cattle:
        if not d_in:
            return None
        span = d_in if d_in < CLP_CATTLE_FT_BELOW else d_in / 12.0
        rise = (a_in if a_in < CLP_CATTLE_FT_BELOW else a_in / 12.0) if a_in else span
        rec.update(shape="box", span_ft=round(span, 2), rise_ft=round(rise, 2))
        rec["notes"].append("cattle pass: written as a box")
    else:
        if not d_in:
            return rec                                   # no size: not used for sizing
        shape = _nt._shape_words(desc) or "pipe"
        if "BOX" in desc:
            shape = "box"
        if shape == "arch" and a_in:
            span, rise = max(d_in, a_in) / 12.0, min(d_in, a_in) / 12.0
        elif shape == "box" and a_in:
            span, rise = d_in / 12.0, a_in / 12.0
        else:
            span = rise = d_in / 12.0
            shape = "pipe" if shape == "arch" else shape
        rec.update(shape=shape, span_ft=round(span, 3), rise_ft=round(rise, 3))
    ln = _nt._pos(p.get("length_e"))
    rec["barrel_len_ft"] = round(ln, 1) if ln else None
    le, re_ = _clp_elev(p.get("left_elev_e")), _clp_elev(p.get("right_elev_e"))
    if le is not None or re_ is not None:
        rec["clp_inverts_ft"] = (le, re_)
        rec["invert_datum"] = "plan"
    return rec


def _priority(r):
    src = r.get("source") or ""
    if src == USER_SOURCE or str(src).startswith(USER_SOURCE + " "):
        return -1                  # 3.204.0: a user culvert wins over NDDOT / CLP / NBI
    if src == "NDDOT":
        return 0
    if src == "NDDOT CLP":
        return 3 if r.get("loc_error") else 1
    return 2


def read_inventory_gpkg(path, make_transform=None, make_bbox=None):
    """Inventory records from every point layer of a GeoPackage (pure Python, sqlite3).
    make_transform(srs_id) -> transform(x, y) -> (x, y) maps a layer's CRS to the work CRS
    (None: coordinates as stored). make_bbox(srs_id) -> (xmin, ymin, xmax, ymax) in the
    layer's CRS keeps only the points inside it, filtered BEFORE parsing (the layer's R-tree
    when it has one) - the statewide CLP layer has 22,555 points."""
    import sqlite3
    from ..damsuite import suitegpkg as G
    out = []
    con = sqlite3.connect("file:{}?mode=ro".format(path), uri=True)
    try:
        layers = con.execute("SELECT table_name, column_name, srs_id "
                             "FROM gpkg_geometry_columns").fetchall()
        for table, gcol, srs_id in layers:
            transform = make_transform(srs_id) if make_transform is not None else None
            bb = make_bbox(srs_id) if make_bbox is not None else None
            qt = '"{}"'.format(table.replace('"', '""'))
            rt = "rtree_{}_{}".format(table, gcol)
            has_rt = bb is not None and con.execute(
                "SELECT 1 FROM sqlite_master WHERE name = ?", (rt,)).fetchone() is not None
            if has_rt:
                pk = [r[1] for r in con.execute("PRAGMA table_info({})".format(qt)) if r[5]]
                cur = con.execute(
                    'SELECT t.* FROM {} t JOIN "{}" r ON t."{}" = r.id WHERE r.maxx >= ? AND '
                    'r.minx <= ? AND r.maxy >= ? AND r.miny <= ?'.format(
                        qt, rt.replace('"', '""'), (pk[0] if pk else "fid")),
                    (bb[0], bb[2], bb[1], bb[3]))
            else:
                cur = con.execute("SELECT * FROM {}".format(qt))
            names = [d[0] for d in cur.description]
            for row in cur:
                props = dict(zip(names, row))
                geom, _srs = G.parse_blob(props.pop(gcol))
                pts = G.points_of(geom) if geom else []
                if not pts:
                    continue
                x, y = pts[0][0], pts[0][1]
                if bb is not None and not (bb[0] <= x <= bb[2] and bb[1] <= y <= bb[3]):
                    continue
                if transform is not None:
                    x, y = transform(x, y)
                rec = inventory_record(props, (x, y))
                if rec is not None:
                    out.append(rec)
    finally:
        con.close()
    return out


def match_inventory(guesses, inventory, match_m=MATCH_M):
    """Give each guess the size of the nearest inventory culvert within match_m metres.
    Returns (rows, notes). A matched row: span -> width_m, rise -> height_m (a pipe's rise
    is its span), barrels, shape (arch -> box), source "NDDOT <id>" / "NBI <id>",
    surveyed True, match_m, name "<source> (matched guess: ...)". An inventory culvert sizes
    at most one guess (the nearest). Rank (NDDOT bridge inventory, CLP, NBI, CLP with a
    LOC_ERROR) wins over distance within
    match_m. A record without a span is not used. Unmatched guesses are returned unchanged."""
    rows = [dict(g) for g in guesses or []]
    notes = []
    match_m = float(match_m)
    cands = []
    for gi, g in enumerate(rows):
        if g.get("match_m") is not None:
            continue                                   # already sized (matched upstream)
        c = _mid(g.get("line") or [])
        if c is None:
            continue
        for ri, r in enumerate(inventory or []):
            if r.get("kind") != "culvert":
                continue
            d = math.hypot(r["x"] - c[0], r["y"] - c[1])
            if d <= match_m:
                cands.append((_priority(r), d, gi, ri))
    cands.sort()
    used_g = set()
    used_r = {ri for ri, r in enumerate(inventory or []) for g in rows
              if g.get("match_m") is not None and g.get("source") == "{} {}".format(
                  r.get("source"), r.get("id"))}
    for _rank, d, gi, ri in cands:
        if gi in used_g or ri in used_r:
            continue
        r = inventory[ri]
        if not r.get("span_ft"):
            notes.append("{} {} is {:.0f} m from '{}' but its size was not read: not "
                         "used".format(r.get("source"), r.get("id"), d, rows[gi].get("name")))
            used_r.add(ri)
            continue
        g = rows[gi]
        shape = _runner_shape(r.get("shape"))
        span_m = float(r["span_ft"]) * FT
        rise_ft = r.get("rise_ft")
        if shape == "pipe":
            rise_m = span_m
        elif rise_ft:
            rise_m = float(rise_ft) * FT
        else:
            rise_m = g.get("height_m")
            notes.append("{} {}: no rise in the inventory; the guess rise {} m is kept".format(
                r.get("source"), r.get("id"), rise_m))
        src = "{} {}".format(r.get("source"), r.get("id"))
        g.update(width_m=round(span_m, 3), height_m=round(float(rise_m), 3),
                 barrels=int(r.get("barrels") or 1), shape=shape, source=src,
                 surveyed=True, match_m=round(d, 1),
                 name="{} (matched guess: {})".format(src, str(g.get("name") or "")
                                                     .replace("guess: ", "")),
                 note="size from {} {:.0f} m away{}".format(
                     src, d, "; inventory shape {}".format(r["shape"])
                     if r.get("shape") and r["shape"] != shape else ""))
        if r.get("clp_inverts_ft"):
            g["plan_inverts_ft"] = r["clp_inverts_ft"]
            g["invert_datum"] = r.get("invert_datum") or "plan"
            g["note"] += "; NDDOT plan-datum end elevations {} / {} ft (left / right; not used: " \
                "the burn uses the LiDAR)".format(*r["clp_inverts_ft"])
        if r.get("invert_up_m") is not None:
            g["invert_up_m"] = r["invert_up_m"]
        if r.get("invert_dn_m") is not None:
            g["invert_dn_m"] = r["invert_dn_m"]
        if r.get("barrel_len_ft"):
            g["barrel_len_m"] = round(float(r["barrel_len_ft"]) * FT, 2)
        used_g.add(gi)
        used_r.add(ri)
    return rows, notes


def drop_near_structures(guesses, structures, drop_m=MATCH_M):
    """Guesses farther than drop_m from every structure line (STRUCTURES layer).
    structures: Structure objects or dicts with a "line". Returns (kept, dropped)."""
    lines = []
    for s in structures or []:
        ln = getattr(s, "line", None)
        if ln is None and isinstance(s, dict):
            ln = s.get("line")
        if ln is not None and len(ln):
            lines.append(ln)
    kept, dropped = [], []
    for g in guesses or []:
        c = _mid(g.get("line") or [])
        if c is not None and any(_dist_to_line(c[0], c[1], ln) <= drop_m for ln in lines):
            dropped.append(g)
        else:
            kept.append(g)
    return kept, dropped


BURN_MIN_CELLS = 2             # the cut spans at least this many model cells


def mark_on_dam(rows, dam_line):
    """H6-1: flag each candidate whose cut crosses the dam embankment. on_dam is set True when
    the candidate's cut (burn_line, the same along-channel geometry that would be cut into the
    DEM) crosses the dam line, else False. dam_line is the dam's crest line in the work CRS
    (the workflow passes dam.crest_line_xy); DWR / NID inventory points sit a median ~160 m off
    the embankment, so the line geometry is used, not the dam point. Report / flag only: it sets
    no size, invert or cut and changes no modelled value. Returns the number of GUESSED
    (unmatched) candidates marked, for the run warning. A dam line with fewer than 2 points
    marks nothing."""
    for r in rows or []:
        r["on_dam"] = False
    dl = [(float(p[0]), float(p[1])) for p in (dam_line or [])]
    if len(dl) < 2:
        return 0
    n = 0
    for r in rows or []:
        line = r.get("line")
        if line is None or len(line) < 2:
            continue
        if _X.first_cross(burn_line(r), dl) is not None:
            r["on_dam"] = True
            if r.get("match_m") is None:
                n += 1
    return n


def matched_structures(rows, min_cells=BURN_MIN_CELLS):
    """structures.Structure objects for the matched (surveyed) rows, for cutting into the
    DEM. Unmatched guesses are never returned. The line follows the channel through the
    crossing; at each model's cell size the cut is lengthened to min_cells cells
    (Structure.cut_line) so its ends reach the ground beside the embankment - a short line
    inside one coarse cell sets both inverts to that cell and cuts nothing."""
    import numpy as np
    from . import structures as structmod
    out = []
    for g in rows or []:
        if not g.get("surveyed") or g.get("match_m") is None:
            continue
        s = structmod.Structure(
            "culvert", np.asarray(burn_line(g), dtype=float), float(g["width_m"]),
            float(g["height_m"]), int(g.get("barrels") or 1), g.get("shape") or "box",
            name=g.get("name") or "")
        s.source = g.get("source") or "inventory"
        s.surveyed = True
        s.min_cells = int(min_cells)
        if g.get("invert_up_m") is not None:
            s.invert_up_m = float(g["invert_up_m"])
        if g.get("invert_dn_m") is not None:
            s.invert_dn_m = float(g["invert_dn_m"])
        out.append(s)
    return out


GUESS_NOTE = ("cut into the DEM as a GUESSED, UNVERIFIED culvert (size assumed, not "
              "surveyed); turn off with culvert_burn_guesses / CULVERT_BURN_GUESSES")


def guess_structures(rows, min_cells=BURN_MIN_CELLS):
    """structures.Structure objects for the UNMATCHED guesses (no inventory match), for
    cutting into the DEM as guessed / unverified culverts (3.14.0). The cut is the one a
    matched guess gets (burn_line, min_cells); size, barrels and shape are the guess's own
    (1.2 x 0.9 m box from guess_crossings). source "guess", surveyed False. Matched rows are
    left to matched_structures (culvert_burn_matched)."""
    import numpy as np
    from . import structures as structmod
    out = []
    for g in rows or []:
        if g.get("match_m") is not None or g.get("line") is None or len(g.get("line")) < 2:
            continue
        name = g.get("name") or "guess"
        if not name.startswith("guess:"):
            name = "guess: " + name
        s = structmod.Structure(
            "culvert", np.asarray(burn_line(g), dtype=float), float(g.get("width_m") or 1.2),
            float(g.get("height_m") or 0.9), int(g.get("barrels") or 1), g.get("shape") or "box",
            name=name)
        s.source = "guess"
        s.surveyed = False
        s.min_cells = int(min_cells)
        out.append(s)
    return out


def lidar_inverts(structures, read_dem, fine_cell=1.0, radius_m=None):
    """Set each invert a matched culvert does not have to the lowest LiDAR ground within
    radius_m (default: the barrel span x barrels, at least 5 m) of each end, read at
    fine_cell - BEFORE the model resamples the DEM. Without this a coarse model cell's
    default invert is the averaged embankment cell itself and the cut does nothing.
    read_dem(bounds, cell) -> Grid. Returns notes; the structures are updated in place."""
    import numpy as np
    notes = []
    for s in structures or []:
        given = (s.invert_up_m, s.invert_dn_m)
        if None not in given:
            continue
        line = np.asarray(s.line, dtype=float)
        if len(line) < 2:
            continue
        r = radius_m or _X.invert_radius(s.width_m, s.barrels)
        inv = []
        for (x, y), have in zip((line[0], line[-1]), given):
            if have is not None:             # 3.204.0: a user culvert with one invert keeps it
                inv.append(have)
                continue
            g = read_dem((x - r - fine_cell, y - r - fine_cell, x + r + fine_cell,
                          y + r + fine_cell), fine_cell)
            z = np.asarray(g.data, dtype=float)
            nd = getattr(g, "nodata", None)
            if nd is not None:
                z = np.where(z == nd, np.nan, z)
            inv.append(_X.lowest_ground(z, g.x0, g.y0, g.dx, x, y, r))
        if None in inv:
            notes.append("{}: no LiDAR at an end; inverts left to the model grid".format(s.name))
            continue
        s.invert_up_m, s.invert_dn_m = inv[0], inv[1]
        s.invert_note = "inverts = lowest LiDAR ground within {:.0f} m of each end{}".format(
            r, "" if given == (None, None) else " that had none")
        notes.append("{}: inverts {:.2f} / {:.2f} m from the LiDAR at {:g} m".format(
            s.name, inv[0], inv[1], fine_cell))
    return notes


PLAN_DATUM_NOTE = ("plan-datum end elevations from NDDOT's original grading plans (possibly an "
                   "old vertical datum); reported only - the burn uses LiDAR inverts")


def report_entries(rows, burned):
    """run_report.json "culvert_matches": one dict per matched row. NDDOT Center Line Pipes
    matches also carry plan_inverts_ft (left, right as recorded), invert_datum "plan" and
    plan_datum_note."""
    out = []
    for c in rows or []:
        if c.get("match_m") is None:
            continue
        e = {"name": c["name"], "source": c["source"], "match_m": c["match_m"],
             "width_m": c["width_m"], "height_m": c["height_m"], "barrels": c["barrels"],
             "shape": c["shape"], "burned": bool(burned),
             "invert_up_m": c.get("invert_up_m"), "invert_dn_m": c.get("invert_dn_m")}
        if c.get("plan_inverts_ft"):
            e["plan_inverts_ft"] = list(c["plan_inverts_ft"])
            e["invert_datum"] = c.get("invert_datum") or "plan"
            e["plan_datum_note"] = PLAN_DATUM_NOTE
        out.append(e)
    return out


# ------------------------------------------------------------ crossing points (3.138.0) --
# SARP's Aquatic Barrier Inventory (the offline pack's ABI_small_barriers_surveyed and
# ABI_road_crossings_unsurveyed) and the USGS Database of Stream Crossings (USGS_stream_crossings)
# are POINTS where a road crosses a stream. They say where a crossing is and, often, what it is
# (culvert, bridge, ford), but none of them carries a size: the public SARP data has crossing
# type, condition, constriction and road type, no span, rise or barrel count, and USGS takes its
# culvert / bridge type from the 2019 NBI. So they place crossings and decide whether a crossing
# is a culvert at all; the size still comes from the NDDOT / CLP / NBI inventory (match_inventory)
# or stays the 1.2 x 0.9 m guess.
#   - a point within match_m of a road-crossing guess tags that guess (crossing_source,
#     crossing_type, crossing_m); the guess keeps its place (the road x flow-path crossing);
#   - a point with no guess near it that lies within snap_m of the flow path (or a CHANNEL_LINES
#     line) becomes a crossing of its own there: a road the roads layer does not have;
#   - a crossing whose type is bridge, ford / low-water crossing or "no crossing" is not cut as a
#     culvert (drop_not_culverts) unless an inventory culvert sized it; a bridge is left open by
#     the crest burn (bridge_crossings).
PACK_CROSSINGS = ("ABI_small_barriers_surveyed", "ABI_road_crossings_unsurveyed",
                  "USGS_stream_crossings")
PACK_CROSSING_ALIASES = {"ABI_small_barriers_surveyed": "SARP_surveyed_crossings",
                         "ABI_road_crossings_unsurveyed": "SARP_unsurveyed_crossings"}
# 3.191.0: sizing inventories of the offline pack (NBI always; NDDOT CLP / bridge when present).
# Used when CULVERT_INVENTORY is blank so matched crossings get real spans instead of
# 1.2 x 0.9 m guesses (Absaraka crestfix, Nick 2026-12-27).
PACK_INVENTORIES = ("NBI_bridges", "NDDOT_centerline_pipes", "NDDOT_bridge_inventory",
                    "nddot_centerline_pipes", "nddot_bridge_inventory")
PACK_INVENTORY_ALIASES = {
    "NDDOT_centerline_pipes": "centerlinepipes",
    "nddot_centerline_pipes": "centerlinepipes",
    "NDDOT_bridge_inventory": "NDDOT_bridges",
    "nddot_bridge_inventory": "NDDOT_bridges",
}
CROSSING_MERGE_M = 20.0        # crossing points this close (or the same id) are one crossing
NOT_CULVERT = ("bridge", "ford", "none")
CROSSING_FIELDS = ("crossingtype", "crossing_type")
# TIGER road classes of a USGS crossing that do not place a crossing of their own (they still tag
# a guess): S1500 4WD vehicular trail, S1710 walkway, S1720 stairway, S1730 alley, S1740 private
# road (driveways, farm and oil-field service roads), S1750 internal census use, S1780 parking lot
# road, S1820 bike path, S1830 bridle path. Finder check 12-07: almost every USGS point the ND
# NG9-1-1 roads x 3DHP crossings miss is on these or on an S1400 local road NG9-1-1 does not have.
MINOR_MTFCC = ("S1500", "S1710", "S1720", "S1730", "S1740", "S1750", "S1780", "S1820", "S1830")


def crossing_class(text):
    """bridge / ford / none / culvert / unknown from a SARP CrossingType or a USGS
    crossing_type ('tiger2020 road' = a modelled crossing of unknown type)."""
    t = str(text or "").strip().lower()
    if not t:
        return "unknown"
    if "bridge" in t:
        return "bridge"
    if "ford" in t or "low water" in t or "low-water" in t:
        return "ford"
    if "no crossing" in t or "no structure" in t:
        return "none"
    if "culvert" in t or "pipe" in t:
        return "culvert"
    return "unknown"


def _ok_text(v):
    t = _nt._txt(v)
    return "" if t.lower() in ("", "unknown", "none", "null", "nan") else t


def sarp_surveyed(p):
    """Whether a SARP row (lower-case keys) is a field-surveyed crossing. Only an explicit yes
    counts: with a "surveyed" field, its value must be "yes" (blank, "unknown", "not surveyed",
    "likely", "not likely" are not); a layer without that field (the public API's surveyed small
    barriers) counts a row surveyed only when it has a survey year (yearsurveyed > 0)."""
    if "surveyed" in p:
        return _nt._txt(p.get("surveyed")).strip().lower() in ("yes", "y", "true", "1")
    yr = _nt._num(p.get("yearsurveyed"))
    return yr is not None and yr > 0


def crossing_record(props, xy):
    """A SARP (sarpid) or USGS (stream_crossing_id) crossing point: {"x", "y", "kind":
    "crossing", "source" "SARP" | "USGS", "id", "crossing_type" (crossing_class), "type_text",
    "rank" (0 SARP surveyed, 1 USGS with an NBI type, 2 SARP unsurveyed, 3 USGS modelled only),
    "surveyed" (SARP field-surveyed), "road", "stream", "notes"}; never a size."""
    p = _low(props)
    rec = {"x": float(xy[0]), "y": float(xy[1]), "kind": "crossing", "span_ft": None,
           "rise_ft": None, "barrels": None, "shape": None, "notes": []}
    ttext = next((_nt._txt(p.get(k)) for k in CROSSING_FIELDS if _nt._txt(p.get(k))), "")
    ctype = crossing_class(ttext)
    if "sarpid" in p:
        surveyed = sarp_surveyed(p)
        rec.update(source="SARP", id=_nt._txt(p.get("sarpid")), surveyed=surveyed,
                   rank=0 if surveyed else 2, road=_ok_text(p.get("road")),
                   stream=_ok_text(p.get("river") or p.get("stream")))
        if _nt._txt(p.get("removed")).lower() in ("yes", "true", "1"):
            rec["notes"].append("SARP: removed as a barrier (year {}); its crossing type is "
                                "not used".format(_nt._txt(p.get("yearremoved")) or "?"))
            ctype = "unknown"
        for k in ("condition", "constriction", "roadtype"):
            v = _ok_text(p.get(k))
            if v:
                rec[k] = v
    else:
        mtfcc = _nt._txt(p.get("tiger2020_mtfcc_feature_class")).upper()
        rec.update(source="USGS", id=_nt._txt(p.get("stream_crossing_id")) or
                   _nt._txt(p.get("objectid")), surveyed=False,
                   rank=1 if ctype in ("bridge", "culvert") else 3,
                   road=_ok_text(p.get("tiger2020_feature_names")),
                   stream=_ok_text(p.get("nhdhr_gnis_stream_name")), road_class=mtfcc,
                   minor=mtfcc in MINOR_MTFCC and ctype not in ("bridge", "culvert"))
    rec.update(crossing_type=ctype, type_text=ttext)
    return rec


def split_crossings(records):
    """(inventory records, crossing points) of read_inventory_gpkg's records."""
    inv, pts = [], []
    for r in records or []:
        (pts if r.get("kind") == "crossing" else inv).append(r)
    return inv, pts


def _pack_roots(environ=None):
    """Active suite pack folder(s) to search for crossing / inventory GeoPackages."""
    import os
    env = os.environ if environ is None else environ
    try:
        from ..damsuite import suitedata as SD
    except Exception:                                     # noqa: BLE001 - outside a plugin
        return [], None
    packs = []
    try:
        pk = SD.active_pack()
        if pk:
            packs.append(pk)
    except Exception:                                     # noqa: BLE001
        pass
    loc = (env.get("ND_DAM_HAZARD_OFFLINE_PACK") or "").strip()
    if loc:
        loc = os.path.abspath(os.path.expanduser(loc))
        if os.path.exists(loc):
            try:
                from ..damsuite import gpkgpack as GP
                loc = GP.pack_folder_of(loc) or loc
            except Exception:                             # noqa: BLE001
                pass
            packs.append(loc)
    return packs, SD


def _pack_named_files(names, aliases, environ=None):
    """Resolve layer names to GeoPackage paths in the active offline pack(s)."""
    packs, SD = _pack_roots(environ)
    if SD is None or not packs:
        return []
    out = []
    for name in names:
        for pk in packs:
            p = ""
            for nm in (name, (aliases or {}).get(name)):
                if not nm:
                    continue
                try:
                    p = SD.pack_file(nm, pk) or ""
                except Exception:                         # noqa: BLE001
                    p = ""
                if p:
                    break
            if p:
                if p not in out:
                    out.append(p)
                break
    return out


def pack_crossing_files(environ=None):
    """The SARP / USGS crossing GeoPackages of the offline pack: the active pack (Data source)
    first, then the pack ND_DAM_HAZARD_OFFLINE_PACK names; [] when there is none."""
    return _pack_named_files(PACK_CROSSINGS, PACK_CROSSING_ALIASES, environ)


PACK_BREAKLINES = ("ND_roads_NG911", "ND_county_roads", "NARN_rail_lines")


def pack_breakline_files(environ=None):
    """Road and rail GeoPackages of the offline pack for Boann breaklines (3.191.0).

    Used when the Processing tool is given no breakline / road / rail layer, so a Boann run
    still gets the pack centrelines (Absaraka: breaklines on, no hand-picked layer).
    """
    return _pack_named_files(PACK_BREAKLINES, {}, environ)


def pack_inventory_files(environ=None):
    """NBI / NDDOT sizing GeoPackages of the offline pack (3.191.0).

    Used when CULVERT_INVENTORY is blank so road-crossing guesses get real spans from the
    pack instead of unmatched 1.2 x 0.9 m boxes. NDDOT CLP / bridge layers are included when
    the pack has them; the shipped ND suite pack currently carries NBI_bridges.
    """
    return _pack_named_files(PACK_INVENTORIES, PACK_INVENTORY_ALIASES, environ)


def _snap(x, y, lines):
    """(distance, (px, py), unit direction of the segment) of the nearest point of `lines`."""
    best = None
    for ln in lines or []:
        pts = [(float(q[0]), float(q[1])) for q in ln]
        for (ax, ay), (bx, by) in zip(pts[:-1], pts[1:]):
            dx, dy = bx - ax, by - ay
            L2 = dx * dx + dy * dy
            if L2 == 0:
                continue
            t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2))
            px, py = ax + t * dx, ay + t * dy
            d = math.hypot(x - px, y - py)
            if best is None or d < best[0]:
                best = (d, (px, py), _X.unit((ax, ay), (bx, by)))
    return best


def _label(c):
    return "{} {}".format(c.get("source"), c.get("id"))


def _cluster(points, merge_m):
    """Crossing points closer than merge_m (or with the same source and id) are one crossing;
    the best-ranked point speaks for it. Returns [{"rep": point, "also": [points]}]."""
    out = []
    for c in sorted(points or [], key=lambda r: (r.get("rank", 9), str(r.get("id")))):
        hit = None
        for k in out:
            for m in [k["rep"]] + k["also"]:
                if (m.get("source"), m.get("id")) == (c.get("source"), c.get("id")) or \
                        math.hypot(m["x"] - c["x"], m["y"] - c["y"]) <= merge_m:
                    hit = k
                    break
            if hit:
                break
        if hit is None:
            out.append({"rep": c, "also": []})
        else:
            hit["also"].append(c)
    for k in out:
        r = k["rep"]
        k["type"] = r.get("crossing_type") or "unknown"
        k["type_from"] = _label(r)
        if k["type"] == "unknown":
            for m in k["also"]:
                if m.get("crossing_type") not in (None, "unknown"):
                    k["type"], k["type_from"] = m["crossing_type"], _label(m)
                    break
    return out


def _tag(row, k, d):
    r = k["rep"]
    row["crossing_source"] = "; ".join([_label(r)] + [_label(m) for m in k["also"]][:4])
    row["crossing_type"] = k["type"]
    row["crossing_m"] = round(float(d), 1)
    bits = ["{} type: {}".format(k["type_from"], k["type"])]
    if r.get("source") == "SARP":
        bits.append("SARP {}".format("field-surveyed" if r.get("surveyed") else "unsurveyed"))
    for key in ("condition", "constriction", "roadtype"):
        if r.get(key):
            bits.append("{} {}".format(key, r[key]))
    bits += r.get("notes") or []
    row["crossing_note"] = "; ".join(bits)


def apply_crossings(rows, points, lines, match_m=MATCH_M, snap_m=None,
                    merge_m=CROSSING_MERGE_M, length_m=_X.GUESS_LENGTH_M, tag=True, add=True,
                    minor_tag=True, minor_add=False):
    """Use SARP / USGS crossing points as crossing locations. rows: road-crossing guesses
    (guess_crossings dicts); points: crossing_record dicts (work CRS); lines: the flow path and
    the channel lines the guesses were made on. A point within match_m of a guess tags it (one
    point per guess, best rank then nearest first); a point with no guess near it, within snap_m
    (default match_m) of a line, becomes a new guess on the line there (its barrel along the
    line). tag / add switch those two uses for every point but the USGS ones on trails and
    private roads (MINOR_MTFCC), which minor_tag / minor_add switch (by default they tag but add
    nothing). Returns (rows, notes)."""
    rows = [dict(g) for g in rows or []]
    notes = []
    snap_m = float(match_m if snap_m is None else snap_m)
    clusters = _cluster(points, merge_m)
    cands = []
    for ci, k in enumerate(clusters):
        r = k["rep"]
        if not (minor_tag if r.get("minor") else tag):
            continue
        for gi, g in enumerate(rows):
            c = g.get("xy") or _mid(g.get("line") or [])
            if c is None:
                continue
            d = math.hypot(r["x"] - c[0], r["y"] - c[1])
            if d <= match_m:
                cands.append((r.get("rank", 9), d, ci, gi))
    cands.sort()
    used_c, used_g = set(), set()
    for _rank, d, ci, gi in cands:
        if ci in used_c or gi in used_g:
            continue
        _tag(rows[gi], clusters[ci], d)
        used_c.add(ci)
        used_g.add(gi)
    n_tag, n_new, n_minor, n_off = len(used_c), 0, 0, 0
    for ci, k in enumerate(clusters):
        if ci in used_c:
            continue
        r = k["rep"]
        s = _snap(r["x"], r["y"], lines)
        if s is None or s[0] > snap_m:
            continue
        if r.get("minor") and not minor_add:
            n_minor += 1                         # a trail / private road: no crossing of its own
            continue
        if not r.get("minor") and not add:
            n_off += 1
            continue
        d, (px, py), u = s
        if any(math.hypot(px - c[0], py - c[1]) <= merge_m for c in
               ((g.get("xy") or _mid(g.get("line") or [])) for g in rows) if c is not None):
            continue
        u = u or (1.0, 0.0)
        h = 0.5 * float(length_m)
        where = " ({}{})".format(r["road"] + " over " if r.get("road") else "",
                                 r.get("stream") or "stream") if r.get("road") or \
            r.get("stream") else ""
        g = {"name": "guess: {} crossing{}".format(_label(r), where), "kind": "culvert",
             "shape": "box", "barrels": 1, "width_m": _X.GUESS_SPAN_M,
             "height_m": _X.GUESS_RISE_M, "source": "guess", "surveyed": False,
             # the short line across the crossing (perpendicular to the flow line)
             "line": [(px + u[1] * h, py - u[0] * h), (px - u[1] * h, py + u[0] * h)],
             "note": "not surveyed; a {} crossing point {:.0f} m from the flow path, no road "
                     "line crosses there".format(r.get("source"), d),
             "xy": (px, py), "chan_dir": u, "from_crossing": True}
        _tag(g, k, d)
        rows.append(g)
        n_new += 1
    if points:
        notes.append("SARP / USGS crossing points: {} within the search ({} crossing(s) after "
                     "merging points within {:.0f} m); {} tag a road-crossing guess within "
                     "{:.0f} m, {} added as crossings of their own within {:.0f} m of the flow "
                     "path".format(len(points), len(clusters), merge_m, n_tag, match_m, n_new,
                                   snap_m) +
                     ("; {} on a trail or private road (TIGER class) not added".format(n_minor)
                      if n_minor else "") +
                     ("; {} not added (adding crossings is off)".format(n_off) if n_off else "") +
                     ("" if tag else "; tagging is off") +
                     ("" if minor_tag else "; trail / private-road points do not tag"))
    return rows, notes


INVENTORY_SNAP_M = 30.0        # an inventory culvert this close to a road / rail line sits on it


def _line_boxes(lines):
    import numpy as np
    out = []
    for ln in lines or []:
        a = np.asarray(ln, dtype=float)
        if a.ndim != 2 or len(a) < 2:
            out.append(None)
            continue
        out.append((a[:, 0].min(), a[:, 1].min(), a[:, 0].max(), a[:, 1].max()))
    return out


def inventory_crossings(rows, inventory, lines, bounds=None, match_m=MATCH_M,
                        snap_m=INVENTORY_SNAP_M, length_m=_X.GUESS_LENGTH_M):
    """3.193.0: every inventory culvert inside `bounds` that sits on a road or rail line is a
    crossing, not only those near the traced flow path. Before, an NBI / NDDOT culvert was used
    only to size a guess placed where the single steepest-descent trace (or a CHANNEL_LINES
    line) met a road, so a real culvert under a road the flood reached off that trace was left
    out and, with the road held as a breakline, the road sealed the crossing (Absaraka DWR-2801:
    NBI 9123230 and 9122221 under the county highways south-west of the north lobe).

    rows: the candidates so far; inventory: inventory_record dicts (work CRS); lines: road /
    rail polylines (the Boann breaklines and the receptor roads); bounds: (xmin, ymin, xmax,
    ymax) of the model domain, None = no limit. A culvert record with a span, not within
    match_m of a candidate already there (match_inventory sizes that one), and within snap_m of
    a line becomes a candidate at the nearest point of that line, its barrel across the line.
    match_inventory then sizes it from the record (distance = the snap distance). Bridges are
    not added: the bare-earth LiDAR already has the opening under a deck. Returns (rows, notes).
    """
    rows = [dict(g) for g in rows or []]
    notes = []
    match_m, snap_m = float(match_m), float(snap_m)
    boxes = _line_boxes(lines)
    have = [c for c in ((g.get("xy") or _mid(g.get("line") or [])) for g in rows)
            if c is not None]
    n_new = n_off_line = 0
    for r in inventory or []:
        if r.get("kind") != "culvert" or not r.get("span_ft"):
            continue
        x, y = float(r["x"]), float(r["y"])
        if bounds is not None and not (bounds[0] <= x <= bounds[2] and
                                       bounds[1] <= y <= bounds[3]):
            continue
        if any(math.hypot(x - c[0], y - c[1]) <= match_m for c in have):
            continue
        near = [ln for ln, b in zip(lines or [], boxes) if b is not None and
                b[0] - snap_m <= x <= b[2] + snap_m and b[1] - snap_m <= y <= b[3] + snap_m]
        s = _snap(x, y, near)
        if s is None or s[0] > snap_m:
            n_off_line += 1
            continue
        d, (px, py), u = s
        u = u or (1.0, 0.0)
        n = (-u[1], u[0])
        h = 0.5 * float(length_m)
        g = {"name": "guess: {} on a road / rail line".format(_label(r)), "kind": "culvert",
             "shape": "box", "barrels": 1, "width_m": _X.GUESS_SPAN_M,
             "height_m": _X.GUESS_RISE_M, "source": "guess", "surveyed": False,
             "line": [(px - n[0] * h, py - n[1] * h), (px + n[0] * h, py + n[1] * h)],
             "note": "placed by {} {:.0f} m from a road / rail line (off the traced flow "
                     "path)".format(_label(r), d),
             "xy": (px, py), "chan_dir": n, "from_inventory": True}
        rows.append(g)
        have.append((px, py))
        n_new += 1
    if n_new or n_off_line:
        notes.append("Inventory culverts off the traced flow path: {} placed on a road / rail "
                     "line within {:.0f} m{}".format(
                         n_new, snap_m, "; {} more not within {:.0f} m of one".format(
                             n_off_line, snap_m) if n_off_line else ""))
    return rows, notes


# ------------------------------------------------ user culverts (3.204.0) --
# Optional layer, empty by default. Point or line. Sizes in feet unless the key ends _m
# (metres) or _in (inches). Capacity (cfs) is not a barrel size: a row with only that is
# dropped. The Boann shared culvert GeoJSON (span_ft, rise_ft, invert_up_ft, invert_dn_ft,
# barrels, shape; LineString, upstream end first) is accepted, as is the STRUCTURES-layer
# synonym set and a CSV of x,y (or lon,lat) plus the same attributes.
#
# Size (required): span_ft, width_ft, width, span, diameter, dia, S_WIDTH, span_m, width_m,
#                  diameter_in
# Rise (optional; a pipe uses its span): rise_ft, height_ft, height, rise, S_HEIGHT,
#                  rise_m, height_m
# Shape: shape, culvert_shape, S_SHAPE  (box / pipe; round, circ, cmp -> pipe; arch -> box)
# Barrels: barrels, n_barrels, num_barrels, cells, S_BARRELS  (default 1)
# Inverts (optional): invert_up / invert_up_ft / inv_up / S_INV_UP / invert_up_m
#                     invert_dn / invert_dn_ft / inv_dn / S_INV_DN / invert_dn_m
# Name: name, id, structure_id, label, S_NAME
# Kind: kind, type, structure_type, S_KIND  (blank = culvert; bridge and notch are skipped)
# CSV coordinates: x,y or lon,lat or easting,northing; optional x1,y1,x2,y2 for a barrel line
USER_SCHEMA = (
    "Size (required, ft unless the key ends _m or _in): span_ft, width_ft, width, span, "
    "diameter, dia, S_WIDTH, span_m, width_m, diameter_in. Rise (optional; a pipe uses its "
    "span): rise_ft, height_ft, height, rise, S_HEIGHT, rise_m, height_m. Shape: shape, "
    "culvert_shape, S_SHAPE (box / pipe; round, circ, cmp -> pipe; arch -> box). Barrels: "
    "barrels, n_barrels, num_barrels, cells, S_BARRELS (default 1). Inverts (optional, ft "
    "unless _m): invert_up / invert_up_ft / inv_up / S_INV_UP / invert_up_m and the matching "
    "downstream keys. Name: name, id, structure_id, label, S_NAME. Kind: kind, type, "
    "structure_type, S_KIND (blank = culvert; a bridge or notch is skipped). CSV: x,y or "
    "lon,lat; optional x1,y1,x2,y2 for a barrel line. The Boann shared culvert GeoJSON "
    "(span_ft, rise_ft, invert_up_ft, invert_dn_ft) is accepted. capacity_cfs is not a size."
)

_USER_SIZE_FT = ("span_ft", "width_ft", "s_width", "width", "span", "diameter", "dia")
_USER_SIZE_M = ("span_m", "width_m")
_USER_SIZE_IN = ("diameter_in", "dia_in")
_USER_RISE_FT = ("rise_ft", "height_ft", "s_height", "height", "rise")
_USER_RISE_M = ("rise_m", "height_m")
_USER_SHAPE = ("shape", "culvert_shape", "s_shape")
_USER_BARRELS = ("barrels", "n_barrels", "num_barrels", "cells", "s_barrels")
_USER_INV_UP_FT = ("invert_up_ft", "invert_up", "inv_up", "upstream_invert", "invert_us",
                   "s_inv_up")
_USER_INV_UP_M = ("invert_up_m",)
_USER_INV_DN_FT = ("invert_dn_ft", "invert_dn", "inv_dn", "downstream_invert", "invert_ds",
                   "s_inv_dn")
_USER_INV_DN_M = ("invert_dn_m",)
_USER_NAME = ("name", "id", "structure_id", "label", "s_name")
_USER_KIND = ("kind", "type", "structure_type", "s_kind", "structtype")
_USER_XY = (("x", "y"), ("lon", "lat"), ("longitude", "latitude"),
            ("easting", "northing"), ("x_m", "y_m"))
_USER_LINE = (("x1", "y1", "x2", "y2"), ("lon1", "lat1", "lon2", "lat2"))


def _user_blank(v):
    """True for an empty attribute. An empty field of a QGIS layer is a NULL object whose text
    is "NULL", not None; taken as a value it hid the next key (a size in diameter_in beside an
    empty span_ft)."""
    if v is None or (hasattr(v, "isNull") and v.isNull()):
        return True
    return str(v).strip().upper() in ("", "NULL")


def _user_pick(p, names):
    for n in names:
        v = p.get(n)
        if not _user_blank(v):
            return v
    return None


def _user_len_ft(p, ft_keys, m_keys, in_keys=()):
    """A length in feet from ft / m / inch keys: the first that is a positive number (a 0 or
    text in one key does not hide a size in a later one); None if there is none."""
    for keys, per_ft in ((ft_keys, 1.0), (m_keys, FT), (in_keys, 12.0)):
        for k in keys:
            x = None if _user_blank(p.get(k)) else _nt._pos(p[k])
            if x:
                return x if per_ft == 1.0 else round(x / per_ft, 4)
    return None


def _user_elev_m(p, ft_keys, m_keys):
    """An elevation in metres, or None. Feet unless the key is in m_keys."""
    v = _user_pick(p, m_keys)
    if v is not None:
        x = _nt._num(v)
        return x
    v = _user_pick(p, ft_keys)
    if v is not None:
        x = _nt._num(v)
        return None if x is None else x * FT
    return None


def user_record(props, xy, line=None):
    """One user culvert as an inventory-like dict, or (None, reason) when it is invalid.

    props: attribute map (any case). xy: (x, y) in the work CRS. line: optional barrel
    [(x, y), ...] (upstream end first). See USER_SCHEMA.
    """
    p = _low(props)
    ktxt = str(_user_pick(p, _USER_KIND) or "").strip().lower()
    words = set("".join(ch if ch.isalpha() else " " for ch in ktxt).split())
    # "open" alone is a notch; "open bottom" is a culvert. Do not substring-match "open".
    if words & {"bridge", "notch", "breach"} or ktxt in ("open", "opening"):
        return None, "kind is '{}' (not a culvert)".format(ktxt or "bridge")
    x = y = None
    try:
        x, y = float(xy[0]), float(xy[1])
    except (TypeError, ValueError, IndexError):
        return None, "no coordinates"
    if not (math.isfinite(x) and math.isfinite(y)):
        return None, "coordinates are not finite"
    span_ft = _user_len_ft(p, _USER_SIZE_FT, _USER_SIZE_M, _USER_SIZE_IN)
    if not span_ft:
        ctext = _nt._txt(p.get("culvert"))
        if ctext:
            c = _nt.parse_culvert_text(ctext)
            span_ft = c.get("span_ft")
            if span_ft:
                p = dict(p)
                if c.get("rise_ft") and _user_len_ft(p, _USER_RISE_FT, _USER_RISE_M) is None:
                    p["rise_ft"] = c["rise_ft"]
                if c.get("shape") and not _user_pick(p, _USER_SHAPE):
                    p["shape"] = c["shape"]
                if c.get("barrels") and not _user_pick(p, _USER_BARRELS):
                    p["barrels"] = c["barrels"]
    if not span_ft:
        if _user_pick(p, ("capacity_cfs", "capacity", "q_cfs")):
            return None, "capacity_cfs is not a barrel size (give span_ft / width_ft / diameter)"
        return None, "no size (span_ft / width_ft / diameter)"
    shape_txt = str(_user_pick(p, _USER_SHAPE) or "").lower()
    from_dia = (_user_len_ft(p, ("span_ft", "width_ft", "s_width", "width", "span"),
                             _USER_SIZE_M) is None
                and _user_len_ft(p, ("diameter", "dia"), (), _USER_SIZE_IN) is not None)
    shape = "pipe" if any(w in shape_txt for w in ("pipe", "round", "circ", "cmp")) else (
        "pipe" if (not shape_txt and from_dia) else "box")
    if "arch" in shape_txt:
        shape = "box"
    rise_ft = _user_len_ft(p, _USER_RISE_FT, _USER_RISE_M)
    if shape == "pipe":
        rise_ft = span_ft
    elif not rise_ft:
        rise_ft = span_ft
    n = _nt._pos(_user_pick(p, _USER_BARRELS))
    barrels = int(round(n)) if n else 1
    if barrels < 1:
        barrels = 1
    name = _nt._txt(_user_pick(p, _USER_NAME))
    rec = {"x": x, "y": y, "id": name or "{:.0f},{:.0f}".format(x, y),
           "source": USER_SOURCE, "kind": "culvert",
           "span_ft": round(float(span_ft), 4), "rise_ft": round(float(rise_ft), 4),
           "barrels": barrels, "shape": shape, "notes": [], "surveyed": True}
    inv_u = _user_elev_m(p, _USER_INV_UP_FT, _USER_INV_UP_M)
    inv_d = _user_elev_m(p, _USER_INV_DN_FT, _USER_INV_DN_M)
    if inv_u is not None:
        rec["invert_up_m"] = inv_u
    if inv_d is not None:
        rec["invert_dn_m"] = inv_d
    ln = []
    if line:
        for pt in line:
            try:
                ln.append((float(pt[0]), float(pt[1])))
            except (TypeError, ValueError, IndexError):
                ln = []
                break
    if len(ln) >= 2:
        rec["line"] = ln
        mx, my = _mid(ln)
        rec["x"], rec["y"] = mx, my
    return rec, None


def parse_user_features(items):
    """items: iterable of (props, xy, line_or_None). Returns (records, notes)."""
    out, notes, bad = [], [], []
    for i, item in enumerate(items or [], 1):
        props, xy, line = item[0], item[1], item[2] if len(item) > 2 else None
        rec, err = user_record(props, xy, line)
        if rec is None:
            bad.append("row {}: {}".format(i, err or "invalid"))
            continue
        if not _nt._txt(_user_pick(_low(props or {}), _USER_NAME)):
            rec["id"] = "user {}".format(len(out) + 1)
        out.append(rec)
    if out:
        notes.append("User culverts: {} loaded{}".format(
            len(out), "; {} dropped ({})".format(len(bad), "; ".join(bad[:8])
                                                 + (" ..." if len(bad) > 8 else ""))
            if bad else ""))
    elif bad:
        notes.append("User culverts: none loaded; {} dropped ({})".format(
            len(bad), "; ".join(bad[:8]) + (" ..." if len(bad) > 8 else "")))
    elif items:
        notes.append("User culverts: the layer had no point or line features")
    return out, notes


def user_settings_key(rows):
    """Checkpoint key: count plus a short signature of location and size, so Resume does
    not reuse a flood when the barrels moved. None when the option is off."""
    import hashlib
    if not rows:
        return None
    parts = []
    for r in rows:
        try:
            ln = r.get("line") or []
            ends = ""
            if len(ln) >= 2:
                a, b = ln[0], ln[-1]
                ends = "{:.1f},{:.1f}-{:.1f},{:.1f}".format(
                    float(a[0]), float(a[1]), float(b[0]), float(b[1]))
            iu = r.get("invert_up_m")
            idn = r.get("invert_dn_m")
            parts.append("{:.1f},{:.1f},{:.3f},{:.3f},{},{},{},{},{}".format(
                float(r["x"]), float(r["y"]), float(r.get("span_ft") or 0),
                float(r.get("rise_ft") or 0), int(r.get("barrels") or 1),
                r.get("shape") or "",
                "" if iu is None else "{:.3f}".format(float(iu)),
                "" if idn is None else "{:.3f}".format(float(idn)),
                ends))
        except (TypeError, ValueError, KeyError):
            continue
    parts.sort()
    return {"n": len(rows),
            "sig": hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:12]}


def merge_user_inventory(inventory, user_rows, dedup_m=USER_DEDUP_M):
    """Put user culverts in front of the inventory and drop an inventory culvert within
    dedup_m of a user culvert (user wins). Crossing-point records are kept. Returns
    (merged, notes). Empty user_rows leaves inventory unchanged (no notes)."""
    user = [r for r in user_rows or [] if r.get("kind") == "culvert"]
    if not user:
        return list(inventory or []), []
    dedup_m = float(dedup_m)
    kept, dropped = [], []
    for r in inventory or []:
        if r.get("kind") != "culvert":
            kept.append(r)
            continue
        try:
            rx, ry = float(r["x"]), float(r["y"])
        except (TypeError, ValueError, KeyError):
            kept.append(r)
            continue
        hit = next((u for u in user if math.hypot(rx - float(u["x"]),
                                                  ry - float(u["y"])) <= dedup_m), None)
        (dropped if hit is not None else kept).append(r)
    notes = ["User culverts: {} loaded, {} inventory culvert(s) dropped within {:.0f} m "
             "(user wins)".format(len(user), len(dropped), dedup_m)]
    if dropped:
        labels = [_label(d) for d in dropped[:8]]
        notes.append("User culverts: dropped inventory " + ", ".join(labels)
                     + (" ..." if len(dropped) > 8 else ""))
    return list(user) + kept, notes


def user_crossings(rows, user_rows, lines, bounds=None, match_m=MATCH_M,
                   snap_m=INVENTORY_SNAP_M, length_m=_X.GUESS_LENGTH_M, structures=None):
    """Place each user culvert as a surveyed candidate (already sized). A barrel line on the
    record is used as given; a point snaps to a road / rail line within snap_m, else a
    default barrel at the point. Other candidates within match_m of a user culvert are
    dropped (user wins). A user culvert within match_m of a STRUCTURES line is skipped
    (that crossing is already modelled). Returns (rows, notes)."""
    rows = [dict(g) for g in rows or []]
    notes = []
    match_m, snap_m = float(match_m), float(snap_m)
    boxes = _line_boxes(lines)
    struct_lines = []
    for s in structures or []:
        ln = getattr(s, "line", None)
        if ln is None and isinstance(s, dict):
            ln = s.get("line")
        if ln is not None and len(ln) >= 2:
            struct_lines.append(ln)
    n_new = n_skip = n_struct = 0
    placed_xy = []
    for r in user_rows or []:
        r["placed"] = False
        if r.get("kind") != "culvert" or not r.get("span_ft"):
            n_skip += 1
            continue
        x, y = float(r["x"]), float(r["y"])
        if bounds is not None and not (bounds[0] <= x <= bounds[2] and
                                       bounds[1] <= y <= bounds[3]):
            n_skip += 1
            continue
        ln = list(r.get("line") or [])
        supplied_line = len(ln) >= 2
        if supplied_line:
            x, y = _mid(ln)
        else:
            near = [ln_ for ln_, b in zip(lines or [], boxes) if b is not None and
                    b[0] - snap_m <= x <= b[2] + snap_m and b[1] - snap_m <= y <= b[3] + snap_m]
            s = _snap(x, y, near)
            h = 0.5 * float(length_m)
            if s is not None and s[0] <= snap_m:
                _d, (px, py), u = s
                u = u or (1.0, 0.0)
                n = (-u[1], u[0])
                ln = [(px - n[0] * h, py - n[1] * h), (px + n[0] * h, py + n[1] * h)]
                x, y = px, py
            else:
                ln = [(x - h, y), (x + h, y)]
        r["x"], r["y"] = x, y
        if struct_lines and any(_dist_to_line(x, y, sl) <= match_m for sl in struct_lines):
            n_struct += 1
            continue
        r["placed"] = True
        span_m = float(r["span_ft"]) * FT
        rise_m = float(r.get("rise_ft") or r["span_ft"]) * FT
        src = "{} {}".format(r.get("source") or USER_SOURCE, r.get("id") or "")
        g = {"name": src.strip(), "kind": "culvert",
             "shape": _runner_shape(r.get("shape")), "barrels": int(r.get("barrels") or 1),
             "width_m": round(span_m, 3), "height_m": round(rise_m, 3),
             "source": src.strip(), "surveyed": True, "match_m": 0.0,
             "line": ln, "note": "user-supplied culvert",
             "xy": (x, y), "from_user": True, "from_inventory": True}
        # inverts belong to the supplied barrel ends; a generated barrel uses LiDAR inverts
        if supplied_line:
            if r.get("invert_up_m") is not None:
                g["invert_up_m"] = r["invert_up_m"]
            if r.get("invert_dn_m") is not None:
                g["invert_dn_m"] = r["invert_dn_m"]
        rows.append(g)
        placed_xy.append((x, y))
        n_new += 1
    kept, dropped = [], 0
    for g in rows:
        if g.get("from_user"):
            kept.append(g)
            continue
        c = g.get("xy") or _mid(g.get("line") or [])
        if c is not None and any(math.hypot(c[0] - ux, c[1] - uy) <= match_m
                                 for ux, uy in placed_xy):
            dropped += 1
            continue
        kept.append(g)
    if n_new or n_skip or n_struct or dropped:
        notes.append("User culverts: {} placed{}".format(
            n_new,
            ("; {} skipped (no size, or outside the domain)".format(n_skip) if n_skip else "")
            + ("; {} skipped (already a STRUCTURES line within {:.0f} m)".format(
                n_struct, match_m) if n_struct else "")
            + ("; {} other candidate(s) dropped within {:.0f} m".format(dropped, match_m)
               if dropped else "")))
    return kept, notes


def _csv_xy(row):
    p = _low(row)
    for a, b in _USER_XY:
        xa, yb = _nt._num(p.get(a)), _nt._num(p.get(b))
        if xa is not None and yb is not None:
            return (xa, yb)
    return None


def _csv_line(row):
    p = _low(row)
    for keys in _USER_LINE:
        vals = [_nt._num(p.get(k)) for k in keys]
        if all(v is not None for v in vals):
            return [(vals[0], vals[1]), (vals[2], vals[3])]
    return None


def read_user_file(path, make_transform=None, make_bbox=None, strict=False):
    """User culverts from a GeoJSON, CSV or GeoPackage (pure Python). Coordinates as stored
    unless make_transform(srs_id) -> (x, y) -> (x, y) is given (GeoPackage layers).
    make_bbox(srs_id) -> (xmin, ymin, xmax, ymax) filters GeoPackage points before parsing.
    Returns (records, notes). A file that cannot be read is a note, or a ValueError with
    strict (the command line: a run must not go on without the culverts it was given)."""
    import os

    def _unread(text):
        if strict:
            raise ValueError(text)
        return [], [text]

    if not path or not os.path.isfile(path):
        return _unread("User culverts: file not found ({})".format(path))
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".csv":
            items = _read_user_csv_items(path)
        elif ext in (".geojson", ".json"):
            items = _read_user_geojson_items(path)
        elif ext == ".gpkg":
            items = _read_user_gpkg_items(path, make_transform, make_bbox)
        else:
            items = None
    except Exception as e:                               # noqa: BLE001 - see strict
        return _unread("User culverts {} not read: {}".format(os.path.basename(path), e))
    if items is None:
        return _unread("User culverts: {} is not GeoJSON, CSV or GeoPackage".format(
            os.path.basename(path)))
    recs, notes = parse_user_features(items)
    if recs and not any("User culverts:" in n for n in notes):
        notes.insert(0, "User culverts {}: {} loaded".format(os.path.basename(path), len(recs)))
    elif recs:
        notes[0] = "User culverts {}: ".format(os.path.basename(path)) + notes[0].split(": ", 1)[-1]
    return recs, notes


def _read_user_csv_items(path):
    import csv
    items = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            ln = _csv_line(row)
            xy = _mid(ln) if ln is not None else _csv_xy(row)
            items.append((row, xy if xy is not None else (None, None), ln))
    return items


def _read_user_geojson_items(path):
    import json
    with open(path, encoding="utf-8-sig") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("not a GeoJSON object")
    t = data.get("type")
    if t == "FeatureCollection":
        feats = data.get("features") or []
    elif t == "Feature":
        feats = [data]
    else:
        feats = [{"type": "Feature", "geometry": data, "properties": {}}]
    items = []
    for ft in feats:
        try:
            items.extend(_geojson_feature_items(ft))
        except (TypeError, ValueError, IndexError, KeyError):
            props = (ft or {}).get("properties") or {}
            items.append((props, (None, None), None))
    return items


def _geojson_xy(coords):
    if not coords or len(coords) < 2:
        return None
    return (float(coords[0]), float(coords[1]))


def _geojson_line(coords):
    ln = []
    for p in coords or []:
        if not p or len(p) < 2:
            continue
        ln.append((float(p[0]), float(p[1])))
    return ln


def _geojson_feature_items(ft):
    g = (ft or {}).get("geometry") or {}
    props = (ft or {}).get("properties") or {}
    gt, coords = g.get("type"), g.get("coordinates") or []
    if gt == "Point":
        return [(props, _geojson_xy(coords) or (None, None), None)]
    if gt == "MultiPoint":
        return [(props, _geojson_xy(c) or (None, None), None) for c in coords]
    if gt == "LineString":
        ln = _geojson_line(coords)
        return [(props, _mid(ln) if len(ln) >= 2 else (None, None), ln or None)]
    if gt == "MultiLineString":
        out = []
        for part in coords:
            ln = _geojson_line(part)
            out.append((props, _mid(ln) if len(ln) >= 2 else (None, None), ln or None))
        return out or [(props, (None, None), None)]
    return [(props, (None, None), None)]


def _read_user_gpkg_items(path, make_transform=None, make_bbox=None):
    import os
    import sqlite3
    from urllib.request import pathname2url
    from ..damsuite import suitegpkg as G
    items = []
    # quoted: a "#" or "%" in the file name is not part of the URI
    con = sqlite3.connect("file:{}?mode=ro".format(pathname2url(os.path.abspath(path))), uri=True)
    try:
        layers = con.execute("SELECT table_name, column_name, srs_id "
                             "FROM gpkg_geometry_columns").fetchall()
        for table, gcol, srs_id in layers:
            transform = make_transform(srs_id) if make_transform is not None else None
            bb = make_bbox(srs_id) if make_bbox is not None else None
            qt = '"{}"'.format(table.replace('"', '""'))
            cur = con.execute("SELECT * FROM {}".format(qt))
            names = [d[0] for d in cur.description]
            for row in cur:
                props = dict(zip(names, row))
                geom, _srs = G.parse_blob(props.pop(gcol, None))
                if not geom:
                    continue
                kind = G.kind(geom)
                if kind == "line":
                    parts = G.lines_of(geom)
                    for ln in parts:
                        if len(ln) < 2:
                            continue
                        pts = [(float(p[0]), float(p[1])) for p in ln]
                        if transform is not None:
                            pts = [transform(p[0], p[1]) for p in pts]
                        x, y = _mid(pts)
                        if bb is not None and not (bb[0] <= x <= bb[2] and bb[1] <= y <= bb[3]):
                            continue
                        items.append((props, (x, y), pts))
                else:
                    pts = G.points_of(geom) if geom else []
                    if not pts:
                        continue
                    x, y = pts[0][0], pts[0][1]
                    if bb is not None and not (bb[0] <= x <= bb[2] and bb[1] <= y <= bb[3]):
                        continue
                    if transform is not None:
                        x, y = transform(x, y)
                    items.append((props, (x, y), None))
    finally:
        con.close()
    return items


def drop_not_culverts(rows):
    """(kept, dropped, notes): a row whose SARP / USGS crossing type is bridge, ford or no
    crossing is not a culvert and is not cut, unless an inventory culvert sized it
    (match_m set: the inventory wins and the row says so)."""
    kept, dropped, notes = [], [], []
    for g in rows or []:
        t = g.get("crossing_type")
        if t in NOT_CULVERT:
            if g.get("match_m") is not None:
                g["note"] = (g.get("note") or "") + "; {} says {}, the inventory culvert " \
                    "is kept".format(str(g.get("crossing_source") or "").split(";")[0], t)
                kept.append(g)
                continue
            g = dict(g)
            g["kind"] = t if t != "none" else "no crossing"
            g["note"] = "not modelled as a culvert: {} ({})".format(
                {"bridge": "a bridge", "ford": "a ford / low-water crossing",
                 "none": "no crossing structure"}[t], g.get("crossing_note") or "")
            dropped.append(g)
        else:
            kept.append(g)
    if dropped:
        by = {}
        for g in dropped:
            by[g["kind"]] = by.get(g["kind"], 0) + 1
        notes.append("{} road crossing(s) are not culverts by their SARP / USGS type ({}); they "
                     "are listed in culvert_candidates.csv and not cut".format(
                         len(dropped), ", ".join("{} {}".format(v, k) for k, v in
                                                 sorted(by.items()))))
    return kept, dropped, notes


def bridge_crossings(points):
    """The crossing points typed bridge, as crestburn.bridge_points dicts (kind "bridge", x, y;
    no span), so the crest burn leaves them open."""
    return [{"kind": "bridge", "x": p["x"], "y": p["y"], "span_ft": None,
             "source": _label(p)} for p in points or []
            if p.get("crossing_type") == "bridge"]


SHARED_FILE = "culverts.geojson"


def write_shared_file(path, rows, crs=None):
    """The rows the run models (both inverts set) as Boann's shared culvert file (grid/
    crossings.py write_geojson form: barrel lines, sizes in feet), so `boann prep deck`,
    `boann prep check` and a standalone Boann case read the Runner's culverts. Each feature
    also carries match_m, crossing_source, crossing_type and on_dam. Returns (path, n) or
    (None, 0) when no row is modelled."""
    import json
    feats = []
    for g in rows or []:
        if g.get("invert_up_m") is None or g.get("invert_dn_m") is None:
            continue
        h = dict(g)
        h["barrel_line"] = burn_line(g)
        f = _X.to_feature(h, "us")
        pr = f["properties"]
        for k in ("match_m", "crossing_source", "crossing_type", "crossing_m"):
            if g.get(k) is not None:
                pr[k] = g[k]
        pr["on_dam"] = bool(g.get("on_dam"))
        feats.append(f)
    if not feats:
        return None, 0
    fc = {"type": "FeatureCollection", "features": feats}
    if crs:
        c = str(crs)
        fc["crs"] = {"type": "name", "properties": {"name": c if len(c) < 64 else
                                                    (_epsg_of(c) or "work CRS")}}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(fc, fh, indent=1)
    return path, len(feats)


def _epsg_of(wkt):
    import re
    m = re.findall(r'AUTHORITY\["EPSG","(\d+)"\]\]$', str(wkt).strip())
    return "EPSG:{}".format(m[-1]) if m else None
