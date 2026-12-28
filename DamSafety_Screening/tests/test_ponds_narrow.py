"""Screening 0.85.0: a dam at the end of a long, narrow reservoir is an embankment pond (core/ponds.py).

Up to 0.84 the impounded arc was measured only as a compass angle from the middle of the water, so such a
dam filled a part of one 22.5 degree sector, the valley sides decided that sector, and the pond became a
'natural depression' or a 'dugout', often with no_flood = True ("the water sits in a hole").

The synthetic set (_pond_shapes.py): dams of 2.5 to 8 m across valleys with gentle to steep sides and
pools 1 to 15 times longer than wide, each in 9 orientations; and the water no dam holds: dugouts,
natural depressions, long sloughs, a road fill across a slough.

Run: python3 tests/test_ponds_narrow.py            (no QGIS needed; prints the class table)
     python3 tests/test_ponds_narrow.py table      (the table only, no checks)
"""
import collections
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _optional  # noqa: E402
_optional.need("scipy", "reservoir fill / storage")

import _pond_shapes as sh  # noqa: E402
from core import ponds as pd  # noqa: E402

CHECK = "table" not in sys.argv[1:]
SHORT = {pd.T_EMBANKMENT: "embankment", pd.T_DUGOUT: "dugout", pd.T_DEPRESSION: "depression"}


def survey(maker, **kw):
    """[(azimuth, result, dem, water)] of one shape in every orientation."""
    out = []
    for az in sh.AZIMUTHS:
        dem, water, other = maker(az=az, **kw)
        out.append((az, pd.analyze_pond(dem, water, kw.get("cell", 2.0), other=other), dem, water))
    return out


def tally(rows):
    c = collections.Counter(SHORT[r.pond_type] + (" NO FLOOD" if r.no_flood else "") for _a, r, _d, _w in rows)
    return ", ".join("{} {}".format(n, k) for k, n in sorted(c.items()))


# ---------------------------------------------------------------- the dams
print("dam h, side slope, pool length / width: classes over {} orientations".format(len(sh.AZIMUTHS)))
n_dams = n_wrong = n_run = 0
for side in (0.06, 0.15, 0.35):
    for h in (2.5, 4.0, 8.0):
        for aspect in (1, 3, 5, 10, 15):
            acres = sh.width_at_dam(h, side) ** 2 * aspect / 2.0 / 4046.86
            if acres > 40.0:                                    # over the size tool 16 looks at
                continue
            cell = 2.0 if acres < 6.0 else 3.0
            rows = survey(sh.valley_dam, h=h, side=side, aspect=aspect, cell=cell)
            print("  {:3.1f} m  {:4.0%}  {:2d}   {}".format(h, side, aspect, tally(rows)))
            for az, r, dem, water in rows:
                n_dams += 1
                n_wrong += r.pond_type != pd.T_EMBANKMENT
                if not CHECK:
                    continue
                at = (h, side, aspect, az, r.pond_type, r.arc_deg, r.notes)
                assert not r.no_flood, at                       # the dangerous output: never for a dam
                assert r.pond_type == pd.T_EMBANKMENT, at
                assert r.breach_rc is not None and r.flow_az is not None, at
                # most of the water's height over the toe, in every orientation
                assert r.head_m > 0.65 * (h - 1.0), (r.head_m, at)
                if r.arc_deg < 45.0:                            # found from its own shore
                    n_run += 1
                    assert r.confidence == "low" and any("long, narrow reservoir" in n for n in r.notes), at
                    assert -0.4 < r.crest_m - (100.0 + h) < 0.1, (r.crest_m, at)
                    fall = (h - 1.0) / (aspect * sh.width_at_dam(h, side)) * 30.0     # the bed to the toe
                    assert -fall - 0.3 < r.ground_m - 100.0 < 1.1, (r.ground_m, fall, at)
                    turn = abs((r.flow_az - az + 180.0) % 360.0 - 180.0)
                    assert turn < 40.0, (r.flow_az, at)
                    assert dem[r.breach_rc] > r.pool_m and not water[r.breach_rc], at
                    assert 4.0 < r.crest_len_m < 1.3 * sh.width_at_dam(h, side) + 6.0 * cell, (r.crest_len_m, at)
print("  {} dams, {} not an embankment pond, {} found from their own shore".format(n_dams, n_wrong, n_run))
if CHECK:
    assert n_run > 200 and not n_wrong, (n_run, n_wrong)

# the same dams with LiDAR noise, a bend, little freeboard, a flat face, or coarse cells
for name, kw in (("noise 0.1 m", dict(noise=0.1)), ("a bent valley", dict(bend=60.0)),
                 ("freeboard 0.3 m", dict(fb=0.3)), ("faces of 5 : 1", dict(face=5.0)), ("5 m cells", dict(cell=5.0))):
    rows = survey(sh.valley_dam, **dict(dict(h=4.0, side=0.15, aspect=10), **kw))
    print("  4.0 m   15%  10   {}: {}".format(name, tally(rows)))
    assert not CHECK or all(r.pond_type == pd.T_EMBANKMENT and not r.no_flood for _a, r, _d, _w in rows), name

# ---------------------------------------------------------------- the water no dam holds
D, N, E = pd.T_DUGOUT, pd.T_DEPRESSION, pd.T_EMBANKMENT
strip = dict(length=90.0, width=20.0)
slough = dict(length=400.0, width=30.0, depth=1.0, bank=0.05)
# (name, maker, shape, type, no_flood: True / False / None = as the lowest rims fall)
NEGATIVES = [
    ("dugout, round", sh.hole, dict(), D, True),
    ("dugout, round, on a 3 % field", sh.hole, dict(tilt=0.03), D, True),
    ("dugout, 90 x 20 m", sh.hole, strip, D, True),
    ("dugout, 90 x 20 m, across a 3 % field", sh.hole, dict(strip, tilt=0.03, tilt_az=90.0), D, True),
    ("dugout, 200 x 15 m", sh.hole, dict(length=200.0, width=15.0), D, True),
    ("dugout, 90 x 20 m, spoil on one side", sh.hole, dict(strip, berm=2.0, berm_side=True), D, True),
    ("dugout, 1 m spoil rim", sh.hole, dict(berm=1.0), D, False),
    ("depression, round", sh.hole, dict(depth=1.0, bank=0.05), N, True),
    ("depression, 200 x 60 m", sh.hole, dict(length=200.0, width=60.0, depth=1.0, bank=0.05), N, True),
    ("depression, 100 m, on a 3 % hillside", sh.hole, dict(length=100.0, width=100.0, depth=1.0, bank=0.05, tilt=0.03), N, None),
    ("depression, 100 m, on an 8 % hillside", sh.hole, dict(length=100.0, width=100.0, depth=1.0, bank=0.05, tilt=0.08), N, None),
    ("slough, 400 x 30 m", sh.hole, slough, N, True),
    ("slough, 400 x 30 m, across a 3 % field", sh.hole, dict(slough, tilt=0.03, tilt_az=90.0), N, True),
    ("slough, 800 x 30 m, bent", sh.hole, dict(length=800.0, width=30.0, depth=1.5, bank=0.08, bend=60.0), N, True),
    ("slough, 400 x 30 m, steep banks", sh.hole, dict(length=400.0, width=30.0, depth=2.0, bank=0.35), D, True),
    ("road across a slough, water on both sides", sh.road_fill, dict(), N, None),
    ("road across a slough, far side not mapped", sh.road_fill, dict(mapped=False), N, None),
    ("road across a slough, 0.6 m ditches", sh.road_fill, dict(ditch=0.6), N, None),
    ("road across a slough, far side dry, 0.2 m lower", sh.road_fill, dict(dry_drop=0.2), N, None),
    # these do hold water above lower ground, whatever they are called: never 'no breach flood'
    ("road across a slough, far side dry, 1.0 m lower", sh.road_fill, dict(dry_drop=1.0), E, False),
    ("slough beside a river cut", sh.beside_cut, dict(), E, False),
]
print("water no dam holds")
for noise in (0.0, 0.1):
    for name, maker, kw, kind, dry in NEGATIVES:
        rows = survey(maker, noise=noise, **kw)
        print("  {:50s} {}{}".format(name, tally(rows), "   (noise {:g} m)".format(noise) if noise else ""))
        if CHECK:
            for az, r, _d, _w in rows:
                assert r.pond_type == kind, (name, noise, az, r.pond_type, r.arc_deg, r.notes)
                assert dry is None or r.no_flood == dry, (name, noise, az, r.no_flood_reason)

if CHECK:
    # ------------------------------------------------------------ the two banks of a narrow pond are not one run
    for width in (2, 3, 4):
        dem = np.full((80, 81 + width), 101.0)
        water = np.zeros(dem.shape, bool)
        water[10:70, 40:40 + width] = True
        dem[water] = 100.0
        dem[39:41, :34] = dem[39:41, 46 + width:] = 97.0            # a 4 m gap in the ground on each side
        p = pd.PondParams()
        prof = pd._profile(dem, water, None, 2.0, (39.5, 39.5 + width / 2.0), p)
        runs = pd._shore_runs(dem, water, None, 2.0, 100.0, prof, p)
        assert len(runs) == 2 and all(r["len_m"] < p.min_run_m for r in runs), (width, [r["len_m"] for r in runs])
        r = pd.analyze_pond(dem, water, 2.0)
        assert r.pond_type != E, (width, r.notes)
    # nor joined round its end: 4 m wide low ground on each side, from past the end to well down the banks
    for width in (2, 3, 4, 6):
        for row in range(0, 24):
            for skew in (-1, 0, 2):
                dem = np.full((80, 81 + width), 101.0)
                water = np.zeros(dem.shape, bool)
                water[10:70, 40:40 + width] = True
                dem[water] = 100.0
                dem[row:row + 2, :37] = dem[max(row + skew, 0):row + skew + 2, 42 + width:] = 97.0
                r = pd.analyze_pond(dem, water, 2.0)
                assert not any("a dam at the end of a long, narrow reservoir" in n for n in r.notes), (width, row, skew, r.notes)
    # but low ground all round the end is one stretch
    for width in (3, 4, 6):
        dem = np.full((80, 81 + width), 101.0)
        water = np.zeros(dem.shape, bool)
        water[10:70, 40:40 + width] = True
        dem[water] = 100.0
        dem[:5] = 97.0
        r = pd.analyze_pond(dem, water, 2.0)
        assert r.pond_type == E and not r.no_flood, (width, r.notes)
    # water below the pool, or with no DEM value, is still not a bridge between the two banks
    for wval in (97.0, np.nan):
        for width in (2, 3, 4):
            dem = np.full((80, 81 + width), 101.0)
            water = np.zeros(dem.shape, bool)
            water[10:70, 40:40 + width] = True
            dem[water] = wval
            dem[39:41, :34] = dem[39:41, 46 + width:] = 97.0
            p = pd.PondParams()
            prof = pd._profile(dem, water, None, 2.0, (39.5, 39.5 + width / 2.0), p)
            runs = pd._shore_runs(dem, water, None, 2.0, 100.0, prof, p)
            assert len(runs) == 2 and all(r["len_m"] < p.min_run_m for r in runs), (wval, width, [r["len_m"] for r in runs])
    # a nodata pixel on the foot of a continuous dam does not split the shore into stretches too short to keep
    dem, water, _o = sh.valley_dam(h=2.5, aspect=5, side=0.35, az=0.0)
    r = pd.analyze_pond(dem, water, 2.0)
    assert r.pond_type == E and not r.no_flood, r.notes
    p = pd.PondParams()
    centre = (float(np.nonzero(water)[0].mean()), float(np.nonzero(water)[1].mean()))
    runs = pd._shore_runs(dem, water, None, 2.0, r.pool_m, pd._profile(dem, water, None, 2.0, centre, p), p)
    assert len(runs) == 1 and runs[0]["len_m"] >= max(p.min_run_m, 6.0), [x["len_m"] for x in runs]
    for hole in ((48, 45), (48, 46)):                               # on the foot link between two shore hits
        d = dem.copy()
        d[hole] = np.nan
        r = pd.analyze_pond(d, water, 2.0)
        assert r.pond_type == E and not r.no_flood, (hole, r.notes)
        runs = pd._shore_runs(d, water, None, 2.0, r.pool_m, pd._profile(d, water, None, 2.0, centre, p), p)
        assert len(runs) == 1 and runs[0]["len_m"] >= max(p.min_run_m, 6.0), (hole, [x["len_m"] for x in runs])
    # a mapped creek from the toe down the valley, below the pool, does not split the dam
    for left, right in ((44, 46), (43, 47), (45, 47)):
        creek = np.zeros(dem.shape, bool)
        creek[:50, left:right] = True
        d = dem.copy()
        d[creek] -= 0.3
        r = pd.analyze_pond(d, water, 2.0, other=creek)
        assert r.pond_type == E and not r.no_flood and r.height_m > 2.4, (left, right, r.height_m, r.notes)
    # a hole in the terrain over the pond's own water at the dam hides neither the dam nor its volume
    for h, side in ((2.5, 0.35), (4.0, 0.15)):
        z, pond, _o = sh.valley_dam(h=h, aspect=5, side=side, az=0.0)
        whole = pd.analyze_pond(z, pond, 2.0)
        for n in (6, 13, 25):
            d = z.copy()
            d[pond & (np.arange(z.shape[0])[:, None] < np.nonzero(pond)[0].min() + n)] = np.nan
            r = pd.analyze_pond(d, pond, 2.0)
            assert r.pond_type == E and not r.no_flood, (h, n, r.pond_type, r.no_flood_reason)
            assert abs(r.above_grade_m3 / whole.above_grade_m3 - 1.0) < 0.01, (h, n, r.above_grade_m3)
            assert any("has no terrain height" in x for x in r.notes), r.notes
        assert not any("has no terrain height" in x for x in whole.notes), whole.notes
    # the pond's own water without a DEM value does not join the two banks of a narrow pond
    for width, row, skew in ((4, 18, 2), (5, 18, 2), (6, 16, 1)):
        d = np.full((80, 81 + width), 101.0)
        pond = np.zeros(d.shape, bool)
        pond[10:70, 40:40 + width] = True
        d[pond] = 100.0
        d[row:row + 2, :39] = d[row + skew:row + skew + 2, 40 + width:] = 97.0
        d[10:24, 40:40 + width] = np.nan
        r = pd.analyze_pond(d, pond, 2.0)
        assert r.pond_type != E, (width, row, r.notes)
    # other water over the whole foot leaves no toe to read there: no stretch is long enough
    other = np.zeros(dem.shape, bool)
    other[47:50, 40:53] = True                                      # other water across the dam foot
    other &= ~water
    d = dem.copy()
    d[other] = 96.0
    runs = pd._shore_runs(d, water, other, 2.0, 101.5, pd._profile(d, water, other, 2.0, centre, p), p)
    assert all(x["len_m"] < p.min_run_m for x in runs), [x["len_m"] for x in runs]
    r = pd.analyze_pond(d, water, 2.0, other=other)
    assert r.pond_type != E, r.notes
    # high ground next to a nodata cell still ends the stretch: the two low spots stay apart
    width, row, skew = 3, 10, 2
    dem = np.full((80, 81 + width), 101.0)
    water = np.zeros(dem.shape, bool)
    water[10:70, 40:40 + width] = True
    dem[water] = 100.0
    dem[row:row + 2, :37] = dem[max(row + skew, 0):row + skew + 2, 42 + width:] = 97.0
    r = pd.analyze_pond(dem, water, 2.0)
    assert r.pond_type != E, r.notes
    d = dem.copy()
    d[11, 44] = np.nan                                              # nodata beside the high ground between the low spots
    r = pd.analyze_pond(d, water, 2.0)
    assert r.pond_type != E, r.notes
    assert not any("a dam at the end of a long, narrow reservoir" in n for n in r.notes), r.notes
    p = pd.PondParams()
    centre = (float(np.nonzero(water)[0].mean()), float(np.nonzero(water)[1].mean()))
    runs = pd._shore_runs(d, water, None, 2.0, 100.0, pd._profile(d, water, None, 2.0, centre, p), p)
    assert all(x["len_m"] < p.min_run_m for x in runs), [x["len_m"] for x in runs]
    # dry ground beside water is not wet: other water next to the foot does not split a continuous dam
    dem, water, _o = sh.valley_dam(h=2.5, aspect=5, side=0.35, az=0.0)
    r = pd.analyze_pond(dem, water, 2.0)
    assert r.pond_type == E and not r.no_flood, r.notes
    other = np.zeros(dem.shape, bool)
    other[50, 43] = True                                           # beside the foot, not on the low toe
    d = dem.copy()
    d[other] = r.pool_m
    rr = pd.analyze_pond(d, water, 2.0, other=other)
    assert rr.pond_type == E and not rr.no_flood, rr.notes
    centre = (float(np.nonzero(water)[0].mean()), float(np.nonzero(water)[1].mean()))
    runs = pd._shore_runs(d, water, other, 2.0, r.pool_m, pd._profile(d, water, other, 2.0, centre, p), p)
    assert len(runs) == 1 and runs[0]["len_m"] >= max(p.min_run_m, 6.0), [x["len_m"] for x in runs]
    # dry ground next to pool-level or lower water keeps that dry cell's own height
    for cell, wval in (((50, 53), r.pool_m), ((49, 51), r.pool_m - 2.0)):
        other = np.zeros(dem.shape, bool)
        other[cell] = True
        d = dem.copy()
        d[other] = wval
        runs = pd._shore_runs(d, water, other, 2.0, r.pool_m, pd._profile(d, water, other, 2.0, centre, p), p)
        assert all(x["len_m"] < 10.0 for x in runs), (cell, wval, [x["len_m"] for x in runs])
        rr = pd.analyze_pond(d, water, 2.0, other=other)
        assert rr.pond_type == E and not rr.no_flood, (cell, wval, rr.notes)
    # ------------------------------------------------------------ DWR lists the long reservoir as a dugout
    dem, water, _o = sh.valley_dam(h=4.0, aspect=15, az=0.0)
    r = pd.analyze_pond(dem, water, 2.0, dwr_dugout="9001")
    assert r.pond_type == D and not r.no_flood and r.confidence == "low", (r.no_flood_reason, r.notes)
    assert any("DWR lists it" in n and "narrow reservoir" in n for n in r.notes), r.notes
    # an 'excavated' word in the layer does not hide the dam either
    r = pd.analyze_pond(dem, water, 2.0, excavated_hint=True)
    assert r.pond_type == E and not r.no_flood
    # min_run_m is the engineer's value: with a longer one the type stays, but water is still held
    r = pd.analyze_pond(dem, water, 2.0, pd.PondParams(min_run_m=1000.0))
    assert r.pond_type == N and not r.no_flood and r.confidence == "low" and r.height_m > 1.0, r.no_flood_reason
    print("OK")
