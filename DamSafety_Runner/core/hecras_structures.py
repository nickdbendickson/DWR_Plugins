"""Runner 3.10.56: a run's culverts and bridges (as ANUGA used them) in the HEC-RAS geometry.

`hecras_model.build_model` already turned the run's own structures into SA/2D area connections
inside the 2D area (`hecras_model.structure_connection`: a weir along the road from the terrain,
a culvert group for a culvert, an open gap in the weir for a bridge or notch). This module adds
what a HEC-RAS run needs on top of that, and lets the structures come from ANOTHER run:

* `load_run_structures(path)`: the culverts and bridges of any finished run (dam folder,
  `_breach_model` folder or `run_report.json`), as the run used them (`structures_used`, else
  the settings), in that run's model CRS (`work_crs`). A culvert whose inverts the report leaves
  empty gets the inverts ANUGA itself used, read from the run's `anuga/anuga_job.npz`
  (`culverts_json`), so the HEC-RAS culvert is the ANUGA culvert. Use it for a HEC-RAS package
  built from a LISFLOOD-FP run (no structures) next to an ANUGA run of the same dam
  (build option `structures_from`).
* `connections(...)`: the build loop (crest per structure, connection per structure, names),
  shared by `build_model` and `add_to_package`.
* `connection_breaklines(...)`: the connection lines as breaklines BUILT INTO the computation
  points (`hecras_breaklines.enforce`: a pair of points half a spacing each side of the line,
  so cell faces lie on it; HEC-RAS keeps a given point layout and does not enforce breaklines
  itself), then `hecras_breaklines.fix_faces` (HEC-RAS's 8-face and perimeter limits) on the
  points near the new lines only; the rest of the mesh is not touched.
* `cells_check(...)` / `fit_to_cells(...)`: HEC-RAS refuses a weir (or a weir gap) lower than a
  cell it connects ('... has a weir elevation lower than the cells', Absaraka v2e_gmsh_r) and
  a culvert invert below the cell at its end. The cells either side of each face on each
  connection line get their lowest ground on the written terrain
  (`hecras_breaklines.cell_min_elevations`, which errs high), and the weir points on a face are
  raised to the higher of its two cells, a culvert invert to its cell (+ FIT_MARGIN). Every
  change is listed. The terrain is never changed.
* `add_to_package(package, run, out)`: the same for a package that is already built (copy,
  structures added, nothing else changed).

Mapping limits (also in the README section): HEC-RAS's culvert group is FHWA inlet/outlet
control (chart 1 concrete pipe or chart 8 box, Ke 0.5 / 0.4, exit 1.0), ANUGA's Boyd operator
uses a single loss coefficient (`losses`, recorded); a bridge is an open gap in the road weir
down to its invert, as ANUGA and LISFLOOD-FP cut it into the DEM: no deck, low chord, piers or
pressure flow (ANUGA has none of those either). A structure outside the HEC-RAS 2D area is
left out and listed.
"""
import json
import math
import os
import shutil

import numpy as np

from . import hecras_breaklines as hb
from . import hecras_model as hm
from . import conditioning as cond
from .geom2d import cross2

ANUGA_JOB = os.path.join("anuga", "anuga_job.npz")
FIT_MARGIN_FT = 0.05        # a raised weir point / invert sits this far above the cell (0.05:
#                              HEC-RAS 6.6 cell minimums came out up to 0.006 ft above the model's)
BREAKLINE_REACH_FT = 400.0  # fix_faces may move points this close to a new line, no others
DAM_CLEAR_CELLS = 2.0       # no breakline on a connection this close (cells) to the dam line
# 3.10.75 (DWR-2801 NickReview): HEC-RAS 6.6 refused 8 of 126 connections whose lines were only
# 10-90 % on cell faces (its own faces: 'OSM way/254643 2', 126 ft, 9.5 %; 'NBI 000000009128',
# 97 ft, 14.6 %) though the old check (share_on_faces, within 0.1 spacing) said 100 %. A line
# shorter than its spacing had one point pair, so one face, and HEC-RAS, which merges very
# short faces and snaps a face point to the line's end, tilted it off the line; the ends of
# the longer lines were off the faces for about a spacing. Now: the spacing along a line is at
# most STRUCT_SPACING_LEN_FRAC of its length (not under the floor below), the pairs run
# BREAKLINE_END_EXT spacings past both ends, and aligned_share measures the line on the faces
# HEC-RAS would make (warn under ALIGN_WARN, stop the build under ALIGN_FAIL).
STRUCT_SPACING_LEN_FRAC = 0.5
STRUCT_SPACING_MIN_FT = 20.0    # the floor: the larger of this and ..._MIN_CELL x the cell
STRUCT_SPACING_MIN_CELL = 0.2
BREAKLINE_END_EXT = 1.0
ALIGN_TOL_FT = 0.5              # a sample of the line this close to a face is on it
ALIGN_COLLAPSE_FRAC = 0.1       # faces shorter than this x the spacing merge (as HEC-RAS does)
ALIGN_WARN = 0.90
ALIGN_FAIL = 0.01               # "0 %": no face along the line at all


# ---------------------------------------------------------------- the structures of a run --
def _report_path(path):
    p = str(path)
    if os.path.isfile(p):
        return p
    for cand in (os.path.join(p, "_breach_model", "run_report.json"),
                 os.path.join(p, "run_report.json")):
        if os.path.exists(cand):
            return cand
    raise hm.HecRasModelError("no run_report.json in {} (a dam folder, its _breach_model "
                              "folder or the report itself)".format(p))


def anuga_job_culverts(model_dir):
    """The culverts ANUGA ran ({name: spec}) from <model dir>/anuga/anuga_job.npz, or {}."""
    job = os.path.join(model_dir, ANUGA_JOB)
    if not os.path.exists(job):
        return {}
    try:
        with np.load(job, allow_pickle=False) as z:
            if "culverts_json" not in z.files:
                return {}
            specs = json.loads(str(z["culverts_json"]))
    except (OSError, ValueError, KeyError):
        return {}
    return {str(s.get("name") or ""): s for s in specs if isinstance(s, dict)}


def load_run_structures(path):
    """(structures, source text, work CRS text or None, notes) of a finished run.
    Inverts the report leaves empty come from ANUGA's own job file when it has the culvert."""
    rp = _report_path(path)
    with open(rp, encoding="utf-8") as f:
        report = json.load(f)
    structs, src = hm.run_structures(report)
    notes = []
    job = anuga_job_culverts(os.path.dirname(rp))
    filled = 0
    for s in structs:
        spec = job.get(str(s.name or ""))
        if spec and s.kind == "culvert" and len(spec.get("invert_elevations") or []) == 2:
            inv = [float(v) for v in spec["invert_elevations"]]
            if s.invert_up_m is None or s.invert_dn_m is None:
                s.invert_up_m = inv[0] if s.invert_up_m is None else s.invert_up_m
                s.invert_dn_m = inv[1] if s.invert_dn_m is None else s.invert_dn_m
                filled += 1
    if filled:
        notes.append("{} culvert(s) took the inverts ANUGA used (anuga_job.npz)".format(filled))
    if structs:
        src = "{} ({})".format(src, rp)
    return structs, src, report.get("work_crs"), notes


# ---------------------------------------------------------------- connections -------------
DROP_DRY_ENV = "NDBREACH_HECRAS_DROP_DRY_STRUCTURES"


def is_dry(line_u, wet_mask):
    """3.148.0: True when the run's flood (wet_mask = (bool array, x0, y0, cell), model
    coordinates) reaches no cell within one cell of the structure line's ends or middle."""
    if wet_mask is None or len(line_u) < 2:
        return False
    wet, x0, y0, c = wet_mask
    ny, nx = wet.shape
    a, b = np.asarray(line_u[0], float), np.asarray(line_u[-1], float)
    for p in (a, b, (a + b) / 2.0):
        col = int(np.floor((p[0] - x0) / c))
        row = int(np.floor((y0 - p[1]) / c))
        r0, r1 = max(row - 1, 0), min(row + 2, ny)
        c0, c1 = max(col - 1, 0), min(col + 2, nx)
        if r0 < r1 and c0 < c1 and wet[r0:r1, c0:c1].any():
            return False
    return True


def connections(structs, to_model, perim, cell, terrain_tif, srs, units, log=None,
                used=None, wet_mask=None, drop_dry=False, bridges=None):
    """The build loop of build_model: each structure as a connection inside the 2D area.
    Returns {'exported': [...], 'skipped': [...]} (the sinfo of build_model, less 'source').
    3.148.0 (HEC TD-39: a structure the water never reaches need not be modelled, and
    structures are a main source of instability): drop_dry leaves out a structure the run's
    flood (wet_mask) never reached, as skipped with the reason.
    3.162.0: bridges {structure index: hecras_bridges.match record}: the inventory bridge at a
    guessed culvert's crossing, its opening cut into that connection's weir (Absaraka D2)."""
    log = log or (lambda m: None)
    bridges = bridges or {}
    used = set(used or (hm.CONN_NAME, hm.AREA_NAME, hm.SA_NAME))
    out = {"exported": [], "skipped": [], "renamed": []}
    todo = []
    for s in structs:
        label = s.name or s.kind or "?"
        line_u = to_model(np.asarray(s.line, dtype=float)) if (
            to_model is not None and len(s.line)) else np.zeros((0, 2))
        if to_model is None:
            todo.append((s, label, line_u, None, "the run did not record its model coordinate "
                                                 "system"))
            continue
        if len(line_u) < 2:
            todo.append((s, label, line_u, None, "needs a line with two ends"))
            continue
        if drop_dry and is_dry(line_u, wet_mask):
            todo.append((s, label, line_u, None, "the run's flood never reached it (HEC TD-39: "
                                                 "a structure the water never reaches need not "
                                                 "be modelled; {} off keeps it)".format(
                                                     DROP_DRY_ENV)))
            continue
        pad = units.from_ft(hm.STRUCT_MAX_HALF_FT) + 4 * cell
        sb = (line_u[:, 0].min() - pad, line_u[:, 1].min() - pad,
              line_u[:, 0].max() + pad, line_u[:, 1].max() + pad)
        todo.append((s, label, line_u, hm._tif_window(terrain_tif, sb, srs), None))
    crests = []
    for i, (s, label, line_u, g, whynot) in enumerate(todo):
        if g is not None and cond.points_in_polygon(line_u[:, 0], line_u[:, 1], perim).all():
            cr = hm.structure_crest(line_u, lambda xy, g=g: hm._sample(g[0], g[1], g[2], g[3], xy),
                                    g[3], units.from_ft(0.1))
            if cr is not None:
                crests.append((i, label, cr[0]))
    done = set()
    for i, (s, label, line_u, g, whynot) in enumerate(todo):
        c = None
        if whynot is None:
            ground = (lambda xy, g=g: hm._sample(g[0], g[1], g[2], g[3], xy))
            avoid = [(e["name"], e["line"]) for e in out["exported"]]
            c, whynot = hm.structure_connection(s, line_u, ground, perim, cell, g[3], units, "",
                                                avoid, [(lab, q) for j, lab, q in crests if j != i],
                                                bridge=bridges.get(i))
            if whynot and any(j > i for j, _, _ in crests):
                c, whynot = hm.structure_connection(s, line_u, ground, perim, cell, g[3], units,
                                                    "", avoid, [(lab, q) for j, lab, q in crests
                                                                if j in done],
                                                    bridge=bridges.get(i))
        if whynot and g is not None and s.kind != "culvert" and "too close to" in whynot:
            # 3.10.56: a bridge / notch on the same road crossing as a connection already
            # placed (an NBI bridge on a guessed culvert's crossing): its gap goes into that
            # connection's weir, as ANUGA and LISFLOOD-FP had both at that crossing
            ground = (lambda xy, g=g: hm._sample(g[0], g[1], g[2], g[3], xy))
            host = merge_gap(out["exported"], s, line_u, ground, g[3], units, cell)
            if host is not None:
                log("Structure {} ({}): gap in connection '{}'".format(label, s.kind, host))
                continue
        if whynot:
            out["skipped"].append({"name": label, "kind": s.kind, "why": whynot,
                                   "line": [tuple(p) for p in line_u]})
            log("Structure {} ({}) not exported: {}".format(label, s.kind, whynot))
            continue
        c["name"] = hm.connection_name(label, used)
        if hm.connection_name_base(label) != " ".join(str(label).split()):
            # 3.10.75: characters HEC-RAS refuses ("/" in OSM ids) replaced; the report keeps
            # the original (and its OSM id) next to the HEC-RAS name
            out["renamed"].append({"name": c["name"], "source_name": c["source_name"],
                                   "label": label})
        out["exported"].append(c)
        done.add(i)
        log("Structure {} ({}): connection '{}' in the 2D area".format(label, s.kind, c["name"]))
    return out


def merge_gap(exported, s, line_u, ground, step, units, cell):
    """A bridge or notch as an open gap in the weir of the nearest connection already placed
    (its crest within a cell of that connection line): span x barrels wide, down to the
    structure's inverts (their mean), else the lowest ground near the ends of its line (the
    Runner's notch rule). Records it in the connection's 'gaps'. Returns the connection name,
    or None when no connection is that close."""
    cr = hm.structure_crest(line_u, ground, step, units.from_ft(0.1))
    if cr is None:
        return None
    C, k, along, zl, _, _ = cr
    best = None
    for c in exported:
        A, B = (np.asarray(p, float) for p in (c["line"][0], c["line"][-1]))
        L = float(np.hypot(*(B - A))) or 1.0
        t = (B - A) / L
        sc = float(np.dot(C - A, t))
        d = abs(cross2(t, C - A))       # audit R1: np.cross on 2-vectors is gone in numpy 2
        if 0.0 <= sc <= L and d <= cell and (best is None or d < best[0]):
            best = (d, c, sc)
    if best is None:
        return None
    d, c, sc = best
    nb = max(1, int(s.barrels or 1))
    width = nb * units.length(s.width_m)
    total = float(along[-1])
    near = max(units.length(s.width_m), 2.0 * step)
    lo, hi = zl[along <= near], zl[along >= total - near]
    inv = [units.length(v) if v is not None else (float(np.nanmin(z)) if np.isfinite(z).any()
                                                   else float("nan"))
           for v, z in zip((s.invert_up_m, s.invert_dn_m), (lo, hi))]
    if not all(math.isfinite(v) for v in inv):
        return None
    floor = 0.5 * (inv[0] + inv[1])
    w = np.asarray(c["weir"], float)
    a, b = sc - 0.5 * width, sc + 0.5 * width
    za, zb = (float(np.interp(v, w[:, 0], w[:, 1])) for v in (a, b))
    pts = [tuple(p) for p in w if p[0] < a] + [(a, za), (a, min(za, floor))]
    pts += [(p[0], min(p[1], floor)) for p in w if a < p[0] < b]
    pts += [(b, min(zb, floor)), (b, zb)] + [tuple(p) for p in w if p[0] > b]
    outp = []
    for p in pts:
        p = (round(float(p[0]), 2), round(float(p[1]), 2))
        if not outp or p != outp[-1]:
            outp.append(p)
    c["weir"] = outp
    c.setdefault("gaps", []).append({
        "structure": s.name or s.kind, "kind": s.kind, "station": round(sc, 2),
        "width": round(width, 2), "floor": round(floor, 2), "off_line": round(d, 1),
        "inverts_from": " / ".join("run" if v is not None else "terrain"
                                   for v in (s.invert_up_m, s.invert_dn_m))})
    c["notes"].append("{} ({}) shares this crossing: an open gap {:.1f} {u} wide down to "
                      "{:.2f} {u} at station {:.0f} in this weir".format(
                          s.name or s.kind, s.kind, width, floor, sc, u=units.len_name))
    return c["name"]


# ---------------------------------------------------------------- mesh --------------------
def local_spacing(points, line, radius):
    """The median nearest-neighbour spacing of the points within `radius` of a line."""
    from scipy.spatial import cKDTree
    pts = np.asarray(points, float)
    tree = cKDTree(pts)
    hits = tree.query_ball_point(hb.resample(np.asarray(line, float), 0.25 * radius), radius)
    idx = np.unique(np.concatenate([np.asarray(h, int) for h in hits] + [np.zeros(0, int)]))
    if len(idx) < 2:
        return None
    return float(np.median(tree.query(pts[idx], k=2)[0][:, 1]))


def structure_spacing(length, cell, units, local=None):
    """3.10.75: the point spacing along a connection line of this length: the local spacing of
    the points there (`local`; else the cell) between a quarter cell and a cell, then no more
    than STRUCT_SPACING_LEN_FRAC x the length (two or more point pairs, so faces, on every
    line), and no less than the floor (max(STRUCT_SPACING_MIN_FT, STRUCT_SPACING_MIN_CELL x
    cell))."""
    cell = float(cell)
    s = float(min(max(local or cell, 0.25 * cell), cell))
    floor = max(units.from_ft(STRUCT_SPACING_MIN_FT), STRUCT_SPACING_MIN_CELL * cell)
    return float(max(min(s, STRUCT_SPACING_LEN_FRAC * float(length)), min(floor, s)))


def extended_line(line, ext):
    """The line with its first and last segments longer by `ext` (a straight connection
    line: ext past both ends)."""
    ln = np.asarray(line, float).reshape(-1, 2).copy()
    for i, j in ((0, 1), (-1, -2)):
        d = ln[i] - ln[j]
        n = float(np.hypot(*d))
        if n > 0:
            ln[i] = ln[i] + d / n * float(ext)
    return ln


def aligned_share(points, line, spacing, tol, collapse_frac=ALIGN_COLLAPSE_FRAC, step=None):
    """3.10.75: the share of a connection line on the cell faces HEC-RAS makes from the points:
    the Voronoi faces of the points near the line, those shorter than collapse_frac x spacing
    merged into one face point (HEC-RAS drops very short faces; DWR-2801: faces of 1.6 and 8 ft
    went and the face across a 126 ft line tilted 8 ft off it), then the share of samples of
    the line within `tol` of a face. 0.0 when there are too few points near the line."""
    from scipy.spatial import Voronoi, cKDTree
    pts = np.asarray(points, float).reshape(-1, 2)
    ln = np.asarray(line, float).reshape(-1, 2)
    L = float(hb.length(ln))
    if L <= 0 or len(pts) < 4:
        return 0.0
    sp = float(spacing)
    R = 4.0 * sp
    tree = cKDTree(pts)
    hits = tree.query_ball_point(hb.resample(ln, 0.5 * sp), R)
    idx = np.unique(np.concatenate([np.asarray(h, int) for h in hits] + [np.zeros(0, int)]))
    if len(idx) < 4:
        return 0.0
    try:
        vor = Voronoi(pts[idx])
    except Exception:                                  # noqa: BLE001 - degenerate (collinear)
        return 0.0
    rv = np.asarray([r for r in vor.ridge_vertices if -1 not in r], int).reshape(-1, 2)
    V = vor.vertices
    # merge the end points of short faces (union-find; each group to its centroid)
    par = np.arange(len(V))

    def root(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a
    lim = float(collapse_frac) * sp
    for a, b in rv:
        if np.hypot(*(V[a] - V[b])) < lim:
            ra, rb = root(a), root(b)
            if ra != rb:
                par[rb] = ra
    roots = np.array([root(a) for a in range(len(V))])
    W = np.zeros_like(V)
    np.add.at(W, roots, V)
    W = W[roots] / np.bincount(roots, minlength=len(V))[roots][:, None]
    A, B = W[rv[:, 0]], W[rv[:, 1]]
    ok = np.hypot(*(B - A).T) > 1e-9
    mid = 0.5 * (A + B)
    ok &= hb.poly_dist(mid[:, 0], mid[:, 1], ln) < 2.0 * sp + 0.5 * np.hypot(*(B - A).T)
    A, B = A[ok], B[ok]
    if not len(A):
        return 0.0
    step = step or max(min(sp / 20.0, L / 50.0), 1e-6)
    n = max(1, int(math.ceil(L / step)))
    q = hb.resample(ln, L / n)
    x = 0.5 * (q[1:] + q[:-1]) if len(q) > 1 else q
    on = np.zeros(len(x), bool)
    d = B - A
    dd = np.maximum((d * d).sum(1), 1e-18)
    for k in range(0, len(x), 512):
        p = x[k:k + 512, None, :]
        t = np.clip(((p - A) * d).sum(2) / dd, 0.0, 1.0)
        dist = np.hypot(*(p - (A + t[..., None] * d)).transpose(2, 0, 1))
        on[k:k + 512] = dist.min(1) <= tol
    return float(on.mean())


def alignment(points, conns, units, spacing=None, cell=None):
    """aligned_share of each connection: {name: share}, the spacing of each from `spacing`
    {name: s} (the breakline spacing), else c["breakline_spacing"], else the local spacing."""
    tol = units.from_ft(ALIGN_TOL_FT)
    out = {}
    for c in conns:
        sp = (spacing or {}).get(c["name"]) or c.get("breakline_spacing")
        if not sp:
            sp = local_spacing(points, c["line"], 3.0 * float(cell)) if cell else None
        if not sp:
            continue
        out[c["name"]] = round(aligned_share(points, c["line"], sp, tol), 3)
    return out


def alignment_notes(aligned):
    """(warnings, failures) from alignment(): [str] each, warn under ALIGN_WARN, fail under
    ALIGN_FAIL."""
    warn = ["{} {:.0%}".format(k, v) for k, v in sorted(aligned.items(), key=lambda kv: kv[1])
            if ALIGN_FAIL <= v < ALIGN_WARN]
    fail = ["{!r}: {:.0%} of its line is on cell faces (HEC-RAS needs a face along the line)"
            .format(k, v) for k, v in sorted(aligned.items()) if v < ALIGN_FAIL]
    return warn, fail


def connection_breaklines(points, perimeter, conns, cell, units, dam_line=None, clip=None,
                          banded=None):
    """Breaklines on the connection lines built into the points. Spacing along each line:
    structure_spacing (the local spacing of the points there, between a quarter cell and a
    cell, at most half the line; 3.10.75), the point pairs BREAKLINE_END_EXT spacings past
    both ends of the line (3.10.75), and aligned_share of each line after. Only points within
    BREAKLINE_REACH_FT of a new line may move or go. A connection within DAM_CLEAR_CELLS cells
    of the dam line gets no breakline (the dam row and breach cells stay as checked).
    banded (3.10.76): {name: line} of the connection lines already in a line band
    (hecras_bands, built into the points before): no point work on those, only the checks.
    Returns (points, info)."""
    pts = np.asarray(points, float).reshape(-1, 2)
    reach = units.from_ft(BREAKLINE_REACH_FT)
    lines, skipped, in_band = [], [], []
    banded = banded or {}
    for c in conns:
        ln = np.asarray(c["line"], float)
        bl = banded.get(c["name"])
        if bl is not None and np.shape(bl) == ln.shape and np.allclose(
                np.asarray(bl, float), ln, atol=0.01 * cell):
            s = local_spacing(pts, ln, 3.0 * cell) or 0.5 * cell
            c["breakline_spacing"] = round(s, 2)
            c["line_band"] = True
            in_band.append({"kind": "structure", "name": c["name"], "near": s, "far": s,
                            "line": extended_line(ln, BREAKLINE_END_EXT * s), "true_line": ln})
            continue
        if dam_line is not None:
            d = hb.poly_dist(*hb.resample(ln, 0.1 * cell).T, np.asarray(dam_line, float)).min()
            if d < DAM_CLEAR_CELLS * cell:
                skipped.append({"name": c["name"], "why": "{:.0f} {} from the dam line".format(
                    d, units.len_name)})
                continue
        s = structure_spacing(hb.length(ln), cell, units, local_spacing(pts, ln, 3.0 * cell))
        c["breakline_spacing"] = round(s, 2)
        lines.append({"kind": "structure", "name": c["name"], "near": s, "far": s,
                      "line": extended_line(ln, BREAKLINE_END_EXT * s), "true_line": ln})
    info = {"points_before": int(len(pts)), "lines": len(lines) + len(in_band),
            "skipped": skipped}
    if in_band:
        info["in_line_band"] = [ln["name"] for ln in in_band]
    if not lines:
        info.update(points=int(len(pts)), points_removed=0, points_added=0)
        if in_band:
            info.update(
                on_faces={ln["name"]: round(hb.share_on_faces(pts, ln["true_line"]), 3)
                          for ln in in_band},
                aligned={ln["name"]: round(aligned_share(
                    pts, ln["true_line"], ln["near"], units.from_ft(ALIGN_TOL_FT)), 3)
                    for ln in in_band})
        return pts, info
    new, st = hb.enforce(pts, perimeter, {"lines": lines})
    prot = st.pop("_protected")
    far = np.ones(len(new), bool)
    for ln in lines:
        far &= hb.poly_dist(new[:, 0], new[:, 1], ln["line"]) > reach
    ptol = (units.from_ft(hb.PERIM_SHORT_MIN), units.from_ft(hb.PERIM_VERTEX_MIN))
    new, _, vfix = hb.fix_faces(new, perimeter, prot | far, clip=clip, perimeter_tol=ptol)
    info.update(st, points=int(len(new)), check=vfix["check"],
                fix={k: v for k, v in vfix.items() if k != "check"},
                on_faces={ln["name"]: round(hb.share_on_faces(new, ln["true_line"]), 3)
                          for ln in lines + in_band},
                aligned={ln["name"]: round(aligned_share(
                    new, ln["true_line"], ln["near"], units.from_ft(ALIGN_TOL_FT)), 3)
                    for ln in lines + in_band})
    if vfix["left"] or vfix["check"]["facepoints_over"] or vfix["perimeter_left"]:
        raise hm.HecRasModelError(
            "the structure breaklines leave {} cell(s) with more than {} faces or {} perimeter "
            "problem(s); build with structure_breaklines=False".format(
                vfix["left"], hb.MAX_FACES, vfix["perimeter_left"]))
    return new, info


# ---------------------------------------------------------------- cells along a line -------
def face_segments(points, line, step):
    """Stretches of a straight connection line by the pair of cells either side: [{'s0', 's1',
    'left', 'right'}] (left looking from the line's first point to its last)."""
    from scipy.spatial import cKDTree
    ln = np.asarray(line, float).reshape(-1, 2)
    A, B = ln[0], ln[-1]
    L = float(np.hypot(*(B - A)))
    t = (B - A) / (L or 1.0)
    n = np.array([-t[1], t[0]])
    s = np.arange(0.0, L + 1e-9, step)
    xy = A + s[:, None] * t
    tree = cKDTree(np.asarray(points, float))
    eps = 1e-3 * step
    lc, rc = tree.query(xy + eps * n)[1], tree.query(xy - eps * n)[1]
    out, i0 = [], 0
    for k in range(1, len(s) + 1):
        if k == len(s) or lc[k] != lc[i0] or rc[k] != rc[i0]:
            a = s[i0] if i0 == 0 else 0.5 * (s[i0 - 1] + s[i0])
            b = s[-1] if k == len(s) else 0.5 * (s[k - 1] + s[k])
            out.append({"s0": float(a), "s1": float(b), "left": int(lc[i0]), "right": int(rc[i0])})
            i0 = k
    return out


def _weir_min(weir, a, b):
    w = np.asarray(weir, float)
    inner = w[(w[:, 0] > a) & (w[:, 0] < b), 1]
    ends = np.interp([a, b], w[:, 0], w[:, 1])
    return float(min(ends.min(), inner.min() if len(inner) else np.inf))


def cells_check(points, perimeter, conns, raster, step=None):
    """For each connection: the faces on its line, the lowest ground of the cells either side,
    the weir against them, and each culvert barrel's inverts against the cells its two ends
    (hm.barrel_ends) fall in. Returns {name: {...}}."""
    from scipy.spatial import cKDTree
    pts = np.asarray(points, float)
    tree = cKDTree(pts)
    step = step or 0.25 * float(raster[3])
    segs = {c["name"]: face_segments(pts, c["line"], step) for c in conns}
    cells = sorted({k for ss in segs.values() for sg in ss for k in (sg["left"], sg["right"])})
    cmin = hb.cell_min_elevations(pts, cells, raster, perimeter=perimeter) if cells else {}
    out = {}
    for c in conns:
        ss = segs[c["name"]]
        A = np.asarray(c["line"][0], float)
        B = np.asarray(c["line"][-1], float)
        t = (B - A) / (np.hypot(*(B - A)) or 1.0)
        nrm = np.array([-t[1], t[0]])
        rows, bad = [], 0
        for sg in ss:
            if sg["left"] == sg["right"]:
                continue
            wm = _weir_min(c["weir"], sg["s0"], sg["s1"])
            hi = max(cmin[sg["left"]], cmin[sg["right"]])
            r = dict(sg, weir_min=round(wm, 3), cell_min_left=round(cmin[sg["left"]], 3),
                     cell_min_right=round(cmin[sg["right"]], 3), excess=round(hi - wm, 3))
            bad += r["excess"] > 0
            rows.append(r)
        res = {"faces": len(rows), "off_face": sum(1 for sg in ss if sg["left"] == sg["right"]),
               "weir_below_cells": int(bad), "faces_rows": rows}
        cv = c.get("culvert")
        if cv:
            # 3.10.56: the cells the barrel's own ends (hm.barrel_ends, written as its GIS
            # centerline) fall in; the headwater end on the right of the line
            bars = []
            for sb, (pu, pd) in zip(cv["stations"], hm.barrel_ends(c)):
                sg = min(ss, key=lambda x: 0.0 if x["s0"] <= sb <= x["s1"] else
                         min(abs(sb - x["s0"]), abs(sb - x["s1"])))
                up, dn = (int(k) for k in tree.query([pu, pd])[1])
                for k in (up, dn):
                    if k not in cmin:
                        cmin.update(hb.cell_min_elevations(pts, [k], raster, perimeter=perimeter))
                side_up = float(np.dot(np.asarray(pu) - A, nrm))
                side_dn = float(np.dot(np.asarray(pd) - A, nrm))
                bars.append({"station": sb, "up_cell": up, "dn_cell": dn,
                             "up_xy": [round(v, 3) for v in pu], "dn_xy": [round(v, 3) for v in pd],
                             "up_on_headwater_side": side_up < 0 < side_dn,
                             "ends_inside": bool(cond.points_in_polygon(
                                 np.array([pu[0], pd[0]]), np.array([pu[1], pd[1]]),
                                 np.asarray(perimeter, float)).all()),
                             "cell_min_up": round(cmin[up], 3), "cell_min_dn": round(cmin[dn], 3),
                             "same_cell": up == dn,
                             "to_face_end": round(min(sb - sg["s0"], sg["s1"] - sb), 2),
                             "inv_up_ok": cv["inv_up"] >= cmin[up] - 1e-9,
                             "inv_dn_ok": cv["inv_dn"] >= cmin[dn] - 1e-9})
            res["barrels"] = bars
        out[c["name"]] = res
    return out


PROBLEMS_HEAD = ("HEC-RAS would refuse these culvert / bridge connections (\"has an error with "
                 "the connection\"), so no package was written: ")


def connection_problems(conns, check, perimeter, other_names=(), cell=None):
    """3.10.56: what would make HEC-RAS refuse a connection ("has an error with the connection.
    Check that the From: / To: is set correctly", a weir or culvert below its cells), from the
    connections and their cells_check: [str] (empty = none). Names 1-16 characters and unique
    (with the 2D area, storage area and the other connections); both ends of the line inside the
    2D area and faces along it; each barrel's two ends inside the 2D area, in two different
    cells, the headwater end on the headwater side; inverts and weir not below the cells. With
    `cell`, both ends of the line at least hm.STRUCT_EDGE_CELLS cells inside the perimeter (an end
    about one cell from it stopped HEC-RAS at KO-01: "Check that the To: is set correctly")."""
    out = []
    seen = {str(n).strip().lower() for n in other_names}
    per = np.asarray(perimeter, float)
    for c in conns:
        nm = c["name"]
        if (not str(nm).strip() or len(str(nm)) > hm.CONN_NAME_MAX
                or hm.CONN_NAME_BAD.search(str(nm))):
            # 3.10.75: "/" too (HEC-RAS: "the connection name has fore slashes(/) in it")
            out.append("{!r}: the name must be 1 to {} characters, only letters, digits, spaces "
                       "and ( ) . _ - (no / , =)".format(nm, hm.CONN_NAME_MAX))
        key = str(nm).strip().lower()
        if key in seen:
            out.append("{}: the name is used twice".format(nm))
        seen.add(key)
        ln = np.asarray(c["line"], float)
        if not cond.points_in_polygon(ln[:, 0], ln[:, 1], per).all():
            out.append("{}: its line leaves the 2D area".format(nm))
        if cell:
            closed = list(map(tuple, per)) + [tuple(per[0])]
            need = hm.STRUCT_EDGE_CELLS * float(cell)
            dist = hm.point_segment_distance(ln[[0, -1], 0], ln[[0, -1], 1], closed)
            for end, dd in zip(("first", "last"), dist):
                if dd < need - 1e-6:
                    out.append("{}: the {} end of its line is {:.0f} from the edge of the 2D area "
                               "(needs {:g} cells, {:.0f})".format(nm, end, dd,
                                                                  hm.STRUCT_EDGE_CELLS, need))
        ck = check.get(nm) or {}
        if not ck.get("faces"):
            out.append("{}: no cell faces along its line".format(nm))
        if ck.get("weir_below_cells"):
            out.append("{}: the weir is lower than the cells on {} face(s)".format(
                nm, ck["weir_below_cells"]))
        for b in ck.get("barrels", []):
            where = "{} barrel at station {:g}".format(nm, b["station"])
            if not b.get("ends_inside", True):
                out.append(where + ": an end is outside the 2D area")
            if b["same_cell"]:
                out.append(where + ": both ends are in cell {}".format(b["up_cell"]))
            if not b.get("up_on_headwater_side", True):
                out.append(where + ": its ends are not on opposite sides of the line, headwater "
                           "end first")
            if not (b["inv_up_ok"] and b["inv_dn_ok"]):
                out.append(where + ": an invert is lower than its cell")
    return out


def fit_to_cells(conns, check, units, seat=None):
    """Raise each weir point on a face below (or less than FIT_MARGIN_FT above) its cells, and
    each culvert invert below (or less than FIT_MARGIN_FT above) its cell, to the cell's lowest
    ground + FIT_MARGIN_FT. Returns the list of changes.

    3.149.0 (seat, default hm.seat_inverts()): an invert that was not surveyed (the culvert's
    'seat' flags: from the terrain, or a guessed culvert) is also LOWERED to its cell's bed +
    FIT_MARGIN_FT (the highest bed among the barrels), and then the inlet raised to the outlet
    if the outlet is still higher (no adverse barrel), so the culvert neither sits perched
    above the cells it drains nor climbs."""
    m = units.from_ft(FIT_MARGIN_FT)
    if seat is None:
        seat = hm.seat_inverts()
    changes = []
    for c in conns:
        ck = check.get(c["name"]) or {}
        w = [list(p) for p in c["weir"]]
        for r in ck.get("faces_rows", []):
            if r["excess"] <= -m + 1e-9:          # 3.10.56: within the margin counts too
                continue
            z = max(r["cell_min_left"], r["cell_min_right"]) + m
            a, b = r["s0"], r["s1"]
            # the weir between a and b no lower than z: points inside raised, a and b added
            za, zb = (float(np.interp(v, [p[0] for p in w], [p[1] for p in w])) for v in (a, b))
            w = [p for p in w if not (a <= p[0] <= b)] + [[a, max(za, z)], [b, max(zb, z)]]
            w.sort(key=lambda p: p[0])
            changes.append({"connection": c["name"], "what": "weir", "from_sta": round(a, 2),
                            "to_sta": round(b, 2), "was_min": r["weir_min"], "now": round(z, 2)})
        if len(w) != len(c["weir"]) or any(tuple(p) != tuple(q) for p, q in zip(w, c["weir"])):
            out = []
            for p in w:
                p = (round(float(p[0]), 2), round(float(p[1]), 2))
                if not out or abs(p[0] - out[-1][0]) > 1e-9 or p[1] != out[-1][1]:
                    out.append(p)
            if len(out) > hm.MAX_WEIR_POINTS:
                st, el = np.array(out).T
                out = hm._profile(st, el, units.from_ft(0.1), hm.MAX_WEIR_POINTS)
            c["weir"] = out
        cv = c.get("culvert")
        for b in ck.get("barrels", []):
            for end, key in (("up", "inv_up"), ("dn", "inv_dn")):
                cm = b["cell_min_" + end]
                if cv[key] < cm + m - 1e-9:
                    new = round(math.ceil((cm + m) * 100.0) / 100.0, 2)
                    changes.append({"connection": c["name"], "what": key, "was": cv[key],
                                    "now": new, "cell": b[end + "_cell"], "cell_min": cm})
                    cv[key] = new
        if seat and cv and ck.get("barrels") and any(cv.get("seat") or ()):
            flags = list(cv.get("seat") or (False, False))
            for (end, key), on in zip((("up", "inv_up"), ("dn", "inv_dn")), flags):
                if not on:
                    continue
                bed = max(b["cell_min_" + end] for b in ck["barrels"])
                new = round(math.ceil((bed + m) * 100.0) / 100.0, 2)
                if new < cv[key] - 1e-9:
                    b0 = max(ck["barrels"], key=lambda b: b["cell_min_" + end])
                    changes.append({"connection": c["name"], "what": key, "was": cv[key],
                                    "now": new, "cell": b0[end + "_cell"], "cell_min": bed,
                                    "why": "seated on its cell's bed (not surveyed)"})
                    cv[key] = new
            if flags[0] and cv["inv_dn"] > cv["inv_up"] + 1e-9:
                changes.append({"connection": c["name"], "what": "inv_up", "was": cv["inv_up"],
                                "now": cv["inv_dn"], "cell": None, "cell_min": None,
                                "why": "raised to the outlet invert (no adverse barrel)"})
                cv["inv_up"] = cv["inv_dn"]
    return changes


def read_raster(path):
    """A terrain GeoTIFF as (array with NaN, x0, ytop, pixel) for cells_check."""
    from osgeo import gdal
    ds = gdal.Open(path)
    gt = ds.GetGeoTransform()
    band = ds.GetRasterBand(1)
    a = band.ReadAsArray().astype(float)
    nd = band.GetNoDataValue()
    if nd is not None:
        a[a == nd] = np.nan
    ds = None
    return a, gt[0], gt[3], abs(gt[1])


def check_summary(check):
    """cells_check without the per-face rows: {name: {faces, off_face, weir_below_cells,
    barrels}} and the totals."""
    out = {n: {k: v for k, v in r.items() if k != "faces_rows"} for n, r in check.items()}
    out["_total"] = {
        "weir_below_cells": sum(r["weir_below_cells"] for r in check.values()),
        "inverts_below_cells": sum((not b["inv_up_ok"]) + (not b["inv_dn_ok"])
                                   for r in check.values() for b in r.get("barrels", [])),
        "barrels_in_one_cell": sum(b["same_cell"] for r in check.values()
                                   for b in r.get("barrels", []))}
    return out


def change_text(x, units):
    u = units.len_name
    if x["what"] == "weir":
        return "{} weir {:.0f}-{:.0f} {u} from {:.2f} to {:.2f} {u}".format(
            x["connection"], x["from_sta"], x["to_sta"], x["was_min"], x["now"], u=u)
    what = "upstream invert" if x["what"] == "inv_up" else "downstream invert"
    if x.get("cell") is None:
        return "{} {} from {:.2f} to {:.2f} {u} ({})".format(
            x["connection"], what, x["was"], x["now"], x.get("why", ""), u=u)
    return "{} {} from {:.2f} to {:.2f} {u} (cell {} lowest ground {:.2f}{})".format(
        x["connection"], what, x["was"], x["now"], x["cell"], x["cell_min"],
        "; " + x["why"] if x.get("why") else "", u=u)


# ---------------------------------------------------------------- an existing package -------
def _read_g01(path):
    with open(path, newline="") as f:
        L = f.read().split("\r\n")
    return L


def _xy_block(L, i, n):
    vals, j = [], i
    while len(vals) < 2 * n:
        s = L[j]
        vals += [float(s[k:k + 16]) for k in range(0, len(s.rstrip()), 16) if s[k:k + 16].strip()]
        j += 1
    return np.array(vals[:2 * n]).reshape(-1, 2), j


def parse_g01(path):
    """The parts of a Runner-written .g01 this module changes: the 2D area's perimeter and
    points (with their line range), the dam connection line, and where the BC line starts."""
    L = _read_g01(path)
    out = {"lines": L}
    area = False
    for i, s in enumerate(L):
        if s.startswith("Storage Area="):
            area = s.split("=", 1)[1].split(",")[0].strip() == hm.AREA_NAME
        elif area and s.startswith("Storage Area Surface Line=") and "perimeter" not in out:
            out["perimeter"], _ = _xy_block(L, i + 1, int(s.split("=")[1]))
        elif area and s.startswith("Storage Area 2D Points="):
            out["points"], j = _xy_block(L, i + 1, int(s.split("=")[1]))
            out["points_lines"] = (i, j)
        elif s.startswith("Connection="):
            name = s.split("=", 1)[1].split(",")[0].strip()
            out.setdefault("connections", []).append(name)
            if name == hm.CONN_NAME and L[i + 2].startswith("Connection Line="):
                out["dam_line"], _ = _xy_block(L, i + 3, int(L[i + 2].split("=")[1]))
        elif s.startswith("BC Line Name=") and "bc_line" not in out:
            out["bc_line"] = i
    if "bc_line" not in out:
        # 3.162.0: a closed perimeter (outflow 'none') has no BC line: the connections go before
        # the IC points, else before the closing LCMann lines
        i = next((i for i, s in enumerate(L) if s.startswith("IC Point Name=")), None)
        if i is None:
            i = next((i for i, s in enumerate(L) if s.startswith("LCMann Time=")), None)
        if i is not None:
            out["bc_line"] = i
    for k in ("perimeter", "points", "bc_line"):
        if k not in out:
            raise hm.HecRasModelError("{} has no {} (not a Runner HEC-RAS geometry?)".format(
                path, k))
    return out


def write_g01(g, points, conns, path, now):
    """The .g01 lines with the new points and the structure connections before the BC line."""
    L = list(g["lines"])
    i, j = g["points_lines"]
    bc = g["bc_line"]
    blocks = []
    for c in conns:
        blocks += hm.structure_block(c, now)
    head = L[:i] + ["Storage Area 2D Points= {} ".format(len(points))] + hm.lines_xy(points, 2)
    mid = L[j:bc]
    out = head + mid + blocks + L[bc:]
    with open(path, "w", newline="") as f:
        f.write("\r\n".join(out))
    return path


def add_to_package(package, run, out, log=None, breaklines=True, fit=True, when=None,
                   exclude=()):
    """Copy a built package (folder with one .g01) to `out` and add the culverts and bridges of
    `run` (a finished run's dam folder or report): connections, breaklines in the points, the
    cell check and fit. The terrain and everything else stay as they are. `exclude`: structure
    names (as in the run) to leave out. Returns info."""
    import datetime
    log = log or (lambda m: None)
    if os.path.exists(out):
        raise hm.HecRasModelError("{} exists; choose a new folder".format(out))
    shutil.copytree(package, out)
    g01 = [f for f in os.listdir(out) if f.lower().endswith(".g01")]
    if len(g01) != 1:
        raise hm.HecRasModelError("expected one .g01 in {}".format(package))
    gpath = os.path.join(out, g01[0])
    g = parse_g01(gpath)
    if len(g.get("connections", [])) > 1:
        raise hm.HecRasModelError("{} already has structure connections ({}); start from a "
                                  "package without them".format(g01[0], ", ".join(
                                      g["connections"][1:])))
    terrain = os.path.join(out, "Terrain")
    # 'Terrain.*' is HEC-RAS's own copy of the DEM (a terrain made at export or in RAS Mapper)
    tif = [os.path.join(terrain, f) for f in os.listdir(terrain)
           if f.lower().endswith(".tif") and not f.startswith("Terrain.")]
    if len(tif) != 1:
        shutil.rmtree(out, ignore_errors=True)
        raise hm.HecRasModelError("expected one terrain GeoTIFF in {}".format(terrain))
    # v3.10.56: the copied terrain must carry the package's EPSG code and unit
    from . import hecras_terrain_crs as htc
    try:
        tcrs = htc.check_terrain(tif[0], os.path.join(out, "GIS", "Projection.prj"))
    except htc.TerrainCRSError:
        shutil.rmtree(out, ignore_errors=True)
        raise
    with open(os.path.join(out, "GIS", "Projection.prj")) as f:
        srs = hm.srs_from(f.read())
    units, _ = hm.crs_units(srs)
    structs, src, wtext, notes = load_run_structures(run)
    drop = {str(n).strip().lower() for n in exclude}
    left_out = [s for s in structs if str(s.name or "").strip().lower() in drop]
    missing = drop - {str(s.name or "").strip().lower() for s in left_out}
    if missing:
        shutil.rmtree(out, ignore_errors=True)
        raise hm.HecRasModelError("exclude: no structure named {}".format(
            ", ".join(sorted(missing))))
    structs = [s for s in structs if all(s is not x for x in left_out)]
    if left_out:
        notes.append("left out on request: {}".format(", ".join(s.name for s in left_out)))
    to_model = hm.transformer(hm.srs_from(wtext), srs) if wtext else None
    perim, pts = g["perimeter"], g["points"]
    cell = None
    man = os.path.join(out, "PACKAGE_MANIFEST.json")
    if os.path.exists(man):
        with open(man, encoding="utf-8") as f:
            cell = json.load(f).get("cell")
    cell = float(cell or np.median(hb_spacing(pts)))
    info = {"source": src, "notes": notes, "cell": round(cell, 2), "points_before": len(pts),
            "terrain_crs": tcrs}
    sinfo = connections(structs, to_model, perim, cell, tif[0], srs, units, log,
                        used=set(g.get("connections", [])) | {hm.AREA_NAME, hm.SA_NAME})
    conns = sinfo["exported"]
    bl = {"lines": 0}
    if conns and breaklines:
        pts, bl = connection_breaklines(pts, perim, conns, cell, units, g.get("dam_line"),
                                        clip=hm.perimeter_clip(perim))
    raster = read_raster(tif[0])
    check = cells_check(pts, perim, conns, raster) if conns else {}
    changes = fit_to_cells(conns, check, units) if (conns and fit) else []
    after = cells_check(pts, perim, conns, raster) if changes else check
    probs = connection_problems(conns, after, perim, other_names=g.get("connections", []) +
                                [hm.AREA_NAME, hm.SA_NAME], cell=cell)
    if conns:
        # 3.10.75: a connection line with no cell faces along it (as build_model)
        sinfo["aligned"] = bl.get("aligned") or alignment(pts, conns, units, cell=cell)
        a_warn, a_fail = alignment_notes(sinfo["aligned"])
        if breaklines:
            probs += a_fail
        elif a_fail:
            log("Structures: no cell faces along (no breaklines asked for): " + "; ".join(a_fail))
        if a_warn:
            log("Structures: connection line(s) under {:.0%} on cell faces: {}".format(
                ALIGN_WARN, ", ".join(a_warn)))
    if probs:
        shutil.rmtree(out, ignore_errors=True)
        raise hm.HecRasModelError(PROBLEMS_HEAD + "; ".join(probs))
    now = when or datetime.datetime.now()
    write_g01(g, pts, conns, gpath, now)
    sinfo.update(source=src, breaklines=bl, fit=changes)
    readme = os.path.join(out, "README_HECRAS.md")
    if os.path.exists(readme):
        m = hm.Model() if hasattr(hm, "Model") else type("M", (), {})()
        m.units = units
        with open(readme, "a", encoding="utf-8") as f:
            f.write("\n" + "\n".join(hm.structures_readme(m, sinfo)) + "\n")
    lay = os.path.join(out, "GIS", "HECRAS Layout.gpkg")
    if os.path.exists(lay):
        add_layout_layers(lay, srs, conns, sinfo["skipped"], units)
    htc.check_terrain(tif[0], os.path.join(out, "GIS", "Projection.prj"))   # still fine
    info.update(exported=conns, skipped=sinfo["skipped"], breaklines=bl,
                renamed=sinfo.get("renamed", []), aligned=sinfo.get("aligned", {}),
                check_before=check_summary(check),
                check_after=check_summary(after), check_rows=after, fit=changes, points_after=len(pts), g01=gpath)
    return info


def hb_spacing(pts):
    from scipy.spatial import cKDTree
    return cKDTree(pts).query(pts, k=2)[0][:, 1]


def add_layout_layers(path, srs, conns, skipped, units):
    """'Structure connections' and 'Structures from the run' (as write_layout names them) added
    to an existing layout GeoPackage (replaced if there)."""
    from osgeo import ogr
    ds = ogr.Open(path, 1)
    for name in ("Structure connections", "Structures from the run"):
        for i in range(ds.GetLayerCount()):
            if ds.GetLayerByIndex(i).GetName() == name:
                ds.DeleteLayer(i)
                break

    def line(pts):
        g = ogr.Geometry(ogr.wkbLineString)
        for x, y in pts:
            g.AddPoint_2D(float(x), float(y))
        return g

    def layer(name, rows):
        lyr = ds.CreateLayer(name, srs, ogr.wkbLineString)
        keys = []
        for _, props in rows:
            for k, v in props.items():
                if k not in keys:
                    keys.append(k)
                    lyr.CreateField(ogr.FieldDefn(k, ogr.OFTReal if isinstance(v, float)
                                                  else ogr.OFTString))
        for geom, props in rows:
            f = ogr.Feature(lyr.GetLayerDefn())
            for k, v in props.items():
                f.SetField(k, v)
            f.SetGeometry(geom)
            lyr.CreateFeature(f)
    if conns:
        layer("Structure connections", [(line(c["line"]), {
            "name": c["name"], "kind": c["kind"], "structure": c["source_name"],
            "hecras": "culvert group" if c["culvert"] else "weir with an open gap",
            "units": units.len_name}) for c in conns])
    rows = [(line(c["structure_line"]), {"name": c["source_name"], "kind": c["kind"],
                                         "exported": "yes", "connection": c["name"]})
            for c in conns]
    rows += [(line(k["line"]), {"name": k["name"], "kind": k["kind"], "exported": "no",
                                "connection": k["why"]}) for k in skipped if len(k["line"]) >= 2]
    if rows:
        layer("Structures from the run", rows)
    ds = None
