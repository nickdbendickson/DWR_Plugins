"""How big the first model domain is, and how far a domain grows when the flood leaves it
(Runner 3.167.0).

Two things the domain-growth loop in workflow.run_dam got wrong on flat ground (Absaraka ND00199,
Boann ACC, 1,613 ac-ft, a flood that reaches 24 mi down a nearly level valley):

1. The first domain was whatever initial_length_mi / half_width_mi said (4 mi / 1 mi from the
   dialog or the command line), and every pass that found the flood leaving moved each such edge
   out by the same fixed expand_step_mi (3 mi). Two runs, started on 16 mi / 6.1 mi, spent 98 and
   164 min on 2 and 3 passes and still lost 21 % and 13 % of the volume through the east edge.
   One run started on a domain that was big enough finished in one 61 min pass.
2. max_extent_mi (the largest domain) was only checked when a domain GREW, never on the first
   domain, so a first domain larger than the cap ran unchecked.

This module holds the arithmetic, with no terrain, files or flood engine, so it is cheap to test:

  first_domain(volume_m3, ...)   the first domain's length and half-width from the breach volume
  first_bounds(path, ...)        the first domain's box round the trace, carried on past the
                                 trace's end in the flow direction (3.169.0)
  cap_bounds(bounds, ...)        the first domain cut to max_extent_mi (pass 1 obeys the cap)
  growth_steps(over, ...)        how far each flagged edge moves, in proportion to the share of
                                 the breach volume that left through it
  grow_bounds(bounds, ...)       the grown domain, cut to max_extent_mi

Every function is deterministic (no randomness, no clock, no file). The constants are
engineering estimates, fitted to the Absaraka runs and checked against the flooded-area to
volume ratios of the other dams' run reports (docs/CHANGELOG.md, Runner 3.167.0); they size
a first guess that the growth loop then corrects, they are not a flood model. A user-set
initial_length_mi / half_width_mi always wins: RunSettings.initial_length_auto and
half_width_auto are False unless the command line found the key left out.
"""
import math

import numpy as np

from .units import FT, ACFT, MILE

ACRE = 4046.8564224

# nominal mean depth of the flooded area (ft). Flooded area = breach volume / this depth. The
# flooded-area to volume ratio of the ND dams' runs is 0.76 to 6.5 ac per ac-ft, a mean depth of
# 0.15 to 1.3 ft; Absaraka (the flattest, the longest flood) is 0.37 ft. 0.4 ft is the shallow
# end, so the area, and the domain, is the generous one.
DEPTH_FT = 0.4
# length : width of the flooded area along the (sinuous) flow path the trace follows. Absaraka's
# 6.3 sq mi of flood (1,613 ac-ft over 0.4 ft) lies in a 24 mi reach about 0.27 mi wide, and the
# trace is about twice as long as the straight reach. 100 puts the trace at 25 mi before MARGIN.
ASPECT = 100.0
# the first domain is this many times the estimate (the estimate is the reach; the domain must
# hold it with room beyond: Absaraka's 96 h flood reaches 23.9 mi east; the 168 h flood of run 4
# is still moving past a 48 mi trace). 3.167.0 had 1.5 (a 37.6 mi trace); 3.169.0 1.8 (45.2 mi).
MARGIN = 1.8
# the half-width of the domain is this fraction of the trace length
WIDTH_FRACTION = 0.17   # 3.167.0: 0.2; the room goes to the flow direction (TAIL_FRACTION)
# 3.169.0: the trace is a steepest-descent line, and on flat ground the flood does not stop where
# it stops. Absaraka run 4 (trace 48 mi, domain 39 x 24 mi, 168 h): the flood front reached the
# north edge, N 5,217,700, at E 665.6 km, 15 km north and 6 km east of the trace's end, the way the
# trace was heading there (NNE, 0.51 / 0.86). So the first domain goes on past the trace's end
# for TAIL_FRACTION x the trace length, straight on in the direction of the trace's last
# HEADING_MI, and the box is drawn round that too.
TAIL_FRACTION = 0.25
HEADING_MI = 3.0
# a trace that stopped short of the length asked for (a pit, a closed basin) has no flow
# direction to go on in: it is carried on only when it is at least this share of the length
TAIL_MIN_TRACE_SHARE = 0.9
# the sides the flow runs away from (the trace's overall direction, dam to the end of the carried
# on trace, points away from the side by at least UPSTREAM_COS) get this fraction of the buffer,
# but never less than UPSTREAM_FLOOR_MI. The flood does not go upstream; the room is spent
# downstream, inside max_extent_mi (Absaraka run 4: nothing at the west edge).
UPSTREAM_FRACTION = 0.25
UPSTREAM_FLOOR_MI = 2.0
UPSTREAM_COS = 0.5
# the dialog's first domain, and the least the estimate may give
FLOOR_LENGTH_MI = 4.0
FLOOR_HALF_WIDTH_MI = 1.0
# a first estimate is held to this multiple of the largest domain (trace length) and this
# fraction of it (half-width): the trace is sinuous (about twice its straight reach) and the
# domain is a box round it
LENGTH_CAP_OF_EXTENT = 1.25
HALF_WIDTH_CAP_OF_EXTENT = 0.3
# growth: the reach beyond an edge scales as (1 - f) ** -GROWTH_EXPONENT, f the share of the
# breach volume that left through the edge. On flat ground the front spreads as a sheet and then
# as a thin, long tail, so the reach is far more sensitive to the volume than the square root the
# first-domain estimate uses. Absaraka: 22.7 % left through an edge 14.6 mi from the dam and the
# flood went on to 23.9 mi (+9.3 mi); exponent 2 gives +9.8 mi.
GROWTH_EXPONENT = 2.0
MAX_SHARE = 0.9
# an edge never moves out more than this many times expand_step_mi in one pass
MAX_STEP_FACTOR = 5.0


def first_domain(volume_m3, depth_ft=DEPTH_FT, max_extent_mi=None,
                 floor_length_mi=FLOOR_LENGTH_MI, floor_half_width_mi=FLOOR_HALF_WIDTH_MI):
    """The first domain from the breach volume (m3): {length_mi, half_width_mi, area_ac,
    reach_mi, capped, basis, ...}. length_mi is the downstream trace length (workflow's
    initial_length_mi), half_width_mi the buffer round it. The flooded area is volume /
    depth_ft; the reach is sqrt(area x ASPECT); the trace is MARGIN x the reach and the buffer
    WIDTH_FRACTION of the trace, never under the dialog's 4 mi / 1 mi, and never over
    LENGTH_CAP_OF_EXTENT / HALF_WIDTH_CAP_OF_EXTENT times max_extent_mi (when there is one)."""
    v = float(volume_m3 or 0.0)
    d = max(float(depth_ft), 0.01) * FT
    area_m2 = v / d if v > 0.0 else 0.0
    reach_m = math.sqrt(area_m2 * ASPECT)
    length_mi = max(float(floor_length_mi), MARGIN * reach_m / MILE)
    half_mi = max(float(floor_half_width_mi), WIDTH_FRACTION * length_mi)
    capped = False
    if max_extent_mi:
        cap = float(max_extent_mi)
        if length_mi > LENGTH_CAP_OF_EXTENT * cap:
            length_mi, capped = LENGTH_CAP_OF_EXTENT * cap, True
        if half_mi > HALF_WIDTH_CAP_OF_EXTENT * cap:
            half_mi, capped = HALF_WIDTH_CAP_OF_EXTENT * cap, True
    length_mi, half_mi = round(length_mi, 2), round(half_mi, 2)
    return {"length_mi": length_mi, "half_width_mi": half_mi,
            "tail_mi": round(TAIL_FRACTION * length_mi, 2),
            "area_ac": round(area_m2 / ACRE, 1), "reach_mi": round(reach_m / MILE, 2),
            "capped": capped, "depth_ft": float(depth_ft), "volume_acft": round(v / ACFT, 1),
            "basis": ("breach volume {:,.0f} ac-ft over {:g} ft = {:,.0f} ac; reach "
                      "sqrt(area x {:g}) = {:.1f} mi; trace {:g} x reach, half-width {:g} x "
                      "trace: {:.1f} mi and {:.1f} mi{}; carried on {:.1f} mi past the trace's "
                      "end").format(
                v / ACFT, depth_ft, area_m2 / ACRE, ASPECT, reach_m / MILE, MARGIN,
                WIDTH_FRACTION, length_mi, half_mi,
                " (held to the largest domain)" if capped else "",
                TAIL_FRACTION * length_mi)}


def resolve_first_domain(st, volume_m3):
    """(initial_length_mi, half_width_mi, info) for this run. A setting the user gave is kept
    as it is; one left out (st.initial_length_auto / st.half_width_auto, set by the command
    line when the key is missing or null) takes the estimate. info is None when nothing was
    estimated."""
    auto_l = bool(getattr(st, "initial_length_auto", False))
    auto_w = bool(getattr(st, "half_width_auto", False))
    if not (auto_l or auto_w):
        return float(st.initial_length_mi), float(st.half_width_mi), None
    est = first_domain(volume_m3, getattr(st, "first_domain_depth_ft", None) or DEPTH_FT,
                       getattr(st, "max_extent_mi", None))
    length = est["length_mi"] if auto_l else float(st.initial_length_mi)
    half = est["half_width_mi"] if auto_w else float(st.half_width_mi)
    est = dict(est, used_length_mi=length, used_half_width_mi=half,
               length_from="estimate" if auto_l else "setting",
               half_width_from="estimate" if auto_w else "setting")
    return length, half, est


def tail_heading(path, span_m):
    """The unit vector (dx, dy) the trace is heading at its end: from the point span_m of arc
    length before the end to the end. None for a path with no length."""
    pts = [(float(p[0]), float(p[1])) for p in path]
    if len(pts) < 2:
        return None
    acc, j = 0.0, len(pts) - 1
    while j > 0 and acc < span_m:
        acc += math.hypot(pts[j][0] - pts[j - 1][0], pts[j][1] - pts[j - 1][1])
        j -= 1
    dx, dy = pts[-1][0] - pts[j][0], pts[-1][1] - pts[j][1]
    n = math.hypot(dx, dy)
    return None if n < 1e-9 else (dx / n, dy / n)


def trace_tail(path, trace_len_m, length_m, tail_fraction=TAIL_FRACTION, heading_mi=HEADING_MI):
    """The trace carried on past its end: (points, heading), points the straight line from the
    end for tail_fraction x length_m at the trace's end heading, one every ~1/20 of it, the last
    one the tail's end. ([], None) when the trace stopped short of the length asked for
    (trace_len_m under TAIL_MIN_TRACE_SHARE x length_m: a pit, a closed basin), has no
    heading, or tail_fraction is 0."""
    if not path or tail_fraction <= 0 or length_m <= 0 or \
            trace_len_m < TAIL_MIN_TRACE_SHARE * length_m:
        return [], None
    h = tail_heading(path, min(heading_mi * MILE, 0.15 * length_m))
    if h is None:
        return [], None
    end, tail = path[-1], tail_fraction * length_m
    return [(float(end[0]) + h[0] * tail * k / 20.0, float(end[1]) + h[1] * tail * k / 20.0)
            for k in range(1, 21)], h


def first_bounds(path, dam_xy, buffer_m, length_m, trace_len_m, snap=1.0,
                 tail_fraction=TAIL_FRACTION, upstream_fraction=UPSTREAM_FRACTION):
    """(bounds, info): the first domain round the flow trace, as terrain.path_bounds(path +
    [dam_xy], buffer_m, snap) but 3.169.0 (a) carried on past the trace's end in its heading
    (trace_tail) and (b) with a shorter buffer on the side(s) the flow runs away from. info:
    tail_mi, heading, tail_end, upstream_sides, buffer_mi {side: mi}, plain bounds without
    either (bounds_plain)."""
    pts = [(float(p[0]), float(p[1])) for p in path] + [(float(dam_xy[0]), float(dam_xy[1]))]
    tail, heading = trace_tail(path, trace_len_m, length_m, tail_fraction)
    allp = pts + tail
    xs, ys = [p[0] for p in allp], [p[1] for p in allp]
    buf = {"W": float(buffer_m), "S": float(buffer_m), "E": float(buffer_m), "N": float(buffer_m)}
    up = []
    if upstream_fraction is not None and upstream_fraction < 1.0:
        end = tail[-1] if tail else (pts[len(path) - 1] if path else allp[-1])
        dx, dy = end[0] - float(dam_xy[0]), end[1] - float(dam_xy[1])
        n = math.hypot(dx, dy)
        if n > 0.0:
            dx, dy = dx / n, dy / n
            short = min(float(buffer_m), max(upstream_fraction * float(buffer_m),
                                              UPSTREAM_FLOOR_MI * MILE))
            for side, c in (("W", dx), ("E", -dx), ("S", dy), ("N", -dy)):
                if c >= UPSTREAM_COS:
                    buf[side] = short
                    up.append(side)
    b = [min(xs) - buf["W"], min(ys) - buf["S"], max(xs) + buf["E"], max(ys) + buf["N"]]
    sn = snap if snap and snap > 0 else 1.0
    bounds = tuple(math.floor(v / sn) * sn if i < 2 else math.ceil(v / sn) * sn
                   for i, v in enumerate(b))
    xs0, ys0 = [p[0] for p in pts], [p[1] for p in pts]
    plain = tuple(math.floor(v / sn) * sn if i < 2 else math.ceil(v / sn) * sn
                  for i, v in enumerate([min(xs0) - buffer_m, min(ys0) - buffer_m,
                                         max(xs0) + buffer_m, max(ys0) + buffer_m]))
    return bounds, {"tail_mi": round(tail_fraction * length_m / MILE, 2) if tail else 0.0,
                    "heading": None if heading is None else [round(heading[0], 3), round(heading[1], 3)],
                    "tail_end": None if not tail else [round(tail[-1][0], 1), round(tail[-1][1], 1)],
                    "tail_points": tail, "upstream_sides": up,
                    "buffer_mi": {k: round(v / MILE, 2) for k, v in buf.items()},
                    "bounds_plain": plain}


def _axis_window(lo, hi, cap, keep_lo, keep_hi, pts, margin, snap):
    """(a, a + w) with w <= cap, inside (lo, hi): the window that holds [keep_lo, keep_hi]
    (with margin to spare when the cap allows) and the most of pts; the lowest a on a tie."""
    w = math.floor(cap / snap) * snap if snap and snap > 0 else float(cap)
    first = last = None
    for m in (margin, 0.0):
        first = max(lo, keep_hi + m - w)
        last = min(hi - w, keep_lo - m)
        if first <= last:
            break
    else:
        first = last = max(lo, min(hi - w, keep_lo))
    cands = {first, last}
    for p in pts:
        for c in (p - margin, p + margin - w):
            if first <= c <= last:
                cands.add(c)
    arr = np.sort(np.asarray(list(pts), dtype=float))
    best, best_n = first, -1
    for a in sorted(cands):
        if snap and snap > 0:                    # on the cell lattice of the original bounds
            a = lo + math.ceil((a - lo) / snap - 1e-9) * snap
            a = min(max(a, first), last) if first <= last else a
        n = int(np.searchsorted(arr, a + w, side="right") - np.searchsorted(arr, a, side="left"))
        if n > best_n:
            best, best_n = a, n
    return best, best + w


def cap_bounds(bounds, max_extent_m, keep_xy, path_xy=(), snap=1.0, margin_m=0.0):
    """The first domain cut to max_extent_m: (bounds, cut), cut the axes that were cut. An axis
    longer than the cap becomes a window of the cap's size (down to a whole cell) that holds
    every keep_xy point (the dam and the inflow point) with margin_m to spare when the cap
    allows, and as much of path_xy (the flow trace) as it can. Bounds within the cap come back
    as given. max_extent_m 0 or None: no cap."""
    xmin, ymin, xmax, ymax = [float(b) for b in bounds]
    if not max_extent_m or max_extent_m <= 0:
        return (xmin, ymin, xmax, ymax), []
    keep = [(float(x), float(y)) for x, y in keep_xy]
    px = [float(p[0]) for p in path_xy]
    py = [float(p[1]) for p in path_xy]
    cut = []
    if xmax - xmin > max_extent_m:
        xmin, xmax = _axis_window(xmin, xmax, max_extent_m, min(k[0] for k in keep),
                                  max(k[0] for k in keep), px, margin_m, snap)
        cut.append("E-W")
    if ymax - ymin > max_extent_m:
        ymin, ymax = _axis_window(ymin, ymax, max_extent_m, min(k[1] for k in keep),
                                  max(k[1] for k in keep), py, margin_m, snap)
        cut.append("N-S")
    return (xmin, ymin, xmax, ymax), cut


def edge_distance(bounds, edge, dam_xy):
    """Metres from the dam to the edge, across the domain."""
    xmin, ymin, xmax, ymax = bounds
    return {"E": xmax - dam_xy[0], "W": dam_xy[0] - xmin,
            "N": ymax - dam_xy[1], "S": dam_xy[1] - ymin}[edge]


def growth_steps(over, bounds, dam_xy, step_m, volume_m3, edge_volume_m3,
                 max_step_factor=MAX_STEP_FACTOR):
    """{edge: metres to move it out} for each edge in over. Each edge moves at least step_m
    (expand_step_mi) and at most max_step_factor x step_m. An edge that carried a share f of the
    breach volume (edge_volume_m3[edge] / volume_m3) moves out by its distance from the dam x
    ((1 - f) ** -GROWTH_EXPONENT - 1): the more of the volume left, the further the flood went
    on. Where no volume is known to have left (the engine reports no outflow, or the edge was
    flagged by depth with nothing leaving) it is the fixed step, as before."""
    steps = {}
    top = max(float(step_m), float(step_m) * float(max_step_factor))
    for e in over:
        f = 0.0
        if volume_m3 and edge_volume_m3 and edge_volume_m3.get(e):
            f = min(MAX_SHARE, max(0.0, float(edge_volume_m3[e]) / float(volume_m3)))
        want = 0.0
        if f > 0.0:
            want = edge_distance(bounds, e, dam_xy) * ((1.0 - f) ** -GROWTH_EXPONENT - 1.0)
        steps[e] = min(top, max(float(step_m), want))
    return steps


def grow_bounds(bounds, steps, max_extent_m=None, snap=1.0):
    """(new bounds, capped, moved): the bounds with each edge in steps moved out by its step.
    With max_extent_m the growth stops at the cap rather than past it: an axis that would be
    longer than the cap grows only to it (the edges that move share the room in proportion to
    their steps), down to a whole cell. capped is True when any step was shortened; moved is
    False when the cap left no edge able to move at all (the loop then stops, as it did when the
    next domain was over the cap)."""
    xmin, ymin, xmax, ymax = [float(b) for b in bounds]
    sx = {e: float(steps[e]) for e in ("W", "E") if e in steps}
    sy = {e: float(steps[e]) for e in ("S", "N") if e in steps}
    capped = False
    for s, size in ((sx, xmax - xmin), (sy, ymax - ymin)):
        want = sum(s.values())
        if s and max_extent_m and size + want > max_extent_m:
            room = max_extent_m - size
            room = max(0.0, math.floor(room / snap) * snap) if snap and snap > 0 else max(0.0, room)
            for k in s:
                s[k] *= room / want
            capped = True
    new = (xmin - sx.get("W", 0.0), ymin - sy.get("S", 0.0),
           xmax + sx.get("E", 0.0), ymax + sy.get("N", 0.0))
    moved = any(new[i] != float(bounds[i]) for i in range(4))
    return new, capped, moved


def applied_steps(bounds, new_bounds, edges):
    """{edge: m the edge actually moved} from bounds to new_bounds, for the edges asked for. The
    steps growth_steps asks for are shortened by grow_bounds at max_extent_m, so the log and
    run_report.json read the distances from the two boxes, not from the request."""
    moved = {"W": float(bounds[0]) - float(new_bounds[0]),
             "S": float(bounds[1]) - float(new_bounds[1]),
             "E": float(new_bounds[2]) - float(bounds[2]),
             "N": float(new_bounds[3]) - float(bounds[3])}
    return {e: moved[e] for e in edges if e in moved}


def edge_volumes(shares, outflow_acft, outflow_pct, volume_m3):
    """{edge: m3 that left through it}: terrain.edge_flux_shares' share of each edge times the
    volume that left the model (the engine's boundary_outflow_acft, else boundary_outflow_pct of
    the breach volume). {} when nothing is known to have left."""
    out_m3 = 0.0
    if outflow_acft:
        out_m3 = float(outflow_acft) * ACFT
    elif outflow_pct and volume_m3:
        out_m3 = float(outflow_pct) / 100.0 * float(volume_m3)
    if out_m3 <= 0.0:
        return {}
    return {e: float(s) * out_m3 for e, s in (shares or {}).items()}

