"""Thalweg channel lines for a width-aware channel deck (`boann prep channels`, Boann 14.16.0).

A width-aware channel (hydro/channel.py) on a mean-ground DEM needs the line to follow the
incised channel cell by cell, with the channel's own bed and width. This builds that line from a
finer DEM (a 1 m lidar under a 10 m deck):

  - the guide line (a drawn route, a drainage line, a flood path) is turned into the ordered
    deck cells it passes; with `--snap N` the route is re-traced as the cheapest 4-connected path
    within N cells of the guide, a cell costing more the higher its fine-DEM minimum stands above
    the lowest minimum near it, so the route drops into the incised channel beside the guide;
  - the route is made 4-connected: at every diagonal step the side cell with the LOWER fine-DEM
    minimum is added (a tie: the lower deck cell), so the channel never meets itself only at a
    corner and the connector cell carries the thalweg, not a bank;
  - one vertex per cell at the cell centre, with invert = the fine-DEM minimum in the cell (in
    metres) and width = the channel's width at half depth: on a cross-section through the cell
    centre square to the route (the previous to the next cell), the run of fine-DEM ground
    lower than min + 0.5 (mean - min) around the lowest point within half a cell of the centre
    (`--width-frac`; held to `--min-width` .. `--max-width`, at most 0.9 of the cell).

The output is the deck's `channelfile`: GeoJSON LineStrings in the deck DEM's coordinates whose
positions are [x, y, invert], with the per-vertex `inverts` and `widths` lists, a `width` (the
median) and a `depth` (the median cut below the deck DEM, informational). Run it with
`channel_dem thalweg`: each channel cell's bed is min(z, invert) and its bank the deck DEM.
"""
import heapq
import json
import math

import numpy as np

WIDTH_FRAC = 0.5        # the width is measured this far up from the cell minimum to its mean
MIN_WIDTH_M = 1.0
MAX_WIDTH_SHARE = 0.9   # of the deck cell: channel.py leaves out a line as wide as the cell
SNAP_TOL_M = 0.1        # --snap: a cell this far above the local channel floor costs 2 steps


class Fine:
    """A finer DEM (metres, NaN no data) on the deck's coordinates: array a whose top-left
    corner is (x0, ytop), pixel size dx."""

    def __init__(self, a, x0, ytop, dx):
        self.a, self.x0, self.ytop, self.dx = a, float(x0), float(ytop), float(dx)

    def sample(self, xs, ys):
        """Values at points (NaN off the array)."""
        i = np.floor((np.asarray(xs) - self.x0) / self.dx).astype(int)
        j = np.floor((self.ytop - np.asarray(ys)) / self.dx).astype(int)
        ny, nx = self.a.shape
        ok = (i >= 0) & (i < nx) & (j >= 0) & (j < ny)
        out = np.full(i.shape, np.nan)
        if np.any(ok):
            out[ok] = np.asarray(self.a[j[ok], i[ok]], np.float64)
        return out

    def window(self, xa, ya_top, size):
        """The fine pixels whose centres fall in the square [xa, xa + size) x (ytop - size, ytop]."""
        f = self.dx
        i0 = int(math.ceil((xa - self.x0) / f - 0.5 - 1e-9))
        i1 = int(math.ceil((xa + size - self.x0) / f - 0.5 - 1e-9))
        j0 = int(math.ceil((self.ytop - ya_top) / f - 0.5 - 1e-9))
        j1 = int(math.ceil((self.ytop - ya_top + size) / f - 0.5 - 1e-9))
        ny, nx = self.a.shape
        i0, i1, j0, j1 = max(i0, 0), min(i1, nx), max(j0, 0), min(j1, ny)
        if i1 <= i0 or j1 <= j0:
            return np.zeros((0, 0))
        return np.asarray(self.a[j0:j1, i0:i1], np.float64)


class Grid:
    """The deck grid: nx, ny, dx, xll, ytop (top-left corner), z (ny, nx) metres, NaN no data."""

    def __init__(self, z, xll, ytop, dx):
        self.z = np.asarray(z, np.float64)
        self.ny, self.nx = self.z.shape
        self.xll, self.ytop, self.dx = float(xll), float(ytop), float(dx)

    def cell(self, x, y):
        return (int(math.floor((self.ytop - y) / self.dx)), int(math.floor((x - self.xll) / self.dx)))

    def centre(self, r, c):
        return (self.xll + (c + 0.5) * self.dx, self.ytop - (r + 0.5) * self.dx)

    def on(self, r, c):
        return 0 <= r < self.ny and 0 <= c < self.nx and math.isfinite(self.z[r, c])


class Stats:
    """Per deck cell, from the fine DEM (cached): minimum and mean; width(): the width at the
    width_frac level on a cross-section."""

    def __init__(self, grid, fine, width_frac=WIDTH_FRAC, min_width=MIN_WIDTH_M, max_width=None):
        self.g, self.f = grid, fine
        self.frac = float(width_frac)
        self.wmin = float(min_width)
        cap = MAX_WIDTH_SHARE * grid.dx
        self.wmax = cap if max_width is None else min(float(max_width), cap)
        if not 0.0 < self.wmin <= self.wmax:
            raise ValueError("the width bounds must be 0 < min <= max (<= {:g} m, 0.9 of the "
                             "cell)".format(cap))
        self._c = {}

    def __call__(self, r, c):
        k = (r, c)
        if k not in self._c:
            g = self.g
            a = self.f.window(g.xll + c * g.dx, g.ytop - r * g.dx, g.dx)
            a = a[np.isfinite(a)] if a.size else a
            if a.size == 0:
                self._c[k] = (math.nan, math.nan)
            else:
                self._c[k] = (float(a.min()), float(a.mean()))
        return self._c[k]

    def width(self, r, c, ux, uy):
        """The channel's width (m, held to the bounds) at the width_frac level on the section
        through the centre of cell (r, c) square to the route direction (ux, uy)."""
        lo, mu = self(r, c)
        if not math.isfinite(lo):
            return self.wmin
        lev = lo + self.frac * (mu - lo)
        L = math.hypot(ux, uy) or 1.0
        px, py = -uy / L, ux / L
        step = 0.5 * self.f.dx
        tt = np.arange(-2.0 * self.g.dx, 2.0 * self.g.dx + 0.5 * step, step)
        cx, cy = self.g.centre(r, c)
        v = self.f.sample(cx + px * tt, cy + py * tt)
        near = np.abs(tt) <= 0.5 * self.g.dx
        vv = np.where(near & np.isfinite(v), v, np.inf)
        if not np.isfinite(vv.min()):
            return self.wmin
        below = np.isfinite(v) & (v <= lev)
        i = j = int(np.argmin(vv))
        if not below[i]:
            return self.wmin
        while i > 0 and below[i - 1]:
            i -= 1
        while j < len(tt) - 1 and below[j + 1]:
            j += 1
        return min(max((j - i + 1) * step, self.wmin), self.wmax)

    def cmin(self, r, c):
        v = self(r, c)[0]
        return v if math.isfinite(v) else (self.g.z[r, c] if self.g.on(r, c) else math.inf)


def guide_cells(xy, grid):
    """The deck cells a guide polyline passes, in order (8-connected), without repeats."""
    xy = np.asarray(xy, float)
    seq = []
    for (x0, y0), (x1, y1) in zip(xy[:-1], xy[1:]):
        n = max(2, int(math.ceil(math.hypot(x1 - x0, y1 - y0) / grid.dx * 16)) + 1)
        for t in np.linspace(0.0, 1.0, n):
            x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            fx = (x - grid.xll) / grid.dx
            fy = (grid.ytop - y) / grid.dx
            if abs(fx - round(fx)) < 1e-6 and abs(fy - round(fy)) < 1e-6:
                continue        # exactly on a cell corner: four_connect picks the side cell
            rc = grid.cell(x, y)
            if not seq or seq[-1] != rc:
                if seq and max(abs(seq[-1][0] - rc[0]), abs(seq[-1][1] - rc[1])) > 1:
                    raise ValueError("internal: the guide skipped a cell")
                seq.append(rc)
    return seq


def drop_loops(seq):
    """A route that comes back to a cell keeps the shorter way (the loop between is cut)."""
    out, at = [], {}
    for rc in seq:
        if rc in at:
            k = at[rc]
            for q in out[k + 1:]:
                at.pop(q, None)
            del out[k + 1:]
            continue
        at[rc] = len(out)
        out.append(rc)
    return out


def four_connect(seq, stats, grid):
    """Insert, at each diagonal step, the side cell with the lower fine-DEM minimum (a tie: the
    lower deck cell). Returns (cells, connector flags)."""
    out, conn = [], []
    for k, rc in enumerate(seq):
        if out:
            pr, pc = out[-1]
            r, c = rc
            if pr != r and pc != c:
                cand = [q for q in ((pr, c), (r, pc)) if grid.on(*q)] or [(pr, c)]
                q = min(cand, key=lambda q: (stats.cmin(*q), grid.z[q] if grid.on(*q)
                                             else math.inf))
                out.append(q)
                conn.append(True)
        out.append(rc)
        conn.append(False)
    return out, conn


def snap_route(seq, stats, grid, radius, tol=SNAP_TOL_M):
    """The cheapest 4-connected path from the guide's first to its last cell through the cells
    within radius cells of the guide; a cell costs 1 + (its fine minimum - the lowest fine
    minimum within radius of it) / tol (the start and end move to the lowest cell near them)."""
    rad = int(radius)
    corridor = set()
    for r, c in seq:
        for dr in range(-rad, rad + 1):
            for dc in range(-rad, rad + 1):
                if grid.on(r + dr, c + dc):
                    corridor.add((r + dr, c + dc))
    floor = {}
    for r, c in corridor:
        floor[(r, c)] = min(stats.cmin(r + dr, c + dc) for dr in range(-rad, rad + 1)
                            for dc in range(-rad, rad + 1) if (r + dr, c + dc) in corridor)

    def cost(q):
        return 1.0 + max(0.0, stats.cmin(*q) - floor[q]) / tol

    def lowest_near(rc):
        near = [q for q in corridor if max(abs(q[0] - rc[0]), abs(q[1] - rc[1])) <= rad]
        return min(near, key=lambda q: (stats.cmin(*q), abs(q[0] - rc[0]) + abs(q[1] - rc[1])))
    a, b = lowest_near(seq[0]), lowest_near(seq[-1])
    dist, prev = {a: 0.0}, {}
    pq = [(0.0, a)]
    while pq:
        dd, u = heapq.heappop(pq)
        if u == b:
            break
        if dd > dist[u]:
            continue
        for v in ((u[0] + 1, u[1]), (u[0] - 1, u[1]), (u[0], u[1] + 1), (u[0], u[1] - 1)):
            if v not in corridor:
                continue
            nd = dd + cost(v)
            if nd < dist.get(v, math.inf):
                dist[v], prev[v] = nd, u
                heapq.heappush(pq, (nd, v))
    if b not in dist:
        raise ValueError("--snap: no 4-connected path within {} cells of the guide".format(rad))
    path = [b]
    while path[-1] != a:
        path.append(prev[path[-1]])
    return path[::-1]


def trace(xy, grid, stats, snap=0):
    """The 4-connected thalweg route for one guide line: [(r, c, connector)], deck cells only."""
    seq = drop_loops(guide_cells(xy, grid))
    seq = [rc for rc in seq if grid.on(*rc)] if snap <= 0 else seq
    if snap > 0:
        seq = snap_route([rc for rc in seq if grid.on(*rc)], stats, grid, snap)
        conn = [False] * len(seq)
    else:
        # cells off the grid or on no data split nothing here: the route keeps its deck cells
        seq, conn = four_connect(seq, stats, grid)
    out, seen = [], {}
    for rc, cf in zip(seq, conn):         # a connector can land on a route cell: cut the loop
        if rc in seen:
            k = seen[rc]
            for q in out[k + 1:]:
                seen.pop((q[0], q[1]), None)
            del out[k + 1:]
            continue
        seen[rc] = len(out)
        out.append((rc[0], rc[1], cf))
    return out


def build(guides, grid, fine, snap=0, width_frac=WIDTH_FRAC, min_width=MIN_WIDTH_M,
          max_width=None, names=None):
    """GeoJSON FeatureCollection (dict) of thalweg channel lines, one per guide line, and a
    list of per-line summaries."""
    st = Stats(grid, fine, width_frac, min_width, max_width)
    feats, summary = [], []
    for k, xy in enumerate(guides):
        name = names[k] if names and k < len(names) else "thalweg{}".format(k + 1)
        route = trace(xy, grid, st, snap)
        if len(route) < 2:
            summary.append({"name": name, "cells": len(route), "left_out": "under two cells"})
            continue
        pos, inv, wid, cut, nofine, conn = [], [], [], [], 0, 0
        for k, (r, c, cf) in enumerate(route):
            a, b = route[max(k - 1, 0)], route[min(k + 1, len(route) - 1)]
            lo = st(r, c)[0]
            wd = st.width(r, c, b[1] - a[1], a[0] - b[0])
            if not math.isfinite(lo):
                nofine += 1
                lo, wd = float(grid.z[r, c]), st.wmin
            x, y = grid.centre(r, c)
            pos.append([round(x, 3), round(y, 3), round(lo, 4)])
            inv.append(round(lo, 4))
            wid.append(round(wd, 3))
            cut.append(max(0.0, float(grid.z[r, c]) - lo))
            conn += bool(cf)
        props = {"name": name, "width": round(float(np.median(wid)), 3),
                 "depth": round(max(float(np.median(cut)), 0.01), 3),
                 "inverts": inv, "widths": wid,
                 "source": "boann prep channels: 1 m-minimum inverts, width at {:g} depth".format(
                     width_frac)}
        feats.append({"type": "Feature", "properties": props,
                      "geometry": {"type": "LineString", "coordinates": pos}})
        summary.append({"name": name, "cells": len(route), "connectors": conn,
                        "no_fine_cells": nofine, "width_median_m": props["width"],
                        "cut_median_m": round(float(np.median(cut)), 3)})
    return {"type": "FeatureCollection", "features": feats}, summary


def write(path, fc):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(fc, f, separators=(",", ":"))
