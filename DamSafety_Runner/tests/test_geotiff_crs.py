"""Runner 3.207.0: a 3-D / compound CRS survives GDAL_PAM_ENABLED=NO with no .aux.xml.

GeoTIFF 1.0 stores leftover WKT2 in a PAM sidecar. Model runs set PAM off, so an
ellipsoidal LiDAR (EPSG:7912) used to reopen with no CRS and Boann could not shift
it onto the DEM's datum. GeoTIFF 1.1 (GEOTIFF_VERSION=1.1) keeps the WKT in the file.
"""
import inspect
import os
import shutil
import sys
import tempfile
import types

import numpy as np

from nd_breach_runner.tests.registry import need_osgeo, test


def _gdal():
    need_osgeo()
    from osgeo import gdal, osr
    from nd_breach_runner.core import geotiff_crs as GCRS
    return gdal, osr, GCRS


def _pam_off(gdal):
    old_env, old_cfg = os.environ.get("GDAL_PAM_ENABLED"), gdal.GetConfigOption("GDAL_PAM_ENABLED")
    os.environ["GDAL_PAM_ENABLED"] = "NO"
    gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")
    return old_env, old_cfg


def _pam_restore(gdal, old_env, old_cfg):
    if old_env is None:
        os.environ.pop("GDAL_PAM_ENABLED", None)
    else:
        os.environ["GDAL_PAM_ENABLED"] = old_env
    gdal.SetConfigOption("GDAL_PAM_ENABLED", old_cfg)


def _aux_in(folder):
    found = []
    for root, _dirs, files in os.walk(folder):
        found.extend(os.path.join(root, f) for f in files if f.endswith(".aux.xml"))
    return found


@test
def projection_wkt_without_osgeo_uses_getprojection():
    """The stub suite has no osgeo. GdalTerrain still checks the CRS via
    projection_wkt; restore must not ImportError."""
    from nd_breach_runner.core import geotiff_crs as GCRS
    ds = types.SimpleNamespace(GetProjection=lambda: 'PROJCS["UTM14N"]')
    saved = {k: sys.modules.get(k) for k in ("osgeo", "osgeo.osr", "osgeo.gdal")}
    for k in saved:
        sys.modules[k] = None
    try:
        assert GCRS.projection_wkt(ds) == 'PROJCS["UTM14N"]'
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


@test
def projection_wkt_keeps_unparseable_getprojection():
    """Stub GdalTerrain uses PROJCS['UTM14N']. QGIS GDAL SetFromUserInput raises
    'missing CONVERSION node'; restore must not crash GdalTerrain.
    Restore the previous exception mode: since GDAL 3.7, osr.UseExceptions
    also turns exceptions on for gdal and ogr, which later tests must not inherit."""
    from nd_breach_runner.core import geotiff_crs as GCRS
    mods = []
    try:
        from osgeo import gdal, ogr, osr
        mods = [m for m in (gdal, ogr, osr) if hasattr(m, "GetUseExceptions")]
    except ImportError:
        pass
    saved = [m.GetUseExceptions() for m in mods]
    try:
        if mods:
            osr.UseExceptions()
        ds = types.SimpleNamespace(GetProjection=lambda: 'PROJCS["UTM14N"]')
        assert GCRS.projection_wkt(ds) == 'PROJCS["UTM14N"]'
    finally:
        for m, on in zip(mods, saved):
            (m.UseExceptions if on else m.DontUseExceptions)()


@test
def restore_srs_getprojection_has_third_axis_when_setspatialref_is_refused():
    """QGIS 3.34 LTR GTiff read-only: SetSpatialRef is ERROR 6 and leaves 2-D GeoKeys.
    Boann's crest burn reads GetProjection(); that must still be the 3-D DWR_SRS_WKT."""
    gdal, osr, GCRS = _gdal()
    s2 = osr.SpatialReference()
    s2.SetFromUserInput("EPSG:2265")
    s3 = s2.Clone()
    s3.PromoteTo3D()
    w3 = GCRS._export_wkt(s3)
    assert "ellipsoidal" in w3.lower() or GCRS._axis_count(s3) >= 3, w3

    class Fake:
        def GetProjection(self):
            return s2.ExportToWkt()

        def GetSpatialRef(self):
            return s2

        def GetMetadataItem(self, key):
            return w3 if key == GCRS.SRS_META else None

        def SetSpatialRef(self, _srs):
            return 1

    fake = Fake()
    ds = GCRS.restore_srs(fake)
    assert ds is fake
    proj = ds.GetProjection() or ""
    srs = ds.GetSpatialRef()
    assert "ellipsoidal" in proj.lower() or (srs is not None and GCRS._axis_count(srs) >= 3), proj
    GCRS.install_boann_geotiff11()
    from DamSafety_Core.boann.grid import gdalsafe as GS
    orig = GS.open_raster

    def refuse_then_open(path, update=False):
        real = orig(path, update=update)
        if update or real is None:
            return real
        real.SetSpatialRef = lambda _s: 1
        return GCRS.restore_srs(real)

    old_env, old_cfg = _pam_off(gdal)
    d = tempfile.mkdtemp(prefix="pam_bind_")
    try:
        path = os.path.join(d, "ft3.tif")
        t = gdal.GetDriverByName("GTiff").Create(path, 4, 4, 1, gdal.GDT_Float32,
                                                 options=GCRS.create_options())
        t.SetGeoTransform((0.0, 10.0, 0.0, 40.0, 0.0, -10.0))
        GCRS.set_srs(t, s3)
        t.GetRasterBand(1).WriteArray(np.zeros((4, 4), np.float32))
        t.FlushCache()
        t = None
        GS.open_raster = refuse_then_open
        opened = GS.open_raster(path)
        got = opened.GetProjection() if opened is not None else ""
        opened = None
        assert got and ("ellipsoidal" in got.lower() or "2265" in got or "North Dakota" in got), got
        assert not _aux_in(d), _aux_in(d)
    finally:
        GS.open_raster = orig
        shutil.rmtree(d, True)
        _pam_restore(gdal, old_env, old_cfg)


@test
def restore_srs_handle_is_accepted_by_warp_and_translate():
    """A Python wrapper around the dataset breaks gdal.Warp (crest.fine_max) and
    gdal.Translate (fill_gaps). An in-memory VRT changes GetDriver().ShortName
    so Download DEM facts that expect GTiff reject a valid unit record.
    Restore must keep the opened GeoTIFF."""
    gdal, osr, GCRS = _gdal()
    s2 = osr.SpatialReference()
    s2.SetFromUserInput("EPSG:26914")
    s3 = s2.Clone()
    s3.PromoteTo3D()
    old_env, old_cfg = _pam_off(gdal)
    d = tempfile.mkdtemp(prefix="pam_warp_")
    try:
        path = os.path.join(d, "src.tif")
        t = gdal.GetDriverByName("GTiff").Create(path, 4, 4, 1, gdal.GDT_Float32,
                                                 options=GCRS.create_options())
        t.SetGeoTransform((500000.0, 10.0, 0.0, 5200000.0, 0.0, -10.0))
        GCRS.set_srs(t, s3)
        t.GetRasterBand(1).WriteArray(np.zeros((4, 4), np.float32))
        t.FlushCache()
        t = None
        src = gdal.Open(path, gdal.GA_ReadOnly)
        bound = GCRS.restore_srs(src)
        assert bound is src
        drv = bound.GetDriver().ShortName if bound.GetDriver() is not None else ""
        assert drv == "GTiff", drv
        wp = gdal.Warp(os.path.join(d, "w.tif"), bound, dstSRS="EPSG:26914")
        assert wp is not None, "Warp refused the restored handle"
        wp = None
        tr = gdal.Translate(os.path.join(d, "t.tif"), bound)
        assert tr is not None, "Translate refused the restored handle"
        tr = None
        src = None
        assert not _aux_in(d), _aux_in(d)
    finally:
        shutil.rmtree(d, True)
        _pam_restore(gdal, old_env, old_cfg)


@test
def geotiff11_keeps_ellipsoidal_crs_with_pam_off_and_writes_no_aux_xml():
    """EPSG:7912 written with GeoTIFF 1.1 reopens under GDAL_PAM_ENABLED=NO with its CRS,
    and the folder has no .aux.xml. The same write as GeoTIFF 1.0 loses the CRS (the bug)."""
    gdal, osr, GCRS = _gdal()
    old_env, old_cfg = _pam_off(gdal)
    d = tempfile.mkdtemp(prefix="pam_crs_")
    try:
        s = osr.SpatialReference()
        s.ImportFromEPSG(7912)
        a = np.full((8, 8), 302.0, np.float32)
        gt = (500000.0, 10.0, 0.0, 5200000.0, 0.0, -10.0)

        p10 = os.path.join(d, "v10.tif")
        t = gdal.GetDriverByName("GTiff").Create(p10, 8, 8, 1, gdal.GDT_Float32)
        t.SetGeoTransform(gt)
        t.SetProjection(s.ExportToWkt(["FORMAT=WKT2_2019"]))
        t.GetRasterBand(1).WriteArray(a)
        t.FlushCache()
        t = None
        lost = gdal.Open(p10)
        w10 = GCRS.projection_wkt(lost) or ""
        empty10 = not bool(w10)
        lost = None
        # Record what GeoTIFF 1.0 kept on this GDAL with PAM off. Do not require
        # empty: GDAL 3.8.5 kept EPSG:7912 (and compound 26914+5773); only a
        # 3-axis projected CRS was lost. Print so each GDAL shows what 1.1 adds.
        print("GeoTIFF 1.0 EPSG:7912 PAM off: empty={} wkt={}".format(
            empty10, (w10[:80] + "...") if len(w10) > 80 else w10))

        p11 = os.path.join(d, "v11.tif")
        t = gdal.GetDriverByName("GTiff").Create(p11, 8, 8, 1, gdal.GDT_Float32,
                                                 options=GCRS.create_options())
        t.SetGeoTransform(gt)
        GCRS.set_srs(t, s)
        t.GetRasterBand(1).WriteArray(a)
        t.FlushCache()
        t = None
        got = gdal.Open(p11)
        wkt = GCRS.projection_wkt(got)
        got = None
        assert wkt and ("7912" in wkt or "ITRF" in wkt.upper() or "ELLIPS" in wkt.upper()), wkt
        assert not _aux_in(d), _aux_in(d)

        # A 3-axis projected CRS (GeoTIFF 1.1 still drops it on close): metadata restores it.
        s3 = osr.SpatialReference()
        s3.SetFromUserInput("EPSG:6343")
        s3.PromoteTo3D()
        p3 = os.path.join(d, "v3d.tif")
        t = gdal.GetDriverByName("GTiff").Create(p3, 8, 8, 1, gdal.GDT_Float32,
                                                 options=GCRS.create_options())
        t.SetGeoTransform(gt)
        GCRS.set_srs(t, s3)
        t.GetRasterBand(1).WriteArray(a)
        t.FlushCache()
        t = None
        # Plain Open (QGIS / gdalinfo) must still see the 2-D GeoKeys.
        plain3 = gdal.Open(p3)
        p3_wkt = (plain3.GetProjection() or "") if plain3 is not None else ""
        assert p3_wkt and ("6343" in p3_wkt or ("UTM" in p3_wkt and "14" in p3_wkt)), p3_wkt
        got3 = GCRS.restore_srs(plain3)
        w3 = got3.GetProjection() if got3 is not None else ""
        got3 = None
        assert w3 and ("6343" in w3 or ("UTM" in w3 and "14" in w3)), w3
        assert not _aux_in(d), _aux_in(d)

        # GeoTIFF 1.0, 3-axis projected, no DWR_SRS_WKT: the CRS that 1.1 + metadata keep.
        p10_3 = os.path.join(d, "v10_3d.tif")
        t = gdal.GetDriverByName("GTiff").Create(p10_3, 8, 8, 1, gdal.GDT_Float32)
        t.SetGeoTransform(gt)
        t.SetProjection(s3.ExportToWkt(["FORMAT=WKT2_2019"]))
        t.GetRasterBand(1).WriteArray(a)
        t.FlushCache()
        t = None
        lost3 = gdal.Open(p10_3)
        w10_3 = (lost3.GetProjection() or "") if lost3 is not None else ""
        lost3 = None
        print("GeoTIFF 1.0 EPSG:6343 3-D PAM off: empty={} wkt={}".format(
            not bool(w10_3), (w10_3[:80] + "...") if len(w10_3) > 80 else w10_3))
        # This is the case GeoTIFF 1.1 cannot store in keys either; the 2-D GeoKeys
        # + DWR_SRS_WKT path above is what keeps it. Do not require 1.0 to be empty.
    finally:
        shutil.rmtree(d, True)
        _pam_restore(gdal, old_env, old_cfg)


@test
def boann_write_geotiff_wrap_keeps_compound_crs_with_pam_off():
    """Boann's _write_geotiff, after install_boann_geotiff11, keeps VERT_CS on reopen
    with PAM off and writes no .aux.xml."""
    gdal, osr, GCRS = _gdal()
    GCRS.install_boann_geotiff11()
    from nd_breach_runner.core.metalterrain import condition as C
    old_env, old_cfg = _pam_off(gdal)
    d = tempfile.mkdtemp(prefix="pam_boann_")
    try:
        s = osr.SpatialReference()
        s.SetFromUserInput("EPSG:26914+5773")
        wkt = s.ExportToWkt()
        path = os.path.join(d, "dem.tif")
        C._write_geotiff(path, np.full((6, 6), 300.0),
                         (500000.0, 10.0, 0.0, 5200000.0, 0.0, -10.0), wkt, unit="m")
        ds = GCRS.restore_srs(gdal.Open(path))
        back = ds.GetProjection() if ds is not None else ""
        ds = None
        assert back, "Boann GeoTIFF lost its CRS with PAM off"
        b = osr.SpatialReference()
        b.ImportFromWkt(back)
        assert b.GetAttrValue("VERT_CS") or "5773" in back or "EGM96" in back.upper(), back
        assert not _aux_in(d), _aux_in(d)
    finally:
        shutil.rmtree(d, True)
        _pam_restore(gdal, old_env, old_cfg)


@test
def restore_srs_ignores_warp_copied_dwr_srs_wkt_from_another_crs():
    """Warp copies DWR_SRS_WKT from the source. That leftover must not replace the
    output's own CRS, and stamp_file after a reproject rewrites it to the dest."""
    gdal, osr, GCRS = _gdal()
    old_env, old_cfg = _pam_off(gdal)
    d = tempfile.mkdtemp(prefix="pam_warp_")
    try:
        src_srs = osr.SpatialReference()
        src_srs.ImportFromEPSG(26914)
        dst_srs = osr.SpatialReference()
        dst_srs.ImportFromEPSG(2265)
        a = np.full((8, 8), 300.0, np.float32)
        gt = (500000.0, 10.0, 0.0, 5200000.0, 0.0, -10.0)
        src = os.path.join(d, "src.tif")
        t = gdal.GetDriverByName("GTiff").Create(src, 8, 8, 1, gdal.GDT_Float32,
                                                 options=GCRS.create_options())
        t.SetGeoTransform(gt)
        GCRS.set_srs(t, src_srs)
        t.GetRasterBand(1).WriteArray(a)
        t.FlushCache()
        t = None
        dst = os.path.join(d, "dst.tif")
        gdal.Warp(dst, src, dstSRS="EPSG:2265",
                  creationOptions=GCRS.create_options("COMPRESS=DEFLATE"))
        copied = gdal.Open(dst)
        meta = (copied.GetMetadataItem(GCRS.SRS_META) or "") if copied is not None else ""
        copied = None
        # Warp may copy 26914 into DWR_SRS_WKT. restore_srs must keep 2265.
        if "26914" in meta or "NAD83" in meta.upper():
            ds = GCRS.restore_srs(gdal.Open(dst))
            w = ds.GetProjection() if ds is not None else ""
            ds = None
            assert "2265" in w or "North Dakota" in w or "ftUS" in w or "2265" in (w or ""), w
            assert "26914" not in w, w
        GCRS.stamp_file(dst, dst_srs)
        stamped = gdal.Open(dst)
        meta2 = (stamped.GetMetadataItem(GCRS.SRS_META) or "") if stamped is not None else ""
        stamped = None
        assert "2265" in meta2 or "North Dakota" in meta2, meta2
        assert not _aux_in(d), _aux_in(d)
    finally:
        shutil.rmtree(d, True)
        _pam_restore(gdal, old_env, old_cfg)


@test
def restore_srs_does_not_replace_an_existing_compound_crs():
    """A leftover DWR_SRS_WKT with the same horizontal CRS must not overwrite a
    compound / 3-D CRS already stored in the file (Warp copying metadata)."""
    gdal, osr, GCRS = _gdal()
    old_env, old_cfg = _pam_off(gdal)
    d = tempfile.mkdtemp(prefix="pam_vert_")
    try:
        file_srs = osr.SpatialReference()
        file_srs.SetFromUserInput("EPSG:26914+5773")
        ellip = osr.SpatialReference()
        ellip.SetFromUserInput("EPSG:26914")
        ellip.PromoteTo3D()
        path = os.path.join(d, "compound.tif")
        t = gdal.GetDriverByName("GTiff").Create(path, 6, 6, 1, gdal.GDT_Float32,
                                                 options=GCRS.create_options())
        t.SetGeoTransform((500000.0, 10.0, 0.0, 5200000.0, 0.0, -10.0))
        GCRS.set_srs(t, file_srs)
        t.SetMetadataItem(GCRS.SRS_META, ellip.ExportToWkt())
        t.GetRasterBand(1).WriteArray(np.full((6, 6), 300.0, np.float32))
        t.FlushCache()
        t = None
        ds = GCRS.restore_srs(gdal.Open(path))
        back = ds.GetProjection() if ds is not None else ""
        ds = None
        assert back, back
        b = osr.SpatialReference()
        b.ImportFromWkt(back)
        assert b.GetAttrValue("VERT_CS") or "5773" in back or "EGM96" in back.upper(), back
        assert "ellipsoidal height" not in back.lower(), back
        assert not _aux_in(d), _aux_in(d)
    finally:
        shutil.rmtree(d, True)
        _pam_restore(gdal, old_env, old_cfg)


@test
def update_open_does_not_restore_srs_before_flush():
    """Wrapped open_raster(update=True) must not restore a 3-axis CRS onto a
    handle that later FlushCache (tag_result_unit)."""
    gdal, osr, GCRS = _gdal()
    GCRS.install_boann_geotiff11()
    from DamSafety_Core.damsuite import gdalsafe as GS
    old_env, old_cfg = _pam_off(gdal)
    d = tempfile.mkdtemp(prefix="pam_upd_")
    try:
        s3 = osr.SpatialReference()
        s3.SetFromUserInput("EPSG:6343")
        s3.PromoteTo3D()
        path = os.path.join(d, "v3d.tif")
        t = gdal.GetDriverByName("GTiff").Create(path, 4, 4, 1, gdal.GDT_Float32,
                                                 options=GCRS.create_options())
        t.SetGeoTransform((500000.0, 10.0, 0.0, 5200000.0, 0.0, -10.0))
        GCRS.set_srs(t, s3)
        t.GetRasterBand(1).WriteArray(np.zeros((4, 4), np.float32))
        t.FlushCache()
        t = None
        src = inspect.getsource(GS.open_raster)
        assert "if update" in src and "restore_srs" in src, src
        ds = GS.open_raster(path, update=True)
        ds.GetRasterBand(1).SetUnitType("ft")
        ds.FlushCache()
        ds = None
        plain = gdal.Open(path)
        w = (plain.GetProjection() or "") if plain is not None else ""
        plain = None
        assert w and ("6343" in w or ("UTM" in w and "14" in w)), w
        assert not _aux_in(d), _aux_in(d)
    finally:
        shutil.rmtree(d, True)
        _pam_restore(gdal, old_env, old_cfg)


@test
def fill_gaps_keeps_3axis_projected_crs_with_pam_off():
    """Read-only open restores a 3-axis projected CRS; Translate of that handle
    used to write a GeoTIFF with no GeoKeys. fill_gaps stamps 2-D keys + DWR_SRS_WKT."""
    gdal, osr, GCRS = _gdal()
    GCRS.install_boann_geotiff11()
    from nd_breach_runner.core import gdal_io
    old_env, old_cfg = _pam_off(gdal)
    d = tempfile.mkdtemp(prefix="pam_fill_")
    try:
        s3 = osr.SpatialReference()
        s3.SetFromUserInput("EPSG:6343")
        s3.PromoteTo3D()
        src = os.path.join(d, "holes.tif")
        a = np.full((8, 8), 300.0, np.float32)
        a[3:5, 3:5] = -9999.0
        t = gdal.GetDriverByName("GTiff").Create(src, 8, 8, 1, gdal.GDT_Float32,
                                                 options=GCRS.create_options())
        t.SetGeoTransform((500000.0, 10.0, 0.0, 5200000.0, 0.0, -10.0))
        GCRS.set_srs(t, s3)
        t.GetRasterBand(1).WriteArray(a)
        t.GetRasterBand(1).SetNoDataValue(-9999.0)
        t.FlushCache()
        t = None
        out = os.path.join(d, "filled.tif")
        r = gdal_io.fill_gaps(src, out, None, 20, 0)
        assert r["cells_filled"] == 4, r
        plain = gdal.Open(out)
        w = (plain.GetProjection() or "") if plain is not None else ""
        restored = GCRS.restore_srs(plain)
        w3 = restored.GetProjection() if restored is not None else ""
        plain = None
        assert w and ("6343" in w or ("UTM" in w and "14" in w)), w
        assert w3 and ("6343" in w3 or ("UTM" in w3 and "14" in w3)), w3
        assert not _aux_in(d), _aux_in(d)
    finally:
        shutil.rmtree(d, True)
        _pam_restore(gdal, old_env, old_cfg)


@test
def fill_gaps_keeps_ellipsoidal_crs_with_pam_off():
    """stamp_file must not rewrite EPSG:7912 as WKT1 (no Geographic 3-D)."""
    gdal, osr, GCRS = _gdal()
    GCRS.install_boann_geotiff11()
    from nd_breach_runner.core import gdal_io
    old_env, old_cfg = _pam_off(gdal)
    d = tempfile.mkdtemp(prefix="pam_fill_7912_")
    try:
        s = osr.SpatialReference()
        s.ImportFromEPSG(7912)
        src = os.path.join(d, "holes.tif")
        a = np.full((8, 8), 302.0, np.float32)
        a[3:5, 3:5] = -9999.0
        t = gdal.GetDriverByName("GTiff").Create(src, 8, 8, 1, gdal.GDT_Float32,
                                                 options=GCRS.create_options())
        t.SetGeoTransform((11.0, 0.0001, 0.0, 48.0, 0.0, -0.0001))
        GCRS.set_srs(t, s)
        t.GetRasterBand(1).WriteArray(a)
        t.GetRasterBand(1).SetNoDataValue(-9999.0)
        t.FlushCache()
        t = None
        out = os.path.join(d, "filled.tif")
        r = gdal_io.fill_gaps(src, out, None, 20, 0)
        assert r["cells_filled"] == 4, r
        ds = gdal.Open(out)
        meta = (ds.GetMetadataItem(GCRS.SRS_META) or "") if ds is not None else ""
        w = GCRS.projection_wkt(ds)
        ds = None
        blob = (meta + " " + w).upper()
        assert "7912" in w or "ITRF" in blob or "ELLIPS" in blob, (w, meta)
        assert "GEOGCS[" not in (meta or "") or "GEOGCRS[" in (meta or "").upper(), meta
        assert not _aux_in(d), _aux_in(d)
    finally:
        shutil.rmtree(d, True)
        _pam_restore(gdal, old_env, old_cfg)


@test
def stamp_file_warns_when_the_geotiff_cannot_be_updated():
    """A read-only file used to fail silently. stamp_file now warns."""
    gdal, osr, GCRS = _gdal()
    import warnings
    d = tempfile.mkdtemp(prefix="pam_ro_")
    try:
        path = os.path.join(d, "ro.tif")
        s = osr.SpatialReference()
        s.ImportFromEPSG(26914)
        t = gdal.GetDriverByName("GTiff").Create(path, 4, 4, 1, gdal.GDT_Float32)
        t.SetGeoTransform((0.0, 10.0, 0.0, 40.0, 0.0, -10.0))
        t.SetProjection(s.ExportToWkt())
        t.GetRasterBand(1).WriteArray(np.zeros((4, 4), np.float32))
        t = None
        os.chmod(path, 0o444)
        with warnings.catch_warnings(record=True):
            warnings.simplefilter("always")
            GCRS.stamp_file(path, s)     # owner can still update on Linux
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            GCRS.stamp_file(os.path.join(d, "no_such.tif"), s)
        assert any("could not update" in str(w.message) for w in caught), caught
    finally:
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass
        shutil.rmtree(d, True)
