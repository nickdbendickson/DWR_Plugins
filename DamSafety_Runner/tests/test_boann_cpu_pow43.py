"""pow(x, 4.0f / 3.0f) without the C library's powf, where that one is slow (Boann 17.1.6).

The friction of FV1, FV2, fv2h, DG2, the quadtree FV and sub-grid FV divides by the depth to the
4/3 for every wet cell of every step. MinGW-w64's powf (the Windows build) takes some hundred
nanoseconds a call where glibc's takes under ten. A build with MF_POW43 (mf_shim.h; MinGW-w64 on
x86-64 by default, -DMF_POW43=1 anywhere) works that power out in doubles from a table and takes
its own float only when every number within one part in 2^35 of its estimate rounds to that
float; every other call goes to powf as before. The library turns the quick way on only after
its own try against powf (mf_pow43_on). So the switch must change the time and no bit.

What is tried here:

- every CPU driver compiles with the quick way built in (pow( is a macro there, so a std::pow(
  in a driver would only fail on Windows otherwise);
- where the engine's own build has the quick way on, floods of the six solvers that take the
  4/3 power give the same result files with it and without (DAMSAFETY_MF_POW43=0), and each run's
  device line says which way it took.

Boann's own copy of this file also tries the tables and the floats one by one, through a C++
source and a generator that stay in Boann's repository (tests/cpu_pow43_check.cpp,
tools/gen_pow43_tables.py)."""
import ctypes
import os
import shutil
import subprocess
import tempfile

from nd_breach_runner.core.metalflood import backends as be
from nd_breach_runner.core.metalflood import cli
from nd_breach_runner.core.metalflood.cases import valley_deck
from nd_breach_runner.tests.registry import Skip, test
from nd_breach_runner.tests.test_boann_metal_private import same_files
from nd_breach_runner.tests.test_boann_pcores import _Env

KERNEL_DIR = os.path.dirname(os.path.abspath(be.__file__))
STATS = ("steps", "injected_m3", "rain_m3", "outflow_m3", "final_volume_m3", "clipped_m3",
         "mass_error_m3")


@test
def boann_pow43_every_cpu_driver_compiles_with_it():
    cxx = be.find_compiler()
    if not cxx:
        raise Skip("no C++ compiler")
    names = sorted(n for n in os.listdir(KERNEL_DIR)
                   if n.startswith("cpu_kernels_") and n.endswith(".cpp"))
    assert len(names) >= 12, names
    bad = []
    for n in names:
        cmd = [cxx] + list(be.CPU_FLAGS) + ["-DMF_POW43=1", "-fsyntax-only", "-I", KERNEL_DIR,
                                            os.path.join(KERNEL_DIR, n)]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True)
        if r.returncode:
            bad.append(n + ":\n" + r.stdout[-1500:])
    assert not bad, "\n".join(bad)


FLOODS = (("fv", be.FV_SPEC, ()), ("fv2", be.FV2_SPEC, ()), ("fv2h", be.FV2H_SPEC, ()),
          ("dg2", be.DG2_SPEC, ()), ("fvq", None, ()), ("subfv", None, ("subgrid 2",)))


def _flood(d, name, solver, extra, quick):
    f = os.path.join(d, name)
    par = valley_deck(f, ny=110, nx=170, sim_s=700.0, extra=extra)
    with _Env(DAMSAFETY_MF_OPENMP="1", DAMSAFETY_MF_THREADS="4",
              DAMSAFETY_MF_POW43=None if quick else "0"):
        st = cli.run(par, solver=solver, backend="cpu", quiet=True)
    return st, os.path.join(f, "results")


@test
def boann_pow43_floods_are_the_same_with_it_and_without():
    if not be.prebuilt_available() and not be.find_compiler():
        raise Skip("no C++ compiler for the engine's CPU build")
    with _Env(DAMSAFETY_MF_OPENMP="1", DAMSAFETY_MF_POW43=None):
        backend = be.CpuBackend(be.FV_SPEC)
    if not backend.pow43:
        raise Skip("this CPU build calls the C library's powf (the quick way is built with "
                   "MinGW-w64 only, and only where its own try passes)")
    d = tempfile.mkdtemp(prefix="boann_pow43_")
    try:
        for solver, spec, extra in FLOODS:
            s0, f0 = _flood(d, solver + "_off", solver, extra, False)
            if spec is not None:
                assert ctypes.CDLL(be.build_cpu_library(spec)).mf_pow43_on(-1) == 0, solver
            s1, f1 = _flood(d, solver + "_on", solver, extra, True)
            if spec is not None:
                assert ctypes.CDLL(be.build_cpu_library(spec)).mf_pow43_on(-1) == 1, solver
            # the run's record names the way it took
            assert "quick 4/3 power" not in s0["device"], (solver, s0["device"])
            assert "quick 4/3 power" in s1["device"], (solver, s1["device"])
            same_files(f0, f1)
            for k in STATS:                 # (the quadtree and sub-grid engines report fewer)
                assert s0.get(k) == s1.get(k), (solver, k, s0.get(k), s1.get(k))
            assert s1["steps"] > 50, (solver, s1["steps"])
    finally:
        shutil.rmtree(d, True)


if __name__ == "__main__":
    import sys
    names = set(sys.argv[1:])
    for name, fn in sorted(globals().items()):
        if name.startswith("boann_") and callable(fn) and (not names or name in names):
            try:
                fn()
                print("ok  ", name, flush=True)
            except Skip as e:
                print("skip", name, e, flush=True)
