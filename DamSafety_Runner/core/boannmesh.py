"""boannmesh (Runner 3.150.0): the 2D-area mesh as HEC-RAS will build it, checked before HEC-RAS
sees it, and the same check on any HEC-RAS geometry file.

HEC-RAS makes a 2D area's cells as the Voronoi diagram of its computation points, clipped to the
perimeter. The Runner already builds the points so that HEC-RAS can mesh them
(hecras_breaklines.fix_faces: no cell over 8 sides, no face point shared by more than 8 cells, no
perimeter cell cut in two, no sliver perimeter face, no perimeter corner on a cell edge). Points
still move after that check (the structure connection lines are built into them), so this module:

  gate()     runs that check again on the FINAL points (a hard gate: HEC-RAS refuses such a mesh)
             and adds quality figures HEC-RAS does not stop on but that make it cycle its time
             step or misplace flow: tiny cells, big jumps in cell size across a face, very short
             faces, faces the line between the two cell centres misses, points outside or almost
             on the perimeter;
  cells()    the clipped cells themselves (area, sides, worst neighbour ratio);
  write_geojson()  the cells (all, or only the flagged ones and their neighbours) for QGIS;
  read_g01() the 2D areas (perimeter, points, nominal cell) of a HEC-RAS .g01 file;
  main()     python -m <runner package>.core.boannmesh check model.g01 [--area NAME]
             [--geojson cells.geojson] [--all] [--json report.json]
             exit code 0 = HEC-RAS can mesh it (sharp perimeter corners are listed as a
             RISK: HEC-RAS can overflow on them), 1 = it cannot, 2 = bad input.

Needs numpy, scipy (Voronoi) and GDAL's Python bindings (osgeo, for the clip to the perimeter).
"""
import json
import os
import sys

import numpy as np

from . import hecras_breaklines as hbl

MAX_FACES = hbl.MAX_FACES
MAX_CELLS_PER_FACEPOINT = 8
RATIO_WARN = 4.0            # neighbour area ratio above which a face is flagged
SHORT_FACE_FRAC = 0.05      # face shorter than 5 % of the smaller cell's width (sqrt area)
CULVERT_END_FRAC = 0.5      # a culvert end in a cell under half the nominal cell (3.155.0)
CORNER_FACE_FRAC = 1e-3     # faces under 0.1 % of the cell size: split corners (qhull)
SMALL_CELL_FRAC = 0.05      # cell under 5 % of the mean area of its neighbours
MIN_CORNER_DEG = 20.0       # perimeter corner sharper than this: HEC-RAS 7.0.2 overflowed
                            # ("Arithmetic operation resulted in an overflow") on an 11.3 deg
                            # spike (PC for_cloud sets, 12-08); the Runner's own exports drop
                            # such corners (hecras_model.despike_ring, same 20 deg)
NEAR_PERIM_FRAC = 0.02      # point within 2 % of the nominal cell of the perimeter
WORST_N = 10
CELLS_ENV = "NDBREACH_HECRAS_MESH_CELLS"     # flagged (default) | all | 0
CELLS_FILE = "mesh_cells.geojson"


def cells_mode(environ=None):
    v = str((os.environ if environ is None else environ).get(CELLS_ENV, "flagged")
            ).strip().lower()
    if v in ("0", "off", "no", "false", "none", ""):
        return "off"
    return "all" if v in ("all", "every", "full") else "flagged"


# --- geometry helpers ---------------------------------------------------------------------
def _shoelace(ring):
    x, y = ring[:, 0], ring[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _ogr_polygon(pts):
    from osgeo import ogr
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in pts:
        ring.AddPoint_2D(float(x), float(y))
    ring.AddPoint_2D(float(pts[0][0]), float(pts[0][1]))
    p = ogr.Geometry(ogr.wkbPolygon)
    p.AddGeometry(ring)
    return p


def _ogr_rings(g):
    """Exterior rings of a (multi)polygon, largest first, with the total area."""
    from osgeo import ogr
    if g is None or g.IsEmpty():
        return [], 0.0
    t = ogr.GT_Flatten(g.GetGeometryType())
    if t == ogr.wkbPolygon:
        polys = [g]
    else:
        polys = [g.GetGeometryRef(i) for i in range(g.GetGeometryCount())
                 if ogr.GT_Flatten(g.GetGeometryRef(i).GetGeometryType()) == ogr.wkbPolygon]
    out = []
    for p in polys:
        a = np.asarray(p.GetGeometryRef(0).GetPoints(), float)[:, :2]
        if len(a) > 1 and np.allclose(a[0], a[-1]):
            a = a[:-1]
        out.append((abs(p.GetArea()), a))
    out.sort(key=lambda t: -t[0])
    return [r for _, r in out], float(sum(a for a, _ in out))


def _clip_segment(poly, a, b):
    """The piece(s) of segment a-b inside `poly` -> (length, midpoint) of the longest piece."""
    from osgeo import ogr
    ln = ogr.Geometry(ogr.wkbLineString)
    ln.AddPoint_2D(float(a[0]), float(a[1]))
    ln.AddPoint_2D(float(b[0]), float(b[1]))
    g = ln.Intersection(poly)
    if g is None or g.IsEmpty():
        return 0.0, None
    parts = []
    t = ogr.GT_Flatten(g.GetGeometryType())
    if t == ogr.wkbLineString:
        parts = [g]
    elif t in (ogr.wkbMultiLineString, ogr.wkbGeometryCollection):
        parts = [g.GetGeometryRef(i) for i in range(g.GetGeometryCount())
                 if ogr.GT_Flatten(g.GetGeometryRef(i).GetGeometryType()) == ogr.wkbLineString]
    best, mid = 0.0, None
    for p in parts:
        q = np.asarray(p.GetPoints(), float)[:, :2]
        L = float(np.hypot(*np.diff(q, axis=0).T).sum())
        if L > best:
            best, mid = L, 0.5 * (q[0] + q[-1])
    return best, mid


def _voronoi(pts, per):
    lo, hi = per.min(axis=0), per.max(axis=0)
    pad = 10.0 * float(max(hi - lo))
    frame = np.array([[lo[0] - pad, lo[1] - pad], [hi[0] + pad, lo[1] - pad],
                      [hi[0] + pad, hi[1] + pad], [lo[0] - pad, hi[1] + pad]])
    return hbl.centred_voronoi(np.vstack([pts, frame]))


def perimeter_clip(perimeter):
    """clip(corners) for hecras_breaklines.voronoi_precheck: a Voronoi cell clipped to the 2D
    area as HEC-RAS builds it -> {'sides', 'pieces' (polygons it falls into; HEC-RAS refuses a
    cell split in two), 'perimeter_faces' [lengths of the pieces of the perimeter inside it]}.
    (hecras_model.perimeter_clip, moved here in 3.150.0 so this module needs only numpy, scipy
    and osgeo.)"""
    from osgeo import ogr
    per = np.asarray(perimeter, float)
    poly = _ogr_polygon(per)
    ring = ogr.Geometry(ogr.wkbLineString)
    for x, y in list(per) + [per[0]]:
        ring.AddPoint_2D(float(x), float(y))

    def _parts(g):
        if g is None or g.IsEmpty():
            return []
        t = ogr.GT_Flatten(g.GetGeometryType())
        if t == ogr.wkbLineString:
            return [np.asarray(g.GetPoints(), float)[:, :2]]
        if t in (ogr.wkbMultiLineString, ogr.wkbGeometryCollection):
            out = []
            for i in range(g.GetGeometryCount()):
                out += _parts(g.GetGeometryRef(i))
            return out
        return []

    def clip(corners):
        cell = _ogr_polygon(corners)
        cp = cell.Intersection(poly)
        if cp is None or cp.IsEmpty():
            return {"sides": 0, "pieces": 0, "perimeter_faces": []}
        rr, _ = _ogr_rings(cp)
        parts = [p for p in _parts(ring.Intersection(cell)) if len(p) >= 2]
        # the ring's start point cuts one piece in two: join pieces that share an end
        merged = True
        while merged and len(parts) > 1:
            merged = False
            for i in range(len(parts)):
                for j in range(i + 1, len(parts)):
                    a, b = parts[i], parts[j]
                    if np.allclose(a[-1], b[0]):
                        parts[i] = np.vstack([a, b[1:]])
                    elif np.allclose(b[-1], a[0]):
                        parts[i] = np.vstack([b, a[1:]])
                    else:
                        continue
                    del parts[j]
                    merged = True
                    break
                if merged:
                    break
        lens = [float(np.hypot(*np.diff(p, axis=0).T).sum()) for p in parts]
        return {"sides": len(rr[0]) if rr else 0, "pieces": len(rr), "perimeter_faces": lens}

    return clip


def sharp_corners(perimeter, min_deg=MIN_CORNER_DEG):
    """Perimeter corners sharper than min_deg (the angle between the two edges at the corner;
    a repeated vertex counts as 0): [(index, x, y, degrees)], sharpest first."""
    r = np.asarray(perimeter, float)
    if len(r) > 1 and np.array_equal(r[0], r[-1]):   # exact repeat only; see hecras_perim.interior_angles
        r = r[:-1]
    a = np.roll(r, 1, 0) - r
    b = np.roll(r, -1, 0) - r
    la, lb = np.hypot(*a.T), np.hypot(*b.T)
    with np.errstate(invalid="ignore", divide="ignore"):
        c = np.where((la > 0) & (lb > 0), (a * b).sum(1) / (la * lb), 1.0)
    deg = np.degrees(np.arccos(np.clip(c, -1.0, 1.0)))
    bad = np.nonzero(deg < min_deg)[0]
    return [(int(k), float(r[k, 0]), float(r[k, 1]), round(float(deg[k]), 1))
            for k in bad[np.argsort(deg[bad])]]


# --- the cells and their faces ------------------------------------------------------------
def cells(points, perimeter):
    """The Voronoi cell of each point clipped to the perimeter, as HEC-RAS builds it.
    Returns {'vor', 'area' (n), 'sides' (n), 'ring' (list: largest piece, None if no cell),
    'interior' (n bool: no corner outside the perimeter), 'pieces' (n)}."""
    pts = np.asarray(points, float).reshape(-1, 2)
    per = np.asarray(perimeter, float)
    n = len(pts)
    vor = _voronoi(pts, per)
    vin = hbl.inside(vor.vertices[:, 0], vor.vertices[:, 1], per)
    poly = None
    area = np.zeros(n)
    sides = np.zeros(n, np.int64)
    pieces = np.ones(n, np.int64)
    interior = np.zeros(n, bool)
    rings = [None] * n
    for i in range(n):
        reg = vor.regions[vor.point_region[i]]
        if not reg or -1 in reg:
            pieces[i] = 0
            continue
        v = vor.vertices[reg]
        if all(vin[r] for r in reg):
            interior[i] = True
            rings[i] = v
            area[i] = _shoelace(v)
            sides[i] = len(reg)
            continue
        if poly is None:
            poly = _ogr_polygon(per)
        rr, a = _ogr_rings(_ogr_polygon(v).Intersection(poly))
        pieces[i] = len(rr)
        if rr:
            rings[i] = rr[0]
            sides[i] = len(rr[0])
            area[i] = a
    return {"vor": vor, "vin": vin, "area": area, "sides": sides, "ring": rings,
            "interior": interior, "pieces": pieces}


def faces(points, perimeter, cl):
    """Every face between two cells inside the perimeter: arrays 'i', 'j', 'length',
    'offset' (distance from where the line between the two centres crosses the face line to
    the middle of the face, over half the face length: above 1 the centre line misses the
    face)."""
    pts = np.asarray(points, float).reshape(-1, 2)
    per = np.asarray(perimeter, float)
    n = len(pts)
    vor, vin = cl["vor"], cl["vin"]
    rp = np.asarray(vor.ridge_points)
    rv = np.asarray([r if len(r) == 2 else (-1, -1) for r in vor.ridge_vertices])
    keep = (rp[:, 0] < n) & (rp[:, 1] < n) & (rv[:, 0] >= 0) & (rv[:, 1] >= 0)
    rp, rv = rp[keep], rv[keep]
    a, b = vor.vertices[rv[:, 0]], vor.vertices[rv[:, 1]]
    length = np.hypot(*(b - a).T)
    mid = 0.5 * (a + b)
    both_in = vin[rv[:, 0]] & vin[rv[:, 1]]
    poly = None
    for k in np.nonzero(~both_in)[0]:
        if poly is None:
            poly = _ogr_polygon(per)
        L, m = _clip_segment(poly, a[k], b[k])
        length[k] = L
        if m is not None:
            mid[k] = m
    ok = length > 0
    rp, length, mid = rp[ok], length[ok], mid[ok]
    cmid = 0.5 * (pts[rp[:, 0]] + pts[rp[:, 1]])
    with np.errstate(divide="ignore", invalid="ignore"):
        offset = np.where(length > 0, np.hypot(*(cmid - mid).T) / (0.5 * length), np.inf)
    return {"i": rp[:, 0], "j": rp[:, 1], "length": length, "offset": offset, "mid": mid}


def quality(points, perimeter, cell, cl=None, fc=None):
    """The figures HEC-RAS does not stop on but that matter to its run, for the final points.
    `cell` = the nominal cell size (model units)."""
    pts = np.asarray(points, float).reshape(-1, 2)
    per = np.asarray(perimeter, float)
    n = len(pts)
    cl = cells(pts, per) if cl is None else cl
    fc = faces(pts, per, cl) if fc is None else fc
    area = cl["area"]
    cell = float(cell)
    i, j, L = fc["i"], fc["j"], fc["length"]
    ai, aj = area[i], area[j]
    lo = np.minimum(ai, aj)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(lo > 0, np.maximum(ai, aj) / lo, np.inf)
    corner = L < CORNER_FACE_FRAC * cell
    width = np.sqrt(np.maximum(lo, 0.0))
    short = (~corner) & (L < SHORT_FACE_FRAC * width)
    # counted, not flagged: a tiny face between diagonal neighbours is normal (near-square
    # points), and on a jittered square layout a fifth of the faces are missed by the line
    # between the centres; it is a figure to compare meshes by
    miss = (~corner) & (~short) & (fc["offset"] > 1.0)
    big = ratio > RATIO_WARN
    cell_ratio = np.ones(n)
    np.maximum.at(cell_ratio, i, ratio)
    np.maximum.at(cell_ratio, j, ratio)
    has = cl["ring"]
    frac = area / (cell * cell)
    # small against its own neighbours (a 50 ft band cell among band cells is not small)
    nsum, ncnt = np.zeros(n), np.zeros(n)
    np.add.at(nsum, i, aj)
    np.add.at(nsum, j, ai)
    np.add.at(ncnt, i, 1.0)
    np.add.at(ncnt, j, 1.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        nfrac = np.where(ncnt > 0, area / (nsum / np.maximum(ncnt, 1.0)), 1.0)
    small = np.array([has[k] is not None for k in range(n)]) & (nfrac < SMALL_CELL_FRAC)
    inside = hbl.inside(pts[:, 0], pts[:, 1], per)
    dper = hbl.ring_dist(pts[:, 0], pts[:, 1], per)
    near = inside & (dper < NEAR_PERIM_FRAC * cell)
    flags = {}

    def _flag(idx, why):
        for k in np.atleast_1d(idx):
            flags.setdefault(int(k), []).append(why)
    _flag(np.nonzero(small)[0], "small cell")
    _flag(np.nonzero(~inside)[0], "point outside perimeter")
    _flag(np.nonzero(near)[0], "point on perimeter")
    _flag(np.unique(np.r_[i[big], j[big]]), "size jump")
    worst = []
    order = np.argsort(-ratio)[:WORST_N]
    for k in order:
        if not big[k]:
            break
        worst.append({"why": "size jump {:.1f}x".format(float(ratio[k])),
                      "cells": [int(i[k]) + 1, int(j[k]) + 1],
                      "xy": [round(float(v), 1) for v in fc["mid"][k]]})
    for k in np.argsort(nfrac + np.where(small, 0.0, np.inf))[:WORST_N]:
        if not small[k]:
            break
        worst.append({"why": "cell {:.1%} of its neighbours".format(float(nfrac[k])),
                      "cells": [int(k) + 1], "xy": [round(float(v), 1) for v in pts[k]]})
    ok_faces = ~corner
    fin_ratio = ratio[np.isfinite(ratio)]
    fa = frac[[r is not None for r in has]] if n else np.zeros(0)
    return {
        "cells": int(n),
        "faces": int(ok_faces.sum()),
        "corner_faces": int(corner.sum()),
        "smallest_cell_fraction": round(float(fa.min()), 4) if len(fa) else None,
        "small_cells": int(small.sum()),
        "max_neighbour_ratio": round(float(fin_ratio.max()), 2) if len(fin_ratio) else None,
        "size_jumps": int(big.sum()),
        "shortest_face": round(float(L[ok_faces].min()), 3) if ok_faces.any() else None,
        "short_faces": int(short.sum()),
        "centre_line_misses": int(miss.sum()),
        "points_outside": int((~inside).sum()),
        "points_on_perimeter": int(near.sum()),
        "min_point_to_perimeter": round(float(dper[inside].min()), 3) if inside.any() else None,
        "flagged_cells": int(len(flags)),
        "worst": worst,
        "_flags": flags,
        "_cell_ratio": cell_ratio,
    }


def gate(points, perimeter, cell, clip=None, perimeter_tol=None, sharp_fail=False,
         culvert_ends=None, base_cell=None, chamfer=None):
    """The final check: HEC-RAS's own limits (hecras_breaklines.voronoi_precheck) plus quality().
    Perimeter corners under MIN_CORNER_DEG fail only with sharp_fail (the Runner's own build,
    whose perimeter is despiked); otherwise they are a risk: HEC-RAS 7.0.2 overflowed on an
    11.3 deg spike in two sets and meshed it in a third, and meshed Grok Run A with 14.9 and
    19.8 deg corners (PC, 12-08), so the corner alone does not decide it.
    3.185.0: `chamfer` is the perimeter chamfer this build resolved (hecras_perim.settings(),
    which the export already has as pc_cfg). It decides the REMEDY the perimeter-corner warning
    names, not the band those warnings cover: the band is what HEC-RAS may choke on, which no
    setting of this build's changes. Without it the hecras_perim defaults are read, which is
    right for a caller that does not configure the chamfer.
    Returns {'ok', 'check' (precheck summary), 'quality' (without private keys), 'why' [text],
    'risk' [text], 'warn' [text], 'culvert_ends' (with culvert_ends [(name, xy)]: the ends in a
    cell under CULVERT_END_FRAC of base_cell^2, base_cell defaulting to cell),
    '_cells', '_quality'}."""
    pts = np.asarray(points, float).reshape(-1, 2)
    per = np.asarray(perimeter, float)
    chk = hbl.voronoi_precheck(pts, per, clip=clip, perimeter_tol=perimeter_tol)
    cl = cells(pts, per)
    q = quality(pts, per, cell, cl=cl)
    why = []
    if len(chk["over"]):
        why.append("{} cell(s) with more than {} faces".format(len(chk["over"]), MAX_FACES))
    if chk["facepoints_over"]:
        why.append("{} face point(s) shared by more than {} cells".format(
            chk["facepoints_over"], MAX_CELLS_PER_FACEPOINT))
    if chk["split_cells"]:
        why.append("{} perimeter cell(s) cut in two".format(chk["split_cells"]))
    if q["points_outside"]:
        why.append("{} computation point(s) outside the perimeter".format(q["points_outside"]))
    from . import hecras_perim as hperim
    sharp = sharp_corners(per)
    # 3.185.0: sharp_corners selects on the raw angle but reports it rounded to one decimal, so
    # every angle compared against a threshold below is the RAW one and the rounded value is only
    # ever displayed. Mixing the two is what let a corner of 19.97 deg read "is 20 deg (under
    # 20: HEC-RAS can overflow)" and sit in the 20-40 band at the same time.
    # hecras_perim.interior_angles is the unrounded measure, indexed as sharp_corners indexes it
    # (both drop a repeated closing vertex); over 180 is a notch, whose unsigned angle is 360-a.
    inner = hperim.interior_angles(per) if len(per) > 2 else ()

    def _raw(k, shown):
        """The unsigned angle at vertex k, unrounded; `shown` if there is no angle for it."""
        if k >= len(inner):
            return float(shown)
        a = float(inner[k])
        return 360.0 - a if a > 180.0 else a

    risk = []
    for k, x, y, deg in sharp[:WORST_N]:
        (why if sharp_fail else risk).append("perimeter corner {} at ({:.1f}, {:.1f}) is {:g} deg (under {:g}: HEC-RAS "
                   "can overflow)".format(k + 1, x, y, round(_raw(k, deg), 2), MIN_CORNER_DEG))
    if len(sharp) > WORST_N:
        (why if sharp_fail else risk).append("{} more sharp perimeter corner(s)".format(
            len(sharp) - WORST_N))
    # warnings only: HEC-RAS meshed sets with grid points on perimeter corners (PC
    # hybrid_B4_00, 12-08); the Runner's own build still clears them (fix_faces)
    warn = []
    # 3.182.0: perimeter corners of MIN_CORNER_DEG to hecras_perim.MIN_ANGLE_DEG (20-40 deg) pass
    # the 20 deg check but can still sliver a boundary face: HEC-RAS 7.0.2 stopped the Absaraka
    # ND00199 export with "2 face errors detected on the perimeter of the mesh" on 33.8 and
    # 39.0 deg corners. A warning only (never in why), so no mesh that passed before fails now.
    #
    # The remedy named has to match the corner, which takes a second angle. sharp_corners
    # measures the unsigned angle between the two edges, so a 30 deg spike sticking out of the
    # outline and a 30 deg notch cut into it both read 30: the notch's interior angle is 330.
    # The chamfer goes by the interior angle (hecras_perim._ring_angles) and never blunts a
    # reflex vertex, because blunting one would add area; the hecras_perim test named
    # "perim chamfer leaves a sharp reflex notch alone" pins that. So a notch told
    # "perim_chamfer on fixes it" sends the engineer to a switch that provably cannot move
    # that corner. And the chamfer runs before this gate (hecras_model._build), leaving
    # corners near the dam or breach and cuts that would cross the outline, so even a convex
    # corner here may be one the chamfer saw and declined: the chamfer's own note in the same
    # list says which, and this line points at it rather than promising a fix.
    # 3.185.0: the REMEDY follows the chamfer that will actually run; the band does not.
    # hecras_perim.settings() resolves the chamfer's threshold from the perim_chamfer_deg build
    # option or NDBREACH_HECRAS_PERIM_CHAMFER_DEG (1 to 90 deg), with MIN_ANGLE_DEG only as its
    # default, and a set-back of 0 blunts nothing at all (it also turns the chamfer off). The
    # 3.182.0 line read the constant for both, so with the threshold at 25 a 35 deg corner was
    # told "perim_chamfer on blunts it" while chamfer_ring(min_deg=25) moved nothing.
    #
    # The band itself stays on the constant on purpose. How sharp a corner HEC-RAS may report a
    # face error on is a property of HEC-RAS, not of this build's settings: 7.0.2 stopped on
    # 33.8 and 39.0 deg. Narrowing the band to a lowered chamfer threshold would have silenced
    # the warning on exactly those corners, which is the opposite of what the band is for.
    cham = dict(chamfer or {})
    face_deg = float(hperim.MIN_ANGLE_DEG)
    cham_deg = float(cham.get("deg", hperim.MIN_ANGLE_DEG))
    moves = float(cham.get("setback_ft", hperim.SETBACK_FT)) > 0.0
    if face_deg > MIN_CORNER_DEG:
        # 3.185.0: sharp_corners decides membership on the raw angle but reports it rounded to
        # one decimal, so filtering this band on the reported angle put a corner of, say, 19.97
        # deg in both lists: the under-20 line above (raw 19.97 < 20) and this band (rounded
        # 20.0 >= 20), one corner read as a failure and as a 20-40 warning in the same report.
        # The band is the complement of that list by vertex index, which no rounding straddles.
        under = {t[0] for t in sharp}
        mid = [t for t in sharp_corners(per, face_deg) if t[0] not in under]
        band = "({:g}-{:g} deg: HEC-RAS 7.0.2 may report 'face errors detected on the perimeter "
        band += "of the mesh'; {})"
        for k, x, y, deg in mid[:WORST_N]:
            notch = k < len(inner) and float(inner[k]) > 180.0
            raw = _raw(k, deg)
            what = ("perimeter corner {} at ({:.1f}, {:.1f}) is a {:g} deg notch into the outline "
                    if notch else "perimeter corner {} at ({:.1f}, {:.1f}) is {:g} deg ")
            if notch:
                fix = ("the perimeter chamfer never blunts a notch, so the outline itself "
                       "needs editing")
            elif not moves:
                # 3.185.0: perim_chamfer_ft 0 means "do not move corners", which also turns the
                # chamfer off (hecras_perim.settings), so "turn it on" cannot move this corner.
                fix = ("the perimeter chamfer is set to move nothing (perim_chamfer_ft 0), so "
                       "the outline itself needs editing")
            elif raw >= cham_deg:
                # 3.185.0: the configured chamfer only blunts corners under its own threshold,
                # so this corner is above what it will touch however it is switched. The test is
                # on the raw angle because chamfer_ring's own test is (hecras_perim: "if ang >=
                # min_deg: continue"); comparing the rounded one told a 39.97 deg corner that a
                # 40 deg chamfer leaves it, when that chamfer blunts exactly such a corner.
                fix = ("the perimeter chamfer is set to blunt corners under {:g} deg "
                       "(perim_chamfer_deg), so it leaves this one; the outline itself needs "
                       "editing".format(cham_deg))
            else:
                fix = ("the perimeter chamfer, perim_chamfer on, blunts it unless the chamfer "
                       "note says it was left alone")
            warn.append(what.format(k + 1, x, y, round(raw, 2))
                        + band.format(MIN_CORNER_DEG, face_deg, fix))
        if len(mid) > WORST_N:
            warn.append("{} more perimeter corner(s) between {:g} and {:g} deg".format(
                len(mid) - WORST_N, MIN_CORNER_DEG, face_deg))
    if chk["short_perimeter_faces"]:
        warn.append("{} sliver perimeter face(s)".format(chk["short_perimeter_faces"]))
    if chk["perimeter_corners_near_edge"]:
        warn.append("{} perimeter corner(s) on a cell edge".format(
            chk["perimeter_corners_near_edge"]))
    ce = culvert_end_cells(pts, cl, culvert_ends, base_cell or cell)
    if ce["small"]:
        warn.append("{} culvert end(s) in a cell under {:.0%} of a full cell: {}".format(
            ce["small"], CULVERT_END_FRAC, ", ".join(ce["names"][:WORST_N])))
        for k in ce["cells"]:
            q["_flags"].setdefault(int(k), []).append("culvert end in small cell")
    return {"ok": not why, "check": hbl.precheck_summary(chk), "why": why, "risk": risk,
            "warn": warn, "culvert_ends": {k: v for k, v in ce.items() if k != "cells"},
            "sharp_corners": [list(t) for t in sharp],
            "quality": {k: v for k, v in q.items() if not k.startswith("_")},
            "_cells": cl, "_quality": q}


def culvert_end_cells(points, cl, ends, cell, frac=CULVERT_END_FRAC):
    """The culvert ends [(name, xy)] whose cell (the nearest computation point's) is under
    frac x cell^2 -> {'ends', 'small', 'names', 'cells', 'smallest_fraction'}."""
    out = {"ends": 0, "small": 0, "names": [], "cells": [], "smallest_fraction": None}
    if not ends:
        return out
    from scipy.spatial import cKDTree
    pts = np.asarray(points, float).reshape(-1, 2)
    xy = np.asarray([e for _, e in ends], float).reshape(-1, 2)
    idx = cKDTree(pts).query(xy)[1]
    fr = cl["area"][idx] / float(cell) ** 2
    bad = np.nonzero(fr < frac)[0]
    out.update(ends=int(len(ends)), small=int(len(bad)),
               names=sorted(set(str(ends[k][0]) for k in bad)),
               cells=sorted(set(int(idx[k]) for k in bad)),
               smallest_fraction=round(float(fr.min()), 3))
    return out


def summary_text(g, len_name="ft"):
    q = g["quality"]
    return ("{c:,} cells, {f:,} faces; smallest cell {s} of a full cell ({sc} under {sf:.0%} of "
            "their neighbours); "
            "largest jump in cell size across a face {r}x ({rj} faces over {rw:g}x); shortest "
            "face {sh} {u} ({sn} under {ff:.0%} of the cell width, normal between diagonal "
            "neighbours); {m} longer faces the centre line misses; nearest point to the "
            "perimeter {mp} {u}; {fl:,} cells flagged").format(
        c=q["cells"], f=q["faces"], s=q["smallest_cell_fraction"], sc=q["small_cells"],
        sf=SMALL_CELL_FRAC, r=q["max_neighbour_ratio"], rj=q["size_jumps"], rw=RATIO_WARN,
        sh=q["shortest_face"], u=len_name, sn=q["short_faces"], ff=SHORT_FACE_FRAC,
        m=q["centre_line_misses"], mp=q["min_point_to_perimeter"], fl=q["flagged_cells"])


def write_geojson(path, points, g, crs=None, mode="flagged", cell=None):
    """The cells as polygons (1-based 'cell' = HEC-RAS's order of the points) with 'sides',
    'area', 'area_frac' (of the nominal cell), 'max_ratio' and 'flags'. mode 'flagged': only
    flagged cells and their neighbours. Returns the number of cells written."""
    pts = np.asarray(points, float).reshape(-1, 2)
    cl, q = g["_cells"], g["_quality"]
    flags = q["_flags"]
    over = set(int(k) for k in np.nonzero(cl["sides"] > MAX_FACES)[0])
    for k in over:
        flags.setdefault(k, []).append("over {} faces".format(MAX_FACES))
    if mode == "all":
        pick = range(len(pts))
    else:
        sel = set(flags)
        if sel:
            vor = cl["vor"]
            rp = np.asarray(vor.ridge_points)
            m = np.isin(rp[:, 0], list(sel)) | np.isin(rp[:, 1], list(sel))
            sel |= set(int(v) for v in rp[m].ravel() if v < len(pts))
        pick = sorted(sel)
    c2 = float(cell) ** 2 if cell else None
    feats = []
    for k in pick:
        r = cl["ring"][k]
        if r is None:
            continue
        ring = [[round(float(x), 2), round(float(y), 2)] for x, y in r]
        ring.append(ring[0])
        feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                      "properties": {
                          "cell": int(k) + 1, "sides": int(cl["sides"][k]),
                          "area": round(float(cl["area"][k]), 1),
                          "area_frac": round(float(cl["area"][k]) / c2, 4) if c2 else None,
                          "max_ratio": round(float(q["_cell_ratio"][k]), 2)
                          if np.isfinite(q["_cell_ratio"][k]) else None,
                          "flags": "; ".join(flags.get(k, []))}})
    doc = {"type": "FeatureCollection", "name": "boannmesh_cells", "features": feats}
    if crs:
        doc["crs"] = {"type": "name", "properties": {"name": crs}}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"))
    os.replace(tmp, path)
    return len(feats)


# --- HEC-RAS geometry files ---------------------------------------------------------------
def _fields16(line):
    s = line.rstrip("\r\n")
    out = []
    for k in range(0, len(s), 16):
        t = s[k:k + 16].strip()
        if t:
            out.append(float(t))
    return out


def _read_xy(lines, k, n):
    vals = []
    while len(vals) < 2 * n and k < len(lines):
        vals += _fields16(lines[k])
        k += 1
    if len(vals) < 2 * n:
        raise ValueError("expected {} coordinate pairs, found {}".format(n, len(vals) // 2))
    return np.asarray(vals[:2 * n], float).reshape(n, 2), k


def read_g01(path):
    """The 2D flow areas of a HEC-RAS geometry file: [{'name', 'perimeter', 'points',
    'cell'}] ('cell' from 'Storage Area Point Generation Data', None if blank)."""
    # Latin-1 (every byte maps to one character) and split on the file's own line end, the
    # same as boannmesh_cvt.rewrite_g01_points, so an area name read here matches there
    with open(path, encoding="latin-1", newline="") as f:
        raw = f.read()
    lines = raw.split("\r\n" if "\r\n" in raw else "\n")
    areas, cur, k = [], None, 0
    while k < len(lines):
        ln = lines[k]
        key, _, val = ln.partition("=")
        if key == "Storage Area":
            cur = {"name": val.split(",")[0].strip(), "perimeter": None, "points": None,
                   "cell": None, "is2d": False}
            areas.append(cur)
        elif cur is not None and key == "Storage Area Surface Line":
            cur["perimeter"], k = _read_xy(lines, k + 1, int(val.strip() or 0))
            continue
        elif cur is not None and key == "Storage Area Is2D":
            cur["is2d"] = val.strip() not in ("0", "")
        elif cur is not None and key == "Storage Area Point Generation Data":
            nums = [v for v in val.split(",") if v.strip()]
            if nums:
                try:
                    cur["cell"] = float(nums[-1])
                except ValueError:
                    pass
        elif cur is not None and key == "Storage Area 2D Points":
            cur["points"], k = _read_xy(lines, k + 1, int(val.strip() or 0))
            continue
        k += 1
    return [a for a in areas if a["is2d"] and a["points"] is not None
            and a["perimeter"] is not None]


def _nominal(pts):
    """Median distance to the nearest neighbour (when the file gives no cell size)."""
    from scipy.spatial import cKDTree
    d, _ = cKDTree(pts).query(pts, k=2)
    return float(np.median(d[:, 1]))


def check_area(a, perimeter_tol=None):
    per = np.asarray(a["perimeter"], float)
    cell = a["cell"] or _nominal(a["points"])
    # 3.185.0: `boannmesh check` prints gate()'s warnings verbatim, so the perimeter-corner
    # remedy has to read the same chamfer settings this process can see. Without it the CLI
    # named the hecras_perim defaults while NDBREACH_HECRAS_PERIM_CHAMFER_DEG / _FT were set,
    # telling the engineer to turn on a chamfer that would leave the corner where it is.
    from . import hecras_perim as hperim
    cham, _ = hperim.settings_for_export()
    return gate(a["points"], per, cell, clip=perimeter_clip(per),
                perimeter_tol=perimeter_tol, chamfer=cham), cell


def _generate(args):
    """`boannmesh generate`: rebuild a HEC-RAS export's 2D computation points with a centroidal
    Voronoi tessellation (core/boannmesh_cvt).

    Every selected area is generated, face-fixed and gated FIRST, in memory. Only when every
    area passes is anything written: the .g01.bak (unless --no-backup; an existing one, the
    earlier original, is kept), then all areas in one replace of the .g01. A gate failure, a
    missing GDAL or a bad argument leaves the .g01 byte-for-byte as it was and exits non-zero
    (1 = an area failed the gate, 2 = cannot run). It also refuses (2) a .g01 with culvert
    connections unless --allow-culverts (barrel ends are not refitted here), and one whose
    .g01.hdf already holds a preprocessed mesh unless --drop-hdf (HEC-RAS would keep the old
    mesh). Breaklines AND connection lines are kept as faces, each area with its own lines only.
    --units m converts the perimeter face tolerances."""
    import glob
    import shutil
    import tempfile
    from . import boannmesh_cvt as cvt
    if args.count is not None and args.count < 1:
        print("boannmesh: --count must be a positive number of cells (got {})".format(args.count))
        return 2
    try:                                        # the gate builds the cells with GDAL: check now
        from osgeo import ogr  # noqa: F401
    except ImportError as e:
        print("boannmesh: generate needs GDAL's Python bindings (osgeo) for the mesh gate ({}); "
              "nothing was changed".format(e))
        return 2
    g01 = args.path
    if os.path.isdir(g01):
        found = sorted(glob.glob(os.path.join(g01, "*.g01")))
        if not found:
            print("boannmesh: no .g01 file in {}".format(g01))
            return 2
        if len(found) > 1:
            print("boannmesh: {} holds {} .g01 files ({}); name the one to rewrite".format(
                g01, len(found), ", ".join(os.path.basename(f) for f in found)))
            return 2
        g01 = found[0]
    try:
        areas = read_g01(g01)
        bls = cvt.read_g01_breaklines(g01, connections=True)
    except (OSError, ValueError) as e:
        print("boannmesh: cannot read {}: {}".format(g01, e))
        return 2
    culv = [b["name"] for b in bls if b.get("culvert")]
    if culv and not args.allow_culverts:
        # the full export also fits each barrel end into a full cell and checks the
        # connection alignment; generate only keeps faces on the connection lines
        print("boannmesh: {} has culvert connection(s) ({}). generate keeps faces on every "
              "connection and breakline but does not refit barrel ends; rebuild the export with "
              "NDBREACH_HECRAS_MESH=cvt instead, or pass --allow-culverts. Nothing was changed."
              .format(g01, ", ".join(culv)))
        return 2
    hdf = g01 + ".hdf"
    if os.path.exists(hdf) and not args.drop_hdf:
        # HEC-RAS preprocessing skips mesh generation when this HDF already has cells, so the
        # old mesh would run instead of the new points
        print("boannmesh: {} exists (an already-preprocessed mesh, which HEC-RAS would keep "
              "using). Pass --drop-hdf to move it aside to .hdf.stale. Nothing was changed."
              .format(hdf))
        return 2
    if args.area:
        areas = [a for a in areas if a["name"] == args.area]
    if not areas:
        print("boannmesh: no 2D area with computation points in {}".format(g01))
        return 2
    print("boannmesh generate: {} ({} area(s): {})".format(
        g01, len(areas), ", ".join(a["name"] for a in areas)))
    all_lines = [b["line"] for b in bls]
    ft = 1.0 if args.units == "ft" else 0.3048          # the .g01's length unit, per foot
    ptol = (hbl.PERIM_SHORT_MIN * ft, hbl.PERIM_VERTEX_MIN * ft)
    new_pts, failed = {}, []
    for a in areas:
        per = np.asarray(a["perimeter"], float)
        cell = a["cell"] or _nominal(a["points"])
        target = args.count or len(a["points"])
        lines = cvt.lines_for_area(all_lines, per, tol=0.5 * cell)   # only this area's lines
        try:
            res = cvt.generate(per, cell, lines=lines, target_count=target)
        except ValueError as e:                 # CvtCountError, a bad size field
            print("{}: FAIL - {}".format(a["name"], e))
            failed.append(a["name"])
            continue
        # the sample-based CVT can leave a few cells over HEC-RAS's 8-face limit near junctions and
        # the coarse fringe; hbl.fix_faces removes them (keeping the breakline pairs), the same step
        # the full export runs after the seed points are made
        pts2, _, finfo = hbl.fix_faces(res["points"], per, protected=res["fixed_mask"],
                                       clip=perimeter_clip(per), perimeter_tol=ptol)
        g = cvt.quality(pts2, per, cell, junctions=res["junctions"])
        c = g["cvt"]
        print("{}: {:,} points (was {:,}); {}".format(
            a["name"], len(pts2), len(a["points"]),
            "OK - HEC-RAS can mesh it" if g["ok"] else "FAIL - " + "; ".join(g["why"])))
        print("  faces/cell {}; mean {}; max {}; centroid offset/h {}; neighbour ratio {}; "
              "{} breakline junction(s)".format(
                  c["faces_histogram"], c["mean_faces"], c["max_faces"],
                  c["mean_centroid_offset_over_h"], c["max_neighbour_ratio"],
                  c["breakline_junctions"]))
        for w in g["risk"]:
            print("  RISK: {} - fix: remove the corner".format(w))
        if g["ok"]:
            new_pts[a["name"]] = pts2
        else:
            failed.append(a["name"])
    if failed:
        print("boannmesh: {} area(s) failed ({}); {} was NOT changed".format(
            len(failed), ", ".join(failed), g01))
        return 1
    # every area passed: write them all to a temporary copy, then replace the .g01 once
    fd, tmp = tempfile.mkstemp(suffix=".g01", dir=os.path.dirname(os.path.abspath(g01)))
    os.close(fd)
    try:
        shutil.copyfile(g01, tmp)
        for name, pts in new_pts.items():
            cvt.rewrite_g01_points(tmp, name, pts)
        kept_bak = False
        if not args.no_backup:
            # keep the FIRST backup: a second `generate` would otherwise overwrite the original
            # .g01 with an already-rewritten one and the hand-made points could not be restored
            if os.path.exists(g01 + ".bak"):
                kept_bak = True
            else:
                shutil.copyfile(g01, g01 + ".bak")
        moved_hdf = False
        if os.path.exists(hdf):                     # only reached with --drop-hdf
            # move the old mesh aside FIRST: if HEC-RAS still holds it open this fails and the
            # .g01 has not been touched yet
            os.replace(hdf, hdf + ".stale")
            moved_hdf = True
        try:
            os.replace(tmp, g01)
        except BaseException:
            if moved_hdf:
                os.replace(hdf + ".stale", hdf)
            raise
        if moved_hdf:
            print("moved the old preprocessed mesh aside: {}.stale".format(hdf))
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    man = os.path.join(os.path.dirname(os.path.abspath(g01)), "PACKAGE_MANIFEST.json")
    if os.path.exists(man):
        print("NOTE: {} still records the old .g01 (size, SHA-256, cell count); it no longer "
              "matches this geometry.".format(man))
    if args.no_backup:
        print("points rewritten in {}".format(g01))
    elif kept_bak:
        print("points rewritten in {} (the existing .g01.bak, the earlier original, was kept)"
              .format(g01))
    else:
        print("points rewritten in {} (.g01.bak written)".format(g01))
    return 0


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="boannmesh",
                                 description="Check a HEC-RAS 2D area mesh before HEC-RAS "
                                             "builds it.")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("check", help="check the 2D area(s) of a .g01 file")
    c.add_argument("g01")
    c.add_argument("--area", help="only this 2D area (name)")
    c.add_argument("--geojson", help="write the cells here")
    c.add_argument("--all", action="store_true", help="every cell, not only the flagged ones")
    c.add_argument("--crs", help="CRS name for the GeoJSON, e.g. EPSG:2266")
    c.add_argument("--json", help="write the report here")
    c.add_argument("--units", default="ft", help="length unit name for the text (ft or m)")
    gn = sub.add_parser("generate", help="rebuild an export's 2D computation points with a CVT")
    gn.add_argument("path", help="the export folder or a .g01 file")
    gn.add_argument("--area", help="only this 2D area (name)")
    gn.add_argument("--count", type=int, help="target cell count (default: keep the current count)")
    gn.add_argument("--no-backup", action="store_true", help="do not write a .g01.bak")
    gn.add_argument("--units", choices=("ft", "m"), default="ft",
                    help="the .g01's length unit (sets the perimeter face tolerances)")
    gn.add_argument("--allow-culverts", action="store_true",
                    help="rewrite even with culvert connections (barrel ends are not refitted)")
    gn.add_argument("--drop-hdf", action="store_true",
                    help="move an existing .g01.hdf (old preprocessed mesh) aside to .hdf.stale")
    args = ap.parse_args(argv)
    if args.cmd == "generate":
        return _generate(args)
    if args.cmd != "check":
        ap.print_help()
        return 2
    try:
        areas = read_g01(args.g01)
    except (OSError, ValueError) as e:
        print("boannmesh: cannot read {}: {}".format(args.g01, e))
        return 2
    if args.area:
        areas = [a for a in areas if a["name"] == args.area]
    if not areas:
        print("boannmesh: no 2D area with computation points in {}".format(args.g01))
        return 2
    report, ok = [], True
    for a in areas:
        g, cell = check_area(a)
        ok &= g["ok"]
        c_ = g["check"]
        print("{}: {} (nominal cell {:g} {u})".format(
            a["name"], "OK - HEC-RAS can mesh it" if g["ok"] else
            "FAIL - " + "; ".join(g["why"]), cell, u=args.units))
        for w in g["risk"]:
            print("  RISK: {} - fix: remove the corner".format(w))
        for w in g["warn"]:
            print("  warning: " + w)
        print("  limits: most sides {}, face points most {} cells, perimeter: {} cut in two, "
              "{} sliver faces, {} corners on a cell edge".format(
                  c_["max_sides"], c_["max_cells_per_facepoint"], c_["split_cells"],
                  c_["short_perimeter_faces"], c_["perimeter_corners_near_edge"]))
        print("  quality: " + summary_text(g, args.units))
        for w in g["quality"]["worst"]:
            print("    {} at {} (cells {})".format(w["why"], w["xy"], w["cells"]))
        if args.geojson:
            path = args.geojson
            if len(areas) > 1:
                root, ext = os.path.splitext(path)
                path = "{}_{}{}".format(root, a["name"].replace(" ", "_"), ext or ".geojson")
            nw = write_geojson(path, a["points"], g, crs=args.crs,
                               mode="all" if args.all else "flagged", cell=cell)
            print("  {:,} cells written to {}".format(nw, path))
        report.append({"area": a["name"], "cell": cell, "ok": g["ok"], "why": g["why"],
                       "risk": g["risk"], "warn": g["warn"], "check": g["check"], "quality": g["quality"]})
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, default=float)
    return 0 if ok else 1


if __name__ == "__main__":                                   # pragma: no cover
    sys.exit(main())
