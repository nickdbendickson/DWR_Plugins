#!/usr/bin/env python3
"""Render overshoot maps as PNG with no third-party deps beyond numpy (stdlib zlib for PNG).

Usage: mkmap.py grids.npz overshoot_cells.csv [--stage ea5.stage] [--out OUTDIR]
Produces:
  ea5_overshoot_domain.png  - whole domain: FV1 wet extent (grey) + DG2-FV1 diff (hot) + spikes (cyan) + gauges
  ea5_overshoot_zoom.png    - crop around the largest overshoot cluster
"""
import sys, os, struct, zlib, argparse
import numpy as np


def write_png(path, rgb):
    """rgb: (H,W,3) uint8 -> PNG."""
    h, w, _ = rgb.shape
    raw = bytearray()
    for y in range(h):
        raw.append(0)  # filter type 0
        raw.extend(rgb[y].tobytes())
    def chunk(typ, data):
        c = struct.pack(">I", len(data)) + typ + data
        return c + struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff)
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), 9)
    with open(path, "wb") as f:
        f.write(sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def hot(v):
    """v in [0,1] -> (r,g,b) black-red-yellow-white hot colormap."""
    v = np.clip(v, 0, 1)
    r = np.clip(v * 3, 0, 1)
    g = np.clip(v * 3 - 1, 0, 1)
    b = np.clip(v * 3 - 2, 0, 1)
    return np.stack([r, g, b], -1)


def hillshade(dem, cell, az=315., alt=45.):
    dem = np.where(np.isfinite(dem), dem, np.nanmin(dem))
    gy, gx = np.gradient(dem, cell)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az_r = np.deg2rad(360 - az + 90); alt_r = np.deg2rad(alt)
    hs = (np.sin(alt_r) * np.cos(slope) +
          np.cos(alt_r) * np.sin(slope) * np.cos(az_r - aspect))
    return np.clip(hs, 0, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("npz"); ap.add_argument("csv")
    ap.add_argument("--stage", default=None); ap.add_argument("--out", default=".")
    a = ap.parse_args()
    z = np.load(a.npz)
    dg2, fv1, dem, diff = z["dg2"], z["fv1"], z["dem"], z["diff"]
    ncols, nrows, xll, yll, cell = z["hdr"]
    ncols, nrows = int(ncols), int(nrows)

    # load overshoot cells
    cells = []
    with open(a.csv) as f:
        next(f)
        for line in f:
            p = line.split(",")
            if len(p) >= 2:
                cells.append((int(p[0]), int(p[1])))
    gauges = []
    if a.stage and os.path.exists(a.stage):
        t = open(a.stage).read().split(); n = int(t[0]); it = iter(t[1:])
        for _ in range(n):
            gx = float(next(it)); gy = float(next(it))
            c = int((gx - xll) / cell); r = int(nrows - (gy - yll) / cell)
            gauges.append((r, c))

    # base: hillshade grey
    hs = hillshade(dem, cell)
    base = np.stack([hs, hs, hs], -1) * 0.55
    # FV1 wet extent: blue tint
    wet = fv1 > 0.1
    base[wet] = base[wet] * 0.4 + np.array([0.10, 0.20, 0.45]) * 0.6
    # DG2-FV1 positive diff as hot overlay where DG2 exceeds FV1
    pd = np.clip(diff, 0, None)
    vmax = max(np.nanpercentile(pd[pd > 0], 99) if (pd > 0).any() else 1.0, 0.3)
    over = pd > 0.2
    base[over] = hot(pd[over] / vmax)
    img = (np.clip(base, 0, 1) * 255).astype(np.uint8)

    # mark spikes cyan (3x3), gauges green ring
    def stamp(im, r, c, col, k=1):
        im[max(0, r-k):r+k+1, max(0, c-k):c+k+1] = col
    for (r, c) in cells:
        stamp(img, r, c, np.array([0, 255, 255], np.uint8), 1)
    for (r, c) in gauges:
        if 0 <= r < nrows and 0 <= c < ncols:
            stamp(img, r, c, np.array([0, 255, 0], np.uint8), 2)

    write_png(os.path.join(a.out, "ea5_overshoot_domain.png"), img)
    print("wrote ea5_overshoot_domain.png (%dx%d)" % (ncols, nrows))

    # zoom around the top overshoot cell, or (fallback) the largest DG2-FV1 cell
    if cells:
        r0, c0 = cells[0]  # csv is sorted by descending DG2 depth
        anchor = "top overshoot"
    else:
        flat = np.nanargmax(np.where(np.isfinite(diff), diff, -np.inf))
        r0, c0 = np.unravel_index(flat, diff.shape)
        r0, c0 = int(r0), int(c0)
        anchor = "max DG2-FV1 (no strict overshoot)"
        stamp(img, r0, c0, np.array([255, 0, 255], np.uint8), 1)
    if True:
        pad = 60
        rA, rB = max(0, r0-pad), min(nrows, r0+pad)
        cA, cB = max(0, c0-pad), min(ncols, c0+pad)
        crop = img[rA:rB, cA:cB]
        # upscale x4 nearest
        crop = np.repeat(np.repeat(crop, 4, 0), 4, 1)
        write_png(os.path.join(a.out, "ea5_overshoot_zoom.png"), crop)
        print("wrote ea5_overshoot_zoom.png (crop around r=%d c=%d [%s], x%d)" % (r0, c0, anchor, 4))


if __name__ == "__main__":
    main()
