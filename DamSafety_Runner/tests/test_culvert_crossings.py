"""3.138.0: SARP / USGS stream crossing points as Runner crossing locations and types
(core/culvert_guess.py crossing_record, apply_crossings, drop_not_culverts, bridge_crossings,
write_shared_file). They place and type crossings; they never size one."""
import json
import os
import sqlite3
import struct
import tempfile

from nd_breach_runner.tests.registry import test as register

FT = 0.3048


def _sarp(sid, x, y, ctype="Culvert", surveyed=None, removed="no", **kw):
    from nd_breach_runner.core import culvert_guess as cg
    p = {"SARPID": sid, "CrossingType": ctype, "Removed": removed, "River": "Maple River",
         "Road": "Cass 10", "Condition": "Poor", "Constriction": "Severe", "YearSurveyed": 2019}
    if surveyed is not None:
        p["Surveyed"] = surveyed
    p.update(kw)
    return cg.inventory_record(p, (x, y))


def _usgs(cid, x, y, ctype="tiger2020 road", oid=1):
    from nd_breach_runner.core import culvert_guess as cg
    return cg.inventory_record({"OBJECTID": oid, "stream_crossing_id": cid,
                                "crossing_type": ctype,
                                "tiger2020_feature_names": "County Rd 26",
                                "nhdhr_gnis_stream_name": "Swan Creek"}, (x, y))


def _path():
    return [[(-1000.0, 0.0), (1000.0, 0.0)]]              # flow path along x, upstream first


@register
def crossing_records_read_sarp_and_usgs_types_ranks_no_size():
    from nd_breach_runner.core import culvert_guess as cg
    s = _sarp("sm1", 0.0, 0.0)
    assert s["kind"] == "crossing" and s["source"] == "SARP" and s["id"] == "sm1"
    assert s["crossing_type"] == "culvert" and s["rank"] == 0 and s["surveyed"] is True
    assert s["span_ft"] is None and s["rise_ft"] is None and s["barrels"] is None
    assert s["condition"] == "Poor" and s["road"] == "Cass 10"
    u = _sarp("cr2", 0.0, 0.0, "Assumed culvert", surveyed="not likely")
    assert u["rank"] == 2 and u["surveyed"] is False and u["crossing_type"] == "culvert"
    # only an explicit yes is surveyed (Nick's review 12-07): blank / unknown / not surveyed /
    # likely rank as unsurveyed; without a surveyed field, a survey year is needed
    for v in ("", "unknown", "not surveyed", "likely", "Not Likely", "no"):
        r = _sarp("x", 0, 0, surveyed=v)
        assert r["surveyed"] is False and r["rank"] == 2, (v, r)
    assert _sarp("x", 0, 0, surveyed="Yes")["rank"] == 0
    assert _sarp("x", 0, 0, YearSurveyed=0)["surveyed"] is False
    assert _sarp("x", 0, 0, YearSurveyed="")["surveyed"] is False
    # a blank-surveyed bridge no longer outranks a USGS NBI-typed culvert at the same place
    from nd_breach_runner.core import culvert_guess as cg0
    blank = _sarp("smB", 5.0, 0.0, "Bridge", surveyed="")
    nbi = _usgs("C7", 0.0, 0.0, "culvert")
    g0 = cg0.guess_crossings([[(0.0, -100.0), (0.0, 100.0)]], _path())
    r0, _ = cg0.apply_crossings(g0, [blank, nbi], _path(), 75.0)
    assert r0[0]["crossing_type"] == "culvert" and r0[0]["crossing_source"].startswith("USGS C7")
    assert _sarp("sm3", 0, 0, "Bridge")["crossing_type"] == "bridge"
    assert _sarp("sm4", 0, 0, "Ford / low water crossing")["crossing_type"] == "ford"
    assert _sarp("sm5", 0, 0, "Natural ford")["crossing_type"] == "ford"
    assert _sarp("sm6", 0, 0, "No crossing")["crossing_type"] == "none"
    assert _sarp("sm7", 0, 0, "Unknown")["crossing_type"] == "unknown"
    r = _sarp("sm8", 0, 0, "Bridge", removed="yes", YearRemoved="2021")
    assert r["crossing_type"] == "unknown" and "removed" in r["notes"][0]
    t = _usgs("C1", 0, 0)
    assert t["source"] == "USGS" and t["crossing_type"] == "unknown" and t["rank"] == 3
    b = _usgs("C2", 0, 0, "bridge")
    assert b["crossing_type"] == "bridge" and b["rank"] == 1
    assert _usgs("C3", 0, 0, "culvert")["crossing_type"] == "culvert"
    # the inventory schemas are unchanged, and crossings never size a guess
    inv, pts = cg.split_crossings([s, t, cg.inventory_record(
        {"STRUCTURE_NUMBER_008": "9", "STRUCTURE_TYPE_043B": "19", "MAX_SPAN_LEN_MT_048": 3.0},
        (0.0, 0.0))])
    assert [r["source"] for r in inv] == ["NBI"] and len(pts) == 2
    g = cg.guess_crossings([[(0.0, -100.0), (0.0, 100.0)]], _path())
    rows, notes = cg.match_inventory(g, [s, t], 75.0)
    assert rows[0].get("match_m") is None and rows[0]["width_m"] == 1.2 and not notes


@register
def crossing_points_tag_guesses_and_add_crossings_on_the_path():
    from nd_breach_runner.core import culvert_guess as cg
    road = [(0.0, -100.0), (0.0, 100.0)]
    g = cg.guess_crossings([road], _path())               # one guess at (0, 0)
    pts = [_usgs("C1", 30.0, 10.0, oid=1), _usgs("C1", 33.0, 12.0, oid=2),   # same id: one
           _sarp("sm1", 40.0, -5.0),                      # better rank, tags the guess
           _usgs("C9", 500.0, 40.0, "culvert"),            # no road there: a new crossing
           _usgs("C10", -600.0, 300.0)]                    # far off the path: ignored
    rows, notes = cg.apply_crossings(g, pts, _path(), 75.0)
    assert len(rows) == 2, rows
    t = rows[0]
    assert t["crossing_source"].startswith("SARP sm1") and t["crossing_type"] == "culvert"
    assert abs(t["crossing_m"] - 40.31) < 0.1 and t["xy"] == (0.0, 0.0)
    assert t["source"] == "guess" and t["surveyed"] is False and "SARP field-surveyed" in \
        t["crossing_note"]
    n = rows[1]
    assert n["from_crossing"] and n["crossing_source"] == "USGS C9"
    assert n["name"].startswith("guess: USGS C9 crossing") and n["xy"] == (500.0, 0.0)
    assert n["width_m"] == 1.2 and n["height_m"] == 0.9 and n["chan_dir"] == (1.0, 0.0)
    bl = cg.burn_line(n)                                   # barrel along the flow path
    assert abs(bl[0][1]) < 1e-9 and abs(bl[-1][1]) < 1e-9 and bl[0][0] < bl[-1][0]
    # the two USGS rows of C1 and the SARP point 18 m away are one crossing
    assert "5 within the search (3 crossing(s)" in notes[0], notes
    rows2, _ = cg.apply_crossings(g, pts[:2], _path(), 75.0)
    assert len(rows2) == 1 and rows2[0]["crossing_source"].startswith("USGS C1")
    # snap distance: a point 40 m off the path is not added with snap_m 30
    rows3, _ = cg.apply_crossings([], [pts[3]], _path(), 75.0, snap_m=30.0)
    assert rows3 == []
    # a USGS point on a trail / private road (TIGER class) tags a guess but adds no crossing
    from nd_breach_runner.core import culvert_guess as cg2
    tr = cg2.inventory_record({"stream_crossing_id": "C20", "crossing_type": "tiger2020 road",
                               "tiger2020_mtfcc_feature_class": "S1740"}, (800.0, 5.0))
    assert tr["minor"] is True and tr["road_class"] == "S1740"
    rows4, n4 = cg.apply_crossings([], [tr], _path(), 75.0)
    assert rows4 == [] and "1 on a trail or private road" in n4[0], n4
    rows5, _ = cg.apply_crossings(cg.guess_crossings([[(800.0, -50.0), (800.0, 50.0)]],
                                                     _path()), [tr], _path(), 75.0)
    assert rows5[0]["crossing_source"] == "USGS C20"
    # the new crossing goes through the rest of the culvert step like any guess
    ss = cg.guess_structures(rows)
    assert len(ss) == 2 and all(s.surveyed is False for s in ss)


@register
def crossing_types_bridge_ford_are_not_culverts_unless_inventory_sized():
    from nd_breach_runner.core import culvert_guess as cg
    g = cg.guess_crossings([[(0.0, -100.0), (0.0, 100.0)], [(300.0, -100.0), (300.0, 100.0)],
                            [(600.0, -100.0), (600.0, 100.0)]], _path())
    pts = [_sarp("sm1", 5.0, 0.0, "Bridge"), _sarp("sm2", 305.0, 0.0, "Ford / low water crossing"),
           _usgs("C3", 605.0, 0.0, "bridge")]
    rows, _ = cg.apply_crossings(g, pts, _path(), 75.0)
    nddot = cg.inventory_record({"BRIDGE_ID": "09-1", "DESIGNMAINDESC": "Culvert",
                                 "CULVERT": "DOUBLE 10X7X88' RCB"}, (610.0, 0.0))
    rows, _ = cg.match_inventory(rows, [nddot], 75.0)
    kept, dropped, notes = cg.drop_not_culverts(rows)
    assert [r["kind"] for r in dropped] == ["bridge", "ford"]
    assert "not modelled as a culvert: a bridge" in dropped[0]["note"]
    assert len(kept) == 1 and kept[0]["source"] == "NDDOT 09-1"      # the inventory wins
    assert "the inventory culvert is kept" in kept[0]["note"]
    assert "1 bridge, 1 ford" in notes[0], notes
    # bridges stay open in the crest burn
    from nd_breach_runner.core import crestburn
    bp = crestburn.bridge_points(cg.bridge_crossings(pts))
    assert [(x, y) for x, y, _r in bp] == [(5.0, 0.0), (605.0, 0.0)]
    # the CSV lists the dropped ones too, with the crossing columns
    p = os.path.join(tempfile.mkdtemp(), "c.csv")
    cg.write_candidates_csv(p, kept + dropped)
    head, *body = open(p).read().splitlines()
    h = head.split(",")
    assert h[-3:] == ["crossing_source", "crossing_type", "crossing_m"]
    assert [b.split(",")[h.index("kind")] for b in body] == ["culvert", "bridge", "ford"]


@register
def shared_culvert_file_is_boanns_format_and_reads_back():
    from nd_breach_runner.core import culvert_guess as cg
    from nd_breach_runner.core.metalterrain import crossings as X
    g = cg.guess_crossings([[(0.0, -100.0), (0.0, 100.0)]], _path())
    rows, _ = cg.apply_crossings(g, [_sarp("sm1", 5.0, 0.0), _usgs("C9", 500.0, 10.0)],
                                 _path(), 75.0)
    rows[0].update(invert_up_m=100.0, invert_dn_m=99.5)
    rows[1].update(invert_up_m=98.0, invert_dn_m=97.8)
    rows.append(dict(rows[0], name="no inverts", invert_up_m=None))   # not modelled: skipped
    d = tempfile.mkdtemp()
    path, n = cg.write_shared_file(os.path.join(d, cg.SHARED_FILE), rows, "EPSG:26914")
    assert n == 2 and os.path.basename(path) == "culverts.geojson"
    fc = json.load(open(path))
    assert fc["crs"]["properties"]["name"] == "EPSG:26914"
    pr = fc["features"][0]["properties"]
    assert pr["crossing_source"] == "SARP sm1" and pr["crossing_type"] == "culvert"
    assert pr["units"] == "feet" and abs(pr["span_ft"] - 1.2 / FT) < 1e-3
    back = X.read_geojson(path)
    assert abs(back[0]["invert_up_m"] - 100.0) < 1e-3 and abs(back[1]["rise_m"] - 0.9) < 1e-3
    sp = X.specs(back)                                     # what `boann prep deck` writes
    assert len(sp) == 2 and sp[1]["inv_dn"] == back[1]["invert_dn_m"]
    assert cg.write_shared_file(os.path.join(d, "none.geojson"), rows[2:]) == (None, 0)
    # a long WKT is recorded by its EPSG code
    wkt = 'PROJCS["x",GEOGCS["y"],AUTHORITY["EPSG","26914"]]'
    path, _ = cg.write_shared_file(os.path.join(d, "w.geojson"), rows[:1], wkt + " " * 40)
    assert json.load(open(path))["crs"]["properties"]["name"] == "EPSG:26914"


def _gpkg_point(x, y, srs=4326):
    """A GeoPackage point blob (header + little-endian WKB)."""
    hdr = b"GP" + bytes([0, 1]) + struct.pack("<i", srs)
    return hdr + struct.pack("<BIdd", 1, 1, x, y)


@register
def pack_crossing_layers_read_through_read_inventory_gpkg():
    """A pack-style GeoPackage of SARP points (lower-case columns as the pack writes them) reads
    as crossing points; the bbox filter still applies."""
    from nd_breach_runner.core import culvert_guess as cg
    d = tempfile.mkdtemp()
    p = os.path.join(d, "ABI_small_barriers_surveyed.gpkg")
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE gpkg_geometry_columns (table_name, column_name, "
                "geometry_type_name, srs_id, z, m)")
    con.execute("INSERT INTO gpkg_geometry_columns VALUES "
                "('ABI_small_barriers_surveyed', 'geom', 'POINT', 4326, 0, 0)")
    con.execute('CREATE TABLE "ABI_small_barriers_surveyed" (fid INTEGER PRIMARY KEY, geom BLOB, '
                'sarpid TEXT, crossingtype TEXT, removed TEXT, river TEXT)')
    for i, (x, t) in enumerate(((-97.30, "Culvert"), (-97.31, "Bridge"), (-99.0, "Culvert"))):
        con.execute('INSERT INTO "ABI_small_barriers_surveyed" VALUES (?, ?, ?, ?, ?, ?)',
                    (i + 1, _gpkg_point(x, 46.9), "sm%d" % i, t, "no", "Maple River"))
    con.commit()
    con.close()
    recs = cg.read_inventory_gpkg(p, None, lambda srs: (-97.5, 46.8, -97.2, 47.0))
    assert [(r["id"], r["crossing_type"]) for r in recs] == [("sm0", "culvert"),
                                                              ("sm1", "bridge")]
    assert all(r["kind"] == "crossing" and r["source"] == "SARP" for r in recs)


@register
def pack_crossing_files_found_by_manifest_and_old_names():
    """pack_crossing_files: the ND_DAM_HAZARD_OFFLINE_PACK pack's barrier layers (format-2
    manifest), the old SARP_* names too; none without a pack."""
    from nd_breach_runner.core import culvert_guess as cg
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "barriers"))
    files = {"ABI_small_barriers_surveyed": "barriers/ABI_small_barriers_surveyed.gpkg",
             "SARP_unsurveyed_crossings": "barriers/SARP_unsurveyed_crossings.gpkg",
             "USGS_stream_crossings": "barriers/USGS_stream_crossings.gpkg"}
    for rel in files.values():
        open(os.path.join(d, *rel.split("/")), "wb").close()
    with open(os.path.join(d, "manifest.json"), "w") as f:
        json.dump({"format": "nd-dam-hazard-offline-pack", "layout": "gpkg", "datasets": {k: {"file": v} for k, v in files.items()}}, f)
    try:
        from nd_breach_runner.damsuite import suitedata as SD
    except Exception:                                      # noqa - no Core alongside
        return
    old = SD.active_pack
    SD.active_pack = lambda *a, **k: ""
    try:
        got = cg.pack_crossing_files({"ND_DAM_HAZARD_OFFLINE_PACK": d})
        assert [os.path.basename(p) for p in got] == [
            "ABI_small_barriers_surveyed.gpkg", "SARP_unsurveyed_crossings.gpkg",
            "USGS_stream_crossings.gpkg"], got
        assert cg.pack_crossing_files({}) == []
    finally:
        SD.active_pack = old


@register
def crossing_switches_tag_add_minor_and_no_cut():
    """3.138.0 switches: tag / add for every point, minor_tag / minor_add for USGS points on
    trails and private roads; a no_cut culvert is never cut (structure_edits)."""
    import numpy as np
    from nd_breach_runner.core import culvert_guess as cg
    from nd_breach_runner.core import structures as S
    g = cg.guess_crossings([[(0.0, -100.0), (0.0, 100.0)]], _path())
    sp = _sarp("sm1", 10.0, 0.0)
    far = _usgs("C9", 500.0, 10.0, "culvert")
    tr = cg.inventory_record({"stream_crossing_id": "C20", "crossing_type": "tiger2020 road",
                              "tiger2020_mtfcc_feature_class": "S1500"}, (800.0, 5.0))
    rows, _ = cg.apply_crossings(g, [sp, far, tr], _path(), 75.0)
    assert [r.get("crossing_source") for r in rows] == ["SARP sm1", "USGS C9"]
    rows, n = cg.apply_crossings(g, [sp, far, tr], _path(), 75.0, tag=False)
    assert rows[0].get("crossing_source") is None and len(rows) == 2 and "tagging is off" in n[0]
    rows, n = cg.apply_crossings(g, [sp, far, tr], _path(), 75.0, add=False)
    assert len(rows) == 1 and rows[0]["crossing_source"] == "SARP sm1"
    assert "1 not added (adding crossings is off)" in n[0], n
    rows, _ = cg.apply_crossings(g, [sp, far, tr], _path(), 75.0, minor_add=True)
    assert [r.get("crossing_source") for r in rows] == ["SARP sm1", "USGS C9", "USGS C20"]
    g2 = cg.guess_crossings([[(800.0, -50.0), (800.0, 50.0)]], _path())
    rows, n = cg.apply_crossings(g2, [tr], _path(), 75.0, minor_tag=False)
    assert rows[0].get("crossing_source") is None and "do not tag" in n[0]
    # no_cut: never a notch, whatever the model; bridges still cut
    ss = cg.guess_structures(cg.guess_crossings([[(0.0, -100.0), (0.0, 100.0)]], _path()))
    assert len(S.structure_edits(ss, 10.0, "lisflood")) == 1
    ss[0].no_cut = True
    assert S.structure_edits(ss, 10.0, "lisflood") == []
    br = S.Structure("bridge", np.array([[0.0, -10.0], [0.0, 10.0]]), 20.0, 3.0, 1, "box")
    br.no_cut = True
    assert len(S.structure_edits([br], 10.0, "boann")) == 1


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import TESTS
    for t in TESTS:
        if t.__module__.endswith("test_culvert_crossings"):
            t()
            print("ok", t.__name__)
