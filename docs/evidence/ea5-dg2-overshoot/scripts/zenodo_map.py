#!/usr/bin/env python3
"""Small-multiple of the ea5 SW-wall overshoot region across builds, from the
literal pub80 (Zenodo 4661888) grids + danu. Raw-PNG (stdlib zlib + numpy), no
third-party deps. All grid paths passed as args (untrusted data, read with -I).
"""
import sys, os, struct, zlib
import numpy as np

def load(path):
    with open(path) as f:
        hdr = {}
        for _ in range(6):
            k, v = f.readline().split(); hdr[k.lower()] = v
        rest = f.read()
    nr = int(hdr['nrows']); nc = int(hdr['ncols'])
    a = np.array(rest.split(), dtype=np.float64).reshape(nr, nc)
    return a, float(hdr['nodata_value'])

def write_png(path, rgb):
    h, w, _ = rgb.shape
    raw = bytearray()
    for y in range(h):
        raw.append(0); raw.extend(rgb[y].tobytes())
    def chunk(typ, data):
        return (struct.pack('>I', len(data)) + typ + data +
                struct.pack('>I', zlib.crc32(typ + data) & 0xffffffff))
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n')
        f.write(chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)))
        f.write(chunk(b'IDAT', zlib.compress(bytes(raw), 9)))
        f.write(chunk(b'IEND', b''))

# depth colormap ramp
STOPS = [(0.00,(12,32,92)),(0.22,(22,120,200)),(0.45,(38,178,150)),
         (0.68,(240,222,60)),(0.84,(242,120,32)),(1.00,(200,20,20))]
def cmap(v, vmax):
    t = max(0.0, min(1.0, v/vmax))
    for i in range(len(STOPS)-1):
        t0,c0 = STOPS[i]; t1,c1 = STOPS[i+1]
        if t <= t1:
            f = 0 if t1==t0 else (t-t0)/(t1-t0)
            return tuple(int(c0[k]+(c1[k]-c0[k])*f) for k in range(3))
    return STOPS[-1][1]

def panel(a, nd, r0, r1, c0, c1, vmax, k, mark):
    sub = a[r0:r1, c0:c1]
    H, W = sub.shape
    img = np.zeros((H*k, W*k, 3), dtype=np.uint8)
    for j in range(H):
        for i in range(W):
            v = sub[j, i]
            if v == nd:       col = (255,255,255)
            elif v <= 0.05:   col = (232,232,232)
            else:             col = cmap(v, vmax)
            img[j*k:(j+1)*k, i*k:(i+1)*k] = col
    # markers: list of (r,c,(rgb)) in global coords
    for (mr, mc, mcol) in mark:
        if r0 <= mr < r1 and c0 <= mc < c1:
            yy = (mr-r0)*k; xx = (mc-c0)*k
            ring = mcol
            for t in range(-1, k+1):
                for (py,px) in [(yy-2,xx+t),(yy+k+1,xx+t),(yy+t,xx-2),(yy+t,xx+k+1),
                                (yy-1,xx+t),(yy+k,xx+t),(yy+t,xx-1),(yy+t,xx+k)]:
                    if 0<=py<H*k and 0<=px<W*k: img[py,px]=ring
    return img

def hstack(panels, gutter=10):
    h = max(p.shape[0] for p in panels)
    tot = sum(p.shape[1] for p in panels) + gutter*(len(panels)-1)
    out = np.full((h, tot, 3), 255, dtype=np.uint8)
    x = 0
    for p in panels:
        out[0:p.shape[0], x:x+p.shape[1]] = p
        x += p.shape[1] + gutter
    return out

# args: label=path ...  (optional OUT=path sets the output figure; default below)
grids = {}; nd = None; outpath = 'zenodo_overshoot.png'
for arg in sys.argv[1:]:
    lab, val = arg.split('=', 1)
    if lab == 'OUT':          # output path, not a grid input — handle separately
        outpath = val; continue
    a, n = load(val); grids[lab] = a; nd = n

r0,r1,c0,c1 = 1072,1124, 250,312
vmax = 8.0; k = 9
MAG=(255,0,230); WHT=(255,255,255); CYA=(0,255,255)
# per-grid peak cells to ring
cpu_pk=(1083,305,MAG); gpu_pk=(1101,277,WHT); off_pk=(1101,277,WHT)
panels = [
  panel(grids['pub_dg2cpu'], nd, r0,r1,c0,c1, vmax, k, [cpu_pk,gpu_pk]),
  panel(grids['pub_dg2gpu'], nd, r0,r1,c0,c1, vmax, k, [cpu_pk,gpu_pk]),
  panel(grids['danu_dg2off'],nd, r0,r1,c0,c1, vmax, k, [cpu_pk,off_pk]),
]
out = hstack(panels)
write_png(outpath, out)
print("wrote figure  panels=pub80-dg2-cpu | pub80-dg2-gpu | danu-dg2-off")
print("crop rows %d-%d cols %d-%d  vmax=%.1f m  k=%d" % (r0,r1,c0,c1,vmax,k))
print("magenta ring = r1083c305 (pub80-cpu 7.667 peak); white ring = r1101c277 (pub80-gpu/danu peak)")
# also print a colorbar legend mapping
for d in [0,1,2,3,4,5,6,7,8]:
    print("  %d m -> rgb%s" % (d, cmap(d, vmax)))
