"""Synthetic ground for the pond rule (core/ponds.py): valley dams with round to very long
reservoirs, and water bodies that no dam holds. Used by test_ponds_narrow.py.

Every maker returns (dem, water, other): metres, `water` / `other` boolean (`other` may be None).
`az` turns the whole scene (degrees clockwise from north). Pure numpy / scipy, no QGIS."""
import math

import numpy as np
from scipy import ndimage as ndi

AZIMUTHS = (0.0, 11.0, 22.5, 34.0, 45.0, 101.0, 180.0, 236.0, 303.0)


def _axes(box, az, cell):
    """(u, v): metres along `az` and to its right, on a north-up grid that holds the turned box
    (u0, u1, v0, v1)."""
    a = math.radians(az)
    su, cu = math.sin(a), math.cos(a)
    cor = [(u * su + v * cu, u * cu - v * su) for u in box[:2] for v in box[2:]]
    x0, x1 = min(c[0] for c in cor), max(c[0] for c in cor)
    y0, y1 = min(c[1] for c in cor), max(c[1] for c in cor)
    x = np.arange(x0 + cell / 2, x1, cell)
    y = np.arange(y1 - cell / 2, y0, -cell)
    X, Y = np.meshgrid(x, y)
    return X * su + Y * cu, X * cu - Y * su


def _finish(z, water, noise, seed, other=None):
    if noise:                                           # LiDAR noise on the ground, not on flat water
        n = np.random.default_rng(seed).normal(0.0, noise, z.shape)
        wet = water if other is None else water | other
        z = np.where(wet, z, z + n)
    return z, water, other


def _body(z, pool, seed_mask):
    """The connected part of z < pool that touches seed_mask."""
    lab, _ = ndi.label(z < pool)
    ids = np.unique(lab[seed_mask & (z < pool)])
    return np.isin(lab, ids[ids > 0])


def width_at_dam(h, side, floor=10.0, fb=1.0):
    """Width of the pool along the dam of valley_dam."""
    return floor + 2.0 * (h - fb) / side


def valley_dam(h=4.0, aspect=5.0, side=0.15, az=0.0, cell=2.0, floor=10.0, fb=1.0, face=2.5, crest_w=4.0,
               bend=0.0, noise=0.0, seed=1, pad=80.0):
    """A dam `h` m high across a valley with sides rising `side` m per m; freeboard `fb`; the pool is
    `aspect` times longer than it is wide at the dam. `face`: run per 1 of rise of the dam's faces.
    `bend`: sideways swing of the valley (m) over the pool's length. az = the way the valley falls."""
    w = width_at_dam(h, side, floor, fb)
    length = aspect * w
    reach = w / 2 + fb / side + abs(bend) + pad
    u, v = _axes((-length - pad, pad + h * face + 20.0, -reach, reach), az, cell)
    v = v - bend * np.sin(np.pi * np.clip(-u / length, 0.0, 1.2))      # straight at the dam's own line
    bed = 100.0 - u * (h - fb) / length
    ground = bed + side * np.maximum(np.abs(v) - floor / 2, 0.0)
    pool, crest = 100.0 + h - fb, 100.0 + h
    dam = crest - np.maximum(np.abs(u) - crest_w / 2, 0.0) / face
    z = np.maximum(ground, dam)
    water = _body(z, pool, (np.abs(v) < floor / 2 + cell) & (u < 0) & (u > -length / 2))
    z = np.where(water, pool, z)
    return _finish(z, water, noise, seed)


def _capsule(u, v, length, width):
    """Distance outside a round-ended strip `length` x `width` (negative inside)."""
    half = max(length - width, 0.0) / 2.0
    return np.hypot(np.maximum(np.abs(u) - half, 0.0), v) - width / 2.0


def hole(length=30.0, width=30.0, depth=3.0, bank=0.5, az=0.0, cell=2.0, tilt=0.0, tilt_az=0.0, berm=0.0,
         berm_side=False, bend=0.0, noise=0.0, seed=1, pad=80.0):
    """Water in a hole: `depth` m from the ground down to the pool, banks of `bank` m per m, on a field
    that falls `tilt` m per m towards tilt_az (from the long axis). Steep banks = a dugout, gentle ones
    = a natural depression or a long slough. `berm`: a spoil bank this high on the ground, all round
    or (berm_side) on one long side."""
    rl, rw = length / 2 + depth / bank + pad, width / 2 + depth / bank + pad + abs(bend)
    u, v = _axes((-rl, rl, -rw, rw), az, cell)
    t = math.radians(tilt_az)
    field = 100.0 - tilt * (u * math.cos(t) + v * math.sin(t))
    vb = v - bend * np.sin(np.pi * u / length)
    d = _capsule(u, vb, length, width)
    pool = 100.0 - depth
    if berm:
        top = depth / bank + 6.0
        b = np.clip(berm - np.maximum(np.abs(d - top) - 2.0, 0.0) / 3.0, 0.0, None)
        field = field + (np.where(vb > 0, b, 0.0) if berm_side else b)
    z = np.minimum(field, pool + np.maximum(d, 0.0) * bank)
    water = d < 0
    z = np.where(water, pool, z)
    return _finish(z, water, noise, seed)


def road_fill(length=400.0, width=40.0, bank=0.05, az=0.0, cell=2.0, dry_drop=None, ditch=0.0, mapped=True,
              noise=0.0, seed=1, pad=80.0):
    """A road (6 m wide top, 2.5 m over the water) across a long slough. The water north of it is the
    body; south of it the slough goes on: water at the same level (`mapped`: known as another water
    body), or, with dry_drop, a dry bed that many metres UNDER the water (the road then holds water).
    `ditch`: a road ditch on both sides, this deep below the ground, where the land is dry."""
    rl, rw = length / 2 + pad, width / 2 + 2.0 / bank + 40.0
    u, v = _axes((-rl, rl, -rw, rw), az, cell)
    pool = 100.0
    d = _capsule(u, v, length, width)
    z = pool + np.minimum(np.maximum(d, 0.0) * bank, 2.0)
    wet = d < 0
    south = wet & (u > 0)
    z = np.where(wet, pool, z)
    if dry_drop is not None:
        z = np.where(south, pool - dry_drop, z)
    off = np.abs(u)
    if ditch:
        z = np.where((off > 11.0) & (off < 15.0) & ~wet, z - ditch, z)
    road = pool + 2.5 - np.maximum(off - 3.0, 0.0) / 2.5
    z = np.maximum(z, road)
    water = wet & (u < 0) & (z <= pool)
    other = (wet & (u > 0) & (z <= pool)) if (dry_drop is None and mapped) else None
    return _finish(z, water, noise, seed, other)


def beside_cut(length=300.0, width=30.0, gap=15.0, cut=4.0, az=0.0, cell=2.0, depth=1.0, bank=0.05, noise=0.0,
               seed=1, pad=80.0):
    """A hole (as `hole`) with a river cut or deep ditch along part of one side, `gap` m from the
    water and `cut` m below the ground: natural ground, but water really stands above the cut's bed."""
    rl, rw = length / 2 + depth / bank + pad, width / 2 + depth / bank + pad
    u, v = _axes((-rl, rl, -rw, rw), az, cell)
    d = _capsule(u, v, length, width)
    pool = 100.0 - depth
    z = np.minimum(100.0, pool + np.maximum(d, 0.0) * bank)
    bank2 = np.clip((v - width / 2 - gap) / 2.0, 0.0, cut)            # 2H:1V down to a flat bed
    z = np.where(np.abs(u) < length / 4, np.minimum(z, 100.0 - bank2), z)
    water = d < 0
    z = np.where(water, pool, z)
    return _finish(z, water, noise, seed)
