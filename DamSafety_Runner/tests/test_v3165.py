"""3.165.0: LISFLOOD-FP's FV2 / MWDG2 (and HWFV1, ACC_NUGRID) solvers are CUDA-only in 8.3.

A LISFLOOD-FP 8.3 built without CUDA (every build scripts/build_lisflood_*.sh makes) parses the
"fv2" and "mwdg2" keywords, prints no warning, and runs the legacy IterateQ solver with time
steps of 1e-4 to 1e-5 s. The Runner refuses that run at job preparation (workflow._check_solver,
which run_dam calls first) and check_lisflood reports it as not run, instead of passing it
because the output files exist. The build is told apart by reading the executable (it is never
run, so no GPU is touched); a build that cannot be told keeps going through check_lisflood.
The hermetic tests use small fake executables; the model test uses the real build."""
import os
import shutil
import tempfile

from nd_breach_runner.tests.registry import test, model_test
from nd_breach_runner.tests.test_v320 import _dam, _settings
from nd_breach_runner.tests.test_v3160 import _check_result, _models, _refused, _real_exe

CPU_BUILD = b"\x7fELF.." + b"Using FV2 2D SWE solver\n" + b"ERROR: lisflood has not been compiled " \
    b"with CUDA support. Aborting..."
CUDA_BUILD = b"\x7fELF.." + b"Using FV2 2D SWE solver\n" + b"Using CUDA device: %i\t"
GOOD = {"ok": True, "patched": True, "velocity": True, "message": ""}


def _tmp():
    return tempfile.mkdtemp(prefix="ndbr_v3165_")


def _exe(d, name, data):
    p = os.path.join(d, name)
    with open(p, "wb") as f:
        f.write(data)
    return p


@test
def v3165_build_is_told_from_the_executable_without_running_it():
    from nd_breach_runner.core import lisflood as lf
    d = _tmp()
    try:
        assert lf.lisflood_has_cuda(_exe(d, "cpu", CPU_BUILD)) is False
        assert lf.lisflood_has_cuda(_exe(d, "gpu", CUDA_BUILD)) is True
        assert lf.lisflood_has_cuda(_exe(d, "other", b"MZ not a flood model")) is None
        assert lf.lisflood_has_cuda(os.path.join(d, "missing")) is None
        assert lf.lisflood_has_cuda("") is None and lf.lisflood_has_cuda(None) is None
        # a marker that straddles the read chunk is still found
        pad = b"x" * ((1 << 20) - 5)
        assert lf.lisflood_has_cuda(_exe(d, "edge", pad + CUDA_BUILD)) is True
        # the answer follows the file when it is rebuilt in place
        p = _exe(d, "swap", CPU_BUILD)
        assert lf.lisflood_has_cuda(p) is False
        _exe(d, "swap", CUDA_BUILD + b" rebuilt")
        assert lf.lisflood_has_cuda(p) is True
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def v3165_fv2_and_mwdg2_are_refused_at_job_prep_on_a_cpu_build():
    from nd_breach_runner.core import lisflood as lf, workflow
    d = _tmp()
    try:
        exe = _exe(d, "lisflood_cpu", CPU_BUILD)
        for s in (lf.SOLVER_FV2, lf.SOLVER_MWDG2):
            calls = []
            with _check_result(GOOD, calls):
                _refused(_settings(lisflood_solver=s, lisflood_exe=exe), d,
                         lf.SOLVER_SHORT[s], "CUDA", "legacy solver", "ACC", "Boann", exe)
            assert calls == [], "the build is refused before the synthetic channel is run"
        calls = []
        with _check_result(GOOD, calls):
            workflow._check_solver(_settings(lisflood_exe=exe), d)       # ACC is fine
        assert calls == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def v3165_a_cuda_build_or_an_unknown_build_still_gets_the_solver_check():
    from nd_breach_runner.core import lisflood as lf, workflow
    d = _tmp()
    try:
        for name, data in (("gpu", CUDA_BUILD), ("other", b"MZ not a flood model")):
            exe = _exe(d, name, data)
            calls = []
            with _check_result(GOOD, calls):
                workflow._check_solver(_settings(lisflood_solver=lf.SOLVER_FV2,
                                                 lisflood_exe=exe), d)
            assert calls == [lf.SOLVER_FV2], (name, calls)
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def v3165_run_dam_stops_before_any_model_run_on_a_cpu_build():
    from nd_breach_runner.core import lisflood as lf, workflow, breach as br
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    d = _tmp()
    try:
        exe = _exe(d, "lisflood_cpu", CPU_BUILD)
        calls = []
        st = _settings(lisflood_solver=lf.SOLVER_FV2, lisflood_exe=exe)
        with _check_result(GOOD), _models(calls):
            try:
                workflow.run_dam(_dam(), (0.0, 0.0), st, SyntheticTerrain(), npy_writer,
                                 os.path.join(d, "T1"))
                raise AssertionError("must be refused")
            except br.BreachInputError as e:
                assert "CUDA" in str(e), str(e)
        assert calls == [], calls
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def v3165_check_lisflood_reports_a_cuda_only_solver_as_not_run_on_a_cpu_build():
    from nd_breach_runner.core import lisflood as lf
    d = _tmp()
    try:
        exe = _exe(d, "lisflood_cpu", CPU_BUILD)
        for s in lf.CUDA_ONLY_SOLVERS:
            wd = os.path.join(d, "chk_" + s)
            r = lf.check_lisflood(exe, wd, s)
            assert not r["ok"] and "CUDA" in r["message"], r
            assert not os.path.exists(wd), "refused without running the build"
        assert lf.cuda_only_solver_problem(exe, lf.SOLVER_ACC) == ""
        assert lf.cuda_only_solver_problem(exe, lf.SOLVER_FV1) == ""
        assert lf.cuda_only_solver_problem(lf.BUILTIN_EXE, lf.SOLVER_FV2) == ""
        assert lf.cuda_only_solver_problem(_exe(d, "gpu", CUDA_BUILD), lf.SOLVER_FV2) == ""
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def v3165_hwfv1_and_acc_nugrid_are_named_cuda_only_when_refused():
    from nd_breach_runner.core import lisflood as lf
    for name in ("hwfv1", "acc_nugrid"):
        try:
            lf.solver_from_text(name)
            raise AssertionError(name + " must be refused")
        except lf.ModelError as e:
            assert name in str(e) and "CUDA" in str(e) and "ACC" in str(e), str(e)


@model_test
def v3165_cuda_only_solvers_are_refused_on_the_real_cpu_lisflood():
    """The real build is told apart (so the marker the Runner reads is really in 8.3), and a
    build without CUDA refuses FV2 / MWDG2 instead of passing them on the legacy solver."""
    from nd_breach_runner.core import lisflood as lf, workflow
    from nd_breach_runner.core import breach as br
    exe = _real_exe()
    assert exe, "set NDBREACH_LISFLOOD"
    cuda = lf.lisflood_has_cuda(exe)
    assert cuda is not None, "{} is not recognised as a LISFLOOD-FP 8.x build".format(exe)
    if cuda:
        return          # a CUDA build runs FV2 / MWDG2 for real: v3160_every_solver... covers it
    d = _tmp()
    try:
        workflow._SOLVER_CHECKED.clear()
        for s in lf.CUDA_ONLY_SOLVERS:
            chk = lf.check_lisflood(exe, os.path.join(d, "chk_" + s), s)
            assert not chk["ok"] and "CUDA" in chk["message"], (s, chk)
            try:
                workflow._check_solver(_settings(lisflood_solver=s, lisflood_exe=exe), d)
                raise AssertionError(s + " must be refused on a build without CUDA")
            except br.BreachInputError as e:
                assert "CUDA" in str(e) and "ACC" in str(e), str(e)
        chk = lf.check_lisflood(exe, os.path.join(d, "chk_acc"), lf.SOLVER_ACC)
        assert chk["ok"] and chk["patched"] and chk["velocity"], chk
    finally:
        shutil.rmtree(d, ignore_errors=True)
