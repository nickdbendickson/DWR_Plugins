#!/usr/bin/env python3
"""Build the real-lidar Soukup ravine deck (test 2) from real/run.dem.asc.gz.

The terrain is USGS 3DEP 1 m (project ND_3DEPProcessing_D22, tiles x57y535 and x57y536) averaged to
2 m, UTM 14N, window 574800-579600 E, 5348900-5350700 N: the dam toe to about 3.5 mi down the valley
(2400 x 900 cells). Its lower-left corner is written as 0, 0 like the synthetic decks; real_meta.json
holds the UTM origin (x0_utm, ytop_utm). Conditioning: the steepest-descent thalweg from the toe was
traced on the filled DEM, and every rise on it shorter than 120 m that stood more than 0.5 m above the
running minimum (road and farm-crossing embankments) was cut down to that minimum, 3 cells wide. The
`burned` list in real_meta.json gives each cut as (start m, end m, height m) along the thalweg. No
other change. This is not the PC's deck: same window idea and hydrograph, independent conditioning.

The breach hydrograph enters at the toe cell and its neighbours within 1 cell that sit no more than
0.5 m above it. The east edge is FREE (water leaves there), the other edges are walls.
usage:  python3 make_real_deck.py real out/real_ravine_dx2 [--hours 6] [--saveint 1800]
"""
import argparse
import gzip
import json
import os
import shutil

import numpy as np

import make_decks as md


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--hours", type=float, default=6.0)
    ap.add_argument("--saveint", type=float, default=1800.0)
    a = ap.parse_args()
    meta = json.load(open(os.path.join(a.src, "real_meta.json")))
    os.makedirs(a.out, exist_ok=True)
    dem = os.path.join(a.out, "run.dem.asc")
    with gzip.open(os.path.join(a.src, "run.dem.asc.gz"), "rb") as f, open(dem, "wb") as g:
        shutil.copyfileobj(f, g)
    with open(dem) as f:
        hdr = {}
        for _ in range(6):
            k, v = f.readline().split()
            hdr[k.lower()] = float(v)
        z = np.loadtxt(f)
    nr, nc = z.shape
    dx = hdr["cellsize"]
    r0, c0 = meta["toe_rc"]
    src = [(r, c) for r in range(r0 - 1, r0 + 2) for c in range(c0 - 1, c0 + 2) if z[r, c] <= z[r0, c0] + 0.5]
    t, q = md.hydrograph()
    with open(os.path.join(a.out, "run.bci"), "w") as f:
        for r, c in src:
            f.write("P %.3f %.3f QVAR breach\n" % ((c + 0.5) * dx, (nr - r - 0.5) * dx))
        f.write("E 0 %.1f FREE\n" % (nr * dx))
    with open(os.path.join(a.out, "run.bdy"), "w") as f:
        f.write("breach hydrograph: m3/s / (cell size x %d inflow cells)\nbreach\n%d seconds\n" % (len(src), len(t)))
        for ti, qi in zip(t, q):
            f.write("%.6f %.4f\n" % (qi / (dx * len(src)), ti))
    sim = int(a.hours * 3600)
    with open(os.path.join(a.out, "run.par"), "w") as f:
        f.write("# Soukup real-lidar ravine, 2 m, dam toe to 3.5 mi\nDEMfile run.dem.asc\nresroot run\n"
                "dirroot results\nsim_time %d\ninitial_tstep 1.000\nmassint 300\nsaveint %d\nbcifile run.bci\n"
                "bdyfile run.bdy\nacceleration\nhazard\nelevoff\ndepthoff\ninittm_depth 0.0305\nfpfric 0.0500\n"
                % (sim, int(a.saveint)))
    shutil.copy(os.path.join(a.src, "real_meta.json"), os.path.join(a.out, "real_meta.json"))
    json.dump(dict(kind="real", dx=dx, ncols=nc, nrows=nr, hours=a.hours, inflow_cells=len(src),
                   cells=int(nr * nc)), open(os.path.join(a.out, "deck.json"), "w"), indent=1)
    print("%s: %d x %d cells, %d inflow cells, toe bed %.2f m" % (a.out, nc, nr, len(src), z[r0, c0]))


if __name__ == "__main__":
    main()
