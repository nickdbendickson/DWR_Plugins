"""Runner 3.146.0 (2026-12-07 CRS and units review): a result raster says its unit in the file.

The Runner writes depths and water levels in feet, speeds in ft/s, depth x velocity in ft2/s and
arrival in hours; until 3.146.0 none of its GeoTIFFs said so, while Boann's own GeoTIFFs of the
same flood are in metres and say 'm'.

- result_unit_by_file_name: every result name of workflow.py has its unit, any other name none.
- writer_tags_the_band_unit: GeoTiffWriter writes the unit as the band's unit type, in the model
  CRS and after the warp to the DEM's CRS; the values, the nodata value and the CRS are as
  before; a raster that is not a result (a conditioned DEM) gets no unit.
Needs GDAL for the second test (the QGIS Python); the first runs anywhere."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import gdal_io as G
from nd_breach_runner.core import workflow as W
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.tests.registry import Skip, test

try:
    from osgeo import gdal
except ImportError:                                      # pragma: no cover - plain python3
    gdal = None

WANT = {"depth": "ft", "wse": "ft", "velocity": "ft/s", "arrival": "h"}


@test
def result_unit_by_file_name():
    for names in (W.FINAL_NAMES, W.BASELINE_NAMES, W.QA_NAMES):
        for key, name in names.items():
            assert key in WANT, "a new result kind {!r}: give it a unit in gdal_io.RESULT_UNITS".format(key)
            assert G.result_unit(os.path.join("some", "folder", name)) == WANT[key], name
    for name in W.INCREMENT_NAMES.values():
        assert G.result_unit(name) == "ft", name
    assert G.result_unit(W.PEAK_DV_NAME) == "ft2/s"
    assert G.result_unit("DEPTH (MAX).TIF") == "ft"
    for other in ("dem_conditioned.tif", "manning.tif", "Depth (Max).tif.aux.xml", "", None,
                  "Depth (Max).asc"):
        assert G.result_unit(other) == "", other


def _band(path):
    ds = gdal.Open(path)
    b = ds.GetRasterBand(1)
    return ds, b, b.ReadAsArray()


@test
def writer_tags_the_band_unit():
    if gdal is None:
        raise Skip("needs GDAL (osgeo), run under the QGIS Python")
    tmp = tempfile.mkdtemp(prefix="unit_tags_")
    try:
        data = np.linspace(0.0, 12.5, 40 * 50).reshape(40, 50)
        data[3, 4] = np.nan
        g = Grid(data, 600000.0, 5200000.0, 10.0)
        same = G.GeoTiffWriter("EPSG:26914")
        for name, unit in (("Depth (Max).tif", "ft"), ("Velocity (Max).tif", "ft/s"),
                           ("Arrival Time.tif", "h"), ("WSE (Max).tif", "ft"),
                           ("D x V (Max).tif", "ft2/s"), ("Baseline Depth (Max).tif", "ft"),
                           ("Incremental WSE Rise (Max).tif", "ft"), ("vmax_fps.tif", "ft/s")):
            p = same(g, os.path.join(tmp, name))
            ds, b, a = _band(p)
            assert b.GetUnitType() == unit, (name, b.GetUnitType())
            assert b.GetNoDataValue() == G.NODATA
            assert a[3, 4] == G.NODATA
            ok = np.isfinite(data)
            assert np.array_equal(a[ok], data[ok].astype(np.float32)), name
            assert "26914" in ds.GetProjection()
            ds = None
        # not a result: no unit, as before
        p = same(g, os.path.join(tmp, "dem_conditioned.tif"))
        ds, b, _a = _band(p)
        assert b.GetUnitType() == ""
        ds = None
        # the warp to the DEM's CRS (a compound feet system): the final file carries the unit,
        # the values stay feet as computed (no vertical shift), no work file is left
        warped = G.GeoTiffWriter("EPSG:26914", "EPSG:2265", 30.0)
        p = warped(g, os.path.join(tmp, "w", "Depth (Max).tif"))
        ds, b, a = _band(p)
        assert b.GetUnitType() == "ft"
        v = a[a != G.NODATA]
        assert v.size and float(v.max()) <= 12.5 + 1e-4 and float(v.max()) > 11.0
        ds = None
        assert not os.path.exists(p + ".work.tif")
        # a file that cannot be opened never stops a run
        assert G.tag_result_unit(os.path.join(tmp, "missing", "Depth (Max).tif")) == ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
