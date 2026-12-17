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
def crest_from_a_feet_dem_reads_a_metre_radius():
    """On a State Plane foot DEM the 30 m radius is 30 m of ground, not 30 map units."""
    need_osgeo()
    from osgeo import gdal, osr
    import numpy as np
    fd, path = tempfile.mkstemp(suffix=".tif")
    os.close(fd)
    try:
        drv = gdal.GetDriverByName("GTiff")
        ds = drv.Create(path, 11, 11, 1, gdal.GDT_Float32)
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(2246)                                 # State Plane, feet
        assert abs(srs.GetLinearUnits() - 0.3048) < 0.001, srs.GetLinearUnits()
        ds.SetProjection(srs.ExportToWkt())
        # 32.8084 ft (10 m) cells. Flat 1000 ft, a 1020 ft peak 2 cells (20 m) east of the
        # point and a 1200 ft one 3 cells each way (42 m) off, outside the radius.
        cell = 32.8084
        ds.SetGeoTransform((1500000.0, cell, 0, 200000.0, 0, -cell))
        arr = np.full((11, 11), 1000.0, dtype=np.float32)
        arr[5, 7] = 1020.0
        arr[8, 8] = 1200.0
        ds.GetRasterBand(1).WriteArray(arr)
        ds.GetRasterBand(1).SetUnitType("foot")
        ds.FlushCache()
        ds = None
        # centre of cell (5, 5)
        x, y = 1500000.0 + 5.5 * cell, 200000.0 - 5.5 * cell
        feet = wl.crest_ft_from_dem(path, x, y, "EPSG:2246", radius_m=30)
        # A radius taken as raw map units read a 3x3 window masked to a 30 ft circle, so the
        # peak 20 m away was invisible and the flat came back. 1200 ft would mean the radius
        # was widened rather than converted.
        assert feet is not None and abs(feet - 1020.0) < 1.0, feet
    finally:
        os.remove(path)


@test
def crest_from_a_geographic_dem_stays_within_the_radius():
    """A 1/3 arc-second DEM: degrees become metres, so the crest is not the whole raster's
    highest cell."""
    need_osgeo()
    from osgeo import gdal, osr
    import numpy as np
    fd, path = tempfile.mkstemp(suffix=".tif")
    os.close(fd)
    try:
        drv = gdal.GetDriverByName("GTiff")
        ds = drv.Create(path, 41, 41, 1, gdal.GDT_Float32)
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4269)
        ds.SetProjection(srs.ExportToWkt())
        # 1/3 arc-second cells, about 7 m east-west at this latitude and 10 m north-south.
        # Flat 500 m, a 520 m peak 2 cells (14 m) east of the point, 700 m 5 cells (35 m) east
        # of it - inside the window the converted radius reads, outside the 30 m circle, so it
        # is the mask that has to reject it - and 900 m in the far corner, about 250 m away.
        cell = 9.2593e-5
        ds.SetGeoTransform((-97.4, cell, 0, 47.0, 0, -cell))
        arr = np.full((41, 41), 500.0, dtype=np.float32)
        arr[20, 22] = 520.0
        arr[20, 25] = 700.0
        arr[40, 40] = 900.0
        ds.GetRasterBand(1).WriteArray(arr)
        ds.GetRasterBand(1).SetUnitType("metre")
        ds.FlushCache()
        ds = None
        # centre of cell (20, 20)
        x, y = -97.4 + 20.5 * cell, 47.0 - 20.5 * cell
        feet = wl.crest_ft_from_dem(path, x, y, "EPSG:4269", radius_m=30)
        # A radius taken as degrees read the whole raster and every degree-space distance fell
        # inside it, so the 900 m corner came back as the crest. A window converted without the
        # mask reads the 700 m cell 35 m away and returns that instead.
        assert feet is not None and abs(feet - 520.0 / 0.3048) < 1.0, feet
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
