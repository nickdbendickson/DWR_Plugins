"""GeoTIFF writes that keep a 3-D / compound CRS without a PAM .aux.xml sidecar.

GeoTIFF 1.0 keys cannot store WKT2 (EPSG:7912, a compound EPSG:26914+5773, a
promoted 3-D CRS). GDAL then puts the leftover WKT in a PAM .aux.xml. Model runs
set GDAL_PAM_ENABLED=NO so that sidecar is never written, and a later Open sees
no CRS: Boann's crest burn then cannot convert ellipsoidal LiDAR onto the DEM's
vertical datum.

Two stores keep the CRS inside the file (no .aux.xml):

  * GeoTIFF 1.1 (GDAL 3.1+, GEOTIFF_VERSION=1.1) writes leftover WKT2 into
    GEO_METADATA. That is enough for geographic 3-D (EPSG:7912) and compound
    CRS (EPSG:26914+5773).
  * A 3-axis *projected* CRS (EPSG:6343 PromoteTo3D) is still dropped on close,
    even with GeoTIFF 1.1. The WKT is also written as a GDAL metadata item
    (TIFF tag, in the file) and restored onto the open dataset.

Runner 3.204.0.
"""
import os

SRS_META = "DWR_SRS_WKT"
GTIFF_VERSION = "GEOTIFF_VERSION=1.1"


def create_options(*extra):
    """Creation options for a GeoTIFF, with GeoTIFF 1.1 first so a WKT2 CRS is stored
    in the file. `extra` may be strings or lists of strings (COMPRESS, TILED, ...)."""
    opts = [GTIFF_VERSION]
    for item in extra:
        if not item:
            continue
        if isinstance(item, (list, tuple)):
            opts.extend(item)
        else:
            opts.append(item)
    out, seen = [], False
    for o in opts:
        if str(o).upper().startswith("GEOTIFF_VERSION="):
            if seen:
                continue
            seen = True
        out.append(o)
    return out


def _as_srs(wkt):
    if wkt is None or wkt == "":
        return None
    if hasattr(wkt, "ExportToWkt"):
        return wkt
    from osgeo import osr
    srs = osr.SpatialReference()
    srs.SetFromUserInput(str(wkt))
    return srs


def set_srs(ds, wkt):
    """Write `wkt` (WKT, EPSG:n, or an osr.SpatialReference) onto dataset `ds`.
    Prefers SetSpatialRef so a 3-D CRS is kept; always stamps DWR_SRS_WKT metadata
    so a 3-axis projected CRS that GeoTIFF drops on close can be restored."""
    srs = _as_srs(wkt)
    if srs is None:
        return
    setter = getattr(ds, "SetSpatialRef", None)
    if setter is not None:
        setter(srs)
    else:
        ds.SetProjection(srs.ExportToWkt())
    try:
        ds.SetMetadataItem(SRS_META, srs.ExportToWkt())
    except Exception:                                    # noqa - a label only
        pass


def projection_wkt(ds):
    """The dataset's CRS as WKT: GetSpatialRef, GetProjection, then DWR_SRS_WKT
    metadata. Empty string when none of those have it."""
    if ds is None:
        return ""
    getter = getattr(ds, "GetSpatialRef", None)
    if getter is not None:
        srs = getter()
        if srs is not None:
            w = srs.ExportToWkt()
            if w:
                return w
    w = ds.GetProjection() or ""
    if w:
        return w
    try:
        return ds.GetMetadataItem(SRS_META) or ""
    except Exception:                                    # noqa
        return ""


def restore_srs(ds):
    """If `ds.GetProjection()` is empty, put the CRS back from GetSpatialRef or
    DWR_SRS_WKT metadata so Boann's GetProjection() calls still see it. In-memory
    only: nothing is written."""
    if ds is None:
        return ds
    if (ds.GetProjection() or "").strip():
        return ds
    w = ""
    getter = getattr(ds, "GetSpatialRef", None)
    if getter is not None:
        srs = getter()
        if srs is not None:
            w = srs.ExportToWkt() or ""
    if not w:
        try:
            w = ds.GetMetadataItem(SRS_META) or ""
        except Exception:                                # noqa
            w = ""
    if not w:
        return ds
    srs = _as_srs(w)
    if srs is None:
        return ds
    setter = getattr(ds, "SetSpatialRef", None)
    try:
        if setter is not None:
            setter(srs)
        else:
            ds.SetProjection(srs.ExportToWkt())
    except Exception:                                    # noqa
        pass
    return ds


def stamp_file(path, wkt):
    """Reopen `path` and write DWR_SRS_WKT (and SetSpatialRef) so a later Open with
    PAM off still has the CRS. No-op when wkt is empty or the file cannot be updated."""
    srs = _as_srs(wkt)
    if srs is None or not path:
        return
    try:
        from osgeo import gdal
        ds = gdal.Open(os.fspath(path), gdal.GA_Update)
    except Exception:                                    # noqa
        return
    if ds is None:
        return
    try:
        set_srs(ds, srs)
        ds.FlushCache()
    except Exception:                                    # noqa
        pass
    ds = None


def _wrap_open(mod):
    orig = getattr(mod, "open_raster", None)
    if orig is None or getattr(orig, "_dwr_srs_restore", False):
        return
    def open_raster(path, update=False):
        return restore_srs(orig(path, update=update))
    open_raster._dwr_srs_restore = True
    mod.open_raster = open_raster


def _wrap_create(mod):
    orig = getattr(mod, "create", None)
    if orig is None or getattr(orig, "_geotiff11", False):
        return
    def create(driver, path, *args, **kw):
        name = getattr(driver, "ShortName", "") or ""
        if name == "GTiff":
            kw["options"] = create_options(*(kw.get("options") or []))
        return orig(driver, path, *args, **kw)
    create._geotiff11 = True
    mod.create = create


def install_boann_geotiff11():
    """Boann's `_write_geotiff` Creates GeoTIFF 1.0 and Open uses GetProjection.
    Wrap Create (GeoTIFF 1.1), Open (restore DWR_SRS_WKT), and `_write_geotiff`
    (stamp the WKT into the file). Idempotent. No-op if Boann is not importable."""
    try:
        from DamSafety_Core.boann.grid import gdalsafe as bgs
        from DamSafety_Core.boann.grid import condition as C
    except ImportError:
        bgs = C = None
    try:
        from DamSafety_Core.damsuite import gdalsafe as dgs
    except ImportError:
        dgs = None
    if bgs is not None:
        _wrap_create(bgs)
        _wrap_open(bgs)
    if dgs is not None:
        _wrap_open(dgs)
    if C is None or getattr(C._write_geotiff, "_dwr_srs_stamp", False):
        return
    orig = C._write_geotiff

    def _write_geotiff(path, a, gt, wkt, nodata=-9999.0, unit=""):
        r = orig(path, a, gt, wkt, nodata=nodata, unit=unit)
        stamp_file(path, wkt)
        return r

    _write_geotiff._dwr_srs_stamp = True
    C._write_geotiff = _write_geotiff
