"""Width-aware channels for Boann ACC: a ditch or channel narrower than a cell (Boann 14.14.0).

A coarse cell holds one bed. A 4 m ditch in a 10 m cell is either averaged away (the cell's mean
ground is 0.4 of the ditch depth lower: storage is right, conveyance is lost, the flood runs late
along the ditch) or burned in by taking the cell minimum (the whole 10 m cell sits at the ditch
bed: the timing is right, but the cell stores and conveys a 10 m wide ditch, about twice the
flow of the real one). A channel line keeps the ditch's own width W and depth D inside the cell,
the sub-grid channel of Neal, Schumann & Bates (2012, Water Resour. Res. 48, W11506):

  - the cell's bed is the channel INVERT; the bank stands D above it. The plan share of the cell
    the channel takes is w = W L / dx^2 (L: the line's length in the cell; W / dx for a ditch
    straight across it);
  - the state stays the cell's water VOLUME over dx^2 (h, a mean depth), so continuity, the
    positivity limiter, point inflows, rain and the mass check are exactly the plain engine's.
    The water surface comes from the stage curve: s = h / w while the water is in the channel
    (h <= w D), s = h + D (1 - w) once it is over the bank; the cell's level is invert + s;
  - a face the channel runs through (a face between two cells the line walks, or the edge face
    it leaves the grid by) carries the compound section: a W wide channel plus the bank beside it.
    Its flow depth hf is measured from the face invert (the higher of the two inverts); the face
    takes the effective depth he = w_f hf + (1 - w_f) max(hf - Df, 0) in the pressure term and
    the conveyance k = w_f hf^(5/3) + (1 - w_f) max(hf - Df, 0)^(5/3) in Manning friction
    (cf = g dt n^2 he / k^2, which is the plain h^(-7/3) when w_f = 1), w_f = W / dx, Df the
    lower of the two banks above the face invert;
  - every other face of a channel cell (across the channel, to the bank cells) is the plain face
    on the cells' levels: it carries water only once the level is over the higher bed beside it;
  - the reported depth of a channel cell (.max, .wd, arrival, hazard) is the stage s, the depth in
    the channel, and the speed of a channel face is q / he.

The ditch keeps its own celerity (conveyance and storage both scale with W), which neither the
averaged nor the burned-in DEM does. A deck without `channelfile` runs bit for bit as before.

Deck words (ACC only; every other solver stops with a message):

  channelfile <path>       GeoJSON LineString / MultiLineString features with properties `width`
                           (m) and `depth` (m, bank above invert), optional `name`; or text lines
                           `name width depth x1 y1 x2 y2 ...`. Coordinates in the DEM's CRS.
  channel_width <m>        width for features without one
  channel_depth <m>        depth for features without one
  channel_dem mean|invert  how the DEM holds a channel cell: `mean` (default; a DEM averaged from a
                           finer one, so the cell's ground already holds w D of the ditch: the
                           invert is z - D (1 - w)), or `invert` (the DEM already holds the channel
                           bed in the cell, as a minimum resample or a burned-in DEM: the invert
                           is z).

A channel W wide or wider than the cell is resolved by the grid and is left out with a note (burn
it into the DEM). Cells of culvert patches, bridge faces and structure faces cannot be channel
cells in this version (the deck stops); a breakline crest face keeps its crest rule.
"""
import json
import math

import numpy as np

W_MAX = 0.95           # largest plan share of a cell a channel takes (several lines: the sum)
SAMPLES = 64           # line samples per cell length when walking it


class ChannelError(ValueError):
    pass


class Line:
    def __init__(self, name, xy, width, depth):
        self.name = name
        self.xy = np.asarray(xy, float)
        self.width = width
        self.depth = depth


class Channels:
    """Channel grids for an (ny, nx) deck: plan share w and bank depth d per cell, face width
    shares wx (ny, nx + 1) and wy (ny + 1, nx) (x face west of cell (r, c) at [r, c], y face north
    of it at [r, c]), and the DEM rule that set the inverts."""

    def __init__(self, w, d, wx, wy, mode, lines, notes):
        self.w, self.d, self.wx, self.wy = w, d, wx, wy
        self.mode = mode
        self.lines = lines
        self.notes = notes

    @property
    def cells(self):
        return int(np.count_nonzero(self.w > 0.0))

    def kernel_grids(self):
        """The four grids in kernel order (kernels_acc9.metal, Params.chan): w, d, wx, wy."""
        return np.concatenate([self.w.ravel(), self.d.ravel(), self.wx.ravel(), self.wy.ravel()])

    def stage(self, h):
        """Depth in the channel (the stage above the invert) for mean depth h (volume / dx^2)."""
        return stage(h, self.w, self.d)


def stage(h, w, d):
    h = np.asarray(h, np.float64)
    w = np.asarray(w, np.float64)
    d = np.asarray(d, np.float64)
    out = np.array(h, np.float64)
    ch = w > 0.0
    hb = w * d
    inside = ch & (h <= hb)
    over = ch & (h > hb)
    out[inside] = h[inside] / w[inside]
    out[over] = h[over] + d[over] * (1.0 - w[over])
    return out


def mean_depth(s, w, d):
    """Inverse of stage(): the mean depth (volume / dx^2) of a channel cell at stage s."""
    s = np.asarray(s, np.float64)
    w = np.asarray(w, np.float64)
    d = np.asarray(d, np.float64)
    out = np.array(s, np.float64)
    ch = w > 0.0
    inside = ch & (s <= d)
    over = ch & (s > d)
    out[inside] = w[inside] * s[inside]
    out[over] = s[over] - d[over] * (1.0 - w[over])
    return out


def conveyance_ratio(hf, wf, df):
    """k / hf^(5/3) of a compound face: the share of a full-width face's conveyance it carries."""
    hf = float(hf)
    if hf <= 0.0:
        return 0.0
    hb = max(hf - df, 0.0)
    return wf + (1.0 - wf) * (hb / hf) ** (5.0 / 3.0)


def _num(v, what, path, name):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ChannelError("{}: channel {} has a {} that is not a number".format(path, name, what))
    try:
        x = float(v)
    except ValueError:
        raise ChannelError("{}: channel {} has a {} that is not a number".format(path, name, what))
    if not math.isfinite(x):
        raise ChannelError("{}: channel {} has a {} that is not finite".format(path, name, what))
    return x


def read_lines(path, width=None, depth=None):
    """[Line] from GeoJSON or text; width / depth: deck defaults for features without them."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except UnicodeDecodeError:
        raise ChannelError("{}: not UTF-8 text; save it as UTF-8".format(path))
    out = []

    def add(name, xy, w, dd):
        if w is None or dd is None:
            raise ChannelError(
                "{}: channel {} has no {} (give the feature a `width` and `depth` property in "
                "metres, or the deck channel_width / channel_depth)".format(
                    path, name, "width" if w is None else "depth"))
        if not w > 0.0 or not dd > 0.0:
            raise ChannelError("{}: channel {} needs a positive width and depth (m); it has {:g} "
                               "and {:g}".format(path, name, w, dd))
        xy = np.asarray(xy, float)
        if xy.ndim != 2 or xy.shape[0] < 2 or xy.shape[1] < 2 or not np.all(np.isfinite(xy)):
            raise ChannelError("{}: channel {} needs at least two finite [x, y] positions".format(
                path, name))
        out.append(Line(name, xy[:, :2], float(w), float(dd)))

    if text.lstrip().startswith("{"):
        try:
            gj = json.loads(text)
        except ValueError as e:
            raise ChannelError("{}: not valid GeoJSON ({})".format(path, e))
        feats = gj.get("features", [gj]) if isinstance(gj, dict) and \
            gj.get("type") == "FeatureCollection" else [gj]
        for i, ft in enumerate(feats):
            if not isinstance(ft, dict):
                raise ChannelError("{}: feature {} is not an object".format(path, i + 1))
            g = ft.get("geometry", ft) or {}
            props = ft.get("properties") or {}
            name = str(props.get("name") or "channel{}".format(i + 1))
            gt = g.get("type")
            if gt not in ("LineString", "MultiLineString"):
                raise ChannelError("{}: feature {} ({}) is a {}, not a line".format(
                    path, i + 1, name, gt))
            w = props.get("width", width)
            dd = props.get("depth", depth)
            w = None if w is None else _num(w, "width", path, name)
            dd = None if dd is None else _num(dd, "depth", path, name)
            parts = [g.get("coordinates")] if gt == "LineString" else list(g.get("coordinates") or [])
            for j, part in enumerate(parts):
                try:
                    xy = [(float(c[0]), float(c[1])) for c in part]
                except (TypeError, ValueError, IndexError):
                    raise ChannelError("{}: feature {} ({}) has positions that are not "
                                       "[x, y] numbers".format(path, i + 1, name))
                add(name if len(parts) == 1 else "{}_{}".format(name, j + 1), xy, w, dd)
        return out
    for k, line in enumerate(text.splitlines()):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        p = line.split()
        nums = p[3:]
        if len(p) < 7 or len(nums) % 2:
            raise ChannelError("{} line {}: expected name width depth x1 y1 x2 y2 ...".format(
                path, k + 1))
        try:
            w, dd = float(p[1]), float(p[2])
            xy = [(float(nums[i]), float(nums[i + 1])) for i in range(0, len(nums), 2)]
        except ValueError:
            raise ChannelError("{} line {}: width, depth and coordinates must be numbers".format(
                path, k + 1))
        add(p[0], xy, w, dd)
    return out


def walk(xy, nx, ny, dx, xll, ytop):
    """The cells a polyline passes, in order, 4-connected (a corner crossing takes the cell the
    line passes nearer), with the line's length in each visit. Cells off the grid are kept (as
    (r, c) outside 0..ny-1 / 0..nx-1) so the edge face the line leaves by is known.
    Returns [(r, c, length)]."""
    seq = []
    for (x0, y0), (x1, y1) in zip(xy[:-1], xy[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        if seg <= 0.0:
            continue
        n = max(2, int(math.ceil(seg / dx * SAMPLES)) + 1)
        t = (np.arange(n - 1) + 0.5) / (n - 1)      # midpoints of n - 1 equal pieces
        xs = x0 + (x1 - x0) * t
        ys = y0 + (y1 - y0) * t
        cs = np.floor((xs - xll) / dx).astype(int)
        rs = np.floor((ytop - ys) / dx).astype(int)
        piece = seg / (n - 1)
        for r, c, xm, ym in zip(rs, cs, xs, ys):
            r, c = int(r), int(c)
            if seq and (seq[-1][0], seq[-1][1]) == (r, c):
                seq[-1][2] += piece
                continue
            if seq:
                pr, pc = seq[-1][0], seq[-1][1]
                if abs(pr - r) + abs(pc - c) == 2 and pr != r and pc != c:
                    # a corner crossing: step through the side cell the line passes nearer
                    cand = [(pr, c), (r, pc)]

                    def dist(q):
                        cx = xll + (q[1] + 0.5) * dx
                        cy = ytop - (q[0] + 0.5) * dx
                        return math.hypot(cx - xm, cy - ym)
                    q = min(cand, key=dist)
                    seq.append([q[0], q[1], 0.0])
                elif abs(pr - r) + abs(pc - c) > 1:
                    raise ChannelError("internal: the channel walk skipped a cell")
            seq.append([r, c, piece])
    return [tuple(s) for s in seq]


def place(lines, nx, ny, dx, xll, ytop, valid=None, mode="mean"):
    """Channels on the grid (see the module text). valid: (ny, nx) bool of the DEM's cells."""
    if mode not in ("mean", "invert"):
        raise ChannelError("channel_dem must be mean or invert (the deck gives {!r})".format(mode))
    if valid is None:
        valid = np.ones((ny, nx), bool)
    area = np.zeros((ny, nx))
    d = np.zeros((ny, nx))
    wx = np.zeros((ny, nx + 1))
    wy = np.zeros((ny + 1, nx))
    notes = []
    used = []

    def inside(r, c):
        return 0 <= r < ny and 0 <= c < nx and bool(valid[r, c])

    for ln in lines:
        wf = ln.width / dx
        if wf >= 1.0:
            notes.append("channel {} is {:g} m wide, as wide as the {:g} m cells or wider: the "
                         "grid resolves it, so it is left out (burn it into the DEM)".format(
                             ln.name, ln.width, dx))
            continue
        seq = walk(ln.xy, nx, ny, dx, xll, ytop)
        hit = 0
        for k, (r, c, L) in enumerate(seq):
            if inside(r, c):
                hit += 1
                # a corner step gets half a cell of channel (the staircase runs through it)
                area[r, c] += ln.width * max(L, 0.5 * dx)
                d[r, c] = max(d[r, c], ln.depth)
            if k == 0:
                continue
            pr, pc = seq[k - 1][0], seq[k - 1][1]
            a_in, b_in = inside(pr, pc), inside(r, c)
            a_on = 0 <= pr < ny and 0 <= pc < nx
            b_on = 0 <= r < ny and 0 <= c < nx
            if not (a_in and b_in):
                # an edge face: one end a valid cell, the other off the grid (not NoData)
                if not ((a_in and not b_on) or (b_in and not a_on)):
                    continue
            if pr == r:                                   # x face between columns
                cc = max(pc, c)
                if 0 <= r < ny and 0 <= cc <= nx:
                    wx[r, cc] = max(wx[r, cc], wf)
            else:                                         # y face between rows
                rr = max(pr, r)
                if 0 <= rr <= ny and 0 <= c < nx:
                    wy[rr, c] = max(wy[rr, c], wf)
        if hit:
            used.append(ln.name)
        else:
            notes.append("channel {} does not cross a valid cell of the grid; it is left "
                         "out".format(ln.name))
    w = np.minimum(area / (dx * dx), W_MAX)
    if np.any(area / (dx * dx) > W_MAX):
        notes.append("{} cell(s) hold more channel than {:g} of their area; held to {:g}".format(
            int(np.count_nonzero(area / (dx * dx) > W_MAX)), W_MAX, W_MAX))
    d = np.where(w > 0.0, d, 0.0)
    # a face is a channel face only between two channel cells (or a channel cell and the edge)
    chx = np.zeros((ny, nx + 1), bool)
    chx[:, 1:nx] = (w[:, :-1] > 0.0) & (w[:, 1:] > 0.0)
    chx[:, 0] = w[:, 0] > 0.0
    chx[:, nx] = w[:, -1] > 0.0
    chy = np.zeros((ny + 1, nx), bool)
    chy[1:ny, :] = (w[:-1, :] > 0.0) & (w[1:, :] > 0.0)
    chy[0, :] = w[0, :] > 0.0
    chy[ny, :] = w[-1, :] > 0.0
    wx = np.where(chx, wx, 0.0)
    wy = np.where(chy, wy, 0.0)
    return Channels(w, d, wx, wy, mode, used, notes)


def inverts(z, ch):
    """The deck's bed with each channel cell at its invert (mode mean: z - D (1 - w))."""
    if ch.mode == "invert":
        return np.array(z, np.float64)
    return np.where(ch.w > 0.0, z - ch.d * (1.0 - ch.w), z)


def drop_faces(ch, crest):
    """A breakline crest face keeps its crest rule: no channel section on it. crest: the crest
    faces of breakline.load / breakline.place, keyed (axis, f) (f: x face r (nx + 1) + c,
    y face r nx + c); a packed integer key 2 f + axis (breakline.kernel_pack's order) is
    accepted too."""
    if not crest:
        return 0
    ny, nx = ch.w.shape
    n = 0
    for key in crest:
        if isinstance(key, tuple):
            axis, f = int(key[0]), int(key[1])
        else:
            f, axis = divmod(int(key), 2)
        if axis == 0:
            r, c = divmod(f, nx + 1)
            if ch.wx[r, c] > 0.0:
                ch.wx[r, c] = 0.0
                n += 1
        else:
            r, c = divmod(f, nx)
            if ch.wy[r, c] > 0.0:
                ch.wy[r, c] = 0.0
                n += 1
    return n


def from_par(par, wd, grid, z, valid):
    """(Channels, bed with the inverts) for a deck, or (None, z) without a channelfile."""
    import os
    v = par.get("channelfile")
    if v is None or v is True:
        return None, z

    def num(key):
        x = par.get(key)
        if x is None or x is True:
            return None
        try:
            return float(x)
        except ValueError:
            raise ChannelError("the .par value of {} ({!r}) is not a number".format(key, x))
    mode = str(par.get("channel_dem", "mean")).strip().lower()
    lines = read_lines(os.path.join(wd, str(v)), num("channel_width"), num("channel_depth"))
    ch = place(lines, grid.nx, grid.ny, grid.dx, grid.xll, grid.yll + grid.ny * grid.dx,
               valid=valid, mode=mode)
    return ch, inverts(z, ch)
