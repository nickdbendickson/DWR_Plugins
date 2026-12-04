#!/usr/bin/env python3
"""Station tables from the Boann runs on the synthetic decks.

usage:  python3 analyze_boann.py runs        (the folder run_boann.sh wrote)
Writes runs/summary_boann.md and runs/stations_boann.csv.
Stations sit every mile along the valley (|n| <= 450 m, within one cell of the station line): arrival is the
earliest in that cross-section, peak depth the deepest. Band area is the area wetter than 0.1 ft in each mile.
"""
import csv
import glob
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_decks as md  # noqa: E402

FT = 0.3048
MILE = 1609.34


def read_asc(path):
    with open(path) as f:
        hdr = {}
        for _ in range(6):
            k, v = f.readline().split()
            hdr[k.lower()] = float(v)
        a = np.loadtxt(f, dtype=np.float32)
    a[a <= hdr.get("nodata_value", -9999) + 1] = np.nan
    return a


def one_run(rdir):
    meta = json.load(open(os.path.join(rdir, "deck.json")))
    res = os.path.join(rdir, "results")
    arr = read_asc(os.path.join(res, "run.inittm"))
    tmx = read_asc(os.path.join(res, "run.maxtm"))
    hmx = read_asc(os.path.join(res, "run.max"))
    vmx = read_asc(os.path.join(res, "run.maxVc"))
    s, n = md.sn_grid(meta)
    dx = meta["dx"]
    rows = []
    for k in range(1, 20):
        sk = k * MILE
        if sk > meta.get("l_total", md.L_TOTAL) - 500:
            break
        band = (np.abs(s - sk) <= max(dx, 4.0)) & (np.abs(n) <= 450.0)
        strip = np.abs(s - sk) <= dx / 2.0
        h = np.nan_to_num(hmx)
        if not band.any():
            continue
        a = arr[band]
        i_pk = np.argmax(np.where(band, h, -1).ravel())
        rows.append(dict(station_mi=k, arrival_h=float(np.nanmin(a)) if np.isfinite(a).any() else float("nan"),
                         peak_t_h=float(tmx.ravel()[i_pk]) if h.ravel()[i_pk] > 0 else float("nan"),
                         peak_depth_ft=float(h[band].max() / FT),
                         vmax_fps=float(np.nanmax(np.where(band, vmx, np.nan)) / FT) if np.isfinite(vmx[band]).any() else float("nan"),
                         wet_width_m=float((strip & (h > 0.5 * FT)).sum() * dx * dx / max(dx, 1e-9)),
                         band_area_ac=float(((s >= sk - MILE) & (s < sk) & (h >= 0.1 * FT)).sum() * dx * dx / 4046.86)))
    wet_ac = float((np.nan_to_num(hmx) > 0.5 * FT).sum() * dx * dx / 4046.86)
    stats = {}
    sp = os.path.join(rdir, "stats.json")
    if os.path.exists(sp):
        try:
            stats = json.load(open(sp))
        except ValueError:
            pass
    done = open(os.path.join(rdir, "done.txt")).read().strip() if os.path.exists(os.path.join(rdir, "done.txt")) else "?"
    return meta, rows, wet_ac, stats, done


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "runs"
    runs = sorted(d for d in glob.glob(os.path.join(root, "*__*")) if os.path.isdir(os.path.join(d, "results")))
    by_deck = {}
    allrows = []
    for r in runs:
        deck, solver = os.path.basename(r).split("__", 1)
        try:
            meta, rows, wet_ac, stats, done = one_run(r)
        except (OSError, ValueError) as e:
            print("skip %s: %s" % (r, e))
            continue
        by_deck.setdefault(deck, {})[solver] = (rows, wet_ac, stats, done)
        for x in rows:
            allrows.append(dict(deck=deck, solver=solver, **x))
        print("read %s" % r)
    if not allrows:
        raise SystemExit("no finished runs under %s" % root)
    with open(os.path.join(root, "stations_boann.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(allrows[0].keys()))
        w.writeheader()
        w.writerows(allrows)
    L = ["# Boann synthetic-deck results", ""]
    for p in ("boann_version.txt", "boann_check.txt"):
        fp = os.path.join(root, p)
        if os.path.exists(fp):
            L += ["```", open(fp).read().strip()[:1500], "```", ""]
    for deck, sol in by_deck.items():
        names = list(sol)
        L += ["## %s" % deck, ""]
        L.append("| solver | run | area wetter than 0.5 ft (ac) |")
        L.append("| --- | --- | --- |")
        for nme in names:
            L.append("| %s | %s | %.0f |" % (nme, sol[nme][3], sol[nme][1]))
        L.append("")
        for key, label in (("arrival_h", "Arrival at 0.1 ft, earliest in the cross-section (h)"), ("peak_t_h", "Time of peak depth (h)"),
                           ("peak_depth_ft", "Peak depth, deepest in the cross-section (ft)"), ("vmax_fps", "Peak speed (ft/s)"),
                           ("wet_width_m", "Width wetter than 0.5 ft (m)"),
                           ("band_area_ac", "Area wetter than 0.1 ft in the mile ending here (ac)")):
            L += ["**%s**" % label, "", "| mile | " + " | ".join(names) + " |", "| --- | " + " | ".join("---" for _ in names) + " |"]
            miles = sorted({x["station_mi"] for nme in names for x in sol[nme][0]})
            for m in miles:
                vals = []
                for nme in names:
                    v = [x[key] for x in sol[nme][0] if x["station_mi"] == m]
                    vals.append("-" if not v or v[0] != v[0] else "%.2f" % v[0])
                L.append("| %d | %s |" % (m, " | ".join(vals)))
            L.append("")
    out = os.path.join(root, "summary_boann.md")
    with open(out, "w") as f:
        f.write("\n".join(L) + "\n")
    print("wrote", out)


if __name__ == "__main__":
    main()
