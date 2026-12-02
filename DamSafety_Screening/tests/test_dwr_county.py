"""County download: ND DWR dams and dam lines come from the ND DWR MapService.

The network is not called. A SpatiaLite blob built here stands in for the zip the
service returns. Run:
  FAKE_QGIS_FLAVOR=3.40 PYTHONPATH=tests/qgis_mock:<repo> python3 tests/test_dwr_county.py
"""
import os
import sqlite3
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.dirname(HERE))

from nd_dam_screening.core import offline  # noqa: E402
from DamSafety_Core.ui.suite_home import action_rank  # noqa: E402
from DamSafety_Core.damsuite.help_link import shorten_label  # noqa: E402
from DamSafety_Core.damsuite.packengine import DWR_DOWNLOAD_URL, dwr_request  # noqa: E402


def _point(x, y, srid=4269):
    return (b"\x00\x01" + struct.pack("<i", srid) + struct.pack("<dddd", x, y, x, y)
            + b"\x7c" + struct.pack("<Idd", 1, x, y) + b"\xfe")


def _line(pts, srid=4269):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    body = struct.pack("<I", 2) + struct.pack("<I", len(pts))
    for x, y in pts:
        body += struct.pack("<dd", x, y)
    entity = b"\x69" + body
    multi = struct.pack("<I", 5) + struct.pack("<I", 1) + entity
    return (b"\x00\x01" + struct.pack("<i", srid)
            + struct.pack("<dddd", min(xs), min(ys), max(xs), max(ys))
            + b"\x7c" + multi + b"\xfe")


def test_spatialite_point_and_dam_line():
    g = offline.geom_from_spatialite(_point(-98.7, 47.54))
    assert g["type"] == "Point" and abs(g["coordinates"][0] + 98.7) < 1e-9
    g = offline.geom_from_spatialite(_line([(-99.0, 47.6), (-98.8, 47.7), (-98.6, 47.5)]))
    assert g["type"] == "MultiLineString" and len(g["coordinates"][0]) == 3
    assert abs(g["coordinates"][0][1][0] + 98.8) < 1e-9


def _sqlite(path, table, blob, fields):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE geometry_columns (f_table_name TEXT, f_geometry_column TEXT, "
                "geometry_type INT, srid INT)")
    con.execute("INSERT INTO geometry_columns VALUES (?, 'the_geom', 1, 4269)", (table,))
    cols = ", ".join("{} {}".format(n, t) for n, t in fields)
    con.execute('CREATE TABLE "{}" ({}, the_geom BLOB)'.format(table, cols))
    con.commit()
    con.close()


def test_features_copy_the_short_field_names():
    d = tempfile.mkdtemp(prefix="dwr_county_")
    path = os.path.join(d, "Dams.sqlite")
    _sqlite(path, "dams", None, (("structure_id", "INTEGER"), ("dam_name", "TEXT"),
                                 ("max_dam_height", "REAL"), ("normal_vol", "REAL"),
                                 ("max_pool_vol", "REAL"), ("hazard_class", "TEXT"),
                                 ("status", "TEXT")))
    con = sqlite3.connect(path)
    con.execute("INSERT INTO dams VALUES (?,?,?,?,?,?,?,?)",
                (2801, "Sample", 33.0, 100.0, 200.0, "High", "Intact", _point(-97.39, 46.98)))
    con.commit()
    con.close()
    feats = offline._dwr_features(path)
    assert len(feats) == 1
    p = feats[0]["properties"]
    assert p["structure_id"] == 2801 and p["dam_name"] == "Sample"
    assert p["structure_"] == 2801 and p["max_dam_he"] == 33.0
    assert p["max_pool_v"] == 200.0 and p["hazard_cla"] == "High"
    assert p["normal_vol"] == 100.0 and feats[0]["geometry"]["type"] == "Point"


def test_county_download_asks_the_mapservice_and_names_the_layers(monkey=None):
    d = tempfile.mkdtemp(prefix="dwr_dl_")
    gpkg = os.path.join(d, "Eddy_offline.gpkg")
    asked = []
    written = []

    def fetch(qlay, bbox, dest):
        asked.append((qlay, bbox))
        url, form = offline._dwr_form(qlay, bbox)
        assert url == DWR_DOWNLOAD_URL
        assert "mapservice.dwr.nd.gov" in url
        assert form["qlay"] == qlay and form["downloadformat"] == "spat"
        assert form["whichextent"] == "partial"
        path = os.path.join(dest, qlay + ".sqlite")
        if qlay == "Dams":
            _sqlite(path, "dams", None, (("structure_id", "INTEGER"), ("dam_name", "TEXT"),
                                         ("max_dam_height", "REAL"), ("normal_vol", "REAL"),
                                         ("max_pool_vol", "REAL"), ("hazard_class", "TEXT"),
                                         ("status", "TEXT")))
            con = sqlite3.connect(path)
            con.execute("INSERT INTO dams VALUES (?,?,?,?,?,?,?,?)",
                        (1, "Eddy Dam", 12.0, 5.0, 9.0, "Low", "Intact", _point(-98.9, 47.7)))
        else:
            _sqlite(path, "damsline", None, (("structure_id", "INTEGER"), ("status", "TEXT")))
            con = sqlite3.connect(path)
            con.execute("INSERT INTO damsline VALUES (?,?,?)",
                        (1, "Intact", _line([(-99.0, 47.6), (-98.8, 47.7)])))
        con.commit()
        con.close()
        return path

    def to_gpkg(geo, dest, layer_name):
        written.append(layer_name)
        open(dest, "a").close()

    offline._query = lambda *a, **k: []
    offline._fetch_dwr_sqlite = fetch
    offline._to_gpkg = to_gpkg
    r = offline.download_county(gpkg, "Eddy", feedback=None)
    assert r["county"] == "Eddy"
    assert [q for q, _b in asked] == ["Dams", "Damsline"]
    assert written == ["dwr_dams", "dwr_dam_lines"]
    assert any(n.startswith("dwr_dams: 1") for n in r["notes"])
    assert any(n.startswith("dwr_dam_lines: 1") for n in r["notes"])


def test_menu_order_and_short_labels():
    order = [action_rank(n, "") for n in (
        "DamSafetySetupStartAction", "NDSuiteHome", "NDDamScreeningAction",
        "NDBreachRunnerAction", "NDDamHazardHelperAction", "DamSafetyDataMenu",
        "DamSafetyStreamStatsAction", "DamSafetyHazardLiteAction",
        "NDSuiteSettings", "DamSafetyAboutAction")]
    assert order == sorted(order) and len(set(order)) == len(order)
    assert action_rank("", "Start here\u2026") < action_rank("", "Classify\u2026")
    assert action_rank("", "Get basin data from StreamStats\u2026") < action_rank("", "About the dam suite")
    short, full = shorten_label("Dams (output of tool 5 or tool 6)")
    assert short == "Dams" and "tool 5" in full
    short, full = shorten_label("Model cell size (m), 0 = automatic by reservoir size")
    assert short == "Model cell size (m)" and full.startswith("Model cell size")
    assert shorten_label("Flood engine") == ("Flood engine", "")


if __name__ == "__main__":
    test_spatialite_point_and_dam_line()
    test_features_copy_the_short_field_names()
    test_county_download_asks_the_mapservice_and_names_the_layers()
    test_menu_order_and_short_labels()
    print("OK dwr county + menu order")
