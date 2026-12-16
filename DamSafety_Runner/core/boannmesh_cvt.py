"""boannmesh_cvt (Runner 3.173.0): place the HEC-RAS 2D computation points with a centroidal
Voronoi tessellation (CVT) driven by a size field, so HEC-RAS rebuilds only the cells the Runner
designed and then computes their terrain property tables.

HEC-RAS makes a 2D area's cells as the Voronoi diagram of its computation points, clipped to the
perimeter (see boannmesh). Today the export writes a grid (or a gmsh layout) and lets HEC-RAS
mesh it; boannmesh.gate only checks the result. This module is the opt-in alternative: it places
every point so the Voronoi diagram is already the mesh we want.

Opt-in only. hecras_model uses it when NDBREACH_HECRAS_MESH=cvt; the default (unset, or 'hec')
leaves the export on exactly the code path it uses today, so the output is byte-identical.

The point set is:

  fixed points, which Lloyd never moves:
    * perimeter: one row inset h/2 inside the perimeter, spacing the local size h;
    * breaklines (dam crest, connection and band lines): along each line, at spacing h, a mirrored
      pair at +/- h/2 across the line normal, so the pair's shared Voronoi face lies on the line
      (the same face HEC-RAS's breakline enforcement makes); where two lines meet, the pairs in the
      junction are dropped and one point is placed at the junction (flagged);
  free points, moved by Lloyd:
    * initialised by sampling the density rho = 1/h^2, then relaxed by a sample-based Lloyd
      iteration (cKDTree owner of a fixed quadrature grid, rho-weighted centroid), with no polygon
      clipping until the final Voronoi is built once for the checks.

The size field h(x) is a raster at about h_base/4 spacing, refined (smaller h) near the breach,
structures and fast-changing flow and coarsened (bigger h, up to h_max) in the flat fringe, with a
grading limit so neighbours never jump more than g per step, and rescaled globally to hit a target
cell count. The refinement terms that need terrain or flow rasters are optional: a term whose
raster is missing is skipped (README section 3a).

Needs numpy and scipy only (and, through boannmesh, GDAL for the final quality check). It imports
core.hecras_breaklines and, lazily, core.boannmesh; it does not import DamSafety Core.
"""
import os

import numpy as np

from . import hecras_breaklines as hbl

MESH_ENV = "NDBREACH_HECRAS_MESH"   # hec (default, byte-identical) | cvt
GRADE = 1.3                         # size-field grading limit g: h(x) <= h(y) + (g-1)|x-y|
H_MAX_FACTOR = 2.0                  # h_max defaults to this x h_base
LLOYD_ITERS = 50
LLOYD_MIN_MOVE = 0.01               # stop when the mean free move is under 1 % of the local h
QUAD_FRAC = 1.0 / 3.0               # quadrature grid spacing ~ h_min x this
GRID_FRAC = 0.25                    # size-field raster spacing ~ h_base x this
SEED = 20261215                     # fixed so a build is deterministic (README 3c step 1)
COUNT_TOL = 0.05                    # target cell count +/- 5 % (README 3a / test 6)
MAX_GRID_NODES = 4_000_000          # cap the size-field raster and the candidate / quadrature grids


# --- opt-in gate --------------------------------------------------------------------------
def env_mode(environ=None):
    v = str((os.environ if environ is None else environ).get(MESH_ENV, "hec")).strip().lower()
    return "cvt" if v == "cvt" else "hec"


def enabled(environ=None):
    """True only when NDBREACH_HECRAS_MESH=cvt. Everything else (unset, 'hec', anything) is the
    current behaviour, so the export is byte-identical to today."""
    return env_mode(environ) == "cvt"


# --- small geometry helpers ---------------------------------------------------------------
def _open_ring(perimeter):
    per = np.asarray(perimeter, float).reshape(-1, 2)
    if len(per) > 1 and np.allclose(per[0], per[-1]):
        per = per[:-1]
    return per


def _inside(pts, per):
    pts = np.atleast_2d(np.asarray(pts, float))
    return hbl.inside(pts[:, 0], pts[:, 1], per)


def _poly_centroid(ring):
    r = np.asarray(ring, float)
    x, y = r[:, 0], r[:, 1]
    cross = x * np.roll(y, -1) - np.roll(x, -1) * y
    a = 0.5 * cross.sum()
    if abs(a) < 1e-12:
        return r.mean(0)
    cx = ((x + np.roll(x, -1)) * cross).sum() / (6.0 * a)
    cy = ((y + np.roll(y, -1)) * cross).sum() / (6.0 * a)
    return np.array([cx, cy])


def _thin(pts, sf, frac):
    """Greedily drop points closer than frac x local h to one kept earlier (a cKDTree keeps this
    near-linear; the index order makes it deterministic)."""
    from scipy.spatial import cKDTree
    pts = np.asarray(pts, float).reshape(-1, 2)
    if len(pts) == 0:
        return pts
    h = sf.h(pts)
    tree = cKDTree(pts)
    alive = np.ones(len(pts), bool)
    for i in range(len(pts)):
        if not alive[i]:
            continue
        for j in tree.query_ball_point(pts[i], frac * float(h[i])):
            if j > i and alive[j]:
                alive[j] = False
    return pts[alive]


def _poly_len(line):
    q = np.asarray(line, float).reshape(-1, 2)
    return float(np.hypot(*np.diff(q, axis=0).T).sum()) if len(q) > 1 else 0.0


# --- the size field h(x) ------------------------------------------------------------------
def _grade_limit(H, step, g, passes=200):
    """h(x) <= h(y) + (g - 1) |x - y|: a few sweeps of a distance-based min filter so no two grid
    neighbours (orthogonal or diagonal) differ by more than the grade allows."""
    H = H.copy()
    d = (g - 1.0) * step
    dd = (g - 1.0) * step * np.sqrt(2.0)
    for _ in range(passes):
        before = H.copy()
        H[:, 1:] = np.minimum(H[:, 1:], H[:, :-1] + d)
        H[:, :-1] = np.minimum(H[:, :-1], H[:, 1:] + d)
        H[1:, :] = np.minimum(H[1:, :], H[:-1, :] + d)
        H[:-1, :] = np.minimum(H[:-1, :], H[1:, :] + d)
        H[1:, 1:] = np.minimum(H[1:, 1:], H[:-1, :-1] + dd)
        H[:-1, :-1] = np.minimum(H[:-1, :-1], H[1:, 1:] + dd)
        H[1:, :-1] = np.minimum(H[1:, :-1], H[:-1, 1:] + dd)
        H[:-1, 1:] = np.minimum(H[:-1, 1:], H[1:, :-1] + dd)
        if np.max(before - H) < 1e-6 * step:
            break
    return H


class SizeField:
    """h(x), the target cell size on a regular raster; rho(x) = 1 / h(x)^2. Bilinear between
    nodes. The grid origin (x0, y0) is the lower-left node and `step` the node spacing."""

    def __init__(self, x0, y0, step, H):
        self.x0, self.y0, self.step = float(x0), float(y0), float(step)
        self.H = np.asarray(H, float)
        self.ny, self.nx = self.H.shape

    def h(self, xy):
        xy = np.atleast_2d(np.asarray(xy, float))
        fx = (xy[:, 0] - self.x0) / self.step
        fy = (xy[:, 1] - self.y0) / self.step
        ix = np.clip(np.floor(fx).astype(int), 0, self.nx - 2)
        iy = np.clip(np.floor(fy).astype(int), 0, self.ny - 2)
        tx = np.clip(fx - ix, 0.0, 1.0)
        ty = np.clip(fy - iy, 0.0, 1.0)
        H = self.H
        return (H[iy, ix] * (1 - tx) * (1 - ty) + H[iy, ix + 1] * tx * (1 - ty) +
                H[iy + 1, ix] * (1 - tx) * ty + H[iy + 1, ix + 1] * tx * ty)

    def rho(self, xy):
        return 1.0 / np.square(self.h(xy))

    def scale(self, factor):
        return SizeField(self.x0, self.y0, self.step, self.H * float(factor))

    @classmethod
    def build(cls, perimeter, h_base, refine=None, h_max=None, g=GRADE, step=None):
        per = _open_ring(perimeter)
        lo, hi = per.min(0), per.max(0)
        span = float(max(hi - lo))
        step = float(step) if step else max(h_base * GRID_FRAC, span / 2000.0)
        nx = int(np.ceil((hi[0] - lo[0]) / step)) + 3
        ny = int(np.ceil((hi[1] - lo[1]) / step)) + 3
        while nx * ny > MAX_GRID_NODES:           # keep the raster bounded on huge areas
            step *= 1.5
            nx = int(np.ceil((hi[0] - lo[0]) / step)) + 3
            ny = int(np.ceil((hi[1] - lo[1]) / step)) + 3
        x0, y0 = lo[0] - step, lo[1] - step
        xs = x0 + np.arange(nx) * step
        ys = y0 + np.arange(ny) * step
        X, Y = np.meshgrid(xs, ys)
        H = np.full((ny, nx), float(h_base))
        hmax = float(h_max) if h_max else H_MAX_FACTOR * float(h_base)
        if refine is not None:
            want = np.asarray(refine(X, Y), float)   # desired h, NaN where the term has no opinion
            m = np.isfinite(want)
            H[m] = np.minimum(H[m], want[m])
        H = np.clip(H, None, hmax)
        H = _grade_limit(H, step, g)
        return cls(x0, y0, step, H)

    def expected_count(self, perimeter):
        """Expected free-point count = integral of rho over the interior."""
        per = _open_ring(perimeter)
        xs = self.x0 + np.arange(self.nx) * self.step
        ys = self.y0 + np.arange(self.ny) * self.step
        X, Y = np.meshgrid(xs, ys)
        ins = _inside(np.column_stack([X.ravel(), Y.ravel()]), per).reshape(self.H.shape)
        return float((ins / np.square(self.H)).sum() * self.step ** 2)


# --- fixed points -------------------------------------------------------------------------
def _walk(line, sf):
    """Points along a polyline at spacing = the local size h, with the unit tangent at each."""
    q = np.asarray(line, float).reshape(-1, 2)
    out = []
    for i in range(len(q) - 1):
        a, b = q[i], q[i + 1]
        seg = b - a
        L = float(np.hypot(*seg))
        if L <= 0:
            continue
        t = seg / L
        s = 0.0
        while s < L - 1e-9:
            p = a + t * s
            out.append((p, t))
            s += max(float(sf.h(np.atleast_2d(p))[0]), sf.step * 0.25)
    out.append((q[-1], out[-1][1] if out else np.array([1.0, 0.0])))
    return out


def perimeter_points(perimeter, sf):
    """One row of points inset h/2 inside the perimeter, spacing the local h. Points crowded at a
    sharp corner are thinned (the gate's sharp_corners check flags any corner still too sharp)."""
    per = _open_ring(perimeter)
    n = len(per)
    pts = []
    for i in range(n):
        a, b = per[i], per[(i + 1) % n]
        seg = b - a
        L = float(np.hypot(*seg))
        if L <= 0:
            continue
        t = seg / L
        s = 0.0
        while s < L - 1e-9:
            p = a + t * s
            h = float(sf.h(np.atleast_2d(p))[0])
            nv = np.array([-t[1], t[0]])
            if not _inside(p + nv * (0.25 * h), per)[0]:
                nv = -nv
            q = p + nv * (0.5 * h)
            if _inside(q, per)[0]:
                pts.append(q)
            s += max(h, sf.step * 0.5)
    return _thin(np.asarray(pts, float).reshape(-1, 2), sf, 0.5)


def breakline_points(lines, sf, perimeter=None):
    """Mirrored pairs along each breakline at spacing h, offset h/2 across the line normal.
    Returns (points, junctions): where pairs from different lines fall within h of each other the
    pairs are dropped and one point placed at the junction (flagged in `junctions`)."""
    from scipy.spatial import cKDTree
    pairs = []           # (a, b, mid, h, line_index)
    for li, line in enumerate(lines):
        for p, t in _walk(line, sf):
            h = float(sf.h(np.atleast_2d(p))[0])
            nv = np.array([-t[1], t[0]])
            pairs.append((p + nv * h / 2.0, p - nv * h / 2.0, p, h, li))
    if not pairs:
        return np.zeros((0, 2)), np.zeros((0, 2))
    mids = np.array([m for _, _, m, _, _ in pairs])
    lidx = np.array([li for *_, li in pairs])
    drop = np.zeros(len(pairs), bool)
    tree = cKDTree(mids)
    for i in range(len(pairs)):
        near = tree.query_ball_point(mids[i], pairs[i][3])
        if any(lidx[j] != lidx[i] for j in near):
            drop[i] = True
    out, junc = [], []
    for i, (a, b, m, h, li) in enumerate(pairs):
        if not drop[i]:
            out.extend([a, b])
    if drop.any():
        for c in _cluster(mids[drop], sf):
            out.append(c)
            junc.append(c)
    pts = np.asarray(out, float).reshape(-1, 2)
    jc = np.asarray(junc, float).reshape(-1, 2)
    if perimeter is not None and len(pts):
        keep = _inside(pts, _open_ring(perimeter))
        pts = pts[keep]
    return pts, jc


def _cluster(points, sf):
    """Group points that lie within the local h of each other; return one centroid per group."""
    from scipy.spatial import cKDTree
    pts = np.asarray(points, float).reshape(-1, 2)
    if len(pts) == 0:
        return []
    tree = cKDTree(pts)
    seen = np.zeros(len(pts), bool)
    groups = []
    for i in range(len(pts)):
        if seen[i]:
            continue
        stack, members = [i], []
        while stack:
            k = stack.pop()
            if seen[k]:
                continue
            seen[k] = True
            members.append(k)
            for j in tree.query_ball_point(pts[k], float(sf.h(np.atleast_2d(pts[k]))[0])):
                if not seen[j]:
                    stack.append(j)
        groups.append(pts[members].mean(0))
    return groups


# --- free points and Lloyd ----------------------------------------------------------------
def _initial_free(perimeter, sf, fixed, rng):
    """Jittered candidate grid thinned by rho: the expected keep count per unit area is rho, so
    the total is about the rho integral (README 3c step 1)."""
    from scipy.spatial import cKDTree
    per = _open_ring(perimeter)
    lo, hi = per.min(0), per.max(0)
    s = max(float(sf.H.min()), sf.step)
    nx, ny = int((hi[0] - lo[0]) / s) + 2, int((hi[1] - lo[1]) / s) + 2
    while nx * ny > MAX_GRID_NODES:
        s *= 1.5
        nx, ny = int((hi[0] - lo[0]) / s) + 2, int((hi[1] - lo[1]) / s) + 2
    xs = lo[0] + (np.arange(nx) + 0.5) * s
    ys = lo[1] + (np.arange(ny) + 0.5) * s
    X, Y = np.meshgrid(xs, ys)
    C = np.column_stack([X.ravel(), Y.ravel()]) + (rng.random((nx * ny, 2)) - 0.5) * s
    C = C[_inside(C, per)]
    if len(C) == 0:
        return C
    accept = rng.random(len(C)) < np.clip((s / sf.h(C)) ** 2, 0.0, 1.0)
    C = C[accept]
    if len(fixed) and len(C):
        C = C[cKDTree(fixed).query(C)[0] > 0.5 * sf.h(C)]
    return C


def _quadrature(perimeter, sf):
    per = _open_ring(perimeter)
    lo, hi = per.min(0), per.max(0)
    s = max(float(sf.H.min()) * QUAD_FRAC, sf.step * 0.5)
    nx, ny = int((hi[0] - lo[0]) / s) + 2, int((hi[1] - lo[1]) / s) + 2
    while nx * ny > MAX_GRID_NODES:
        s *= 1.5
        nx, ny = int((hi[0] - lo[0]) / s) + 2, int((hi[1] - lo[1]) / s) + 2
    xs = lo[0] + (np.arange(nx) + 0.5) * s
    ys = lo[1] + (np.arange(ny) + 0.5) * s
    X, Y = np.meshgrid(xs, ys)
    P = np.column_stack([X.ravel(), Y.ravel()])
    P = P[_inside(P, per)]
    return P, sf.rho(P) * s * s


def lloyd(fixed, free0, perimeter, sf, iters=LLOYD_ITERS, min_move=LLOYD_MIN_MOVE):
    """Sample-based Lloyd relaxation: each free point moves to the rho-weighted centroid of the
    quadrature samples it owns; fixed points never move; points that leave the perimeter or crowd a
    fixed point are dropped. No polygon is clipped (README 3c)."""
    from scipy.spatial import cKDTree
    per = _open_ring(perimeter)
    samples, sw = _quadrature(per, sf)
    free = np.asarray(free0, float).reshape(-1, 2).copy()
    fixed = np.asarray(fixed, float).reshape(-1, 2)
    nf = len(fixed)
    for _ in range(iters):
        if len(free) == 0:
            break
        allp = np.vstack([fixed, free]) if nf else free
        owner = cKDTree(allp).query(samples)[1]
        m = len(allp)
        wx = np.bincount(owner, weights=sw * samples[:, 0], minlength=m)[nf:]
        wy = np.bincount(owner, weights=sw * samples[:, 1], minlength=m)[nf:]
        ww = np.bincount(owner, weights=sw, minlength=m)[nf:]
        has = ww > 0
        new = free.copy()
        new[has, 0] = wx[has] / ww[has]
        new[has, 1] = wy[has] / ww[has]
        hloc = sf.h(free)
        move = np.hypot(*(new - free).T)
        free = new
        free = free[_inside(free, per)]
        if nf and len(free):
            free = free[cKDTree(fixed).query(free)[0] > 0.5 * sf.h(free)]
        if has.any() and float(np.mean(move[has] / np.maximum(hloc[has], 1e-9))) < min_move:
            break
    return free


# --- the public entry point ---------------------------------------------------------------
def generate(perimeter, h_base, lines=None, refine=None, h_max=None, target_count=None,
             g=GRADE, seed=SEED, iters=LLOYD_ITERS, min_move=LLOYD_MIN_MOVE, step=None):
    """The CVT computation points for a 2D area.

    perimeter     the 2D-area boundary (N x 2, open or closed ring)
    h_base        the base cell size (the export's cell size); the field refines below and
                  coarsens above it
    lines         breaklines [[(x, y), ...], ...] (dam crest, connections, bands)
    refine        optional callable (X, Y) -> desired h array (NaN where it has no opinion); the
                  field takes the min. Terms whose rasters are missing are simply left out of it.
    target_count  rescale h globally to hit this cell count within COUNT_TOL (README 3a)

    Returns {'points', 'fixed_mask', 'n_fixed', 'n_free', 'junctions', 'sizefield', 'scale',
    'h_base', 'lines'}. Deterministic for a given seed (README 3c / test 5)."""
    per = _open_ring(perimeter)
    lines = list(lines or [])
    # Pick the global scale analytically so Lloyd runs once, not once per guess: the free count is
    # the rho integral (~ 1/h^2) and the fixed count the line density (~ 1/h), so with h = h_base*s
    #   target = free0 / s^2 + fixed0 / s   ->   quadratic in s.
    sf0 = SizeField.build(per, h_base, refine=refine, h_max=h_max, g=g, step=step)
    scale = 1.0
    if target_count:
        free0 = sf0.expected_count(per)
        bl_len = sum(_poly_len(ln) for ln in lines)
        fixed0 = (_poly_len(np.vstack([per, per[:1]])) + 2.0 * bl_len) / float(h_base)
        t = float(target_count)
        scale = max((fixed0 + np.sqrt(fixed0 ** 2 + 4.0 * t * free0)) / (2.0 * t), 1e-3)
    sf = fixed = free = junc = None
    for attempt in range(2 if target_count else 1):
        sf = (sf0 if scale == 1.0 and attempt == 0 else
              SizeField.build(per, h_base * scale, refine=refine,
                              h_max=(h_max * scale if h_max else None), g=g, step=step))
        perim_pts = perimeter_points(per, sf)
        bl_pts, junc = breakline_points(lines, sf, per) if lines else (np.zeros((0, 2)),
                                                                       np.zeros((0, 2)))
        fixed = _thin(np.vstack([perim_pts, bl_pts]) if len(bl_pts) else perim_pts, sf, 0.5)
        free = lloyd(fixed, _initial_free(per, sf, fixed, np.random.default_rng(seed)),
                     per, sf, iters, min_move)
        total = len(fixed) + len(free)
        if not target_count or total == 0 or abs(total / float(target_count) - 1.0) <= COUNT_TOL:
            break
        scale *= np.sqrt(total / float(target_count))     # one correction if the estimate missed
    points = np.vstack([fixed, free]) if len(free) else fixed
    fixed_mask = np.zeros(len(points), bool)
    fixed_mask[:len(fixed)] = True
    return {"points": points, "fixed_mask": fixed_mask, "n_fixed": int(len(fixed)),
            "n_free": int(len(free)), "junctions": junc, "sizefield": sf, "scale": float(scale),
            "h_base": float(h_base * scale), "lines": lines}


def quality(points, perimeter, cell, culvert_ends=None, junctions=None, base_cell=None):
    """boannmesh.gate on the final points, plus the CVT figures for the run log / README_HECRAS
    (faces-per-cell histogram, mean faces, centroid offset / h, cell areas, neighbour ratio).
    Returns the gate dict with an added 'cvt' block. Needs GDAL (through boannmesh)."""
    from . import boannmesh as bm
    per = _open_ring(perimeter)
    pts = np.asarray(points, float).reshape(-1, 2)
    g = bm.gate(pts, per, cell, clip=bm.perimeter_clip(per), culvert_ends=culvert_ends,
                base_cell=base_cell)
    cl = g["_cells"]
    sides, ring, area, interior = cl["sides"], cl["ring"], cl["area"], cl["interior"]
    meshed = np.array([r is not None for r in ring])
    hist = {}
    for s in sides[meshed]:
        hist[int(s)] = hist.get(int(s), 0) + 1
    offs = [float(np.hypot(*(_poly_centroid(ring[k]) - pts[k]))) / float(cell)
            for k in range(len(pts)) if ring[k] is not None and interior[k]]
    g["cvt"] = {
        "cells": int(meshed.sum()),
        "faces_histogram": dict(sorted(hist.items())),
        "mean_faces": round(float(sides[interior].mean()), 3) if interior.any() else None,
        "max_faces": int(sides[meshed].max()) if meshed.any() else 0,
        "mean_centroid_offset_over_h": round(float(np.mean(offs)), 4) if offs else None,
        "max_neighbour_ratio": g["quality"]["max_neighbour_ratio"],
        "min_cell_area": round(float(area[area > 0].min()), 2) if (area > 0).any() else None,
        "mean_cell_area": round(float(area[area > 0].mean()), 2) if (area > 0).any() else None,
        "breakline_junctions": int(len(junctions)) if junctions is not None else None,
    }
    return g


# --- size-field refinement from export geometry (used by the hecras_model hook) -----------
def _seg_dist(X, Y, line):
    """Least distance from each grid node (X, Y) to a polyline."""
    q = np.asarray(line, float).reshape(-1, 2)
    P = np.column_stack([X.ravel(), Y.ravel()])
    best = np.full(len(P), np.inf)
    for i in range(len(q) - 1):
        a, ab = q[i], q[i + 1] - q[i]
        L2 = float(ab @ ab)
        if L2 <= 0:
            d = np.hypot(*(P - a).T)
        else:
            t = np.clip(((P - a) @ ab) / L2, 0.0, 1.0)
            d = np.hypot(*(P - (a + t[:, None] * ab)).T)
        best = np.minimum(best, d)
    return best.reshape(X.shape)


def refine_from_features(features):
    """Build a size-field refine callable from export geometry.

    features: [(geometry, radius, target_h)], geometry a polyline (M x 2) or a single point
    (1 x 2). refine(X, Y) returns the smallest target_h of the features within their radius of a
    node, NaN where none applies (so the base h stands). This is the geometry-driven part of
    README 3a (finer near the breach, the dam connection and structures). Terrain- and flow-raster
    terms are left to the caller and simply omitted when their rasters are absent."""
    feats = [(np.asarray(g, float).reshape(-1, 2), float(r), float(h)) for g, r, h in features]

    def refine(X, Y):
        out = np.full(X.shape, np.nan)
        for g, r, h in feats:
            d = (np.hypot(X - g[0, 0], Y - g[0, 1]) if len(g) == 1 else _seg_dist(X, Y, g))
            out = np.where((d <= r) & (np.isnan(out) | (h < out)), h, out)
        return out

    return refine


# --- .g01 points rewrite (for the `generate` CLI) -----------------------------------------
def _f16(v):
    """A coordinate in a 16-character field, as hecras_model.f16 writes it (byte-identical)."""
    v = float(v)
    for d in (8, 7, 6, 5, 4, 3, 2, 1, 0):
        s = "{:.{}f}".format(v, d)
        if len(s) <= 15:
            return s.rjust(16)
    raise ValueError("coordinate {} is too large for HEC-RAS".format(v))


def _xy_lines(points, per_line=2):
    pts = [(float(x), float(y)) for x, y in points]
    return ["".join(_f16(x) + _f16(y) for x, y in pts[i:i + per_line])
            for i in range(0, len(pts), per_line)]


def read_g01_breaklines(path):
    """The BreakLine polylines of a .g01: [{'name', 'line' (M x 2)}]."""
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    out, cur, k = [], None, 0
    while k < len(lines):
        key, _, val = lines[k].partition("=")
        if key == "BreakLine Name":
            cur = {"name": val.strip(), "line": None}
        elif cur is not None and key == "BreakLine Polyline":
            n = int(val.strip() or 0)
            xy, vals, k = [], [], k + 1
            while len(vals) < 2 * n and k < len(lines):
                s = lines[k].rstrip("\r\n")
                vals += [float(s[j:j + 16]) for j in range(0, len(s), 16) if s[j:j + 16].strip()]
                k += 1
            cur["line"] = np.asarray(vals[:2 * n], float).reshape(n, 2)
            out.append(cur)
            cur = None
            continue
        k += 1
    return [b for b in out if b["line"] is not None and len(b["line"]) >= 2]


def rewrite_g01_points(path, name, points):
    """Replace the `Storage Area 2D Points` block of area `name` in `path` in place, keeping the
    16-character field format and every other line. Returns the number of points written."""
    with open(path, encoding="utf-8", errors="replace") as f:
        raw = f.read()
    newline = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()
    out, k, cur, done = [], 0, None, False
    while k < len(lines):
        key, _, val = lines[k].partition("=")
        if key == "Storage Area":
            cur = val.split(",")[0].strip()
        if cur == name and key == "Storage Area 2D Points" and not done:
            old_n = int(val.strip() or 0)
            out.append("Storage Area 2D Points= {} ".format(len(points)))
            out.extend(_xy_lines(points))
            # skip the old coordinate lines (old_n points, 16-char fields)
            k += 1
            got = 0
            while got < 2 * old_n and k < len(lines):
                s = lines[k].rstrip("\r\n")
                got += sum(1 for j in range(0, len(s), 16) if s[j:j + 16].strip())
                k += 1
            done = True
            continue
        out.append(lines[k])
        k += 1
    if not done:
        raise ValueError("no 'Storage Area 2D Points' for area {!r} in {}".format(name, path))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(newline.join(out) + newline)
    os.replace(tmp, path)
    return len(points)
