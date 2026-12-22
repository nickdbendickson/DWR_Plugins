"""Snowmelt sample point -> grid cell (core/snowmelt.sample_cell, issue #793). No data, no GDAL
read: the grid readers are stubbed with a 4 x 5 synthetic SWE / temperature grid.

The optional sample point was indexed with int() truncation and no bounds check: a point just
west / north of the grid truncated to column / row 0 (-0.5 -> 0) and was reported as if it were
on the grid, a point further out wrapped to the far edge through a negative index, and one past
the south / east edge raised IndexError and stopped the whole run. Now floor division with a
bounds check (like noaa14.gisgrid.value_at), and the Sample_Point table says "outside grid".
"""
import csv
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np  # noqa: E402
from core import snowmelt as M  # noqa: E402
from noaa14 import gisgrid  # noqa: E402

# lon -100.0 .. -99.5 (5 columns of 0.1), lat 47.0 .. 46.6 (4 rows of 0.1)
GT = (-100.0, 0.1, 0.0, 47.0, 0.0, -0.1)
SHAPE = (4, 5)

# --- run_snowmelt with stubbed grids: the Sample_Point table ---
SWE = np.full(SHAPE, 10.0)
TA = np.full(SHAPE, 40.0)
TA[1, 2] = 50.0                                  # the inside sample's cell is warmer


class _G(object):
    """Stand-in for core.gridutil: 4 x 5 grids, one basin mask of every cell."""
    @staticmethod
    def gdb_raster(gdb, name):
        return name

    @staticmethod
    def gdb_raster_names(gdb):
        return ["Temp_0315", "Temp_0316", "Temp_0317"]

    @staticmethod
    def read(path):
        return (SWE.copy() if path.startswith("ND_Final_100yr_SWE_") else TA.copy()), GT

    @staticmethod
    def basin_wgs84(path, layer=None):
        return "basin"

    @staticmethod
    def mask_on_grid(geom, gt, shape):
        return np.ones(shape, bool), False


def _run(sample_xy, out):
    real = M.G
    M.G = _G
    try:
        return M.run_snowmelt("home", "2026-03-15", "2026-03-17", 0, 0.06, "Basin.shp", out,
                              sample_xy=sample_xy, log=lambda *a: None)
    finally:
        M.G = real


def _sample_rows(res):
    path = res["tables"]["Sample_Point_Basin_03_15"]
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


tmp = tempfile.mkdtemp(prefix="snow_sample_")
try:
    # inside: the sample cell's own values (Ta 50, degree-days 18, melt 18 x 0.06 = 1.08/day)
    res = _run((-99.75, 46.85), os.path.join(tmp, "in"))
    rows = _sample_rows(res)
    assert len(rows) == 3 and rows[0]["Ta"] == "50.0" and rows[0]["DegreeDays"] == "18.0", rows[0]
    assert rows[0]["Melt"] == "1.08" and rows[2]["MeltAccum"] == "3.24", rows
    assert res["basin_cells"] == 20
    # outside (west, north, south, far): the run finishes and the table says so
    for xy in [(-100.05, 46.85), (-99.75, 47.05), (-99.75, 46.55), (-100.5, 46.0)]:
        res = _run(xy, os.path.join(tmp, "out_%s_%s" % xy))
        rows = _sample_rows(res)
        assert len(rows) == 3, rows
        for row in rows:
            for k in ("Ta", "DegreeDays", "SWE", "Melt", "MeltAccum"):
                assert row[k] == "outside grid", (xy, row)
            assert row["Cm"] == "0.06"
        assert res["total_melt_in"] == 1.53                 # basin mean unchanged by the sample
    # no sample point: no Sample_Point table
    res = _run(None, os.path.join(tmp, "none"))
    assert not any(k.startswith("Sample_Point") for k in res["tables"]), res["tables"]
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# --- sample_cell against gisgrid.value_at (the same floor + bounds rule) ---
grid = np.arange(20, dtype=float).reshape(SHAPE)
for xy in [(-99.75, 46.85), (-99.99, 46.99), (-99.51, 46.61), (-100.0, 47.0), (-99.5, 46.6),
           (-100.05, 46.85), (-99.45, 46.85), (-99.75, 47.05), (-99.75, 46.55), (-100.5, 46.0)]:
    r, c = M.sample_cell(GT, SHAPE, xy)
    ref = gisgrid.value_at(grid, GT, xy[0], xy[1])
    if ref is None:
        assert r is None and c is None, (xy, r, c)
    else:
        assert r is not None and grid[r, c] == ref, (xy, r, c, ref)
assert M.sample_cell(GT, SHAPE, (-99.75, 46.85)) == (1, 2)
# the three int()-truncation failures: just west / just north -> no longer column / row 0
assert M.sample_cell(GT, SHAPE, (-100.05, 46.85)) == (None, None)
assert M.sample_cell(GT, SHAPE, (-99.75, 47.05)) == (None, None)
# past the south edge: was an IndexError in run_snowmelt
assert M.sample_cell(GT, SHAPE, (-99.75, 46.55)) == (None, None)
# further west: a negative index wrapped to the east edge
assert M.sample_cell(GT, SHAPE, (-100.25, 46.85)) == (None, None)

print("OK (snowmelt sample point: floor + bounds, 'outside grid' in the table)")
