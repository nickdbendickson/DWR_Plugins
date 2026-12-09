"""Boann face structures (DamSafety_Core/boann/hydro/structure.py + the structure faces in
kernels_acc9.metal, kernels_fv.metal and kernels_nit.metal, and the pump branch of the culvert
link; solver-additions research item 2, 2026-12-08):

the float64 reference laws (weir, Villemonte drowning, free / submerged gate, pump curve) give the
textbook values; a weir across a 2 m channel holds the upstream energy level the weir law gives
for the inflow, free and drowned, on ACC, NIT and FV1; a submerged gate does the same; a closed
gate passes nothing; a pump drains its pond to the off level and stops, mass exact; a road that
names a culvert reports one crossing whose total is the inflow; a lake below a crest stays at
rest; the engines that do not run structures refuse the file."""
import glob
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import engine_acc9 as e9
from nd_breach_runner.core.metalflood import engine_accq as eaq
from nd_breach_runner.core.metalflood import engine_fv as ef
from nd_breach_runner.core.metalflood import engine_fvq as efq
from nd_breach_runner.core.metalflood import engine_nit as en
from nd_breach_runner.core.metalflood import engine_subfv as es
from nd_breach_runner.core.metalflood import structure as stc
from nd_breach_runner.core.metalflood.cases import read_asc
from nd_breach_runner.core.metalflood.culvert_cases import _asc
from nd_breach_runner.tests.registry import test

G = 9.80665


def _quiet(*_a, **_k):
    pass


RUN = {"acc": lambda p: e9.run_par(p, backend="cpu", log=_quiet),
       "fv1": lambda p: ef.run_par(p, backend="cpu", log=_quiet),
       "nit": lambda p: en.run_par(p, backend="cpu", log=_quiet)}


def _channel(d, structs, q, z, dx=2.0, W=6.0, east="FREE", sim=1500.0, h0=None, extra=(),
             files=None):
    """A channel W wide, inflow q m2/s on the west edge, `east` on the east edge."""
    ny, nx = z.shape
    _asc(os.path.join(d, "dem.asc"), z, dx)
    _asc(os.path.join(d, "start.asc"), np.zeros_like(z) if h0 is None else h0, dx)
    bci = ["P {:g} {:g} QVAR inflow".format(0.5 * dx, W - (j + 0.5) * dx)
           for j in range(ny)] if q else []
    bci.append("E 0 {:g} {}".format(W, east))
    with open(os.path.join(d, "run.bci"), "w") as f:
        f.write("\n".join(bci) + "\n")
    with open(os.path.join(d, "run.bdy"), "w") as f:
        f.write("w\ninflow\n2 seconds\n{0:g} 0\n{0:g} 99999\n".format(q))
    for name, text in (files or {}).items():
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
    with open(os.path.join(d, "st.geojson"), "w") as f:
        json.dump({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": p,
             "geometry": {"type": "LineString", "coordinates": c}} for p, c in structs]}, f)
    lines = ["DEMfile dem.asc", "startfile start.asc", "bcifile run.bci", "bdyfile run.bdy",
             "sim_time {:g}".format(sim), "saveint {:g}".format(sim), "massint 60",
             "fpfric 0.03", "dirroot res", "resroot run"]
    if structs:
        lines.append("structurefile st.geojson")
    lines += list(extra)
    path = os.path.join(d, "run.par")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    return path


def _eta(d, z):
    return read_asc(sorted(glob.glob(os.path.join(d, "res", "run-*.wd")))[-1]) + z


def _xc(nx, dx=2.0):
    return (np.arange(nx) + 0.5) * dx


@test
def boann_structure_reference_laws():
    """The float64 laws: free weir C H^1.5; Villemonte 1 at no tailwater, 0 at Hd = H and on its
    line past 0.95; a free gate below the sill weir follows the vena-contracta form; a submerged
    gate Cs a sqrt(2 g dH); the pump curve interpolates and holds its ends."""
    assert abs(stc.weir_q(1.0, 0.0) - stc.C_WEIR) < 1e-12
    assert abs(stc.villemonte(0.0, 1.5) - 1.0) < 1e-12
    assert stc.villemonte(1.0, 1.5) == 0.0
    f95 = stc.villemonte(0.95, 1.5)
    assert abs(stc.villemonte(0.975, 1.5) - 0.5 * f95) < 1e-9
    assert abs(stc.weir_q(1.0, 0.5) - stc.C_WEIR * (1 - 0.5 ** 1.5) ** 0.385) < 1e-12
    a, H = 0.3, 1.0
    free = 0.61 * a * np.sqrt(2 * G * H) / np.sqrt(1 + 0.61 * a / H)
    assert abs(stc.gate_q(H, -1.0, a) - free) < 1e-9
    sub = 0.61 * a * np.sqrt(2 * G * (H - 0.8))
    assert abs(stc.gate_q(H, 0.8, a) - sub) < 1e-9
    assert stc.gate_q(H, -1.0, 0.0) == 0.0
    assert abs(stc.gate_q(0.2, -1.0, a) - stc.weir_q(0.2, 0.0)) < 1e-12   # lip clear
    curve = np.array([[0.0, 0.6], [2.0, 0.4], [4.0, 0.0]])
    assert abs(stc.pump_q(curve, 1.0) - 0.5) < 1e-12
    assert stc.pump_q(curve, -1.0) == 0.6 and stc.pump_q(curve, 9.0) == 0.0


def _weir_case(engine, q, zdn):
    """Upstream energy level over a 1 m weir crest and the weir law's flow at it."""
    d = tempfile.mkdtemp(prefix="stw_")
    try:
        dx, W, L = 2.0, 6.0 if engine != "nit" else 8.0, 160.0
        ny, nx = int(W / dx), int(L / dx)
        xc = _xc(nx)
        z = np.zeros((ny, nx))
        z[:, xc > 82] = zdn
        extra = ("subgrid 2",) if engine == "nit" else ()
        par = _channel(d, [({"type": "weir", "name": "w1", "crest_z": 1.0},
                            [[81.0, -5.0], [81.0, W + 5.0]])], q, z, W=W, extra=extra)
        s = RUN[engine](par)
        e = _eta(d, z)
        up = e[:, (xc > 40) & (xc < 70)].mean()
        dn = e[:, (xc > 90) & (xc < 110)].mean()
        E = up + (q / up) ** 2 / (2 * G)
        return stc.weir_q(E - 1.0, dn - 1.0), s
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_structure_weir_matches_law():
    """Steady flow over a weir across the channel: the law at the modelled upstream energy level
    gives back the inflow, free (2 m drop behind it) and drowned (tailwater 0.9 H), on ACC and NIT
    within 2 % and FV1 within 3 %; mass exact on ACC and NIT."""
    for engine, tol in (("acc", 0.02), ("nit", 0.02), ("fv1", 0.03)):
        for q, zdn in ((1.0, -2.0), (1.0, 0.0)):
            law, s = _weir_case(engine, q, zdn)
            assert abs(law - q) < tol * q, (engine, q, zdn, law)
            if engine != "fv1":
                assert abs(s["mass_error_m3"]) < 1e-6, (engine, s["mass_error_m3"])
            st = s["structures"][0]
            assert st["name"] == "w1" and st["faces"] >= 1 and abs(st["share"] - 1.0) < 1e-9


@test
def boann_structure_gate_submerged_and_closed():
    """A submerged gate (sill 0, opening 0.3 m, tailwater held at 1.2 m) passes the submerged
    gate law at the modelled levels; a closed gate passes nothing."""
    for engine in ("acc", "nit", "fv1"):
        d = tempfile.mkdtemp(prefix="stg_")
        try:
            # W 10 m: NIT at subgrid 2 sloshes in a still 1.6 m pool 8 m wide even with no
            # structure (main 13.3.0 does the same), so the pool is held on 3 coarse rows
            dx, W, L, q, a = 2.0, 10.0, 160.0, 0.5, 0.3
            ny, nx = int(W / dx), int(L / dx)
            xc = _xc(nx)
            z = np.zeros((ny, nx))
            extra = ("subgrid 2",) if engine == "nit" else ()
            par = _channel(d, [({"type": "gate", "name": "g1", "sill": 0.0, "opening": a},
                                [[81.0, -5.0], [81.0, W + 5.0]])], q, z, W=W,
                           east="HFIX 1.2", extra=extra, sim=2400.0)
            RUN[engine](par)
            e = _eta(d, z)
            up = e[:, (xc > 40) & (xc < 70)].mean()
            dn = e[:, (xc > 84) & (xc < 96)].mean()
            E = up + (q / up) ** 2 / (2 * G)
            law = stc.gate_q(E, dn, a)
            assert abs(law - q) < 0.03 * q, (engine, up, dn, law)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        d = tempfile.mkdtemp(prefix="stc_")
        try:
            dx, W, L = 2.0, 8.0, 120.0
            ny, nx = int(W / dx), int(L / dx)
            xc = _xc(nx)
            z = np.zeros((ny, nx))
            extra = ("subgrid 2",) if engine == "nit" else ()
            par = _channel(d, [({"type": "gate", "name": "g1", "sill": 0.0, "opening": 0.0},
                                [[61.0, -5.0], [61.0, W + 5.0]])], 0.2, z, W=W, extra=extra,
                           sim=900.0)
            RUN[engine](par)
            h = read_asc(sorted(glob.glob(os.path.join(d, "res", "run-*.wd")))[-1])
            assert h[:, xc > 64].sum() < 1e-6, (engine, h[:, xc > 64].sum())
            assert h[:, xc < 58].mean() > 0.5
        finally:
            shutil.rmtree(d, ignore_errors=True)


@test
def boann_structure_pump_stops_at_off_level():
    """A pond walled off by a closed gate, a pump from it into the empty channel: it runs from the
    on level, stops near the off level (within a cell's draw), and the run's mass is exact
    (ACC, NIT; FV1 within 0.5 m3)."""
    for engine in ("acc", "nit", "fv1"):
        d = tempfile.mkdtemp(prefix="stp_")
        try:
            dx, W, L = 2.0, 8.0, 200.0
            ny, nx = int(W / dx), int(L / dx)
            xc = _xc(nx)
            z = np.zeros((ny, nx))
            h0 = np.zeros((ny, nx))
            h0[:, xc < 60] = 1.0
            extra = ("subgrid 2",) if engine == "nit" else ()
            par = _channel(d, [({"type": "gate", "name": "wall", "sill": 0.0, "opening": 0.0},
                                [[61.0, -5.0], [61.0, W + 5.0]]),
                               ({"type": "pump", "name": "p1", "on": 0.8, "off": 0.3,
                                 "curve": [[0, 0.6], [2, 0.4], [4, 0.0]]},
                                [[31.0, 3.0], [151.0, 3.0]])],
                           0.0, z, W=W, h0=h0, extra=extra, sim=3600.0)
            s = RUN[engine](par)
            pond = read_asc(sorted(glob.glob(os.path.join(d, "res", "run-*.wd")))[-1])[:, xc < 60]
            assert 0.2 < pond.mean() < 0.4, (engine, pond.mean())
            tol = 0.5 if engine == "fv1" else 1e-6
            assert abs(s["mass_error_m3"]) < tol, (engine, s["mass_error_m3"])
            pk = [c for c in s["culverts"] if c["name"] == "p1"][0]
            assert pk["pump"] is True and abs(pk["peak_q_m3s"] - 0.6) < 0.05, (engine, pk)
        finally:
            shutil.rmtree(d, ignore_errors=True)


@test
def boann_structure_road_culvert_crossing():
    """A road fill with a culvert under it: the road names the culvert, the run writes a crossing
    column, and culvert + overtopping carry the inflow once the pond is full."""
    for engine in ("acc", "nit"):
        d = tempfile.mkdtemp(prefix="str_")
        try:
            dx, W, L, q = 2.0, 8.0, 200.0, 1.0
            ny, nx = int(W / dx), int(L / dx)
            xc = _xc(nx)
            z = np.zeros((ny, nx))
            z[:, (xc > 96) & (xc < 106)] = 2.0
            cv = "c1 90 4 112 4 shape=box span=1.5 rise=1.0 inv_up=0 inv_dn=0 barrels=1\n"
            extra = ("culvertfile c.culvert",) + (("subgrid 2",) if engine == "nit" else ())
            par = _channel(d, [({"type": "road", "name": "rd", "crest_z": 2.0, "culvert": "c1"},
                                [[101.0, -5.0], [101.0, W + 5.0]])], q, z, W=W, extra=extra,
                           files={"c.culvert": cv}, sim=3600.0)
            s = RUN[engine](par)
            rows = open(os.path.join(d, "res", "run.structure")).read().split("\n")
            head = rows[0].split()
            assert head[-1] == "rd_crossing_Q", head
            last = [float(v) for v in rows[-2].split()]
            assert abs(last[-1] - q * W) < 0.05 * q * W, (engine, last)
            assert last[head.index("rd_Q")] > 0.1, (engine, last)       # the road overtops
            assert s["structures"][0]["culvert"] == "c1"
        finally:
            shutil.rmtree(d, ignore_errors=True)


@test
def boann_structure_lake_at_rest():
    """Still water over a weir crest stays still (no flux between equal levels), and water below
    the crest stays behind it."""
    for engine in ("acc", "nit", "fv1"):
        d = tempfile.mkdtemp(prefix="str_")
        try:
            dx, W, L = 2.0, 8.0, 80.0
            ny, nx = int(W / dx), int(L / dx)
            xc = _xc(nx)
            z = np.zeros((ny, nx))
            h0 = np.full((ny, nx), 1.5)
            extra = ("subgrid 2",) if engine == "nit" else ()
            par = _channel(d, [({"type": "weir", "name": "w", "crest_z": 1.0},
                                [[41.0, -5.0], [41.0, W + 5.0]])], 0.0, z, W=W, h0=h0,
                           east="", extra=extra, sim=300.0)
            with open(os.path.join(d, "run.bci"), "w") as f:
                f.write("\n")
            RUN[engine](par)
            e = _eta(d, z)
            assert np.abs(e - 1.5).max() < 1e-5, (engine, np.abs(e - 1.5).max())
            h0 = np.zeros((ny, nx))
            h0[:, xc < 40] = 0.8
            _asc(os.path.join(d, "start.asc"), h0, dx)
            shutil.rmtree(os.path.join(d, "res"), ignore_errors=True)
            RUN[engine](par)
            h = read_asc(sorted(glob.glob(os.path.join(d, "res", "run-*.wd")))[-1])
            assert h[:, xc > 42].sum() < 1e-9, (engine, h[:, xc > 42].sum())
        finally:
            shutil.rmtree(d, ignore_errors=True)


@test
def boann_structure_reader_errors_and_refusals():
    """Bad files say what is wrong; a road naming a missing culvert stops; the engines that do not
    run structures (FV2, DG2, sub-grid FV, quadtree FV1 and ACC) refuse the file."""
    d = tempfile.mkdtemp(prefix="stx_")
    try:
        bad = [({"type": "sluice", "name": "x"}, [[0, 0], [1, 0]]),
               ({"type": "gate", "name": "x"}, [[0, 0], [1, 0]]),
               ({"type": "pump", "name": "x", "on": 1.0, "off": 2.0, "q": 1}, [[0, 0], [1, 0]]),
               ({"type": "pump", "name": "x", "on": 1.0, "curve": [[1, 1], [0, 1]]},
                [[0, 0], [1, 0]])]
        for props, coords in bad:
            path = os.path.join(d, "bad.geojson")
            with open(path, "w") as f:
                json.dump({"type": "FeatureCollection", "features": [
                    {"type": "Feature", "properties": props,
                     "geometry": {"type": "LineString", "coordinates": coords}}]}, f)
            try:
                stc.read_structures(path)
                raise AssertionError("read {}".format(props))
            except stc.StructureError:
                pass
        ny, nx = 4, 40
        z = np.zeros((ny, nx))
        par = _channel(d, [({"type": "road", "name": "rd", "crest_z": 1.0, "culvert": "nope"},
                            [[41.0, -5.0], [41.0, 13.0]])], 0.5, z, W=8.0, sim=60.0)
        try:
            e9.run_par(par, backend="cpu", log=_quiet)
            raise AssertionError("ran a road naming a missing culvert")
        except Exception as e:  # noqa: BLE001
            assert "culvert" in str(e), str(e)
        par = _channel(d, [({"type": "weir", "name": "w", "crest_z": 1.0},
                            [[41.0, -5.0], [41.0, 13.0]])], 0.5, z, W=8.0, sim=60.0)
        for name, run in (("FV2", lambda p: ef.run_par(p, backend="cpu", log=_quiet, order=2)),
                          ("DG2", lambda p: ef.run_par(p, backend="cpu", log=_quiet, order=3)),
                          ("sub-grid FV", lambda p: es.run_par(p, backend="cpu", log=_quiet)),
                          ("fvq", lambda p: efq.run_par(p, backend="cpu", log=_quiet)),
                          ("accq", lambda p: eaq.run_par(p, backend="cpu", log=_quiet))):
            try:
                run(par)
                raise AssertionError("{} ran a structure deck".format(name))
            except Exception as e:  # noqa: BLE001 - EngineError from each engine's own module
                assert "structurefile" in str(e), (name, str(e))
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import TESTS
    for fn in TESTS:
        if fn.__module__ == "__main__" or fn.__module__.endswith("test_boann_structure"):
            fn()
            print("ok", fn.__name__)
