"""Boann's ACC advection term (Boann 8.1.0, "advection" in the .par; Runner model.acc_advection).

LISFLOOD-FP's local-inertial scheme (Bates et al. 2010) leaves the advection terms d(q u)/dx +
d(q v)/dy out of the momentum equation. In a steep winding ravine that matters: FV1 and DG2 bank
water up on the outside of each bend and slow the flow, while ACC runs about twice as fast and
holds about a quarter less water (Soukup, DWR-2653; the synthetic bends-and-drops ravine of the
round 4 outside review). With "advection" the face update takes that term implicitly in
advective form, first-order upwind (kernels.metal mf_adv_x / mf_adv_y); the time step is unchanged.

Checked here on the CPU build: the keyword is read and is off by default; on a small steep
meandering channel the term wets more floor and holds more water in the reach, with the mass
balance closed and no spike at the default CFL 0.6; the Runner writes the keyword for
Boann ACC only. On a Mac the Metal GPU, and where OpenCL lists a device the OpenCL backend, run it
too and agree with the CPU build."""
import ctypes
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import backends as mfb
from nd_breach_runner.core.metalflood import engine as mfe
from nd_breach_runner.core.metalflood.cases import _inflow_deck, read_asc
from nd_breach_runner.tests.registry import Skip, test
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


def _runs(keys_by_name, backend="cpu"):
    root = tempfile.mkdtemp()
    out = {}
    try:
        for name, keys in keys_by_name:
            d = os.path.join(root, name)
            st = mfe.run_par(_deck(d, keys), backend=backend)
            out[name] = (_grid(d, "max"), st)
    finally:
        shutil.rmtree(root, True)
    return out


@test
def boann_acc_advection_is_read_and_off_by_default():
    d = tempfile.mkdtemp()
    try:
        assert not mfe.Deck(_deck(os.path.join(d, "a"), ())).advection
        assert mfe.Deck(_deck(os.path.join(d, "b"), ("advection",))).advection
        assert mfb.Params().advect == 0
        assert ctypes.sizeof(mfb.Params) == 108      # 8.1.0 advect; 8.4.0 dropped the CO adaptive/convective/hybrid words
    finally:
        shutil.rmtree(d, True)


@test
def boann_acc_advection_holds_more_water_in_bends():
    _need_cpu_build()
    r = _runs((("plain", ()), ("adv", ("advection",))))
    (hp, sp), (ha, sa) = r["plain"], r["adv"]
    assert np.isfinite(ha).all()
    # the meander holds more water: more wetted floor, more water left in the reach at the end
    # and less of it gone out the far edge
    assert (ha > 0.03).sum() > 1.05 * (hp > 0.03).sum(), ((ha > 0.03).sum(), (hp > 0.03).sum())
    assert sa["final_volume_m3"] > 1.05 * sp["final_volume_m3"], (sa["final_volume_m3"], sp["final_volume_m3"])
    assert sa["outflow_m3"] < sp["outflow_m3"], (sa["outflow_m3"], sp["outflow_m3"])
    # no grid-scale spike: the deepest water stays near the plain run's
    assert ha.max() < 1.5 * hp.max(), (ha.max(), hp.max())
    # the mass balance closes, and the step costs a modest number of extra steps
    assert abs(sa["mass_error_m3"]) < 1e-4 * sa["injected_m3"], sa["mass_error_m3"]
    assert sp["steps"] <= sa["steps"] < 2 * sp["steps"], (sp["steps"], sa["steps"])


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


def _parity(backend):
    """The backend against the CPU build on the meander deck, with and without the term: the
    Metal GPU's tolerance, 1 cm. (With on / off switches instead of the ramps a face hovering at a
    threshold flipped the term on float round-off and PoCL was 2.7 cm off at one cell; with the
    ramps an Intel Arc 140T matched the CPU build to microns.) The plain run's drift is printed
    beside it for the record."""
    _need_cpu_build()
    d = tempfile.mkdtemp()
    try:
        for keys in ((), ("advection",)):
            tag = keys[0] if keys else "plain"
            a, b = os.path.join(d, tag + "_cpu"), os.path.join(d, tag + "_" + backend)
            sa = mfe.run_par(_deck(a, keys), backend="cpu")
            sb = mfe.run_par(_deck(b, keys), backend=backend)
            assert sb["backend"] == backend
            ga, gb = _grid(a, "max"), _grid(b, "max")
            diff = np.abs(ga - gb)
            p99 = float(np.percentile(diff[(ga > 0.03) | (gb > 0.03)], 99))
            print("{} {}: steps {} / {}, max depth diff {:.3f} m, P99 {:.4f} m".format(
                backend, tag, sa["steps"], sb["steps"], diff.max(), p99))
            if keys:
                assert abs(sa["steps"] - sb["steps"]) <= max(2, sa["steps"] // 1000), (sa["steps"], sb["steps"])
                assert p99 < 0.002, p99
                assert diff.max() < 0.01, diff.max()
                assert abs(sb["mass_error_m3"]) < 1e-4 * sb["injected_m3"], sb["mass_error_m3"]
    finally:
        shutil.rmtree(d, True)


@test
def boann_acc_advection_gpu_matches_cpu_build():
    """Runs only on a Mac with a Metal GPU."""
    ok, why = mfb.metal_available()
    if not ok:
        raise Skip("no Metal GPU here ({})".format(why))
    _parity("metal")


@test
def boann_acc_advection_opencl_matches_cpu_build():
    """Runs only where OpenCL lists a device (the OpenCL workflow's PoCL, an Intel Arc)."""
    from nd_breach_runner.core.metalflood import opencl_backend
    ok, why = opencl_backend.opencl_available()
    if not ok:
        raise Skip("no OpenCL device here ({})".format(why))
    _parity("opencl")


if __name__ == "__main__":
    for fn in (boann_acc_advection_is_read_and_off_by_default,
               runner_acc_advection_writes_advection_for_boann_acc_only,
               boann_acc_advection_holds_more_water_in_bends,
               boann_acc_advection_gpu_matches_cpu_build,
               boann_acc_advection_opencl_matches_cpu_build):
        try:
            fn()
            print("ok  ", fn.__name__)
        except Skip as e:
            print("skip", fn.__name__, e)
