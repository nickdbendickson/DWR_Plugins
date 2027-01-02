"""The GPU flood engine (core/metalflood): its kernels, run through the CPU build of the same
kernel source, against the numpy built-in engine (same scheme with the 1-D friction term:
the same steps, depths within a few mm), conservation of water, the wet window (no effect on
the answer), the .par options it reads, and, where this computer has an Apple GPU, Metal
against the CPU build. With NDBREACH_LISFLOOD set (--models) it is also checked against
LISFLOOD-FP itself.

The diagnostic cases in cases.py (level-pool lake, nested basin, breach-inflow cell) are
exercised by metalflood_diagnostic_cases_run (they run and conserve mass) and checked against
the serial numpy oracle (builtin_lisflood, 1-D friction) by
metalflood_diagnostic_cases_match_serial_oracle. Metal vs that CPU build is in
metalflood_gpu_matches_cpu_build, which skips where there is no Apple GPU."""
import math
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

from nd_breach_runner.core import builtin_lisflood as bl
from nd_breach_runner.core import metalflood as mf
from nd_breach_runner.core.metalflood import backends as mfb
from nd_breach_runner.core.metalflood import engine as mfe
from nd_breach_runner.core.metalflood import acc9_backend as a9b
from nd_breach_runner.core.metalflood.cases import (
    read_asc, valley_deck, level_pool_lake, nested_basin, breach_inflow_cell,
)
from nd_breach_runner.tests.registry import Skip, model_test, test


def _need_cpu_build():
    if mfb.prebuilt_available():
        return                                   # a release's shipped CPU build (any OS)
    if os.name == "nt":
        raise Skip("the engine's CPU build is not made on Windows (a release ships it prebuilt)")
    if not mfb.find_compiler():
        raise Skip("no C++ compiler for the engine's CPU build")


def _tmp():
    d = tempfile.mkdtemp(prefix="mf_test_")
    return d


def _res(folder, ext):
    return read_asc(os.path.join(folder, "results", "run." + ext))


@test
def metalflood_cpu_build_stays_near_the_builtin_engine():
    """Boann 9.0.0: the ACC engine is the clean-room local-inertial engine; the Runner's built-in
    numpy engine keeps the older scheme. With the same deck (1-D friction, CFL 0.7) they agree
    away from the inflow cell to under a centimetre (measured 8 mm max, 7 mm P99, 4 mm median on
    the valley deck); the inflow cell is lower in Boann (2.46 vs 2.71 m), because the step's inflow
    counts as the cell's water (spec decision 2); Boann takes more steps, because its step counts
    the flow speed as well as the wave speed. The same water goes in."""
    _need_cpu_build()
    d = _tmp()
    try:
        a = valley_deck(os.path.join(d, "a"), pond=False, extra=["1Dfriction", "cfl 0.7"])
        b = valley_deck(os.path.join(d, "b"), pond=False, extra=["1Dfriction", "cfl 0.7"])
        sa = bl.run_par(a)
        sb = mf.run_par(b, backend="cpu")
        assert sb["backend"] == "cpu"
        assert sa["steps"] <= sb["steps"] <= 2 * sa["steps"], (sa["steps"], sb["steps"])
        ha = _res(os.path.join(d, "a"), "max")
        hb = _res(os.path.join(d, "b"), "max")
        assert np.array_equal(ha == bl.NODATA, hb == bl.NODATA)
        src = np.unravel_index(np.argmax(np.abs(ha - hb)), ha.shape)
        away = np.ones(ha.shape, bool)
        away[max(src[0] - 3, 0):src[0] + 4, max(src[1] - 3, 0):src[1] + 4] = False
        real = (hb > 0.002) & away
        assert np.abs(ha - hb)[real].max() <= 0.02, np.abs(ha - hb)[real].max()
        assert np.percentile(np.abs(ha - hb)[real], 99) <= 0.01
        assert hb[src] < ha[src], (hb[src], ha[src])
        for ext, tol in (("mxe", 0.01), ("inittm", 0.05), ("maxtm", 0.01)):
            x = _res(os.path.join(d, "a"), ext)[real]
            y = _res(os.path.join(d, "b"), ext)[real]
            ok = (x != bl.NODATA) & (y != bl.NODATA)
            assert ok.mean() > 0.99, ext
            assert np.percentile(np.abs(x - y)[ok], 99) <= tol, (ext, np.abs(x - y)[ok].max())
        rel = abs(sa["injected_m3"] - sb["injected_m3"]) / sa["injected_m3"]
        assert rel < 1e-3, rel
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_conserves_water():
    _need_cpu_build()
    d = _tmp()
    try:
        s = mf.run_par(valley_deck(d), backend="cpu")
        assert s["injected_m3"] > 1e6
        assert abs(s["mass_error_m3"]) < 1e-6 * s["injected_m3"], s
        assert s["clipped_m3"] < 1e-6 * s["injected_m3"], s
        assert s["outflow_m3"] > 0.5 * s["injected_m3"], s         # the FREE edges work
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_wet_window_does_not_change_the_answer():
    """Kernels run only on the wet box + margin; a window as big as the grid must give the
    same numbers bit for bit."""
    _need_cpu_build()
    d = _tmp()
    old = mfe.Engine.set_window
    try:
        a = valley_deck(os.path.join(d, "a"), ny=50, nx=160, sim_s=2 * 3600.0)
        b = valley_deck(os.path.join(d, "b"), ny=50, nx=160, sim_s=2 * 3600.0)
        mf.run_par(a, backend="cpu")
        mfe.Engine.set_window = lambda self, margin: old(self, 10 ** 6)
        mf.run_par(b, backend="cpu")
        for ext in ("max", "maxVc", "inittm", "maxtm"):
            x = _res(os.path.join(d, "a"), ext)
            y = _res(os.path.join(d, "b"), ext)
            assert np.array_equal(x, y), ext
    finally:
        mfe.Engine.set_window = old
        shutil.rmtree(d, True)


@test
def metalflood_reads_lisflood_acc_options():
    """theta, cfl and 1Dfriction are LISFLOOD-FP 8.3's ACC keywords; the Runner's damped rerun
    writes theta 0.7 and cfl 0.5. The built-in engine ignores them; this engine must not."""
    _need_cpu_build()
    d = _tmp()
    try:
        deck = mfe.Deck(valley_deck(d, extra=["theta 0.7", "cfl 0.5"]))
        assert (deck.theta, deck.alpha, deck.fric2d) == (0.7, 0.5, True)
        deck = mfe.Deck(valley_deck(d, extra=["1Dfriction"]))
        assert (deck.theta, deck.alpha, deck.fric2d) == (1.0, mfe.CFL_DEFAULT, False)
        bad = valley_deck(d, extra=["theta 1.5"])
        try:
            mfe.Deck(bad)
            assert False, "theta 1.5 accepted"
        except mf.EngineError:
            pass
        s1 = mf.run_par(valley_deck(os.path.join(d, "a"), sim_s=1800.0, extra=["cfl 0.7"]),
                        backend="cpu")
        s2 = mf.run_par(valley_deck(os.path.join(d, "b"), sim_s=1800.0, extra=["cfl 0.5"]),
                        backend="cpu")
        assert s2["steps"] > 1.3 * s1["steps"], (s1["steps"], s2["steps"])
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_gpu_matches_cpu_build():
    """Runs only on a Mac with a Metal GPU (the macOS CI job, PierreD's Mac)."""
    ok, why = mfb.metal_available()
    if not ok:
        raise Skip("no Metal GPU here ({})".format(why))
    _need_cpu_build()
    d = _tmp()
    try:
        a = valley_deck(os.path.join(d, "a"))
        b = valley_deck(os.path.join(d, "b"))
        sa = mf.run_par(a, backend="cpu")
        sb = mf.run_par(b, backend="metal")
        assert sb["backend"] == "metal"
        assert abs(sa["steps"] - sb["steps"]) <= max(3, sa["steps"] // 200), (sa, sb)
        for ext, tol in (("max", 0.01), ("maxVc", 0.1), ("inittm", 0.01)):
            x = _res(os.path.join(d, "a"), ext)
            y = _res(os.path.join(d, "b"), ext)
            m = (x != bl.NODATA) & (y != bl.NODATA)
            if ext == "inittm":
                # arrival is compared where the water stands clear of the arrival depth: a cell
                # whose peak only grazes it (2 mm on the valley's edge) can cross it hours apart
                # in float32 and float64 (Boann 9.0.0: one such cell, 0.27 h)
                hx = _res(os.path.join(d, "a"), "max")
                m &= hx >= 0.01
            assert np.abs(x - y)[m].max() <= tol, (ext, np.abs(x - y)[m].max())
        assert abs(sb["mass_error_m3"]) < 1e-5 * sb["injected_m3"], sb
        # the same comparison on the diagnostic cases (still pool, short breach, short nest).
        # These are the Mac half of the reference harness; cloud CI only has the CPU side.
        diag = (
            ("still", lambda f: level_pool_lake(
                f, n=20, sim_s=200.0, free="", inflow_cms=0.0, h0=1.25)),
            ("breach", lambda f: breach_inflow_cell(f, n=15, sim_s=300.0)),
            ("nested", lambda f: nested_basin(f, ny=16, nx=32, sim_s=400.0)),
        )
        for name, maker in diag:
            ca = maker(os.path.join(d, name + "c"))
            cb = maker(os.path.join(d, name + "m"))
            sc = mf.run_par(ca, backend="cpu")
            sm = mf.run_par(cb, backend="metal")
            assert sm["backend"] == "metal", name
            x = _res(os.path.join(d, name + "c"), "max")
            y = _res(os.path.join(d, name + "m"), "max")
            m = (x != bl.NODATA) & (y != bl.NODATA)
            assert np.abs(x - y)[m].max() <= 0.01, (name, np.abs(x - y)[m].max())
            assert abs(sc["final_volume_m3"] - sm["final_volume_m3"]) <= \
                0.01 * max(sc["final_volume_m3"], 1.0), name
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_deckio_reads_as_builtin_engine():
    """deckio.py is a copy of builtin_lisflood's readers (so the package stands alone for
    Screening and DamIT): both read a deck the same."""
    from nd_breach_runner.core.metalflood import deckio
    d = _tmp()
    try:
        par = valley_deck(d, nfile=True, gauge=True)
        pa, pb = bl.read_par(par), deckio.read_par(par)
        assert pa == pb
        folder = os.path.dirname(par)
        for key, ra, rb in (("demfile", bl._read_asc, deckio._read_asc),
                            ("manningfile", bl._read_asc, deckio._read_asc),
                            ("bcifile", bl.read_bci, deckio.read_bci),
                            ("bdyfile", bl.read_bdy, deckio.read_bdy),
                            ("gaugefile", bl.read_gauges, deckio.read_gauges)):
            a, b = ra(os.path.join(folder, pa[key])), rb(os.path.join(folder, pa[key]))
            assert repr(a) == repr(b), key
        # not MAX_HFLOW: from 18.0.0 Boann moves deep water at its full depth; LISFLOOD-FP stops at 10 m
        for k in ("G", "ALPHA", "DRY_M", "VEL_MIN_DEPTH_M", "NODATA"):
            assert getattr(bl, k) == getattr(deckio, k), k
    finally:
        shutil.rmtree(d, True)


@test
def gpu_engine_is_a_runner_engine_choice():
    """Runner 3.29.0: the word 'gpu' (or 'metal') and the FLOOD_ENGINE choice select the GPU
    engine; it runs in-process, is labelled as not LISFLOOD-FP everywhere, and passes the
    Runner's own engine check (arrival-depth keyword honoured, velocity written)."""
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.damsuite import record
    for w in ("gpu", "GPU", " metal ", "metalflood"):
        assert lf.resolve_exe(w) == lf.GPU_EXE, w
    assert os.path.isfile(lf.GPU_EXE)
    assert lf.is_gpu(lf.GPU_EXE) and lf.is_inprocess(lf.GPU_EXE) and not lf.is_builtin(lf.GPU_EXE)
    assert not lf.is_gpu(lf.BUILTIN_EXE) and lf.resolve_exe("builtin") == lf.BUILTIN_EXE
    assert "NOT LISFLOOD-FP" in lf.engine_label(lf.GPU_EXE)
    assert "NOT LISFLOOD-FP" in lf.describe_exe(lf.GPU_EXE)
    assert lf.engine_name(lf.GPU_EXE) == "Boann"
    blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": lf.GPU_EXE}}})
    assert blk["model"].startswith("Boann") and "shock" not in blk["model"], blk
    blk = record._engine_block(None, {"software": {"lisflood_exe": {
        "path": "C:\\x\\core\\metalflood\\engine.py"}}})
    assert blk["model"].startswith("Boann") and "shock" not in blk["model"], blk
    try:                                                    # the Processing layer needs QGIS
        from nd_breach_runner import algorithms as algs     # (absent on the Metal-only CI)
    except ImportError:
        algs = None
    if algs is not None:
        assert algs.FLOOD_ENGINES[0] == "lisflood" and algs.FLOOD_ENGINES[1] == "gpu"
        assert len(algs.FLOOD_ENGINES_TEXT) == len(algs.FLOOD_ENGINES)
    _need_cpu_build()
    d = _tmp()
    try:
        r = lf.check_lisflood(lf.GPU_EXE, os.path.join(d, "chk"))
        assert r["ok"] and r["patched"] and r["velocity"], r
        assert "Boann" in r["message"], r
        with open(os.path.join(d, "chk", "lisflood.log")) as f:
            assert f.readline().startswith(mf.NAME)
    finally:
        shutil.rmtree(d, True)


@model_test
def metalflood_matches_lisflood_fp():
    """The same deck through LISFLOOD-FP (NDBREACH_LISFLOOD) and this engine."""
    exe = os.environ.get("NDBREACH_LISFLOOD")
    if not exe or not os.path.isfile(exe):
        raise Skip("NDBREACH_LISFLOOD is not set")
    _need_cpu_build()
    d = _tmp()
    try:
        extra = ["hazard", "inittm_depth 0.003"]
        a = valley_deck(os.path.join(d, "lf"), hole=False, extra=extra)
        b = valley_deck(os.path.join(d, "mf"), hole=False, extra=extra)
        subprocess.run([exe, os.path.basename(a)], cwd=os.path.dirname(a),
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, check=True,
                       env=dict(os.environ, OMP_NUM_THREADS="1"))
        mf.run_par(b, backend="cpu")
        x = _res(os.path.join(d, "lf"), "max")
        y = _res(os.path.join(d, "mf"), "max")
        wet = (x > 0.003) | (y > 0.003)
        assert np.abs(x - y)[wet].mean() < 0.03, np.abs(x - y)[wet].mean()
        a1, b1 = x > 0.1, y > 0.1
        assert (a1 & b1).sum() / (a1 | b1).sum() > 0.98
        vx = _res(os.path.join(d, "lf"), "maxVc")
        vy = _res(os.path.join(d, "mf"), "maxVc")
        # Boann 9.0.0: .maxVc is |q| / face depth on the step's NEW depth (clean-room spec,
        # Outputs). The deck's perched start pool (0.8 m on a slope, run.start) drains in its
        # first 5 s step, so its own cells and their ring report up to ~11 m/s as they empty
        # (the reference ~3). Away from that ring the peak speed agrees to ~1 % (6.05 vs 6.02).
        pool = np.loadtxt(os.path.join(d, "mf", "run.start"), skiprows=6) > 0.0
        ring = pool.copy()
        ring[1:] |= pool[:-1]
        ring[:-1] |= pool[1:]
        ring[:, 1:] |= pool[:, :-1]
        ring[:, :-1] |= pool[:, 1:]
        far = wet & ~ring
        assert abs(vx[far].max() - vy[far].max()) < 0.1 * vx[far].max(), (
            vx[far].max(), vy[far].max())
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_diagnostic_cases_match_serial_oracle():
    """CPU build of the kernels against the serial numpy oracle (builtin_lisflood), which is
    the same local-inertial scheme in float64 with 1-D friction. This is the cloud pass/fail
    the later number-moving steps (subgrid channels, a near-field FV window) have to point at.

    Still water must match to the millimetre and stay flat. The breach-inflow cell, with the
    point source added in LISFLOOD-FP's order (the Runner 3.30.0 default: the DryCheck limiter
    runs before the source), tracks the oracle to ~2 cm on this coarse 21x21 grid, where the
    limiter's per-step inflow quantisation separates the float32 kernels from the float64 oracle
    at the few cells beside the breach; the proper-grid fidelity is the valley at 0.002
    (metalflood_cpu_build_stays_near_the_builtin_engine). The nested basin must keep its water in the
    inner pool (the rim is not an invented wall and not an early spill) and agree on volume.
    """
    _need_cpu_build()
    d = _tmp()
    try:
        def pair(name, maker):
            a = maker(os.path.join(d, name + "o"))
            b = maker(os.path.join(d, name + "c"))
            so = bl.run_par(a)
            sc = mf.run_par(b, backend="cpu")
            ho = _res(os.path.join(d, name + "o"), "max")
            hc = _res(os.path.join(d, name + "c"), "max")
            return so, sc, ho, hc

        one_d = ["1Dfriction", "cfl 0.7"]        # the oracle's LISFLOOD-FP CFL (Boann 8.0.0: 0.6)
        so, sc, ho, hc = pair("still", lambda f: level_pool_lake(
            f, n=24, sim_s=300.0, free="", inflow_cms=0.0, h0=1.25, extra=one_d))
        assert np.abs(ho - hc).max() <= 0.001, np.abs(ho - hc).max()
        assert float(hc.max() - hc.min()) <= 0.001, (hc.min(), hc.max())
        assert abs(sc["mass_error_m3"]) < 1e-4, sc
        # a second CPU run is the same grid: the reference is deterministic
        again = level_pool_lake(os.path.join(d, "still2"), n=24, sim_s=300.0, free="",
                                inflow_cms=0.0, h0=1.25, extra=one_d)
        mf.run_par(again, backend="cpu")
        assert np.array_equal(hc, _res(os.path.join(d, "still2"), "max"))

        _so, _sc, ho, hc = pair("breach", lambda f: breach_inflow_cell(
            f, n=21, sim_s=600.0, extra=one_d))
        # Runner 3.30.0 adds the point source in LISFLOOD-FP's order by default (DryCheck before
        # the source): on this coarse 21x21 grid the limiter's per-step inflow quantisation
        # separates the f64 oracle from the f32 kernel at the few cells beside the breach, up to
        # ~1 cm on a ~0.6 m depth. Proper-grid fidelity is the valley at 0.002; bound the coarse
        # breach cluster at 2 cm here.
        # Boann 9.0.0: the breach cell itself is lower in Boann (the step's inflow counts as
        # the cell's water, spec decision 2); the cells around it stay within 2 cm.
        src = np.unravel_index(np.argmax(np.abs(ho - hc)), ho.shape)
        away = np.ones(ho.shape, bool)
        away[max(src[0] - 1, 0):src[0] + 2, max(src[1] - 1, 0):src[1] + 2] = False
        assert hc[src] < ho[src], (hc[src], ho[src])
        assert np.abs(ho - hc)[away].max() <= 0.02, np.abs(ho - hc)[away].max()

        so, sc, ho, hc = pair("nested", lambda f: nested_basin(f, extra=one_d))
        # outer basin is columns [17, 31); water has not reached the outer rim
        outer = slice(17, 31)
        assert (ho[1:-1, outer] <= 0.05).all(), ho[1:-1, outer].max()
        assert (hc[1:-1, outer] <= 0.05).all(), hc[1:-1, outer].max()
        assert (ho[1:-1, 6:16] > 0.05).all() and (hc[1:-1, 6:16] > 0.05).all()
        rel = abs(so["final_volume_m3"] - sc["final_volume_m3"]) / so["final_volume_m3"]
        assert rel < 0.005, (rel, so["final_volume_m3"], sc["final_volume_m3"])
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_diagnostic_cases_run():
    """Reference harness for the diagnostic cases added in the Boann plan.
    CPU-build only. Checks that each case runs, conserves mass to a tight tolerance,
    and produces finite max-depth results. These are the baselines later number-moving
    steps must not regress."""
    _need_cpu_build()
    d = _tmp()
    try:
        cases = [
            ("lake", level_pool_lake),
            ("nested", nested_basin),
            ("breach", breach_inflow_cell),
        ]
        for name, maker in cases:
            folder = os.path.join(d, name)
            par = maker(folder)
            s = mf.run_par(par, backend="cpu")
            assert s["backend"] == "cpu", name
            assert s["injected_m3"] > 0, name
            assert abs(s["mass_error_m3"]) < 1e-5 * s["injected_m3"], (name, s)
            hmax = _res(folder, "max")
            assert np.isfinite(hmax).all() or (hmax == bl.NODATA).any(), name
            # at least some wet cells for the cases that have inflow
            assert (hmax > 0.001).sum() > 0, name
    finally:
        shutil.rmtree(d, True)


from nd_breach_runner.core.metalflood import engine_fv as fve  # noqa: E402
from nd_breach_runner.core.metalflood.cases import write_asc as _write_asc  # noqa: E402

_G = bl.G


def _fv_deck(folder, z, h0, dx=5.0, sim=100.0, n=0.0, free=""):
    """A minimal start-depth deck for the FV engine (no inflow): bed z, start depth h0."""
    os.makedirs(folder, exist_ok=True)
    xll, yll = 500000.0, 5200000.0
    _write_asc(os.path.join(folder, "run.dem.asc"), z, xll, yll, dx)
    _write_asc(os.path.join(folder, "run.start"), h0, xll, yll, dx)
    lines = ["DEMfile run.dem.asc", "resroot run", "dirroot results", "startfile run.start",
             "sim_time {:.1f}".format(sim), "initial_tstep 1.0", "massint {:.1f}".format(sim),
             "saveint {:.1f}".format(sim + 10.0), "fpfric {}".format(n)]
    if free:
        ny, nx = z.shape
        with open(os.path.join(folder, "run.bci"), "w") as f:
            for e in free:
                lo, hi = (xll, xll + nx * dx) if e in "NS" else (yll, yll + ny * dx)
                f.write("{} {:.3f} {:.3f} FREE\n".format(e, lo, hi))
        lines.append("bcifile run.bci")
    with open(os.path.join(folder, "run.par"), "w") as f:
        f.write("\n".join(lines) + "\n")
    return os.path.join(folder, "run.par")


@test
def metalflood_clock_and_clip_total_survive_a_clipping_batch():
    """The run's clock must be the time the engine really simulated, and clipped_m3 the sum of
    every batch's clip. Both once broke on the same reused name: `clip` was the end-cut flag AND
    the clipped-volume total, so a batch that clipped any water (a) threw away the time its last
    step ran past the output time (the clock fell 112 s behind in 6 h of the real Lake Delhi
    ACC run, so inflow and arrival times were read off a slow clock) and (b) reset the total, so
    only the last batch's clip was reported. Every batch here reports a small clip; the clock and
    the total must still add up, for ACC and for the shock-capturing (FV) engines."""
    _need_cpu_build()
    # Boann 9.0.0: the ACC engine steps by events and has its own clock tests (test_boann_acc9)
    for mod, extra in ((fve, []),):
        d = _tmp()
        seen = {"t": 0.0, "clip": 0.0, "n": 0}
        orig = mod.Engine.batch

        def batch(self, t, t_event, nsteps, clip, land=False, _o=orig):
            out = dict(_o(self, t, t_event, nsteps, clip, land))
            if out["steps"]:
                out["clip"] = out["clip"] + 0.25          # as if the depth >= 0 clip had acted
            seen["t"] += out["t_local"]
            seen["clip"] += out["clip"] if out["steps"] else 0.0
            seen["n"] += 1
            return out
        mod.Engine.batch = batch
        try:
            z = np.tile(10.0 - 0.01 * (np.arange(40) + 0.5) * 5.0, (6, 1))
            h0 = np.zeros_like(z); h0[:, :8] = 1.0
            p = _fv_deck(os.path.join(d, "c"), z, h0, dx=5.0, sim=120.0, n=0.03, free="E")
            txt = open(p).read().replace("massint 120.0", "massint 7.0")   # many output times
            with open(p, "w") as f:
                f.write(txt + "".join(x + "\n" for x in extra))
            st = mod.run_par(p, backend="cpu")
        finally:
            mod.Engine.batch = orig
            shutil.rmtree(d, True)
        assert seen["n"] > 10, seen
        assert abs(st["sim_time_s"] - seen["t"]) < 1e-6, (
            "{}: the clock says {:.4f} s but the engine simulated {:.4f} s".format(
                mod.__name__, st["sim_time_s"], seen["t"]))
        assert abs(st["clipped_m3"] - seen["clip"]) < 1e-6, (
            "{}: clipped_m3 {:.4f} but the batches clipped {:.4f}".format(
                mod.__name__, st["clipped_m3"], seen["clip"]))


@test
def metalflood_fv_lake_at_rest_is_well_balanced():
    """The shock-capturing FV engine holds a lake at rest over a bumpy bed to float32 round-off:
    no spurious velocity (maxVc ~ 0) and the still-water depth is unchanged (max == initial)."""
    _need_cpu_build()
    d = _tmp()
    try:
        ny, nx = 20, 20
        rng = np.random.default_rng(0)
        z = rng.uniform(0.0, 2.0, size=(ny, nx))
        h0 = np.maximum(3.0 - z, 0.0)                 # flat surface eta = 3
        p = _fv_deck(os.path.join(d, "lake"), z, h0, dx=5.0, sim=200.0, n=0.0)   # closed walls
        s = fve.run_par(p, backend="cpu")
        assert s["scheme"] == "fv" and s["backend"] == "cpu"
        vc = _res(os.path.join(d, "lake"), "maxVc")
        hm = _res(os.path.join(d, "lake"), "max")
        vmax = vc[vc != bl.NODATA].max()
        drift = np.abs(hm[h0 > 1e-6] - h0[h0 > 1e-6]).max()
        assert vmax < 1e-3, "spurious speed {:.2e} m/s".format(vmax)
        assert drift < 1e-3, "depth drift {:.2e} m".format(drift)
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_fv_reproduces_the_ritter_dam_break():
    """A dry-bed dam break: the FV engine's depth at the dam approaches Ritter's 4h0/9, the fan
    matches the analytical rarefaction, and the front advances (a first-order scheme sits a few
    cells behind the exact h=0 front, never ahead of it)."""
    _need_cpu_build()
    d = _tmp()
    try:
        ny, nx, dx, h0, dam = 1, 801, 1.0, 1.0, 400
        z = np.zeros((ny, nx))
        hinit = np.zeros((ny, nx)); hinit[0, :dam] = h0
        p = _fv_deck(os.path.join(d, "ritter"), z, hinit, dx=dx, sim=8.0, n=0.0)
        deck = fve.Deck(p)
        bk = mfb.CpuBackend(mfb.FV_SPEC)
        eng = fve.Engine(deck, bk)
        t, T = 0.0, 8.0
        while t < T - 1e-6:
            out = eng.batch(t, T, fve.BATCH_STEPS, clip=True)
            if out["steps"] == 0:
                break
            t += out["t_local"]
        h = eng.h2().astype(np.float64)[0].copy()
        bk.close()
        c0 = math.sqrt(_G * h0)
        xc = (np.arange(nx) + 0.5 - dam) * dx

        def ritter_h(x):
            xi = x / T
            if xi <= -c0:
                return h0
            if xi >= 2 * c0:
                return 0.0
            return (2 * c0 - xi) ** 2 / (9 * _G)
        ha = np.array([ritter_h(x) for x in xc])
        # depth at the dam -> 4 h0 / 9
        assert abs(h[dam] - 4 * h0 / 9) < 0.02, "h@dam {:.4f}".format(h[dam])
        # fan, where the analytical depth is well above the near-front sliver
        inner = ha > 0.05
        assert np.abs(h[inner] - ha[inner]).mean() < 0.02, np.abs(h[inner] - ha[inner]).mean()
        # the front: behind the exact h=0 front, not grossly stalled, never ahead
        front = xc[h > 1e-3].max()
        assert 0.70 * (2 * c0 * T) < front <= 2 * c0 * T + dx, "front {:.1f} m".format(front)
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_fv_conserves_water():
    """The FV engine keeps mass: a closed valley filled by an inflow ends with a volume error far
    under a tenth of a percent of what was injected."""
    _need_cpu_build()
    d = _tmp()
    try:
        a = valley_deck(os.path.join(d, "v"), free="", hole=False, pond=False, gauge=False)
        s = fve.run_par(a, backend="cpu")
        assert s["scheme"] == "fv"
        assert abs(s["mass_error_m3"]) < 1e-3 * max(s["injected_m3"], 1.0), s["mass_error_m3"]
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_fv_free_edge_drains_a_sloping_basin():
    """A basin pre-filled with water sloping down to a FREE east edge drains off the boundary (the
    transmissive outflow with its Manning normal-depth floor) and keeps mass, for every HLLC order
    (FV1/FV2/DG2). Exercises the FREE-edge path the lake/Ritter/closed-valley cases never reach."""
    _need_cpu_build()
    for order in (1, 2, 3):
        d = _tmp()
        try:
            ny, nx, dx = 16, 40, 10.0
            z = (40.0 - 0.02 * np.arange(nx))[None, :] * np.ones((ny, 1))   # bed tilts down to the east
            hi = z[:, 0].max() + 3.0
            lo = z[:, -1].max() + 0.5
            surf = lo + (hi - lo) * np.linspace(1.0, 0.0, nx)              # water surface sloping east
            h0 = np.maximum(surf[None, :] - z, 0.0) * np.ones((ny, 1))
            vol0 = float(h0.sum()) * dx * dx
            a = _fv_deck(os.path.join(d, "fe"), z, h0, dx=dx, sim=1800.0, n=0.035, free="E")
            s = fve.run_par(a, backend="cpu", order=order)
            assert s["outflow_m3"] > 0.3 * vol0, \
                "order {}: little drained off the FREE edge: {:.3g} of {:.3g}".format(
                    order, s["outflow_m3"], vol0)
            # the 2nd-order engines book the edge outflow over both RK2 stages (it once took only the
            # corrector's, mis-booking up to ~1 % of the basin), so every order balances to round-off
            assert abs(s["mass_error_m3"]) < 1e-4 * max(vol0, 1.0), (order, s["mass_error_m3"])
        finally:
            shutil.rmtree(d, True)


@test
def metalflood_fv_free_edge_lets_no_water_in():
    """An open (FREE) edge lets water OUT, never IN. A mound of water against the open east edge
    of a flat basin spreads both ways, so the edge cell's velocity turns inward. The transmissive
    edge once copied that inward velocity to its outside ghost and so drew water in from outside
    the model, uncounted: here twice the start volume appeared from nowhere, and on the real Lake
    Delhi gate deck (one column wider than the deck the baseline was made on) the sub-grid FV run
    made 3.5 % of its inflow this way. Every HLLC order must now balance to round-off, with less
    water leaving than was there."""
    _need_cpu_build()
    for order in (1, 2, 3):
        d = _tmp()
        try:
            ny, nx, dx = 8, 24, 5.0
            z = np.zeros((ny, nx))
            h0 = np.full((ny, nx), 0.2)
            h0[:, -3:] = 2.0                                   # the mound against the open edge
            vol0 = float(h0.sum()) * dx * dx
            a = _fv_deck(os.path.join(d, "in"), z, h0, dx=dx, sim=120.0, n=0.03, free="E")
            s = fve.run_par(a, backend="cpu", order=order)
            assert 0.0 < s["outflow_m3"] < vol0, (order, s["outflow_m3"], vol0)
            assert abs(s["mass_error_m3"]) < 1e-5 * vol0, \
                "order {}: {:+.3g} m3 of {:.0f} m3 came from outside the model".format(
                    order, s["mass_error_m3"], vol0)
            assert s["final_volume_m3"] < vol0, (order, s["final_volume_m3"], vol0)
        finally:
            shutil.rmtree(d, True)


@test
def metalflood_fv2_lake_at_rest_is_well_balanced():
    """The 2nd-order FV2 (MUSCL + SSP-RK2) engine holds a lake at rest over a bumpy bed: no
    spurious velocity and the still-water depth unchanged to float32 round-off. The minmod limiter
    collapses the free-surface slope to zero at rest, so FV2 reduces exactly to FV1 there."""
    _need_cpu_build()
    d = _tmp()
    try:
        ny, nx = 20, 20
        rng = np.random.default_rng(0)
        z = rng.uniform(0.0, 2.0, size=(ny, nx))
        h0 = np.maximum(3.0 - z, 0.0)
        p = _fv_deck(os.path.join(d, "lake"), z, h0, dx=5.0, sim=200.0, n=0.0)
        s = fve.run_par(p, backend="cpu", order=2)
        assert s["scheme"] == "fv2" and s["backend"] == "cpu"
        vc = _res(os.path.join(d, "lake"), "maxVc")
        hm = _res(os.path.join(d, "lake"), "max")
        vmax = vc[vc != bl.NODATA].max()
        drift = np.abs(hm[h0 > 1e-6] - h0[h0 > 1e-6]).max()
        assert vmax < 1e-3, "spurious speed {:.2e} m/s".format(vmax)
        assert drift < 1e-3, "depth drift {:.2e} m".format(drift)
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_fv2_reproduces_the_ritter_dam_break():
    """The 2nd-order FV2 engine on a dry-bed dam break: depth at the dam approaches Ritter's
    4h0/9, the fan matches the analytical rarefaction, and the front is correctly placed."""
    _need_cpu_build()
    d = _tmp()
    try:
        ny, nx, dx, h0, dam = 1, 801, 1.0, 1.0, 400
        z = np.zeros((ny, nx))
        hinit = np.zeros((ny, nx)); hinit[0, :dam] = h0
        p = _fv_deck(os.path.join(d, "ritter"), z, hinit, dx=dx, sim=8.0, n=0.0)
        deck = fve.Deck(p)
        bk = mfb.CpuBackend(mfb.FV2_SPEC)
        eng = fve.Engine(deck, bk)
        t, T = 0.0, 8.0
        while t < T - 1e-6:
            out = eng.batch(t, T, fve.BATCH_STEPS, clip=True)
            if out["steps"] == 0:
                break
            t += out["t_local"]
        h = eng.h2().astype(np.float64)[0].copy()
        bk.close()
        c0 = math.sqrt(_G * h0)
        xc = (np.arange(nx) + 0.5 - dam) * dx

        def ritter_h(x):
            xi = x / T
            if xi <= -c0:
                return h0
            if xi >= 2 * c0:
                return 0.0
            return (2 * c0 - xi) ** 2 / (9 * _G)
        ha = np.array([ritter_h(x) for x in xc])
        assert abs(h[dam] - 4 * h0 / 9) < 0.02, "h@dam {:.4f}".format(h[dam])
        inner = ha > 0.05
        assert np.abs(h[inner] - ha[inner]).mean() < 0.02, np.abs(h[inner] - ha[inner]).mean()
        front = xc[h > 1e-3].max()
        assert 0.70 * (2 * c0 * T) < front <= 2 * c0 * T + dx, "front {:.1f} m".format(front)
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_fv2_conserves_water():
    """The 2nd-order FV2 engine keeps mass: a closed valley filled by an inflow ends with a volume
    error far under a tenth of a percent of what was injected."""
    _need_cpu_build()
    d = _tmp()
    try:
        a = valley_deck(os.path.join(d, "v"), free="", hole=False, pond=False, gauge=False)
        s = fve.run_par(a, backend="cpu", order=2)
        assert s["scheme"] == "fv2"
        assert abs(s["mass_error_m3"]) < 1e-3 * max(s["injected_m3"], 1.0), s["mass_error_m3"]
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_fv2_gpu_matches_cpu_build_and_repeats_exactly():
    """FV2 on the Metal GPU against the CPU build, and two GPU runs of the same deck against each other.
    Before Runner 3.52.0 k_cont_fv2 read its neighbours' h while overwriting its own, a read-after-write
    race: the GPU answer depended on the order the threads happened to run in. It now reads the
    stage-start copy hs, so the GPU repeats bit for bit and agrees with the CPU build to float
    round-off. Runs only on a Mac with a Metal GPU (the macOS CI job, PierreD's Mac)."""
    ok, why = mfb.metal_available()
    if not ok:
        raise Skip("no Metal GPU here ({})".format(why))
    _need_cpu_build()
    d = _tmp()
    try:
        runs = {}
        for tag, backend in (("cpu", "cpu"), ("gpu1", "metal"), ("gpu2", "metal")):
            deck = valley_deck(os.path.join(d, tag))
            s = fve.run_par(deck, backend=backend, order=2)
            assert s["scheme"] == "fv2" and s["backend"] == backend, (tag, s)
            runs[tag] = s
        for ext in ("max", "maxVc", "inittm"):
            g1 = _res(os.path.join(d, "gpu1"), ext)
            g2 = _res(os.path.join(d, "gpu2"), ext)
            assert np.array_equal(g1, g2), (ext, "GPU FV2 runs differ: a cell-order race is back")
        assert runs["gpu1"]["steps"] == runs["gpu2"]["steps"], runs
        sa, sb = runs["cpu"], runs["gpu1"]
        assert abs(sa["steps"] - sb["steps"]) <= max(3, sa["steps"] // 200), (sa, sb)
        for ext, tol in (("max", 0.01), ("maxVc", 0.1), ("inittm", 0.01)):
            x = _res(os.path.join(d, "cpu"), ext)
            y = _res(os.path.join(d, "gpu1"), ext)
            m = (x != bl.NODATA) & (y != bl.NODATA)
            assert np.abs(x - y)[m].max() <= tol, (ext, np.abs(x - y)[m].max())
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_dg2_gpu_matches_cpu_build_and_repeats_exactly():
    """DG2 on the Metal GPU against the CPU build, and two GPU runs against each other (repo audit
    2026-11-23). Runner 3.67.0 made DG2 reconstruct velocities as primitives so it no longer swings
    with the last bit of rounding; on PierreD's M2 Pro the GPU then matched the CPU build. Same
    tolerances as the FV2 test. Runs only on a Mac with a Metal GPU (the macOS CI job, PierreD's Mac)."""
    ok, why = mfb.metal_available()
    if not ok:
        raise Skip("no Metal GPU here ({})".format(why))
    _need_cpu_build()
    d = _tmp()
    try:
        runs = {}
        for tag, backend in (("cpu", "cpu"), ("gpu1", "metal"), ("gpu2", "metal")):
            deck = valley_deck(os.path.join(d, tag))
            s = fve.run_par(deck, backend=backend, order=3)
            assert s["scheme"] == "dg2" and s["backend"] == backend, (tag, s)
            runs[tag] = s
        for ext in ("max", "maxVc", "inittm"):
            g1 = _res(os.path.join(d, "gpu1"), ext)
            g2 = _res(os.path.join(d, "gpu2"), ext)
            assert np.array_equal(g1, g2), (ext, "GPU DG2 runs differ: a cell-order race is back")
        assert runs["gpu1"]["steps"] == runs["gpu2"]["steps"], runs
        sa, sb = runs["cpu"], runs["gpu1"]
        assert abs(sa["steps"] - sb["steps"]) <= max(3, sa["steps"] // 200), (sa, sb)
        for ext, tol in (("max", 0.01), ("maxVc", 0.1), ("inittm", 0.01)):
            x = _res(os.path.join(d, "cpu"), ext)
            y = _res(os.path.join(d, "gpu1"), ext)
            m = (x != bl.NODATA) & (y != bl.NODATA)
            assert np.abs(x - y)[m].max() <= tol, (ext, np.abs(x - y)[m].max())
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_dg2_lake_at_rest_is_well_balanced():
    """The 2nd-order DG2 (RKDG2) engine holds a lake at rest over a bumpy bed: no spurious velocity
    and the still-water depth unchanged. DG2's slope limiter (on by default) collapses the evolved
    free-surface slopes to zero at rest, so the scheme stays well balanced in float32."""
    _need_cpu_build()
    d = _tmp()
    try:
        ny, nx = 20, 20
        rng = np.random.default_rng(0)
        z = rng.uniform(0.0, 2.0, size=(ny, nx))
        h0 = np.maximum(3.0 - z, 0.0)
        p = _fv_deck(os.path.join(d, "lake"), z, h0, dx=5.0, sim=200.0, n=0.0)
        s = fve.run_par(p, backend="cpu", order=3)
        assert s["scheme"] == "dg2" and s["backend"] == "cpu"
        vc = _res(os.path.join(d, "lake"), "maxVc")
        hm = _res(os.path.join(d, "lake"), "max")
        vmax = vc[vc != bl.NODATA].max()
        drift = np.abs(hm[h0 > 1e-6] - h0[h0 > 1e-6]).max()
        assert vmax < 1e-3, "spurious speed {:.2e} m/s".format(vmax)
        assert drift < 1e-3, "depth drift {:.2e} m".format(drift)
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_dg2_reproduces_the_ritter_dam_break():
    """The 2nd-order DG2 engine on a dry-bed dam break: depth at the dam approaches Ritter's 4h0/9,
    the fan matches the analytical rarefaction, and the front is correctly placed."""
    _need_cpu_build()
    d = _tmp()
    try:
        ny, nx, dx, h0, dam = 1, 801, 1.0, 1.0, 400
        z = np.zeros((ny, nx))
        hinit = np.zeros((ny, nx)); hinit[0, :dam] = h0
        p = _fv_deck(os.path.join(d, "ritter"), z, hinit, dx=dx, sim=8.0, n=0.0)
        deck = fve.Deck(p)
        bk = mfb.CpuBackend(mfb.DG2_SPEC)
        eng = fve.Engine(deck, bk)
        t, T = 0.0, 8.0
        while t < T - 1e-6:
            out = eng.batch(t, T, fve.BATCH_STEPS, clip=True)
            if out["steps"] == 0:
                break
            t += out["t_local"]
        h = eng.h2().astype(np.float64)[0].copy()
        bk.close()
        c0 = math.sqrt(_G * h0)
        xc = (np.arange(nx) + 0.5 - dam) * dx

        def ritter_h(x):
            xi = x / T
            if xi <= -c0:
                return h0
            if xi >= 2 * c0:
                return 0.0
            return (2 * c0 - xi) ** 2 / (9 * _G)
        ha = np.array([ritter_h(x) for x in xc])
        assert abs(h[dam] - 4 * h0 / 9) < 0.02, "h@dam {:.4f}".format(h[dam])
        inner = ha > 0.05
        assert np.abs(h[inner] - ha[inner]).mean() < 0.02, np.abs(h[inner] - ha[inner]).mean()
        front = xc[h > 1e-3].max()
        assert 0.70 * (2 * c0 * T) < front <= 2 * c0 * T + dx, "front {:.1f} m".format(front)
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_dg2_conserves_water():
    """The 2nd-order DG2 engine keeps mass: a closed valley filled by an inflow ends with a volume
    error far under a tenth of a percent of what was injected."""
    _need_cpu_build()
    d = _tmp()
    try:
        a = valley_deck(os.path.join(d, "v"), free="", hole=False, pond=False, gauge=False)
        s = fve.run_par(a, backend="cpu", order=3)
        assert s["scheme"] == "dg2"
        assert abs(s["mass_error_m3"]) < 1e-3 * max(s["injected_m3"], 1.0), s["mass_error_m3"]
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_dg2_limiter_is_a_deck_keyword():
    """The DG2 slope limiter is on by default and 'nolimitslopes' in the .par turns it off (the raw
    unlimited scheme). The deck exposes the choice the way LISFLOOD-FP's limitslopes keyword does."""
    _need_cpu_build()
    d = _tmp()
    try:
        z = np.zeros((4, 4))
        h0 = np.ones((4, 4))
        p_on = _fv_deck(os.path.join(d, "on"), z, h0, dx=5.0, sim=1.0, n=0.0)
        assert fve.Deck(p_on).dg2_limiter is True
        p_off = _fv_deck(os.path.join(d, "off"), z, h0, dx=5.0, sim=1.0, n=0.0, free="")
        with open(p_off, "a") as f:
            f.write("nolimitslopes\n")
        assert fve.Deck(p_off).dg2_limiter is False
    finally:
        shutil.rmtree(d, True)


@test
def fv_engine_is_a_runner_engine_choice():
    """Runner 3.23.0: 'shock' (or 'gpu-fv') selects Boann's shock-capturing solver; it runs
    in-process, is labelled as not LISFLOOD-FP everywhere, and is a FLOOD_ENGINE choice of its
    own."""
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.damsuite import record
    for w in ("shock", "SHOCK", " gpu-fv ", "hllc"):
        assert lf.resolve_exe(w) == lf.GPU_FV_EXE, w
    assert os.path.isfile(lf.GPU_FV_EXE)
    assert lf.is_gpu_fv(lf.GPU_FV_EXE) and lf.is_inprocess(lf.GPU_FV_EXE)
    assert not lf.is_gpu(lf.GPU_FV_EXE) and not lf.is_gpu_fv(lf.GPU_EXE)
    assert "NOT LISFLOOD-FP" in lf.engine_label(lf.GPU_FV_EXE)
    assert "NOT LISFLOOD-FP" in lf.describe_exe(lf.GPU_FV_EXE)
    assert lf.engine_name(lf.GPU_FV_EXE) == "Boann (shock-capturing)"
    blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": lf.GPU_FV_EXE}}})
    assert blk["model"].startswith("Boann, shock-capturing"), blk
    assert not blk["built_in"]
    blk = record._engine_block(None, {"software": {"lisflood_exe": {
        "path": "C:\\x\\core\\metalflood\\engine_fv.py"}}})
    assert blk["model"].startswith("Boann, shock-capturing"), blk
    # the ACC engine must still label as Boann ACC, not the shock-capturing one
    blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": lf.GPU_EXE}}})
    assert blk["model"].startswith("Boann") and "shock" not in blk["model"], blk
    try:                                                    # the Processing layer needs QGIS
        from nd_breach_runner import algorithms as algs
    except ImportError:
        algs = None
    if algs is not None:
        assert algs.FLOOD_ENGINES[2] == "gpu-fv"
        assert len(algs.FLOOD_ENGINES_TEXT) == len(algs.FLOOD_ENGINES)


def fv2_engine_is_a_runner_engine_choice():
    """Runner 3.33.0: 'fv2' (or 'gpu-fv2' / 'muscl') selects Boann's 2nd-order shock-capturing
    solver (MUSCL + SSP-RK2); it runs in-process, is labelled as not LISFLOOD-FP everywhere, is
    distinct from the 1st-order and ACC engines, and is a FLOOD_ENGINE choice of its own."""
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.damsuite import record
    for w in ("fv2", "FV2", " gpu-fv2 ", "muscl"):
        assert lf.resolve_exe(w) == lf.GPU_FV2_EXE, w
    assert os.path.isfile(lf.GPU_FV2_EXE)
    assert lf.is_gpu_fv2(lf.GPU_FV2_EXE) and lf.is_inprocess(lf.GPU_FV2_EXE)
    assert lf.is_gpu_fv_any(lf.GPU_FV2_EXE) and lf.is_gpu_any(lf.GPU_FV2_EXE)
    # distinct file from the 1st-order and ACC engines; the FV1/ACC predicates must not match it
    assert not lf.is_gpu_fv(lf.GPU_FV2_EXE) and not lf.is_gpu(lf.GPU_FV2_EXE)
    assert not lf.is_gpu_fv2(lf.GPU_FV_EXE) and not lf.is_gpu_fv2(lf.GPU_EXE)
    assert "NOT LISFLOOD-FP" in lf.engine_label(lf.GPU_FV2_EXE)
    assert "2nd order" in lf.engine_label(lf.GPU_FV2_EXE)
    assert "NOT LISFLOOD-FP" in lf.describe_exe(lf.GPU_FV2_EXE)
    assert lf.engine_name(lf.GPU_FV2_EXE) == "Boann (shock-capturing, 2nd order)"
    blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": lf.GPU_FV2_EXE}}})
    assert blk["model"].startswith("Boann, shock-capturing 2nd order"), blk
    assert not blk["built_in"]
    blk = record._engine_block(None, {"software": {"lisflood_exe": {
        "path": "C:\\x\\core\\metalflood\\engine_fv2.py"}}})
    assert blk["model"].startswith("Boann, shock-capturing 2nd order"), blk
    # the 1st-order FV engine must still label as 1st order, not 2nd
    blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": lf.GPU_FV_EXE}}})
    assert blk["model"].startswith("Boann, shock-capturing") and "2nd order" not in blk["model"], blk
    try:                                                    # the Processing layer needs QGIS
        from nd_breach_runner import algorithms as algs
    except ImportError:
        algs = None
    if algs is not None:
        assert algs.FLOOD_ENGINES[3] == "gpu-fv2"
        assert len(algs.FLOOD_ENGINES_TEXT) == len(algs.FLOOD_ENGINES)


def dg2_engine_is_a_runner_engine_choice():
    """Runner 3.34.0: 'dg2' (or 'gpu-dg2' / 'rkdg2' / 'galerkin') selects Boann's 2nd-order
    discontinuous-Galerkin solver; it runs in-process, is labelled as not LISFLOOD-FP everywhere, is
    distinct from the FV and ACC engines, and is a FLOOD_ENGINE choice of its own."""
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.damsuite import record
    for w in ("dg2", "DG2", " gpu-dg2 ", "rkdg2", "galerkin"):
        assert lf.resolve_exe(w) == lf.GPU_DG2_EXE, w
    assert os.path.isfile(lf.GPU_DG2_EXE)
    assert lf.is_gpu_dg2(lf.GPU_DG2_EXE) and lf.is_inprocess(lf.GPU_DG2_EXE)
    assert lf.is_gpu_shock(lf.GPU_DG2_EXE) and lf.is_gpu_any(lf.GPU_DG2_EXE)
    # distinct file from the FV and ACC engines; those predicates must not match it, nor it them
    assert not lf.is_gpu_fv(lf.GPU_DG2_EXE) and not lf.is_gpu_fv2(lf.GPU_DG2_EXE)
    assert not lf.is_gpu(lf.GPU_DG2_EXE) and not lf.is_gpu_fv_any(lf.GPU_DG2_EXE)
    assert not lf.is_gpu_dg2(lf.GPU_FV2_EXE) and not lf.is_gpu_dg2(lf.GPU_EXE)
    assert "NOT LISFLOOD-FP" in lf.engine_label(lf.GPU_DG2_EXE)
    assert "Galerkin" in lf.engine_label(lf.GPU_DG2_EXE)
    assert "NOT LISFLOOD-FP" in lf.describe_exe(lf.GPU_DG2_EXE)
    assert lf.engine_name(lf.GPU_DG2_EXE) == "Boann (discontinuous Galerkin, 2nd order)"
    blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": lf.GPU_DG2_EXE}}})
    assert blk["model"].startswith("Boann, discontinuous Galerkin 2nd order"), blk
    assert not blk["built_in"]
    blk = record._engine_block(None, {"software": {"lisflood_exe": {
        "path": "C:\\x\\core\\metalflood\\engine_dg2.py"}}})
    assert blk["model"].startswith("Boann, discontinuous Galerkin 2nd order"), blk
    # the 2nd-order FV engine must still label as shock-capturing, not Galerkin
    blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": lf.GPU_FV2_EXE}}})
    assert "Galerkin" not in blk["model"], blk
    try:                                                    # the Processing layer needs QGIS
        from nd_breach_runner import algorithms as algs
    except ImportError:
        algs = None
    if algs is not None:
        assert algs.FLOOD_ENGINES[4] == "gpu-dg2"
        assert len(algs.FLOOD_ENGINES_TEXT) == len(algs.FLOOD_ENGINES)


@test
def sgc_engine_is_retired_and_its_slot_kept():
    """Runner 3.131.0 / Boann 8.8.0: Boann's sub-grid-channel engine (gpu-sgc, Runner 3.36.0) is
    retired. Its words and old engine paths stop with SGC_RETIRED_MSG; the FLOOD_ENGINE slot 5 stays
    (labelled Retired) so saved indices do not move; an old manifest still reads as that engine."""
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.damsuite import record
    for w in ("sgc", "SGC", " gpu-sgc ", "metal-sgc", "C:\\x\\core\\metalflood\\engine_sgc.py"):
        try:
            lf.resolve_exe(w)
            raise AssertionError("expected ModelError for {!r}".format(w))
        except lf.ModelError as e:
            assert "retired" in str(e) and "gpu-subli" in str(e), str(e)
    assert not os.path.exists(os.path.join(lf.BOANN_DIR, "engine_sgc.py"))
    assert not hasattr(lf, "GPU_SGC_EXE") and not hasattr(lf, "is_gpu_sgc")
    # a manifest from before 3.128.0 still names the engine it ran
    blk = record._engine_block(None, {"software": {"lisflood_exe": {
        "path": "C:\\x\\core\\metalflood\\engine_sgc.py"}}})
    assert blk["model"].startswith("Boann, sub-grid channels"), blk
    # the plain ACC engine must NOT be read as sub-grid channels
    blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": lf.GPU_EXE}}})
    assert "sub-grid" not in blk["model"], blk
    try:
        from nd_breach_runner import algorithms as algs
    except ImportError:
        algs = None
    if algs is not None:
        assert algs.FLOOD_ENGINES[5] == "gpu-sgc"       # the slot stays: no saved index moves
        assert algs.FLOOD_ENGINES_TEXT[5].startswith("Retired:")
        assert algs.FLOOD_ENGINES[4] == "gpu-dg2"
        assert len(algs.FLOOD_ENGINES_TEXT) == len(algs.FLOOD_ENGINES)
        # Runner 3.39.0: find_lisflood delegates the FLOOD_ENGINE dropdown to resolve_exe, so every
        # live engine the dropdown offers must map to a distinct engine exe (an inlined mapping once
        # left an engine unreachable, #446). This guards that drift for every entry.
        exe_for = {"gpu": lf.GPU_EXE, "gpu-fv": lf.GPU_FV_EXE, "gpu-fv2": lf.GPU_FV2_EXE,
                   "gpu-dg2": lf.GPU_DG2_EXE,
                   "gpu-subfv": lf.GPU_SUBFV_EXE, "gpu-subli": lf.GPU_SUBLI_EXE,
                   "gpu-fvq": lf.GPU_FVQ_EXE, "gpu-accq": lf.GPU_ACCQ_EXE}
        for _w in algs.FLOOD_ENGINES[1:]:               # every engine except LISFLOOD-FP (index 0)
            if _w in ("auto", "gpu-sgc"):               # auto: tested below; gpu-sgc: retired
                continue
            assert lf.resolve_exe(_w) == exe_for[_w], _w
        assert lf.resolve_exe("lisflood") == "lisflood"  # not an engine word -> returned verbatim


@test
def recommended_auto_engine_choice():
    """Runner 3.44.0: 'Recommended (auto)' is appended (no saved index moves), labels are plain (no
    'Apple GPU' - the engine also runs on the CPU), and choose_auto picks Boann ACC on an Apple GPU,
    else an installed LISFLOOD-FP, else Boann on an Intel Arc (Windows) or on the CPU, else nothing
    (with a reason). An Arc changes the words, not the engine."""
    import os
    import tempfile
    from unittest import mock
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.core.metalflood import backends as mfb
    from nd_breach_runner.core.metalflood import opencl_backend as mfo
    for w in ("auto", " Auto ", "recommended", "Recommended (auto)"):
        assert lf.is_auto_word(w), w
    assert not lf.is_auto_word("gpu") and not lf.is_auto_word("")
    fake_lf = os.path.join(tempfile.mkdtemp(prefix="autolf_"), "lisflood")
    open(fake_lf, "w").close()
    env = {k: v for k, v in os.environ.items() if k != "DAMSAFETY_MF_BACKEND"}
    with mock.patch.dict(os.environ, env, clear=True):
        with mock.patch.object(mfb, "metal_available", return_value=(True, "M2 Pro")):
            exe, why = lf.choose_auto(fake_lf)
            assert exe == lf.GPU_EXE and "GPU" in why, why
        with mock.patch.object(mfb, "metal_available", return_value=(False, "not macOS")):
            exe, why = lf.choose_auto(fake_lf)
            assert exe == fake_lf and "LISFLOOD-FP" in why, why
            with mock.patch.object(mfb, "prebuilt_available", return_value=True), \
                    mock.patch.object(mfo, "arc_available", return_value=(False, "no Arc")):
                exe, why = lf.choose_auto("")
                assert exe == lf.GPU_EXE and "CPU" in why, why
            arc = (True, "Intel(R) Arc(TM) Test GPU")
            with mock.patch.object(mfb, "prebuilt_available", return_value=True), \
                    mock.patch.object(mfo, "arc_available", return_value=arc), \
                    mock.patch.object(sys, "platform", "win32"):
                exe, why = lf.choose_auto("")
                assert exe == lf.GPU_EXE and "Arc" in why and "CPU" not in why, why
                assert lf.choose_auto(fake_lf)[0] == fake_lf
            with mock.patch.object(mfb, "prebuilt_available", return_value=False), \
                    mock.patch.object(mfb, "find_compiler", return_value=None):
                exe, why = lf.choose_auto(os.path.join(os.path.dirname(fake_lf), "missing"))
                assert exe == "" and "no flood engine" in why, why
    try:
        from nd_breach_runner import algorithms as algs
    except ImportError:
        algs = None
    if algs is not None:
        assert algs.FLOOD_ENGINES[:7] == ("lisflood", "gpu", "gpu-fv", "gpu-fv2", "gpu-dg2",
                                          "gpu-sgc", "gpu-subfv")   # saved indices unchanged
        # (index 5, gpu-sgc, is retired since 3.131.0 but keeps its slot)
        assert algs.FLOOD_ENGINES[7] == "auto"
        assert algs.FLOOD_ENGINES[8] == "gpu-subli"                 # 3.79.0, appended
        assert len(algs.FLOOD_ENGINES_TEXT) == len(algs.FLOOD_ENGINES)
        assert not any("Apple GPU" in t for t in algs.FLOOD_ENGINES_TEXT)
        assert algs.FLOOD_ENGINES_TEXT[7].startswith("Recommended (auto)")
        for i in (3, 4, 6):
            assert algs.FLOOD_ENGINES_TEXT[i].startswith("Advanced:"), i

@test
def boann_shock_engines_rerun_at_a_cfl_they_honour():
    """The mass-balance re-run (workflow: volume error over STABILITY_RETRY_PCT) must change
    something for Boann's shock-capturing engines. It used CFL 0.5, which FV1 / FV2 / DG2 / sub-grid
    FV clamp to their own ceiling (0.45 or 1/3), and theta, which they ignore, so it re-ran them
    unchanged (twice the time, the same 3.5 % error on the Lake Delhi gate). They now re-run at
    STABLE_CFL_SHOCK, below every ceiling, and the engines really take more steps at it; the ACC /
    LISFLOOD-FP re-run is unchanged."""
    import re
    from nd_breach_runner.core import lisflood as lf
    for e in (lf.GPU_FV_EXE, lf.GPU_FV2_EXE, lf.GPU_DG2_EXE, lf.GPU_SUBFV_EXE):
        assert lf.stable_cfl(e) == lf.STABLE_CFL_SHOCK, e
    for e in (lf.GPU_EXE, lf.GPU_SUBLI_EXE, "/usr/local/bin/lisflood", ""):
        assert lf.stable_cfl(e) == lf.STABLE_CFL, e
    here = lf.BOANN_DIR                    # DamSafety_Core/boann/hydro (Runner 3.101.1: one copy, in the Core)
    for k in ("kernels_fv.metal", "kernels_fv2.metal", "kernels_dg2.metal", "kernels_subfv.metal"):
        with open(os.path.join(here, k), encoding="utf-8") as f:
            m = re.search(r"#define MF_(?:DG2_CFL|CFL_CAP) ([0-9.]+)f", f.read())
        cap = float(m.group(1))
        assert lf.STABLE_CFL_SHOCK < cap, (k, cap)
    _need_cpu_build()
    d = _tmp()
    try:
        z = np.zeros((6, 30))
        h0 = np.where(np.arange(30)[None, :] < 10, 2.0, 0.5) * np.ones((6, 1))
        steps = []
        for cfl in (None, lf.STABLE_CFL_SHOCK):
            a = _fv_deck(os.path.join(d, str(cfl)), z, h0, dx=5.0, sim=30.0, n=0.03)
            if cfl is not None:
                with open(a, "a") as f:
                    f.write("cfl {}\n".format(cfl))
            steps.append(fve.run_par(a, backend="cpu", order=1)["steps"])
        assert steps[1] > 1.5 * steps[0], steps
    finally:
        shutil.rmtree(d, True)


@test
def subfv_engine_is_a_runner_engine_choice():
    """Runner 3.42.0: 'subfv' (or 'gpu-subfv' / 'metal-subfv' / 'sub-grid fv') selects Boann's
    sub-grid finite-volume solver; it runs in-process, is shock-capturing family, is labelled as not
    LISFLOOD-FP everywhere, is distinct from every other engine, is a FLOOD_ENGINE choice of its own,
    and the 'subgrid r' coarsening factor reaches the .par for that engine only."""
    import os
    import tempfile
    import numpy as np
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.damsuite import record
    from nd_breach_runner.core.breach import Hydrograph
    from nd_breach_runner.core.grid import Grid
    for w in ("subfv", "SUBFV", " gpu-subfv ", "metal-subfv", "sub-grid fv"):
        assert lf.resolve_exe(w) == lf.GPU_SUBFV_EXE, w
    e = lf.GPU_SUBFV_EXE
    assert os.path.isfile(e)
    assert lf.is_gpu_subfv(e) and lf.is_inprocess(e) and lf.is_gpu_any(e)
    assert lf.is_gpu_shock(e)                              # sub-grid FV is an HLLC (shock) scheme
    # distinct file from every other engine; predicates must not cross-match
    assert not (lf.is_gpu(e) or lf.is_gpu_fv_any(e) or lf.is_gpu_dg2(e) or lf.is_gpu_subli(e))
    for other in (lf.GPU_EXE, lf.GPU_FV_EXE, lf.GPU_FV2_EXE, lf.GPU_DG2_EXE, lf.GPU_SUBLI_EXE):
        assert not lf.is_gpu_subfv(other), other
    assert "NOT LISFLOOD-FP" in lf.engine_label(e) and "sub-grid finite volume" in lf.engine_label(e)
    assert "NOT LISFLOOD-FP" in lf.describe_exe(e)
    assert lf.engine_name(e) == "Boann (sub-grid finite volume)"
    blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": e}}})
    assert blk["model"].startswith("Boann, sub-grid finite volume") and not blk["built_in"], blk
    blk = record._engine_block(None, {"software": {"lisflood_exe": {
        "path": "C:\\x\\core\\metalflood\\engine_subfv.py"}}})
    assert blk["model"].startswith("Boann, sub-grid finite volume"), blk
    # the (retired) sub-grid-CHANNEL engine must NOT be read as sub-grid finite volume
    assert "finite volume" not in record._engine_block(
        None, {"software": {"lisflood_exe": {"path": "/p/DamSafety_Core/boann/hydro/engine_sgc.py"}}})["model"]
    try:
        from nd_breach_runner import algorithms as algs
    except ImportError:
        algs = None
    if algs is not None:
        assert algs.FLOOD_ENGINES[6] == "gpu-subfv"
        assert algs.FLOOD_ENGINES[5] == "gpu-sgc"          # the others did not move (retired slot)
        assert len(algs.FLOOD_ENGINES_TEXT) == len(algs.FLOOD_ENGINES)
    # the 'subgrid r' coarsening factor reaches the .par for the sub-grid-FV engine only
    d = tempfile.mkdtemp(prefix="subfvpar_")
    dem = Grid(np.full((8, 8), 10.0), 0.0, 80.0, 10.0)
    hy = Hydrograph(np.array([0.0, 60.0]), np.array([1.0, 0.0]), "t")
    st = lf.LisfloodSettings(e, sim_time_s=60.0, subgrid_r=5)
    par = lf.write_inputs(d, dem, (5.0, 40.0), hy, st)
    assert "subgrid 5" in open(par, encoding="utf-8").read()
    # a non-subfv engine with the same setting does NOT get the keyword
    st2 = lf.LisfloodSettings(lf.GPU_FV_EXE, sim_time_s=60.0, subgrid_r=5)
    par2 = lf.write_inputs(tempfile.mkdtemp(prefix="subfvpar2_"), dem, (5.0, 40.0), hy, st2)
    assert "subgrid" not in open(par2, encoding="utf-8").read()


@test
def subfv_coarsening_factor_is_a_cli_config_key():
    """Runner 3.49.0: a headless run sets the sub-grid FV coarsening factor with model.subgrid_r
    (1-8), as the run tool does with SUBGRID_R. It lands on the same run setting the tool writes
    (user_subgrid_r), so workflow forwards it to the .par the same way. A config without the key
    leaves the settings - and so the resume key of every existing run - exactly as they were."""
    import importlib
    from nd_breach_runner.core import workflow
    cli = importlib.import_module("nd_breach_runner.scripts.ndbreach_cli")
    assert cli.MODEL_KEYS["subgrid_r"] == ("user_subgrid_r", ("int", 1, 8))
    opts = type("O", (), {"lisflood": sys.executable})()
    st = cli.build_settings(cli.Config({"model": {"subgrid_r": 8}}, ""), opts, need_models=False)
    assert st.user_subgrid_r == 8 and isinstance(st.user_subgrid_r, int)
    assert workflow.key_settings(st)["user_subgrid_r"] == 8      # a different r is a different run
    plain = cli.build_settings(cli.Config({"model": {}}, ""), opts, need_models=False)
    assert plain.user_subgrid_r is None and workflow.RunSettings().user_subgrid_r is None
    assert "user_subgrid_r" not in workflow.key_settings(plain)   # earlier checkpoints still resume
    for bad in (0, 9, 2.5, "4"):
        try:
            cli._check_value("model.subgrid_r", bad, cli.MODEL_KEYS["subgrid_r"][1])
        except cli.CliError:
            continue
        raise AssertionError("model.subgrid_r accepted {!r}".format(bad))
    # the run tool writes the same attribute, and workflow reads it for the .par keyword
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert "st.user_subgrid_r = " in open(os.path.join(here, "algorithms.py"), encoding="utf-8").read()
    assert 'kw["subgrid_r"] = int(st.user_subgrid_r)' in open(
        os.path.join(here, "core", "workflow.py"), encoding="utf-8").read()


@test
def metalflood_cpu_openmp_matches_one_core():
    """The multi-core (OpenMP) CPU build gives the same bits as the one-core build for every Boann
    engine (ACC, FV1, FV2, DG2, sub-grid FV, sub-grid local inertial): every reduction in the kernels is an integer
    add / max / min, so the order the cores finish in cannot change the answer."""
    _need_cpu_build()
    from nd_breach_runner.core.metalflood import engine_fv2 as fv2e, engine_dg2 as dg2e
    from nd_breach_runner.core.metalflood import engine_subfv as sfve
    from nd_breach_runner.core.metalflood import subfv_backend as sfb
    from nd_breach_runner.core.metalflood import engine_nit as nite, nit_backend as nib
    keep = {k: os.environ.get(k) for k in ("DAMSAFETY_MF_OPENMP", "DAMSAFETY_MF_THREADS")}
    try:
        os.environ["DAMSAFETY_MF_OPENMP"] = "1"
        if not mfb.build_cpu_library(a9b.ACC9_SPEC).endswith("_omp" + mfb.library_ext()):
            raise Skip("this C++ compiler has no OpenMP")
        engines = (("acc", mf.run_par, a9b.ACC9_SPEC), ("fv", fve.run_par, mfb.FV_SPEC),
                   ("fv2", fv2e.run_par, mfb.FV2_SPEC), ("dg2", dg2e.run_par, mfb.DG2_SPEC),
                   ("subfv", sfve.run_par, sfb.SUBFV_SPEC), ("nit", nite.run_par, nib.NIT_SPEC))
        d = _tmp()
        try:
            for name, run, spec in engines:
                outs = []
                for mode, threads in (("0", "1"), ("1", "4")):
                    os.environ["DAMSAFETY_MF_OPENMP"] = mode
                    os.environ["DAMSAFETY_MF_THREADS"] = threads
                    lib = mfb.build_cpu_library(spec)
                    assert ("_omp" in os.path.basename(lib)) == (mode == "1"), lib
                    f = os.path.join(d, "{}_{}".format(name, mode))
                    p = valley_deck(f, ny=72, nx=110, sim_s=1800.0, hole=False, pond=False,
                                    gauge=False, free="E")
                    st = run(p, backend="cpu")
                    outs.append((st, {e: _res(f, e) for e in ("max", "maxVc", "inittm")}))
                (s1, r1), (sn, rn) = outs
                assert s1["steps"] == sn["steps"], (name, s1["steps"], sn["steps"])
                for e in r1:
                    assert np.array_equal(r1[e], rn[e]), (name, e, float(np.abs(r1[e] - rn[e]).max()))
                assert s1["final_volume_m3"] == sn["final_volume_m3"], name
        finally:
            shutil.rmtree(d, True)
    finally:
        for k, v in keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@test
def metalflood_cpu_prefers_a_prebuilt_library():
    """A CPU build shipped in prebuilt/<platform>/ under these sources' name is used before the
    cache or a compiler; a file there that does not open is skipped."""
    _need_cpu_build()
    keep = {k: os.environ.get(k) for k in ("DAMSAFETY_MF_OPENMP", "DAMSAFETY_MF_CACHE")}
    lib_dir = os.path.join(mfb.PREBUILT_DIR, mfb.platform_tag())
    made_root = not os.path.isdir(mfb.PREBUILT_DIR)
    made_dir = not os.path.isdir(lib_dir)
    d = _tmp()
    made = []
    try:
        os.environ["DAMSAFETY_MF_CACHE"] = os.path.join(d, "cache")
        os.environ["DAMSAFETY_MF_OPENMP"] = "0"
        built = mfb.build_cpu_library(mfb.FV_SPEC)            # one-core build, in the cache
        os.makedirs(lib_dir, exist_ok=True)
        serial = os.path.join(lib_dir, mfb.cpu_library_name(mfb.FV_SPEC, mfb.library_ext(), False))
        omp = os.path.join(lib_dir, mfb.cpu_library_name(mfb.FV_SPEC, mfb.library_ext(), True))
        for path in (serial, omp):
            if os.path.exists(path):
                raise Skip("a real prebuilt library is present")
        shutil.copy(built, serial)
        made.append(serial)
        with open(omp, "wb") as f:                                # does not open: skipped
            f.write(b"not a library")
        made.append(omp)
        os.environ["DAMSAFETY_MF_OPENMP"] = "1"
        assert mfb.build_cpu_library(mfb.FV_SPEC) == serial
        assert mfb.prebuilt_available(mfb.FV_SPEC)
        bk = mfb.CpuBackend(mfb.FV_SPEC)
        assert bk.lib is not None
        bk.close()
    finally:
        for path in made:
            if os.path.exists(path):
                os.remove(path)
        if made_root:
            shutil.rmtree(mfb.PREBUILT_DIR, True)
        elif made_dir:
            shutil.rmtree(lib_dir, True)
        shutil.rmtree(d, True)
        for k, v in keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v



def _fv2_wetdry_case(ny=30, nx=48, dx=10.0):
    """A dam break onto a dry, rough 1 % slope with ridges and a pit, every edge closed."""
    rng = np.random.default_rng(1)
    xx = np.mgrid[0:ny, 0:nx][1].astype(float)
    z = 0.01 * dx * xx + rng.uniform(0.0, 0.6, (ny, nx))     # rising east, bumps and pits
    z[::7, 24:] += 1.5                                        # ridges across the slope
    z[5:9, 32:36] -= 2.0                                      # a pit
    h0 = np.zeros((ny, nx))
    h0[:, :10] = np.maximum(4.0 + z[:, :10].min() - z[:, :10], 0.0)   # the reservoir
    return z, h0, dx


@test
def metalflood_fv2_wet_dry_front_conserves_mass():
    """Runner 3.83.0 regression for the Runner 3.66.0 FV2 fix (#492; Absaraka DWR-2801, FV2 ended 58 %
    over the injected volume with Qout 0): a dam break onto a dry rough slope in a closed box must
    keep its volume to round-off, with no depth clip and no collapse of the time step. Before 3.66.0
    FV2 reconstructed the DISCHARGE hu and divided it by the reconstructed edge depth; on a thin edge
    that velocity was unbounded (tens of km/s on a 0.3 m cell here), dt fell below 1e-4 s and the
    depth >= 0 clip created water (+4.4 % by 217 s). The step budget makes that code fail rather
    than hang."""
    _need_cpu_build()
    d = _tmp()
    try:
        z, h0, dx = _fv2_wetdry_case()
        sim = 900.0
        p = _fv_deck(os.path.join(d, "wd"), z, h0, dx=dx, sim=sim, n=0.03, free="")
        deck = fve.Deck(p)
        eng = fve.Engine(deck, mfb.CpuBackend(mfb.FV2_SPEC))
        vol0 = float(eng.h2().sum(dtype=np.float64)) * dx * dx
        t, clip, min_dt, batches = 0.0, 0.0, 1e9, 0
        while t < sim - 1e-3 and batches < 120:          # ~20 batches of 64 steps are needed
            out = eng.batch(t, sim, 64, True)
            t += out["t_local"]
            clip += out["clip"]
            min_dt = min(min_dt, out["min_dt"])
            batches += 1
        vol = float(eng.h2().sum(dtype=np.float64)) * dx * dx
        err = (vol - vol0) / vol0
        assert t >= sim - 1e-3, "FV2 did not reach {:.0f} s in {} batches (t {:.1f} s, min dt "\
            "{:.2e} s, volume {:+.3%})".format(sim, batches, t, min_dt, err)
        assert abs(err) < 1e-5, "FV2 volume changed {:+.4%} over a closed wet/dry run".format(err)
        assert clip < 1e-6 * vol0, "the depth clip added {:.3g} m3".format(clip)
        assert min_dt > 0.05, "dt collapsed to {:.2e} s".format(min_dt)
        h = eng.h2()
        hu = eng.a["hu"].reshape(h.shape)
        hv = eng.a["hv"].reshape(h.shape)
        wet = h > 1e-3
        spd = np.hypot(hu, hv)[wet] / h[wet]
        assert spd.max() < 15.0, "unphysical speed {:.1f} m/s".format(spd.max())
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_fv2_has_no_velocity_spikes():
    """Runner 3.66.0: FV2 reconstructed the discharges and divided them by the reconstructed face
    depth eta_face - z, a few mm on a steep bank under a full cell's discharge. On the valley deck
    that made face velocities of 20-30 m/s and momentum spikes in 0.5-2 m of water (maxVc 30.4 m/s,
    43 cells over 5 m/s, where FV1 has 7.8 m/s and 1 cell), and the answer moved by up to 15 cm when
    only the last bit of rounding changed (FMA on, or the Apple GPU against the CPU build). FV2 now
    reconstructs velocities, so a face velocity lies between its cells' velocities: its fastest
    cell is within a quarter of the faster of FV1 and DG2 and its depths stay close to FV1's.
    Boann 8.9.0: FV1's 7.8 m/s cell was the Audusse thin-film artifact on the steep banks; with the
    surface reconstruction (Xia 2017) FV1's fastest cell is 4.4 m/s (none over 5), FV2 6.5 (1 cell),
    DG2 7.3 (1 cell). FV1 is no longer the fast scheme here, so the yardstick is max(FV1, DG2).
    Boann 12.0.0: DG2 takes the same surface reconstruction and its fastest cell drops to 4.5 m/s
    (FV1 4.4), while FV2 (unchanged) keeps its one 6.6 m/s cell, 1.47x the yardstick. The bound is
    1.6x: the old spikes (30.4 m/s, 43 cells over 5 m/s) still fail it many times over."""
    _need_cpu_build()
    d = _tmp()
    try:
        v, h = {}, {}
        for order in (1, 2, 3):
            deck = valley_deck(os.path.join(d, "o{}".format(order)))
            fve.run_par(deck, backend="cpu", order=order)
            v[order] = _res(os.path.join(d, "o{}".format(order)), "maxVc")
            h[order] = _res(os.path.join(d, "o{}".format(order)), "max")
        m = (v[1] != bl.NODATA) & (v[2] != bl.NODATA) & (v[3] != bl.NODATA)
        ref = max(v[1][m].max(), v[3][m].max())
        assert v[2][m].max() <= 1.6 * ref, (v[2][m].max(), v[1][m].max(), v[3][m].max())
        nref = max((v[1][m] > 5.0).sum(), (v[3][m] > 5.0).sum())
        assert (v[2][m] > 5.0).sum() <= nref + 2, ((v[2][m] > 5.0).sum(), nref)
        wet = m & (h[1] > 0.01)
        # Boann 7.0.0: with friction once per step (it was ~1.5x) FV2 sat 7 cm below FV1 on this
        # 20 m deck of grid-scale bumps, as DG2 does (FV2 - DG2 3 cm, ACC 16 cm below FV1): FV1's
        # hydrostatic reconstruction loses bed force over each bump, so FV1 is the deep one here.
        # The 5 cm bound fitted the over-damped first-order-bed FV2; a spiky FV2 still fails 10 cm.
        # Boann 8.3.8: the 2nd-order hydrostatic face bed (Audusse 2004, well-balanced form) puts
        # the same force on the bumps, so FV2 sits about 15 cm below FV1 (mean signed -14.8 cm,
        # mean abs 15.7 cm) on this deck. The velocity-spike checks above are unchanged. Bound
        # 20 cm keeps a few cm of headroom, as 10 cm did for the old 7 cm gap.
        assert np.abs(h[2] - h[1])[wet].mean() < 0.20, np.abs(h[2] - h[1])[wet].mean()
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_dg2_is_insensitive_to_fma_rounding():
    """Runner 3.67.0: DG2 reconstructed the edge/Gauss discharge and divided it by the reconstructed
    point depth eta_point - z, a few mm on a steep bank, so the velocity swung with the last bit of
    float32 rounding. On the Metal GPU vs the CPU build that was a ~1 cm max-depth gap (PierreD's M2 Pro,
    2026-11-23); the same cause as the FV2 fix (Runner 3.66.0). DG2 now reconstructs the velocity as a
    primitive with the cell-mean depth as the denominator. As a cloud proxy for the GPU-vs-CPU gap
    (Metal fuses multiply-adds, the CPU build does not), build the DG2 kernels twice - once with the
    default -ffp-contract=off, once with FMA contraction on - and run the valley deck with each: the
    maximum depth must not move. On 3.66.0 it moved ~1 mm; it is now bit-identical.
    Boann 12.0.0: the maxima are written at 7 decimals for this check and must agree to 0.1 mm.
    At the default 3 decimals (1 mm steps) any real difference, however small, fails when it
    happens to straddle a rounding step. With the surface reconstruction the two builds differ by
    about 1e-5 m (main 11.0.0: 5e-7 m); the reconstruction's earlier step in its shoreline blend
    grew that to 0.2 mm (clang) and 3 mm (the CI compiler)."""
    if not mfb.find_compiler():
        raise Skip("no C++ compiler for the engine's CPU build")
    # Repo audit 2026-11-23: an x86-64 proxy only. On the macOS arm64 runner (where this file first
    # ran it) -mfma does not exist and clang's -ffp-contract=fast fusing moved one cell's written
    # max depth by one 1 mm output step; there the real check is the Metal GPU against the CPU
    # build, metalflood_dg2_gpu_matches_cpu_build_and_repeats_exactly.
    if not mfb.platform_tag().endswith("-x64"):
        raise Skip("the FMA proxy is for x86-64; on {} see the DG2 GPU-vs-CPU test".format(mfb.platform_tag()))
    d = _tmp()
    saved = mfb.CPU_FLAGS
    wa = fve.bl._write_asc
    old_fmt = wa.__defaults__
    wa.__defaults__ = ("%.7f",)
    try:
        runs = {}
        fma = ("-O3", "-std=c++14", "-fno-strict-aliasing", "-ffp-contract=fast", "-mfma")
        for tag, flags in (("off", saved), ("fma", fma)):
            mfb.CPU_FLAGS = flags
            deck = valley_deck(os.path.join(d, tag), sim_s=10800.0)
            fve.run_par(deck, backend="cpu", order=3)
            runs[tag] = _res(os.path.join(d, tag), "max")
        a, b = runs["off"], runs["fma"]
        m = (a != bl.NODATA) & (b != bl.NODATA)
        assert np.abs(a - b)[m].max() <= 1e-4, np.abs(a - b)[m].max()
    finally:
        mfb.CPU_FLAGS = saved
        wa.__defaults__ = old_fmt
        shutil.rmtree(d, True)



def _nodata_lake_deck(folder):
    """A 1 m lake at rest on a flat 20 x 20 grid (10 m cells) with a NoData column and a NoData
    block inside it: every NoData face is a wall the water rests against."""
    os.makedirs(folder, exist_ok=True)
    z = np.zeros((20, 20))
    z[:, 10] = bl.NODATA
    z[5:8, 3:6] = bl.NODATA
    h = np.where(z == bl.NODATA, 0.0, 1.0)
    bl._write_asc(os.path.join(folder, "dem.asc"), z, 0.0, 0.0, 10.0)
    bl._write_asc(os.path.join(folder, "start.asc"), h, 0.0, 0.0, 10.0)
    p = os.path.join(folder, "run.par")
    with open(p, "w") as f:
        f.write("DEMfile dem.asc\nstartfile start.asc\nfpfric 0.03\nsim_time 600\n"
                "initial_tstep 1\nsaveint 1000\nmassint 60\n")
    return p


@test
def metalflood_shock_solvers_hold_a_lake_against_nodata():
    """Runner 3.93.0: the shock-capturing solvers (FV1, FV2, DG2) gave a face between a wet cell
    and a NoData cell no flux at all - no wall pressure - while the cell's other faces and the
    bed source still pushed. Water resting against NoData was driven into it forever: a 1 m lake
    beside a NoData strip reached 5 m/s and 0.5-3.4 m depths in 10 minutes, and EA benchmark
    test 5 at 10 m (NoData around the valley) ran at 0.008 s steps with water at 500 m/s and an 11%
    volume gain. A NoData face is now a reflecting wall, as the domain edge already was (and as
    ACC and LISFLOOD-FP treat it): the lake stays at rest."""
    _need_cpu_build()
    from nd_breach_runner.core.metalflood import engine_dg2 as dge
    d = _tmp()
    try:
        runs = (("fv1", lambda p: fve.run_par(p, backend="cpu", order=1)),
                ("fv2", lambda p: fve.run_par(p, backend="cpu", order=2)),
                ("dg2", lambda p: dge.run_par(p, backend="cpu")))
        for name, run in runs:
            sub = os.path.join(d, name)
            run(_nodata_lake_deck(sub))
            h = _res(sub, "max")
            v = _res(sub, "maxVc")
            wet = h != bl.NODATA
            assert np.abs(h[wet] - 1.0).max() < 2e-3, (name, h[wet].min(), h[wet].max())
            assert v[wet].max() < 1e-3, (name, v[wet].max())
    finally:
        shutil.rmtree(d, True)

@test
def metalflood_fv1_deep_lake_over_a_rough_bed_stays_flat():
    """Boann 8.10.0: FV1's surface reconstruction (8.9.0, Xia 2017) raises a face's lower water
    level toward the higher one by up to the resolved bed rise, so the surface follows the bed in
    sheet flow. In a still lake that same raise lets two cells hold a surface step of that size
    with no restoring force, and float32 rounding random-walked the surface at bed pits: a 1.5 m
    pond on the I-94 fill deck (lidar, 5 m) reached 1.1 cm at a pit after 3 h and 3 mm/s (8.8.0:
    8e-7 m, 0.16 mm/s). The raise now fades to plain Audusse where the shallower side is deeper
    than 3-6 face bed steps and the water is nearly still (Froude below 0.05-0.1). Here a 1.5 m lake over a 0-10 cm random bed, 1 h, three beds: the
    surface relief at the end was 0.6 / 53 / 15 um on 8.9.0 (a random walk: one bed stayed
    flat), 0.5-0.6 um on 8.8.0 and 8.10.0 (float32 rounding of z + h near 101.5 m)."""
    _need_cpu_build()
    d = _tmp()
    try:
        for seed in (1, 2, 3):
            rng = np.random.default_rng(seed)
            z = 100.0 + rng.uniform(0.0, 0.1, (40, 40))
            sub = os.path.join(d, "s{}".format(seed))
            sim = 3600.0
            eng = fve.Engine(fve.Deck(_fv_deck(sub, z, 101.5 - z, dx=5.0, sim=sim, n=0.03)),
                             mfb.CpuBackend(mfb.FV_SPEC))
            t, vmax = 0.0, 0.0
            while t < sim - 1e-3:
                t += eng.batch(t, sim, 256, True)["t_local"]
                h = eng.h2()
                hu = eng.a["hu"].reshape(h.shape)
                hv = eng.a["hv"].reshape(h.shape)
                vmax = max(vmax, float((np.hypot(hu, hv) / h).max()))
            eta = read_asc(os.path.join(sub, "run.dem.asc")) + eng.h2()
            relief = float(eta.max() - eta.min())
            assert relief < 3e-6, (seed, relief)
            assert vmax < 1e-4, (seed, vmax)
    finally:
        shutil.rmtree(d, True)


def _inflow_plane(folder, slope, dx, n, hn):
    """An inflow-fed plane: a point source per row at the top feeds a sheet of Manning normal depth
    hn (m) down a uniform slope to a FREE east edge. Returns (par path, plane length L)."""
    os.makedirs(folder, exist_ok=True)
    q = hn ** (5.0 / 3.0) * math.sqrt(slope) / n           # m2/s per unit width
    L, W = max(100.0, 30 * dx), 3 * dx
    nx, ny = int(round(L / dx)), int(round(W / dx))
    sim = min(max(3.0 * L / (q / hn), 600.0), 6 * 3600.0)
    x = (np.arange(nx) + 0.5) * dx
    _write_asc(os.path.join(folder, "run.dem.asc"), np.tile(100.0 + slope * (L - x), (ny, 1)),
               0.0, 0.0, dx)
    with open(os.path.join(folder, "run.bci"), "w") as f:
        for k in range(ny):
            f.write("P {:.4f} {:.4f} QVAR s{}\n".format(0.5 * dx, (k + 0.5) * dx, k))
        f.write("E -1e9 1e9 FREE\n")
    with open(os.path.join(folder, "run.bdy"), "w") as f:
        f.write("bdy\n")
        for k in range(ny):
            f.write("s{0}\n2 seconds\n{1:.9g} 0\n{1:.9g} 1e8\n".format(k, q))
    with open(os.path.join(folder, "run.par"), "w") as f:
        f.write("DEMfile run.dem.asc\nresroot run\ndirroot results\nsim_time {0:.1f}\n"
                "initial_tstep 100\nmassint {1:.1f}\nsaveint {0:.1f}\nfpfric {2}\n"
                "bcifile run.bci\nbdyfile run.bdy\n".format(sim, sim / 10.0, n))
    return os.path.join(folder, "run.par"), L


def _plane_check(folder, order, slope, dx, n, hn, limiter=None):
    """Run an inflow-fed plane on the CPU build; return (mean depth error over 30-80 % of the
    plane as a fraction of hn, last .mass Qout / Qin)."""
    par, L = _inflow_plane(folder, slope, dx, n, hn)
    # The snapshots' default 3 decimals is 1 mm, 20 % of a 5 mm sheet: a 1 % band read through
    # it is really +/-10 % (the pre-fix DG2 +8 % plane read 0). Write them with 7 for this run.
    wa = fve.bl._write_asc
    old = wa.__defaults__
    wa.__defaults__ = ("%.7f",)
    try:
        fve.run_par(par, backend="cpu", order=order, limiter=limiter)
    finally:
        wa.__defaults__ = old
    res = os.path.join(folder, "results")
    h = read_asc(sorted(f for f in (os.path.join(res, g) for g in os.listdir(res))
                        if f.endswith(".wd"))[-1])
    xc = (np.arange(h.shape[1]) + 0.5) * dx
    prof = h[h.shape[0] // 2, (xc > 0.3 * L) & (xc < 0.8 * L)]
    m = np.loadtxt(os.path.join(res, "run.mass"), skiprows=1)
    return float(prof.mean() / hn - 1.0), float(m[-1, 8] / m[-1, 6])


@test
def metalflood_fv2_thin_sheet_on_a_plane_is_at_normal_depth():
    """Boann 8.11.0: FV2 applies Manning friction inside each SSP-RK2 stage. With friction once on
    the blended step, a thin inflow-fed sheet ran far too shallow (2 % plane, 5 m cells, n 0.03,
    5 mm normal depth: -69 %; 30 %, n 0.05: -61 %); now both are at Manning normal depth to 0.1 %.
    The same run checks the .mass Qout: FV2 adds the free-edge outflow in both stages, and Qout
    was the two-stage sum (Qout / Qin = 2 at steady state) until 8.11.0 halved it."""
    _need_cpu_build()
    d = _tmp()
    try:
        for i, (slope, n) in enumerate(((0.02, 0.03), (0.3, 0.05))):
            err, qq = _plane_check(os.path.join(d, str(i)), 2, slope, 5.0, n, 0.005)
            assert abs(err) < 0.01, (slope, n, err)
            assert abs(qq - 1.0) < 0.03, (slope, n, qq)    # the 2x it was; 1 % is rate rounding
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_fv1_thin_sheet_on_a_plane_is_at_normal_depth():
    """Boann 10 (FV1 surface reconstruction, rewritten clean-room from Xia, Liang, Ming & Hou 2017,
    WRR 53:3730): an inflow-fed sheet thinner than the bed step between two cells must settle at
    Manning normal depth. Plain Audusse (2004) reconstruction cuts the lower cell's face depth to 0
    there (the paper's "waterfall effect"): a 5 mm sheet on a 2 % plane, 5 m cells, n 0.03 read
    -6 %, and on a 30 % plane, n 0.05, +66 %. The reconstruction lifts the lower cell's face level
    toward the higher one by at most the bed rise the cells' limited slopes explain, so both now
    sit within 0.1 %."""
    _need_cpu_build()
    d = _tmp()
    try:
        for i, (slope, n) in enumerate(((0.02, 0.03), (0.3, 0.05), (0.3, 0.03))):
            err, qq = _plane_check(os.path.join(d, str(i)), 1, slope, 5.0, n, 0.005)
            assert abs(err) < 0.01, (slope, n, err)
            assert abs(qq - 1.0) < 0.03, (slope, n, qq)
    finally:
        shutil.rmtree(d, True)


def _fv1_step_until(par, sim, spec=None):
    """Run an FV1 (or, with spec = mfb.DG2_SPEC, DG2) start-depth deck on the CPU build; return
    (h, u) at the end (u = hu / h, element averages for DG2)."""
    dg2 = spec is mfb.DG2_SPEC
    eng = fve.Engine(fve.Deck(par), mfb.CpuBackend(spec or mfb.FV_SPEC))
    t = 0.0
    while t < sim - 1e-3:
        t += eng.batch(t, sim, 256, True)["t_local"]
    h = eng.h2()
    hu = (eng.a["Uhu"][0::3] if dg2 else eng.a["hu"]).reshape(h.shape)
    return h, np.where(h > 1e-6, hu / np.maximum(h, 1e-12), 0.0)


@test
def metalflood_fv1_pond_below_a_wet_crest_meets_a_wall():
    """Boann 10: the surface reconstruction lifts a lower water level toward its neighbour's, but
    only by the bed rise that the two cells' limited slopes explain. A pond whose surface is below
    a road crest must still meet a wall when the crest carries a film: no pond water may cross,
    and the pond must stay still. 1-D, 5 m cells: a 0.7 m pond (level 100.7) against a fill that
    rises 0.8 m in one cell and tops out at 101.0, a 1 mm film on the fill and on the dry side
    beyond, 2 h, n 0.03. The fill's first rise is a step the limited slopes do not explain, so the
    paper's local face-bed lowering cuts it at the pond's own surface (a wall)."""
    _need_cpu_build()
    d = _tmp()
    try:
        zc = np.full(40, 100.0)
        zc[18], zc[19], zc[20], zc[21] = 100.8, 101.0, 101.0, 100.8
        zc[22:] = 99.5
        z = np.tile(zc, (3, 1))
        h0 = np.tile(np.where(np.arange(40) < 18, 0.7, 0.001), (3, 1))
        h, u = _fv1_step_until(_fv_deck(d, z, h0, dx=5.0, sim=7200.0, n=0.03), 7200.0)
        pond = h[1, :18]
        assert np.abs(pond - 0.7).max() < 2e-3, np.abs(pond - 0.7).max()   # the crest film drains
        assert np.abs(u[1, :18]).max() < 1e-4, np.abs(u[1, :18]).max()
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_fv1_lake_with_a_draining_beach_film_has_no_shoreline_current():
    """Boann 10: a still lake against a 5 % beach whose cells carry a 0.5 mm film above the lake
    level (rain, a receding flood). The lake's edge cell is 0.1 m below the next cell's bed, on a
    smooth slope, so the paper's wet-neighbour bed term would keep the slope force there and push
    the lake away from the beach for as long as the film lasts. The project blends that term
    toward the wall form by the depth ratio (film / lake), so only the film's own drainage moves the
    edge cell, and it dies away as the film drains. 1-D, 5 m cells, n 0.03, 4 h: the lake's fastest
    cell (its edge) was 0.41 m/s with the paper's term unblended, 3.3e-4 m/s on Boann 8.10.0,
    1.4e-4 m/s now (9e-4 at 1 h, 5e-5 at 8 h); every other lake cell is under 1e-5."""
    _need_cpu_build()
    d = _tmp()
    try:
        x = np.arange(60)
        z = np.tile(np.where(x < 30, 100.0, 100.0 + 0.25 * (x - 29)), (3, 1))
        h0 = np.maximum(0.0, 100.9 - z)      # the lake's edge cell is 0.1 m below the next bed
        h0 = np.where(h0 > 0.0, h0, 0.0005)
        h, u = _fv1_step_until(_fv_deck(d, z, h0, dx=5.0, sim=4 * 3600.0, n=0.03), 4 * 3600.0)
        lake = np.where(h[1] > 0.05)[0]
        assert np.abs(u[1][lake]).max() < 5e-4, np.abs(u[1][lake]).max()
        assert np.abs(u[1][lake[:-1]]).max() < 1e-5, np.abs(u[1][lake[:-1]]).max()
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_dg2_thin_sheet_on_a_plane_is_at_normal_depth():
    """Boann 12: DG2 uses the same surface reconstruction as FV1 (clean-room from Xia, Liang, Ming &
    Hou 2017), fed with each side's modal edge depth, and applies Manning friction inside each
    SSP-RK2 stage (as FV2). Before, with plain Audusse faces and friction once on the blended step,
    a 5 mm inflow-fed sheet on 5 m cells read +54 % (2 % plane, n 0.03), +181 % (30 %, n 0.05) and
    +223 % (30 %, n 0.03). Now all three sit at Manning normal depth to 0.1 % with the default
    limiter, and the first also without it."""
    _need_cpu_build()
    d = _tmp()
    try:
        for i, (slope, n, lim) in enumerate(((0.02, 0.03, None), (0.3, 0.05, None),
                                             (0.3, 0.03, None), (0.02, 0.03, False))):
            err, qq = _plane_check(os.path.join(d, str(i)), 3, slope, 5.0, n, 0.005, limiter=lim)
            assert abs(err) < 0.01, (slope, n, lim, err)
            assert abs(qq - 1.0) < 0.03, (slope, n, lim, qq)
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_dg2_pond_below_a_wet_crest_meets_a_wall():
    """Boann 12: the FV1 pond-below-a-wet-crest deck on DG2. The surface reconstruction must not
    lift the pond's face level over the road fill: no pond water crosses and the pond stays still
    (0.7 m pond, 2 h, 5 m cells, n 0.03: 1.1e-4 m and 5e-7 m/s, as main before)."""
    _need_cpu_build()
    d = _tmp()
    try:
        zc = np.full(40, 100.0)
        zc[18], zc[19], zc[20], zc[21] = 100.8, 101.0, 101.0, 100.8
        zc[22:] = 99.5
        z = np.tile(zc, (3, 1))
        h0 = np.tile(np.where(np.arange(40) < 18, 0.7, 0.001), (3, 1))
        h, u = _fv1_step_until(_fv_deck(d, z, h0, dx=5.0, sim=7200.0, n=0.03), 7200.0,
                               mfb.DG2_SPEC)
        pond = h[1, :18]
        assert np.abs(pond - 0.7).max() < 2e-3, np.abs(pond - 0.7).max()
        assert np.abs(u[1, :18]).max() < 1e-4, np.abs(u[1, :18]).max()
    finally:
        shutil.rmtree(d, True)


@test
def metalflood_dg2_surface_reconstruction_is_fv1s_byte_for_byte():
    """kernels_dg2.metal carries a copy of kernels_fv.metal's surface reconstruction (mf_froude
    to the end of mf_srm): each kernel file is compiled alone, so they cannot share one. The two
    copies must stay byte-identical, so a change to one is a change to both."""
    from nd_breach_runner.core import lisflood as lf

    def block(name):
        with open(os.path.join(lf.BOANN_DIR, name), encoding="utf-8") as f:
            s = f.read()
        a = s.index("// The larger Froude number of a face")
        b = s.index("\n}\n", s.index("inline SRM mf_srm(")) + 3
        return s[a:b]
    fv, dg = block("kernels_fv.metal"), block("kernels_dg2.metal")
    assert len(fv) > 2000 and fv == dg


@test
def metalflood_dg2_breakline_crest_is_fv1s_byte_for_byte():
    """kernels_dg2.metal (Boann 14.4.0) carries copies of kernels_fv.metal's breakline crest
    functions: the crest-face finder and reconstruction (mf_zfind + mf_crest) and the broad-crest
    cap (mf_crest_cap). Each kernel file compiles alone, so they cannot share one; the copies must
    stay byte-identical, so a change to one is a change to both. The MF_OK_* define preamble ahead
    of mf_zfind is not compared: DG2 p-adaptivity (Boann 14.15.x) adds an MF_OK_BREACH flag there
    that the uniform FV1 kernel has no use for, so the comparison starts at mf_zfind; the crest
    device functions themselves stay byte-identical (cf. standalone test_boann_crest_copies)."""
    from nd_breach_runner.core import lisflood as lf

    def blocks(name):
        with open(os.path.join(lf.BOANN_DIR, name), encoding="utf-8") as f:
            s = f.read()
        a1 = s.index("inline uint mf_zfind(")
        b1 = s.index("\n}\n", s.index("inline SRM mf_crest(")) + 2
        a2 = s.index("#define MF_CREST_C")
        b2 = s.index("\n}\n", s.index("inline F3 mf_crest_cap(")) + 2
        return s[a1:b1], s[a2:b2]
    fv1, fv2 = blocks("kernels_fv.metal")
    dg1, dg2 = blocks("kernels_dg2.metal")
    assert len(fv1) > 500 and fv1 == dg1
    assert len(fv2) > 200 and fv2 == dg2


@test
def metalflood_fv2_breakline_crest_is_fv1s_byte_for_byte():
    """kernels_fv2.metal (Boann 14.10.0) carries the same copies of kernels_fv.metal's breakline
    crest functions (mf_zfind + mf_crest, mf_crest_cap) as DG2."""
    from nd_breach_runner.core import lisflood as lf

    def blocks(name):
        with open(os.path.join(lf.BOANN_DIR, name), encoding="utf-8") as f:
            s = f.read()
        a1 = s.index("#define MF_OK_CX")
        b1 = s.index("\n}\n", s.index("inline SRM mf_crest(")) + 2
        a2 = s.index("#define MF_CREST_C")
        b2 = s.index("\n}\n", s.index("inline F3 mf_crest_cap(")) + 2
        return s[a1:b1], s[a2:b2]
    fv1, fv2 = blocks("kernels_fv.metal")
    f21, f22 = blocks("kernels_fv2.metal")
    assert len(fv1) > 500 and fv1 == f21
    assert len(fv2) > 200 and fv2 == f22


@test
def metalflood_point_source_volume_matches_hydrograph():
    """A "P x y QVAR" point source puts in exactly its hydrograph volume, in every Boann engine and
    at any cell size. The .bdy value is a discharge per unit width (m2/s), as LISFLOOD-FP 8.3
    (iterateq.cpp / fv1.cpp: H += q * dx * dt / dA): the cell gets q * dx m3/s. A closed, flat
    200 m box (no outlet, no rain) with one off-centre source and a 0 -> 5 -> 0 m3/s triangle
    over 1200 s must hold 3000 m3 at 2, 5 and 10 m cells, not 3000 * dx (the per-unit-width value
    taken as a total) and not 3000 / dx. Independent codes on the same box (2026-11-30): LISFLOOD-FP
    8.3 ACC 0.9998-1.0000, TRITON 2.1 0.9998-0.9999 (its .hyg is the total m3/s, so a LISFLOOD .bdy
    column fed to TRITON unscaled injects 1/dx of the volume), ANUGA 4.2 Inlet_operator 1.0000."""
    _need_cpu_build()
    from nd_breach_runner.core.metalflood import engine_fv2 as fv2e, engine_dg2 as dg2e
    from nd_breach_runner.core.metalflood import engine_subfv as sfve
    from nd_breach_runner.core.metalflood import engine_nit as nite
    engines = (("acc", mf.run_par), ("fv1", fve.run_par), ("fv2", fv2e.run_par),
               ("dg2", dg2e.run_par), ("subfv", sfve.run_par), ("nit", nite.run_par))
    side, q_peak, t_peak = 200.0, 5.0, 600.0
    want = q_peak * t_peak                               # triangle: 0.5 * 1200 s * 5 m3/s
    d = _tmp()
    try:
        for dx in (2.0, 5.0, 10.0):
            n = int(side / dx)
            for name, run in engines:
                if dx == 2.0 and name not in ("acc", "fv1", "nit"):
                    continue                             # the slower engines at 5 and 10 m only
                f = os.path.join(d, "{}_{:g}".format(name, dx))
                os.makedirs(f)
                _write_asc(os.path.join(f, "dem.asc"), np.zeros((n, n)), 0.0, 0.0, dx)
                xy = side / 2 + 0.3 * dx                 # inside a cell, off its centre
                with open(os.path.join(f, "src.bci"), "w") as g:
                    g.write("P {0:.3f} {0:.3f} QVAR inflow\n".format(xy))
                with open(os.path.join(f, "src.bdy"), "w") as g:
                    g.write("# point source\ninflow\n4 seconds\n")
                    for t, q in ((0.0, 0.0), (t_peak, q_peak), (2 * t_peak, 0.0), (3000.0, 0.0)):
                        g.write("{:.6f} {:.1f}\n".format(q / dx, t))      # per unit width
                p = os.path.join(f, "run.par")
                with open(p, "w") as g:
                    g.write("DEMfile dem.asc\nfpfric 0.05\nsim_time 1500\ninitial_tstep 0.5\n"
                            "saveint 3000\nmassint 300\nbcifile src.bci\nbdyfile src.bdy\n")
                st = run(p, backend="cpu")
                got = st["final_volume_m3"]
                assert abs(got / want - 1.0) < 1e-3, (
                    "{} at {:g} m holds {:.1f} m3 from a {:.0f} m3 hydrograph".format(
                        name, dx, got, want))
                assert abs(st["injected_m3"] / want - 1.0) < 1e-3, (name, dx, st["injected_m3"])
    finally:
        shutil.rmtree(d, True)


if __name__ == "__main__":
    # Repo audit 2026-11-23: every test this module registers, in file order. The hand-kept list
    # this replaced sat in the middle of the file, so the tests defined below it never ran here
    # (the macOS Metal CI job runs this file), and it had left out
    # metalflood_fv2_gpu_matches_cpu_build_and_repeats_exactly, the one GPU-vs-CPU check of FV2.
    from nd_breach_runner.tests.registry import MODEL_TESTS, TESTS
    fails = 0
    for fn in [f for f in TESTS + MODEL_TESTS if f.__module__ == __name__]:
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
    sys.exit(1 if fails else 0)
