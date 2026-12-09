"""3.156.0: culvert notches. A known invert below its end cell's bed gets a graded ditch cut into
the HEC-RAS terrain (not a pit, not through the road), so the culvert keeps its real level."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import hecras_notch as hn
from nd_breach_runner.tests.registry import need_osgeo, test

PIX = 5.0
X0, Y0 = 0.0, 1000.0           # top-left; 200 x 200 pixels = 1000 x 1000 ft
FLOOR, ROAD = 1000.0, 1006.0


class _U:
    len_name = "ft"

    @staticmethod
    def from_ft(v):
        return v


def _tif(path):
    need_osgeo()
    from osgeo import gdal
    gdal.UseExceptions()
    z = np.full((200, 200), FLOOR, np.float32)
    ys = Y0 - (np.arange(200) + 0.5) * PIX
    z[(ys > 480) & (ys < 520), :] = ROAD                 # road fill along y = 500
    ds = gdal.GetDriverByName("GTiff").Create(path, 200, 200, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((X0, PIX, 0, Y0, 0, -PIX))
    ds.GetRasterBand(1).SetNoDataValue(-9999.0)
    ds.GetRasterBand(1).WriteArray(z)
    ds = None


def _read(path, xy):
    from osgeo import gdal
    a = gdal.Open(path).ReadAsArray()
    return [float(a[int((Y0 - y) / PIX), int((x - X0) / PIX)]) for x, y in xy]


def _conns(seat):
    return [{"name": "NBI 1", "culvert": {
        "inv_up": 998.0, "inv_dn": 997.8, "length": 40.0, "rise": 3.0, "span": 4.0,
        "barrels": 2, "seat": seat, "gis": [((500.0, 540.0), (500.0, 460.0))]}}]


CHECK = {"NBI 1": {"barrels": [{"cell_min_up": FLOOR, "cell_min_dn": FLOOR}]}}


@test
def hecras_notch_cuts_a_graded_ditch_at_known_inverts_only():
    d = tempfile.mkdtemp()
    try:
        tif = os.path.join(d, "t.tif")
        _tif(tif)
        assert hn.plan(_conns([True, True]), CHECK, 100.0, _U) == []      # guessed: no notch
        assert len(hn.plan(_conns([True, True]), CHECK, 100.0, _U, guesses=True)) == 2
        nplan = hn.plan(_conns([False, False]), CHECK, 100.0, _U)
        assert [n["end"] for n in nplan] == ["up", "dn"] and nplan[0]["below"] == 2.0
        hn.cut(tif, nplan, 100.0, PIX)
        up, dn, road, side, far = _read(tif, [(502.5, 542.5), (502.5, 457.5), (502.5, 500.0),
                                              (540.0, 560.0), (502.5, 900.0)])
        assert abs(up - 998.0) < 0.05 and abs(dn - 997.8) < 0.05, (up, dn)
        assert road == ROAD                                  # no cut through the road fill
        assert side == FLOOR and far == FLOOR                # narrow, and at most 3 cells
        for n in nplan:
            assert 0 < n["cells"] and n["volume"] > 0 and n["cut_max"] <= 2.3, n
            assert n["length"] == 300.0 and n["shape"] == "ramp to ground", n
        # flat ground: the cut fades out along the ramp (no trench deepening away from it)
        a, b = _read(tif, [(502.5, 452.5), (502.5, 302.5)])
        assert a < b < FLOOR, (a, b)
        p = os.path.join(d, "n.geojson")
        assert hn.write_geojson(p, nplan, crs="EPSG:2266") == 2
    finally:
        shutil.rmtree(d)


@test
def hecras_notch_stops_where_the_ground_meets_the_bed_and_skips_small_gaps():
    d = tempfile.mkdtemp()
    try:
        tif = os.path.join(d, "t.tif")
        _tif(tif)
        from osgeo import gdal
        ds = gdal.Open(tif, gdal.GA_Update)
        a = ds.ReadAsArray()
        ys = Y0 - (np.arange(200) + 0.5) * PIX
        a[ys < 400, :] = 997.0                               # a ditch 60 ft below the outlet
        ds.GetRasterBand(1).WriteArray(a)
        ds = None
        nplan = [n for n in hn.plan(_conns([False, False]), CHECK, 100.0, _U) if n["end"] == "dn"]
        hn.cut(tif, nplan, 100.0, PIX)
        assert nplan[0]["length"] <= 65.0 and nplan[0]["shape"] == "graded to a ditch", nplan[0]
        small = {"NBI 1": {"barrels": [{"cell_min_up": 998.3, "cell_min_dn": 998.1}]}}
        assert hn.plan(_conns([False, False]), small, 100.0, _U) == []    # under 0.5 ft
        assert hn.notch_on({}) and not hn.notch_on({hn.NOTCH_ENV: "0"})
        assert not hn.notch_guess({}) and hn.notch_guess({hn.NOTCH_GUESS_ENV: "1"})
    finally:
        shutil.rmtree(d)
