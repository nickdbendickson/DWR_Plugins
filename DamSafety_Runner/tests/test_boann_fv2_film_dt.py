"""Boann FV2: the thin film at an inflow head is not clipped by a long first step.

FV2 (MUSCL + SSP-RK2) takes its step from the wave speed of the deepest water, and a film a
millimetre deep has almost none, so with a trickle inflow the step stays at initial_tstep. The
RK2 predictor takes no friction (it is applied once per step, on the blend), so a film cell on a
slope S is accelerated by g S dt whatever its depth, and the corrector then moves the film
g S dt^2 / dx cells. Past about two cells (dt 9 s on a 4 m strip at 1 %) a cell sends out more
than it holds and the depth >= 0 clip books the difference as volume: 5.07 m3 on a 4 m strip
(Absaraka-style steep-to-flat deck, 1 % slope, 50 inflow cells, 600 s), 1.03 m3 at 2 m, none at
8 m. The engine now caps FV2's step at sqrt(dx / (g S)) (S the steepest drop from an inflow cell)
until the wave speed takes over. FV1 and DG2 are not touched.

The deck is synthetic (a 200 m channel with 0.8 m banks, 1 % down-valley slope, the breach
trickle of the strip decks); it is the clipping strip cut to its first 256 m, which is all the
film reaches in 600 s. Run on the CPU build; on a Mac the Metal GPU takes the same Params."""
import os
import shutil
import tempfile
from types import SimpleNamespace

import numpy as np

from nd_breach_runner.core.metalflood import engine_fv as fve
from nd_breach_runner.core.metalflood.cases import write_asc
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_boann_dry_skip import _need_cpu_build

NY, NX = 60, 64
SLOPE = 0.01
SRC_COL = 10
FLOOR = (5, 55)                      # the 50 channel rows
SIM = 600.0


def strip_deck(folder, dx=4.0, initial_tstep=10.0, sim=SIM):
    os.makedirs(folder, exist_ok=True)
    rows = np.arange(NY)[:, None]
    cols = np.arange(NX)[None, :]
    bank = np.maximum(np.maximum(FLOOR[0] - rows, rows - (FLOOR[1] - 1)), 0) * 0.8 * (dx / 4.0)
    z = 200.0 - SLOPE * dx * cols + bank + np.zeros((NY, NX))
    write_asc(os.path.join(folder, "run.dem.asc"), z, 0.0, 0.0, dx, fmt="%.3f")
    lines = ["DEMfile run.dem.asc", "resroot run", "dirroot results", "sim_time {:g}".format(sim),
             "initial_tstep {:g}".format(initial_tstep), "massint 100", "saveint {:g}".format(sim * 10),
             "bcifile run.bci", "bdyfile run.bdy", "acceleration", "hazard", "elevoff", "depthoff",
             "inittm_depth 0.0305", "fpfric 0.0500"]
    with open(os.path.join(folder, "run.par"), "w") as f:
        f.write("\n".join(lines) + "\n")
    x = (SRC_COL + 0.5) * dx
    with open(os.path.join(folder, "run.bci"), "w") as f:
        for r in range(FLOOR[0], FLOOR[1]):
            f.write("P {:.3f} {:.3f} QVAR breach\n".format(x, (NY - r - 0.5) * dx))
    t = np.arange(0.0, 1001.0, 10.0)
    v = 0.000051 * (t / 60.0) ** 2.5          # m2/s per inflow cell width: the strip decks' trickle
    with open(os.path.join(folder, "run.bdy"), "w") as f:
        f.write("breach hydrograph\nbreach\n{} seconds\n".format(len(t)))
        for tv, vv in zip(t, v):
            f.write("{:.6f} {:.4f}\n".format(vv, tv))
    return os.path.join(folder, "run.par")


def _run(order, filmdt=None, **k):
    d = tempfile.mkdtemp()
    old = os.environ.get(fve.FILM_ENV)
    try:
        if filmdt is None:
            os.environ.pop(fve.FILM_ENV, None)
        else:
            os.environ[fve.FILM_ENV] = filmdt
        st = fve.run_par(strip_deck(d, **k), backend="cpu", order=order)
        res = os.path.join(d, "results")
        files = {n: open(os.path.join(res, n), "rb").read() for n in sorted(os.listdir(res))}
        return st, files
    finally:
        if old is None:
            os.environ.pop(fve.FILM_ENV, None)
        else:
            os.environ[fve.FILM_ENV] = old
        shutil.rmtree(d, True)


@test
def boann_fv2_film_cap_formula():
    z = np.full((5, 5), 100.0)
    z[2, :] = 100.0 - SLOPE * 4.0 * np.arange(5)
    d = SimpleNamespace(src_cells=[(2, 1, 0)], ny=5, nx=5, z=z, valid=np.ones((5, 5), bool), dx=4.0)
    cap = fve.film_dt_cap(d)
    assert abs(cap - (4.0 / (fve.G * SLOPE)) ** 0.5) < 1e-9, cap
    d.src_cells = []                                   # no inflow cell, no film to protect
    assert fve.film_dt_cap(d) is None
    d.src_cells = [(0, 0, 0)]                          # a source on flat ground: no downhill neighbour
    z[:] = 100.0
    assert fve.film_dt_cap(d) is None


@test
def boann_fv2_inflow_film_is_not_clipped():
    _need_cpu_build()
    old, _ = _run(2, filmdt="0")                       # the 8.4.0 step: the deck does clip
    assert old["clipped_m3"] > 0.5, old["clipped_m3"]
    assert abs(old["mass_error_m3"]) > 0.5
    new, _ = _run(2)
    assert new["clipped_m3"] < 1e-3, new["clipped_m3"]
    assert abs(new["mass_error_m3"]) < 1e-3, new["mass_error_m3"]
    cap = (4.0 / (fve.G * SLOPE)) ** 0.5
    assert abs(new["film_dt_cap_s"] - cap) < 1e-9 and new["initial_tstep_used_s"] < 10.0
    assert 0.99 * new["injected_m3"] > 0 and new["injected_m3"] > 400.0   # the film really carried water


@test
def boann_fv2_film_cap_scales_with_dx_and_leaves_a_short_step_alone():
    _need_cpu_build()
    for dx in (2.0, 8.0):
        st, _ = _run(2, dx=dx)
        assert st["clipped_m3"] < 1e-3, (dx, st["clipped_m3"])
        assert abs(st["film_dt_cap_s"] - (dx / (fve.G * SLOPE)) ** 0.5) < 1e-9
    short, _ = _run(2, initial_tstep=2.0)              # below the cap: initial_tstep stands
    assert short["clipped_m3"] < 1e-3
    assert "film_dt_cap_s" not in short or short["initial_tstep_used_s"] == 2.0


@test
def boann_fv1_and_dg2_do_not_see_the_film_cap():
    _need_cpu_build()
    for order in (1, 3):
        on, f_on = _run(order)
        off, f_off = _run(order, filmdt="0")
        assert "film_dt_cap_s" not in on and "initial_tstep_used_s" not in on
        assert on["steps"] == off["steps"] and on["clipped_m3"] == off["clipped_m3"]
        assert f_on == f_off, "FV1 / DG2 results moved with the FV2 film cap"


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import Skip
    for fn in (boann_fv2_film_cap_formula,
               boann_fv2_inflow_film_is_not_clipped,
               boann_fv2_film_cap_scales_with_dx_and_leaves_a_short_step_alone,
               boann_fv1_and_dg2_do_not_see_the_film_cap):
        try:
            fn()
            print("ok  ", fn.__name__, flush=True)
        except Skip as e:
            print("skip", fn.__name__, e, flush=True)
