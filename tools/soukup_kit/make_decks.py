#!/usr/bin/env python3
"""Build synthetic Boann / LISFLOOD-FP decks for the Soukup steep-to-flat timing question.

Geometry, in along-valley (s) and across-valley (n) metres:
  valley   0 <= s <= 8 km : 200 m wide flat-bottomed channel falling 1.0 %, side banks rising 20 %
  plain    8 <= s <= 24 km: 4 km wide plain falling 0.25 % down-valley, rising 0.2 % away from the axis
  walls    everywhere else, 280 m above the plain (closed domain: no water leaves, as at Soukup)
The real Soukup breach hydrograph enters as point sources across the valley head (s = 100 m).
Manning n 0.05, arrival depth 0.1 ft (0.0305 m), as in the Soukup decks.

Deck kinds:
  strip    the plain is also 200 m wide: a 2D copy of the 1D test in proto1d.py (checks Boann
           against the numpy prototypes)
  valley   the full valley-onto-plain layout, built at each --angles rotation to the grid, so that
           any grid-orientation effect in a solver shows up as a change with the angle
  ravine   (round 4) a steep winding ravine: a 40 m channel cut 3 m into a 500 m wide ravine floor,
           meandering +-RAV_AMP on a RAV_WAVE wavelength (bends of about 50 m radius), with 2 m drops
           every 600 m; then the plain. Variants: ravine_bd (bends and drops), ravine_b (bends, the same
           total fall as a smooth slope), ravine_d (straight, with drops). --ravine-kinds picks them.
  meander  the same plain, but the ravine is an 800 m wide valley floor with a 60 m channel cut 2 m
           into it, meandering +-200 m on a 1 km wavelength: tests whether a solver throws water
           over the banks at bends and stores it on the valley floor (--meander-angles 0 45)

usage:  python3 make_decks.py --dx 8 --angles 0 30 45 --hours 24 --out decks
"""
import argparse
import csv
import json
import math
import os

import numpy as np

FT = 0.3048
HERE = os.path.dirname(os.path.abspath(__file__))
L_VALLEY, L_TOTAL = 8000.0, 24000.0
HALF_CH = 100.0
HALF_PLAIN = 2000.0
WALL = 400.0
MEANDER_AMP, MEANDER_WAVE = 200.0, 1000.0      # m
MEANDER_HALF_CH, MEANDER_BANK, MEANDER_FLOOR = 30.0, 2.0, 400.0
RAV_AMP, RAV_WAVE = 120.0, 500.0               # m
RAV_HALF_CH, RAV_CUT, RAV_FLOOR = 20.0, 3.0, 250.0
RAV_SLOPE, RAV_DROP, RAV_STEP = 0.010, 2.0, 600.0


def ravine_z0(s, drops):
    """Ravine floor long profile; with drops, 2 m steps every 600 m on a 1 % slope, without them a
    smooth slope with the same total fall over the ravine."""
    if drops:
        return 200.0 - RAV_SLOPE * s - RAV_DROP * np.floor(np.clip(s, 0.0, L_VALLEY - 1.0) / RAV_STEP)
    fall = RAV_SLOPE * L_VALLEY + RAV_DROP * np.floor((L_VALLEY - 1.0) / RAV_STEP)
    return 200.0 - fall / L_VALLEY * s


def bed(s, n, kind):
    """Bed elevation (m) at along/across coordinates."""
    an = np.abs(n)
    half = HALF_CH if kind == "strip" else HALF_PLAIN
    zv = 200.0 - 0.010 * s + np.minimum(np.maximum(an - HALF_CH, 0.0) * 0.20, 60.0)
    zp = 120.0 - 0.0025 * (s - L_VALLEY) + 0.002 * an
    if kind == "strip":
        zp = 120.0 - 0.0025 * (s - L_VALLEY) + np.minimum(np.maximum(an - HALF_CH, 0.0) * 0.20, 60.0)
    vhalf = HALF_CH + 300.0
    if kind == "meander":
        # a 60 m channel cut 2 m into a 800 m wide valley floor, meandering +-200 m with a 1 km
        # wavelength; the floor rises 0.2 % away from the axis and its walls rise 20 %
        d = np.abs(n - channel_axis(s))
        zv = (200.0 - 0.010 * s + np.where(d <= MEANDER_HALF_CH, 0.0, MEANDER_BANK) + 0.002 * an
              + np.minimum(np.maximum(an - MEANDER_FLOOR, 0.0) * 0.20, 60.0))
        vhalf = MEANDER_FLOOR + 300.0
    if kind.startswith("ravine"):
        drops = kind in ("ravine_bd", "ravine_d")
        d = np.abs(n - channel_axis(s, kind))
        z0 = ravine_z0(s, drops)
        zv = (z0 - np.where(d <= RAV_HALF_CH, RAV_CUT, 0.0) + 0.005 * np.maximum(d - RAV_HALF_CH, 0.0)
              + np.minimum(np.maximum(an - RAV_FLOOR, 0.0) * 0.20, 60.0))
        zj = float(ravine_z0(np.array(L_VALLEY), drops)) - RAV_CUT
        zp = zj - 0.0025 * (s - L_VALLEY) + 0.002 * an
        vhalf = RAV_FLOOR + 300.0
    z = np.where(s <= L_VALLEY, zv, zp)
    inside = (s >= 0.0) & (s <= L_TOTAL) & (an <= np.where(s <= L_VALLEY, vhalf, half + 300.0))
    return np.where(inside, z, WALL)


def channel_axis(s, kind="meander"):
    """Across-valley offset of the meandering channel (0 on the plain and for the other kinds)."""
    if kind in ("ravine_bd", "ravine_b"):
        return np.where(s <= L_VALLEY, RAV_AMP * np.sin(2.0 * np.pi * s / RAV_WAVE), 0.0)
    if kind == "ravine_d":
        return np.zeros_like(s)
    return np.where(s <= L_VALLEY, MEANDER_AMP * np.sin(2.0 * np.pi * s / MEANDER_WAVE), 0.0)


def channel_mask(s, n, kind):
    if kind == "meander":
        return np.abs(n - channel_axis(s)) <= MEANDER_HALF_CH
    if kind.startswith("ravine"):
        return np.abs(n - channel_axis(s, kind)) <= RAV_HALF_CH
    return np.abs(n) < HALF_CH


def frame(kind, angle_deg, dx):
    """Grid size and the rotation: deck x, y (m from the lower-left corner) -> s, n."""
    a = math.radians(angle_deg)
    half = (HALF_CH if kind == "strip" else HALF_PLAIN) + 300.0 + 2 * dx
    corners = [(s, n) for s in (-200.0, L_TOTAL + 200.0) for n in (-half, half)]
    xs = [s * math.cos(a) - n * math.sin(a) for s, n in corners]
    ys = [s * math.sin(a) + n * math.cos(a) for s, n in corners]
    x0, y0 = min(xs), min(ys)
    ncols = int(math.ceil((max(xs) - x0) / dx))
    nrows = int(math.ceil((max(ys) - y0) / dx))
    return dict(kind=kind, angle=angle_deg, dx=dx, ncols=ncols, nrows=nrows, x0=x0, y0=y0)


def sn_grid(fr):
    """s, n of every cell centre; row 0 is the top (north) row, as in an .asc file."""
    a = math.radians(fr["angle"])
    dx = fr["dx"]
    x = fr["x0"] + (np.arange(fr["ncols"]) + 0.5) * dx
    y = fr["y0"] + (fr["nrows"] - np.arange(fr["nrows"]) - 0.5) * dx
    X, Y = np.meshgrid(x, y)
    s = X * math.cos(a) + Y * math.sin(a)
    n = -X * math.sin(a) + Y * math.cos(a)
    return s, n


def hydrograph():
    t, q = [], []
    with open(os.path.join(HERE, "breach_hydrograph.csv")) as f:
        for row in csv.DictReader(f):
            t.append(float(row["time_hr"]) * 3600.0)
            q.append(float(row["discharge_cfs"]) * FT ** 3)
    return t, q


def write_deck(folder, fr, hours, saveint=None, cfl=None):
    os.makedirs(folder, exist_ok=True)
    s, n = sn_grid(fr)
    z = bed(s, n, fr["kind"])
    dx = fr["dx"]
    with open(os.path.join(folder, "run.dem.asc"), "w") as f:
        f.write("ncols %d\nnrows %d\nxllcorner 0.0\nyllcorner 0.0\ncellsize %g\nNODATA_value -9999\n"
                % (fr["ncols"], fr["nrows"], dx))
        np.savetxt(f, z, fmt="%.3f")
    # inflow cells: the valley head, s in [100, 100 + max(dx, 4)), |n| < half channel
    src = np.argwhere((s >= 100.0) & (s < 100.0 + max(dx, 4.0)) & channel_mask(s, n, fr["kind"]))
    if src.size == 0:
        raise SystemExit("no inflow cells found")
    t, q = hydrograph()
    with open(os.path.join(folder, "run.bci"), "w") as f:
        for r, c in src:
            # LISFLOOD-FP point coordinates: x from the left edge, y from the bottom edge (cell centre)
            f.write("P %.3f %.3f QVAR breach\n" % ((c + 0.5) * dx, (fr["nrows"] - r - 0.5) * dx))
    with open(os.path.join(folder, "run.bdy"), "w") as f:
        f.write("breach hydrograph: m3/s / (cell size x %d inflow cells)\nbreach\n%d seconds\n" % (len(src), len(t)))
        for ti, qi in zip(t, q):
            f.write("%.6f %.4f\n" % (qi / (dx * len(src)), ti))
    sim = int(hours * 3600)
    with open(os.path.join(folder, "run.par"), "w") as f:
        f.write("# synthetic Soukup steep-to-flat deck (%s, %g deg, %g m)\nDEMfile run.dem.asc\nresroot run\n"
                "dirroot results\nsim_time %d\ninitial_tstep 10.000\nmassint 300\nsaveint %d\nbcifile run.bci\n"
                "bdyfile run.bdy\nacceleration\nhazard\nelevoff\ndepthoff\ninittm_depth 0.0305\nfpfric 0.0500\n"
                % (fr["kind"], fr["angle"], dx, sim, saveint or sim + 10))
    meta = dict(fr, hours=hours, l_valley=L_VALLEY, l_total=L_TOTAL, half_plain=HALF_PLAIN, inflow_cells=int(len(src)), cells=int(fr["ncols"] * fr["nrows"]),
                wet_capable=int((z < WALL).sum()))
    with open(os.path.join(folder, "deck.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dx", type=float, default=8.0)
    ap.add_argument("--angles", type=float, nargs="*", default=[0.0, 30.0, 45.0])
    ap.add_argument("--hours", type=float, default=24.0)
    ap.add_argument("--no-strip", action="store_true", help="skip the 200 m strip deck")
    ap.add_argument("--meander-angles", type=float, nargs="+", default=[0.0, 45.0])
    ap.add_argument("--no-meander", action="store_true", help="skip the meandering-ravine decks")
    ap.add_argument("--out", default="decks")
    ap.add_argument("--valley-km", type=float, help="length of the valley/ravine (default 8)")
    ap.add_argument("--total-km", type=float, help="length of valley + plain (default 24)")
    ap.add_argument("--plain-half", type=float, help="half width of the plain, m (default 2000)")
    ap.add_argument("--ravine-kinds", nargs="*", default=[], help="ravine_bd ravine_b ravine_d")
    ap.add_argument("--saveint", type=float, help="depth snapshot interval, s (default: none)")
    a = ap.parse_args()
    global L_VALLEY, L_TOTAL, HALF_PLAIN
    if a.valley_km:
        L_VALLEY = a.valley_km * 1000.0
    if a.total_km:
        L_TOTAL = a.total_km * 1000.0
    if a.plain_half:
        HALF_PLAIN = a.plain_half
    todo = [] if a.no_strip else [("strip", 0.0)]
    todo += [("valley", ang) for ang in a.angles]
    if not a.no_meander:
        todo += [("meander", ang) for ang in a.meander_angles]
    todo += [(k, 0.0) for k in a.ravine_kinds]
    for kind, ang in todo:
        name = "%s_%02d_dx%g" % (kind, int(ang), a.dx)
        meta = write_deck(os.path.join(a.out, name), frame(kind, ang, a.dx), a.hours, a.saveint)
        print("%-22s %5d x %-5d cells (%5.1f M), %d inflow cells" %
              (name, meta["ncols"], meta["nrows"], meta["cells"] / 1e6, meta["inflow_cells"]))


if __name__ == "__main__":
    main()
