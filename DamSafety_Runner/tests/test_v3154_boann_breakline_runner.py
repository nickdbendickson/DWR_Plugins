"""Runner 3.154.0: breaklines with Boann 13.10.0.

Boann 13.10.0 stops a deck whose breaklines all miss the model grid while one lies far off it
(a file in another CRS), keeps its breakline warnings in the stats it returns, and its stops
name deck words. On the Runner the first pass's grid is small, the breaklines layer keeps lines
around the dam, and the deck is written again on every pass. So each pass's deck gets only the
lines that meet its grid (boann_breaklines.on_grid), Boann's warnings reach the run log,
lisflood.log and the run's notes, and a breakline stop says where the Runner takes the lines and
their crests from. No GDAL needed: the lines carry their crests."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import boann_breaklines as bl
from nd_breach_runner.core import lisflood as lfmod
from nd_breach_runner.core.breach import Hydrograph
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.tests.registry import test

X0, Y0, DX, NX, NY = 512000.0, 5200000.0, 10.0, 60, 20
X1, Y1 = X0 + NX * DX, Y0 + NY * DX
BOX = (X0, Y0, X1, Y1)
FT = 0.3048


def _ground(x):
    """The model ground (ND, about 300 m) at x m from the west edge: a valley sloping east."""
    return 300.0 - 0.002 * np.asarray(x, float)


def _dem():
    xc = np.arange(NX) * DX + 0.5 * DX
    return Grid(np.repeat(_ground(xc)[None, :], NY, axis=0), X0, Y1, DX)


def _road(x=301.0, z=None, name="CR 10", y=(2.0, NY * DX - 2.0), n=21):
    """A road across the valley at x m from the west edge; its crest z (m) is 2 m above the
    ground unless given (a number, or a function of the ground)."""
    ys = np.linspace(y[0], y[1], n)
    g = _ground(np.full(n, x))
    zz = g + 2.0 if z is None else (z(g) if callable(z) else np.full(n, float(z)))
    return (name, np.column_stack([np.full(n, X0 + x), Y0 + ys, zz]))


def _far(name="ND 200 east", dx_m=80000.0):
    """A road 80 km east of the grid (a part of a dissolved route the layer keeps whole)."""
    ys = np.linspace(-5000.0, 5000.0, 11)
    return (name, np.column_stack([np.full(11, X1 + dx_m), Y0 + ys, np.full(11, 400.0)]))


def _hy(sim=600.0, q=15.0):
    return Hydrograph(np.array([0.0, sim]), np.array([q, q]), "t")


@test
def runner_breakline_on_grid_keeps_the_lines_that_meet_the_grid():
    """A vertex inside, or a segment crossing the grid with no vertex on it (along x, along y,
    or slanting), keeps a line; a line off the grid, or one along an edge just outside it, is
    left out unless the margin reaches it; names, order and crest columns are kept."""
    inside = ("in", np.array([[X0 + 100, Y0 + 50, 1.0], [X0 + 120, Y0 + 60, 2.0]]))
    across_x = ("across x", np.array([[X0 - 1000, Y0 + 100, 3.0], [X1 + 1000, Y0 + 100, 3.0]]))
    across_y = ("across y", np.array([[X0 + 300, Y0 - 1000], [X0 + 300, Y1 + 1000]]))
    slant = ("slant", np.array([[X0 - 500, Y0 - 300], [X1 + 500, Y1 + 300]]))
    far = _far()
    # x + y = -15 m from the south-west corner: misses the grid, meets it grown by one cell
    corner = ("corner", np.array([[X0 - 60, Y0 + 45], [X0 + 45, Y0 - 60]]))
    below = ("below", np.array([[X0 - 50, Y0 - 5], [X1 + 50, Y0 - 5]]))
    single_in = ("one vertex", np.array([[X0 + 5, Y0 + 5, 7.0]]))
    single_out = ("one vertex off", np.array([[X0 - 5, Y0 + 5, 7.0]]))
    empty = ("empty", np.zeros((0, 3)))
    lines = [far, inside, corner, across_x, below, across_y, slant, single_in, single_out, empty]
    got = bl.on_grid(lines, BOX)
    assert [n for n, _c in got] == ["in", "across x", "across y", "slant", "one vertex"], \
        [n for n, _c in got]
    assert got[0][1] is inside[1] and got[1][1].shape == (2, 3)
    got = bl.on_grid(lines, BOX, margin=DX)
    assert [n for n, _c in got] == ["in", "corner", "across x", "below", "across y", "slant",
                                    "one vertex", "one vertex off"], [n for n, _c in got]
    assert bl.on_grid([], BOX) == [] and bl.on_grid([far], BOX, margin=DX) == []


@test
def runner_breakline_on_grid_agrees_with_sampling_the_segments():
    """Random segments around the grid: on_grid keeps a segment when a point along it lies in
    the grid and leaves it out when every point lies clearly off it (segments that only graze
    the border are not judged)."""
    rng = np.random.default_rng(3154)
    t = np.linspace(0.0, 1.0, 4001)[:, None]
    judged = 0
    for _k in range(600):
        a = rng.uniform([X0 - 400, Y0 - 400], [X1 + 400, Y1 + 400])
        b = a + rng.normal(0.0, 300.0, 2)
        p = a + t * (b - a)
        dx = np.maximum(np.maximum(X0 - p[:, 0], p[:, 0] - X1), 0.0)
        dy = np.maximum(np.maximum(Y0 - p[:, 1], p[:, 1] - Y1), 0.0)
        gap = np.hypot(dx, dy)
        inside = (gap == 0.0).any() and ((p[:, 0] > X0 + 0.5) & (p[:, 0] < X1 - 0.5) &
                                         (p[:, 1] > Y0 + 0.5) & (p[:, 1] < Y1 - 0.5)).any()
        if not inside and gap.min() < 0.5:
            continue
        judged += 1
        kept = bool(bl.on_grid([("s", np.array([a, b]))], BOX))
        assert kept == inside, (a.tolist(), b.tolist(), kept, inside)
    assert judged > 500, judged


@test
def runner_breakline_deck_gets_only_the_lines_on_its_grid():
    """write_inputs writes the lines that meet the pass's grid (grown by one cell) into its
    deck and records how many it wrote; with none on the grid it writes no breaklinefile; an
    engine that takes no breaklines writes none either way."""
    dem = _dem()
    t = tempfile.mkdtemp()
    try:
        st = lfmod.LisfloodSettings(lfmod.GPU_EXE, sim_time_s=600.0,
                                    breaklines=[_far(), _road()])
        par = lfmod.write_inputs(os.path.join(t, "a"), dem, (X0 + 5, Y0 + 100), _hy(), st)
        assert "breaklinefile run.breakline" in open(par).read()
        import json
        g = json.load(open(os.path.join(t, "a", "run.breakline")))
        assert [f["properties"].get("name") for f in g["features"]] == ["CR 10"], g["features"]
        assert st.breaklines_written == (1, 2) and st.breakline_origin == (X0, Y0)
        st = lfmod.LisfloodSettings(lfmod.GPU_FVQ_EXE, sim_time_s=600.0, breaklines=[_far()])
        par = lfmod.write_inputs(os.path.join(t, "b"), dem, (X0 + 5, Y0 + 100), _hy(), st)
        assert "breakline" not in open(par).read()
        assert not os.path.exists(os.path.join(t, "b", "run.breakline"))
        assert st.breaklines_written == (0, 1)
        st = lfmod.LisfloodSettings(lfmod.GPU_FV2_EXE, sim_time_s=600.0,
                                    breaklines=[_far(), _road()])
        par = lfmod.write_inputs(os.path.join(t, "c"), dem, (X0 + 5, Y0 + 100), _hy(), st)
        assert "breakline" not in open(par).read() and st.breaklines_written is None
    finally:
        shutil.rmtree(t, True)


@test
def runner_breakline_hint_only_on_a_breakline_stop():
    """The Runner sentence goes on a Boann stop that is about breaklines, on a run with
    breaklines; it names the two settings, the raster-in-feet choice and the grid's origin."""
    st = lfmod.LisfloodSettings(lfmod.GPU_EXE, breaklines=[_road()])
    st.breakline_origin = (X0, Y0)
    h = lfmod._breakline_hint(st, Exception("breakline CR 10: its heights read as feet"))
    for want in ("model.breakline_dem,", "model.breakline_dem_z", '"feet" or "us_feet"',
                 "add 512000 to x and 5200000 to y", "written again on every pass"):
        assert want in h, (want, h)
    assert lfmod._breakline_hint(st, Exception("the DEM's z_units read as feet")) == ""
    plain = lfmod.LisfloodSettings(lfmod.GPU_EXE)
    assert lfmod._breakline_hint(plain, Exception("breakline file: no line")) == ""


def _run(t, exe, lines, sub):
    """One Boann pass on the CPU backend: (logged lines, env, lisflood.log text) or the
    ModelError."""
    dem = _dem()
    st = lfmod.LisfloodSettings(exe, sim_time_s=600.0, massint_s=60.0, initial_tstep_s=1.0,
                                breaklines=lines)
    wd = os.path.join(t, sub)
    par = lfmod.write_inputs(wd, dem, (X0 + 5, Y0 + 100), _hy(), st)
    logged = []
    try:
        lfmod.run(wd, par, st, None, None, logged.append)
    except lfmod.ModelError as e:
        return e
    env = lfmod.read_results(wd, dem, st, _hy())
    return logged, env, open(os.path.join(wd, "lisflood.log"), encoding="utf-8").read(), st


@test
def runner_boann_breakline_runs_far_lines_warnings_and_stops():
    """On Boann (CPU backend): a pass whose breaklines all lie 80 km off runs and its log says
    none meets the grid (Boann 13.10.0 stopped it as a file in another CRS); a crest 29 m below
    the ground (ellipsoidal heights) gives Boann's warning in the run log, lisflood.log and the
    run's notes on ACC, FV1, fvq and accq, and the next pass with good crests drops it; crests
    in feet stop the run with the Runner sentence."""
    _need = __import__("nd_breach_runner.tests.test_boann_accq", fromlist=["_need_cpu_build"])
    _need._need_cpu_build()
    old = os.environ.get("DAMSAFETY_MF_BACKEND")
    os.environ["DAMSAFETY_MF_BACKEND"] = "cpu"
    t = tempfile.mkdtemp()
    try:
        r = _run(t, lfmod.GPU_EXE, [_far(), _far("ND 200 north", 120000.0)], "far")
        assert not isinstance(r, Exception), r
        logged, env, log, st = r
        said = "Breaklines: 0 of the 2 line(s) meet this pass's grid"
        assert any(said in m for m in logged) and said in log, logged
        assert st.breaklines_written == (0, 2) and not env.notes, env.notes
        below = "1 breakline(s) lie more than 15 m below the model ground"
        for k, exe in enumerate((lfmod.GPU_EXE, lfmod.GPU_FV_EXE, lfmod.GPU_FVQ_EXE,
                                 lfmod.GPU_ACCQ_EXE)):
            r = _run(t, exe, [_road(z=lambda g: g - 29.0)], "low{}".format(k))
            assert not isinstance(r, Exception), (exe, r)
            logged, env, log, st = r
            note = [n for n in env.notes if n.startswith("Boann breaklines: " + below)]
            assert len(note) == 1, (exe, env.notes)
            assert note[0] in logged and note[0] in log, (exe, logged)
            assert st.boann_notes == note
            # the same settings, the next pass with crests above the ground: no stale warning
            st.breaklines = [_road()]
            dem = _dem()
            wd = os.path.join(t, "next{}".format(k))
            par = lfmod.write_inputs(wd, dem, (X0 + 5, Y0 + 100), _hy(), st)
            lfmod.run(wd, par, st, None, None, lambda m: None)
            env = lfmod.read_results(wd, dem, st, _hy())
            assert not [n for n in env.notes if below in n], (exe, env.notes)
        r = _run(t, lfmod.GPU_EXE, [_road(z=lambda g: (g + 2.0) / FT)], "feet")
        assert isinstance(r, lfmod.ModelError), r
        m = str(r)
        for want in ("read as feet", "multiply them by 0.3048",
                     "On the Runner the breakline file is written from the breaklines layer",
                     "add 512000 to x and 5200000 to y", "model.breakline_dem_z"):
            assert want in m, (want, m)
    finally:
        if old is None:
            os.environ.pop("DAMSAFETY_MF_BACKEND", None)
        else:
            os.environ["DAMSAFETY_MF_BACKEND"] = old
        shutil.rmtree(t, True)


if __name__ == "__main__":
    for fn in (runner_breakline_on_grid_keeps_the_lines_that_meet_the_grid,
               runner_breakline_on_grid_agrees_with_sampling_the_segments,
               runner_breakline_deck_gets_only_the_lines_on_its_grid,
               runner_breakline_hint_only_on_a_breakline_stop,
               runner_boann_breakline_runs_far_lines_warnings_and_stops):
        fn()
        print("ok  ", fn.__name__)
