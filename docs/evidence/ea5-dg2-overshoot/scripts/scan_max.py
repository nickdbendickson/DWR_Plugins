#!/usr/bin/env python3
# Fast domain-max of an ESRI-ASCII grid (ignores NODATA). Usage: scan_max.py grid.max
import sys
import numpy as np
f = open(sys.argv[1])
hdr = {}
for _ in range(6):
    parts = f.readline().split()
    hdr[parts[0].lower()] = parts[1]
nd = float(hdr.get('nodata_value', '-9999'))
# stream rows to keep memory low
mx = -1e30; mr = mc = -1; r = 0
for line in f:
    if not line.strip():
        continue
    a = np.fromstring(line, sep=' ')
    if a.size == 0:
        continue
    a2 = np.where(a == nd, -1e30, a)
    c = int(np.argmax(a2))
    if a2[c] > mx:
        mx = a2[c]; mr = r; mc = c
    r += 1
ncols = int(hdr['ncols']); nrows = int(hdr['nrows'])
xll = float(hdr['xllcorner']); yll = float(hdr['yllcorner']); cs = float(hdr['cellsize'])
X = xll + (mc + 0.5) * cs
Y = yll + (nrows - mr - 0.5) * cs
print("%.4f r%d c%d x%.1f y%.1f" % (mx, mr, mc, X, Y))
