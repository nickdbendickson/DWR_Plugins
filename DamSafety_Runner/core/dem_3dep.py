"""USGS 3DEP ImageServer download for one dam, used when DamSafety Screening is not installed.

The Screening tool (nddam:downloaddem) remains the full downloader (county, state, ND LiDAR,
1 m lidar tiles). This module covers the wizard's everyday case: a box around one dam point,
EPSG:5070, elevations in metres, written as one GeoTIFF. No QGIS import.
"""
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request

EXPORT_URL = ("https://elevation.nationalmap.gov/arcgis/rest/services/"
              "3DEPElevation/ImageServer/exportImage")
TILE_PX = 1200
MI = 1609.344
RETRY_WAITS = (5, 15, 45)


class Cancelled(Exception):
    """The caller asked to stop between tiles."""


def point_box(lon, lat, buffer_mi, bearing_deg=None):
    """EPSG:5070 box (xmin, ymin, xmax, ymax) around a lon/lat point.

    buffer_mi is the half-width in miles. bearing_deg, compass degrees clockwise from north,
    shifts the same-size box downstream so the dam sits near the upstream edge.
    """
    from osgeo import osr
    src = osr.SpatialReference()
    dst = osr.SpatialReference()
    src.ImportFromEPSG(4326)
    dst.ImportFromEPSG(5070)
    src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    x0, y0, _z = osr.CoordinateTransformation(src, dst).TransformPoint(float(lon), float(lat))
    b = float(buffer_mi) * MI
    if bearing_deg in (None, ""):
        return (x0 - b, y0 - b, x0 + b, y0 + b)
    br = math.radians(float(bearing_deg))
    shift = b * 0.75
    cx = x0 + math.sin(br) * shift
    cy = y0 + math.cos(br) * shift
    return (cx - b, cy - b, cx + b, cy + b)


def tile_extents(xmin, ymin, xmax, ymax, cell):
    """Boxes no wider than TILE_PX cells. A 10 mi box at 10 m is about 3,200 pixels and
    the export service times out when that is one request."""
    step = TILE_PX * float(cell)
    x = xmin
    while x < xmax - 1e-6:
        y = ymin
        while y < ymax - 1e-6:
            yield (x, y, min(x + step, xmax), min(y + step, ymax))
            y += step
        x += step


def _fetch_tile(extent, cell, out_path, timeout=120, log=None, cancel=None):
    xmin, ymin, xmax, ymax = extent
    w = max(1, int(round((xmax - xmin) / cell)))
    h = max(1, int(round((ymax - ymin) / cell)))
    params = {
        "f": "image", "format": "tiff", "pixelType": "F32",
        "bbox": "{},{},{},{}".format(xmin, ymin, xmax, ymax),
        "bboxSR": 5070, "imageSR": 5070,
        "size": "{},{}".format(w, h), "interpolation": "RSP_BilinearInterpolation",
    }
    url = EXPORT_URL + "?" + urllib.parse.urlencode(params)
    last = None
    for attempt, wait in enumerate(RETRY_WAITS + (None,)):
        if cancel is not None and cancel():
            raise Cancelled("3DEP download cancelled")
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                body = r.read()
            if body[:4] not in (b"II*\x00", b"MM\x00*"):
                raise IOError("response is not a TIFF")
            with open(out_path, "wb") as f:
                f.write(body)
            return out_path
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 - retry a busy service
            last = e
            if isinstance(e, urllib.error.HTTPError):
                e.close()
            if wait is None:
                break
            if log:
                log("3DEP did not answer ({}); trying again in {} s".format(e, wait))
            time.sleep(wait)
    raise IOError("3DEP request failed: {}".format(last))


def download_dam(lon, lat, buffer_mi, cell_m, out_dir, stem, bearing_deg=None,
                 log=None, progress=None, cancel=None):
    """Write <out_dir>/<stem>_<cell>m_5070.tif and return its path. Elevations stay in metres."""
    from osgeo import gdal
    os.makedirs(out_dir, exist_ok=True)
    cell = float(cell_m)
    extent = point_box(lon, lat, buffer_mi, bearing_deg)
    tiles = list(tile_extents(*extent, cell))
    work = os.path.join(out_dir, stem + "_src")
    os.makedirs(work, exist_ok=True)
    paths = []
    for i, ext in enumerate(tiles):
        if progress:
            progress(i, len(tiles))
        if log:
            log("3DEP tile {} of {}".format(i + 1, len(tiles)))
        paths.append(_fetch_tile(ext, cell, os.path.join(work, "{}_t{}.tif".format(stem, i)),
                                  log=log, cancel=cancel))
    vrt = os.path.join(work, stem + ".vrt")
    vrt_ds = gdal.BuildVRT(vrt, paths)
    if vrt_ds is None:
        raise IOError("could not mosaic the 3DEP tiles")
    vrt_ds = None
    dest = os.path.join(out_dir, "{}_{}m_5070.tif".format(stem, int(round(cell))))
    if os.path.commonpath([os.path.abspath(out_dir), os.path.abspath(dest)]) != os.path.abspath(out_dir):
        raise ValueError("dam id is not a safe file name")
    out_ds = gdal.Translate(dest, vrt, format="GTiff", creationOptions=["TILED=YES", "COMPRESS=DEFLATE"])
    if out_ds is None or not os.path.isfile(dest):
        raise IOError("could not write {}".format(dest))
    out_ds = None
    ds = gdal.Open(dest, gdal.GA_Update)
    if ds is not None:
        band = ds.GetRasterBand(1)
        band.SetUnitType("metre")
        ds.SetMetadataItem("SOURCE", "USGS 3DEP ImageServer")
        ds.FlushCache()
        ds = None
    side = os.path.splitext(dest)[0] + "_dem.txt"
    with open(side, "w", encoding="utf-8") as f:
        f.write("source: USGS 3DEP ImageServer\ncrs: EPSG:5070\nunits: metres\n"
                "cell_m: {:g}\n".format(cell))
    return dest
