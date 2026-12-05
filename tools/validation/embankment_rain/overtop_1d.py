#!/usr/bin/env python3
"""Steady overtopping of a road fill in 1-D: a solver's discharge against steady 1-D theory.

The companion of the 2-D embankment rain test's case C: how much water a solver carries over a
flat road crest at a given head, where the answer is known. Bed along x: a reservoir (z 0,
0-200 m), the upstream face at 1:4 up to the crest (z 2 m), a flat 40 m crest, the downstream face
at 1:4 down to z 0, and a 100 m tail basin closed at the east edge. The west edge holds the water
level at 2 m + HEAD (HFIX); the reservoir starts full to it, the rest dry. Four rows wide, walls
north and south.

Measured: the steady crest discharge q (m2/s) is the rate the tail basin's stored volume grows
between the last two of eight snapshots, read from 7-decimal depth rasters. Boann's edge-flow
totals count in 1e-4 m3/s units per step, too coarse for a thin sheet on a fine grid, so they are
not used. The tail stays well below the crest, so the crest's downstream brink stays a free
overfall.

Reference: steady 1-D energy balance, dE/dx = -Sf with Manning Sf = n^2 q^2 / h^(10/3), integrated
upstream from critical depth at the brink on the subcritical branch, solved for the q that gives
the run's own reservoir level at x = 100 m. Frictionless (n 0) this is q = sqrt(g) (2E/3)^1.5.

usage: overtop_1d.py OUTDIR --solver fv1 [--hydro PATH/TO/boann/hydro] [--label L]
                     [--dx 5] [--n 0.05] [--head 0.02] [--sim 14400]   -> one JSON line
       overtop_1d.py --reference N HEAD                                 -> q for a level
"""
import argparse
import glob
import json
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
G = 9.81
ZC, SL, LC, LR, LT = 2.0, 4.0, 40.0, 200.0, 100.0   # crest height, face 1:SL, crest, reservoir, tail
XF1 = LR + ZC * SL           # crest start
XB = XF1 + LC                # brink
XF2 = XB + ZC * SL           # toe of the downstream face
LTOT = XF2 + LT
XM = 100.0                   # where the reservoir level is read
NSNAP = 8


def bed(x):
    x = np.asarray(x, float)
    return np.clip(np.minimum((x - LR) / SL, (XF2 - x) / SL), 0.0, ZC)


def _h_sub(q, es):
    """Subcritical depth with specific energy es (critical depth if es is below the minimum)."""
    hc = (q * q / G) ** (1 / 3)
    if es <= 1.5 * hc:
        return hc
    lo, hi = hc, es
    for _ in range(56):
        mid = 0.5 * (lo + hi)
        if mid + q * q / (2 * G * mid * mid) > es:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def level_for_q(q, n):
    """Reservoir level at XM for unit discharge q (trapezoidal steps of dE/dx = -Sf)."""
    hc = (q * q / G) ** (1 / 3)
    x, h, e = XB, hc, ZC + 1.5 * hc
    while x > XM + 1e-9:
        step = min(0.5 if x <= LR else 0.02, x - XM)
        sf0 = n * n * q * q / h ** (10 / 3)
        hp = _h_sub(q, e + sf0 * step - float(bed(x - step)))
        e += 0.5 * (sf0 + n * n * q * q / hp ** (10 / 3)) * step
        x -= step
        h = _h_sub(q, e - float(bed(x)))
    return float(h + bed(XM))


def q_for_level(eta, n):
    """Steady unit discharge (m2/s) for a reservoir level eta at XM."""
    if n == 0:
        e, q = eta - ZC, 0.0
        for _ in range(50):
            q = np.sqrt(G) * (2 * e / 3) ** 1.5
            e = eta - ZC + (q / (eta - float(bed(XM)))) ** 2 / (2 * G)
        return float(q)
    lo, hi = 1e-7, np.sqrt(G) * (2 * (eta - ZC) / 3) ** 1.5 * 1.2
    for _ in range(45):
        mid = 0.5 * (lo + hi)
        if level_for_q(mid, n) > eta:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def build(out, dx, n, head, sim):
    nx, ny = int(round(LTOT / dx)), 4
    x = (np.arange(nx) + 0.5) * dx
    eta0 = ZC + head
    os.makedirs(out, exist_ok=True)
    hdr = "ncols {}\nnrows {}\nxllcorner 0\nyllcorner 0\ncellsize {}\nNODATA_value -9999\n".format(
        nx, ny, dx)
    for name, row in (("dem.asc", bed(x)),
                      ("start.wd", np.where(x < XF1, np.maximum(eta0 - bed(x), 0.0), 0.0))):
        with open(os.path.join(out, name), "w") as f:
            f.write(hdr)
            np.savetxt(f, np.tile(row, (ny, 1)), fmt="%.6f")
    with open(os.path.join(out, "bc.bci"), "w") as f:
        f.write("W -1e9 1e9 HFIX {:.6f}\n".format(eta0))
    with open(os.path.join(out, "case.par"), "w") as f:
        f.write("DEMfile dem.asc\nstartfile start.wd\nresroot run\ndirroot results\nfpfric {}\n"
                "bcifile bc.bci\nsim_time {:.0f}\ninitial_tstep 10\nmassint {:.0f}\n"
                "saveint {:.0f}\n".format(n, sim, sim / NSNAP, sim / NSNAP))
    return x, ny


def score(out, label, dx, n, sim, x, ny):
    snaps = sorted(glob.glob(os.path.join(out, label, "results", "run-*.wd")))
    tail = x > XB
    vols = [float(np.loadtxt(s, skiprows=6)[:, tail].sum()) * dx * dx for s in snaps]
    rates = np.diff(vols) / (sim / NSNAP) / (ny * dx)
    q, qprev = float(rates[-1]), float(rates[-2])
    hm = np.loadtxt(snaps[-1], skiprows=6)[ny // 2]
    i = int(XM / dx)
    eta = float(hm[i] + bed(x[i]))
    qr = q_for_level(eta, n)
    return dict(eta_res=round(eta, 5), q=q, q_ref=qr, err_pct=round(100 * (q / qr - 1), 2),
                unsteady_pct=round(abs(q / qprev - 1) * 100, 2) if qprev else None,
                tail_max=round(float(hm[tail].max()), 4))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("out", nargs="?")
    p.add_argument("--solver")
    p.add_argument("--hydro")
    p.add_argument("--label")
    p.add_argument("--dx", type=float, default=5.0)
    p.add_argument("--n", type=float, default=0.05)
    p.add_argument("--head", type=float, default=0.02)
    p.add_argument("--sim", type=float, default=14400.0)
    p.add_argument("--reference", nargs=2, type=float, metavar=("N", "HEAD"))
    a = p.parse_args(argv)
    if a.reference:
        n, head = a.reference
        print(json.dumps(dict(n=n, head=head, q=q_for_level(ZC + head, n))))
        return 0
    if not (a.out and a.solver):
        p.error("OUTDIR and --solver are needed")
    label = a.label or a.solver
    x, ny = build(a.out, a.dx, a.n, a.head, a.sim)
    cmd = [sys.executable, os.path.join(HERE, "run_case.py"), a.out, "--label", label,
           "--solver", a.solver] + (["--hydro", a.hydro] if a.hydro else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = dict(label=label, solver=a.solver, dx=a.dx, n=a.n, head=a.head)
    if r.returncode:
        out["error"] = (r.stderr or r.stdout)[-400:]
        print(json.dumps(out))
        return 1
    out.update(json.loads(r.stdout.strip().splitlines()[-1]))
    out.update(score(a.out, label, a.dx, a.n, a.sim, x, ny))
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
