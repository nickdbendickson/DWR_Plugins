"""Data 1.5.0: Build offline pack (pack_build.py) with every download mocked.

    python -m pytest -q DamSafety_Data/tests/test_pack_build.py     (from the repository root)

Needs GDAL (osgeo); skipped without it. Checks: the layer registry covers every layer of the
reference ND_Dam_Suite_Pack; one build writes format 2 AND format 1 from the same download, both
pass packcheck, open with offline_pack.open_pack and hold the same layers and counts; the
format-1 pack holds the NLCD raster too (1.5.2); sha256 in the manifests; a second run
downloads nothing and rewrites nothing; the refusal rules; Setup's suite_fill finds the layers.
PR #221 / #223: HPMS_ND_2024 and NDDOT_traffic_counts both kept (AADT comparison); HIFLD only
from user-supplied (DataLumos) files, clipped to ND, no mirror; 3DHP under the NHD names with
the NHD service as fallback; the SARP Aquatic Barrier Inventory (ABI_*, removed / excluded
barriers kept and flagged in barrier_status); ND DEQ layers (NDDEQ_*)."""
import csv
import io
import json
import os
import zipfile

import pytest

gdal = pytest.importorskip("osgeo.gdal")

from DamSafety_Data import build_nd_pack as BP  # noqa: E402
from DamSafety_Data import offline_pack as OP  # noqa: E402
from DamSafety_Data import pack_build as PB  # noqa: E402

REFERENCE = (
    "DWR_dam_lines", "DWR_dams", "DWR_dugout_polygons", "DWR_dugouts", "DWR_unknown_structures",
    "FRA_grade_crossings", "HIFLD_fire_ems_stations", "HIFLD_local_eoc",
    "HIFLD_local_law_enforcement", "HIFLD_wastewater_treatment_plants", "HPMS_ND_2024",
    "NARN_rail_lines", "NBI_bridges", "NDDOT_traffic_counts", "NDGISHUB_address_points",
    "ND_counties", "ND_county_roads", "ND_roads_NG911", "NHD_flowlines", "NHD_waterbodies",
    "NID_dams", "NSI_structures", "OSM_campgrounds", "OSM_lifelines", "OSM_places",
    "USA_Structures", "lifeline_eia_power_plants", "lifeline_nd_assisted_living",
    "lifeline_nd_basic_care", "lifeline_nd_hospitals", "lifeline_nd_skilled_nursing",
    "NLCD_2021_landcover", "SSURGO_hydrologic_group", "SSURGO_soil_texture", "OSM_crossings", "OSM_trailer_parks",
    "ABI_dams", "ABI_small_barriers_surveyed", "ABI_road_crossings_unsurveyed",
    "NDDEQ_landfills", "NDDEQ_source_water_protection_community",
    "NDDEQ_source_water_protection_noncommunity")
HIFLD_FILES = {"HIFLD_fire_ems_stations": "Fire_and_Emergency_Medical_Service_EMS_Stations.gpkg",
               "HIFLD_local_eoc": "Local_Emergency_Operations_Centers_EOC.gpkg",
               "HIFLD_local_law_enforcement": "Local_Law_Enforcement_Locations.gpkg",
               "HIFLD_wastewater_treatment_plants": "Wastewater_Treatment_Plants.gpkg"}
# the fields Setup's suite_fill looks for (DWR, NSI, NID)
FIELDS = ("dam_name", "structure_id", "fd_id", "occtype", "nidid", "longitude")
BBOX = (-100.85, 46.75, -100.70, 46.85)


def _names(table):
    out = set()
    for t in table:
        out.add(t["name"])
        if t["kind"] == "first_of":
            out.update(c[0] for c in t["spec"]["choices"])
    return out


def test_registry_covers_reference_pack():
    table = PB.registry()
    missing = set(REFERENCE) - _names(table)
    assert not missing, missing
    kinds = {t["name"]: t["kind"] for t in table}
    assert kinds["DWR_dams"] == "dwr_download" and kinds["DWR_unknown_structures"] == "none"
    assert kinds["NLCD_2021_landcover"] == "nlcd"
    cats = {t["name"]: t["info"].get("category") for t in table if t["group"] == "hifld"}
    assert cats["HIFLD_local_eoc"] == "Emergency operations center"
    assert kinds["HPMS_ND"] == "first_of" and "NDDOT_traffic_counts" in kinds  # both AADT
    t = {x["name"]: x for x in table}
    assert "NDDOT_traffic_counts" in t["HPMS_ND"]["info"]["note"]
    for n in ("NDDEQ_landfills", "NDDEQ_source_water_protection_community",
              "NDDEQ_source_water_protection_noncommunity"):
        assert t[n]["kind"] == "arcgis" and t[n]["group"] == "nddeq"
        assert t[n]["spec"]["url"].startswith("https://ndgishub.nd.gov/arcgis/rest/")
    from DamSafety_Data.damsuite import gpkgpack as GP
    assert GP.group_of("NDDEQ_landfills") == "nddeq"
    assert kinds["NHD_flowlines"] == kinds["NHD_waterbodies"] == "hydro"
    t = {x["name"]: x for x in table}
    assert "3DHP_all/MapServer/50" in t["NHD_flowlines"]["spec"]["url"]
    assert "NHDPlus_HR" in t["NHD_flowlines"]["spec"]["fallback"]["url"] or \
        "nhd" in t["NHD_flowlines"]["spec"]["fallback"]["url"].lower()
    # HIFLD: no file -> left out with the DataLumos page (no mirror any more)
    h = t["HIFLD_local_eoc"]
    assert h["kind"] == "none" and "datalumos.org" in h["info"]["why"]
    assert not hasattr(PB, "HIFLD_MIRRORS")
    assert t["HIFLD_wastewater_treatment_plants"]["info"]["why"].count("/239262")
    with pytest.raises(TypeError):
        PB.registry(hifld_mirrors=True)
    for n in ("ABI_dams", "ABI_small_barriers_surveyed", "ABI_road_crossings_unsurveyed"):
        assert t[n]["kind"] == "abi" and t[n]["group"] == "barriers"


def test_hifld_files(tmp_path):
    for fn in list(HIFLD_FILES.values()) + ["State_Emergency_Operations_Centers_EOC.gpkg",
                                            "metadata.json",
                                            "ICIS_Wastewater_Treatment_Plants_SIC_Codes.zip",
                                            "Wastewater_Treatment_Plants_NAICS_Codes.csv"]:
        (tmp_path / fn).write_text("x")
    got = PB._hifld_files(str(tmp_path))
    assert {k: os.path.basename(v) for k, v in got.items()} == HIFLD_FILES
    t = {x["name"]: x for x in PB.registry(hifld_folder=str(tmp_path))}
    assert t["HIFLD_local_eoc"]["kind"] == "ogr"
    assert t["HIFLD_local_eoc"]["info"]["source_page"].endswith("/239489")


def test_abi_features():
    head = ["sarpid", "lat", "lon", "huc8", "hasnetwork", "height", "name"]
    rows = [["d1", "46.8", "-100.8", "09030001", "True", "12", "A"],
            ["d2", "46.8", "-100.75", "09030002", "False", "", "B"],
            ["d3", "48.0", "-97.0", "09020001", "True", "3", "C"]]           # outside
    f = PB.abi_features(head, rows, BBOX)
    assert [x["properties"]["sarpid"] for x in f] == ["d1", "d2"]
    p = f[0]["properties"]
    assert p["huc8"] == "09030001" and p["height"] == 12 and p["network"] == "on-network"
    assert f[1]["properties"]["network"] == "off-network" and f[1]["properties"]["height"] is None
    assert f[0]["geometry"] == {"type": "Point", "coordinates": [-100.8, 46.8]}
    assert p["barrier_status"] == "present"


def test_barrier_status_kept_and_flagged():
    head = ["sarpid", "lat", "lon", "hasnetwork", "removed", "excluded", "yearremoved"]
    rows = [["a", "46.8", "-100.8", "True", "no", "no", ""],
            ["b", "46.8", "-100.8", "True", "yes", "no", "2019"],
            ["c", "46.8", "-100.8", "False", "no", "yes", ""],
            ["d", "46.8", "-100.8", "False", "yes", "yes", "2001"]]
    f = PB.abi_features(head, rows, BBOX)
    assert [x["properties"]["barrier_status"] for x in f] == [
        "present", "removed", "excluded", "removed+excluded"]               # none dropped
    assert f[1]["properties"]["removed"] == "yes" and f[1]["properties"]["yearremoved"] == 2019
    assert PB.barrier_status({"Removed": "Yes"}) == "removed"


def test_registry_local_dwr_folder(tmp_path):
    d = tmp_path / "dwr"
    d.mkdir()
    _gpkg(str(d / "DWR_Unknown_Structures.gpkg"), "DWR_Unknown_Structures", 2)
    t = {x["name"]: x for x in PB.registry(dwr_folder=str(d))}
    assert t["DWR_unknown_structures"]["kind"] == "local_gpkg"


def _hifld_gpkg(path, layer):
    """Four points in ND (one with a CWP_NAME) and one with STATE = MN inside the box: kept /
    dropped by the ND filter."""
    from osgeo import ogr, osr
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(path)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    lyr = ds.CreateLayer(layer, srs, ogr.wkbPoint)
    for k in ("CWP_NAME", "STATE"):
        lyr.CreateField(ogr.FieldDefn(k, ogr.OFTString))
    for i, st in enumerate(("ND", "ND", "North Dakota", "", "MN")):
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("CWP_NAME", "Plant %d" % i)
        f.SetField("STATE", st)
        f.SetGeometry(ogr.CreateGeometryFromWkt("POINT (%f 46.8)" % (-100.8 + 0.001 * i)))
        lyr.CreateFeature(f)
    ds = None


def _abi_csv(head, rows):
    b = io.StringIO()
    w = csv.writer(b, quoting=csv.QUOTE_ALL)
    w.writerow(head)
    w.writerows(rows)
    return b.getvalue()


def _abi_download(calls):
    """PB._download stand-in: the public API's state CSV / metadata and the national
    road-crossings zip (two ND rows - one unsurveyed - and one Minnesota row)."""
    def dl(url, dest, refresh, log, max_age=86400):
        calls.append("ABI " + url.split("/public/")[-1].split("/downloads/")[-1])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if url.endswith("/metadata"):
            body = json.dumps({"data_version": "4.4.0", "data_publish_date": "10/09/2026",
                               "citation": "NACC 2026", "terms_of_use": "credit NACC"})
        elif "state?id=ND" in url:
            body = _abi_csv(["sarpid", "lat", "lon", "hasnetwork", "huc8", "state", "removed",
                             "excluded"], [
                ["s%d" % i, "46.8", str(-100.8 + 0.001 * i), "True" if i else "False",
                 "09030001", "ND", "yes" if i == 2 else "no", "no"] for i in range(3)])
        else:
            head = ["SARPID", "lat", "lon", "OnNetwork", "Surveyed", "State"]
            data = _abi_csv(head, [["c1", "46.8", "-100.8", "yes", "not likely", "North Dakota"],
                                   ["c2", "46.8", "-100.79", "yes", "yes", "North Dakota"],
                                   ["c3", "46.8", "-100.78", "no", "not likely", "Minnesota"]])
            with zipfile.ZipFile(dest, "w") as z:
                z.writestr(PB.ABI_ROAD_MEMBER, data)
                z.writestr("README.txt", "Data version: 4.4.0\nData published: 10/09/2026\n")
                z.writestr("TERMS_OF_USE.txt", "By downloading these data, you agree.\n"
                                               "Citation: NACC 2026\n")
            return dest, True
        with open(dest, "w") as f:
            f.write(body)
        return dest, True
    return dl


def _gpkg(path, layer, n, geojson=False):
    from osgeo import ogr, osr
    drv = ogr.GetDriverByName("GeoJSON" if geojson else "GPKG")
    ds = drv.CreateDataSource(path)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    lyr = ds.CreateLayer(layer, srs, ogr.wkbPoint)
    for k in FIELDS:
        lyr.CreateField(ogr.FieldDefn(k, ogr.OFTString))
    for i in range(n):
        f = ogr.Feature(lyr.GetLayerDefn())
        for k in FIELDS:
            f.SetField(k, "x%d" % i)
        f.SetGeometry(ogr.CreateGeometryFromWkt("POINT (%f 46.8)" % (-100.8 + 0.001 * i)))
        lyr.CreateFeature(f)
    # one outside the box: clipped away
    f = ogr.Feature(lyr.GetLayerDefn())
    f.SetGeometry(ogr.CreateGeometryFromWkt("POINT (-97 47)"))
    lyr.CreateFeature(f)
    ds = None
    return path


def _tif(path):
    from osgeo import osr
    ds = gdal.GetDriverByName("GTiff").Create(path, 20, 10, 1, gdal.GDT_Byte)
    ds.SetGeoTransform((-375945.0, 30.0, 0, 2666295.0, 0, -30.0))
    s = osr.SpatialReference()
    s.ImportFromEPSG(5070)
    ds.SetProjection(s.ExportToWkt())
    ds.GetRasterBand(1).Fill(41)
    ds = None
    return path


@pytest.fixture
def mocked(tmp_path, monkeypatch):
    calls = []

    def run_one(ctx, name, label, kind, spec, bbox):
        real = spec["choices"][0][0] if kind == "first_of" else name
        calls.append(real)
        w = ctx.writer
        w.begin(real, label, "https://example.test/" + real, resume=False)
        feats = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [
            -100.8 + 0.001 * i, 46.8]}, "properties": dict({k: "v" for k in FIELDS}, fid=i, CWP_NAME="Plant %d" % i)}
            for i in range(3)]
        w.add(feats, lambda f: "fid:%d" % f["properties"]["fid"])
        return w.finish("mock")

    def dwr(qlay, dest, refresh=False, log=None):
        calls.append("DWR " + qlay)
        os.makedirs(dest, exist_ok=True)
        p = os.path.join(dest, qlay + ".geojson")
        if not os.path.exists(p):
            _gpkg(p, qlay, 4, geojson=True)
        return p, "https://dwr.example.test/" + qlay
    monkeypatch.setattr(BP, "_run_one", run_one)
    monkeypatch.setattr(PB, "dwr_download", dwr)
    monkeypatch.setattr(PB, "_download", _abi_download(calls))
    hf = tmp_path / "hifld"
    hf.mkdir()
    for n, fn in HIFLD_FILES.items():
        _hifld_gpkg(str(hf / fn), n)
    monkeypatch.setattr(PB, "_TEST_HIFLD", str(hf), raising=False)
    # 1.9.0: the OSM layers are mocked through _run_one here - keep the builder off the
    # Geofabrik build (no Overpass probe, no .osm.pbf download); its own tests cover that path.
    monkeypatch.setenv("NDSUITE_OSM_GEOFABRIK", "0")
    # The 3DHP layers are mocked the same way - keep the builder off the national-file route too:
    # with it on, every hydro build first sends a live test request to hydro.nationalmap.gov
    # (and, when that fails, asks The National Map for the 12.5 GB file), so these tests waited
    # on a USGS server and took minutes in CI. test_hydro_downloads_file_when_service_down and
    # test_hydro_download_off_reads_service cover that route with the service mocked.
    monkeypatch.setenv("NDSUITE_3DHP_DOWNLOAD", "0")

    # 1.13.0: the USDA soils (test_soils.py covers the download)
    def soils(grid, dest, log=None, cancel=None, fresh=False):
        calls.append("soils")
        os.makedirs(dest, exist_ok=True)
        return ({n: _tif(os.path.join(dest, n + ".tif")) for n in PB.SL.NAMES},
                {"url": "https://soils.example.test/", "source": "mock"})
    monkeypatch.setattr(PB.SL, "download", soils)
    return calls, _tif(str(tmp_path / "nlcd.tif"))


def _build(out, nlcd, **kw):
    lines = []
    kw.setdefault("hifld_folder", getattr(PB, "_TEST_HIFLD", None))
    r = PB.build(str(out), bbox=BBOX, nlcd_file=nlcd, log=lines.append, **kw)
    return r, lines


def test_build_writes_both_formats(tmp_path, mocked):
    calls, nlcd = mocked
    out = tmp_path / "out"
    out.mkdir()
    r, _ = _build(out, nlcd)
    assert not r["failed"], r["failed"]
    ok, lines = PB.verify(str(out))
    assert ok, lines
    p1, p2 = out / PB.PACK1, out / PB.PACK2
    assert (p1 / "nd_offline_pack.sqlite").is_file() and (p2 / "LAYERS.txt").is_file()
    m1 = json.load(open(str(p1 / "manifest.json")))
    m2 = json.load(open(str(p2 / "manifest.json")))
    # 1.5.2: the format-1 pack holds the NLCD land cover too (the same file as format 2)
    assert "rasters_not_included" not in m1
    assert m1["rasters"]["NLCD_2021_landcover"]["file"] == \
        m2["rasters"]["NLCD_2021_landcover"]["file"] == "landcover/NLCD_2021_landcover.gpkg"
    assert m1["rasters"]["NLCD_2021_landcover"]["sha256"] == \
        m2["rasters"]["NLCD_2021_landcover"]["sha256"]
    assert (p1 / "landcover" / "NLCD_2021_landcover.gpkg").is_file()
    assert set(m1["datasets"]) == set(m2["datasets"])
    assert set(REFERENCE) - {"NLCD_2021_landcover", "DWR_unknown_structures"} - set(PB.SL.NAMES) <= set(
        m2["datasets"])
    assert "DWR_unknown_structures" in m2["left_out"]
    for e in list(m2["datasets"].values()) + list(m2["rasters"].values()):
        assert len(e["sha256"]) == 64 and e["url"] and e["fetched"]
    assert m2["datasets"]["HIFLD_fire_ems_stations"]["category"] == "Fire station"
    assert m1["datasets"]["HIFLD_fire_ems_stations"]["category"] == "Fire station"
    assert m2["datasets"]["DWR_dams"]["count"] == 4             # the point outside is clipped
    # both AADT sources, documented in both manifests and LAYERS.txt
    for m in (m1, m2):
        assert "HPMS_ND_2024" in m["datasets"] and "NDDOT_traffic_counts" in m["datasets"]
        assert "for comparison" in m["datasets"]["HPMS_ND_2024"]["note"]
        assert "for comparison" in m["datasets"]["NDDOT_traffic_counts"]["note"]
    assert m2["datasets"]["HPMS_ND_2024"]["file"] == "roads/HPMS_ND_2024.gpkg"
    layers = (p2 / "LAYERS.txt").read_text()
    assert "for comparison" in layers and "barrier_status" in layers
    # ND DEQ layers: nddeq/ folder, URL / date / sha256 in both formats
    for n in ("NDDEQ_landfills", "NDDEQ_source_water_protection_community",
              "NDDEQ_source_water_protection_noncommunity"):
        assert m2["datasets"][n]["file"] == "nddeq/{}.gpkg".format(n)
        assert m1["datasets"][n]["count"] == m2["datasets"][n]["count"] == 3
        assert m1["datasets"][n]["url"] and m2["datasets"][n]["fetched"]
        assert len(m2["datasets"][n]["sha256"]) == 64 and m1["sha256"]
        assert "Environmental Quality" in m1["datasets"][n]["source"]
    assert "NDDEQ" in layers
    # HIFLD from the folder, the Minnesota point dropped; source page in both manifests
    for m in (m1, m2):
        e = m["datasets"]["HIFLD_local_eoc"]
        assert e["count"] == 4 and e["source_url"].endswith("/239489"), e
        assert len(e["source_sha256"]) == 64
    # 3DHP under the NHD names (the mock answers with plain features)
    assert m2["datasets"]["NHD_flowlines"]["hydro_source"] == "3DHP"
    assert m1["datasets"]["NHD_flowlines"]["hydro_3dhp_name"] == "3DHP_flowlines"
    # Aquatic Barrier Inventory: API layers and the unsurveyed ND road crossings
    d = m2["datasets"]["ABI_dams"]
    assert d["count"] == 3 and d["file"].startswith("barriers/"), d
    assert d["data_version"] == "4.4.0" and d["citation"] and d["terms_of_use"]
    assert d["counts"] == {"network=on-network": 2, "network=off-network": 1,
                           "barrier_status=present": 2, "barrier_status=removed": 1}
    assert "barrier_status" in d["flag_field"] and "barrier_status" in d["note"]
    assert sorted(f["properties"]["barrier_status"] for f in OP.open_pack(str(p1)).query(
        "ABI_dams", BBOX)) == ["present", "present", "removed"]
    rc = m1["datasets"]["ABI_road_crossings_unsurveyed"]
    assert rc["count"] == 1 and "not likely" in rc["filter"] and rc["data_version"] == "4.4.0"
    assert [f["properties"]["sarpid"] for f in OP.open_pack(str(p1)).query(
        "ABI_road_crossings_unsurveyed", BBOX)] == ["c1"]
    rd = OP.open_pack(str(p1))
    f = rd.query("HIFLD_wastewater_treatment_plants", BBOX)
    f = list(f)[0]
    assert f["properties"]["NAME"].startswith("Plant") and \
        f["properties"]["CATEGORY"] == "Wastewater treatment"
    # Setup's suite_fill finds the layers in the output folder
    from DamSafety_Setup import suite_fill as SF
    found = SF.scan(str(p2))[0]
    assert found["roads"].split("|")[0].endswith("ND_roads_NG911.gpkg"), found["roads"]
    for slot in ("dwr", "dugouts", "structures", "roads",  # lines / polygons: live smoke
                 "streams", "waterbodies", "nid", "rail", "bridges"):
        assert slot in found, slot

    # a second run downloads nothing and rewrites no layer file
    stamp = {p: os.path.getmtime(os.path.join(str(p2), *e["file"].split("/")))
             for p, e in m2["datasets"].items()}
    del calls[:]
    r2, lines = _build(out, None)
    assert calls == [], calls
    m2b = json.load(open(str(p2 / "manifest.json")))
    assert {p: os.path.getmtime(os.path.join(str(p2), *e["file"].split("/")))
            for p, e in m2b["datasets"].items()} == stamp
    assert PB.verify(str(out))[0]


def test_only_some_layers(tmp_path, mocked):
    calls, _nlcd = mocked
    out = tmp_path / "o"
    out.mkdir()
    r, _ = _build(out, None, only=["ND_counties", "DWR_dams"])
    assert sorted(calls) == ["DWR Dams", "ND_counties"]
    assert set(r["manifest2"]["datasets"]) == {"ND_counties", "DWR_dams"}
    assert PB.verify(str(out))[0]
    with pytest.raises(PB.PackBuildError):
        _build(out, None, only=["no_such_layer"])


def test_refusals(tmp_path):
    with pytest.raises(PB.PackBuildError):
        PB.check_target("")
    inside = tmp_path / "ND_Dam_Suite_Pack"
    inside.mkdir()
    with pytest.raises(PB.PackBuildError):                        # a pack folder itself
        PB.check_target(str(inside))
    with pytest.raises(PB.PackBuildError):                        # holds a foreign pack
        (inside / "manifest.json").write_text(json.dumps({"format": OP.PACK_FORMAT}))
        PB.check_target(str(tmp_path))
    ours = tmp_path / "ours"
    (ours / PB.PACK2).mkdir(parents=True)
    (ours / PB.PACK2 / "manifest.json").write_text(json.dumps({PB.MARK: "x"}))
    PB.check_target(str(ours))                                    # our own build: resumable
    with pytest.raises(PB.PackBuildError):                        # read by the plugins now
        PB.check_target(str(ours), active=[str(ours / PB.PACK2)])
    PB.check_target(str(tmp_path / "empty"))


class _Svc(object):
    """1.5.1: a fake ArcGIS layer (PB's http_json replaced): a grid of short lines over BBOX;
    object-id queries of a box holding `dead` always fail (HTTP 504); desc_fail: the layer
    description fails (the whole service down)."""
    def __init__(self, props, dead=None, desc_fail=False, first_id=1):
        self.props, self.dead, self.desc_fail = props, dead, desc_fail
        self.geoms = {}
        for j in range(10):
            for i in range(15):
                x, y = -100.848 + 0.01 * i, 46.752 + 0.01 * j
                self.geoms[first_id + i + 15 * j] = (x - 0.001, y - 0.001, x + 0.001, y + 0.001)

    def __call__(self, url, params=None, post=False, retries=None, what=""):
        p = params or {}
        if what == "layer description":
            if self.desc_fail:
                e = BP.BuildError("layer description: {} (HTTP Error 504: Gateway Time-out)"
                                  .format(url))
                e.http_code = 504
                raise e
            return {"objectIdField": "OBJECTID", "maxRecordCount": 2000}
        if p.get("returnIdsOnly"):
            x0, y0, x1, y1 = (float(v) for v in p["geometry"].split(","))
            if self.dead and x0 <= self.dead[0] <= x1 and y0 <= self.dead[1] <= y1:
                e = BP.BuildError("object ids: {} (HTTP Error 504: Gateway Time-out)".format(url))
                e.http_code = 504
                raise e
            return {"objectIds": [k for k, b in sorted(self.geoms.items()) if
                                  b[0] <= x1 and x0 <= b[2] and b[1] <= y1 and y0 <= b[3]]}
        ids = [int(v) for v in p["objectIds"].split(",")]
        return {"features": [{"type": "Feature", "properties": dict(self.props, OBJECTID=i),
                              "geometry": {"type": "LineString", "coordinates": [
                                  list(self.geoms[i][:2]), list(self.geoms[i][2:])]}}
                             for i in ids]}


def test_hydro_per_area_fill_and_3dhp_fields(tmp_path, monkeypatch):
    """1.5.1: 3DHP is read area by area; only the area it cannot serve (HTTP 504 even after
    the split) is read from NHD - the 3DHP features read are kept, every feature says its
    source (hydro_src), the manifest gives the counts and the areas; 3DHP down for a layer:
    all from NHD, and the manifest says why (no more "0 area(s) not read")."""
    from DamSafety_Data.damsuite import hydro3dhp as H
    p3 = {"id3dhp": "a1", "gnisidlabel": "Missouri River", "gnisid": "1",
          "featuretypelabel": "Stream/River", "featuretype": 460, "workunitid": "NHD"}
    svc = {H.FLOWLINE_URL: _Svc(p3, dead=(-100.782, 46.772)),
           H.WATERBODY_URL: _Svc(p3, desc_fail=True)}
    nhd = _Svc({"gnis_name": "Lake", "ftype": 390}, first_id=1001)

    def http_json(url, params=None, post=False, retries=None, what=""):
        for u, s in svc.items():
            if url.startswith(u):
                return s(url, params, post, retries, what)
        return nhd(url, params, post, retries, what)
    monkeypatch.setattr(BP, "http_json", http_json)
    # 1.8.0: this test mocks the 3DHP / NHD web services - keep the builder on the web path
    # (no national-file download); the download path has its own tests below.
    monkeypatch.setenv("NDSUITE_3DHP_DOWNLOAD", "0")
    monkeypatch.setattr(BP, "SPLIT_PAUSE_S", 0.0)
    monkeypatch.setattr(PB, "HYDRO_TILE_DEG", 0.05)
    monkeypatch.setattr(PB, "HYDRO_SPLIT_DEPTH", 2)
    out = tmp_path / "h"
    out.mkdir()
    r, lines = _build(out, None, only=["NHD_flowlines", "NHD_waterbodies"], hifld_folder=None)
    assert not r["failed"], r["failed"]
    m = r["manifest2"]["datasets"]
    fl, wb = m["NHD_flowlines"], m["NHD_waterbodies"]
    assert fl["hydro_source"] == "3DHP+NHD" and fl["count_3dhp"] == 149, fl
    assert fl["count_nhd"] == 1 and fl["coverage_3dhp"]["nhd_migrated"] == 149, fl
    a = fl["areas"]
    assert a["not_from_3dhp"] == 1 and a["filled_from_nhd"] == 1 and a["not_read"] == 0, a
    assert len(a["failed_3dhp_areas"]) == 1 and a["tile_deg"] == 0.05, a
    assert fl["fallback_reason"].startswith("3DHP: 1 area(s) not listed (HTTP Error 504"), fl
    assert "1 of 1 area(s) filled from NHD" in fl["fallback_reason"] and fl["nhd_url"], fl
    assert "0 area(s) not read" not in json.dumps(m)
    assert wb["hydro_source"] == "NHD" and wb["count_3dhp"] == 0 and wb["count_nhd"] == 150
    assert wb["fallback_reason"].startswith("3DHP: 6 area(s) not listed (layer description: HTTP "
                                            "Error 504: Gateway Time-out)"), wb
    assert "504" in wb["fallback_reason"] and "6 of 6 area(s) filled from NHD" in wb[
        "fallback_reason"], wb
    assert any(x.startswith("  NHD fill: reading 1 area(s) from ") for x in lines), lines
    pack = OP.open_pack(str(out / PB.PACK1))
    feats = [f["properties"] for f in pack.query("NHD_flowlines", BBOX)]
    assert sorted(set(f["hydro_src"] for f in feats)) == ["3DHP", "NHD"]
    f3 = [f for f in feats if f["hydro_src"] == "3DHP"][0]
    assert f3["gnis_name"] == "Missouri River" and f3["ftype"] == 460 and f3["fcode"] == 46000
    fn = [f for f in feats if f["hydro_src"] == "NHD"][0]
    assert fn["gnis_name"] == "Lake" and fn["ftype"] == 390 and "id3dhp" not in fn
    assert all(f["hydro_src"] == "NHD" for f in (
        g["properties"] for g in pack.query("NHD_waterbodies", BBOX)))
    assert PB.verify(str(out))[0]


def test_hifld_provenance_by_checksum(tmp_path):
    """1.5.1: a HIFLD file of the reference pack (by sha256) gets its recorded source; any other
    file a neutral credit (no claim where it came from); the date is the file's own."""
    f = tmp_path / "x.gpkg"
    _hifld_gpkg(str(f), "HIFLD_local_eoc")
    t = {"spec": {"path": str(f)}, "group": "hifld",
         "info": {"source_page": PB.DATALUMOS.format(239489)}}
    p = PB._file_prov(t, str(f))
    assert p["source_origin"] == "not recorded" and p["source_url"].endswith("/239489"), p
    assert len(p["source_sha256"]) == 64 and p["source_date_from"], p
    sha = p["source_sha256"]
    try:
        PB.HIFLD_KNOWN[sha] = PB.HIFLD_KNOWN[
            "9867bb5f83c654e65783e259cd2ed1837e0e9352fe3bd8f93d3025a70f59612d"]
        p = PB._file_prov(t, str(f))
        assert p["source_origin"] == "hsdl.org" and "hsdl.org" in p["source"], p
        assert p["source_url"] == PB.C.HIFLD_PORTAL_URL, p
    finally:
        del PB.HIFLD_KNOWN[sha]
    ww = PB.HIFLD_KNOWN["a35916420f516b9f088c8b0b0c0779fe653a720cf7b04f55b9010d8ed4046e4b"]
    assert "239290" in ww["provenance_check"] and ww["source_url"].endswith("/239262")
    hf = tmp_path / "hf"
    hf.mkdir()
    for n, fn in HIFLD_FILES.items():
        _hifld_gpkg(str(hf / fn), n)
    got = [e for e in PB.registry(hifld_folder=str(hf)) if e["group"] == "hifld" and
           e["kind"] == "ogr"]
    assert len(got) == 4
    for e in got:
        assert "Data Rescue Project copy" not in e["info"]["source"], e
        assert "not recorded" in e["info"]["source"], e


def test_usgs_stream_crossings_in_barriers():
    """1.5.5: the USGS Database of Stream Crossings is a pack layer, filed under barriers/."""
    from DamSafety_Data.damsuite import gpkgpack as GP
    reg = {e["name"]: e for e in PB.registry()}
    e = reg["USGS_stream_crossings"]
    assert e["kind"] == "arcgis" and e["group"] == "barriers", e
    assert e["spec"]["url"] == PB.USGS_STREAM_CROSSINGS_URL
    assert "stream_crossings/FeatureServer/0" in e["spec"]["url"]
    assert "crossing_type" in e["spec"]["fields"]
    assert "10.5066/P9YX6KTB" in e["info"]["source"]
    assert GP.group_of("USGS_stream_crossings") == "barriers"


# -------------------------------------------------- 1.8.0: the 3DHP national file --
def _national_3dhp(path):
    """A tiny stand-in for the National Map 3DHP file: one GeoPackage with a 'flowline' and a
    'waterbody' layer in the 3DHP field names, projected (EPSG:26914) like the real file, with
    one feature inside BBOX and one far outside (clipped away)."""
    from osgeo import ogr, osr
    wgs = osr.SpatialReference(); wgs.ImportFromEPSG(4326)
    wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    utm = osr.SpatialReference(); utm.ImportFromEPSG(26914)
    utm.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    to_utm = osr.CoordinateTransformation(wgs, utm)
    drv = ogr.GetDriverByName("GPKG")
    ds = drv.CreateDataSource(path)
    inside = (-100.78, 46.80)       # in BBOX
    outside = (-97.0, 47.0)         # far away: clipped out
    for lname, geom_type, wkt in (
            ("flowline", ogr.wkbLineString, "LINESTRING ({x0} {y0}, {x1} {y1})"),
            ("waterbody", ogr.wkbPolygon,
             "POLYGON (({x0} {y0}, {x1} {y0}, {x1} {y1}, {x0} {y1}, {x0} {y0}))")):
        lyr = ds.CreateLayer(lname, utm, geom_type)
        for fld in ("id3dhp", "gnisidlabel", "featuretypelabel", "gnisid", "featuretype"):
            lyr.CreateField(ogr.FieldDefn(fld, ogr.OFTString))
        for n, (lon, lat) in enumerate((inside, outside)):
            px, py, _ = to_utm.TransformPoint(lon, lat)
            d = 50.0
            g = ogr.CreateGeometryFromWkt(wkt.format(x0=px, y0=py, x1=px + d, y1=py + d))
            f = ogr.Feature(lyr.GetLayerDefn())
            f.SetField("id3dhp", "%s-%d" % (lname, n))
            f.SetField("gnisidlabel", "Missouri River")
            f.SetField("featuretypelabel", "Stream/River" if lname == "flowline" else "Lake/Pond")
            f.SetField("featuretype", "460" if lname == "flowline" else "390")
            f.SetGeometry(g)
            lyr.CreateFeature(f)
    ds = None
    return path


def _no_service(*a, **k):
    e = BP.BuildError("object ids: test (HTTP Error 504: Gateway Time-out)")
    e.http_code = 504
    raise e


def test_hydro_from_national_file(tmp_path, monkeypatch):
    """1.8.0: a 3DHP national file in the data folder's 3dhp/ is used - the layer is cut out of
    it, the 3DHP fields are mapped to NHD fields, and the web service is never called."""
    data = tmp_path / "data"; (data / "3dhp").mkdir(parents=True)
    _national_3dhp(str(data / "3dhp" / "3dhp_all_CONUS_test_GDB.gpkg"))
    monkeypatch.setenv("NDSUITE_DATA", str(data))
    monkeypatch.setattr(BP, "http_json", _no_service)        # any web call fails the test
    out = tmp_path / "h"; out.mkdir()
    r, lines = _build(out, None, only=["NHD_flowlines", "NHD_waterbodies"], hifld_folder=None)
    assert not r["failed"], r["failed"]
    m = r["manifest2"]["datasets"]
    fl = m["NHD_flowlines"]
    assert fl["hydro_route"] == "national file" and fl["count_3dhp"] == 1, fl
    assert fl["count_nhd"] == 0 and "national file" in fl["source"], fl
    assert any("national file found" in x for x in lines), lines
    pack = OP.open_pack(str(out / PB.PACK1))
    feats = [f["properties"] for f in pack.query("NHD_flowlines", BBOX)]
    assert len(feats) == 1 and feats[0]["hydro_src"] == "3DHP", feats
    assert feats[0]["gnis_name"] == "Missouri River" and feats[0]["ftype"] == 460, feats[0]
    assert all(f["properties"]["hydro_src"] == "3DHP"
               for f in pack.query("NHD_waterbodies", BBOX))


def test_hydro_downloads_file_when_service_down(tmp_path, monkeypatch):
    """1.8.0: with no file and the 3DHP service failing its test, the builder downloads the
    national file (once) and cuts the layer out of it instead of hammering the service."""
    nat = _national_3dhp(str(tmp_path / "3dhp_all_CONUS_test_GDB.gpkg"))
    data = tmp_path / "data"; data.mkdir()
    monkeypatch.setenv("NDSUITE_DATA", str(data))
    monkeypatch.setenv("NDSUITE_3DHP_DOWNLOAD", "1")

    calls = {"probe": 0, "download": 0}

    def http_json(url, params=None, post=False, retries=None, what=""):
        calls["probe"] += 1
        _no_service()
    monkeypatch.setattr(BP, "http_json", http_json)
    monkeypatch.setattr(PB, "_newest_3dhp_product",
                        lambda log: ("https://example.test/3dhp_conus_test.gpkg", os.path.getsize(nat)))

    def fake_resume(url, dest, max_age=0, refresh=False, beat=None):
        calls["download"] += 1
        import shutil as _sh
        _sh.copyfile(nat, dest)
        return dest, True
    monkeypatch.setattr(BP, "_download_resume", fake_resume)
    monkeypatch.setattr(PB, "DISK_MARGIN", 0)

    out = tmp_path / "h"; out.mkdir()
    r, lines = _build(out, None, only=["NHD_flowlines", "NHD_waterbodies"], hifld_folder=None)
    assert not r["failed"], r["failed"]
    assert calls["download"] == 1, calls                 # downloaded once, reused for both layers
    fl = r["manifest2"]["datasets"]["NHD_flowlines"]
    assert fl["hydro_route"] == "national file", fl
    assert "not answering" in fl["fallback_reason"] and "504" in fl["fallback_reason"], fl
    # the downloaded file lands in the data folder's 3dhp/, kept for later builds / the Updater
    assert (data / "3dhp" / "3dhp_conus_test.gpkg").is_file()
    assert any("not answering" in x and "national file" in x for x in lines), lines


def test_hydro_download_off_reads_service(tmp_path, monkeypatch):
    """1.8.0: with the download turned off and no file, the builder reads the web service area by
    area as before (no probe, no download)."""
    from DamSafety_Data.damsuite import hydro3dhp as H
    data = tmp_path / "data"; data.mkdir()
    monkeypatch.setenv("NDSUITE_DATA", str(data))
    monkeypatch.setenv("NDSUITE_3DHP_DOWNLOAD", "0")
    p3 = {"id3dhp": "a1", "gnisidlabel": "Missouri River", "gnisid": "1",
          "featuretypelabel": "Stream/River", "featuretype": 460, "workunitid": "NHD"}
    svc = {H.FLOWLINE_URL: _Svc(p3), H.WATERBODY_URL: _Svc(p3)}
    nhd = _Svc({"gnis_name": "Lake", "ftype": 390}, first_id=1001)

    def http_json(url, params=None, post=False, retries=None, what=""):
        for u, s in svc.items():
            if url.startswith(u):
                return s(url, params, post, retries, what)
        return nhd(url, params, post, retries, what)
    monkeypatch.setattr(BP, "http_json", http_json)
    monkeypatch.setattr(BP, "SPLIT_PAUSE_S", 0.0)
    monkeypatch.setattr(PB, "HYDRO_TILE_DEG", 0.05)
    monkeypatch.setattr(PB, "HYDRO_SPLIT_DEPTH", 2)
    out = tmp_path / "h"; out.mkdir()
    r, _ = _build(out, None, only=["NHD_flowlines"], hifld_folder=None)
    assert not r["failed"], r["failed"]
    fl = r["manifest2"]["datasets"]["NHD_flowlines"]
    assert fl["hydro_route"] == "web service" and fl["count_3dhp"] == 150, fl


# ---------------------------------------- 1.9.0: the OSM Geofabrik extract --
def _osm_gpkg(path, name):
    """A tiny stand-in for an osm_layers GeoPackage: one point layer named `name` with an osm_id,
    one feature inside BBOX and one far outside (clipped away)."""
    from osgeo import ogr, osr
    srs = osr.SpatialReference(); srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(path)
    lyr = ds.CreateLayer(name, srs, ogr.wkbPoint)
    for fld in ("name", "category", "osm_id", "operator"):
        lyr.CreateField(ogr.FieldDefn(fld, ogr.OFTString))
    for i, (lon, lat) in enumerate(((-100.78, 46.80), (-97.0, 47.0))):
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("name", "Station %d" % i)
        f.SetField("category", "fire_station")
        f.SetField("osm_id", "node/%d" % (1000 + i))
        f.SetGeometry(ogr.CreateGeometryFromWkt("POINT (%f %f)" % (lon, lat)))
        lyr.CreateFeature(f)
    ds = None
    return path


def test_osm_from_geofabrik_file(tmp_path, monkeypatch):
    """1.9.0: an OSM layer file in the data folder's osm_layers/ is read instead of Overpass."""
    data = tmp_path / "data"; (data / "osm_layers").mkdir(parents=True)
    _osm_gpkg(str(data / "osm_layers" / "OSM_lifelines.gpkg"), "OSM_lifelines")
    monkeypatch.setenv("NDSUITE_DATA", str(data))

    def no_overpass(ctx, name, label, kind, spec, bbox):
        raise AssertionError("Overpass should not be called when the file exists")
    monkeypatch.setattr(BP, "_run_one", no_overpass)

    out = tmp_path / "o"; out.mkdir()
    r, lines = _build(out, None, only=["OSM_lifelines"], hifld_folder=None)
    assert not r["failed"], r["failed"]
    e = r["manifest2"]["datasets"]["OSM_lifelines"]
    assert e["osm_route"] == "geofabrik file" and e["count"] == 1, e
    assert any("OSM layer file found" in x for x in lines), lines


def test_osm_builds_geofabrik_when_overpass_down(tmp_path, monkeypatch):
    """1.9.0: no file + Overpass failing its test -> the Geofabrik extract is built once into
    osm_layers/ and the layers are read from it (not from Overpass)."""
    data = tmp_path / "data"; data.mkdir()
    monkeypatch.setenv("NDSUITE_DATA", str(data))
    monkeypatch.setenv("NDSUITE_OSM_GEOFABRIK", "1")
    monkeypatch.setattr(PB, "_overpass_down", lambda ctx: "HTTP Error 504: Gateway Time-out")

    built = {"n": 0}

    def fake_build(ctx, out_dir):
        built["n"] += 1
        os.makedirs(out_dir, exist_ok=True)
        for nm in ("OSM_lifelines", "OSM_places"):
            _osm_gpkg(os.path.join(out_dir, nm + ".gpkg"), nm)
    monkeypatch.setattr(PB, "_build_osm_geofabrik", fake_build)

    def no_overpass(ctx, name, label, kind, spec, bbox):
        raise AssertionError("Overpass should not be read after the Geofabrik build")
    monkeypatch.setattr(BP, "_run_one", no_overpass)

    out = tmp_path / "o"; out.mkdir()
    r, lines = _build(out, None, only=["OSM_lifelines", "OSM_places"], hifld_folder=None)
    assert not r["failed"], r["failed"]
    assert built["n"] == 1, built                        # built once, reused for both layers
    e = r["manifest2"]["datasets"]["OSM_lifelines"]
    assert e["osm_route"] == "geofabrik file" and "not answering" in e["fallback_reason"], e
    assert (data / "osm_layers" / "OSM_lifelines.gpkg").is_file()
    assert any("Overpass API is not answering" in x for x in lines), lines


def test_osm_geofabrik_not_built_twice_when_the_build_fails(tmp_path, monkeypatch):
    """The probe says Overpass is down and the Geofabrik build fails, so there is no file and
    Overpass is read after all. That read failing busy must not start the same ~200 MB download
    a second time in one pack build: the extract is built once and the Overpass error stands."""
    data = tmp_path / "data"; data.mkdir()
    monkeypatch.setenv("NDSUITE_DATA", str(data))
    monkeypatch.setenv("NDSUITE_OSM_GEOFABRIK", "1")
    monkeypatch.setattr(PB, "_overpass_down", lambda ctx: "HTTP Error 504: Gateway Time-out")

    built = {"n": 0}

    def fake_build(ctx, out_dir):
        built["n"] += 1
        raise RuntimeError("no space left on device")
    monkeypatch.setattr(PB, "_build_osm_geofabrik", fake_build)

    # what packengine.fetch_osm raises when a tile comes back on a busy service
    busy = "1 of 4 areas failed: Overpass: {} (HTTP Error 503: Service Unavailable)".format(
        PB.C.OVERPASS_URL)

    def busy_overpass(ctx, name, label, kind, spec, bbox):
        raise BP.BuildError(busy)
    monkeypatch.setattr(BP, "_run_one", busy_overpass)

    out = tmp_path / "o"; out.mkdir()
    r, lines = _build(out, None, only=["OSM_lifelines"], hifld_folder=None)
    assert built["n"] == 1, built
    assert r["failed"].get("OSM_lifelines") == busy, r["failed"]
    assert any("NOT built from Geofabrik" in x for x in lines), lines


def test_osm_uses_overpass_when_up(tmp_path, monkeypatch):
    """1.9.0: with no file and Overpass answering its test, the layer is read from Overpass as
    before (no Geofabrik download)."""
    data = tmp_path / "data"; data.mkdir()
    monkeypatch.setenv("NDSUITE_DATA", str(data))
    monkeypatch.setenv("NDSUITE_OSM_GEOFABRIK", "1")
    monkeypatch.setattr(PB, "_overpass_down", lambda ctx: "")      # Overpass up

    def fake_build(ctx, out_dir):
        raise AssertionError("Geofabrik should not be built when Overpass is up")
    monkeypatch.setattr(PB, "_build_osm_geofabrik", fake_build)

    seen = []

    def run_one(ctx, name, label, kind, spec, bbox):
        seen.append((name, kind))
        w = ctx.writer
        w.begin(name, label, "overpass://" + name, resume=False)
        w.add([{"type": "Feature", "geometry": {"type": "Point", "coordinates": [-100.8, 46.8]},
                "properties": {"fid": 1, "osm_id": "node/7"}}], lambda f: "fid:1")
        return w.finish("mock overpass")
    monkeypatch.setattr(BP, "_run_one", run_one)

    out = tmp_path / "o"; out.mkdir()
    r, _ = _build(out, None, only=["OSM_lifelines"], hifld_folder=None)
    assert not r["failed"], r["failed"]
    assert ("OSM_lifelines", "osm") in seen, seen
    assert r["manifest2"]["datasets"]["OSM_lifelines"]["osm_route"] == "overpass"


# --------------------------------------------------------------- sample dam --
def _tiny_sample(monkeypatch, lon=-100.78, lat=46.80):
    """Data 1.11.0: a small sample dam (250 x 130 cells) in place of the real one, inside BBOX."""
    from DamSafety_Data.damsuite import sample_dam as SD
    monkeypatch.setattr(SD, "TILE_PX", 100)
    monkeypatch.setattr(SD, "RETRY_WAIT_S", 0.0)
    monkeypatch.setattr(SD, "MIN_DEM_BYTES", 1000)
    monkeypatch.setitem(SD.SAMPLES, "T-SAMPLE", SD.Sample(
        dam_id="T-SAMPLE", name="Tiny Test Dam",
        fields={"dam_id": "T-SAMPLE", "name": "Tiny Test Dam", "lon": lon, "lat": lat,
                "x": 1200.0, "y": 5700.0, "crs": "EPSG:5070", "height_ft": 20.0,
                "storage_acft": 100.0},
        box=(1000.0, 5000.0, 3500.0, 6300.0), z_range_m=(200.0, 500.0),
        about="a test dam.", note="test sample"))
    monkeypatch.setattr(SD, "DEFAULT", "T-SAMPLE")
    return SD


def _sample_service(calls):
    import urllib.parse

    import numpy as np
    from osgeo import osr

    def fetch(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        x0, y0, x1, y1 = (float(v) for v in q["bbox"][0].split(","))
        w, h = (int(v) for v in q["size"][0].split(","))
        calls.append(url)
        name = "/vsimem/pack_sample_{}.tif".format(len(calls))
        ds = gdal.GetDriverByName("GTiff").Create(name, w, h, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((x0, (x1 - x0) / w, 0.0, y1, 0.0, -(y1 - y0) / h))
        sr = osr.SpatialReference()
        sr.ImportFromEPSG(5070)
        ds.SetProjection(sr.ExportToWkt())
        ds.GetRasterBand(1).WriteArray(np.full((h, w), 300.0, "float32"))
        ds = None
        f = gdal.VSIFOpenL(name, "rb")
        gdal.VSIFSeekL(f, 0, 2)
        n = gdal.VSIFTellL(f)
        gdal.VSIFSeekL(f, 0, 0)
        raw = bytes(gdal.VSIFReadL(1, n, f))
        gdal.VSIFCloseL(f)
        gdal.Unlink(name)
        return raw
    return fetch


def test_build_writes_the_sample_dam_into_the_format2_pack(tmp_path, mocked, monkeypatch):
    """1.11.0: the last step of a full build writes the sample dam (record + 10 m terrain) into
    ND_Dam_Suite_Pack/sample_dam/<dam ID>/; the packs still verify; a second build downloads
    nothing."""
    SD = _tiny_sample(monkeypatch)
    _calls, nlcd = mocked
    out = tmp_path / "out"
    out.mkdir()
    got = []
    r, lines = _build(out, nlcd, sample_fetch=_sample_service(got))
    assert not r["failed"], r["failed"]
    folder = out / PB.PACK2 / "sample_dam" / "T-SAMPLE"
    assert r["sample"] == str(folder) and r["sample_error"] == "" and len(got) == 6
    assert sorted(p.name for p in folder.iterdir()) == [
        "README.txt", "T-SAMPLE_10m_5070.tif", "dam.json", "sample.json"]
    assert PB.sample_folder(str(out)) == str(folder) == SD.find(str(out / PB.PACK2))
    assert not (out / PB.PACK1 / "sample_dam").exists()          # format 2 only
    ok, checked = PB.verify(str(out))
    assert ok, checked
    assert any("Sample dam: written" in m for m in lines), lines[-6:]
    r2, lines2 = _build(out, nlcd, sample_fetch=_sample_service(got))
    assert r2["sample"] == str(folder) and len(got) == 6
    assert any("already there" in m for m in lines2)


def test_a_sample_dam_that_cannot_be_downloaded_does_not_fail_the_build(tmp_path, mocked,
                                                                        monkeypatch):
    _tiny_sample(monkeypatch)
    _calls, nlcd = mocked
    out = tmp_path / "out"
    out.mkdir()

    def down(url):
        raise OSError("network is unreachable")
    r, lines = _build(out, nlcd, sample_fetch=down)
    assert not r["failed"], r["failed"]                          # the layers are all there
    assert r["sample"] == "" and "network is unreachable" in r["sample_error"]
    assert any("sample dam was NOT added" in m for m in lines)
    assert PB.sample_folder(str(out)) == ""
    ok, checked = PB.verify(str(out))
    assert ok, checked
    # added afterwards, without building any layer again
    got = []
    folder = PB.add_sample(str(out), log=lines.append, fetch=_sample_service(got))
    assert folder == PB.sample_folder(str(out)) and len(got) == 6
    with pytest.raises(PB.PackBuildError, match="no pack built"):
        PB.add_sample(str(tmp_path / "empty"), fetch=_sample_service(got))


def test_the_sample_dam_is_left_out_of_partial_builds_and_other_areas(tmp_path, mocked,
                                                                     monkeypatch):
    SD = _tiny_sample(monkeypatch)
    _calls, nlcd = mocked
    assert PB.sample_in_area(BBOX) is True
    assert PB.sample_in_area((-99.0, 46.0, -98.0, 47.0)) is False
    assert PB.sample_in_area(BBOX, "NO-SUCH") is False
    # the real sample dam is in the statewide area and not in this test's box
    assert PB.sample_in_area(PB.nd_bbox(), "DWR-2801") and not PB.sample_in_area(BBOX, "DWR-2801")

    def never(url):
        raise AssertionError("the sample dam must not be downloaded here")
    out = tmp_path / "out"
    out.mkdir()
    r, _ = _build(out, nlcd, only=["ND_counties"], sample_fetch=never)
    assert r["sample"] == "" and r["sample_error"] == ""
    r, _ = _build(out, nlcd, sample=False, sample_fetch=never)
    assert r["sample"] == "" and r["sample_error"] == ""
    monkeypatch.setitem(SD.SAMPLES, "T-SAMPLE", SD.SAMPLES["T-SAMPLE"]._replace(
        fields=dict(SD.SAMPLES["T-SAMPLE"].fields, lon=-97.0)))
    r, _ = _build(out, nlcd, sample_fetch=never)                 # outside the pack's area
    assert r["sample"] == "" and r["sample_error"] == ""


def test_isolated_build_leaves_the_shared_cancel_flag_alone():
    from DamSafety_Data.damsuite import packengine as ENG
    ENG._CANCEL.set()
    PB._begin_build_cancel(True)
    assert ENG._CANCEL.is_set()
    assert PB._mark_build_cancel(True, lambda: True) is True
    assert ENG._CANCEL.is_set()
    ENG._CANCEL.clear()
    assert PB._mark_build_cancel(True, lambda: False) is False
    assert not ENG._CANCEL.is_set()
    ENG._CANCEL.set()
    PB._begin_build_cancel(False)
    assert not ENG._CANCEL.is_set()
    assert PB._mark_build_cancel(False, lambda: True) is True
    assert ENG._CANCEL.is_set()
    ENG._CANCEL.clear()


def test_build_passes_isolate_cancel(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(PB, "check_target", lambda out, active=(): (
        str(tmp_path / "p2"), str(tmp_path / "p1"), str(tmp_path / "wk")))

    def fake_build(*args):
        seen["isolate"] = args[-1]
        return {"failed": {}}

    monkeypatch.setattr(PB, "_build", fake_build)
    monkeypatch.setattr(PB, "_lock", lambda wk, log: str(tmp_path / "no-lock"))
    PB.build(str(tmp_path), only=["DWR_dams"], isolate_cancel=True, sample=False)
    assert seen["isolate"] is True
    PB.build(str(tmp_path), only=["DWR_dams"], sample=False)
    assert seen["isolate"] is False
