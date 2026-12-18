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
    # a dip of 0.4 ft (0.12 m) is under the minimum; 0.6 ft (0.18 m) is bridged. Both are given
    # a channel's width - 1.5 m either side of the bottom - because dip_min_m is a depth gate and
    # the shoulders are found by grade: 0.18 m spread over 6 m would be a 3 % bank, which is a
    # road's grade, and no real crossing looks like that (see the real-profile test below).
    small = _road(cuts=[(100.0, 1.5, 10.0 - 0.4 * FT)])
    assert bls.bridge_culvert_cuts([("road", small)], [_culvert(100.0)])[1] == []
    mid = _road(cuts=[(100.0, 1.5, 10.0 - 0.6 * FT)])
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
    # would be a 30:1 slope, which is terrain rather than a graded bank, and lies outside the
    # reach in any case. No line reaches this function that way - crest_line densifies to
    # max(MIN_STEP_M, cell_m) - but the line is still sparse here, with 90 m and 96 m between
    # its vertices away from the cut.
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
def a_repeated_vertex_does_not_stall_the_hull():
    """Joining two road centrelines at their shared endpoint leaves that vertex twice, and those
    joins sit at feature splits - stream crossings among them. densify re-emits a zero-length
    segment as one point and _resample gives it an identical station, so the duplicate reaches
    the hull. Keeping both froze a zero-length step into the chain that no later comparison could
    pop back past, because a pop test across it has nothing to divide by: the chain stalled there
    and came back concave. A duplicate at the channel bottom left that bottom on the chain, so no
    edge spanned it and the crossing was abandoned outright - crest 6.800 m against a 10.000 m
    crown, the face 3.2 m open and no record and no log line to say so - and one half way down
    the bank took a crown of 8.400 m, leaving the channel 1.6 m low."""
    xs = np.arange(0.0, 200.0 + 1e-9, 0.5)
    base = _road(cuts=[(100.0, 6.0, 6.8)])
    for where in (100.0, 97.0, 80.0):                 # the bottom, the bank, the road
        i = int(np.argmin(np.abs(xs - where)))
        road = np.insert(base, i, base[i], axis=0)
        out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(100.0)])
        c = dict(out)["road"]
        assert len(rec) == 1, (where, rec)
        assert abs(min(rec[0]["crown_m"]) - 10.0) < 1e-6, \
            ("both crowns are the road, not a point on the bank", where, rec[0]["crown_m"])
        assert _at(c, 100.0) > 9.99, ("the face is closed", where, _at(c, 100.0))

    # and the chain itself stays convex across a repeated station
    s = np.array([0.0, 1.0, 2.0, 2.0, 3.0, 4.0, 5.0])
    z = np.array([10.0, 8.0, 6.0, 6.0, 7.0, 9.0, 10.0])
    h = bls._upper_hull(s, z, 0, len(s) - 1)
    assert len(set(s[i] for i in h)) == len(h), ("a station appears twice on the hull", h)
    sl = [(z[b] - z[a]) / (s[b] - s[a]) for a, b in zip(h[:-1], h[1:])]
    assert all(x >= y - 1e-12 for x, y in zip(sl[:-1], sl[1:])), ("the chain is concave", h, sl)

    # two vertices can share a station and not a height, where the lines joined there were
    # sampled against different cells. The crest at that station is the higher of the two, so
    # that is the one the hull keeps: taking the lower would put the chain, and a crown with it,
    # below the crest that is really there.
    # a bank flattening onto a road, so every station on it is a vertex of the hull
    s = np.array([0.0, 1.0, 2.0, 2.0, 3.0, 4.0])
    for lo_first in (True, False):
        z = np.array([0.0, 5.0, 7.0, 7.5, 8.0, 8.2]) if lo_first else \
            np.array([0.0, 5.0, 7.5, 7.0, 8.0, 8.2])
        h = bls._upper_hull(s, z, 0, len(s) - 1)
        on = [i for i in h if s[i] == 2.0]
        assert len(on) == 1, ("the repeated station is on the hull exactly once", lo_first, h)
        assert abs(z[on[0]] - 7.5) < 1e-12, \
            ("the hull keeps the higher crest at a repeated station", lo_first, h, z[on[0]])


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
    # the east crown is the shoulder of the cut at x=106, so the clipped end 20 m further on is
    # never reached and never has to be told from the inside of the cut. Before the crowns were
    # the shoulders, the search ran to that end and both crowns read 101.0, laying the span level
    assert abs(min(rec[0]["crown_m"]) - 100.0) < 1e-6, rec[0]["crown_m"]
    assert abs(_at(c, 126.0) - 100.06) < 1e-6, \
        ("the clipped end itself is left as sampled", _at(c, 126.0))
    assert _at(c, 106.0) < 100.7, \
        ("the genuine road past the cut is not lifted to the west crown", _at(c, 106.0))
    # crown to crown, so the bottom midway between them takes (101.0 + 100.0) / 2
    assert abs(_at(c, 100.0) - 100.5) < 0.02, ("the cut itself is still bridged", _at(c, 100.0))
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
        # within half a metre: at a 5 % road grade the shoulder test is at CUT_SLOPE_MIN itself,
        # so the walk can take one hull edge more before the grade reads as a road's
        assert abs(rec[0]["length_m"] - 12.0) <= 0.5 + 1e-6, \
            ("the crowns are the shoulders of the cut, not the ends of the window", grade, rec)
        assert abs(rec[0]["crown_m"][0] - (at300 - grade * 6.0)) < 0.03 \
            and abs(rec[0]["crown_m"][1] - (at300 + grade * 6.0)) < 0.03, (grade, rec)
        c = dict(out)["road"]
        off = np.abs(c[:, 2] - (10.0 + grade * c[:, 0]))
        far = (c[:, 0] < 293.0) | (c[:, 0] > 307.0)
        assert off[far].max() < 1e-6, \
            ("the graded road outside the cut is untouched", grade, off[far].max())


@test
def a_line_clipped_on_the_floor_of_the_channel_is_still_bridged():
    """The model domain can clip a breakline at the channel bottom itself, so the dip bottom is
    the first or last sample of the line. No hull edge can span an end of the line, so _crowns
    has no pair to return and the crossing was abandoned outright, leaving the face open at the
    ditch floor - the very leak this function exists to close. The end now stands in for the
    crown on its side and the end-of-line test carries the crest level from the far crown, as it
    already did for a line clipped part way up the bank."""
    for where in ("start", "end"):
        if where == "start":                       # 2:1 bank up out of a 6 m cut, clipped at the floor
            xs = np.arange(100.0, 200.0 + 1e-9, 0.5)
            z = np.where(xs < 112.0, 94.0 + (xs - 100.0) * 0.5, 100.0)
            cx, far = 100.0, 160.0
        else:
            xs = np.arange(0.0, 100.0 + 1e-9, 0.5)
            z = np.where(xs > 88.0, 94.0 + (100.0 - xs) * 0.5, 100.0)
            cx, far = 100.0, 40.0
        road = np.column_stack([xs, np.full(len(xs), 50.0), z])
        out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(cx)])
        c = dict(out)["road"]
        assert len(rec) == 1, (where, rec)
        assert rec[0]["end_of_line"], ("the clipped end is inside the cut", where, rec)
        assert _at(c, cx) > 99.9, \
            ("the face at the clipped end is closed to the far crown", where, _at(c, cx))
        assert abs(_at(c, far) - 100.0) < 1e-6, \
            ("the road away from the cut is unchanged", where, _at(c, far))


@test
def a_clipped_bottom_takes_the_bank_top_and_not_the_highest_crest_near_it():
    """The crown for a line clipped on the channel floor is the top of the bank out of it, found
    by following the hull out and stopping where the crest beyond a vertex runs on at a road's
    grade rather than a bank's. Taking the highest crest within the reach instead ran past the
    shoulder to whatever stood higher - a dam crest, a rail grade, or just a road grading away -
    and, because a clipped bottom always reads as inside the cut, laid the span level at that:
    genuine road raised into a wall, and any un-culverted low between it and the shoulder sealed
    along with it, against this module's rule that a low with no culvert is the road."""
    xs = np.arange(0.0, 60.0 + 1e-9, 0.5)
    bank = 94.0 + xs * 0.5                                  # 2:1 up out of a 6 m cut to x=12
    flat = np.where(xs < 12.0, bank, 100.0)

    # a road that runs level a few metres and then climbs steeply to a crest beyond
    z = np.where(xs < 20.0, flat, np.where(xs < 28.0, 100.0 + (xs - 20.0) * 0.75, 106.0))
    out, rec = bls.bridge_culvert_cuts([("road", np.column_stack(
        [xs, np.full(len(xs), 50.0), z]))], [_culvert(0.0)])
    c = dict(out)["road"]
    assert len(rec) == 1 and abs(rec[0]["length_m"] - 12.0) < 1e-6, rec
    assert abs(_at(c, 16.0) - 100.0) < 1e-6, \
        ("the level road short of the crest is not raised to it", _at(c, 16.0))

    # a road simply graded away at 2 %, and the same with an un-culverted swale 10 m past it
    graded = np.where(xs < 12.0, bank, 100.0 + 0.02 * (xs - 12.0))
    d = np.abs(xs - 22.0)
    swale = np.where(d < 4.0, np.minimum(graded, 98.5 + (graded - 98.5) * d / 4.0), graded)
    for tag, z in (("graded away", graded), ("with an un-culverted swale", swale)):
        out, rec = bls.bridge_culvert_cuts([("road", np.column_stack(
            [xs, np.full(len(xs), 50.0), z]))], [_culvert(0.0)])
        c = dict(out)["road"]
        assert len(rec) == 1 and abs(rec[0]["length_m"] - 12.0) < 1e-6, (tag, rec)
        assert _at(c, 0.0) > 99.99, ("the face is still closed", tag, _at(c, 0.0))
        beyond = c[:, 0] > 13.0
        assert np.allclose(c[beyond, 2], np.interp(c[beyond, 0], xs, z)), \
            ("nothing past the bank top is touched", tag)

    # a compound bank out of the clipped bottom still reaches its true shoulder
    z = np.where(xs < 8.0, 94.0 + xs * 0.5,
                 np.where(xs < 26.0, 98.0 + (xs - 8.0) / 6.0, 101.0))
    out, rec = bls.bridge_culvert_cuts([("road", np.column_stack(
        [xs, np.full(len(xs), 50.0), z]))], [_culvert(0.0)])
    assert len(rec) == 1 and min(rec[0]["crown_m"]) > 100.8, \
        ("the 6:1 upper bank is followed to the road, not stopped at the 2:1 break", rec)


@test
def a_cut_in_a_sag_is_over_raised_by_no_more_than_the_reach_allows():
    """A sag is concave the whole way, so the hull spans whatever window it is given and the
    window is the only thing bounding the raise. A window taken from the crest feeds back on the
    sag's own rise - the crowns found on a valley side are higher the further out they are, which
    grows the window, which pushes them further out - and a 5 % valley with a 5 m cut was laid
    14.3 m high over 372 m of genuine road, the valley bug in a milder form. The window is the
    culvert's reach, so a sag is over-raised by at most the reach times the road's grade."""
    for grade in (0.01, 0.02, 0.03, 0.05):
        for depth in (1.0, 2.0, 3.0, 5.0):
            xs = np.arange(0.0, 1200.0 + 1e-9, 0.5)
            z = 300.0 + grade * np.abs(xs - 600.0)
            d = np.abs(xs - 600.0)
            hw = depth * 4.0                                       # 4:1 cut banks
            z = np.where(d < hw, np.minimum(z, 300.0 - depth + depth * d / hw), z)
            road = np.column_stack([xs, np.full(len(xs), 50.0), z])
            out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(600.0)])
            c = dict(out)["road"]
            assert len(rec) == 1, (grade, depth, rec)
            reach = max(bls.CULVERT_SEARCH_MIN_M, bls.CULVERT_SEARCH_WIDTHS * 3.4 * 2)
            assert rec[0]["length_m"] <= 2.0 * reach + 1e-6, \
                ("the span is the culvert's window, not the valley's", grade, depth, rec)
            lift = np.interp(xs, c[:, 0], c[:, 2]) - z
            # filling the cut is the point; what must stay bounded is the rest of the valley
            outside = d > hw + 1.0
            assert lift[outside].max() <= reach * grade + 0.02, \
                ("genuine valley road is raised no more than the reach allows",
                 grade, depth, lift[outside].max(), reach * grade)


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
    # filled to its own shoulders, 6 m either side, where the valley stands at 300.12 - not to
    # the crest at the reach, which over-filled the cut by half a metre
    assert abs(_at(c, 400.0) - 300.12) < 0.02, ("the cut itself is still bridged", _at(c, 400.0))
    assert rec[0]["length_m"] <= 13.0, ("the span is the cut, not the reach", rec[0]["length_m"])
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


# Three real crests sampled from the 1 m 3DEP bare-earth DEM across Cass County ND, at road /
# stream crossings around Swan Buffalo Detention Dam 12 (ND00199, 46.98337 -97.39113). Each is
# 1 m spacing, +/- 40 m about the crossing, metres. They are what a real culvert cut looks
# like: a narrow steep notch sitting inside a far broader, far gentler sag that is the road
# itself. The notch banks run about 0.5 to 0.9; the road beside them runs 0.003 to 0.012. Those
# two orders of magnitude are what CUT_SLOPE_MIN separates, and synthetic V-shaped dips alone
# never showed it - four designs passed a synthetic suite and still mistook the sag for the cut.

# p01  Co Rd 32  crossing at station 149.8 of 299.7 m
P01 = (
    314.95, 314.95, 314.96, 314.94, 314.92, 314.91, 314.91, 314.90,
    314.89, 314.88, 314.89, 314.87, 314.86, 314.86, 314.85, 314.83,
    314.82, 314.81, 314.81, 314.79, 314.79, 314.77, 314.77, 314.78,
    314.76, 314.75, 314.75, 314.75, 314.73, 314.74, 314.72, 314.72,
    314.72, 314.72, 314.70, 314.71, 314.72, 314.70, 314.70, 314.71,
    314.70, 314.68, 314.70, 314.30, 313.43, 312.86, 312.76, 312.80,
    312.83, 313.48, 314.40, 314.68, 314.69, 314.70, 314.70, 314.70,
    314.70, 314.72, 314.72, 314.72, 314.72, 314.72, 314.73, 314.73,
    314.74, 314.74, 314.74, 314.75, 314.77, 314.78, 314.78, 314.79,
    314.80, 314.80, 314.82, 314.82, 314.84, 314.85, 314.87, 314.88,
    314.90,
)

# p04  30th St SE  crossing at station 149.7 of 299.3 m
P04 = (
    312.45, 312.43, 312.41, 312.37, 312.34, 312.33, 312.30, 312.28,
    312.26, 312.23, 312.20, 312.18, 312.16, 312.15, 312.14, 312.13,
    312.12, 312.10, 312.09, 312.09, 312.09, 312.09, 312.09, 312.08,
    312.08, 312.09, 312.08, 312.07, 312.07, 312.07, 312.07, 312.07,
    311.86, 311.07, 310.24, 309.97, 309.95, 309.93, 309.92, 309.93,
    309.91, 309.87, 309.83, 309.79, 309.74, 309.69, 309.85, 310.53,
    311.24, 311.72, 311.69, 311.67, 311.64, 311.61, 311.58, 311.56,
    311.53, 311.50, 311.48, 311.46, 311.44, 311.41, 311.38, 311.37,
    311.35, 311.32, 311.31, 311.30, 311.28, 311.28, 311.27, 311.23,
    311.21, 311.19, 311.18, 311.18, 311.17, 311.15, 311.14, 311.12,
    311.12,
)

# p05  147th Ave SE  crossing at station 149.8 of 299.7 m
P05 = (
    325.54, 325.53, 325.50, 325.49, 325.49, 325.48, 325.46, 325.45,
    325.44, 325.44, 325.43, 325.42, 325.41, 325.40, 325.40, 325.40,
    325.39, 325.39, 325.38, 325.37, 325.36, 325.36, 325.35, 325.35,
    325.35, 325.33, 325.34, 325.33, 325.33, 325.33, 325.33, 325.33,
    325.34, 325.33, 325.33, 325.33, 325.34, 325.35, 325.35, 325.35,
    325.34, 325.34, 325.34, 325.35, 325.36, 325.36, 325.36, 325.37,
    325.37, 325.38, 325.39, 325.41, 325.43, 325.43, 325.43, 325.45,
    325.46, 325.46, 325.47, 325.49, 325.51, 325.52, 325.53, 325.54,
    325.57, 325.58, 325.59, 325.59, 325.61, 325.63, 325.65, 325.67,
    325.69, 325.70, 325.71, 325.74, 325.75, 325.76, 325.78, 325.80,
    325.82,
)


def _profile(z, y=50.0):
    """A crest line from a 1 m real-DEM profile; the crossing is at its middle, x = 40."""
    xs = np.arange(0.0, float(len(z)) - 0.5, 1.0)
    return np.column_stack([xs, np.full(len(xs), y), np.asarray(z, float)])


@test
def a_real_culvert_notch_is_bridged_to_the_road_either_side():
    """p01 Co Rd 32: a 1.95 m notch about 8 m wide, in a road that drifts 0.25 m over 40 m.
    p04 30th St SE: a 2.4 m cut with a 13 m floor, the road 0.35 m lower on the east."""
    for pid, z, wide in (("p01", P01, 20.0), ("p04", P04, 25.0)):
        road = _profile(z)
        out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(40.0)])
        c = dict(out)["road"]
        assert len(rec) == 1, (pid, "the notch is bridged", rec)
        assert rec[0]["length_m"] <= wide, \
            (pid, "the span is the notch, not the sag", rec[0]["length_m"])
        # the floor is carried up to the road either side of it, and no higher: the shoulders
        # are the road, so the chord between them cannot stand above it
        lo = min(_at(c, 40.0 - 30.0), _at(c, 40.0 + 30.0))
        assert rec[0]["lowest_after_m"] > lo - 0.25, \
            (pid, "the cut is closed to the road", rec[0]["lowest_after_m"], lo)
        # the shoulders are the road itself, so the chord between them cannot stand above it
        top = max(_at(c, x) for x in np.arange(0.0, 80.1, 0.5))
        assert top <= max(z) + 0.01, (pid, "nothing stands above the road crest", top, max(z))
        for x in (5.0, 75.0):
            assert abs(_at(c, x) - np.interp(x, road[:, 0], road[:, 2])) < 1e-6, \
                (pid, "the road away from the notch is left as sampled", x)


@test
def a_real_road_with_no_notch_is_not_bridged():
    """p05 147th Ave SE crosses a mapped stream with no culvert cut in the DEM at all: 0.21 m
    of fall over 25 m and back. Three earlier designs raised 58 m of it by a fifth of a metre."""
    road = _profile(P05)
    out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(40.0)])
    assert rec == [], ("a road with no cut is left alone", rec)
    assert np.array_equal(dict(out)["road"], road), "the crest is untouched"


@test
def a_cut_wider_than_the_culverts_reach_is_followed_only_that_far():
    """A road on a 12 m fill with 4:1 side slopes has its shoulders 48 m out, past the 30 m
    reach of a 3.4 m twin culvert. The walk then runs out part way up a bank that is still
    climbing, and the cut is bridged to there and no further, leaving the rest of that face
    open. That is the safe direction - Boann keeps the lowest crest on a face, so a face left
    low passes water the real road would hold, where over-raising would dam water that flows -
    and CULVERT_SEARCH_MIN_M is what to raise if a real crossing needs more."""
    xs = np.arange(0.0, 600.0 + 1e-9, 0.5)
    d = np.abs(xs - 300.0)
    z = np.where(d < 48.0, np.minimum(100.0, 88.0 + d / 4.0), 100.0)
    road = np.column_stack([xs, np.full(len(xs), 50.0), z])
    out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(300.0)])
    c = dict(out)["road"]
    assert len(rec) == 1, ("the cut is still bridged", rec)
    reach = max(bls.CULVERT_SEARCH_MIN_M, bls.CULVERT_SEARCH_WIDTHS * 3.4 * 2)
    assert rec[0]["length_m"] <= 2.0 * reach + 1.0, \
        ("the span is held to the reach either side", rec[0]["length_m"], reach)
    # the floor is lifted, but only to the bank at the reach: well short of the road crown
    assert _at(c, 300.0) > 93.0, ("the cut is raised", _at(c, 300.0))
    assert _at(c, 300.0) < 99.0, \
        ("and not to the crown, which is 48 m away", _at(c, 300.0))
    worst = max(_at(c, x) - np.interp(x, xs, z) for x in np.arange(0.0, 600.1, 2.0)
                if abs(x - 300.0) > reach)
    assert worst < 1e-6, ("no crest outside the reach is raised at all", worst)


@test
def a_wide_bridge_opening_is_kept_open_across_its_whole_width():
    """An inventory bridge is a point with the half span of its opening, not a line. Keeping only
    the centre left the opening 5 m wide (BRIDGE_CLEAR_M), so a cut inside a wide deck but further
    than that from the centre read as unbridged and the crest was carried over the bridge."""
    road = _road(cuts=[(100.0, 6.0, 6.8)])
    half = 20.0
    for dx, carried in ((0.0, False), (12.0, False), (half + bls.BRIDGE_CLEAR_M + 8.0, True)):
        out, rec = bls.bridge_culvert_cuts(
            [("road", road)], [_culvert(100.0)], [(100.0 + dx, 50.0, half)])
        c = dict(out)["road"]
        if carried:
            assert len(rec) == 1 and _at(c, 100.0) > 9.9, \
                ("a bridge well clear of the cut does not keep it open", dx, rec)
        else:
            assert rec == [], ("the cut sits in the bridge opening", dx, rec)
            assert np.array_equal(c, road), ("and the crest is untouched", dx)
    # a bridge given as a line still uses its two ends, with no radius
    out, rec = bls.bridge_culvert_cuts(
        [("road", road)], [_culvert(100.0)], [(100.0, 30.0, 100.0, 70.0)])
    assert rec == [], ("a bridge line across the cut keeps it open", rec)
    # a half span of nan or a negative one is ignored, not propagated into the clearance
    for bad in (float("nan"), -50.0):
        out, rec = bls.bridge_culvert_cuts(
            [("road", road)], [_culvert(100.0)], [(100.0 + 40.0, 50.0, bad)])
        assert len(rec) == 1, ("a bad half span falls back to the point", bad, rec)


@test
def two_copies_of_one_vertex_keep_the_lower_crest():
    """Joining two centrelines repeats their shared vertex, and crest_line takes each copy's
    sampling swath from its own neighbours, so the copies can carry different crests. Both take
    the lower - the one Boann keeps on that face - where before the pair took whichever came
    second and the lower crest at that point was lost."""
    c = np.array([[0.0, 0.0, 10.0], [10.0, 0.0, 9.0], [10.0, 0.0, 9.4], [20.0, 0.0, 10.0]])
    p, s = bls._resample(c, 0.25)
    rep = np.nonzero(np.diff(s) <= 0.0)[0]
    assert len(rep) == 1 and abs(s[rep[0]] - 10.0) < 1e-9, ("the station repeats", s[rep])
    assert abs(p[rep[0], 2] - 9.0) < 1e-9 and abs(p[rep[0] + 1, 2] - 9.0) < 1e-9, \
        ("both copies take the lower crest", p[rep[0]:rep[0] + 2, 2])
    # and the crest written back to the original vertices is that lower one, not the later
    assert abs(float(np.interp(bls._stations(c), s, p[:, 2])[1]) - 9.0) < 1e-9
    # three coincident copies collapse to the lowest of the three
    c3 = np.array([[0.0, 0.0, 10.0], [10.0, 0.0, 9.4], [10.0, 0.0, 9.0],
                   [10.0, 0.0, 9.2], [20.0, 0.0, 10.0]])
    p3, s3 = bls._resample(c3, 0.25)
    at10 = p3[np.abs(s3 - 10.0) < 1e-9, 2]
    assert len(at10) == 3 and np.allclose(at10, 9.0), ("the lowest of the three", at10)
