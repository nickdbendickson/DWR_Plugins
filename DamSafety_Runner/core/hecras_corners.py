"""3.162.0: corner cells where two line bands meet (Absaraka A3 / D4, HEC-RAS 7.0.2, 2026-12-09).

Where two banded lines (hecras_bands: roads, rail, structures, breaklines) meet at a corner - one
line ending on the other, or two lines sharing an end point - the cell just inside the corner sits
on both bands' first rows. In the Absaraka 1 m run that cell (65647, inside the corner of Band road
72 and Band road 197 next to the 33RD ST S bridge opening) was 3,167 ft2 with its lowest 1 m ground
about 2 ft or more below the ground of the lowest 10 % of the cell: a narrow pit (the ditch
corner) that HEC-RAS wets first. It was one of the three cells of most of the 8,345 'maximum
iterations' lines over 0.5 ft. D4 merged the points of the corner block into it (7 points
removed, 65647 kept): the cell became about 7,600 ft2 and the pit shallower; A3 is D4 run 48 h.

The general rule here, on the final computation points:

* corners: an end of a banded line within JOIN_FRAC x the band spacing s of another banded line
  (its end: an L corner; its middle: a T, two corners), the two lines at least MIN_DEG off
  straight. The corner cell is the point nearest the corner inside the corner's wedge (at least
  INSIDE_FRAC x s off both lines) within NEAR_FRAC x s of it.
* check: the corner cell's ground (the terrain sampled over its Voronoi cell, clipped to the
  perimeter): pit = its PCT-th percentile less its minimum. A pit deeper than pit_ft (default
  1 ft) is flagged.
* merge (the default): the points inside the same wedge within MERGE_FRAC x s of the corner cell's
  point (not near a structure connection line, the dam or breach lines, a protected point or the
  perimeter) are removed, so the corner block becomes one cell. The merge is kept only when the
  pit gets shallower and no cell near the corner has more than hecras_breaklines.MAX_FACES faces
  it did not already have (3.166.0: the merged cell and the cells that take over the removed
  points' sides, not the merged cell alone); otherwise the points stay and the corner is
  reported as left. A neighbourhood the Voronoi cannot be built on (collinear or duplicate
  points) leaves the corner as it is; it never stops the export.

Settings (build option, else environment): corner_cells / NDBREACH_HECRAS_CORNER_CELLS ('merge' |
'check' | 'off', default 'merge'), corner_pit_ft / NDBREACH_HECRAS_CORNER_PIT_FT (1.0). 'off'
gives the points of 3.159.0; 'check' only reports. Without line bands there is nothing to do.
"""
import math
import os

import numpy as np

MODES = ("merge", "check", "off")
DEFAULT_MODE = "merge"
MODE_ENV = "NDBREACH_HECRAS_CORNER_CELLS"
PIT_ENV = "NDBREACH_HECRAS_CORNER_PIT_FT"
PIT_FT = 1.0            # a corner cell's 10th percentile this far above its minimum is a pit
PCT = 10.0
JOIN_FRAC = 0.5         # a line end this x s from another line meets it
MIN_DEG = 30.0          # ... at least this far off straight (180 deg)
INSIDE_FRAC = 0.25      # wedge points at least this x s off both lines
NEAR_FRAC = 1.5         # the corner cell: within this x s of the corner
MERGE_FRAC = 2.3        # D4: the block within this x s of the corner cell's point goes
KEEP_FRAC = 1.0         # never a point within this x s of a structure connection line
EDGE_CELLS = 2.0        # ... or within this many cells of the perimeter
SAMPLE_FRAC = 0.04      # the cell's ground sampled every this x s


class CornerError(ValueError):
    """A bad corner-cell setting."""


def settings(o=None, environ=None):
    """{'mode', 'pit_ft'}: the build options win over the environment, then the defaults."""
    env = os.environ if environ is None else environ
    o = o or {}
    mode = o.get("corner_cells")
    if mode in (None, ""):
        mode = env.get(MODE_ENV) or DEFAULT_MODE
    if mode is True:
        mode = DEFAULT_MODE
    if mode is False:
        mode = "off"
    mode = str(mode).strip().lower()
    mode = {"on": "merge", "1": "merge", "yes": "merge", "true": "merge", "0": "off",
            "no": "off", "false": "off", "none": "off"}.get(mode, mode)
    if mode not in MODES:
        raise CornerError("corner_cells must be one of {} (got {!r})".format(", ".join(MODES),
                                                                           mode))
    pit = o.get("corner_pit_ft")
    if pit in (None, ""):
        pit = env.get(PIT_ENV) or PIT_FT
    try:
        pit = float(pit)
    except (TypeError, ValueError):
        raise CornerError("corner_pit_ft must be a number of feet (got {!r})".format(pit))
    if not 0.0 < pit <= 50.0:
        raise CornerError("corner_pit_ft must be above 0 and at most 50 ft (got {})".format(pit))
    return {"mode": mode, "pit_ft": pit}


def _unit(v):
    n = float(np.hypot(*v))
    return v / n if n > 0 else v


def _seg_project(line, p):
    """(distance, point, segment index, along the segment 0..1) of p's nearest point on line."""
    a, b = line[:-1], line[1:]
    ab = b - a
    L2 = np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-12)
    t = np.clip(np.einsum("ij,ij->i", p - a, ab) / L2, 0.0, 1.0)
    q = a + ab * t[:, None]
    d = np.hypot(*(q - p).T)
    k = int(np.argmin(d))
    return float(d[k]), q[k], k, float(t[k])


def _end_dir(line, end):
    """The unit direction from a line's end (0 first, 1 last) into the line."""
    p0 = line[0] if end == 0 else line[-1]
    rest = line[1:] if end == 0 else line[-2::-1]
    for q in rest:
        if np.hypot(*(q - p0)) > 1e-9:
            return _unit(q - p0)
    return np.zeros(2)


def corners(lines, s, join_frac=JOIN_FRAC, min_deg=MIN_DEG):
    """The corners where banded lines meet: [{'xy', 'a', 'b', 'lines': (i, j), 'deg'}], a and b
    the unit directions along the two lines away from the corner (the wedge between them is the
    inside). lines: [(n, 2) arrays]; s: the band spacing."""
    L = [np.asarray(ln, float).reshape(-1, 2) for ln in lines]
    tol = float(join_frac) * float(s)
    out = []
    cos_max = math.cos(math.radians(180.0 - float(min_deg)))
    seen = []
    for i, li in enumerate(L):
        if len(li) < 2:
            continue
        for end in (0, 1):
            e = li[0] if end == 0 else li[-1]
            a = _end_dir(li, end)
            for j, lj in enumerate(L):
                if j == i or len(lj) < 2:
                    continue
                d, q, k, t = _seg_project(lj, e)
                if d > tol:
                    continue
                Lj = np.r_[0.0, np.cumsum(np.hypot(*np.diff(lj, axis=0).T))]
                sj = Lj[k] + t * (Lj[k + 1] - Lj[k])
                if sj <= tol:
                    dirs = [_end_dir(lj, 0)]
                elif sj >= Lj[-1] - tol:
                    dirs = [_end_dir(lj, 1)]
                else:
                    tj = _unit(lj[k + 1] - lj[k])
                    dirs = [tj, -tj]
                xy = np.asarray(0.5 * (e + q), float)
                for b in dirs:
                    c = float(np.dot(a, b))
                    if c <= cos_max:          # (nearly) straight on: no corner
                        continue
                    bis = _unit(a + b)
                    # the same corner seen from the other line's end (an L): once
                    if any(np.hypot(*(xy - x0)) <= tol and float(np.dot(bis, b0)) > 0.99
                           for x0, b0 in seen):
                        continue
                    seen.append((xy, bis))
                    out.append({"xy": xy, "a": a, "b": b, "lines": (i, j),
                                "deg": round(math.degrees(math.acos(max(-1.0, min(1.0, c)))), 1)})
    return out


def in_wedge(xy, c, margin=0.0):
    """True for the points of xy inside corner c's wedge, at least margin off both sides."""
    xy = np.asarray(xy, float).reshape(-1, 2)
    v = xy - c["xy"][None, :]
    a, b = c["a"], c["b"]
    ab = a[0] * b[1] - a[1] * b[0]
    if abs(ab) < 1e-9:
        return np.zeros(len(xy), bool)
    sg = 1.0 if ab > 0 else -1.0
    ca = sg * (a[0] * v[:, 1] - a[1] * v[:, 0])        # > 0: on b's side of a
    cb = sg * (v[:, 0] * b[1] - v[:, 1] * b[0])        # > 0: on a's side of b
    return (ca > margin) & (cb > margin)


def cell_ground(points, k, raster, perimeter=None, step=None):
    """(area, minimum, PCT-th percentile) of the ground over point k's Voronoi cell (sampled
    every step, inside the perimeter when given); NaNs without terrain."""
    from scipy.spatial import cKDTree
    from . import hecras_breaklines as hbl
    pts = np.asarray(points, float).reshape(-1, 2)
    tree = cKDTree(pts)
    kk = int(min(13, len(pts)))
    d, _ = tree.query(pts[k], k=kk)
    d = np.atleast_1d(d)
    R = float(np.max(d)) if kk > 1 else 1.0
    h = float(step) if step else max(R / 60.0, 1e-3)
    g = np.arange(-R, R + 1e-9, h)
    X, Y = np.meshgrid(pts[k, 0] + g, pts[k, 1] + g)
    xy = np.column_stack([X.ravel(), Y.ravel()])
    m = tree.query(xy)[1] == k
    if perimeter is not None and m.any():
        idx = np.flatnonzero(m)
        m[idx] = hbl.inside(xy[idx, 0], xy[idx, 1], np.asarray(perimeter, float))
    xy = xy[m]
    if not len(xy):
        return 0.0, float("nan"), float("nan")
    z = np.asarray(hbl.bilinear(raster, xy), float)
    z = z[np.isfinite(z)]
    area = float(len(xy)) * h * h
    if not len(z):
        return area, float("nan"), float("nan")
    return area, float(z.min()), float(np.percentile(z, PCT))


def _qhull_error():
    try:
        from scipy.spatial import QhullError
    except ImportError:                                  # pragma: no cover - scipy < 1.10
        from scipy.spatial.qhull import QhullError
    return QhullError


def local_faces(points, centre, radius, margin):
    """3.166.0: (indices, faces): for the points within radius of centre, the number of faces of
    each one's Voronoi cell, from the Voronoi diagram (as hecras_breaklines.voronoi_precheck
    counts them: centred, so near-cocircular points do not make round-off faces) of the points
    within radius + margin of centre (margin: a few point spacings, so every inner cell is
    closed; four far frame points close the cells on the hull, as voronoi_precheck's do, so a cell
    on the edge of the point set counts its sides, unclipped, before and after a merge alike).
    None when it cannot be built: fewer than four points, or a neighbourhood that is
    collinear or all duplicates (QhullError)."""
    from scipy.spatial import cKDTree
    from . import hecras_breaklines as hbl
    pts = np.asarray(points, float).reshape(-1, 2)
    if len(pts) < 4:
        return None
    centre = np.asarray(centre, float)
    outer = np.asarray(cKDTree(pts).query_ball_point(centre, float(radius) + float(margin)),
                       dtype=np.int64)
    if len(outer) < 4:
        return None
    lo, hi = pts[outer].min(axis=0), pts[outer].max(axis=0)
    pad = 10.0 * float(max(max(hi - lo), 1e-6))
    frame = np.array([[lo[0] - pad, lo[1] - pad], [hi[0] + pad, lo[1] - pad],
                      [hi[0] + pad, hi[1] + pad], [lo[0] - pad, hi[1] + pad]])
    try:
        vor = hbl._CentredVoronoi(np.vstack([pts[outer], frame]), centre)
    except (_qhull_error(), ValueError):
        return None
    inner = np.flatnonzero(np.hypot(*(pts[outer] - centre).T) <= float(radius))
    faces = np.zeros(len(inner), np.int64)
    for n, i in enumerate(inner):
        reg = vor.regions[vor.point_region[i]]
        if reg and -1 not in reg:
            faces[n] = len(reg)
    return outer[inner], faces


def carry_protected(old_points, old_protected, new_points, tol=1e-6):
    """3.166.0: the protected mask of new_points: a new point is protected when an old protected
    point sits at the same place (within tol). For a step that rebuilds the point array without
    returning the mask (the structure breaklines)."""
    from scipy.spatial import cKDTree
    new = np.asarray(new_points, float).reshape(-1, 2)
    out = np.zeros(len(new), bool)
    old = np.asarray(old_points, float).reshape(-1, 2)
    keep = np.zeros(len(old), bool) if old_protected is None else np.asarray(old_protected, bool)
    if not len(new) or not keep.any():
        return out
    d, _ = cKDTree(old[keep]).query(new, distance_upper_bound=float(tol))
    return np.isfinite(d)


def run(points, perimeter, band_lines, s, raster, units, mode="merge", pit_ft=PIT_FT,
        keep_lines=(), protected=None, cell=None):
    """Check (and with mode 'merge', merge) the corner cells of the line bands. band_lines: the
    banded lines ([(n, 2)], model units), s their spacing, raster: hecras_structures.read_raster
    of the terrain, keep_lines: lines whose nearby points never go (structure connections, dam,
    breach), protected: bool per point that never goes. Returns (points, info)."""
    from scipy.spatial import cKDTree
    from . import hecras_breaklines as hbl
    pts = np.asarray(points, float).reshape(-1, 2)
    info = {"mode": mode, "pit_ft": float(pit_ft), "corners": 0, "checked": 0, "flagged": [],
            "merged": [], "left": [], "points_removed": 0}
    if mode == "off" or not band_lines or not len(pts):
        return pts, info
    s = float(s)
    cell = float(cell or s)
    hmax = max(s, cell)
    pit_u = float(units.from_ft(pit_ft))
    cs = corners(band_lines, s)
    info["corners"] = len(cs)
    if not cs:
        return pts, info
    per = np.asarray(perimeter, float)
    keep = np.zeros(len(pts), bool) if protected is None else np.asarray(protected, bool).copy()
    for ln in keep_lines or ():
        ln = np.asarray(ln, float).reshape(-1, 2)
        if len(ln) >= 2:
            keep |= hbl.poly_dist(pts[:, 0], pts[:, 1], ln) <= KEEP_FRAC * s
    keep |= hbl.ring_dist(pts[:, 0], pts[:, 1], per) <= EDGE_CELLS * cell
    tree = cKDTree(pts)
    step = SAMPLE_FRAC * s
    alive = np.ones(len(pts), bool)
    done = set()
    for c in cs:
        near = [i for i in tree.query_ball_point(c["xy"], NEAR_FRAC * s) if alive[i]]
        if not near:
            continue
        ok = in_wedge(pts[near], c, INSIDE_FRAC * s)
        if not ok.any():
            continue
        cand = np.asarray(near)[ok]
        k = int(cand[np.argmin(np.hypot(*(pts[cand] - c["xy"]).T))])
        if k in done:
            continue
        done.add(k)
        kc = int(np.count_nonzero(alive[:k]))
        area, zmin, zp = cell_ground(pts[alive], kc, raster, per, step)
        info["checked"] += 1
        pit = zp - zmin
        rec = {"point": [round(float(v), 2) for v in pts[k]],
               "corner": [round(float(v), 2) for v in c["xy"]], "angle_deg": c["deg"],
               "area": round(area, 1), "min": round(zmin, 2), "p10": round(zp, 2),
               "pit": round(pit, 2)}
        if not (math.isfinite(pit) and pit > pit_u):
            continue
        info["flagged"].append(rec)
        if mode != "merge":
            continue
        blk = [i for i in tree.query_ball_point(pts[k], MERGE_FRAC * s)
               if i != k and alive[i] and not keep[i]]
        if blk:
            blk = [int(i) for i in np.asarray(blk)[in_wedge(pts[blk], c, INSIDE_FRAC * s)]]
        if not blk:
            info["left"].append(dict(rec, why="no point of the corner block may go"))
            continue
        trial = alive.copy()
        trial[blk] = False
        kc2 = int(np.count_nonzero(trial[:k]))
        a2, m2, p2 = cell_ground(pts[trial], kc2, raster, per, step)
        why, nf = None, None
        if not (math.isfinite(p2 - m2) and (p2 - m2) < pit):
            why = "the merged cell's pit is no shallower ({:.2f})".format(p2 - m2)
        else:
            reach = MERGE_FRAC * s + 2.0 * hmax
            after = local_faces(pts[trial], pts[k], reach, 3.0 * hmax)
            if after is None:
                why = "the faces around the merged cell could not be counted (degenerate points)"
            else:
                ti, tf = np.flatnonzero(trial)[after[0]], after[1]
                before = local_faces(pts[alive], pts[k], reach, 3.0 * hmax)
                was = {} if before is None else dict(zip(np.flatnonzero(alive)[before[0]].tolist(),
                                                         before[1].tolist()))
                nf = int(tf[ti == k][0]) if (ti == k).any() else None
                over = [(int(i), int(f)) for i, f in zip(ti, tf)
                        if f > hbl.MAX_FACES and f > was.get(int(i), 0)]
                if nf is None:
                    why = "the merged cell's faces could not be counted"
                elif over:
                    j, f = max(over, key=lambda t_: t_[1])
                    why = ("the merged cell would have {} faces (HEC-RAS allows {})".format(
                        nf, hbl.MAX_FACES) if j == k else
                        "the merge would give the cell at {:.0f}, {:.0f} {} faces (HEC-RAS "
                        "allows {})".format(pts[j][0], pts[j][1], f, hbl.MAX_FACES))
        if why:
            info["left"].append(dict(rec, why=why))
            continue
        alive = trial
        info["merged"].append(dict(rec, removed=len(blk), area_after=round(a2, 1),
                                   min_after=round(m2, 2), p10_after=round(p2, 2),
                                   pit_after=round(p2 - m2, 2), faces_after=nf))
        info["points_removed"] += len(blk)
    return pts[alive], info


def note(info, units):
    """The build note (None when there were no corners or the check is off)."""
    if not info or info.get("mode") == "off" or not info.get("corners"):
        return None
    u = units.len_name
    fl, mg, lf = info["flagged"], info["merged"], info["left"]
    txt = ("Corner cells: {} line-band corner(s), {} corner cell(s) checked, {} with a pit "
           "deeper than {:g} ft (the ground of the cell's lowest {:g} % more than that above its "
           "minimum)".format(info["corners"], info["checked"], len(fl), info["pit_ft"], PCT))
    if info["mode"] == "check":
        if fl:
            txt += ": " + "; ".join("at {:.0f}, {:.0f} (pit {:.2f} {u}, {:,.0f} {u}2)".format(
                r["point"][0], r["point"][1], r["pit"], r["area"], u=u) for r in fl)
        return txt + "; check only ({}=merge merges them).".format(MODE_ENV)
    if mg:
        txt += "; {} merged with the corner block ({:,} point(s) removed): {}".format(
            len(mg), info["points_removed"], "; ".join(
                "at {:.0f}, {:.0f}: {:,.0f} -> {:,.0f} {u}2, pit {:.2f} -> {:.2f} {u}".format(
                    r["point"][0], r["point"][1], r["area"], r["area_after"], r["pit"],
                    r["pit_after"], u=u) for r in mg))
    if lf:
        txt += "; left as they are: {}".format("; ".join(
            "at {:.0f}, {:.0f} ({})".format(r["point"][0], r["point"][1], r["why"]) for r in lf))
    return txt + " ({}=off turns this off).".format(MODE_ENV)
