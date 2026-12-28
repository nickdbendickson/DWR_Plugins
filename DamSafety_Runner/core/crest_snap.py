"""Runner 3.192.0: the dam line moved onto the crest ridge of the LiDAR (Nick, Absaraka DWR-2801).

The DWR inventory dam lines are drawn near the crest, not on it: on ND00199 the line sits on the
upstream face, a median 4.5 m (2.5 to 8.3 m) from the 1 m LiDAR crest ridge. Every STATION_M
along the line the ground is read across it (+-SEARCH_M at STEP_M, bilinear) and the station
moves to the highest point there. A station whose highest point is at the end of the profile has
no ridge within reach (an abutment rising past the dam, the line running off the embankment) and
keeps the offset of its neighbours. The offsets are smoothed (running median) so one bad cell does
not bend the line.

Pure Python on a sampler z(x, y) -> metres (None / NaN off the data): damsuite.midcrest.bilinear
over a numpy array works, as in workflow.place_midcrest.
"""
import math

from ..damsuite import midcrest as mcmod

SEARCH_M = 10.0         # how far either side of the line the ridge is looked for
STATION_M = 2.0         # a station every 2 m along the line
STEP_M = 0.25           # ... read across it every 0.25 m
SMOOTH = 2              # running median over 2 x SMOOTH + 1 stations (5 at the defaults)


def _ok(z):
    try:
        z = float(z)
    except (TypeError, ValueError):
        return None
    return z if math.isfinite(z) and z > -9998.0 else None


def _ridge_offset(z_fn, c, n, search_m, step_m):
    """(offset, z) of the highest ground across the line at c, or None (no data, or the highest
    point at the end of the profile: no ridge within search_m)."""
    k = int(round(2.0 * search_m / step_m))
    best = None
    for i in range(k + 1):
        o = -search_m + i * step_m
        z = _ok(z_fn(c[0] + o * n[0], c[1] + o * n[1]))
        if z is not None and (best is None or z > best[1]):
            best = (o, z)
    if best is None or abs(best[0]) >= search_m - 0.5 * step_m:
        return None
    return best


def _fill(vals):
    """None entries replaced by linear interpolation between the nearest known values (the
    nearest one past either end). All None -> None."""
    known = [i for i, v in enumerate(vals) if v is not None]
    if not known:
        return None
    out = list(vals)
    for i in range(len(out)):
        if out[i] is not None:
            continue
        lo = max((k for k in known if k < i), default=None)
        hi = min((k for k in known if k > i), default=None)
        if lo is None:
            out[i] = vals[hi]
        elif hi is None:
            out[i] = vals[lo]
        else:
            t = (i - lo) / float(hi - lo)
            out[i] = vals[lo] + t * (vals[hi] - vals[lo])
    return out


def _median_smooth(vals, k):
    out = []
    for i in range(len(vals)):
        w = sorted(vals[max(0, i - k):i + k + 1])
        out.append(w[len(w) // 2])
    return out


def snap_to_ridge(line_xy, z_fn, search_m=SEARCH_M, station_m=STATION_M, step_m=STEP_M,
                  smooth=SMOOTH):
    """(new line [(x, y)], record) with the line on the crest ridge, or (None, record) when no
    station found a ridge. record: {"search_m", "station_m", "stations", "found",
    "median_shift_m", "max_shift_m", "line_length_m"} (shifts are the smoothed moves)."""
    p = mcmod._pts(line_xy)
    L = mcmod.line_length(p)
    rec = {"search_m": float(search_m), "station_m": float(station_m), "stations": 0, "found": 0,
           "line_length_m": round(L, 2)}
    if len(p) < 2 or L <= 0:
        return None, rec
    n_st = max(1, int(math.ceil(L / station_m)))
    stations = [min(L, i * L / n_st) for i in range(n_st + 1)]
    frames, offs = [], []
    for s in stations:
        c, n = mcmod.point_at(p, s)
        frames.append((c, n))
        b = _ridge_offset(z_fn, c, n, search_m, step_m)
        offs.append(None if b is None else b[0])
    rec["stations"] = len(stations)
    rec["found"] = sum(o is not None for o in offs)
    filled = _fill(offs)
    if filled is None:
        return None, rec
    sm = _median_smooth(filled, int(smooth)) if smooth else filled
    out = []
    for (c, n), o in zip(frames, sm):
        q = (c[0] + o * n[0], c[1] + o * n[1])
        if not out or math.hypot(q[0] - out[-1][0], q[1] - out[-1][1]) > 1e-6:
            out.append(q)
    shifts = sorted(abs(o) for o in sm)
    rec["median_shift_m"] = round(shifts[len(shifts) // 2], 2)
    rec["max_shift_m"] = round(shifts[-1], 2)
    return (out if len(out) >= 2 else None), rec


def summary_line(rec):
    """One plain-text line for the log and the report."""
    if not rec or rec.get("median_shift_m") is None:
        return ("Dam line not snapped to the crest ridge (no ridge within {:.0f} m of the line)."
                .format((rec or {}).get("search_m", SEARCH_M)))
    return ("Dam line snapped to the crest ridge on the DEM: median {:.1f} m, max {:.1f} m "
            "({} of {} stations every {:.0f} m found the ridge within +-{:.0f} m)."
            .format(rec["median_shift_m"], rec["max_shift_m"], rec["found"], rec["stations"],
                    rec["station_m"], rec["search_m"]))
