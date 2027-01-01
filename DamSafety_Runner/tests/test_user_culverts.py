"""3.204.0: optional user culverts (parse, validate, dedup, default off).

Absaraka DWR-2801: the run of record used 145 hand-entered culverts; current setups load
only inventory. This option stays empty so those setups do not change.
"""
import inspect
import json
import os
import tempfile

from nd_breach_runner.tests.registry import test as register

FT = 0.3048
HERE = os.path.dirname(os.path.abspath(__file__))


def _nddot(bid, x, y, text="DOUBLE 10X4X30' RCB"):
    from nd_breach_runner.core import culvert_guess as cg
    return cg.inventory_record({"BRIDGE_ID": bid, "DESIGNMAINDESC": "Culvert", "CULVERT": text,
                                "TOTAL_SPANS": 2}, (x, y))


@register
def user_record_parses_point_span_rise_and_inverts():
    from nd_breach_runner.core import culvert_guess as cg
    rec, err = cg.user_record({"span_ft": 8, "rise_ft": 4, "barrels": 2, "shape": "box",
                               "invert_up_ft": 1070.0, "invert_dn_ft": 1069.0, "name": "U1"},
                              (100.0, 50.0))
    assert err is None and rec["kind"] == "culvert" and rec["source"] == "user"
    assert rec["id"] == "U1" and rec["barrels"] == 2 and rec["shape"] == "box"
    assert abs(rec["span_ft"] - 8.0) < 1e-6 and abs(rec["rise_ft"] - 4.0) < 1e-6
    assert abs(rec["invert_up_m"] - 1070.0 * FT) < 1e-6
    assert abs(rec["invert_dn_m"] - 1069.0 * FT) < 1e-6


@register
def user_record_parses_boann_shared_line_and_structure_synonyms():
    from nd_breach_runner.core import culvert_guess as cg
    rec, err = cg.user_record({"span_ft": 4.0, "rise_ft": 4.0, "shape": "pipe",
                               "invert_up_ft": 10.0, "barrels": 1},
                              (0.0, 0.0), [(0.0, -6.0), (0.0, 6.0)])
    assert err is None and rec["shape"] == "pipe" and rec["line"][0] == (0.0, -6.0)
    rec, err = cg.user_record({"S_WIDTH": 6, "S_HEIGHT": 5, "S_SHAPE": "round",
                               "S_BARRELS": 3, "S_NAME": "K1", "S_INV_UP": 12.0},
                              (10.0, 20.0))
    assert err is None and rec["id"] == "K1" and rec["barrels"] == 3 and rec["shape"] == "pipe"
    assert abs(rec["span_ft"] - 6.0) < 1e-9 and abs(rec["rise_ft"] - 6.0) < 1e-9  # pipe: rise = span
    rec, err = cg.user_record({"width_m": 1.2, "height_m": 0.9, "shape": "box"}, (1.0, 2.0))
    assert err is None and abs(rec["span_ft"] - 1.2 / FT) < 1e-3
    rec, err = cg.user_record({"diameter_in": 48, "shape": "cmp"}, (0.0, 0.0))
    assert err is None and rec["shape"] == "pipe" and abs(rec["span_ft"] - 4.0) < 1e-6
    rec, err = cg.user_record({"diameter": 4}, (0.0, 0.0))
    assert err is None and rec["shape"] == "pipe" and abs(rec["span_ft"] - 4.0) < 1e-6
    rec, err = cg.user_record({"span_ft": 8, "rise_ft": 4}, (0.0, -6.0),
                             [(0.0, -6.0), (0.0, 6.0)])
    assert err is None and abs(rec["x"]) < 1e-9 and abs(rec["y"]) < 1e-9  # line midpoint, not a vertex


@register
def user_record_rejects_invalid_and_non_culvert_kinds():
    from nd_breach_runner.core import culvert_guess as cg
    rec, err = cg.user_record({}, (0.0, 0.0))
    assert rec is None and "no size" in err
    rec, err = cg.user_record({"capacity_cfs": 80}, (0.0, 0.0))
    assert rec is None and "capacity_cfs" in err
    rec, err = cg.user_record({"span_ft": -2}, (0.0, 0.0))
    assert rec is None and "no size" in err
    rec, err = cg.user_record({"span_ft": 4, "kind": "bridge"}, (0.0, 0.0))
    assert rec is None and "bridge" in err
    rec, err = cg.user_record({"span_ft": 4, "kind": "open bottom"}, (0.0, 0.0))
    assert rec is not None and rec["kind"] == "culvert"
    rec, err = cg.user_record({"span_ft": 4, "kind": "open"}, (0.0, 0.0))
    assert rec is None and "open" in err
    rec, err = cg.user_record({"span_ft": 4}, (float("nan"), 0.0))
    assert rec is None and "finite" in err
    recs, notes = cg.parse_user_features([
        ({"span_ft": 4, "name": "ok"}, (1.0, 1.0), None),
        ({}, (2.0, 2.0), None),
        ({"span_ft": 3, "type": "notch"}, (3.0, 3.0), None)])
    assert len(recs) == 1 and recs[0]["id"] == "ok"
    assert any("2 dropped" in n for n in notes) and any("no size" in n for n in notes)


@register
def user_culverts_dedup_inventory_user_wins_at_match_distance():
    from nd_breach_runner.core import culvert_guess as cg
    inv = [_nddot("09-118-21.1", 0.0, 0.0), _nddot("09-116-15.0", 1000.0, 0.0)]
    user, _e = cg.user_record({"span_ft": 12, "rise_ft": 6, "name": "hand"}, (40.0, 0.0))
    merged, notes = cg.merge_user_inventory(inv, [user], 75.0)
    assert len(merged) == 2, merged  # user + the far inventory
    assert merged[0]["source"] == "user" and merged[0]["id"] == "hand"
    assert merged[1]["id"] == "09-116-15.0"
    assert any("1 inventory culvert(s) dropped" in n for n in notes)
    # farther than the rule: both inventory records kept
    far, _e = cg.user_record({"span_ft": 8, "name": "far"}, (200.0, 0.0))
    merged, notes = cg.merge_user_inventory(inv, [far], 75.0)
    assert len(merged) == 3 and any("0 inventory culvert(s) dropped" in n for n in notes)
    # empty user list: inventory unchanged, no notes (default off)
    merged, notes = cg.merge_user_inventory(inv, [], 75.0)
    assert merged == inv and notes == []
    merged, notes = cg.merge_user_inventory(inv, None, 75.0)
    assert merged == inv and notes == []


@register
def user_culverts_win_match_inventory_priority_and_place_as_surveyed():
    from nd_breach_runner.core import culvert_guess as cg
    inv = [_nddot("N1", 0.0, 0.0)]
    user, _e = cg.user_record({"span_ft": 20, "rise_ft": 8, "name": "hand"}, (10.0, 0.0))
    merged, _n = cg.merge_user_inventory(inv, [user], 75.0)
    guess = {"name": "guess: road 1", "kind": "culvert", "shape": "box", "barrels": 1,
             "width_m": 1.2, "height_m": 0.9, "source": "guess", "surveyed": False,
             "line": [(-6.0, 0.0), (6.0, 0.0)]}
    rows, _n = cg.match_inventory([guess], merged, 75.0)
    assert rows[0]["source"].startswith("user ") and rows[0]["surveyed"] is True
    assert abs(rows[0]["width_m"] - 20 * FT) < 1e-3
    # placed as a surveyed candidate even with no road
    rows, notes = cg.user_crossings([], [user], [], None, 75.0)
    assert len(rows) == 1 and rows[0]["from_user"] and rows[0]["match_m"] == 0.0
    assert rows[0]["surveyed"] is True and abs(rows[0]["width_m"] - 20 * FT) < 1e-3
    assert any("1 placed" in n for n in notes)
    # a nearby guess is dropped
    rows, notes = cg.user_crossings([guess], [user], [], None, 75.0)
    assert len(rows) == 1 and rows[0]["from_user"]
    assert any("1 other candidate" in n for n in notes)
    # a STRUCTURES line already at the crossing: skip the user culvert (do not double it)
    struct = {"line": [(0.0, 0.0), (20.0, 0.0)]}
    rows, notes = cg.user_crossings([], [user], [], None, 75.0, structures=[struct])
    assert rows == [] and any("STRUCTURES" in n for n in notes) and not user.get("placed")
    # a skipped user record must not size a leftover guess (merge only placed rows)
    far_inv = [_nddot("N1", 1000.0, 0.0)]
    merged, _n = cg.merge_user_inventory(far_inv, [u for u in [user] if u.get("placed")], 75.0)
    leftover = {"name": "guess: road 1", "kind": "culvert", "shape": "box", "barrels": 1,
                "width_m": 1.2, "height_m": 0.9, "source": "guess", "surveyed": False,
                "line": [(4.0, 0.0), (16.0, 0.0)]}
    sized, _n = cg.match_inventory([leftover], merged, 75.0)
    assert sized[0].get("source") == "guess" and sized[0].get("surveyed") is False
    # a generated barrel does not keep point inverts (those ends are arbitrary)
    pt_inv, _e = cg.user_record({"span_ft": 6, "invert_up_ft": 10, "invert_dn_ft": 9,
                                 "name": "pt"}, (100.0, 0.0))
    rows, _n = cg.user_crossings([], [pt_inv], [], None, 75.0)
    assert "invert_up_m" not in rows[0] and "invert_dn_m" not in rows[0]
    lined, _e = cg.user_record({"span_ft": 6, "invert_up_ft": 10, "invert_dn_ft": 9,
                                "name": "ln"}, (0.0, 0.0), [(0.0, -6.0), (0.0, 6.0)])
    rows, _n = cg.user_crossings([], [lined], [], None, 75.0)
    assert "invert_up_m" in rows[0] and "invert_dn_m" in rows[0]
    # merge uses the snapped location, not the original point
    road = [(-50.0, 0.0), (50.0, 0.0)]
    snap_in, _e = cg.user_record({"span_ft": 8, "name": "snap-in"}, (0.0, 25.0))
    cg.user_crossings([], [snap_in], [road], None, 75.0)
    assert snap_in.get("placed") and abs(snap_in["x"]) < 1e-6 and abs(snap_in["y"]) < 1e-6
    # original hypot(72, 25) ≈ 76.2 > 75 m; after snap to (0,0) the inventory is 72 m away
    merged, notes = cg.merge_user_inventory([_nddot("N72", 72.0, 0.0)], [snap_in], 75.0)
    assert len(merged) == 1 and merged[0]["id"] == "snap-in"
    assert any("1 inventory culvert(s) dropped" in n for n in notes)
    snap_out, _e = cg.user_record({"span_ft": 8, "name": "snap-out"}, (0.0, 25.0))
    cg.user_crossings([], [snap_out], [road], None, 75.0)
    # original hypot(10, 65) ≈ 65.8 < 75 m; after snap, hypot(10, 90) ≈ 90.6, keep inventory
    merged, notes = cg.merge_user_inventory([_nddot("N90", 10.0, 90.0)], [snap_out], 75.0)
    assert len(merged) == 2 and any("0 inventory culvert(s) dropped" in n for n in notes)


@register
def user_culverts_read_geojson_and_csv():
    from nd_breach_runner.core import culvert_guess as cg
    folder = tempfile.mkdtemp()
    gj = os.path.join(folder, "u.geojson")
    with open(gj, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"span_ft": 8, "rise_ft": 4, "name": "L1"},
             "geometry": {"type": "LineString", "coordinates": [[0, -5], [0, 5]]}},
            {"type": "Feature", "properties": {"width_ft": 3, "shape": "pipe", "name": "P1"},
             "geometry": {"type": "Point", "coordinates": [50, 0]}},
            {"type": "Feature", "properties": {"kind": "bridge", "span_ft": 40},
             "geometry": {"type": "Point", "coordinates": [80, 0]}}]}, fh)
    recs, notes = cg.read_user_file(gj)
    assert [r["id"] for r in recs] == ["L1", "P1"], recs
    assert recs[0]["line"][0] == (0, -5) and recs[1]["shape"] == "pipe"
    assert abs(recs[0]["x"]) < 1e-9 and abs(recs[0]["y"]) < 1e-9
    assert any("2 loaded" in n and "1 dropped" in n for n in notes)
    csv_path = os.path.join(folder, "u.csv")
    with open(csv_path, "w", encoding="utf-8") as fh:
        fh.write("name,x,y,span_ft,rise_ft,shape,barrels,x1,y1,x2,y2\n")
        fh.write("C1,10,20,6,4,box,1,,,,\n")
        fh.write("C2,100,100,8,4,box,1,0,-6,0,6\n")
        fh.write("bad,30,40,,,,,,,\n")
    recs, notes = cg.read_user_file(csv_path)
    by_id = {r["id"]: r for r in recs}
    assert abs(by_id["C1"]["x"] - 10) < 1e-9
    assert abs(by_id["C2"]["x"]) < 1e-9 and abs(by_id["C2"]["y"]) < 1e-9  # barrel midpoint
    assert any("1 dropped" in n for n in notes)
    bad_gj = os.path.join(folder, "bad.geojson")
    with open(bad_gj, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"span_ft": 8, "name": "ok"},
             "geometry": {"type": "Point", "coordinates": [1, 2]}},
            {"type": "Feature", "properties": {"span_ft": 8, "name": "empty"},
             "geometry": {"type": "Point", "coordinates": []}}]}, fh)
    recs, notes = cg.read_user_file(bad_gj)
    assert [r["id"] for r in recs] == ["ok"] and any("1 dropped" in n for n in notes)
    recs, notes = cg.read_user_file(os.path.join(folder, "missing.geojson"))
    assert recs == [] and any("not found" in n for n in notes)


@register
def user_culverts_default_off_does_not_change_runsettings_or_report():
    from nd_breach_runner.core import workflow
    st = workflow.RunSettings()
    assert st.user_culverts == []
    assert "user_culverts" not in st.as_dict()
    assert "user_culverts" not in workflow.key_settings(st)
    on = workflow.RunSettings()
    on.user_culverts = [{"x": 1.0, "y": 2.0, "kind": "culvert", "source": "user",
                         "span_ft": 4.0, "id": "U", "barrels": 1, "shape": "box"}]
    key = on.as_dict()["user_culverts"]
    assert key["n"] == 1 and key["sig"]
    on.user_culverts[0]["span_ft"] = 12.0
    assert on.as_dict()["user_culverts"]["sig"] != key["sig"]
    on.user_culverts[0]["span_ft"] = 4.0
    on.user_culverts[0]["rise_ft"] = 2.0
    assert on.as_dict()["user_culverts"]["sig"] != key["sig"]
    src = inspect.getsource(workflow)
    i = src.index("user_crossings(")
    j = src.index("match_inventory(candidates", i)
    assert i < j, "user culverts must be placed before match_inventory sizes guesses"
    k = src.index("merge_user_inventory", i)
    assert i < k < j, "only placed user culverts are merged into inventory"


@register
def user_culverts_processing_parameter_is_optional_and_empty_by_default():
    from nd_breach_runner.tests import fake_qgis
    fake_qgis.install()
    import importlib
    from nd_breach_runner import algorithms as A
    importlib.reload(A)
    from nd_breach_runner.core import workflow
    from nd_breach_runner.tests.fake_qgis import FakeFeature, FakeGeometry, FakeSource
    alg = A.RunDamAlgorithm()
    alg.initAlgorithm()
    pdef = {p.name(): p for p in alg.parameterDefinitions()}
    assert "USER_CULVERTS" in pdef
    desc = pdef["USER_CULVERTS"].description
    text = desc() if callable(desc) else desc
    assert "optional" in text.lower() or "empty" in text.lower()
    src = open(os.path.join(HERE, "..", "algorithms.py"), encoding="utf-8").read()
    i = src.index('"USER_CULVERTS"')
    blob = src[i:i + 1200].lower()
    assert "span_ft" in blob and "user wins" in blob
    st = workflow.RunSettings()
    st.max_extent_mi = 45.0
    notes = alg.apply_features(st, {}, fake_qgis.QgsProcessingContext(),
                               fake_qgis.QgsCoordinateReferenceSystem("EPSG:5070"), (0.0, 0.0))
    assert st.user_culverts == []
    assert not any("User culvert" in n for n in notes)
    src = FakeSource([FakeFeature(FakeGeometry("point", [[(10.0, 0.0)]]),
                                  span_ft=8, rise_ft=4, name="U1")],
                     names=["span_ft", "rise_ft", "name"])
    st2 = workflow.RunSettings()
    st2.max_extent_mi = 45.0
    notes = alg.apply_features(st2, {"USER_CULVERTS": src}, fake_qgis.QgsProcessingContext(),
                               fake_qgis.QgsCoordinateReferenceSystem("EPSG:5070"), (0.0, 0.0))
    assert len(st2.user_culverts) == 1 and st2.user_culverts[0]["id"] == "U1"
    assert any("1 loaded" in n for n in notes)


@register
def user_culverts_cli_template_and_sections_default_empty():
    from nd_breach_runner.tests.test_cli import cli, base_config, dump, fc, pt, Tmp
    c = cli()
    assert c.SECTIONS["layers"]["user_culverts"] == ("path",)
    assert c.TEMPLATE["layers"]["user_culverts"] is None
    assert "user_culverts" in c.TEMPLATE["layers"]["_help"]
    with Tmp() as d:
        p, cfg = base_config(d)
        dump(os.path.join(d, "user.geojson"), fc([
            pt(900, 0, span_ft=8, rise_ft=4, name="Hand1"),
            pt(9e6, 0, span_ft=8, name="far")]))
        cfg["layers"] = {"user_culverts": "user.geojson"}
        dump(p, cfg)
        import sys
        opts = c.build_parser().parse_args(["run", p, "--lisflood", sys.executable])
        prep = c.prepare(c.load_config(p), opts)
        assert len(prep.st.user_culverts) == 1 and prep.st.user_culverts[0]["id"] == "Hand1"
        assert any("user culvert" in n.lower() for n in prep.notes)
        cfg["layers"] = {}
        dump(p, cfg)
        prep = c.prepare(c.load_config(p), opts)
        assert prep.st.user_culverts == []

    class _Frame(object):
        def srs(self, text):
            return object()

        def array(self, a, src=None):
            import numpy as np
            a = np.asarray(a, dtype=float).reshape(-1, 2).copy()
            a[:, 0] += 1000.0
            return a

    recs = [{"x": 900.0, "y": 0.0, "span_ft": 8, "line": [(900.0, -5.0), (900.0, 5.0)]}]
    out = c._user_rows_to_work(recs, type("S", (), {"frame": _Frame()})(), None, True)
    assert abs(out[0]["x"] - 1900.0) < 1e-9 and abs(out[0]["line"][0][0] - 1900.0) < 1e-9
    assert c._gpkg_crs_text("missing.gpkg", 5070) == "EPSG:5070"
    assert c._gpkg_crs_text("missing.gpkg", 0) is None
    import sqlite3, tempfile, shutil
    root = tempfile.mkdtemp()
    try:
        gp = os.path.join(root, "esri.gpkg")
        con = sqlite3.connect(gp)
        con.execute(
            "CREATE TABLE gpkg_spatial_ref_sys ("
            "srs_id INTEGER PRIMARY KEY, organization TEXT, "
            "organization_coordsys_id INTEGER, definition TEXT)")
        con.execute("INSERT INTO gpkg_spatial_ref_sys VALUES (1, 'ESRI', 102039, 'PROJCS[x]')")
        con.execute("INSERT INTO gpkg_spatial_ref_sys VALUES (100000, 'NONE', 100000, "
                    "'PROJCS[\"custom\"]')")
        con.commit()
        con.close()
        assert c._gpkg_crs_text(gp, 1) == "ESRI:102039"
        assert c._gpkg_crs_text(gp, 100000) == 'PROJCS["custom"]'
        assert c._gpkg_crs_text(gp, 5070) == "EPSG:5070"
        class _FrameCrs(object):
            def srs(self, text):
                if not text:
                    raise ValueError("no crs")
                return text
            def array(self, a, src=None):
                import numpy as np
                a = np.asarray(a, dtype=float).reshape(-1, 2).copy()
                a[:, 0] += 500.0 if src is None else 1000.0
                return a
        fn, note = c._user_gpkg_transform(_FrameCrs(), "missing.gpkg", 0)
        x, y = fn(900.0, 0.0)
        assert abs(x - 1400.0) < 1e-9 and note and "DEM CRS" in note
        fn, note = c._user_gpkg_transform(_FrameCrs(), gp, 1)
        x, y = fn(900.0, 0.0)
        assert abs(x - 1900.0) < 1e-9 and note is None
    finally:
        shutil.rmtree(root, ignore_errors=True)


@register
def user_culverts_empty_qgis_field_is_not_a_value():
    from nd_breach_runner.core import culvert_guess as cg

    class Null(object):                      # an empty field, as QGIS gives it
        def isNull(self):
            return True

        def __str__(self):
            return "NULL"

    for empty in (Null(), "NULL", None, " "):
        rec, err = cg.user_record({"span_ft": empty, "diameter_in": 36.0, "shape": empty,
                                   "rise_ft": empty, "invert_up_ft": empty, "kind": empty},
                                  (0.0, 0.0))
        assert err is None and rec["shape"] == "pipe" and abs(rec["span_ft"] - 3.0) < 1e-9, empty
        assert "invert_up_m" not in rec
        rec, err = cg.user_record({"span_ft": empty, "shape": empty}, (0.0, 0.0))
        assert rec is None and "no size" in err


@register
def user_culverts_unreadable_file_stops_the_command_line():
    import shutil
    import sqlite3
    from nd_breach_runner.core import culvert_guess as cg
    from nd_breach_runner.tests.test_cli import cli, base_config, dump, Tmp
    folder = tempfile.mkdtemp()
    try:
        for name in ("dam #2.gpkg", "50%25 plan.gpkg"):      # not cut short at # or decoded at %
            path = os.path.join(folder, name)
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE gpkg_geometry_columns (table_name, column_name, srs_id)")
            con.commit()
            con.close()
            recs, notes = cg.read_user_file(path, strict=True)
            assert recs == [] and not any("not read" in n for n in notes), notes
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    c = cli()
    with Tmp() as d:
        p, cfg = base_config(d)
        with open(os.path.join(d, "broken.gpkg"), "wb") as fh:
            fh.write(b"not a GeoPackage")
        import sys
        opts = c.build_parser().parse_args(["run", p, "--lisflood", sys.executable])
        for name in ("broken.gpkg", "missing.csv"):
            assert cg.read_user_file(os.path.join(d, name))[0] == []      # a note by default
            cfg["layers"] = {"user_culverts": name}
            dump(p, cfg)
            try:
                c.prepare(c.load_config(p), opts)
            except c.CliError as e:
                assert "user_culverts" in str(e) or name in str(e), e
            else:
                raise AssertionError(name + ": the run went on without its culverts")


@register
def user_culverts_not_modelled_is_a_warning():
    """A whole run (stand-in flood model): with the matched cuts off, the report says so."""
    import shutil
    from nd_breach_runner.core import culvert_guess as cg
    from nd_breach_runner.tests.test_boann_device import _run_dam
    folder = tempfile.mkdtemp()
    try:
        for burn in (True, False):
            rec, _e = cg.user_record({"span_ft": 6, "rise_ft": 4, "name": "U1"}, (1500.0, 0.0))
            g = _run_dam(os.path.join(folder, str(burn)), user_culverts=[rec],
                         culvert_burn_matched=burn)
            told = [w for w in g.rep["warnings"] if "user culvert" in w and "NOT modelled" in w]
            assert g.rep["user_culverts"]["placed"] == 1, g.rep["user_culverts"]
            assert g.rep["culvert_matches"][0]["burned"] is burn and len(told) == (not burn), told
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@register
def user_culverts_unusable_size_does_not_hide_a_later_one():
    from nd_breach_runner.core import culvert_guess as cg
    for bad in (0, -1, "n/a"):
        rec, err = cg.user_record({"span_ft": bad, "diameter_in": 36}, (0.0, 0.0))
        assert err is None and rec["span_ft"] == 3.0 and rec["shape"] == "pipe", (bad, rec, err)
        rec, err = cg.user_record({"span_ft": 6, "rise_ft": bad, "height_m": FT}, (0.0, 0.0))
        assert rec["rise_ft"] == 1.0 and rec["shape"] == "box", (bad, rec)


@register
def user_culverts_one_invert_keeps_it_and_reads_the_other():
    import numpy as np
    from nd_breach_runner.core import culvert_guess as cg
    from nd_breach_runner.core.grid import Grid

    def ground(b, cell):                     # 90 m everywhere
        n = int(round((b[2] - b[0]) / cell))
        return Grid(np.full((n, n), 90.0), b[0], b[3], cell)

    for key, want in (("invert_up_m", (88.0, 90.0)), ("invert_dn_m", (90.0, 88.0))):
        rec, _e = cg.user_record({"span_ft": 6, key: 88.0}, (0.0, 0.0),
                                 [(0.0, -10.0), (0.0, 10.0)])
        rows, _n = cg.user_crossings([], [rec], [], None, 75.0)
        st = cg.matched_structures(rows)
        cg.lidar_inverts(st, ground)
        assert (st[0].invert_up_m, st[0].invert_dn_m) == want, (key, st[0].invert_up_m)


@register
def user_culverts_replace_an_inventory_culvert_that_had_sized_a_channel_crossing():
    """CHANNEL_LINES: the tool used to size a crossing from the inventory before the user culverts
    were placed, so a crossing over 75 m from the user culvert kept a replaced record's barrel."""
    from unittest import mock
    from nd_breach_runner.tests import fake_qgis
    fake_qgis.install()
    import importlib
    from nd_breach_runner import algorithms as A
    importlib.reload(A)
    from nd_breach_runner.core import culvert_guess as cg, workflow
    from nd_breach_runner.tests.fake_qgis import FakeFeature, FakeGeometry, FakeSource
    alg = A.RunDamAlgorithm()
    alg.initAlgorithm()

    def line(*pts):
        return FakeSource([FakeFeature(FakeGeometry("line", [list(pts)]))], names=[])

    layers = {"RECEPTOR_ROADS": line((-500.0, 0.0), (500.0, 0.0)), "CULVERT_INVENTORY": "inv.gpkg",
              "CHANNEL_LINES": line((0.0, -500.0), (0.0, 500.0))}
    user = FakeSource([FakeFeature(FakeGeometry("point", [[(120.0, 0.0)]]), span_ft=8, name="U1")],
                      names=["span_ft", "name"])
    none = FakeSource([], names=["span_ft"])           # a layer with no culvert in it = no layer
    for layer in (None, none, user):
        given = layer is user
        st = workflow.RunSettings()
        st.max_extent_mi = 45.0
        with mock.patch.object(cg, "read_inventory_gpkg",
                               side_effect=lambda *a: [_nddot("N1", 60.0, 0.0)]), \
                mock.patch.object(cg, "pack_crossing_files", return_value=[]):
            alg.apply_features(st, dict(layers, **({"USER_CULVERTS": layer} if layer else {})),
                               fake_qgis.QgsProcessingContext(),
                               fake_qgis.QgsCoordinateReferenceSystem("EPSG:5070"), (0.0, 0.0))
        assert len(st.culvert_candidates) == 1, st.culvert_candidates
        assert (st.culvert_candidates[0].get("match_m") is None) is given
    rows, _n = cg.user_crossings(st.culvert_candidates, st.user_culverts, [], None, 75.0)
    inv, _n = cg.merge_user_inventory(st.culvert_inventory, st.user_culverts, 75.0)
    rows, _n = cg.match_inventory(rows, inv, 75.0)
    assert [r["source"] for r in rows if r.get("match_m") is not None] == ["user U1"], rows


@register
def user_culverts_cli_accepts_model_culvert_match_m():
    """3.208.0: help named model.culvert_match_m; the CLI now accepts it (default 75 m)."""
    from nd_breach_runner.tests.test_cli import cli, base_config, dump, fc, pt, Tmp
    c = cli()
    assert c.MODEL_KEYS["culvert_match_m"] == ("culvert_match_m", ("num", 1.0, None))
    assert c.TEMPLATE["model"]["culvert_match_m"] == 75.0
    assert "culvert_match_m" in c.TEMPLATE["model"]["_help"]
    with Tmp() as d:
        p, cfg = base_config(d)
        dump(os.path.join(d, "user.geojson"), fc([pt(900, 0, span_ft=8, rise_ft=4, name="Hand1")]))
        cfg["layers"] = {"user_culverts": "user.geojson"}
        cfg.setdefault("model", {})["culvert_match_m"] = 50.0
        dump(p, cfg)
        import sys
        opts = c.build_parser().parse_args(["run", p, "--lisflood", sys.executable])
        prep = c.prepare(c.load_config(p), opts)
        assert abs(prep.st.culvert_match_m - 50.0) < 1e-9
        cfg["model"]["culvert_match_m"] = 75.0
        dump(p, cfg)
        prep = c.prepare(c.load_config(p), opts)
        assert abs(prep.st.culvert_match_m - 75.0) < 1e-9


@register
def user_culverts_preview_dem_cuts_placed_barrels():
    """3.208.0: Preview the DEM conditioning cuts USER_CULVERTS when CULVERT_BURN_MATCHED is on."""
    import importlib
    import shutil
    from nd_breach_runner.tests.run_tests import _patched_algs
    from nd_breach_runner.tests.test_v320 import _FakeRaster
    algs, fq = _patched_algs()
    from nd_breach_runner import algorithms_tools as at
    importlib.reload(at)
    old_gdal = at._ToolBase._need_gdal
    at._ToolBase._need_gdal = lambda self: None
    d = tempfile.mkdtemp()
    try:
        src = fq.FakeSource([fq.FakeFeature(
            fq.FakeGeometry("line", [[(100.0, -8.0), (100.0, 8.0)]]),
            span_ft=8, rise_ft=4, name="U1")], names=["span_ft", "rise_ft", "name"])
        a = at.ConditionDemAlgorithm()
        a.initAlgorithm()
        assert a.parameterDefinition("USER_CULVERTS") is not None
        out = os.path.join(d, "cond.tif")
        fb = fq.QgsProcessingFeedback()
        r = a.processAlgorithm({"DEM": _FakeRaster(), "DAM_POINT": fq.QgsPointXY(0, 0),
                                "RADIUS_MI": 0.6, "CELL": 20.0, "USER_CULVERTS": src,
                                "CULVERT_BURN_MATCHED": True, "OUTPUT": out},
                               fq.QgsProcessingContext(), fb)
        assert "user U1" in r["RESULT"] and "notches:" in r["RESULT"], r["RESULT"]
        assert "2 cells" in r["RESULT"] or "cells" in r["RESULT"]
        assert any("inverts" in m.lower() or "LiDAR" in m for m in fb.info), fb.info
        body = inspect.getsource(at.ConditionDemAlgorithm.processAlgorithm)
        assert "boann_breaklines" in body and "lidar_inverts" in body and "no_cut" in body
        assert "ConditionedTerrain" in body
        assert "reconcile_inverts(" not in body
        fb2 = fq.QgsProcessingFeedback()
        r2 = a.processAlgorithm({"DEM": _FakeRaster(), "DAM_POINT": fq.QgsPointXY(0, 0),
                                 "RADIUS_MI": 0.6, "CELL": 20.0, "USER_CULVERTS": src,
                                 "CULVERT_BURN_MATCHED": False, "OUTPUT": out},
                                fq.QgsProcessingContext(), fb2)
        told = " ".join(fb2.info) + " " + r2["RESULT"]
        assert "not cut" in told.lower() or "CULVERT_BURN_MATCHED is off" in told, told
        assert "user U1" not in r2["RESULT"]
        fb3 = fq.QgsProcessingFeedback()
        r3 = a.processAlgorithm({"DEM": _FakeRaster(), "DAM_POINT": fq.QgsPointXY(0, 0),
                                 "RADIUS_MI": 0.6, "CELL": 20.0, "USER_CULVERTS": src,
                                 "CULVERT_BURN_MATCHED": True, "CULVERT_CUT": False,
                                 "OUTPUT": out}, fq.QgsProcessingContext(), fb3)
        assert "user U1" not in r3["RESULT"], r3["RESULT"]
    finally:
        at._ToolBase._need_gdal = old_gdal
        shutil.rmtree(d, ignore_errors=True)
