"""ACER TM-11 depth x velocity chart. No QGIS, no flood model, no PNG.

Stage 2 of ``hazard.STAGES``. Stage 1 (``evaluate_structures`` /
``habitable_only``) decides which structures are chart points and records
each point's peak depth and peak velocity. This module assigns each of
those points its zone and the chart summary. It does not draw the chart.

Copied from ``nickdbendickson/DWR_Plugins`` commit
``7e7a1cc0d270059fed43919092762d06028b4fb9``. ``git diff 105f50917f41e302b886ae041c239fd49ad04943 7e7a1cc0d270059fed43919092762d06028b4fb9``
is empty for ``DamSafety_Hazard/`` and for ``DamSafety_Core/damsuite/tm11_curves.py``,
so these lines match the commit stage 1 cited.

* Zone table and ``zone()``: ``DamSafety_Core/damsuite/tm11_curves.py``
  lines 1-326, pasted below through ``default_chart_file``. A depth on a
  boundary takes the higher zone. A point past the axes takes the high
  zone, except a dry cell (depth <= 0) past the velocity axis, which is
  low. The smoothed lines (lines 169-258) are drawing coordinates only.
  ``zone()`` does not read them.
* Chart kind, the zone stored on a point, and the summary text:
  ``DamSafety_Hazard/dvchart.py`` lines 53-57, 60, 69-71, 296-305,
  504-555, 559-593. ``select`` lines 459-472 store
  ``TM11.zone(kind, depth, velocity)`` and ``trace_depth``.
* REG_05.2026 zone names: ``DamSafety_Hazard/constants.py`` lines 207-212.
  The chart's own zone is the string ``low`` / ``judgment`` / ``high``.
  The integer class codes in that file are the raster legend, not this
  summary. The 1D depth rule in the next lines is not copied.

Not copied, on purpose:

* The PNG. ``dvchart.py`` ``draw`` lines 652-727 imports matplotlib.
  Plotting is left out. Nothing here imports matplotlib.
* File dialogs, source-label sidecars, ``detect_source``, ``write_for_run``,
  and the unverified-worklist CSV. Those write a classify folder.
* Passenger-vehicle curves (TM 11 Fig. 4) and the ND class table. Roads
  are stage 3. ``nd_class`` is stage 4. A house in the judgment zone is
  still only a chart zone here. It is not labelled MEDIUM as a dam class.
* ``habitable_review.preferred_key``. The stage 1 filter already chose
  the points. This module does not rebuild that filter's rules.
"""

# ---------------------------------------------------------------- table --
# DamSafety_Core/damsuite/tm11_curves.py lines 1-326, verbatim.

"""The ND Dam Safety Standards depth-velocity flood danger curves, as one table for the suite.

REG_05.2026 Figure 5.1 (houses built on foundations) and Figure 5.2 (mobile homes), which
reproduce Reclamation (1988) ACER Technical Memorandum No. 11, Figures 2 and 3. The table was
digitized from the REG_05.2026 figures by the engineer (the file flood_danger_classifier.py,
stated accuracy +/-0.06 ft) and is copied here verbatim: velocity ft/s, depth ft, the
low / judgment boundary ("low") and the judgment / high boundary ("high").

Independent check (2026-10-01, not a person's check): the zone colours of screenshots of the two
REG_05.2026 figures were traced pixel by pixel (Fig. 5.1 about 0.025 ft a pixel, Fig. 5.2 about
0.007 ft) and compared with this table at its velocities. Houses: median difference 0.03 ft,
95 % of points within 0.05 ft (high line) and 0.09 ft (low line); the low line's tail differs
most - the table reaches 0 ft at 19 ft/s, the figure shows a sliver about 0.06 ft thick to
about 20.5 ft/s. Mobile homes: median 0.008 ft (high) and 0.004 ft (low), 95 % within 0.02 ft.
Columns crossing the zone labels were left out of that comparison.

The suite's rule (used by all three plugins):
  * between the tabulated velocities the boundary is a straight line (linear interpolation);
  * a point beyond the chart's axes (velocity above 25 / 16 ft/s, or depth above 10 / 3 ft)
    takes the high danger zone, the same rule as ND Dam Breach Runner / Screening's
    nd_hazard.py; a negative velocity is read at 0;
  * a depth ON a boundary takes the HIGHER zone (d >= curve), because ND 5.3 gives a borderline
    case the higher class. The uploaded classify() puts a point on the line in the LOWER zone
    (d <= curve); the two differ only for a depth exactly on a line.

Pure Python standard library.
"""
import hashlib
import json
import math

FIGURES = {
    "house": "ND REG_05.2026 Figure 5.1 - houses built on foundations (ACER TM 11 Fig. 2)",
    "mobile": "ND REG_05.2026 Figure 5.2 - mobile homes (ACER TM 11 Fig. 3)",
}
AXES = {"house": (25.0, 10.0), "mobile": (16.0, 3.0)}      # (velocity ft/s, depth ft) maxima
SOURCE = ("ND Dam Safety Standards REG_05.2026 Figures 5.1 and 5.2 (Reclamation 1988, ACER TM 11 "
          "Figures 2 and 3), digitized by the engineer (flood_danger_classifier.py, stated "
          "accuracy +/-0.06 ft)")
STATED_ACCURACY_FT = 0.06
# The engineer's sign-off of the chart file (release 1.18.1, 2026-10-12): one engineer is enough;
# a second checker may be recorded but is not required. The shipped acer_tm11_charts.json of the
# Breach Runner and the Screening is default_chart_file(), so the chart method runs out of the box.
SIGNED_OFF_BY = "Dam safety engineer"
SIGNED_OFF_ON = "2026-10-12"
ALIASES = {"houses": "house", "found": "house", "foundation": "house", "house_on_foundation": "house",
           "mobile_home": "mobile", "mobile_homes": "mobile", "mh": "mobile"}
LOW, JUDGMENT, HIGH = "low", "judgment", "high"

CURVES = {
    "house": {
        "v": (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5,
              5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0, 8.5, 9.0, 9.5,
              10.0, 10.5, 11.0, 11.5, 12.0, 12.5, 13.0, 13.5, 14.0, 14.5,
              15.0, 15.5, 16.0, 16.5, 17.0, 17.5, 18.0, 18.5, 19.0, 19.5,
              20.0, 20.5, 21.0, 21.5, 22.0, 22.5, 23.0, 23.5, 24.0, 24.5,
              25.0),
        "low": (2.94, 2.94, 2.916, 2.866, 2.816, 2.767, 2.711, 2.618, 2.568, 2.469,
                2.417, 2.32, 2.246, 2.146, 2.049, 1.95, 1.873, 1.774, 1.675, 1.576,
                1.476, 1.377, 1.278, 1.179, 1.091, 1.005, 0.906, 0.806, 0.732, 0.633,
                0.558, 0.484, 0.429, 0.355, 0.285, 0.236, 0.136, 0.062, 0.0, 0.0,
                0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
                0.0),
        "high": (5.968, 5.968, 5.968, 5.918, 5.893, 5.819, 5.769, 5.695, 5.616, 5.521,
                 5.422, 5.298, 5.174, 5.074, 4.95, 4.804, 4.677, 4.529, 4.38, 4.231,
                 4.082, 3.917, 3.759, 3.61, 3.448, 3.288, 3.128, 2.965, 2.807, 2.659,
                 2.494, 2.345, 2.196, 2.072, 1.923, 1.797, 1.65, 1.55, 1.427, 1.304,
                 1.203, 1.129, 1.03, 0.955, 0.881, 0.839, 0.782, 0.757, 0.732, 0.732,
                 0.732),
    },
    "mobile": {
        "v": (0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.25,
              2.5, 2.75, 3.0, 3.25, 3.5, 3.75, 4.0, 4.25, 4.5, 4.75,
              5.0, 5.25, 5.5, 5.75, 6.0, 6.25, 6.5, 6.75, 7.0, 7.25,
              7.5, 7.75, 8.0, 8.25, 8.5, 8.75, 9.0, 9.25, 9.5, 9.75,
              10.0, 10.25, 10.5, 10.75, 11.0, 11.25, 11.5, 11.75, 12.0, 12.25,
              12.5, 12.75, 13.0, 13.25, 13.5, 13.75, 14.0, 14.25, 14.5, 14.75,
              15.0, 15.25, 15.5, 15.75, 16.0),
        "low": (1.905, 1.905, 1.905, 1.905, 1.905, 1.905, 1.905, 1.905, 1.904, 1.897,
                1.89, 1.882, 1.882, 1.875, 1.868, 1.86, 1.853, 1.838, 1.83, 1.823,
                1.816, 1.801, 1.793, 1.778, 1.771, 1.756, 1.741, 1.734, 1.719, 1.704,
                1.697, 1.682, 1.667, 1.652, 1.645, 1.63, 1.615, 1.6, 1.593, 1.578,
                1.563, 1.548, 1.541, 1.526, 1.519, 1.504, 1.489, 1.481, 1.472, 1.459,
                1.452, 1.439, 1.429, 1.422, 1.415, 1.407, 1.406, 1.392, 1.392, 1.385,
                1.377, 1.377, 1.377, 1.377, 1.37),
        "high": (2.499, 2.499, 2.499, 2.499, 2.499, 2.499, 2.499, 2.499, 2.499, 2.491,
                 2.491, 2.484, 2.476, 2.475, 2.469, 2.462, 2.454, 2.442, 2.432, 2.425,
                 2.417, 2.403, 2.395, 2.387, 2.373, 2.365, 2.35, 2.343, 2.328, 2.313,
                 2.298, 2.291, 2.276, 2.261, 2.249, 2.239, 2.224, 2.209, 2.194, 2.179,
                 2.165, 2.15, 2.135, 2.12, 2.106, 2.098, 2.083, 2.068, 2.053, 2.038,
                 2.024, 2.011, 1.994, 1.986, 1.972, 1.957, 1.949, 1.934, 1.92, 1.912,
                 1.897, 1.89, 1.876, 1.868, 1.86),
    },
}


def kind_of(name):
    k = str(name).strip().lower()
    k = ALIASES.get(k, k)
    if k not in CURVES:
        raise KeyError("no flood danger curve '{}' (house or mobile)".format(name))
    return k


def _interp(x, xs, ys):
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:                       # bisection: xs is increasing
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    t = (x - xs[lo]) / (xs[hi] - xs[lo])
    return ys[lo] + t * (ys[hi] - ys[lo])


def depth_at(kind, level, velocity_fts):
    """Depth (ft) of the "low" or "high" boundary of chart `kind` at a velocity (ft/s)."""
    c = CURVES[kind_of(kind)]
    if level not in (LOW, HIGH):
        raise KeyError("level must be 'low' or 'high'")
    v = max(0.0, float(velocity_fts))
    return _interp(v, c["v"], c[level])


def thresholds(kind, velocity_fts):
    """(low boundary ft, high boundary ft) at a velocity."""
    return depth_at(kind, LOW, velocity_fts), depth_at(kind, HIGH, velocity_fts)


def zone(kind, depth_ft, velocity_fts):
    """"low", "judgment" or "high" - a depth on a boundary takes the higher zone (ND 5.3).

    A point beyond the chart's axes takes the high zone: the figure does not say a
    faster or deeper flood is safer. A negative velocity is read at 0."""
    k = kind_of(kind)
    vmax, dmax = AXES[k]
    v = float(velocity_fts)
    d = float(depth_ft)
    # M05: a cell beyond the velocity axis is high danger only if it holds water; a dry cell
    # (depth <= 0) with a huge velocity is not a hazard. The depth-axis branch (d > dmax) is
    # never dry, so it needs no guard. A dry, fast cell then falls through to LOW below.
    if d > dmax or (v > vmax and d > 0):
        return HIGH
    lo, hi = thresholds(kind, max(0.0, v))
    if d >= hi:
        return HIGH
    if d >= lo and d > 0:
        return JUDGMENT
    return LOW


def polygons(kind):
    """(high zone polygon, judgment zone polygon) as [[velocity ft/s, depth ft], ...] within the
    chart's axes - the form ND Dam Breach Runner / Screening's nd_hazard.py reads."""
    k = kind_of(kind)
    c, (vmax, dmax) = CURVES[k], AXES[k]
    hi = [[v, d] for v, d in zip(c["v"], c["high"])]
    lo = [[v, d] for v, d in zip(c["v"], c["low"])]
    high = hi + [[vmax, dmax], [0.0, dmax]]
    judgment = lo + hi[::-1]
    return high, judgment


# ---------------------------------------------------------------- drawing only (Core 1.5.2) --
# PierreD, 2026-11-16: the chart lines looked bumpy. The table is a hand digitization (a point every
# 0.5 ft/s for houses, 0.25 ft/s for mobile homes) and a chart that joins its points with straight
# lines shows every small digitizing step as a kink. Charts now DRAW a smoothed line through the
# same table (Gaussian-weighted local-linear fit, bandwidth DRAW_SMOOTH_WIDTH x the table spacing;
# a line that reaches the velocity axis stays on it). It is for drawing only: zone(), thresholds()
# and the table (and table_sha256) are unchanged, so no classification changes. The drawn line is
# within drawn_offset_ft() of the table: 0.021 ft (houses) and 0.004 ft (mobile homes).
DRAW_SMOOTH_WIDTH = 1.5
DRAW_POINTS = 241


def _local_linear(xs, ys, x, h):
    sw = sx = sy = sxx = sxy = 0.0
    for xi, yi in zip(xs, ys):
        u = (xi - x) / h
        if abs(u) > 4.0:
            continue
        w = math.exp(-0.5 * u * u)
        dx = xi - x
        sw += w
        sx += w * dx
        sy += w * yi
        sxx += w * dx * dx
        sxy += w * dx * yi
    den = sw * sxx - sx * sx
    return (sxx * sy - sx * sxy) / den if den > 1e-12 else sy / sw


def smooth_points(v, d, d_max=None, n=DRAW_POINTS, width=DRAW_SMOOTH_WIDTH):
    """[(velocity, depth), ...] n points of a smoothed line through the table points (v, d), for
    DRAWING only. A zero tail (the line has reached the velocity axis) stays exactly at 0 from the
    first tabulated zero on, and the line is kept within 0..d_max. Pure Python."""
    v = [float(x) for x in v]
    d = [float(x) for x in d]
    if len(v) < 3:
        return list(zip(v, d))
    gaps = sorted(b - a for a, b in zip(v, v[1:]))
    h = max(1e-9, width * gaps[len(gaps) // 2])
    iz = len(d)
    while iz > 1 and d[iz - 1] <= 0.0 and d[iz - 2] <= 0.0:
        iz -= 1
    vs, ds = v[:iz], d[:iz]
    tail = iz < len(d)
    out = []
    for k in range(n):
        x = v[0] + (v[-1] - v[0]) * k / (n - 1)
        y = 0.0 if (tail and x >= vs[-1]) else _local_linear(vs, ds, x, h)
        y = max(0.0, y)
        if d_max is not None:
            y = min(float(d_max), y)
        out.append((x, y))
    return out


def drawn_line(kind, level, n=DRAW_POINTS):
    """The smoothed "low" or "high" boundary of chart `kind` as drawn on the charts."""
    k = kind_of(kind)
    if level not in (LOW, HIGH):
        raise KeyError("level must be 'low' or 'high'")
    c = CURVES[k]
    return smooth_points(c["v"], c[level], AXES[k][1], n=n)


def drawn_polygons(kind, n=DRAW_POINTS):
    """{"low", "judgment", "high"} closed polygons [(velocity ft/s, depth ft), ...] for DRAWING the
    chart: the smoothed lines (drawn_line). Classification uses zone() on the table, not these."""
    k = kind_of(kind)
    vmax, dmax = AXES[k]
    lo, hi = drawn_line(k, LOW, n), drawn_line(k, HIGH, n)
    return {"low": [(v, 0.0) for v, _d in lo] + lo[::-1],
            "judgment": lo + hi[::-1],
            "high": hi + [(vmax, dmax), (0.0, dmax)]}


def drawn_offset_ft(kind):
    """The largest depth (ft) between the drawn (smoothed) lines and the table, both lines."""
    k = kind_of(kind)
    worst = 0.0
    for level in (LOW, HIGH):
        for v, d in drawn_line(k, level):
            worst = max(worst, abs(d - depth_at(k, level, v)))
    return worst


def table_sha256():
    """SHA-256 of the table (canonical JSON) - recorded with every classification."""
    text = json.dumps({k: {f: list(v) for f, v in c.items()} for k, c in sorted(CURVES.items())},
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def check():
    """Problems of the table ([] = consistent): increasing velocities ending at the axis
    maximum, depths within the axes, low <= high."""
    out = []
    for k, c in CURVES.items():
        v, lo, hi = c["v"], c["low"], c["high"]
        vmax, dmax = AXES[k]
        if not (len(v) == len(lo) == len(hi)) or len(v) < 2:
            out.append("{}: columns of different length".format(k))
            continue
        if any(b <= a for a, b in zip(v, v[1:])):
            out.append("{}: velocities not increasing".format(k))
        if v[0] != 0.0 or v[-1] != vmax:
            out.append("{}: velocities do not run 0-{:g} ft/s".format(k, vmax))
        if any(not (0.0 <= x <= dmax) for x in list(lo) + list(hi)):
            out.append("{}: a depth outside 0-{:g} ft".format(k, dmax))
        if any(a > b for a, b in zip(lo, hi)):
            out.append("{}: low boundary above the high boundary".format(k))
    return out


def chart_file(digitized_by="", checked_by="", digitized_on="", notes_extra="", signed_off_by="",
               signed_off_on=""):
    """The acer_tm11_charts.json content (nd_hazard.py format) from this table. Status
    "digitized" when an engineer is named (signed_off_by, else digitized_by, else checked_by:
    one engineer is enough since 1.18.1; a second checker is optional); otherwise "not digitized"
    with the polygons kept, so nd_hazard.py's chart method waits for the sign-off."""
    by, chk = str(digitized_by or "").strip(), str(checked_by or "").strip()
    signer = str(signed_off_by or "").strip() or by or chk
    signed = bool(signer)
    charts = {}
    for k, title in (("house", "Houses built on foundations"), ("mobile", "Mobile homes")):
        high, judgment = polygons(k)
        charts[k] = {"title": title, "figure": FIGURES[k], "v_max_fts": AXES[k][0],
                     "d_max_ft": AXES[k][1], "high": high, "judgment": judgment,
                     "tolerance": 0.01}
    notes = ("Zone polygons from damsuite.tm11_curves (table SHA-256 {}): the table digitized from "
             "REG_05.2026 Figs 5.1 / 5.2, linear between the tabulated velocities. Axes (velocity, "
             "depth): ND Fig. 5.1 = TM 11 Fig. 2 velocity 0-25 ft/s, depth 0-10 ft; ND Fig. 5.2 = "
             "TM 11 Fig. 3 velocity 0-16 ft/s, depth 0-3 ft. ".format(table_sha256()))
    if not signed:
        notes += ("Status stays 'not digitized' until the engineer who signs the curves off is "
                  "recorded (signed_off_by, or ND Dam Hazard > Chart sign-off; one engineer is "
                  "enough, a second checker is optional). ")
    else:
        notes += "Signed off by {}{}{}. ".format(
            signer, " on " + str(signed_off_on or digitized_on) if (signed_off_on or digitized_on)
            else "", "; checked by " + chk if chk and chk.lower() != signer.lower() else "")
    return {"status": "digitized" if signed else "not digitized",
            "source": "Reclamation (1988), ACER Technical Memorandum No. 11, Downstream Hazard "
                      "Classification Guidelines: Fig. 2 houses built on foundations (ND Fig. "
                      "5.1), Fig. 3 mobile homes (ND Fig. 5.2)",
            "digitized_from": SOURCE, "digitized_by": by, "digitized_on": digitized_on,
            "checked_by": chk, "signed_off_by": signer, "signed_off_on": str(
                signed_off_on or digitized_on or ""),
            "notes": (notes + notes_extra).strip(), "charts": charts}


def default_chart_file():
    """The chart file shipped with the Breach Runner and the Screening (core/acer_tm11_charts.json):
    this table's zone polygons, signed off by SIGNED_OFF_BY on SIGNED_OFF_ON. Identical in both
    plugins; the Hazard Helper's chart sign-off tool writes the same file for another engineer."""
    return chart_file(digitized_by=SIGNED_OFF_BY, checked_by="", digitized_on=SIGNED_OFF_ON,
                      notes_extra=("Shipped with the suite: the engineer who digitized the table "
                                   "signed it off for the suite's default (release 1.18.1)."),
                      signed_off_by=SIGNED_OFF_BY, signed_off_on=SIGNED_OFF_ON)

# --------------------------------------------------------- chart summary --
# DamSafety_Hazard/dvchart.py. The filter that chooses the points is stage 1
# (structures.habitable_only, dvchart.select lines 436-501 without the zone).
# The lines below are the zone stored on each point and the summary the
# chart prints. draw() is not here.

from damsuite_core.hazard.structures import habitable_only

# dvchart.py lines 54-57, 60, 69-71
ZONE_TEXT = {HIGH: "high", JUDGMENT: "MEDIUM", LOW: "low"}
ZONE_RANK = {HIGH: 3, JUDGMENT: 2, LOW: 1}
# official REG_05.2026 Fig. 5.1 / 5.2 fills (dvchart.py line 57)
COLORS = {"high": "#EF9897", "judgment": "#F9F4A3", "low": "#C4E0AD"}
TRACE_FT = 0.1
KIND_HOUSE, KIND_MOBILE = "house", "mobile"
TYPE_MOBILE = "Mobile home"
SAMPLING_PEAK = "peak depth and peak velocity over the structure's wet cells"
# The zone column write_csv writes (dvchart.py lines 75-77 and 605). The
# CSV file itself is not written here.
CSV_ZONE_COLUMN = "zone"

# constants.py lines 207-212. Integer keys are the raster legend
# (CLASS_HIGH 1, CLASS_JUDGMENT 2, CLASS_LOW 3). The chart summary uses
# the strings above, and ZONE_TEXT["judgment"] is "MEDIUM".
ZONE_LABELS = {1: "HIGH", 2: "JUDGMENT", 3: "LOW", -9999: "NO DATA"}
ZONE_NAMES_REG05 = {1: "HIGH DANGER ZONE", 2: "JUDGMENT ZONE", 3: "LOW DANGER ZONE"}

PLOTTING_LEFT_OUT = (
    "The chart PNG is not drawn. DamSafety_Hazard/dvchart.py draw() "
    "lines 652-727 imports matplotlib. Plotting is left out."
)


def _text(v):
    # dvchart.py lines 94-99, the part chart_kind uses
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    return str(v).strip()


def chart_kind(rec):
    """'mobile' for a mobile home, else 'house'. dvchart.py lines 300-305."""
    typ = _text(rec.get("acer_type", rec.get("ACER_Type"))) or "Habitable"
    if typ.lower() == TYPE_MOBILE.lower() or "mobile" in typ.lower():
        return KIND_MOBILE
    return KIND_HOUSE


def assign_zones(points):
    """Zone each habitable chart point. dvchart.py ``select`` lines 459-472.

    ``points`` are the dicts ``habitable_only`` returns (depth_ft,
    velocity_fps, acer_type). The input dicts are not mutated. A depth on
    a boundary takes the higher zone, because ``zone`` does. The smoothed
    line is not consulted.
    """
    out = []
    for p in points or []:
        q = dict(p)
        d = float(q["depth_ft"])
        v = float(q["velocity_fps"])
        kind = chart_kind(q)
        q["chart"] = kind
        q["zone"] = zone(kind, d, v)
        q["depth_ft"] = d
        q["velocity_fps"] = v
        q["trace_depth"] = bool(round(d, 2) <= TRACE_FT)
        out.append(q)
    return out


def counts(points):
    """dvchart.py lines 504-519."""
    c = {HIGH: 0, JUDGMENT: 0, LOW: 0, "total": 0, "by_chart": {},
         "911": 0, "reviewed_habitable": 0, "trace": 0}
    for p in points:
        c[p["zone"]] += 1
        c["total"] += 1
        e = c["by_chart"].setdefault(p["chart"], {HIGH: 0, JUDGMENT: 0, LOW: 0})
        e[p["zone"]] += 1
        if p.get("role") == "reviewed_habitable" or (
                p.get("role") != "911" and p.get("reviewed") and not p.get("has_911")):
            c["reviewed_habitable"] += 1
        else:
            c["911"] += 1
        if p.get("trace_depth"):
            c["trace"] += 1
    return c


def counts_text(c):
    """dvchart.py lines 522-524."""
    return "{} plotted habitable structure(s): {} high, {} MEDIUM (judgment), {} low".format(
        c["total"], c[HIGH], c[JUDGMENT], c[LOW])


def left_out_note(left):
    """dvchart.py lines 527-538."""
    n = int(left.get("unreviewed_non911") or 0)
    if not n:
        return ""
    hab = int(left.get("unreviewed_non911_habitable") or 0)
    msg = ("{} unreviewed non-911 wet structure(s) are not plotted (ND 911 address "
           "points are the only habitable points on this chart until an engineer "
           "reviews them in Hazard)".format(n))
    if hab:
        msg += ("; {} of them Hazard already flags as habitable - they appear here "
                "only after that review".format(hab))
    return msg


def title_lines(meta, c, left=None):
    """dvchart.py lines 541-555."""
    dam = " ".join(x for x in (meta.get("dam_id"), meta.get("dam_name")) if x) or "(dam not named)"
    src = meta.get("source") or "(source not given)"
    first = "{} - {} - run {}".format(dam, src, meta.get("run_date") or "?")
    if meta.get("scenario"):
        first += " ({})".format(meta["scenario"])
    second = counts_text(c)
    third = "Depth-velocity chart, habitable structures only (ND 911 address points until reviewed); "
    third += meta.get("sampling") or SAMPLING_PEAK
    note = left_out_note(left or {})
    if note:
        third += ". " + note
    if meta.get("no_velocity"):
        third += ". No velocity raster; points are shown at 0 ft/s (depth only)"
    return first, second, third


def zone_csv(zone_name):
    """The zone cell ``write_csv`` writes. dvchart.py line 605. ``judgment`` is ``MEDIUM``."""
    return ZONE_TEXT[zone_name]


def zone_polygons(kind):
    """dvchart.py lines 559-569. Closed polygons as ``zone()`` reads the table."""
    high, judgment = polygons(kind)
    vmax, dmax = AXES[kind]
    c = CURVES[kind]
    vs = list(c["v"])
    lo = list(c["low"])
    low = [(vs[i], 0.0) for i in range(len(vs))] + [(vs[i], lo[i]) for i in range(len(vs) - 1, -1, -1)]
    return {"low": low, "judgment": [(p[0], p[1]) for p in judgment],
            "high": [(p[0], p[1]) for p in high], "v_max": vmax, "d_max": dmax}


def _module():
    import sys
    return sys.modules[__name__]


def drawn_zone_polygons(kind):
    """dvchart.py lines 572-583. Smoothed polygons when this module still has them.

    An attribute delete of ``drawn_polygons`` (the plugin's stand-in for an
    older Core) falls back to the table polygons. Classification does not
    call this.
    """
    fn = getattr(_module(), "drawn_polygons", None)
    if fn is None:
        return zone_polygons(kind)
    vmax, dmax = AXES[kind]
    out = dict(fn(kind))
    out.update({"v_max": vmax, "d_max": dmax})
    return out


def smoothing_note():
    """dvchart.py lines 586-593. Empty when ``drawn_offset_ft`` is absent."""
    off = getattr(_module(), "drawn_offset_ft", None)
    if off is None:
        return ""
    worst = max(off(KIND_HOUSE), off(KIND_MOBILE))
    return ("Zone lines are drawn smoothed through the REG_05.2026 table, within {:.2f} ft of the "
            "table the zones are decided on".format(max(0.01, worst)))


def chart(structs, wet_min=0.0, meta=None):
    """Habitable chart points, each with its ACER TM-11 zone, and the summary.

    Uses stage 1 ``habitable_only`` for who is plotted. Does not set
    ``zone`` on the structure records. Does not draw a PNG. ``meta`` is
    the title's dam id, dam name, source, run_date, sampling, scenario
    and no_velocity flag (dvchart.py ``build`` lines 740-749).
    """
    base = habitable_only(structs, wet_min=wet_min)
    pts = assign_zones(base["points"])
    c = counts(pts)
    meta = dict(meta or {})
    meta.setdefault("sampling", SAMPLING_PEAK)
    left = base["left_out"]
    return {
        "points": pts,
        "left_out": left,
        "counts": c,
        "text": counts_text(c),
        "note": left_out_note(left),
        "title": title_lines(meta, c, left),
        "plotting": PLOTTING_LEFT_OUT,
    }
