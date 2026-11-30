"""3.113.0: a valley reservoir bed under a LiDAR water surface (opt-in; RESERVOIR_BED = valley).

The 3.10.20 carve (core/reservoir_carve.py) lowers the water sheet into a bowl whose depth grows
with distance from the shoreline. That is the shoreline-distance family (Hollister; GLOBathy). An
on-stream ND reservoir is a drowned valley: the deepest water follows the old channel down to the
dam, and the banks keep falling under the water at about the slope they have above it. This
module builds that bed instead (Liu et al. 2020 valley continuation; Bastidas Pacheco and Rivas
2023 hydrologically conditioned cubic spline), and reservoir_carve scales it to the storage curve
exactly as it scales the bowl:

    shoreline   the LiDAR water mask (ASPRS class 9, rasterised: Finder's water mosaic or any
                polygons) inside the footprint, else the DEM's flat water sheet (a 3DEP
                hydro-flattened DEM draws that sheet from the same class-9 breaklines)
    thalweg     the path through the water from where the upstream channel enters it to the
                dam, kept away from the shore (cost 1 / distance to shore); its profile is a
                monotone cubic from the entry (the channel bed, falling at the channel's own
                slope upstream) to the dam invert (the curve bottom / breach bottom)
    cross-section  a monotone cubic from the shoreline (water surface, falling at the bank's
                slope above the water) to the thalweg (flat across it), on r = Ds / (Ds + Dt)
    scale       the depths below the water surface times k (bisection) so the volume at the
                top of dam is the storage curve's; when k = K_MAX cannot hold it the sections
                are made fuller (q < 1) before the shortfall is a warning

    unit_bed()  the unscaled bed (depth below the water surface, m) and what was found
    apply()     z' = min(z, max(floor, face, z_w - k * depth^...)) for one (k, q)

Pure numpy; scipy (shipped with QGIS) only speeds up the distance transform and the path
search, and both have fallbacks. Nothing here writes a file or changes a default."""
import heapq
import math

import numpy as np

METHOD_BOWL, METHOD_VALLEY = "bowl", "valley"
METHODS = (METHOD_BOWL, METHOD_VALLEY)
METHOD_LABELS = ("Bowl from the shoreline (3.10.20)",
                 "Valley: thalweg to the dam invert + conditioned spline (3.113.0)")
DEFAULT_METHOD = METHOD_BOWL
ENV_METHOD = "NDBREACH_RESERVOIR_BED"
ENV_WATER = "NDBREACH_RESERVOIR_WATER"

K_MAX = 4.0                    # depth scale ceiling (the bed is then flat on the floor)
Q_MIN = 0.15                   # fullest cross-section exponent tried before a shortfall
SLOPE_MIN, SLOPE_MAX = 1.0e-4, 0.05     # upstream channel slope clamp (m/m)
BANK_MAX = 0.5                 # bank slope clamp (m/m)
HERMITE_MAX = 3.0              # monotone cubic: end slopes in [0, 3] (Fritsch-Carlson)
UP_RING_M = (30.0, 400.0)      # the channel profile above the entry: this far out
ENTRY_FRAC = 0.6               # the entry is among the water cells this far along the lake
MIN_WATER_CELLS = 20
FLAT_MIN_FRAC = 0.05           # a flat water sheet this share of the pool counts (bowl: 0.25)


def normalize_method(v):
    """'bowl' | 'valley' from a setting, an enum index or a label; unknown -> bowl."""
    if v is None or v == "":
        return DEFAULT_METHOD
    if isinstance(v, bool):
        return METHOD_VALLEY if v else METHOD_BOWL
    if isinstance(v, (int, np.integer)):
        return METHODS[int(v)] if 0 <= int(v) < len(METHODS) else DEFAULT_METHOD
    s = str(v).strip().lower()
    for m, lab in zip(METHODS, METHOD_LABELS):
        if s == m or s == lab.lower() or s.startswith(m):
            return m
    return DEFAULT_METHOD


def env_method(environ=None):
    import os
    env = os.environ if environ is None else environ
    return normalize_method(env.get(ENV_METHOD)) if env.get(ENV_METHOD) else DEFAULT_METHOD


# ----------------------------------------------------------------------------------------
# distances and paths
# ----------------------------------------------------------------------------------------
def distance_with_index(inside, dx):
    """(distance m of each `inside` cell to the nearest cell that is not, (rows, cols) of that
    nearest outside cell). scipy when present, else a brute-force pass over the edge."""
    try:
        from scipy import ndimage
        d, idx = ndimage.distance_transform_edt(inside, return_indices=True)
        return d * dx, (idx[0], idx[1])
    except ImportError:
        ny, nx = inside.shape
        out_r, out_c = np.nonzero(~inside)
        rr, cc = np.indices(inside.shape)
        d = np.zeros(inside.shape, float)
        ir, ic = rr.copy(), cc.copy()
        pts = np.argwhere(inside)
        if len(out_r) == 0 or len(pts) == 0:
            return d, (ir, ic)
        for chunk in range(0, len(pts), 2000):
            p = pts[chunk:chunk + 2000]
            dd = (p[:, :1] - out_r[None, :]) ** 2 + (p[:, 1:] - out_c[None, :]) ** 2
            k = np.argmin(dd, axis=1)
            d[p[:, 0], p[:, 1]] = np.sqrt(dd[np.arange(len(p)), k])
            ir[p[:, 0], p[:, 1]] = out_r[k]
            ic[p[:, 0], p[:, 1]] = out_c[k]
        return d * dx, (ir, ic)


_NB = ((-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
       (-1, -1, math.sqrt(2.0)), (-1, 1, math.sqrt(2.0)), (1, -1, math.sqrt(2.0)),
       (1, 1, math.sqrt(2.0)))


def _graph(mask, cell_cost):
    """scipy sparse graph over the cells of `mask` (8-connected, edge = step x mean cost)."""
    from scipy import sparse
    ny, nx = mask.shape
    ids = -np.ones(mask.shape, np.int64)
    rr, cc = np.nonzero(mask)
    ids[rr, cc] = np.arange(len(rr))
    rows, cols, w = [], [], []
    for dr, dc, step in _NB:
        r2, c2 = rr + dr, cc + dc
        ok = (r2 >= 0) & (r2 < ny) & (c2 >= 0) & (c2 < nx)
        ok[ok] &= mask[r2[ok], c2[ok]]
        a, b = ids[rr[ok], cc[ok]], ids[r2[ok], c2[ok]]
        rows.append(a)
        cols.append(b)
        w.append(step * 0.5 * (cell_cost[rr[ok], cc[ok]] + cell_cost[r2[ok], c2[ok]]))
    g = sparse.csr_matrix((np.concatenate(w), (np.concatenate(rows), np.concatenate(cols))),
                          shape=(len(rr), len(rr)))
    return g, ids, rr, cc


def geodesic(mask, sources, cell_cost):
    """(distance over `mask` from any `sources` cell, predecessor (row, col) arrays or None).
    Distances in units of cell steps x cost; inf off the mask or unreachable."""
    dist = np.full(mask.shape, np.inf)
    pred_r = -np.ones(mask.shape, np.int64)
    pred_c = -np.ones(mask.shape, np.int64)
    src = np.argwhere(sources & mask)
    if not len(src):
        return dist, (pred_r, pred_c)
    try:
        from scipy.sparse import csgraph
        g, ids, rr, cc = _graph(mask, cell_cost)
        res = csgraph.dijkstra(g, directed=False, indices=ids[src[:, 0], src[:, 1]],
                               min_only=True, return_predecessors=True)
        d, pred = res[0], res[1]                # (dist, predecessors, sources) with min_only
        dist[rr, cc] = d
        ok = pred >= 0
        pred_r[rr[ok], cc[ok]] = rr[pred[ok]]
        pred_c[rr[ok], cc[ok]] = cc[pred[ok]]
        return dist, (pred_r, pred_c)
    except ImportError:
        ny, nx = mask.shape
        h = []
        for r, c in src:
            dist[r, c] = 0.0
            h.append((0.0, int(r), int(c)))
        heapq.heapify(h)
        while h:
            d0, r, c = heapq.heappop(h)
            if d0 > dist[r, c]:
                continue
            for dr, dc, step in _NB:
                r2, c2 = r + dr, c + dc
                if 0 <= r2 < ny and 0 <= c2 < nx and mask[r2, c2]:
                    nd = d0 + step * 0.5 * (cell_cost[r, c] + cell_cost[r2, c2])
                    if nd < dist[r2, c2]:
                        dist[r2, c2] = nd
                        pred_r[r2, c2], pred_c[r2, c2] = r, c
                        heapq.heappush(h, (nd, r2, c2))
        return dist, (pred_r, pred_c)


def trace(pred, start):
    """The cells from `start` back along the predecessors to a source."""
    pr, pc = pred
    out = [tuple(start)]
    r, c = start
    seen = set(out)
    while pr[r, c] >= 0:
        r, c = int(pr[r, c]), int(pc[r, c])
        if (r, c) in seen:
            break
        seen.add((r, c))
        out.append((r, c))
    return out


# ----------------------------------------------------------------------------------------
# monotone cubics
# ----------------------------------------------------------------------------------------
def hermite01(u, m0, m1):
    """p on [0, 1]: p(0) = 0, p(1) = 1, p'(0) = m0, p'(1) = m1 (m in [0, 3]: monotone)."""
    u = np.clip(u, 0.0, 1.0)
    u2, u3 = u * u, u * u * u
    return (-2 * u3 + 3 * u2) + m0 * (u3 - 2 * u2 + u) + m1 * (u3 - u2)


def _slope(x, y):
    if len(x) < 3 or np.ptp(x) <= 0:
        return None
    A = np.vstack([x, np.ones_like(x)]).T
    s, _b = np.linalg.lstsq(A, y, rcond=None)[0]
    return float(s)


# ----------------------------------------------------------------------------------------
# the unit bed
# ----------------------------------------------------------------------------------------
def unit_bed(z, C, F, dx, zw, floor, dam_seed, shore_inside=None):
    """The valley bed's depth below the ground (the water surface `zw` under a LiDAR sheet)
    for k = 1, q = 1 (m, 0 off C), as
    the pieces apply() needs: {"r": section position, "drop": zw - thalweg elevation,
    "g0": shoreline end slope, ...} and the report's description. None + why when the water
    cannot carry a thalweg (no cell near the dam, no entry, no fall to the invert).
    `shore_inside` (C plus the dam side): the dam is not shoreline, so the distance to shore
    runs through it (as the bowl)."""
    info = {}
    Ds, nearest = distance_with_index(C if shore_inside is None else (shore_inside | C), dx)
    Ds = np.where(C, Ds, 0.0)
    # 1. seeds: the water cells next to the dam (dam_seed: bool on the grid)
    seeds = C & dam_seed
    if not seeds.any():
        return None, "the water does not reach the dam"
    # 2. geodesic distance through the water from the dam; the entry is where the upstream
    #    channel comes in: a far water cell whose dry neighbour outside is lowest
    G, _p = geodesic(C, seeds, np.ones(C.shape))
    far = C & np.isfinite(G)
    if not far.any():
        return None, "no water connected to the dam"
    gmax = float(G[far].max())
    if gmax * dx < 5.0 * dx:
        return None, "the water is too short to carry a thalweg"
    cand = far & (G >= ENTRY_FRAC * gmax)
    rim = _rim(C)                                   # dry cells touching the water
    zr = np.where(rim & np.isfinite(z), z, np.inf)
    from_rim = _min_neighbour(zr)
    score = np.where(cand, from_rim, np.inf)
    if not np.isfinite(score).any():
        # no dry rim near the far end (the water leaves the grid): the farthest water cell
        entry = tuple(np.argwhere(far & (G == gmax))[0])
        info["entry_how"] = "the water cell farthest from the dam (no dry ground beside it)"
    else:
        lo = float(np.min(score[np.isfinite(score)]))
        # among the lowest rims (within 0.3 m), the farthest along the lake
        pick = cand & (score <= lo + 0.3)
        gg = np.where(pick, G, -1.0)
        entry = tuple(np.unravel_index(int(np.argmax(gg)), G.shape))
        info["entry_how"] = "the far water cell beside the lowest dry ground (the inflow channel)"
    # 3. the thalweg: least cost from the entry to the dam, cost 1 / (distance to shore + dx)
    cost = 1.0 / (Ds / dx + 1.0)
    Gt, pred = geodesic(C, seeds, cost)
    if not np.isfinite(Gt[entry]):
        return None, "no path through the water from the entry to the dam"
    path = trace(pred, entry)                       # entry ... dam
    pr = np.array([p[0] for p in path])
    pc = np.array([p[1] for p in path])
    seg = np.hypot(np.diff(pr), np.diff(pc)) * dx
    s_from_entry = np.concatenate([[0.0], np.cumsum(seg)])
    L = float(s_from_entry[-1]) + dx
    s_dam = L - s_from_entry                        # station from the dam (m)
    # 4. the upstream channel: lowest ground in rings beyond the entry, away from the water
    zin, s_up, up_how = _upstream_channel(z, C, dx, entry, zw)
    if np.isfinite(z[entry]):
        zin = min(zin, float(z[entry]))        # a dry entry: no higher than its own ground
    drop_total = zin - floor
    if drop_total <= 0.05:
        return None, "the channel entry ({:.2f} m) is not above the dam invert ({:.2f} m)".format(
            zin, floor)
    m = s_up * L / drop_total
    m_c = float(min(max(m, 0.0), HERMITE_MAX))
    # thalweg elevation along s_dam: invert at 0, entry at L; both ends at the valley slope
    z_t_path = floor + drop_total * hermite01(s_dam / L, m_c, m_c)
    # 5. every water cell: its nearest thalweg cell (station) and the distance to it
    T = np.zeros(C.shape, bool)
    T[pr, pc] = True
    zt_grid = np.full(C.shape, np.nan)
    zt_grid[pr, pc] = z_t_path
    Dt, tidx = distance_with_index(~T, dx)
    zt = zt_grid[tidx[0], tidx[1]]
    r = np.where(C, Ds / np.maximum(Ds + Dt, 1e-9), 0.0)
    r = np.where(T, 1.0, r)
    # the fall from each cell's own ground (the water surface under a LiDAR sheet; the bed the
    # DEM shows where the pool was low when it was flown) to its thalweg station
    drop = np.where(C & np.isfinite(z), np.maximum(z - zt, 0.0), 0.0)
    # 6. the bank slope at each cell's nearest shoreline cell (the dry ground just outside)
    bank = _bank_slope(z, C, F, dx)
    b = bank[nearest[0], nearest[1]]
    med = float(np.nanmedian(bank[np.isfinite(bank)])) if np.isfinite(bank).any() else 0.02
    b = np.where(np.isfinite(b), b, med)
    span = Ds + Dt
    g0 = np.clip(b * span / np.maximum(drop, 1e-6), 0.0, HERMITE_MAX)
    info.update({
        "thalweg_cells": int(len(path)), "thalweg_length_m": round(L, 1),
        "entry_rc": [int(entry[0]), int(entry[1])],
        "entry_bed_m": round(zin, 3), "upstream_slope": round(s_up, 5),
        "upstream_how": up_how, "thalweg_end_slope_hermite": round(m_c, 3),
        "bank_slope_median": round(med, 4),
        "thalweg_path_rc": [[int(a), int(c)] for a, c in path[::max(1, len(path) // 200)]],
    })
    return {"r": r, "drop": drop, "g0": g0, "T": T, "zt_path": z_t_path,
            "path": (pr, pc)}, info


def apply(z, C, zw, floor, face, bed, k, q=1.0):
    """The carved elevations for depth scale `k` and fullness `q` (only lowered, only in C,
    never below the floor or the dam's upstream face; k = 0 leaves the ground as it is)."""
    p = hermite01(bed["r"], bed["g0"], 0.0)
    p = np.power(np.clip(p, 0.0, 1.0), q)
    zc = z - k * bed["drop"] * p
    out = z.copy()
    zc = np.maximum(np.maximum(zc, face), floor)
    out[C] = np.minimum(z[C], zc[C])
    return out


def _rim(C):
    """Cells outside C that touch it (8-neighbours)."""
    n = np.zeros_like(C)
    n[1:, :] |= C[:-1, :]
    n[:-1, :] |= C[1:, :]
    n[:, 1:] |= C[:, :-1]
    n[:, :-1] |= C[:, 1:]
    n[1:, 1:] |= C[:-1, :-1]
    n[:-1, :-1] |= C[1:, 1:]
    n[1:, :-1] |= C[:-1, 1:]
    n[:-1, 1:] |= C[1:, :-1]
    return n & ~C


def _min_neighbour(a):
    """Each cell's lowest 8-neighbour value (inf padding)."""
    p = np.pad(a, 1, constant_values=np.inf)
    out = np.full(a.shape, np.inf)
    ny, nx = a.shape
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr or dc:
                out = np.minimum(out, p[1 + dr:1 + dr + ny, 1 + dc:1 + dc + nx])
    return out


def _upstream_channel(z, C, dx, entry, zw):
    """(bed elevation at the entry, channel slope, how): the lowest ground in rings 30-400 m
    from the entry, outside the water and more than two cells from it; the slope is the fit
    of ring minimum on ring distance, clamped; the entry bed is that line at 0 m, no higher
    than the water surface."""
    ny, nx = z.shape
    R = int(math.ceil(UP_RING_M[1] / dx)) + 2
    r0, r1 = max(0, entry[0] - R), min(ny, entry[0] + R + 1)
    c0, c1 = max(0, entry[1] - R), min(nx, entry[1] + R + 1)
    sub = z[r0:r1, c0:c1]
    Cs = C[r0:r1, c0:c1]
    near_water = Cs.copy()
    for _ in range(2):
        near_water = near_water | _rim(near_water)
    rr, cc = np.indices(sub.shape)
    d = np.hypot(rr + r0 - entry[0], cc + c0 - entry[1]) * dx
    ok = np.isfinite(sub) & ~near_water & (d >= UP_RING_M[0]) & (d <= UP_RING_M[1])
    if ok.sum() < 10:
        return zw, SLOPE_MIN * 10, "no ground above the entry: the water surface, slope 0.001"
    step = max(2.0 * dx, 20.0)
    bins = np.floor(d[ok] / step).astype(int)
    zz = sub[ok]
    xs, ys = [], []
    for k in np.unique(bins):
        sel = bins == k
        if sel.sum() >= 3:
            xs.append((k + 0.5) * step)
            ys.append(float(np.min(zz[sel])))
    xs, ys = np.array(xs), np.array(ys)
    # the channel rises away from the lake; the minimum ring line is the channel profile
    s = _slope(xs, ys)
    if s is None or not np.isfinite(s):
        return zw, SLOPE_MIN * 10, "too few rings above the entry: the water surface, slope 0.001"
    s = float(min(max(s, SLOPE_MIN), SLOPE_MAX))
    z0 = float(np.median(ys - s * xs))
    return min(z0, zw), s, ("lowest ground in {} rings {:.0f}-{:.0f} m above the entry; "
                            "fitted slope".format(len(xs), UP_RING_M[0], UP_RING_M[1]))


def _bank_slope(z, C, F, dx):
    """Slope (m/m) of the dry ground on the rim of the water (NaN elsewhere): the gradient
    magnitude, clamped, the dam face excluded by the caller's face floor."""
    zz = np.where(np.isfinite(z), z, np.nan)
    gy, gx = np.gradient(zz, dx)
    s = np.hypot(gx, gy)
    rim = _rim(C)
    ring = rim | (_rim(rim | C) & ~C)
    out = np.where(ring & np.isfinite(s), np.minimum(s, BANK_MAX), np.nan)
    return out
