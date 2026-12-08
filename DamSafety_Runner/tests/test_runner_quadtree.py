"""Runner 3.144.0: Boann on a block quadtree as Runner flood engines (Boann quadtree design phase
Q6). The engine words pick engine_fvq.py / engine_accq.py; the predicates, Boann info, labels and
EAP arrival basis name them; the in-process runner runs a Runner-written style deck on each and
writes the fine-grid results."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import eap_bands
from nd_breach_runner.core import lisflood as lf
from nd_breach_runner.tests.registry import Skip, test
from nd_breach_runner.tests.test_boann_fvq import _deck, _valley


class _St:
    def __init__(self, exe):
        self.exe = exe
        self.lisflood_exe = exe


@test
def runner_quadtree_engine_words_and_labels():
    for words, exe, key in ((lf.GPU_FVQ_WORDS, lf.GPU_FVQ_EXE, "fvq"),
                            (lf.GPU_ACCQ_WORDS, lf.GPU_ACCQ_EXE, "accq")):
        for w in words:
            if lf.resolve_exe(w) != exe:
                raise AssertionError("{!r} -> {}".format(w, lf.resolve_exe(w)))
        if not (lf.is_gpu_any(exe) and lf.is_inprocess(exe) and lf.is_gpu_quadtree(exe)):
            raise AssertionError(exe)
        if lf.is_gpu(exe) or lf.is_gpu_fv(exe):
            raise AssertionError("a quadtree engine reads as the uniform engine (culvert links "
                                 "and the terrain breach would be written for it)")
        info = lf.boann_info(exe)
        if info["solver"] != key or not info.get("engine_version"):
            raise AssertionError(info)
        for f in (lf.describe_exe, lf.engine_label, lf.engine_name):
            if "quadtree" not in f(exe) or "LISFLOOD-FP" == f(exe):
                raise AssertionError(f(exe))
    if not lf.is_gpu_shock(lf.GPU_FVQ_EXE) or lf.is_gpu_shock(lf.GPU_ACCQ_EXE):
        raise AssertionError("fvq is shock-capturing, accq is not")
    # the old words still pick their old engines
    for w, exe in (("shock", lf.GPU_FV_EXE), ("gpu", lf.GPU_EXE), ("gpu-nit", lf.GPU_SUBLI_EXE)):
        if lf.resolve_exe(w) != exe:
            raise AssertionError(w)
    for exe, scheme in ((lf.GPU_FVQ_EXE, "Boann FV1 on a quadtree"),
                        (lf.GPU_ACCQ_EXE, "Boann ACC on a quadtree")):
        b = eap_bands.arrival_basis(_St(exe))
        if b["scheme"] != scheme or b["confirmed"]:
            raise AssertionError(b)


@test
def runner_quadtree_engines_run_in_process():
    from nd_breach_runner.tests.test_boann_accq import _need_cpu_build
    _need_cpu_build()
    z, h = _valley()
    for exe in (lf.GPU_FVQ_EXE, lf.GPU_ACCQ_EXE):
        d = tempfile.mkdtemp(prefix="rq_")
        try:
            par = _deck(d, z, h, extra=("qt_tol 0.3",))
            os.environ["DAMSAFETY_MF_BACKEND"] = "cpu"
            try:
                lf._run_gpu(d, par, _St(exe))
            finally:
                os.environ.pop("DAMSAFETY_MF_BACKEND", None)
            out = os.path.join(d, "res", "run.max")
            if not os.path.isfile(out):
                raise AssertionError("{} wrote no .max".format(os.path.basename(exe)))
            with open(os.path.join(d, "lisflood.log"), encoding="utf-8") as f:
                first = f.readline()
            if "quadtree" not in first.lower():
                raise AssertionError(first)
            if not os.path.isfile(os.path.join(d, "res", "run_blocks.asc")):
                raise AssertionError("no block map")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import TESTS
    for fn in TESTS:
        if fn.__module__ == "__main__" or fn.__module__.endswith("test_runner_quadtree"):
            try:
                fn()
                print("ok  ", fn.__name__, flush=True)
            except Skip as e:
                print("skip", fn.__name__, e, flush=True)


@test
def runner_quadtree_acc_takes_culvert_links():
    """3.145.0: the quadtree ACC gets the Runner's culverts as Boann culvert links (Boann 11.5.0),
    like the uniform ACC; the FV1 engines, quadtree or not, still get them cut into the DEM."""
    from nd_breach_runner.core import structures as structmod
    from nd_breach_runner.core import workflow as wf
    for exe, want in ((lf.GPU_EXE, True), (lf.GPU_ACCQ_EXE, True), (lf.GPU_FVQ_EXE, False),
                      (lf.GPU_FV_EXE, False)):
        if lf.takes_culvert_links(exe) != want:
            raise AssertionError(exe)
        st = _St(exe)
        st.boann_culvert_links = True
        st.lisflood_solver = lf.SOLVER_ACC
        st.structures = [type("S", (), {"kind": structmod.KIND_CULVERT})()]
        if wf.boann_links_on(st) != want:
            raise AssertionError("boann_links_on {} for {}".format(not want, exe))
