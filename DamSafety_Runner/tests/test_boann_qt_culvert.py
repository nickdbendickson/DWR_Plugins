"""Boann 11.5.0: culvert links on the quadtree (engine_accq.py / engine_fvq.py, the uniform ACC's
and FV1's culvert link copied word for word into kernels_accq.metal / kernels_fvq.metal). Every
culvert patch and level cell is kept fine. Gates: a mesh of fine cells only runs a culvert deck to
the uniform engine's bits (the closed box, and the ACC flat channel with its water-level tail);
on the X1 valley (a road fill with a box culvert, 4 m cells, the default mesh with coarse cells
away from the fill) the culvert's flow is the uniform engine's, the flooded area within CSI 0.98
and the volume kept; a block map read back that makes the culvert's cells coarse is made fine
there rather than run."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import culvert_cases as cc
from nd_breach_runner.core.metalflood import engine_acc9 as e9
from nd_breach_runner.core.metalflood import engine_accq as eaq
from nd_breach_runner.core.metalflood import engine_fv as efv
from nd_breach_runner.core.metalflood import engine_fvq as efq
from nd_breach_runner.core.metalflood import qtmesh
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_boann_accq import _need_cpu_build


def _quiet(*_a, **_k):
    pass


def _res(par, ext):
    return os.path.join(os.path.dirname(par), "res", "run" + ext)


def _read(par, ext):
    with open(_res(par, ext), "rb") as f:
        return f.read()


def _fine_levels(par):
    z = np.loadtxt(os.path.join(os.path.dirname(par), "dem.asc"), skiprows=6, ndmin=2)
    return np.zeros(qtmesh.tiles_of(*z.shape), int)


def _pair(make, uniform, quad, levels=None):
    d = tempfile.mkdtemp(prefix="qtcv_")
    try:
        pu = make(os.path.join(d, "u"))
        su = uniform(pu, backend="cpu", log=_quiet)
        pq = make(os.path.join(d, "q"))
        kw = {} if levels is None else {"levels": levels(pq)}
        sq = quad(pq, backend="cpu", log=_quiet, **kw)
        out = {}
        for ext in (".max", ".maxVc", ".culvert"):
            out[ext] = (_read(pu, ext), _read(pq, ext))
        cu = np.loadtxt(_res(pu, ".culvert"), skiprows=1, ndmin=2)
        cq = np.loadtxt(_res(pq, ".culvert"), skiprows=1, ndmin=2)
        mu = np.loadtxt(_res(pu, ".max"), skiprows=6)
        mq = np.loadtxt(_res(pq, ".max"), skiprows=6)
        return su, sq, out, (cu, cq), (mu, mq)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _same_bits(out, what):
    for ext, (a, b) in out.items():
        if a != b:
            raise AssertionError("{}: {} differs from the uniform engine's".format(what, ext))


@test
def boann_qt_culvert_all_fine_is_the_uniform_engine_bit_for_bit():
    """G0 with culverts: the closed box (ACC and FV1) and the ACC flat channel (water-level tail),
    on a mesh of fine cells only, write the uniform engine's .max, .maxVc and .culvert."""
    _need_cpu_build()
    box = lambda f: cc.u2_box(f, dx=1.0, sim=1200.0)                       # noqa: E731
    chan = lambda f: cc.g1_channel(f, 1.0, sim=600.0, massint=10.0,        # noqa: E731
                                   extra=["theta 0.7"])
    for name, make, uni, quad in (("ACC box", box, e9.run_par, eaq.run_par),
                                  ("ACC channel", chan, e9.run_par, eaq.run_par),
                                  ("FV1 box", box, efv.run_par, efq.run_par)):
        su, sq, out, _c, _m = _pair(make, uni, quad, levels=_fine_levels)
        _same_bits(out, name)
        if su["steps"] != sq["steps"]:
            raise AssertionError("{}: steps {} vs {}".format(name, su["steps"], sq["steps"]))


def _x1(f):
    return cc.x1_valley(f, dx=4.0, sim=3.5 * 3600.0)


@test
def boann_qt_culvert_x1_valley_matches_the_uniform_engine():
    """X1 valley, 4 m cells, the default mesh (coarse cells away from the fill and the culvert):
    the culvert's flow series within 1 cm3/s rms of the uniform engine's (its cells are fine, so
    the pools it reads are the same), the flooded area (> 5 cm) within CSI 0.98, the volume kept
    (ACC float64 to 1e-6 m3; FV1 float32 to 1e-5 of the inflow)."""
    _need_cpu_build()
    for name, uni, quad in (("ACC", e9.run_par, eaq.run_par), ("FV1", efv.run_par, efq.run_par)):
        su, sq, _o, (cu, cq), (mu, mq) = _pair(_x1, uni, quad)
        sizes = sq["quadtree"]["cells_by_size"]
        if len(sizes) < 2:
            raise AssertionError("{}: the mesh has one level: {}".format(name, sizes))
        n = min(len(cu), len(cq))
        rms = float(np.sqrt(np.mean((cu[:n, 1] - cq[:n, 1]) ** 2)))
        if rms > 0.01 or cq[:, 1].max() < 5.0:
            raise AssertionError("{}: culvert Q rms {} (peak {})".format(name, rms,
                                                                        cq[:, 1].max()))
        wu, wq = mu > 0.05, mq > 0.05
        csi = float((wu & wq).sum()) / float((wu | wq).sum())
        if csi < 0.98:
            raise AssertionError("{}: CSI {}".format(name, csi))
        tol = 1e-6 if name == "ACC" else 1e-5 * sq["injected_m3"]
        if abs(sq["mass_error_m3"]) > tol:
            raise AssertionError("{}: volume error {}".format(name, sq["mass_error_m3"]))
        if not sq.get("culverts"):
            raise AssertionError("{}: no culvert summary in the stats".format(name))


@test
def boann_qt_culvert_cells_are_kept_fine_on_a_coarse_block_map():
    """A block map read back (or a test's levels) that puts the culvert's cells in coarse cells is
    made fine there, then the 2:1 rule; the run goes on and its culvert passes water."""
    _need_cpu_build()
    for quad in (eaq.run_par, efq.run_par):
        d = tempfile.mkdtemp(prefix="qtcv_")
        try:
            par = cc.x1_valley(d, dx=4.0, sim=3.05 * 3600.0)
            lv = np.full(qtmesh.tiles_of(50, 150), 2, int)
            s = quad(par, backend="cpu", log=_quiet, levels=lv)
            if 1 not in s["quadtree"]["cells_by_size"]:
                raise AssertionError("no fine cells: {}".format(s["quadtree"]))
            c = np.loadtxt(_res(par, ".culvert"), skiprows=1, ndmin=2)
            if not c[:, 1].max() > 0.0:
                raise AssertionError("the culvert passed no water")
        finally:
            shutil.rmtree(d, ignore_errors=True)


def qt_culvert_gpu_vs_cpu(backend):
    """The X1 valley (4 m) with its culvert on both quadtree engines, backend against the CPU build
    (ACC: the float64 build): the culvert's peak flow within 2 %, peak depth within 2 cm where
    either is wet. test_boann_opencl.py runs it on OpenCL, the Metal workflow on the Mac."""
    out = {}
    for name, quad in (("accq", eaq.run_par), ("fvq", efq.run_par)):
        res = {}
        for bk in ("cpu", backend):
            d = tempfile.mkdtemp(prefix="qtcvg_")
            try:
                par = _x1(d)
                s = quad(par, backend=bk, log=_quiet)
                if s["backend"] != bk:
                    raise AssertionError("{} ran on {}".format(name, s["backend"]))
                c = np.loadtxt(_res(par, ".culvert"), skiprows=1, ndmin=2)
                res[bk] = (float(c[:, 1].max()), np.loadtxt(_res(par, ".max"), skiprows=6))
            finally:
                shutil.rmtree(d, ignore_errors=True)
        (qa, ma), (qb, mb) = res["cpu"], res[backend]
        m = (ma != -9999.0) & (mb != -9999.0) & ((ma > 0.01) | (mb > 0.01))
        dh = float(np.abs(ma - mb)[m].max()) if m.any() else 0.0
        if abs(qa - qb) > 0.02 * max(qa, 1.0) or dh > 0.02:
            raise AssertionError("{} on {}: culvert peak {} vs {}, depth {}".format(
                name, backend, qb, qa, dh))
        out[name] = {"culvert_peak": (qa, qb), "max": dh}
    return out


@test
def boann_qt_culvert_metal_matches_cpu_build():
    """Culverts on both quadtree engines on the Apple GPU (qt_culvert_gpu_vs_cpu)."""
    from nd_breach_runner.core.metalflood import backends as mfb
    from nd_breach_runner.tests.registry import Skip
    ok, why = mfb.metal_available()
    if not ok:
        raise Skip("no Metal GPU here ({})".format(why))
    _need_cpu_build()
    print("  quadtree culverts Metal vs CPU: {}".format(qt_culvert_gpu_vs_cpu("metal")))


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import TESTS, Skip as _Skip
    for fn in TESTS:
        if fn.__module__ == "__main__" or fn.__module__.endswith("test_boann_qt_culvert"):
            try:
                fn()
                print("ok  ", fn.__name__, flush=True)
            except _Skip as e:
                print("skip", fn.__name__, e, flush=True)
