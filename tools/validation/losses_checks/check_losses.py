#!/usr/bin/env python3
"""Boann losses against worked textbook numbers and an independent 1-D overland-flow code.

    python3 tools/validation/losses_checks/check_losses.py [--out DIR]

Runs the CPU builds of ACC, FV1 and NIT and prints a table (also DIR/report.md):

1. NEH 630 Ch. 10: 5 in of rain on CN 80 gives 2.89 in of runoff (the handbook's own example
   numbers: S = 2.5 in, Ia = 0.5 in, Q = 4.5^2 / 7.0). Closed flat box, 127 mm over 6 h.
2. Chow, Maidment and Mays (1988) Example 4.4.1: silty clay (Rawls et al. 1983: Ks 0.05 cm/h,
   psi 29.22 cm, effective porosity 0.423), 25 % effective saturation, ponds after 0.49 h under
   1 cm/h and after 0.052 h (3.1 min) under 3 cm/h. Boann's ponding time is the first mass row
   with water on the grid (mass rows every 15 s; lossint 15 s).
3. A 200 m plane (slope 1 %, n 0.05), 36 mm/h for 1 h on CN 85, water leaving at the foot:
   Boann's outflow against an independent 1-D kinematic-wave solution of the same excess
   (written here, first-order upwind on 1 m cells; it shares only the curve-number formula).
4. Run-on: the same plane, the upper half paved (Ks 0), the lower half loam (Green-Ampt Ks 3.4
   mm/h, psi 88.9 mm, dtheta 0.3) with `runon`: the paving's runoff soaks into the loam as it
   flows down. Against the 1-D kinematic code with Green-Ampt taking min(capacity, rain + water
   standing) every step on each cell.
5. Return flow (13.1.0): the CN 85 plane with return_frac 0.5 and return_k_h 1: half of what soaks
   in comes back through a linear store. The 1-D code keeps its own store per 1 m cell and lets
   S (1 - exp(-dt / K)) back every 0.2 s step (Boann: every 60 s loss interval).

The 1-D code is an independent check of the coupling (excess, run-on, routing), not of the loss
formulas, which come from the same papers on both sides.
"""
import argparse
import math
import os
import shutil
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, REPO)

from nd_breach_runner.core.metalflood import engine as mfe  # noqa: E402
from nd_breach_runner.core.metalflood import engine_fv, engine_nit, losses  # noqa: E402
from nd_breach_runner.tests.test_boann_rain import _deck  # noqa: E402

ENGINES = (("ACC", mfe.run_par, ()), ("FV1", engine_fv.run_par, ()),
           ("NIT r2", engine_nit.run_par, ("subgrid 2",)))


def _mass(folder):
    rows = []
    with open(os.path.join(folder, "results", "run.mass")) as f:
        next(f)
        for ln in f:
            p = ln.split()
            if p:
                rows.append([float(v) for v in p])
    return np.array(rows)


def neh630():
    out = []
    z = np.full((6, 8), 50.0)
    want = 2.89
    for name, run, ex in ENGINES:
        d = tempfile.mkdtemp()
        try:
            st = run(_deck(d, z, rain=((127.0 / 6.0, 0.0), (127.0 / 6.0, 5.9999), (0.0, 6.0),
                                       (0.0, 7.0)), sim=7 * 3600,
                           extra=ex + ("losses scs", "cn 80")), backend="cpu")
            q_in = st["final_volume_m3"] / (z.size * 100.0) / 0.0254
            out.append(("NEH 630 Ch.10, P 5 in, CN 80: runoff (in)", name, want, q_in,
                        abs(q_in - want) <= 0.005 + 1e-9))
        finally:
            shutil.rmtree(d, True)
    return out


def chow_441():
    out = []
    z = np.full((6, 8), 50.0)
    ks_mmh, psi_mm, dth = 0.5, 292.2, 0.423 * (1 - 0.25)
    for i_cm, tp_book in ((1.0, 0.49), (3.0, 0.052)):
        i = i_cm * 10.0
        sim = 1800 if i_cm == 3.0 else 3600
        for name, run, ex in ENGINES:
            d = tempfile.mkdtemp()
            try:
                p = _deck(d, z, rain=((i, 0.0), (i, 2.0)), sim=sim,
                          extra=ex + ("losses greenampt", "ga_ks {}".format(ks_mmh),
                                      "ga_psi {}".format(psi_mm), "ga_dtheta {:.6f}".format(dth),
                                      "lossint 15"))
                s = open(p).read().replace("massint 60", "massint 15")
                open(p, "w").write(s)
                run(p, backend="cpu")
                m = _mass(d)
                wet = m[m[:, 5] > 1e-9 * z.size * 100.0]
                tp = (wet[0, 0] - 15.0) / 3600.0 if len(wet) else float("nan")
                out.append(("Chow Ex. 4.4.1, silty clay, i {:g} cm/h: ponding time (h)".format(
                    i_cm), name, tp_book, tp, abs(tp - tp_book) <= max(0.01, 15.0 / 3600.0)))
            finally:
                shutil.rmtree(d, True)
    return out


def kinematic_1d(L, dx, S, n, rain, sim, soil=None, dt=0.2, out_every=60.0, at=None):
    """Independent 1-D kinematic wave on a plane, foot at x = L, q = sqrt(S)/n h^(5/3).
    rain(t) m/s; soil(t, dt, h, supply) -> depth infiltrated per cell this step (<= supply + h).
    Returns times, outflow (m3/s per m width) at the foot, or across x = at."""
    nx = int(round(L / dx))
    h = np.zeros(nx)
    a = math.sqrt(S) / n
    t, ts, qs = 0.0, [], []
    next_out = 0.0
    k = nx - 1 if at is None else int(round(at / dx)) - 1
    while t < sim - 1e-9:
        if t >= next_out - 1e-9:
            ts.append(t)
            qs.append(a * h[k] ** (5.0 / 3.0))
            next_out += out_every
        r = rain(t + 0.5 * dt) * dt
        q = a * h ** (5.0 / 3.0)
        flux_in = np.concatenate([[0.0], q[:-1]])
        h = h + (flux_in - q) * dt / dx
        if soil is None:
            h = h + r
        else:
            took = soil(t, dt, h, r)
            h = h + r - took
        h = np.maximum(h, 0.0)
        t += dt
    return np.array(ts), np.array(qs)


def scs_soil(cn):
    S = (1000.0 / cn - 10.0) * 0.0254
    Ia = 0.2 * S
    state = {"P": 0.0}

    def soil(t, dt, h, r):
        P0, P1 = state["P"], state["P"] + r
        q = lambda P: (P - Ia) ** 2 / (P - Ia + S) if P > Ia else 0.0  # noqa: E731
        state["P"] = P1
        return np.full(h.shape, r - (q(P1) - q(P0)))
    return soil


def with_return(soil, B, K):
    """soil plus a linear store: the share B of what soaks in comes back as S (1 - exp(-dt/K))."""
    store = {"S": None}

    def f(t, dt, h, r):
        took = soil(t, dt, h, r)
        S = np.zeros(h.shape) if store["S"] is None else store["S"]
        S = S + B * took
        back = S * (1.0 - math.exp(-dt / K))
        store["S"] = S - back
        return took - back
    return f


def ga_soil(K, Sd, mask):
    F = np.zeros(mask.shape)

    def soil(t, dt, h, r):
        cap = np.where(F > 0.0, K * (1.0 + Sd / np.maximum(F, 1e-12)), np.inf) * dt
        took = np.where(mask, np.minimum(cap, h + r), 0.0)
        F[:] += took
        return took
    return soil


def plane_case(label, extra, soil_1d, dz_mask=None):
    L, dx, S, n = 200.0, 10.0, 0.01, 0.05
    nx, ny = int(L / dx), 4
    z = 100.0 + S * dx * (nx - 1 - np.arange(nx))[None, :] * np.ones((ny, 1))
    i = 36.0 / 3.6e6
    sim = 3 * 3600
    tref, qref = kinematic_1d(L, 1.0, S, n, lambda t: i if t < 3600.0 else 0.0, sim,
                              soil_1d(int(L / 1.0)), out_every=60.0)
    vref = float(np.sum(0.5 * (qref[1:] + qref[:-1]) * np.diff(tref)))
    # the gauge: across the last cell's west face (x = L - dx)
    _t, qg = kinematic_1d(L, 1.0, S, n, lambda t: i if t < 3600.0 else 0.0, sim,
                          soil_1d(int(L / 1.0)), out_every=60.0, at=L - dx)
    out = []
    for name, run, ex in ENGINES:
        d = tempfile.mkdtemp()
        try:
            p = _deck(d, z, free="E", rain=((36.0, 0.0), (36.0, 0.9999), (0.0, 1.0), (0.0, 4.0)),
                      sim=sim, extra=ex + extra)
            if dz_mask is not None:
                dz_mask(d, z)
            with open(os.path.join(d, "foot.gauge"), "w") as f:
                f.write("1\n{} {} E {}\n".format(L - 0.5 * dx, ny * dx - 0.1, ny * dx))
            with open(p, "a") as f:
                f.write("gaugefile foot.gauge\n")
            st = run(p, backend="cpu")
            vout = st["outflow_m3"] / (ny * dx)
            g = np.loadtxt(os.path.join(d, "results", "run.discharge"), skiprows=1, ndmin=2)
            qpk = float(np.max(g[:, 1])) / (ny * dx)
            out.append(("{}: outflow volume (m3 per m)".format(label), name, vref, vout,
                        abs(vout - vref) <= 0.05 * vref))
            out.append(("{}: peak flow 10 m above the foot (m3/s per m)".format(label), name,
                        float(qg.max()), qpk, abs(qpk - qg.max()) <= 0.10 * qg.max()))
        finally:
            shutil.rmtree(d, True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "boann_losses_check"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    rows = neh630() + chow_441()
    rows += plane_case("Plane, no losses (routing only)", (), lambda n: None)
    rows += plane_case("Plane, CN 85", ("losses scs", "cn 85"), lambda n: scs_soil(85.0))

    def half(d, z):
        ks = np.where(np.arange(z.shape[1])[None, :] < z.shape[1] // 2, 0.0, 3.4) * \
            np.ones((z.shape[0], 1))
        with open(os.path.join(d, "ks.asc"), "w") as f:
            f.write("ncols {}\nnrows {}\nxllcorner 0\nyllcorner 0\ncellsize 10\n"
                    "NODATA_value -9999\n".format(z.shape[1], z.shape[0]))
            np.savetxt(f, ks, fmt="%.3f")

    rows += plane_case("Plane, paved upper half, loam lower half, run-on",
                       ("losses greenampt", "ga_ksfile ks.asc", "ga_psi 88.9", "ga_dtheta 0.3",
                        "runon"),
                       lambda n: ga_soil(3.4 / 3.6e6, 0.0889 * 0.3,
                                         np.arange(n) >= n // 2), dz_mask=half)
    rows += plane_case("Plane, CN 85, return flow 0.5 / 1 h",
                       ("losses scs", "cn 85", "return_frac 0.5", "return_k_h 1"),
                       lambda n: with_return(scs_soil(85.0), 0.5, 3600.0))
    lines = ["| Check | Engine | Reference | Boann | Within tolerance |", "|---|---|---|---|---|"]
    for what, eng, ref, got, ok in rows:
        lines.append("| {} | {} | {:.4g} | {:.4g} | {} |".format(what, eng, ref, got,
                                                               "yes" if ok else "NO"))
    text = "\n".join(lines)
    print(text)
    with open(os.path.join(a.out, "report.md"), "w") as f:
        f.write(text + "\n")
    # the losses pass when the textbook rows pass on every engine and the plane rows pass on FV1
    # (ACC and NIT route a thin sheet differently from a kinematic wave with or without losses:
    # see the "no losses" rows and README.md)
    need = [r for r in rows if not r[0].startswith("Plane") or r[1] == "FV1"]
    return 0 if all(r[4] for r in need) else 1


if __name__ == "__main__":
    sys.exit(main())
