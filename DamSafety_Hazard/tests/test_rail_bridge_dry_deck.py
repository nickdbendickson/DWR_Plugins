"""Hazard 2.31.0 (DWR-2801): channel water under a rail bridge is not rail inundation.

Absaraka example: BNSF KO at UTM 14N 624681, 5201405 (0.52 ft, 0.23 ft/s) is water under
OSM rail bridge way/254643464; the approaches sit about 12.4 ft above the flood. That one
false hit made the dam ND High instead of Medium.

A wet sample on a bridge (OSM bridge=yes / NBI or NARN bridge, or a crown / deck check
showing the track above the water) is counted only when the water surface reaches the deck
or approach crown. Otherwise Line_Crown_Check reports 'under bridge, dry deck'. The same
rule applies to roads on mapped bridges. An unmapped road opening is still read as the
road (a sag over a coulee). Train counts are unchanged: 15 trains/day is High, 1 is Medium.

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Hazard/tests/test_rail_bridge_dry_deck.py
"""
import json
import os
import shutil
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsFeature,  # noqa: E402
                       QgsGeometry, QgsPointXY, QgsProject, QgsRasterLayer, QgsVectorLayer)
_app = QgsApplication.instance() or QgsApplication([], True)
_app.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/home/box/miniforge3/envs/qgis334"), True)
_app.initQgis()

from osgeo import gdal, osr  # noqa: E402
from DamSafety_Hazard import crown as CR, linear as LN  # noqa: E402
from DamSafety_Hazard.helpers import RasterSampler  # noqa: E402

FAILS = []
FT = 0.3048
CRS = "EPSG:5070"


def check(what, ok, got=""):
    print("{:4} {}{}".format("ok" if ok else "FAIL", what, "" if ok else "  -> {!r}".format(got)))
    if not ok:
        FAILS.append(what)


def _tif(path, arr, cell, nodata=-9999.0):
    sr = osr.SpatialReference()
    sr.ImportFromEPSG(5070)
    ds = gdal.GetDriverByName("GTiff").Create(path, arr.shape[1], arr.shape[0], 1,
                                              gdal.GDT_Float32)
    ds.SetGeoTransform((0.0, cell, 0.0, 100.0, 0.0, -cell))
    ds.SetProjection(sr.ExportToWkt())
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(nodata)
    b.WriteArray(np.where(np.isfinite(arr), arr, nodata).astype(np.float32))
    ds = None


def _dem():
    """1 m DEM: ground 300 m, embankment crest 302 m, 10 m bridge opening cut to 299 m."""
    xs = np.arange(200) + 0.5
    ys = 100.0 - (np.arange(200) + 0.5)
    X, Y = np.meshgrid(xs, ys)
    z = 300.0 + 2.0 * np.clip((8.0 - np.abs(Y)) / 5.0, 0.0, 1.0)
    z = np.where(np.abs(X - 100.0) <= 5.0, 299.0, z)
    return z


def make_run(folder, wse_m, wse_file=True, report=True):
    os.makedirs(os.path.join(folder, "_breach_model"), exist_ok=True)
    n = 20
    coarse = 300.5
    wse = np.full((n, n), float(wse_m))
    d = (wse - coarse) / FT
    _tif(os.path.join(folder, "Depth (Max).tif"), d, 10.0)
    _tif(os.path.join(folder, "Velocity (Max).tif"), np.full((n, n), 0.23), 10.0)
    _tif(os.path.join(folder, "Arrival Time.tif"), np.full((n, n), 1.5), 10.0)
    if wse_file:
        _tif(os.path.join(folder, "WSE (Max).tif"), wse / FT, 10.0)
    dem = os.path.join(folder, "dem_1m.tif")
    _tif(dem, _dem(), 1.0)
    if report:
        with open(os.path.join(folder, "_breach_model", "run_report.json"), "w") as f:
            json.dump({"dem_z_to_m": 1.0, "work_crs": CRS,
                       "settings": {"input_files": {"DEM": dem}, "cell_size_m": 10.0}}, f)
    with open(os.path.join(folder, "_breach_model", "structures.json"), "w") as f:
        json.dump([], f)
    return folder


def rail_layer(bridge=False):
    fields = "LineString?crs=EPSG:5070&field=RROWNER1:string&field=SUBDIV:string"
    if bridge:
        fields += "&field=bridge:string"
    lyr = QgsVectorLayer(fields, "rail", "memory")
    f = QgsFeature(lyr.fields())
    f.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(20.0, 0.0), QgsPointXY(180.0, 0.0)]))
    f.setAttributes(["BNSF", "KO"] + (["yes"] if bridge else []))
    lyr.dataProvider().addFeatures([f])
    return lyr


def road_layer(bridge=False):
    fields = "LineString?crs=EPSG:5070&field=FULL_NAME:string"
    if bridge:
        fields += "&field=bridge:string"
    lyr = QgsVectorLayer(fields, "road", "memory")
    f = QgsFeature(lyr.fields())
    f.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(20.0, 0.0), QgsPointXY(180.0, 0.0)]))
    f.setAttributes(["County Road 1"] + (["yes"] if bridge else []))
    lyr.dataProvider().addFeatures([f])
    return lyr


def samplers_for(folder, crown=True, bridges=None):
    depth = os.path.join(folder, "Depth (Max).tif")
    s = {"depth": RasterSampler(QgsRasterLayer(depth, "d")),
         "vel": RasterSampler(QgsRasterLayer(os.path.join(folder, "Velocity (Max).tif"), "v")),
         "arr": RasterSampler(QgsRasterLayer(os.path.join(folder, "Arrival Time.tif"), "a"))}
    acrs = QgsCoordinateReferenceSystem(CRS)
    if crown:
        s["crown"], s["crown_note"] = CR.open_source(depth, acrs.toWkt())
    else:
        s["crown"], s["crown_note"] = None, "no crown"
    s["bridges"] = bridges or []
    return s, acrs


def osm_rail_bridge():
    return [{"x": 100.0, "y": 0.0, "carries": "rail", "id": "way/254643464",
             "name": "OSM way/254643464", "radius": 40.0}]


def nbi_road_bridge():
    return [{"x": 100.0, "y": 0.0, "carries": "road", "id": "NBI-1",
             "name": "NBI road bridge", "radius": 40.0}]


def run_rail(folder, crown=True, bridges=None, feature_bridge=False):
    s, acrs = samplers_for(folder, crown, bridges)
    checked = []
    res = LN.analyze_rail(rail_layer(feature_bridge), s, acrs,
                          QgsProject.instance().transformContext(),
                          s["depth"].layer.extent(), checked=checked)
    if s.get("crown") is not None:
        s["crown"].close()
    return res, checked


def run_road(folder, crown=True, bridges=None, feature_bridge=False):
    s, acrs = samplers_for(folder, crown, bridges)
    checked = []
    res = LN.analyze_roads(road_layer(feature_bridge), s, acrs,
                           QgsProject.instance().transformContext(),
                           s["depth"].layer.extent(), checked=checked)
    if s.get("crown") is not None:
        s["crown"].close()
    return res, checked


def main():
    tmp = tempfile.mkdtemp(prefix="bridge_deck_")
    try:
        check("15 trains/day stays High", LN.nd_rail_class(False, 15)[0] == "High")
        check("1 train/day stays Medium", LN.nd_rail_class(False, 1)[0] == "Medium")
        check("BNSF KO 15 trains/day stays High",
              LN.nd_rail_class(False, 15)[0] == "High")
        check("Zap line 1 train/day stays Medium",
              LN.nd_rail_class(False, 1)[0] == "Medium")

        # OSM rail bridge, WSE 301 m, approaches 302 m: channel under the deck
        fold = make_run(os.path.join(tmp, "osm"), 301.0)
        res, chk = run_rail(fold, bridges=osm_rail_bridge())
        lc = chk[0]["line_check"] if chk else {}
        check("OSM rail bridge: not counted", res == [], len(res))
        check("OSM rail bridge: decision under bridge, dry deck",
              lc.get("decision") == CR.DECISION_UNDER_BRIDGE, lc)
        qa = LN.checked_to_layer(chk, QgsCoordinateReferenceSystem(CRS))
        qf = next(qa.getFeatures(), None)
        check("QA layer reports under bridge, dry deck",
              qf is not None and qf["Decision"] == CR.DECISION_UNDER_BRIDGE, 
              qf and qf.attributes())

        # water reaches the approach crown
        fold = make_run(os.path.join(tmp, "over"), 303.0)
        res, chk = run_rail(fold, bridges=osm_rail_bridge())
        check("OSM rail bridge: WSE above the deck counts", len(res) == 1, len(res))

        # NARN / OSM bridge=yes on the line itself
        fold = make_run(os.path.join(tmp, "attr"), 301.0)
        res, chk = run_rail(fold, feature_bridge=True)
        lc = chk[0]["line_check"] if chk else {}
        check("bridge=yes on the rail feature: not counted",
              res == [] and lc.get("decision") == CR.DECISION_UNDER_BRIDGE, lc)

        # crown / deck check alone (no mapped bridge): rail opening, dry approaches
        fold = make_run(os.path.join(tmp, "deck"), 301.0)
        res, chk = run_rail(fold)
        lc = chk[0]["line_check"] if chk else {}
        check("rail crown/deck check: dry deck not counted",
              res == [] and lc.get("decision") == CR.DECISION_UNDER_BRIDGE, lc)

        # no WSE / DEM: mapped OSM bridge is not counted as inundation
        fold = make_run(os.path.join(tmp, "nocrown"), 301.0, wse_file=False)
        res, chk = run_rail(fold, crown=False, bridges=osm_rail_bridge())
        lc = chk[0]["line_check"] if chk else {}
        check("no crown source, OSM bridge: under bridge, dry deck",
              res == [] and lc.get("decision") == CR.DECISION_UNDER_BRIDGE, lc)

        # roads: mapped NBI bridge uses the same rule
        fold = make_run(os.path.join(tmp, "road"), 301.0)
        res, chk = run_road(fold, bridges=nbi_road_bridge())
        lc = chk[0]["line_check"] if chk else {}
        check("NBI road bridge: not counted", res == [], len(res))
        check("NBI road bridge: under bridge, dry deck",
              lc.get("decision") == CR.DECISION_UNDER_BRIDGE, lc)

        fold = make_run(os.path.join(tmp, "road_over"), 303.0)
        res, chk = run_road(fold, bridges=nbi_road_bridge())
        check("NBI road bridge: WSE above the deck counts", len(res) == 1, len(res))

        # unmapped road opening: still the road (coulee sag rule)
        fold = make_run(os.path.join(tmp, "road_open"), 301.0)
        res, chk = run_road(fold)
        check("unmapped road opening still counts", len(res) == 1, len(res))

        # matching helpers
        check("stretch_on_bridge hits the OSM point",
              CR.stretch_on_bridge([100.0], [0.0], osm_rail_bridge(), "rail", 1.0,
                                   line_xy=[[20.0, 0.0], [180.0, 0.0]]))
        check("a road bridge does not match a rail stretch",
              not CR.stretch_on_bridge([100.0], [0.0], nbi_road_bridge(), "rail", 1.0,
                                       line_xy=[[20.0, 0.0], [180.0, 0.0]]))
        # a parallel rail 100 ft (~30.5 m) from the OSM point is not on that bridge
        check("a parallel line 30 m away does not inherit the bridge",
              not CR.stretch_on_bridge([100.0], [30.5], osm_rail_bridge(), "rail", 1.0,
                                       line_xy=[[20.0, 30.5], [180.0, 30.5]]))
        geo_wkt = ('GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
                   'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]')
        geo_u = CR.metres_per_unit(geo_wkt, 47.0)
        geo_r = CR.bridge_radius(geo_u)
        check("geographic 200 ft radius is a fraction of a degree, not 61 degrees",
              geo_u > 1000.0 and 0.0001 < geo_r < 0.01, (geo_u, geo_r))
        scales = CR.ground_scales(geo_wkt, 47.0)
        # 70 ft north of the bridge is more than the 50 ft snap
        dlat = (70.0 * FT) / scales[1]
        check("geographic: 70 ft north does not snap",
              not CR.stretch_on_bridge([0.0], [dlat],
                                       [{"x": 0.0, "y": 0.0, "carries": "rail"}],
                                       "rail", geo_u, line_xy=[[-0.01, dlat], [0.01, dlat]],
                                       scales=scales))
        merc = CR.ground_scales("EPSG:3857", 47.0)
        check("Web Mercator ground scale shrinks with latitude",
              0.6 < merc[0] < 0.75, merc)
        recs = CR.bridges_from_records([
            {"category": "Railroad bridge", "carries": "rail", "x": 1.0, "y": 2.0,
             "struct_no": "way/254643464"},
            {"category": "Culvert", "x": 3.0, "y": 4.0},
            {"category": "Road bridge", "carries": "road", "geom": None, "x": 5.0, "y": 6.0},
        ])
        check("bridges_from_records keeps bridges and drops culverts",
              len(recs) == 2 and recs[0]["carries"] == "rail", recs)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n{} failure(s)".format(len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
