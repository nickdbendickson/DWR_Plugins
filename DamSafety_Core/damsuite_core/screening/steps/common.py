"""Helpers copied out of DamSafety_Screening/algorithms/_common.py.

The Processing base class, parameter widgets and coordinate transforms stay
in the plugin. What is here is the part a step needs once the features are
already in hand: feature values, the no-flood / excluded / flagged checks,
opening a DEM, and the mid-crest read.
"""
import os

import numpy as np

FT = 0.3048


class Log(object):
    """Collects the lines the algorithm would push to the Processing log."""

    def __init__(self):
        self.lines = []

    def pushInfo(self, message):
        self.lines.append(str(message))

    def pushWarning(self, message):
        self.lines.append(str(message))

    def reportError(self, message):
        self.lines.append(str(message))

    def isCanceled(self):
        return False

    def setProgress(self, _value):
        return None


def fval(feature, names, key, cast=None):
    """Feature value by name, None if missing, null or blank. _common.py lines 246-258."""
    if key is None or key not in names:
        return None
    value = feature[key]
    if value is None or value == "" or (hasattr(value, "isNull") and value.isNull()):
        return None
    if cast is not None:
        try:
            return cast(value)
        except (TypeError, ValueError):
            return None
    return value


def no_flood(feature, names):
    """(True, reason) when tool 16 set no_flood = YES. _common.py lines 97-102."""
    if fval(feature, names, "no_flood") is None or str(fval(feature, names, "no_flood")).strip().upper() != "YES":
        return False, ""
    return True, str(fval(feature, names, "no_flood_why") or "no water above the natural ground")


def excluded(feature, names):
    """(True, reason) when the review decision is exclude. _common.py lines 105-112."""
    value = fval(feature, names, "rev_decision")
    if value is None or str(value).strip().lower() != "exclude":
        return False, ""
    who, when = fval(feature, names, "rev_by"), fval(feature, names, "rev_date")
    return True, "excluded by review ({}{})".format(
        who or "reviewer", ", " + str(when)[:10] if when else "")


def flagged(feature, names):
    """(entry, note) for a flagged structure, else (None, ""). _common.py lines 115-126."""
    from damsuite_core.screening.science import structure_flags as SF
    try:
        entry = SF.lookup(fval(feature, names, "dam_id"), fval(feature, names, "nid_id"))
    except Exception:
        entry = None
    if not entry:
        return None, ""
    return entry, "flagged structure ({}): {}".format(SF.short_ref(entry), SF.note(entry))


def _numpy_dtype(gdal_type):
    from osgeo import gdal
    return {
        gdal.GDT_Byte: np.uint8,
        gdal.GDT_UInt16: np.uint16,
        gdal.GDT_Int16: np.int16,
        gdal.GDT_UInt32: np.uint32,
        gdal.GDT_Int32: np.int32,
        gdal.GDT_Float32: np.float32,
        gdal.GDT_Float64: np.float64,
    }.get(gdal_type, np.float64)


def read_band(band):
    """The raster band as a numpy array.

    The Processing tools call ``ReadAsArray`` (estimate_storage.py line 226,
    breach_direction.py line 87). ``ReadRaster`` returns that same grid.
    GDAL's array helper in this build is compiled for NumPy 1, so ReadAsArray
    is not used.
    """
    nx, ny = band.XSize, band.YSize
    raw = band.ReadRaster(0, 0, nx, ny)
    return np.frombuffer(raw, dtype=_numpy_dtype(band.DataType)).reshape(ny, nx).copy()


def gdal_open(path):
    """gdal.Open, or an error that names the file. _common.py lines 261-275."""
    from osgeo import gdal
    dataset = gdal.Open(path)
    if dataset is None:
        try:
            detail = gdal.GetLastErrorMsg()
        except Exception:
            detail = ""
        raise RuntimeError("GDAL cannot open {} ({}) - delete it to have it made again".format(
            path, detail or "missing or damaged file"))
    return dataset


def read_dem(path):
    """(array with nodata as NaN, geotransform). The open in estimate_storage and breach_direction."""
    dataset = gdal_open(path)
    band = dataset.GetRasterBand(1)
    array = read_band(band).astype("float64")
    nodata = band.GetNoDataValue()
    if nodata is not None:
        array[array == nodata] = np.nan
    transform = dataset.GetGeoTransform()
    dataset = None
    return array, transform


def dem_sampler(path):
    """(x, y) -> elevation from a cached dam DEM, or None when the file is missing.

    BreachDirection._dem_fn, breach_direction.py lines 83-98. A nodata cell is
    NaN, which resolve_breach treats as no elevation. A point off the grid is None.
    """
    if not path or not os.path.exists(path):
        return None
    array, transform = read_dem(path)

    def fn(x, y):
        col = int((x - transform[0]) / transform[1])
        row = int((y - transform[3]) / transform[5])
        if 0 <= row < array.shape[0] and 0 <= col < array.shape[1]:
            return float(array[row, col])
        return None

    return fn


def midcrest_on_dem(verts, array, transform, original_xy=None):
    """The mid-crest record, or None. _common.py midcrest_on_dem lines 627-640.

    ``array`` has NaN for nodata. ``transform`` is the DEM geotransform. The
    line is in the DEM CRS, which the terrain cache writes as EPSG:5070.
    """
    if not verts or len(verts) < 2 or array is None or transform is None:
        return None
    try:
        from damsuite_core.screening.science import midcrest as MC
        return MC.midcrest(
            [(float(x), float(y)) for x, y in verts],
            MC.bilinear(np.asarray(array, float), tuple(transform)),
            original_xy=original_xy)
    except Exception:
        return None


def rasterize_water(dataset, wkb_list):
    """Burn water-body polygons onto the DEM grid. estimate_storage.py _rasterize lines 128-141.

    The memory layer is EPSG:5070, which is the CRS the tool transforms the
    water body into before it is burned. The DEM grid is the destination.
    """
    from osgeo import gdal, ogr, osr

    from damsuite_core.screening.science import gdalsafe as GS

    gt = dataset.GetGeoTransform()
    mem = GS.checked(
        gdal.GetDriverByName("MEM").Create(
            "", dataset.RasterXSize, dataset.RasterYSize, 1, gdal.GDT_Byte),
        "making the water-body mask")
    mem.SetGeoTransform(gt)
    mem.SetProjection(dataset.GetProjection())
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(5070)
    vector = (ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")).CreateDataSource("wb")
    layer = vector.CreateLayer("wb", srs, ogr.wkbPolygon)
    for wkb in wkb_list:
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(ogr.CreateGeometryFromWkb(wkb))
        layer.CreateFeature(feature)
    gdal.RasterizeLayer(mem, [1], layer, burn_values=[1])
    mask = read_band(mem.GetRasterBand(1)).astype(bool)
    mem = None
    vector = None
    return mask
