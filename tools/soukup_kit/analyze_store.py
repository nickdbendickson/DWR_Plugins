#!/usr/bin/env python3
"""Ravine storage, outflow and footprint for tests 1 and 2.

usage:  python3 analyze_store.py runs      writes runs/store_boann.md and runs/store_boann.csv

For each run folder (<deck>__<tag>) with depth snapshots (results/run-NNNN.wd):
  synthetic ravine decks: the "ravine" zone is s < l_valley (the steep winding part); the rest is the plain.
  real deck: the zone is the ground within 600 m of the thalweg and less than 3.0 mi down it.
Per run: water volume in the zone at each snapshot (m3), the zone's peak volume, wet area in the zone
(max depth >= 0.1 ft, acres), the median max depth over those wet cells (ft), peak outflow through FREE
edges and the final mass error (from run.mass), steps and wall time (stats.json). For the real deck also
arrival, peak depth and wet area every 0.25 mi down the thalweg (store_real_stations.csv).
"""
import csv
import glob
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_decks as md  # noqa: E402
from analyze_boann import read_asc, FT  # noqa: E402

MILE = 1609.344
AC = 4046.86


def real_geometry(rdir, meta):
    rm = json.load(open(os.path.join(rdir, "real_meta.json")))
    P = np.array(rm["path_rc_len"], dtype=float)
    P = P[::5]                                       # every ~10 m along the thalweg
    nr, nc, dx = meta["nrows"], meta["ncols"], meta["dx"]
    rr, cc = np.mgrid[0:nr, 0:nc]
    best_d = np.full(nr * nc, np.inf)
    best_l = np.zeros(nr * nc)
    rf, cf = rr.ravel().astype(float), cc.ravel().astype(float)
    for k in range(0, len(P), 64):
        blk = P[k:k + 64]
        d = np.hypot(rf[:, None] - blk[None, :, 0], cf[:, None] - blk[None, :, 1]) * dx
        j = np.argmin(d, axis=1)
        dj = d[np.arange(d.shape[0]), j]
        better = dj < best_d
        best_d[better] = dj[better]
        best_l[better] = blk[j[better], 2]
    return best_l.reshape(nr, nc), best_d.reshape(nr, nc)


def one(rdir, cache):
    meta = json.load(open(os.path.join(rdir, "deck.json")))
    res = os.path.join(rdir, "results")
    dx = meta["dx"]
    if meta.get("kind") == "real":
        key = ("real", meta["ncols"], meta["nrows"])
        if key not in cache:
            cache[key] = real_geometry(rdir, meta)
        along, off = cache[key]
        zone = (along < 3.0 * MILE) & (off <= 600.0)
    else:
        s, n = md.sn_grid(meta)
        along, off = s, np.abs(n)
        zone = s < meta.get("l_valley", md.L_VALLEY)
    snaps = sorted(glob.glob(os.path.join(res, "run-*.wd")))
    vol = []
    for p in snaps:
        h = np.nan_to_num(read_asc(p))
        vol.append(float(h[zone].sum() * dx * dx))
    hmx = np.nan_to_num(read_asc(os.path.join(res, "run.max")))
    wet = zone & (hmx >= 0.1 * FT)
    row = dict(run=os.path.basename(rdir), zone_wet_ac=wet.sum() * dx * dx / AC,
               zone_median_peak_ft=float(np.median(hmx[wet]) / FT) if wet.any() else float("nan"),
               zone_peak_vol_m3=max(vol) if vol else float("nan"),
               zone_vol_by_snapshot_m3=" ".join("%.0f" % v for v in vol))
    mp = os.path.join(res, "run.mass")
    if os.path.exists(mp):
        m = np.loadtxt(mp, skiprows=1, ndmin=2)
        row.update(peak_qout_m3s=float(m[:, 8].max()), peak_qout_t_h=float(m[np.argmax(m[:, 8]), 0] / 3600.0),
                   final_verror_m3=float(m[-1, 10]), final_vol_m3=float(m[-1, 5]))
    sp = os.path.join(rdir, "stats.json")
    if os.path.exists(sp):
        try:
            st = json.load(open(sp))
            row.update(steps=st.get("steps"), wall_s=st.get("wall_s", st.get("elapsed_s")))
        except ValueError:
            pass
    stations = []
    if meta.get("kind") == "real":
        arr = read_asc(os.path.join(res, "run.inittm"))
        for q in np.arange(0.25, 3.51, 0.25):
            band = (np.abs(along - q * MILE) <= 8.0) & (off <= 600.0)   # thalweg points are ~10 m apart
            ring = (along >= (q - 0.25) * MILE) & (along < q * MILE) & (off <= 600.0)
            a = arr[band]
            stations.append(dict(run=row["run"], mile=q,
                                 arrival_h=float(np.nanmin(a)) if np.isfinite(a).any() else float("nan"),
                                 peak_depth_ft=float(hmx[band].max() / FT),
                                 band_wet_ac=float((ring & (hmx >= 0.1 * FT)).sum() * dx * dx / AC)))
    return row, stations


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "runs"
    rows, st, cache = [], [], {}
    for r in sorted(glob.glob(os.path.join(root, "*__*"))):
        if not glob.glob(os.path.join(r, "results", "run-*.wd")):
            continue
        try:
            row, s = one(r, cache)
        except (OSError, ValueError) as e:
            print("skip %s: %s" % (r, e))
            continue
        rows.append(row)
        st += s
        print("read", r)
    if not rows:
        raise SystemExit("no runs with snapshots under %s" % root)
    keys = sorted({k for r in rows for k in r}, key=lambda k: list(rows[0]).index(k) if k in rows[0] else 99)
    with open(os.path.join(root, "store_boann.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    if st:
        with open(os.path.join(root, "store_real_stations.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(st[0]))
            w.writeheader()
            w.writerows(st)
    L = ["# Ravine storage and outflow", "",
         "| run | zone wet ac | median peak ft | zone peak vol m3 | peak Qout m3/s | at h | final Verror m3 | steps |",
         "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        L.append("| %s | %.0f | %.2f | %.0f | %s | %s | %s | %s |" % (
            r["run"], r["zone_wet_ac"], r["zone_median_peak_ft"], r["zone_peak_vol_m3"],
            "%.1f" % r["peak_qout_m3s"] if "peak_qout_m3s" in r else "-",
            "%.2f" % r["peak_qout_t_h"] if "peak_qout_t_h" in r else "-",
            "%.1f" % r["final_verror_m3"] if "final_verror_m3" in r else "-", r.get("steps", "-")))
    L += ["", "Zone volume by snapshot (m3), one column per saveint:", ""]
    L += ["- %s: %s" % (r["run"], r["zone_vol_by_snapshot_m3"]) for r in rows]
    if st:
        runs = sorted({x["run"] for x in st})
        for key, lab in (("arrival_h", "Arrival (h)"), ("peak_depth_ft", "Peak depth on the station line (ft)"),
                         ("band_wet_ac", "Wet area in the quarter mile ending here (ac)")):
            L += ["", "**Real deck: %s**" % lab, "", "| mile | " + " | ".join(runs) + " |",
                  "| --- |" + " --- |" * len(runs)]
            for q in sorted({x["mile"] for x in st}):
                vals = ["%.2f" % x[key] for ru in runs for x in st if x["run"] == ru and x["mile"] == q]
                L.append("| %.2f | %s |" % (q, " | ".join(vals)))
    open(os.path.join(root, "store_boann.md"), "w").write("\n".join(L) + "\n")
    print("wrote", os.path.join(root, "store_boann.md"))


if __name__ == "__main__":
    main()
