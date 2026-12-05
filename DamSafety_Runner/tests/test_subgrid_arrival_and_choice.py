"""Tests kept from the old sub-grid local-inertial engine's file (test_subli_kernel.py, removed
with that engine in Boann 9.0.0): sub-grid FV stamps arrival per fine pixel, and the Runner's
sub-grid local-inertial words (now NIT) are an engine choice of their own."""
import os
import shutil
import sys
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood.cases import read_asc, valley_deck
from nd_breach_runner.core.metalflood.deckio import NODATA
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_boann_dry_skip import _need_cpu_build


def _res(folder, ext):
    return read_asc(os.path.join(folder, "results", "run." + ext))


def _fine_valley(folder, extra=(), ny=118, nx=178, sim_s=1.5 * 3600.0, **kw):
    """The meandering valley deck at a 5 m cell. The default size is NOT a whole number of 4-cell
    coarse cells in either direction (the engine pads it)."""
    return valley_deck(folder, ny=ny, nx=nx, dx=5.0, sim_s=sim_s, peak_cms=250.0,
                       extra=list(extra), **kw)



def _arrival_is_per_fine_pixel(run_par):
    _need_cpu_build()
    d = tempfile.mkdtemp(prefix="subgrid_arr_")
    try:
        w = os.path.join(d, "w")
        run_par(_fine_valley(w, ["subgrid 4", "inittm_depth 0.05"]), backend="cpu")
        z = read_asc(os.path.join(w, "run.dem.asc"))
        hmax, arr = _res(w, "max"), _res(w, "inittm")
        ny, nx = (z.shape[0] // 4) * 4, (z.shape[1] // 4) * 4
        valid = z != NODATA
        stamped = arr != NODATA
        # stamped exactly where the pixel's own peak depth passed the arrival depth (float slack)
        clear = valid & ((hmax > 0.05 + 2e-3) | (hmax < 0.05 - 2e-3))
        assert np.array_equal(stamped[clear], hmax[clear] > 0.05)
        zb = z[:ny, :nx].reshape(ny // 4, 4, nx // 4, 4).transpose(0, 2, 1, 3).reshape(-1, 16)
        ab = arr[:ny, :nx].reshape(ny // 4, 4, nx // 4, 4).transpose(0, 2, 1, 3).reshape(-1, 16)
        spread = 0
        for zc, ac in zip(zb, ab):
            ok = (zc != NODATA) & (ac != NODATA)
            if ok.sum() < 2:
                continue
            o = np.argsort(zc[ok], kind="stable")
            t = ac[ok][o]
            assert (np.diff(t) >= -1e-4).all(), (zc[ok][o], t)
            spread += t[-1] - t[0] > 1e-3
        assert spread > 20, spread
    finally:
        shutil.rmtree(d, True)


@test
def subfv_arrival_is_per_fine_pixel():
    """Boann 7.0.0: sub-grid FV stamps arrival per fine pixel too (the same m slots per cell)."""
    from nd_breach_runner.core.metalflood import engine_subfv as fe
    _arrival_is_per_fine_pixel(fe.run_par)


@test
def subli_engine_is_a_runner_engine_choice():
    """Runner 3.79.0: 'subli' (or 'gpu-subli' / 'sub-grid local inertial' ...) selects Boann's
    sub-grid local-inertial solver. It runs in-process, is ACC family (not shock-capturing, so a
    rerun for a lost balance uses the ACC Courant number), is labelled as not LISFLOOD-FP
    everywhere including the classification record, is distinct from every other engine and is a
    FLOOD_ENGINE choice appended after the others; 'subgrid r' and 'upwind' reach the .par for it,
    and 'upwind' for no other engine; model.subgrid_upwind is the headless key."""
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.core import workflow
    from nd_breach_runner.damsuite import record
    from nd_breach_runner.core.breach import Hydrograph
    from nd_breach_runner.core.grid import Grid
    from nd_breach_runner.core.metalflood import cli
    for w in ("subli", "SUBLI", " gpu-subli ", "metal-subli", "sub-grid local inertial"):
        assert lf.resolve_exe(w) == lf.GPU_SUBLI_EXE, w
    e = lf.GPU_SUBLI_EXE
    assert os.path.isfile(e)
    assert lf.is_gpu_subli(e) and lf.is_inprocess(e) and lf.is_gpu_any(e)
    assert not lf.is_gpu_shock(e) and lf.stable_cfl(e) == lf.STABLE_CFL
    assert not (lf.is_gpu(e) or lf.is_gpu_fv_any(e) or lf.is_gpu_dg2(e)
                or lf.is_gpu_subfv(e))
    for other in (lf.GPU_EXE, lf.GPU_FV_EXE, lf.GPU_FV2_EXE, lf.GPU_DG2_EXE,
                  lf.GPU_SUBFV_EXE, lf.BUILTIN_EXE):
        assert not lf.is_gpu_subli(other), other
    for text in (lf.engine_label(e), lf.describe_exe(e)):
        assert "NOT LISFLOOD-FP" in text and "sub-grid local inertial" in text, text
    assert lf.engine_name(e) == "Boann (sub-grid local inertial)"
    info = lf.boann_info(e)
    # Boann 8.6.0: the sub-grid local-inertial words run NIT (engine_nit.py), not this module
    from nd_breach_runner.core.metalflood import engine_nit as nie
    assert info["solver"] == "nit" and info["engine"] == nie.NAME, info
    assert cli.solver_key("gpu-subli") == "nit" and cli.solver_module("subli") is nie
    for path in (e, "C:\\x\\core\\metalflood\\engine_subli.py"):
        blk = record._engine_block(None, {"software": {"lisflood_exe": {"path": path}}})
        assert blk["model"].startswith("Boann, sub-grid local inertial"), blk
        assert not blk["built_in"], blk
    for other in (lf.GPU_SUBFV_EXE, lf.GPU_EXE):
        assert "local inertial" not in record._engine_block(
            None, {"software": {"lisflood_exe": {"path": other}}})["model"], other
    try:
        from nd_breach_runner import algorithms as algs
    except ImportError:
        algs = None
    if algs is not None:
        assert algs.FLOOD_ENGINES[8] == "gpu-subli" and algs.FLOOD_ENGINES[7] == "auto"
        assert len(algs.FLOOD_ENGINES_TEXT) == len(algs.FLOOD_ENGINES)
        assert algs.FLOOD_ENGINES_TEXT[8].startswith("Advanced: Boann, sub-grid local inertial")
    d = tempfile.mkdtemp(prefix="sublipar_")
    try:
        dem = Grid(np.full((8, 8), 10.0), 0.0, 80.0, 10.0)
        hy = Hydrograph(np.array([0.0, 60.0]), np.array([1.0, 0.0]), "t")

        def par(name, exe, **kw):
            st = lf.LisfloodSettings(exe, sim_time_s=60.0, **kw)
            with open(lf.write_inputs(os.path.join(d, name), dem, (5.0, 40.0), hy, st),
                      encoding="utf-8") as f:
                return f.read().split("\n")
        lines = par("a", e, subgrid_r=6, subgrid_upwind=True)
        assert "subgrid 6" in lines and "upwind" in lines, lines
        lines = par("b", e)
        assert "upwind" not in lines and not any(x.startswith("subgrid") for x in lines), lines
        for other in (lf.GPU_SUBFV_EXE, lf.GPU_EXE):
            assert "upwind" not in par("c" + os.path.basename(other), other, subgrid_upwind=True)
    finally:
        shutil.rmtree(d, True)
    # headless: model.subgrid_upwind, in the resume key only when it is on
    import importlib
    ncli = importlib.import_module("nd_breach_runner.scripts.ndbreach_cli")
    assert ncli.MODEL_KEYS["subgrid_upwind"] == ("user_subgrid_upwind", ("bool",))
    opts = type("O", (), {"lisflood": sys.executable})()
    st = ncli.build_settings(ncli.Config({"model": {"subgrid_upwind": True}}, ""), opts,
                             need_models=False)
    assert st.user_subgrid_upwind is True
    assert workflow.key_settings(st)["user_subgrid_upwind"] is True
    plain = ncli.build_settings(ncli.Config({"model": {}}, ""), opts, need_models=False)
    assert plain.user_subgrid_upwind is False and workflow.RunSettings().user_subgrid_upwind is False
    assert "user_subgrid_upwind" not in workflow.key_settings(plain)   # earlier checkpoints resume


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
