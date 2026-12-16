#!/usr/bin/env python3
"""Whole-valley context map for ea5 from the literal pub80-dg2-cpu .max grid.
Depth field + gauges + inflow + the 7.667 m overshoot cell + zoom-crop box.
PIL for drawing; grid path passed as arg (untrusted data, read with -I).
Usage: valley_map.py <pub_dg2cpu .max path> <out.png>
"""
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

GRID = sys.argv[1]; OUT = sys.argv[2]

# --- geo (from header, fixed for ea5 10m) ---
with open(GRID) as f:
    hdr = {}
    for _ in range(6):
        k, v = f.readline().split(); hdr[k.lower()] = v
    rest = f.read()
NC = int(hdr['ncols']); NR = int(hdr['nrows'])
XLL = float(hdr['xllcorner']); YLL = float(hdr['yllcorner']); CS = float(hdr['cellsize'])
ND = float(hdr['nodata_value'])
A = np.array(rest.split(), dtype=np.float64).reshape(NR, NC)

def xy_to_rc(x, y):
    c = (x - XLL) / CS - 0.5
    r = NR - 0.5 - (y - YLL) / CS
    return int(round(r)), int(round(c))

# --- vectorized depth colormap (0..VMAX m) ---
VMAX = 8.0
tt = np.array([0, .22, .45, .68, .84, 1.0])
rr = np.array([12, 22, 38, 240, 242, 200]); gg = np.array([32,120,178,222,120,20]); bb = np.array([92,200,150,60,32,20])
frac = np.clip(A / VMAX, 0, 1)
R = np.interp(frac, tt, rr); G = np.interp(frac, tt, gg); B = np.interp(frac, tt, bb)
rgb = np.stack([R, G, B], axis=-1).astype(np.uint8)
dry = (A != ND) & (A <= 0.05)
rgb[dry] = (232, 232, 232)
rgb[A == ND] = (255, 255, 255)

img = Image.fromarray(rgb, 'RGB')
# pad canvas: title strip on top, colorbar strip on bottom
TOP = 70; BOT = 90
canvas = Image.new('RGB', (NC, NR + TOP + BOT), (255, 255, 255))
canvas.paste(img, (0, TOP))
d = ImageDraw.Draw(canvas)
def font(sz):
    try: return ImageFont.truetype("DejaVuSans.ttf", sz)
    except Exception:
        try: return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", sz)
        except Exception: return ImageFont.load_default(size=sz)
def fontb(sz):
    try: return ImageFont.truetype("DejaVuSans-Bold.ttf", sz)
    except Exception: return font(sz)

def P(r, c): return (c, r + TOP)  # grid rc -> canvas px

# --- title ---
d.text((12, 14), "EA Test 5 (ea5) — valley flooding after dam failure", fill=(20,20,20), font=fontb(30))
d.text((12, 46), "pub80 DG2-cpu peak-depth field (LISFLOOD-FP 8.0, Zenodo 4661888) · 13.8 km × 12.2 km @ 10 m",
        fill=(90,90,90), font=font(17))

# --- gauges ---
gauges = [(235200,832400),(236700,833800),(237800,835200),(239400,838000),
          (243300,840300),(235700,832500),(237700,835500)]
for i,(x,y) in enumerate(gauges, 1):
    r,c = xy_to_rc(x,y); px,py = P(r,c)
    d.ellipse([px-9,py-9,px+9,py+9], fill=(0,170,60), outline=(255,255,255), width=2)
    d.text((px+11,py-10), str(i), fill=(0,110,40), font=fontb(20))

# --- inflow marker (SW) ---
ir,ic = xy_to_rc(232715, 830410); ipx,ipy = P(ir,ic)
d.ellipse([ipx-12,ipy-12,ipx+12,ipy+12], outline=(0,120,255), width=4)
d.text((ipx+17, ipy-10), "inflow 3000 m³/s", fill=(0,90,210), font=fontb(19))

# --- zoom crop rectangle (the 3-panel detail region) r1072-1124 c250-312 ---
(zr0,zr1,zc0,zc1)=(1072,1124,250,312)
d.rectangle([zc0, zr0+TOP, zc1, zr1+TOP], outline=(30,30,30), width=3)
d.text((zc1+8, zr0+TOP-6), "detail panel", fill=(30,30,30), font=font(17))

# --- the overshoot cells ---
# pub80-gpu / danu shared peak r1101 c277 (white)
r,c = 1101,277; px,py=P(r,c)
d.ellipse([px-14,py-14,px+14,py+14], outline=(255,255,255), width=3)
d.ellipse([px-15,py-15,px+15,py+15], outline=(40,40,40), width=1)
# the 7.667 m domain-max cell r1083 c305 (magenta) with leader + label
r,c = 1083,305; px,py=P(r,c)
d.line([px-3,py,px+3,py], fill=(255,0,230), width=3); d.line([px,py-3,px,py+3], fill=(255,0,230), width=3)
d.ellipse([px-16,py-16,px+16,py+16], outline=(255,0,230), width=4)
# leader line to a label box out in open water (up-left)
lx,ly = px-300, py-170
d.line([px-16,py-8, lx+250, ly+26], fill=(255,0,230), width=3)
d.rectangle([lx-6,ly-6, lx+262, ly+54], fill=(255,255,255), outline=(255,0,230), width=3)
d.text((lx+2, ly-2), "DG2-cpu domain-max", fill=(20,20,20), font=fontb(20))
d.text((lx+2, ly+26), "7.67 m  (r1083 c305)", fill=(200,0,120), font=fontb(22))

# --- scale bar (2 km = 200 cells) in open dry area, upper-left ---
sb_x = 80; sb_y = TOP + 150; sb_len = 200
d.line([sb_x, sb_y, sb_x+sb_len, sb_y], fill=(20,20,20), width=4)
for xx in (sb_x, sb_x+sb_len): d.line([xx, sb_y-7, xx, sb_y+7], fill=(20,20,20), width=4)
d.text((sb_x+60, sb_y-28), "2 km", fill=(20,20,20), font=fontb(20))

# --- colorbar (depth) along the bottom strip ---
cb_x0 = NC - 430; cb_x1 = NC - 60; cb_y = NR + TOP + 34; cb_h = 20
for i in range(cb_x1 - cb_x0):
    fr = i / (cb_x1 - cb_x0)
    col = (int(np.interp(fr,tt,rr)), int(np.interp(fr,tt,gg)), int(np.interp(fr,tt,bb)))
    d.line([cb_x0+i, cb_y, cb_x0+i, cb_y+cb_h], fill=col)
d.rectangle([cb_x0, cb_y, cb_x1, cb_y+cb_h], outline=(60,60,60), width=1)
for dp in (0,2,4,6,8):
    xx = cb_x0 + int((dp/VMAX)*(cb_x1-cb_x0))
    d.line([xx, cb_y+cb_h, xx, cb_y+cb_h+6], fill=(60,60,60), width=2)
    d.text((xx-6, cb_y+cb_h+8), str(dp), fill=(40,40,40), font=font(16))
d.text((cb_x0-4, cb_y-26), "peak water depth (m)", fill=(40,40,40), font=fontb(18))
# legend dots
d.text((40, NR+TOP+12), "● gauges 1–7", fill=(0,130,50), font=fontb(18))

canvas.save(OUT)
# report marker depths for the caption
print("saved", OUT, canvas.size)
print("r1083c305 depth=%.3f  r1101c277 depth=%.3f" % (A[1083,305], A[1101,277]))
print("gauge rc:", [xy_to_rc(x,y) for x,y in gauges])
