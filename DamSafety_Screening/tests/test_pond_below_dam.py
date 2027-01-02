"""Tool 3 takes the reservoir behind the dam, not the water body nearest the dam point when that is a
pond at the foot of the dam or a sliver that covers no terrain cell (damsuite-core pick_water_body).

A 10 m dam (crest 510 m), a lake at 507 m from 25 m upstream, a 30 x 30 m pond at 499.5 m from 20 m
downstream. The pond used to give 9,357 m3 in place of the lake's 603,295 m3."""
import os
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(PLUGIN))
sys.path.insert(0, HERE)
from _optional import need  # noqa: E402
need("scipy", "storage.estimate_storage uses scipy.ndimage")

from osgeo import gdal  # noqa: E402
from qgis.core import (QgsGeometry, QgsPointXY, QgsProcessingContext,  # noqa: E402
                       QgsProcessingFeedback, make_layer)
from nd_dam_screening.algorithms.estimate_storage import EstimateStorage  # noqa: E402

D, S = "double", "string"
CELL, N = 5.0, 300
LAKE = [(-135, 25), (135, 25), (0, 690), (-135, 25)]
POND = [(-15, -20), (15, -20), (15, -50), (-15, -50), (-15, -20)]
SLIVER = [(1, 21), (2, 21), (2, 22), (1, 22), (1, 21)]


def _dem(path, hole=False):
    xs = CELL * (np.arange(N) + 0.5) - 750.0
    x, y = np.meshgrid(xs, -xs)
    z = 500.0 + 0.01 * y + 0.05 * np.abs(x)
    z = np.where(np.abs(y) <= 10, np.maximum(z, 510.0), z)
    z = np.where(y > 10, np.maximum(z, 507.0), z)
    z[(np.abs(x) < 15) & (y > -50) & (y < -20)] = 499.5
    if hole:
        z[(np.abs(x) < 60) & (np.abs(y) < 60)] = -9999.0
    ds = gdal.GetDriverByName("GTiff").Create(path, N, N, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((-750.0, CELL, 0.0, 750.0, 0.0, -CELL))
    ds.GetRasterBand(1).WriteArray(z)
    ds.FlushCache()


def _run(water, inv_norm=0.0, inv_max=0.0, hole=False):
    work = tempfile.mkdtemp(prefix="pond_")
    _dem(os.path.join(work, "dam_DWR-1.tif"), hole)
    dams = make_layer([("dam_id", S), ("height_m", D), ("inv_max_m3", D), ("inv_norm_m3", D)],
                      [(QgsGeometry.fromPointXY(QgsPointXY(0.0, 0.0)),
                        dict(dam_id="DWR-1", height_m=10.0, inv_max_m3=inv_max, inv_norm_m3=inv_norm))],
                      "point", "dams")
    wbs = make_layer([("name", S)], [(QgsGeometry.fromPolygonXY([[QgsPointXY(*p) for p in ring]]),
                                      {"name": "w"}) for ring in water], "polygon", "wb")
    ctx, fb = QgsProcessingContext(), QgsProcessingFeedback()
    res = EstimateStorage().run_mock(
        dict(DAMS=ctx.add(dams), WB=ctx.add(wbs), DEMDIR=work, SEARCH_FT=500.0, SHAPE=1.0,
             CURVES=os.path.join(work, "curves"), OUT="memory:"), ctx, fb)
    return list(ctx.layers[res["OUT"]].getFeatures())[0], fb.warnings


def test_a_nearer_pond_or_sliver_does_not_replace_the_lake():
    for storage in ({}, {"inv_norm": 6e5, "inv_max": 1.2e6}):
        alone, _w = _run([LAKE], **storage)
        assert alone["est_pool_m"] == 507.0 and alone["cal_total_m3"] > 5e5, alone["stor_notes"]
        for nearer in (POND, SLIVER):
            row, warnings = _run([nearer, LAKE], **storage)
            for k in ("est_pool_m", "est_crest_m", "cal_total_m3", "stor_used_m3", "stor_conf"):
                assert row[k] == alone[k], (k, row[k], alone[k], row["stor_notes"])
            assert "passed over" in row["stor_notes"], row["stor_notes"]
            assert any("DWR-1" in w and "passed over" in w for w in warnings), warnings


def test_the_only_pond_is_kept_and_named():
    row, warnings = _run([POND])
    assert row["est_pool_m"] == 499.5 and "may be below it" in row["stor_notes"], row["stor_notes"]
    assert any("check the reservoir" in w for w in warnings), warnings


def test_a_sliver_alone_gives_the_inventory_curve():
    row, _w = _run([SLIVER], inv_max=1.2e6)
    assert (row["stor_method"], row["stor_conf"]) == ("inventory curve", "low"), row["stor_notes"]
    assert abs(row["cal_total_m3"] - 1.2e6) < 1, row["cal_total_m3"]
    assert _run([SLIVER])[0]["stor_method"] == "none"


def test_a_no_data_hole_over_the_dam_and_its_water_body_gives_no_made_up_curve():
    row, _w = _run([POND], inv_max=1.2e6, hole=True)
    assert row["stor_method"] == "none" and row["est_pool_m"] is None, row["stor_notes"]
    assert "no-data" in row["stor_notes"], row["stor_notes"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok  ", name)
    print("test_pond_below_dam: all passed")
