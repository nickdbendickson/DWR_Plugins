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
  channel_dem mean|invert|thalweg
                           how the DEM holds a channel cell: `mean` (default; a DEM averaged from a
                           finer one, so the cell's ground already holds w D of the ditch: the
                           invert is z - D (1 - w)), `invert` (the DEM already holds the channel
                           bed in the cell, as a minimum resample or a burned-in DEM: the invert
                           is z), or `thalweg` (Boann 14.16.0: the lines carry their own inverts;
                           each channel cell's bed is min(z, the line's invert there) and its bank
                           the DEM, D = z - bed, whatever w is; see below).
  channel_join <m>         channel_dem thalweg: join a line's end to another line whose cell it
                           touches only at a corner, through the side cell with the lower bed,
                           when the end is within this distance of that line (default 1.5 dx;
                           0 turns it off)

Per-vertex inverts and widths (Boann 14.16.0): a GeoJSON position [x, y, invert] (every position
of the part) or an `inverts` property (one number per position; it wins over the third
coordinate), and a `widths` property; text lines `name width depth xyz x1 y1 inv1 ...` or
`name width depth xyzw x1 y1 inv1 w1 ...` (`-` for a depth, or a width, the line does not need).
Inverts are metres in the DEM's datum and are read by `channel_dem thalweg` only (`mean` and
`invert` decks ignore them, with a note, bit for bit as before); widths are read in every mode.
Under thalweg a cell's invert is the lowest of the line's vertices in it, or without one the
line's invert half way along its visit (a corner cell: at the corner); where lines share a cell
the lowest invert wins; an invert above the DEM leaves the ground (D 0) and one more than 20 m
below it stops the deck (units or datum). A corner crossing steps through the side cell with
the lower DEM bed. `boann prep channels` (grid/thalweg.py) writes such a file from a 1 m DEM.

A channel W wide or wider than the cell is resolved by the grid and is left out with a note (burn
it into the DEM). Cells of culvert patches, bridge faces and structure faces cannot be channel
cells in this version (the deck stops); a breakline crest face keeps its crest rule.
"""
import json
import math

import numpy as np

W_MAX = 0.95           # largest plan share of a cell a channel takes (several lines: the sum)
CUT_MAX = 20.0         # channel_dem thalweg: an invert deeper than this below the DEM stops (m)
MODES = ("mean", "invert", "thalweg")
SAMPLES = 64           # line samples per cell length when walking it


class ChannelError(ValueError):
    pass


class Line:
    def __init__(self, name, xy, width, depth, inverts=None, widths=None):
        self.name = name
        self.xy = np.asarray(xy, float)
        self.width = width
        self.depth = depth              # None: a line with inverts only (channel_dem thalweg)
        self.inverts = inverts          # per-vertex inverts (m) or None (Boann 14.16.0)
        self.widths = widths            # per-vertex widths (m) or None (Boann 14.16.0)


class Channels:
    """Channel grids for an (ny, nx) deck: plan share w and bank depth d per cell, face width
    shares wx (ny, nx + 1) and wy (ny + 1, nx) (x face west of cell (r, c) at [r, c], y face north
    of it at [r, c]), and the DEM rule that set the inverts."""

    def __init__(self, w, d, wx, wy, mode, lines, notes, bed=None):
        self.w, self.d, self.wx, self.wy = w, d, wx, wy
        self.bed = bed                  # channel_dem thalweg: the bed (min(z, invert)); else None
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


def _per_vertex(v, n, what, path, name):
    """A per-vertex list (inverts / widths) as a float array of n, or None."""
    if v is None:
        return None
    if not isinstance(v, (list, tuple)):
        raise ChannelError("{}: channel {} has `{}` that is not a list (one number per "
                           "position)".format(path, name, what))
    if len(v) != n:
        raise ChannelError("{}: channel {} has {} `{}` for {} positions (one per position)".format(
            path, name, len(v), what, n))
    return np.array([_num(x, what[:-1], path, name) for x in v], float)


def read_lines(path, width=None, depth=None):
    """[Line] from GeoJSON or text; width / depth: deck defaults for features without them.

    Per-vertex inverts (Boann 14.16.0, read by channel_dem thalweg only): a GeoJSON feature's
    `inverts` property (one number per position; a list per part for a MultiLineString) or,
    without it, a third coordinate on every position ([x, y, invert]); a text line
    `name width depth xyz x1 y1 inv1 ...`. Per-vertex widths: the `widths` property or a text
    line `name width depth xyzw x1 y1 inv1 w1 ...`. A line with inverts needs no depth (`-` in
    text); one with widths needs no width."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except UnicodeDecodeError:
        raise ChannelError("{}: not UTF-8 text; save it as UTF-8".format(path))
    out = []

    def add(name, xy, w, dd, inv=None, wid=None):
        if wid is not None:
            if not np.all(wid > 0.0):
                raise ChannelError("{}: channel {} needs positive widths (m)".format(path, name))
            if w is None:
                w = float(np.median(wid))
        if w is None or (dd is None and inv is None):
            raise ChannelError(
                "{}: channel {} has no {} (give the feature a `width` and `depth` property in "
                "metres, or the deck channel_width / channel_depth)".format(
                    path, name, "width" if w is None else "depth"))
        if not w > 0.0 or not (dd is None or dd > 0.0):
            raise ChannelError("{}: channel {} needs a positive width and depth (m); it has {:g} "
                               "and {:g}".format(path, name, w, dd))
        xy = np.asarray(xy, float)
        if xy.ndim != 2 or xy.shape[0] < 2 or xy.shape[1] < 2 or not np.all(np.isfinite(xy)):
            raise ChannelError("{}: channel {} needs at least two finite [x, y] positions".format(
                path, name))
        out.append(Line(name, xy[:, :2], float(w), None if dd is None else float(dd), inv, wid))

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
            pinv, pwid = props.get("inverts"), props.get("widths")

            def part_of(v, j):
                if gt == "LineString":
                    return v
                return v[j] if isinstance(v, list) and j < len(v) else None
            for j, part in enumerate(parts):
                pname = name if len(parts) == 1 else "{}_{}".format(name, j + 1)
                try:
                    xy = [(float(c[0]), float(c[1])) for c in part]
                except (TypeError, ValueError, IndexError):
                    raise ChannelError("{}: feature {} ({}) has positions that are not "
                                       "[x, y] numbers".format(path, i + 1, name))
                inv = wid = None
                if pinv is not None:
                    inv = _per_vertex(part_of(pinv, j), len(xy), "inverts", path, pname)
                    if inv is None:
                        raise ChannelError("{}: channel {} has no `inverts` list for this part"
                                           .format(path, pname))
                elif all(isinstance(c, (list, tuple)) and len(c) >= 3 for c in part):
                    inv = _per_vertex([c[2] for c in part], len(xy), "inverts", path, pname)
                if pwid is not None:
                    wid = _per_vertex(part_of(pwid, j), len(xy), "widths", path, pname)
                    if wid is None:
                        raise ChannelError("{}: channel {} has no `widths` list for this part"
                                           .format(path, pname))
                add(pname, xy, w, dd, inv, wid)
        return out
    for k, line in enumerate(text.splitlines()):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        p = line.split()
        if len(p) > 3 and p[3].lower() in ("xyz", "xyzw"):
            m = 3 if p[3].lower() == "xyz" else 4
            nums = p[4:]
            if len(nums) < 2 * m or len(nums) % m:
                raise ChannelError("{} line {}: expected name width depth {} x1 y1 inv1{} ..."
                                   .format(path, k + 1, p[3], " w1" if m == 4 else ""))
            try:
                w = None if p[1] == "-" else float(p[1])
                dd = None if p[2] == "-" else float(p[2])
                v = np.array([float(x) for x in nums], float).reshape(-1, m)
            except ValueError:
                raise ChannelError("{} line {}: width, depth, coordinates and inverts must be "
                                   "numbers".format(path, k + 1))
            if not np.all(np.isfinite(v)):
                raise ChannelError("{} line {}: positions and inverts must be finite".format(
                    path, k + 1))
            add(p[0], v[:, :2], w, dd, v[:, 2].copy(), v[:, 3].copy() if m == 4 else None)
            continue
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
    return [(v[0], v[1], v[2]) for v in _walk(xy, nx, ny, dx, xll, ytop)]


def _walk(xy, nx, ny, dx, xll, ytop, inv=None, wid=None, pick=None):
    """walk() with, per visit, [r, c, length, invert, mean width, width entering] (the last
    three None without inv / wid). The visit's invert is the lowest invert of the line's
    vertices in the cell, or without one the line's invert half way along the visit (a corner
    cell: at the corner). pick(cands, xm, ym): the corner side cell, or None for the nearer one
    (walk()'s rule)."""
    seq = []
    for k, ((x0, y0), (x1, y1)) in enumerate(zip(xy[:-1], xy[1:])):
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
        iv = None if inv is None else inv[k] + (inv[k + 1] - inv[k]) * t
        wv = None if wid is None else wid[k] + (wid[k + 1] - wid[k]) * t
        for j, (r, c, xm, ym) in enumerate(zip(rs, cs, xs, ys)):
            r, c = int(r), int(c)
            a = None if iv is None else float(iv[j])
            b = None if wv is None else float(wv[j])
            if seq and (seq[-1][0], seq[-1][1]) == (r, c):
                s = seq[-1]
                s[2] += piece
                if a is not None:
                    s[7] += a * piece
                if b is not None:
                    s[6] += b * piece
                continue
            if seq:
                pr, pc = seq[-1][0], seq[-1][1]
                if abs(pr - r) + abs(pc - c) == 2 and pr != r and pc != c:
                    # a corner crossing: step through the side cell the line passes nearer
                    # (channel_dem thalweg: the side cell with the lower bed, pick)
                    cand = [(pr, c), (r, pc)]
                    q = pick(cand, xm, ym) if pick is not None else None
                    if q is None:
                        def dist(q):
                            cx = xll + (q[1] + 0.5) * dx
                            cy = ytop - (q[0] + 0.5) * dx
                            return math.hypot(cx - xm, cy - ym)
                        q = min(cand, key=dist)
                    seq.append([q[0], q[1], 0.0, a, b, b, 0.0, 0.0])
                elif abs(pr - r) + abs(pc - c) > 1:
                    raise ChannelError("internal: the channel walk skipped a cell")
            seq.append([r, c, piece, a, None, b, 0.0 if b is None else b * piece,
                        0.0 if a is None else a * piece])
    for s in seq:                                   # means over the visit's length
        if wid is not None:
            s[4] = s[6] / s[2] if s[2] > 0.0 else s[5]
        if inv is not None and s[2] > 0.0:
            s[3] = s[7] / s[2]
        del s[6:]
    if inv is not None and seq:
        # a cell holding vertices takes their lowest invert (a cell-centre vertex per cell, as
        # boann prep channels writes, is that cell's bed exactly)
        at = {}
        for (x, y), v in zip(xy, inv):
            k = (int(math.floor((ytop - y) / dx)), int(math.floor((x - xll) / dx)))
            at[k] = min(at.get(k, math.inf), float(v))
        for s in seq:
            v = at.get((s[0], s[1]))
            if v is not None:
                s[3] = v
    return seq


def place(lines, nx, ny, dx, xll, ytop, valid=None, mode="mean", z=None, join=None):
    """Channels on the grid (see the module text). valid: (ny, nx) bool of the DEM's cells.
    z: the deck's DEM, needed by channel_dem thalweg (the bank, and the corner and join cells
    with the lower bed); join: channel_dem thalweg's join distance (m; default 1.5 dx, 0 off)."""
    if mode not in MODES:
        raise ChannelError("channel_dem must be mean, invert or thalweg (the deck gives "
                           "{!r})".format(mode))
    thal = mode == "thalweg"
    if valid is None:
        valid = np.ones((ny, nx), bool)
    if thal:
        if z is None:
            raise ChannelError("internal: channel_dem thalweg needs the DEM")
        z = np.asarray(z, np.float64)
        for ln in lines:
            if ln.inverts is None:
                raise ChannelError(
                    "channel_dem thalweg: channel {} has no inverts (give each position an "
                    "invert: a third coordinate, an `inverts` list, or text xyz); or use "
                    "channel_dem mean / invert".format(ln.name))
    else:
        for ln in lines:
            if ln.depth is None:
                raise ChannelError(
                    "channel {} has no depth (give the feature a `depth` property in metres, or "
                    "the deck channel_depth; channel_dem thalweg reads its inverts instead)"
                    .format(ln.name))
    area = np.zeros((ny, nx))
    d = np.zeros((ny, nx))
    inv = np.full((ny, nx), np.inf) if thal else None
    wx = np.zeros((ny, nx + 1))
    wy = np.zeros((ny + 1, nx))
    notes = []
    used = []
    owner = {}                      # thalweg: cell -> indices of the lines placed in it
    ends = []                       # thalweg: (line index, end cell, end xy, end width)

    def inside(r, c):
        return 0 <= r < ny and 0 <= c < nx and bool(valid[r, c])

    def lower(cand, xm, ym):
        # thalweg corner: the side cell with the lower DEM bed (a tie: the nearer, walk's rule)
        ok = [q for q in cand if inside(*q)]
        if len(ok) == 1:
            return ok[0]
        if len(ok) == 2 and z[ok[0]] != z[ok[1]]:
            return min(ok, key=lambda q: z[q])
        return None

    def set_face(pr, pc, r, c, wf):
        if pr == r:                                   # x face between columns
            cc = max(pc, c)
            if 0 <= r < ny and 0 <= cc <= nx:
                wx[r, cc] = max(wx[r, cc], wf)
        else:                                         # y face between rows
            rr = max(pr, r)
            if 0 <= rr <= ny and 0 <= c < nx:
                wy[rr, c] = max(wy[rr, c], wf)

    for li, ln in enumerate(lines):
        wmax = ln.width if ln.widths is None else float(np.max(ln.widths))
        if wmax / dx >= 1.0:
            notes.append("channel {} is {:g} m wide, as wide as the {:g} m cells or wider: the "
                         "grid resolves it, so it is left out (burn it into the DEM)".format(
                             ln.name, wmax, dx))
            continue
        wf = ln.width / dx
        if ln.widths is None and not thal:
            seq = walk(ln.xy, nx, ny, dx, xll, ytop)
        else:
            seq = _walk(ln.xy, nx, ny, dx, xll, ytop, inv=ln.inverts if thal else None,
                        wid=ln.widths, pick=lower if thal else None)
        hit = 0
        cells = []
        for k, s in enumerate(seq):
            r, c, L = s[0], s[1], s[2]
            if inside(r, c):
                hit += 1
                # a corner step gets half a cell of channel (the staircase runs through it)
                if ln.widths is None:
                    area[r, c] += ln.width * max(L, 0.5 * dx)
                else:
                    area[r, c] += s[4] * max(L, 0.5 * dx)
                if ln.depth is not None:
                    d[r, c] = max(d[r, c], ln.depth)
                if thal:
                    inv[r, c] = min(inv[r, c], s[3])     # a junction: the lowest invert
                    owner.setdefault((r, c), set()).add(li)
                    cells.append((r, c, s[5] if ln.widths is not None else ln.width))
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
            set_face(pr, pc, r, c, wf if ln.widths is None else s[5] / dx)
        if hit:
            used.append(ln.name)
            if thal:
                for (r, c, we), (ex, ey) in ((cells[0], ln.xy[0]), (cells[-1], ln.xy[-1])):
                    ends.append((li, (r, c), (float(ex), float(ey)), we))
        else:
            notes.append("channel {} does not cross a valid cell of the grid; it is left "
                         "out".format(ln.name))
    if thal:
        jd = 1.5 * dx if join is None else float(join)
        joined = _join_ends(lines, ends, owner, area, inv, z, inside, set_face, dx, jd, xll, ytop)
        if joined:
            notes.append("{} corner-only meeting(s) of separate channel lines joined through the "
                         "side cell with the lower bed (channel_join {:g} m)".format(joined, jd))
    w = np.minimum(area / (dx * dx), W_MAX)
    if np.any(area / (dx * dx) > W_MAX):
        notes.append("{} cell(s) hold more channel than {:g} of their area; held to {:g}".format(
            int(np.count_nonzero(area / (dx * dx) > W_MAX)), W_MAX, W_MAX))
    bed = None
    if thal:
        chm = w > 0.0
        cut = np.where(chm, z, 0.0) - np.where(chm, inv, 0.0)
        deep = chm & (cut > CUT_MAX)
        if np.any(deep):
            raise ChannelError(
                "channel_dem thalweg: {} channel cell(s) have an invert more than {:g} m below the "
                "DEM (the deepest {:.2f} m): check the inverts' units and datum (metres, the "
                "DEM's)".format(int(np.count_nonzero(deep)), CUT_MAX, float(cut[deep].max())))
        high = chm & (cut <= 0.0)
        if np.any(high):
            notes.append("{} channel cell(s) have an invert at or above the DEM; their bed stays "
                         "the DEM (an invert never raises the ground)".format(
                             int(np.count_nonzero(high))))
        bed = np.where(chm, np.minimum(z, np.where(chm, inv, z)), z)
        d = np.where(chm, np.maximum(z - bed, 0.0), 0.0)
    else:
        d = np.where(w > 0.0, d, 0.0)
        if any(ln.inverts is not None for ln in lines):
            notes.append("the channel file has per-vertex inverts; channel_dem {} does not read "
                         "them (channel_dem thalweg does)".format(mode))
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
    return Channels(w, d, wx, wy, mode, used, notes, bed)


def _seg_dist(p, xy):
    """Shortest distance from point p to polyline xy."""
    px, py = p
    best = math.inf
    for (x0, y0), (x1, y1) in zip(xy[:-1], xy[1:]):
        vx, vy = x1 - x0, y1 - y0
        L2 = vx * vx + vy * vy
        t = 0.0 if L2 <= 0.0 else max(0.0, min(1.0, ((px - x0) * vx + (py - y0) * vy) / L2))
        best = min(best, math.hypot(px - (x0 + t * vx), py - (y0 + t * vy)))
    return best


def _join_ends(lines, ends, owner, area, inv, z, inside, set_face, dx, jd, xll, ytop):
    """channel_dem thalweg: a line end whose cell touches a cell of another line only at a
    corner (no channel cell beside both) is joined through the side cell with the lower DEM
    bed, when the end lies within jd of the other line. The side cell takes the end's width
    (half a cell of channel, as a corner step), the lower of the two inverts and the channel
    faces to both. Returns the number of joins."""
    if jd <= 0.0:
        return 0
    n = 0
    for li, (r, c), p, we in ends:
        for dr, dc in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
            q = (r + dr, c + dc)
            others = owner.get(q, set()) - {li}
            if not others or not inside(*q):
                continue
            s1, s2 = (r, q[1]), (q[0], c)
            if area[s1] > 0.0 or area[s2] > 0.0:
                continue                                 # already joined through a side cell
            if min(_seg_dist(p, lines[o].xy) for o in others) > jd:
                continue
            ok = [s for s in (s1, s2) if inside(*s)]
            if not ok:
                continue
            if len(ok) == 2 and z[ok[0]] != z[ok[1]]:
                s = min(ok, key=lambda t: z[t])
            else:
                def dist(t):
                    return math.hypot(xll + (t[1] + 0.5) * dx - p[0],
                                      ytop - (t[0] + 0.5) * dx - p[1])
                s = min(ok, key=dist)
            area[s] += we * 0.5 * dx
            inv[s] = min(inv[s], inv[r, c], inv[q])
            owner.setdefault(s, set()).add(li)
            set_face(r, c, s[0], s[1], we / dx)
            set_face(s[0], s[1], q[0], q[1], we / dx)
            n += 1
    return n


def inverts(z, ch):
    """The deck's bed with each channel cell at its invert (mode mean: z - D (1 - w); thalweg:
    min(z, the line's invert in the cell))."""
    if ch.mode == "invert":
        return np.array(z, np.float64)
    if ch.mode == "thalweg":
        z = np.asarray(z, np.float64)
        return np.where(ch.w > 0.0, np.minimum(z, ch.bed), z)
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
    if mode == "thalweg":
        ch = place(lines, grid.nx, grid.ny, grid.dx, grid.xll, grid.yll + grid.ny * grid.dx,
                   valid=valid, mode=mode, z=z, join=num("channel_join"))
    else:
        ch = place(lines, grid.nx, grid.ny, grid.dx, grid.xll, grid.yll + grid.ny * grid.dx,
                   valid=valid, mode=mode)
    return ch, inverts(z, ch)
