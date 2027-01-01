"""The run health card: one pass / warn / fail line on every run report, read from what the run
report already records (no new computation, no result change).

    assess(report) -> {"status": "pass"|"warn"|"fail", "checks": [{"name", "status", "text"}]}
    card_line(health) -> "Run health: FAIL - extent FAIL (...) · mass balance pass (...) · ..."

Checks (each skipped when the report does not carry what it needs):
  extent        fail when the run was cut off (report["cut_off"]); warn when the extent is a
                minimum (report["extent_is_minimum"]: a significant share of the breach volume left
                through the edges); pass otherwise.
  mass balance  the last flood run's worst volume error: fail over 1 %, warn over 0.5 %. A run
                whose final results are from HEC-RAS 2D (3.173.0) is graded on HEC-RAS's own
                volume accounting error (report["hecras_quality"]), with the same limits.
  spreading     warn when the last run was still spreading at the end of its clock.
  duration      warn when the simulation is shorter than the breach hydrograph (a run warning).
  terrain       warn when the last domain's DEM coverage is under 98 %.
  velocity      warn when the flood engine wrote no velocity.
  engine        warn for the built-in numpy engine (not LISFLOOD-FP); pass, with its name, otherwise.
  volume balance  (3.111.0) ANUGA's water in the domain at the end over what was supplied (start
                water + hydrograph): fail over 1.02 (the mesh made water: DWR-3034 1.51x, an edge
                leak 4.15x), warn over 1.005 (anuga_model.VOLUME_CHECK_LIMIT).
  edge depth    (3.111.0) the deepest water on the model edge, last flood model pass and ANUGA,
                against the run's edge tolerance (default 1 ft): warn over it (the extent may
                be limited by the model's edge). 3.173.0: also HEC-RAS's deepest water against
                a closed wall of its 2D area (away from its boundary-condition lines).
  WSE error     (3.214.0) HEC-RAS's largest cell water-surface error: warn over 0.1 ft, fail
                over 1 ft (hecras_quality["max_ws_error_ft"]).
  storage remaining  (3.214.0) HEC-RAS (Volume Ending − Starting) / inflow: warn over 20 %, or
                when hecras_quality says the outflow is still rising.
  iteration caps  (3.214.0) HEC-RAS compute-message "Maximum iteration location" / 2D
                iteration-cap records, counted by core/hecras_qa.py: warn when any were parsed.
  reservoir storage  (3.113.0) a carved reservoir bed (core/reservoir_carve.py, bowl or valley):
                its volume at the top of dam against the storage curve's: pass within 2 %, warn
                otherwise (the footprint cannot hold the curve). reservoir_lines() puts the fitted
                elevation-storage curve beside the curve under the banner in run_report.md.
The overall status is the worst check. `flags` lists the checks a reviewer must clear before the
run goes into a submittal (mass balance, volume balance, edge depth, extent that are not pass);
banner_lines() turns them into the warning at the top of run_report.md and the manifest records
them (workflow._manifest_extra). Pure Python (stdlib only)."""

RANK = {"pass": 0, "warn": 1, "fail": 2}
MASS_FAIL_PCT = 1.0
MASS_WARN_PCT = 0.5
COVERAGE_WARN = 0.98
VOLUME_FAIL_RATIO = 1.02        # 3.111.0
VOLUME_WARN_RATIO = 1.005       # = anuga_model.VOLUME_CHECK_LIMIT
EDGE_TOL_FT = 1.0               # = workflow.RunSettings.edge_tolerance_ft's default
WS_ERROR_WARN_FT = 0.1          # 3.214.0: = hecras_qa.WS_ERROR_WARN_FT
WS_ERROR_FAIL_FT = 1.0          # 3.214.0: = hecras_qa.WS_ERROR_FAIL_FT
STORAGE_WARN_FRAC = 0.20        # 3.214.0: = hecras_qa.STORAGE_WARN_FRAC
SUBMITTAL_CHECKS = ("mass balance", "volume balance", "edge depth", "extent",
                    "reservoir storage", "WSE error", "storage remaining")
RESERVOIR_TOL_PCT = 2.0         # 3.113.0: = reservoir_carve.VOL_TOL


def _last_run(rep):
    runs = rep.get("lisflood_runs") or []
    return runs[-1] if runs and isinstance(runs[-1], dict) else {}


def _num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x else None


def anuga_volume_ratio(rep):
    """ANUGA's last pass: water in the domain at the end over the water supplied, or None."""
    runs = rep.get("anuga_runs") or []
    stats = (runs[-1].get("stats") or {}) if runs and isinstance(runs[-1], dict) else {}
    vb = stats.get("volume_balance") or {}
    r = _num(vb.get("ratio"))
    if r is not None:
        return r
    vin = _num(stats.get("volume_in_domain_m3"))
    sup = (_num(stats.get("initial_volume_m3")) or 0.0) + (_num(stats.get("injected_m3")) or 0.0)
    return vin / sup if vin is not None and sup > 0 else None


def edge_depths_ft(rep):
    """{"flood model": ft, "ANUGA": ft}: the deepest water on the model edge of the last flood
    model pass (LISFLOOD-FP, Boann or the built-in engine: not named, so a built-in run's report
    never says LISFLOOD-FP) and of ANUGA (missing when the report does not carry it)."""
    out = {}
    last = _last_run(rep)
    ed = [v for v in (last.get("edge_max_depth_ft") or {}).values() if _num(v) is not None]
    if ed:
        out["flood model"] = max(ed)
    runs = rep.get("anuga_runs") or []
    if runs and isinstance(runs[-1], dict):
        e = _num((runs[-1].get("stats") or {}).get("max_edge_depth_ft"))
        if e is not None:
            out["ANUGA"] = e
    w = _num((hecras_quality(rep).get("walls") or {}).get("max_ft"))
    if w is not None:
        out["HEC-RAS closed walls"] = w
    return out


def hecras_quality(rep):
    """3.173.0: the HEC-RAS stage's own run checks (hecras_engine.run_quality, copied into the
    report by workflow.adopt_final_engine), {} when the run had no HEC-RAS stage."""
    q = (rep or {}).get("hecras_quality")
    return q if isinstance(q, dict) else {}


def assess(rep):
    rep = rep or {}
    checks = []

    def add(name, status, text):
        checks.append({"name": name, "status": status, "text": text})

    co = rep.get("cut_off")
    pct = rep.get("boundary_outflow_pct")
    pct_txt = "{:.0f}% of the breach volume left the model".format(pct) \
        if isinstance(pct, (int, float)) else ""
    if co:
        reason = co.get("reason") if isinstance(co, dict) else "cut off"
        add("extent", "fail", "cut off ({}){}".format(reason, "; " + pct_txt if pct_txt else ""))
    elif rep.get("extent_is_minimum"):
        add("extent", "warn", "a minimum: " + (pct_txt or "the flood was still leaving the model"))
    elif rep.get("lisflood_runs"):
        add("extent", "pass", "the flood stays inside the model")

    last = _last_run(rep)
    stats = last.get("stats") or {}
    err = stats.get("max_volume_error_pct")
    hq = hecras_quality(rep)
    hvol = hq.get("volume") or {}
    herr = _num(hvol.get("error_pct"))
    if herr is not None:
        st = "fail" if abs(herr) > MASS_FAIL_PCT else "warn" if abs(herr) > MASS_WARN_PCT \
            else "pass"
        txt = "HEC-RAS volume accounting error {:.3g}%".format(herr)
        if _num(hvol.get("outflow_pct")) is not None:
            txt += "; {:.1f}% of the inflow left through the outflow lines".format(
                hvol["outflow_pct"])
        if isinstance(err, (int, float)):
            txt += "; screening pass {:.3g}%".format(err)
        add("mass balance", st, txt)
    elif isinstance(err, (int, float)):
        st = "fail" if err > MASS_FAIL_PCT else "warn" if err > MASS_WARN_PCT else "pass"
        add("mass balance", st, "worst volume error {:.3g}%{}".format(
            err, "; HEC-RAS volume accounting not read" if hq else ""))

    spread = last.get("spread") or {}
    if spread.get("still_spreading"):
        add("spreading", "warn", "still spreading at the end of the clock")

    warns = [str(w) for w in (rep.get("warnings") or [])]
    if any("is shorter than the breach hydrograph" in w for w in warns):
        add("duration", "warn", "the simulation is shorter than the breach hydrograph")

    cov = last.get("dem_coverage")
    if isinstance(cov, (int, float)) and cov < COVERAGE_WARN:
        add("terrain", "warn", "DEM covers {:.1%} of the model".format(cov))

    if stats and stats.get("velocity_written") is False:
        add("velocity", "warn", "the flood engine wrote no velocity")

    eng = str(rep.get("flood_engine") or "")
    if eng:
        if eng.lower().startswith("built-in"):
            add("engine", "warn", "built-in screening engine, NOT LISFLOOD-FP")
        else:
            add("engine", "pass", (rep.get("flood_engine_short") or eng.split(" (")[0]))

    # 3.111.0: ANUGA's volume ratio and the edge depth (were only in the warnings list)
    ratio = anuga_volume_ratio(rep)
    if ratio is not None:
        st = "fail" if ratio > VOLUME_FAIL_RATIO else "warn" if ratio > VOLUME_WARN_RATIO else "pass"
        add("volume balance", st, "ANUGA ends with {:.3f}x the water supplied".format(ratio))

    tol = _num((rep.get("settings") or {}).get("edge_tolerance_ft"))
    tol = EDGE_TOL_FT if tol is None else tol
    edges = edge_depths_ft(rep)
    if edges:
        worst = max(edges.values())
        txt = ", ".join("{} {:.2f} ft".format(k, v) for k, v in sorted(edges.items()))
        if worst > tol:
            add("edge depth", "warn", "{} on the model edge (tolerance {:g} ft)".format(txt, tol))
        else:
            add("edge depth", "pass", "{} on the model edge".format(txt))

    # 3.214.0: HEC-RAS cell water-surface error, storage left at the end, iteration caps
    wserr = _num(hq.get("max_ws_error_ft"))
    if wserr is not None:
        st = "fail" if wserr > WS_ERROR_FAIL_FT else "warn" if wserr > WS_ERROR_WARN_FT else "pass"
        add("WSE error", st, "HEC-RAS largest cell water-surface error {:g} ft".format(wserr))
    sfrac = _num(hq.get("storage_frac"))
    if sfrac is None:
        vin = _num(hvol.get("inflow"))
        start = _num(hvol.get("start"))
        end = _num(hvol.get("end"))
        if vin and vin > 0 and end is not None:
            sfrac = ((end - (start or 0.0)) / vin)
    if sfrac is not None:
        rising = hq.get("outflow_rising")
        st = "warn" if sfrac > STORAGE_WARN_FRAC or rising else "pass"
        txt = "HEC-RAS still holds {:.0%} of the inflow at the end".format(sfrac)
        if rising:
            txt += "; outflow still rising"
        add("storage remaining", st, txt)
    caps = hq.get("iteration_cap_count")
    if isinstance(caps, (int, float)) and not isinstance(caps, bool):
        ncell = hq.get("iteration_cap_cells")
        if caps:
            txt = "HEC-RAS {:,.0f} iteration-cap record(s)".format(caps)
            if isinstance(ncell, (int, float)) and not isinstance(ncell, bool):
                txt += " in {:,.0f} cell(s)".format(ncell)
            add("iteration caps", "warn", txt)
        else:
            add("iteration caps", "pass", "no HEC-RAS iteration-cap records")

    rc = rep.get("reservoir_carve")
    if isinstance(rc, dict) and rc.get("applied"):
        err = (rc.get("after") or {}).get("volume_error_pct")
        err = float(err) if isinstance(err, (int, float)) and not isinstance(err, bool) else None
        if err is not None:
            flags = [str(f) for f in rc.get("red_flags") or ()]
            tg = rc.get("target") or {}
            if tg:
                txt = "{} bed holds {:,.0f} of the {} {:,.0f} ac-ft at the {} ({:+.1f}%)".format(
                    _bed_name(rc), _num((rc.get("after") or {}).get("volume_target_acft")) or 0.0,
                    tg.get("source") or "target", _num(tg.get("acft")) or 0.0,
                    "water surface" if tg.get("at") == "water" else "top of dam", err)
            else:
                txt = ("{} bed holds {:,.0f} of the storage curve's {:,.0f} ac-ft at the top of "
                       "dam ({:+.1f}%)".format(_bed_name(rc), _num((rc.get("after") or {}).get(
                           "volume_top_acft")) or 0.0, _num((rc.get("curve") or {}).get(
                               "storage_top_acft")) or 0.0, err))
            if flags:
                txt += "; CHECK: " + "; ".join(flags)
            add("reservoir storage", "pass" if abs(err) <= RESERVOIR_TOL_PCT and not flags
                else "warn", txt)

    status = "pass"
    for c in checks:
        if RANK[c["status"]] > RANK[status]:
            status = c["status"]
    flags = [c["name"] for c in checks if c["name"] in SUBMITTAL_CHECKS and c["status"] != "pass"]
    return {"status": status, "checks": checks, "flags": flags,
            "volume_ratio": round(ratio, 4) if ratio is not None else None,
            "max_edge_depth_ft": round(max(edges.values()), 2) if edges else None}


def flags_of(h):
    """The submittal flags of a health dict (recomputed for a pre-3.111.0 one without them)."""
    if not h:
        return []
    if "flags" in h:
        return list(h["flags"])
    return [c["name"] for c in h.get("checks") or []
            if c.get("name") in SUBMITTAL_CHECKS and c.get("status") != "pass"]


QUICK_TRY_HEAD = ("> **QUICK FIRST TRY of the sample dam: cut off at 6 h on purpose.** The "
                  "first try stops the clock at 6 hours on a 30 m cell so it finishes in about a "
                  "minute; the checks below say the flood was still moving, which is expected. "
                  "Set the four first-try values back in the Runner window before you model a "
                  "dam for real.")


def banner_lines(h, quick_try=False):
    """3.111.0: the prominent warning under the health card in run_report.md, [] when no
    submittal check is off. A fail says the run is not reliable as it stands; a warn asks for a
    check. Each line names the check and what it found. 3.168.0: the sample dam's quick first
    try (quick_try) says first that its cut-off is on purpose, when only the extent and
    spreading checks are off (the clock cap), so a new user does not read it as a failure."""
    flags = flags_of(h)
    if not flags:
        return []
    bad = [c for c in h.get("checks") or [] if c.get("name") in flags]
    failed = any(c.get("status") == "fail" for c in bad)
    if quick_try and all(c.get("name") in ("extent", "spreading") for c in bad):
        out = [QUICK_TRY_HEAD, ">"]
        for c in bad:
            out.append("> - {} {}: {}".format(c["name"], c["status"].upper(), c["text"]))
        return out
    head = ("> **WARNING - NOT RELIABLE FOR A SUBMITTAL AS IT STANDS.** "
            if failed else "> **CHECK BEFORE ANY SUBMITTAL.** ")
    head += ("A run check that a submittal depends on failed; fix the model and run it again."
             if failed else "A run check that a submittal depends on needs a reviewer's look.")
    out = [head, ">"]
    for c in bad:
        out.append("> - {} {}: {}".format(c["name"], c["status"].upper(), c["text"]))
    return out


def _bed_name(rc):
    return "valley" if rc.get("bed_method") == "valley" else "bowl"


def reservoir_lines(rep):
    """3.113.0: the carved reservoir's fitted elevation-storage curve beside the storage curve
    the run uses (DWR's storage and area at the top of dam) and the DEM as flown, for
    run_report.md under the banner. [] when the run carved no bed."""
    rc = (rep or {}).get("reservoir_carve")
    if not isinstance(rc, dict) or not rc.get("applied") or not rc.get("stage_storage"):
        return []
    cv = rc.get("curve") or {}
    out = ["### Reservoir bed ({}, estimated)".format(_bed_name(rc)), "",
           "Shoreline from {}; water surface {} ft, floor {} ft. The storage curve is the "
           "dam's storage ({:,.0f} ac-ft) and area ({:,.1f} ac) at the top of dam, "
           "{}.".format(rc.get("shoreline_from") or "the DEM's flat water sheet",
                        rc.get("water_surface_ft"), rc.get("floor_ft"),
                        cv.get("storage_top_acft") or 0.0, cv.get("area_top_ac") or 0.0,
                        "V = Vt ((z - bottom) / H)^m, m {}".format(cv.get("exponent_m"))), ""]
    tg = rc.get("target") or {}
    if tg:
        out += ["Scaled to: {} {:,.1f} ac-ft {} ({} ft){}.".format(
            tg.get("source") or "target", tg.get("acft") or 0.0,
            "below the water surface" if tg.get("at") == "water" else "at the top of dam",
            tg.get("elev_ft"), "; " + "; ".join(str(n) for n in tg.get("notes"))
            if tg.get("notes") else ""), ""]
    for f in rc.get("red_flags") or ():
        out += ["**CHECK:** {}.".format(f), ""]
    v = rc.get("valley") or {}
    if v.get("applied"):
        out += ["Valley bed: thalweg {:,.0f} m from the inflow channel (bed {} ft, slope {:.4f}) "
                "to the dam ({} ft){}; depth scale k {}, section fullness q {}.".format(
                    v.get("thalweg_length_m") or 0.0, v.get("entry_bed_ft"),
                    v.get("upstream_slope") or 0.0, v.get("thalweg_dam_end_ft"),
                    "" if v.get("thalweg_drains_to_dam") else " (does NOT fall all the way)",
                    v.get("depth_scale_k"), v.get("section_fullness_q")), ""]
    if rc.get("valley_pool_note"):
        out += [rc["valley_pool_note"][:1].upper() + rc["valley_pool_note"][1:] + ".", ""]
    elif rc.get("valley_fallback"):
        out += [rc["valley_fallback"][:1].upper() + rc["valley_fallback"][1:] + ".", ""]
    out += ["| Elevation (ft) | {} (ac-ft) | Fitted bed (ac-ft) | Fitted vs curve | "
            "DEM as flown (ac-ft) |".format("Stage-storage table" if tg.get("curve_given")
                                            else "Storage curve"), "|---|---|---|---|---|"]
    for r in rc["stage_storage"]:
        pct = r.get("fitted_vs_curve_pct")
        out.append("| {} | {:,.1f} | {:,.1f} | {} | {:,.1f} |".format(
            r.get("elev_ft"), r.get("curve_acft") or 0.0, r.get("fitted_acft") or 0.0,
            "-" if pct is None else "{:+.1f}%".format(pct), r.get("dem_acft") or 0.0))
    return out


def card_line(h, quick_try=False):
    """One line for the top of run_report.md (and the docx / HTML if they want it). 3.168.0:
    the sample's quick first try reads QUICK TRY when only the clock cap set it off."""
    if not h or not h.get("checks"):
        return ""
    order = sorted(h["checks"], key=lambda c: -RANK[c["status"]])
    bits = ["{} {} ({})".format(c["name"], c["status"].upper() if c["status"] != "pass" else "pass",
                                c["text"]) for c in order]
    status = h["status"].upper()
    if quick_try and status != "PASS" and all(
            c["status"] == "pass" or c["name"] in ("extent", "spreading") for c in h["checks"]):
        status = "QUICK TRY (cut off at 6 h on purpose)"
    return "**Run health: {}** · {}".format(status, " · ".join(bits))
