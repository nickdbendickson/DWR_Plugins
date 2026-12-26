"""Screening 0.85.0: tool 16 on a long, narrow reservoir and on a depression with water above lower ground.

- A 6 m dam at the end of a 430 m long pool is written to the dam layer with its breach point (up to 0.84 it
  was left out as a 'natural depression').
- A natural depression that is left out although there is lower ground beside it (no_flood is not set) has a reason in 'Water bodies not written' (it was empty) and a warning in the log that names it.
Real GDAL, simulated QGIS: not run in a real QGIS.
"""
import os
import shutil
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from qgis.core import (QgsGeometry, QgsPointXY, QgsProcessingContext,  # noqa: E402
                       QgsProcessingFeedback, make_layer)
from osgeo import gdal, osr  # noqa: E402
sys.path.insert(0, HERE)
import _optional  # noqa: E402
_optional.need("scipy", "reservoir fill / storage")

import _pond_shapes as sh  # noqa: E402
from nd_dam_screening.algorithms.find_ponds import FindPonds  # noqa: E402
from nd_dam_screening.core import ponds as pd  # noqa: E402

CELL, X0, Y1 = 2.0, 500000.0, 2600000.0
work = tempfile.mkdtemp(prefix="ponds_narrow_")
demdir = os.path.join(work, "lidar")
os.makedirs(demdir)

# three scenes side by side on one tile, and the outline of each body of water (row runs of its mask)
scenes = [("DAM", sh.valley_dam(h=6.0, side=0.15, aspect=5.6, az=11.0)[:2]),                    # 77 m wide
          ("HILL", sh.hole(length=100.0, width=100.0, depth=1.0, bank=0.05, tilt=0.03)[:2]),    # hillside pothole
          ("HOLE", sh.hole(depth=1.0, bank=0.05)[:2])]                                          # pothole
H = max(d.shape[0] for _n, (d, _w) in scenes)
z = np.full((H, sum(d.shape[1] for _n, (d, _w) in scenes)), 100.0)
rows, at = [], 0
for name, (dem, water) in scenes:
    z[:dem.shape[0], at:at + dem.shape[1]] = dem
    left, right = [], []
    for r in range(dem.shape[0]):
        c = np.nonzero(water[r])[0]
        if c.size:
            y = Y1 - (r + 0.5) * CELL
            left.append(QgsPointXY(X0 + (at + c[0]) * CELL, y))
            right.append(QgsPointXY(X0 + (at + c[-1] + 1) * CELL, y))
    ring = left + right[::-1]
    rows.append((QgsGeometry.fromPolygonXY([ring + [ring[0]]]), dict(wb_id=name)))
    at += dem.shape[1]
ds = gdal.GetDriverByName("GTiff").Create(os.path.join(demdir, "tile.tif"), z.shape[1], H, 1, gdal.GDT_Float32)
ds.SetGeoTransform((X0, CELL, 0.0, Y1, 0.0, -CELL))
srs = osr.SpatialReference(); srs.ImportFromEPSG(5070)
ds.SetProjection(srs.ExportToWkt())
ds.GetRasterBand(1).SetNoDataValue(-9999.0)
ds.GetRasterBand(1).WriteArray(z.astype("float32"))
ds.FlushCache(); ds = None

ctx, fb = QgsProcessingContext(), QgsProcessingFeedback()
base = dict(WB=ctx.add(make_layer([("wb_id", "string")], rows, "polygon", "water")), WB_ID="wb_id", SRC=1,
            LOCAL=demdir, CELL=CELL, RADIUS_FT=984.252, CLIP_CELL=4.0, TERRAIN=os.path.join(work, "t"),
            CURVES=os.path.join(work, "c"))
r16 = FindPonds().run_mock(dict(base), ctx, fb)
out = {f["wb_id"]: f for f in ctx.layers[r16["OUT"]].getFeatures()}
ex = {f["wb_id"]: f for f in ctx.layers[r16["OUTX"]].getFeatures()}
print("written:", {k: v["pond_type"] for k, v in out.items()}, " not written:", {k: v["reason"] for k, v in ex.items()})

# ---------------------------------------------------------------- the dam is in the dam layer
assert set(out) == {"DAM"} and set(ex) == {"HILL", "HOLE"}, (set(out), set(ex))
d = out["DAM"]
assert d["pond_type"] == pd.T_EMBANKMENT and not d["no_flood"] and d["pond_conf"] == "low"
assert "long, narrow reservoir" in d["pond_notes"] and d["above_grade_af"] > 5.0
assert abs(d["est_crest_m"] - 106.0) < 0.4 and 5.0 < d["height_m"] < 7.0, (d["est_crest_m"], d["height_m"])
bp = list(ctx.layers[r16["OUTP"]].getFeatures())
assert len(bp) == 1 and bp[0]["dam_id"] == d["dam_id"] and bp[0]["dir_conf"] == "low"
assert abs(bp[0]["flow_az"] - 11.0) < 30.0, bp[0]["flow_az"]

# ---------------------------------------------------------------- no silent drop
assert "lower ground beside it" in ex["HILL"]["reason"] and "aerial image" in ex["HILL"]["reason"], ex["HILL"]["reason"]
assert "nothing stands above grade" in ex["HOLE"]["reason"], ex["HOLE"]["reason"]
warned = [w for w in fb.warnings if "left out" in w]
assert len(warned) == 1 and "HILL" in warned[0] and "HOLE" not in warned[0], fb.warnings
# kept when asked for: nothing is left out, so no warning
fb2 = QgsProcessingFeedback()
r16k = FindPonds().run_mock(dict(base, KEEP_DEP=True), ctx, fb2)
assert {f["wb_id"] for f in ctx.layers[r16k["OUT"]].getFeatures()} == {"DAM", "HILL", "HOLE"}
assert not [w for w in fb2.warnings if "left out" in w], fb2.warnings
shutil.rmtree(work, ignore_errors=True)
print("OK")
