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

Strip channel section (--strip-section, default "fit"; round 5, Dec 3 2026):
  The design strip section is a 200 m flat bottom (|n| <= 100 m) with 20 % banks. Sampling the bed at
  cell centres ("point", the round 1-4 behaviour) only represents that section when the channel edges
  fall on cell edges. With the default frame at dx 8 (and 16, 24, ...) a cell centre lands exactly on
  n = +-100 m, so that cell row is drawn as flat channel bottom: a 208 m channel with +2.4 % conveyance
  at the peak stage, and inflow over 24 cells (192 m). Aligning the grid instead (the Dec 3 "aligned"
  8 m deck) gives a 200 m bottom but loses the wetted 20 % bank wedge (-1.5 % conveyance), because an
  8 m bank cell rises 0.8-1.6 m, as much as the flood is deep.
  "fit" keeps every cell centre where it was and sets the elevation of the few cell rows whose
  footprint covers the channel edge or the wettable bank (|n| between 100 m and 100 + 1.5 / 0.2 m) so
  that the drawn section's panel conveyance  sum(h^5/3 dx)/n  and flow area match the analytic design
  section over stages 0.2-1.5 m above the channel bottom (least squares on the relative errors; area
  weighted 0.5). Each fitted row stays between the lowest and highest design bed under its footprint.
  All other rows are exactly as before, and the bed still falls 1 % / 0.25 % along s, so 2 m and 4 m
  decks change by at most a few cm on one or two rows per bank. The inflow is spread over exactly the
  design width: a cell straddling n = +-100 m gets the fraction of its width inside the channel
  (separate .bdy series "breach_wNNNN" for those cells).
  "mean" uses the exact cell-average of the design bed instead (kept for comparison), and "point"
  reproduces the round 1-4 decks byte for byte. Only the strip deck is affected; valley, meander and
  ravine decks are always point-sampled, so orientation sets (0/30/45 deg) stay like for like.
  section_check.py measures the written DEM's section (width, area, conveyance at a few stages) and
  compares it with the analytic design section; write_deck stores the result in deck.json.

usage:  python3 make_decks.py --dx 8 --angles 0 30 45 --hours 24 --out decks
"""
import argparse
import csv
import json
import math
import os
import sys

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
BANK_SLOPE, BANK_CAP = 0.20, 60.0              # strip / valley channel banks: 20 %, up to 60 m
STRIP_SECTION = "fit"                          # "fit" (default), "mean" or "point" (rounds 1-4)
FIT_STAGES = np.round(np.arange(0.20, 1.5001, 0.025), 3)   # m above the channel bottom
FIT_AREA_WEIGHT = 0.5


def ravine_z0(s, drops):
    """Ravine floor long profile; with drops, 2 m steps every 600 m on a 1 % slope, without them a
    smooth slope with the same total fall over the ravine."""
    if drops:
        return 200.0 - RAV_SLOPE * s - RAV_DROP * np.floor(np.clip(s, 0.0, L_VALLEY - 1.0) / RAV_STEP)
    fall = RAV_SLOPE * L_VALLEY + RAV_DROP * np.floor((L_VALLEY - 1.0) / RAV_STEP)
    return 200.0 - fall / L_VALLEY * s


def bank_profile(an):
    """Height of the strip / valley channel bank above the channel bottom at |n| = an (design)."""
    return np.minimum(np.maximum(np.asarray(an, dtype=float) - HALF_CH, 0.0) * BANK_SLOPE, BANK_CAP)


def bank_mean(lo, hi):
    """Exact average of bank_profile(|n|) over the across-valley interval [lo, hi] (lo < hi)."""
    def prim(u):                                    # antiderivative of bank_profile(|u|), odd in u
        a = np.abs(u)
        t = np.clip(a - HALF_CH, 0.0, BANK_CAP / BANK_SLOPE)
        v = 0.5 * BANK_SLOPE * t * t + BANK_CAP * np.maximum(a - HALF_CH - BANK_CAP / BANK_SLOPE, 0.0)
        return np.sign(u) * v
    return (prim(hi) - prim(lo)) / (hi - lo)


def design_side(stages):
    """Per bank side, the analytic design section (half the 200 m bottom plus one 20 % bank) at
    stages d above the channel bottom: (area, panel conveyance * n) with panel conveyance
    sum(h^5/3 dw), the quantity a 2D solver's cells carry."""
    d = np.asarray(stages, dtype=float)
    return HALF_CH * d + d * d / (2.0 * BANK_SLOPE), HALF_CH * d ** (5 / 3) + d ** (8 / 3) / (BANK_SLOPE * 8 / 3)


def strip_bank_offsets(n_rows, dx, mode="fit", stages=None):
    """Bank height above the channel bottom for each cell row of an unrotated strip deck, from the
    row's cell-centre n (see the module docstring for the modes). Returns an array like n_rows."""
    n_rows = np.asarray(n_rows, dtype=float)
    point = bank_profile(np.abs(n_rows))
    if mode == "point":
        return point
    lo, hi = n_rows - dx / 2.0, n_rows + dx / 2.0
    mean = bank_mean(lo, hi)
    if mode == "mean":
        return mean
    if mode != "fit":
        raise ValueError("strip section mode must be fit, mean or point, not %r" % mode)
    st = FIT_STAGES if stages is None else np.asarray(stages, dtype=float)
    out = point.copy()
    an = np.abs(n_rows)
    out[an + dx / 2.0 <= HALF_CH + 1e-9] = 0.0     # rows wholly in the channel bottom
    a_t, k_t = design_side(st)                      # each bank side is fitted on its own
    reach = HALF_CH + st.max() / BANK_SLOPE
    for side in (1.0, -1.0):
        m = side * n_rows                           # distance across, positive towards this bank
        # share of each row's width on this side of the axis (rows straddling n = 0 are split)
        share = np.clip((m + dx / 2.0) / dx, 0.0, 1.0)
        free = np.where((m - dx / 2.0 >= -1e-9) & (m + dx / 2.0 > HALF_CH + 1e-9)
                        & (m - dx / 2.0 < reach))[0]
        if free.size == 0:
            continue
        fixed = np.setdiff1d(np.where(share > 0)[0], free)
        h = np.maximum(st[:, None] - out[fixed][None, :], 0.0)
        wf = dx * share[fixed][None, :]
        a_fix, k_fix = (h * wf).sum(1), (h ** (5 / 3) * wf).sum(1)
        z = bank_mean(m[free] - dx / 2.0, m[free] + dx / 2.0)  # start from the exact cell average
        zlo, zhi = bank_profile(m[free] - dx / 2.0), bank_profile(m[free] + dx / 2.0)
        for _ in range(6):                          # coordinate descent, 801 trial levels a row
            for j in range(free.size):
                hh = np.maximum(st[:, None] - np.delete(z, j)[None, :], 0.0)
                a_o, k_o = (hh * dx).sum(1), (hh ** (5 / 3) * dx).sum(1)
                cand = np.linspace(zlo[j], zhi[j], 801)
                hc = np.maximum(st[None, :] - cand[:, None], 0.0)
                a = a_fix + a_o + hc * dx
                k = k_fix + k_o + hc ** (5 / 3) * dx
                err = ((k / k_t - 1.0) ** 2).sum(1) + FIT_AREA_WEIGHT * ((a / a_t - 1.0) ** 2).sum(1)
                z[j] = cand[np.argmin(err)]
        out[free] = np.round(z, 3)                  # the DEM is written to the mm
    return out


def inflow_weights(n, dx):
    """Fraction of each cell's across-valley width inside the design channel |n| <= HALF_CH."""
    return np.clip((np.minimum(n + dx / 2.0, HALF_CH) - np.maximum(n - dx / 2.0, -HALF_CH)) / dx, 0.0, 1.0)


def bed(s, n, kind):
    """Bed elevation (m) at along/across coordinates."""
    an = np.abs(n)
    half = HALF_CH if kind == "strip" else HALF_PLAIN
    zv = 200.0 - 0.010 * s + bank_profile(an)
    zp = 120.0 - 0.0025 * (s - L_VALLEY) + 0.002 * an
    if kind == "strip":
        zp = 120.0 - 0.0025 * (s - L_VALLEY) + bank_profile(an)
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


def frame(kind, angle_deg, dx, strip_section=None):
    """Grid size and the rotation: deck x, y (m from the lower-left corner) -> s, n.

    For the strip deck with --strip-section fit or mean, the rows are laid out symmetrically about
    the channel axis (n = 0 on a cell edge or on a cell centre), so both banks are drawn alike.
    The round 1-4 frame is kept whenever it already puts n = +-100 m on cell edges (dx 2, 4, 5, 10,
    20, ...); otherwise the symmetric layout whose fitted section is closer to the design is used
    (e.g. dx 6 and 8 keep n = 0 on a cell edge, dx 12 and 16 put it on a cell centre)."""
    a = math.radians(angle_deg)
    half = (HALF_CH if kind == "strip" else HALF_PLAIN) + 300.0 + 2 * dx
    corners = [(s, n) for s in (-200.0, L_TOTAL + 200.0) for n in (-half, half)]
    xs = [s * math.cos(a) - n * math.sin(a) for s, n in corners]
    ys = [s * math.sin(a) + n * math.cos(a) for s, n in corners]
    x0, y0 = min(xs), min(ys)
    ncols = int(math.ceil((max(xs) - x0) / dx))
    nrows = int(math.ceil((max(ys) - y0) / dx))
    fr = dict(kind=kind, angle=angle_deg, dx=dx, ncols=ncols, nrows=nrows, x0=x0, y0=y0)
    mode = STRIP_SECTION if strip_section is None else strip_section
    if kind == "strip" and mode != "point" and abs(angle_deg) < 1e-9:
        edges = [(e - y0) / dx for e in (-HALF_CH, HALF_CH)]
        if not all(abs(e - round(e)) < 1e-9 for e in edges):
            best = None
            for shift in (0.0, 0.5):                # n = 0 on a cell edge / on a cell centre
                ext = math.ceil(half / dx) * dx + shift * dx
                rows = int(round(2.0 * ext / dx))
                nr = -ext + (np.arange(rows) + 0.5) * dx
                off = strip_bank_offsets(nr, dx, mode)
                st = np.round(np.arange(0.3, 1.3001, 0.05), 3)
                h = np.maximum(st[:, None] - off[None, :], 0.0)
                k = (h ** (5 / 3) * dx).sum(1) / (2.0 * design_side(st)[1])
                err = float(np.abs(k - 1.0).max())
                if best is None or err < best[0] - 1e-9:
                    best = (err, ext, rows)
            fr.update(y0=-best[1], nrows=best[2])
    return fr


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


def strip_bed(fr, s, n, mode):
    """The strip deck's bed with the channel section drawn per --strip-section (unrotated only)."""
    z = bed(s, n, "strip")
    if mode == "point":
        return z
    if abs(fr["angle"]) > 1e-9:
        raise ValueError("the strip section fit needs an unrotated strip deck")
    zc = bed(s, np.zeros_like(n), "strip")         # channel-bottom elevation at each s
    off = strip_bank_offsets(n[:, 0], fr["dx"], mode)
    keep = (z >= WALL) | (zc >= WALL)
    return np.where(keep, z, zc + off[:, None])


def write_deck(folder, fr, hours, saveint=None, cfl=None, strip_section=None):
    os.makedirs(folder, exist_ok=True)
    s, n = sn_grid(fr)
    dx = fr["dx"]
    mode = STRIP_SECTION if strip_section is None else strip_section
    if fr["kind"] != "strip":
        mode = "point"
    z = strip_bed(fr, s, n, mode) if fr["kind"] == "strip" else bed(s, n, fr["kind"])
    with open(os.path.join(folder, "run.dem.asc"), "w") as f:
        f.write("ncols %d\nnrows %d\nxllcorner 0.0\nyllcorner 0.0\ncellsize %g\nNODATA_value -9999\n"
                % (fr["ncols"], fr["nrows"], dx))
        np.savetxt(f, z, fmt="%.3f")
    # inflow cells: the valley head, s in [100, 100 + max(dx, 4)), |n| < half channel
    head = (s >= 100.0) & (s < 100.0 + max(dx, 4.0))
    if mode == "point":
        src = np.argwhere(head & channel_mask(s, n, fr["kind"]))
        w = np.ones(len(src))
    else:
        # every cell that overlaps the design channel, weighted by the fraction of it inside
        wgrid = inflow_weights(n, dx)
        src = np.argwhere(head & (wgrid > 1e-9) & (z < WALL))
        w = wgrid[src[:, 0], src[:, 1]] if src.size else np.zeros(0)
    if src.size == 0:
        raise SystemExit("no inflow cells found")
    t, q = hydrograph()
    names = ["breach" if abs(wi - 1.0) < 1e-9 else "breach_w%04d" % int(round(wi * 1e4)) for wi in w]
    with open(os.path.join(folder, "run.bci"), "w") as f:
        for (r, c), nm in zip(src, names):
            # LISFLOOD-FP point coordinates: x from the left edge, y from the bottom edge (cell centre)
            f.write("P %.3f %.3f QVAR %s\n" % ((c + 0.5) * dx, (fr["nrows"] - r - 0.5) * dx, nm))
    series = []
    for nm, wi in zip(names, w):
        if nm not in [x[0] for x in series]:
            series.append((nm, wi))
    with open(os.path.join(folder, "run.bdy"), "w") as f:
        if mode == "point":
            f.write("breach hydrograph: m3/s / (cell size x %d inflow cells)\n" % len(src))
        else:
            f.write("breach hydrograph: m3/s x weight / (cell size x %.4f weighted inflow cells)\n" % w.sum())
        for nm, wi in series:
            f.write("%s\n%d seconds\n" % (nm, len(t)))
            for ti, qi in zip(t, q):
                f.write("%.6f %.4f\n" % (qi * wi / (dx * w.sum()), ti))
    sim = int(hours * 3600)
    with open(os.path.join(folder, "run.par"), "w") as f:
        f.write("# synthetic Soukup steep-to-flat deck (%s, %g deg, %g m)\nDEMfile run.dem.asc\nresroot run\n"
                "dirroot results\nsim_time %d\ninitial_tstep 10.000\nmassint 300\nsaveint %d\nbcifile run.bci\n"
                "bdyfile run.bdy\nacceleration\nhazard\nelevoff\ndepthoff\ninittm_depth 0.0305\nfpfric 0.0500\n"
                % (fr["kind"], fr["angle"], dx, sim, saveint or sim + 10))
    meta = dict(fr, hours=hours, l_valley=L_VALLEY, l_total=L_TOTAL, half_plain=HALF_PLAIN, inflow_cells=int(len(src)), cells=int(fr["ncols"] * fr["nrows"]),
                wet_capable=int((z < WALL).sum()))
    if fr["kind"] == "strip" and mode != "point":
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import section_check
        ncol = len(set(int(c) for c in src[:, 1]))  # inflow columns along s (2 at dx 2)
        meta.update(strip_section=mode, inflow_width_m=round(float(w.sum() * dx / ncol), 6),
                    section_check=section_check.summarise(z, meta))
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
    ap.add_argument("--strip-section", choices=("fit", "mean", "point"), default=STRIP_SECTION,
                    help="how the strip deck draws its 200 m channel and 20%% banks (default fit; "
                         "point = the round 1-4 decks)")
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
        meta = write_deck(os.path.join(a.out, name), frame(kind, ang, a.dx, a.strip_section), a.hours, a.saveint,
                          strip_section=a.strip_section)
        print("%-22s %5d x %-5d cells (%5.1f M), %d inflow cells" %
              (name, meta["ncols"], meta["nrows"], meta["cells"] / 1e6, meta["inflow_cells"]))


if __name__ == "__main__":
    main()
