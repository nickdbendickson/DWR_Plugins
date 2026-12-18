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
def a_repeated_vertex_does_not_derail_the_crown_search():
    """Joining two road centrelines at their shared endpoint leaves that vertex twice, and those
    joins sit at feature splits - stream crossings among them. densify re-emits a zero-length
    segment as one point and _resample gives it an identical station, so the duplicate reaches the
    crown search. A zero-length step has no grade to measure, and taking one as a bank once left
    the dip bottom uncrossable: crest 6.800 m against a 10.000 m crown, the face 3.2 m open and no
    record and no log line to say so, and a duplicate half way down the bank took a crown of
    8.400 m, leaving the channel 1.6 m low."""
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
        assert np.all(np.diff(c[:, 0]) >= -1e-9), ("points stay in order", where)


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
    the walk out of the dip has to stop at one shoulder and the walk the other way at the other,
    and neither may run on along the road. Running on would lay crest over tens of metres of road
    that is not in the cut, and on a road that keeps climbing it would lay it well above the
    road's own surface."""
    for grade in (0.005, 0.01, 0.02, 0.03, 0.05):
        at300 = 10.0 + grade * 300.0
        road = _road(x1=600.0, grade=grade, cuts=[(300.0, 6.0, at300 - 1.5)])
        out, rec = bls.bridge_culvert_cuts([("road", road)], [_culvert(300.0)])
        assert len(rec) == 1, (grade, rec)
        # Within half a metre of the shoulders, and a quarter of that on either crown: the last
        # sample of bank before a shoulder reads as part bank and part road over the step beyond
        # it, so on a gently banked cut the walk can stop one sample short of the shoulder. That
        # leaves the crown a 4:1 sample low, which is a face left a little open - the direction to
        # be wrong in - and never a crest carried above the road.
        assert abs(rec[0]["length_m"] - 12.0) <= 0.5 + 1e-6, \
            ("the crowns are the shoulders of the cut, not the ends of the window", grade, rec)
        assert -0.07 < rec[0]["crown_m"][0] - (at300 - grade * 6.0) < 0.03 \
            and -0.07 < rec[0]["crown_m"][1] - (at300 + grade * 6.0) < 0.03, (grade, rec)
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
            # pinned at nothing, not at reach * grade: the code lifts exactly 0.000 m of road
            # outside the cut in all sixteen cases, and an allowance of reach * grade is 0.32 to
            # 1.52 m of slack that the milder form of the valley bug would hide inside
            assert lift[outside].max() <= 1e-6, \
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
def a_bridged_cut_never_lowers_the_crest_anywhere():
    """The crest is raised to the chord and never lowered to it (np.maximum). Where the chord runs
    between crowns of different heights it passes below real crest on the high side, and on a line
    the domain clips high on one bank the far crown stands below that end, so the chord runs below
    it for its whole length: writing the chord instead of the higher of the two cut 1.5 m off the
    last 4 m of such a line, which in Boann opens that face by 1.5 m. Checked on every shape in
    this module that is bridged at all, since nothing else here would notice."""
    shapes = []
    xs = np.arange(0.0, 200.0 + 1e-9, 0.5)
    shapes.append(("a plain cut", _road(cuts=[(100.0, 6.0, 6.8)]), _culvert(100.0)))
    shapes.append(("a graded road", _road(x1=600.0, grade=0.02, cuts=[(300.0, 6.0, 14.5)]),
                   _culvert(300.0)))
    # Clipped high on the west bank: the line starts part way up it, 1.5 m above the crown
    # across the culvert, so the chord that bridges the cut runs below that end for its whole
    # length. This is the shape the rule exists for.
    cx = np.arange(88.0, 200.0 + 1e-9, 0.5)
    cz = np.where(cx <= 94.0, 101.5 - (cx - 88.0) * 0.5,
                  np.where(cx <= 100.0, 98.5,
                           np.minimum(98.5 + (cx - 100.0) * 0.5, 100.0)))
    shapes.append(("clipped high on a bank",
                   np.column_stack([cx, np.full(len(cx), 50.0), cz]),
                   {"name": "cv", "up": [97.0, 30.0], "dn": [97.0, 70.0],
                    "span": 1.2, "barrels": 1}))
    for pid in ("p01", "p04"):
        z = {"p01": P01, "p04": P04}[pid]
        shapes.append((pid, _profile(z), _culvert(40.0)))
    bridged = 0
    for tag, line, cv in shapes:
        before = np.asarray(line, float)
        out, rec = bls.bridge_culvert_cuts([("road", before)], [cv])
        c = dict(out)["road"]
        bridged += 1 if rec else 0
        low = min(float(_at(c, x) - np.interp(x, before[:, 0], before[:, 2]))
                  for x in np.unique(before[:, 0]))
        assert low > -1e-6, (tag, "no crest anywhere is lowered", low)
    assert bridged >= 4, ("and most of these shapes really are bridged", bridged)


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


@test
def a_road_lower_on_one_side_keeps_its_own_shoulder():
    """The second walk at a low crown is held to the bottom half of the cut, and this is why. A
    road that genuinely sits lower on one side of a crossing puts its shoulder below the crown
    across the culvert, and that shoulder is real: walking on from it takes whatever rises next,
    which on a county road is a field approach, a driveway berm or an old grade a few metres past
    the shoulder. Without the depth test the crown moved to the top of such a rise - the span grew
    from 19.0 m to 24.0 m and 0.50 m of genuine road past the shoulder was raised - and the cap
    cannot catch it, because the cap bounds the new crown against the FAR crown while the road
    being raised is the near one. A shoulder sits at the top of its bank: this one is three
    quarters of the way up the cut, where a step on the floor is an eighth."""
    xs = np.arange(-80.0, 80.0 + 1e-9, 0.5)
    cv = {"name": "cv", "up": [0.0, 30.0], "dn": [0.0, 70.0], "span": 1.2, "barrels": 1}
    for drop in (0.3, 0.5):
        for gap, slope in ((2.0, 0.5), (3.0, 0.5), (3.0, 0.25)):
            d = np.abs(xs)
            z = np.where(d <= 6.0, 98.0, np.where(d <= 10.0, 98.0 + (d - 6.0) * 0.5, 100.0))
            east = xs > 0.0
            z = np.where(east & (d > 6.0),
                         np.minimum(98.0 + (d - 6.0) * 0.5, 100.0 - drop), z)
            x0 = 10.0 + gap                     # ... and the ground rises again just past it
            z = np.where(east & (d > x0),
                         np.minimum(100.0 - drop + (d - x0) * slope, 100.0), z)
            road = np.column_stack([xs, np.full(len(xs), 50.0), z])
            out, rec = bls.bridge_culvert_cuts([("road", road)], [cv])
            c = dict(out)["road"]
            tag = (drop, gap, slope)
            assert len(rec) == 1, (tag, "the cut is bridged", rec)
            assert abs(min(rec[0]["crown_m"]) - (100.0 - drop)) < 1e-6, \
                (tag, "the lower road's own shoulder is the crown", rec[0]["crown_m"])
            assert rec[0]["length_m"] <= 19.5 + 1e-6, \
                (tag, "so the span is the cut and not the rise beyond it", rec[0]["length_m"])
            worst = max(float(_at(c, x) - np.interp(x, xs, z)) for x in xs if x > 10.5)
            assert worst < 1e-6, (tag, "and no road past that shoulder is raised", worst)

    # And the cap, the other half of the test. Here the low crown IS a step inside the cut - the
    # lip of a 0.35 m scour pool, an eighth of the way up - so the second walk runs; but the ground
    # that way climbs straight onto a 1.5 m dike with no shoulder between, and the dike stands
    # above the road across the culvert. Capping at that far crown refuses it and the lip holds, so
    # the face is left part open instead of having 1.5 m of dike laid across the crossing.
    z = np.where(np.abs(xs) <= 6.5, 98.0,
                 np.where(np.abs(xs) <= 10.5, 98.0 + (np.abs(xs) - 6.5) * 0.5, 100.0))
    z = np.where(np.abs(xs) <= 2.0, 97.65, z)                       # the pool
    z = np.where(xs < -6.5, np.minimum(98.0 + (-6.5 - xs) * 0.12, 101.5), z)   # ramp onto a dike
    for side, road in ((-1.0, np.column_stack([xs, np.full(len(xs), 50.0), z])),):
        out, rec = bls.bridge_culvert_cuts([("road", road)], [cv])
        c = dict(out)["road"]
        assert len(rec) == 1, (side, "the cut is bridged", rec)
        assert max(rec[0]["crown_m"]) <= 100.0 + 1e-6, \
            (side, "the dike is refused as a crown", rec[0]["crown_m"])
        inside = np.abs(c[:, 0]) <= 11.0
        assert float(c[inside, 2].max()) <= 100.0 + 1e-6, \
            (side, "so no crest in the cut stands above the road", float(c[inside, 2].max()))


@test
def a_step_on_the_channel_floor_is_not_taken_for_the_shoulder():
    """Outlet scour, a bed nick or a riprap apron edge puts a step on the floor of the channel.
    The crest just beyond such a step runs flat along the floor, exactly as it runs flat along the
    road beyond a real shoulder, so the step passes the shoulder test and the walk stops on the
    channel bed. What gives it away is where that crown sits: a crossing's two shoulders are the
    same road, so a crown in the bottom half of the cut stopped on a step, where a road genuinely
    lower on one side still has its shoulder near the top. Before, 0.25 m of scour on a 13 m floor
    left a 2 m face open and the record said the crossing was closed."""
    xs = np.arange(-70.0, 70.0 + 1e-9, 1.0)

    def ground(floor_hw=6.5, pool=0.0, step=0.0):
        d = np.abs(xs)
        z = np.where(d <= floor_hw, 98.0,
                     np.where(d <= floor_hw + 4.0, 98.0 + (d - floor_hw) * 0.5, 100.0))
        if pool:
            z = np.where(d <= 2.0, 98.0 - pool, z)
        if step:
            z = np.where((xs < 0.0) & (d <= floor_hw), 98.0 + step, z)
        return z

    cv = {"name": "cv", "up": [0.0, 30.0], "dn": [0.0, 70.0], "span": 1.2, "barrels": 1}
    closes = [("no step", ground())]
    closes += [("a %.2f m bed step" % q, ground(step=q)) for q in (0.15, 0.25, 0.35)]
    closes += [("%.2f m of outlet scour" % q, ground(pool=q)) for q in (0.20, 0.25, 0.35)]
    closes += [("0.35 m of scour on an 8 m floor", ground(4.0, pool=0.35))]
    for tag, z in closes:
        road = np.column_stack([xs, np.full(len(xs), 50.0), z])
        out, rec = bls.bridge_culvert_cuts([("road", road)], [cv])
        c = dict(out)["road"]
        assert len(rec) == 1, (tag, "the cut is bridged", rec)
        assert float(c[:, 2].min()) > 99.99, \
            (tag, "the face is closed to the road, not to the channel bed", float(c[:, 2].min()))
        assert min(rec[0]["crown_m"]) > 99.99, (tag, "both crowns are the road", rec[0]["crown_m"])

    # A pool deep enough to stop BOTH walks on the bed is the shape the second walk cannot help
    # with: the crowns then agree, neither is in the bottom half of a cut measured to the other,
    # and nothing marks it. What the module guarantees there is the direction: the face is left
    # part open, never raised past the road. Boann keeps the lowest crest on a face, so a face left
    # low passes water the real road would hold, where over-raising would dam water that flows.
    for tag, z in [("%.2f m of outlet scour" % q, ground(pool=q)) for q in (0.5, 0.8)]:
        road = np.column_stack([xs, np.full(len(xs), 50.0), z])
        out, rec = bls.bridge_culvert_cuts([("road", road)], [cv])
        c = dict(out)["road"]
        assert float(c[:, 2].min()) >= float(np.min(z)) - 1e-9, \
            (tag, "the crest is never lowered", float(c[:, 2].min()))
        assert float(c[:, 2].max()) <= 100.0 + 1e-9, \
            (tag, "and never carried above the road", float(c[:, 2].max()))

    for tag, z in closes:
        road = np.column_stack([xs, np.full(len(xs), 50.0), z])
        c = dict(bls.bridge_culvert_cuts([("road", road)], [cv])[0])["road"]
        worst = max(_at(c, x) - np.interp(x, xs, z) for x in xs if abs(x) > 11.0)
        assert worst < 1e-6, (tag, "and no road outside the cut is raised", worst)


@test
def a_line_clipped_along_the_channel_floor_is_still_bridged():
    """The end stands in for a missing crown wherever the window runs to it, not only where the
    dip bottom is itself that end. One sample of fall along the floor moves the bottom off the
    end, and the crossing was then abandoned outright: on the real 30th St SE crest, clipped
    anywhere along its 13 m floor but exactly at the thalweg, 1.43 m of face was left open."""
    road = _profile(P04)
    thalweg = float(road[:, 2].min())
    for x0 in (32.0, 35.0, 36.0, 38.0, 40.0, 42.0, 44.0, 45.0, 46.0):
        clipped = road[road[:, 0] >= x0]
        out, rec = bls.bridge_culvert_cuts([("road", clipped)], [_culvert(40.0)])
        c = dict(out)["road"]
        assert len(rec) == 1, (x0, "the clipped crossing is still bridged", rec)
        assert rec[0]["end_of_line"], (x0, "and read as ending inside the cut", rec)
        # the crown across the culvert stands in for both sides, so the face closes to it
        crown = float(min(rec[0]["crown_m"]))
        assert abs(rec[0]["lowest_after_m"] - crown) < 1e-6, \
            (x0, "the face is closed to that crown", rec[0]["lowest_after_m"], crown)
        assert crown > thalweg + 1.3, \
            (x0, "which is the road, 1.4 m above the thalweg, not the channel floor", crown)
        assert rec[0]["lowest_before_m"] < thalweg + 0.2, \
            (x0, "and it really was down on the floor before", rec[0]["lowest_before_m"])
        assert _at(c, 70.0) <= _at(clipped, 70.0) + 1e-6, \
            (x0, "and the road beyond the cut is not raised")
