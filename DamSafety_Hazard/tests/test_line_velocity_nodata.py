"""Line receptors (roads / rail) whose velocity samples are NoData (issues #790, #791).

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Hazard/tests/test_line_velocity_nodata.py

Needs PyQGIS (inits a headless QgsApplication) and GDAL. Synthetic rasters only: a depth grid
every cell of which is wet, and a velocity raster clipped smaller than the depth grid (a
HEC-RAS velocity export cut to a smaller window), so wet road stretches fall in a velocity
gap.

#790: a NoData velocity on a wet stretch was filled with 0 ft/s and nothing said so: the
stretch read on the optimistic side of the ACER vehicle curves, Max_Vel_fps wrote 0.0 and
beyond_chart stayed False. Now the fill is the stretch's peak finite velocity, else the line
feature's, else the stretch is velocity-unknown (Max_Vel_fps blank) and the Notes say so.

#791: one nodata_dry_review sample anywhere on a long line relabelled EVERY wet stretch of
the line centre_nodata_dry / nodata_dry_review. Only the stretches the hole touches are; a
hole no wet stretch touches gets its own Line_Crown_Check row instead of going silent.
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("GDAL_PAM_ENABLED", "NO")

from qgis.core import QgsApplication  # noqa: E402
_app = QgsApplication.instance() or QgsApplication([], False)
_app.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/home/box/miniforge3/envs/qgis334"), True)
_app.initQgis()

import numpy as np  # noqa: E402
from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    NULL, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature, QgsField,
    QgsGeometry, QgsPointXY, QgsRasterLayer,
)

from DamSafety_Hazard import linear as LN  # noqa: E402
from DamSafety_Hazard.compat import FT_DOUBLE, FT_STRING, WKB_LINESTRING  # noqa: E402
from DamSafety_Hazard.helpers import create_memory_layer  # noqa: E402
from DamSafety_Hazard.processing import make_samplers  # noqa: E402
from DamSafety_Core.damsuite import nodata_sample as ND  # noqa: E402

CRS = QgsCoordinateReferenceSystem("EPSG:5070")
CTX = QgsCoordinateTransformContext()
X0, Y0 = 100000.0, 2600000.0
CELL = 10.0                 # m: fine grid, so a NoData sample scores dry (FLAG_DRY_REVIEW)
ROWS = 5
NODATA = -9999.0


def _tif(path, arr, cell=CELL):
    ds = gdal.GetDriverByName("GTiff").Create(path, arr.shape[1], arr.shape[0], 1,
                                              gdal.GDT_Float32)
    ds.SetGeoTransform((X0, cell, 0.0, Y0 + arr.shape[0] * cell, 0.0, -cell))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(5070)
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).SetNoDataValue(NODATA)
    ds.GetRasterBand(1).WriteArray(arr.astype(np.float32))
    ds = None
    return path


def _row_y(row):
    """y of the centre of grid row `row` (0 = top)."""
    return Y0 + ROWS * CELL - (row + 0.5) * CELL


def _roads(lines):
    """A road layer of E-W lines: [(name, aadt, row, x_from, x_to)]."""
    lyr = create_memory_layer("roads", WKB_LINESTRING, CRS,
                              [QgsField("NAME", FT_STRING), QgsField("AADT", FT_DOUBLE)])
    feats = []
    for name, aadt, row, xa, xb in lines:
        f = QgsFeature(lyr.fields())
        y = _row_y(row)
        f.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(X0 + xa, y), QgsPointXY(X0 + xb, y)]))
        f.setAttributes([name, aadt])
        feats.append(f)
    lyr.dataProvider().addFeatures(feats)
    return lyr


def _samplers(tmp, depth, vel):
    dpath = _tif(os.path.join(tmp, "d.tif"), depth)
    vpath = _tif(os.path.join(tmp, "v.tif"), vel)
    return make_samplers(QgsRasterLayer(dpath, "d"), QgsRasterLayer(vpath, "v"),
                         QgsRasterLayer(dpath, "a"), 0)


def test_velocity_gap_is_filled_from_the_stretch_then_the_line_else_unknown():
    """#790. Depth: 40 cells of 3 ft with one dry column (20) splitting an E-W road into two
    wet runs. Velocity: 8 ft/s on the first 18 columns only (clipped export); NaN past them.
    Road A crosses the whole grid: its west run has velocity on most samples (fill = the
    stretch's own peak), its east run has none (fill = the line's peak). Road B lies wholly in
    the gap: velocity unknown, Max_Vel_fps blank, a Note, beyond_chart False."""
    tmp = tempfile.mkdtemp(prefix="linevel_")
    try:
        depth = np.full((ROWS, 40), 3.0, np.float32)
        depth[:, 20] = 0.0
        vel = np.full((ROWS, 18), 8.0, np.float32)
        smp = _samplers(tmp, depth, vel)
        assert smp["vel"].ok and smp["depth"].ok
        roads = _roads([("A", 1200.0, 2, 5.0, 395.0), ("B", 1200.0, 1, 250.0, 390.0)])
        checked = []
        results = LN.analyze_roads(roads, smp, CRS, CTX, checked=checked)
        by = {}
        for r in results:
            by.setdefault(r["name"], []).append(r)
        assert sorted(by) == ["A", "B"], sorted(by)
        a_runs = sorted(by["A"], key=lambda r: float(r["xs"].min()))
        assert len(a_runs) == 2, [float(r["xs"].min()) for r in a_runs]
        west, east = a_runs
        # west run: velocity known on the first 18 columns, NaN on columns 18-19 -> the
        # stretch's own peak (8 ft/s), flagged vel_missing, not unknown
        assert west["max_vel"] == 8.0, west["max_vel"]
        assert west.get("vel_missing") is True and not west.get("vel_unknown")
        assert west["vel_fill"]["basis"] == LN.VEL_FILL_STRETCH, west["vel_fill"]
        assert np.isfinite(west["vel"]).all() and float(west["vel"].min()) == 8.0
        assert "stretch's peak velocity 8.0 ft/s" in LN.check_note(west), LN.check_note(west)
        # east run: no velocity of its own -> the line's peak (8 ft/s), said in the Notes
        assert east["max_vel"] == 8.0, east["max_vel"]
        assert east["vel_fill"]["basis"] == LN.VEL_FILL_FEATURE, east["vel_fill"]
        assert east["vel_fill"]["n_missing"] == east["vel_fill"]["n"] == len(east["vel"])
        assert "line's peak velocity 8.0 ft/s" in LN.check_note(east), LN.check_note(east)
        assert float(east["dv_max"]) == 24.0, east["dv_max"]          # 3 ft x 8 ft/s, not 0
        # road B: the velocity raster has nothing anywhere on the feature
        (b,) = by["B"]
        assert b.get("vel_unknown") is True and b["max_vel"] is None, b["max_vel"]
        assert b["vel_fill"]["basis"] == LN.VEL_FILL_NONE
        assert b["beyond_chart"] is False
        note = LN.check_note(b)
        assert "velocity raster has no data on this stretch" in note, note
        assert "Max_Vel_fps blank" in note
        # the written layer: Max_Vel_fps NULL for B, 8.0 for A; the Notes carry the text
        lyr = LN.roads_to_layer(results, CRS)
        rows = {(f["Road_Name"], round(float(f["Length_ft"]))): f for f in lyr.getFeatures()}
        bf = next(f for (n, _l), f in rows.items() if n == "B")
        assert bf["Max_Vel_fps"] == NULL or bf["Max_Vel_fps"] is None, bf["Max_Vel_fps"]
        assert "velocity raster has no data" in bf["Notes"], bf["Notes"]
        for (n, _l), f in rows.items():
            if n == "A":
                assert float(f["Max_Vel_fps"]) == 8.0, f["Max_Vel_fps"]
                assert "peak velocity 8.0 ft/s" in f["Notes"], f["Notes"]
        # the QA layer (Line_Crown_Check, the only table a stretch not counted appears in)
        # carries the velocity gap too: every wet stretch is a row, B's Note names the gap
        assert len(checked) == 3, [(c["name"], c["length_ft"]) for c in checked]
        qa = LN.checked_to_layer(checked, CRS)
        qrows = {f["Name"]: f for f in qa.getFeatures() if f["Name"] == "B"}
        assert "velocity raster has no data" in qrows["B"]["Note"], qrows["B"]["Note"]
        assert "Max_Vel_fps blank in the road / rail table" in qrows["B"]["Note"]
        a_notes = [f["Note"] for f in qa.getFeatures() if f["Name"] == "A"]
        assert len(a_notes) == 2 and all("peak velocity 8.0 ft/s" in n for n in a_notes), a_notes
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_no_velocity_raster_at_all_is_depth_only_as_before():
    """Without a velocity raster (sampler not ok) nothing is flagged: velocity 0, Max_Vel_fps
    0.0, no vel_missing - the behaviour before #790, kept."""
    tmp = tempfile.mkdtemp(prefix="linevel_")
    try:
        depth = np.full((ROWS, 40), 3.0, np.float32)
        dpath = _tif(os.path.join(tmp, "d.tif"), depth)
        smp = make_samplers(QgsRasterLayer(dpath, "d"), None, QgsRasterLayer(dpath, "a"), 0)
        assert not smp["vel"].ok
        roads = _roads([("A", 1200.0, 2, 5.0, 395.0)])
        (r,) = LN.analyze_roads(roads, smp, CRS, CTX)
        assert r["max_vel"] == 0.0 and not r.get("vel_missing") and not r.get("vel_unknown")
        assert "velocity" not in LN.check_note(r)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_dry_review_flag_marks_only_the_stretches_the_hole_touches():
    """#791. A 100-cell line on a 10 m grid: wet at columns 0-9 (the counted stretch), dry
    (0) elsewhere, a NoData hole at column 60 with a wet cell at 61 beside it. The hole scores
    dry and FLAG_DRY_REVIEW (fine grid, wet neighbour). The wet run at column 61 touches the
    hole and is flagged; the west stretch, 500 m away, is not."""
    tmp = tempfile.mkdtemp(prefix="linevel_")
    try:
        depth = np.zeros((ROWS, 100), np.float32)
        depth[:, 0:10] = 3.0
        depth[:, 60] = NODATA
        depth[:, 61] = 3.0
        vel = np.full((ROWS, 100), 2.0, np.float32)
        smp = _samplers(tmp, depth, vel)
        policy = ND.nodata_policy(LN.sampler_cell_size_m(smp["depth"]))
        assert not policy.get("neighbourhood_allowed"), policy
        roads = _roads([("A", 1200.0, 2, 1.0, 999.0)])
        sts = sorted((st for _f, st in LN.inundated_stretches(roads, smp, CRS, CTX)),
                     key=lambda st: float(st["xs"].min()))
        assert len(sts) == 2, [float(st["xs"].min()) for st in sts]
        west, beside = sts
        assert float(west["xs"].max()) < X0 + 10 * CELL
        assert west.get("nodata_flag") is None, west.get("nodata_flag")
        assert west.get("sampling") == ND.SAMPLING_CENTRE, west.get("sampling")
        assert "nodata_dry_review" not in LN.check_note(west), LN.check_note(west)
        assert X0 + 61 * CELL <= float(beside["xs"].min()) < X0 + 62 * CELL
        assert beside.get("nodata_flag") == ND.FLAG_DRY_REVIEW, beside.get("nodata_flag")
        assert beside.get("sampling") == ND.SAMPLING_CENTRE_NODATA_DRY
        assert "nodata_dry_review" in LN.check_note(beside)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_isolated_dry_review_hole_gets_its_own_line_crown_check_row():
    """#791 follow-up (adversarial review): a hole whose on-line neighbours are dry - the
    channel cut under a bridge / culvert, wet cells on the lateral rows only - used to be
    reported (in the wrong place) on the line's other stretches; with the proximity window it
    must not go silent. It gets a Line_Crown_Check row of its own, decision 'not sampled',
    and the counted stretch 500 m away stays unflagged. Nothing is counted at the hole."""
    tmp = tempfile.mkdtemp(prefix="linevel_")
    try:
        depth = np.zeros((ROWS, 100), np.float32)
        depth[:, 0:10] = 3.0                   # the counted stretch, columns 0-9
        depth[:, 60:62] = NODATA               # the hole: columns 60-61, NoData on every row
        depth[1, 60:62] = 3.0                  # ... wet on the rows beside the road's row 2
        depth[3, 60:62] = 3.0
        vel = np.full((ROWS, 100), 2.0, np.float32)
        smp = _samplers(tmp, depth, vel)
        roads = _roads([("A", 1200.0, 2, 1.0, 999.0)])
        checked = []
        results = LN.analyze_roads(roads, smp, CRS, CTX, checked=checked)
        assert len(results) == 1 and results[0]["line_check"]["decision"] == "counted", results
        (west,) = results
        assert float(west["xs"].max()) < X0 + 10 * CELL
        assert west.get("nodata_flag") is None, west.get("nodata_flag")
        assert "nodata_dry_review" not in LN.check_note(west), LN.check_note(west)
        # the QA rows: the counted stretch and the hole
        rows = sorted(checked, key=lambda c: float(c["xs"].min()))
        assert len(rows) == 2, [(c["line_check"]["decision"], float(c["xs"].min())) for c in rows]
        hole = rows[1]
        assert hole.get("nodata_hole") is True
        assert hole["line_check"]["decision"] == LN.CR.DECISION_NODATA_DRY
        assert hole["nodata_flag"] == ND.FLAG_DRY_REVIEW and hole["max_depth"] == 0.0
        assert X0 + 60 * CELL <= float(hole["xs"].min()) < float(hole["xs"].max()) < X0 + 62 * CELL
        assert hole["length_ft"] > 0 and hole["geom"].length() > 0
        note = hole["line_check"]["note"]
        assert "nodata_dry_review" in note and "no wet sample within 10 ft" in note, note
        n = int(note.split(" NoData sample")[0].rsplit(" ", 1)[-1])     # samples, 10 ft apart
        assert n == len(hole["xs"]) == len(hole["depth"]) and 6 <= n <= 8, (n, note)
        lyr = LN.checked_to_layer(checked, CRS)
        feats = sorted(lyr.getFeatures(), key=lambda f: f["Decision"])
        assert [f["Decision"] for f in feats] == ["counted", LN.CR.DECISION_NODATA_DRY], \
            [f["Decision"] for f in feats]
        assert feats[1]["Name"] == "A" and feats[1]["Line_Type"] == "Road"
        assert "may be overtopped at the hole" in feats[1]["Note"], feats[1]["Note"]
        assert float(feats[1]["Grid_Depth_ft"]) == 0.0
        # a hole that touches a wet run is still noted on that stretch, not duplicated as a row
        depth[2, 62] = 3.0
        os.mkdir(os.path.join(tmp, "b"))       # the first samplers still hold d.tif / v.tif
        smp = _samplers(os.path.join(tmp, "b"), depth, vel)
        checked = []
        results = LN.analyze_roads(roads, smp, CRS, CTX, checked=checked)
        assert len(results) == 2 and len(checked) == 2, (len(results), len(checked))
        beside = max(results, key=lambda r: float(r["xs"].min()))
        assert beside.get("nodata_flag") == ND.FLAG_DRY_REVIEW
        assert not any(c.get("nodata_hole") for c in checked)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok", t.__name__)
    print("{} tests passed".format(len(tests)))


if __name__ == "__main__":
    try:
        main()
    finally:
        _app.exitQgis()
