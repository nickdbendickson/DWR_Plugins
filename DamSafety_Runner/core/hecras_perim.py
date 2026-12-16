"""3.176.0: chamfer (blunt) over-sharp 2D-area perimeter corners during the HEC-RAS export.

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
    return {"mode": mode, "deg": deg, "setback_ft": ft}


def _interior_angle(a, b, c):
    """Angle at b between segments b->a and b->c, in degrees (0..180)."""
    v1 = np.asarray(a, float) - b
    v2 = np.asarray(c, float) - b
    n1 = float(np.hypot(*v1))
    n2 = float(np.hypot(*v2))
    if n1 == 0.0 or n2 == 0.0:
        return 180.0
    d = float(np.dot(v1, v2)) / (n1 * n2)
    return math.degrees(math.acos(max(-1.0, min(1.0, d))))


def _ring_angles(ring):
    """Interior angle at every vertex of a closed ring (not repeated at the end)."""
    n = len(ring)
    return np.array([_interior_angle(ring[(i - 1) % n], ring[i], ring[(i + 1) % n])
                     for i in range(n)])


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
    """Blunt every corner of the open, counter-clockwise ring whose interior angle is below
    `min_deg`, unless it is within `protect_tol` of a protected line or point. Each blunted
    corner B becomes two vertices set back along B->A and B->C by `setback` (clamped to 45 %% of
    the adjacent edge so it never overshoots a neighbour). `setback`, `protect_tol` and the ring
    are all in the same (model) units. Returns (new_ring ndarray, info); the ring is returned
    unchanged when nothing is blunted."""
    ring = np.asarray(ring, float).reshape(-1, 2)
    closed_dup = len(ring) > 1 and np.allclose(ring[0], ring[-1])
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
        out.append(b + da * ea / la)
        out.append(b + dc * ec / lc)
        info["chamfered"].append(dict(rec, setback=[round(da, 2), round(dc, 2)]))

    if not info["chamfered"]:
        return ring, info                       # byte-identical when nothing was blunted
    new = np.asarray(out, float)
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
