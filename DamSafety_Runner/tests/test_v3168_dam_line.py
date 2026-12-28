"""3.168.0: a one-dam run's DWR dam line (RunDamAlgorithm._dwr_dam_line), from the offline pack or a
DAM_LINES layer, found the way the batch finds it (core/dwr_lines.py).

The audit of PR #748 found the first version of this path (its own nearest-line matcher) could
take a neighbouring dam's line, judged the line by its midpoint, matched only a field called
structure_id and used one part of a multi-part structure. These tests pin the batch's rules:
a dam gets its own line (by structure id, the DWR number of its Dam ID or the NID) or none;
the line passes the guard by its nearest point (NEAR_M) and centre (CENTRE_M); every structure
id field name is read; parts that meet are one line.

The GIS side is the fake QGIS (identity transforms); the packs are the batch tests' packs."""
import os
import shutil
import tempfile
import types

from nd_breach_runner.core import dwr_lines as DL
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_dwr_line_batch import (_active_pack, _env, _no_pack, _pack,
                                                        _write_gpkg, SRS)

# dam 2801: a 1,200 m embankment, the inventory point at its west end (the midpoint is 600 m away,
# the nearest point 0 m); dam 2802: another dam's line 100 m north of it; dam 2803: a line digitized
# in two pieces that meet; dam 2800 has no line at all and sits 60 m from 2802's line
L2801 = [(0.0, 0.0), (600.0, 0.0), (1200.0, 0.0)]
L2802 = [(-100.0, 100.0), (100.0, 100.0)]
L2803_A = [(5000.0, 0.0), (5100.0, 0.0)]
L2803_B = [(5100.0, 0.0), (5200.0, 0.0)]
LINES = [(2801, L2801), (2802, L2802), (2803, L2803_A), (2803, L2803_B)]
DAMS = [(2801, "ND00801"), (2802, "ND00802"), (2803, "ND00803")]


def _alg():
    from nd_breach_runner.tests.run_tests import _patched_algs
    algs, fq = _patched_algs()
    a = algs.RunDamAlgorithm()
    a.initAlgorithm()
    return a, fq


def _dam(dam_id):
    return types.SimpleNamespace(dam_id=dam_id)


def _go(dam_id, xy, params=None, rec=None, lines=None):
    """(new xy or None, dam, log lines) of one dam's _dwr_dam_line."""
    a, fq = _alg()
    a._dam_rec = rec
    dam, log = _dam(dam_id), []
    p = dict(params or {})
    if lines is not None:
        p["DAM_LINES"] = lines
    got = a._dwr_dam_line(dam, p, fq.QgsProcessingContext(), fq.QgsCoordinateReferenceSystem(
        "EPSG:{}".format(SRS)), xy, log.append)
    return got, dam, log


def _root():
    return tempfile.mkdtemp(prefix="ndbr_v3168_")


@test
def v3168_pack_line_is_the_dams_own_by_dwr_number():
    root = _root()
    try:
        with _active_pack(_pack(root, lines=LINES, dams=DAMS)):
            got, dam, log = _go("DWR-2801", (0.0, 0.0))
            assert got == (600.0, 0.0), got                  # the line's length midpoint
            assert dam.crest_line_xy == L2801 and dam._point_original == (0.0, 0.0)
            assert dam._dam_line_info["used"] and dam._dam_line_info["structure_id"] == "2801"
            assert dam._dam_line_info["nearest_m"] == 0.0 and dam._dam_line_info["centre_m"] == 600.0
            assert "structure 2801" in dam._crest_line_source
            assert any(m.startswith("Dam line: DWR dam line from the pack, structure 2801")
                       for m in log), log
            # STRUCTURE_ID and dam.json's dwr_structure_id name the structure when the ID does not
            got, dam, _l = _go("Pheasant", (0.0, 0.0), {"STRUCTURE_ID": "2801"})
            assert got == (600.0, 0.0) and dam._dam_line_info["matched_by"].startswith("field")
            got, dam, _l = _go("Pheasant", (0.0, 0.0), rec={"dwr_structure_id": 2801})
            assert got == (600.0, 0.0) and "dwr_structure_id" in dam._dam_line_info["matched_by"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


@test
def v3168_dam_with_no_line_gets_none_not_the_neighbours():
    """The audit's case: dam 2800 has no line and 2802's line is 60 m away. The first version took
    it (nearest line of any dam within 500 m). The batch, and now this run, use no line."""
    root = _root()
    try:
        with _active_pack(_pack(root, lines=LINES, dams=DAMS)):
            got, dam, log = _go("DWR-2800", (0.0, 40.0))
            assert got is None and not getattr(dam, "crest_line_xy", None)
            assert dam._dam_line_info == {"used": False, "why": "no DWR line for structure 2800"}, \
                dam._dam_line_info
            assert any("not used (no DWR line for structure 2800)" in m for m in log), log
            # a Dam ID with no structure number and no NID: no id, so no line (it was the
            # nearest line within 500 m of any dam)
            got, dam, _l = _go("My dam", (0.0, 40.0))
            assert got is None and "no structure id" in dam._dam_line_info["why"], dam._dam_line_info
            # an id for another dam is not taken either, however close
            got, dam, _l = _go("DWR-2800", (0.0, 40.0), {"STRUCTURE_ID": "2999"})
            assert got is None and "2999" in dam._dam_line_info["why"], dam._dam_line_info
    finally:
        shutil.rmtree(root, ignore_errors=True)


@test
def v3168_nid_dam_id_finds_its_line_through_the_dwr_dams():
    root = _root()
    try:
        with _active_pack(_pack(root, lines=LINES, dams=DAMS)):
            got, dam, _l = _go("ND00801", (0.0, 0.0))                     # NID as the Dam ID
            assert got == (600.0, 0.0), got
            assert "NID ND00801" in dam._dam_line_info["matched_by"], dam._dam_line_info
            got, dam, _l = _go("Absaraka", (0.0, 0.0), {"NID_ID": "ND00801"})   # the NID_ID field
            assert got == (600.0, 0.0), got
            got, dam, _l = _go("Absaraka", (0.0, 0.0), rec={"nid_id": "nd00801"})   # dam.json
            assert got == (600.0, 0.0), got
            got, dam, _l = _go("ND09999", (0.0, 0.0))                     # not in the DWR dams
            assert got is None and dam._dam_line_info["used"] is False
    finally:
        shutil.rmtree(root, ignore_errors=True)


@test
def v3168_guard_is_the_nearest_point_not_the_midpoint():
    """A 1,200 m dam with the point at its end passed the batch guard (nearest 0 m, centre
    600 m); the first version measured the midpoint against 500 m and refused it. A line whose
    nearest point is 600 m away, or whose centre is over 1,000 m away, is still refused."""
    root = _root()
    try:
        far = [(0.0, 600.0), (200.0, 600.0)]
        wide = [(400.0, 0.0), (2000.0, 0.0)]
        with _active_pack(_pack(root, lines=[(2801, L2801), (2810, far), (2811, wide)], dams=[])):
            got, dam, _l = _go("DWR-2801", (0.0, 0.0))
            assert got == (600.0, 0.0) and dam._dam_line_info["used"], dam._dam_line_info
            got, dam, log = _go("DWR-2810", (0.0, 0.0))
            assert got is None and "600 m from the inventory point" in \
                dam._dam_line_info["refused"], dam._dam_line_info
            assert any("not used" in m and "2810" in m for m in log), log
            got, dam, _l = _go("DWR-2811", (0.0, 0.0))
            assert got is None and "centre is 1200 m" in dam._dam_line_info["refused"], \
                dam._dam_line_info
    finally:
        shutil.rmtree(root, ignore_errors=True)


@test
def v3168_every_structure_id_field_name_is_read():
    """The pack file may call its id field structure_id, structure_ (shapefile), dwr_structure_id
    ...: dwr_lines.SID_FIELDS. The first version filtered only a field named structure_id and
    otherwise took the first feature it met."""
    for field in ("structure_", "STRUCTURE_ID", "dwr_structure_id", "Struct_ID"):
        root = _root()
        try:
            pack = _pack(root, lines=[], dams=DAMS)
            rows = [({"type": "MultiLineString", "coordinates": [ln]}, {field: sid})
                    for sid, ln in ((2802, L2802), (2801, L2801))]
            _write_gpkg(os.path.join(pack, "dwr", "lines_2026.gpkg"), "DWR_dam_lines",
                        "MULTILINESTRING", [(field, "int")], rows, SRS)
            with _active_pack(pack):
                got, dam, _l = _go("DWR-2801", (0.0, 0.0))
                assert got == (600.0, 0.0), (field, got, dam._dam_line_info)
                got, dam, _l = _go("DWR-2800", (0.0, 40.0))
                assert got is None, (field, got)
        finally:
            shutil.rmtree(root, ignore_errors=True)


@test
def v3168_parts_of_one_structure_that_meet_are_one_line():
    root = _root()
    try:
        with _active_pack(_pack(root, lines=LINES, dams=DAMS)):
            got, dam, _l = _go("DWR-2803", (5050.0, 10.0))
            assert dam._dam_line_info["used"] and dam._dam_line_info["parts"] == 1
            assert got == (5100.0, 0.0), got                  # the whole 200 m line's midpoint
            assert dam.crest_line_xy[0] == (5000.0, 0.0) and dam.crest_line_xy[-1] == (5200.0, 0.0)
    finally:
        shutil.rmtree(root, ignore_errors=True)


@test
def v3168_pack_line_switches_and_missing_pack():
    root = _root()
    try:
        with _active_pack(_pack(root, lines=LINES, dams=DAMS)):
            with _env(NDBREACH_DWR_LINES="off"):
                got, dam, log = _go("DWR-2801", (0.0, 0.0))
                assert got is None and dam._dam_line_info["why"] == "off (NDBREACH_DWR_LINES)"
                assert any("not used (off (NDBREACH_DWR_LINES))" in m for m in log), log
            got, dam, _l = _go("DWR-2801", (0.0, 0.0), {"CREST_LINE": object()})
            assert got is None and "CREST_LINE" in dam._dam_line_info["why"]
        with _no_pack():                                                # no pack: as before
            got, dam, log = _go("DWR-2801", (0.0, 0.0))
            assert got is None and not getattr(dam, "crest_line_xy", None)
            assert "no DWR dam lines" in dam._dam_line_info["why"], dam._dam_line_info
            assert any(m.startswith("DWR dam lines: not used (no DWR dam lines") for m in log), log
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _layer(fq, specs, fields=("structure_id",)):
    """A DAM_LINES layer (fake source) of (attrs, line) specs."""
    feats = [fq.FakeFeature(fq.FakeGeometry("line", [list(ln)]), **attrs) for attrs, ln in specs]
    return fq.FakeSource(feats, names=list(fields))


@test
def v3168_dam_lines_layer_uses_the_same_rules():
    """The wizard passes the pack's lines as DAM_LINES, so the layer path matches by structure id
    (any id field name), refuses a neighbour and the far line, and takes the nearest line within
    the guard only when the layer has no structure id field at all."""
    a, fq = _alg()
    with _no_pack():
        lay = _layer(fq, [({"structure_": 2802}, L2802), ({"structure_": 2801}, L2801)],
                     fields=("structure_",))
        got, dam, _l = _go("DWR-2801", (0.0, 0.0), lines=lay)
        assert got == (600.0, 0.0) and dam.crest_line_xy == L2801, (got, dam)
        got, dam, _l = _go("DWR-2800", (0.0, 40.0), lines=lay)             # no line of its own
        assert got is None and "no DWR line for structure 2800" in dam._dam_line_info["why"]
        got, dam, _l = _go("My dam", (0.0, 40.0), lines=lay)               # an id field, no id
        assert got is None and dam._dam_line_info["used"] is False
        got, dam, _l = _go("My dam", (0.0, 40.0), {"STRUCTURE_ID": "2802"}, lines=lay)
        assert got == (0.0, 100.0) and dam._dam_line_info["structure_id"] == "2802"
        bare = _layer(fq, [({"name": "a"}, L2802), ({"name": "b"}, [(900.0, 900.0), (950.0, 900.0)])],
                      fields=("name",))
        got, dam, _l = _go("My dam", (0.0, 40.0), lines=bare)              # no id field: nearest
        assert got == (0.0, 100.0) and "nearest line" in dam._dam_line_info["matched_by"]
        got, dam, _l = _go("My dam", (2000.0, 2000.0), lines=bare)         # ... within the guard
        assert got is None


@test
def v3168_prepare_puts_the_dam_at_its_pack_line_and_none_for_a_neighbour():
    """RunDamAlgorithm.prepare (what the wizard, the Runner window and the tool run) end to end
    on a pack: DWR-2801's point goes to mid-crest and the line is its dam line (the run report
    gets dam_line from dam._dam_line_info); DWR-2800 keeps its point and no line."""
    from nd_breach_runner.tests.preflight_stub import without_dem_and_smoke_checks
    from nd_breach_runner.tests.test_v320 import _FakeRaster

    @without_dem_and_smoke_checks
    def run(dam_id, pt):
        a, fq = _alg()
        d = tempfile.mkdtemp(prefix="ndbr_v3168_d_")
        try:
            fb = fq.QgsProcessingFeedback()
            exe = os.path.join(d, "lisflood")       # run_settings wants a real file here
            open(exe, "w").close()
            params = {"DAM_ID": dam_id, "DAM_POINT": fq.QgsPointXY(*pt), "HEIGHT_FT": 25,
                      "STORAGE_ACFT": 500, "TOP_FT": 1850, "AREA_AC": 60,
                      "DEM": _FakeRaster(), "CELL": 20.0, "LENGTH_MI": 1.0,
                      "HALF_WIDTH_MI": 0.5, "STEP_MI": 1.0, "MAX_RUNS": 1,
                      "LISFLOOD_EXE": exe, "DAMS_FOLDER": d}
            dam, _st, _src, _w, xy, _inflow, _folder = a.prepare(params, fq.QgsProcessingContext(),
                                                                  fb)
            return dam, xy, list(fb.info)
        finally:
            shutil.rmtree(d, ignore_errors=True)
    root = _root()
    try:
        with _active_pack(_pack(root, lines=LINES, dams=DAMS)):
            dam, xy, info = run("DWR-2801", (0.0, 0.0))
            assert tuple(xy) == (600.0, 0.0) and dam.crest_line_xy == L2801, (xy, dam)
            assert dam._dam_line_info["structure_id"] == "2801" and dam._dam_line_info["used"]
            assert any(m.startswith("Dam line: DWR dam line from the pack, structure 2801")
                       for m in info), info
            # 3.191.0: RAISE_CREST defaults off, so the log says the line is used without raise
            assert any("crest raise is off" in m and "3 vertices" in m for m in info), info
            assert not any("will be raised to the inventory crest" in m for m in info), info
            dam, xy, info = run("DWR-2800", (0.0, 40.0))
            assert tuple(xy) == (0.0, 40.0) and not getattr(dam, "crest_line_xy", None), (xy, dam)
            assert any("not used (no DWR line for structure 2800)" in m for m in info), info
    finally:
        shutil.rmtree(root, ignore_errors=True)
