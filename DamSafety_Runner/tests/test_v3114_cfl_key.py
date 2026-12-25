"""3.114.0: Boann 8.0.0 / CFL 0.6 follow-ups (no model runs; LISFLOOD-FP is stubbed).

* The checkpoint key names the flood engine's CFL and Boann's version (workflow.engine_key), so
  RESUME does not reuse a checkpoint made at the pre-3.105.0 default (CFL 0.7). A checkpoint
  written before 3.114.0 is still read; it just does not match, and the dam starts over.
* A settings workbook that sets the run tool's CFL to 0.65 or more on an ACC-family engine is
  pointed out in the run log (lisflood.workbook_cfl_warning), never refused.
* The run's stats record the CFL it used (lisflood.run_cfl), also when the engine took its own
  default (acc_cfl was None then)."""
import importlib
import json
import os
import shutil
import tempfile

from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_v320 import _dam, _settings, fake_models


def _tmp():
    return tempfile.mkdtemp(prefix="ndbr_v3114_")


@test
def test_v3114_acc_family_and_the_cfl_a_run_uses():
    from nd_breach_runner.core import lisflood as lf
    fam = (lf.GPU_EXE, lf.GPU_SUBLI_EXE, "/x/lisflood")
    for exe in fam:
        assert lf.is_acc_family(exe, lf.SOLVER_ACC), exe
        assert lf.run_cfl(lf.LisfloodSettings(exe)) == 0.6, exe
        assert lf.run_cfl(lf.LisfloodSettings(exe, cfl=0.7)) == 0.7, exe
    for exe in (lf.GPU_FV_EXE, lf.GPU_FV2_EXE, lf.GPU_DG2_EXE, lf.GPU_SUBFV_EXE, lf.BUILTIN_EXE, ""):
        assert not lf.is_acc_family(exe, lf.SOLVER_ACC), exe
    assert not lf.is_acc_family("/x/lisflood", lf.SOLVER_FV2)
    # no CFL of their own: nothing recorded, as before (a shock engine caps its own)
    assert lf.run_cfl(lf.LisfloodSettings(lf.BUILTIN_EXE)) is None
    assert lf.run_cfl(lf.LisfloodSettings(lf.GPU_FV_EXE)) is None
    assert lf.run_cfl(lf.LisfloodSettings("/x/lisflood", solver=lf.SOLVER_FV2)) is None
    # the collapse threshold keeps LISFLOOD-FP's 0.7 when a run names no CFL (FV2 / MWDG2)
    assert lf.dt_collapse_s(10.0) == lf.dt_collapse_s(10.0, lf.DEFAULT_CFL)
    assert lf.boann_version() == lf.boann_info(lf.GPU_EXE)["version"] != ""


@test
def test_v3114_read_results_records_the_default_cfl():
    import numpy as np
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.core.breach import Hydrograph
    from nd_breach_runner.core.grid import Grid
    d = _tmp()
    try:
        ny, nx = 20, 30
        dem = Grid(np.full((ny, nx), 100.0), 0.0, ny * 10.0, 10.0)
        hy = Hydrograph(np.array([0.0, 600.0]), np.array([10.0, 0.0]), "t")
        res = os.path.join(d, "results")
        os.makedirs(res)
        dem.like(np.full((ny, nx), 1.0)).write_asc(os.path.join(res, "run.max"))
        dem.like(np.full((ny, nx), 101.0)).write_asc(os.path.join(res, "run.mxe"))
        with open(os.path.join(res, "run.mass"), "w") as f:
            f.write("Time Tstep MinTstep NumTsteps Area Vol Qin Hds Qout Qerror Verror "
                    "Rain-Inf+Evap\n")
        for exe, cfl, want, default in ((lf.GPU_EXE, None, 0.6, True),
                                        (lf.GPU_SUBLI_EXE, None, 0.6, True),
                                        (lf.GPU_EXE, 0.5, 0.5, False),
                                        (lf.BUILTIN_EXE, None, None, False)):
            s = lf.read_results(d, dem, lf.LisfloodSettings(exe, cfl=cfl), hy).stats
            assert s["acc_cfl"] == want and s["acc_cfl_default"] is default, (exe, cfl, s)
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def test_v3114_engine_key_names_the_cfl_and_boann_version():
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.core import workflow as wf
    bv = lf.boann_version()
    for exe in (lf.GPU_EXE, lf.GPU_SUBLI_EXE):
        # Boann 15: and the device it would run on here
        assert wf.engine_key(wf.RunSettings(lisflood_exe=exe)) == \
            {"flood_cfl": 0.6, "boann_version": bv, "boann_backend": lf.boann_plan(exe)[0]}, exe
        assert wf.engine_key(wf.RunSettings(lisflood_exe=exe, user_cfl=0.7))["flood_cfl"] == 0.7
    assert wf.engine_key(wf.RunSettings(lisflood_exe=lf.GPU_FV_EXE)) == \
        {"boann_version": bv, "boann_backend": lf.boann_plan(lf.GPU_FV_EXE)[0]}
    assert wf.engine_key(wf.RunSettings(lisflood_exe="/x/lisflood")) == {"flood_cfl": 0.6}
    st = wf.RunSettings(lisflood_exe="/x/lisflood")
    st.lisflood_solver = lf.SOLVER_FV2
    assert wf.engine_key(st) == {}
    assert wf.engine_key(wf.RunSettings(lisflood_exe=lf.BUILTIN_EXE)) == {}
    # key_settings itself is unchanged, so every other part of the key reads as before
    assert "flood_cfl" not in wf.key_settings(wf.RunSettings(lisflood_exe=lf.GPU_EXE))
    # the key moves for the ACC family and stays for the built-in engine
    dam = _dam()
    for exe, moves in ((lf.GPU_EXE, True), ("/x/lisflood", True), (lf.BUILTIN_EXE, False)):
        parts = wf.run_key_parts(dam, (0.0, 0.0), wf.RunSettings(lisflood_exe=exe), {"q": 1}, None)
        old = wf._hash(*parts[:5])
        assert (wf._hash(*parts) != old) is moves, exe
    # a Boann version change is a different key too
    a = wf.run_key_parts(dam, (0.0, 0.0), wf.RunSettings(lisflood_exe=lf.GPU_EXE), {}, None)
    b = [dict(p) if isinstance(p, dict) and "boann_version" in p else p for p in a]
    b[-1]["boann_version"] = "7.1.0"
    assert wf._hash(*a) != wf._hash(*b)


@test
def test_v3114_an_old_checkpoint_is_read_but_not_reused():
    """A dam run (stubbed LISFLOOD-FP) resumes from its own checkpoint; with the key of a
    pre-3.114.0 checkpoint in state.json it starts over and says why; a broken state.json is
    not a crash either."""
    from nd_breach_runner.core import workflow as wf
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    d = _tmp()
    try:
        out = os.path.join(d, "T1")

        def run():
            logs = []
            with fake_models():
                wf.run_dam(_dam(), (0.0, 0.0),
                           _settings(max_iterations=1, resume=True, products=False),
                           SyntheticTerrain(), npy_writer, out, log=logs.append)
            return logs
        run()
        path = os.path.join(out, wf.MODEL_FOLDER, wf.STATE_FILE)
        assert os.path.isfile(path), os.listdir(os.path.join(out, wf.MODEL_FOLDER))
        with open(path) as f:
            new_key = json.load(f)["key"]
        logs = run()
        assert any("Resuming from the checkpoint" in m for m in logs), logs[:20]
        # the same settings, keyed as 3.113.0 and earlier did (no engine part)
        st = _settings(max_iterations=1, resume=True, products=False)
        assert wf.engine_key(st) == {"flood_cfl": 0.6}          # LISFLOOD-FP ACC (stub exe)
        with open(path) as f:
            state = json.load(f)
        # rebuild the legacy key from the run's own parts: the new key without the engine part
        legacy = _legacy_key_like(wf, state, new_key, out)
        state["key"] = legacy
        with open(path, "w") as f:
            json.dump(state, f)
        assert wf._saved_checkpoint_key(os.path.join(out, wf.MODEL_FOLDER)) == legacy
        logs = run()
        assert not any("Resuming from the checkpoint" in m for m in logs)
        assert any("made before Runner 3.114.0" in m and "flood_cfl 0.6" in m for m in logs), \
            [m for m in logs if "checkpoint" in m.lower()]
        # a state.json that is not JSON: a fresh start, no crash
        with open(path, "w") as f:
            f.write("{not json")
        assert wf._saved_checkpoint_key(os.path.join(out, wf.MODEL_FOLDER)) is None
        logs = run()
        assert any("No matching checkpoint" in m for m in logs)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _legacy_key_like(wf, state, new_key, out):
    """The pre-3.114.0 key of the run that wrote `state`: run_key_parts is captured from the
    real run (wf._hash wrapped), and its first five parts hashed."""
    seen = []
    orig = wf._hash

    def spy(*parts):
        h = orig(*parts)
        if h == new_key:
            seen.append(parts)
        return h
    wf._hash = spy
    try:
        with fake_models():
            from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
            wf.run_dam(_dam(), (0.0, 0.0), _settings(max_iterations=1, resume=True, products=False),
                       SyntheticTerrain(), npy_writer, out, log=lambda m: None)
    finally:
        wf._hash = orig
    assert seen and len(seen[0]) == 6, [len(s) for s in seen]
    return orig(*seen[0][:5])


@test
def test_v3114_workbook_cfl_warning_rule():
    from nd_breach_runner.core import lisflood as lf
    w = lf.workbook_cfl_warning
    msg = w([("CFL", 0.7)], 0.7, lf.GPU_EXE, lf.SOLVER_ACC, "/x/old.xlsx")
    assert msg and "0.7" in msg and "0.6" in msg and "/x/old.xlsx" in msg and "overrides" in msg
    for exe in (lf.GPU_SUBLI_EXE, "/x/lisflood"):
        assert w([("CFL", 0.65)], 0.65, exe, lf.SOLVER_ACC), exe
    assert w([("CFL", 0.64)], 0.64, lf.GPU_EXE) is None                  # under the line
    assert w([("CFL", 0.7)], 0.5, lf.GPU_EXE) is None                    # the dialog changed it
    assert w([("CFL", 0.7)], None, lf.GPU_EXE) is None
    assert w([("THETA", 0.7)], 0.7, lf.GPU_EXE) is None                  # not the CFL row
    assert w([], 0.7, lf.GPU_EXE) is None and w(None, 0.7, lf.GPU_EXE) is None
    for exe in (lf.GPU_FV_EXE, lf.GPU_DG2_EXE, lf.BUILTIN_EXE):
        assert w([("CFL", 0.7)], 0.7, exe) is None, exe                  # not ACC family
    assert w([("CFL", 0.7)], 0.7, "/x/lisflood", lf.SOLVER_FV2) is None


@test
def test_v3114_run_tool_warns_when_the_workbook_sets_cfl():
    from nd_breach_runner.tests import fake_qgis as fq
    fq.install()
    import nd_breach_runner.algorithms as algs
    importlib.reload(algs)

    class FB:
        def __init__(self):
            self.warn = []

        def pushWarning(self, m):
            self.warn.append(m)

        def pushInfo(self, m):
            pass
    a = algs.RunDamAlgorithm()
    a.initAlgorithm()
    p = a.parameterDefinition("CFL")
    label = p.description() if callable(p.description) else p.description
    assert "0.6 ACC" in label and "~0.7" not in label, label
    ctx = fq.QgsProcessingContext()
    params = {"FLOOD_ENGINE": algs.FLOOD_ENGINES.index("gpu"), "CFL": 0.7}
    a._nd_applied = [("CFL", 0.7)]
    fb = FB()
    st = a.run_settings(params, ctx, need_models=False, feedback=fb)
    assert st.user_cfl == 0.7
    assert len(fb.warn) == 1 and "overrides" in fb.warn[0], fb.warn
    # the workbook says nothing about CFL, or the engine is shock-capturing: no warning
    for applied, eng in (([], "gpu"), ([("CFL", 0.7)], "gpu-fv")):
        a._nd_applied = applied
        fb = FB()
        a.run_settings(dict(params, FLOOD_ENGINE=algs.FLOOD_ENGINES.index(eng)), ctx,
                       need_models=False, feedback=fb)
        assert fb.warn == [], (applied, eng, fb.warn)
    # without feedback it still returns quietly
    a._nd_applied = [("CFL", 0.7)]
    a.run_settings(params, ctx, need_models=False)
    assert a._cfl_note
