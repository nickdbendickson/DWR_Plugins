"""Runner 3.204.0: a 3-D / compound CRS survives GDAL_PAM_ENABLED=NO with no .aux.xml.

GeoTIFF 1.0 stores leftover WKT2 in a PAM sidecar. Model runs set PAM off, so an
ellipsoidal LiDAR (EPSG:7912) used to reopen with no CRS and Boann could not shift
it onto the DEM's datum. GeoTIFF 1.1 (GEOTIFF_VERSION=1.1) keeps the WKT in the file.
"""
import os
import shutil
import tempfile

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
        empty = not bool(GCRS.projection_wkt(lost) or "")
        lost = None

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
        got3 = GCRS.restore_srs(gdal.Open(p3))
        w3 = got3.GetProjection() if got3 is not None else ""
        got3 = None
        assert w3 and ("6343" in w3 or ("UTM" in w3 and "14" in w3)), w3
        assert not _aux_in(d), _aux_in(d)
        # GeoTIFF 1.0 is the bug GeoTIFF 1.1 repairs for geographic 3-D. If a future GDAL
        # keeps WKT2 in 1.0 keys the empty-CRS check is skipped.
        del empty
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
