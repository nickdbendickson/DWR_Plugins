"""3.177.0: chamfer (blunt) over-sharp 2D-area perimeter corners during the HEC-RAS export.

HEC-RAS builds a 2D area's boundary faces from the perimeter polygon (the Storage Area Surface
Line) alone, independent of the interior computation points. A perimeter corner whose interior
angle is below about 40 degrees at a ~100 ft cell slivers a boundary face, and HEC-RAS stops mesh
generation with "N face errors detected on the perimeter of the mesh" (exit 6). The Absaraka
notch export hit this on two downstream-boundary corners (33.8 and 39.0 degrees); the known-good
78 h mesh's sharpest corner was 53.6 degrees.

hecras_model.despike_ring already deletes corners sharper than 20 degrees (PERIM_MIN_ANGLE_DEG),
which handles needle spikes but leaves the 20-40 degree band. Deleting a 35 degree corner would
also cut real area off the flooded footprint. This module instead *chamfers* each such corner:
it replaces the sharp vertex B with two vertices set back `setback` along each edge (B->A and
B->C), opening the local angle while keeping the footprint almost unchanged (one triangle of side
`setback` is removed at each corner).

Corners near a protected feature (the dam connection, the breach) are left alone: their perimeter
vertices are snapped to by the crest / breach / structure-connection steps, so they must not move.

Opt-in. hecras_model turns it on by default only with the CVT point layout
(NDBREACH_HECRAS_MESH=cvt), so a CVT package is self-sufficient (no hand edit of the .g01); the
default grid / gmsh export leaves it off and stays byte-identical. NDBREACH_HECRAS_PERIM_CHAMFER
(build option perim_chamfer) forces it on or off either way; _DEG / _FT set the angle threshold
and the set-back. Pure numpy + stdlib, so it is tested without GDAL or HEC-RAS.
"""
import math
import os

import numpy as np

MODE_ENV = "NDBREACH_HECRAS_PERIM_CHAMFER"      # on | off | auto (default: follow the CVT layout)
DEG_ENV = "NDBREACH_HECRAS_PERIM_CHAMFER_DEG"
FT_ENV = "NDBREACH_HECRAS_PERIM_CHAMFER_FT"
MIN_ANGLE_DEG = 40.0                            # a corner sharper than this slivers a boundary face
SETBACK_FT = 40.0                               # ... and is blunted this far back along each edge
NOTCH_MAX_AREA_CELL2 = 1.5                      # fill an inward notch only if dropping its tip adds <= this many cell^2
NOTCH_MAX_MOUTH_CELL = 1.5                      # ... and the notch mouth (neighbour to neighbour) is <= this many cells
_ON = {"on", "1", "yes", "true", "merge"}
_OFF = {"off", "0", "no", "false", "none"}


class PerimChamferError(ValueError):
    """A bad perim_chamfer setting."""


def settings(o=None, environ=None):
    """{'mode', 'deg', 'setback_ft'}: build options win over the environment, then the defaults.
    mode is True (force on), False (force off) or None (auto: the caller follows the CVT layout)."""
    env = os.environ if environ is None else environ
    o = o or {}
    raw = o.get("perim_chamfer")
    if raw in (None, ""):
        raw = env.get(MODE_ENV)
    if raw is True or raw is False:
        mode = raw
    elif raw in (None, ""):
        mode = None
    else:
        s = str(raw).strip().lower()
        if s in _ON:
            mode = True
        elif s in _OFF:
            mode = False
        elif s == "auto":
            mode = None
        else:
            raise PerimChamferError(
                "perim_chamfer must be on, off or auto (got {!r})".format(raw))

    def _num(key, env_key, default, lo, hi, what):
        v = o.get(key)
        if v in (None, ""):
            v = env.get(env_key)
        if v in (None, ""):
            return float(default)
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise PerimChamferError("{} must be a number (got {!r})".format(what, v))
        if not lo <= v <= hi:
            raise PerimChamferError("{} must be between {:g} and {:g} (got {})".format(
                what, lo, hi, v))
        return v

    deg = _num("perim_chamfer_deg", DEG_ENV, MIN_ANGLE_DEG, 1.0, 90.0, "perim_chamfer_deg")
    ft = _num("perim_chamfer_ft", FT_ENV, SETBACK_FT, 0.0, 10000.0, "perim_chamfer_ft")
    if ft == 0.0:
        mode = False                            # a 0 set-back means: do not move corners
    return {"mode": mode, "deg": deg, "setback_ft": ft}


OPTION_KEYS = ("perim_chamfer", "perim_chamfer_deg", "perim_chamfer_ft")
ENV_KEYS = (MODE_ENV, DEG_ENV, FT_ENV)


def settings_for_export(o=None, environ=None):
    """settings() for the HEC-RAS export, which must not die on a stray environment variable.

    A bad value in a BUILD OPTION still raises PerimChamferError (the form or caller asked for
    it). A bad value that comes only from the environment is ignored: the environment's
    chamfer variables are dropped, the options and defaults stand (auto: follow the CVT
    layout), and the second item names what was ignored. Returns (settings, warning or None)."""
    env = os.environ if environ is None else environ
    o = o or {}
    try:
        return settings(o, env), None
    except PerimChamferError as e:
        if any(o.get(k) not in (None, "") for k in OPTION_KEYS):
            try:
                settings(o, {})
            except PerimChamferError:
                raise                           # the build option itself is bad
        clean = {k: v for k, v in env.items() if k not in ENV_KEYS}
        bad = ", ".join("{}={!r}".format(k, env.get(k)) for k in ENV_KEYS
                        if env.get(k) not in (None, ""))
        return settings(o, clean), ("Ignored the perimeter chamfer environment setting(s) {} "
                                    "({}); the chamfer follows the build options and the mesh "
                                    "layout instead.".format(bad, e))


def _interior_angle(a, b, c):
    """The smaller angle at b between segments b->a and b->c, in degrees (0..180), with no
    regard to which side is inside the polygon (_ring_angles adds that)."""
    v1 = np.asarray(a, float) - b
    v2 = np.asarray(c, float) - b
    n1 = float(np.hypot(*v1))
    n2 = float(np.hypot(*v2))
    if n1 == 0.0 or n2 == 0.0:
        return 180.0
    d = float(np.dot(v1, v2)) / (n1 * n2)
    return math.degrees(math.acos(max(-1.0, min(1.0, d))))


def _signed_area(ring):
    r = np.asarray(ring, float).reshape(-1, 2)
    x, y = r[:, 0], r[:, 1]
    return 0.5 * float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum())


def _ring_angles(ring):
    """Interior angle at every vertex of a ring (not repeated at the end), 0..360 degrees: the
    wedge on the polygon's side, found from the ring's winding and the turn (cross product) at
    the vertex. A reflex vertex (the polygon's inside wraps round it) is over 180, so a narrow
    notch in the outline is never mistaken for a sharp corner of the polygon."""
    r = np.asarray(ring, float).reshape(-1, 2)
    n = len(r)
    wind = 1.0 if _signed_area(r) >= 0.0 else -1.0       # +1 counter-clockwise
    out = np.empty(n)
    for i in range(n):
        a, b, c = r[(i - 1) % n], r[i], r[(i + 1) % n]
        ang = _interior_angle(a, b, c)
        turn = float((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) * wind
        out[i] = ang if turn >= 0.0 else 360.0 - ang       # left turn on a CCW ring = convex
    return out


def interior_angles(ring):
    """3.182.0: the interior angle at every vertex of a perimeter ring, 0..360 degrees, indexed
    the way boannmesh.sharp_corners indexes it (a repeated closing vertex is dropped first, as
    sharp_corners does). Over 180 is a reflex vertex - a notch cut into the outline - which
    chamfer_ring never blunts, so a caller naming the chamfer as the remedy for a sharp corner
    has to tell the two apart: sharp_corners measures the unsigned angle between the two edges
    and reads a 30 deg notch and a 30 deg spike alike. The closing repeat is matched EXACTLY
    (np.array_equal, as despike_ring / chamfer_ring do), never np.allclose: at projected
    coordinates near 5,200,000 allclose's relative tolerance merges vertices tens of units
    apart, so an open ring whose two ends are a short edge apart would lose a real vertex and
    shift every index past it (boannmesh.sharp_corners matches this, so the gate's inner[k]
    classification stays aligned)."""
    r = np.asarray(ring, float).reshape(-1, 2)
    if len(r) > 1 and np.array_equal(r[0], r[-1]):
        r = r[:-1]
    return _ring_angles(r)


def _segments_cross(p1, p2, q1, q2):
    """True if segment p1-p2 and q1-q2 intersect (touching counts)."""
    def orient(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) < 1e-12 else (1 if v > 0 else -1)

    def on(a, b, c):
        return (min(a[0], b[0]) - 1e-12 <= c[0] <= max(a[0], b[0]) + 1e-12 and
                min(a[1], b[1]) - 1e-12 <= c[1] <= max(a[1], b[1]) + 1e-12)
    o1, o2 = orient(p1, p2, q1), orient(p1, p2, q2)
    o3, o4 = orient(q1, q2, p1), orient(q1, q2, p2)
    if o1 != o2 and o3 != o4:
        return True
    return ((o1 == 0 and on(p1, p2, q1)) or (o2 == 0 and on(p1, p2, q2)) or
            (o3 == 0 and on(q1, q2, p1)) or (o4 == 0 and on(q1, q2, p2)))


def _chord_is_clear(r, i, pa, pc):
    """The new chord pa-pc at vertex i must not cross any edge of the ring other than the two
    it cuts (i-1 -> i and i -> i+1), and the cut-off triangle must hold no other vertex."""
    n = len(r)
    for k in range(n):
        if k in ((i - 1) % n, i):                       # the edges ending / starting at vertex i
            continue
        if _segments_cross(pa, pc, r[k], r[(k + 1) % n]):
            return False
    tri = np.array([r[i], pa, pc])
    for k in range(n):
        if k in ((i - 1) % n, i, (i + 1) % n):
            continue
        p = r[k]
        s1 = (tri[1][0] - tri[0][0]) * (p[1] - tri[0][1]) - (tri[1][1] - tri[0][1]) * (p[0] - tri[0][0])
        s2 = (tri[2][0] - tri[1][0]) * (p[1] - tri[1][1]) - (tri[2][1] - tri[1][1]) * (p[0] - tri[1][0])
        s3 = (tri[0][0] - tri[2][0]) * (p[1] - tri[2][1]) - (tri[0][1] - tri[2][1]) * (p[0] - tri[2][0])
        if (s1 >= 0 and s2 >= 0 and s3 >= 0) or (s1 <= 0 and s2 <= 0 and s3 <= 0):
            return False
    return True


def _min_dist_to_polyline(pts, line):
    """Per-point minimum distance from pts to the polyline `line` (segments, or one point)."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    line = np.asarray(line, float).reshape(-1, 2)
    if len(line) == 1:
        return np.hypot(*(pts - line[0]).T)
    a, b = line[:-1], line[1:]
    ab = b - a
    L2 = np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-12)
    out = np.full(len(pts), np.inf)
    for k in range(len(a)):
        t = np.clip((pts - a[k]) @ ab[k] / L2[k], 0.0, 1.0)
        q = a[k] + np.outer(t, ab[k])
        out = np.minimum(out, np.hypot(*(q - pts).T))
    return out


def chamfer_ring(ring, min_deg=MIN_ANGLE_DEG, setback=SETBACK_FT, protect_lines=(),
                 protect_pts=(), protect_tol=0.0):
    """Blunt every CONVEX corner of the ring (either winding) whose interior angle is below
    `min_deg`, unless it is within `protect_tol` of a protected line or point. Reflex corners
    (a narrow notch into the polygon) are never touched: blunting one would add area, and
    despike_ring already owns needles. Each blunted corner B becomes two vertices set back along
    B->A and B->C by `setback` (clamped to 45 %% of the adjacent edge so it never overshoots a
    neighbour); a corner whose new chord would cross another edge (self-intersection) is kept,
    and a set-back of 0 blunts nothing. `setback`, `protect_tol` and the ring are all in the
    same (model) units. Returns (new_ring ndarray, info); the ring is returned unchanged when
    nothing is blunted."""
    ring = np.asarray(ring, float).reshape(-1, 2)
    # exact repeat only: np.allclose's relative tolerance merges real vertices ~40 apart at
    # projected coordinates near 5,200,000
    closed_dup = len(ring) > 1 and np.array_equal(ring[0], ring[-1])
    r = ring[:-1] if closed_dup else ring
    n = len(r)
    info = {"min_deg": float(min_deg), "setback": float(setback), "n_in": int(n),
            "sharpest_deg": None, "candidates": [], "chamfered": [], "left": []}
    if n < 3:
        return ring, info
    angs = _ring_angles(r)
    info["sharpest_deg"] = round(float(angs.min()), 2)
    prot = np.zeros(n, bool)
    if protect_tol > 0.0:
        for pl in protect_lines or ():
            pl = np.asarray(pl, float).reshape(-1, 2)
            if len(pl):
                prot |= _min_dist_to_polyline(r, pl) <= protect_tol
        for pp in protect_pts or ():
            pp = np.asarray(pp, float).reshape(-1, 2)
            if len(pp):
                prot |= _min_dist_to_polyline(r, pp.reshape(-1, 2)[:1]) <= protect_tol

    out = []
    for i in range(n):
        b = r[i]
        ang = float(angs[i])
        if ang >= min_deg:
            out.append(b)
            continue
        rec = {"xy": [round(float(b[0]), 2), round(float(b[1]), 2)], "angle_deg": round(ang, 2)}
        info["candidates"].append(rec)
        if prot[i]:
            info["left"].append(dict(rec, why="within {:g} of the dam or breach".format(protect_tol)))
            out.append(b)
            continue
        a = r[(i - 1) % n]
        c = r[(i + 1) % n]
        ea, ec = a - b, c - b
        la, lc = float(np.hypot(*ea)), float(np.hypot(*ec))
        if la < 1e-9 or lc < 1e-9:
            info["left"].append(dict(rec, why="a zero-length edge"))
            out.append(b)
            continue
        da = min(float(setback), 0.45 * la)
        dc = min(float(setback), 0.45 * lc)
        if da <= 1e-9 or dc <= 1e-9:
            info["left"].append(dict(rec, why="a set-back of 0"))
            out.append(b)
            continue
        pa, pc = b + da * ea / la, b + dc * ec / lc
        if not _chord_is_clear(r, i, pa, pc):
            info["left"].append(dict(rec, why="the cut would cross the outline"))
            out.append(b)
            continue
        out.append(pa)
        out.append(pc)
        info["chamfered"].append(dict(rec, setback=[round(da, 2), round(dc, 2)]))

    if not info["chamfered"]:
        return ring, info                       # byte-identical when nothing was blunted
    new = np.asarray(out, float)
    if abs(_signed_area(new)) > abs(_signed_area(r)) + 1e-9 * max(abs(_signed_area(r)), 1.0):
        # cannot happen for convex corners with clear chords; a guard, never a grown footprint
        info["left"].extend(dict(c_, why="the cut would add area") for c_ in info["chamfered"])
        info["chamfered"] = []
        return ring, info
    if closed_dup:
        new = np.vstack([new, new[0]])
    return new, info


def note(info, units_name="ft"):
    """The build note (None when the step did nothing)."""
    if not info or not info.get("candidates"):
        return None
    u = units_name
    txt = ("Perimeter chamfer: sharpest corner {:.1f} deg; {} corner(s) sharper than {:g} deg"
           .format(info["sharpest_deg"], len(info["candidates"]), info["min_deg"]))
    if info["chamfered"]:
        txt += "; {} blunted (set back along each edge): {}".format(
            len(info["chamfered"]), "; ".join(
                "at {:.0f}, {:.0f} ({:.1f} deg)".format(r["xy"][0], r["xy"][1], r["angle_deg"])
                for r in info["chamfered"]))
    if info["left"]:
        txt += "; left as they are: {}".format("; ".join(
            "at {:.0f}, {:.0f} ({})".format(r["xy"][0], r["xy"][1], r["why"])
            for r in info["left"]))
    return (txt + " (so HEC-RAS does not report 'face errors detected on the perimeter of the "
            "mesh'; {}=off turns this off).".format(MODE_ENV))


def _proper_cross(p1, p2, q1, q2):
    """True only when the open segments p1-p2 and q1-q2 meet at a point interior to both. A
    shared endpoint or a collinear touch is NOT a crossing (every orientation test is strict)."""
    def o(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2 = o(q1, q2, p1), o(q1, q2, p2)
    d3, d4 = o(p1, p2, q1), o(p1, p2, q2)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _vertex_removal_clear(r, i):
    """True if vertex i can be dropped (its neighbours i-1 and i+1 joined directly) leaving a
    simple polygon. Unlike `_chord_is_clear` (built for the chamfer's set-back chords, whose
    ends are NEW points), the join chord here ends ON existing vertices i-1 and i+1, so the four
    edges that touch those two vertices are excluded and an endpoint touch is not a crossing.
    Rejects only when the chord properly crosses another edge, or the filled triangle
    (i-1, i, i+1) swallows another vertex of the ring."""
    n = len(r)
    pa, b, pc = r[(i - 1) % n], r[i], r[(i + 1) % n]
    skip = {(i - 2) % n, (i - 1) % n, i % n, (i + 1) % n}
    for k in range(n):
        if k in skip:
            continue
        if _proper_cross(pa, pc, r[k], r[(k + 1) % n]):
            return False
    tri = np.array([pa, b, pc], float)
    for k in range(n):
        if k in ((i - 1) % n, i % n, (i + 1) % n):
            continue
        p = r[k]
        s1 = (tri[1][0] - tri[0][0]) * (p[1] - tri[0][1]) - (tri[1][1] - tri[0][1]) * (p[0] - tri[0][0])
        s2 = (tri[2][0] - tri[1][0]) * (p[1] - tri[1][1]) - (tri[2][1] - tri[1][1]) * (p[0] - tri[1][0])
        s3 = (tri[0][0] - tri[2][0]) * (p[1] - tri[2][1]) - (tri[0][1] - tri[2][1]) * (p[0] - tri[2][0])
        if (s1 >= 0 and s2 >= 0 and s3 >= 0) or (s1 <= 0 and s2 <= 0 and s3 <= 0):
            return False
    return True


def fill_sharp_notches(ring, cell, max_area_cell2=NOTCH_MAX_AREA_CELL2,
                       max_mouth_cell=NOTCH_MAX_MOUTH_CELL, protect_lines=(),
                       protect_pts=(), protect_tol=0.0):
    """Delete every CONCAVE (reflex) perimeter needle whose removal fills only a small sliver.

    HEC-RAS builds a 2D area's boundary faces from the perimeter polygon alone. Besides the
    sharp CONVEX corners `chamfer_ring` blunts, a narrow CONCAVE needle -- a one-vertex inward
    notch about a cell wide -- makes HEC-RAS place computation cells on both sides of the notch
    tip that it cannot connect, and it stops with "N face errors detected on the perimeter of
    the mesh" (exit 6). `hecras_model.despike_ring` drops CONVEX needles and `chamfer_ring`
    skips reflex corners, so nothing caught this class. Here a reflex vertex (interior angle
    over 180, from the public `interior_angles`) is dropped -- joining its two neighbours, which fills the
    notch -- when the cut-off triangle is at most `max_area_cell2` cell^2 AND the notch mouth
    (the chord between the neighbours) is at most `max_mouth_cell` cells, the chord does not
    cross the outline (`_chord_is_clear`), and the tip is not within `protect_tol` of a
    protected line or point (the dam connection, the breach). Unlike the chamfer this ADDS a
    little area, which is reported. `cell`, `protect_tol` and the ring are all in the same
    (model) units. Returns (new_ring ndarray, info); the ring is returned unchanged when
    nothing is filled. Symmetric to despike_ring, and meant to run for EVERY layout (the
    default grid is the one that hit this on Absaraka)."""
    ring = np.asarray(ring, float).reshape(-1, 2)
    closed_dup = len(ring) > 1 and np.array_equal(ring[0], ring[-1])
    r = ring[:-1] if closed_dup else ring
    info = {"n_in": int(len(r)), "cell": float(cell), "max_area_cell2": float(max_area_cell2),
            "max_mouth_cell": float(max_mouth_cell), "filled": [], "left": [],
            "added_area": 0.0}
    if len(r) < 4 or not cell > 0.0:
        return ring, info
    amax = float(max_area_cell2) * cell * cell
    mmax = float(max_mouth_cell) * cell
    # drop one needle per pass (sharpest-filling first), recomputing after each, like despike_ring
    while len(r) > 3:
        angs = interior_angles(r)       # public 0..360 reflex/convex measure (#786); r is open here
        n = len(r)
        prot = np.zeros(n, bool)
        if protect_tol > 0.0:
            for pl in protect_lines or ():
                pl = np.asarray(pl, float).reshape(-1, 2)
                if len(pl):
                    prot |= _min_dist_to_polyline(r, pl) <= protect_tol
            for pp in protect_pts or ():
                pp = np.asarray(pp, float).reshape(-1, 2)
                if len(pp):
                    prot |= _min_dist_to_polyline(r, pp[:1]) <= protect_tol
        best = None
        left = []
        for i in range(n):
            if angs[i] <= 180.0:                         # convex: despike_ring owns needles
                continue
            pa, pc = r[(i - 1) % n], r[(i + 1) % n]
            mouth = float(np.hypot(*(pa - pc)))
            area = 0.5 * abs(float((pa[0] - r[i][0]) * (pc[1] - r[i][1])
                                   - (pa[1] - r[i][1]) * (pc[0] - r[i][0])))
            if area > amax or mouth > mmax:
                continue                                 # a wide / gentle reflex bend, not a needle
            rec = {"xy": [round(float(r[i][0]), 2), round(float(r[i][1]), 2)],
                   "wedge_deg": round(360.0 - float(angs[i]), 2),
                   "area": round(area, 1), "mouth": round(mouth, 1)}
            if prot[i]:
                left.append(dict(rec, why="within {:g} of the dam or breach".format(protect_tol)))
                continue
            if not _vertex_removal_clear(r, i):
                left.append(dict(rec, why="the fill would cross the outline"))
                continue
            if best is None or area < best[0]:
                best = (area, i, rec)
        if best is None:
            info["left"] = left
            break
        _, i, rec = best
        info["filled"].append(rec)
        info["added_area"] = round(info["added_area"] + rec["area"], 1)
        r = np.delete(r, i, axis=0)
    new = np.vstack([r, r[0]]) if closed_dup else r
    return new, info


def notch_note(info, units_name="ft"):
    """The build note for fill_sharp_notches (None when it filled nothing)."""
    if not info or not info.get("filled"):
        return None
    u = units_name
    txt = ("Perimeter: filled {} narrow inward notch(es), adding {:.0f} {}^2, so HEC-RAS does "
           "not report 'face errors detected on the perimeter of the mesh': {}".format(
               len(info["filled"]), info["added_area"], u,
               "; ".join("at {:.0f}, {:.0f} ({:.1f} deg wedge, mouth {:.0f} {})".format(
                   f["xy"][0], f["xy"][1], f["wedge_deg"], f["mouth"], u)
                   for f in info["filled"])))
    if info.get("left"):
        txt += "; left as they are: {}".format("; ".join(
            "at {:.0f}, {:.0f} ({})".format(f["xy"][0], f["xy"][1], f["why"])
            for f in info["left"]))
    return txt + "."
