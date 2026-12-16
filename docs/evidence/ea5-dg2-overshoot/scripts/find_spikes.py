#!/usr/bin/env python3
"""Locate DG2 reconstruction-overshoot cells against an FV1 reference peak-depth grid.

Usage:
  find_spikes.py DG2.max FV1.max DEM.asc [--maxtm DG2.maxtm] [--stage ea5.stage]
                 [--diff 0.5] [--out OUTDIR]

Definitions
  overshoot cell  : a cell whose DG2 peak depth exceeds the GLOBAL FV1 maximum
                    (depth higher than FV1 reaches anywhere) -> the cells that
                    make DG2's domain-max exceed FV1's.
  big-disagreement: cells in the top 0.01% of (DG2 - FV1), the largest local gaps.

Characterises each spike by DEM relief (3x3 max-min), FV1 depth, time-of-peak,
and distance to the nearest stage gauge, and clusters contiguous spikes.
All stdlib + numpy. Reads only grids produced by the run; pass paths as args.
"""
import sys, argparse
import numpy as np


def read_hdr(path):
    hdr = {}
    with open(path) as f:
        for _ in range(6):
            k, v = f.readline().split()
            hdr[k.lower()] = float(v) if ('corner' in k.lower() or 'size' in k.lower()
                                          or 'nodata' in k.lower()) else int(float(v))
    return hdr


def read_grid(path):
    hdr = read_hdr(path)
    ncols, nrows = int(hdr['ncols']), int(hdr['nrows'])
    with open(path) as f:
        for _ in range(6):
            f.readline()
        data = np.fromstring(f.read().replace('\n', ' '), sep=' ', dtype=np.float64)
    if data.size != ncols * nrows:
        raise SystemExit("grid %s: %d values, header says %d" % (path, data.size, ncols * nrows))
    a = data.reshape(nrows, ncols)
    nod = hdr['nodata_value']
    a = np.where(a == nod, np.nan, a)
    return a, hdr


def rc_to_xy(r, c, hdr):
    # ESRI: row 0 is the NORTH (top) row
    x = hdr['xllcorner'] + (c + 0.5) * hdr['cellsize']
    y = hdr['yllcorner'] + (int(hdr['nrows']) - r - 0.5) * hdr['cellsize']
    return x, y


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dg2'); ap.add_argument('fv1'); ap.add_argument('dem')
    ap.add_argument('--maxtm', default=None)
    ap.add_argument('--stage', default=None)
    ap.add_argument('--diff', type=float, default=0.5)
    ap.add_argument('--out', default='.')
    a = ap.parse_args()

    dg2, h1 = read_grid(a.dg2)
    fv1, h2 = read_grid(a.fv1)
    dem, h3 = read_grid(a.dem)
    for k in ('ncols', 'nrows', 'xllcorner', 'yllcorner', 'cellsize'):
        if abs(h1[k] - h2[k]) > 1e-6 or abs(h1[k] - h3[k]) > 1e-6:
            raise SystemExit("header mismatch on %s: dg2=%s fv1=%s dem=%s" % (k, h1[k], h2[k], h3[k]))
    maxtm = read_grid(a.maxtm)[0] if a.maxtm else None

    gauges = []
    if a.stage:
        with open(a.stage) as f:
            toks = f.read().split()
        n = int(toks[0]); it = iter(toks[1:])
        for i in range(n):
            gx = float(next(it)); gy = float(next(it)); gauges.append((gx, gy))

    d2 = np.nan_to_num(dg2, nan=0.0)
    f1 = np.nan_to_num(fv1, nan=0.0)
    diff = d2 - f1

    fv1_max = np.nanmax(fv1)
    dg2_max = np.nanmax(dg2)
    wet_either = (d2 > 0.1) | (f1 > 0.1)
    mean_diff = diff[wet_either].mean()
    rmse = np.sqrt((diff[wet_either] ** 2).mean())

    print("=== field summary (cells wet>0.1 in either) ===")
    print("  cells wet       : %d" % wet_either.sum())
    print("  FV1 domain max  : %.3f m" % fv1_max)
    print("  DG2 domain max  : %.3f m" % dg2_max)
    print("  DG2-FV1 mean    : %+.4f m" % mean_diff)
    print("  DG2-FV1 RMSE    : %.4f m" % rmse)
    print("  DG2-FV1 max     : %+.3f m" % diff.max())
    print("  DG2 max exceeds FV1 domain max by %.3f m" % (dg2_max - fv1_max))

    # --- overshoot cells: DG2 peak exceeds the global FV1 maximum ---
    over = np.argwhere((dg2 > fv1_max) & np.isfinite(dg2))
    print("\n=== OVERSHOOT cells (DG2 peak depth > global FV1 max = %.3f m) ===" % fv1_max)
    print("  count: %d cell(s)" % len(over))

    # 3x3 DEM relief and local DG2 background for characterisation
    def win_stat(arr, r, c, fn, k=1):
        r0, r1 = max(0, r - k), min(arr.shape[0], r + k + 1)
        c0, c1 = max(0, c - k), min(arr.shape[1], c + k + 1)
        w = arr[r0:r1, c0:c1]
        return fn(w[np.isfinite(w)]) if np.isfinite(w).any() else np.nan

    rows = []
    for (r, c) in over:
        x, y = rc_to_xy(r, c, h1)
        relief = win_stat(dem, r, c, lambda w: w.max() - w.min())
        nb = dg2[max(0, r-1):r+2, max(0, c-1):c+2].copy()
        nb[1 if r > 0 else 0, 1 if c > 0 else 0] = np.nan
        nb_max = np.nanmax(nb) if np.isfinite(nb).any() else np.nan
        gd = min((((x-gx)**2+(y-gy)**2)**0.5 for gx, gy in gauges), default=np.nan)
        tm = maxtm[r, c] if maxtm is not None else np.nan
        rows.append((r, c, x, y, dg2[r, c], fv1[r, c], dg2[r, c]-fv1[r, c],
                     nb_max, relief, dem[r, c], tm, gd))

    rows.sort(key=lambda t: -t[4])
    print("\n  r    c      x         y        DG2    FV1   d(D-F)  nbrDG2  relief3x3  DEMz    tpk_h   dist2gauge_m")
    for t in rows[:40]:
        print("  %4d %4d %9.1f %9.1f  %5.2f %5.2f  %+5.2f  %5.2f   %6.2f   %6.1f  %6.2f   %8.0f"
              % (t[0], t[1], t[2], t[3], t[4], t[5], t[6], t[7], t[8], t[9],
                 (t[10] if np.isfinite(t[10]) else -1), t[11]))
    if len(rows) > 40:
        print("  ... (%d more)" % (len(rows) - 40))

    # cluster contiguous overshoot cells (8-connectivity)
    if len(over):
        mask = np.zeros(dg2.shape, bool)
        for (r, c) in over:
            mask[r, c] = True
        lab = np.zeros(dg2.shape, int)
        cur = 0
        from collections import deque
        for (r, c) in over:
            if lab[r, c]:
                continue
            cur += 1
            q = deque([(r, c)]); lab[r, c] = cur
            while q:
                rr, cc = q.popleft()
                for dr in (-1, 0, 1):
                    for dc in (-1, 0, 1):
                        nr, nc = rr+dr, cc+dc
                        if 0 <= nr < mask.shape[0] and 0 <= nc < mask.shape[1] \
                           and mask[nr, nc] and not lab[nr, nc]:
                            lab[nr, nc] = cur; q.append((nr, nc))
        print("\n=== overshoot clusters (8-connected): %d ===" % cur)
        for g in range(1, cur + 1):
            cells = np.argwhere(lab == g)
            peak = max(dg2[r, c] for r, c in cells)
            pr, pc = max(((r, c) for r, c in cells), key=lambda rc: dg2[rc[0], rc[1]])
            px, py = rc_to_xy(pr, pc, h1)
            gd = min((((px-gx)**2+(py-gy)**2)**0.5 for gx, gy in gauges), default=np.nan)
            print("  cluster %d: %d cell(s), peak DG2 %.2f m at (x=%.0f, y=%.0f), FV1 there %.2f m, "
                  "nearest gauge %.0f m" % (g, len(cells), peak, px, py, fv1[pr, pc], gd))

    # --- big-disagreement cells: top 0.01% of (DG2-FV1) ---
    thr = np.nanpercentile(diff[wet_either], 99.99)
    print("\n=== big-disagreement cells: (DG2-FV1) >= %.3f m (top 0.01%%) ===" % thr)
    bigd = np.argwhere((diff >= max(thr, a.diff)) & wet_either)
    print("  count: %d" % len(bigd))

    # write CSV of overshoot cells
    import os
    csvp = os.path.join(a.out, 'overshoot_cells.csv')
    with open(csvp, 'w') as f:
        f.write("row,col,x,y,dg2_m,fv1_m,diff_m,nbr_dg2_m,relief3x3_m,dem_z_m,tpeak_h,dist_gauge_m\n")
        for t in rows:
            f.write(",".join("%.4f" % v if isinstance(v, float) else str(v) for v in t) + "\n")
    print("\nwrote %s (%d overshoot cells)" % (csvp, len(rows)))
    # dump arrays for plotting
    np.savez(os.path.join(a.out, 'grids.npz'),
             dg2=dg2, fv1=fv1, dem=dem, diff=diff,
             hdr=np.array([h1['ncols'], h1['nrows'], h1['xllcorner'],
                           h1['yllcorner'], h1['cellsize']]))
    print("wrote grids.npz")


if __name__ == '__main__':
    main()
