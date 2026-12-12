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


def takes(exe):
    """Whether this flood engine takes Boann breaklines."""
    return bool(exe) and (lfmod.is_gpu(exe) or lfmod.is_gpu_fv(exe) or lfmod.is_gpu_fvq(exe)
                          or lfmod.is_gpu_accq(exe) or lfmod.is_gpu_dg2(exe))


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


def densify(xy, step):
    """Points every `step` along a polyline, its vertices kept."""
    xy = np.asarray(xy, float)
    pts = [xy[0]]
    for a, b in zip(xy[:-1], xy[1:]):
        n = max(1, int(math.ceil(float(np.hypot(*(b - a))) / step)))
        for k in range(1, n + 1):
            pts.append(a + (b - a) * (k / n))
    return np.asarray(pts)


def crest_line(xy, src, width_m=WIDTH_DEFAULT_M, chunk=200):
    """(m, 3) points along the line with the crest in metres, or None when no point is on the
    crest raster. Gaps are filled along the line from the points either side."""
    step = max(MIN_STEP_M, src.cell_m)
    p = densify(xy, step)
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


def build(lines, src, width_m=WIDTH_DEFAULT_M, log=None):
    """[(name, (m, 3) array)] for the lines ([(name, (n, 2) xy)] in the model CRS) with a crest
    from `src` (CrestSource); lines off the raster are left out (counted in the log)."""
    out, missed = [], 0
    for name, xy in lines:
        xy = np.asarray(xy, float)
        if len(xy) < 2:
            continue
        c = crest_line(xy, src, width_m)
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


def write(path, lines, x0, y0):
    """The deck's breakline file: GeoJSON LineStrings in the deck's local coordinates (the
    model grid's lower-left corner at 0, 0), crest in metres as each vertex's z."""
    feats = []
    for name, c in lines:
        feats.append({"type": "Feature", "properties": {"name": str(name)},
                      "geometry": {"type": "LineString",
                                   "coordinates": [[round(float(x - x0), 3), round(float(y - y0), 3),
                                                    round(float(z), 3)] for x, y, z in c]}})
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


def on_grid(lines, box, margin=0.0):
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
    return [(n, c) for n, c in lines if len(c) >= 2 and _meets(c, b)]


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

def _cut_targets(dem, notches):
    """Notch invert on each cell the notches would cut, +inf elsewhere. `dem` is the grid
    before the cut (the one Notch.apply reads)."""
    z = dem.masked()
    target = np.full(z.shape, np.inf)
    for n in notches or []:
        got = n.opening(dem, z)
        if got is None:
            continue
        (r0, r1, c0, c1), corridor, tgt = got
        sub = target[r0:r1, c0:c1]
        m = corridor & np.isfinite(tgt)
        sub[m] = np.minimum(sub[m], tgt[m])
        target[r0:r1, c0:c1] = sub
    return target


def _ensure_step(c, step):
    """Points every `step` along a crest polyline, z interpolated. A line whose segments are
    already that short is returned unchanged (a 0.5 m crest line is not coarsened)."""
    c = np.asarray(c, float)
    if len(c) < 2 or c.shape[1] < 3:
        return c
    seg = np.hypot(np.diff(c[:, 0]), np.diff(c[:, 1]))
    if float(seg.max()) <= step * 1.01:
        return c
    pts = [c[0]]
    for a, b, L in zip(c[:-1], c[1:], seg):
        n = max(1, int(math.ceil(float(L) / step))) if L > 0.0 else 1
        for k in range(1, n + 1):
            pts.append(a + (b - a) * (k / float(n)))
    return np.asarray(pts, float)


def _vertex_targets(c, dem, target):
    """The lowest notch invert of the cut cells a vertex sits on (within half a cell diagonal
    of a cut-cell centre, so a vertex on the shared edge of a cut cell counts), else +inf."""
    dx = float(dem.dx)
    jj, ii = np.nonzero(np.isfinite(target) & (target < np.inf))
    out = np.full(len(c), np.inf)
    if len(jj) == 0 or len(c) == 0:
        return out
    cx = dem.x0 + (ii.astype(float) + 0.5) * dx
    cy = dem.y0 - (jj.astype(float) + 0.5) * dx
    cz = target[jj, ii]
    reach2 = (0.5 * math.sqrt(2.0) * dx + 1e-3) ** 2
    xy = np.asarray(c[:, :2], float)
    for a in range(0, len(xy), 4096):
        p = xy[a:a + 4096]
        d2 = (p[:, None, 0] - cx[None, :]) ** 2 + (p[:, None, 1] - cy[None, :]) ** 2
        vals = np.where(d2 <= reach2, cz[None, :], np.inf)
        out[a:a + 4096] = vals.min(axis=1)
    return out


def open_for_cuts(lines, dem_before, notches):
    """(lines, n_lowered). Crest points that sit on a fallback-notch cut are lowered to the
    notch invert; every other point is unchanged.

    A line that does not cross a cut is returned with its own vertices (not densified), so a
    run whose culverts all placed as links writes the same breakline file as before. A sparse
    line that does cross is densified to half a cell first: two vertices outside the notch
    would otherwise interpolate the uncut crest straight across the opening. The input list
    is not modified."""
    if not lines or not notches:
        return lines, 0
    target = _cut_targets(dem_before, notches)
    if not np.any(np.isfinite(target) & (target < np.inf)):
        return lines, 0
    step = max(0.5 * float(dem_before.dx), 0.5)
    out, n_low = [], 0
    for name, c in lines:
        c = np.asarray(c, float)
        if c.ndim != 2 or c.shape[1] < 3 or len(c) < 2:
            out.append((name, np.array(c, dtype=float, copy=True)))
            continue
        sampled = _ensure_step(c, step)
        tv = _vertex_targets(sampled, dem_before, target)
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
    """Breaklines that still stand more than `tol` metres above a fallback-notch invert where
    they cross the cut. One dict per line: name, the worst point, crest_m, invert_m, above_m,
    points. Empty when the crest has been lowered to the invert (open_for_cuts) or the line
    misses the cut. Boann would keep that face, and sub-grid FV would raise every sub-edge
    sill of it back to the crest, so the DEM notch passes no water."""
    if not lines or not notches:
        return []
    target = _cut_targets(dem_before, notches)
    if not np.any(np.isfinite(target) & (target < np.inf)):
        return []
    step = max(0.5 * float(dem_before.dx), 0.5)
    seals = []
    for name, c in lines:
        c = np.asarray(c, float)
        if c.ndim != 2 or c.shape[1] < 3 or len(c) < 2:
            continue
        sampled = _ensure_step(c, step)
        tv = _vertex_targets(sampled, dem_before, target)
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
