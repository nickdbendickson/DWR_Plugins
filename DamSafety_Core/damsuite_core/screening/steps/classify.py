"""Hazard classification (ND 5.2 / 5.3). One chain step, no QGIS.

Copied from ``DamSafety_Screening/algorithms/hazard_classification.py`` in
DWR_Plugins ``7e7a1cc0d270059fed43919092762d06028b4fb9``.

* Output fields ``NEW``: lines 29-38. ``_grid`` and ``incr_path``: lines 202-234.
* Field choices and defaults: ``initAlgorithm`` lines 124-200; the chain's
  inputs: ``core/workflow.py`` step "8" (NEEDS_LAYER: structures).
* ``processAlgorithm``: lines 236-788 (criterion and charts, field picks,
  extra layers, traffic counts, the per-dam classes, impacted features).

The rules are ``science/hazard.py`` and ``science/nd_hazard.py``, the
plugin's own ``core/hazard.py`` and ``core/nd_hazard.py``, unchanged; the
ACER TM 11 charts are ``science/acer_tm11_charts.json``. Traffic counts are
``science/road_aadt.Join`` with the OGR transforms of steps/triage.py.

Left in the plugin, on purpose:

* The Dams folder (DAMS_FOLDER, lines 760-786): writing dam.json and the
  per-dam manifest (core/damrecord_io.py, core/handoff.py, core/manifest.py).
  The tool has it off by default; here it is not ported, because the dam
  folder layout is an open decision (step 5).
* The receptor dump (core/receptor_dump.py, lines 658-672): benchmark
  fixtures, off unless an environment variable names a folder.
* The Processing parameters, sinks and progress. A QGIS feature request
  with a filter rectangle is a box test on the layer read into memory.

Differences from the tool: the structures layer is required, as the chain
requires it (workflow.py NEEDS_LAYER["8"]); the tool alone would classify
without one and note it. ``reach`` is not used.

Inputs, from the dam dict (defaults are the tool's): ``sim`` (else
7_simulations.gpkg), ``structures`` / ``roads`` / ``rail`` / ``lifelines``
(else the work folder's or package's files, as triage), ``*_more`` extra
GeoPackages, ``crit`` (one of science.hazard.METHODS; default the ACER TM
11 charts), ``chart_file``, ``curve``, ``struct_wet_ft`` / ``road_wet_ft``
(0.1 ft), ``rule_ft`` (2.0), ``incremental`` (False), ``unknown_aadt``,
``unknown_trains``, ``aadt_join`` (True), ``aadt_layers`` and the field
names (``occ_field``, ``prim_field``, ``road_aadt_field``,
``road_class_field``, ``road_sole_field``, ``rail_trains_field``,
``rail_pax_field``, ``lifeline_kind_field``, ``dam_class_field``).
"""
import os

import numpy as np

from damsuite_core.screening.more_layers import pick
from damsuite_core.screening.science import gridutil as gu
from damsuite_core.screening.science import hazard as hz
from damsuite_core.screening.science import nd_hazard as nh
from damsuite_core.screening.science import road_aadt as RA
from damsuite_core.screening.science import structure_flags as SF
from damsuite_core.screening.steps import common as cm
from damsuite_core.screening.steps import gis
from damsuite_core.screening.steps import io
from damsuite_core.screening.steps.triage import aadt_join, interstate_shield, interstate_system

NEW = [("hz_class", "string"), ("hz_conf", "string"),
       ("hz_reason", "string"), ("n_bldg_wet", "int"),
       ("n_bldg_lethal", "int"), ("n_road_wet", "int"),
       ("n_rail_wet", "int"), ("hz_criterion", "string"),
       ("hz_notes", "string"), ("hz_vs_existing", "string"),
       ("audit", "string"), ("hz_basis", "string"),
       ("hz_border", "string"), ("hz_gaps", "string"),
       ("hz_chart", "string"),
       ("hz_aadt", "string"), ("hz_aadt_review", "string")]
IMPACT_FIELDS = [("dam_id", "string"), ("kind", "string"), ("depth_m", "real"),
                 ("vel_ms", "real"), ("dv_m2s", "real"), ("lethal", "string"),
                 ("level", "string"), ("aadt_src", "string")]
DEFAULTS = dict(crit=hz.METHODS[0], struct_wet_ft=hz.DEFAULT_WET_FT, road_wet_ft=hz.DEFAULT_WET_FT,
                rule_ft=2.0, incremental=False, aadt_join=True)
ZERO = {"n_bldg_wet": 0, "n_bldg_lethal": 0, "n_road_wet": 0, "n_rail_wet": 0, "hz_border": "no", "hz_gaps": ""}


def _opt(dam, key, default):
    value = dam.get(key)
    return default if value is None or value == "" else value


def read_grid(dtif, vtif, dvtif, itif=None):
    """(hz.Grid, extent). Depth from itif (incremental) when given. Lines 202-220."""
    from damsuite_core.screening.chain import ChainError
    d, gt = gis.read_tif(dtif)
    v, _ = gis.read_tif(vtif)
    dv = gis.read_tif(dvtif)[0] if dvtif else None
    if itif:
        inc, igt = gis.read_tif(itif)
        if inc.shape != d.shape or any(abs(a - b) > 1e-6 for a, b in zip(igt, gt)):
            raise ChainError("{}: not on the grid of {}".format(itif, dtif))
        inc_ok = np.isfinite(inc) & (inc > gu.NODATA + 1)
        d = np.where(inc_ok, np.clip(inc, 0.0, None), d)
    try:
        g = hz.Grid(d, v, gt, gu.NODATA, dv)
    except AssertionError as e:
        raise ChainError("{}: {}".format(dtif, e))
    return g, g.extent


def incr_path(get, f):
    """The incremental-depth raster of a step-7 result, else None. Lines 222-234."""
    p = get(f, "incr_tif")
    if p and os.path.exists(str(p)):
        return str(p)
    d = str(get(f, "depth_tif") or "")
    if d.endswith("_depth.tif"):
        p = d[:-len("_depth.tif")] + "_incr_depth.tif"
        if os.path.exists(p):
            return p
    return None


def _road_name(r):
    """The road's name and an NG9-1-1 SHIELD USHY / STHY code. Lines 544-559."""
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


def run(dam, work, reach):
    """Write 8_hazard.gpkg (dams with a class) and 8_impacted.gpkg (impacted features)."""
    from damsuite_core.screening.chain import ChainError

    del reach
    dam = dam or {}
    log = cm.Log()
    sim_uri = dam.get("sim") or io.output_file(work, "7", "OUT")
    if not sim_uri:
        raise ChainError("no simulation results for the classification (step 7 output)")
    sim = io.read_layer(sim_uri)
    bld = gis.open_optional(dam, work, "structures", ("structures.gpkg",), "structures")
    roads = gis.open_optional(dam, work, "roads", ("roads.gpkg",), "roads")
    rail = gis.open_optional(dam, work, "rail", ("rail.gpkg",), "rail")
    life = gis.open_optional(dam, work, "lifelines", ("lifelines.gpkg",), "lifelines")

    def S(k):
        return str(dam.get(k) or "") or None

    uninhabited = hz.words(S("uninhabited")) or nh.UNINHABITED_KEYWORDS
    paxcodes = hz.words(S("pax_codes")) or hz.PAX_CODES
    crit = str(_opt(dam, "crit", DEFAULTS["crit"]))
    if crit not in hz.METHODS:
        raise ChainError("crit must be one of {}".format(", ".join(hz.METHODS)))
    unknown_aadt = str(_opt(dam, "unknown_aadt", nh.Settings().unknown_aadt))
    unknown_trains = str(_opt(dam, "unknown_trains", nh.MEDIUM))
    for label, value in (("unknown_aadt", unknown_aadt), ("unknown_trains", unknown_trains)):
        if value not in nh.CLASSES:
            raise ChainError("{} must be one of {}".format(label, ", ".join(nh.CLASSES)))
    curve_p = S("curve")
    if crit == hz.COMPARISON_CURVE and not curve_p:
        raise ChainError("The curve criterion needs a curve CSV")
    curve = hz.load_curve(curve_p) if curve_p and crit == hz.COMPARISON_CURVE else None
    charts = None
    if crit == nh.LETHALITY_CHARTS:
        try:
            charts = hz.load_ready_charts(S("chart_file"))
        except nh.ChartsNotDigitized as e:
            raise ChainError(str(e))
        except (OSError, ValueError) as e:
            raise ChainError("Could not read the chart file {}: {}".format(S("chart_file") or nh.CHART_FILE, e))
        log.pushInfo("ACER TM 11 charts: {} (status {}, digitized by {}, checked by {}, SHA-256 {})".format(
            charts.path, charts.status, charts.digitized_by or "-", charts.checked_by or "-", charts.sha256[:12]))
    mind_ft = float(_opt(dam, "struct_wet_ft", DEFAULTS["struct_wet_ft"]))
    rdep_ft = float(_opt(dam, "road_wet_ft", DEFAULTS["road_wet_ft"]))
    mind, rdep = mind_ft * hz.M_PER_FT, rdep_ft * hz.M_PER_FT
    log.pushInfo("Inundated from {:.2f} ft ({:.4f} m) at structures / lifelines / dams, {:.2f} ft "
                 "({:.4f} m) on roads and railroads".format(mind_ft, mind, rdep_ft, rdep))
    if min(mind, rdep) < hz.MIN_WET_M:
        raise ChainError("The wet depths must be at least {} m (0.01 ft): a dry cell reads 0".format(hz.MIN_WET_M))
    wet_m = min(mind, rdep)
    wet_ft = wet_m / hz.M_PER_FT
    rule_ft = float(_opt(dam, "rule_ft", DEFAULTS["rule_ft"]))
    incremental = bool(_opt(dam, "incremental", DEFAULTS["incremental"]))
    basis = hz.METHOD_LABELS[crit]
    log.pushInfo("Basis: {}; lethality: {}".format(nh.POLICY, basis))
    if incremental:
        log.pushInfo("Incremental: impacts counted where the breach adds depth over step 7's no-breach "
                     "baseline (screening approximation of ND's flood-scenario comparison).")
    if crit == nh.LETHALITY_1D:
        log.reportError("Warning: " + hz.ONE_D_WARNING)
    if crit in hz.COMPARISON:
        log.reportError("Lethality: {}. ND 5.2.1.1 uses the ACER TM 11 charts; use these "
                        "classes for comparison only.".format(basis))

    def pfield(src, f):
        if not f or src is None:
            return None
        nm = src.fields().names()
        if f in nm:
            return f
        hit = {n.lower(): n for n in nm}.get(str(f).lower())
        if hit:
            log.pushInfo("Field '{}' found as '{}' (case ignored).".format(f, hit))
        return hit

    def has(src, f):
        return bool(pfield(src, f))

    occ = pfield(bld, S("occ_field") or "OCC_CLS")
    prim = pfield(bld, S("prim_field") or "PRIM_OCC")
    f_hab = "habitable" if has(bld, "habitable") else None
    f_mob = "mobile" if has(bld, "mobile") else None
    if bld is not None and occ is None and prim is None and f_hab is None:
        log.pushInfo("Structures: no occupancy or habitable field - every structure is habitable (5.2.1.1, 5.3).")
    f_aadt = pfield(roads, S("road_aadt_field") or "aadt")
    f_rcls = pfield(roads, S("road_class_field") or "road_class")
    f_sole = pfield(roads, S("road_sole_field") or "sole_access")
    primary_roads_no_aadt = roads is not None and f_aadt is None
    f_trn = pfield(rail, S("rail_trains_field") or "trains_day")
    f_pax = pfield(rail, S("rail_pax_field") or "PASSNGR") or pfield(rail, "passenger")
    f_kind = pfield(life, S("lifeline_kind_field") or "kind")
    f_dcls = pfield(sim, S("dam_class_field") or "haz_existing") or pfield(sim, "hazard_cla")

    names = sim.fields().names()

    def get(f, k, c=None):
        return cm.fval(f, names, k, c)

    def tf(src):
        return (gis.to_albers(src), gis.from_albers(src)) if src is not None else (None, None)
    tb, fb = tf(bld)
    tr, fr = tf(roads)
    tl, fl = tf(rail)
    tt, ft_ = tf(life)

    def _names(src):
        try:
            return list(src.fields().names())
        except Exception:
            return []

    def _open(text, label):
        layers, bad = gis.open_more(text or "")
        for lyr in layers:
            log.pushInfo("Extra {}: {}".format(label, lyr.uri))
        for uri in bad:
            log.reportError("Could not open extra {} file: {}".format(label, uri))
        return layers

    def _prefix(lyr):
        return "{}:".format(lyr.layer_name or os.path.splitext(os.path.basename(str(lyr.uri).split("|", 1)[0]))[0])

    def _road_cols(src):
        nms = _names(src)
        return (pick(nms, S("road_aadt_field") or "", "aadt", "AADT"),
                pick(nms, S("road_class_field") or "", "road_class", "RoadClass",
                     "FUNCTIONAL_CLASS", "functional_class"),
                pick(nms, S("road_sole_field") or "", "sole_access"))

    def _bld_cols(src):
        nms = _names(src)
        hab = next((n for n in nms if str(n).lower() == "habitable"), None)
        mob = next((n for n in nms if str(n).lower() == "mobile"), None)
        return (pick(nms, S("occ_field") or "", "OCC_CLS", "occtype", "occ_cls"),
                pick(nms, S("prim_field") or "", "PRIM_OCC", "prim_occ"), hab, mob)

    def _life_col(src):
        return pick(_names(src), S("lifeline_kind_field") or "", "kind", "FACNAME", "facname", "NAME", "name")

    extra_roads = [(ly, *tf(ly), *_road_cols(ly), _prefix(ly)) for ly in _open(S("roads_more"), "roads")]
    extra_life = [(ly, *tf(ly), _life_col(ly), _prefix(ly)) for ly in _open(S("lifelines_more"), "lifelines")]
    extra_bld = [(ly, *tf(ly), *_bld_cols(ly), _prefix(ly)) for ly in _open(S("structures_more"), "structures")]
    if bld is None and not extra_bld:
        raise ChainError("step 8 needs a structures layer (dam['structures'], structures.gpkg in the work "
                         "folder, or the package's structures layer)")
    join = None
    if bool(_opt(dam, "aadt_join", DEFAULTS["aadt_join"])) and (roads is not None or extra_roads):
        roads_path = str(roads.uri).split("|", 1)[0] if roads is not None else ""
        apaths = RA.sources(S("aadt_layers") or "", roads_path if os.path.isfile(roads_path) else "",
                            S("roads_more") or "")
        if apaths:
            join = aadt_join(apaths)
            log.pushInfo("Traffic counts for roads without AADT (the traffic line a road runs along, else a "
                         "count station within {:.0f} m): {}".format(
                             join.max_m, ", ".join(os.path.basename(p) for p in apaths)))
        else:
            log.pushInfo("Traffic counts: no AADT layer given (aadt_layers) or found next to the roads file; "
                         "roads without AADT keep the 'unknown AADT' class.")
    if primary_roads_no_aadt and not any(cols[3] for cols in extra_roads) and not join:
        log.reportError("Roads: no AADT field - every overtopped road is a data gap classified "
                        "{} by assumption.".format(unknown_aadt))
    elif primary_roads_no_aadt and not join:
        log.pushInfo("The primary roads layer has no AADT. AADT is read from the extra road files. An "
                     "overtopped road from the primary layer is still a data gap classified {}.".format(unknown_aadt))
    elif primary_roads_no_aadt:
        log.pushInfo("The primary roads layer has no AADT: an overtopped road takes the count it matches in "
                     "the traffic layers; one that matches none is a data gap classified {} by "
                     "assumption.".format(unknown_aadt))
    n_aadt_review, said = 0, set()
    tally, n_gaps, n_border = {}, 0, 0
    chart_txt = hz.chart_text(charts)

    # all dams of the input layer, for 5.3 cascading (points in EPSG:5070)
    t_sim = gis.to_albers(sim)
    others = []
    for f in sim.features:
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        g.transform(t_sim)
        p = gis.rep_point(g)
        if p is not None:
            others.append((str(get(f, "dam_id") or f.id()), p, str(get(f, f_dcls) or "") if f_dcls else ""))
    oxy = np.array([o[1] for o in others], float).reshape(-1, 2)

    out_defs = list(sim.field_defs) + [(nm, kind) for nm, kind in NEW if nm not in names]
    rows, impacts, results = [], [], {}
    for f in sim.features:
        dam_id = str(get(f, "dam_id") or f.id())
        res = {k: None for k, _ in NEW}
        res.update({"hz_criterion": crit, "hz_basis": basis, "hz_chart": chart_txt})
        status = str(get(f, "sim_status") or get(f, "status") or "")
        dtif, vtif = get(f, "depth_tif"), get(f, "vel_tif")
        flag_e, flag_why = cm.flagged(f, names)
        if flag_e:
            res.update(ZERO)
            res.update({"hz_class": flag_e.get("hazard"), "hz_conf": "flagged", "hz_reason": flag_why,
                        "hz_notes": "{}: breach analysis not applicable; hazard {} from the {}, "
                                    "not computed (docs/Flagged_structures.md)".format(
                                        SF.label(flag_e), flag_e.get("hazard"), flag_e.get("hazard_source"))})
        elif status == "excluded" or cm.excluded(f, names)[0]:
            res.update(ZERO)
            res.update({"hz_class": "", "hz_conf": "excluded",
                        "hz_reason": cm.excluded(f, names)[1] or "excluded by review",
                        "hz_notes": "excluded by the reviewer (Review tab); not classified"})
        elif status == "noflood":
            res.update(ZERO)
            res.update({"hz_class": "Low", "hz_conf": "no flood",
                        "hz_reason": "no breach flood: " + str(get(f, "no_flood_why") or
                                                                "no water above the natural ground"),
                        "hz_notes": "pond / dugout: a breach releases only water above the natural "
                                    "ground and there is none (screening, from the LiDAR)"})
        elif status == "triage":
            res.update(ZERO)
            res.update({"hz_class": "Low", "hz_conf": "triage",
                        "hz_reason": "triage: " + str(get(f, "tri_reason") or "nothing inside the envelope")})
            if get(f, "tri_aadt"):
                res["hz_aadt_review"] = str(get(f, "tri_aadt"))
                n_aadt_review += 1
        elif status not in ("ok", "cached") or not dtif or not vtif:
            res.update({"hz_class": "NoData", "hz_conf": "none",
                        "hz_notes": "no simulation result: " + str(get(f, "sim_notes") or get(f, "notes") or "")})
        else:
            notes, extra_gaps = [], []
            itif = None
            if incremental:
                itif = incr_path(get, f)
                if itif:
                    cfs = get(f, "base_cfs", float)
                    res["hz_basis"] = basis + "; incremental vs no-breach baseline (ambient {} cfs)".format(
                        "{:g}".format(cfs) if cfs is not None else "unknown")
                    notes.append("incremental depth (breach minus no-breach baseline) used for the impacts; "
                                 "screening approximation of ND's flood-scenario comparison")
                else:
                    extra_gaps.append("no no-breach baseline raster for this dam (step 7 baseline off or "
                                      "incr_depth.tif missing): classified from the breach flood")
            grid, ext = read_grid(dtif, vtif, get(f, "dv_tif"), itif)
            s_in, r_in, t_in, l_in, d_in = [], [], [], [], []
            where = {}
            road_parts = {}

            def feats(src, fback, ext=ext):
                return gis.features_in_albers_box(src, ext, fback)

            def structures(src, tfm, fback, occ_f, prim_f, hab_f, mob_f, prefix, grid=grid,
                           s_in=s_in, where=where, extra_gaps=extra_gaps):
                for b in feats(src, fback):
                    kind, parts = gis.albers_parts(b, tfm)
                    s = grid.sample(kind, parts, wet_ft, structure=True) if parts else None
                    if s and s.get("nodata_flag") == "nodata_dry_review":
                        extra_gaps.append("structure on a NoData cell scored dry (centre_nodata_dry; "
                                          "nodata_dry_review) - verify")
                    if not s or s["depth_m"] < mind:
                        continue
                    hab = hz.is_habitable(b[occ_f] if occ_f else None, b[prim_f] if prim_f else None,
                                          flag=b[hab_f] if hab_f else None, uninhabited=uninhabited)
                    mob = hz.is_mobile(b[mob_f] if mob_f else None, b[prim_f] if prim_f else None,
                                       b[occ_f] if occ_f else None)
                    sid = prefix + str(b.id())
                    s_in.append(dict(s, id=sid, mobile=mob, habitable=hab))
                    where[("structure", sid)] = ((s["x"], s["y"]), s, ("mobile home" if mob else "structure")
                                                 if hab else "uninhabited building")

            if bld is not None:
                structures(bld, tb, fb, occ, prim, f_hab, f_mob, "")
            for src, tfm, fback, occ_f, prim_f, hab_f, mob_f, prefix in extra_bld:
                structures(src, tfm, fback, occ_f, prim_f, hab_f, mob_f, prefix)

            def lines(src, tfm, fback, kind, out, attrs, prefix="", grid=grid, where=where, road_parts=road_parts):
                for r in feats(src, fback):
                    k, parts = gis.albers_parts(r, tfm)
                    s = grid.sample("line" if k == "line" else k, parts, wet_ft) if parts else None
                    if s and s["depth_m"] >= rdep:
                        rid = prefix + str(r.id())
                        rec = {"id": rid, "depth_m": s["depth_m"], "x": s["x"], "y": s["y"]}
                        rec.update(attrs(r))
                        out.append(rec)
                        where[(kind, rid)] = ((s["x"], s["y"]), s, kind)
                        if kind == "road" and k == "line" and nh.aadt_value(rec.get("aadt")) is None:
                            road_parts[rid] = parts

            def road_attrs(fa, frc, fs):
                return lambda r: {
                    "name": _road_name(r),
                    "aadt": r[fa] if fa else None,
                    "road_class": str(r[frc]) if frc and r[frc] is not None else "",
                    "sole_access": nh.yes_no(r[fs]) is True if fs else False,
                    "isys": interstate_system(r), "ishield": interstate_shield(r)}

            if roads is not None:
                lines(roads, tr, fr, "road", r_in, road_attrs(f_aadt, f_rcls, f_sole))
            for src, tfm, fback, fa, frc, fs, prefix in extra_roads:
                lines(src, tfm, fback, "road", r_in, road_attrs(fa, frc, fs), prefix)
            if rail is not None:
                lines(rail, tl, fl, "railroad", t_in, lambda r: {
                    "trains_per_day": r[f_trn] if f_trn else None,
                    "passenger": hz.rail_passenger(r[f_pax], paxcodes) if f_pax else False})
            life_srcs = ([(life, tt, ft_, f_kind, "")] if life is not None else []) + extra_life
            for src, tfm, fback, kind_f, prefix in life_srcs:
                for L in feats(src, fback):
                    kind, parts = gis.albers_parts(L, tfm)
                    s = grid.sample(kind, parts, wet_ft) if parts else None
                    if s and s["depth_m"] >= mind:
                        lid = prefix + str(L.id())
                        l_in.append({"id": lid, "depth_m": s["depth_m"], "x": s["x"], "y": s["y"],
                                     "kind": str(L[kind_f] or "") if kind_f else ""})
                        where[("lifeline", lid)] = ((s["x"], s["y"]), s, "lifeline")
            if len(oxy):
                x0, y0, x1, y1 = grid.extent
                inside = np.nonzero((oxy[:, 0] >= x0) & (oxy[:, 0] < x1) & (oxy[:, 1] > y0) &
                                    (oxy[:, 1] <= y1))[0]
                for k in inside:
                    oid, (x, y), ocls = others[k]
                    if oid == dam_id:
                        continue
                    dd, vv = grid.point(x, y)
                    if dd is not None and dd >= mind:
                        d_in.append(hz.nd_downstream_dam(oid, ocls, dd))
                        where[("dam", oid)] = ((x, y), {"depth_m": dd, "vel_ms": vv, "dv_m2s": None}, "dam")

            st8 = nh.Settings(unknown_aadt=unknown_aadt)

            def lvl(r, aadt, st8=st8):
                return nh.road_class(hz.nd_road(
                    r["id"], r["depth_m"], aadt, r.get("road_class", ""),
                    sole_access=r.get("sole_access", False), name=r.get("name", ""),
                    interstate_system=r.get("isys", False)), st8)[0]

            def interstate(r):
                return r.get("isys") or hz.is_interstate(r.get("road_class", ""), r.get("name", ""))

            joined, kept, tried = {}, {}, 0
            if join and road_parts:
                wet = RA.wet_test(grid.depth, grid.x0, grid.y_top, grid.cell, rdep)
                for r in r_in:
                    if r["id"] not in road_parts or interstate(r):
                        continue
                    tried += 1
                    m = join.match(road_parts[r["id"]], is_wet=wet, name=r.get("name", ""), at=(r["x"], r["y"]))
                    if m and r.get("ishield") and nh.RANK[lvl(r, m["aadt"])] < nh.RANK[lvl(r, None)]:
                        kept[r["id"]] = m
                    elif m:
                        joined[r["id"]] = m
                for e in join.errors:
                    if e not in said:
                        said.add(e)
                        log.reportError("Traffic counts: {} was not read (left out)".format(e))
            r_cls = [dict(r, aadt=joined[r["id"]]["aadt"], aadt_src=joined[r["id"]]["text"])
                     if r["id"] in joined else r for r in r_in]
            r_name = {r["id"]: str(r.get("name") or "").strip() for r in r_in if r["id"] in joined or r["id"] in kept}

            def rlabel(rid, r_name=r_name):
                return "road {}{}".format(rid, " ({})".format(r_name[rid]) if r_name.get(rid) else "")
            for rid, m in kept.items():
                log.pushInfo("dam {}: {}: interstate shield (SHIELD I / EXIT): the matched {} would "
                             "lower it; not used".format(dam_id, rlabel(rid), m["text"]))

            def classify(roads_in, s_in=s_in, t_in=t_in, l_in=l_in, d_in=d_in):
                return hz.classify_nd(s_in, roads_in, t_in, method=crit, wet_m=wet_m, rule_depth_ft=rule_ft,
                                      unknown_aadt=unknown_aadt, charts=charts, curve=curve,
                                      lifelines=l_in, downstream_dams=d_in, unknown_trains=unknown_trains)
            try:
                c = classify(r_cls)
                c0 = classify(r_in) if joined else c
            except nh.ChartsNotDigitized as e:
                raise ChainError(str(e))
            aadt_review = ""
            if joined:
                for fnd in c.findings:
                    if fnd.kind == "road" and fnd.id in joined:
                        fnd.reason += " [count from {}]".format(RA.source_label(joined[fnd.id]["source"]))
                for rid, m in joined.items():
                    log.pushInfo("dam {}: {}: {}".format(dam_id, rlabel(rid), m["text"]))
                if nh.RANK[c.hazard_class] < nh.RANK[c0.hazard_class]:
                    items = [(r_name.get(r["id"]), r["id"], "{} ({} instead of {})".format(
                                 joined[r["id"]]["text"], lvl(r, r["aadt"]), lvl(r, None)))
                             for r in r_cls if r["id"] in joined
                             and nh.RANK[lvl(r, r["aadt"])] < nh.RANK[lvl(r, None)]]
                    aadt_review = RA.review_text("Class", c.hazard_class, "it would be " + c0.hazard_class, items)
                    n_aadt_review += 1
                    log.pushWarning("dam {}: {}".format(dam_id, aadt_review))
            by_id = {r["id"]: r for r in r_cls}

            def aadt_src(rid, by_id=by_id, joined=joined, kept=kept):
                r = by_id.get(rid) or {}
                if rid in joined:
                    return joined[rid]["text"]
                if nh.aadt_value(r.get("aadt")) is not None:
                    return "own AADT field"
                if r.get("isys") and not hz.is_interstate(r.get("road_class", ""), r.get("name", "")):
                    return ("no AADT; interstate system (F_SYSTEM / FUNC_SYS 1, ROUTE_SIGNING 2 or SHIELD I + route "
                            "number; High whatever its count)")
                if interstate(r):
                    return "no AADT; interstate (High whatever its count)"
                if rid in kept:
                    return ("no AADT; interstate shield (SHIELD I / EXIT), so not lowered by the matched "
                            + kept[rid]["text"])
                if join:
                    return "no AADT; no traffic count matched within {:.0f} m".format(join.max_m)
                return "no AADT; no traffic layer"

            for fnd in c.findings:
                w = where.get((fnd.kind, fnd.id))
                if w is None:
                    continue
                lethal = "n/a"
                if fnd.kind == "structure" and w[2] != "uninhabited building":
                    lethal = ("YES (judgment zone, 5.3; old option)" if fnd.zone == nh.ZONE_JUDGMENT else
                              "YES (borderline, 5.3)" if fnd.borderline else "YES") \
                        if fnd.level == nh.HIGH else \
                        ("no (judgment zone, MEDIUM by rule)" if fnd.zone == nh.ZONE_JUDGMENT else "no")
                impacts.append((io.Geometry.point(w[0][0], w[0][1]), {
                    "dam_id": dam_id, "kind": w[2], "depth_m": w[1]["depth_m"], "vel_ms": w[1].get("vel_ms"),
                    "dv_m2s": w[1].get("dv_m2s"), "lethal": lethal, "level": fnd.level,
                    "aadt_src": aadt_src(fnd.id) if fnd.kind == "road" else None}))

            hcls = c.hazard_class
            if crit == nh.LETHALITY_1D:
                notes.append("1D rule on a 2D result (5.2.1.1 allows it only for 1D models)")
            conf = "medium"
            if str(get(f, "edge_flag")) == "YES":
                conf = "review"
                notes.append("flood reached terrain edge; impacts may be missed")
            if aadt_review:
                conf = "review"
                notes.append("class {} rests on matched traffic counts (without them {}; hz_aadt_review)".format(
                    c.hazard_class, c0.hazard_class))
            eng = str(get(f, "sim_engine") or get(f, "solver") or "")
            if "acc" in eng and hcls != "Low":
                notes.append("ACC velocities near the breach may be unreliable")
            if crit == hz.COMPARISON_FEINBERG and "upper bound" in str(get(f, "dv_kind") or ""):
                notes.append("depth x velocity is an upper bound (ACC engine)")
            if c.borderline_raised:
                notes.append("borderline: the higher class was assigned (ND 5.3)")
            if c.counts["downstream_dams"]:
                notes.append("{} other dam(s) reached by the flood (5.3 cascading)".format(c.counts["downstream_dams"]))
            notes += [n for n in c.notes if "Engineer" in n]
            res.update({"hz_class": hcls, "hz_conf": conf, "hz_reason": hz.governing_summary(c),
                        "n_bldg_wet": c.counts["habitable_wet"],
                        "n_bldg_lethal": int(c.counts["habitable_lethal"]),
                        "n_road_wet": c.counts["roads_overtopped"],
                        "n_rail_wet": c.counts["railroads_overtopped"],
                        "hz_notes": hz.limit_text(notes),
                        "hz_border": "yes" if c.borderline_raised else "no",
                        "hz_gaps": hz.limit_text(list(c.data_gaps) + extra_gaps),
                        "hz_aadt": hz.limit_text(["{} of {} overtopped road(s) without AADT matched".format(
                            len(joined), tried)] + RA.grouped([(r_name.get(k), k, m["text"])
                                                               for k, m in joined.items()])[0])
                        if tried else None,
                        "hz_aadt_review": aadt_review or None})
            n_gaps += bool(c.data_gaps or extra_gaps)
            n_border += bool(c.borderline_raised)
            for gap in (list(c.data_gaps) + extra_gaps)[:20]:
                log.pushInfo("dam {}: data gap: {}".format(dam_id, gap))
            if str(get(f, "tri_audit") or "") == "yes":
                res["audit"] = "agree" if hcls == "Low" else "mismatch"
        if res["hz_class"] is not None:
            res["hz_vs_existing"] = hz.compare_existing(res["hz_class"], get(f, f_dcls) if f_dcls else None)
            tally[res["hz_class"]] = tally.get(res["hz_class"], 0) + 1
        attrs = {nm: f[nm] for nm in names}
        attrs.update(res)
        rows.append((f.geometry(), attrs))
        results[dam_id] = {k: res[k] for k in ("hz_class", "hz_conf", "hz_reason", "n_bldg_wet", "n_bldg_lethal",
                                               "n_road_wet", "n_rail_wet", "hz_border", "hz_vs_existing")}
    log.pushInfo("classes: " + ", ".join("{} {}".format(k, v) for k, v in sorted(tally.items())))
    log.pushInfo("dams with data gaps: {}; borderline raised (ND 5.3): {}".format(n_gaps, n_border))
    if join:
        log.pushInfo("traffic counts: {}; {} file read(s) by area; dams whose class is lower because of a "
                     "matched count (hz_aadt_review, to review): {}".format(join.summary(), join.reads, n_aadt_review))
    log.pushInfo("Screening classification; the official classification is made by the ND "
                 "Department of Water Resources.")
    dest = dam.get("hazard_out") or io.output_path(work, "8", "OUT")
    idest = dam.get("impacted_out") or io.output_path(work, "8", "IMP")
    io.write_layers([(dest, "dams", sim.srs, "point", out_defs, rows),
                     (idest, "impacted", io.ALBERS, "point", IMPACT_FIELDS, impacts)])
    return {"out": dest, "impacted": idest, "n": len(rows), "n_impacted": len(impacts), "classes": tally,
            "criterion": crit, "dams": results, "log": log.lines}
