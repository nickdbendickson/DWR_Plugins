#!/usr/bin/env python3
"""Score embankment-rain runs: water across the crest, pond surface, volume error, fast films.

The deck's side.asc splits the box along the fill (build_deck.py: a priority-flood watershed, so
each cell belongs to the side it drains to; 3 / 4 mark the crest cells, those next to the other
side). For each run (DECK/<label>/results/run-NNNN.wd snapshots, run.max, run.maxVc) and each
snapshot:
  south_gain  water on the dry side beyond the rain that fell on it (m3): what crossed the divide
              southward, pond water or rain from the pond side's half of the crest;
  north_loss  water missing from the pond side beyond the rain that fell on it (m3);
  crest_rain  rain that fell on the crest cells (both sides of the divide, m3), reported
              separately, as the scale for what a film on the crest may legitimately carry over;
  pond        median water surface over the cells that started as pond (m), against crest_min;
  pond drift  largest depth change of a starting pond cell by the last snapshot (case A: the
              lake-at-rest error);
  vol_err     total volume - start volume - rain (m3); the box is closed.
Then per run: peak maxVc over the pond cells, the fastest cell in water whose maximum depth stays
under 1 cm, and the wet-extent CSI (3 cm) against the reference run.

Pass bands (case from crest.json; reference = --ref, the previous Boann version):
  A  south_gain < 0.01 m3; pond-cell maxVc < 1 mm/s
  B  south_gain <= reference's + 1 % of crest_rain
  C  crossing (south_gain > crest_rain + 1 m3) starts within one snapshot interval of the pond
     reaching the crest; total north_loss within 10 % of the --acc run's
  all  |vol_err| < 0.1 % of inflow (A: of the pond); no maxVc over 5 m/s where max depth < 1 cm

usage: score.py DECK LABEL [LABEL ...] [--ref LABEL] [--acc LABEL] [--json OUT]
"""
import argparse
import glob
import json
import os
import sys

import numpy as np


def _load(path):
    with open(path) as f:
        return json.load(f)


def read_asc(path):
    with open(path) as f:
        hdr = {}
        for _ in range(6):
            k, v = f.readline().split()[:2]
            hdr[k.lower()] = float(v)
        a = np.loadtxt(f)
    return a.reshape(int(hdr["nrows"]), int(hdr["ncols"]))


def rain_series(deck):
    path = os.path.join(deck, "case.rain")
    if not os.path.isfile(path):
        return np.array([0.0, 1e12]), np.array([0.0, 0.0])
    with open(path) as f:
        lines = [ln.split() for ln in f.read().splitlines()[2:] if ln.strip()]
    v = np.array([float(x[0]) for x in lines]) / 3.6e6          # mm/h -> m/s
    t = np.array([float(x[1]) for x in lines])
    return t, v


def rain_depth(ts, rs, t):
    """Rain depth (m) fallen by time t: integral of the piecewise-linear rate."""
    tt = np.concatenate([ts[ts < t], [t]])
    rr = np.interp(tt, ts, rs)
    return float(np.sum(0.5 * (rr[1:] + rr[:-1]) * np.diff(tt))) if len(tt) > 1 else 0.0


def score_run(deck, meta, label, z):
    res = os.path.join(deck, label, "results")
    snaps = sorted(glob.glob(os.path.join(res, "run-*.wd")))
    if not snaps:
        raise SystemExit("no snapshots in {}".format(res))
    dx = meta["dx"]
    a = dx * dx
    ny, nx = z.shape
    side = read_asc(os.path.join(deck, "side.asc")).astype(int)
    north, south = side % 2 == 1, side % 2 == 0           # 1 / 3 pond side, 2 / 4 dry side
    crest = side > 2                                      # cells next to the other side
    ts, rs = rain_series(deck)
    h0 = read_asc(snaps[0])
    pond = north & (h0 > 0)
    v0 = {k: float(h0[m].sum()) * a for k, m in (("n", north), ("s", south))}
    # A snapshot is written at the first step at or past its time, up to one step late; take the
    # actual time from the .mass line written at the same step (massint = saveint), else the
    # rain fallen in that part step shows up as a volume error (~14 m3 per 0.5 s on case B).
    try:
        tmass = np.atleast_2d(np.loadtxt(os.path.join(res, "run.mass"), skiprows=1))[:, 0]
    except (OSError, ValueError):
        tmass = np.zeros(0)
    series = []
    for i, p in enumerate(snaps):
        t = i * meta["saveint"]
        if i and tmass.size:
            k = int(np.abs(tmass - t).argmin())
            if abs(tmass[k] - t) < 0.5 * meta["saveint"]:
                t = float(tmass[k])
        h = read_asc(p)
        d = rain_depth(ts, rs, t)
        vn, vs = (float(h[m].sum()) * a for m in (north, south))
        series.append(dict(
            t=t, south_gain=vs - v0["s"] - d * south.sum() * a,
            north_loss=v0["n"] + d * north.sum() * a - vn,
            crest_vol=float(h[crest].sum()) * a, crest_rain=d * crest.sum() * a,
            pond=float(np.median((z + h)[pond])),
            vol_err=(vn + vs) - sum(v0.values()) - d * z.size * a,
            rain_m3=d * z.size * a))
    pond_drift = float(np.abs(h - h0)[pond].max()) if pond.any() else 0.0   # last snapshot
    hmax = read_asc(os.path.join(res, "run.max"))
    vmax = read_asc(os.path.join(res, "run.maxVc"))
    film = (hmax > 0) & (hmax < 0.01)
    last = series[-1]
    out = dict(label=label, series=series,
               south_gain=last["south_gain"], north_loss=last["north_loss"],
               crest_rain=last["crest_rain"], crest_vol=last["crest_vol"],
               max_south_gain=max(s["south_gain"] for s in series),
               max_north_loss=max(s["north_loss"] for s in series),
               pond_end=last["pond"], pond_drift=pond_drift,
               pond_max=max(s["pond"] for s in series),
               vol_err=last["vol_err"],
               vol_err_pct=100.0 * last["vol_err"] / (last["rain_m3"] or sum(v0.values())),
               pond_maxVc=float(vmax[pond & (vmax > -9000)].max()) if pond.any() else 0.0,
               film_maxVc=float(vmax[film].max()) if film.any() else 0.0,
               film_over5=int((vmax[film] > 5.0).sum()),
               maxVc=float(vmax[vmax > -9000].max()), wet=hmax > 0.03)
    info = os.path.join(deck, label, "run.json")
    if os.path.isfile(info):
        out.update({k: v for k, v in _load(info).items() if k in ("boann", "solver",
                                                                            "wall_s", "threads")})
    st = os.path.join(deck, label, "stats.json")
    if os.path.isfile(st):
        out["steps"] = _load(st).get("steps")
    # Overtopping timing: first snapshot with the pond at the crest, first with water crossing.
    reach = next((s["t"] for s in series if s["pond"] >= meta["crest_min"]), None)
    # Crossing = more water on the dry side than all the rain on the crest band could explain: rain
    # on the divide cells and the film on the crest move south from the first minutes of a storm.
    cross = next((s["t"] for s in series if s["south_gain"] > s["crest_rain"] + 1.0), None)
    out.update(t_pond_at_crest=reach, t_crossing=cross)
    return out


def csi(a, b):
    u = (a | b).sum()
    return float((a & b).sum() / u) if u else 1.0


def verdicts(meta, runs, ref, acc):
    case = meta["case"]
    v = {}
    for lab, r in runs.items():
        checks = {}
        if case == "A":
            checks["no_crossing"] = r["max_south_gain"] < 0.01
            checks["pond_still"] = r["pond_maxVc"] < 1e-3
        if case == "B" and ref and lab != ref:
            checks["crossing_vs_ref"] = (r["max_south_gain"] <= runs[ref]["max_south_gain"]
                                         + 0.01 * r["crest_rain"])
        if case == "C":
            ok = r["t_crossing"] is not None and r["t_pond_at_crest"] is not None and \
                abs(r["t_crossing"] - r["t_pond_at_crest"]) <= meta["saveint"] + 1e-6
            checks["crossing_on_time"] = bool(ok)
            if acc and lab != acc:
                ra = runs[acc]["north_loss"]
                checks["crossing_vs_acc"] = bool(ra > 0 and abs(r["north_loss"] / ra - 1) <= 0.10)
        checks["volume"] = abs(r["vol_err_pct"]) < 0.1
        checks["no_fast_films"] = r["film_over5"] == 0
        v[lab] = {k: bool(ok) for k, ok in checks.items()}
    return v


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("deck")
    p.add_argument("labels", nargs="+")
    p.add_argument("--ref", help="label of the reference run (the previous Boann version)")
    p.add_argument("--acc", help="label of the ACC run (case C control)")
    p.add_argument("--json", help="write the full result here")
    a = p.parse_args(argv)
    meta = _load(os.path.join(a.deck, "crest.json"))
    z = read_asc(os.path.join(a.deck, "dem.asc"))
    runs = {lab: score_run(a.deck, meta, lab, z) for lab in a.labels}
    ref = a.ref or a.labels[0]
    v = verdicts(meta, runs, a.ref, a.acc)
    print("case {} dx {:g} m, crest min {:.3f} m, pond start {:.3f} m".format(
        meta["case"], meta["dx"], meta["crest_min"], meta["level"]))
    hdr = ("run", "boann", "steps", "wall s", "south gain m3", "north loss m3", "crest rain m3",
           "pond max m", "pond drift m", "vol err %", "pond maxVc", "film maxVc",
           "CSI vs " + ref, "t crest",
           "t cross", "pass")
    print(" | ".join(hdr))
    for lab, r in runs.items():
        row = (lab, r.get("boann", ""), r.get("steps", ""), r.get("wall_s", ""),
               "{:.4g}".format(r["max_south_gain"]), "{:.4g}".format(r["max_north_loss"]),
               "{:.4g}".format(r["crest_rain"]), "{:.3f}".format(r["pond_max"]),
               "{:.1e}".format(r["pond_drift"]),
               "{:+.4f}".format(r["vol_err_pct"]), "{:.2e}".format(r["pond_maxVc"]),
               "{:.2f}".format(r["film_maxVc"]), "{:.4f}".format(csi(r["wet"], runs[ref]["wet"])),
               r["t_pond_at_crest"], r["t_crossing"],
               "PASS" if all(v[lab].values()) else "FAIL " + ",".join(k for k, ok in v[lab].items()
                                                                       if not ok))
        print(" | ".join(str(x) for x in row))
    if a.json:
        for r in runs.values():
            r["csi_vs_ref"] = csi(r["wet"], runs[ref]["wet"])
        for r in runs.values():
            r.pop("wet")
        with open(a.json, "w") as f:
            json.dump(dict(meta={k: v_ for k, v_ in meta.items() if k not in ("crest_rows",
                                                                               "crest_z")},
                           runs=runs, verdicts=v), f, indent=1)
    return 0 if all(all(c.values()) for c in v.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
