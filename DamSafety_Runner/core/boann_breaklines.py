"""3.153.0: road, rail and levee breaklines for Boann (Boann's `breaklinefile`, quadtree design
phase Q1, Boann 11.1.0).

A model cell holds the mean ground under it, so a road or rail fill narrower than the cell is
averaged away and a flood sheets across it on a flat plain. Boann can put the fill's crest on
the cell EDGES the line runs along (water crosses that edge only above the crest); this module
hands it the lines.

The user gives the lines (a GeoJSON line layer: road / rail centrelines, levee tops), and the
Runner takes each line's crest from a terrain finer than the model: `breakline_dem` (a 1 m lidar
GeoTIFF / VRT, any CRS GDAL reads, its elevation unit as for the DEM), else the run's own terrain
source. Along each line, every `step` (the crest raster's cell, at least 0.5 m), the crest is the
highest ground across a transect at right angles to the line (`width_m`, default 8 m), so a
centreline drawn a little off the top still finds it. The lines go to the deck in its local
coordinates with that crest as the z of every vertex; Boann snaps them to cell edges and keeps
an edge only where its crest stands above both cells.

Engines that take them: Boann ACC (`gpu`), FV1 (`gpu-fv1`), DG2 (`gpu-dg2`, Boann 14.5.0) and
both quadtree engines (`gpu-fvq`, `gpu-accq`; breakline edges kept fine there). Any other engine
runs without them and the run report says so. Off (no lines) every result is unchanged."""
import json
import math

import numpy as np

from . import lisflood as lfmod

WIDTH_DEFAULT_M = 8.0
MIN_STEP_M = 0.5
# How often a long crest sample / deck write polls Cancel. Absaraka's 1 m VRT is 6.45 M
# crest points; without this, QGIS Cancel sat 50-80 s after "Run 1 with Boann".
_CANCEL_EVERY = 8


def _raise_if_cancelled(cancel):
    """Raise lisflood.Cancelled when cancel() is true."""
    if cancel is not None and cancel():
        raise lfmod.Cancelled("cancelled")


def takes(exe):
    """Whether this flood engine takes Boann breaklines (FV2 since Boann 14.10.0, sub-grid FV
    since 14.11.0)."""
    return bool(exe) and (lfmod.is_gpu(exe) or lfmod.is_gpu_fv(exe) or lfmod.is_gpu_fvq(exe)
                          or lfmod.is_gpu_accq(exe) or lfmod.is_gpu_dg2(exe)
                          or lfmod.is_gpu_fv2(exe) or lfmod.is_gpu_subfv(exe))


class CrestSource:
    """A crest raster read through GDAL in windows, with the transformation from the model CRS
    to the raster's CRS and the factor to metres."""

    def __init__(self, path, work_wkt=None, z_to_m=1.0):
        from osgeo import gdal, osr
        self.path = path
        try:
            self.ds = gdal.Open(str(path).split("|", 1)[0])
        except RuntimeError:
            self.ds = None
        if self.ds is None:
            raise ValueError("cannot open the breakline crest raster {}".format(path))
        self.band = self.ds.GetRasterBand(1)
        self.nd = self.band.GetNoDataValue()
        self.gt = self.ds.GetGeoTransform()
        if abs(self.gt[2]) > 0 or abs(self.gt[4]) > 0:
            raise ValueError("{}: a rotated raster is not supported".format(path))
        self.nx, self.ny = self.ds.RasterXSize, self.ds.RasterYSize
        self.z_to_m = float(z_to_m)
        self.ct = None
        rwkt = self.ds.GetProjection()
        unit = 1.0
        if rwkt:
            r = osr.SpatialReference()
            r.ImportFromWkt(rwkt)
            unit = r.GetLinearUnits() or 1.0
            if work_wkt:
                w = osr.SpatialReference()
                w.ImportFromWkt(work_wkt)
                for s in (r, w):
                    if hasattr(s, "SetAxisMappingStrategy"):
                        s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                if not r.IsSame(w):
                    self.ct = osr.CoordinateTransformation(w, r)
        self.cell_m = abs(self.gt[1]) * unit

    def to_raster(self, xy):
        if self.ct is None or not len(xy):
            return np.asarray(xy, float)
        p = self.ct.TransformPoints([tuple(map(float, q)) for q in xy])
        return np.asarray([[a[0], a[1]] for a in p], float)

    def window_max(self, pts):
        """(n, k, 2) points in the model CRS -> (n,) highest ground in metres over each row's k
        points (NaN where none is on the raster)."""
        n, k = pts.shape[:2]
        q = self.to_raster(pts.reshape(-1, 2))
        col = (q[:, 0] - self.gt[0]) / self.gt[1]
        row = (q[:, 1] - self.gt[3]) / self.gt[5]
        out = np.full(n * k, np.nan)
        c0 = max(int(math.floor(np.nanmin(col))) - 1, 0)
        r0 = max(int(math.floor(np.nanmin(row))) - 1, 0)
        c1 = min(int(math.ceil(np.nanmax(col))) + 2, self.nx)
        r1 = min(int(math.ceil(np.nanmax(row))) + 2, self.ny)
        if c1 > c0 and r1 > r0:
            a = self.band.ReadAsArray(c0, r0, c1 - c0, r1 - r0)
            if a is not None:
                a = a.astype(float)
                if self.nd is not None:
                    a[a == self.nd] = np.nan
                a[~np.isfinite(a)] = np.nan
                ci = np.floor(col).astype(np.int64) - c0
                ri = np.floor(row).astype(np.int64) - r0
                ok = (ci >= 0) & (ri >= 0) & (ci < c1 - c0) & (ri < r1 - r0)
                out[ok] = a[ri[ok], ci[ok]] * self.z_to_m
        out = out.reshape(n, k)
        with np.errstate(all="ignore"):
            m = np.nanmax(np.where(np.isfinite(out), out, -np.inf), axis=1)
        m[~np.isfinite(m)] = np.nan
        return m


def densify(xy, step, cancel=None):
    """Points every `step` along a polyline, its vertices kept."""
    xy = np.asarray(xy, float)
    pts = [xy[0]]
    for i, (a, b) in enumerate(zip(xy[:-1], xy[1:])):
        if i % 256 == 0:
            _raise_if_cancelled(cancel)
        n = max(1, int(math.ceil(float(np.hypot(*(b - a))) / step)))
        for k in range(1, n + 1):
            pts.append(a + (b - a) * (k / n))
    return np.asarray(pts)


def crest_line(xy, src, width_m=WIDTH_DEFAULT_M, chunk=200, cancel=None):
    """(m, 3) points along the line with the crest in metres, or None when no point is on the
    crest raster. Gaps are filled along the line from the points either side."""
    step = max(MIN_STEP_M, src.cell_m)
    p = densify(xy, step, cancel=cancel)
    if len(p) < 2:
        return None
    t = np.gradient(p, axis=0)
    ln = np.hypot(t[:, 0], t[:, 1])
    ln[ln == 0.0] = 1.0
    nrm = np.column_stack([-t[:, 1] / ln, t[:, 0] / ln])
    half = 0.5 * max(float(width_m), 0.0)
    k = max(1, int(math.ceil(half / (0.5 * step)))) if half > 0 else 0
    offs = np.linspace(-half, half, 2 * k + 1) if k else np.zeros(1)
    z = np.full(len(p), np.nan)
    for a in range(0, len(p), chunk):
        _raise_if_cancelled(cancel)
        s = slice(a, min(len(p), a + chunk))
        q = p[s, None, :] + offs[None, :, None] * nrm[s, None, :]
        z[s] = src.window_max(q)
    ok = np.isfinite(z)
    if ok.sum() < 2:
        return None
    if not ok.all():
        i = np.arange(len(z))
        z = np.interp(i, i[ok], z[ok])
    return np.column_stack([p, z])


def build(lines, src, width_m=WIDTH_DEFAULT_M, log=None, cancel=None):
    """[(name, (m, 3) array)] for the lines ([(name, (n, 2) xy)] in the model CRS) with a crest
    from `src` (CrestSource); lines off the raster are left out (counted in the log)."""
    out, missed = [], 0
    for i, (name, xy) in enumerate(lines):
        if i % _CANCEL_EVERY == 0:
            _raise_if_cancelled(cancel)
        xy = np.asarray(xy, float)
        if len(xy) < 2:
            continue
        c = crest_line(xy, src, width_m, cancel=cancel)
        if c is None:
            missed += 1
            continue
        out.append((name, c))
    if log is not None:
        n = sum(len(c) for _n, c in out)
        log("Boann breaklines: {} line(s), {:.1f} km, crest from {} ({:.2f} m cells, {:.0f} m "
            "transect){}".format(len(out), sum(float(np.hypot(*np.diff(c[:, :2], axis=0).T).sum())
                                                for _n, c in out) / 1000.0,
                                 src.path, src.cell_m, width_m,
                                 "; {} line(s) off that raster left out".format(missed)
                                 if missed else "") + " ({} crest points)".format(n))
    return out


def write(path, lines, x0, y0, cancel=None):
    """The deck's breakline file: GeoJSON LineStrings in the deck's local coordinates (the
    model grid's lower-left corner at 0, 0), crest in metres as each vertex's z."""
    feats = []
    for i, (name, c) in enumerate(lines):
        if i % _CANCEL_EVERY == 0:
            _raise_if_cancelled(cancel)
        feats.append({"type": "Feature", "properties": {"name": str(name)},
                      "geometry": {"type": "LineString",
                                   "coordinates": [[round(float(x - x0), 3), round(float(y - y0), 3),
                                                    round(float(z), 3)] for x, y, z in c]}})
    _raise_if_cancelled(cancel)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f)
    return path


def _meets(xy, box):
    """Whether the polyline xy ((m, 2+) x y ...) meets the rectangle box = (x0, y0, x1, y1),
    border included: a segment crossing or touching it (Liang-Barsky clipping of every segment,
    as Boann's breakline._touches does)."""
    p = np.asarray(xy, float)[:, :2]
    if len(p) < 2:
        return False
    x0, y0, x1, y1 = box
    a, d = p[:-1], p[1:] - p[:-1]
    lo, hi = np.zeros(len(a)), np.ones(len(a))
    ok = np.ones(len(a), bool)
    for dk, qk in ((-d[:, 0], a[:, 0] - x0), (d[:, 0], x1 - a[:, 0]),
                   (-d[:, 1], a[:, 1] - y0), (d[:, 1], y1 - a[:, 1])):
        par = dk == 0.0
        ok &= ~(par & (qk < 0.0))
        with np.errstate(divide="ignore", invalid="ignore"):
            r = np.where(par, 0.0, qk / np.where(par, 1.0, dk))
        lo = np.where(~par & (dk < 0.0), np.maximum(lo, r), lo)
        hi = np.where(~par & (dk > 0.0), np.minimum(hi, r), hi)
    return bool((ok & (lo <= hi)).any())


def on_grid(lines, box, margin=0.0, cancel=None):
    """3.154.0: the lines that meet the model grid of a pass (box = (x0, y0, x1, y1) in the model
    CRS, border included, widened by margin on every side), in their order: the lines Boann's
    own test (breakline._touches) counts as on the grid. A line of fewer than two vertices gives
    no face and Boann skips it, so it is left out too. A line that misses the grid gives Boann
    no crest face; since Boann 14.1.0 a deck none of whose lines meets the grid stops when one
    lies far off it (as a file in another CRS, which these lines, built in the model CRS, are
    not) and warns when all lie near it. The first pass's grid is small, so lines the layer
    keeps around the dam can miss it; lisflood.breaklines_on_grid leaves them out of that
    pass's deck."""
    b = (box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin)
    out = []
    for i, (n, c) in enumerate(lines):
        if i % _CANCEL_EVERY == 0:
            _raise_if_cancelled(cancel)
        if len(c) >= 2 and _meets(c, b):
            out.append((n, c))
    return out


def key(lines):
    """A short stable summary for the checkpoint key and the run report."""
    if not lines:
        return None
    pts = sum(len(c) for _n, c in lines)
    zs = float(sum(float(np.sum(c[:, 2])) for _n, c in lines))
    xs = float(sum(float(np.sum(c[:, 0]) + np.sum(c[:, 1])) for _n, c in lines))
    return {"lines": len(lines), "points": int(pts), "z_sum": round(zs, 1), "xy_sum": round(xs, 0)}


# --- 3.160.0: a fallback culvert cut must open the breakline that crosses it ---------------
# The crest is sampled from the uncut terrain. Boann keeps a face whose crest stands above both
# cells, and on sub-grid FV raises every sub-edge sill of that face to the crest. A notch that
# has already lowered the DEM is sealed again: the water ponds at the road crest. Lowering the
# crest points that sit on the notch to the notch invert drops that face (the crest is no longer
# above the cut cells) and leaves the sub-edge sills at the cut bed.

def _final_bed(dem, notches):
    """(bed, lowered) after the notches are cut in order, the same sequence Edits.apply uses.

    A later notch with no invert of its own reads the ground the earlier notches already
    lowered. Computing every notch on the uncut grid leaves the crest at that higher invert
    over a deeper cut, and Boann keeps the face."""
    z0 = dem.masked()
    z = z0.copy()
    init = np.zeros_like(z)
    for n in notches or []:
        n.apply(dem, z, init)
    lowered = np.isfinite(z0) & np.isfinite(z) & (z < z0 - 1e-6)
    return z, lowered


def _ensure_step(c, step):
    """Points every `step` along a crest polyline, z interpolated. A line whose segments are
    already that short is returned unchanged (a 0.5 m crest line is not coarsened)."""
    c = np.asarray(c, float)
    if len(c) < 2 or c.shape[1] < 3:
        return c
    seg = np.hypot(np.diff(c[:, 0]), np.diff(c[:, 1]))
    if len(seg) == 0 or float(seg.max()) <= step * 1.01:
        return c
    pts = [c[0]]
    for a, b, L in zip(c[:-1], c[1:], seg):
        n = max(1, int(math.ceil(float(L) / step))) if L > 0.0 else 1
        for k in range(1, n + 1):
            pts.append(a + (b - a) * (k / float(n)))
    return np.asarray(pts, float)


def _snap_edges(xy, dem, lowered, bed):
    """The line's Boann faces: (axis, row, col, x_mid, y_mid, open, bed_m).

    A face opens when the notch lowered at least one of its cells and the other cell is
    already at or below that cut. The channel beside a road is often below the invert, so
    the notch never changes it; requiring both cells to have been lowered left the crest
    on the face between the cut road and that channel, and Boann held the crest above both
    beds. A neighbour that still stands above the cut (the next road cell) does not open:
    its bed is the embankment the crest is there to hold. `bed_m` is the higher of the two
    final beds, which does not stand above either cell, so the face is dropped."""
    from .metalflood import breakline as bl
    edges = bl.snap(np.asarray(xy, float), dem.nx, dem.ny, float(dem.dx), dem.x0, dem.y0)
    out = []
    for ax, r, c, xm, ym in edges:
        if ax == 0:
            pair = ((r, c - 1), (r, c))
        else:
            pair = ((r - 1, c), (r, c))
        beds, cut = [], []
        on_grid = True
        for rr, cc in pair:
            if not (0 <= rr < dem.ny and 0 <= cc < dem.nx) or not np.isfinite(bed[rr, cc]):
                on_grid = False
                break
            beds.append(float(bed[rr, cc]))
            if lowered[rr, cc]:
                cut.append(float(bed[rr, cc]))
        # a standing road is well above the cut; a channel already at the invert is not
        open_face = on_grid and bool(cut) and all(b <= max(cut) + 1e-4 for b in beds)
        out.append((ax, r, c, float(xm), float(ym), open_face,
                    max(beds) if open_face else np.inf))
    return out


def _sample_beds(samples, dem, lowered, bed):
    """The cut bed a crest sample may take, else +inf.

    A sample is lowered only when the Boann face it falls on (the snapped edge it is nearest,
    the same rule as breakline.place) was opened by the notch, and the sample sits more than a
    quarter cell inside that face. Boann then densifies at dx/4 and keeps the lowest sample on
    a face: a low sample on the boundary is interpolated onto the next road face and drops it.
    The quarter-cell rim stays at the road crest, so that interpolation never reaches an uncut
    face, and the middle of the cut face is still the notch bed, which drops the opening."""
    xy = np.asarray(samples[:, :2], float)
    out = np.full(len(xy), np.inf)
    if len(xy) == 0:
        return out
    edges = _snap_edges(xy, dem, lowered, bed)
    if not edges:
        return out
    em = np.array([(e[3], e[4]) for e in edges], float)
    is_open = np.array([e[5] for e in edges], bool)
    beds = np.array([e[6] for e in edges], float)
    if not is_open.any():
        return out
    margin = 0.25 * float(dem.dx)
    for a in range(0, len(xy), 4096):
        p = xy[a:a + 4096]
        d = np.hypot(p[:, None, 0] - em[None, :, 0], p[:, None, 1] - em[None, :, 1])
        near = np.argmin(d, axis=1)
        d_near = d[np.arange(len(p)), near]
        d_closed = np.min(np.where(is_open[None, :], np.inf, d), axis=1)
        # half the gap to the nearest closed face is how far inside the open face this point is
        inside = np.where(np.isfinite(d_closed), 0.5 * (d_closed - d_near), np.inf)
        take = is_open[near] & (inside > margin)
        sl = out[a:a + 4096]
        sl[take] = beds[near[take]]
        out[a:a + 4096] = sl
    return out


def open_for_cuts(lines, dem_before, notches, cancel=None):
    """(lines, n_lowered). Crest samples on a face the notch opened are lowered to the higher
    of that face's final beds. A neighbour already at or below the cut counts as open; a
    neighbour that still stands above the cut keeps the road crest. Samples on any other face,
    and the quarter-cell rim of an opened face, keep the road crest.

    Notches are applied in order, so a later notch that takes its invert from ground an earlier
    notch already lowered opens at that deeper bed. A line that crosses no opened face is
    returned with its own vertices. A sparse line that does is densified to an eighth of a cell
    first, so the uncut crest is not interpolated across the opening or onto the next road
    face. The input list is not modified."""
    if not lines or not notches:
        return lines, 0
    bed, lowered = _final_bed(dem_before, notches)
    if not lowered.any():
        return lines, 0
    step = max(0.125 * float(dem_before.dx), 0.5)
    out, n_low = [], 0
    for i, (name, c) in enumerate(lines):
        if i % _CANCEL_EVERY == 0:
            _raise_if_cancelled(cancel)
        c = np.asarray(c, float)
        if c.ndim != 2 or c.shape[1] < 3 or len(c) < 2:
            out.append((name, np.array(c, dtype=float, copy=True)))
            continue
        sampled = _ensure_step(c, step)
        tv = _sample_beds(sampled, dem_before, lowered, bed)
        m = np.isfinite(tv) & (tv < sampled[:, 2] - 1e-9)
        if not m.any():
            out.append((name, np.array(c, dtype=float, copy=True)))
            continue
        sampled = np.array(sampled, dtype=float, copy=True)
        n_low += int(m.sum())
        sampled[m, 2] = tv[m]
        out.append((name, sampled))
    return out, n_low


def crest_seals(lines, dem_before, notches, tol=0.05):
    """Breaklines that still stand more than `tol` metres above the final notch bed on a face
    the notch opened (a cell it lowered, and a neighbour already at or below that cut). One
    dict per line. Empty once open_for_cuts has lowered those samples. Samples kept at the
    road crest on purpose (a face against a cell that still stands above the cut, the rim of
    the opening) are not counted: they are what holds the road beside the culvert."""
    if not lines or not notches:
        return []
    bed, lowered = _final_bed(dem_before, notches)
    if not lowered.any():
        return []
    step = max(0.125 * float(dem_before.dx), 0.5)
    seals = []
    for name, c in lines:
        c = np.asarray(c, float)
        if c.ndim != 2 or c.shape[1] < 3 or len(c) < 2:
            continue
        sampled = _ensure_step(c, step)
        tv = _sample_beds(sampled, dem_before, lowered, bed)
        above = np.isfinite(tv) & (sampled[:, 2] > tv + float(tol))
        if not above.any():
            continue
        k = int(np.argmax(np.where(above, sampled[:, 2] - tv, -np.inf)))
        seals.append({
            "name": str(name),
            "x": round(float(sampled[k, 0]), 2),
            "y": round(float(sampled[k, 1]), 2),
            "crest_m": round(float(sampled[k, 2]), 3),
            "invert_m": round(float(tv[k]), 3),
            "above_m": round(float(sampled[k, 2] - tv[k]), 3),
            "points": int(above.sum()),
        })
    seals.sort(key=lambda e: e["above_m"], reverse=True)
    return seals


# --- 3.180.0: road / rail crest bridged across the bare-earth cut at a culvert link --------
# A 1 m bare-earth (lidar) crest raster shows the channel cut through a road or rail fill
# where a culvert carries it under the fill. The crest sampled across the line (crest_line)
# then drops to the ditch floor there, and Boann, which keeps the lowest crest on a face,
# leaves that face open. On Absaraka ND00199 (road 26 over NBI 9122221) that left a 10 m gap
# at 945 ft where the road crown is 950-951 ft: the gap carried most of the crossing, drowned
# the culvert link and held the upstream pool about 1 ft low. Where a culvert is modelled as a
# link the fill stands and the flow under it goes through the link, so the crest is carried
# across the cut from the road crown either side of it. Only a culvert link does this: a low
# with no culvert (a ford, a swale) is the road, a culvert cut into the DEM as a fallback must
# stay open (open_for_cuts), and a bridge or a notch is an opening.

CULVERT_DIP_MIN_M = 0.15        # a dip shallower than this (0.5 ft) is left as sampled
CULVERT_SEARCH_MIN_M = 30.0     # how far either side of the crossing a shoulder is looked for
CULVERT_SEARCH_WIDTHS = 3.0     # ... or this many culvert widths (span x barrels), if more
CULVERT_NEAR_M = 10.0           # a culvert that ends this close to the line still crosses it
CULVERT_CROSS_COS = 0.5         # ... when it meets the line at 60 degrees or more
CULVERT_BOTTOM_M = 10.0         # the dip bottom is looked for this close to the crossing
BRIDGE_CLEAR_M = 5.0            # a bridge this close to the dip keeps it open
CUT_SLOPE_MIN = 0.10            # a bank climbs at least this much per metre of crest ...
CUT_SLOPE_M = 2.0              # ... measured over this much crest beyond a point, and a step
_CUT_STEP_M = 0.25              # the line is resampled this finely before the dip is found


def _stations(c):
    return np.r_[0.0, np.cumsum(np.hypot(np.diff(c[:, 0]), np.diff(c[:, 1])))]


def _resample(c, step):
    """(points, stations) about every `step` along a crest polyline, z linear, vertices kept."""
    s = _stations(c)
    pts, ss = [c[0]], [0.0]
    for i in range(len(c) - 1):
        L = s[i + 1] - s[i]
        n = max(1, int(math.ceil(L / step))) if L > 0 else 1
        for k in range(1, n + 1):
            f = k / n
            pts.append(c[i] + (c[i + 1] - c[i]) * f)
            ss.append(s[i] + L * f)
    pts, ss = np.asarray(pts, float), np.asarray(ss, float)
    # A line joined from two centrelines repeats their shared vertex, and crest_line takes each
    # copy's sampling swath from its own neighbours (np.gradient), so two copies of one point can
    # carry different crests. Both take the lower, which is the one Boann keeps on that face;
    # without it the pair took whichever came second, losing the lower crest at that point.
    for i in np.nonzero(np.diff(ss) <= 0.0)[0]:
        pts[i:i + 2, 2] = pts[i:i + 2, 2].min()
    return pts, ss


def _pt_seg_dist(pts, a, b):
    """(distances, fractions) from points pts (n, 2) to segment a-b."""
    pts = np.atleast_2d(np.asarray(pts, float))
    d = b - a
    L2 = float(d @ d)
    if L2 <= 0.0:
        f = np.zeros(len(pts))
    else:
        f = np.clip(((pts - a) @ d) / L2, 0.0, 1.0)
    q = a + f[:, None] * d
    return np.hypot(pts[:, 0] - q[:, 0], pts[:, 1] - q[:, 1]), f


def _cross_params(p, q, a, b):
    """For segments p->q ((n, 2) each): fraction along each where it crosses segment a-b,
    NaN where it does not."""
    r, s = q - p, b - a
    den = r[:, 0] * s[1] - r[:, 1] * s[0]
    w = a - p
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (w[:, 0] * s[1] - w[:, 1] * s[0]) / den
        u = (w[:, 0] * r[:, 1] - w[:, 1] * r[:, 0]) / den
    ok = ((np.abs(den) >= 1e-12) & (t >= -1e-9) & (t <= 1.0 + 1e-9)
          & (u >= -1e-9) & (u <= 1.0 + 1e-9))
    return np.where(ok, np.clip(t, 0.0, 1.0), np.nan)


def _seg_dist(a, b, p, q):
    if np.isfinite(_cross_params(np.array([a]), np.array([b]), p, q)[0]):
        return 0.0
    return float(min(_pt_seg_dist([a], p, q)[0][0], _pt_seg_dist([b], p, q)[0][0],
                     _pt_seg_dist([p], a, b)[0][0], _pt_seg_dist([q], a, b)[0][0]))


def _crossings(c, s, a, b, near=CULVERT_NEAR_M):
    """Stations along the crest line c where the segment a-b crosses it. A segment that ends
    within `near` of the line without meeting it (a barrel drawn from bank to bank that stops
    short of the centreline) counts when it runs across the line, not along it."""
    p = c[:, :2]
    P, Q = p[:-1], p[1:]
    if len(P) == 0:
        return []
    t = _cross_params(P, Q, a, b)
    hit = np.nonzero(np.isfinite(t))[0]
    if len(hit):
        return [float(s[i] + t[i] * (s[i + 1] - s[i])) for i in hit]
    if near <= 0.0:
        return []
    # quick reject on bounding boxes
    lo = np.minimum(a, b) - near
    hi = np.maximum(a, b) + near
    if (p[:, 0].max() < lo[0] or p[:, 0].min() > hi[0]
            or p[:, 1].max() < lo[1] or p[:, 1].min() > hi[1]):
        return []
    e = Q - P
    L2 = np.einsum("ij,ij->i", e, e)
    best = None                                   # (distance, station, segment index)
    for x in (a, b):
        with np.errstate(divide="ignore", invalid="ignore"):
            f = np.where(L2 > 0, np.einsum("ij,ij->i", x - P, e) / np.where(L2 > 0, L2, 1.0),
                         0.0)
        f = np.clip(f, 0.0, 1.0)
        q = P + f[:, None] * e
        d = np.hypot(x[0] - q[:, 0], x[1] - q[:, 1])
        i = int(np.argmin(d))
        if d[i] <= near and (best is None or d[i] < best[0]):
            best = (float(d[i]), float(s[i] + f[i] * (s[i + 1] - s[i])), i)
    dv, _f = _pt_seg_dist(p, a, b)
    j = int(np.argmin(dv))
    if dv[j] <= near and (best is None or dv[j] < best[0]):
        best = (float(dv[j]), float(s[j]), min(j, len(P) - 1))
    if best is None:
        return []
    v, ee = b - a, Q[best[2]] - P[best[2]]
    nv, ne = float(np.hypot(*v)), float(np.hypot(*ee))
    if nv <= 0.0 or ne <= 0.0:
        return []
    if abs(float(v @ ee)) / (nv * ne) > CULVERT_CROSS_COS:      # runs along the line
        return []
    return [best[1]]


def _crowns(z, s, k, lim, dip_min_m=CULVERT_DIP_MIN_M):
    """(li, ri, l_in, r_in): the shoulders of the cut either side of the dip bottom k, with
    whether each stands in for a shoulder the search could not find, or None where there is no
    cut around k at all.

    Each shoulder is the end of the run of crest that climbs out of the cut at a bank's own grade,
    found by following the crest out from k over the `lim` metres of the culvert's reach
    (_bank_top).

    What a real crossing looks like is why it is done this way, measured on 1 m bare-earth over
    eleven road-over-stream crossings around Swan Buffalo Detention Dam 12 (ND00199): the channel
    cut is a narrow steep notch, 8 to 14 m wide with banks of 0.5 to 0.9 (2:1 and steeper),
    sitting inside a broad gentle sag 34 to 111 m across where the road itself grades into the
    draw at 0.003 to 0.012. The notch is the cut and the sag is the road, and those two grades
    being two orders of magnitude apart is what lets CUT_SLOPE_MIN tell them apart, and why it
    sits at 0.10, between them and an order from each. At 0.05 it sat on the grade of the channel
    floor itself and of the steepest road sampled, and a natural saddle whose flanks rise at 0.06
    with no cut in it at all was read as a 44 m cut and raised 2.1 m.

    Three earlier searches could not. A walk that read any climb as side slope took a graded
    valley crossing for one long cut and laid 8.9 m of crest over 800 m of road. Taking the ends
    of the upper convex hull edge that spans k took the sag instead of the notch, because a sag is
    concave the whole way, so the edge ran to the ends of the window: 58 m of road laid level at a
    notch 10 m wide, and two of the eleven crossings bridged that have no notch at all. Walking
    the hull out from k and stopping at a vertex, rather than taking the edge, fixed those, and
    then missed the shoulder altogether whenever something inside the reach rose from k at a
    steeper average grade than the shoulder does - a dike, a levee, a rail grade, a second road
    fill - because the shoulder of a wide shallow cut is then not a vertex of the hull at all. A
    1.5 m dike 26 m from a 1 m cut raised 5.5 m of genuine road by up to 1.2 m and sealed an
    un-culverted ford between them, which is what this module exists not to do. Following the
    crest itself has no such blind spot."""
    n = len(z)
    lo = min(int(np.searchsorted(s, s[k] - lim, side="left")), k)
    hi = max(int(np.searchsorted(s, s[k] + lim, side="right")) - 1, k)
    lo, hi = max(0, lo), min(n - 1, hi)
    # A line the model domain clips inside the cut has no shoulder on that side, so the end stands
    # in for it and the caller's end-of-line test decides what to do with it. The end stands in
    # whenever the window ran to it and no bank was found between, not only where the dip bottom
    # is itself that end: one sample of fall along the channel floor moves the bottom off the end,
    # and the crossing was then abandoned outright. On the real 30th St SE crest, clipped anywhere
    # on its 13 m floor but exactly at the thalweg, that left 1.43 m of face open.
    li = _bank_top(z, s, range(k, lo - 1, -1), -1, dip_min_m) if k > lo else None
    ri = _bank_top(z, s, range(k, hi + 1), 1, dip_min_m) if k < hi else None
    # No shoulder that side. If the window ran to an end of the line, the model domain clipped
    # the line inside the cut - on the channel floor or part way up a bank - so that end stands
    # in for the crown and the caller bridges against the crown on the far side. Whether an end
    # is inside the cut is known here and nowhere else: read back from the crest it cannot be
    # told from a line that ends at a real shoulder, nor from one clipped high on a bank, which
    # stands above the crown across the culvert. If instead the window edge is a crest still
    # falling at the reach, there is no cut to bridge on that side at all.
    # A crown that stands in the bottom half of the cut is not a crown: a crossing's two shoulders
    # are the same road, so a side that stopped that far down stopped on a step inside the cut -
    # outlet scour, a bed nick, a riprap apron edge - where the crest just beyond runs flat along
    # the channel floor exactly as it runs flat along the road beyond a real shoulder. Walk that
    # side on from where it stopped, and keep what it finds only if it is higher and still no
    # higher than the crown across the culvert.
    #
    # Both halves of that test are needed, and each was learnt the hard way. Without the cap, the
    # walk takes a dike, a levee or a rail grade beyond the road; the far crown is road, so capping
    # there is what holds the crest to the road. Without the depth test, the walk runs at a crown
    # that is the real shoulder of a road genuinely lower on that side: with the road 0.5 m lower
    # and a steep 0.5 m rise 2 to 3 m past its shoulder - a field approach, a driveway berm, an old
    # grade - the span grew from 19 m to 24 m and half a metre of real road was raised, which the
    # cap cannot catch because it bounds the crown against the far crown while the road being
    # raised is the near one. A shoulder sits at the top of its bank, so requiring the low crown to
    # be in the bottom half of the cut separates the two: a 0.25 m step on a 2 m cut's floor is an
    # eighth of the way up, where that road's shoulder was three quarters. The tests pin the cap on the
    # left walk only; the right is its mirror, and writing the same geometry the other way round
    # moves the dip bottom to the far edge of a flat channel floor, which changes the answer for
    # the dilution reason documented above rather than for anything to do with the cap.
    if li is not None and ri is not None:
        lo_i, hi_i = (li, ri) if z[li] < z[ri] else (ri, li)
        zb = z[k]
        if z[lo_i] - zb > dip_min_m and (z[lo_i] - zb) * 2.0 < z[hi_i] - zb:
            if lo_i == li:
                j = _bank_top(z, s, range(li, lo - 1, -1), -1, dip_min_m) if li > lo else None
                if j is not None and z[li] < z[j] <= z[ri]:
                    li = j
            else:
                j = _bank_top(z, s, range(ri, hi + 1), 1, dip_min_m) if ri < hi else None
                if j is not None and z[ri] < z[j] <= z[li]:
                    ri = j
    l_in, r_in = li is None, ri is None
    if l_in:
        if lo != 0:
            return None
        li = 0
    if r_in:
        if hi != n - 1:
            return None
        ri = n - 1
    return li, ri, l_in, r_in


def _bank_top(z, s, chain, d, dip_min_m=CULVERT_DIP_MIN_M):
    """The index where the bank out of the dip reaches the road, following the crest along `chain`
    out from the dip bottom in direction `d`, or None where no bank climbs out of the dip on that
    side, or where the only candidate is an end of the line.

    The bank is a run of crest climbing at a bank's own grade, and the shoulder is where that run
    ends. What marks it is that the crest beyond runs on at a road's grade, and the run has to be
    a bank's: taking the highest crest in the window instead would run past the shoulder to
    whatever stands higher within the reach - a dam crest, a rail grade, a dike, or just a road
    grading away - and lay the span level at that, raising genuine road, and seal any un-culverted
    low, a ford or a swale, that sits between, against this module's rule that such a low is the
    road.

    An end of the line is never a shoulder: there is no crest beyond it to test, so a clip at a
    real shoulder and a clip part way up a bank or on the channel floor cannot be told apart from
    here. Such an end comes back as no shoulder at all and _crowns stands it in for the crown,
    which bridges the cut against the crown on the far side either way.

    Three things make the run the right one, each for a measured reason, and all three are in the
    walk below."""
    chain = list(chain)
    k = chain[0]
    a = chain[-1]
    bank = False
    for q in chain[1:-1]:
        # The bank is the run of crest climbing out of the bottom at a bank's own grade, and the
        # shoulder is where that run ends. The crest beyond it has to read as a road over BOTH the
        # next step and the next CUT_SLOPE_M. Over the step alone, a bench on the bank or one flat
        # sample of DEM noise ends the walk short of the shoulder. Over CUT_SLOPE_M alone, the
        # window straddles the shoulder on a gentle bank and the walk stops a window short of it,
        # a tenth of a metre low. Needing both, the walk carries on past a bench and past noise,
        # because the crest two metres on is still bank, and still stops at the shoulder itself.
        # The run starts where the crest starts climbing, not at the bottom: a real channel has a
        # floor, 13 m of it on 30th St SE, and the bank out of the cut begins at the edge of that
        # floor. Reading the run as starting at the bottom, a floor wider than a couple of metres
        # ended it before it began and the crossing was never bridged at all.
        if (_onward(z, s, q, d, MIN_STEP_M) < CUT_SLOPE_MIN
                and _onward(z, s, q, d, CUT_SLOPE_M) < CUT_SLOPE_MIN):
            if bank:
                ds, dz = abs(s[q] - s[k]), z[q] - z[k]
                if ds > 0.0 and dz >= dip_min_m and dz / ds >= CUT_SLOPE_MIN:
                    a = q
                    break
                # That run was not the bank but a step or a bench inside the cut: it ends under
                # dip_min_m above the bottom, so carry on out and look for the run that is the
                # bank. The height is measured from the bottom and not from where the run began,
                # so it only grows, and a run resumed over a bench is tested as one climb. The
                # floor of a real channel falls at 0.05 on 30th St SE, under CUT_SLOPE_MIN, so a
                # floor alone never starts a run.
        else:
            bank = True
    # Where the run reaches the end of the window instead, the cut is wider than the culvert's
    # reach: follow it that far and leave the rest of that face open, the safe direction to be
    # wrong in. An end of the line is never a shoulder, there being no crest beyond it to test,
    # so it comes back as no shoulder and _crowns stands it in for the crown instead.
    ds, dz = abs(s[a] - s[k]), z[a] - z[k]
    if a == 0 or a == len(z) - 1:
        return None
    # It is a shoulder only if the climb to it is a bank's own and clears the bottom: without the
    # grade a gentle sag reads as one long bank, and without the height a step on the channel
    # floor gave a crown 0.025 m above the thalweg.
    return a if ds > 0.0 and dz >= dip_min_m and dz / ds >= CUT_SLOPE_MIN else None


def _onward(z, s, i, d, reach=CUT_SLOPE_M):
    """The crest's rise per metre over the `reach` metres beyond i, going in direction `d`."""
    j = i
    while 0 <= j + d < len(z) and abs(s[j + d] - s[i]) <= reach:
        j += d
    ds = abs(s[j] - s[i])
    return (z[j] - z[i]) / ds if ds > 0.0 else 0.0


def _bridge_openings(bridges):
    """[(a, b, radius)] for each opening to keep: a line end to end, or a point with the half
    span of its opening. An inventory crossing is a point and its opening can be tens of metres
    wide, so that half span has to come through - taken as a bare point, a cut anywhere in such
    an opening but more than BRIDGE_CLEAR_M from its centre read as unbridged and the crest was
    carried over the bridge."""
    out = []
    for b in bridges or ():
        try:
            v = np.asarray(b, float).ravel()
        except (TypeError, ValueError):
            continue
        if len(v) >= 4 and np.all(np.isfinite(v[:4])):
            out.append((v[:2], v[2:4], 0.0))
        elif len(v) in (2, 3) and np.all(np.isfinite(v[:2])):
            r = float(v[2]) if len(v) == 3 and np.isfinite(v[2]) else 0.0
            out.append((v[:2], v[:2], max(r, 0.0)))
    return out


def bridge_culvert_cuts(lines, culverts, bridges=(), log=None, dip_min_m=CULVERT_DIP_MIN_M,
                       cancel=None):
    """(lines, records): carry each road / rail breakline crest across the bare-earth cut at
    every culvert link that crosses it.

    lines: [(name, (m, 3) x y crest_m)] as build() returns them, model CRS, metres.
    culverts: the culvert links of the deck: dicts with "up" and "dn" (x, y) and optional
      "span", "barrels", "name" (structures.boann_culverts specs), same CRS.
    bridges: openings that must stay open, (x, y) points or (x0, y0, x1, y1) segments of
      bridges or notches. A dip within BRIDGE_CLEAR_M of one is left as sampled.
    A dip is bridged only when it lies at a culvert crossing and its bottom is more than
    dip_min_m below the lower crown beside it. Between the two crowns the crest is raised to
    the straight line joining them, never lowered. When the line ends inside the cut, the
    crown on the other side is carried level to the end. With no culverts (or no dip at one)
    the input list is returned as it is.
    records: one dict per bridged dip (line, culvert, x, y, length_m, points_raised,
    lowest_before_m, lowest_after_m, crown_m, depth_m, end_of_line)."""
    if not lines or not culverts:
        return lines, []
    cvs = []
    for cv in culverts:
        try:
            a = np.asarray(cv["up"], float)[:2]
            b = np.asarray(cv["dn"], float)[:2]
            w = float(cv.get("span") or 0.0) * max(1, int(cv.get("barrels") or 1))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if not (np.all(np.isfinite(a)) and np.all(np.isfinite(b))):
            continue
        cvs.append((str(cv.get("name") or "culvert"), a, b, w))
    if not cvs:
        return lines, []
    brs = _bridge_openings(bridges)
    out, records = [], []
    any_changed = False
    for i, (name, c) in enumerate(lines):
        if i % _CANCEL_EVERY == 0:
            _raise_if_cancelled(cancel)
        lines_c = c
        c = np.asarray(c, float)
        if c.ndim != 2 or c.shape[1] < 3 or len(c) < 2:
            out.append((name, lines_c))
            continue
        s0 = _stations(c)
        hits = []
        for cnm, a, b, w in cvs:
            reach = max(CULVERT_SEARCH_MIN_M, CULVERT_SEARCH_WIDTHS * w)
            for sc in _crossings(c, s0, a, b):
                hits.append((sc, cnm, reach))
        if not hits:
            out.append((name, lines_c))
            continue
        p, s = _resample(c, _CUT_STEP_M)
        z0 = p[:, 2].copy()
        z = z0.copy()
        spans = []
        for sc, cnm, reach in sorted(hits, key=lambda h: h[0]):
            near = np.nonzero(np.abs(s - sc) <= min(CULVERT_BOTTOM_M, reach))[0]
            if len(near) == 0 or len(z) < 3:
                continue
            k = int(near[np.argmin(z0[near])])
            found = _crowns(z0, s, k, reach, dip_min_m)
            if found is None:
                continue
            li, ri, l_end, r_end = found
            # nothing to span: both ends of the line sit on the floor of the channel, or the
            # crowns came back a sample apart
            if ri - li < 2:
                continue
            zl, zr = float(z0[li]), float(z0[ri])
            end_in = False
            # an end the crown search stood in for a missing shoulder is inside the cut, so the
            # crown on the far side stands for both; an end that is itself a shoulder is a crown
            l_cut, r_cut = l_end, r_end
            if l_cut and r_cut:
                continue
            if l_cut:
                zl, end_in = zr, True
            if r_cut:
                zr, end_in = zl, True
            depth = min(zl, zr) - float(z0[k])
            if depth <= dip_min_m:
                continue
            # already bridged for another culvert here; two cuts either side of one crown
            # share that crown station and only touch, so the comparison is strict
            if any(li < b_ and a_ < ri for a_, b_ in spans):
                continue
            blocked = False
            for ba, bb, br in brs:
                for q in range(li, ri):
                    if _seg_dist(p[q, :2], p[q + 1, :2], ba, bb) <= BRIDGE_CLEAR_M + br:
                        blocked = True
                        break
                if blocked:
                    break
            if blocked:
                if log is not None:
                    log("Boann breaklines: {} dips at culvert {}, but a bridge or notch is "
                        "there, so that opening is kept.".format(name, cnm))
                continue
            sl, sr = float(s[li]), float(s[ri])
            tgt = zl + (zr - zl) * (s[li:ri + 1] - sl) / max(sr - sl, 1e-9)
            before = z[li:ri + 1].copy()
            new = np.maximum(before, tgt)
            raised = new > before + 1e-9
            if not raised.any():
                continue
            z[li:ri + 1] = new
            spans.append((li, ri))
            ib = li + int(np.argmin(before))
            records.append({
                "line": str(name), "culvert": cnm,
                "x": round(float(p[k, 0]), 2), "y": round(float(p[k, 1]), 2),
                "length_m": round(sr - sl, 2),
                "points_raised": int(raised.sum()),
                "lowest_before_m": round(float(before.min()), 3),
                "lowest_after_m": round(float(new[ib - li]), 3),
                "crown_m": [round(zl, 3), round(zr, 3)],
                "depth_m": round(float(depth), 3),
                "end_of_line": bool(end_in),
            })
        if not spans:
            out.append((name, lines_c))
            continue
        any_changed = True
        # original vertices take the bridged crest; fine points are added only inside a
        # bridged stretch, so the written line follows the bridge even on a sparse line
        zn = np.interp(s0, s, z)
        inside = np.zeros(len(s), bool)
        for li, ri in spans:
            inside[li:ri + 1] = True
        is_vertex = np.zeros(len(s), bool)
        is_vertex[np.searchsorted(s, s0).clip(0, len(s) - 1)] = True
        for v in s0:
            is_vertex[int(np.argmin(np.abs(s - v)))] = True
        add = inside & ~is_vertex & (np.abs(z - z0) > 1e-9)
        rows = [(float(s0[i]), float(c[i, 0]), float(c[i, 1]), float(zn[i]))
                for i in range(len(s0))]
        rows += [(float(s[i]), float(p[i, 0]), float(p[i, 1]), float(z[i]))
                 for i in np.nonzero(add)[0]]
        rows.sort(key=lambda t: t[0])
        out.append((name, np.array([r[1:] for r in rows], float)))
    if not any_changed:
        return lines, records
    if log is not None and records:
        log("Boann breaklines: carried the road / rail crest across the bare-earth cut at {} "
            "culvert crossing(s) ({} crest point(s) raised to the crown beside the cut): {}."
            .format(len(records), sum(r["points_raised"] for r in records),
                    "; ".join("{} at {} ({:.2f} -> {:.2f} m, crowns {:.2f}/{:.2f} m)".format(
                        r["line"], r["culvert"], r["lowest_before_m"], r["lowest_after_m"],
                        r["crown_m"][0], r["crown_m"][1]) for r in records[:8])
                    + ("; ..." if len(records) > 8 else "")))
    return out, records
