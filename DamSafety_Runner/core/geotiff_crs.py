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
    even with GeoTIFF 1.1. The 2-D projected CRS is written into the GeoTIFF
    GeoKeys so QGIS / gdalinfo / rasterio still see a CRS. The full 3-D WKT is
    also written as a GDAL metadata item (TIFF tag, in the file) and restored
    onto the open dataset for wrapped readers.

install_boann_geotiff11 wraps Boann's and damsuite's open_raster, create and
_write_geotiff for the whole process as soon as gdal_io or crestburn is
imported. Other plugins in the same QGIS session then get the wrapped versions
too. It is idempotent. If DamSafety_Core cannot be imported, the wrap does
nothing.

Runner 3.207.0.
"""
import os
import sys
import time
import warnings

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
    try:
        from osgeo import osr
    except ImportError:
        # Stub-suite tests construct GdalTerrain with a mock dataset and no
        # osgeo; restore is a no-op and projection_wkt uses GetProjection().
        return None
    srs = osr.SpatialReference()
    srs.SetFromUserInput(str(wkt))
    return srs


def _export_wkt(srs):
    """WKT that keeps a 3-D / compound CRS. Default ExportToWkt is WKT1, which
    cannot represent geographic 3-D (EPSG:7912) and can drop the third axis."""
    if srs is None:
        return ""
    for opts in (["FORMAT=WKT2_2019"], ["FORMAT=WKT2"], None):
        try:
            w = srs.ExportToWkt() if opts is None else srs.ExportToWkt(opts)
        except Exception:                                # noqa
            w = ""
        if w:
            return w
    return ""


def _axis_count(srs):
    n = getattr(srs, "GetAxesCount", None)
    if n is not None:
        try:
            return int(n())
        except Exception:                                # noqa
            pass
    w = (srs.ExportToWkt() or "").lower()
    if srs.IsCompound() or "ellipsoidal height" in w or 'axis["h' in w:
        return 3
    return 2


def _needs_2d_geokeys(srs):
    """True for a 3-axis *projected* CRS that GeoTIFF drops on close even at 1.1."""
    if srs is None or srs.IsCompound() or not srs.IsProjected():
        return False
    return _axis_count(srs) >= 3


def _demote_2d(srs):
    """Horizontal 2-D clone. Used for GeoKeys and to compare DWR_SRS_WKT with the file."""
    if srs is None:
        return None
    c = srs.Clone()
    demote = getattr(c, "DemoteTo2D", None)
    if demote is not None:
        try:
            demote()
            return c
        except Exception:                                # noqa
            pass
    try:
        w1 = c.ExportToWkt(["FORMAT=WKT1_GDAL"])
        from osgeo import osr
        c2 = osr.SpatialReference()
        c2.ImportFromWkt(w1)
        return c2
    except Exception:                                    # noqa
        return srs


def _horizontal_same(a, b):
    if a is None or b is None:
        return False
    ha, hb = _demote_2d(a), _demote_2d(b)
    try:
        if hasattr(ha, "IsSame") and ha.IsSame(hb):
            return True
    except Exception:                                    # noqa
        pass
    try:
        ea, eb = ha.GetAuthorityCode(None), hb.GetAuthorityCode(None)
        if ea and eb and str(ea) == str(eb):
            return True
    except Exception:                                    # noqa
        pass
    return False


def _gdal():
    try:
        from osgeo import gdal
        return gdal
    except ImportError:
        return None


def _try_set_srs(ds, srs):
    """SetSpatialRef / SetProjection with GDAL errors quiet. A read-only GTiff on
    QGIS 3.34 LTR prints ERROR 6 and leaves the CRS unchanged; the caller then
    binds GetProjection so Boann still sees the 3-D WKT."""
    gdal = _gdal()
    pushed = False
    if gdal is not None:
        try:
            gdal.PushErrorHandler("CPLQuietErrorHandler")
            pushed = True
        except Exception:                                # noqa
            pushed = False
    try:
        setter = getattr(ds, "SetSpatialRef", None)
        if setter is not None:
            setter(srs)
        else:
            ds.SetProjection(_export_wkt(srs) or srs.ExportToWkt())
    except Exception:                                    # noqa
        pass
    finally:
        if pushed:
            try:
                gdal.PopErrorHandler()
            except Exception:                            # noqa
                pass


def _has_wanted_axes(ds, want):
    """True when `ds` reports a CRS with as many axes as `want` (3-D / compound)."""
    got = _file_srs(ds)
    if got is None:
        return False
    if _axis_count(want) >= 3:
        return _axis_count(got) >= 3
    return True


def _vrt_with_srs(ds, wkt):
    """In-memory VRT of `ds` carrying `wkt`. gdal.Warp / Translate accept a VRT;
    they do not accept a Python wrapper around a dataset."""
    gdal = _gdal()
    if gdal is None or ds is None or not wkt:
        return ds
    vrt = None
    try:
        vrt = gdal.Translate("", ds, format="VRT", outputSRS=wkt)
    except Exception:                                    # noqa
        try:
            vrt = gdal.Translate("", ds, options=gdal.TranslateOptions(
                format="VRT", outputSRS=wkt))
        except Exception:                                # noqa
            vrt = None
    if vrt is None:
        return ds
    _try_set_srs(vrt, _as_srs(wkt))
    return vrt


def _bind_wkt(ds, wkt):
    """Make GetProjection / GetSpatialRef return `wkt` without writing the file.

    Prefer shadowing methods on the same handle (Python readers such as Boann).
    A Python wrapper around the dataset would break gdal.Warp / Translate
    (crest.fine_max, fill_gaps). If the SWIG object refuses instance attributes,
    return an in-memory VRT with the CRS instead."""
    if not wkt:
        return ds
    def GetProjection(*_a, **_k):
        return wkt
    def GetSpatialRef(*_a, **_k):
        return _as_srs(wkt)
    try:
        ds.GetProjection = GetProjection
        ds.GetProjectionRef = GetProjection
        ds.GetSpatialRef = GetSpatialRef
        ds._dwr_srs_bound = True
        return ds
    except Exception:                                    # noqa
        return _vrt_with_srs(ds, wkt)


def set_srs(ds, wkt):
    """Write `wkt` (WKT, EPSG:n, or an osr.SpatialReference) onto dataset `ds`.
    Prefers SetSpatialRef so a 3-D CRS is kept; always stamps DWR_SRS_WKT metadata
    so a 3-axis projected CRS that GeoTIFF drops on close can be restored. For
    that 3-axis projected CRS, the 2-D GeoKeys are also written so QGIS / gdalinfo
    still see a CRS with PAM off."""
    srs = _as_srs(wkt)
    if srs is None:
        return
    try:
        ds.SetMetadataItem(SRS_META, _export_wkt(srs))
    except Exception:                                    # noqa - a label only
        pass
    geo = _demote_2d(srs) if _needs_2d_geokeys(srs) else srs
    _try_set_srs(ds, geo)


def _file_srs(ds):
    getter = getattr(ds, "GetSpatialRef", None)
    if getter is not None:
        srs = getter()
        if srs is not None and (srs.ExportToWkt() or "").strip():
            return srs
    w = ds.GetProjection() or ""
    return _as_srs(w) if w.strip() else None


def projection_wkt(ds):
    """The dataset's CRS as WKT: GetSpatialRef, GetProjection, then DWR_SRS_WKT
    metadata when it agrees with (or fills) the file. Empty string when none
    of those have it."""
    if ds is None:
        return ""
    restore_srs(ds)
    getter = getattr(ds, "GetSpatialRef", None)
    if getter is not None:
        srs = getter()
        if srs is not None:
            w = _export_wkt(srs)
            if w:
                return w
    w = ds.GetProjection() or ""
    if w:
        return w
    try:
        return ds.GetMetadataItem(SRS_META) or ""
    except Exception:                                    # noqa
        return ""


def _is_2d(srs):
    """True when `srs` is only the horizontal CRS (not compound, not 3-axis)."""
    if srs is None or srs.IsCompound():
        return False
    return _axis_count(srs) < 3


def restore_srs(ds):
    """Put a 3-D / compound CRS back from DWR_SRS_WKT when the file has none, or
    when the file has only 2-D GeoKeys and the metadata is a 3-D promotion of
    those keys. A leftover DWR_SRS_WKT copied by Warp/Translate that does not
    match, or that would replace an existing compound / 3-D CRS, is ignored.
    In-memory only: nothing is written."""
    if ds is None:
        return ds
    file_srs = _file_srs(ds)
    meta = ""
    try:
        meta = ds.GetMetadataItem(SRS_META) or ""
    except Exception:                                    # noqa
        meta = ""
    meta_srs = _as_srs(meta) if meta.strip() else None
    use = None
    if file_srs is None:
        use = meta_srs
    elif (meta_srs is not None and _axis_count(meta_srs) >= 3
          and _is_2d(file_srs) and _horizontal_same(file_srs, meta_srs)):
        use = meta_srs
    if use is None:
        return ds
    _try_set_srs(ds, use)
    if _has_wanted_axes(ds, use):
        return ds
    # Read-only GTiff on QGIS 3.34: SetSpatialRef is ERROR 6 and GetProjection
    # stays the 2-D GeoKeys. Boann reads GetProjection, so bind the 3-D WKT.
    return _bind_wkt(ds, _export_wkt(use))


def stamp_file(path, wkt):
    """Reopen `path` and write DWR_SRS_WKT (and SetSpatialRef / 2-D GeoKeys) so a
    later Open with PAM off still has the CRS. Retries a brief lock (Windows
    antivirus, another handle). Logs and returns when the file cannot be updated
    (read-only, missing)."""
    srs = _as_srs(wkt)
    if srs is None or not path:
        return
    from osgeo import gdal
    attempts = 3 if sys.platform == "win32" else 2
    last, ds = None, None
    for i in range(attempts):
        try:
            ds = gdal.Open(os.fspath(path), gdal.GA_Update)
            if ds is not None:
                break
            last = "gdal.Open returned None"
        except Exception as e:                           # noqa
            last = e
            ds = None
        if i + 1 < attempts:
            time.sleep(0.05 * (i + 1))
    if ds is None:
        warnings.warn("geotiff_crs.stamp_file: could not update {}: {}".format(
            path, last), RuntimeWarning, stacklevel=2)
        return
    try:
        set_srs(ds, srs)
        ds.FlushCache()
    except Exception as e:                               # noqa
        warnings.warn("geotiff_crs.stamp_file: failed to stamp {}: {}".format(
            path, e), RuntimeWarning, stacklevel=2)
    ds = None


def _wrap_open(mod):
    orig = getattr(mod, "open_raster", None)
    if orig is None or getattr(orig, "_dwr_srs_restore", False):
        return
    def open_raster(path, update=False):
        ds = orig(path, update=update)
        # Update opens can FlushCache (tag_result_unit). Restoring a 3-axis
        # projected CRS onto that handle would write it back; GeoTIFF then
        # drops it on close. Restore is in-memory, for read-only opens only.
        if update:
            return ds
        return restore_srs(ds)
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
    (stamp the WKT into the file). Idempotent. No-op if Boann is not importable.
    Process-wide: other plugins in this QGIS session see the wrap too."""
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
