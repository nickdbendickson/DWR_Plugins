#!/usr/bin/env python3
"""Boann culverts on this computer's GPU (OpenCL: Intel Arc, AMD, NVIDIA; or Metal on a Mac):
each culvert solver (ACC, NIT, FV1, FV2, DG2) runs two culvert decks on the GPU and on the float64 CPU
build, and the script prints the culvert's peak flow and pool on both and their largest gaps.

  x1  the synthetic valley with a 3 m road fill and a 2.4 x 1.8 m box, overtopped (4 m cells)
  x2  the same valley, 8 m3/s peak through two boxes (2.4 x 1.8 m and 1.2 x 1.2 m), not
      overtopped
(Decks that slosh, a closed box levelling out or the flat 0.008-n channel, are left out: float32
rounding shifts the phase of the slosh, and the float32 CPU build shows the same mid-run gaps.)

Pass (build-and-test plan phase 2): GPU within 1 cm of the CPU build on culvert levels and max
depth, and culvert Q within 1 %. Needs the CPU build (a C++ compiler, or the prebuilt libraries
under DamSafety_Core/boann/hydro/prebuilt/<platform>/).

    python tools/boann_culvert_gpu_check.py [--gpu opencl|metal] [--only acc,nit,fv1,fv2,dg2]"""
import argparse
import contextlib
import io
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import numpy as np                                                       # noqa: E402

from DamSafety_Core.boann.hydro import culvert_cases as cc               # noqa: E402
from DamSafety_Core.boann.hydro import engine_acc9 as e9                 # noqa: E402
from DamSafety_Core.boann.hydro import engine_fv as ef                   # noqa: E402
from DamSafety_Core.boann.hydro import engine_nit as en                  # noqa: E402
from DamSafety_Core.boann.hydro.cases import read_asc                    # noqa: E402

RUN = {"acc": e9.run_par, "nit": en.run_par, "fv1": ef.run_par,
       "fv2": lambda par, **kw: ef.run_par(par, order=2, **kw),    # FV2: Boann 14.10.0
       "dg2": lambda par, **kw: ef.run_par(par, order=3, **kw)}    # DG2: Boann 14.1.0


def deck(case, folder):
    if case == "x2":
        return cc.x1_valley(folder, dx=4.0, peak=8.0,
                            culverts=(("x2a", 2.4, 1.8, 1), ("x2b", 1.2, 1.2, 1)))
    return cc.x1_valley(folder, dx=4.0)


def one(solver, case, backend):
    d = tempfile.mkdtemp(prefix="cvgpu_")
    par = deck(case, d)
    t0 = time.time()
    with contextlib.redirect_stdout(io.StringIO()):
        s = RUN[solver](par, backend=backend)
    wall = time.time() - t0
    a = np.loadtxt(os.path.join(d, "res", "run.culvert"), skiprows=1, ndmin=2)
    hmax = np.asarray(read_asc(os.path.join(d, "res", "run.max")), float)
    return dict(series=a, hmax=hmax, mass=s.get("mass_error_m3", float("nan")), wall=wall,
                device=s.get("device", "?"))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gpu", default="opencl", choices=("opencl", "metal"))
    ap.add_argument("--only", default="acc,nit,fv1,fv2,dg2")
    a = ap.parse_args()
    bad = 0
    print("solver case  | peak Q cpu / gpu (m3/s) | pool cpu / gpu (m) | max |dQ| | max |d eta| "
          "| max |d hmax| | mass err gpu (m3) | wall cpu / gpu (s) | verdict")
    for solver in a.only.split(","):
        for case in ("x1", "x2"):
            res = {}
            for side, bk in (("cpu", "cpu"), ("gpu", a.gpu)):
                try:
                    res[side] = one(solver, case, bk)
                except Exception as e:                                # report and go on
                    print("{:6s} {:4s}  | {} FAILED: {}: {}".format(solver, case, side.upper(),
                                                                   type(e).__name__, e))
            if len(res) < 2:
                bad += 1
                continue
            c, g = res["cpu"], res["gpu"]
            sc, sg = c["series"], g["series"]
            n = min(len(sc), len(sg))
            sc, sg = sc[:n], sg[:n]
            pq_c, pq_g = np.abs(sc[:, 1]).max(), np.abs(sg[:, 1]).max()
            dq = np.abs(sc[:, 1] - sg[:, 1]).max()
            de = max(np.abs(sc[:, 2] - sg[:, 2]).max(), np.abs(sc[:, 3] - sg[:, 3]).max())
            m = (c["hmax"] > -9000) & (g["hmax"] > -9000)
            dh = float(np.abs(c["hmax"][m] - g["hmax"][m]).max()) if m.any() else 0.0
            ok = de <= 0.01 and dh <= 0.01 and abs(pq_g - pq_c) <= 0.01 * max(pq_c, 1e-6)
            bad += 0 if ok else 1
            print("{:6s} {:4s}  | {:.3f} / {:.3f} | {:.3f} / {:.3f} | {:.4f} | {:.4f} | {:.4f} | "
                  "{:.3g} | {:.0f} / {:.0f} | {}".format(
                      solver, case, pq_c, pq_g, sc[:, 2].max(), sg[:, 2].max(), dq, de, dh,
                      g["mass"], c["wall"], g["wall"], "PASS" if ok else "FAIL"))
            print("        gpu device: {}".format(g["device"]))
    print("ALL PASS" if bad == 0 else "{} FAILED".format(bad))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
