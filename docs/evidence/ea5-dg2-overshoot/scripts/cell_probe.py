#!/usr/bin/env python3
# Probe specific cells: DEM elevation + 3x3 relief, and a depth time-series
# across a set of saved .wd grids. All paths as args (untrusted data read with -I).
# Usage: cell_probe.py DEM=path WD=dir r,c [r,c ...]
import sys, os, glob
import numpy as np

def load(path):
    with open(path) as f:
        hdr = {}
        for _ in range(6):
            k, v = f.readline().split(); hdr[k.lower()] = v
        rest = f.read()
    nr = int(hdr['nrows']); nc = int(hdr['ncols'])
    a = np.array(rest.split(), dtype=np.float64).reshape(nr, nc)
    return a, (int(hdr['ncols']), int(hdr['nrows']), float(hdr['cellsize']), float(hdr['nodata_value']))

dem_path = None; wd_dir = None; cells = []
for arg in sys.argv[1:]:
    if arg.startswith('DEM='): dem_path = arg[4:]
    elif arg.startswith('WD='): wd_dir = arg[3:]
    else:
        r, c = arg.split(','); cells.append((int(r), int(c)))

dem, g = load(dem_path)
cs = g[2]; nd = g[3]
print("=== DEM elevation + 3x3 relief ===")
for (r, c) in cells:
    z = dem[r, c]
    blk = dem[max(0, r-1):r+2, max(0, c-1):c+2]   # clamp lower bounds at grid edges
    blk = blk[blk != nd]
    relief = blk.max() - blk.min()
    print("  r%-4d c%-4d  z=%.3f m  3x3 relief=%.3f m  (nbr min %.2f max %.2f)" %
          (r, c, z, relief, blk.min(), blk.max()))

if wd_dir:
    wds = sorted(glob.glob(os.path.join(wd_dir, 'ea5-*.wd')))
    print("\n=== danu depth time-series across %d saved .wd grids ===" % len(wds))
    hdr = "  %-16s" % "save"
    for (r, c) in cells:
        hdr += "  r%dc%d" % (r, c)
    print(hdr)
    for w in wds:
        a, _ = load(w)
        tag = os.path.basename(w).replace('ea5-', '').replace('.wd', '')
        line = "  %-16s" % tag
        for (r, c) in cells:
            v = a[r, c]
            line += "  %6.3f" % (v if v != nd else float('nan'))
        print(line)
