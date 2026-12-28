"""3.191.0: DWR inventory fills TOP_FT (crest / max_pool_elev) and VERTCON datum;
raise_crest and culvert guess burns default off (Absaraka crestfix, Nick 2026-12-27)."""
import os
import sqlite3
import tempfile

from nd_breach_runner.tests.registry import test as register

HERE = os.path.dirname(os.path.abspath(__file__))


def _gpkg_with_dam(path, elev=1071.09, datum="NGVD 29"):
    """Minimal DWR_dams GeoPackage with one Absaraka-like record (no QGIS)."""
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE DWR_dams ("
        "fid INTEGER PRIMARY KEY, structure_id TEXT, dam_name TEXT, county TEXT, "
        "longitude REAL, latitude REAL, national_id TEXT, max_dam_height REAL, "
        "max_pool_vol REAL, max_pool_area REAL, max_pool_elev REAL, "
        "top_width REAL, upstream_slope REAL, downstream_slope REAL, dam_length REAL, "
        "vertical_datum TEXT, status TEXT)")
    con.execute(
        "INSERT INTO DWR_dams VALUES (1,'2801','Swan Buffalo Detention Dam 12','Cass',"
        "-97.39113,46.98337,'ND00199',27.5,1615.5,154.5,?,3.5,2.5,2.5,1700.0,?,'Intact')",
        (elev, datum))
    con.execute(
        "CREATE TABLE gpkg_contents (table_name TEXT, data_type TEXT, identifier TEXT)")
    con.execute("INSERT INTO gpkg_contents VALUES ('DWR_dams','features','DWR_dams')")
    con.commit()
    con.close()


@register
def suite_dams_fills_crest_from_max_pool_elev_and_datum():
    from nd_breach_runner import suite_dams
    with tempfile.TemporaryDirectory() as tmp:
        gpkg = os.path.join(tmp, "DWR_dams.gpkg")
        _gpkg_with_dam(gpkg, elev=1071.09, datum="NGVD 29")
        uri = "{}|layername=DWR_dams".format(gpkg)
        rows = suite_dams.dams(uri, name="2801", county="Cass")
        assert rows and not rows[0].get("error"), rows
        r = rows[0]
        assert abs(float(r["crest"]) - 1071.09) < 1e-6, r
        assert "NGVD" in (r.get("vertical_datum") or "").upper(), r
        assert abs(float(r["height"]) - 27.5) < 1e-6
        assert abs(float(r["storage"]) - 1615.5) < 1e-6


@register
def elev_datum_from_inventory_maps_ngvd_and_navd():
    from nd_breach_runner import wizard_logic as wl
    assert wl.elev_datum_from_inventory("NGVD 29") == "NGVD29"
    assert wl.elev_datum_from_inventory("NGVD29") == "NGVD29"
    assert wl.elev_datum_from_inventory("NAVD88 ft") == "NAVD88"
    assert wl.elev_datum_from_inventory("DEM") == "NAVD88"
    assert wl.elev_datum_from_inventory("") == "auto"
    assert wl.elev_datum_from_inventory("local assumed") == "local"


@register
def wizard_record_rows_include_top_ft_from_crest():
    src = open(os.path.join(HERE, "..", "wizard.py")).read()
    assert '("TOP_FT", "crest")' in src
    assert "3.191.0" in src and "VERTCON" in src


@register
def dam_line_log_respects_raise_crest_off():
    """prepare() must not say the dam line will be raised when RAISE_CREST is off."""
    src = open(os.path.join(HERE, "..", "algorithms.py")).read()
    assert "crest raise is off (RAISE_CREST)" in src
    assert 'getattr(st, "raise_crest", False)' in src


@register
def pack_inventory_files_lists_nbi_when_pack_present():
    """Blank CULVERT_INVENTORY still sizes from the offline pack's NBI_bridges."""
    from nd_breach_runner.core import culvert_guess as cg
    assert "NBI_bridges" in cg.PACK_INVENTORIES
    assert callable(cg.pack_inventory_files)
    src = open(os.path.join(HERE, "..", "algorithms.py")).read()
    assert "pack_inventory_files" in src
    assert "Pack breaklines not loaded: QGIS vector layers are not available" in src
    assert "Receptor roads stay consequence inputs" in src
    pack = os.path.expanduser("~/ND_Suite_Data/ND_Dam_Suite_Pack")
    if not os.path.isdir(pack):
        return
    os.environ["ND_DAM_HAZARD_OFFLINE_PACK"] = pack
    try:
        paths = cg.pack_inventory_files()
        bl = cg.pack_breakline_files()
    finally:
        os.environ.pop("ND_DAM_HAZARD_OFFLINE_PACK", None)
    assert any(os.path.basename(p) == "NBI_bridges.gpkg" for p in paths), paths
    names = [os.path.basename(p) for p in bl]
    assert any(n.startswith("ND_roads_NG911") or n.startswith("NARN_rail") for n in names), names


@register
def build_rundam_params_passes_elev_datum():
    from nd_breach_runner.tests import fake_qgis
    fake_qgis.install()
    from nd_breach_runner import wizard_logic as wl
    from nd_breach_runner import algorithms as alg
    a = wl.default_answers()
    a["dam"] = {"DAM_ID": "DWR-2801", "TOP_FT": 1071.09, "HEIGHT_FT": 27.5,
                "STORAGE_ACFT": 1615.5}
    a["elev_datum"] = "NGVD29"
    p = wl.build_rundam_params(a)
    assert p.get("TOP_FT") == 1071.09
    assert "ELEV_DATUM" in p
    assert alg.ELEV_DATUMS[p["ELEV_DATUM"]][0] == "NGVD29"
    a["elev_datum"] = "auto"
    p2 = wl.build_rundam_params(a)
    assert "ELEV_DATUM" not in p2


@register
def runsettings_crest_and_culvert_defaults_for_crestfix():
    from nd_breach_runner.core import workflow as W
    st = W.RunSettings()
    assert st.raise_crest is False
    assert st.culvert_burn_guesses is False
    assert st.culvert_burn_matched is True


@register
def pack_absaraka_crest_is_max_pool_elev_with_ngvd29():
    """Live offline pack: DWR-2801 has max_pool_elev and vertical_datum NGVD 29."""
    pack = os.path.expanduser("~/ND_Suite_Data/ND_Dam_Suite_Pack/dwr/DWR_dams.gpkg")
    if not os.path.isfile(pack):
        return
    from nd_breach_runner import suite_dams
    rows = suite_dams.dams("{}|layername=DWR_dams".format(pack), name="2801", county="Cass")
    assert rows and not rows[0].get("error"), rows
    r = rows[0]
    assert r.get("crest") is not None and float(r["crest"]) > 1000.0, r
    assert "NGVD" in (r.get("vertical_datum") or "").upper(), r
