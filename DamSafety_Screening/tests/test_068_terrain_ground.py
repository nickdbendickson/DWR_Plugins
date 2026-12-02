"""0.68.0 (installer test 2026-12-01: Absaraka on an Intel iMac whose DEM .vrt pointed at a drive that was not
plugged in, and on a Mac where the screening flood stopped at 8 miles).

  1. terrain_cache._clip_has_ground: a clip is usable terrain only when it opens and holds a real elevation in
     the 3 x 3 cells at its centre (the dam). All NoData, a hole at the dam, NaN there, an unreadable or a
     missing file are not; NoData at the edge only is fine.
  2. preflight._dem_reachable and the 'Local LiDAR DEM' check: a DEM that opens is OK, as a folder of tiles or
     with local_dem set straight to one file; a file GDAL cannot open FAILs and says so.
  3. workflow.reach_limit_ft / defaults("7"): the chain passes tool 7's terrain-clip reach limit (RMAX_FT)
     from the settings keys rmax_ft (wins) or rmax_mi, and nothing when neither is a positive number (tool 7
     keeps its 42,240 ft default).

    python3 DamSafety_Screening/tests/test_068_terrain_ground.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import numpy as np  # noqa: E402
from osgeo import gdal  # noqa: E402  (the mock: a raster is an .npz)
from nd_dam_screening.algorithms.terrain_cache import _clip_has_ground, _no_ground_at_centre  # noqa: E402
from nd_dam_screening.core import preflight as pf, workflow as wf  # noqa: E402

tmp = tempfile.mkdtemp(prefix="ground068_")
try:
    def save(arr, name, nodata=-9999.0):
        p = os.path.join(tmp, name)
        ds = gdal.Dataset(np.asarray(arr, dtype=float), (0, 10, 0, 100, 0, -10), nodata, p)
        ds.FlushCache()
        return p

    # ---- 1. what counts as a clip with ground at the dam
    good = np.full((9, 9), 300.0)
    empty = np.full((9, 9), -9999.0)                       # the iMac clip: every cell NoData
    hole = good.copy(); hole[3:6, 3:6] = -9999.0           # no ground in the 3 x 3 at the dam
    edge = good.copy(); edge[0:2, :] = -9999.0             # NoData at the edge only: usable
    one = empty.copy(); one[4, 4] = 301.5                  # a single real cell at the dam: usable
    nan = good.copy(); nan[3:6, 3:6] = np.nan              # NaN is not ground, with or without a NoData value
    assert _clip_has_ground(gdal, save(good, "good.npz"))
    assert not _clip_has_ground(gdal, save(empty, "empty.npz"))
    assert not _clip_has_ground(gdal, save(hole, "hole.npz"))
    assert _clip_has_ground(gdal, save(edge, "edge.npz"))
    assert _clip_has_ground(gdal, save(one, "one.npz"))
    assert not _clip_has_ground(gdal, save(nan, "nan.npz"))
    assert not _clip_has_ground(gdal, save(nan, "nan_nond.npz", nodata=None))
    assert _clip_has_ground(gdal, save(good, "good_nond.npz", nodata=None))
    assert not _clip_has_ground(gdal, os.path.join(tmp, "missing.npz"))       # never written
    junk = os.path.join(tmp, "junk.npz")
    with open(junk, "w") as fh:
        fh.write("not a raster")
    assert not _clip_has_ground(gdal, junk)                                    # exists, cannot be read
    # the two helpers agree on a hole (the older one decides the 3DEP refill, the new one what may be kept)
    assert _no_ground_at_centre(gdal, os.path.join(tmp, "hole.npz"))
    assert not _no_ground_at_centre(gdal, os.path.join(tmp, "edge.npz"))
    print("OK clip ground check")

    # ---- 2. preflight opens the DEM
    ok, why = pf._dem_reachable(os.path.join(tmp, "good.npz"))
    assert ok and why == "", (ok, why)
    ok, why = pf._dem_reachable(junk)
    assert not ok and "could not open" in why and "junk.npz" in why, (ok, why)
    ok, why = pf._dem_reachable(os.path.join(tmp, "missing.npz"))
    assert not ok and "could not open" in why, (ok, why)

    class Net(pf.Env):
        def url_ok(self, url):
            return True, "answered"

    def local_check(S):
        rows = [c for c in pf.run_checks(W, S, env=Net()) if c["title"] == "Local LiDAR DEM"]
        assert len(rows) == 1, rows
        return rows[0]

    W = os.path.join(tmp, "work")
    os.makedirs(W)
    S = dict(wf.DEFAULT_SETTINGS, terrain_source=1)
    lidar = os.path.join(tmp, "lidar")
    os.makedirs(lidar)
    c = local_check(dict(S, local_dem=lidar))                                 # a folder with no tiles
    assert c["status"] == pf.FAIL and "no DEM tiles" in c["detail"], c
    bad = os.path.join(lidar, "tile_1.tif")
    open(bad, "w").close()                                                    # a 0-byte 'tile': counted as OK before
    c = local_check(dict(S, local_dem=lidar))
    assert c["status"] == pf.FAIL and "could not open" in c["detail"] and "Mount the drive" in c["fix"], c
    os.remove(bad)
    tile = os.path.join(lidar, "tile_1.tif")
    d = gdal.GetDriverByName("GTiff").Create(tile, 4, 4, 1, gdal.GDT_Float32)
    d.GetRasterBand(1).WriteArray(np.full((4, 4), 100.0))
    d.FlushCache()
    d = None
    c = local_check(dict(S, local_dem=lidar))
    assert c["status"] == pf.OK and "1 tile(s)" in c["detail"], c
    c = local_check(dict(S, local_dem=tile))                                  # local_dem set straight to the file
    assert c["status"] == pf.OK, c
    c = local_check(dict(S, local_dem=os.path.join(tmp, "nowhere", "dem.vrt")))   # the drive is not there at all
    assert c["status"] == pf.FAIL, c
    print("OK preflight opens the DEM")

    # ---- 3. the reach limit reaches step 7
    r = wf.reach_limit_ft
    assert r({}) is None and r(None) is None
    assert r({"rmax_mi": 12}) == 63360.0 and r({"rmax_mi": "12.5"}) == 66000.0
    assert r({"rmax_ft": 63360, "rmax_mi": 3}) == 63360.0                     # feet wins
    assert r({"rmax_ft": -5, "rmax_mi": 10}) == 52800.0                       # a bad feet value falls back to miles
    for bad_v in (0, -1, "", "abc", None, float("nan"), float("inf"), True, False):
        assert r({"rmax_mi": bad_v}) is None, bad_v
        assert r({"rmax_ft": bad_v}) is None, bad_v
    assert r({"rmax_ft": 100}) == 1500.0                                      # tool 7's minimum
    S7 = dict(wf.DEFAULT_SETTINGS)
    assert "RMAX_FT" not in wf.defaults("7", W, S7)                           # not set: tool 7's own 8 mi default
    assert "RMAX_FT" not in wf.defaults("7", W, dict(S7, rmax_mi=0))
    assert wf.defaults("7", W, dict(S7, rmax_mi=15))["RMAX_FT"] == 79200.0
    assert wf.defaults("7", W, dict(S7, rmax_ft=50000.0, rmax_mi=15))["RMAX_FT"] == 50000.0
    assert "RMAX_FT" not in wf.defaults("2", W, dict(S7, rmax_mi=15))         # step 7 only
    print("OK reach limit")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("OK")
