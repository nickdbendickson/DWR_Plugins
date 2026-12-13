"""Runner 3.147.0: a storm on the model grid with Boann's losses (core/storm_grid.py).

Off unless a storm file is named; Boann engines only; the deck gets the rain file and the losses
words Boann reads (Boann 11.2.0 / 12.6.0); a breach run with a storm and curve-number losses on
Boann ACC keeps less of the storm on the ground than the same storm with no losses, and its
volume check closes."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import lisflood as lfmod
from nd_breach_runner.core import storm_grid as sg
from nd_breach_runner.core import workflow
from nd_breach_runner.core.breach import Hydrograph
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core.lisflood import ModelError
from nd_breach_runner.tests.registry import test

X0, Y0, DX = 512000.0, 5200000.0, 10.0


def _valley():
    nx, ny = 60, 20
    xc = (np.arange(nx) + 0.5) * DX
    yc = ny * DX - (np.arange(ny) + 0.5) * DX
    X, Y = np.meshgrid(xc, yc)
    z = 10.0 - 0.002 * X + 0.5 * np.minimum(np.abs(Y - 100.0) / 100.0, 1.0)
    return Grid(z, X0, Y0 + ny * DX, DX)


def _csv(folder, rows, name="storm.csv"):
    p = os.path.join(folder, name)
    with open(p, "w") as f:
        f.write("hour,mm_per_hr\n")
        for h, v in rows:
            f.write("{},{}\n".format(h, v))
    return p


@test
def runner_storm_reads_csv_and_rain_files():
    d = tempfile.mkdtemp()
    try:
        t, v = sg.read_series(_csv(d, ((0, 20), (1, 20), (1.01, 0))))
        assert np.allclose(t, [0, 3600, 3636]) and np.allclose(v, [20, 20, 0]), (t, v)
        p = os.path.join(d, "s.rain")
        with open(p, "w") as f:
            f.write("storm\n2 hours\n12 0\n12 2\n")
        t, v = sg.read_series(p)
        assert np.allclose(t, [0, 7200]) and np.allclose(v, [12, 12]), (t, v)
        for bad in (((0, 5),), ((1, 5), (0, 5)), ((0, -1), (1, 1))):
            try:
                sg.read_series(_csv(d, bad, "bad.csv"))
            except ModelError:
                pass
            else:
                raise AssertionError(bad)
    finally:
        shutil.rmtree(d, True)


@test
def runner_storm_losses_words():
    w = sg.losses_words("/tmp", "run", {"method": "scs", "cn": 82, "recovery_hours": 6})
    assert w == ["losses scs", "cn 82", "scs_dry_h 6"], w
    w = sg.losses_words("/tmp", "run", {"method": "greenampt", "texture": "loam",
                                        "saturation": 0.25, "runon": True, "frozen": "limited",
                                        "frozen_cap_mm": 12, "frozen_until_hr": 6})
    assert w[:3] == ["losses greenampt", "ga_ks 3.4", "ga_psi 88.9"], w
    assert abs(float(w[3].split()[1]) - 0.434 * 0.75) < 1e-9, w
    for word in ("runon", "frozen limited", "frozen_cap 12", "frozen_until 6"):
        assert word in w, (word, w)
    for bad in ({"method": "horton"}, {"method": "scs", "runon": True},
                {"method": "scs", "cn": 150}, {"frozen": "limited"},
                {"method": "greenampt", "texture": "peat"}):
        try:
            sg.check_losses(bad)
        except ModelError:
            pass
        else:
            raise AssertionError(bad)
    from nd_breach_runner.core.metalflood import losses_prep
    assert tuple(t[0] for t in losses_prep.TEXTURES) == sg.TEXTURES


@test
def runner_storm_off_and_boann_only():
    """No storm file: the deck is the same as before and the report has no storm keys. With
    one: Boann's deck names the rain and the losses; LISFLOOD-FP refuses it."""
    st = workflow.RunSettings()
    assert "storm_rain" not in st.as_dict() and "storm_losses" not in st.as_dict()
    assert sg.settings_storm(st) is None
    dem = _valley()
    hy = Hydrograph(np.array([0.0, 3600.0]), np.array([5.0, 5.0]), "t")
    d = tempfile.mkdtemp()
    try:
        storm = {"rain": _csv(d, ((0, 30), (1, 30))), "losses": {"method": "scs", "cn": 80}}
        a = lfmod.write_inputs(os.path.join(d, "a"), dem, (X0 + 5, Y0 + 100), hy,
                               lfmod.LisfloodSettings(lfmod.GPU_EXE, sim_time_s=600.0))
        b = lfmod.write_inputs(os.path.join(d, "b"), dem, (X0 + 5, Y0 + 100), hy,
                               lfmod.LisfloodSettings(lfmod.GPU_EXE, sim_time_s=600.0,
                                                      storm=storm))
        ta, tb = open(a).read(), open(b).read()
        assert "rainfall" not in ta and "losses" not in ta
        assert tb.startswith(ta.rstrip("\n")), "the storm lines go after the usual ones"
        for word in ("rainfall run.rain", "losses scs", "cn 80"):
            assert word in tb, (word, tb)
        assert os.path.isfile(os.path.join(d, "b", "run.rain"))
        try:
            lfmod.write_inputs(os.path.join(d, "c"), dem, (X0 + 5, Y0 + 100), hy,
                               lfmod.LisfloodSettings("lisflood", sim_time_s=600.0, storm=storm))
        except ModelError as e:
            assert "Boann engines only" in str(e), e
        else:
            raise AssertionError("LISFLOOD-FP took a storm")
    finally:
        shutil.rmtree(d, True)


@test
def runner_storm_with_losses_runs_on_boann():
    """A 2 m3/s breach plus 30 mm/h for 1 h on the valley, Boann ACC on the CPU: with CN 75 the
    losses book the volume the curve number takes and the volume check closes."""
    dem = _valley()
    hy = Hydrograph(np.array([0.0, 5400.0]), np.array([2.0, 2.0]), "t")
    d = tempfile.mkdtemp()
    try:
        storm = {"rain": _csv(d, ((0, 30), (1, 30), (1.001, 0), (2, 0))),
                 "losses": {"method": "scs", "cn": 75}}
        st = lfmod.LisfloodSettings(lfmod.GPU_EXE, sim_time_s=5400.0, massint_s=60.0,
                                    initial_tstep_s=1.0, storm=storm)
        par = lfmod.write_inputs(os.path.join(d, "r"), dem, (X0 + 5, Y0 + 100), hy, st)
        from nd_breach_runner.core.metalflood import engine_acc9 as e9
        stats = e9.run_par(par, backend="cpu", log=lambda *a, **k: None)
        area = float(np.isfinite(dem.data).sum()) * DX * DX
        P = 0.030
        S = (1000.0 / 75.0 - 10.0) * 0.0254
        q = (P - 0.2 * S) ** 2 / (P - 0.2 * S + S) if P > 0.2 * S else 0.0
        lost = stats["loss_m3"] / area
        assert abs(lost - (P - q)) < 0.002 * P, (lost, P - q)
        assert abs(stats["mass_error_m3"]) < 1e-3 * stats["rain_gross_m3"], stats
        assert os.path.isfile(os.path.join(d, "r", "results", "run.infil"))
    finally:
        shutil.rmtree(d, True)


@test
def runner_storm_return_flow_and_engines():
    """Return flow words; FV1 and NIT take a storm with losses (NIT with nitfloor 1), FV2 takes
    rain alone but refuses losses."""
    w = sg.losses_words("/tmp", "run", {"method": "scs", "cn": 80, "return_frac": 0.4,
                                        "return_hours": 6})
    assert w == ["losses scs", "cn 80", "return_frac 0.4", "return_k_h 6"], w
    for bad in ({"method": "scs", "return_frac": 1.5, "return_hours": 6},
                {"method": "scs", "return_frac": 0.4},
                {"method": "none", "return_frac": 0.4, "return_hours": 6}):
        try:
            sg.check_losses(bad)
        except ModelError:
            pass
        else:
            raise AssertionError(bad)
    dem = _valley()
    hy = Hydrograph(np.array([0.0, 3600.0]), np.array([5.0, 5.0]), "t")
    d = tempfile.mkdtemp()
    try:
        storm = {"rain": _csv(d, ((0, 30), (1, 30))), "losses": {"method": "scs", "cn": 80}}
        # Runner 3.152.0: the quadtree FV1 / ACC take losses too (Boann 13.8.0), not run-on
        for k, exe in enumerate((lfmod.GPU_FV_EXE, lfmod.GPU_SUBLI_EXE, lfmod.GPU_FVQ_EXE,
                                 lfmod.GPU_ACCQ_EXE)):
            par = lfmod.write_inputs(os.path.join(d, str(k)), dem, (X0 + 5, Y0 + 100), hy,
                                     lfmod.LisfloodSettings(exe, sim_time_s=600.0, storm=storm))
            text = open(par).read()
            assert "losses scs" in text, (exe, text)
            assert ("nitfloor 1" in text) == (exe == lfmod.GPU_SUBLI_EXE), (exe, text)
        runon = dict(storm, losses={"method": "greenampt", "texture": "loam", "runon": True})
        try:
            lfmod.write_inputs(os.path.join(d, "qtr"), dem, (X0 + 5, Y0 + 100), hy,
                               lfmod.LisfloodSettings(lfmod.GPU_FVQ_EXE, sim_time_s=600.0,
                                                      storm=runon))
        except ModelError as e:
            assert "runon" in str(e) and "quadtree" in str(e), e
        else:
            raise AssertionError("the quadtree took run-on")
        par = lfmod.write_inputs(os.path.join(d, "fv2"), dem, (X0 + 5, Y0 + 100), hy,
                                 lfmod.LisfloodSettings(lfmod.GPU_FV2_EXE, sim_time_s=600.0,
                                                        storm={"rain": storm["rain"]}))
        assert "rainfall run.rain" in open(par).read()
        par = lfmod.write_inputs(os.path.join(d, "fv2b"), dem, (X0 + 5, Y0 + 100), hy,
                                 lfmod.LisfloodSettings(lfmod.GPU_FV2_EXE, sim_time_s=600.0,
                                                        storm=storm))
        assert "rainfall run.rain" in open(par).read()
        try:
            lfmod.write_inputs(os.path.join(d, "subfvb"), dem, (X0 + 5, Y0 + 100), hy,
                               lfmod.LisfloodSettings(lfmod.GPU_SUBFV_EXE, sim_time_s=600.0,
                                                      storm=storm))
        except ModelError as e:
            assert "ACC, FV1, FV2, DG2, NIT and the quadtree" in str(e), e
        else:
            raise AssertionError("sub-grid FV took storm losses")
    finally:
        shutil.rmtree(d, True)


@test
def runner_storm_losses_dg2_fv2_take_subgrid_fv_refuses():
    """Boann DG2 (14.8.0) and FV2 (14.10.0) get the rain file and every losses method; the
    quadtree's run-on refusal does not reach them; sub-grid FV has no rainfall (Boann's engine
    stops on a deck with rain, as test_boann_rain.boann_rain_other_engines_refuse_it checks), so
    the Runner keeps refusing its losses and names the engines that take them."""
    dem = _valley()
    hy = Hydrograph(np.array([0.0, 3600.0]), np.array([5.0, 5.0]), "t")
    d = tempfile.mkdtemp()
    try:
        rain = _csv(d, ((0, 30), (1, 30)))
        specs = ({"method": "scs", "cn": 80},
                 {"method": "scs", "cn": 80, "return_frac": 0.4, "return_hours": 6},
                 {"method": "greenampt", "texture": "loam", "runon": True})
        for k, exe in enumerate((lfmod.GPU_DG2_EXE, lfmod.GPU_FV2_EXE)):
            for j, lo in enumerate(specs):
                par = lfmod.write_inputs(
                    os.path.join(d, "{}_{}".format(k, j)), dem, (X0 + 5, Y0 + 100), hy,
                    lfmod.LisfloodSettings(exe, sim_time_s=600.0,
                                           storm={"rain": rain, "losses": lo}))
                text = open(par).read()
                assert "rainfall run.rain" in text, (exe, lo, text)
                assert "losses {}".format(lo["method"]) in text, (exe, lo, text)
                assert "nitfloor" not in text, (exe, text)
        try:
            lfmod.write_inputs(os.path.join(d, "sub"), dem, (X0 + 5, Y0 + 100), hy,
                               lfmod.LisfloodSettings(lfmod.GPU_SUBFV_EXE, sim_time_s=600.0,
                                                      storm={"rain": rain, "losses": specs[0]}))
        except ModelError as e:
            assert "FV2, DG2" in str(e) and "sub-grid finite volume" in str(e), e
        else:
            raise AssertionError("sub-grid FV took storm losses")
    finally:
        shutil.rmtree(d, True)


if __name__ == "__main__":
    for fn in (runner_storm_reads_csv_and_rain_files, runner_storm_losses_words,
               runner_storm_off_and_boann_only, runner_storm_with_losses_runs_on_boann,
               runner_storm_return_flow_and_engines,
               runner_storm_losses_dg2_fv2_take_subgrid_fv_refuses):
        fn()
        print("ok  ", fn.__name__)
