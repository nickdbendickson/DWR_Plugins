"""Quick screen (triage). One chain step, no QGIS.

Copied from ``DamSafety_Screening/algorithms/triage.py`` in DWR_Plugins
``7e7a1cc0d270059fed43919092762d06028b4fb9``.

* Rating guard ``_rated_above_low``, output fields, corridor constants: lines 25-50.
* ``_wanted`` (ONLY_IDS) and ``_road_name``: lines 54-87.
* ``processAlgorithm``: lines 258-927 (envelope, receptors, rating guard,
  downstream corridor, traffic counts, audit sample).
* Field choices and defaults: ``initAlgorithm`` lines 147-256; the chain's
  inputs: ``core/workflow.py`` step "6".
* ``_common.interstate_system`` / ``interstate_shield`` / ``aadt_join``: lines 168-223.

The envelope is ``science/triage.screen`` and the corridor
``science/triage.corridor_axis`` / ``closed_basin``, unchanged. Ratings are
``science/hazard.py`` and ``science/nd_hazard.py``, the plugin's own
``core/hazard.py`` and ``core/nd_hazard.py``. Traffic counts are
``science/road_aadt.Join``, with OGR transforms in place of QGIS ones.

Left in the plugin: the Processing parameters, the sinks and progress. The
optional corridor-lines layer (OUT_CORR, off by default in the tool) is not
written. Every QGIS feature request with a filter rectangle is a box test on
the layer read into memory (``gis.features_in_albers_box``). Corridor terrain
for a closed basin is the cached clip unless the dam dict gives ``local_dem``
(as workflow.py) or sets ``corr_terrain = "3dep"``; this step never
downloads unless asked. ``reach`` is not used: the corridor distance stays
the tool's 49,212.6 ft (15 km) unless ``corr_d_ft`` is set.
"""
import dataclasses
import os
import random

import numpy as np

from damsuite_core.screening.more_layers import pick
from damsuite_core.screening.science import errors as er
from damsuite_core.screening.science import gridutil as gu
from damsuite_core.screening.science import hazard as hz
from damsuite_core.screening.science import nd_counties as ndc
from damsuite_core.screening.science import road_aadt as RA
from damsuite_core.screening.science import triage as tg
from damsuite_core.screening.science.inventory import DWR_ALIASES, NID_ALIASES
from damsuite_core.screening import runner as rn
from damsuite_core.screening.steps import common as cm
from damsuite_core.screening.steps import gis
from damsuite_core.screening.steps import io

AF_M3 = 1233.4818375
FT_M = 0.3048
NEW = [("tri_result", "string"), ("tri_reason", "string"),
       ("tri_reach_m", "real"), ("tri_hits", "int"),
       ("tri_audit", "string"), ("tri_tif", "string"),
       ("tri_corr", "string"), ("tri_corr_m", "real"), ("tri_corr_hit", "string"),
       ("tri_aadt", "string")]
CORR_TERRAIN = ["Cached clips only (tool 2)", "USGS 3DEP service", "Local DEM folder"]
CORR_TERRAIN_SRC = ("cache", "3dep", "local")
CORR_ON = {"p": "the flow path", "n": "a stream line", "w": "a waterbody shore"}
BASIN_HALF_M = 3000.0
BASIN_MIN_CELL_M = 10.0
OWN_DAM_M = 150.0
MI_M = 1609.344
DEFAULTS = dict(n=0.04, margin_ft=0.5, mfrac=0.3, vf=2.0, big_af=1000.0, audit_pct=5.0, seed=1,
                corridor=True, corr_d_ft=49212.6, corr_w_ft=1640.42, aadt_join=True)
_ISYS_FIELDS = ("func_sys", "f_system", "route_signing", "routesigning", "shield", "shield_lbl")


def _rated_above_low(text):
    """triage.py lines 27-35."""
    t = str(text or "").strip().lower()
    c = hz.nh.class_from_text(t)
    if c is not None:
        return c != hz.nh.LOW
    return any(w in t for w in ("high", "significant", "medium", "intermediate"))


def _wanted(f, names, only, dam_id=None):
    """triage.py lines 54-68."""
    if not only:
        return True
    did = dam_id if dam_id is not None else (cm.fval(f, names, "dam_id") or f.id())
    ids = [did, cm.fval(f, names, "nid_id")]
    sid = str(did).strip()
    if sid.upper().startswith("DWR-"):
        ids.append(sid[4:])
    return any(str(i).strip().upper() in only for i in ids if i not in (None, ""))


def _road_name(r):
    """triage.py lines 70-87."""
    try:
        low = {n.lower(): n for n in r.fields().names()}
    except Exception:
        return ""
    got = ""
    for n in ("name", "fullname", "full_name", "road_name", "rte_name", "route_name"):
        v = r[low[n]] if n in low else None
        if v is not None and str(v) not in ("", "NULL"):
            got = str(v)
            break
    sh = r[low["shield"]] if "shield" in low else None
    if sh is not None and str(sh).strip().upper() in ("USHY", "STHY"):
        got = (got + " " + str(sh).strip()).strip()
    return got


def _isys_values(feat):
    low = {str(n).lower(): n for n in feat.fields().names()}
    return {k: feat[low[k]] for k in _ISYS_FIELDS if k in low}


def interstate_system(feat):
    """_common.interstate_system lines 176-184."""
    try:
        return RA.interstate_system(_isys_values(feat))
    except Exception:
        return False


def interstate_shield(feat):
    """_common.interstate_shield lines 187-193."""
    try:
        return RA.interstate_shield(_isys_values(feat))
    except Exception:
        return False


def aadt_join(paths):
    """_common.aadt_join lines 196-223, with OGR transforms."""
    from osgeo import osr
    alb = io.epsg_srs(io.ALBERS)
    cache = {}

    def crs(srs):
        out = osr.SpatialReference()
        if out.ImportFromEPSG(int(srs)) != 0:
            raise ValueError("unknown CRS (srs_id {})".format(srs))
        out.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        return out

    def to_work(srs):
        if int(srs) == 5070:
            return None
        t = osr.CoordinateTransformation(crs(srs), alb)

        def fn(x, y):
            p = t.TransformPoint(float(x), float(y))
            return p[0], p[1]
        return fn

    def to_layer_box(srs, box):
        if int(srs) == 5070:
            return box
        if srs not in cache:
            cache[srs] = osr.CoordinateTransformation(alb, crs(srs))
        return io.transform_box(cache[srs], *box)
    return RA.Join(paths, to_work, to_layer_box)


class _NoFlood(Exception):
    """A pond marked no_flood = YES by tool 16."""


def _stem(layer):
    if layer is None:
        return "layer"
    return os.path.splitext(os.path.basename(str(layer.uri).split("|", 1)[0]))[0] or str(layer.layer_name)


def _opt(dam, key, default):
    value = dam.get(key)
    return default if value is None or value == "" else value


def run(dam, work, reach):
    """Write 6_triage.gpkg and 6_triage_envelopes/<id>_triage_depth.tif."""
    from damsuite_core.screening.chain import ChainError

    del reach
    dam = dam or {}
    log = cm.Log()
    dams_uri = dam.get("dams") or io.output_file(work, "5", "OUT")
    if not dams_uri:
        raise ChainError("no dams layer for triage (step 5 output)")
    bpts_uri = dam.get("breach_points") or io.output_file(work, "4", "OUTP")
    if not bpts_uri:
        raise ChainError("no breach points for triage (step 4 output)")
    dams = io.read_layer(dams_uri)
    bpts = io.read_layer(bpts_uri)
    demdir = dam.get("demdir") or io.output_path(work, "2", "OUT")
    bld = gis.open_optional(dam, work, "structures", ("structures.gpkg",), "structures")
    life = gis.open_optional(dam, work, "lifelines", ("lifelines.gpkg",), "lifelines")
    roads = gis.open_optional(dam, work, "roads", ("roads.gpkg",), "roads")
    rail = gis.open_optional(dam, work, "rail", ("rail.gpkg",), "rail")
    streams = gis.open_optional(dam, work, "streams", ("streams.gpkg",), "streams")
    damlines = gis.open_optional(dam, work, "dam_lines", ("dam_lines.gpkg",), "dam_lines")
    keep = gis.open_optional(dam, work, "finder_dams", (), None)
    wbs = gis.open_optional(dam, work, "waterbodies", ("waterbodies.gpkg",), "waterbodies")
    cdams = io.read_layer(dam["dwr"]) if dam.get("dwr") else None
    occ = dam.get("occ_field") or "OCC_CLS"
    prim = dam.get("prim_field") or "PRIM_OCC"
    uninhabited = hz.words(dam.get("uninhabited") or "") or hz.UNINHABITED
    f_sole = dam.get("road_sole_field") or "sole_access"
    f_aadt = dam.get("road_aadt_field") or "aadt"
    f_rcls = dam.get("road_class_field") or "road_class"
    n = float(_opt(dam, "triage_n", DEFAULTS["n"]))
    if "margin_m" in dam and "margin_ft" not in dam and dam.get("margin_m") not in (None, ""):
        margin = float(dam["margin_m"])
    else:
        margin = float(_opt(dam, "margin_ft", DEFAULTS["margin_ft"])) * FT_M
    log.pushInfo("Stage safety margin at least {:.2f} ft ({:.3f} m)".format(margin / FT_M, margin))
    mfrac = float(_opt(dam, "margin_frac", DEFAULTS["mfrac"]))
    vf = float(_opt(dam, "volume_factor", DEFAULTS["vf"]))
    big = float(_opt(dam, "big_af", DEFAULTS["big_af"]))
    audit = float(_opt(dam, "audit_pct", DEFAULTS["audit_pct"])) / 100.0
    rnd = random.Random(int(_opt(dam, "seed", DEFAULTS["seed"])))
    outdir = dam.get("triage_dir") or io.output_path(work, "6", "OUTDIR")
    os.makedirs(outdir, exist_ok=True)
    loader = gis.TerrainLoader(demdir, "cache")
    corr_on = bool(_opt(dam, "corridor", DEFAULTS["corridor"]))
    corr_d = float(_opt(dam, "corr_d_ft", DEFAULTS["corr_d_ft"])) * FT_M
    corr_w = float(_opt(dam, "corr_w_ft", DEFAULTS["corr_w_ft"])) * FT_M
    st8 = hz.nh.Settings(unknown_aadt=dam.get("unknown_aadt") or hz.nh.MEDIUM,
                         unknown_trains=dam.get("unknown_trains") or hz.nh.MEDIUM)
    corr_src = str(dam.get("corr_terrain") or ("local" if dam.get("local_dem") else "cache")).lower()
    if corr_src not in CORR_TERRAIN_SRC:
        raise ChainError("corr_terrain must be one of {}".format(", ".join(CORR_TERRAIN_SRC)))
    corr_local = dam.get("local_dem") or None

    bnames = bld.fields().names() if bld else []
    # workflow.py fields("structures", ...): the package names the fields occ_cls / prim_occ
    occ = occ if occ in bnames else ("occ_cls" if "occ_cls" in bnames and not dam.get("occ_field") else None)
    prim = prim if prim in bnames else ("prim_occ" if "prim_occ" in bnames and not dam.get("prim_field") else None)
    f_hab = "habitable" if "habitable" in bnames else None
    rnames = roads.fields().names() if roads else []
    f_aadt = f_aadt if f_aadt in rnames else None
    f_rcls = f_rcls if f_rcls in rnames else None
    f_sole = f_sole if f_sole in rnames else None

    b2a = gis.to_albers(bpts)
    bmap = {}
    for b in bpts.features:
        g = b.geometry()
        g.transform(b2a)
        p = gis.rep_point(g)
        if p is not None and b["flow_az"] not in (None, ""):
            bmap[str(b["dam_id"])] = (p, float(b["flow_az"]))
    names = dams.fields().names()
    only = {x.strip().upper() for x in str(dam.get("only_ids") or "").split(",") if x.strip()}
    d2a = gis.to_albers(dams)
    dam_pts = []
    for f in dams.features:
        if not _wanted(f, names, only):
            continue
        g = f.geometry()
        if g is not None and not g.isEmpty():
            g.transform(d2a)
            p = gis.rep_point(g)
            if p is not None:
                dam_pts.append((str(cm.fval(f, names, "dam_id") or f.id()), p))

    def get(f, k, c=None):
        return cm.fval(f, names, k, c)

    out_defs = list(dams.field_defs) + [(nm, kind) for nm, kind in NEW if nm not in names]
    stats = {"clear": 0, "needs 2D": 0, "audit": 0}

    def habitable(feat, occ_f=occ, prim_f=prim, hab_f=f_hab):
        return hz.is_habitable(feat[occ_f] if occ_f else None, feat[prim_f] if prim_f else None,
                               flag=feat[hab_f] if hab_f else None, uninhabited=uninhabited)

    def _names(src):
        try:
            return list(src.fields().names())
        except Exception:
            return []

    def _open(text, label):
        layers, bad = gis.open_more(text)
        for lyr in layers:
            log.pushInfo("Extra {}: {}".format(label, lyr.uri))
        for uri in bad:
            log.reportError("Could not open extra {} file: {}".format(label, uri))
        return layers

    def S(k):
        return str(dam.get(k) or "")

    def _cols(src, *cands):
        return pick(_names(src), *cands)

    bld_extra = []
    for lyr in _open(S("structures_more"), "structures"):
        bld_extra.append((lyr, _cols(lyr, occ or "", "OCC_CLS", "occtype", "occ_cls"),
                          _cols(lyr, prim or "", "PRIM_OCC", "prim_occ"),
                          next((nm for nm in _names(lyr) if str(nm).lower() == "habitable"), None)))
    life_extra = _open(S("lifelines_more"), "lifelines")
    road_extra = []
    for lyr in _open(S("roads_more"), "roads"):
        nms = _names(lyr)
        road_extra.append((lyr, nms,
                           _cols(lyr, f_aadt or "", "aadt", "AADT"),
                           _cols(lyr, f_rcls or "", "road_class", "RoadClass",
                                 "FUNCTIONAL_CLASS", "functional_class"),
                           _cols(lyr, f_sole or "", "sole_access")))

    join = None
    if bool(_opt(dam, "aadt_join", DEFAULTS["aadt_join"])) and (roads is not None or road_extra):
        roads_path = str(roads.uri).split("|", 1)[0] if roads is not None else ""
        apaths = RA.sources(S("aadt_layers"), roads_path if os.path.isfile(roads_path) else "", S("roads_more"))
        if apaths:
            join = aadt_join(apaths)
            log.pushInfo("Traffic counts for roads without AADT: {}".format(
                ", ".join(os.path.basename(p) for p in apaths)))
    rested, said = [], set()

    def match(parts, is_wet, name="", at=None):
        m = join.match(parts, is_wet=is_wet, name=name, at=at) if join and parts else None
        for e in (join.errors if join else ()):
            if e not in said:
                said.add(e)
                log.reportError("Traffic counts: {} was not read (left out)".format(e))
        return m

    def _with_count(rd, m):
        return dataclasses.replace(rd, aadt=hz.nh.aadt_value(m["aadt"]))

    def points_of(kind, parts):
        if kind == "point":
            return parts
        if kind == "polygon":
            return [(sum(x for x, _ in r) / len(r), sum(y for _, y in r) / len(r)) for r in parts] + \
                [p for r in parts for p in r]
        return [p for ln in parts for p in ln]

    # ---------------- downstream corridor (lines 407-724)
    cdn = _names(cdams)
    cd_hz = tuple(dict.fromkeys(nm for nm in (S("corr_dams_cls"),) + DWR_ALIASES["HZ"] + NID_ALIASES["HZ"] +
                                ("haz_existing",) if nm))
    cd_cls = pick(cdn, *cd_hz)
    cd_id = pick(cdn, S("corr_dams_id"), *(DWR_ALIASES["ID"] + NID_ALIASES["ID"]))
    corr_missing = None
    if corr_on and (streams is None or wbs is None):
        corr_missing = ("downstream corridor check needs the stream lines (STREAMS) and the waterbodies "
                        "(WATERBODIES)")
    elif corr_on and bld is None and not bld_extra:
        corr_missing = "downstream corridor check needs a structures layer (BLD or BLD_MORE)"
    elif corr_on and cdams is not None and cd_cls is None:
        corr_missing = ("downstream corridor check cannot read the hazard class of the all-dams layer "
                        "(CORR_DAMS has none of the fields {})".format(", ".join(cd_hz)))
    if corr_missing:
        log.pushWarning("The {}: every dam the envelope would clear is sent to 2D.".format(corr_missing))

    def _text(feat, *flds):
        for k in flds:
            v = feat[k] if k else None
            if v is not None and str(v).strip() not in ("", "NULL"):
                return str(v).strip()
        return ""

    def _sid(v):
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        s = "" if v is None else str(v).strip()
        return "" if s == "NULL" else s

    cur = {"id": None, "own": []}

    def _not_self(sid, ta, feat):
        if sid and (sid == cur["id"] or "DWR-" + sid == cur["id"]):
            return False
        g = feat.geometry()
        if g is None or g.isEmpty():
            return False
        g.transform(ta)
        p = gis.rep_point(g)
        return p is not None and all(np.hypot(p[0] - q[0], p[1] - q[1]) > OWN_DAM_M for q in cur["own"])

    def _high(rd, r, ctext, src=""):
        if not (hz.nh.road_class(rd, st8)[0] == hz.nh.HIGH or (rd.us_state and rd.aadt is None)):
            return False, ""
        why = ("interstate" if rd.interstate else "AADT {:,.0f}{}".format(rd.aadt, src) if rd.aadt is not None
               else "US/State highway, AADT unknown" if rd.us_state else "AADT unknown, assumed High")
        return True, "{} ({})".format(_road_name(r) or ctext or "road", why)

    def _road_high(r, nms, faadt, frcls, fsole):
        ctext = str(r[frcls]) if frcls and r[frcls] else ""
        rd = hz.nd_road("r", 1.0, cm.fval(r, nms, faadt, float), ctext,
                        sole_access=hz.nh.yes_no(r[fsole]) is True if fsole else False, name=_road_name(r),
                        interstate_system=interstate_system(r))
        if join and rd.aadt is None and not rd.interstate:
            return None, (lambda feat, ta, near: _road_high_joined(feat, ta, near, rd, ctext))
        return _high(rd, r, ctext)

    def _road_high_joined(r, ta, near, rd, ctext):
        kind, parts = gis.albers_parts(r, ta)
        m = match(parts, near, _road_name(r)) if kind == "line" else None
        if not m:
            return _high(rd, r, ctext)
        ok, label = _high(_with_count(rd, m), r, ctext, " from " + RA.source_label(m["source"]))
        if not ok and _high(rd, r, ctext)[0]:
            if interstate_shield(r):
                return _high(rd, r, ctext)
            rested.append((_road_name(r) or ctext, r.id(), "{} in the corridor (not High-capable; without it: "
                                                           "{})".format(m["text"], _high(rd, r, ctext)[1])))
        return ok, label

    rlnames = _names(rail)
    pax_f = pick(rlnames, S("rail_pax_field"), "PASSNGR", "passenger")
    trn_f = pick(rlnames, S("rail_trains_field"), "trains_day", "trains_per_day", "TRAINS")
    paxcodes = hz.words(S("paxcodes")) or hz.PAX_CODES

    def _rail_high(r):
        rr = hz.nd_rail("r", 1.0, cm.fval(r, rlnames, trn_f, float),
                        hz.rail_passenger(r[pax_f], paxcodes) if pax_f else False)
        if hz.nh.rail_class(rr, st8)[0] != hz.nh.HIGH:
            return False, ""
        if rr.passenger:
            return True, "passenger railroad"
        if rr.trains_per_day is not None:
            return True, "railroad, {:g} trains a day".format(rr.trains_per_day)
        return True, "railroad, trains a day unknown (assumed High)"

    c_occ, c_prim, c_hab = pick(bnames, occ or ""), pick(bnames, prim or ""), pick(bnames, "habitable")
    c_aadt, c_rcls, c_sole = (pick(rnames, k or "") for k in (
        dam.get("road_aadt_field") or "aadt", dam.get("road_class_field") or "road_class",
        dam.get("road_sole_field") or "sole_access"))
    rsrc = []
    if bld is not None:
        occ_lab = pick(bnames, "occtype", "OCC_CLS", "occ_cls")
        rsrc.append((bld, lambda b: (habitable(b, c_occ, c_prim, c_hab),
                                     "structure " + (_text(b, c_occ, c_prim, occ_lab) or _stem(bld)))))
    for lyr, occ_f, prim_f, hab_f in bld_extra:
        rsrc.append((lyr, lambda b, o=occ_f, p=prim_f, h=hab_f, ly=lyr:
                     (habitable(b, o, p, h), "structure " + (_text(b, o, p) or _stem(ly)))))
    for lyr in ([life] if life is not None else []) + life_extra:
        rsrc.append((lyr, lambda b, ly=lyr: (True, "lifeline facility ({})".format(_stem(ly)))))
    if roads is not None:
        rsrc.append((roads, lambda r: _road_high(r, rnames, c_aadt, c_rcls, c_sole)))
    for lyr, nms, faadt, frcls, fsole in road_extra:
        rsrc.append((lyr, lambda r, a=(nms, faadt, frcls, fsole): _road_high(r, *a)))
    if rail is not None:
        rsrc.append((rail, _rail_high))
    rsrc.append((dams, lambda d: (hz.nh.class_from_text(get(d, "haz_existing")) == hz.nh.HIGH and
                                  _not_self(_sid(get(d, "dam_id")), d2a, d),
                                  "dam {} (High)".format(_sid(get(d, "dam_id")) or d.id()))))
    if cdams is not None and cd_cls is not None:
        c2a = gis.to_albers(cdams)
        rsrc.append((cdams, lambda d: (hz.nh.class_from_text(d[cd_cls]) == hz.nh.HIGH and
                                       _not_self(_sid(d[cd_id]) if cd_id else "", c2a, d),
                                       "dam {} (High)".format((_sid(d[cd_id]) if cd_id else "") or d.id()))))
    rsrc = [(s, gis.to_albers(s), gis.from_albers(s), fn) for s, fn in rsrc]

    def test_points(feat, ta):
        g = feat.geometry()
        if g is None or g.isEmpty():
            return None
        if g.kind() == "line":
            pts = gis.densified_vertices(feat, ta, 10.0)
        else:
            g.transform(ta)
            kind, parts = gis.geom_parts(g)
            pts = points_of(kind, parts) if kind else []
        return np.asarray(pts, float).reshape(-1, 2) if pts else None

    snames = _names(streams)
    fd_f = pick(snames, "flowdirection", "flowdir")
    s2a = gis.to_albers(streams) if streams is not None else None

    def stream_lines(xy, radius):
        lines, both = [], []
        for s in gis.features_in_albers_box(streams, (xy[0] - radius, xy[1] - radius, xy[0] + radius,
                                                      xy[1] + radius)):
            kind, parts = gis.albers_parts(s, s2a)
            if kind != "line":
                continue
            try:
                bw = fd_f is not None and int(float(s[fd_f])) == 0
            except (TypeError, ValueError):
                bw = False
            lines += [np.asarray(p, float) for p in parts]
            both += [bw] * len(parts)
        return lines, both

    w2a, a2w = (gis.to_albers(wbs), gis.from_albers(wbs)) if wbs is not None else (None, None)

    def wb_rings():
        cache = {}

        def getr(bbox):
            out = []
            for w in gis.features_in_albers_box(wbs, tuple(bbox), a2w):
                if w.id() not in cache:
                    kind, parts = gis.albers_parts(w, w2a)
                    cache[w.id()] = [np.asarray(list(r) + ([r[0]] if tuple(r[0]) != tuple(r[-1]) else []), float)
                                     for r in parts] if kind == "polygon" else []
                out += [((w.id(), k), r) for k, r in enumerate(cache[w.id()])]
            return out
        return getr

    terr = {"loader": None, "fails": 0, "off": False}

    def basin_at(dam_id, xy, cell, need_m3):
        if terr["off"]:
            return None
        try:
            if terr["loader"] is None:
                terr["loader"] = gis.TerrainLoader(demdir, corr_src, corr_local, tmpdir=outdir)
            st = [x for _, arrs in gis.lines_near(streams, xy, BASIN_HALF_M) for x in arrs] if streams else []
            pr = [x for _, arrs in gis.lines_near(damlines, xy, BASIN_HALF_M) for x in arrs] if damlines else []
            pr += gis.protect_near(keep, xy, BASIN_HALF_M)
            win, wgt = terr["loader"].load(dam_id, xy, BASIN_HALF_M, cell, streams=st, protect_lines=pr,
                                           log=log.pushInfo)
        except Exception as e:
            terr["fails"] += 1
            log.pushInfo("Corridor terrain for dam {}: {}".format(dam_id, er.plain(e, dam_id, "6")))
            if corr_src != "cache" and terr["fails"] >= 3:
                terr["off"] = True
                log.reportError("Corridor: the {} terrain failed 3 times in a row; none is fetched for "
                                "the rest of this run (open stream ends stay unproven: needs 2D)"
                                .format(CORR_TERRAIN[CORR_TERRAIN_SRC.index(corr_src)]))
            return None
        terr["fails"] = 0
        rc = gu.xy_to_rc(wgt, xy[0], xy[1])
        if not gu.inside(win.shape, *rc):
            return None
        return tg.closed_basin(win, rc, need_m3, abs(wgt[1]))

    corr_stats = {}
    outline = []

    def _corridor(dam_id, f, bxy, env, gt, rel, why):
        pxy = np.array([gu.rc_to_xy(gt, r, c) for r, c in env["path"]], float).reshape(-1, 2)
        toe = pxy[0] if len(pxy) else np.asarray(bxy, float)
        g = f.geometry()
        g.transform(d2a)
        cur["id"], cur["own"] = dam_id, [p for p in (gis.rep_point(g), bxy) if p is not None]
        net = tg.StreamNet(*stream_lines(toe, corr_d + tg.CORRIDOR_DEFAULTS["beyond_m"]))
        cor = tg.corridor_axis(pxy, env["trace_end"], net, waterbodies=wb_rings(), d_max=corr_d)
        axis, line_m, src = cor["axis"], cor["line_m"], cor["src"]
        O = tg.CORRIDOR_DEFAULTS
        if not outline:
            outline.append(ndc.state_outline_5070())
        if len(axis) and tg.state_margin(toe[None, :], outline[0])[0] > -O["outside_skip_m"] and \
                tg.state_margin(np.vstack([axis[::10], axis[-1:]]), outline[0]).min() < O["state_m"]:
            cor["flags"].append("the corridor comes within {:.0f} m of the state line (no receptor data "
                                "beyond)".format(O["state_m"]))
        hit = None
        if len(axis):
            idx = tg.PointIndex(axis, max(corr_w, 100.0))
            seen = set()

            def near(x, y):
                return bool(np.isfinite(idx.nearest(np.array([[x, y]]), corr_w + 5.0)[0][0]))
            for b0 in np.arange(0.0, float(line_m.max()) + 1000.0, 1000.0):
                m = (line_m >= b0) & (line_m < b0 + 1000.0)
                if not m.any():
                    continue
                lo, hi = axis[m].min(0) - corr_w - 20.0, axis[m].max(0) + corr_w + 20.0
                rect = (lo[0], lo[1], hi[0], hi[1])
                for k, (s, ta, fa, classify) in enumerate(rsrc):
                    for feat in gis.features_in_albers_box(s, rect, fa):
                        if (k, feat.id()) in seen:
                            continue
                        seen.add((k, feat.id()))
                        ok, label = classify(feat)
                        if not ok and not callable(label):
                            continue
                        pts = test_points(feat, ta)
                        if pts is None:
                            continue
                        d, j = idx.nearest(pts, corr_w + 5.0)
                        if not np.isfinite(d).any():
                            continue
                        if callable(label):
                            ok, label = label(feat, ta, near)
                            if not ok:
                                continue
                        q = int(np.argmin(d))
                        jj = int(j[q])
                        if hit is None or line_m[jj] < hit[3]:
                            hit = (label, float(d[q]), str(src[jj]), float(line_m[jj]))
                if hit is not None:
                    break
        if hit is not None:
            txt = "{} {:.0f} m from {}, {:.1f} km from the dam".format(hit[0], hit[1], CORR_ON.get(hit[2], "it"),
                                                                       hit[3] / 1000.0)
            return "needs 2D", "downstream corridor: {}; envelope alone: {}".format(txt, why), "hit", txt, cor
        if cor["flags"]:
            txt = cor["flags"][0]
            return ("needs 2D", "downstream corridor incomplete: {}; envelope alone: {}".format(txt, why),
                    "incomplete", txt, cor)
        for e_xy, e_r, kind in cor["open_ends"]:
            b = basin_at(dam_id, e_xy, max(abs(gt[1]), BASIN_MIN_CELL_M), vf * rel)
            if b is None or not b["holds"]:
                txt = "the {} ends {:.1f} km from the dam with no outlet ({})".format(
                    "flow path" if kind == "path" else "stream network", e_r / 1000.0,
                    b["why"] if b else "no terrain there")
                return ("needs 2D", "downstream corridor incomplete: {}; envelope alone: {}".format(txt, why),
                        "incomplete", txt, cor)
        return ("clear", "{} and nothing High-capable within {:,.0f} ft of the flow path, streams and waterbody "
                         "shores to {:.1f} mi ({:.1f} km) from the dam".format(why, corr_w / FT_M, corr_d / MI_M,
                                                                              corr_d / 1000.0),
                "none", None, cor)

    def corridor_check(dam_id, f, bxy, env, gt, rel, why):
        try:
            result, reason, tc, txt, cor = _corridor(dam_id, f, bxy, env, gt, rel, why)
        except Exception as e:
            msg = er.plain(e, dam_id, "6")
            return ("needs 2D", "downstream corridor check failed ({}); envelope alone: {}".format(msg, why),
                    "failed", None, msg)
        return result, reason, tc, cor["stats"].get("reach_m"), txt

    rows = []
    results = {}
    for f in dams.features:
        dam_id = str(get(f, "dam_id") or f.id())
        if not _wanted(f, names, only, dam_id):
            continue
        result, reason, reach_m, hits, tif = "needs 2D", "", None, 0, None
        del rested[:]
        tri_corr, corr_m, corr_hit = ("not run" if corr_on else "off"), None, None
        nf, nf_why = cm.no_flood(f, names)
        ex, ex_why = cm.excluded(f, names)
        flag_e, flag_why = cm.flagged(f, names)
        try:
            if flag_e:
                raise _NoFlood(flag_why)
            if ex:
                raise _NoFlood(ex_why)
            if nf:
                raise _NoFlood(nf_why)
            vw = get(f, "td_vw_m3", float)
            qp = get(f, "td_qp_m3s", float)
            rel = get(f, "td_rel_m3", float) or vw
            if dam_id not in bmap or vw is None or qp is None:
                raise LookupError("no breach point or hydrograph")
            bxy, az = bmap[dam_id]
            if big > 0 and vw / AF_M3 > big:
                reason = "storage {:,.0f} ac-ft above the triage limit".format(vw / AF_M3)
            else:
                st = [x for _, arrs in gis.lines_near(streams, bxy, 3000) for x in arrs] if streams else []
                pr = [x for _, arrs in gis.lines_near(damlines, bxy, 3000) for x in arrs] if damlines else []
                pr += gis.protect_near(keep, bxy, 3000)
                dem, gt = gis.load_cached_clip(loader, dam_id, st, pr)
                half = 0.5 * min(dem.shape) * abs(gt[1])
                inj = rn.injection_cells(gt, dem.shape, bxy, az, get(f, "td_bb_m", float) or 10.0,
                                         get(f, "td_hb_m", float) or 5.0, abs(gt[1]))
                if not inj:
                    raise ValueError("breach toe outside the terrain clip")
                r0 = int(np.mean([c[0] for c in inj]))
                c0 = int(np.mean([c[1] for c in inj]))
                env = tg.screen(dem, gt, (r0, c0), qp, rel, n=n, margin_m=margin, margin_frac=mfrac,
                                volume_factor=vf, half_width_m=min(1500.0, half))
                reach_m = env["reach_m"]
                tif = os.path.join(outdir, "{}_triage_depth.tif".format(dam_id))
                gis.write_tif(tif, env["depth"], gt)
                mask = env["mask"]
                ext = (gt[0], gt[3] + dem.shape[0] * gt[5], gt[0] + dem.shape[1] * gt[1], gt[3])

                def inside(x, y, mask=mask, gt=gt):
                    r, c = gu.xy_to_rc(gt, x, y)
                    return gu.inside(mask.shape, r, c) and mask[r, c]

                def receptor_hit(feat, ct, env=env, gt=gt):
                    kind_geom, parts = gis.albers_parts(feat, ct)
                    if any(inside(x, y) for x, y in points_of(kind_geom, parts)):
                        return True
                    if kind_geom == "polygon":
                        return any((hz.nh.sample_footprint(env["depth"], None, gt[0], gt[3],
                                                           abs(gt[1]), ring)[0] or 0) > 0
                                   for ring in parts)
                    return False
                found = []
                for src, kind in ((bld, "structure"), (life, "lifeline")):
                    if src is None:
                        continue
                    ta, fa = gis.to_albers(src), gis.from_albers(src)
                    for b in gis.features_in_albers_box(src, ext, fa):
                        if kind == "structure" and not habitable(b):
                            continue
                        if receptor_hit(b, ta):
                            found.append(kind)
                for lyr, occ_f, prim_f, hab_f in bld_extra:
                    ta, fa = gis.to_albers(lyr), gis.from_albers(lyr)
                    for b in gis.features_in_albers_box(lyr, ext, fa):
                        if not habitable(b, occ_f, prim_f, hab_f):
                            continue
                        if receptor_hit(b, ta):
                            found.append("structure")
                for lyr in life_extra:
                    ta, fa = gis.to_albers(lyr), gis.from_albers(lyr)
                    for b in gis.features_in_albers_box(lyr, ext, fa):
                        if receptor_hit(b, ta):
                            found.append("lifeline")
                for oid, (x, y) in dam_pts:
                    if oid != dam_id and inside(x, y):
                        found.append("dam")

                def env_road(r, ta, nms, faadt, frcls, fsole, gt=gt):
                    rd = hz.nd_road("r", 1.0, cm.fval(r, nms, faadt, float),
                                    str(r[frcls]) if frcls and r[frcls] else "",
                                    sole_access=hz.nh.yes_no(r[fsole]) is True if fsole else False,
                                    name=_road_name(r), interstate_system=interstate_system(r))
                    st_env = hz.nh.Settings(unknown_aadt=hz.nh.MEDIUM)
                    lvl = hz.nh.road_class(rd, st_env)[0]
                    if lvl == "Low":
                        return False
                    parts = None
                    if join and rd.aadt is None and not rd.interstate and not interstate_shield(r):
                        gl = r.geometry()
                        gl.transform(ta)
                        parts = gis.geom_parts(gl)[1]
                    at = next(((x, y) for x, y in gis.densified_vertices(r, ta, abs(gt[1])) if inside(x, y)), None)
                    if at is None:
                        return False
                    m = match(parts, inside, _road_name(r), at) if parts else None
                    if m and hz.nh.road_class(_with_count(rd, m), hz.nh.Settings())[0] == "Low":
                        rested.append((_road_name(r), r.id(), "{} (Low instead of {})".format(m["text"], lvl)))
                        return False
                    return True

                for src, kind in ((roads, "road"), (rail, "railroad")):
                    if src is None:
                        continue
                    ta, fa = gis.to_albers(src), gis.from_albers(src)
                    for r in gis.features_in_albers_box(src, ext, fa):
                        if kind == "road":
                            if env_road(r, ta, rnames, f_aadt, f_rcls, f_sole):
                                found.append(kind)
                            continue
                        if any(inside(x, y) for x, y in gis.densified_vertices(r, ta, abs(gt[1]))):
                            found.append(kind)
                for lyr, nms, faadt, frcls, fsole in road_extra:
                    ta, fa = gis.to_albers(lyr), gis.from_albers(lyr)
                    for r in gis.features_in_albers_box(lyr, ext, fa):
                        if env_road(r, ta, nms, faadt, frcls, fsole):
                            found.append("road")
                hits = len(found)
                if env.get("untraced"):
                    reason = ("no flow path could be traced from the breach toe ({}); "
                              "check the dam point, breach direction and terrain clip".format(env["end"]))
                elif hits:
                    reason = ", ".join("{} {}(s)".format(found.count(k), k) for k in (
                        "structure", "road", "railroad", "lifeline", "dam") if found.count(k)) + " inside the envelope"
                elif env["edge"]:
                    reason = "envelope reaches the terrain edge"
                else:
                    result, reason = "clear", "nothing inside the envelope ({} limit, {:,.0f} m)".format(
                        env["end"], reach_m)
                rated = str(get(f, "haz_existing") or "").strip()
                if result == "clear" and _rated_above_low(rated):
                    result = "needs 2D"
                    reason = ("DWR rates it {}; triage never clears a dam rated above Low "
                              "(envelope alone: {})".format(rated, reason))
                if result == "clear" and corr_on:
                    if corr_missing:
                        result, tri_corr, corr_hit = "needs 2D", "incomplete", corr_missing
                        reason = "{}; envelope alone: {}".format(corr_missing, reason)
                    else:
                        result, reason, tri_corr, corr_m, corr_hit = corridor_check(
                            dam_id, f, bxy, env, gt, rel, reason)
        except _NoFlood as e:
            result, reason = "clear", "no breach flood: {}".format(e)
        except Exception as e:
            reason = "not screened: " + er.plain(e, dam_id, "6")
        tri_aadt = None
        if result == "clear" and rested and not (nf or ex or flag_e):
            tri_aadt = RA.review_text("Triage", "clear", "it needs 2D", rested)
            reason += "; rests on matched traffic counts for {} road(s) (tri_aadt)".format(RA.grouped(rested)[1])
            stats["aadt"] = stats.get("aadt", 0) + 1
        aud = "no"
        if result == "clear" and not nf and not flag_e and rnd.random() < audit:
            aud = "yes"
            stats["audit"] += 1
        stats[result] += 1
        corr_stats[tri_corr] = corr_stats.get(tri_corr, 0) + 1
        attrs = {nm: f[nm] for nm in names}
        for k, v in (("tri_result", result), ("tri_reason", reason), ("tri_reach_m", reach_m),
                     ("tri_hits", hits), ("tri_audit", aud), ("tri_tif", tif), ("tri_corr", tri_corr),
                     ("tri_corr_m", corr_m), ("tri_corr_hit", corr_hit[:254] if corr_hit else None),
                     ("tri_aadt", tri_aadt)):
            attrs[k] = v
        rows.append((f.geometry(), attrs))
        results[dam_id] = {"result": result, "reason": reason, "reach_m": reach_m, "hits": hits,
                           "audit": aud, "corr": tri_corr}
    log.pushInfo("triage: {} cleared ({} of them audited in 2D), {} need the 2D model".format(
        stats["clear"], stats["audit"], stats["needs 2D"]))
    if join:
        log.pushInfo("traffic counts: {}; {} file read(s) by area; clears that rest on a matched count "
                     "(tri_aadt, to review): {}".format(join.summary(), join.reads, stats.get("aadt", 0)))
    if corr_on:
        log.pushInfo("downstream corridor: " + ", ".join(
            "{} {}".format(corr_stats.get(k, 0), k) for k in ("hit", "incomplete", "failed", "none", "not run")) +
            " (none = still clear)")
    dest = dam.get("triage_out") or io.output_path(work, "6", "OUT")
    io.write_layer(dest, "dams", dams.srs, "point", out_defs, rows)
    return {"out": dest, "envelopes": outdir, "n": len(rows), "clear": stats["clear"],
            "needs_2d": stats["needs 2D"], "audit": stats["audit"], "dams": results, "log": log.lines}
