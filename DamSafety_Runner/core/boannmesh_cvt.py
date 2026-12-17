"""boannmesh_cvt (Runner 3.176.0): place the HEC-RAS 2D computation points with a centroidal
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
      (the same face HEC-RAS's breakline enforcement makes). Where two lines actually cross or
      one ends on another, the pairs within h of that spot are dropped and one point is placed
      exactly on the crossing (flagged in `junctions`). Two lines that only run close to each
      other keep their pairs: the offset shrinks to half the gap and the two inner points, which
      then land on the mid-line between them, are shared, so each line still has its face. A
      pair is kept or dropped as a unit (never one side alone), and breakline pairs win over the
      perimeter row where the two crowd each other;
  free points, moved by Lloyd:
    * initialised by sampling the density rho = 1/h^2, then relaxed by a sample-based Lloyd
      iteration (cKDTree owner of a fixed quadrature grid, rho-weighted centroid), with no polygon
      clipping until the final Voronoi is built once for the checks.

The size field h(x) is a raster at about h_base/4 spacing: h_base everywhere, refined (smaller h)
near the breach, structures and fast-changing flow, capped at h_max, with a grading limit so
neighbours never jump more than g per step. The fringe is not coarsened locally: the only
coarsening is the global rescale (refine targets included) that hits a target cell count, and
h_max is only a ceiling on that. The refinement terms that need terrain or flow rasters are optional: a term whose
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
COUNT_SLACK = 5                     # ... or this many points, whichever is more (tiny areas)
COUNT_ATTEMPTS = 3                  # scale corrections before generate gives up on the count
MAX_GRID_NODES = 4_000_000          # cap the size-field raster and the candidate / quadrature grids


def _count_ok(total, target):
    """Within COUNT_TOL of the target, or COUNT_SLACK points on a tiny area (where 5 % is less
    than the point-to-point noise of one Lloyd run)."""
    return abs(float(total) - float(target)) <= max(COUNT_TOL * float(target), COUNT_SLACK)


class CvtCountError(ValueError):
    """The point count could not be brought within COUNT_TOL of the target; the export falls
    back to the grid rather than mesh the miss."""


# --- opt-in gate --------------------------------------------------------------------------
def env_mode(environ=None):
    v = str((os.environ if environ is None else environ).get(MESH_ENV, "hec")).strip().lower()
    return "cvt" if v == "cvt" else "hec"


def enabled(environ=None):
    """True only when NDBREACH_HECRAS_MESH=cvt. Everything else (unset, 'hec', anything) is the
    current behaviour, so the export is byte-identical to today."""
    return env_mode(environ) == "cvt"


MESH_OPTION = "hecras_mesh"         # build option; wins over NDBREACH_HECRAS_MESH when set


def mesh_mode(o=None, environ=None):
    """(mode, source) for one export: the build option `hecras_mesh` when it is set, else the
    NDBREACH_HECRAS_MESH environment variable, else 'hec'. Only 'cvt' turns the CVT layout on;
    every other value is today's path. The export logs both, every run, so a variable left over
    in a launch script or a service account shows in the run log."""
    v = (o or {}).get(MESH_OPTION)
    if v not in (None, ""):
        return ("cvt" if str(v).strip().lower() == "cvt" else "hec"), "build option " + MESH_OPTION
    env = os.environ if environ is None else environ
    if env.get(MESH_ENV) not in (None, ""):
        return env_mode(env), MESH_ENV
    return "hec", "default"


# --- small geometry helpers ---------------------------------------------------------------
def _open_ring(perimeter):
    per = np.asarray(perimeter, float).reshape(-1, 2)
    # only an exact repeated end point closes the ring: a relative tolerance (np.allclose) at
    # projected coordinates near 5,200,000 would treat a real vertex tens of units away as one
    if len(per) > 1 and np.array_equal(per[0], per[-1]):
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
def _grade_limit(H, step, g, passes=None):
    """h(x) <= h(y) + (g - 1) |x - y|: sweeps of a distance-based min filter so no two grid
    neighbours (orthogonal or diagonal) differ by more than the grade allows. Each sweep carries
    the bound about one node, so the default runs until a full sweep changes nothing (at most the
    raster's width + height sweeps), not a fixed count that a grade close to 1 could outrun."""
    H = H.copy()
    if passes is None:
        passes = int(H.shape[0] + H.shape[1] + 2)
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
        """The raster starts at h_base everywhere; `refine` can only pull it down; h_max is a
        ceiling (it never raises a node, so with no target count the largest h is h_base); then
        the grading limit. Spatial coarsening comes only from generate's global target-count
        scale."""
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


def _seg_intersections(A, B):
    """Crossings between the segments of polylines A and B (each M x 2): a list of (x, y)."""
    A = np.asarray(A, float).reshape(-1, 2)
    B = np.asarray(B, float).reshape(-1, 2)
    if len(A) < 2 or len(B) < 2:
        return []
    out = []
    p, r = A[:-1], A[1:] - A[:-1]                      # A segments p + t r
    q, sv = B[:-1], B[1:] - B[:-1]                     # B segments q + u s
    for i0 in range(0, len(p), 512):                   # chunks keep the broadcast bounded
        pp, rr = p[i0:i0 + 512, None, :], r[i0:i0 + 512, None, :]
        den = rr[..., 0] * sv[None, :, 1] - rr[..., 1] * sv[None, :, 0]
        qp = q[None, :, :] - pp
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (qp[..., 0] * sv[None, :, 1] - qp[..., 1] * sv[None, :, 0]) / den
            u = (qp[..., 0] * rr[..., 1] - qp[..., 1] * rr[..., 0]) / den
        ok = (np.abs(den) > 1e-12) & (t >= 0.0) & (t <= 1.0) & (u >= 0.0) & (u <= 1.0)
        for a, b in zip(*np.nonzero(ok)):
            out.append(p[i0 + a] + t[a, b] * r[i0 + a])
    return out


def _nearest_on_polyline(pts, line):
    """(distance, nearest point) from each of pts to the polyline `line`."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    q = np.asarray(line, float).reshape(-1, 2)
    best = np.full(len(pts), np.inf)
    near = pts.copy()
    if len(q) == 1:
        d = np.hypot(*(pts - q[0]).T)
        return d, np.repeat(q[:1], len(pts), 0)
    for i in range(len(q) - 1):
        a, ab = q[i], q[i + 1] - q[i]
        L2 = float(ab @ ab)
        t = np.zeros(len(pts)) if L2 <= 0 else np.clip(((pts - a) @ ab) / L2, 0.0, 1.0)
        c = a + t[:, None] * ab
        d = np.hypot(*(pts - c).T)
        m = d < best
        best[m], near[m] = d[m], c[m]
    return best, near


def _junctions(lines, sf):
    """Where two different breaklines really meet: segment crossings, and an end of one line
    within a quarter of the local h of another (a T or a shared end point). Crossings within h of
    each other are merged into one. Lines that only run near each other are NOT junctions."""
    qs = [np.asarray(ln, float).reshape(-1, 2) for ln in lines]
    raw = []
    for i in range(len(qs)):
        for j in range(i + 1, len(qs)):
            raw.extend(_seg_intersections(qs[i], qs[j]))
            for a, b in ((i, j), (j, i)):
                if len(qs[a]) < 1 or len(qs[b]) < 2:
                    continue
                ends = qs[a][[0, -1]]
                d, near = _nearest_on_polyline(ends, qs[b])
                tol = 0.25 * sf.h(ends)
                for k in range(2):
                    if d[k] > tol[k]:
                        continue
                    # only a line that comes IN to the other one (a T or a shared corner): an
                    # end that merely lies beside a parallel line is not a junction
                    e0, e1 = (qs[a][0], qs[a][1]) if k == 0 else (qs[a][-1], qs[a][-2])
                    if _end_is_parallel(e1 - e0, qs[b], near[k]):
                        continue
                    raw.append(near[k])
    if not raw:
        return np.zeros((0, 2))
    return np.asarray(_cluster(np.asarray(raw, float), sf), float).reshape(-1, 2)


SHARED_NORMAL_TOL = 0.02            # two inner points share only if a slide along the line meets
JUNCTION_MIN_DEG = 30.0             # an end meeting another line at less than this is "beside" it
COINCIDENT_FRAC = 0.2               # lines closer than this x h are one line (the first is kept)


def _end_is_parallel(end_dir, line, at):
    """True when the end segment (direction end_dir) runs within JUNCTION_MIN_DEG of the
    segment of `line` nearest the point `at`."""
    q = np.asarray(line, float).reshape(-1, 2)
    best, seg = np.inf, None
    for i in range(len(q) - 1):
        a, ab = q[i], q[i + 1] - q[i]
        L2 = float(ab @ ab)
        if L2 <= 0:
            continue
        t = min(1.0, max(0.0, float((at - a) @ ab) / L2))
        dd = float(np.hypot(*(a + t * ab - at)))
        if dd < best:
            best, seg = dd, ab
    n1 = float(np.hypot(*end_dir))
    if seg is None or n1 <= 0:
        return False
    sin = abs(float(end_dir[0] * seg[1] - end_dir[1] * seg[0])) / (n1 * float(np.hypot(*seg)))
    return sin < np.sin(np.radians(JUNCTION_MIN_DEG))


def _merge_shared(P, owner, sf, frac=0.3, face=None, tangent=None, perimeter=None, lines=None):
    """Merge each point with its nearest point of ANOTHER line within frac x h (two parallel
    lines' inner pair points, which both land on the mid-line). With `face` (for each point the
    line it faces, -1 for an outer point; points 2g and 2g+1 are a pair), only two inner points
    facing each other's lines are merged, so an outer point is never pulled onto the mid-line,
    and the later pair slides along its line onto the earlier inner point. Returns (unique points, index
    of each input point into them). Deterministic: points are visited in input order."""
    from scipy.spatial import cKDTree
    n = len(P)
    uid = np.full(n, -1)
    if n == 0:
        return np.zeros((0, 2)), uid
    P = np.asarray(P, float).copy()
    h = sf.h(P)
    tree = cKDTree(P)
    # pass 1: match each inner point with the facing inner point of the other line
    match = np.full(n, -1)
    for k in range(n):
        if match[k] >= 0:
            continue
        best, bd = -1, np.inf
        for j in tree.query_ball_point(P[k], frac * float(h[k])):
            if j == k or match[j] >= 0 or owner[j] == owner[k]:
                continue
            if face is not None and not (face[k] == owner[j] and face[j] == owner[k]):
                continue
            d = float(np.hypot(*(P[j] - P[k])))
            if d < frac * min(float(h[k]), float(h[j])) and d < bd:
                best, bd = j, d
        if best >= 0:
            match[k], match[best] = best, k
    # pass 2: slide the later point's whole pair (points 2g, 2g+1) ALONG ITS OWN LINE so its
    # inner point lands on the earlier one. Only the tangential part of the offset is used, so
    # the pair stays mirrored about its own line; when the lines are not parallel the normal
    # part is left over, and if it is more than SHARED_NORMAL_TOL x h the two points are not
    # merged (each pair keeps its own face). A slide that would take either point of the pair
    # outside the perimeter is not made either.
    per = None if perimeter is None else _open_ring(perimeter)
    for k in range(n):
        j = int(match[k])
        if j <= k:
            continue
        d = P[k] - P[j]
        ok = face is not None
        if ok and tangent is not None:
            t = np.asarray(tangent[j], float)
            along = float(d @ t) * t
            ok = float(np.hypot(*(d - along))) <= SHARED_NORMAL_TOL * float(h[j])
            d = along
        if ok:
            moved = np.vstack([P[j] + d, P[j ^ 1] + d])
            if per is not None and not _inside(moved, per).all():
                ok = False
        if ok:
            P[j] = P[k]                        # on the earlier point (equal up to the tolerance)
            P[j ^ 1] = P[j ^ 1] + d
        else:
            match[k] = match[j] = -1
            if face is not None and tangent is not None:
                _slide_apart(P, j, k, tangent[j], frac, sf, per,
                             None if lines is None else lines[int(owner[j])], owner)
    U = []
    for k in range(n):
        if uid[k] >= 0:
            continue
        uid[k] = len(U)
        if match[k] > k:
            uid[match[k]] = len(U)
        U.append(P[k])
    return np.asarray(U, float).reshape(-1, 2), uid


def _slide_apart(P, j, k, tangent, frac, sf, per=None, line=None, owner=None):
    """A pair whose inner point j could not share point k: slide the pair (j, j^1) along its own
    line until j is SEPARATE_MARGIN x frac x h from k (h re-read at the moved point, so a slide
    into coarser cells goes far enough), so the later thinning keeps it and the line keeps its
    face there. The shorter way is tried first, then the other. A slide is not made when it
    would leave the perimeter, run past the end of the line (the pair's midpoint must stay on
    it) or come within frac x h of another point of the same line (the next station; judged by the h of
    whichever of the two comes later in pair order, as the thinning does)."""
    t = np.asarray(tangent, float)
    nt = float(np.hypot(*t))
    if nt <= 0:
        return False
    t = t / nt
    d = P[j] - P[k]
    dt = float(d @ t)
    dn2 = max(0.0, float(d @ d) - dt * dt)
    hk = float(sf.h(P[k:k + 1])[0])
    mine = None
    if owner is not None:
        mine = [i for i in np.flatnonzero(owner == owner[j]) if i not in (j, j ^ 1)]
    for sign in ((1.0, -1.0) if dt >= 0 else (-1.0, 1.0)):
        hj = float(sf.h(P[j:j + 1])[0])
        for _ in range(4):                           # h at the moved point can be larger
            r = SEPARATE_MARGIN * frac * max(hk, hj)
            if dn2 >= r * r:
                return True
            s = sign * np.sqrt(r * r - dn2) - dt
            moved = np.vstack([P[j] + s * t, P[j ^ 1] + s * t])
            h_new = float(sf.h(moved[:1])[0])
            if h_new <= hj * (1 + 1e-9):
                break
            hj = h_new
        hm = float(sf.h(moved).max())
        if per is not None and not _inside(moved, per).all():
            continue
        if line is not None:
            dmid, _ = _nearest_on_polyline(0.5 * (moved[0] + moved[1]), line)
            if float(dmid[0]) > SHARED_NORMAL_TOL * hm:
                continue                             # past the end of the line, or off a bend
        if mine:
            dd = np.hypot(*(P[mine][:, None, :] - moved[None, :, :]).transpose(2, 0, 1))
            # the thinning keeps groups in pair order and judges the LATER group's point by its
            # own h: a station after this pair by its h, one before it by the moved point's h
            later = (np.asarray(mine) // 2 > j // 2)[:, None]
            hh = np.where(later, sf.h(P[mine])[:, None], sf.h(moved)[None, :])
            if bool((dd < frac * hh).any()):
                continue                             # onto the next station of the same line
        P[j] = moved[0]
        P[j ^ 1] = moved[1]
        return True
    return False


SEPARATE_MARGIN = 1.05              # a refused shared point is slid this x the merge radius away


def _breakline_groups(lines, sf, perimeter=None):
    """The breakline points as groups: one group per kept mirrored pair (two indices) and one per
    junction (one index). Returns (P, groups, junction_index_list). Shared inner points of two
    parallel lines appear once in P and in both groups."""
    per = None if perimeter is None else _open_ring(perimeter)
    qs = [np.asarray(ln, float).reshape(-1, 2) for ln in lines]
    junc = _junctions(qs, sf)
    raw, owner, pair_of, face, tang = [], [], [], [], []
    for li, q in enumerate(qs):
        walk = _walk(q, sf)
        if not walk:
            continue
        P = np.array([p for p, _ in walk])
        T = np.array([t for _, t in walk])
        H = sf.h(P)
        # gap to the nearest other line, which line that is and its nearest point. A line
        # closer than COINCIDENT_FRAC x h is the same line drawn twice: the lower index keeps
        # its pairs there (and ignores the other), the higher index drops its own.
        gap = np.full(len(P), np.inf)
        gap_line = np.full(len(P), -1)
        gap_at = P.copy()
        absorbed = np.zeros(len(P), bool)
        for lj, q2 in enumerate(qs):
            if lj == li or len(q2) < 1:
                continue
            d, near = _nearest_on_polyline(P, q2)
            same = d < COINCIDENT_FRAC * H
            if lj < li:
                absorbed |= same
            m = (d < gap) & ~same
            gap[m], gap_line[m], gap_at[m] = d[m], lj, near[m]
        jd = (np.hypot(*(P[:, None, :] - junc[None, :, :]).transpose(2, 0, 1)).min(1)
              if len(junc) else np.full(len(P), np.inf))
        for k in range(len(P)):
            h = float(H[k])
            if jd[k] <= h:
                continue                               # inside a real junction: one point there
            if absorbed[k]:
                continue                               # the same line drawn twice: keep the first
            off = 0.5 * min(h, gap[k]) if gap[k] < h else 0.5 * h
            nv = np.array([-T[k][1], T[k][0]])
            a, b = P[k] + nv * off, P[k] - nv * off
            if per is not None and not _inside(np.vstack([a, b]), per).all():
                continue                               # a pair is kept whole or not at all
            # the member on the other line's side is "inner" (it faces that line)
            fa = fb = -1
            if gap[k] < h:
                if float(nv @ (gap_at[k] - P[k])) > 0:
                    fa = int(gap_line[k])
                else:
                    fb = int(gap_line[k])
            pair_of.append(len(raw) // 2)
            raw.extend([a, b])
            owner.extend([li, li])
            tang.extend([T[k], T[k]])
            face.extend([fa, fb])
    raw = np.asarray(raw, float).reshape(-1, 2)
    owner = np.asarray(owner, int)
    U, uid = _merge_shared(raw, owner, sf, face=np.asarray(face, int),
                           tangent=np.asarray(tang, float).reshape(-1, 2), perimeter=per,
                           lines=qs)
    groups = [[int(uid[2 * g]), int(uid[2 * g + 1])] for g in range(len(raw) // 2)]
    jk = []
    for c in junc:
        if per is not None and not _inside(c, per)[0]:
            continue
        jk.append(len(U))
        U = np.vstack([U, c[None, :]])
    return U, [[k] for k in jk] + groups, jk


def _thin_groups(P, groups, is_bl, sf, frac=0.5, bl_frac=0.3):
    """Keep groups in order; a group is kept only if none of its new points comes closer than
    frac x h to a point already kept (bl_frac x h between two breakline / junction points, whose
    pairs sit h apart along a line and may share a mid-line point). A pair is never split."""
    from scipy.spatial import cKDTree
    P = np.asarray(P, float).reshape(-1, 2)
    kept = np.zeros(len(P), bool)
    order = []
    if len(P) == 0:
        return P, kept
    h = sf.h(P)
    tree = cKDTree(P)
    for grp in groups:
        new = [k for k in grp if not kept[k]]
        ok = True
        for k in new:
            for j in tree.query_ball_point(P[k], frac * float(h[k])):
                if j == k or not kept[j] or j in grp:
                    continue
                r = (bl_frac if (is_bl[k] and is_bl[j]) else frac) * float(h[k])
                if float(np.hypot(*(P[j] - P[k]))) < r:
                    ok = False
                    break
            if not ok:
                break
        if ok:
            for k in new:
                kept[k] = True
                order.append(k)
    return P[order], kept


def breakline_points(lines, sf, perimeter=None):
    """Mirrored pairs along each breakline at spacing h, offset h/2 across the line normal (less,
    half the gap, where another line runs closer than h). Returns (points, junctions): only where
    two lines really cross or one ends on another are the pairs within h dropped and one point
    placed on the crossing (flagged in `junctions`). Pairs are consecutive in `points`."""
    lines = list(lines or [])
    if not lines:
        return np.zeros((0, 2)), np.zeros((0, 2))
    U, groups, jk = _breakline_groups(lines, sf, perimeter)
    if len(U) == 0:
        return np.zeros((0, 2)), np.zeros((0, 2))
    pts, _ = _thin_groups(U, groups, np.ones(len(U), bool), sf)
    return pts, U[jk].reshape(-1, 2)


def fixed_points(perimeter, lines, sf):
    """All the points Lloyd never moves: junctions first, then breakline pairs, then the perimeter
    row, thinned as groups so a pair is never split and a breakline that reaches the perimeter
    keeps its pairs (the crowded perimeter points give way). Returns (fixed, junctions)."""
    per = _open_ring(perimeter)
    perim_pts = perimeter_points(per, sf)
    lines = list(lines or [])
    if lines:
        U, groups, jk = _breakline_groups(lines, sf, per)
    else:
        U, groups, jk = np.zeros((0, 2)), [], []
    nb = len(U)
    P = np.vstack([U, perim_pts]) if nb else perim_pts
    is_bl = np.zeros(len(P), bool)
    is_bl[:nb] = True
    groups = list(groups) + [[nb + i] for i in range(len(perim_pts))]
    fixed, kept = _thin_groups(P, groups, is_bl, sf)
    junc = np.asarray([U[k] for k in jk if kept[k]], float).reshape(-1, 2)
    return fixed, junc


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
    target_count  rescale h globally (refine targets and h_max too) to hit this cell count
                  within COUNT_TOL (README 3a); a non-positive count raises ValueError and a
                  count still outside the band after COUNT_ATTEMPTS raises CvtCountError

    Returns {'points', 'fixed_mask', 'n_fixed', 'n_free', 'junctions', 'sizefield', 'scale',
    'h_base', 'lines'}. Deterministic for a given seed (README 3c / test 5)."""
    per = _open_ring(perimeter)
    lines = list(lines or [])
    if target_count is not None:
        try:
            t = float(target_count)
        except (TypeError, ValueError):
            raise ValueError("target_count must be a number (got {!r})".format(target_count))
        if not np.isfinite(t) or t < 1.0:
            raise ValueError("target_count must be a positive count (got {!r})".format(
                target_count))

    def _scaled(sc):
        # the whole field scales, refine targets and h_max included, so the count follows 1/s^2
        rf = None if refine is None else (lambda X, Y: np.asarray(refine(X, Y), float) * sc)
        return SizeField.build(per, h_base * sc, refine=rf,
                               h_max=(h_max * sc if h_max else None), g=g, step=step)

    # Pick the global scale analytically so Lloyd usually runs once: the free count is the rho
    # integral (~ 1/h^2) and the fixed count the line density (~ 1/h), so with h = h_base*s
    #   target = free0 / s^2 + fixed0 / s   ->   quadratic in s.
    sf0 = SizeField.build(per, h_base, refine=refine, h_max=h_max, g=g, step=step)
    scale = 1.0
    if target_count is not None:
        free0 = sf0.expected_count(per)
        bl_len = sum(_poly_len(ln) for ln in lines)
        fixed0 = (_poly_len(np.vstack([per, per[:1]])) + 2.0 * bl_len) / float(h_base)
        scale = max((fixed0 + np.sqrt(fixed0 ** 2 + 4.0 * t * free0)) / (2.0 * t), 1e-3)
    sf = fixed = free = junc = None
    total = 0
    for attempt in range(COUNT_ATTEMPTS if target_count is not None else 1):
        sf = sf0 if scale == 1.0 else _scaled(scale)
        fixed, junc = fixed_points(per, lines, sf)
        free = lloyd(fixed, _initial_free(per, sf, fixed, np.random.default_rng(seed)),
                     per, sf, iters, min_move)
        total = len(fixed) + len(free)
        if target_count is None or _count_ok(total, t):
            break
        if total == 0:
            break
        scale *= np.sqrt(total / t)                     # correct the scale and try again
    else:
        raise CvtCountError(
            "CVT made {:,} points after {} tries, outside {:.0%} of the target {:,}".format(
                total, COUNT_ATTEMPTS, COUNT_TOL, int(t)))
    if target_count is not None and not _count_ok(total, t):
        raise CvtCountError("CVT made {:,} points, outside {:.0%} of the target {:,}".format(
            total, COUNT_TOL, int(t)))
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


G01_ENCODING = "latin-1"            # byte-preserving: every byte round-trips (HEC-RAS reads Latin-1)


def _read_g01_text(path):
    with open(path, encoding=G01_ENCODING, newline="") as f:
        return f.read()


def read_g01_breaklines(path, connections=False):
    """The BreakLine polylines of a .g01: [{'name', 'line' (M x 2), 'kind'}]. With
    connections=True the 2D connection lines (the dam, structure connections; key
    'Connection Line') come too, kind 'connection', and each carries 'culvert' True when the
    connection has culvert barrels ('Connection Culv')."""
    raw = _read_g01_text(path)
    lines = raw.split("\r\n" if "\r\n" in raw else "\n")
    out, cur, k = [], None, 0
    while k < len(lines):
        key, _, val = lines[k].partition("=")
        if key == "BreakLine Name":
            cur = {"name": val.strip(), "line": None, "kind": "breakline"}
        elif connections and key == "Connection":
            cur = {"name": val.split(",")[0].strip(), "line": None, "kind": "connection",
                   "culvert": False}
        elif cur is not None and cur["kind"] == "connection" and key == "Connection Culv":
            cur["culvert"] = True
        elif cur is not None and cur["line"] is None and (
                (cur["kind"] == "breakline" and key == "BreakLine Polyline") or
                (cur["kind"] == "connection" and key == "Connection Line")):
            n = int(val.strip() or 0)
            xy, vals, k = [], [], k + 1
            while len(vals) < 2 * n and k < len(lines):
                s_ = lines[k].rstrip("\r\n")
                vals += [float(s_[j:j + 16]) for j in range(0, len(s_), 16)
                         if s_[j:j + 16].strip()]
                k += 1
            cur["line"] = np.asarray(vals[:2 * n], float).reshape(n, 2)
            out.append(cur)
            if cur["kind"] == "breakline":
                cur = None
            continue
        k += 1
    return [b for b in out if b["line"] is not None and len(b["line"]) >= 2]


def lines_for_area(lines, perimeter, tol=None):
    """Only the polylines that reach into this 2D area (a vertex inside, a segment crossing its
    perimeter, or any vertex within `tol` of it, which keeps a dam connection drawn along a
    perimeter edge): a .g01's other areas' lines must not steer this area's points or count.
    tol defaults to 1e-6 of the area's span."""
    per = _open_ring(perimeter)
    ring = np.vstack([per, per[:1]])
    if tol is None:
        tol = 1e-6 * float(max(per.max(0) - per.min(0)))
    keep = []
    for ln in lines:
        q = np.asarray(ln, float).reshape(-1, 2)
        if len(q) and _inside(q, per).any():
            keep.append(ln)
        elif len(q) >= 2 and _seg_intersections(q, ring):
            keep.append(ln)
        elif len(q) and float(_nearest_on_polyline(q, ring)[0].min()) <= tol:
            keep.append(ln)
    return keep


def rewrite_g01_points(path, name, points):
    """Replace the `Storage Area 2D Points` block of area `name` in `path` in place, keeping the
    16-character field format and every other line. Returns the number of points written."""
    raw = _read_g01_text(path)        # Latin-1, no newline translation: bytes round-trip
    newline = "\r\n" if "\r\n" in raw else "\n"
    # split on the file's own line ends only (str.splitlines would also split at Latin-1 bytes
    # such as 0x85 or 0x1c inside a name), and keep whether it ended with one
    ends_nl = raw.endswith(newline)
    lines = (raw[:-len(newline)] if ends_nl else raw).split(newline)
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
    with open(tmp, "w", encoding=G01_ENCODING, newline="") as f:
        f.write(newline.join(out) + (newline if ends_nl else ""))
    os.replace(tmp, path)
    return len(points)
