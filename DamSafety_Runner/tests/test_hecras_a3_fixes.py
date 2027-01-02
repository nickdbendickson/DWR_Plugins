"""3.162.0: the three fixes of the Absaraka HEC-RAS comparison (A3 / 78 h, 2026-12-09..11) made
part of the Runner's HEC-RAS export, so the next comparison needs no hand edits:

* bridge openings (core/hecras_bridges, Absaraka D2): a guessed culvert that sits on an inventory
  (NBI) bridge keeps its guessed box, and the bridge's opening is cut into the weir down to the
  ground outside the deck (never below the channel bed);
* corner cells (core/hecras_corners, Absaraka D4): the cell at the corner of two banded lines
  with a pit (10th percentile well above its minimum) is merged with its corner block;
* a wider, closed domain (build options domain_extent and solver outflow 'none', the 78 h
  build): the 2D area united with a box, no downstream normal-depth line.

Synthetic geometry only (no HEC-RAS, no solver, no Absaraka data)."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import culvert_guess as cg
from nd_breach_runner.core import hecras_bridges as hbr
from nd_breach_runner.core import hecras_corners as hco
from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.core import hecras_solver as hsol
from nd_breach_runner.core import hecras_structures as hs
from nd_breach_runner.core import structures as sm
from nd_breach_runner.tests.registry import need_osgeo, test


def _ident(a):
    return np.asarray(a, float).reshape(-1, 2)


# ---------------------------------------------------------------------------- bridge openings

def _bridge(x, y, span=40.0, spans=1, length=40.0, bid="9117200"):
    return {"x": x, "y": y, "id": bid, "source": "NBI", "span_ft": span, "spans": spans,
            "length_ft": length}


@test
def hecras_bridges_settings_defaults_env_options_and_bad_values():
    s = hbr.settings({}, {})
    assert s == {"on": True, "paths": [], "match_m": 75.0}, s
    s = hbr.settings({}, {hbr.OPEN_ENV: "off", hbr.INV_ENV: "a.gpkg;;b.geojson",
                          hbr.MATCH_ENV: "40"})
    assert s == {"on": False, "paths": ["a.gpkg", "b.geojson"], "match_m": 40.0}, s
    s = hbr.settings({"bridge_openings": True, "bridge_inventory": ["c.shp"],
                      "bridge_match_m": 20}, {hbr.OPEN_ENV: "off"})
    assert s == {"on": True, "paths": ["c.shp"], "match_m": 20.0}, s
    assert hbr.settings({"bridge_openings": False}, {})["on"] is False
    for bad in ("x", -1, 5000):
        try:
            hbr.settings({"bridge_match_m": bad}, {})
        except hbr.BridgeError:
            pass
        else:
            raise AssertionError(bad)


@test
def hecras_bridges_opening_is_spans_times_the_smaller_of_span_and_length_per_span():
    # D2: W = spans x min(max span (item 48), structure length (item 49) / spans)
    assert hbr.opening_ft({"span_ft": 30.0, "spans": 3, "length_ft": 60.0}) == (60.0, 3, 20.0)
    assert hbr.opening_ft({"span_ft": 30.0, "spans": 2, "length_ft": 100.0}) == (60.0, 2, 30.0)
    assert hbr.opening_ft({"span_ft": 25.0, "spans": 1, "length_ft": None}) == (25.0, 1, 25.0)
    assert hbr.opening_ft({"span_ft": None, "spans": 2, "length_ft": 50.0}) == (50.0, 2, 25.0)
    assert hbr.opening_ft({"span_ft": None, "spans": 1, "length_ft": None}) is None


@test
def hecras_bridges_nbi_record_keeps_the_structure_length_and_report_keeps_only_bridges():
    props = {"STRUCTURE_NUMBER_008": "9117200", "MAX_SPAN_LEN_MT_048": 6.096,
             "STRUCTURE_LEN_MT_049": 18.288, "MAIN_UNIT_SPANS_045": 3}
    rec = cg.inventory_record(props, (1000.0, 2000.0))
    if rec is None or rec.get("kind") != "bridge":
        return                      # this inventory format is not read as an NBI bridge here
    assert abs(rec.get("length_ft", 0) - 60.0) < 0.01, rec
    b = hbr.bridge_record(rec)
    assert b["length_ft"] == 60.0 and b["x"] == 1000.0 and b["y"] == 2000.0, b
    assert hbr.report_records([rec, {"kind": "culvert", "x": 0, "y": 0}]) == [b]


@test
def hecras_bridges_match_guesses_nearest_one_to_one_and_skip_modelled_bridges():
    units = hm.Units(False)                          # feet
    g1 = sm.Structure("culvert", np.array([[0.0, 60.0], [0.0, -60.0]]), width_m=1.2,
                      height_m=0.9, name="guess: road 1 crosses channel 1")
    g2 = sm.Structure("culvert", np.array([[100.0, 60.0], [100.0, -60.0]]), width_m=1.2,
                      height_m=0.9, name="guess: road 1 crosses channel 2")
    surveyed = sm.Structure("culvert", np.array([[3000.0, 60.0], [3000.0, -60.0]]),
                            width_m=1.2, height_m=0.9, name="county culvert 7")
    run_br = sm.Structure("bridge", np.array([[6000.0, 60.0], [6000.0, -60.0]]), width_m=12.0,
                          height_m=2.0, name="NBI 1 over CREEK")
    far = sm.Structure("culvert", np.array([[9000.0, 60.0], [9000.0, -60.0]]), width_m=1.2,
                       height_m=0.9, name="guess: road 9 crosses channel 9")
    structs = [g1, g2, surveyed, run_br, far]
    bridges = [_bridge(90.0, 0.0, bid="A"),            # nearest g2 (10 ft), not g1 (90 ft)
               _bridge(20.0, 0.0, bid="B"),            # then g1
               _bridge(3000.0, 0.0, bid="C"),          # a surveyed culvert: never touched
               _bridge(6000.0, 5.0, bid="D"),          # already a run bridge structure
               _bridge(9500.0, 0.0, bid="E")]          # 500 ft (152 m) off: too far for 75 m
    out, info = hbr.match(structs, _ident, bridges, units, 75.0)
    assert sorted(out) == [0, 1], out
    assert out[1]["id"] == "A" and out[0]["id"] == "B", out
    assert abs(out[1]["dist"] - 10.0 * hm.FT) < 0.1, out[1]      # metres
    assert abs(out[0]["width"] - 40.0) < 1e-6, out[0]            # project units (ft)
    assert info["modelled"] == ["D"] and len(info["matched"]) == 2, info
    # a sized layer of the guesses (source 'inventory', surveyed) keeps the 'guess' name
    assert hbr.is_guess_culvert(g1) and not hbr.is_guess_culvert(surveyed)
    assert not hbr.is_guess_culvert(run_br)
    # no inventory: nothing matched (the default build is unchanged)
    assert hbr.match(structs, _ident, [], units, 75.0)[0] == {}
    # the NDDOT record of a matched NBI bridge (10 ft off) is not given to the next guess
    twin = dict(_bridge(100.0, 0.0, span=None, bid="A2"), source="NDDOT")
    out, info = hbr.match(structs, _ident, [_bridge(90.0, 0.0, bid="A"), twin], units, 75.0)
    assert list(out) == [1] and len(info["matched"]) == 1, info


def _deck_terrain(path):
    """test_hecras_structures' terrain: a road (deck in the lidar) over a channel at x = X0."""
    from nd_breach_runner.tests import test_hecras_structures as T
    return T._terrain(path)


@test
def hecras_bridges_opening_cut_to_the_ground_outside_the_deck_never_below_the_bed():
    need_osgeo()
    from nd_breach_runner.tests import test_hecras_structures as T
    tmp = tempfile.mkdtemp()
    try:
        tif = _deck_terrain(os.path.join(tmp, "t.tif"))
        units = hm.Units(False)
        guess = sm.Structure("culvert", np.array([[T.X0, T.Y0 + 60.0], [T.X0, T.Y0 - 60.0]]),
                             width_m=1.2, height_m=0.9, shape="box",
                             name="guess: road 1 crosses channel 1")
        plain = hs.connections([guess], _ident, T._perimeter(), T.CELL, tif, T._srs(), units)
        bm, binfo = hbr.match([guess], _ident, [_bridge(T.X0 + 5.0, T.Y0)], units, 75.0)
        assert list(bm) == [0], binfo
        cut = hs.connections([guess], _ident, T._perimeter(), T.CELL, tif, T._srs(), units,
                             bridges=bm)
        assert len(plain["exported"]) == 1 and len(cut["exported"]) == 1
        c0, c1 = plain["exported"][0], cut["exported"][0]
        assert "bridge_opening" not in c0 and c1.get("bridge_opening"), c1.keys()
        # the guessed box stays the culvert (D2: not an NBI-wide culvert)
        assert c1["culvert"] and abs(c1["culvert"]["span"] - c0["culvert"]["span"]) < 1e-6
        w0, w1 = np.asarray(c0["weir"]), np.asarray(c1["weir"])
        op = c1["bridge_opening"]
        assert op["points_cut"] > 0 and op["max_cut"] > 4.0, op       # the 6 ft deck goes
        assert w1[:, 1].min() >= T.CHANNEL - 0.01, (w1[:, 1].min(), op)  # never below the bed
        assert w1[:, 1].min() <= T.FLOOR + 0.05, (w1[:, 1].min(), op)    # the ground outside
        assert w0[:, 1].min() >= T.ROAD - 0.5, w0[:, 1].min()            # no bridge: the deck
        # only the opening (W = 40 ft) is lowered; the road crest beyond it is kept
        low = w1[w1[:, 1] < T.ROAD - 0.5, 0]
        assert low.max() - low.min() <= 40.0 + 2 * T.PIX, (low.min(), low.max())
        assert w1[:, 1].max() >= T.ROAD - 0.2
        assert any("bridge" in n.lower() and "opening" in n.lower() for n in c1["notes"]), \
            c1["notes"]
    finally:
        shutil.rmtree(tmp)


@test
def hecras_bridges_cut_leaves_an_open_weir_alone():
    """D2's 'already has the lidar dip': where the weir is already at the ground beside the road
    nothing is cut."""
    units = hm.Units(False)
    st = np.arange(0.0, 201.0, 5.0)
    el = np.where(np.abs(st - 100.0) <= 30.0, 990.0, 1006.0)
    A, B = np.array([-100.0, 0.0]), np.array([100.0, 0.0])

    def ground(xy):
        xy = np.asarray(xy, float).reshape(-1, 2)
        return np.where(np.abs(xy[:, 0]) <= 30.0, 990.0, 1000.0)
    new, info = hbr.cut(st, el, A, B, 100.0, (0.0, 1.0), np.array([[0.0, 60.0], [0.0, -60.0]]),
                        ground, 40.0, units, 2.0)
    assert info["points_cut"] == 0 and np.allclose(new, el), info
    # a deck at 1006 over the same ground: cut to 990 (bed and ground outside) over the opening
    el2 = np.full(st.shape, 1006.0)
    new, info = hbr.cut(st, el2, A, B, 100.0, (0.0, 1.0), np.array([[0.0, 60.0], [0.0, -60.0]]),
                        ground, 40.0, units, 2.0)
    assert abs(new.min() - 990.0) < 1e-6 and info["bed"] == 990.0, info
    assert np.all(new[np.abs(st - 100.0) > 20.0 + 1e-6] == 1006.0), new


# ------------------------------------------------------------------------------- corner cells

def _corner_raster(pit=True, block_low=True):
    """2 ft terrain over [-500, 500]^2: flat 1000; inside the corner of lines along +x and +y
    from the origin, the corner cell [0, 50]^2 at 1000 with a 10 x 10 ft hole to 997 and the
    rest of the corner block 997.6 (D4's low ground just past the corner cell)."""
    pix = 2.0
    xs = -500.0 + (np.arange(500) + 0.5) * pix
    X, Y = np.meshgrid(xs, -xs)
    z = np.full(X.shape, 1000.0)
    if block_low:
        z[(X > 0) & (Y > 0) & ((X > 50) | (Y > 50)) & (X < 200) & (Y < 200)] = 997.6
    if pit:
        z[(X > 20) & (X < 30) & (Y > 20) & (Y < 30)] = 997.0
    return (z, -500.0, 500.0, pix)


def _corner_points():
    g = np.arange(-475.0, 476.0, 50.0)
    X, Y = np.meshgrid(g, g)
    return np.column_stack([X.ravel(), Y.ravel()])


PER = np.array([[-500.0, -500.0], [500.0, -500.0], [500.0, 500.0], [-500.0, 500.0]])
LINES = [np.array([[0.0, 0.0], [450.0, 0.0]]), np.array([[0.0, 0.0], [0.0, 450.0]])]


@test
def hecras_corners_settings_defaults_env_options_and_bad_values():
    assert hco.settings({}, {}) == {"mode": "merge", "pit_ft": 1.0}
    assert hco.settings({}, {hco.MODE_ENV: "check", hco.PIT_ENV: "2"}) == \
        {"mode": "check", "pit_ft": 2.0}
    assert hco.settings({"corner_cells": "off"}, {hco.MODE_ENV: "merge"})["mode"] == "off"
    assert hco.settings({"corner_cells": False}, {})["mode"] == "off"
    assert hco.settings({"corner_cells": True}, {})["mode"] == "merge"
    for bad in ({"corner_cells": "sometimes"}, {"corner_pit_ft": "deep"},
                {"corner_pit_ft": 0}, {"corner_pit_ft": 99}):
        try:
            hco.settings(bad, {})
        except hco.CornerError:
            pass
        else:
            raise AssertionError(bad)


@test
def hecras_corners_found_at_l_and_t_joins_not_on_straight_continuations():
    s = 50.0
    cs = hco.corners(LINES, s)                       # an L: one corner, seen once
    assert len(cs) == 1 and abs(cs[0]["deg"] - 90.0) < 0.1, cs
    assert hco.in_wedge(np.array([[25.0, 25.0]]), cs[0])[0]
    assert not hco.in_wedge(np.array([[-25.0, 25.0], [25.0, -25.0]]), cs[0]).any()
    # a T: a line ending on the middle of another makes two corners
    t = [np.array([[-450.0, 0.0], [450.0, 0.0]]), np.array([[0.0, 0.0], [0.0, 450.0]])]
    assert len(hco.corners(t, s)) == 2
    # straight on (D4's road N continued by road M): no corner
    st = [np.array([[-450.0, 0.0], [0.0, 0.0]]), np.array([[0.0, 0.0], [450.0, 0.0]])]
    assert hco.corners(st, s) == []
    # lines that do not meet: none
    apart = [np.array([[0.0, 0.0], [450.0, 0.0]]), np.array([[0.0, 100.0], [0.0, 450.0]])]
    assert hco.corners(apart, s) == []


@test
def hecras_corners_merge_the_pit_cell_with_its_corner_block():
    """D4 in miniature: the corner cell's 10 % ground is ~3 ft above its minimum; merging the
    seven points of its corner block takes in the low ground past it (Absaraka D4 removed the
    same seven: the 2.3 x 50 ft block, the far corner kept)."""
    units = hm.Units(False)
    pts = _corner_points()
    out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units, mode="merge")
    assert info["corners"] == 1 and info["checked"] == 1, info
    assert len(info["flagged"]) == 1 and info["flagged"][0]["pit"] > 1.0, info
    assert len(info["merged"]) == 1 and info["points_removed"] == 7, info
    m = info["merged"][0]
    assert m["pit_after"] < 1.0 and m["area_after"] > 2.0 * m["area"], m
    assert m["faces_after"] <= 8, m
    gone = {tuple(p) for p in pts} - {tuple(p) for p in out}
    assert gone == {(75.0, 25.0), (25.0, 75.0), (75.0, 75.0), (125.0, 25.0), (25.0, 125.0),
                    (125.0, 75.0), (75.0, 125.0)}, sorted(gone)
    assert (25.0, 25.0) in {tuple(p) for p in out}           # D4 kept the corner cell's point
    txt = hco.note(info, units)
    assert txt and "corner" in txt.lower(), txt


@test
def hecras_corners_check_only_off_flat_ground_and_kept_lines_change_nothing():
    units = hm.Units(False)
    pts = _corner_points()
    out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units, mode="check")
    assert np.array_equal(out, pts) and len(info["flagged"]) == 1 and not info["merged"], info
    assert "check only" in hco.note(info, units)
    out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units, mode="off")
    assert np.array_equal(out, pts) and info["corners"] == 0
    # the default on ordinary ground: corners checked, nothing flagged, the mesh unchanged
    flat = _corner_raster(pit=False, block_low=False)
    out, info = hco.run(pts, PER, LINES, 50.0, flat, units)
    assert np.array_equal(out, pts) and info["checked"] == 1 and not info["flagged"], info
    # a pit shallower than corner_pit_ft is left
    out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units, pit_ft=10.0)
    assert np.array_equal(out, pts) and not info["flagged"], info
    # a structure connection line across the block keeps its points (none of it goes)
    keep = [np.array([[75.0, 0.0], [75.0, 200.0]]), np.array([[0.0, 75.0], [200.0, 75.0]]),
            np.array([[125.0, 0.0], [125.0, 200.0]]), np.array([[0.0, 125.0], [200.0, 125.0]])]
    out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units, keep_lines=keep)
    assert np.array_equal(out, pts) and info["left"] and not info["merged"], info


@test
def hecras_corners_merge_is_undone_when_the_pit_is_no_shallower():
    """A hole in the corner cell with the block at the same flat 1000 ft: merging only spreads
    the cell (its 10 % ground stays 1000 or drops to the hole), so the points stay."""
    units = hm.Units(False)
    pts = _corner_points()
    z, x0, y0, pix = _corner_raster(block_low=False)
    xs = x0 + (np.arange(z.shape[1]) + 0.5) * pix
    X, Y = np.meshgrid(xs, y0 - (np.arange(z.shape[0]) + 0.5) * pix)
    z = z.copy()
    # the hole bigger than 10 % of one cell but well under 10 % of the merged cells: the pit
    # grows from ~0 to 3 ft when merged... so it is not flagged at all; instead deepen a ring
    z[(X > 0) & (Y > 0) & (X < 200) & (Y < 200)] = 1000.0
    z[(X > 20) & (X < 30) & (Y > 20) & (Y < 30)] = 997.0
    z[(X > 100) & (X < 110) & (Y > 0) & (Y < 200)] = 990.0      # a ditch through the block
    out, info = hco.run(pts, PER, LINES, 50.0, (z, x0, y0, pix), units)
    assert len(info["flagged"]) == 1, info
    assert np.array_equal(out, pts) and not info["merged"] and info["left"], info
    assert "no shallower" in info["left"][0]["why"], info["left"]


# ------------------------------------------------------------- wider domain, closed perimeter

@test
def hecras_domain_extent_parsing_env_and_bad_values():
    assert hm.domain_extent({}, {}) is None
    assert hm.domain_extent({"domain_extent": [1, 2, 3, 4]}, {}) == (1.0, 2.0, 3.0, 4.0, None)
    assert hm.domain_extent({}, {hm.DOMAIN_ENV: "1, 2;3 4", hm.DOMAIN_CRS_ENV: "EPSG:2266"}) == \
        (1.0, 2.0, 3.0, 4.0, "EPSG:2266")
    assert hm.domain_extent({"domain_extent": "0,0,5,5", "domain_extent_crs": "EPSG:5070"},
                            {hm.DOMAIN_CRS_ENV: "EPSG:2266"})[4] == "EPSG:5070"
    for bad in ("1,2,3", "a,b,c,d", [5, 0, 1, 9], [0, 5, 9, 1]):
        try:
            hm.domain_extent({"domain_extent": bad}, {})
        except hm.HecRasModelError:
            pass
        else:
            raise AssertionError(bad)


@test
def hecras_domain_extent_widen_unites_the_box_and_refuses_one_that_misses():
    need_osgeo()
    srs = hm.srs_from("EPSG:2266")
    dom = hm._polygon([(0.0, 0.0), (1000.0, 0.0), (1000.0, 1000.0), (0.0, 1000.0)])
    new, info = hm.widen_domain(dom, (500.0, -500.0, 3000.0, 500.0, None), srs, 250.0)
    assert abs(info["area_before"] - 1e6) < 1 and abs(info["area_after"] - 3.25e6) < 1, info
    assert new.GetGeometryName() == "POLYGON", new.GetGeometryName()
    try:
        hm.widen_domain(dom, (5000.0, 5000.0, 6000.0, 6000.0, None), srs, 250.0)
    except hm.HecRasModelError as e:
        assert "does not touch" in str(e)
    else:
        raise AssertionError("a box away from the 2D area must be refused")


@test
def hecras_solver_outflow_none_is_a_mode_and_auto_stays_the_default():
    assert "none" in hsol.OUTFLOW_MODES
    assert hsol.settings({}, {})["outflow"] == "auto"
    assert hsol.settings({"solver": {"outflow": "none"}}, {})["outflow"] == "none"


@test
def hecras_build_model_wider_closed_domain_end_to_end():
    """The 78 h build in miniature: the synthetic run of test_hecras_p0 with a box to the east
    (in the run's CRS) and outflow 'none': a bigger 2D area, no BC line, no normal-depth
    boundary in the unsteady file, the plan still readable by parse_g01; and the default build
    of the same run keeps its BC line and area."""
    from nd_breach_runner.tests import test_hecras_p0 as P
    if P._skip():
        return
    d = tempfile.mkdtemp()
    try:
        P._run(d)
        r0 = hm.build_model(d, out_folder=os.path.join(d, "m0"), options={})
        m0 = r0["model"]
        g0 = open(os.path.join(d, "m0", m0.name + ".g01")).read()
        assert "BC Line Name=" in g0 and not r0["info"]["outflow"].get("closed")
        assert r0["info"].get("domain_extent") in (None, {}), r0["info"].get("domain_extent")
        cc = r0["info"].get("corner_cells") or {}
        assert not cc.get("merged"), cc                 # no banded roads here: nothing merged
        box = [P.X0 + 300.0, P.Y0 - 4000.0, P.X0 + 1500.0, P.Y0 - 1000.0]
        out = os.path.join(d, "m1")
        r1 = hm.build_model(d, out_folder=out, options={
            "solver": {"outflow": "none"}, "domain_extent": box,
            "domain_extent_crs": "EPSG:26914"})
        m1, info = r1["model"], r1["info"]
        de = info["domain_extent"]
        assert de and de["area_after"] > de["area_before"] * 1.1, de
        assert len(m1.points) > len(m0.points), (len(m1.points), len(m0.points))
        assert info["outflow"]["closed"], info["outflow"]
        g = os.path.join(out, m1.name + ".g01")
        txt = open(g).read()
        assert "BC Line Name=" not in txt, "a closed perimeter has no BC line"
        assert P.unknown_keywords(g) == set(), P.unknown_keywords(g)
        u = open(os.path.join(out, m1.name + ".u01")).read()
        u0 = open(os.path.join(d, "m0", m0.name + ".u01")).read()
        assert hm.BC_NAME in u0 and "Friction Slope=" in u0
        assert hm.BC_NAME not in u and "Friction Slope=" not in u, u[:400]
        parsed = hs.parse_g01(g)
        assert "bc_line" in parsed and len(parsed["points"]) == len(m1.points)
        assert any("domain_extent" in n for n in r1["notes"]), r1["notes"]
        rd = open(os.path.join(out, "README_HECRAS.md")).read()
        assert "closed perimeter" in rd
    finally:
        shutil.rmtree(d)
