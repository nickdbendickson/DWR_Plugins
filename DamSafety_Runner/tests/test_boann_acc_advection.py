"""The 'advection' keyword (Boann 8.1.0-8.x, Runner model.acc_advection).

Boann 9.0.0 drops the ACC advection option (Boann 9 spec decision 4: Segais showed the convective
term moves arrival 10 minutes or less): a deck that asks for it runs plain ACC, bit for bit, and
the run log says so. The Runner still writes the keyword for Boann ACC only (until its setting is
retired), which is checked here too."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import engine as mfe
from nd_breach_runner.core.metalflood.cases import _inflow_deck, read_asc
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_boann_dry_skip import _need_cpu_build

DX = 10.0
NY, NX = 40, 150
PEAK = 250.0          # m3/s
SIM_S = 3600.0


def _bed():
    """A 2 % slope west to east; a 3-cell channel 2 m deep meanders +-12 cells on a 600 m
    wavelength (tight bends at 10 m cells); the floor rises 3 % away from the channel."""
    yy, xx = np.mgrid[0:NY, 0:NX].astype(float)
    centre = NY / 2.0 + 12.0 * np.sin(2.0 * np.pi * xx * DX / 600.0)
    off = np.abs(yy - centre) * DX
    z = 200.0 - 0.02 * xx * DX + 0.03 * off
    z -= np.where(off <= 1.5 * DX, 2.0, 0.0)
    return z, int(round(NY / 2.0))


def _deck(folder, extra):
    z, r0 = _bed()
    return _inflow_deck(folder, z, DX, (r0, 2), PEAK, SIM_S, "E", 0.05, extra)


def _grid(folder, ext):
    g = read_asc(os.path.join(folder, "results", "run." + ext))
    return np.asarray(g[0] if isinstance(g, tuple) else g, float)


@test
def boann_acc_advection_deck_runs_plain_acc_and_says_so():
    """An 'advection' deck gives the same .max, bit for bit, as the deck without it, and the
    engine logs that the keyword is not part of the 9.0 ACC engine."""
    _need_cpu_build()
    root = tempfile.mkdtemp()
    try:
        notes = []
        a = os.path.join(root, "plain")
        b = os.path.join(root, "adv")
        mfe.run_par(_deck(a, ()), backend="cpu")
        mfe.run_par(_deck(b, ("advection",)), backend="cpu", log=notes.append)
        assert np.array_equal(_grid(a, "max"), _grid(b, "max"))
        assert any("advection" in n and "plain ACC" in n for n in notes), notes
    finally:
        shutil.rmtree(root, True)


@test
def runner_acc_advection_writes_advection_for_boann_acc_only():
    """Runner 3.115.0: model.acc_advection (CLI) / RunSettings.user_acc_advection ->
    LisfloodSettings acc_advection -> 'advection' in the .par of Boann's ACC engine only
    (LISFLOOD-FP itself and the other engines never get the keyword); off by default."""
    from nd_breach_runner.core import lisflood as lf, workflow
    from nd_breach_runner.core.breach import Hydrograph
    from nd_breach_runner.core.grid import Grid
    import nd_breach_runner.scripts.ndbreach_cli as cli
    assert cli.MODEL_KEYS["acc_advection"] == ("user_acc_advection", ("bool",))
    assert workflow.RunSettings().user_acc_advection is False
    dem = Grid(np.full((4, 4), 10.0), 0.0, 40.0, 10.0)
    hyd = Hydrograph(np.array([0.0, 60.0]), np.array([1.0, 0.0]), "t")
    d = tempfile.mkdtemp(prefix="accadv_")
    try:
        def par(exe, **kw):
            wd = tempfile.mkdtemp(dir=d)
            st = lf.LisfloodSettings(exe, sim_time_s=60.0, **kw)
            with open(lf.write_inputs(wd, dem, (5.0, 20.0), hyd, st), encoding="utf-8") as f:
                return f.read().split("\n")
        assert "advection" not in par(lf.GPU_EXE)
        assert "advection" in par(lf.GPU_EXE, acc_advection=True)
        for exe in (lf.BUILTIN_EXE, lf.GPU_FV_EXE, lf.GPU_SUBFV_EXE, lf.GPU_SUBLI_EXE):
            assert "advection" not in par(exe, acc_advection=True), exe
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
