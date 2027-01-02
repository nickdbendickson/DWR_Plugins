"""3.162.0: inventory bridges on guessed culverts in the HEC-RAS export (Absaraka A3 / D2,
HEC-RAS 7.0.2, 2026-12-09).

A road crossing the Runner guessed a culvert at (a 'guess:' culvert, size not surveyed) is
sometimes an NBI / NDDOT bridge: the inventory does not size a guess from a bridge
(culvert_guess: bridges never size a guess), so the guess stays a 1.2 x 0.9 m box. In the 1 m
Absaraka build seven guesses sat on NBI bridges. Sizing them as NBI-wide culvert barrels (spans
x span, rise = road - deck - bed) with the weir dip filled to the road made the bridges culverts:
HEC-RAS put its largest water-surface errors at those openings (9.59 ft at cell 106103 by the
149TH AVE SE / NBI 9117200 bridge; most of the 8,345 'maximum iterations' lines over 0.5 ft at
the 33RD ST S and 149TH AVE SE openings). D2 reverted them: the guess box stays (not deleted,
inverts from the end cells as for any culvert), and the bridge opening is carried by the 2D
faces - where the DEM still holds the deck (150TH AVE SE: 988 ft across the creek, bed 980 ft),
the NBI opening is cut into the connection's weir down to the ground just outside the deck,
never below the bed under the crossing. The weir stays the terrain (no dip fill). A3 is D4 (D2 +
the corner-cell merge, hecras_corners) run 48 h.

The rule here, for each guessed culvert connection (hecras_model.is_guess, or a name starting
'guess') whose crossing (the middle of its line) is within match_m of an inventory bridge
(NBI item 43B not 19, or an NDDOT bridge record) that no bridge structure of the run already
models (those are gaps of their own, hecras_structures.merge_gap):

* opening width W = spans x each span, each span = min(NBI item 48 max span, item 49 structure
  length / spans) (the structure length alone when the record has no span);
* the ground outside the deck at each weir station: the lowest terrain OUT_MIN_FT to OUT_MAX_FT
  from the connection line on each side (across the road, +-ALONG_FT along it), the mean of the
  two sides;
* the opening is centred on the lowest ground outside the deck within max(SEARCH_MIN_FT, W) of
  the crossing, and the weir points within max(W / 2, MIN_HALF_FT) of that centre are lowered to
  max(bed, ground outside the deck) where they stand higher (never raised); bed = the lowest
  terrain along the culvert line extended BED_EXT_FT each way, within BED_HALF_FT of it, read on
  a grid of at most BED_STEP_FT (3.166.0: not the terrain cell, which could be wider than the
  window);
* the guess culvert is kept even where the road in the terrain is lower than its barrel
  (drop_guess_no_fill does not drop it: the bridge is there).

Where the DEM already has the opening (the deck is not in bare-earth LiDAR) nothing is cut.

Inventory: the build option bridge_inventory / NDBREACH_HECRAS_BRIDGE_INVENTORY (vector point
files, ';;' between them, NBI or NDDOT bridge fields), else the inventory bridges the run
recorded (run_report.json 'inventory_bridges', written by runs from 3.162.0 that had a culvert
inventory). Settings: bridge_openings / NDBREACH_HECRAS_BRIDGE_OPENINGS ('on' | 'off', default
'on'; off = the weirs of 3.159.0), bridge_match_m / NDBREACH_HECRAS_BRIDGE_MATCH_M (75 m, as
culvert_guess.MATCH_M). Deck and low chord are ignored (an open cut, as for any bridge here).
"""
import math
import os

import numpy as np

FT = 0.3048
OPEN_ENV = "NDBREACH_HECRAS_BRIDGE_OPENINGS"
INV_ENV = "NDBREACH_HECRAS_BRIDGE_INVENTORY"
MATCH_ENV = "NDBREACH_HECRAS_BRIDGE_MATCH_M"
MATCH_M = 75.0
OUT_MIN_FT = 20.0       # the ground outside the deck: this far ...
OUT_MAX_FT = 45.0       # ... to this far from the connection line on each side
OUT_STEP_FT = 3.28
ALONG_FT = 1.6
SEARCH_MIN_FT = 60.0    # the opening's centre within max(this, W) of the crossing
MIN_HALF_FT = 3.3
BED_EXT_FT = 30.0       # the bed: the culvert line extended this far each way ...
BED_HALF_FT = 15.0      # ... within this of it
BED_STEP_FT = 3.0       # 3.166.0: the bed grid is at most this coarse, whatever the terrain cell
_OFF = ("off", "no", "false", "0", "none")


class BridgeError(ValueError):
    """A bad bridge-opening setting or inventory."""


def settings(o=None, environ=None):
    """{'on', 'paths', 'match_m'}: build options win over the environment, then the defaults."""
    env = os.environ if environ is None else environ
    o = o or {}
    on = o.get("bridge_openings")
    if on in (None, ""):
        on = env.get(OPEN_ENV) or "on"
    on = not (on is False or str(on).strip().lower() in _OFF)
    paths = o.get("bridge_inventory")
    if paths in (None, ""):
        paths = env.get(INV_ENV) or ""
    if isinstance(paths, str):
        paths = [p.strip() for p in paths.split(";;") if p.strip()]
    paths = [str(p) for p in paths or []]
    mm = o.get("bridge_match_m")
    if mm in (None, ""):
        mm = env.get(MATCH_ENV) or MATCH_M
    try:
        mm = float(mm)
    except (TypeError, ValueError):
        raise BridgeError("bridge_match_m must be a distance in metres (got {!r})".format(mm))
    if not 0.0 < mm <= 1000.0:
        raise BridgeError("bridge_match_m must be above 0 and at most 1000 m (got {})".format(mm))
    return {"on": on, "paths": paths, "match_m": mm}


def bridge_record(rec, props=None):
    """An inventory record (culvert_guess.inventory_record) kept for the HEC-RAS export when it is
    a bridge: {'x', 'y', 'id', 'source', 'span_ft', 'spans', 'length_ft'}; None otherwise."""
    if not rec or str(rec.get("kind") or "") != "bridge":
        return None
    p = {str(k).lower(): v for k, v in (props or {}).items()}
    length = rec.get("length_ft")
    if length is None and p.get("structure_len_mt_049") not in (None, ""):
        try:
            length = float(p["structure_len_mt_049"]) / FT
        except (TypeError, ValueError):
            length = None
    out = {"x": float(rec["x"]), "y": float(rec["y"]), "id": str(rec.get("id") or ""),
           "source": str(rec.get("source") or ""),
           "span_ft": (float(rec["span_ft"]) if rec.get("span_ft") else None),
           "spans": int(rec.get("barrels") or 1),
           "length_ft": (round(float(length), 2) if length else None)}
    return out


def report_records(inventory):
    """The bridges of a run's culvert inventory (records in the work CRS), for run_report.json."""
    out = []
    for r in inventory or []:
        b = bridge_record(r)
        if b is not None:
            out.append(b)
    return out


def opening_ft(b):
    """(W, spans, each span) in feet of a bridge record; None without a span or a length."""
    nsp = max(int(b.get("spans") or 1), 1)
    span, length = b.get("span_ft"), b.get("length_ft")
    each = None
    if span and length:
        each = min(float(span), float(length) / nsp)
    elif span:
        each = float(span)
    elif length:
        each = float(length) / nsp
    if not each or not math.isfinite(each) or each <= 0:
        return None
    return nsp * each, nsp, each


def read_files(paths, srs):
    """The bridges of vector point files (NBI / NDDOT fields) in the model CRS (srs, OGR)."""
    from osgeo import ogr, osr
    from . import culvert_guess as cg
    out = []
    for path in paths:
        ds = ogr.Open(path)
        if ds is None:
            raise BridgeError("bridge_inventory: cannot open {}".format(path))
        for li in range(ds.GetLayerCount()):
            lyr = ds.GetLayer(li)
            ls = lyr.GetSpatialRef()
            ct = None
            if ls is not None:
                try:
                    ls.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                except AttributeError:
                    pass
                if not ls.IsSame(srs):
                    ct = osr.CoordinateTransformation(ls, srs)
            for f in lyr:
                g = f.GetGeometryRef()
                if g is None:
                    continue
                g = g.Clone()
                if ct is not None:
                    g.Transform(ct)
                if g.GetGeometryCount() > 0:
                    g = g.GetGeometryRef(0)
                if g.GetPointCount() < 1:
                    continue
                x, y = g.GetX(0), g.GetY(0)
                props = f.items()
                b = bridge_record(cg.inventory_record(props, (x, y)), props)
                if b is not None:
                    b["file"] = os.path.basename(path)
                    out.append(b)
    return out


def inventory(cfg, report, to_model, srs):
    """(bridges in the model CRS, where they came from)."""
    if cfg["paths"]:
        return read_files(cfg["paths"], srs), "bridge_inventory: " + "; ".join(
            os.path.basename(p) for p in cfg["paths"])
    rec = (report or {}).get("inventory_bridges") or []
    if not rec or to_model is None:
        return [], ""
    xy = np.asarray(to_model([(float(r["x"]), float(r["y"])) for r in rec]), float)
    out = []
    for r, q in zip(rec, xy):
        out.append(dict(r, x=float(q[0]), y=float(q[1])))
    return out, "the run's culvert inventory (run_report.json inventory_bridges)"


def is_guess_culvert(s):
    """A guessed culvert: hecras_model.is_guess, or a name starting 'guess' (a sized layer of
    guesses given as STRUCTURES keeps the name but says surveyed)."""
    from .hecras_model import is_guess
    from . import structures as structmod
    if str(getattr(s, "kind", "")) != structmod.KIND_CULVERT:
        return False
    return is_guess(s) or str(getattr(s, "name", "") or "").strip().lower().startswith("guess")


def match(structs, to_model, bridges, units, match_m):
    """{structure index: bridge record + 'width' (model units)} for the guessed culverts within
    match_m metres of an inventory bridge (each bridge to its nearest guess, each guess its
    nearest bridge); bridges within match_m of a run bridge structure are left out, and so is
    the other inventory's record of a matched bridge. Returns (matches, info)."""
    from . import structures as structmod
    from .culvert_guess import CROSSING_MERGE_M
    info = {"bridges": len(bridges or []), "matched": [], "modelled": [], "no_size": []}
    if not bridges or to_model is None:
        return {}, info
    r_u = units.length(float(match_m))
    mids, guesses, run_br = {}, [], []
    for i, s in enumerate(structs):
        ln = np.asarray(s.line, float).reshape(-1, 2)
        if len(ln) < 2:
            continue
        lu = np.asarray(to_model(ln), float).reshape(-1, 2)
        if str(s.kind) == structmod.KIND_BRIDGE:
            run_br.append(lu)
        elif is_guess_culvert(s):
            mids[i] = 0.5 * (lu[0] + lu[-1])
            guesses.append(i)
    from .hecras_breaklines import poly_dist
    cands = []
    for bi, b in enumerate(bridges):
        bx, by = float(b["x"]), float(b["y"])
        if any(float(poly_dist(np.array([bx]), np.array([by]), ln)[0]) <= r_u for ln in run_br):
            info["modelled"].append(b.get("id"))
            continue
        for i in guesses:
            d = float(np.hypot(mids[i][0] - bx, mids[i][1] - by))
            if d <= r_u:
                cands.append((d, i, bi))
    cands.sort()
    used_s, used_b, out = set(), set(), {}
    for d, i, bi in cands:
        if i in used_s or bi in used_b:
            continue
        b = bridges[bi]
        op = opening_ft(b)
        used_b.add(bi)
        if op is None:
            info["no_size"].append(b.get("id"))
            continue
        used_s.add(i)
        used_b.update(j for j, c in enumerate(bridges) if c.get("source") != b.get("source") and
                      math.hypot(float(c["x"]) - float(b["x"]), float(c["y"]) - float(b["y"]))
                      <= units.length(CROSSING_MERGE_M))
        W, nsp, each = op
        d_m = d * float(units.L)                       # model units -> metres
        out[i] = dict(b, width=units.from_ft(W), spans=nsp, each_ft=round(each, 2),
                      dist=round(d_m, 1))
        info["matched"].append({"structure": structs[i].name, "bridge": "{} {}".format(
            b.get("source"), b.get("id")).strip(), "dist_m": round(d_m, 1),
            "width_ft": round(W, 2), "spans": nsp, "each_ft": round(each, 2)})
    return out, info


def cut(st, el, A, B, sc, along_dir, line, ground, width, units, step):
    """The weir (stations st, elevations el along the connection line A-B) with the bridge
    opening cut in (see the module docstring). sc: the crossing's station, along_dir: the unit
    direction across the road (the structure line's), line: the structure line, width: the
    opening (model units). Returns (el, info)."""
    st = np.asarray(st, float)
    el = np.asarray(el, float).copy()
    A, B = np.asarray(A, float), np.asarray(B, float)
    Lc = float(np.hypot(*(B - A))) or 1.0
    t = (B - A) / Lc
    d = np.asarray(along_dir, float)
    d = d / (float(np.hypot(*d)) or 1.0)
    f = units.from_ft
    # the bed under the crossing
    ln = np.asarray(line, float).reshape(-1, 2)
    u = (ln[-1] - ln[0]) / (float(np.hypot(*(ln[-1] - ln[0]))) or 1.0)
    e0, e1 = ln[0] - f(BED_EXT_FT) * u, ln[-1] + f(BED_EXT_FT) * u
    Lb = float(np.hypot(*(e1 - e0)))
    # 3.166.0: on a grid no coarser than BED_STEP_FT, the centre line always on it: with the
    # terrain cell (step) wider than the +-BED_HALF_FT window the old grid held one off-centre
    # sample and never read the channel under the culvert line
    sstep = min(max(float(step), 1e-6), f(BED_STEP_FT))
    ss = np.linspace(0.0, Lb, max(2, int(math.ceil(Lb / sstep)) + 1))
    nh = max(1, int(math.ceil(f(BED_HALF_FT) / sstep)))
    oo = np.linspace(-f(BED_HALF_FT), f(BED_HALF_FT), 2 * nh + 1)
    nrm = np.array([-u[1], u[0]])
    q = e0[None, None, :] + ss[:, None, None] * u + oo[None, :, None] * nrm
    zb = np.asarray(ground(q.reshape(-1, 2)), float)
    bed = float(np.nanmin(zb)) if np.isfinite(zb).any() else float("nan")
    # the ground outside the deck at each station
    P = A[None, :] + st[:, None] * t[None, :]
    offs = np.arange(f(OUT_MIN_FT), f(OUT_MAX_FT) + 1e-9, f(OUT_STEP_FT))
    al = np.array([-f(ALONG_FT), 0.0, f(ALONG_FT)])
    sides = []
    for sg in (1.0, -1.0):
        qq = (P[:, None, None, :] + sg * offs[None, :, None, None] * d[None, None, None, :] +
              al[None, None, :, None] * t[None, None, None, :])
        z = np.asarray(ground(qq.reshape(-1, 2)), float).reshape(len(st), -1)
        with np.errstate(all="ignore"):
            zs = np.where(np.isfinite(z).any(axis=1), np.nanmin(np.where(np.isfinite(z), z,
                                                                          np.inf), axis=1), np.nan)
        sides.append(zs)
    with np.errstate(all="ignore"):
        gout = np.nanmean(np.vstack(sides), axis=0)
    W = float(width)
    near = np.abs(st - float(sc)) <= max(f(SEARCH_MIN_FT), W)
    info = {"width": round(W, 2), "bed": (round(bed, 2) if math.isfinite(bed) else None),
            "points_cut": 0, "max_cut": 0.0}
    if not near.any() or not np.isfinite(gout[near]).any() or not math.isfinite(bed):
        info["why"] = "no ground beside the road at the crossing"
        return el, info
    gn = np.where(np.isfinite(gout[near]), gout[near], np.inf)
    # the lowest ground beside the road; on a level stretch (a flat channel bottom) the station
    # of it nearest the crossing
    lowest = np.flatnonzero(gn <= float(gn.min()) + 0.01)
    sn = st[near][lowest]
    cst = float(sn[int(np.argmin(np.abs(sn - float(sc))))])
    opn = np.abs(st - cst) <= max(0.5 * W, f(MIN_HALF_FT))
    target = np.maximum(bed, np.where(np.isfinite(gout), gout, np.inf))
    new = np.where(opn, np.minimum(el, target), el)
    dz = el - new
    info.update(centre=round(cst, 2), points_cut=int((dz > 0.01).sum()),
                max_cut=round(float(dz.max()) if len(dz) else 0.0, 2),
                floor_min=round(float(new[opn].min()), 2) if opn.any() else None)
    return new, info
