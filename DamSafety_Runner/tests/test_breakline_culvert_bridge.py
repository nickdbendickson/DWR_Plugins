"""3.180.0: a road / rail breakline crest is carried across the bare-earth cut where a
culvert link crosses the line.

A 1 m bare-earth crest raster shows the channel cut through a road fill at a culvert. The
crest sampled across the line drops to the ditch floor there, and Boann, which keeps the
lowest crest on a face, leaves that face open. On Absaraka ND00199 (road 26 over NBI 9122221)
that left a 10 m gap at 945 ft where the road crown is 950-951 ft.

boann_breaklines.bridge_culvert_cuts raises the crest between the crowns either side of such a
cut, only at a culvert link, never at a low without a culvert, and not at a bridge or notch."""
import math

import numpy as np

from nd_breach_runner.core import boann_breaklines as bls
from nd_breach_runner.tests.registry import test

FT = 0.3048


def _road(step=0.5, x0=0.0, x1=200.0, crown=10.0, cuts=(), grade=0.0, y=50.0):
    """An east-west road crest line, crown `crown` (+ grade along x). cuts: [(centre, half
    width, floor)] V-shaped dips down to floor."""
    xs = np.arange(x0, x1 + 1e-9, step)
    z = crown + grade * (xs - x0)
    for cx, hw, floor in cuts:
        d = np.abs(xs - cx)
        z = np.where(d < hw, np.minimum(z, floor + (z - floor) * d / hw), z)
    return np.column_stack([xs, np.full(len(xs), y), z])


def _culvert(cx, y=50.0, half=16.0, span=3.4, barrels=2, name="cv", angle=90.0):
    a = math.radians(angle)
    dx, dy = math.cos(a) * half, math.sin(a) * half
    return {"name": name, "up": [cx - dx, y - dy], "dn": [cx + dx, y + dy],
            "span": span, "barrels": barrels}


def _at(c, x):
    return float(np.interp(x, c[:, 0], c[:, 2]))


@test
def culvert_cut_is_bridged_to_the_road_crown():
    road = _road(cuts=[(100.0, 6.0, 6.8)])
    lines = [("road", road)]
    out, rec = bls.bridge_culvert_cuts(lines, [_culvert(100.0)])
    c = dict(out)["road"]
    inside = (c[:, 0] > 95.0) & (c[:, 0] < 105.0)
    assert inside.any() and np.all(c[inside, 2] > 9.9), c[inside]
    outside = (c[:, 0] < 93.0) | (c[:, 0] > 107.0)
    assert np.allclose(c[outside, 2], 10.0), "the road away from the cut is unchanged"
    for x, y, zz in road:                      # every original vertex away from the cut is kept
        if x < 93.0 or x > 107.0:
            assert np.any(np.all(c == [x, y, zz], axis=1)), (x, zz)
    assert len(rec) == 1 and rec[0]["line"] == "road" and rec[0]["culvert"] == "cv", rec
    assert abs(rec[0]["lowest_before_m"] - 6.8) < 1e-6 and rec[0]["lowest_after_m"] > 9.9, rec
    assert np.array_equal(lines[0][1], road), "the input is not modified"
    assert np.all(np.diff(c[:, 0]) >= -1e-9), "points stay in order along the line"


@test
def low_without_a_culvert_is_not_bridged():
    road = _road(cuts=[(100.0, 6.0, 6.8), (160.0, 8.0, 8.0)])
    lines = [("road", road)]
    # a culvert elsewhere on the road, and no culvert at all
    out, rec = bls.bridge_culvert_cuts(lines, [_culvert(40.0)])
    assert out is lines and rec == []
    out, rec = bls.bridge_culvert_cuts(lines, [])
    assert out is lines and rec == []
    # a culvert on another road, 200 m north, does not reach this line
    out, rec = bls.bridge_culvert_cuts(lines, [_culvert(100.0, y=250.0)])
    assert out is lines and rec == []
    # a barrel running along the road beside it is not a crossing
    along = {"name": "along", "up": [90.0, 56.0], "dn": [110.0, 56.0], "span": 1.2, "barrels": 1}
    out, rec = bls.bridge_culvert_cuts(lines, [along])
    assert out is lines and rec == [], rec


@test
def bridge_or_notch_opening_stays_open():
    road = _road(cuts=[(100.0, 6.0, 6.8)])
    lines = [("road", road)]
    cv = [_culvert(100.0)]
    for opening in ([(100.0, 52.0)], [(100.0, 30.0, 100.0, 70.0)]):
        out, rec = bls.bridge_culvert_cuts(lines, cv, bridges=opening)
        assert out is lines and rec == [], (opening, rec)
    # a bridge far along the road does not stop the culvert bridge
    out, rec = bls.bridge_culvert_cuts(lines, cv, bridges=[(20.0, 50.0)])
    assert len(rec) == 1


@test
def shallow_dip_at_a_culvert_is_left_as_sampled():
    road = _road(cuts=[(100.0, 6.0, 9.9)])          # 0.1 m, under the 0.15 m dip minimum
    lines = [("road", road)]
    out, rec = bls.bridge_culvert_cuts(lines, [_culvert(100.0)])
    assert out is lines and rec == []


@test
def oblique_wide_and_endpoint_crossings():
    # oblique: the barrel crosses at 35 degrees, the cut along the road is wider
    road = _road(cuts=[(100.0, 10.0, 6.0)])
    out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(100.0, angle=35.0)])
    c = dict(out)["road"]
    assert len(rec) == 1 and np.all(c[(c[:, 0] > 91) & (c[:, 0] < 109), 2] > 9.9), rec
    # wide multi-barrel: a 30 m cut, wider than the default 30 m search would be too narrow?
    wide = _road(x1=300.0, cuts=[(150.0, 22.0, 5.0)])
    out, rec = bls.bridge_culvert_cuts([("road", wide)],
                                       [_culvert(150.0, span=4.0, barrels=4)])
    c = dict(out)["road"]
    assert len(rec) == 1 and np.all(c[(c[:, 0] > 129) & (c[:, 0] < 171), 2] > 9.9), rec
    # culvert near the end of the line, the line ends inside the cut
    end = _road(x1=104.0, cuts=[(100.0, 6.0, 6.8)])
    out, rec = bls.bridge_culvert_cuts([("road", end)], [_culvert(100.0)])
    c = dict(out)["road"]
    assert len(rec) == 1 and rec[0]["end_of_line"], rec
    assert np.all(c[c[:, 0] > 95.0, 2] > 9.9), c[c[:, 0] > 95.0]
    # a barrel that stops short of the centreline still counts as crossing it
    short = {"name": "short", "up": [100.0, 56.0], "dn": [100.0, 80.0], "span": 1.2,
             "barrels": 1}
    out, rec = bls.bridge_culvert_cuts([("road", _road(cuts=[(100.0, 6.0, 6.8)]))], [short])
    assert len(rec) == 1, rec


@test
def several_culverts_on_one_road_and_a_grade():
    road = _road(x1=400.0, cuts=[(100.0, 6.0, 6.8), (250.0, 7.0, 7.5)], grade=-0.002)
    out, rec = bls.bridge_culvert_cuts([("road", road)],
                                       [_culvert(100.0, name="a"), _culvert(250.0, name="b")])
    c = dict(out)["road"]
    assert sorted(r["culvert"] for r in rec) == ["a", "b"], rec
    for x in (100.0, 250.0):
        crown = 10.0 - 0.002 * x
        assert _at(c, x) > crown - 0.1, (x, _at(c, x), crown)
    # the grade is kept: the bridge follows the crowns either side
    assert _at(c, 94.0) > _at(c, 106.0)


@test
def units_are_metres_so_a_foot_dem_changes_nothing_here():
    """Crests reach this function in metres (CrestSource applies the raster's z factor), so a
    foot raster and a metre raster give the same decision. Here: the same geometry."""
    road = _road(cuts=[(100.0, 6.0, 6.8)])
    a, ra = bls.bridge_culvert_cuts([("road", road)], [_culvert(100.0)])
    b, rb = bls.bridge_culvert_cuts([("road", road.copy())], [_culvert(100.0)])
    assert np.array_equal(dict(a)["road"], dict(b)["road"]) and ra == rb
    # a dip of 0.4 ft (0.12 m) is under the minimum; 0.6 ft (0.18 m) is bridged
    small = _road(cuts=[(100.0, 6.0, 10.0 - 0.4 * FT)])
    assert bls.bridge_culvert_cuts([("road", small)], [_culvert(100.0)])[1] == []
    mid = _road(cuts=[(100.0, 6.0, 10.0 - 0.6 * FT)])
    assert len(bls.bridge_culvert_cuts([("road", mid)], [_culvert(100.0)])[1]) == 1


@test
def bench_on_the_side_slope_is_climbed_past():
    """A flat bench on the way out of the cut is not taken as the crown."""
    xs = np.arange(0.0, 200.0 + 1e-9, 0.5)
    z = np.full(len(xs), 10.0)
    d = np.abs(xs - 100.0)
    z = np.where(d < 10.0, np.minimum(z, 6.0 + 4.0 * d / 10.0), z)
    z = np.where((d >= 5.0) & (d < 7.0), 8.0, z)         # bench at 8 m on both slopes
    road = np.column_stack([xs, np.full(len(xs), 50.0), z])
    out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(100.0)])
    c = dict(out)["road"]
    assert len(rec) == 1 and np.all(c[(c[:, 0] > 91) & (c[:, 0] < 109), 2] > 9.9), (rec, c)


@test
def sparse_line_gets_points_inside_the_bridge_and_write_roundtrip():
    import json
    import os
    import tempfile
    # The cut has its own two vertices: a dip of 3.2 m spread over the 97 m to the next vertex
    # would be a 30:1 slope, which is terrain rather than a graded bank, and CUT_SIDE_SLOPE_MAX
    # reads it as the broad sag it is. No line reaches this function that way in any case -
    # crest_line densifies to max(MIN_STEP_M, cell_m) - but the line is still sparse here, with
    # 90 m and 96 m between its vertices away from the cut.
    sparse = np.array([[0.0, 50.0, 10.0], [90.0, 50.0, 10.0], [97.0, 50.0, 6.8],
                       [104.0, 50.0, 10.0], [200.0, 50.0, 10.0]])
    out, rec = bls.bridge_culvert_cuts([("road", sparse)], [_culvert(97.0)])
    c = dict(out)["road"]
    assert len(rec) == 1 and len(c) > 3, (rec, c)
    assert np.all(c[(c[:, 0] > 92) & (c[:, 0] < 102), 2] > 9.5), c
    d = tempfile.mkdtemp()
    p = bls.write(os.path.join(d, "run.breakline"), out, 0.0, 0.0)
    got = json.load(open(p))["features"][0]["geometry"]["coordinates"]
    assert len(got) == len(c)


@test
def a_road_graded_away_past_a_culvert_is_not_taken_for_the_cut():
    """A line clipped by the model domain a little past a culvert, grading away from it, is a
    real road end, not the inside of the cut. Before CUT_SLOPE_MIN the end was reclassified
    from elevation alone whenever it sat more than dip_min_m below the crown on the other
    side, and the whole span was then laid level at that higher crown: on this profile the
    genuine road at x=106 was lifted 100.0 -> 101.0 and the record claimed crowns
    [101.0, 101.0], hiding the real east crest."""
    xs = np.arange(0.0, 126.0 + 1e-9, 0.5)
    z = np.where(xs <= 100.0, 101.0, 100.0 + 0.003 * (xs - 106.0))
    z = np.where(np.abs(xs - 80.0) < 1.0,          # a top to stop the west walk short of x=0
                 101.0 - 0.1 * (1.0 - np.abs(xs - 80.0)), z)
    d = np.abs(xs - 100.0)                          # the bare-earth channel through the fill
    z = np.where(d < 6.0, np.minimum(z, 97.0 + (z - 97.0) * d / 6.0), z)
    road = np.column_stack([xs, np.full(len(xs), 50.0), z])

    out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(100.0)])
    c = dict(out)["road"]
    assert len(rec) == 1, rec
    assert not rec[0]["end_of_line"], "the end is a road crown, not the inside of the cut"
    # the crest is carried crown to crown, so the east crown is the real road end (100.06),
    # not the west crown repeated: before the fix both read 101.0 and the span went level
    assert abs(min(rec[0]["crown_m"]) - 100.06) < 1e-6, rec[0]["crown_m"]
    assert abs(_at(c, 126.0) - 100.06) < 1e-6, \
        ("the clipped end itself is left as sampled", _at(c, 126.0))
    assert _at(c, 106.0) < 100.7, \
        ("the genuine road past the cut is not lifted to the west crown", _at(c, 106.0))
    assert _at(c, 100.0) > 100.5, ("the cut itself is still bridged", _at(c, 100.0))
    assert np.allclose(c[c[:, 0] <= 94.0, 2], road[road[:, 0] <= 94.0, 2]), \
        "the road west of the cut is unchanged"


@test
def the_shoulders_of_a_cut_in_a_graded_road_are_the_crowns():
    """A cut in a road of constant grade has its shoulders exactly on the line of that road, so
    the hull edge over the dip has to run from one shoulder to the other and no further. Were a
    crest level with the chord it would be dropped under taken off the hull, the whole graded
    road would come off with it and the edge would run between the ends of the crown window
    instead, laying crest over tens of metres of road that is not in the cut. _upper_hull keeps
    such a crest, and HULL_EPS_M of slack keeps it whichever way the arithmetic rounds."""
    for grade in (0.005, 0.01, 0.02, 0.03, 0.05):
        at300 = 10.0 + grade * 300.0
        road = _road(x1=600.0, grade=grade, cuts=[(300.0, 6.0, at300 - 1.5)])
        out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(300.0)])
        assert len(rec) == 1, (grade, rec)
        assert abs(rec[0]["length_m"] - 12.0) < 1e-6, \
            ("the crowns are the shoulders of the cut, not the ends of the window", grade, rec)
        assert abs(rec[0]["crown_m"][0] - (at300 - grade * 6.0)) < 1e-3 \
            and abs(rec[0]["crown_m"][1] - (at300 + grade * 6.0)) < 1e-3, (grade, rec)
        c = dict(out)["road"]
        off = np.abs(c[:, 2] - (10.0 + grade * c[:, 0]))
        far = (c[:, 0] < 293.0) | (c[:, 0] > 307.0)
        assert off[far].max() < 1e-6, \
            ("the graded road outside the cut is untouched", grade, off[far].max())


@test
def the_crown_window_grows_with_the_depth_it_finds():
    """The hull would span whatever window it is given, so the window is what separates a cut
    from a valley: it starts at the reach and grows with the depth found, a cut's shoulder lying
    no further out than CUT_SIDE_SLOPE_MAX times its depth. Checked on _crowns directly, with the
    window passed in, so the growth rule itself is what is pinned: a 12 m fill at 4:1 has its
    shoulder 48 m out and the reach alone stops on the bank, 4.5 m down."""
    s = np.arange(0.0, 600.0 + 1e-9, bls._CUT_STEP_M)
    d = np.abs(s - 300.0)
    z = np.where(d < 48.0, np.minimum(100.0, 88.0 + d / 4.0), 100.0)
    k = int(np.argmin(z))

    li, ri, _, _ = bls._crowns(z, s, k, 30.0)
    assert z[li] < 96.0 and z[ri] < 96.0, \
        ("the reach alone leaves both crowns on the side slope", z[li], z[ri])
    depth = min(z[li], z[ri]) - z[k]
    assert bls.CUT_SIDE_SLOPE_MAX * depth > 48.0, \
        ("the depth found grows the window past the shoulder", depth)

    li, ri, _, _ = bls._crowns(z, s, k, bls.CUT_SIDE_SLOPE_MAX * depth)
    assert abs(z[li] - 100.0) < 1e-9 and abs(z[ri] - 100.0) < 1e-9, \
        ("the grown window reaches the road itself", z[li], z[ri])


@test
def a_cut_whose_side_slope_outruns_the_reach_still_reaches_the_crown():
    """A culvert under a tall fill. 12 m of fill with 4:1 graded side slopes puts the shoulder
    48 m from the channel bottom, well past the 30 m reach, and the crest is still climbing
    there. Stopping at the reach takes a crown 4.5 m down the side slope and leaves the face
    that far open: the leak this whole function exists to close, and a worse error than the
    over-raise it guards against. The walk goes on past the reach while the crest still climbs
    at least SHOULDER_CUT_FRAC of the steepest it has climbed on the way out, which a cut side
    slope does and the road beyond the shoulder does not."""
    xs = np.arange(0.0, 600.0 + 1e-9, 0.5)
    z = np.full(len(xs), 100.0)
    d = np.abs(xs - 300.0)
    z = np.where(d < 48.0, np.minimum(z, 88.0 + d / 4.0), z)     # 12 m deep, 4:1 side slopes
    road = np.column_stack([xs, np.full(len(xs), 50.0), z])

    out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(300.0)])
    c = dict(out)["road"]
    assert len(rec) == 1, rec
    assert abs(min(rec[0]["crown_m"]) - 100.0) < 1e-6, \
        ("the crowns are the road itself, not a point part way up the side slope",
         rec[0]["crown_m"])
    assert rec[0]["length_m"] > 90.0, ("the span covers the whole cut", rec[0]["length_m"])
    assert _at(c, 300.0) > 99.99, ("the face is closed to the road crown", _at(c, 300.0))
    assert np.allclose(c[np.abs(c[:, 0] - 300.0) > 49.0, 2], 100.0), \
        "the road beyond the cut is unchanged"


@test
def a_road_that_climbs_away_either_side_is_not_carried_to_the_hilltops():
    """A culvert in the floor of a graded valley crossing: the road climbs away from it at 2%
    both ways, so nothing on the way out falls and the shoulder walk finds no top. Past its
    reach the walk went on because a 2% road grade cleared SPARSE_SLOPE, so both crowns ran to
    the ends of the line and the chord between them laid 800 m of genuine road up to 8.9 m
    high: a whole valley sealed, in a model that keeps the lowest crest on a face. SPARSE_SLOPE
    is there for a sparse line's interpolated side slope, where the chord is the ground that is
    already there, so past the reach the walk now also needs a segment longer than the reach."""
    xs = np.arange(0.0, 800.0 + 1e-9, 0.5)
    z = 300.0 + 0.02 * np.abs(xs - 400.0)               # the valley sides, 2% either way
    d = np.abs(xs - 400.0)                              # the bare-earth channel through the fill
    z = np.where(d < 6.0, np.minimum(z, 299.1 + (z - 299.1) * d / 6.0), z)
    road = np.column_stack([xs, np.full(len(xs), 50.0), z])
    ground = lambda x: float(np.interp(x, road[:, 0], road[:, 2]))   # noqa: E731

    out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(400.0)])
    c = dict(out)["road"]
    assert len(rec) == 1, rec
    assert rec[0]["length_m"] <= 61.0, \
        ("the span stays inside the shoulder reach either side", rec[0]["length_m"])
    assert _at(c, 400.0) > 300.5, ("the cut itself is still bridged", _at(c, 400.0))
    worst = max(_at(c, x) - ground(x) for x in np.arange(0.0, 800.1, 10.0)
                if abs(x - 400.0) > 8.0)
    assert worst < 0.5, ("genuine road outside the cut is barely raised (8.9 m before)", worst)
    for x in (100.0, 300.0, 600.0):
        assert abs(_at(c, x) - ground(x)) < 1e-6, \
            ("the road away from the cut is left as sampled", x, _at(c, x), ground(x))


@test
def two_culverts_either_side_of_one_crown_are_both_bridged():
    """Two cuts that meet at a single shared crown only touch: the second was skipped because
    the already-bridged test compared the spans with <=, so its face kept the full dip."""
    road = _road(x1=240.0, cuts=[(100.0, 20.0, 7.0), (140.0, 20.0, 7.0)])
    out, rec = bls.bridge_culvert_cuts(
        [("road", road)], [_culvert(100.0, name="cv_w"), _culvert(140.0, name="cv_e")])
    c = dict(out)["road"]
    assert len(rec) == 2, ("both culverts are bridged", [r["culvert"] for r in rec])
    assert {r["culvert"] for r in rec} == {"cv_w", "cv_e"}, rec
    for x in (100.0, 140.0):
        assert _at(c, x) > 9.9, ("both cuts are raised to the crown", x, _at(c, x))
    assert abs(_at(c, 120.0) - 10.0) < 1e-6, "the shared crown is unchanged"
    assert np.all(np.diff(c[:, 0]) >= -1e-9), "points stay in order along the line"
