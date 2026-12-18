"""Runner 3.179.0: the ANUGA engine. With LiBan (ANUGA 4.2 with Metal/OpenCL GPU back ends) as
the ANUGA Python, the worker runs the step on the GPU; with plain ANUGA nothing changes.
Pure logic here (no ANUGA). The end-to-end check, the real worker on CPU ANUGA and on LiBan's
GPU back end (Metal on a Mac, else OpenCL), runs when NDBREACH_TEST_LIBAN_PYTHON names a
Python with LiBan installed."""
import json
import os
import subprocess
import tempfile
import types

import numpy as np

from nd_breach_runner.core import anuga_model as AM  # noqa: E402
from nd_breach_runner.core import anuga_worker as AW  # noqa: E402
from nd_breach_runner.tests import fake_anuga as FA  # noqa: E402
from nd_breach_runner.tests.registry import Skip, test  # noqa: E402

LIBAN_PY_ENV = "NDBREACH_TEST_LIBAN_PYTHON"
# optional: triangle area (m2) of the end-to-end job (default 60 fine / 150 coarse, ~2,800
# triangles); the Mac check (tools/mac/liban_runner_check.sh) runs a bigger mesh for timings
LIBAN_AREA_ENV = "NDBREACH_TEST_LIBAN_AREA"


@test
def anuga_engine_setting_env_wins_job_then_auto():
    assert AW.engine_setting({}, environ={}) == ("auto", "")
    assert AW.engine_setting({"engine": np.array("anuga")}, environ={}) == ("anuga", "")
    assert AW.engine_setting({"engine": "anuga"}, environ={AW.ENGINE_ENV: " Liban-Metal "}) \
        == ("liban-metal", "")
    eng, note = AW.engine_setting({"engine": "gpu"}, environ={})
    assert eng == "auto" and "not one of" in note, note
    # the settings object writes it; not part of the checkpoint fingerprint
    assert AM.AnugaSettings(python="x").engine == "auto"
    assert "engine" in AW.FINGERPRINT_SKIP


def _anuga(modes):
    return types.SimpleNamespace(Domain=types.SimpleNamespace(COMPUTE_MODES=modes))


@test
def anuga_engine_candidates_plain_anuga_never_tries_a_gpu():
    plain = _anuga(("legacy", "unified"))
    for want in AW.ENGINES:
        assert AW.liban_candidates(plain, want, opencl_gpus=True, metal=True) == [], want
    lib = _anuga(("legacy", "unified", "opencl", "metal"))
    c = lambda w, g, m: AW.liban_candidates(lib, w, opencl_gpus=g, metal=m)   # noqa: E731
    assert c("anuga", True, True) == []
    assert c("auto", True, True) == ["metal", "opencl"]
    assert c("auto", False, True) == ["metal"]           # Apple Silicon
    assert c("auto", True, False) == ["opencl"]          # Radeon / Arc
    assert c("auto", False, False) == []                 # a CPU OpenCL driver is no faster
    assert c("liban-opencl", False, False) == ["opencl"]  # asked for by name: tried anyway
    assert c("liban-metal", True, False) == []
    assert c("liban", False, True) == ["metal"]


class _Dom:
    """set_compute_mode / _liban_get_backend of a LiBan domain, failing as told."""

    COMPUTE_MODES = ("legacy", "unified", "opencl", "metal")

    def __init__(self, fail=()):
        self.fail, self.mode, self.modes = set(fail), "legacy", []

    def set_compute_mode(self, m):
        self.mode = m
        self.modes.append(m)

    def get_compute_mode(self):
        return self.mode

    def _liban_get_backend(self):
        if self.mode in self.fail:
            raise NotImplementedError("boundary types not on the device yet: ['X']")
        return types.SimpleNamespace(device_label="Test GPU", precision="single")


@test
def anuga_engine_falls_back_to_the_cpu_and_says_why():
    lib = types.SimpleNamespace(Domain=_Dom)
    orig = AW.liban_candidates
    try:
        AW.liban_candidates = lambda a, w: orig(a, w, opencl_gpus=True, metal=True)
        d = _Dom()
        r = AW.apply_engine(lib, d, "auto")
        assert r["used"] == "liban-metal" and d.mode == "metal" and r["device"] == "Test GPU" and \
            r["precision"] == "single" and "fallbacks" not in r, r
        d = _Dom(fail=("metal",))
        r = AW.apply_engine(lib, d, "auto")
        assert r["used"] == "liban-opencl" and "metal: " in r["fallbacks"][0], r
        d = _Dom(fail=("metal", "opencl"))
        r = AW.apply_engine(lib, d, "liban")
        assert r["used"] == "anuga-cpu" and d.mode == "legacy" and len(r["fallbacks"]) == 2, r
        assert "no usable LiBan GPU" in r["note"], r
        json.dumps(r)                                   # goes into result.npz stats
    finally:
        AW.liban_candidates = orig
    # plain ANUGA (the stand-in): the CPU, nothing tried, nothing said
    r = AW.apply_engine(FA, FA.Domain([[0, 0], [1, 0], [0, 1]], [[0, 1, 2]], {}), "auto")
    assert r == {"requested": "auto", "used": "anuga-cpu", "note": ""}, r


@test
def anuga_engine_cpu_request_returns_a_resumed_gpu_domain_to_the_cpu():
    """A checkpoint is pickled after set_compute_mode, so resume loads a domain that may
    still be on the GPU. Asking for the CPU must switch it back; a GPU choice must not."""
    lib = types.SimpleNamespace(Domain=_Dom)
    d = _Dom()
    d.set_compute_mode("metal")
    d.modes.clear()
    r = AW.apply_engine(lib, d, "anuga")
    assert r == {"requested": "anuga", "used": "anuga-cpu", "note": ""} and d.mode == "legacy", (
        r, d.mode, d.modes)
    assert d.modes == ["legacy"], d.modes
    d = _Dom()
    d.set_compute_mode("metal")
    orig = AW.liban_candidates
    try:
        AW.liban_candidates = lambda a, w: orig(a, w, opencl_gpus=False, metal=False)
        r = AW.apply_engine(lib, d, "auto")
    finally:
        AW.liban_candidates = orig
    assert r["used"] == "anuga-cpu" and d.mode == "legacy" and not r["note"], (r, d.mode)
    # plain ANUGA also has set_compute_mode. legacy and unified (including a mode
    # chosen by ANUGA_DEFAULT_COMPUTE_MODE, and a checkpoint saved in that mode)
    # are not rewritten when the run stays on the CPU.
    orig = AW.liban_candidates
    try:
        AW.liban_candidates = lambda a, w: orig(a, w, opencl_gpus=False, metal=False)
        for start in ("legacy", "unified"):
            for want in ("anuga", "auto"):
                d = _Dom()
                d.set_compute_mode(start)
                d.modes.clear()
                r = AW.apply_engine(lib, d, want)
                assert r["used"] == "anuga-cpu" and d.mode == start and d.modes == [], (
                    want, start, r, d.mode, d.modes)
    finally:
        AW.liban_candidates = orig


@test
def anuga_engine_forced_in_the_environment_is_in_the_run_key():
    """Bugbot (PR #782): a worker run with one forced engine must not be adopted by a run
    forcing the other. 'auto' / unset add nothing (earlier checkpoints resume)."""
    from nd_breach_runner.core import workflow as W
    st = W.RunSettings()
    old = os.environ.pop(AW.ENGINE_ENV, None)
    try:
        assert "anuga_engine" not in W.engine_key(st)
        os.environ[AW.ENGINE_ENV] = "auto"
        assert "anuga_engine" not in W.engine_key(st)
        os.environ[AW.ENGINE_ENV] = "anuga"
        cpu = W.engine_key(st)
        os.environ[AW.ENGINE_ENV] = "Liban-Metal"
        gpu = W.engine_key(st)
        assert cpu["anuga_engine"] == "anuga" and gpu["anuga_engine"] == "liban-metal"
    finally:
        os.environ.pop(AW.ENGINE_ENV, None)
        if old is not None:
            os.environ[AW.ENGINE_ENV] = old


@test
def anuga_engine_envelope_and_outflow_declare_their_device_kernels():
    undo = FA.install()
    try:
        import anuga
        assert AW.envelope_class(anuga).liban_kind == "envelope"
        assert AW.envelope_class(anuga).wet_depth == 0.001
        assert AW.outflow_boundary_class(anuga).liban_kind == "outflow"
    finally:
        undo()


def _job(path, **extra):
    """A small breach on a valley with a Boyd culvert under a road fill (model CRS metres)."""
    ny, nx, dx = 40, 70, 10.0
    x = (np.arange(nx) + 0.5) * dx
    y = (np.arange(ny) + 0.5) * dx
    X, Y = np.meshgrid(x, y)
    dem = 300.0 - 0.004 * X + 0.015 * np.abs(Y - 200.0)
    dem += np.where(np.abs(X - 420.0) < 15.0, 3.0 - np.abs(X - 420.0) / 5.0, 0.0)   # road fill
    x0, y0 = 500000.0, 5200400.0
    b = np.array([[x0 + 5, y0 - 395], [x0 + 695, y0 - 395], [x0 + 695, y0 - 5], [x0 + 5, y0 - 5]])
    culv = [{"name": "road", "end_points": [[x0 + 395, y0 - 200], [x0 + 445, y0 - 200]],
             "invert_elevations": [298.2, 298.0], "width": 2.0, "height": 1.5, "barrels": 1,
             "shape": "box", "manning": 0.013, "losses": 1.5, "apron": 3.0}]
    job = dict(dem=dem.astype(np.float32), dem_x0=x0, dem_y0=y0, dem_dx=dx, manning_n=0.05,
               manning=np.zeros(0), boundary=b, fine=np.zeros((0, 2)),
               inlet=np.array([[x0 + 40, y0 - 160], [x0 + 40, y0 - 240]]),
               fine_area=60.0, coarse_area=150.0,
               hyd_t=np.array([0., 600., 1500., 3600.]), hyd_q=np.array([0., 60., 15., 0.]),
               sim_time=3600.0, yieldstep=300.0, arrival_depth=0.3048, velocity_min_depth=0.03,
               algorithm="DE0", threads=int(os.environ.get("NDBREACH_TEST_LIBAN_THREADS", "2")), out_x0=x0, out_y0=y0, out_dx=dx, out_nx=nx,
               out_ny=ny, culverts_json=json.dumps(culv))
    area = float(os.environ.get(LIBAN_AREA_ENV, "0") or 0)
    if area > 0:
        job.update(fine_area=area, coarse_area=area)
    job.update(extra)
    np.savez(path, **job)
    return path


def _liban_engines(py):
    """(engine, precision, tolerance m) to check against CPU ANUGA in this LiBan Python: Metal
    in single precision where there is a Metal GPU, else OpenCL in double (to round-off) and
    single."""
    p = subprocess.run([py, "-c", "from liban.backends import available_backends as a; "
                        "print(' '.join(a()))"], capture_output=True, text=True, timeout=300)
    have = p.stdout.split()
    if "metal" in have:
        return [("liban-metal", "single", 5e-3)]
    if "opencl" in have:
        return [("liban-opencl", "double", 1e-6), ("liban-opencl", "single", 5e-3)]
    return []


def _run_worker(py, d, engine, env_extra=None):
    job = _job(os.path.join(d, "job_{}.npz".format(engine)))
    res = os.path.join(d, "res_{}.npz".format(engine))
    env = dict(os.environ, **(env_extra or {}))
    env[AW.ENGINE_ENV] = engine
    worker = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core",
                          "anuga_worker.py")
    p = subprocess.run([py, worker, job, res], cwd=d, env=env, capture_output=True, text=True,
                       timeout=1800)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-3000:]
    with np.load(res) as z:
        out = {k: z[k] for k in z.files}
    out["stats"] = json.loads(str(out["stats"]))
    out["log"] = p.stdout
    return out


@test
def anuga_engine_liban_gpu_matches_cpu_anuga_end_to_end():
    py = os.environ.get(LIBAN_PY_ENV, "").strip()
    if not py:
        raise Skip("{} not set (a Python with LiBan + pyopencl)".format(LIBAN_PY_ENV))
    engines = _liban_engines(py)
    if not engines:
        raise Skip("{} has no LiBan back end (liban.backends)".format(py))
    with tempfile.TemporaryDirectory() as d:
        cpu = _run_worker(py, d, "anuga")
        print("    CPU ANUGA: {} triangles, {:.2f} min".format(cpu["stats"]["triangles"],
                                                             cpu["stats"]["runtime_min"]))
        for engine, prec, tol in engines:
            gpu = _run_worker(py, d, engine, {"LIBAN_OPENCL_PRECISION": prec})
            e = gpu["stats"]["engine"]
            print("    {} {} on {}: {:.2f} min".format(engine, prec, e.get("device"),
                                                       gpu["stats"]["runtime_min"]))
            assert e["used"] == engine and e["precision"] == prec, e
            ops = dict(map(tuple, e["operators"]))
            assert ops["Envelope"] == "device-envelope", ops
            assert "ANUGA engine: " + engine in gpu["log"]
            strict = tol < 1e-5         # fp64: the same numbers; fp32: a cell at a threshold
            for k in ("depth", "velocity", "wse", "arrival_hr"):   # (wet, 3 cm, 1 ft) may flip
                a, b = cpu[k], gpu[k]
                flips = int(np.count_nonzero(np.isnan(a) != np.isnan(b)))
                f = ~np.isnan(a) & ~np.isnan(b)
                dd = np.abs(a[f] - b[f])
                err, p99 = float(dd.max()), float(np.percentile(dd, 99))
                print("      {}: max |difference| {:.2e}, 99th percentile {:.2e}, {} of {} cells "
                      "wet in one run only".format(k, err, p99, flips, int(np.count_nonzero(f))))
                lim = {"velocity": 20 * tol, "arrival_hr": 0.02}.get(k, tol)
                if strict:
                    assert flips == 0 and err < lim, (prec, k, flips, err)
                else:
                    assert flips <= 0.005 * f.sum() + 2 and p99 < lim and \
                        (k in ("velocity", "arrival_hr") or err < 6 * lim), (prec, k, flips, err)
            vc = cpu["stats"]["volume_balance"]
            vg = gpu["stats"]["volume_balance"]
            for k in ("in_domain_m3", "boundary_net_inflow_m3"):
                if k in vc:
                    assert abs(vc[k] - vg[k]) <= 1e-3 * abs(vc["supplied_m3"]) + 1.0, \
                        (k, vc[k], vg[k])
        assert cpu["stats"]["engine"]["used"] == "anuga-cpu"
