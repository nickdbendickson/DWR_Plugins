"""The device a Boann run uses, told truly (Boann 14.19.0 and later run ACC, FV1, FV2, DG2 and
sub-grid FV on an Intel Arc by default on Windows).

* lisflood.boann_plan names the device Boann's own rule picks, for every solver and every word of
  DAMSAFETY_MF_BACKEND; a word Boann does not know stops the run.
* Each pass keeps the device it did run on; the report, the manifest and the sentences name the
  device(s) used, also after a fallback to the CPU and for the no-breach baseline.
* The checkpoint key and the Monte Carlo run keys name the device; LISFLOOD-FP's keys do not move.
* A GPU that fails part way is a ModelError that says what to do, never a silent run on the CPU.
* The decks the Runner writes hold no word Boann refuses or does not read.

No Arc and no compiler is needed: stand-ins take their place."""
import contextlib
import json
import os
import shutil
import sys
import tempfile
import types
from unittest import mock

import numpy as np

from nd_breach_runner.core import lisflood as lf
from nd_breach_runner.core import metalflood as mf
from nd_breach_runner.core import workflow as wf
from nd_breach_runner.core.metalflood import acc9_backend as a9b
from nd_breach_runner.core.metalflood import backends as mfb
from nd_breach_runner.core.metalflood import nit_backend as nib
from nd_breach_runner.core.metalflood import opencl_backend as mfo
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_v320 import _dam, _settings, fake_models

ENGINES = {"acc": lf.GPU_EXE, "fv": lf.GPU_FV_EXE, "fv2": lf.GPU_FV2_EXE, "dg2": lf.GPU_DG2_EXE,
           "subfv": lf.GPU_SUBFV_EXE, "nit": lf.GPU_SUBLI_EXE, "fvq": lf.GPU_FVQ_EXE,
           "accq": lf.GPU_ACCQ_EXE}
SPECS = {"fv": mfb.FV_SPEC, "fv2": mfb.FV2_SPEC, "dg2": mfb.DG2_SPEC, "fvq": mfb.FVQ_SPEC}
ARC = "Intel(R) Arc(TM) Test GPU"
ARC_STATS = {"backend": "opencl", "device": ARC + " (OpenCL, Test, 8 compute units, 8.0 GB)"}
CPU_STATS = {"backend": "cpu", "device": "CPU (4 cores, float64 C++ build of the ACC kernels)"}
ARC_USED = ARC_STATS["device"] + ", float32"
CPU_USED = CPU_STATS["device"] + ", float64"
VAR = "DAMSAFETY_MF_BACKEND"
PVAR = "DAMSAFETY_MF_PRECISION"


@contextlib.contextmanager
def _env(word):
    """DAMSAFETY_MF_BACKEND set to word (None: not set)."""
    with mock.patch.dict(os.environ):
        os.environ.pop(VAR, None)
        os.environ.pop(PVAR, None)
        if word is not None:
            os.environ[VAR] = word
        yield


@contextlib.contextmanager
def _computer(platform, arc=False, metal=False, word=None):
    """A stand-in computer: its system, whether it has an Arc or a Metal GPU, and a CPU build."""
    def backend(kind):
        class Stub:
            def __init__(self, spec=None, log=None):
                self.kind, self.spec, self.device = kind, spec, kind
        return Stub
    cl = (True, ARC) if arc else (False, "the OpenCL runtime lists no device")
    with _env(word), mock.patch.object(sys, "platform", platform), \
            mock.patch.object(mfb, "metal_available", return_value=(
                (True, "M2 Pro") if metal else (False, "not macOS"))), \
            mock.patch.object(mfb, "prebuilt_available", return_value=True), \
            mock.patch.object(mfo, "arc_available", return_value=cl), \
            mock.patch.object(mfo, "opencl_available", return_value=cl), \
            mock.patch.object(mfb, "CpuBackend", backend("cpu")), \
            mock.patch.object(mfb, "MetalBackend", backend("metal")), \
            mock.patch.object(mfo, "OpenCLBackend", backend("opencl")):
        yield


def _boanns_choice(solver, word):
    """(backend kind, precision) Boann's own code makes for the word the Runner hands it."""
    if solver in ("acc", "accq"):
        b = a9b.make(word, quadtree=solver == "accq")
        return b.kind, np.dtype(b.real).name
    if solver == "nit":
        b = nib.make_backend(word)
        return b.kind, np.dtype(nib.real_dtype(b)).name
    from nd_breach_runner.core.metalflood.subfv_backend import SUBFV_SPEC
    spec = SPECS.get(solver, SUBFV_SPEC)
    return mfb.make_backend(word, spec=spec).kind, "float32"


@test
def boann_plan_is_the_device_boann_picks_for_every_solver_and_word():
    words = (None, "auto", "cpu", " CPU ", "cpu32")
    for name, kw, extra in (("Windows with an Arc", dict(platform="win32", arc=True), ("opencl",)),
                            ("Windows without", dict(platform="win32"), ()),
                            ("Linux", dict(platform="linux"), ()),
                            ("Linux with OpenCL", dict(platform="linux", arc=True), ("opencl",)),
                            ("a Mac", dict(platform="darwin", metal=True), ("metal",))):
        for word in words + extra:
            for solver, exe in ENGINES.items():
                with _computer(word=word, **kw):
                    kind, says = lf.boann_plan(exe)
                    got = _boanns_choice(solver, lf.boann_word(exe))
                assert lf.boann_solver(exe) == solver
                assert (kind, True) == (got[0], got[1] in says), (name, word, solver, kind, says,
                                                                  got)
    # what 'auto' means on Windows with an Arc, and cpu32 (ACC's word) for the others
    with _computer("win32", arc=True):
        on_arc = {s for s, e in ENGINES.items() if lf.boann_plan(e)[0] == "opencl"}
        assert on_arc == {"acc", "fv", "fv2", "dg2", "subfv"}, on_arc
        assert ARC in lf.gpu_backend_note(lf.GPU_FV_EXE)
        assert "CPU" in lf.gpu_backend_note(lf.GPU_SUBLI_EXE)
    with _computer("win32", arc=True, word="cpu32"):
        assert {s: lf.boann_plan(e)[0] for s, e in ENGINES.items()} == {
            s: "cpu32" if s in ("acc", "accq") else "cpu" for s in ENGINES}
    # a device that is asked for and is not here: nothing runs, and the words say why
    for word in ("opencl", "metal"):
        with _computer("linux", word=word):
            kind, says = lf.boann_plan(lf.GPU_EXE)
            assert kind == "" and word in says, (word, kind, says)


def _asked_choice(solver, word, prec):
    """_boanns_choice for a run that asks for a precision."""
    from nd_breach_runner.core.metalflood.subfv_backend import SUBFV_SPEC
    if solver in ("acc", "accq"):
        b = a9b.make(word, quadtree=solver == "accq", prec=prec)
        return b.kind, np.dtype(b.real).name
    if solver == "nit":
        b = nib.make_backend(word, precision=prec)
        return b.kind, np.dtype(nib.real_dtype(b)).name
    b = mfb.make_backend(word, spec=SPECS.get(solver, SUBFV_SPEC), prec=prec)
    return b.kind, np.dtype(b.spec.real).name


@test
def boann_plan_is_boanns_choice_in_single_and_double_too():
    """3.189.0: for every solver, computer, device word and precision the Runner names the device
    and the numbers Boann then uses; double never lands on a GPU that has none."""
    for name, kw, fp64 in (("Windows with an Arc", dict(platform="win32", arc=True), True),
                           ("an Arc without double", dict(platform="win32", arc=True), False),
                           ("Windows without", dict(platform="win32"), True),
                           ("Linux", dict(platform="linux"), True),
                           ("a Mac", dict(platform="darwin", metal=True), True)):
        for word in (None, "cpu"):
            for prec in ("auto", "single", "double"):
                for solver, exe in ENGINES.items():
                    if not fp64 and prec == "double":
                        with _computer(word=word, **kw), \
                                mock.patch.object(lf, "_opencl_double", return_value=False):
                            kind, says = lf.boann_plan(exe, prec)
                        assert (kind, "float64" in says) == ("cpu", True), (name, solver, says)
                        continue
                    with _computer(word=word, **kw), \
                            mock.patch.object(lf, "_opencl_double", return_value=True):
                        kind, says = lf.boann_plan(exe, prec)
                        got = _asked_choice(solver, lf.boann_word(exe), prec)
                    assert (kind, True) == (got[0], got[1] in says), (
                        name, word, prec, solver, kind, says, got)
                    assert prec == "auto" or got[1] == {"single": "float32",
                                                        "double": "float64"}[prec]
    # double on Windows stays on the Arc for the solvers 'auto' runs there
    with _computer("win32", arc=True), mock.patch.object(lf, "_opencl_double", return_value=True):
        assert {s for s, e in ENGINES.items() if lf.boann_plan(e, "double")[0] == "opencl"} == {
            "acc", "fv", "fv2", "dg2", "subfv"}
    # asked for by name on a GPU that has no double: nothing runs, and the words say why
    with _computer("darwin", metal=True, word="metal"):
        kind, says = lf.boann_plan(lf.GPU_EXE, "double")
        assert kind == "" and "no double precision" in says, says
    with _computer("win32", arc=True, word="opencl"), \
            mock.patch.object(lf, "_opencl_double", return_value=False):
        kind, says = lf.boann_plan(lf.GPU_EXE, "double")
        assert kind == "" and "no double precision" in says, says


@test
def boann_precision_reaches_the_solver_the_key_and_the_command_line():
    """The setting beats DAMSAFETY_MF_PRECISION, which beats auto. A run that asks for none calls
    Boann as before and keeps its checkpoint key; one that asks is another run."""
    from nd_breach_runner.scripts import ndbreach_cli as cli
    d = tempfile.mkdtemp(prefix="ndbr_prec_")
    seen = []

    def solver(par, backend=None, **kw):
        seen.append(kw.get("precision", "not passed"))
        return dict(CPU_STATS)
    try:
        with _env("cpu"), mock.patch.object(mf, "run_par", solver):
            for env, asked in ((None, None), (None, "single"), ("double", None),
                               ("double", "single"), ("double", "auto"), (" Double ", None)):
                os.environ.pop(PVAR, None)
                if env:
                    os.environ[PVAR] = env
                lf._run_gpu(d, os.path.join(d, "run.par"),
                            lf.LisfloodSettings(lf.GPU_EXE, boann_precision=asked))
        want = ["not passed", "single", "double", "single"]
        assert seen[:4] == want and seen[5] == "double", seen
        with _env("cpu"):
            assert wf.RunSettings().boann_precision is None
            plain = wf.RunSettings(lisflood_exe=lf.GPU_FV_EXE)
            assert "boann_precision" not in wf.key_settings(plain)
            assert "boann_precision" not in wf.engine_key(plain)
            assert "boann_precision" not in plain.as_dict()
            asks = wf.RunSettings(lisflood_exe=lf.GPU_FV_EXE)
            asks.boann_precision = "double"
            assert wf.engine_key(asks)["boann_precision"] == "double"
            assert asks.as_dict()["boann_precision"] == "double"
            assert wf.key_settings(asks) == wf.key_settings(plain)      # engine_key holds it
            asks.boann_precision = "auto"
            assert "boann_precision" not in asks.as_dict()
            assert wf.engine_key(asks) == wf.engine_key(plain)
            os.environ[PVAR] = "double"
            assert wf.engine_key(plain)["boann_precision"] == "double"
            assert wf.engine_key(wf.RunSettings(lisflood_exe="/x/lisflood")) == {"flood_cfl": 0.6}
            # a word Boann does not know, and double on the single-precision CPU build
            for word, prec, part in (("cpu", "quad", "quad"), ("cpu32", "double", "cpu32")):
                os.environ[VAR], os.environ[PVAR] = word, prec
                for exe in ENGINES.values():
                    try:
                        lf.boann_plan(exe)
                    except lf.ModelError as e:
                        assert part in str(e), e
                    else:
                        raise AssertionError((exe, word, prec))
        kind = cli.MODEL_KEYS["boann_precision"]
        assert kind == ("boann_precision", ("enum", lf.BOANN_PRECISIONS)), kind
        try:
            cli._check_value("model.boann_precision", "quad", kind[1])
        except Exception as e:
            assert "boann_precision" in str(e), e
        else:
            raise AssertionError("model.boann_precision accepted quad")
    finally:
        shutil.rmtree(d, True)


@test
def boann_precision_on_the_run_tool():
    """The run tool's BOANN_PRECISION reaches the settings; Automatic, the default, sets nothing."""
    import importlib
    from nd_breach_runner.tests import fake_qgis as fq
    fq.install()
    import nd_breach_runner.algorithms as algs
    importlib.reload(algs)
    a = algs.RunDamAlgorithm()
    a.initAlgorithm()
    ctx = fq.QgsProcessingContext()
    params = {"FLOOD_ENGINE": algs.FLOOD_ENGINES.index("gpu-fv")}
    with _env("cpu"):
        for i, want in ((None, None), (0, None), (1, "single"), (2, "double")):
            p = dict(params) if i is None else dict(params, BOANN_PRECISION=i)
            st = a.run_settings(p, ctx, need_models=False)
            assert st.boann_precision == want, (i, st.boann_precision)
            assert wf.engine_key(st).get("boann_precision") == want, i


@test
def boann_run_in_double_says_so():
    """A real pass, each way, on the CPU build: boann_run.json names the numbers it used."""
    from nd_breach_runner.core.metalflood.cases import valley_deck
    from nd_breach_runner.tests.test_boann_first_step import need_cpu_build
    need_cpu_build()
    d = tempfile.mkdtemp(prefix="ndbr_prec_")
    try:
        with _env("cpu"):
            for exe, auto in ((lf.GPU_EXE, "float64"), (lf.GPU_FV_EXE, "float32")):
                for prec, want in ((None, auto), ("single", "float32"), ("double", "float64")):
                    w = os.path.join(d, "{}_{}".format(lf.boann_solver(exe), prec))
                    par = valley_deck(w, ny=20, nx=30, sim_s=120.0, hole=False, pond=False,
                                      gauge=False, free="E")
                    lf._run_gpu(w, par, lf.LisfloodSettings(exe, boann_precision=prec))
                    rec = lf.boann_run_record(w)
                    assert rec["boann_precision"] == want, (exe, prec, rec)
                    assert lf.boann_devices([rec])[0].endswith(", " + want), rec
    finally:
        shutil.rmtree(d, True)


@test
def boann_device_word_that_is_not_one_stops_every_engine():
    d = tempfile.mkdtemp(prefix="ndbr_dev_")
    try:
        with _env("arc"):
            for exe in ENGINES.values():
                for call in (lambda: lf.boann_plan(exe),
                             lambda: wf.engine_key(wf.RunSettings(lisflood_exe=exe)),
                             lambda: lf._run_gpu(d, os.path.join(d, "run.par"),
                                                 lf.LisfloodSettings(exe))):
                    try:
                        call()
                    except lf.ModelError as e:
                        assert VAR + "=arc" in str(e) and "cpu32" in str(e), e
                    else:
                        raise AssertionError(exe)
            # a description only, and Recommended (auto) picks what it picked before
            assert "arc" in lf.gpu_backend_note(lf.GPU_EXE)
            with mock.patch.object(mfb, "metal_available", return_value=(False, "not macOS")), \
                    mock.patch.object(mfb, "prebuilt_available", return_value=True):
                assert lf.choose_auto("")[0] == lf.GPU_EXE
            assert wf.engine_key(wf.RunSettings(lisflood_exe="/x/lisflood")) == {"flood_cfl": 0.6}
        # DAMSAFETY_MF_CL_DEVICE names no device: words, not Boann's own error
        with _computer("win32", arc=True, word="opencl"), \
                mock.patch.object(mfo, "opencl_available", side_effect=mfb.BackendError(
                    "DAMSAFETY_MF_CL_DEVICE=9 but 1 OpenCL device(s) here")):
            for exe in ENGINES.values():
                kind, says = lf.boann_plan(exe)
                assert kind == "" and "CL_DEVICE=9" in says, (exe, kind, says)
    finally:
        shutil.rmtree(d, True)


@test
def boann_auto_with_spaces_is_auto():
    """cmd's `set DAMSAFETY_MF_BACKEND=auto && ...` leaves a space, and Boann's ACC reads the
    variable again by itself: the run makes the device the plan names."""
    d = tempfile.mkdtemp(prefix="ndbr_dev_")
    made = []

    def solver(par, backend=None, **kw):
        made.append(a9b.make(backend).kind)
        return dict(ARC_STATS)
    try:
        for word in ("auto ", " ", " Auto"):
            with _computer("win32", arc=True, word=word), mock.patch.object(mf, "run_par", solver):
                assert lf.boann_plan(lf.GPU_EXE)[0] == "opencl", word
                lf._run_gpu(d, os.path.join(d, "run.par"), lf.LisfloodSettings(lf.GPU_EXE))
        assert made == ["opencl"] * 3, made
    finally:
        shutil.rmtree(d, True)


@test
def boann_pass_keeps_the_device_it_ran_on():
    """boann_run.json, the log and read_results name the device the solver reports, not the plan;
    the next run in the folder drops the record first; an older pass without one still loads."""
    from nd_breach_runner.core.breach import Hydrograph
    from nd_breach_runner.core.grid import Grid
    d = tempfile.mkdtemp(prefix="ndbr_dev_")
    try:
        dem = Grid(np.full((20, 30), 100.0), 0.0, 200.0, 10.0)
        hy = Hydrograph(np.array([0.0, 600.0]), np.array([10.0, 0.0]), "t")
        res = os.path.join(d, "results")
        os.makedirs(res)
        dem.like(np.full((20, 30), 1.0)).write_asc(os.path.join(res, "run.max"))
        dem.like(np.full((20, 30), 101.0)).write_asc(os.path.join(res, "run.mxe"))
        with open(os.path.join(res, "run.mass"), "w") as f:
            f.write("Time Tstep MinTstep NumTsteps Area Vol Qin Hds Qout Qerror Verror "
                    "Rain-Inf+Evap\n")
        st = lf.LisfloodSettings(lf.GPU_FV_EXE)
        old = lf.read_results(d, dem, st, hy).stats
        assert not [k for k in old if k.startswith("boann_")], old
        nit = {"backend": "cpu", "device": "CPU (4 cores, C++ build of the Metal kernels)",
               "precision": "float64"}
        asked = []
        for word, back, prec in ((None, ARC_STATS, "float32"), (None, CPU_STATS, "float64"),
                                 ("cpu32", dict(nit, precision=None), "float32"),
                                 ("cpu", nit, "float64")):
            def solver(par, backend=None, back=back, **kw):
                assert not os.path.exists(os.path.join(d, lf.BOANN_RUN_FILE))
                asked.append(backend)
                return dict(back)
            logged = []
            with _env(word), mock.patch.object(mf, "run_par_fv", solver):
                lf._run_gpu(d, os.path.join(d, "run.par"), st, log=logged.append)
            s = lf.read_results(d, dem, st, hy).stats
            assert (s["boann_backend"], s["boann_device"], s["boann_precision"]) == (
                back["backend"], back["device"], prec), s
            assert s["boann_version"] == lf.boann_version()
            used = "{}, {}".format(back["device"], prec)
            assert lf.boann_devices([s, None, {}, s]) == [used]
            assert any(used in m for m in logged), logged
            with open(os.path.join(d, "lisflood.log"), encoding="utf-8") as f:
                first, rest = f.read().split("\n", 1)
            assert "HLLC finite volume" in first and "GPU" not in first and used in rest, first
        assert asked == ["auto", "auto", "cpu", "cpu"], asked      # cpu32 is ACC's word alone
        # another engine's results in the folder are not Boann's
        s = lf.read_results(d, dem, lf.LisfloodSettings("/x/lisflood"), hy).stats
        assert "boann_device" not in s, s
    finally:
        shutil.rmtree(d, True)


@test
def boann_gpu_that_fails_part_way_is_a_model_error_and_not_a_cpu_run():
    d = tempfile.mkdtemp(prefix="ndbr_dev_")
    calls = []

    def dying(par, backend=None, **kw):
        calls.append(backend)
        raise mfb.BackendError("OpenCL run k_flow failed (error -5)")
    try:
        par = os.path.join(d, "run.par")
        for exe, name in ((lf.GPU_EXE, "run_par"), (lf.GPU_FV_EXE, "run_par_fv")):
            with _computer("win32", arc=True), mock.patch.object(mf, name, dying):
                try:
                    lf._run_gpu(d, par, lf.LisfloodSettings(exe))
                except lf.BoannDeviceError as e:
                    for part in (ARC, "error -5", "Resume keeps", "--resume", VAR + "=cpu", "starts over"):
                        assert part in str(e), (part, e)
                else:
                    raise AssertionError("no error")
            assert not os.path.exists(os.path.join(d, lf.BOANN_RUN_FILE))
        assert calls == ["auto", "auto"], calls            # each ran once
        # no GPU in it (no compiler, a device that is not here): the reason alone
        with _computer("linux", word="opencl"), mock.patch.object(mf, "run_par", dying):
            try:
                lf._run_gpu(d, par, lf.LisfloodSettings(lf.GPU_EXE))
            except lf.ModelError as e:
                assert not isinstance(e, lf.BoannDeviceError) and "error -5" in str(e), e
                assert "Resume" not in str(e), e
            else:
                raise AssertionError("no error")
    finally:
        shutil.rmtree(d, True)


@contextlib.contextmanager
def _boann_models(plan, used=None, calls=None):
    """fake_models for a Boann engine: boann_plan gives plan, and each pass's stats the device
    used(name of its folder, passes of it so far) names (None: none, as before it was kept)."""
    n = {}
    with fake_models(calls=calls), mock.patch.object(lf, "boann_plan", return_value=plan):
        read = lf.read_results

        def with_device(wd, *a, **k):
            env = read(wd, *a, **k)
            sub = os.path.basename(wd.rstrip(os.sep))
            n[sub] = n.get(sub, 0) + 1
            back = used(sub, n[sub]) if used else None
            if back:
                env.stats.update(boann_backend=back["backend"], boann_device=back["device"],
                                 boann_precision="float32" if back is ARC_STATS else "float64")
            return env
        lf.read_results = with_device
        yield


PLAN_ARC = ("opencl", "the GPU, {} (OpenCL; float32)".format(ARC))
PLAN_CPU = ("cpu", "the CPU build of the GPU kernels (float64), every core")


def _run_dam(out, exe=lf.GPU_EXE, plan=PLAN_ARC, used=None, **k):
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    logs, calls = [], []
    with _boann_models(plan, used, calls):
        r = wf.run_dam(_dam(), (0.0, 0.0), _settings(lisflood_exe=exe, products=False, **k),
                       SyntheticTerrain(), npy_writer, out, log=logs.append)
    with open(r.report_json, encoding="utf-8") as f:
        rep = json.load(f)
    with open(r.manifest, encoding="utf-8") as f:
        man = json.load(f)
    with open(r.report_md, encoding="utf-8") as f:
        md = f.read()
    return types.SimpleNamespace(rep=rep, man=man, md=md, logs=logs, calls=calls, r=r)


@test
def boann_report_and_manifest_name_the_devices_used():
    """Planned on the Arc: a pass, or the no-breach baseline, that fell back to the CPU is told."""
    d = tempfile.mkdtemp(prefix="ndbr_dev_")
    try:
        arc = lambda sub, n: ARC_STATS                                          # noqa: E731
        for i, (used, want) in enumerate((
                (arc, [ARC_USED]),
                (lambda sub, n: CPU_STATS, [CPU_USED]),
                (lambda sub, n: ARC_STATS if n == 1 and sub == "lisflood" else CPU_STATS,
                 [ARC_USED, CPU_USED]),
                (lambda sub, n: CPU_STATS if sub == "lisflood_base" else ARC_STATS,
                 [ARC_USED, CPU_USED]))):
            for exe in (lf.GPU_EXE, lf.GPU_FV_EXE):
                g = _run_dam(os.path.join(d, "T{}{}".format(i, exe == lf.GPU_EXE)), exe=exe,
                             used=used, ambient_cfs=100.0)
                subs = [os.path.basename(c) for c in g.calls]
                assert subs == ["lisflood", "lisflood", "lisflood_base"], subs
                assert g.rep["boann_devices"] == want, (i, g.rep["boann_devices"])
                assert g.man["effective"]["boann_devices"] == want, g.man["effective"]
                assert "| Boann ran on | {} |".format("; ".join(want)) in g.md
                says = [w for w in g.rep["warnings"] if w.startswith("This run uses Boann")]
                assert len(says) == 1 and "on {})".format("; ".join(want)) in says[0], says
                assert PLAN_ARC[1] not in json.dumps(g.rep), i
                mixed = [w for w in g.rep["warnings"] if "same device" in w]
                assert len(mixed) == (len(want) > 1), (i, mixed)
                assert [p["stats"]["boann_device"] for p in g.rep["lisflood_runs"]] == [
                    used("lisflood", n)["device"] for n in (1, 2)]
                assert "Metal" not in json.dumps(g.man["software"]), g.man["software"]
        g = _run_dam(os.path.join(d, "L"), exe=sys.executable, max_iterations=1)
        assert "boann_devices" not in g.rep and "Boann ran on" not in g.md
        assert g.man["effective"]["boann_devices"] is None
    finally:
        shutil.rmtree(d, True)


@test
def boann_checkpoint_of_another_device_is_not_resumed():
    d = tempfile.mkdtemp(prefix="ndbr_dev_")
    try:
        out = os.path.join(d, "T1")
        cpu, arc = (lambda s, n: CPU_STATS), (lambda s, n: ARC_STATS)
        k = dict(max_iterations=1, resume=True)
        # passes whose stats have no device (before it was kept) resume like any other
        assert _run_dam(out, plan=PLAN_CPU, **k).calls
        g = _run_dam(out, plan=PLAN_CPU, **k)
        assert not g.calls and any("Resuming from the checkpoint" in m for m in g.logs)
        assert "boann_devices" not in g.rep and "Boann ran on" not in g.md
        # another device starts the dam over and says why; the same one goes on, and is told
        g = _run_dam(out, plan=PLAN_ARC, used=arc, **k)
        assert g.calls and any("No matching checkpoint" in m and "device" in m for m in g.logs)
        assert g.rep["boann_devices"] == [ARC_USED]
        g = _run_dam(out, plan=PLAN_ARC, used=arc, **k)
        assert not g.calls and g.rep["boann_devices"] == [ARC_USED], g.rep["boann_devices"]
        assert _run_dam(out, plan=PLAN_CPU, used=cpu, **k).calls
    finally:
        shutil.rmtree(d, True)


@test
def boann_warnings_are_told_once_after_each_resume():
    """With ANUGA the state keeps the warnings after the engine sentence was corrected: a resumed
    run must not add that sentence, or the one on mixed devices, once more."""
    from nd_breach_runner.core import anuga_model as am

    def anuga(wd, dem, flooded, *a, **k):
        d = np.where(flooded, 0.5, np.nan)
        env = lf.Envelopes(dem.like(d, np.nan), dem.like(d * 2.0, np.nan), dem.like(d, np.nan),
                           dem.like(dem.data + d, np.nan), {"max_edge_depth_ft": 0.0}, [], {})
        return env, None, None
    d = tempfile.mkdtemp(prefix="ndbr_dev_")
    try:
        for tag, used, n_mixed in (
                ("A", lambda sub, n: ARC_STATS, 0),
                ("M", lambda sub, n: CPU_STATS if sub == "lisflood_base" else ARC_STATS, 1)):
            for i in range(3):
                with mock.patch.object(am, "run", anuga):
                    g = _run_dam(os.path.join(d, tag), used=used, tier=wf.TIER_BOTH, resume=True,
                                 max_iterations=1, ambient_cfs=100.0)
                ws = g.rep["warnings"]
                assert bool(g.calls) == (i == 0), (tag, i, g.calls)
                assert len(ws) == len(set(ws)), (tag, i, ws)
                assert sum(w.startswith("This run uses Boann") for w in ws) == 1, (tag, i, ws)
                assert sum("same device" in w for w in ws) == n_mixed, (tag, i, ws)
    finally:
        shutil.rmtree(d, True)


def _study(out, exe, plan=PLAN_CPU, logs=None, **k):
    from nd_breach_runner.core import probabilistic as pm
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    with _boann_models(plan, k.pop("used", None), k.pop("calls", None)), \
            k.pop("also", contextlib.nullcontext()):
        return pm.run_probabilistic(
            _dam(), (0.0, 0.0), _settings(lisflood_exe=exe, products=False, max_iterations=1),
            SyntheticTerrain(), npy_writer, out, n=3, seed=7, eap_bands=False,
            log=(logs if logs is not None else []).append)


@test
def boann_monte_carlo_keys_name_version_device_and_solver():
    """The shared part of the run keys: LISFLOOD-FP's has nothing new in it (its finished studies
    resume), Boann's moves with the version, the device and the solver."""
    d = tempfile.mkdtemp(prefix="ndbr_dev_")
    real, seen = wf._hash, []

    def spy(*parts):
        if len(parts) == 2 and isinstance(parts[0], dict) and "settings" in parts[0]:
            seen.append(parts)
        return real(*parts)

    def common(tag, *a, **k):
        del seen[:]
        with mock.patch.object(wf, "_hash", spy):
            _study(os.path.join(d, tag), *a, **k)
        assert len(seen) >= 3, len(seen)
        return seen[0][0]
    try:
        lis = common("L", sys.executable)
        assert sorted(lis) == ["base", "dam", "dam_xy", "params", "plan", "settings", "shape"]
        a = common("A", lf.GPU_EXE)
        assert a.pop("boann") == {"boann_version": lf.boann_version(), "boann_backend": "cpu",
                                  "solver": "acc"}
        assert sorted(a) == sorted(lis)
        assert common("B", lf.GPU_EXE, PLAN_ARC)["boann"]["boann_backend"] == "opencl"
        assert common("C", lf.GPU_FV_EXE)["boann"]["solver"] == "fv"
        other = mock.patch.object(lf, "boann_version", return_value="14.15.1")
        assert common("E", lf.GPU_EXE, also=other)["boann"]["boann_version"] == "14.15.1"
        # so a study goes on with the device it began on, and not with another
        assert _study(os.path.join(d, "A"), lf.GPU_EXE).resumed == 3
        assert _study(os.path.join(d, "A"), lf.GPU_EXE, PLAN_ARC).resumed == 0
    finally:
        shutil.rmtree(d, True)


@test
def boann_estimate_times_its_test_flood_in_the_precision_asked():
    """calibrate() passes the precision on, and one that cannot run says why."""
    d = tempfile.mkdtemp(prefix="ndbr_prec_")
    seen = []

    def solver(par, backend=None, **kw):
        seen.append(kw.get("precision", "not passed"))
        return dict(CPU_STATS)
    try:
        with _env("cpu"), mock.patch.object(mf, "run_par", solver), \
                mock.patch.dict(lf.RATES, clear=True):
            assert lf.calibrate(lf.GPU_EXE, os.path.join(d, "a"), boann_precision="double")
            assert lf.calibrate(lf.GPU_EXE, os.path.join(d, "b"))
            os.environ[VAR] = "cpu32"
            try:
                lf.calibrate(lf.GPU_EXE, os.path.join(d, "c"), boann_precision="double")
            except lf.ModelError as e:
                assert "cpu32" in str(e), e
            else:
                raise AssertionError("no error")
            assert lf.calibrate(os.path.join(d, "no_lisflood"), os.path.join(d, "e")) is None
        assert seen == ["double", "not passed"], seen
    finally:
        shutil.rmtree(d, True)


@test
def boann_fv1_check_of_a_lisflood_study_is_not_reused_in_another_precision():
    """The FV1 check of a Monte Carlo study is a Boann run on any study engine. The keys of a study
    with no precision, and of a Boann study, which holds it already, do not move."""
    from nd_breach_runner.core import probabilistic as pm
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    d = tempfile.mkdtemp(prefix="ndbr_prec_")

    def study(prec, exe=sys.executable):
        logs, st = [], _settings(lisflood_exe=exe, products=False, max_iterations=1)
        st.boann_precision = prec
        with _boann_models(PLAN_CPU):
            r = pm.run_probabilistic(_dam(), (0.0, 0.0), st, SyntheticTerrain(), npy_writer,
                                     os.path.join(d, "B" if exe == lf.GPU_EXE else "L"), n=3,
                                     seed=7, eap_bands=True, fv1_check=True, log=logs.append)
        assert r.resumed in (0, 3), r.resumed
        return r.resumed, any("reusing the finished FV1 run" in m for m in logs), r.eap_fv1_error
    try:
        with _env("cpu"):
            assert study(None)[:2] == (0, False)
            assert study(None)[:2] == (3, True)
            assert study("double")[:2] == (3, False)        # LISFLOOD-FP's runs stay, the check does not
            assert study("double")[:2] == (3, True)
            os.environ[PVAR] = "quad"
            resumed, reused, why = study(None)
            assert (resumed, reused) == (3, False) and "quad" in why, why
            os.environ.pop(PVAR)
            # the keys as 3.189.0 wrote them
            parts, real = [], wf._hash

            def spy(*a):
                if len(a) == 3 and isinstance(a[2], dict) and "fv1_check" in a[2]:
                    parts.append(a[2])
                return real(*a)
            with mock.patch.object(wf, "_hash", spy):
                study("double", lf.GPU_EXE)
                study(None)
                os.environ[VAR] = "no such device"
                study(None)
            assert [sorted(p) for p in parts] == [["engine", "fv1_check"]] * 3, parts
    finally:
        shutil.rmtree(d, True)


@test
def boann_precision_reaches_the_test_flood_of_the_estimates():
    """The Estimate tool and `ndbreach estimate` time it in the run's precision, and pass on what
    Boann says when it cannot run."""
    import importlib
    from nd_breach_runner.scripts import ndbreach_cli as cli
    from nd_breach_runner.tests import fake_qgis as fq
    fq.install()
    import nd_breach_runner.algorithms as algs
    importlib.reload(algs)
    seen = []

    def timed(exe, workdir, threads=0, boann_precision=None, **k):
        seen.append((exe, threads, boann_precision))
        raise lf.ModelError("Boann's own words")                # each caller stops here
    for prec in (None, "single", "double"):
        st = wf.RunSettings(lisflood_exe=lf.GPU_DG2_EXE, threads=3)
        st.boann_precision = prec
        del seen[:]
        p = types.SimpleNamespace(st=st, dam=None, dam_xy=None, inflow_xy=None, folder="", notes=[],
                                  setup=types.SimpleNamespace(terrain=None))
        with mock.patch.object(lf, "calibrate", timed), \
                mock.patch.object(wf, "preview", lambda *a, **k: {"breach_occurs": True}), \
                mock.patch.object(cli, "load_config", lambda c: None), \
                mock.patch.object(cli, "prepare", lambda c, a: p), \
                mock.patch.object(algs.EstimateAlgorithm, "prepare",
                                  lambda *a: (None, st, None, None, None, None, "")):
            try:
                algs.EstimateAlgorithm().processAlgorithm({}, fq.QgsProcessingContext(),
                                                          fq.QgsProcessingFeedback())
            except algs.QgsProcessingException as e:
                assert "Boann's own words" in str(e), e
            else:
                raise AssertionError("no message")
            try:
                cli.cmd_estimate(types.SimpleNamespace(config=""))
            except cli.CliError as e:
                assert "Boann's own words" in str(e), e
            else:
                raise AssertionError("no message")
        assert seen == [(lf.GPU_DG2_EXE, 3, prec)] * 2, seen


@test
def boann_monte_carlo_study_stops_when_the_gpu_fails():
    """A failed GPU is not a failed sample: the study stops and goes on from there when run again.
    Any other model error still leaves one run out."""
    d = tempfile.mkdtemp(prefix="ndbr_dev_")

    @contextlib.contextmanager
    def failing(err):
        run = lf.run

        def bad(wd, *a, **k):
            if "run_002" in wd:
                raise err
            return run(wd, *a, **k)
        lf.run = bad
        yield
    try:
        out = os.path.join(d, "T1")
        try:
            _study(out, lf.GPU_EXE, PLAN_ARC, also=failing(lf.BoannDeviceError("the GPU failed")))
        except lf.BoannDeviceError:
            pass
        else:
            raise AssertionError("the study went on without run 2")
        r = _study(out, lf.GPU_EXE, PLAN_ARC)
        assert (r.resumed, r.completed) == (1, 3), (r.resumed, r.completed)
        r = _study(os.path.join(d, "T2"), lf.GPU_EXE, PLAN_ARC,
                   also=failing(lf.ModelError("the dam's own trouble")))
        assert r.completed == 2, r.completed
    finally:
        shutil.rmtree(d, True)


@test
def boann_words_name_no_device_that_may_not_be_used():
    for exe in ENGINES.values():
        assert "GPU" not in lf.describe_exe(exe), lf.describe_exe(exe)
        info = lf.boann_info(exe)
        assert info["engine"].startswith("Boann") and "Metal" not in info["engine"], info
    assert lf.boann_engine_text(mf.NAME) == mf.NAME
    from nd_breach_runner import popup_logic as pl
    note = pl.engine_note(1)
    assert "Intel Arc" in note and "otherwise LISFLOOD-FP" in note, note


@test
def boann_chip_of_the_window_names_the_device():
    from nd_breach_runner.tests import fake_qgis
    from nd_breach_runner.tests.test_popup import qt_fakes
    fake_qgis.install()
    with qt_fakes() as gui:
        for plan, state, word in ((PLAN_ARC, True, "GPU"), (PLAN_CPU, True, "CPU"),
                                  (("metal", "the Apple GPU (M2 Pro; float32)"), True, "Mac"),
                                  (("", "nothing: no compiler"), False, "no device")):
            got = []
            chip = types.SimpleNamespace(set_state=lambda ok, text="", hint="": got.append(
                (ok, text, hint)))
            with mock.patch.object(lf, "boann_plan", return_value=plan) as p:
                gui.dialog.NDBreachRunnerDialog._set_boann_chip(types.SimpleNamespace(boann_chip=chip))
                assert p.call_count == 1
            assert len(got) == 1 and got[0][0] is state and word in got[0][1], (plan, got)
            assert plan[1] in got[0][2], (plan, got)


@test
def boann_reads_every_word_of_the_decks_the_runner_writes():
    """write_inputs for every Boann engine, with a storm (and its losses where the engine has
    them), a gauge, culvert links and start water: deckwords refuses
    nothing and knows every word."""
    from nd_breach_runner.core import structures as structmod
    from nd_breach_runner.core.breach import Hydrograph
    from nd_breach_runner.core.metalflood import deckio, deckwords
    from nd_breach_runner.tests.test_boann_culvert_links import X0, Y0, _culvert, _valley
    d = tempfile.mkdtemp(prefix="ndbr_dev_")
    try:
        dem = _valley()
        hy = Hydrograph(np.array([0.0, 3600.0]), np.array([5.0, 5.0]), "t")
        links, cut, _notes = structmod.boann_culverts([_culvert()], dem)
        assert links and not cut
        rain = os.path.join(d, "storm.csv")
        with open(rain, "w") as f:
            f.write("hour,mm_per_hr\n0,30\n1,30\n")
        scs = {"method": "scs", "cn": 80, "recovery_hours": 6}
        soil = {"method": "greenampt", "texture": "loam", "runon": True, "frozen": "limited",
                "frozen_cap_mm": 12, "frozen_until_hr": 6}
        n = 0
        for solver, exe in ENGINES.items():
            losses = ([None] if solver == "subfv" else
                      [scs, dict(soil, runon=solver not in ("fvq", "accq"))])
            for lo in losses:
                for snap in (None, 300.0):
                    st = lf.LisfloodSettings(
                        exe, sim_time_s=3600.0, snapshot_s=snap, theta=0.8, cfl=0.5, subgrid_r=2,
                        subgrid_upwind=True, manning_grid=dem.like(np.full(dem.data.shape, 0.05)),
                        initial_depth=dem.like(np.zeros(dem.data.shape)), culverts=links,
                        storm={"rain": rain, "losses": lo},
                        gauges=[{"name": "road", "xy": (X0 + 200.0, Y0 + 60.0), "direction": "E",
                                 "width_m": 80.0}])
                    par = deckio.read_par(lf.write_inputs(
                        os.path.join(d, "{}{}".format(solver, n)), dem, (X0 + 5.0, Y0 + 100.0), hy,
                        st))
                    n += 1
                    for word, there in (("rainfall", True), ("gaugefile", True),
                                        ("losses", bool(lo)),
                                        ("culvertfile", lf.takes_culvert_links(exe, fv=True))):
                        assert (word in par) is there, (solver, word, par)
                    assert deckwords.refusal(par) is None, (solver, deckwords.refusal(par))
                    assert deckwords.unread(par, solver) == [], (solver,
                                                                 deckwords.unread(par, solver))
        assert n == 30, n
    finally:
        shutil.rmtree(d, True)


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import TESTS
    want = set(sys.argv[1:])
    bad = 0
    for fn in [t for t in TESTS if t.__module__ == __name__ and (not want or t.__name__ in want)]:
        try:
            fn()
            print("ok    ", fn.__name__)
        except Exception:
            import traceback
            bad += 1
            print("FAIL  ", fn.__name__)
            traceback.print_exc()
    sys.exit(1 if bad else 0)
