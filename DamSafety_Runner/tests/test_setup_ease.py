"""3.173.0: the first-dam wizard does not run a cell finer than the DEM unless asked,
and can read a crest off a DEM. No QGIS window."""
import os
import tempfile

from nd_breach_runner.tests.registry import need_osgeo, test
from nd_breach_runner import wizard_logic as wl
from nd_breach_runner.core import dem_3dep


@test
def finer_cell_needs_a_confirmation():
    assert wl.cell_finer_than_dem(10, 4)
    assert not wl.cell_finer_than_dem(10, 10)
    assert not wl.cell_finer_than_dem(10, 30)
    a = wl.default_answers()
    a["dem_cell_m"] = 10
    a["cell_m"] = 4
    a["fine_cell_ok"] = False
    errors, _w = wl.validate_page("model", a, models={"lisflood": False, "boann": True})
    assert any("finer" in e.lower() or "Tick" in e for e in errors), errors
    a["fine_cell_ok"] = True
    errors, _w = wl.validate_page("model", a, models={"lisflood": False, "boann": True})
    assert not any("Tick" in e for e in errors), errors


@test
def crest_from_a_metre_dem_is_feet():
    need_osgeo()
    from osgeo import gdal, osr
    import numpy as np
    fd, path = tempfile.mkstemp(suffix=".tif")
    os.close(fd)
    try:
        drv = gdal.GetDriverByName("GTiff")
        ds = drv.Create(path, 5, 5, 1, gdal.GDT_Float32)
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(5070)
        ds.SetProjection(srs.ExportToWkt())
        # 10 m cells around a known 5070 point. Fill with 300 m, one 320 m peak.
        ds.SetGeoTransform((500000, 10, 0, 5300000, 0, -10))
        arr = np.full((5, 5), 300.0, dtype=np.float32)
        arr[2, 2] = 320.0
        ds.GetRasterBand(1).WriteArray(arr)
        ds.GetRasterBand(1).SetUnitType("metre")
        ds.FlushCache()
        ds = None
        # centre of the raster
        x, y = 500000 + 25, 5300000 - 25
        feet = wl.crest_ft_from_dem(path, x, y, "EPSG:5070", radius_m=30)
        assert feet is not None and abs(feet - 320.0 / 0.3048) < 1.0, feet
        as_feet = wl.crest_ft_from_dem(path, x, y, "EPSG:5070", radius_m=30, z_units="feet")
        assert as_feet is not None and abs(as_feet - 320.0) < 1.0, as_feet
        assert "/" not in wl.dem_stem("a/../b") and wl.dem_stem("a/../b") == "a_b"
    finally:
        os.remove(path)


@test
def dem_box_is_centred_without_a_bearing():
    need_osgeo()
    box = dem_3dep.point_box(-97.39, 46.98, 1.0)
    assert box[2] > box[0] and box[3] > box[1]
    width = box[2] - box[0]
    assert abs(width - 2 * dem_3dep.MI) < 50, width
    tiles = list(dem_3dep.tile_extents(*box, 10))
    assert tiles
