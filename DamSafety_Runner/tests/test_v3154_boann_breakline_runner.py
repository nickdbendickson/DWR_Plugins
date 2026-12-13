"""Runner 3.154.0: breaklines with Boann 14.1.0.

Boann 14.1.0 stops a deck none of whose breaklines meets the model grid while one lies far off
it (a file in another CRS), warns on a deck whose lines all lie near it, keeps its breakline
warnings in the stats it returns, and its stops name deck words. On the Runner the first pass's
grid is small, the breaklines layer keeps lines around the dam, and the deck is written again on
every pass. So each pass's deck gets only the lines that meet its grid, as Boann's own test
counts them (boann_breaklines.on_grid); Boann's warnings reach the run log, lisflood.log and the
run's notes (kept beside lisflood.log, so a resumed run reads them), each pass's replacing the
last one's in the same folder; and a breakline stop says first where the Runner takes the lines
and their crests from. No GDAL needed except for the crest raster's unit."""
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import boann_breaklines as bl
from nd_breach_runner.core import lisflood as lfmod
from nd_breach_runner.core import workflow
from nd_breach_runner.core.breach import Hydrograph
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core.metalflood import breakline as boann_bl
from nd_breach_runner.tests.registry import Skip
from nd_breach_runner.tests.registry import test

X0, Y0, DX, NX, NY = 512000.0, 5200000.0, 10.0, 60, 20
X1, Y1 = X0 + NX * DX, Y0 + NY * DX
BOX = (X0, Y0, X1, Y1)
FT = 0.3048
SAID = "Breaklines: {} of the {} line(s) meet this pass's grid"
RUNNER = "The Runner writes this pass's breakline file from layers.breaklines"


def _ground(x):
    """The model ground (ND, about 300 m) at x m from the west edge: a valley sloping east."""
    return 300.0 - 0.002 * np.asarray(x, float)


def _dem(nx=NX):
    xc = np.arange(nx) * DX + 0.5 * DX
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
    """A segment inside, crossing the grid with no vertex on it (along x, along y, slanting) or
    touching its border keeps a line; a line off the grid, one along an edge just outside it or
    one of fewer than two vertices (Boann skips it) is left out, unless a margin reaches it;
    names, order and crest columns are kept."""
    inside = ("in", np.array([[X0 + 100, Y0 + 50, 1.0], [X0 + 120, Y0 + 60, 2.0]]))
    across_x = ("across x", np.array([[X0 - 1000, Y0 + 100, 3.0], [X1 + 1000, Y0 + 100, 3.0]]))
    across_y = ("across y", np.array([[X0 + 300, Y0 - 1000], [X0 + 300, Y1 + 1000]]))
    slant = ("slant", np.array([[X0 - 500, Y0 - 300], [X1 + 500, Y1 + 300]]))
    border = ("border", np.array([[X1, Y0 - 50], [X1, Y0 + 50]]))
    point = ("dot", np.array([[X0 + 5, Y0 + 5], [X0 + 5, Y0 + 5]]))
    far = _far()
    # x + y = -15 m from the south-west corner: misses the grid, meets it grown by one cell
    corner = ("corner", np.array([[X0 - 60, Y0 + 45], [X0 + 45, Y0 - 60]]))
    below = ("below", np.array([[X0 - 50, Y0 - 5], [X1 + 50, Y0 - 5]]))
    single_in = ("one vertex", np.array([[X0 + 5, Y0 + 5, 7.0]]))
    empty = ("empty", np.zeros((0, 3)))
    lines = [far, inside, corner, across_x, below, across_y, slant, border, point, single_in,
             empty]
    got = bl.on_grid(lines, BOX)
    assert [n for n, _c in got] == ["in", "across x", "across y", "slant", "border", "dot"], \
        [n for n, _c in got]
    assert got[0][1] is inside[1] and got[1][1].shape == (2, 3)
    got = bl.on_grid(lines, BOX, margin=DX)
    assert [n for n, _c in got] == ["in", "corner", "across x", "below", "across y", "slant",
                                    "border", "dot"], [n for n, _c in got]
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
def runner_breakline_on_grid_agrees_with_boanns_own_test():
    """Random polylines (1 to 6 vertices) about random grids: a line on_grid keeps is one Boann
    counts as on the grid (breakline._touches on the deck's local coordinates, as write()
    rounds them), and a line it leaves out is one Boann counts as off it; lines within 2 mm of
    the border, where the rounding decides, are not judged."""
    rng = np.random.default_rng(31540)
    judged = kept_n = 0
    for _k in range(3000):
        nx, ny, dx = rng.integers(5, 80), rng.integers(5, 80), rng.choice([1.0, 2.5, 10.0, 30.0])
        x0, y0 = rng.uniform(4e5, 7e5), rng.uniform(5.0e6, 5.3e6)
        box = (x0, y0, x0 + nx * dx, y0 + ny * dx)
        span = max(nx, ny) * dx
        m = rng.integers(1, 7)
        c = rng.uniform([box[0] - span, box[1] - span], [box[2] + span, box[3] + span])
        xy = c + np.cumsum(rng.normal(0.0, 0.4 * span, (m, 2)), axis=0)
        loc = np.round(xy - [x0, y0], 3)
        ext = (0.0, 0.0, nx * dx, ny * dx)
        near = (boann_bl._touches(loc, (ext[0] - 2e-3, ext[1] - 2e-3, ext[2] + 2e-3,
                                        ext[3] + 2e-3)) if m >= 2 else False)
        firm = boann_bl._touches(loc, (ext[0] + 2e-3, ext[1] + 2e-3, ext[2] - 2e-3,
                                       ext[3] - 2e-3)) if m >= 2 else False
        if near != firm:
            continue
        judged += 1
        kept = bool(bl.on_grid([("l", xy)], box))
        boann = m >= 2 and boann_bl._touches(loc, ext)
        assert kept == boann, (box, xy.tolist(), kept, boann)
        kept_n += kept
    assert judged > 2500 and 300 < kept_n < judged - 300, (judged, kept_n)


@test
def runner_breakline_deck_gets_only_the_lines_on_its_grid():
    """write_inputs writes the lines that meet the pass's grid into its deck and records how
    many it wrote; a line 4 m outside the grid is left out; with none on the grid it writes no
    breaklinefile; an engine that takes no breaklines writes none either way."""
    dem = _dem()
    t = tempfile.mkdtemp()
    try:
        st = lfmod.LisfloodSettings(lfmod.GPU_EXE, sim_time_s=600.0,
                                    breaklines=[_far(), _road(), _road(x=NX * DX + 4.0,
                                                                      name="just east")])
        par = lfmod.write_inputs(os.path.join(t, "a"), dem, (X0 + 5, Y0 + 100), _hy(), st)
        assert "breaklinefile run.breakline" in open(par).read()
        g = json.load(open(os.path.join(t, "a", "run.breakline")))
        assert [f["properties"].get("name") for f in g["features"]] == ["CR 10"], g["features"]
        assert st.breaklines_written == (1, 3) and st.breakline_origin == (X0, Y0)
        for exe in (lfmod.GPU_FVQ_EXE, lfmod.GPU_FV_EXE, lfmod.GPU_FV2_EXE, lfmod.GPU_SUBFV_EXE):
            st = lfmod.LisfloodSettings(exe, sim_time_s=600.0,
                                        breaklines=[_far(), _road(x=-4.0, name="just west")])
            par = lfmod.write_inputs(os.path.join(t, "b"), dem, (X0 + 5, Y0 + 100), _hy(), st)
            assert "breakline" not in open(par).read()
            assert not os.path.exists(os.path.join(t, "b", "run.breakline"))
            assert st.breaklines_written == (0, 2)
        st = lfmod.LisfloodSettings(lfmod.GPU_SUBLI_EXE, sim_time_s=600.0,
                                    breaklines=[_far(), _road()])
        par = lfmod.write_inputs(os.path.join(t, "c"), dem, (X0 + 5, Y0 + 100), _hy(), st)
        assert "breakline" not in open(par).read() and st.breaklines_written is None
        assert lfmod.breaklines_on_grid(st, dem) == []
    finally:
        shutil.rmtree(t, True)


@test
def runner_breakline_stop_is_only_a_breakline_stop():
    """The Runner sentence goes on a Boann stop raised from breakline.BreaklineError on a pass
    whose deck held breaklines; not on another stop whose text names a breakline path, nor on a
    pass that wrote none. The sentence names the two settings, dem.z_units, the feet choices and
    the grid's origin, and says again for the Runner each remedy of Boann's that only a deck can
    take (crest_z, breakline_heights, decimetres, vertex z of 0); the stop's pointer before
    Boann's message is short (the batch summary keeps a message's first 500 characters)."""
    from nd_breach_runner.core import metalflood as mf

    def chained(cls):
        try:
            try:
                raise boann_bl.BreaklineError("breakline CR 10: its heights read as feet")
            except boann_bl.BreaklineError as e:
                raise cls(str(e))
        except Exception as e:
            return e
    st = lfmod.LisfloodSettings(lfmod.GPU_EXE, breaklines=[_road()])
    lfmod.breaklines_on_grid(st, _dem())
    assert st.breaklines_written == (1, 1)
    assert lfmod._breakline_stop(st, chained(mf.EngineError))
    assert not lfmod._breakline_stop(st, mf.EngineError(
        "cannot write /data/breakline_trial/run.max: disk full"))
    st.breaklines_written = (0, 1)
    assert not lfmod._breakline_stop(st, chained(mf.EngineError))
    plain = lfmod.LisfloodSettings(lfmod.GPU_EXE)
    lfmod.breaklines_on_grid(plain, _dem())
    assert not lfmod._breakline_stop(plain, chained(mf.EngineError))
    s = lfmod._runner_breakline_sentence(st)
    for want in ("layers.breaklines", "model.breakline_dem (unit: model.breakline_dem_z",
                 '"feet" or "us_feet"', "dem.z_units", "add 512000 to x, 5200000 to y",
                 "writes it again every pass", "not in the deck"):
        assert want in s, (want, s)
    for k in ("not Runner settings", "convert the raster", "Vertex z of 0"):
        assert k not in s, (k, s)
    feet = ("... A wall meant never to overtop can take crest_z 9999; if these heights really "
            "are metres, add breakline_heights metres to the deck. If they are in decimetres, "
            "centimetres or millimetres, divide them by 10, 100 or 1000 instead.")
    s = lfmod._runner_breakline_sentence(st, feet)
    assert "The deck words crest_z and breakline_heights are not Runner settings" in s, s
    assert "model.breakline_dem_z takes meters, feet or us_feet only, so convert the raster" in s
    assert "Vertex z of 0" not in s
    s = lfmod._runner_breakline_sentence(st, "Vertex z all 0 are placeholders from a 3-D export: "
                                             "... so drop the third coordinate.")
    assert s.endswith("Vertex z of 0 come from that raster, not from the layer: it reads 0 "
                      "under the line (a 0 fill, or a NoData value it does not declare)."), s
    p = lfmod._breakline_pointer("Boann (shock-capturing, quadtree)")
    assert "model.breakline_dem_z" in p and "dem.z_units" in p and len(p) < 200, (len(p), p)


@test
def runner_breakline_notes_of_a_pass_replace_the_last_ones_in_its_folder():
    """add_pass_notes: a pass's Boann breakline notes replace those of the last pass run in the
    same folder, in place; the no-breach run's and every other warning stay; the final pass's
    sentence in the report says how many lines its deck held."""
    model = os.path.join("out", "dam 1")
    pre = lfmod.boann_note_prefix(os.path.join(model, "lisflood"))
    pre_b = lfmod.boann_note_prefix(os.path.join(model, "lisflood_base") + os.sep)
    assert pre == "Boann breaklines (lisflood): " and pre_b == "Boann breaklines (lisflood_base): "
    w = ["Mass balance", pre + "1 breakline(s) lie more than 15 m below: CR 10", pre + "Runner",
         pre_b + "1 breakline(s) lie more than 15 m below: CR 10"]
    keep = w
    workflow.add_pass_notes(w, ["Mass balance", pre + "2 breakline(s) lie more than 15 m below: "
                                "CR 10, CR 12", pre + "Runner"],
                            os.path.join(model, "lisflood"))
    assert w is keep and w == ["Mass balance", pre_b + "1 breakline(s) lie more than 15 m "
                               "below: CR 10", pre + "2 breakline(s) lie more than 15 m below: "
                               "CR 10, CR 12", pre + "Runner"], w
    workflow.add_pass_notes(w, [], os.path.join(model, "lisflood"))
    assert w == ["Mass balance", pre_b + "1 breakline(s) lie more than 15 m below: CR 10"], w
    r = {"lisflood_runs": [{"stats": {"breaklines_written": [1, 3]}},
                           {"stats": {"breaklines_written": [2, 3]}}]}
    assert workflow._breaklines_final_pass(r) == (
        " The final pass's deck held 2 of them: a pass's deck holds only the lines that meet "
        "its grid.")
    r["lisflood_runs"][-1]["stats"]["breaklines_written"] = [3, 3]
    assert workflow._breaklines_final_pass(r) == " The final pass's deck held all 3 of them."
    assert workflow._breaklines_final_pass({"lisflood_runs": [{"stats": {}}]}) == ""
    assert workflow._breaklines_final_pass({}) == ""


@test
def runner_boann_notes_file_read_only_for_a_taking_engine_with_breaklines():
    """_boann_notes reads a pass's kept Boann breakline notes from BOANN_NOTES_FILE, but only
    for a run that has breaklines on an engine that takes them. A resumed read with a non-taking
    engine (NIT, LISFLOOD-FP), or with no breaklines, leaves a stale file alone, so old notes never
    surface under the wrong engine; a missing or unreadable file gives []."""
    notes = ["Boann breaklines (lisflood): 1 breakline(s) lie more than 15 m below",
             "Boann breaklines (lisflood): "
             + lfmod._runner_breakline_sentence(lfmod.LisfloodSettings(lfmod.GPU_EXE))]
    t = tempfile.mkdtemp()
    try:
        with open(os.path.join(t, lfmod.BOANN_NOTES_FILE), "w", encoding="utf-8") as f:
            json.dump(notes, f)
        assert lfmod._boann_notes(t, lfmod.LisfloodSettings(lfmod.GPU_EXE,
                                                            breaklines=[_road()])) == notes
        for exe in (lfmod.GPU_SUBLI_EXE, "lisflood"):
            assert lfmod._boann_notes(t, lfmod.LisfloodSettings(exe, breaklines=[_road()])) == []
        assert lfmod._boann_notes(t, lfmod.LisfloodSettings(lfmod.GPU_EXE)) == []  # no breaklines
        assert lfmod._boann_notes(tempfile.mkdtemp(dir=t),
                                  lfmod.LisfloodSettings(lfmod.GPU_EXE, breaklines=[_road()])) == []
        with open(os.path.join(t, lfmod.BOANN_NOTES_FILE), "w", encoding="utf-8") as f:
            f.write("{not json")
        assert lfmod._boann_notes(t, lfmod.LisfloodSettings(lfmod.GPU_EXE,
                                                            breaklines=[_road()])) == []
    finally:
        shutil.rmtree(t, True)


@test
def runner_breakline_dem_unit_error_names_breakline_dem_z():
    """A crest raster that records no elevation unit, with model.breakline_dem_z auto: the
    error names model.breakline_dem_z, not only the DEM's setting; an explicit unit reads."""
    try:
        from osgeo import gdal, osr
    except ImportError:
        raise Skip("no GDAL Python bindings")
    t = tempfile.mkdtemp()
    try:
        p = os.path.join(t, "lidar.tif")
        ds = gdal.GetDriverByName("GTiff").Create(p, 20, 20, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((X0, 1.0, 0.0, Y1, 0.0, -1.0))
        s = osr.SpatialReference()
        s.ImportFromEPSG(26914)
        ds.SetProjection(s.ExportToWkt())
        ds.GetRasterBand(1).WriteArray(np.full((20, 20), 300.0))
        ds = None
        try:
            workflow.breakline_dem_factor(p, "auto")
        except ValueError as e:
            m = str(e)
            assert m.startswith("the crest raster model.breakline_dem (" + p + ") needs its "
                                "elevation unit in model.breakline_dem_z"), m
        else:
            raise AssertionError("a raster with no unit read as auto")
        assert workflow.breakline_dem_factor(p, "feet") == FT
        assert workflow.breakline_dem_factor(p, "meters") == 1.0
    finally:
        shutil.rmtree(t, True)


def _run(t, exe, lines, sub, st=None, nx=NX):
    """One Boann pass on the CPU backend in t/sub: (logged lines, env, lisflood.log text, st) or
    the ModelError."""
    dem = _dem(nx)
    if st is None:
        st = lfmod.LisfloodSettings(exe, sim_time_s=600.0, massint_s=60.0, initial_tstep_s=1.0,
                                    breaklines=lines)
    else:
        st.breaklines = lines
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
    """On Boann (CPU backend):
    - a pass whose breaklines all lie 80 km off runs, its log says none meets the grid
      (Boann 14.1.0 stopped it as a file in another CRS), and it has no notes;
    - a pass whose only line lies 4 m outside the grid writes none and has no notes (with it
      Boann warned that the file changes nothing in this model);
    - a crest 29 m below the ground (ellipsoidal heights) and one 400 m above it give Boann's
      two warnings, and the Runner's sentence, in the run log, lisflood.log and the run's notes
      on ACC, FV1, fvq and accq; the log does not say lines were left out; a resumed run reads
      the same notes; the next pass in the folder with good crests drops them;
    - crests in feet stop the run (ACC, fvq) with a short Runner pointer, Boann's message (its
      reason within the batch summary's 500 characters) and the Runner sentence, which says
      again the deck-only remedies (crest_z 9999, breakline_heights, decimetres)."""
    _need = __import__("nd_breach_runner.tests.test_boann_accq", fromlist=["_need_cpu_build"])
    _need._need_cpu_build()
    old = os.environ.get("DAMSAFETY_MF_BACKEND")
    os.environ["DAMSAFETY_MF_BACKEND"] = "cpu"
    t = tempfile.mkdtemp()
    try:
        r = _run(t, lfmod.GPU_EXE, [_far(), _far("ND 200 north", 120000.0)], "far")
        assert not isinstance(r, Exception), r
        logged, env, log, st = r
        assert any(SAID.format(0, 2) in m for m in logged) and SAID.format(0, 2) in log, logged
        assert st.breaklines_written == (0, 2) and not env.notes, env.notes
        assert env.stats["breaklines_written"] == [0, 2]
        r = _run(t, lfmod.GPU_FVQ_EXE, [_road(x=NX * DX + 4.0, name="just east")], "margin",
                 nx=NX)
        assert not isinstance(r, Exception), r
        logged, env, log, st = r
        assert st.breaklines_written == (0, 1) and not env.notes, env.notes
        assert "breaklinefile" not in open(os.path.join(t, "margin", "run.par")).read()
        below = "1 breakline(s) lie more than 15 m below the model ground"
        above = "350 m above"
        for k, exe in enumerate((lfmod.GPU_EXE, lfmod.GPU_FV_EXE, lfmod.GPU_FVQ_EXE,
                                 lfmod.GPU_ACCQ_EXE)):
            sub = "low{}".format(k)
            pre = "Boann breaklines ({}): ".format(sub)
            r = _run(t, exe, [_road(z=lambda g: g - 29.0),
                              _road(x=451.0, z=lambda g: g + 400.0, name="tower")], sub)
            assert not isinstance(r, Exception), (exe, r)
            logged, env, log, st = r
            mine = [n for n in env.notes if n.startswith(pre)]
            assert len(mine) == 3 and mine[0].startswith(pre + below), (exe, env.notes)
            assert above in mine[1] and "tower" in mine[1], (exe, mine)
            assert mine[2] == pre + lfmod._runner_breakline_sentence(st, " ".join(
                n[len(pre):] for n in mine[:2])), (exe, mine)
            assert "not Runner settings" in mine[2] and "convert the raster" in mine[2], mine[2]
            for n in mine:
                assert n in logged and n in log, (exe, n, logged)
            assert not [m for m in logged if "meet this pass's grid" in m], (exe, logged)
            assert env.stats["breaklines_written"] == [2, 2]
            # a resumed run: new settings, no run, the same notes
            st2 = lfmod.LisfloodSettings(exe, sim_time_s=600.0, breaklines=st.breaklines)
            lfmod.breaklines_on_grid(st2, _dem())
            env2 = lfmod.read_results(os.path.join(t, sub), _dem(), st2, _hy())
            assert [n for n in env2.notes if n.startswith(pre)] == mine, (exe, env2.notes)
            assert env2.stats["breaklines_written"] == [2, 2]
            # the same settings, the next pass in the folder with crests above the ground
            r = _run(t, exe, [_road()], sub, st=st)
            assert not isinstance(r, Exception), (exe, r)
            assert not [n for n in r[1].notes if n.startswith(lfmod.BOANN_NOTE)], r[1].notes
            assert not os.path.exists(os.path.join(t, sub, lfmod.BOANN_NOTES_FILE))
        for exe in (lfmod.GPU_EXE, lfmod.GPU_FVQ_EXE):
            r = _run(t, exe, [_road(z=lambda g: (g + 2.0) / FT)], "feet")
            assert isinstance(r, lfmod.ModelError), r
            m = str(r)
            tag = "Boann (shock-capturing, quadtree)" if exe == lfmod.GPU_FVQ_EXE else "Boann"
            assert m.startswith(lfmod._breakline_pointer(tag) + " Boann: breakline CR 10: "), m
            # the batch summary (ndbreach_cli: a message's first 500 characters) keeps the
            # Runner's settings and Boann's reason
            for want in ("model.breakline_dem_z", "dem.z_units", "they read as feet"):
                assert want in m[:500], (want, m[:500])
            i = m.index(" " + RUNNER)
            for want in ("multiply them by 0.3048", "divide them by 10, 100 or 1000"):
                assert want in m[:i], (want, m)
            for want in ("add 512000 to x, 5200000 to y", "are not Runner settings",
                         "convert the raster to metres"):
                assert want in m[i:], (want, m[i:])
    finally:
        if old is None:
            os.environ.pop("DAMSAFETY_MF_BACKEND", None)
        else:
            os.environ["DAMSAFETY_MF_BACKEND"] = old
        shutil.rmtree(t, True)


if __name__ == "__main__":
    for fn in (runner_breakline_on_grid_keeps_the_lines_that_meet_the_grid,
               runner_breakline_on_grid_agrees_with_sampling_the_segments,
               runner_breakline_on_grid_agrees_with_boanns_own_test,
               runner_breakline_deck_gets_only_the_lines_on_its_grid,
               runner_breakline_stop_is_only_a_breakline_stop,
               runner_breakline_notes_of_a_pass_replace_the_last_ones_in_its_folder,
               runner_boann_notes_file_read_only_for_a_taking_engine_with_breaklines,
               runner_breakline_dem_unit_error_names_breakline_dem_z,
               runner_boann_breakline_runs_far_lines_warnings_and_stops):
        fn()
        print("ok  ", fn.__name__)
