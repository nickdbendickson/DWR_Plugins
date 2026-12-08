"""Breaklines for Boann: crest elevations on grid faces (Boann quadtree design, phase Q1, 2026-12-07).

A model cell holds one ground elevation, the mean of the ground under it. A road or rail
embankment, a levee or a dam crest that is narrower than a cell is averaged away, and on a flat
plain the flood sheets across a fill that the real ground holds it behind. A breakline puts the
crest back on the cell EDGES instead of the cells: each face the line runs along gets a crest
elevation, and water crosses that face only above the crest. The cells keep their own ground, so
storage is unchanged; only the connection between the two cells is raised.

The line is snapped to the grid's cell edges as a staircase from corner to corner (the same walk
the flow lines of tracker.py use), so a line is watertight: no water passes it below the crest,
whatever its angle to the grid.

The crest of each snapped face comes from, in this order:

  1. Z values on the line's vertices (GeoJSON coordinates [x, y, z]), interpolated along it;
  2. a `crest_z` property on the feature (one level for the whole line);
  3. the deck's `breaklinedem` (an ESRI ASCII grid, finer than the model; 1 m lidar), read at
     points every quarter of its cell along the line; each point takes the highest ground across
     a short transect at right angles to the line (`breakline_width`, default 6 m), so a line
     drawn a little off the crest still finds its top.

A face takes the LOWEST crest of the points that fall on it: water starts over a face at its
lowest point, and a gap in the fill (a bridge opening, a low spot) narrower than the face but
wider than the point spacing stays open. A face where two lines meet takes the higher crest. A
face whose crest is not above both its cells' ground changes nothing and is dropped.

Engines: ACC (`a9_face`, the face's flow depth is measured from the crest) and FV1 (hydrostatic
reconstruction on the crest, Audusse et al. 2004). FV2, DG2, sub-grid FV and NIT stop with a
message on a deck with a breakline file. A deck without one runs bit for bit as before.

Deck words: `breaklinefile <path>` (GeoJSON LineString / MultiLineString features, or text lines
`name x1 y1 x2 y2 ...`), `breaklinedem <path>` (optional crest source), `breakline_width <m>`,
`breakline_heights metres` (Units, below).

Units (Boann 11.7.0, the DEM unit contract): the deck's z_units / xy_units cover the breaklines
too. Crest heights (vertex z, crest_z, the breaklinedem) are metres on the DEM's datum and the
coordinates are in the DEM's CRS. load() stops:

  - when no line of the file meets the model grid's extent, or the breaklinedem's extent misses
    it (coordinates in another CRS, such as State Plane feet beside a UTM grid); a line that
    misses the grid beside one that meets it, or a line on the grid that gives no face, runs;
  - when a crest face reads as feet: as metres it stands more than 100 m above the ground under
    it, and the same heights in feet would put it between 50 m below and 300 m above that ground.
    Each line's own faces are tested, whatever their source, so a breaklinedem only partly in
    feet stops too. A wall meant never to overtop takes a crest far higher (crest_z 9999), and
    `breakline_heights metres` keeps heights that are metres but read as feet;
  - when the breaklinedem reads as feet over its overlap with the grid, or is more than 350 m from
    the model DEM over nine tenths of it (another unit).

It warns when the breaklinedem is more than 15 m from the model DEM over nine tenths of their
overlap (another vertical datum, or ellipsoidal heights; a breaklinedem clipped to a fill's
footprint does not warn, as its toes meet the ground), and when a line with its own heights gives no
face because its crest lies more than 15 m below the ground under it.

Written from the design doc and Audusse et al. (2004). No other model's code was read.
"""
import json
import math
import os
import warnings

import numpy as np

KEY_BASE = 4096.0          # face keys are stored as hi, lo = divmod(2 f + axis, KEY_BASE), as bridges
BLOCK = 4                  # reals per crest face in the kernel block: key hi, key lo, crest, pad
OK_CX, OK_CY = 32, 64      # cell bits: the x face east of / the y face south of the cell has a crest
WIDTH_DEFAULT = 6.0        # m: transect across the line on the breakline DEM
# the unit checks (load). A crest in feet read as metres stands 2.28 times the ground plus 3.28
# times its own height above the ground; converted back (x 0.3048) it sits on the ground. A face
# reads as feet when both hold: as metres it is more than FEET_MIN_RISE above the ground under it
# (no embankment), and converted it is within FEET_FILL of that ground (any fill, or heights about
# 30 m off as ellipsoidal heights are in North Dakota). A wall meant never to overtop is written
# far higher (crest_z 9999) and runs; `breakline_heights metres` skips the test.
FOOT = 0.3048
FEET_MIN_RISE = 100.0      # m: as metres, a crest this far above the ground under it
FEET_FILL = (-50.0, 300.0)  # m: converted from feet, the crest's height above that ground
DATUM_WARN = 15.0          # m: breaklinedem vs model DEM over nine tenths of their overlap: warns
DATUM_STOP = 350.0         # m: the same, more than any vertical datum or embankment: stops
SAMPLE_CAP = 1000000       # breaklinedem cells compared with the model DEM at most
MIN_PAIRS = 100            # fewer breaklinedem cells on the model grid: no datum comparison


class BreaklineError(ValueError):
    pass


class Line:
    """One breakline: vertices (x, y) and optional per-vertex z (None where absent)."""

    def __init__(self, name, xy, z=None, crest_z=None):
        self.name = name
        self.xy = np.asarray(xy, float)
        self.z = None if z is None else np.asarray(z, float)
        self.crest_z = None if crest_z is None else float(crest_z)


def read_lines(path):
    """[Line] from GeoJSON (LineString / MultiLineString; z from a third coordinate when every
    vertex has one; `name`, `crest_z` properties) or text lines `name x1 y1 x2 y2 ...`."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    out = []
    if text.lstrip().startswith("{"):
        try:
            gj = json.loads(text)
        except ValueError as e:
            raise BreaklineError("{}: not valid GeoJSON ({})".format(path, e))
        feats = gj.get("features", [gj]) if gj.get("type") == "FeatureCollection" else [gj]
        for i, ft in enumerate(feats):
            g = ft.get("geometry", ft) or {}
            props = ft.get("properties") or {}
            name = str(props.get("name") or "line{}".format(i + 1))
            cz = props.get("crest_z")
            gt = g.get("type")
            parts = [g["coordinates"]] if gt == "LineString" else (
                g["coordinates"] if gt == "MultiLineString" else None)
            if parts is None:
                raise BreaklineError("{}: feature {} is a {}, not a line".format(path, i + 1, gt))
            for j, part in enumerate(parts):
                if len(part) < 2:
                    continue
                xy = [(float(c[0]), float(c[1])) for c in part]
                z = [float(c[2]) for c in part] if all(len(c) >= 3 for c in part) else None
                out.append(Line(name if len(parts) == 1 else "{}_{}".format(name, j + 1), xy, z,
                                cz))
        return out
    for k, line in enumerate(text.splitlines()):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        p = line.split()
        nums = p[1:]
        if len(nums) < 4 or len(nums) % 2:
            raise BreaklineError("{} line {}: expected name x1 y1 x2 y2 ...".format(path, k + 1))
        try:
            xy = [(float(nums[i]), float(nums[i + 1])) for i in range(0, len(nums), 2)]
        except ValueError:
            raise BreaklineError("{} line {}: coordinates must be numbers".format(path, k + 1))
        out.append(Line(p[0], xy))
    return out


def densify(xy, spacing):
    """(points, arc length of each) every `spacing` along a polyline, ends included."""
    seg = np.hypot(*np.diff(xy, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    n = max(2, int(math.ceil(s[-1] / spacing)) + 1)
    ss = np.linspace(0.0, s[-1], n)
    return np.column_stack([np.interp(ss, s, xy[:, 0]), np.interp(ss, s, xy[:, 1])]), ss, s


def snap(xy, nx, ny, dx, xll, ytop):
    """The polyline snapped to cell edges: a staircase of unit edges from corner to corner.
    Returns [(axis, r, c, x_mid, y_mid)]: axis 0 = the x face west of cell (r, c) (a vertical
    edge), axis 1 = the y face north of cell (r, c) (a horizontal edge); edges on the grid's
    border are left out (they are domain edges, not faces between cells)."""
    corners = []
    for x, y in xy:
        corners.append((int(round((x - xll) / dx)), int(round((ytop - y) / dx))))
    path = [corners[0]]
    for (i0, j0), (i1, j1) in zip(corners[:-1], corners[1:]):
        i, j = i0, j0
        di, dj = i1 - i0, j1 - j0
        while (i, j) != (i1, j1):
            cand = []
            if i != i1:
                cand.append((i + (1 if di > 0 else -1), j))
            if j != j1:
                cand.append((i, j + (1 if dj > 0 else -1)))
            i, j = min(cand, key=lambda q: abs((q[0] - i0) * dj - (q[1] - j0) * di))
            if len(path) > 1 and path[-2] == (i, j):
                path.pop()
            else:
                path.append((i, j))
    edges = []
    for (i0, j0), (i1, j1) in zip(path[:-1], path[1:]):
        if i0 == i1:                                      # vertical edge: x face on column line i0
            r, c = min(j0, j1), i0
            if 0 <= r < ny and 0 < c < nx:
                edges.append((0, r, c, xll + c * dx, ytop - (r + 0.5) * dx))
        else:                                             # horizontal edge: y face on row line j0
            r, c = j0, min(i0, i1)
            if 0 < r < ny and 0 <= c < nx:
                edges.append((1, r, c, xll + (c + 0.5) * dx, ytop - r * dx))
    return edges


class FineDEM:
    """An ESRI ASCII grid read for crest heights (NoData -> NaN)."""

    def __init__(self, path, reader):
        a, self.xll, self.yll, self.dx, nod = reader(path)
        a = np.asarray(a, float)
        self.z = np.where(np.isfinite(a) & (a != nod), a, np.nan)
        self.ny, self.nx = self.z.shape
        self.ytop = self.yll + self.ny * self.dx

    def at(self, x, y):
        """Ground at points (nearest cell), NaN outside the grid or on NoData."""
        i = np.floor((np.asarray(x) - self.xll) / self.dx).astype(np.int64)
        j = np.floor((self.ytop - np.asarray(y)) / self.dx).astype(np.int64)
        ok = (i >= 0) & (i < self.nx) & (j >= 0) & (j < self.ny)
        out = np.full(np.shape(i), np.nan)
        out[ok] = self.z[j[ok], i[ok]]
        return out


def _crest_points(line, spacing, fine, width):
    """(points, crest at each) along the line."""
    pts, ss, s = densify(line.xy, spacing)
    if line.z is not None:
        return pts, np.interp(ss, s, line.z)
    if line.crest_z is not None:
        return pts, np.full(len(pts), line.crest_z)
    if fine is None:
        raise BreaklineError(
            "breakline {} has no crest elevation: give z on its vertices, a crest_z property, "
            "or a breaklinedem in the .par".format(line.name))
    # unit normal at each point from the local tangent
    t = np.gradient(pts, axis=0)
    ln = np.hypot(t[:, 0], t[:, 1])
    ln[ln == 0.0] = 1.0
    nrm = np.column_stack([-t[:, 1] / ln, t[:, 0] / ln])
    half = 0.5 * max(width, 0.0)
    k = max(1, int(math.ceil(half / (0.5 * fine.dx))))
    offs = np.linspace(-half, half, 2 * k + 1) if half > 0.0 else np.zeros(1)
    zz = np.full(len(pts), np.nan)
    for o in offs:
        v = fine.at(pts[:, 0] + o * nrm[:, 0], pts[:, 1] + o * nrm[:, 1])
        zz = np.fmax(zz, v)
    return pts, zz


def place(lines, grid, z, fine=None, width=WIDTH_DEFAULT):
    """{(axis, f): crest} for every face the lines run along whose crest stands above both of its
    cells' ground (z: the model DEM, row 0 north). f is the face index the kernels use: x face
    r (nx + 1) + c, y face r nx + c. grid: bc9.Grid."""
    nx, ny, dx = grid.nx, grid.ny, grid.dx
    ytop = grid.ytop
    valid = grid.valid
    spacing = min(dx, fine.dx if fine is not None else dx) / 4.0
    crest = {}
    for ln in lines:
        if len(ln.xy) < 2:
            continue
        edges = snap(ln.xy, nx, ny, dx, grid.xll, ytop)
        if not edges:
            continue
        pts, zc = _crest_points(ln, spacing, fine, width)
        em = np.asarray([(e[3], e[4]) for e in edges])
        # each point goes to its nearest snapped edge (edges are few; chunk the points)
        lo = np.full(len(edges), np.inf)
        for a in range(0, len(pts), 4096):
            p = pts[a:a + 4096]
            d2 = (p[:, None, 0] - em[None, :, 0]) ** 2 + (p[:, None, 1] - em[None, :, 1]) ** 2
            near = np.argmin(d2, axis=1)
            v = zc[a:a + 4096]
            okv = np.isfinite(v)
            np.minimum.at(lo, near[okv], v[okv])
        for k, (ax, r, c, _x, _y) in enumerate(edges):
            if not np.isfinite(lo[k]):
                # no crest point fell on this edge: take the lower of its neighbours' along the line
                nb = [lo[m] for m in (k - 1, k + 1) if 0 <= m < len(edges) and np.isfinite(lo[m])]
                if not nb:
                    continue
                lo[k] = min(nb)
            if ax == 0:
                L, R = r * nx + c - 1, r * nx + c
                f = r * (nx + 1) + c
            else:
                L, R = (r - 1) * nx + c, r * nx + c
                f = r * nx + c
            if not (valid.flat[L] and valid.flat[R]):
                continue
            if lo[k] <= max(z.flat[L], z.flat[R]):
                continue
            key = (ax, f)
            crest[key] = max(crest.get(key, -np.inf), float(lo[k]))
    return crest


def face_cells(key, nx):
    """(L, R) cells of face (axis, f): L west / north, R east / south."""
    ax, f = key
    if ax == 0:
        r, c = divmod(f, nx + 1)
        return r * nx + c - 1, r * nx + c
    r, c = divmod(f, nx)
    return (r - 1) * nx + c, r * nx + c


def _extent(grid):
    """(x0, y0, x1, y1) of the model grid."""
    return grid.xll, grid.ytop - grid.ny * grid.dx, grid.xll + grid.nx * grid.dx, grid.ytop


def _span(x0, y0, x1, y1):
    return "x {:.0f} to {:.0f}, y {:.0f} to {:.0f}".format(x0, x1, y0, y1)


def _ground_at(grid, z, x, y):
    """The model ground (nearest cell) at points, NaN off the grid or on a NoData cell."""
    c = np.floor((np.asarray(x) - grid.xll) / grid.dx).astype(np.int64)
    r = np.floor((grid.ytop - np.asarray(y)) / grid.dx).astype(np.int64)
    ok = (c >= 0) & (c < grid.nx) & (r >= 0) & (r < grid.ny)
    out = np.full(np.shape(c), np.nan)
    rr, cc = r[ok], c[ok]
    out[ok] = np.where(grid.valid[rr, cc], z[rr, cc], np.nan)
    return out


def _reads_as_feet(crest, ground):
    """Elementwise: heights read as metres that look like feet (FEET_MIN_RISE, FEET_FILL)."""
    crest = np.asarray(crest, float)
    ground = np.asarray(ground, float)
    with np.errstate(invalid="ignore"):
        fill = crest * FOOT - ground
        return (crest - ground > FEET_MIN_RISE) & (fill > FEET_FILL[0]) & (fill < FEET_FILL[1])


def _touches(xy, ext):
    """True when a segment of the polyline xy meets the rectangle ext = (x0, y0, x1, y1)."""
    p, d = xy[:-1], xy[1:] - xy[:-1]
    t0, t1 = np.zeros(len(p)), np.ones(len(p))
    for k, lo, hi in ((0, ext[0], ext[2]), (1, ext[1], ext[3])):
        pk, dk = p[:, k], d[:, k]
        inside = (pk >= lo) & (pk <= hi)
        with np.errstate(divide="ignore", invalid="ignore"):
            ta, tb = (lo - pk) / dk, (hi - pk) / dk
        flat = dk == 0.0
        t0 = np.maximum(t0, np.where(flat, np.where(inside, -np.inf, np.inf), np.minimum(ta, tb)))
        t1 = np.minimum(t1, np.where(flat, np.where(inside, np.inf, -np.inf), np.maximum(ta, tb)))
    return bool(np.any(t0 <= t1))


def check_on_grid(lines, grid, path):
    """Stop when the file has lines and none of them meets the model grid's extent: its
    coordinates are in another CRS. A line that misses the grid beside one that meets it runs (a
    roads file may cover more than one model), and so does a line inside the grid that gives no
    face (shorter than half a cell, or along the grid's border), as it did before this check."""
    lines = [ln for ln in lines if len(ln.xy) >= 2]
    if not lines:
        return
    ext = _extent(grid)
    if any(_touches(ln.xy, ext) for ln in lines):
        return
    allxy = np.vstack([ln.xy for ln in lines])
    raise BreaklineError(
        "no line in the breakline file {} reaches the model grid: the lines lie at {} and the "
        "grid at {}. Boann reads the breaklines in the DEM's coordinate system, in metres; a file "
        "in another one (State Plane feet beside a UTM grid, for example) falls off the grid. "
        "Reproject the breakline file to the DEM's coordinate system.".format(
            path, _span(allxy[:, 0].min(), allxy[:, 1].min(), allxy[:, 0].max(),
                        allxy[:, 1].max()), _span(*ext)))


def heights_checked(par):
    """False when the deck's `breakline_heights metres` says the breakline heights are metres
    whatever they look like (the feet test is skipped); True when the word is absent."""
    from . import deckio as dio
    v = par.get("breakline_heights")
    if v is None:
        return True
    if v is not True and dio._norm_unit(v) in dio._METRE_UNITS:
        return False
    raise BreaklineError(
        "breakline_heights ({!r}) takes only metres: Boann reads breakline heights as metres "
        "and does not convert them. Convert heights in feet to metres (x 0.3048) and leave the "
        "word out; write breakline_heights metres only to keep heights that are metres but read "
        "as feet.".format(v))


def _feet_stop(ln, crest, z, grid, source, fine_name=None):
    """Stop when crest faces of line ln (its {(axis, f): crest} from place) read as feet."""
    nx, dx = grid.nx, grid.dx
    rows = []
    for key, zc in crest.items():
        L, R = face_cells(key, nx)
        rows.append((key, zc, max(z.flat[L], z.flat[R])))
    if not rows:
        return
    zc = np.asarray([r[1] for r in rows])
    g = np.asarray([r[2] for r in rows])
    bad = _reads_as_feet(zc, g)
    if not bad.any():
        return
    ax, f = rows[int(np.flatnonzero(bad)[0])][0]
    if ax == 0:
        r, c = divmod(f, nx + 1)
        x, y = grid.xll + c * dx, grid.ytop - (r + 0.5) * dx
    else:
        r, c = divmod(f, nx)
        x, y = grid.xll + (c + 0.5) * dx, grid.ytop - r * dx
    mc, mg = float(np.median(zc[bad])), float(np.median(g[bad]))
    if fine_name is not None:
        what = "the breaklinedem {}".format(fine_name)
        fix = ("multiply the breaklinedem's heights by 0.3048 (US survey feet: 0.3048006), "
               "keeping floating point (for example gdal_calc.py --type=Float32); a grid that "
               "is only partly in feet needs those tiles converted")
    else:
        what = source
        fix = "multiply them by 0.3048 (US survey feet: 0.3048006)"
    raise BreaklineError(
        "breakline {}: {} of its {} crest faces (from {}; the first at x {:.0f}, y {:.0f}) stand "
        "{:.0f} m above the model ground in the median ({:.1f} on ground {:.1f} m), and the same "
        "heights in feet would be {:.1f} m above it: they read as feet. Boann reads breakline "
        "heights as metres on the DEM's datum (the deck's z_units covers them): {}. A wall "
        "meant never to overtop can take a crest far above the ground (crest_z 9999); if these "
        "heights really are metres, add breakline_heights metres to the deck ([solver] "
        "breakline_heights = \"metres\" in a TOML case).".format(
            ln.name, int(bad.sum()), len(rows), what, x, y, mc - mg, mc, mg,
            mc * FOOT - mg, fix))


def _below_ground(ln, grid, z):
    """For a line with its own heights that gives no crest face: its median crest less the
    median ground under it, when the line lies on the grid; else None."""
    if ln.z is None and ln.crest_z is None:
        return None
    pts, ss, s = densify(ln.xy, grid.dx / 2.0)
    g = _ground_at(grid, z, pts[:, 0], pts[:, 1])
    ok = np.isfinite(g)
    if not ok.any():
        return None
    crest = np.interp(ss, s, ln.z) if ln.z is not None else np.full(len(pts), ln.crest_z)
    return float(np.median(crest[ok]) - np.median(g[ok]))


def _fine_pairs(fine, grid, z):
    """(breaklinedem heights, model ground under them) at the breaklinedem's own valid cells on
    the model grid, at most about SAMPLE_CAP of them: a lattice over its window first, then every
    valid cell when the lattice finds too few (a grid clipped to a strip along the lines)."""
    x0, y0, x1, y1 = _extent(grid)
    i0 = max(0, int(math.floor((x0 - fine.xll) / fine.dx)))
    i1 = min(fine.nx, int(math.ceil((x1 - fine.xll) / fine.dx)))
    j0 = max(0, int(math.floor((fine.ytop - y1) / fine.dx)))
    j1 = min(fine.ny, int(math.ceil((fine.ytop - y0) / fine.dx)))
    if i1 <= i0 or j1 <= j0:
        return np.zeros(0), np.zeros(0)

    def pairs(jj, ii):
        xs = fine.xll + (ii + 0.5) * fine.dx
        ys = fine.ytop - (jj + 0.5) * fine.dx
        f = fine.z[jj, ii]
        g = _ground_at(grid, z, xs, ys)
        ok = np.isfinite(f) & np.isfinite(g)
        return f[ok], g[ok]

    step = max(1, int(math.ceil(math.sqrt((i1 - i0) * (j1 - j0) / float(SAMPLE_CAP)))))
    jj, ii = np.mgrid[j0:j1:step, i0:i1:step]
    f, g = pairs(jj.ravel(), ii.ravel())
    if len(f) >= MIN_PAIRS or step == 1:
        return f, g
    fs, gs, keep = [], [], 1
    rows = max(1, 4000000 // (i1 - i0))
    for r in range(j0, j1, rows):
        jj, ii = np.nonzero(np.isfinite(fine.z[r:min(r + rows, j1), i0:i1]))
        a, b = pairs((jj + r)[::keep], (ii + i0)[::keep])
        fs.append(a)
        gs.append(b)
        if sum(len(v) for v in fs) > 2 * SAMPLE_CAP:   # too many after all: thin what is kept
            fs, gs, keep = [v[::2] for v in fs], [v[::2] for v in gs], keep * 2
    return np.concatenate(fs), np.concatenate(gs)


def check_fine_dem(fine, grid, z, name, feet=True):
    """Stop when the breaklinedem's extent misses the model grid (another CRS), when its heights
    read as feet over its overlap with the grid (feet: the test is on), or when nine tenths of
    that overlap differ from the model DEM by more than DATUM_STOP; warn past DATUM_WARN. A
    breaklinedem clipped to strips along the lines runs: only its extent decides the CRS stop,
    and with fewer than MIN_PAIRS valid cells on the grid the heights are not compared here
    (load() still tests the crest faces that come from it)."""
    x0, y0, x1, y1 = ext = _extent(grid)
    fx0, fy0, fx1, fy1 = fine.xll, fine.ytop - fine.ny * fine.dx, fine.xll + fine.nx * fine.dx, \
        fine.ytop
    if fx1 <= x0 or fx0 >= x1 or fy1 <= y0 or fy0 >= y1:
        raise BreaklineError(
            "the breaklinedem {} covers none of the model grid: it lies at {} and the grid at "
            "{}. Boann reads it in the DEM's coordinate system, in metres; a grid in another one "
            "(State Plane feet beside a UTM grid, for example) misses the model. Reproject it to "
            "the DEM's coordinate system.".format(name, _span(fx0, fy0, fx1, fy1), _span(*ext)))
    f, g = _fine_pairs(fine, grid, z)
    if len(f) < MIN_PAIRS:
        return
    mf, mg = float(np.median(f)), float(np.median(g))
    if feet and _reads_as_feet(mf, mg):
        raise BreaklineError(
            "the breaklinedem {}'s heights ({:.1f} in the median where it meets the model grid) "
            "stand {:.0f} m above the model DEM's ({:.1f} m), and the same heights in feet would "
            "be {:.1f} m from it: they read as feet. Boann reads them as metres on the DEM's datum "
            "(the deck's z_units covers them): multiply them by 0.3048 (US survey feet: "
            "0.3048006), keeping floating point (for example gdal_calc.py --type=Float32).".format(
                name, mf, mf - mg, mg, mf * FOOT - mg))
    lo, off, hi = (float(v) for v in np.percentile(f - g, [10.0, 50.0, 90.0]))
    side = "above" if off > 0 else "below"
    if lo > DATUM_STOP or hi < -DATUM_STOP:
        raise BreaklineError(
            "the breaklinedem {} is {:.0f} m {} the model DEM in the median where they meet, and "
            "more than {:.0f} m over nine tenths of it: no vertical datum or embankment differs "
            "that much. Check its height unit (feet, centimetres) and its datum; Boann reads it "
            "as metres on the DEM's datum.".format(name, abs(off), side, DATUM_STOP))
    if lo > DATUM_WARN or hi < -DATUM_WARN:
        warnings.warn(
            "the breaklinedem {} is {:.1f} m {} the model DEM in the median where they meet, and "
            "more than {:.0f} m over nine tenths of it: it may be on another vertical datum, or in "
            "ellipsoidal heights. Breakline crests come from it as they are, so check that both "
            "grids give heights on the same datum.".format(name, abs(off), side, DATUM_WARN),
            stacklevel=3)


def load(path, grid, z, par, wd):
    """{(axis, f): crest} for the deck's breaklinefile (crest source as the module doc says),
    after the unit checks in the module doc. Each line is placed on its own and the faces merged
    as place() merges them (a face where two lines meet takes the higher crest), so the crest
    faces each line gives are tested for feet before they are kept."""
    from . import deckio as dio
    lines = read_lines(path)
    check_on_grid(lines, grid, path)
    feet = heights_checked(par)
    fine = None
    dem = par.get("breaklinedem")
    if dem not in (None, True):
        fine = FineDEM(os.path.join(wd, str(dem)), dio._read_asc)
        check_fine_dem(fine, grid, z, str(dem), feet)
    width = WIDTH_DEFAULT
    w = par.get("breakline_width")
    if w not in (None, True):
        try:
            width = float(w)
        except ValueError:
            raise BreaklineError("breakline_width ({!r}) is not a number".format(w))
    crest, low = {}, []
    for ln in lines:
        one = place([ln], grid, z, fine, width)
        if feet:
            src = "vertex z" if ln.z is not None else "crest_z" if ln.crest_z is not None else None
            _feet_stop(ln, one, z, grid, src, None if src else str(dem))
        if not one and len(ln.xy) >= 2:
            dz = _below_ground(ln, grid, z)
            if dz is not None and dz < -DATUM_WARN:
                low.append("{} ({:.1f} m below)".format(ln.name, -dz))
        for key, v in one.items():
            crest[key] = max(crest.get(key, -np.inf), v)
    if low:
        warnings.warn(
            "{} breakline(s) give no crest face because their crests lie below the model ground "
            "under them in the median: {}{}. Their heights may be on another vertical datum, or "
            "in ellipsoidal heights.".format(
                len(low), ", ".join(low[:5]), ", ..." if len(low) > 5 else ""), stacklevel=3)
    return crest


def kernel_pack(crest, nx, zshift=0.0):
    """(block, ok_bits): BLOCK reals per crest face sorted by key = 2 f + axis (key hi, key lo,
    crest - zshift, 0), and [(cell, bit)] marking each face on the cell west / north of it."""
    rows, bits = [], []
    for (ax, f), zc in crest.items():
        hi, lo = divmod(2 * f + ax, int(KEY_BASE))
        rows.append([hi, lo, zc - zshift, 0.0])
        L, _R = face_cells((ax, f), nx)
        bits.append((L, OK_CX if ax == 0 else OK_CY))
    rows.sort(key=lambda r: r[0] * KEY_BASE + r[1])
    return np.asarray(rows, float).ravel(), bits


def summary(crest, z, nx, dx):
    """A short dict for the run's stats: faces, length and the crest's rise above the higher of
    each face's two cells."""
    if not crest:
        return {"faces": 0, "length_m": 0.0, "rise_m_mean": 0.0, "rise_m_max": 0.0}
    rise = []
    for key, zc in crest.items():
        L, R = face_cells(key, nx)
        rise.append(zc - max(z.flat[L], z.flat[R]))
    rise = np.asarray(rise)
    return {"faces": len(crest), "length_m": round(len(crest) * dx, 1),
            "rise_m_mean": round(float(rise.mean()), 3), "rise_m_max": round(float(rise.max()), 3)}


def refuse(par, engine):
    """The engines that do not run breaklines yet stop rather than run the deck without them."""
    if par.get("breaklinefile") not in (None, True):
        return ("the .par file has a breaklinefile, which Boann's {} engine does not run yet. "
                "Use the ACC or FV1 engine for breaklines.".format(engine))
    return None
