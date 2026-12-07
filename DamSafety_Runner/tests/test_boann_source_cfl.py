"""The 'sourcecfl' keyword (Boann 6.13.0-8.x, Runner model.source_cfl).

The old ACC engine's step looked only at the deepest water, so a large point source overshot its
cell at CFL 0.7 and 'sourcecfl' bounded the step at the source cells. Boann 9.0.0's ACC counts the
step's inflow as the cell's water in its limiter (spec decision 2), so the source cell comes out
where the converged run has it at any CFL and the keyword is not needed: a deck with it runs
bit for bit as without it, and the log says so. Runner 3.135.0 retired its model.source_cfl and
model.acc_advection settings, which is checked here too.

The case: a single 500 m3/s source cell on a 10 m plain (the old engine put 5.0 m in the source cell
at CFL 0.7 against the converged 1.93 m at CFL 0.1)."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import engine as mfe
from nd_breach_runner.core.metalflood.cases import _inflow_deck, read_asc
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_boann_dry_skip import _need_cpu_build

N = 61
DX = 10.0
PEAK = 500.0          # m3/s into one 10 m cell
SRC = (N // 2, 3)


def _deck(folder, extra):
    z = 100.0 + 0.001 * DX * np.arange(N)[None, :] + np.zeros((N, 1))
    return _inflow_deck(folder, z, DX, SRC, PEAK, 1.5 * 3600.0, "NSEW", 0.05, extra)


def _max(folder):
    h = read_asc(os.path.join(folder, "results", "run.max"))
    return np.asarray(h[0] if isinstance(h, tuple) else h, float)


def _runs(run_par, extra=(), backend="cpu"):
    """{name: (peak depth grid, stats)} for the reference (CFL 0.1), plain CFL 0.7 and CFL 0.7 with
    the inflow-aware step, each in its own folder."""
    root = tempfile.mkdtemp()
    out = {}
    try:
        for name, keys in (("ref", ("cfl 0.1",)), ("plain", ("cfl 0.7",)),
                           ("src", ("cfl 0.7", "sourcecfl"))):
            d = os.path.join(root, name)
            st = run_par(_deck(d, keys + tuple(extra)), backend=backend)
            out[name] = (_max(d), st)
    finally:
        shutil.rmtree(root, True)
    return out


def _source_cell(ref, plain):
    """The cell where the plain run is furthest from the reference (the source cell) and a mask of
    every cell more than one cell from it."""
    r, c = np.unravel_index(np.argmax(np.abs(plain - ref)), ref.shape)
    far = np.ones(ref.shape, bool)
    far[max(r - 1, 0):r + 2, max(c - 1, 0):c + 2] = False
    return (r, c), far


@test
def boann_acc_source_cell_is_converged_at_cfl_07_without_sourcecfl():
    """Boann 9.0.0 ACC at CFL 0.7: the source cell within 2 cm of the CFL 0.1 run (the old engine
    was 3 m off), every other cell within 1 cm, the mass balance closed; 'sourcecfl' changes no
    bit and is reported as not needed."""
    _need_cpu_build()
    r = _runs(mfe.run_par)
    ref, plain, src = r["ref"][0], r["plain"][0], r["src"][0]
    (sr, sc), far = _source_cell(ref, plain)
    assert abs(plain[sr, sc] - ref[sr, sc]) < 0.02, (plain[sr, sc], ref[sr, sc])
    assert float(np.abs(plain - ref)[far].max()) < 0.01, float(np.abs(plain - ref)[far].max())
    assert np.array_equal(plain, src)
    st = r["plain"][1]
    assert abs(st["mass_error_m3"]) < 1e-6 * max(st["injected_m3"], 1.0), st
    notes = []
    d = tempfile.mkdtemp()
    try:
        mfe.run_par(_deck(d, ("sourcecfl",)), backend="cpu", log=notes.append)
    finally:
        shutil.rmtree(d, True)
    assert any("sourcecfl" in n for n in notes), notes


@test
def runner_retired_source_cfl_and_advection_settings():
    """Runner 3.135.0: model.source_cfl and model.acc_advection are no longer settings. A CLI
    configuration that still sets them runs on (the keys are skipped with a note on stderr); no
    engine's .par gets 'sourcecfl' or 'advection'."""
    import contextlib
    import io
    from nd_breach_runner.core import lisflood as lf, workflow
    from nd_breach_runner.core.breach import Hydrograph
    from nd_breach_runner.core.grid import Grid
    import nd_breach_runner.scripts.ndbreach_cli as cli
    for key, attr in (("source_cfl", "user_source_cfl"), ("acc_advection", "user_acc_advection")):
        assert key not in cli.MODEL_KEYS and key in cli.RETIRED_MODEL_KEYS
        assert not hasattr(workflow.RunSettings(), attr)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cfg = cli.Config({"model": {key: True, "cell_size_m": 10.0}})
        assert key not in cfg.section("model") and "cell_size_m" in cfg.section("model")
        assert "model.{} is no longer a setting".format(key) in err.getvalue(), err.getvalue()
        try:
            lf.LisfloodSettings(lf.GPU_EXE, **{key: True})
            raise AssertionError("LisfloodSettings took " + key)
        except TypeError:
            pass
    dem = Grid(np.full((4, 4), 10.0), 0.0, 40.0, 10.0)
    hyd = Hydrograph(np.array([0.0, 60.0]), np.array([1.0, 0.0]), "t")
    d = tempfile.mkdtemp(prefix="srccfl_")
    try:
        for exe in (lf.GPU_EXE, lf.GPU_SUBLI_EXE, lf.BUILTIN_EXE, lf.GPU_FV_EXE):
            wd = tempfile.mkdtemp(dir=d)
            st = lf.LisfloodSettings(exe, sim_time_s=60.0)
            with open(lf.write_inputs(wd, dem, (5.0, 20.0), hyd, st), encoding="utf-8") as f:
                words = f.read().split("\n")
            assert "sourcecfl" not in words and "advection" not in words, exe
    finally:
        shutil.rmtree(d, True)


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import Skip, TESTS
    fails = 0
    for fn in [f for f in TESTS if f.__module__ == __name__]:
        try:
            fn()
            print("ok    ", fn.__name__)
        except Skip as e:
            print("skip  ", fn.__name__, "({})".format(e))
        except Exception:
            import traceback
            fails += 1
            print("FAIL  ", fn.__name__)
            traceback.print_exc()
    raise SystemExit(1 if fails else 0)
