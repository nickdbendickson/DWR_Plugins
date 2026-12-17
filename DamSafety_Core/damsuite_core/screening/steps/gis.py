"""QGIS-free stand-ins for the raster and vector helpers in DamSafety_Screening/algorithms/_common.py.

DWR_Plugins 7e7a1cc0d270059fed43919092762d06028b4fb9:

* ``write_tif`` / ``read_tif``: lines 278-297.
* ``lines_near``: lines 300-324. ``protect_near`` and its kind rules: lines 327-394.
* ``mosaic_key``: lines 397-410. ``TerrainLoader``: lines 413-491.
* ``load_cached_clip``: lines 494-505. ``warp_to_grid``: lines 508-516.
* ``geom_parts`` / ``rep_point`` / ``albers_parts``: lines 519-559.

A QGIS feature request with a filter rectangle becomes ``Layer.in_box`` on the
box transformed into the layer's CRS (corners only, as ``io.transform_box``).
QgsCoordinateTransform is an OGR CoordinateTransformation from ``io``.
Geometries are ``io.Geometry``. GDAL arrays are read with ``common.read_band``,
not ReadAsArray (this GDAL build's array helper is compiled for NumPy 1).
"""
import os
import threading

import numpy as np

from damsuite_core.screening.science import gridutil as gu
from damsuite_core.screening.science import hydrocond
from damsuite_core.screening.science import terrain
from damsuite_core.screening.science.warp_opts import no_overviews
from damsuite_core.screening.steps import common as cm
from damsuite_core.screening.steps import io

ALBERS = "EPSG:5070"
PROTECT_HALF_M = 20.0
KIND_FIELDS = ("finder_kind", "kind")
_lock = threading.Lock()


# ------------------------------------------------------------------ CRS helpers
def to_albers(layer):
    """Transform from the layer's CRS into EPSG:5070, or None when it is already that."""
    return io.transformer(layer.srs, io.ALBERS)


def from_albers(layer):
    """Transform from EPSG:5070 into the layer's CRS, or None when it is already that."""
    return io.transformer_between(io.epsg_srs(io.ALBERS), layer.srs)


def features_in_albers_box(layer, box, fa=None):
    """Features of ``layer`` whose envelope meets an EPSG:5070 box (xmin, ymin, xmax, ymax)."""
    if fa is None:
        fa = from_albers(layer)
    return layer.in_box(*io.transform_box(fa, *box))


# ------------------------------------------------------------------ geometry parts
def geom_parts(g):
    """(kind, parts) as _common.geom_parts: points [(x, y)], lines [[(x, y)]] with >= 2
    vertices, polygons [exterior ring], interior rings left out. (None, []) when empty."""
    if g is None or g.isNull() or g.isEmpty():
        return None, []
    kind = g.kind()
    if kind == "point":
        return "point", [(float(x), float(y)) for x, y in g.point_coords()]
    if kind == "line":
        lines = g.asMultiPolyline() if g.isMultipart() else [g.asPolyline()]
        return "line", [[(p.x(), p.y()) for p in ln] for ln in lines if len(ln) >= 2]
    if kind == "polygon":
        return "polygon", [[(float(x), float(y)) for x, y in ring] for ring in g.exterior_rings()]
    return None, []


def rep_point(g):
    """The point itself, the mean of a MultiPoint, else the centroid. None when empty."""
    kind, parts = geom_parts(g)
    if kind == "point" and parts:
        return (sum(p[0] for p in parts) / len(parts), sum(p[1] for p in parts) / len(parts))
    if g is None or g.isNull() or g.isEmpty():
        return None
    c = g.centroid().asPoint()
    return (c.x(), c.y())


def albers_parts(feature, ct):
    """geom_parts of a feature's geometry transformed to EPSG:5070."""
    g = feature.geometry()
    if g is None or g.isNull() or g.isEmpty():
        return None, []
    g.transform(ct)
    return geom_parts(g)


def densified_vertices(feature, ct, step):
    """Vertices of a line feature in EPSG:5070 after densifyByDistance(step) (OGR Segmentize)."""
    g = feature.geometry()
    if g is None or g.isNull() or g.isEmpty():
        return []
    g.transform(ct)
    raw = g._g.Clone()
    raw.Segmentize(float(step))
    kind, parts = geom_parts(io.Geometry(raw))
    if kind == "line":
        return [p for ln in parts for p in ln]
    if kind == "point":
        return list(parts)
    if kind == "polygon":
        return [p for r in parts for p in r]
    return []


# ------------------------------------------------------------------ rasters
def write_tif(path, arr, gt, nodata=None):
    """Float32 GeoTIFF, EPSG:5070, DEFLATE. _common.write_tif."""
    from osgeo import gdal, osr

    from damsuite_core.screening.science import gdalsafe as GS
    arr = np.asarray(arr, "float32")
    ds = GS.checked(gdal.GetDriverByName("GTiff").Create(
        path, arr.shape[1], arr.shape[0], 1, gdal.GDT_Float32, ["COMPRESS=DEFLATE"]), "creating " + path)
    ds.SetGeoTransform(tuple(gt))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(5070)
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    if nodata is not None:
        band.SetNoDataValue(nodata)
    band.WriteRaster(0, 0, arr.shape[1], arr.shape[0], np.ascontiguousarray(arr).tobytes())
    ds.FlushCache()
    ds = None


def read_tif(path):
    """(float64 array with nodata as gridutil.NODATA, geotransform). _common.read_tif."""
    ds = cm.gdal_open(path)
    band = ds.GetRasterBand(1)
    a = cm.read_band(band).astype("float64")
    nd = band.GetNoDataValue()
    if nd is not None:
        a[a == nd] = gu.NODATA
    gt = ds.GetGeoTransform()
    ds = None
    return a, gt


def _mem_array(ds):
    return cm.read_band(ds.GetRasterBand(1)).astype("float64")


def warp_to_grid(path, gt, shape, resample="near"):
    """A raster resampled onto the model grid (EPSG:5070). _common.warp_to_grid."""
    from osgeo import gdal
    ds = gdal.Warp("", path, format="MEM", dstSRS=ALBERS,
                   outputBounds=(gt[0], gt[3] + shape[0] * gt[5], gt[0] + shape[1] * gt[1], gt[3]),
                   width=shape[1], height=shape[0], resampleAlg=resample, outputType=gdal.GDT_Float32)
    if ds is None:
        raise RuntimeError("GDAL could not warp {} to the model grid ({})".format(path, _gdal_msg() or "no message"))
    out = _mem_array(ds)
    ds = None
    return out


def _gdal_msg():
    try:
        from osgeo import gdal
        return gdal.GetLastErrorMsg()
    except Exception:
        return ""


# ------------------------------------------------------------------ vectors near a point
def lines_near(layer, xy, radius, key_field=None):
    """[(key, [array (n, 2) EPSG:5070, ...])] for the line features within the box. _common.lines_near."""
    if layer is None:
        return []
    ta = to_albers(layer)
    names = layer.fields().names()
    out = []
    for f in features_in_albers_box(layer, (xy[0] - radius, xy[1] - radius, xy[0] + radius, xy[1] + radius)):
        kind, parts = albers_parts(f, ta)
        if kind != "line":
            continue
        arrs = [np.array(pl, float) for pl in parts if len(pl) >= 2]
        key = f[key_field] if key_field and key_field in names else f.id()
        if arrs:
            out.append((key, arrs))
    return out


def point_cross(x, y, half=PROTECT_HALF_M):
    return [np.array([(x - half, y), (x + half, y)]), np.array([(x, y - half), (x, y + half)])]


def is_dam_kind(kind):
    k = str(kind or "").strip().lower()
    if k == "dam" or k.startswith("dam "):
        return True
    if "dike" in k or "levee" in k:
        return "holds water" in k or k in ("dike", "levee")
    return False


def protect_near(layer, xy, radius, half=PROTECT_HALF_M):
    """Fills to leave uncut: lines, polygon outlines, a point as a cross. _common.protect_near."""
    if not layer:
        return []
    ta = to_albers(layer)
    names = layer.fields().names()
    kf = next((n for n in names if str(n).lower() in KIND_FIELDS), None)
    out = []
    for f in features_in_albers_box(layer, (xy[0] - radius, xy[1] - radius, xy[0] + radius, xy[1] + radius)):
        if kf is not None and not is_dam_kind(f[kf]):
            continue
        kind, parts = albers_parts(f, ta)
        if kind == "point":
            for x, y in parts:
                out.extend(point_cross(x, y, half))
        elif kind in ("line", "polygon"):
            out.extend(np.array(pl, float) for pl in parts if len(pl) >= 2)
    return out


def polys_near(layer, xy, radius):
    """Exterior rings (EPSG:5070) of the polygon features near xy. run_breach_sim._polys_near."""
    if layer is None:
        return []
    ta = to_albers(layer)
    out = []
    for f in features_in_albers_box(layer, (xy[0] - radius, xy[1] - radius, xy[0] + radius, xy[1] + radius)):
        kind, parts = albers_parts(f, ta)
        if kind == "polygon":
            out.extend(parts)
    return out


# ------------------------------------------------------------------ terrain for any extent
def mosaic_key(tiles):
    import hashlib
    h = hashlib.sha1(usedforsecurity=False)  # cache key of tile paths, not a security hash
    for t in sorted(tiles):
        try:
            st = os.stat(t)
            h.update("{}|{}|{}\n".format(os.path.abspath(t), st.st_size, int(st.st_mtime)).encode("utf-8"))
        except OSError:
            h.update("{}|-\n".format(os.path.abspath(t)).encode("utf-8"))
    return h.hexdigest()[:12]


class TerrainLoader(object):
    """Terrain for any extent at any cell size, conditioned. _common.TerrainLoader.

    Source order: the cached per-dam clip when it covers the extent, else the
    configured source ("3dep" or "local"), else the cached clip as far as it
    reaches. ``fetch`` replaces terrain.fetch_3dep (same signature), so a test
    or an offline caller never reaches the network.
    """

    def __init__(self, demdir, source="cache", local_folder=None, tmpdir=None,
                 max_rise_m=8.0, max_len_m=150.0, log=None, fetch=None):
        self.demdir, self.source, self.tmpdir = demdir, source, tmpdir
        self.max_rise, self.max_len = max_rise_m, max_len_m
        self.fetch = fetch or terrain.fetch_3dep
        self.vrt = None
        if source == "local" and local_folder:
            tiles = terrain.list_local_tiles(local_folder)
            if tiles:
                from damsuite_core.screening.steps.terrain import local_mosaic
                self.vrt = os.path.join(tmpdir or demdir, "_terrain_mosaic_{}.vrt".format(mosaic_key(tiles)))
                with _lock:
                    if not os.path.exists(self.vrt):
                        local_mosaic(tiles, self.vrt, log)

    def _cached(self, dam_id):
        p = os.path.join(self.demdir, "dam_{}.tif".format(dam_id)) if self.demdir else None
        return p if p and os.path.exists(p) else None

    def _covers(self, path, ext):
        ds = cm.gdal_open(path)
        gt = ds.GetGeoTransform()
        x0, y1 = gt[0], gt[3]
        x1, y0 = x0 + ds.RasterXSize * gt[1], y1 + ds.RasterYSize * gt[5]
        ds = None
        return x0 <= ext[0] + 1 and y0 <= ext[1] + 1 and x1 >= ext[2] - 1 and y1 >= ext[3] - 1

    def load(self, dam_id, center, half, cell, streams=(), protect_lines=(), roads=None,
             condition=True, log=None, cancel=None, source_cell=None):
        from osgeo import gdal

        from damsuite_core.screening.science import gdalsafe as GS
        x0 = np.floor((center[0] - half) / cell) * cell
        y0 = np.floor((center[1] - half) / cell) * cell
        n = int(np.ceil(2 * half / cell))
        ext = (x0, y0, x0 + n * cell, y0 + n * cell)
        src = self._cached(dam_id)
        if src is None or not self._covers(src, ext):
            if self.source == "3dep":
                tmp = os.path.join(self.tmpdir or self.demdir, "_3dep")
                # Request 3DEP at the run's terrain resolution (the tool-2 clip's cell,
                # source_cell), never finer than 1 m; the warp below averages it onto the
                # run grid (cell). Without a cached clip, source_cell is None: the model cell.
                req = max(float(source_cell) if source_cell else cell, 1.0)
                try:
                    src_list = self.fetch(ext, req, tmp, "x{}_{}".format(dam_id, int(half)),
                                          log=log, cancel=cancel)
                    src = GS.checked(gdal.BuildVRT("", src_list), "mosaicking the 3DEP tiles")
                except terrain.Cancelled:
                    raise
                except Exception as exc:
                    # Offline fallback: the cached clip as far as it reaches (as "cache" does).
                    if src is None:
                        raise
                    if log:
                        log("dam {}: USGS 3DEP did not answer ({}); using the cached clip".format(dam_id, exc))
            elif self.vrt:
                src = self.vrt
            elif src is None:
                raise FileNotFoundError("no cached DEM (tool 2) and no terrain source for a larger clip")
        ds = gdal.Warp("", src, **no_overviews(gdal, dict(
            format="MEM", dstSRS=ALBERS, outputBounds=ext, width=n, height=n,
            resampleAlg="average", srcNodata=-9999, dstNodata=-9999, outputType=gdal.GDT_Float32)))
        if ds is None:
            raise RuntimeError("GDAL could not warp the terrain for dam {} ({})".format(
                dam_id, _gdal_msg() or "no message"))
        dem = _mem_array(ds)
        gt = ds.GetGeoTransform()
        ds = None
        dem[~np.isfinite(dem)] = gu.NODATA
        dem[dem < -1000] = gu.NODATA
        if condition and streams:
            prot = gu.dilate(gu.rasterize_lines(protect_lines, gt, dem.shape), 2) if protect_lines else None
            rmask = gu.dilate(gu.rasterize_lines(roads, gt, dem.shape), 2) if roads else None
            dem, _info = hydrocond.breach_barriers(dem, streams, gt, protect=prot, roads=rmask,
                                                   max_rise_m=self.max_rise, max_len_m=self.max_len)
        return dem, gt


def load_cached_clip(loader, dam_id, streams=(), protect_lines=()):
    """The tool-2 clip on its own grid, conditioned. _common.load_cached_clip."""
    path = loader._cached(dam_id)
    if not path:
        raise FileNotFoundError("no cached DEM (tool 2)")
    dem, gt = read_tif(path)
    dem[~np.isfinite(dem)] = gu.NODATA
    if streams:
        prot = gu.dilate(gu.rasterize_lines(protect_lines, gt, dem.shape), 2) if protect_lines else None
        dem, _ = hydrocond.breach_barriers(dem, streams, gt, protect=prot,
                                           max_rise_m=loader.max_rise, max_len_m=loader.max_len)
    return dem, gt


def open_optional(dam, work, key, filenames=(), package_layer=None):
    """io.read_layer of an optional input, or None when it is not given or not found."""
    uri = io.layer_uri(dam, work, key, filenames, package_layer)
    return io.read_layer(uri) if uri else None


def open_more(text):
    """(layers, bad uris) for a ';;'-separated list of GeoPackages. more_layers.open_uris."""
    from damsuite_core.screening.more_layers import uris
    layers, bad = [], []
    for uri in uris(text):
        try:
            layers.append(io.read_layer(uri))
        except Exception:
            bad.append(uri)
    return layers, bad
