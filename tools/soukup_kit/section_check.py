#!/usr/bin/env python3
"""Measure the strip deck's channel cross-section straight from the written DEM and compare it with
the analytic design section (200 m flat bottom, 20 % banks; make_decks.HALF_CH / BANK_SLOPE).

For a cross-section (one DEM column, the cells at one s) and a stage d above the channel bottom:
  wetted width  T = sum of the widths of wet cells
  area          A = sum h dx                        (h = max(d - z, 0) per cell)
  panel K       Kp = sum h^5/3 dx / n               (each cell its own strip: what a 2D shallow-water
                                                     solver without lateral shear conveys)
  lumped K      Kl = A R^2/3 / n with R = A / T (bed friction only: a 2D solver has no wall friction,
                and a raster's vertical cell faces are not a real wetted perimeter). Reported, not
                asserted: T counts a whole bank cell as soon as it is wet, so Kl jumps with stage.
The analytic section has T = 200 + 2 d / 0.2, A = 200 d + d^2 / 0.2,
Kp = (200 d^5/3 + 2 d^8/3 / (0.2 x 8/3)) / n.

usage:  python3 section_check.py DECK_DIR [DECK_DIR ...] [--s 4000 12000] [--tol 1.0]
Exits 1 when a panel-conveyance error at the checked stages exceeds --tol percent.
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import make_decks as md  # noqa: E402

MANNING = 0.05
STAGES = (0.3, 0.6, 0.86, 1.0, 1.3)             # m above the channel bottom; the Soukup strip floods
                                                # are 0.7-1.3 m deep, about 0.86 m at the plain peak


def read_asc(path):
    """(z, header) of an ESRI ASCII grid."""
    hdr = {}
    with open(path) as f:
        for _ in range(6):
            k, v = f.readline().split()
            hdr[k.lower()] = float(v)
        z = np.loadtxt(f, dtype=np.float64, ndmin=2)
    return z[:, :int(hdr["ncols"])], hdr


def design_section(stages, n_manning=MANNING):
    """Analytic design section at each stage: dict of arrays width, area, k_panel, k_lumped."""
    d = np.asarray(stages, dtype=float)
    a_side, k_side = md.design_side(d)
    area = 2.0 * a_side
    width = 2.0 * md.HALF_CH + 2.0 * d / md.BANK_SLOPE
    return dict(stage=d, width=width, area=area, k_panel=2.0 * k_side / n_manning,
                k_lumped=area * (area / width) ** (2 / 3) / n_manning)


def measure_section(z_col, dx, stages, n_manning=MANNING, wall=None):
    """The same quantities for one DEM cross-section (cell elevations across the valley, any order
    of rows is fine as long as neighbours are adjacent). Stages are above the lowest open cell."""
    wall = md.WALL if wall is None else wall
    zc = np.asarray(z_col, dtype=float)
    zc = zc[zc < wall - 1e-6]
    zc = zc - zc.min()
    out = dict(stage=[], width=[], area=[], k_panel=[], k_lumped=[])
    for d in np.asarray(stages, dtype=float):
        h = np.maximum(d - zc, 0.0)
        wet = h > 0
        width = wet.sum() * dx
        area = (h * dx).sum()
        out["stage"].append(d)
        out["width"].append(width)
        out["area"].append(area)
        out["k_panel"].append((h ** (5 / 3) * dx).sum() / n_manning)
        out["k_lumped"].append(area * (area / width) ** (2 / 3) / n_manning if width > 0 else 0.0)
    return {k: np.asarray(v) for k, v in out.items()}


def compare(z, meta, s_list=None, stages=STAGES):
    """Rows (s, stage, measured..., design..., % errors) for an unrotated strip deck DEM."""
    if abs(meta.get("angle", 0.0)) > 1e-9:
        raise ValueError("section_check reads unrotated strip decks only")
    dx = meta["dx"]
    if s_list is None:
        lv, lt = meta.get("l_valley", md.L_VALLEY), meta.get("l_total", md.L_TOTAL)
        s_list = (0.5 * lv, 0.5 * (lv + lt))        # mid-valley (1 %) and mid-plain (0.25 %)
    s_cells = meta["x0"] + (np.arange(meta["ncols"]) + 0.5) * dx
    des = design_section(stages)
    rows = []
    for s0 in s_list:
        c = int(np.argmin(np.abs(s_cells - s0)))
        got = measure_section(z[:, c], dx, stages)
        for i, d in enumerate(stages):
            rows.append(dict(
                s=float(s_cells[c]), stage=float(d),
                width=float(got["width"][i]), area=float(got["area"][i]),
                k_panel=float(got["k_panel"][i]), k_lumped=float(got["k_lumped"][i]),
                width_design=float(des["width"][i]), area_design=float(des["area"][i]),
                k_panel_design=float(des["k_panel"][i]), k_lumped_design=float(des["k_lumped"][i]),
                area_err_pct=100.0 * (got["area"][i] / des["area"][i] - 1.0),
                k_panel_err_pct=100.0 * (got["k_panel"][i] / des["k_panel"][i] - 1.0),
                k_lumped_err_pct=100.0 * (got["k_lumped"][i] / des["k_lumped"][i] - 1.0)))
    return rows


def summarise(z, meta, s_list=None, stages=STAGES):
    """Small dict for deck.json: worst errors (%) over the checked stages and sections."""
    rows = compare(z, meta, s_list, stages)
    worst = lambda key: max((r[key] for r in rows), key=abs)       # noqa: E731
    peak = [r for r in rows if abs(r["stage"] - 0.86) < 1e-9]
    return dict(stages=list(stages), s=sorted({r["s"] for r in rows}),
                worst_area_err_pct=round(worst("area_err_pct"), 3),
                worst_k_panel_err_pct=round(worst("k_panel_err_pct"), 3),
                worst_k_lumped_err_pct=round(worst("k_lumped_err_pct"), 3),
                k_panel_err_pct_at_0_86=round(max((r["k_panel_err_pct"] for r in peak), key=abs), 3) if peak else None)


def check_deck(folder, s_list=None, stages=STAGES):
    with open(os.path.join(folder, "deck.json")) as f:
        meta = json.load(f)
    z, hdr = read_asc(os.path.join(folder, "run.dem.asc"))
    return compare(z, meta, s_list, stages)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("decks", nargs="+")
    ap.add_argument("--s", type=float, nargs="*", help="along-valley stations, m (default mid-valley, mid-plain)")
    ap.add_argument("--stages", type=float, nargs="*", default=list(STAGES))
    ap.add_argument("--tol", type=float, default=1.0, help="allowed |panel conveyance error|, %% (default 1)")
    a = ap.parse_args()
    bad = 0
    for folder in a.decks:
        print("== %s" % folder)
        print("   s m   stage m   width m (design)   area m2 (design)   area %   K_panel %   K_lumped %")
        for r in check_deck(folder, a.s, a.stages):
            flag = abs(r["k_panel_err_pct"]) > a.tol
            bad += flag
            print("%7.0f   %5.2f   %7.1f (%6.1f)   %7.1f (%6.1f)   %+6.2f   %+7.2f   %+7.2f%s"
                  % (r["s"], r["stage"], r["width"], r["width_design"], r["area"], r["area_design"],
                     r["area_err_pct"], r["k_panel_err_pct"], r["k_lumped_err_pct"], "  <-- over tol" if flag else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
