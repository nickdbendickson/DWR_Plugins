#!/usr/bin/env python3
"""Compare danu DG2/FV1 .max grids against the literal pub80 (LISFLOOD-FP 8.0
Zenodo 4661888) ea5 10m .max grids. All paths passed as args (untrusted data).
Usage: pub_compare.py <label=path> <label=path> ...
"""
import sys
import numpy as np

def load(path):
    with open(path) as f:
        hdr = {}
        for _ in range(6):
            k, v = f.readline().split()
            hdr[k.lower()] = v
        rest = f.read()
    ncols = int(hdr['ncols']); nrows = int(hdr['nrows'])
    a = np.array(rest.split(), dtype=np.float64).reshape(nrows, ncols)
    geo = (float(hdr['xllcorner']), float(hdr['yllcorner']),
           float(hdr['cellsize']), float(hdr['nodata_value']), nrows, ncols)
    return a, geo

def rc_to_xy(r, c, geo):
    xll, yll, cs, nd, nrows, ncols = geo
    return xll + (c + 0.5) * cs, yll + (nrows - r - 0.5) * cs

grids = {}
geo = None
for arg in sys.argv[1:]:
    label, path = arg.split('=', 1)
    a, g = load(path)
    grids[label] = a
    geo = g

nd = geo[3]
def wet(a):
    return (a != nd) & (a > 0.1)

print("=== domain-max of each grid ===")
peaks = {}
for lab, a in grids.items():
    m = np.where(a == nd, -1e30, a)
    idx = np.unravel_index(np.argmax(m), m.shape)
    r, c = int(idx[0]), int(idx[1])
    x, y = rc_to_xy(r, c, geo)
    peaks[lab] = (a[r, c], r, c, x, y)
    print("  %-14s max=%7.4f m  at r%-4d c%-4d  x=%.1f y=%.1f" % (lab, a[r, c], r, c, x, y))

def report_cell(name, r, c):
    x, y = rc_to_xy(r, c, geo)
    print("\n=== all grids at %s (r%d c%d  x=%.1f y=%.1f) ===" % (name, r, c, x, y))
    for lab, a in grids.items():
        v = a[r, c]
        print("  %-14s %7.4f m" % (lab, v if v != nd else float('nan')))

# pub80-dg2-cpu peak cell (the real 7.67)
if 'pub_dg2cpu' in grids:
    _, r, c, _, _ = peaks['pub_dg2cpu']
    report_cell('pub80-dg2-cpu PEAK', r, c)
# danu dg2 limiter-off peak cell
if 'danu_dg2off' in grids:
    _, r, c, _, _ = peaks['danu_dg2off']
    report_cell('danu-dg2-off PEAK', r, c)

def fieldstats(A, B, la, lb):
    m = wet(grids[A]) & wet(grids[B])
    d = grids[B][m] - grids[A][m]
    n = int(m.sum())
    print("  %-13s vs %-13s  n=%d  mean(B-A)=%+.4f  RMSE=%.4f  maxabs=%.3f"
          % (la, lb, n, d.mean(), np.sqrt((d*d).mean()), np.abs(d).max()))

print("\n=== field stats over mutually-wet cells (>0.1 m) ===")
pairs = [('pub_fv1cpu','pub_dg2cpu'), ('danu_dg2off','pub_dg2cpu'),
         ('danu_dg2off','danu_fv1'), ('danu_fv1','pub_fv1cpu'),
         ('pub_dg2gpu','pub_dg2cpu'), ('danu_dg2on','pub_dg2cpu')]
for A, B in pairs:
    if A in grids and B in grids:
        fieldstats(A, B, A, B)

# Overshoot cluster in pub80-dg2-cpu vs pub80-fv1-cpu
if 'pub_dg2cpu' in grids and 'pub_fv1cpu' in grids:
    D = grids['pub_dg2cpu'] - grids['pub_fv1cpu']
    D = np.where((grids['pub_dg2cpu']==nd)|(grids['pub_fv1cpu']==nd), 0, D)
    print("\n=== pub80-dg2-cpu MINUS pub80-fv1-cpu : top 20 overshoot cells ===")
    flat = np.argsort(D, axis=None)[::-1][:20]
    for k in flat:
        r, c = np.unravel_index(k, D.shape)
        x, y = rc_to_xy(r, c, geo)
        print("  r%-4d c%-4d x=%.1f y=%.1f  dg2=%6.3f fv1=%6.3f  diff=%+.3f"
              % (r, c, x, y, grids['pub_dg2cpu'][r,c], grids['pub_fv1cpu'][r,c], D[r,c]))
    print("  cells with dg2-fv1 > 0.8 m: %d ; > 0.5 m: %d ; > 0.3 m: %d"
          % (int((D>0.8).sum()), int((D>0.5).sum()), int((D>0.3).sum())))
