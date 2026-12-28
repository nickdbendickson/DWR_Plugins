"""3.195.0: the crest burn a run reports is the one its flood was computed on.

The crest burn (core/crestburn.py) raises each model cell a road or rail line crosses to the
highest 1 m ground inside it. The 1 m ground can be missing for a while (USGS does not answer) or
for good (a DEM in the data folder that does not reach the dam). Two faults of 3.191.0:

* Resume loaded a flood computed WITHOUT raised roads, read the ground again, this time with
  success, and reported raised roads the flood never had. Inside one run the same happened when
  the flood's own read failed and a later read (the no-breach baseline, ANUGA) worked.
* A 1 m DEM in the data folder was used even where it does not cover the road; nothing was raised
  there, USGS 3DEP was not asked and nothing was said.

These tests run a whole dam. Only two things are stood in for: the flood engine (_Engine, which
keeps the ground of each deck and leaves result files behind) and the 1 m ground (_Fine). They
look at what a user sees: the report, its warnings, the ground the engine got, how often it ran,
and the water-surface raster. No network, no waiting."""
import functools
import json
import os
import re
import shutil
import tempfile
import types
from unittest import mock

import numpy as np

from nd_breach_runner.core import crestburn as cb
from nd_breach_runner.core import lisflood as lf
from nd_breach_runner.core import workflow as wf
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.tests.registry import need_osgeo, test
from nd_breach_runner.tests.synthetic import TOP_M, SyntheticTerrain, npy_writer, valley
from nd_breach_runner.tests.test_v320 import _dam, _settings

ROAD = [[(500.0, -690.0), (500.0, 690.0)]]      # across the valley, through the flooded band
RAISE_M = 1.5                                    # the 1 m crest stands this far above the cell
BASELINE = {"ambient_cfs": 50.0}                 # a stream that flows anyway: adds the baseline
NO_SOURCE = "no 1 m terrain here"
DOWN = "HTTP Error 502: Bad Gateway"
# what state.json held before 3.195.0
OLD_STATE_KEYS = {"key", "iterations", "next_bounds", "next_sim_time", "next_it", "warnings",
                  "lisflood_done", "final_bounds", "final_sim_time", "baseline_done",
                  "anuga_done", "anuga_pass1"}
OLD_WARNING = ("Crest burn is on but was not applied: no 1 m terrain. Road and rail embankments "
               "keep the cell-averaged DEM, which on flat ground lets the flood spread over them.")


# ------------------------------------------------------------------------------- stand-ins --
class _Fine:
    """The 1 m ground: `raise_m` above the model's own ground where `covers(x, y)`, nothing
    elsewhere. down: every read fails. fail_next: only that many reads fail. south_down: every
    read south of y = 0 fails. remote: it says it is a web source, and `on_disk(bounds)` tells
    what it gives without a request."""

    def __init__(self, covers=None, raise_m=RAISE_M, label="stand-in 1 m DEM", down=False,
                 fail_next=0, fallback=None, ground=valley, south_down=False, remote=False,
                 on_disk=lambda bounds: False):
        self.covers, self.raise_m, self.label = covers, raise_m, label
        self.down, self.fail_next, self.ground = down, fail_next, ground
        self.south_down, self.remote, self.on_disk = south_down, remote, on_disk
        self.calls = self.failed = 0
        if fallback is not None:
            self.fallback = fallback

    def max_grid(self, bounds, cell, shape, offline=""):
        if offline or self.on_disk(bounds):
            if not self.on_disk(bounds):
                raise OSError(offline)
        else:
            self.calls += 1
        if not self.on_disk(bounds) and (self.down or self.fail_next > 0 or (
                self.south_down and bounds[1] < 0.0)):
            self.fail_next -= 1
            self.failed += 1
            raise OSError(DOWN)
        g = SyntheticTerrain(self.ground).read(bounds, cell)
        assert g.data.shape == tuple(shape)
        z = g.data + self.raise_m
        if self.covers is not None:
            X, Y = np.meshgrid(g.x_centers(), g.y_centers())
            z = np.where(self.covers(X, Y), z, np.nan)
        return z


class _Engine:
    """Stands in for LISFLOOD-FP: keeps the ground of every deck and leaves a band of water
    behind, 0.5 m deep and 600 m wide from the breach on. It writes no .mxe, so the Runner builds
    the water surface from its own ground, as it does with sub-grid channels."""

    def __init__(self):
        self.passes = []             # folder, ground (m), theta
        self.after = None            # after(folder) when a pass is done
        self.reach_m = lambda n: 800.0        # how far the water of pass n (from 1) reaches
        self.unstable = False        # lose the mass balance unless the settings are the calm ones
        self.stopped = False         # the user cancels during the pass

    @property
    def folders(self):
        return [p.folder for p in self.passes]

    def run(self, wd, par, st, progress=None, cancel=None, log=None, name="run"):
        g = Grid.read_asc(os.path.join(wd, name + ".dem.asc"))
        folder = os.path.basename(wd)
        self.passes.append(types.SimpleNamespace(folder=folder, ground=g.data, theta=st.theta))
        if self.stopped:
            raise lf.Cancelled("cancelled")
        with open(os.path.join(wd, name + ".bci"), encoding="utf-8") as f:
            pts = [[float(v) for v in ln.split()[1:3]] for ln in f if ln.startswith("P ")]
        x, y = np.mean(pts, axis=0)
        X, Y = np.meshgrid(g.x_centers(), g.y_centers())
        wet = (X > x) & (X < x + self.reach_m(len(self.passes))) & (np.abs(Y - y) < 300.0)
        res = os.path.join(wd, "results")
        os.makedirs(res, exist_ok=True)
        for ext, v in ((".max", 0.5), (".maxVc", 1.2), (".inittm", 0.2)):
            g.like(np.where(wet, v, 0.0)).write_asc(os.path.join(res, name + ext))
        lost = 30000.0 if self.unstable and st.theta >= 1.0 else 0.0           # m3, about 5 %
        with open(os.path.join(res, name + ".mass"), "w", encoding="utf-8") as f:
            f.write("Time Tstep MinTstep NumTsteps Area Vol Qin Hds Qout Qerror Verror\n"
                    "14400 1 1 1 0 0 0 0 0 0 {:g}\n".format(lost))
        if self.after:
            self.after(folder)
        return 1.0


class _Anuga:
    """Stands in for ANUGA: keeps its bed and whether it was told to use an earlier result.
    bed_cell: it reads a bed of its own at that cell, as ANUGA does from a finer DEM."""

    def __init__(self, bed_cell=None):
        self.runs = []
        self.bed_cell = bed_cell
        self.stop = False            # the session ends while the worker goes on and finishes
        self.died = False            # the session ends and the worker with it

    def run(self, workdir, dem, flooded, inflow_xy, direction, width_m, hyd, st, *a, **k):
        from nd_breach_runner.core import anuga_detach as detach
        from nd_breach_runner.core import anuga_model as am
        os.makedirs(workdir, exist_ok=True)
        result = os.path.join(workdir, "anuga_result.npz")
        act, _w = am.adoption(workdir, result, k.get("run_key"), reuse=k.get("reuse", False))
        fine = None
        if self.bed_cell and act != "use":
            fine = k["elevation_read"](BED, self.bed_cell).data
        self.runs.append(types.SimpleNamespace(
            bed=np.array(dem.data), fine=fine, reuse=bool(k.get("reuse")), adopted=act == "use"))
        if self.died:
            raise lf.Cancelled("the computer was switched off")
        np.savez(result, a=np.zeros(1))
        if self.stop:
            with open(detach.status_path(workdir), "w", encoding="utf-8") as f:
                json.dump({"state": detach.FINISHED, "result": result, "started_epoch": 0,
                           "tag": {"run_key": k.get("run_key"), "buffer_m": st.buffer_m}}, f)
            raise lf.Cancelled("the session ended")
        detach.mark_processed(workdir)
        d = np.where(flooded, 0.5, np.nan)
        return lf.Envelopes(dem.like(d, np.nan), dem.like(d * 2.0, np.nan), dem.like(d, np.nan),
                            dem.like(dem.data + d, np.nan), {"max_edge_depth_ft": 0.0}, [],
                            {}), None, None


REAL = object()          # leave crestburn.pick_source as it is
BED = (0.0, -600.0, 1200.0, 600.0)       # what the stand-in for ANUGA reads of its finer terrain


def _bed_raised(bed, cell=10.0):
    """(raised cells of that terrain, those north of y = 0)."""
    up = bed - SyntheticTerrain().read(BED, cell).data > 0.01
    return int(up.sum()), int(up[: len(up) // 2].sum())


def _run(out, source, engine=None, terrain=None, anuga=None, inflow_xy=None, dam_line=None,
         raise_crest=False, **k):
    """The dam in folder `out`, with Resume on -> what came of it. `source` is the 1 m ground
    pick_source finds (None: there is none)."""
    from nd_breach_runner.core import anuga_model as am
    engine = engine or _Engine()
    logs = []
    road = k.pop("road_lines", ROAD)
    st = _settings(**dict(dict(max_iterations=1, products=False, qa_maps="off",
                               resume=True, culvert_burn_guesses=False), **k))
    st.road_lines, st.raise_crest = road, raise_crest

    def pick(*a, **kw):
        return (None, NO_SOURCE) if source is None else (source, source.label)
    with mock.patch.object(lf, "run", engine.run), \
            mock.patch.object(am, "run", (anuga or _Anuga()).run), \
            mock.patch.object(cb, "pick_source", cb.pick_source if source is REAL else pick):
        dam = _dam()
        dam.crest_line_xy = dam_line
        res = wf.run_dam(dam, (0.0, 0.0), st, terrain or SyntheticTerrain(), npy_writer, out,
                         inflow_xy=inflow_xy, log=logs.append)
    with open(res.report_json, encoding="utf-8") as f:
        rep = json.load(f)
    return types.SimpleNamespace(rep=rep, res=res, logs=logs, engine=engine,
                                 folders=engine.folders, passes=engine.passes,
                                 burn=rep.get("crest_burn") or {},
                                 warnings=[w for w in rep["warnings"] if _of_the_burn(w)])


def _of_the_burn(w):
    return any(s in w.lower() for s in ("crest burn", "crest-burn", "1 m ground", "1 m terrain"))


def _folder(fn):
    """fn(out): a dam folder of its own, removed afterwards."""
    @functools.wraps(fn)
    def wrapper():
        d = tempfile.mkdtemp(prefix="ndbr_cbground_")
        try:
            return fn(os.path.join(d, "T1"))
        finally:
            shutil.rmtree(d, True)
    return wrapper


@functools.lru_cache(maxsize=None)
def _plain(**k):
    """The ground the engine gets with the crest burn switched off."""
    d = tempfile.mkdtemp(prefix="ndbr_cbplain_")
    try:
        return _run(os.path.join(d, "T1"), None, crest_burn=False, **k).passes[-1].ground
    finally:
        shutil.rmtree(d, True)


def _raised(ground, plain=None):
    """The cells of a deck that stand above the ground without the burn."""
    plain = _plain() if plain is None else plain
    assert ground.shape == plain.shape, (ground.shape, plain.shape)
    d = ground - plain
    assert d.min() > -0.01, d.min()              # the burn never lowers a cell
    return d > 0.01


def _n(ground, plain=None):
    return int(_raised(ground, plain).sum())


def _half(ground):
    """(raised cells of the deck, those north of y = 0)."""
    up = _raised(ground)
    return int(up.sum()), int(up[: len(up) // 2].sum())


def _on_bed(out, cells, cell=10.0):
    """A mask of the cells of the flood in `out` (50 m), on ANUGA's finer terrain."""
    with open(_state_path(out), encoding="utf-8") as f:
        x0, _y0, _x1, y1 = json.load(f)["final_bounds"]
    g = SyntheticTerrain().read(BED, cell)
    row, col = (np.floor(v / 50.0).astype(int) for v in (y1 - g.y_centers(), g.x_centers() - x0))
    return cells[np.ix_(row, col)]


def _wse(r):
    return np.load(os.path.splitext(r.res.final["wse"])[0] + ".npy")


def _state_path(out):
    return os.path.join(out, wf.MODEL_FOLDER, wf.STATE_FILE)


def _make_old(out, *warnings):
    """Turn the checkpoint in `out` into one of a version before 3.195.0."""
    with open(_state_path(out), encoding="utf-8") as f:
        s = json.load(f)
    s = {k: v for k, v in s.items() if k in OLD_STATE_KEYS}
    s["warnings"] = [w for w in s.get("warnings") or [] if not _of_the_burn(w)] + list(warnings)
    assert s["lisflood_done"] is True
    with open(_state_path(out), "w", encoding="utf-8") as f:
        json.dump(s, f)


def _is_applied(r, cells, source=None):
    """The report says the burn was applied, counts exactly these cells, and warns of nothing."""
    assert cells > 0
    assert r.burn["applied"] is True, r.burn
    assert r.burn["raised_cells"] == cells, (r.burn, cells)
    assert abs(r.burn["mean_raise_ft"] - RAISE_M / 0.3048) < 0.02, r.burn
    assert "{} road / rail cells raised".format(cells) in r.rep["summary"]["crest_burn"]
    assert r.warnings == [], r.warnings
    if source:
        assert source in r.burn["source"], r.burn
        assert source in r.rep["summary"]["crest_burn"], r.rep["summary"]["crest_burn"]


def _is_told(r, some, every):
    """The report warns of the road cells without 1 m ground: by number, or, when there was none
    at all, that the burn was not applied."""
    if not some:
        return _is_not_applied(r)
    assert r.burn["applied"] is True and r.burn["raised_cells"] == some, r.burn
    assert len(r.warnings) == 1 and "Resume off" in r.warnings[0], r.warnings
    assert r.rep["warnings"][0] == r.warnings[0], r.rep["warnings"]     # the first ones are shown
    for n in (every - some, every):
        assert re.search(r"(?<![\d.]){}(?![\d.]\d)".format(n), r.warnings[0]), (n, r.warnings)


def _is_not_applied(r, why=None):
    """The report says the burn was not applied, counts nothing, and says so once."""
    assert r.burn["applied"] is False, r.burn
    assert not r.burn.get("raised_cells"), r.burn
    assert "cells raised" not in str(r.rep["summary"].get("crest_burn", "")), r.rep["summary"]
    assert len(r.warnings) == 1 and "not applied" in r.warnings[0], r.warnings
    assert r.rep["warnings"][0] == r.warnings[0], r.rep["warnings"]
    if why:
        assert why in r.warnings[0], r.warnings


def _north(x, y):                    # half of the road
    return y > 0.0


def _nowhere(x, y):                  # the DEM of another dam
    return np.zeros(x.shape, dtype=bool)


# ------------------------------------------------------------ 1-3, 9: Resume, finished flood --
@test
def crest_burn_resume_says_that_the_flood_it_loads_has_no_raised_roads():
    # the 1 m ground could not be read, or there was no source at all; now it can be read. The
    # flood is still the one without raised roads: that is what 3.191.0 did not say
    for first, why in ((_Fine(down=True), DOWN), (None, NO_SOURCE)):
        d = tempfile.mkdtemp(prefix="ndbr_cbground_")
        try:
            out = os.path.join(d, "T1")
            a = _run(out, first, **BASELINE)
            assert a.folders == ["lisflood", "lisflood_base"] and _n(a.passes[0].ground) == 0
            _is_not_applied(a, why)
            fine = _Fine()
            b = _run(out, fine, **BASELINE)
            assert b.folders == [] and fine.calls == 0, (b.folders, fine.calls)
            _is_not_applied(b, why)
            assert "Resume off" in b.warnings[0], b.warnings
            assert np.array_equal(_wse(a), _wse(b), equal_nan=True)
            assert "dem_edits" not in b.rep, b.rep["dem_edits"]
            # with Resume off, as it says, the flood gets its roads
            c = _run(out, fine, resume=False, **BASELINE)
            assert c.folders == ["lisflood", "lisflood_base"]
            _is_applied(c, _n(c.passes[0].ground), fine.label)
        finally:
            shutil.rmtree(d, True)


@test
def crest_burn_resume_keeps_a_flood_without_the_burn_while_there_is_no_1_m_ground():
    for first, then, why in ((_Fine(down=True), _Fine(down=True), DOWN), (None, None, NO_SOURCE),
                             (_Fine(down=True), None, None), (None, _Fine(down=True), None)):
        d = tempfile.mkdtemp(prefix="ndbr_cbground_")
        try:
            a = _run(os.path.join(d, "T1"), first)
            assert a.folders == ["lisflood"] and _n(a.passes[0].ground) == 0
            _is_not_applied(a, why)
            b = _run(os.path.join(d, "T1"), then)
            assert b.folders == [], b.folders           # nothing better to be had: loaded
            _is_not_applied(b, why)
            assert np.array_equal(_wse(a), _wse(b), equal_nan=True)
        finally:
            shutil.rmtree(d, True)


@test
@_folder
def crest_burn_resume_reports_the_flood_it_loads_not_the_source_of_today(out):
    a = _run(out, _Fine(label="the first DEM"), **BASELINE)
    n = _n(a.passes[0].ground)
    _is_applied(a, n, "the first DEM")
    # unreadable now, gone now, and another DEM that would raise the roads twice as far
    for now in (_Fine(down=True), None, _Fine(raise_m=2 * RAISE_M, label="another DEM")):
        b = _run(out, now, **BASELINE)
        assert b.folders == [], (now, b.folders)
        _is_applied(b, n, "the first DEM")
        assert np.array_equal(_wse(a), _wse(b), equal_nan=True), now
        assert "dem_edits" not in b.rep, b.rep["dem_edits"]


@test
@_folder
def crest_burn_resume_does_not_ask_for_the_1_m_ground_of_a_flood_that_has_it(out):
    k = {"road_lines": [], "crest_burn_lines": ROAD}
    a = _run(out, _Fine(), **k)
    fine = _Fine()                                      # a new session: nothing read yet
    b = _run(out, fine, **k)
    assert b.folders == []
    _is_applied(b, _n(a.passes[0].ground), fine.label)
    assert fine.calls == 0, fine.calls


@test
@_folder
def crest_burn_resume_checks_the_crossings_on_the_ground_of_the_flood(out):
    # with road lines the run also looks for crossings that are still blocked, and it reads the
    # model ground for that before the checkpoint is loaded: the flood's own ground, once more
    a = _run(out, _Fine())
    assert a.rep["crossing_check"]
    for fine in (_Fine(), _Fine(down=True)):
        b = _run(out, fine)
        assert b.folders == []
        _is_applied(b, _n(a.passes[0].ground), fine.label)
        assert b.rep["crossing_check"] == a.rep["crossing_check"]
        assert fine.calls == 0, fine.calls


@test
@_folder
def crest_burn_resume_keeps_the_crossing_check_of_a_flood_whose_domain_grew(out):
    # the check reads the FIRST domain, not the one the flood in the checkpoint ended on
    def grows():
        e = _Engine()
        e.reach_m = lambda n: 1e6 if n == 1 else 800.0
        return e
    for i, (first, now) in enumerate(((_Fine(down=True), _Fine()), (_Fine(), _Fine(down=True)))):
        a = _run("{}_{}".format(out, i), first, grows(), max_iterations=2)
        assert a.folders == ["lisflood"] * 2 and a.rep["crossing_check"]
        b = _run("{}_{}".format(out, i), now, max_iterations=2)
        assert b.folders == [] and now.calls == 0, (b.folders, now.calls)
        assert b.rep["crossing_check"] == a.rep["crossing_check"], i
        assert "errors" not in b.burn, b.burn


# --------------------------------------------------------------------- Resume, half the road --
@test
@_folder
def crest_burn_resume_says_how_much_of_the_road_the_flood_has(out):
    every = _n(_run(out + "_all", _Fine()).passes[0].ground)
    a = _run(out, _Fine(_north))
    some = _n(a.passes[0].ground)
    assert 0 < some < every
    _is_told(a, some, every)
    # the same half, nothing at all, and the whole road: the flood has what it has
    for now in (_Fine(_north), _Fine(down=True), None, _Fine()):
        b = _run(out, now)
        assert b.folders == [], (now, b.folders)
        _is_told(b, some, every)
        assert np.array_equal(_wse(a), _wse(b), equal_nan=True)


# --------------------------------------------------------------------------- 4, 5: one run --
@test
@_folder
def crest_burn_the_baseline_runs_on_the_ground_of_the_flood(out):
    # the 1 m ground cannot be read until the flood has run, then it can
    fine, engine = _Fine(down=True), _Engine()
    engine.after = lambda folder: setattr(fine, "down", False)
    r = _run(out, fine, engine, **BASELINE)
    assert r.folders == ["lisflood", "lisflood_base"] and fine.failed
    flood, base = (p.ground for p in r.passes)
    assert _n(flood) == 0
    assert np.array_equal(flood, base), "{} road cells raised in the baseline only".format(
        _n(base))
    _is_not_applied(r, DOWN)
    assert "dem_edits" not in r.rep, r.rep["dem_edits"]         # no cell was edited either


@test
@_folder
def crest_burn_anuga_runs_on_the_ground_of_the_flood(out):
    fine, engine, anuga = _Fine(down=True), _Engine(), _Anuga()
    engine.after = lambda folder: setattr(fine, "down", False)
    r = _run(out, fine, engine, anuga=anuga, tier=wf.TIER_BOTH)
    assert r.folders == ["lisflood"] and len(anuga.runs) == 1
    assert _n(r.passes[0].ground) == 0
    assert _n(anuga.runs[0].bed) == 0, _n(anuga.runs[0].bed)
    _is_not_applied(r, DOWN)


@test
@_folder
def crest_burn_the_later_stages_get_the_roads_the_flood_got_and_no_more(out):
    # the south of the 1 m ground cannot be read until the flood has run, then it can
    fine, engine, anuga = _Fine(south_down=True), _Engine(), _Anuga(bed_cell=10.0)
    engine.after = lambda folder: setattr(fine, "south_down", False)
    r = _run(out, fine, engine, anuga=anuga, tier=wf.TIER_BOTH, **BASELINE)
    assert r.folders == ["lisflood", "lisflood_base"] and len(anuga.runs) == 2
    flood, base = (p.ground for p in r.passes)
    some, north = _half(flood)
    assert some == north > 0
    assert np.array_equal(flood, base), (_half(flood), _half(base))
    # ANUGA's terrain has the roads it has beside a whole flood, but for the cells this one lacks
    whole = _Anuga(bed_cell=10.0)
    w = _run(out + "_whole", _Fine(), anuga=whole, tier=wf.TIER_BOTH, **BASELINE)
    plain = SyntheticTerrain().read(BED, 10.0).data
    lacks = _on_bed(out, _raised(w.passes[0].ground) & ~_raised(flood))
    want = (whole.runs[0].fine - plain > 0.01) & ~lacks
    assert 0 < want.sum() < _bed_raised(whole.runs[0].fine)[0]
    for run in anuga.runs:                              # breach and no-breach
        assert np.array_equal(run.fine - plain > 0.01, want), (_bed_raised(run.fine), want.sum())
    _is_told(r, some, r.burn["cells_checked"])


@test
def crest_burn_a_road_the_flood_has_keeps_its_length_on_a_grid_that_does_not_nest():
    # the road runs 3 m inside its flood cells; the 12 m cells it crosses have their centres in
    # the next flood column, where there is no road. The flood lacks one cell, y = 250 to 300
    road, plain = [[(503.0, -690.0), (503.0, 690.0)]], SyntheticTerrain()
    fine = _Fine(lambda x, y: (y < 250.0) | (y > 300.0))
    t = cb.CrestBurnTerrain(plain, road, fine)
    t.arm()
    flood = t.hold(t.read((-800.0, -800.0, 1600.0, 800.0), 50.0))
    assert (flood["stats"]["raised"], flood["stats"]["fine_missing"]) == (27, 1)
    fine.covers = None                                  # it can be read when the bed is
    for ground in (flood, cb.unpack_ground(json.loads(json.dumps(cb.pack_ground(flood))))):
        t = cb.CrestBurnTerrain(plain, road, fine)
        t.arm()
        t.flood = ground
        g = t.read(BED, 12.0)
        up = g.data - plain.read(BED, 12.0).data > 0.01
        y = g.y_centers()[~up.any(axis=1)]
        assert up.sum() == 96 and y.tolist() == [294.0, 282.0, 270.0, 258.0], (up.sum(), y)


@test
@_folder
def crest_burn_an_anuga_without_roads_is_told_beside_a_flood_that_lacks_some(out):
    # ANUGA gives the final maps. The flood has the north of the road; for ANUGA the 1 m ground
    # is gone altogether, or it lacks the south there too
    def counts(r):
        found = re.search(r"([\d,]+) of the ([\d,]+) road and rail cells of the finer terrain "
                          r"ANUGA reads", r.warnings[0])
        n, m = (int(v.replace(",", "")) for v in found.groups())
        assert r.burn["anuga_terrain_without_1m_ground"].startswith("{} of {} ".format(n, m))
        return n, m
    for gone in (True, False):
        fine, engine, anuga = _Fine(_north), _Engine(), _Anuga(bed_cell=10.0)
        engine.after = lambda folder: setattr(fine, "down", gone)
        for again in range(2):
            at = "{}_{}".format(out, gone)
            r = _run(at, fine, engine, anuga=anuga, tier=wf.TIER_BOTH)
            if not again:
                some, every = _n(r.passes[0].ground), r.burn["cells_checked"]
                assert (_bed_raised(anuga.runs[0].fine)[0] == 0) is gone
            _is_told(r, some, every)
            n, m = counts(r)
            assert (n == m) is gone and 0 < n <= m and (DOWN in r.warnings[0]) is gone, r.warnings


@test
def crest_burn_a_road_cell_that_anuga_reads_twice_counts_once():
    # crest profiles are read before the bed, in windows that overlap it, some at another cell
    state = types.SimpleNamespace(data={})
    state.save = lambda **k: state.data.update(k)
    fine = _Fine(down=True)
    for down, want in ((True, [120, 120, "OSError: " + DOWN]), (False, "")):
        fine.down = down
        t = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, fine)
        t.arm()
        read = wf._anuga_bed(lambda who, b, c: t.read(b, c), t, state, "anuga")
        for bounds, cell in (((400.0, -100.0, 600.0, 100.0), 5.0),
                             ((400.0, -100.0, 600.0, 100.0), 10.0),
                             ((0.0, 0.0, 1200.0, 600.0), 10.0), ((0.0, -600.0, 1200.0, 0.0), 10.0)):
            read(bounds, cell)
        assert state.data["anuga_road_gaps"] == {"anuga": want}, state.data
    json.dumps(state.data)


@test
@_folder
def crest_burn_what_anugas_terrain_lacks_is_told_on_resume_too(out):
    # the 1 m ground is gone when ANUGA's finer terrain is read, after the flood got its roads
    def told(r):
        assert r.burn["applied"] is True and len(r.warnings) == 1, (r.burn, r.warnings)
        assert "ANUGA" in r.warnings[0] and DOWN in r.warnings[0], r.warnings
        assert r.rep["warnings"][0] == r.warnings[0], r.rep["warnings"]
    fine, engine, both = _Fine(), _Engine(), dict(tier=wf.TIER_BOTH)
    engine.after = lambda folder: setattr(fine, "down", True)
    anuga = _Anuga(bed_cell=10.0)
    anuga.stop = True                    # the session ends while the worker goes on
    try:
        _run(out, fine, engine, anuga=anuga, **both)
        assert False, "the first session should have ended"
    except lf.Cancelled:
        pass
    assert _bed_raised(anuga.runs[0].fine) == (0, 0)
    fine.down = False
    for _again in range(2):              # the worker's result is taken over, then loaded
        anuga = _Anuga(bed_cell=10.0)
        r = _run(out, fine, anuga=anuga, **both)
        assert r.folders == [] and anuga.runs[0].adopted and anuga.runs[0].fine is None
        told(r)
    # read again, by a run that starts anew: nothing is missing now
    anuga = _Anuga(bed_cell=10.0)
    r = _run(out, fine, anuga=anuga, resume=False, **both)
    assert _bed_raised(anuga.runs[0].fine)[0] > 0
    _is_applied(r, _n(r.passes[0].ground), fine.label)


@test
@_folder
def crest_burn_a_terrain_that_anuga_reads_again_is_judged_again(out):
    # the 1 m ground was gone when ANUGA started; that worker died, and now it can be read
    fine, engine, both = _Fine(), _Engine(), dict(tier=wf.TIER_BOTH)
    engine.after = lambda folder: setattr(fine, "down", True)
    anuga = _Anuga(bed_cell=10.0)
    anuga.died = True
    try:
        _run(out, fine, engine, anuga=anuga, **both)
        assert False, "the first session should have ended"
    except lf.Cancelled:
        pass
    assert _bed_raised(anuga.runs[0].fine) == (0, 0)
    fine.down, anuga = False, _Anuga(bed_cell=10.0)
    r = _run(out, fine, anuga=anuga, **both)
    assert r.folders == [] and _bed_raised(anuga.runs[0].fine)[0] > 0
    assert r.burn["applied"] is True and r.warnings == [], r.warnings


@test
def crest_burn_a_held_ground_stays_when_the_source_changes():
    bounds, plain = (-800.0, -800.0, 1600.0, 800.0), SyntheticTerrain()
    fine = _Fine(fail_next=1)                           # one of the road's two blocks fails
    t = cb.CrestBurnTerrain(plain, ROAD, fine)
    t.arm()
    g = t.read(bounds, 50.0)
    assert int((g.data - plain.read(bounds, 50.0).data > 0.01).sum()) == 14
    assert t.hold(g) is t.ground(g)
    fine.raise_m = 3.0
    assert np.array_equal(t.read(bounds, 50.0).data, g.data)


@test
@_folder
def crest_burn_an_early_read_that_fails_does_not_count_against_the_flood(out):
    # the first read of the burned ground is the check of blocked crossings, not the flood
    fine = _Fine(fail_next=1)
    r = _run(out, fine)
    assert fine.failed == 1 and fine.calls > 1 and r.folders == ["lisflood"]
    _is_applied(r, _n(r.passes[0].ground), fine.label)


@test
@_folder
def crest_burn_the_last_pass_is_the_flood_the_report_speaks_of(out):
    # pass 1 has no 1 m ground and reaches the edge; pass 2, on the larger domain, has it
    def grows():
        e = _Engine()
        e.reach_m = lambda n: 1e6 if n == 1 else 800.0
        return e
    plain = _run(out + "_plain", None, grows(), crest_burn=False, max_iterations=2).passes
    fine, engine = _Fine(down=True), grows()
    engine.after = lambda folder: setattr(fine, "down", False)
    r = _run(out, fine, engine, max_iterations=2)
    assert r.folders == ["lisflood"] * 2 and plain[0].ground.shape != plain[1].ground.shape
    assert _n(r.passes[0].ground, plain[0].ground) == 0
    _is_applied(r, _n(r.passes[1].ground, plain[1].ground), fine.label)


# ------------------------------------------------------------------ 6: an older checkpoint --
@test
def crest_burn_an_old_checkpoint_is_judged_by_the_deck_of_its_flood():
    # the checkpoint does not say what the flood ran on; the engine's own input file does
    every = None
    for first in (_Fine(), _Fine(down=True), _Fine(_north)):
        d = tempfile.mkdtemp(prefix="ndbr_cbground_")
        try:
            out, fine = os.path.join(d, "T1"), _Fine()
            a = _run(out, first)
            n = _n(a.passes[0].ground)
            every = every or n                          # the first one has the whole road
            _make_old(out)
            for _again in range(2):                     # judged, then kept with the checkpoint
                b = _run(out, fine)
                assert b.folders == [], b.folders
                if n == every:
                    _is_applied(b, every, fine.label)
                else:
                    _is_told(b, n, every)
                most = [c["max_raise_m"] for c in b.burn["by_cell_m"].values()]
                assert np.allclose(most, RAISE_M if n else 0.0, atol=0.01), most
                assert np.array_equal(_wse(a), _wse(b), equal_nan=True)
                fine = _Fine(down=True) if first.down is False else fine
        finally:
            shutil.rmtree(d, True)


@test
def crest_burn_an_old_checkpoint_is_not_judged_by_the_1_m_ground_of_today():
    # the flood has its whole road, or its north half; the 1 m ground has changed since
    other = dict(raise_m=2 * RAISE_M, label="another DEM")
    for first in (None, _north):
        for now in (_Fine(_north), _Fine(south_down=True), _Fine(down=True), None,
                    _Fine(**other), _Fine(_north, fallback=_Fine(label="stand-in 3DEP")),
                    _Fine(_nowhere, fallback=_Fine(label="stand-in 3DEP", **{"raise_m": 1.0}))):
            d = tempfile.mkdtemp(prefix="ndbr_cbground_")
            try:
                out = os.path.join(d, "T1")
                a = _run(out, _Fine(first))
                n = _n(a.passes[0].ground)
                # a Resume while there was no source has left its warning in the checkpoint
                _make_old(out, *([OLD_WARNING] if now is None or now.down else []))
                every = a.burn["cells_checked"]
                for _again in range(2):
                    b = _run(out, now)
                    assert b.folders == [], b.folders
                    if n == every:
                        _is_applied(b, n)
                    else:
                        _is_told(b, n, every)
                        assert abs(b.burn["mean_raise_ft"] - RAISE_M / 0.3048) < 0.02, b.burn
                    assert np.allclose(_wse(a), _wse(b), atol=0.005, equal_nan=True)
                    # a version before 3.195.0 never filled a local DEM from 3DEP
                    assert b.burn["cells_from_3dep_fallback"] == 0, b.burn
                    assert "3DEP" not in b.burn["source"], b.burn
                    assert "another" not in b.burn["source"], b.burn
            finally:
                shutil.rmtree(d, True)


@test
def crest_burn_a_warning_of_another_pass_does_not_overrule_the_deck():
    # 3.191.0 saved "not applied" with a flood that has its roads: the source was set up only
    # before the last pass, or a later Resume had none
    for now in (_Fine(), _Fine(down=True), None):
        d = tempfile.mkdtemp(prefix="ndbr_cbground_")
        try:
            out = os.path.join(d, "T1")
            a = _run(out, _Fine())
            _make_old(out, OLD_WARNING)
            for _again in range(2):
                b = _run(out, now)
                assert b.folders == [], b.folders
                _is_applied(b, _n(a.passes[0].ground))
                assert np.allclose(_wse(a), _wse(b), atol=0.005, equal_nan=True)
        finally:
            shutil.rmtree(d, True)


@test
def crest_burn_other_changes_of_a_road_cell_are_not_taken_for_a_burn():
    # culverts are cut through a road, and a raised dam crest lifts the road on the dam
    from nd_breach_runner.core import structures as sm
    culverts = [sm.Structure(sm.KIND_CULVERT, np.array([(440.0, y), (610.0, y)]), 3.0, 3.0,
                             invert_up_m=554.0, invert_dn_m=554.0, name="C{:g}".format(y))
                for y in (-275.0, 325.0)]
    line = ((0.0, -380.0), (0.0, 380.0))
    at = {"dam_line": line, "inflow_xy": (80.0, 0.0)}
    for name, more, plain, sign in (
            ("culverts", {"structures": culverts}, _plain(), -1.0),
            ("crest", dict(at, raise_crest=True, road_lines=ROAD + [list(line)]), _plain(**at),
             1.0)):
        for first in (_Fine(down=True), _Fine()):
            d = tempfile.mkdtemp(prefix="ndbr_cbground_")
            try:
                out = os.path.join(d, "T1")
                a = _run(out, first, **more)
                assert (sign * (a.passes[0].ground - plain) > 0.05).any(), name
                _make_old(out)
                b = _run(out, _Fine(), **more)
                assert b.folders == [], (name, b.folders)
                if first.down:
                    _is_not_applied(b)
                else:
                    assert b.burn["raised_cells"] == a.burn["raised_cells"], (name, b.burn)
                    assert b.burn["applied"] is True and b.warnings == [], b.warnings
                    # the 1 m ground cannot be read today: a cell that was cut is not missing
                    _make_old(out)
                    b = _run(out, _Fine(down=True), **more)
                    assert b.burn["applied"] is True and b.warnings == [], (name, b.warnings)
            finally:
                shutil.rmtree(d, True)


@test
@_folder
def crest_burn_what_stands_on_a_road_cell_is_told_from_the_road(out):
    # a building stands on top of the road in the deck of an old flood; a dam crest that is
    # raised to the top of dam does not: here the road on the dam is a little higher still
    from nd_breach_runner.core.conditioning import BuildingRaise, Edits
    house = BuildingRaise(np.array([(505.0, 305.0), (545.0, 305.0), (545.0, 345.0),
                                    (505.0, 345.0)]), 3.0)
    line = ((0.0, -380.0), (0.0, 380.0))

    def on_the_dam(x, y):
        return np.where(np.abs(x) < 60.0, TOP_M + 0.2 - RAISE_M, valley(x, y))
    for name, ground, more in (
            ("house", valley, {"edits": Edits(buildings=[house])}),
            ("crest", on_the_dam, {"dam_line": line, "inflow_xy": (80.0, 0.0), "raise_crest": True,
                                   "road_lines": ROAD + [list(line)]})):
        more = dict(BASELINE, **more)
        for i, today in enumerate((_Fine(ground=ground), _Fine(down=True),
                                   _Fine(ground=ground, raise_m=RAISE_M + 0.1))):
            at, engine = "{}_{}{}".format(out, name, i), _Engine()
            engine.after = lambda folder, e=engine: setattr(e, "stopped", True)
            try:                                        # the user stops it in the no-breach flood
                _run(at, _Fine(ground=ground), engine, **more)
                assert False, "the first session should have ended"
            except lf.Cancelled:
                pass
            flood = engine.passes[0].ground
            with open(_state_path(at), encoding="utf-8") as f:
                was = json.load(f)["crest_burn"]["stats"]
            _make_old(at)
            b = _run(at, today, **more)
            assert b.folders == ["lisflood_base"], b.folders
            off = np.abs(b.passes[0].ground - flood).max()
            assert off < 0.003, (name, i, off)
            assert b.burn["applied"] is True and b.warnings == [], (name, b.warnings)
            assert b.burn["raised_cells"] == was["raised"], (name, i, b.burn, was)
            assert abs(b.burn["mean_raise_ft"] - was["mean_raise_m"] / 0.3048) < 0.02, (name, i)


@test
@_folder
def crest_burn_an_old_checkpoint_says_what_is_known_of_a_road_cell_that_is_not_raised(out):
    # it should stand higher by the 1 m ground of today, or that cannot be read either
    a = _run(out, _Fine(_north))
    for today, said in ((_Fine(), cb.NOT_READ), (_Fine(down=True), cb.NOT_SEEN)):
        _make_old(out)
        b = _run(out, today)
        _is_told(b, a.burn["raised_cells"], a.burn["cells_checked"])
        assert said in b.warnings[0], b.warnings


@test
def crest_burn_an_old_checkpoint_without_its_deck_is_not_known():
    def gone(deck):
        os.remove(deck)

    def newer(deck):                     # a pass that was stopped wrote it after the results
        t = os.path.getmtime(os.path.join(os.path.dirname(deck), "results", "run.max")) + 60.0
        os.utime(deck, (t, t))
    for what in (gone, newer):
        d = tempfile.mkdtemp(prefix="ndbr_cbground_")
        try:
            out = os.path.join(d, "T1")
            _run(out, _Fine())
            _make_old(out)
            what(os.path.join(out, wf.MODEL_FOLDER, "lisflood", "run.dem.asc"))
            for _again in range(2):
                b = _run(out, _Fine())
                assert b.folders == [] and b.burn["applied"] is None, (b.folders, b.burn)
                assert not b.burn.get("raised_cells"), b.burn
                assert len(b.warnings) == 1 and "not known" in b.warnings[0], b.warnings
                assert "Resume off" in b.warnings[0], b.warnings
        finally:
            shutil.rmtree(d, True)


@test
@_folder
def crest_burn_an_old_checkpoint_that_said_it_had_no_source_is_believed(out):
    _run(out, None)
    _make_old(out, OLD_WARNING)
    for now in (_Fine(down=True), _Fine()):
        b = _run(out, now)
        assert b.folders == [], b.folders
        _is_not_applied(b)
        assert OLD_WARNING not in b.warnings
    # its deck is gone: that warning is all there is
    _make_old(out, OLD_WARNING)
    os.remove(os.path.join(out, wf.MODEL_FOLDER, "lisflood", "run.dem.asc"))
    _is_not_applied(_run(out, _Fine()))


@test
def crest_burn_an_old_checkpoint_is_kept_with_a_warning_when_nobody_can_tell():
    # its deck has no raised road, and whether one stands above its cell cannot be read now
    for first in (_Fine(down=True),):
        for now in (_Fine(down=True), None, _Fine(_nowhere)):
            d = tempfile.mkdtemp(prefix="ndbr_cbground_")
            try:
                out = os.path.join(d, "T1")
                _run(out, first)
                _make_old(out)
                for _again in range(2):                 # it does not get better by loading it
                    b = _run(out, now)
                    assert b.folders == [], b.folders
                    assert b.burn["applied"] is not True, b.burn
                    assert not b.burn.get("raised_cells"), b.burn
                    assert len(b.warnings) == 1 and "not known" in b.warnings[0], b.warnings
                    assert "no data" not in b.warnings[0].lower()       # batch_watch: a DEM gap
            finally:
                shutil.rmtree(d, True)


@test
@_folder
def crest_burn_the_warning_of_an_old_checkpoint_is_not_repeated(out):
    # a run without any 1 m source saved its warning with the flood; the end of the run writes
    # the one that is right today
    _run(out, None)
    _make_old(out, OLD_WARNING)
    b = _run(out, _Fine(down=True))
    assert b.folders == [] and not b.burn.get("raised_cells"), (b.folders, b.burn)
    assert len(b.warnings) == 1 and OLD_WARNING not in b.warnings, b.warnings


@test
@_folder
def crest_burn_an_old_checkpoint_is_kept_when_no_road_stands_above_its_cell(out):
    _run(out, None)
    _make_old(out, OLD_WARNING)
    b = _run(out, _Fine(raise_m=0.0))                   # the road is as low as its cell
    assert b.folders == [], b.folders
    assert b.warnings == [], b.warnings                 # nothing is missing from that flood
    assert not b.burn.get("raised_cells"), b.burn


# ------------------------------------------------------------- 7: a DEM that does not cover --
@test
def crest_burn_fills_what_the_dem_does_not_cover_from_3dep():
    bounds = (-800.0, -800.0, 1600.0, 800.0)
    plain = SyntheticTerrain().read(bounds, 50.0).data
    road = np.zeros(plain.shape, dtype=bool)
    road[2:30, 26] = True                               # x 500 to 550, y -700 to 700, 28 cells
    north = np.broadcast_to(np.arange(32)[:, None] < 16, plain.shape)
    for covers, mine in ((_north, road & north), (_nowhere, road & False), (None, road)):
        usgs = _Fine(raise_m=3.0, label="stand-in 3DEP")
        fine = _Fine(covers, fallback=usgs)
        t = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, fine)
        t.arm()
        up = t.read(bounds, 50.0).data - plain
        assert np.allclose(up[mine], RAISE_M), up[mine]              # the DEM where it reaches
        assert np.allclose(up[road & ~mine], 3.0), up[road & ~mine]  # 3DEP everywhere else
        assert np.allclose(up[~road], 0.0)
        assert (usgs.calls > 0) == (covers is not None), usgs.calls  # only when it is needed
        filled = t.ground(t.read(bounds, 50.0))["stats"]["from_fallback"]
        assert filled == int((road & ~mine).sum()), filled
        calls = (fine.calls, usgs.calls)
        assert np.array_equal(t.read(bounds, 50.0).data - plain, up)
        assert (fine.calls, usgs.calls) == calls                     # read once, then kept


@test
def crest_burn_the_1_m_ground_lands_in_its_own_cells():
    # a grid whose first row and column lie inside a block, and a fallback for two gaps with
    # ground of the DEM between them
    plain = SyntheticTerrain()
    bounds = (200.0, -800.0, 1600.0, 850.0)
    base = plain.read(bounds, 50.0).data
    y = plain.read(bounds, 50.0).y_centers()
    ramp = _Fine(lambda x, yy: (np.abs(yy - 200.0) > 60.0) & (np.abs(yy - 500.0) > 60.0),
                 fallback=_Fine(raise_m=3.0, label="stand-in 3DEP"),
                 ground=lambda x, yy: valley(x, yy) + 0.001 * yy)
    t = cb.CrestBurnTerrain(plain, ROAD, ramp)
    t.arm()
    up = t.read(bounds, 50.0).data - base
    gap = ((np.abs(y - 200.0) <= 60.0) | (np.abs(y - 500.0) <= 60.0)) & (np.abs(y) < 690.0)
    want = np.where(np.abs(y) < 700.0, RAISE_M + 0.001 * y, 0.0)
    want[gap] = 3.0
    assert np.allclose(up[:, 6], want, atol=1e-6), (up[:, 6], want)
    assert np.allclose(np.delete(up, 6, axis=1), 0.0)


@test
def crest_burn_a_ground_comes_back_from_the_checkpoint_bit_for_bit():
    t = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, _Fine(_north, raise_m=1.0 / 3.0))
    t.arm()
    g = t.read((-800.0, -800.0, 1600.0, 800.0), 50.0)
    saved = json.loads(json.dumps(cb.pack_ground(t.ground(g))))
    back = cb.unpack_ground(saved)
    for k in ("cells", "z", "gaps"):
        assert len(back[k]) == 14 and back[k].tobytes() == t.ground(g)[k].tobytes(), k
    assert back["grid"] == t.ground(g)["grid"]
    for bad in (None, {}, dict(saved, cells="x"), dict(saved, grid=saved["grid"][:3] + [4, 4]),
                dict(saved, stats=dict(saved["stats"], raised=1)),
                dict(saved, stats=dict(saved["stats"], needed=1)),
                dict(saved, stats=dict(saved["stats"], fine_missing=1))):
        assert cb.unpack_ground(bad) is None, bad


@test
def crest_burn_a_web_source_that_is_down_is_asked_once_per_grid_and_gives_what_is_on_disk():
    # the road lies in two blocks, north and south of y = 0; each request costs 100 s when down
    bounds, plain = (-800.0, -800.0, 1600.0, 800.0), SyntheticTerrain()
    base = plain.read(bounds, 50.0).data
    fine = _Fine(down=True, remote=True)
    t = cb.CrestBurnTerrain(plain, ROAD, fine)
    t.arm()
    assert np.array_equal(t.read(bounds, 50.0).data, base) and fine.calls == 1, fine.calls
    assert t.errors == ["OSError: " + DOWN], t.errors     # said once, not for every block
    fine.down = False                                   # it answers again: the next read has it
    assert int((t.read(bounds, 50.0).data - base > 0.01).sum()) == 28
    # one half is on disk, whichever is read first
    for half in (lambda b: b[1] >= 0.0, lambda b: b[1] < 0.0):
        for own in (True, False):                       # the run's own source, and the fallback
            usgs = _Fine(down=True, remote=True, on_disk=half)
            t = cb.CrestBurnTerrain(plain, ROAD, usgs if own else _Fine(_nowhere, fallback=usgs))
            t.arm()
            g = t.read(bounds, 50.0)
            st = t.ground(g)["stats"]
            assert int((g.data - base > 0.01).sum()) == 14 and usgs.calls == 1, (st, usgs.calls)
            assert st["fine_missing"] == 14 and DOWN in t.ground(g)["error"], t.ground(g)
    # only the tiles under the road are on disk, and no more is asked for
    usgs = _Fine(down=True, remote=True, on_disk=lambda b: b[0] >= 500.0 and b[2] <= 550.0)
    for source in (usgs, _Fine(_nowhere, fallback=usgs)):
        t = cb.CrestBurnTerrain(plain, ROAD, source)
        t.arm()
        assert int((t.read(bounds, 50.0).data - base > 0.01).sum()) == 28 and usgs.calls == 0


@test
def crest_burn_a_3dep_that_is_down_reads_its_tiles_on_disk():
    need_osgeo()
    from osgeo import gdal, osr
    from nd_breach_runner.core.crestburn import ThreeDepSource
    from nd_breach_runner.damsuite import terrain_cache as TC
    d = tempfile.mkdtemp(prefix="ndbr_cbtiles_")
    try:
        urls = []

        def get(url):
            urls.append(url)
            raise OSError(DOWN)
        src = ThreeDepSource(d, "EPSG:5070", http_get=get, patient=True)
        src.sleep = lambda s: None
        src._box_5070 = lambda b: b
        cdir = TC.cache_dir(os.path.join(d, src.SD.TERRAIN), src.service["id"], src.CELL)
        os.makedirs(cdir)

        def put_tiles(box):
            for ix, iy, (x0, _y0, _x1, y1) in TC.tiles_for(box, src.CELL):
                n = TC.TILE_PX
                ds = gdal.GetDriverByName("GTiff").Create(TC.tile_path(cdir, ix, iy), n, n, 1,
                                                          gdal.GDT_Float32)
                ds.SetGeoTransform((x0, 1.0, 0.0, y1, 0.0, -1.0))
                srs = osr.SpatialReference()
                srs.ImportFromEPSG(5070)
                ds.SetProjection(srs.ExportToWkt())
                ds.GetRasterBand(1).Fill(321.0)
                ds = None
        box = (100.0, 100.0, 740.0, 740.0)
        put_tiles(box)
        z = src.max_grid(box, 10.0, (64, 64), offline=DOWN)
        assert np.allclose(z, 321.0) and not urls, urls
        # the next tile to the east is not there
        z = src.max_grid((1700.0, 100.0, 2340.0, 740.0), 10.0, (64, 64), offline=DOWN)
        assert np.allclose(z[:, :30], 321.0) and np.isnan(z[:, 30:]).all() and not urls, urls
        try:
            src.max_grid((9000.0, 9000.0, 9640.0, 9640.0), 10.0, (64, 64), offline=DOWN)
            assert False, "that tile is not on disk"
        except OSError as e:
            assert DOWN in str(e) and not urls, (e, urls)
        # a road half on that tile, read with a server that is down: that half is raised, by the
        # read that fails and by later ones, and as the filler of a local DEM
        for source in (src, _Fine(_nowhere, fallback=src)):
            t = cb.CrestBurnTerrain(SyntheticTerrain(lambda x, y: 320.0 + 0.0 * x),
                                    [[(105.0, 505.0), (3895.0, 505.0)]], source)
            t.arm()
            for bounds in ((0.0, 0.0, 4000.0, 1000.0), (0.0, 0.0, 5000.0, 1000.0)):
                g = t.read(bounds, 10.0)
                st = t.ground(g)["stats"]
                assert int((g.data > 320.5).sum()) == st["raised"] == 190, st
                assert st["fine_missing"] == 190 and DOWN in t.ground(g)["error"], t.ground(g)
            # once the other tile is there, the next grid gets all of the road
            east = (2100.0, 500.0, 2110.0, 510.0)
            put_tiles(east)
            st = t.ground(t.read(bounds, 10.0))["stats"]
            assert st["raised"] == 380 and st["fine_missing"] == 0, st
            for ix, iy, _tb in TC.tiles_for(east, src.CELL):
                os.remove(TC.tile_path(cdir, ix, iy))
        assert not [f for f in os.listdir(cdir) if f.endswith(".vrt")], os.listdir(cdir)
    finally:
        shutil.rmtree(d, True)


@test
def crest_burn_keeps_no_blocks_of_a_lattice_it_left():
    # growth to the west or north is no whole number of cells: another lattice each time
    t = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, _Fine())
    t.arm()
    for off in (0.0, 13.0, 27.0):
        t.read(tuple(v + off for v in (-800.0, -800.0, 1600.0, 800.0)), 50.0)
        t.read((0.0, -600.0, 1200.0, 600.0), 10.0)      # another cell size keeps its own
        assert len({k[1] for k in t._blocks}) == 2, sorted(t._blocks)


@test
def crest_burn_asks_a_3dep_that_does_not_answer_once_and_keeps_the_dem():
    # the road lies in two blocks of the 1 m read, and each failure costs 100 s of waiting
    usgs = _Fine(down=True, label="stand-in 3DEP")
    t = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, _Fine(lambda x, y: abs(y) < 400.0,
                                                            fallback=usgs))
    t.arm()
    bounds = (-800.0, -800.0, 1600.0, 800.0)
    up = t.read(bounds, 50.0).data - SyntheticTerrain().read(bounds, 50.0).data
    assert usgs.calls == 1, usgs.calls
    want = np.zeros(up.shape)
    want[8:24, 26] = RAISE_M
    assert np.allclose(up, want), (up > 0.1).sum()


@test
@_folder
def crest_burn_a_dem_that_covers_half_or_none_of_the_road_is_told(out):
    every, north = _half(_run(out + "_all", _Fine()).passes[0].ground)
    for i, covers in enumerate((_north, _nowhere)):
        # nothing to fill it with
        r = _run("{}_{}".format(out, i), _Fine(covers))
        some = _n(r.passes[0].ground)
        assert some == (0 if i else north), (some, north)
        _is_told(r, some, every)
        # 3DEP does not answer: the covered part is kept, and it is told just the same
        r = _run("{}_{}d".format(out, i), _Fine(covers, fallback=_Fine(down=True)))
        assert _n(r.passes[0].ground) == some
        _is_told(r, some, every)
        # 3DEP answers: the whole road is raised and there is nothing to tell
        r = _run("{}_{}f".format(out, i), _Fine(covers, fallback=_Fine(label="stand-in 3DEP")))
        assert _n(r.passes[0].ground) == every
        _is_applied(r, every)


@test
@_folder
def crest_burn_road_beyond_the_models_own_ground_is_not_missing(out):
    # the DEM of the run ends at y = 600 and so does the 1 m ground: no cell could be raised there
    def ends(x, y):
        return np.where(y < 600.0, valley(x, y), np.nan)
    r = _run(out, _Fine(ground=ends), terrain=SyntheticTerrain(ends))
    assert r.folders == ["lisflood"] and r.burn["applied"] is True, r.burn
    assert r.burn["raised_cells"] > 0 and r.warnings == [], (r.burn, r.warnings)


@test
@_folder
def crest_burn_a_folder_dem_short_of_the_road_is_filled_from_3dep(out):
    """The whole way: a 1 m GeoTIFF in <data folder>/dem, picked by pick_source."""
    need_osgeo()
    from osgeo import gdal, osr

    def folder(name, x0, y1, nx, ny):
        d = os.path.join(out + "_data", name)
        os.makedirs(os.path.join(d, "dem"))
        path = os.path.join(d, "dem", "one.tif")
        ds = gdal.GetDriverByName("GTiff").Create(path, nx, ny, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((x0, 1.0, 0.0, y1, 0.0, -1.0))
        s = osr.SpatialReference()
        s.ImportFromEPSG(26914)
        ds.SetProjection(s.ExportToWkt())
        X, Y = np.meshgrid(x0 + np.arange(nx) + 0.5, y1 - np.arange(ny) - 0.5)
        b = ds.GetRasterBand(1)
        b.WriteArray((valley(X, Y) + RAISE_M).astype(np.float32))
        b.SetNoDataValue(-9999)
        b.SetUnitType("m")
        b = ds = None
        return d, path
    half, half_dem = folder("half", 400.0, 800.0, 200, 800)          # the road north of y = 0
    none, _path = folder("none", 9000.0, 9000.0, 50, 50)             # another dam
    terrain = SyntheticTerrain()
    terrain.work_srs = "EPSG:26914"
    every, north = _half(_run(out + "_all", _Fine()).passes[0].ground)
    usgs = _Fine(raise_m=3.0)
    # it does not wait for a server that is down
    assert cb.pick_source("", terrain, "EPSG:26914", half)[0].fallback.patient is False
    with mock.patch.object(cb.ThreeDepSource, "max_grid",
                           lambda self, bounds, cell, shape: usgs.max_grid(bounds, cell, shape)):
        for name, d, some in (("half", half, north), ("none", none, 0)):
            r = _run("{}_{}".format(out, name), REAL, terrain=terrain, crest_burn_data_folder=d)
            up = r.passes[0].ground - _plain()
            assert _n(r.passes[0].ground) == every, (name, _n(r.passes[0].ground), every)
            assert int((up > 2.9).sum()) == every - some, name       # 3DEP only where it is needed
            assert r.burn["applied"] is True and r.burn["raised_cells"] == every, r.burn
            assert r.warnings == [], r.warnings
            assert r.burn["cells_from_3dep_fallback"] == every - some, r.burn
            assert cb.SRC_3DEP in r.burn["source"], r.burn
            # downloads off: nobody to ask, so it is told
            calls = usgs.calls
            r = _run("{}_{}_off".format(out, name), REAL, terrain=terrain,
                     crest_burn_data_folder=d, crest_burn_download=False)
            assert usgs.calls == calls and _n(r.passes[0].ground) == some
            _is_told(r, some, every)
        # a DEM the engineer names is taken at its word: no download, only the warning
        calls = usgs.calls
        r = _run(out + "_named", REAL, terrain=terrain, crest_burn_data_folder=none,
                 crest_burn_dem=half_dem)
        assert usgs.calls == calls and _n(r.passes[0].ground) == north
        _is_told(r, north, every)


# ---------------------------------------------------------------- 8: nothing to do with it --
@test
def crest_burn_off_or_without_roads_resumes_as_before():
    for k in ({"crest_burn": False}, {"road_lines": []}):
        d = tempfile.mkdtemp(prefix="ndbr_cbground_")
        try:
            out, fine = os.path.join(d, "T1"), _Fine()
            for old in (False, True):
                a = _run(out, fine, **dict(BASELINE, **k))
                assert a.folders == ([] if old else ["lisflood", "lisflood_base"]), (k, old)
                b = _run(out, fine, **dict(BASELINE, **k))
                assert b.folders == [] and a.warnings == b.warnings == [], (k, b.warnings)
                assert any("Results loaded from the checkpoint" in m for m in b.logs)
                assert np.array_equal(_wse(a), _wse(b), equal_nan=True)
                if "road_lines" in k:
                    assert b.burn["applied"] is False and "no road or rail" in b.burn["why"]
                else:
                    assert "crest_burn" not in b.rep
                _make_old(out)
            assert fine.calls == 0
        finally:
            shutil.rmtree(d, True)


@test
@_folder
def crest_burn_on_cells_too_fine_for_it_is_not_applied_and_not_a_fault(out):
    # cells this fine hold the road themselves; the 1 m ground is never read
    k = dict(cell_size_m=cb.MIN_CELL_M - 1.0, planning_cell_m=30.0, initial_length_mi=0.1,
             half_width_mi=0.05, road_lines=[[(200.0, -80.0), (200.0, 80.0)]],
             inflow_xy=(80.0, 0.0))                     # given: the search is slow at this cell
    fine = _Fine()
    for folders in (["lisflood"], []):                  # run, then resumed
        r = _run(out, fine, **k)
        assert r.folders == folders and fine.calls == 0, (r.folders, fine.calls)
        assert r.burn["applied"] is False and r.burn.get("why"), r.burn
        assert not r.burn.get("raised_cells") and r.warnings == [], (r.burn, r.warnings)


# ------------------------------------------------------------------------- ANUGA's ground --
@test
@_folder
def crest_burn_a_finished_anuga_is_kept_with_its_flood(out):
    # ANUGA ran on the ground of the flood, without the roads; that they could be raised now is
    # no reason to throw it away, neither a finished one nor a worker that went on by itself
    fine, both = _Fine(down=True), dict(tier=wf.TIER_BOTH)
    left = _Anuga()
    left.stop = True
    try:
        _run(out, fine, anuga=left, **both)
        assert False, "the first session should have ended"
    except lf.Cancelled:
        pass
    fine.down = False
    for reuse in (False, True):                         # the worker's result, then the finished one
        anuga = _Anuga()
        r = _run(out, fine, anuga=anuga, **both)
        assert r.folders == [] and len(anuga.runs) == 1, r.folders
        assert anuga.runs[0].adopted and anuga.runs[0].reuse is reuse
        assert np.array_equal(anuga.runs[0].bed, left.runs[0].bed)
        _is_not_applied(r, DOWN)


@test
def crest_burn_the_finer_ground_of_anuga_follows_the_flood():
    """ANUGA reads its bed at the DEM's own cell, another grid than the flood's."""
    fine = _Fine(down=True)
    t, plain = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, fine), SyntheticTerrain()
    flood, bed = ((-800.0, -800.0, 1600.0, 800.0), 50.0), ((0.0, -600.0, 1200.0, 600.0), 10.0)

    def raised(read):
        return int((t.read(*read).data - plain.read(*read).data > 0.01).sum())
    t.arm()
    assert raised(flood) == 0
    t.flood = t.hold(plain.read(*flood))
    fine.down = False
    calls = fine.calls
    assert raised(bed) == 0 and fine.calls == calls      # no roads in the flood: none here
    # a flood with its roads, and a bed that cannot get them
    t = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, fine)
    t.arm()
    assert raised(flood) > 0
    t.flood = t.hold(plain.read(*flood))
    fine.down = True
    assert raised(bed) == 0 and raised(flood) > 0
    for gaps, told in (({"anuga": [3, 120, DOWN], "anuga_base": ""}, True), ({"anuga": ""}, False),
                       (None, False)):
        rep, summ, warns = {}, {}, ["another"]
        wf._crest_burn_report(rep, summ, warns, t, gaps)
        assert rep["crest_burn"]["applied"] is True and warns[-1] == "another", (rep, warns)
        assert len(warns) == 1 + told, warns
        assert not told or ("ANUGA" in warns[0] and DOWN in warns[0]), warns


# ------------------------------------------------------------------------ the 1 m source --
@test
def crest_burn_a_gap_that_reads_zero_is_not_ground():
    # a mosaic of tiles without a no-data value gives 0 between its tiles, and an undeclared
    # no-data value a huge number: no ground, so 3DEP is asked, or the cells are counted
    class Mosaic(_Fine):
        gap = 0.0

        def max_grid(self, bounds, cell, shape):
            z = _Fine.max_grid(self, bounds, cell, shape)
            return np.where(np.isfinite(z), z, self.gap)

    bounds, base = (-800.0, -800.0, 1600.0, 800.0), SyntheticTerrain()
    plain = base.read(bounds, 50.0).data
    for gap in (0.0, -999.0, 3.4e38):
        for usgs in (None, _Fine(label="stand-in 3DEP")):
            m = Mosaic(_north, fallback=usgs)
            m.gap = gap
            t = cb.CrestBurnTerrain(base, ROAD, m)
            t.arm()
            g = t.read(bounds, 50.0)
            up, st = int((g.data - plain > 0.01).sum()), t.ground(g)["stats"]
            assert st["needed"] == 28 and st["skipped_over_max"] == 0, st
            assert (up, st["fine_missing"]) == ((14, 14) if usgs is None else (28, 0)), (gap, st)


@test
def crest_burn_one_block_that_fails_does_not_cost_the_others():
    # the road lies in two blocks of the 1 m read; the first one cannot be read
    bounds, plain = (-800.0, -800.0, 1600.0, 800.0), SyntheticTerrain()
    for usgs, want in ((None, 14), (_Fine(label="stand-in 3DEP"), 28)):
        fine = _Fine(fail_next=1, fallback=usgs)
        t = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, fine)
        t.arm()
        g = t.read(bounds, 50.0)
        assert int((g.data - plain.read(bounds, 50.0).data > 0.01).sum()) == want
        ground = t.ground(g)
        assert ground["stats"]["fine_missing"] == 28 - want
        assert (DOWN in ground["error"]) == (want < 28), ground["error"]


@test
def crest_burn_3dep_is_asked_for_the_missing_cells_only_and_once_when_it_is_down():
    asked = []

    class Usgs(_Fine):
        def max_grid(self, bounds, cell, shape):
            asked.append((bounds, shape))
            return _Fine.max_grid(self, bounds, cell, shape)
    # on whole cells, and off them as after the domain has grown to the west or north
    for off in (0.0, 13.0):
        bounds = tuple(v + off for v in (-800.0, -800.0, 1600.0, 800.0))
        plain = SyntheticTerrain().read(bounds, 50.0).data
        t = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, _Fine(
            lambda x, y: y < 500.0, fallback=Usgs(label="stand-in 3DEP")))
        t.arm()
        del asked[:]
        up = t.read(bounds, 50.0).data - plain > 0.01
        assert up.sum() == (29 if off else 28) and len(asked) == 1, (up.sum(), asked)
        assert asked[0][1] == (4, 1), asked              # y 500 to 690: four cells of one column
    # down: asked once in the whole run, on whatever grid
    usgs = _Fine(down=True, label="stand-in 3DEP")
    t = cb.CrestBurnTerrain(SyntheticTerrain(), ROAD, _Fine(_nowhere, fallback=usgs))
    t.arm()
    for b in ((-800.0, -800.0, 1600.0, 800.0), (-800.0, -800.0, 2400.0, 800.0)):
        ground = t.ground(t.read(b, 50.0))
        assert DOWN in ground["error"] and ground["stats"]["fine_missing"] == 28, ground
    assert usgs.calls == 1, usgs.calls


@test
def crest_burn_the_fallback_does_not_wait_for_a_server_that_is_down():
    need_osgeo()
    d = tempfile.mkdtemp(prefix="ndbr_cb3dep_")
    try:
        for patient, most in ((False, 2), (True, None)):
            urls, slept = [], []

            def get(url):
                urls.append(url)
                raise OSError(DOWN)
            src = cb.ThreeDepSource(d, "EPSG:26914", http_get=get, patient=patient)
            src.sleep = slept.append
            try:
                src.max_grid((600000.0, 5190000.0, 605120.0, 5195120.0), 20.0, (256, 256))
                assert False, "it cannot have been read"
            except Exception as e:
                assert DOWN in str(e), e
            assert slept == ([] if most else list(cb.RETRY_WAIT_S)), slept
            assert len(urls) == most if most else len(urls) > 8, len(urls)
    finally:
        shutil.rmtree(d, True)


@test
def crest_burn_a_dem_in_feet_with_a_vertical_datum_is_converted_once():
    need_osgeo()
    from osgeo import gdal, osr
    d = tempfile.mkdtemp(prefix="ndbr_cbfeet_")
    try:
        path, ft = os.path.join(d, "feet.tif"), 1200.0 / 3937.0
        ds = gdal.GetDriverByName("GTiff").Create(path, 100, 100, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((600000.0, 1.0, 0.0, 5190100.0, 0.0, -1.0))
        srs = osr.SpatialReference()
        srs.SetFromUserInput("EPSG:26914+6360")          # NAVD88 height (ftUS)
        ds.SetProjection(srs.ExportToWkt())
        ds.GetRasterBand(1).Fill(401.5 / ft)
        ds.GetRasterBand(1).SetUnitType("US survey foot")
        ds = None
        z = cb.FineSource(path, "EPSG:26914", ft).max_grid(
            (600000.0, 5190000.0, 600100.0, 5190100.0), 10.0, (10, 10))
        assert np.allclose(z, 401.5, atol=0.01), z
    finally:
        shutil.rmtree(d, True)


@test
@_folder
def crest_burn_a_dem_in_the_wrong_unit_is_not_applied(out):
    r = _run(out, _Fine(raise_m=900.0))                  # feet taken as metres
    assert _n(r.passes[0].ground) == 0
    _is_not_applied(r, "elevation unit")


# ------------------------------------------------------------- reads that stay plain --
@test
@_folder
def crest_burn_the_look_past_an_edge_reads_the_plain_dem(out):
    from nd_breach_runner.core import impacts as im
    seen = []

    def decide(rec, terrain_src, dem, depth, over, tol, ahead, cell, cancel=None):
        b = dem.bounds
        seen.append(int((terrain_src.read(b, cell).data
                         - SyntheticTerrain().read(b, cell).data > 0.01).sum()))
        return [], {e: {"edge_depth_ft": 1.0, "reason": "nothing there"} for e in over}
    e = _Engine()
    e.reach_m = lambda n: 1e6
    rec = im.Receptors()
    rec._append(np.array([[1e5, 1e5]]), "structure", ["1"], 0.0)
    with mock.patch.object(im, "edge_decisions", decide):
        r = _run(out, _Fine(), e, receptors=rec, max_iterations=2)
    assert seen and not any(seen), seen
    assert r.burn["raised_cells"] > 0, r.burn             # the flood itself has its roads


# --------------------------------------------------------------- Resume, an unfinished run --
@test
@_folder
def crest_burn_a_longer_clock_on_the_same_domain_keeps_the_ground(out):
    """A run stopped after its first pass goes on, on Resume, with a longer clock on the same
    domain: the ground stays that of the first pass, as it does without the stop (the rule for
    a flood that still spreads compares the two passes)."""
    fine = _Fine(down=True)
    a = _run(out, fine)
    with open(_state_path(out), encoding="utf-8") as f:
        s = json.load(f)
    s.update(lisflood_done=False, next_bounds=s["final_bounds"], next_it=1,
             next_sim_time=1.5 * s["final_sim_time"])
    with open(_state_path(out), "w", encoding="utf-8") as f:
        json.dump(s, f)
    fine.down = False
    b = _run(out, fine)
    assert b.folders == ["lisflood"]
    assert np.array_equal(a.passes[0].ground, b.passes[0].ground)
    _is_not_applied(b, DOWN)
