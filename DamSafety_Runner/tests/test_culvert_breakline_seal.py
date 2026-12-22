"""Absaraka ND00199, 35TH ST SE (NBI 9123230): a culvert Boann could not place was cut into
the DEM, and the road breakline crest (sampled from the uncut terrain) sealed the cut.

Two mechanisms, both fixed here:

* The patch search only looked along the barrel. On a 10 m grid a 0.9 m culvert's on-axis
  cells are the road fill, above the soffit, and the level cells one cell further out are the
  bank above the crown, so the link was refused ("no valid cell with bed below the soffit
  within 3 cells") even when a channel cell beside the fill was below the soffit.
* The fallback notch lowers the DEM to the invert, but Boann keeps a breakline face whose
  crest stands above both cells, and on sub-grid FV raises every sub-edge sill of that face
  back to the crest. The opening stays dry until the water tops the uncut road.

A fallback cut's breakline crest is lowered to the notch invert, and the crossing check walks
fallback culverts the planning trace never crosses."""
import glob
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import boann_breaklines as bls
from nd_breach_runner.core import conditioning as cond
from nd_breach_runner.core import structures as S
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core.metalflood import bc9
from nd_breach_runner.core.metalflood import breakline as bl
from nd_breach_runner.core.metalflood import culvert as cv
from nd_breach_runner.core.metalflood import engine_acc9 as e9
from nd_breach_runner.core.metalflood import engine_subfv as es
from nd_breach_runner.core.metalflood.cases import read_asc
from nd_breach_runner.core.metalflood.culvert_cases import _asc
from nd_breach_runner.tests import test_boann_breakline as tbl
from nd_breach_runner.tests.registry import test

DX = 10.0
RISE = 0.9
SOFFIT = RISE          # invert 0


def _quiet(*_a, **_k):
    pass


def _grid(z, dx=DX):
    """Runner grid, row 0 at the north, lower-left at the origin."""
    ny = z.shape[0]
    return Grid(np.array(z, float), 0.0, ny * dx, dx)


def _boann(z, dx=DX):
    ny, nx = z.shape
    return bc9.Grid(nx, ny, dx, 0.0, 0.0, np.ones((ny, nx), bool))


def _culvert(name, up, dn, rise=RISE, span=3.4, barrels=3):
    return cv.Culvert(name, up[0], up[1], dn[0], dn[1], "box", span, rise, 0.0, 0.0,
                      barrels=barrels)


def _fill(ny, nx, low):
    """Every cell above the soffit, except the (j, i) pairs in `low` (the channel)."""
    z = np.full((ny, nx), 2.0)
    for j, i in low:
        z[j, i] = 0.0
    return z


@test
def soffit_off_axis_channel_cell_is_the_patch():
    """A 3 x 3.4 x 0.9 m culvert on a 10 m grid: the barrel strip is road fill above the
    soffit, and the only cell below the soffit is one cell beside the end (the channel the
    invert was taken from). The link is placed on that cell. Before 14.11.1 the strip search
    raised 'no valid cell with bed below the soffit within 3 cells'."""
    ny, nx = 12, 16
    # ends on cell centres, six cells apart; the channel is the cell to the south of each end
    up, dn = (45.0, 65.0), (105.0, 65.0)     # cells (5, 4) and (5, 10); ytop = 120
    z = _fill(ny, nx, [(6, 4), (6, 10)])
    g = _boann(z)
    c = _culvert("35TH", up, dn)
    pin, pout, sin, sout = cv.patches(c, g, z, "patch", 0.0, c.rise)
    assert (6, 4) in pin, pin
    assert (6, 10) in pout, pout
    assert set(pin).isdisjoint(pout)
    # the level cells are either that channel cell or another cell below the soffit
    assert all(z[j, i] < SOFFIT for j, i in sin + sout)


@test
def soffit_bank_above_the_crown_senses_from_the_inlet():
    """The inlet cell is the ditch (below the soffit) and every cell further out is the bank
    above the 0.9 m crown. The link is placed, and it reads its level from the inlet cell.
    The old search refused the culvert because the level layer, one cell out, failed the
    soffit test."""
    ny, nx = 12, 16
    up, dn = (45.0, 65.0), (105.0, 65.0)
    z = _fill(ny, nx, [(5, 4), (5, 10)])
    g = _boann(z)
    c = _culvert("ditch", up, dn, span=1.2, barrels=1)
    pin, pout, sin, sout = cv.patches(c, g, z, "patch", 0.0, c.rise)
    assert pin == [(5, 4)], pin
    assert pout == [(5, 10)], pout
    assert sin == pin and sout == pout, (sin, sout)


@test
def soffit_sense_ignores_a_side_pit_and_reads_the_inlet():
    """The on-axis bank past the ditch is above the crown, and a pit sits beside that outward
    cell, also below the soffit. The level search is centred a cell out and drops anything
    back toward the barrel, so the pit used to become the gauge and the inlet was skipped.
    The link still reads its level from the inlet cell."""
    ny, nx = 12, 16
    up, dn = (45.0, 65.0), (105.0, 65.0)
    z = _fill(ny, nx, [(5, 4), (5, 10), (6, 2)])   # ditch ends, plus a pit west and south
    g = _boann(z)
    c = _culvert("ditch", up, dn, span=1.2, barrels=1)
    pin, pout, sin, sout = cv.patches(c, g, z, "patch", 0.0, c.rise)
    assert pin == [(5, 4)], pin
    assert pout == [(5, 10)], pout
    assert sin == pin and sout == pout, (sin, sout)
    assert (6, 2) not in sin and (6, 2) not in sout


@test
def soffit_still_refuses_when_every_cell_is_above_the_crown():
    """No cell within 3 of either end is below the soffit: the link is still refused, with the
    same error, and the Runner cuts it into the DEM instead."""
    ny, nx = 12, 16
    z = np.full((ny, nx), 2.0)
    g = _boann(z)
    c = _culvert("buried", (45.0, 65.0), (105.0, 65.0))
    try:
        cv.patches(c, g, z, "patch", 0.0, c.rise)
    except cv.CulvertError as e:
        assert "soffit" in str(e) and "3" in str(e), str(e)
    else:
        raise AssertionError("a buried culvert was placed")


def _road_case():
    """10 m grid, a road two cells wide at 4 m, a pool on the west at 2.5 m (below the road),
    and a notch through the road at invert 0.2 on the centre row. Returns
    (cut grid, pre-cut grid, notch, road crest line)."""
    ny, nx = 8, 20
    z = np.zeros((ny, nx))
    z[:, 9:11] = 4.0
    dem = _grid(z)
    before = dem.like(dem.data.copy())
    # the centre row (y = 35) ; the corridor is 8 m wide, so only that row is cut
    notch = cond.Notch(np.array([[70.0, 35.0], [130.0, 35.0]]), width_m=16.0,
                       invert_up_m=0.2, invert_dn_m=0.2, min_half_cells=0.725,
                       name="35TH ST SE")
    cut, _, n = cond.Edits(notches=[notch]).apply(before)
    assert n.get("notches:35TH ST SE", 0) > 0, n
    assert cut.data[4, 9] == 0.2 and cut.data[4, 10] == 0.2, cut.data[4, 9:11]
    assert cut.data[2, 9] == 4.0, "the road off the notch stays"
    # crest every 2 m up the road face at x = 100 (the edge between the two road cells)
    ys = np.arange(-5.0, ny * DX + 5.0, 2.0)
    road = np.column_stack([np.full(len(ys), 100.0), ys, np.full(len(ys), 4.5)])
    return cut, before, notch, [("35TH", road)]


def _face_xy(key, nx, dx, ytop):
    ax, f = key
    if ax == 0:
        r, c = divmod(f, nx + 1)
        return c * dx, ytop - (r + 0.5) * dx
    r, c = divmod(f, nx)
    return (c + 0.5) * dx, ytop - r * dx


@test
def open_for_cuts_lowers_only_the_notch_and_place_drops_that_face():
    """The crest points on the notch go to the invert; the rest of the road stays at 4.5 m.
    Boann then drops the face through the opening (the crest is not above the cut cells) and
    keeps the faces on the intact road. A second line clear of the notch is not touched, and
    a two-point line across the notch is densified so the uncut crest is not interpolated
    straight across the opening."""
    cut, before, notch, lines = _road_case()
    far = np.array([[10.0, 10.0, 9.0], [10.0, 70.0, 9.0]])
    sparse = np.array([[100.0, -5.0, 4.5], [100.0, 85.0, 4.5]])
    raw = lines + [("levee", far), ("sparse", sparse)]
    assert bls.crest_seals(raw, before, [notch]), "the uncut crest seals the notch"
    opened, n_low = bls.open_for_cuts(raw, before, [notch])
    assert n_low > 0, n_low
    assert bls.crest_seals(opened, before, [notch]) == []
    by = dict(opened)
    on = by["35TH"]
    # the middle of the cut face is the notch bed; the rim stays at the road crest so the
    # next face, one cell along the road, is not pulled down by the interpolation
    mid = np.abs(on[:, 1] - 35.0) <= 1.5
    assert mid.any() and np.allclose(on[mid, 2], 0.2), on[mid]
    assert np.allclose(on[np.abs(on[:, 1] - 35.0) > 20.0, 2], 4.5)
    assert len(by["levee"]) == 2 and np.allclose(by["levee"][:, 2], 9.0)
    # the input lines were not modified
    assert np.allclose(lines[0][1][:, 2], 4.5)
    sp = by["sparse"]
    assert len(sp) > 2, "a two-point line across the notch has to gain a point in the opening"
    assert np.min(sp[:, 2]) == 0.2

    z = cut.masked()
    g = _boann(z)
    def faces(arr):
        ln = bl.Line("35TH", arr[:, :2], z=arr[:, 2])
        return bl.place([ln], g, z)
    sealed, open_ = faces(lines[0][1]), faces(on)
    ytop = g.ytop

    def at_gap(crest):
        return [k for k in crest if abs(_face_xy(k, g.nx, DX, ytop)[0] - 100.0) < 1.0
                and abs(_face_xy(k, g.nx, DX, ytop)[1] - 35.0) < 8.0]

    def off_gap(crest):
        return [k for k in crest if abs(_face_xy(k, g.nx, DX, ytop)[0] - 100.0) < 1.0
                and abs(_face_xy(k, g.nx, DX, ytop)[1] - 35.0) > 20.0]

    assert at_gap(sealed), "the uncut crest must place a face across the notch"
    assert all(sealed[k] > 4.0 for k in at_gap(sealed))
    assert at_gap(open_) == [], "the lowered crest must drop the face through the notch"
    assert off_gap(open_), "the road off the notch must still hold a crest"
    assert all(open_[k] > 4.0 for k in off_gap(open_))
    # the face one cell along the road (Boann keeps the lowest interpolated sample) stays at
    # the road crest. A low sample on the notch boundary used to drop this face too.
    def beside(crest, y):
        return [k for k in crest if abs(_face_xy(k, g.nx, DX, ytop)[0] - 100.0) < 1.0
                and abs(_face_xy(k, g.nx, DX, ytop)[1] - y) < 3.0]
    for y in (25.0, 45.0):
        got = beside(open_, y)
        assert got, (y, sorted(_face_xy(k, g.nx, DX, ytop)[1] for k in open_))
        assert all(open_[k] > 4.0 for k in got), (y, [open_[k] for k in got])
    # no notches: nothing is lowered, and the same list comes back
    same, n = bls.open_for_cuts(lines, before, [])
    assert n == 0 and same is lines


def _deck(folder, dem, h, road, extra=()):
    _asc(os.path.join(folder, "dem.asc"), dem, DX)
    _asc(os.path.join(folder, "start.asc"), h, DX)
    tbl._geojson(os.path.join(folder, "bl.geojson"), [tuple(p) for p in road[:, :2]],
                 z=list(road[:, 2]))
    lines = ["DEMfile dem.asc", "startfile start.asc", "sim_time 600", "saveint 600",
             "massint 60", "fpfric 0.03", "dirroot res", "resroot run", "breaklinefile bl.geojson"]
    path = os.path.join(folder, "run.par")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines + list(extra)) + "\n")
    return path


def _depth(folder):
    return read_asc(sorted(glob.glob(os.path.join(folder, "res", "run-*.wd")))[-1])


@test
def crest_opens_between_a_cut_road_and_a_channel_already_below_the_invert():
    """The channel cell beside the road is already below the invert, so the notch lowers only
    the road cell. The breakline face between them used to keep the road crest (only a face
    whose two cells were both lowered was opened), and Boann held that crest above both beds.
    The next road face, against a cell that still stands above the cut, keeps its crest."""
    ny, nx = 8, 20
    z = np.zeros((ny, nx))
    z[:, 10] = 4.0                                 # road on the east side of the x=100 edge
    before = _grid(z)
    notch = cond.Notch(np.array([[70.0, 35.0], [130.0, 35.0]]), width_m=16.0,
                       invert_up_m=0.2, invert_dn_m=0.2, min_half_cells=0.725,
                       name="35TH")
    cut, _, n = cond.Edits(notches=[notch]).apply(before)
    assert n["notches:35TH"] > 0
    assert cut.data[4, 9] == 0.0, "the channel was already below the invert"
    assert abs(cut.data[4, 10] - 0.2) < 1e-6, cut.data[4, 10]
    assert cut.data[3, 10] == 4.0, "the road one cell along stays"
    ys = np.arange(-5.0, ny * DX + 5.0, 2.0)
    road = [("35TH", np.column_stack([np.full(len(ys), 100.0), ys, np.full(len(ys), 4.5)]))]
    assert bls.crest_seals(road, before, [notch]), "the uncut crest seals the channel face"
    opened, n_low = bls.open_for_cuts(road, before, [notch])
    assert n_low > 0 and bls.crest_seals(opened, before, [notch]) == []
    g = _boann(cut.masked())
    ln = bl.Line("35TH", dict(opened)["35TH"][:, :2], z=dict(opened)["35TH"][:, 2])
    faces = bl.place([ln], g, cut.masked())
    uncut = bl.place([bl.Line("35TH", road[0][1][:, :2], z=road[0][1][:, 2])], g, cut.masked())
    ytop = g.ytop

    def at(y, crest=faces):
        return [k for k in crest if abs(_face_xy(k, g.nx, DX, ytop)[0] - 100.0) < 1.0
                and abs(_face_xy(k, g.nx, DX, ytop)[1] - y) < 3.0]

    assert at(35.0, uncut), "the uncut crest holds the face over the cut"

    assert at(35.0) == [], "the face between the cut road and the low channel must drop"
    for y in (25.0, 45.0):
        got = at(y)
        assert got and all(faces[k] > 4.0 for k in got), (y, [faces[k] for k in got])


@test
def overlapping_notches_open_at_the_deeper_sequential_bed():
    """A second notch with no invert of its own reads ground the first notch already lowered,
    and cuts deeper than the invert it would take from the uncut road. The crest follows that
    deeper bed. Computed on the uncut grid, the crest stayed at the higher invert and Boann
    kept a face over the deeper cut."""
    ny, nx = 8, 20
    z = np.zeros((ny, nx))
    z[:, 9:11] = 4.0
    before = _grid(z)
    first = cond.Notch(np.array([[80.0, 35.0], [120.0, 35.0]]), width_m=12.0,
                       invert_up_m=1.0, invert_dn_m=1.0, min_half_cells=0.5, name="first")
    # one end sits on the cells `first` cuts, so the auto invert becomes 1.0 and the corridor
    # (a fresh row of the road) is cut to 1.0. On the uncut road the same end reads 4.0 and
    # this notch cuts nothing.
    second = cond.Notch(np.array([[100.0, 35.0], [100.0, 55.0]]), width_m=12.0,
                        min_half_cells=0.5, name="second")
    cut, _, counts = cond.Edits(notches=[first, second]).apply(before)
    assert counts["notches:second"] > 0, counts
    assert float(np.min(cut.data[:, 9:11])) <= 1.0 + 1e-6
    ys = np.arange(-5.0, ny * DX + 5.0, 2.0)
    road = [("road", np.column_stack([np.full(len(ys), 100.0), ys, np.full(len(ys), 4.5)]))]
    opened, n_low = bls.open_for_cuts(road, before, [first, second])
    assert n_low > 0
    assert bls.crest_seals(opened, before, [first, second]) == []
    g = _boann(cut.masked())
    ln = bl.Line("road", dict(opened)["road"][:, :2], z=dict(opened)["road"][:, 2])
    faces = bl.place([ln], g, cut.masked())
    ytop = g.ytop
    # every face Boann kept stands above the cut bed; a face over the deeper cut is gone
    for key, crest in faces.items():
        ax, f = key
        if ax == 0:
            r, c = divmod(f, g.nx + 1)
            beds = [cut.data[r, c - 1], cut.data[r, c]]
        else:
            r, c = divmod(f, g.nx)
            beds = [cut.data[r - 1, c], cut.data[r, c]]
        assert crest > max(beds) + 1e-6, (crest, beds, _face_xy(key, g.nx, DX, ytop))


@test
def fallback_cut_breakline_lets_the_pool_through_on_acc_and_subfv():
    """The pool (2.5 m) is below the road (4 m) and below the breakline crest (4.5 m). With the
    crest left at 4.5 the notch is sealed: nothing reaches the east side, on ACC and on
    sub-grid FV (r = 1 and r = 2; at r > 1 the crest raises every sub-edge sill). With the
    crest lowered to the notch invert the same decks pass water through the opening and still
    hold it on the intact road."""
    cut, before, notch, lines = _road_case()
    opened, n_low = bls.open_for_cuts(lines, before, [notch])
    assert n_low > 0
    h = np.zeros_like(cut.data)
    h[:, :9] = 2.5
    runs = (("acc", e9.run_par, ()),
            ("subfv-r1", es.run_par, ("subgrid 1",)),
            ("subfv-r2", es.run_par, ("subgrid 2",)))
    root = tempfile.mkdtemp(prefix="seal_")
    try:
        for name, run, extra in runs:
            for kind, road in (("sealed", lines[0][1]), ("open", dict(opened)["35TH"])):
                d = os.path.join(root, name + "-" + kind)
                os.makedirs(d)
                par = _deck(d, cut.data, h, road, extra)
                run(par, backend="cpu", log=_quiet)
                east = _depth(d)[:, 12:]
                west = _depth(d)[:, :8]
                if kind == "sealed":
                    assert float(np.nanmax(east)) < 1e-3, (name, float(np.nanmax(east)))
                    assert float(np.nanmean(west)) > 2.0, name
                else:
                    assert float(np.nanmax(east)) > 0.2, (name, float(np.nanmax(east)))
                    # the road off the opening stays dry: its cells are the 4 m fill and the
                    # crest there is still 4.5, so the pool cannot top them
                    assert float(_depth(d)[1, 9]) < 1e-3, (name, float(_depth(d)[1, 9]))
    finally:
        shutil.rmtree(root, ignore_errors=True)


@test
def crossing_check_flags_a_wall_the_planning_trace_misses():
    """The planning trace follows the south channel and never meets the road. The culvert is
    in the north, and the road there is still a 2 m wall. crossing_barriers on the trace
    reports nothing; walking the culvert line reports the wall."""
    ny, nx, bed = 12, 20, 100.0
    z = np.full((ny, nx), 108.0)
    z[10, :] = bed                              # south channel, the planning trace
    z[2, :] = bed                               # north channel, the culvert
    z[2, 14] = bed + 2.0                        # the road, uncut, across the north channel only
    g = _grid(z)
    yc_s = float(g.y_centers()[10])
    yc_n = float(g.y_centers()[2])
    xc = g.x_centers()
    trace = np.column_stack([xc, np.full(nx, yc_s)])
    road = np.array([[xc[14], yc_n - 30.0], [xc[14], yc_n + 30.0]])
    alone = S.crossing_barriers(g, trace, [road], cell=DX)
    assert alone is not None and alone["blocked"] == 0, alone
    culvert = np.array([[xc[12], yc_n], [xc[16], yc_n]])
    merged = S.merge_crossing_checks(alone, g, [S.extended_trace(culvert, DX)], [road], DX)
    assert merged["blocked"] == 1, merged
    assert abs(merged["barriers"][0]["x"] - xc[14]) <= DX, merged["barriers"]
    assert merged["worst_height_m"] >= 1.5, merged


@test
def runner_places_an_off_axis_culvert_and_cuts_a_buried_one():
    """boann_culverts, the check the run uses before it writes the culvert file: the off-axis
    channel cell becomes a link, and a culvert with every cell above the soffit falls back to
    a DEM cut (the note still names the soffit)."""
    ny, nx = 12, 16
    z = _fill(ny, nx, [(6, 4), (6, 10)])
    dem = _grid(z)
    up = np.array([45.0, 65.0])
    dn = np.array([105.0, 65.0])

    def structure(name):
        return S.Structure(kind=S.KIND_CULVERT, line=np.vstack([up, dn]),
                           width_m=3.4, height_m=0.9, barrels=3, shape="box",
                           invert_up_m=0.0, invert_dn_m=0.0, name=name)

    specs, fb, notes = S.boann_culverts([structure("35TH")], dem)
    assert [s["name"] for s in specs] == ["35TH"] and not fb, (specs, fb, notes)
    buried = _grid(np.full((ny, nx), 2.0))
    specs, fb, notes = S.boann_culverts([structure("buried")], buried)
    assert not specs and len(fb) == 1, (specs, fb)
    assert "soffit" in notes[0], notes
