"""One 3DEP refill when wet cells sit on no-data. Between runs, not inside the solver.

The footprint of those cells, plus about one mile, is requested at the same cell
size and mosaicked onto the clip. A second hole is not requested again. Nothing
is requested outside the study cap, and dry no-data is left alone.
"""
import os
import time
import urllib.parse
import urllib.request

EXPORT_URL = ("https://elevation.nationalmap.gov/arcgis/rest/services/"
              "3DEPElevation/ImageServer/exportImage")
MILE = 1609.344
TARGET_EPSG = 5070                                   # fall-back when no grid CRS is given
USER_AGENT = "ND-Dam-Suite (QGIS plugins; dam safety)"
# The four TIFF leaders (classic + BigTIFF, both byte orders), copied from
# damsuite.terrain_cache._is_tiff; a GeoTIFF starts with one of these.
TIFF_MAGIC = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")
MIN_TILE_BYTES = 1000                                # anything shorter is not a real tile
RETRIES = 3                                          # transport retries; bad answers are not retried
NODATA_OUT = -9999                                   # what 3DEP is asked to write where it has no ground


def _sr(crs):
    """The ArcGIS spatial-reference WKID (an int) for `crs`, which may be an int EPSG code, an
    'EPSG:<n>' string, or a CRS WKT. The refill is requested in the grid's own CRS, never silently
    in another, so an unresolved CRS raises instead of defaulting to a wrong SR."""
    if crs is None:
        return TARGET_EPSG
    if isinstance(crs, int):
        return crs
    s = str(crs).strip()
    if s.upper().startswith("EPSG:"):
        s = s.split(":", 1)[1].strip()
    if s.isdigit():
        return int(s)
    try:                                             # a WKT / authority string -> its EPSG code
        from . import gdal_io
        code = gdal_io.epsg_of(str(crs))
    except Exception:                                # noqa: BLE001 - no GDAL, no lookup
        code = None
    if code and str(code).upper().startswith("EPSG:"):
        return int(str(code).split(":", 1)[1])
    raise ValueError("3DEP refill needs the grid's EPSG code; got CRS {!r}".format(crs))


def hole_bounds(xs, ys, margin_m, cap):
    """Bounds of the wet no-data cells, plus margin, clipped to the study cap."""
    if not len(xs):
        return None
    box = (min(xs) - margin_m, min(ys) - margin_m, max(xs) + margin_m, max(ys) + margin_m)
    if cap is None:
        return box
    x0 = max(box[0], cap[0])
    y0 = max(box[1], cap[1])
    x1 = min(box[2], cap[2])
    y1 = min(box[3], cap[3])
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    return (x0, y0, x1, y1)


def fetch_3dep(bounds, cell_m, out_path, crs=TARGET_EPSG, timeout=120, retries=RETRIES):
    """One GeoTIFF for `bounds`, requested AND returned in the model grid's working CRS (`crs`,
    an EPSG code, an 'EPSG:<n>' string, or a CRS WKT; defaults to EPSG:5070 when none is given).

    `bounds` is in that same CRS, so bboxSR and imageSR both carry it and the tile lines up with
    the grid in `fill_grid`. Hard-coding EPSG:5070 here made an off-5070 run request the wrong
    ground, so the refill silently did nothing.

    The download goes through damsuite.netproxy, so the proxy / SSL set in QGIS (Settings >
    Options > Network) is honoured; a raw urllib download bypasses it and fails behind a proxy.
    Raises if the service fails."""
    sr = _sr(crs)
    xmin, ymin, xmax, ymax = bounds
    w = max(2, int(round((xmax - xmin) / cell_m)))
    h = max(2, int(round((ymax - ymin) / cell_m)))
    if w > 4000 or h > 4000:
        raise ValueError("refill box is too large for one 3DEP request")
    params = {
        "f": "image", "format": "tiff", "pixelType": "F32",
        "bbox": "{},{},{},{}".format(xmin, ymin, xmax, ymax),
        "bboxSR": sr, "imageSR": sr,
        "size": "{},{}".format(w, h),
        "interpolation": "RSP_BilinearInterpolation",
        # without it, cells with no 3DEP ground (outside its coverage, or a box asked in the wrong
        # CRS) come back as 0 m, and a 0 m pit is filled into the model (3.20.14)
        "noData": NODATA_OUT,
    }
    url = EXPORT_URL + "?" + urllib.parse.urlencode(params)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    from ..damsuite import netproxy
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    # Retry only transport failures (timeouts, resets, proxy hiccups). A bad answer that comes
    # back whole - wrong signature or too short - is deterministic and is NOT retried below.
    data = None
    err = None
    for attempt in range(max(1, retries)):
        try:
            with netproxy.urlopen(req, timeout=timeout) as r:
                data = r.read()
            break
        except Exception as e:                       # noqa: BLE001 - retried, then reported
            err = e
            if attempt + 1 < max(1, retries):
                time.sleep(2 * (attempt + 1))
    if data is None:
        raise IOError("3DEP refill download failed: {}".format(err))
    # Validate BEFORE writing anything, so out_path never holds a bad/partial answer.
    if data[:4] not in TIFF_MAGIC:                    # an ArcGIS JSON/HTML error comes back HTTP 200
        raise IOError("3DEP refill did not return a GeoTIFF")
    if len(data) < MIN_TILE_BYTES:
        raise IOError("3DEP refill returned a short answer ({} bytes)".format(len(data)))
    part = out_path + ".part"
    with open(part, "wb") as f:
        f.write(data)
    os.replace(part, out_path)
    return out_path


def check_tile(path):
    """Raise IOError unless the refill tile holds ground: at least one cell above -1000 m that is not
    its no-data value, and not one flat value over those valid cells. 3.20.14: a tile asked for in the
    wrong CRS (an ASCII-grid DEM carries none, so the box went out in EPSG:5070) came back all 0 m and
    was filled in as a pit at 0 m, and the domain stopped growing below it (Edenville-Sanford 2020
    storm runs). 3.212.0: the flat-value guard looks at valid cells only, so a no-data / invalid collar
    cannot hide an otherwise flat tile (#789). Without GDAL there is nothing to check. Opens through
    damsuite.gdalsafe: the GDAL exception mode is QGIS's, never switched here (v341)."""
    try:
        from osgeo import gdal  # noqa: F401  (only to know GDAL is there)
        import numpy as np
    except ImportError:
        return
    from ..damsuite import gdalsafe as GS
    try:
        ds = GS.open_raster(path)
        band = ds.GetRasterBand(1)
        arr = band.ReadAsArray().astype("float64")
        nd = band.GetNoDataValue()
    except Exception as e:                           # noqa: BLE001 - reported as a failed refill
        raise IOError("3DEP refill could not be read ({})".format(e))
    good = np.isfinite(arr) & (arr > -1000)
    if nd is not None:
        good &= arr != nd
    if not good.any():
        raise IOError("3DEP refill holds no ground (outside 3DEP coverage, or asked in the wrong CRS)")
    v = arr[good]
    # 3.212.0 (#789): compare valid cells only. Gating on good.all() skipped this when even one
    # cell was no-data / <= -1000, so a 0 m pit with a -9999 collar was filled in as ground.
    if float(v.max()) == float(v.min()):
        raise IOError("3DEP refill is one flat value ({:g} m) everywhere: not ground".format(float(v.min())))


class PatchedTerrain:
    """Read the original terrain, then fill no-data from a refill grid."""

    def __init__(self, inner, patch):
        self.inner = inner
        self.patch = patch

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def read(self, bounds, cell):
        g = self.inner.read(bounds, cell)
        try:
            p = self.patch.read(bounds, cell)
        except Exception as e:
            from .lisflood import Cancelled
            if isinstance(e, Cancelled):
                raise
            return g
        data = g.data.copy()
        hole = ~g.valid()
        fill = p.valid() & hole
        if fill.any():
            data[fill] = p.data[fill]
            g = g.like(data)
        return g


def fill_grid(grid, tif_path):
    """Fill this grid's no-data from a 3DEP tile. Leaves real cells alone."""
    try:
        from osgeo import gdal
        import numpy as np
    except ImportError:
        return grid
    ds = gdal.Open(tif_path)
    if ds is None:
        return grid
    # 3.25.0: run #397's tile check on EVERY reapplication of a saved tile, not only the first
    # download - a 0 m pit / one-flat-value tile (an ASCII DEM warped in the wrong CRS) is refused on
    # resumed runs and later passes too, instead of being filled in as sea-level ground.
    check_tile(tif_path)
    xmin, ymin, xmax, ymax = grid.bounds
    kw = dict(format="MEM", outputBounds=(xmin, ymin, xmax, ymax),
              width=grid.nx, height=grid.ny, resampleAlg="bilinear",
              srcNodata=NODATA_OUT, dstNodata=-9999, outputType=gdal.GDT_Float32)
    # Reproject the tile into the grid's CRS so outputBounds (grid coordinates) line up even if
    # the tile is in another CRS; needs the grid's CRS and a tile that carries its own projection.
    crs_wkt = getattr(grid, "crs_wkt", None)
    if crs_wkt and ds.GetProjection():
        kw["dstSRS"] = crs_wkt
    from .warp_opts import no_vshift             # 3.10.89: the tile's metres as stored
    warped = gdal.Warp("", ds, **no_vshift(gdal, kw))
    if warped is None:
        return grid
    arr = warped.GetRasterBand(1).ReadAsArray()
    data = grid.data.copy()
    hole = ~grid.valid()
    good = np.isfinite(arr) & (arr > -1000)
    fill = hole & good
    if not fill.any():
        return grid
    data[fill] = arr[fill]
    return grid.like(data)


# --------------------------------------------------------------- interior hole fill --
#: 3.74.0 (batch 44, DWR-2631): a marker in the workflow's refill list. model_dem fills the
#: grid's enclosed no-data holes (fill_interior_holes) where it meets it, after the 3DEP tiles.
HOLE_FILL = "::fill-interior-holes::"
#: the largest enclosed hole filled, in acres; a bigger hole is left as no-data (a guess over
#: that much ground would decide the flood, not record the terrain)
HOLE_FILL_MAX_AC = 100.0
HOLE_FILL_SWEEPS = 400                       # Laplace sweeps after the nearest-ground start
_ACRE_M2 = 4046.8564224


def interior_holes(grid, max_ac=HOLE_FILL_MAX_AC):
    """(fillable, left) boolean masks of this grid's no-data. A no-data patch (8-connected) is
    fillable when it does not touch the grid's border (so it is a hole inside surveyed ground,
    not the edge of the DEM's coverage) and is at most `max_ac` acres; every other no-data cell
    is `left`."""
    import numpy as np
    from scipy.ndimage import label
    hole = ~grid.valid()
    if not hole.any():
        z = np.zeros(hole.shape, bool)
        return z, z.copy()
    lab, n = label(hole, structure=np.ones((3, 3), bool))
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    sizes = np.bincount(lab.ravel(), minlength=n + 1)
    max_cells = max_ac * _ACRE_M2 / float(grid.dx * grid.dx)
    ok = np.zeros(n + 1, bool)
    for i in range(1, n + 1):
        ok[i] = i not in border and sizes[i] <= max_cells
    fill = ok[lab] & hole
    return fill, hole & ~fill


def fill_interior_holes(grid, max_ac=HOLE_FILL_MAX_AC, sweeps=HOLE_FILL_SWEEPS):
    """The grid with its enclosed no-data holes (interior_holes) filled from the ground around
    them: each hole cell starts at its nearest real cell's elevation, then Laplace sweeps
    (the hole's rim held fixed) smooth it into a surface that meets the rim on every side, as
    GDAL's FillNodata does. Real cells, border-touching no-data and holes over `max_ac` are
    left alone. Returns (grid, cells filled)."""
    import numpy as np
    from scipy.ndimage import distance_transform_edt
    fill, _left = interior_holes(grid, max_ac)
    n = int(fill.sum())
    if not n:
        return grid, 0
    valid = grid.valid()
    _d, (ri, ci) = distance_transform_edt(~valid, return_indices=True)
    data = np.where(valid, grid.data, grid.data[ri, ci]).astype(np.float64)
    rows, cols = np.nonzero(fill)
    r0, r1 = max(rows.min() - 1, 0), min(rows.max() + 2, data.shape[0])
    c0, c1 = max(cols.min() - 1, 0), min(cols.max() + 2, data.shape[1])
    sub, m = data[r0:r1, c0:c1], fill[r0:r1, c0:c1]
    for _ in range(int(sweeps)):
        p = np.pad(sub, 1, mode="edge")
        avg = (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:]) / 4.0
        sub = np.where(m, avg, sub)
    data[r0:r1, c0:c1] = sub
    out = grid.data.copy()
    out[fill] = data[fill]
    return grid.like(out), n

