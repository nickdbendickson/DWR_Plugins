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
             exit code 0 = HEC-RAS can mesh it, 1 = it cannot, 2 = bad input.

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
CORNER_FACE_FRAC = 1e-3     # faces under 0.1 % of the cell size: split corners (qhull)
SMALL_CELL_FRAC = 0.05      # cell under 5 % of the nominal cell area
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
    small = np.array([has[k] is not None for k in range(n)]) & (frac < SMALL_CELL_FRAC)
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
    for k in np.argsort(frac + np.where(small, 0.0, np.inf))[:WORST_N]:
        if not small[k]:
            break
        worst.append({"why": "cell {:.1%} of a full cell".format(float(frac[k])),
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


def gate(points, perimeter, cell, clip=None, perimeter_tol=None):
    """The final check: HEC-RAS's own limits (hecras_breaklines.voronoi_precheck) plus quality().
    Returns {'ok', 'check' (precheck summary), 'quality' (without private keys), 'why' [text],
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
    if chk["short_perimeter_faces"]:
        why.append("{} sliver perimeter face(s)".format(chk["short_perimeter_faces"]))
    if chk["perimeter_corners_near_edge"]:
        why.append("{} perimeter corner(s) on a cell edge".format(
            chk["perimeter_corners_near_edge"]))
    if q["points_outside"]:
        why.append("{} computation point(s) outside the perimeter".format(q["points_outside"]))
    return {"ok": not why, "check": hbl.precheck_summary(chk), "why": why,
            "quality": {k: v for k, v in q.items() if not k.startswith("_")},
            "_cells": cl, "_quality": q}


def summary_text(g, len_name="ft"):
    q = g["quality"]
    return ("{c:,} cells, {f:,} faces; smallest cell {s} of a full cell ({sc} under {sf:.0%}); "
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
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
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
    from .hecras_model import perimeter_clip
    per = np.asarray(a["perimeter"], float)
    cell = a["cell"] or _nominal(a["points"])
    return gate(a["points"], per, cell, clip=perimeter_clip(per),
                perimeter_tol=perimeter_tol), cell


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
    args = ap.parse_args(argv)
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
                       "check": g["check"], "quality": g["quality"]})
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, default=float)
    return 0 if ok else 1


if __name__ == "__main__":                                   # pragma: no cover
    sys.exit(main())
