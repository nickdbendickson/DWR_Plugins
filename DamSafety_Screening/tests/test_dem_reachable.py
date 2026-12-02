"""0.68.0, with real GDAL (installer test 2026-12-01, Absaraka on an Intel iMac): the DEM was a .vrt whose
source tiles sat on an external drive that was not plugged in. The .vrt file itself was there, so preflight's
'Local LiDAR DEM' check (it counted files) said OK, tool 2 warped it into a clip that was all NoData, and the
next run reused that clip as 'already cached'.

  1. preflight._dem_reachable: a .vrt with its tiles on disk is reachable; with one tile gone it is not, and the
     reason names the tile and asks whether the drive is mounted; a GeoTIFF is reachable; a file that is not a
     raster is not. The same holds on a GDAL that leaves a missing source out of GetFileList() (GDAL 3.4, the
     QGIS 3.34 LTR image), because the .vrt's own source list is read too.
  2. The 'Local LiDAR DEM' check FAILs on that .vrt, as local_dem itself and as the .vrt in a local DEM folder.
  3. terrain_cache._clip_has_ground on real GeoTIFFs: ground, all NoData, and what gdal.Warp leaves behind when
     the .vrt's tiles are gone (no file or an all-NoData file: neither may be cached).

The mock GDAL of the other tests cannot hold a .vrt with a missing source, so this one needs GDAL (the QGIS
Python) and prints SKIP otherwise.

    python3 DamSafety_Screening/tests/test_dem_reachable.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import _optional  # noqa: E402
_optional.need("osgeo", "builds a real .vrt over GeoTIFF tiles")
import numpy as np  # noqa: E402
from osgeo import gdal, osr  # noqa: E402  (the real GDAL: imported BEFORE the mock folder goes on the path)

sys.path.insert(0, os.path.join(HERE, "qgis_mock"))       # for the qgis mock only; osgeo stays the real one
from nd_dam_screening.core import preflight as pf, workflow as wf  # noqa: E402
from nd_dam_screening.algorithms.terrain_cache import _clip_has_ground  # noqa: E402

assert hasattr(gdal, "BuildVRT") and hasattr(gdal, "VersionInfo"), "this test must run on the real GDAL"
gdal.UseExceptions()


def tif(path, x0, z, nodata=-9999.0, n=8):
    s = osr.SpatialReference()
    s.ImportFromEPSG(26914)
    ds = gdal.GetDriverByName("GTiff").Create(path, n, n, 1, gdal.GDT_Float32)
    ds.SetProjection(s.ExportToWkt())
    ds.SetGeoTransform((x0, 10.0, 0.0, 5200000.0, 0.0, -10.0))
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(nodata)
    b.WriteArray(np.full((n, n), z, dtype="float32"))
    ds = None
    return path


class Net(pf.Env):
    def url_ok(self, url):
        return True, "answered"


def local_check(work, S):
    rows = [c for c in pf.run_checks(work, S, env=Net()) if c["title"] == "Local LiDAR DEM"]
    assert len(rows) == 1, rows
    return rows[0]


tmp = tempfile.mkdtemp(prefix="demreach_")
try:
    ssd = os.path.join(tmp, "ssd")                       # stands for the external drive
    dem = os.path.join(tmp, "dem")                       # the folder the .vrt lives in (on the computer)
    work = os.path.join(tmp, "work")
    for d in (ssd, dem, work):
        os.makedirs(d)
    a = tif(os.path.join(ssd, "a.tif"), 620000.0, 300.0)
    b = tif(os.path.join(ssd, "b.tif"), 620080.0, 301.0)
    vrt = os.path.join(dem, "ND_1m.vrt")
    v = gdal.BuildVRT(vrt, [a, b])
    v.FlushCache()
    v = None

    # ---- 1. reachable or not
    ok, why = pf._dem_reachable(vrt)
    assert ok and why == "", (ok, why)
    ok, why = pf._dem_reachable(a)
    assert ok and why == "", (ok, why)
    S = dict(wf.DEFAULT_SETTINGS, terrain_source=1)
    assert local_check(work, dict(S, local_dem=vrt))["status"] == pf.OK
    assert local_check(work, dict(S, local_dem=dem))["status"] == pf.OK

    clip_ok = os.path.join(tmp, "clip_ok.tif")
    gdal.Warp(clip_ok, vrt, dstNodata=-9999)
    assert _clip_has_ground(gdal, clip_ok)

    os.remove(b)                                         # one tile gone
    ok, why = pf._dem_reachable(vrt)
    assert not ok and "1 of its source tiles" in why and "b.tif" in why and "drive mounted" in why, (ok, why)
    os.remove(a)                                         # the drive is unplugged: every tile gone
    ok, why = pf._dem_reachable(vrt)
    assert not ok and "2 of its source tiles" in why and "drive mounted" in why, (ok, why)

    # GDAL up to 3.4 (the QGIS 3.34 LTR image in CI: 3.4.1) leaves a source that is not on disk OUT of
    # GetFileList(), so the check may not depend on it. That GDAL is played here on any GDAL: the same .vrt, with a
    # file list that only names what exists. The .vrt's own SourceFilename entries still give the tiles away.
    assert sorted(os.path.basename(f) for f in pf._vrt_sources(vrt)) == ["a.tif", "b.tif"], pf._vrt_sources(vrt)

    class OldGdalDataset:
        def __init__(self, ds):
            self._ds = ds

        def GetFileList(self):
            return [f for f in (self._ds.GetFileList() or []) if os.path.exists(f)]

        def __getattr__(self, name):
            return getattr(self._ds, name)

    real_open = gdal.Open
    gdal.Open = lambda p, *a: OldGdalDataset(real_open(p, *a))
    try:
        ok, why = pf._dem_reachable(vrt)
        assert not ok and "2 of its source tiles" in why and "drive mounted" in why, (ok, why)
    finally:
        gdal.Open = real_open
    # sources that are not local files are never looked for; a .vrt inside a .vrt is followed
    outer = os.path.join(dem, "outer.vrt")
    with open(outer, "w") as fh:
        fh.write('<VRTDataset rasterXSize="16" rasterYSize="8"><VRTRasterBand dataType="Float32" band="1">'
                 '<SimpleSource><SourceFilename relativeToVRT="1">ND_1m.vrt</SourceFilename></SimpleSource>'
                 '<SimpleSource><SourceFilename relativeToVRT="0">/vsicurl/https://example.org/x.tif</SourceFilename>'
                 '</SimpleSource><SimpleSource><SourceFilename relativeToVRT="0">NETCDF:"f.nc":z</SourceFilename>'
                 '</SimpleSource></VRTRasterBand></VRTDataset>')
    got = sorted(os.path.basename(f) for f in pf._vrt_sources(outer))
    assert got == ["ND_1m.vrt", "a.tif", "b.tif"], got
    assert pf._vrt_sources(os.path.join(tmp, "nowhere.vrt")) == []

    notraster = os.path.join(tmp, "notes.tif")
    with open(notraster, "w") as fh:
        fh.write("not a raster")
    ok, why = pf._dem_reachable(notraster)
    assert not ok and "could not open" in why, (ok, why)
    print("OK _dem_reachable")

    # ---- 2. preflight says so before anything runs
    for ref in (vrt, dem):
        c = local_check(work, dict(S, local_dem=ref))
        assert c["status"] == pf.FAIL and "drive mounted" in c["detail"] and "Mount the drive" in c["fix"], c
    print("OK preflight 'Local LiDAR DEM'")

    # ---- 3. what may be kept as a cached clip
    assert _clip_has_ground(gdal, clip_ok)               # made while the tiles were there
    nodata = tif(os.path.join(tmp, "nodata.tif"), 620000.0, -9999.0)
    assert not _clip_has_ground(gdal, nodata)
    clip_bad = os.path.join(tmp, "clip_bad.tif")
    try:                                                 # the iMac case: warp the .vrt with its tiles gone
        gdal.Warp(clip_bad, vrt, dstNodata=-9999)
    except Exception:                                    # noqa: BLE001 - some GDAL builds raise, some write NoData
        pass
    assert not _clip_has_ground(gdal, clip_bad), "a clip warped from a .vrt without its tiles must not count"
    assert not _clip_has_ground(gdal, notraster)
    print("OK _clip_has_ground (real GeoTIFFs)")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("OK")
