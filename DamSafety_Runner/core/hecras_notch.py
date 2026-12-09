"""Runner 3.156.0: culvert notches in the HEC-RAS export's terrain.

Where a culvert's invert is known (from the run: NBI / inventory / ANUGA, not the terrain or a
guess) and lies more than NOTCH_MIN_FT below the bed of the cell its barrel end connects to, the
terrain there is wrong (lidar on water, sediment or road-ditch fill). Raising the culvert to the
cell (what HEC-RAS does, and what fit_to_cells did) lifts the whole barrel, crown included, and
the headwater with it. Instead the terrain gets a short graded ditch, not a pit (a pit is dead
storage that fills and drains every step):

  * along each barrel's GIS line, from the barrel end outward, NOTCH_MAX_CELLS cells at most;
  * where the existing ground along the centre line reaches the bed graded at the barrel's own
    slope (inlet: rising upstream from the inlet invert; outlet: falling downstream from the
    outlet invert) within that reach, that graded bed out to the ditch it finds; otherwise a
    ramp from the invert up to the lowest centre-line ground within the reach, so the cut
    fades out instead of deepening along flat ground;
  * first a level apron at the invert, one terrain cell long, so the end cell's lowest ground
    really reaches the invert (a ramp starting at the end leaves a coarse first pixel above it);
  * bottom width the barrels' total span (at least one terrain cell), NOTCH_SIDE horizontal to
    1 vertical sides;
  * ground only lowered; behind the barrel end (toward the other end, the road fill) never
    where it stands above the barrel crown: the barrel carries that flow, the weir crest stays.
    Beyond the end the cut goes as deep as the invert needs (a buried end).

Then the cell check seats the inverts on the notched beds as before. Guessed culverts are
notched only with NDBREACH_HECRAS_CULVERT_NOTCH_GUESS=1; NDBREACH_HECRAS_CULVERT_NOTCH=0 turns
the notches off.
"""
import math
import os

import numpy as np

NOTCH_ENV = "NDBREACH_HECRAS_CULVERT_NOTCH"
NOTCH_GUESS_ENV = "NDBREACH_HECRAS_CULVERT_NOTCH_GUESS"
NOTCH_MIN_FT = 0.5           # invert this far below the end cell's bed or more: notch
NOTCH_MAX_CELLS = 3.0        # longest notch beyond a barrel end, in nominal cells
NOTCH_SIDE = 2.0             # side slopes, horizontal per vertical
NOTCH_FILE = "culvert_notches.geojson"


def _flag(name, default, environ=None):
    v = str((os.environ if environ is None else environ).get(name, "")).strip().lower()
    if v == "":
        return default
    return v in ("1", "true", "yes", "on")


def notch_on(environ=None):
    return _flag(NOTCH_ENV, True, environ)


def notch_guess(environ=None):
    return _flag(NOTCH_GUESS_ENV, False, environ)


def plan(conns, check, cell, units, guesses=False, min_ft=NOTCH_MIN_FT):
    """The barrel ends to notch: [{'name', 'barrel', 'end' ('up'|'dn'), 'from' (xy of the GIS
    end), 'toward' (xy of the other end), 'bed0' (invert), 'slope' (per unit length, >= 0,
    away from the barrel), 'width', 'crown', 'cell_min', 'below'}]."""
    thr = units.from_ft(min_ft)
    out = []
    for c in conns:
        cv = c.get("culvert") or {}
        gis = cv.get("gis") or []
        ck = (check or {}).get(c["name"]) or {}
        rows = ck.get("barrels") or []
        if not gis or not rows:
            continue
        seat = list(cv.get("seat") or (True, True))
        length = float(cv.get("length") or 0.0)
        slope = max(0.0, (float(cv["inv_up"]) - float(cv["inv_dn"])) / length) if length > 0 else 0.0
        nb = max(1, int(cv.get("barrels") or 1))
        span = float(cv.get("span") or cv.get("rise") or 0.0)
        width = nb * span
        for k, (end, key) in enumerate((("up", "inv_up"), ("dn", "inv_dn"))):
            if seat[k] and not guesses:
                continue
            inv = float(cv[key])
            for b, ((u, d), r) in enumerate(zip(gis, rows), 1):
                cm = float(r["cell_min_" + end])
                if inv > cm - thr:
                    continue
                e, o = (u, d) if end == "up" else (d, u)
                out.append({"name": c["name"], "barrel": b, "end": end,
                            "from": [float(v) for v in e], "toward": [float(v) for v in o],
                            "bed0": inv, "slope": slope, "width": width,
                            "crown": inv + float(cv.get("rise") or 0.0), "cell_min": cm,
                            "below": round(cm - inv, 3), "guess": bool(seat[k])})
    return out


def _bed(n, s):
    """Graded bed at distance s beyond the barrel end (inlet rises upstream, outlet falls)."""
    return n["bed0"] + (n["slope"] * s if n["end"] == "up" else -n["slope"] * s)


def cut(terrain_tif, notches, cell, tcell, max_cells=NOTCH_MAX_CELLS, side=NOTCH_SIDE):
    """Burn the notches into the GeoTIFF (in place). Each notch gets 'length', 'cut_max',
    'cut_mean', 'volume', 'cells' (terrain cells lowered) and 'polygon' (outline, model CRS)."""
    from osgeo import gdal
    ds = gdal.Open(terrain_tif, gdal.GA_Update)
    if ds is None:
        raise RuntimeError("culvert notches: cannot open {} for update".format(terrain_tif))
    gt = ds.GetGeoTransform()
    band = ds.GetRasterBand(1)
    nd = band.GetNoDataValue()
    x0, px, y0, py = gt[0], gt[1], gt[3], -gt[5]
    nx, ny = ds.RasterXSize, ds.RasterYSize
    smax = float(max_cells) * float(cell)
    for n in notches:
        e = np.asarray(n["from"], float)
        o = np.asarray(n["toward"], float)
        L = float(np.hypot(*(e - o))) or 1.0
        dirn = (e - o) / L
        perp = np.array([-dirn[1], dirn[0]])
        w2 = 0.5 * max(float(n["width"]), float(tcell))
        # how far out: the centre-line ground first at or below the graded bed
        far = e + smax * dirn
        depth_pad = 10.0 * float(tcell)
        lo = np.minimum(e, far) - (w2 + depth_pad)
        hi = np.maximum(e, far) + (w2 + depth_pad)
        c0 = max(0, int(math.floor((lo[0] - x0) / px)))
        c1 = min(nx, int(math.ceil((hi[0] - x0) / px)))
        r0 = max(0, int(math.floor((y0 - hi[1]) / py)))
        r1 = min(ny, int(math.ceil((y0 - lo[1]) / py)))
        n.update(length=0.0, cut_max=0.0, cut_mean=0.0, volume=0.0, cells=0, polygon=None)
        if c1 <= c0 or r1 <= r0:
            continue
        z = band.ReadAsArray(c0, r0, c1 - c0, r1 - r0).astype(float)
        bad = ~np.isfinite(z) | ((z == nd) if nd is not None else False)
        xs = x0 + (np.arange(c0, c1) + 0.5) * px
        ys = y0 - (np.arange(r0, r1) + 0.5) * py
        X, Y = np.meshgrid(xs, ys)
        dx, dy = X - e[0], Y - e[1]
        s = dx * dirn[0] + dy * dirn[1]
        t = np.abs(dx * perp[0] + dy * perp[1])
        # centre line: stop where the ground reaches the bed
        ss = np.arange(0.0, smax + 0.5 * tcell, float(tcell))
        cc = np.clip(((e[0] + ss * dirn[0]) - x0) / px - c0, 0, c1 - c0 - 1).astype(int)
        rr = np.clip((y0 - (e[1] + ss * dirn[1])) / py - r0, 0, r1 - r0 - 1).astype(int)
        zc = z[rr, cc]
        bedc = np.array([_bed(n, v) for v in ss])
        reach = np.nonzero((zc <= bedc) & np.isfinite(zc))[0]
        # a level apron at the invert first (one terrain cell), then the grade or ramp
        apron = float(tcell)
        sa = np.maximum(0.0, s - apron)
        if len(reach):
            # an existing ditch within reach: the graded bed runs out to it
            send = max(float(ss[reach[0]]), float(tcell))
            bed = n["bed0"] + (n["slope"] * sa if n["end"] == "up" else -n["slope"] * sa)
        else:
            # none: a ramp from the invert up to the lowest centre-line ground within reach
            # (the farthest of equal lows), so the cut fades out instead of deepening
            fz = np.where(np.isfinite(zc), zc, np.inf)
            k = int(len(fz) - 1 - np.argmin(fz[::-1]))
            send = max(float(ss[k]), float(tcell))
            ztop = float(fz[k]) if np.isfinite(fz[k]) else n["bed0"]
            bed = n["bed0"] + (ztop - n["bed0"]) * np.clip(sa, 0.0, send) / send
        send += apron
        n["shape"] = "graded to a ditch" if len(reach) else "ramp to ground"
        zcut = bed + np.maximum(0.0, t - w2) / float(side)
        inside = (s >= -0.5 * float(tcell)) & (s <= send) & ~bad
        # behind the end (the road fill side) nothing above the crown is cut
        lower = inside & (zcut < z) & ((s >= 0) | (z <= n["crown"] + 1e-6))
        if not lower.any():
            continue
        dz = np.where(lower, z - zcut, 0.0)
        z2 = np.where(lower, zcut, z)
        band.WriteArray(z2.astype(np.float32), c0, r0)
        n.update(length=round(send, 1), cut_max=round(float(dz.max()), 3),
                 cut_mean=round(float(dz[lower].mean()), 3),
                 volume=round(float(dz.sum()) * px * py, 1), cells=int(lower.sum()))
        a, b = e - perp * w2, e + perp * w2
        ce = e + send * dirn
        n["polygon"] = [list(map(float, p)) for p in
                        (a, b, ce + perp * w2, ce - perp * w2, a)]
    band.FlushCache()
    ds = None
    return notches


def write_geojson(path, notches, crs=None):
    import json
    feats = [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [n["polygon"]]},
              "properties": {k: n[k] for k in ("name", "barrel", "end", "bed0", "below", "length",
                                               "cut_max", "cut_mean", "volume", "cells",
                                               "guess")}}
             for n in notches if n.get("polygon")]
    doc = {"type": "FeatureCollection", "name": "culvert_notches", "features": feats}
    if crs:
        doc["crs"] = {"type": "name", "properties": {"name": crs}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    return len(feats)
