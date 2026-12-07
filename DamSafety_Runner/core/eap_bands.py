"""EAP uncertainty bands from a probabilistic (Monte Carlo) breach study (3.110.0).

The probabilistic tool already keeps, for every cell, the spread of depth, velocity and arrival
over N breach runs. This module turns that spread into three EAP-ready flood maps:

    P10 (low)      depth, velocity: 10th percentile;  arrival: 90th percentile (late)
    P50 (central)  depth, velocity: median;           arrival: median
    P90 (high)     depth, velocity: 90th percentile;  arrival: 10th percentile (early)

Each band is a cell-by-cell percentile map, not one physical run: the P90 band is "9 runs in 10
are shallower and arrive later here", cell by cell. The high band pairs the deep water with the
early arrival because that is the conservative pair for warning time; the low band pairs the
shallow water with the late arrival. A band's extent is where its depth reaches the arrival depth
(the run's own threshold), and its arrival is blank outside that extent.

For every band the module writes Probabilistic/EAP_Bands/<band>/ with the run rasters ND Dam
Hazard reads (Depth (Max).tif ft, Velocity (Max).tif ft/s, Arrival Time.tif hours) and band.json,
classifies the folder when the study has a classifier, counts the structures, roads and rail the
band floods, finds the first and median arrival at a flooded structure, and traces the band's
extent and arrival zones to polygons (EAP_Uncertainty_Bands.gpkg / .geojson). The table is
Probabilistic/EAP_Uncertainty_Bands.csv and the report section is in Probabilistic_Report.md.

Arrival basis. ACC-family schemes (ACC, sub-grid local inertial, sub-grid channels, the built-in
engine) leave out momentum advection; on a steep, winding reach they hold too little water and
arrive early (Soukup Dam, 2026-11-29/30: 17 % less ravine storage than FV1, DG2 and FV2, which
agreed to 1 %; 1-4 h early on the plain). The suite uses FV1 for EAP timing. Each band row says
whether its arrival times are FV1-confirmed:

  - "yes (study engine)": the study ran a full-resolution shock-capturing scheme (Boann FV1, FV2 or
    DG2, or LISFLOOD-FP FV2 / MWDG2);
  - "yes (FV1 check)" / "no (FV1 check differs)": an ACC-family study ran one extra Boann FV1 run
    of the central breach (the base run's parameters, factors 1) on the same domain and clock, and
    its arrival was compared with the P50 band cell by cell. Confirmed when at least
    CONFIRM_SHARE of the cells the P50 band floods arrive within the tolerance (the larger of
    TOL_HR and TOL_FRAC of the FV1 time);
  - "no (ACC-family, not checked)": no check was run.
"""
import datetime
import json
import os

import numpy as np

from . import impacts as impmod
from . import lisflood as lfmod
from . import products
from . import workflow
from .units import FT, ACRE

BANDS = (
    # name, meaning, depth/velocity percentile, arrival percentile
    ("P10", "low: shallow, late", 10.0, 90.0),
    ("P50", "central", 50.0, 50.0),
    ("P90", "high: deep, early (the conservative band for an EAP)", 90.0, 10.0),
)
BAND_Q = (10.0, 50.0, 90.0)
FOLDER = "EAP_Bands"
CSV_NAME = "EAP_Uncertainty_Bands.csv"
GPKG_NAME = "EAP_Uncertainty_Bands.gpkg"
EXTENT_GEOJSON = "EAP Band Extents.geojson"
ZONES_GEOJSON = "EAP Band Arrival Zones.geojson"
BAND_JSON = "band.json"
BAND_FORMAT = "ndbreach/eap_band"
FV1_FOLDER = "FV1_check"
FV1_ARRIVAL_NAME = "Arrival FV1 check (hr).tif"
FV1_DIFF_NAME = "Arrival FV1 minus P50 (hr).tif"
TOL_HR = 0.25
TOL_FRAC = 0.15
SAME_HR = 0.1                # a median difference this small is "no material difference"
CONFIRM_SHARE = 0.8
MIN_COMPARE_CELLS = 20

CSV_FIELDS = ["band", "meaning", "depth_percentile", "velocity_percentile",
              "arrival_percentile", "extent_ac", "ac_ge_1ft", "ac_ge_3ft", "max_depth_ft",
              "structures_flooded", "structures_depth_ge_3ft", "road_km_flooded",
              "rail_km_flooded", "first_structure_arrival_hr", "median_structure_arrival_hr",
              "latest_arrival_hr", "hazard_class", "arrival_basis", "arrival_fv1_confirmed"]

BAND_NOTE = ("Each band is a cell-by-cell percentile over the finished runs, not one physical "
             "run. Depth and velocity count a dry run as 0. The P90 band pairs the 90th "
             "percentile depth with the 10th percentile arrival (deep and early: the "
             "conservative pair for warning time); the P10 band pairs the 10th percentile depth "
             "with the 90th percentile arrival. Arrival percentiles are over the runs that reach "
             "the arrival depth in the cell; a band's arrival is blank outside its extent (its "
             "depth below the arrival depth).")


# ----------------------------------------------------------------------------------------
# arrival basis
# ----------------------------------------------------------------------------------------
def arrival_basis(st):
    """{"scheme", "confirmed", "note"} for the study's engine and solver."""
    exe = getattr(st, "lisflood_exe", "")
    solver = getattr(st, "lisflood_solver", lfmod.SOLVER_ACC)
    if lfmod.is_gpu_fv(exe):
        return {"scheme": "Boann FV1", "confirmed": True,
                "note": "the study ran Boann FV1 (shock-capturing HLLC) at full resolution"}
    if lfmod.is_gpu_fv2(exe) or lfmod.is_gpu_dg2(exe):
        s = "Boann DG2" if lfmod.is_gpu_dg2(exe) else "Boann FV2"
        return {"scheme": s, "confirmed": True,
                "note": "the study ran {}, a full-resolution shock-capturing scheme (FV1, FV2 and "
                        "DG2 agree to about 1 % on the Soukup ravine)".format(s)}
    if not lfmod.is_inprocess(exe) and solver in (lfmod.SOLVER_FV2, lfmod.SOLVER_MWDG2) and \
            not getattr(st, "lisflood_sgc", False):
        s = "LISFLOOD-FP " + lfmod.SOLVER_SHORT.get(solver, solver)
        return {"scheme": s, "confirmed": True,
                "note": "the study ran {}, a shock-capturing scheme".format(s)}
    if lfmod.is_gpu_fvq(exe):
        # 3.139.0: FV1 on a quadtree: fine cells only where the ground needs them, so its arrival
        # stands for FV1's only once the Soukup quadtree gate (G6) has passed
        return {"scheme": "Boann FV1 on a quadtree", "confirmed": False,
                "note": "Boann FV1 on a quadtree runs coarser cells away from the channels and "
                        "keeps their arrival on the coarse cell; until the Soukup quadtree check "
                        "is done, use full-resolution FV1 arrival times for the EAP"}
    if lfmod.is_gpu_subfv(exe):
        return {"scheme": "Boann sub-grid FV", "confirmed": False,
                "note": "Boann sub-grid FV is shock-capturing but runs on coarse cells (the DEM "
                        "cell times the sub-grid factor) and keeps its arrival on the coarse cell, "
                        "so its arrival times are not full-resolution FV1. Use FV1 arrival times "
                        "for the EAP"}
    if lfmod.is_gpu_accq(exe):
        s = "Boann ACC on a quadtree"
    elif lfmod.is_gpu_subli(exe):
        s = "Boann sub-grid local inertial NIT (ACC family)"
    elif lfmod.is_gpu(exe):
        s = "Boann ACC"
    elif lfmod.is_builtin(exe):
        s = "built-in engine (ACC)"
    else:
        s = "LISFLOOD-FP " + lfmod.SOLVER_SHORT.get(solver, solver)
    return {"scheme": s, "confirmed": False,
            "note": "{} is not a full-resolution shock-capturing scheme: ACC-family schemes leave "
                    "out momentum advection and arrive early on steep, winding reaches (Soukup "
                    "Dam: 1-4 h early on the plain). Use FV1 arrival times for the EAP."
                    .format(s)}


def needs_fv1_check(st):
    return not arrival_basis(st)["confirmed"]


def fv1_cell_m(st, cell_m=None):
    """The FV1 check's cell size: the given one, else the study's coarse model cell (the DEM cell
    times the sub-grid factor for the sub-grid engines, which keep their arrival on that cell)."""
    if cell_m:
        return float(cell_m)
    cs = float(getattr(st, "cell_size_m", 10.0))
    exe = getattr(st, "lisflood_exe", "")
    if lfmod.is_gpu_subli(exe) or lfmod.is_gpu_subfv(exe):
        cs *= int(getattr(st, "user_subgrid_r", None) or 4)
    return cs


def fv1_settings(cst, cell_m):
    """Settings of the FV1 check run from a study run's settings (central sample)."""
    cst.lisflood_exe = lfmod.GPU_FV_EXE
    cst.lisflood_solver = lfmod.SOLVER_ACC       # in-process engines take no LISFLOOD-FP solver
    cst.lisflood_sgc = False
    cst.user_subgrid_r = None
    cst.user_subgrid_upwind = False
    cst.cell_size_m = float(cell_m)
    cst.grid_refine = False
    return cst


def resample_nearest(src_grid, src, dst_grid):
    """`src` (on src_grid) sampled at dst_grid's cell centres; NaN outside src."""
    src = np.asarray(src, dtype=np.float32)
    ys = dst_grid.y0 - (np.arange(dst_grid.ny) + 0.5) * dst_grid.dx
    xs = dst_grid.x0 + (np.arange(dst_grid.nx) + 0.5) * dst_grid.dx
    r = np.floor((src_grid.y0 - ys) / src_grid.dx).astype(np.int64)
    c = np.floor((xs - src_grid.x0) / src_grid.dx).astype(np.int64)
    rok = (r >= 0) & (r < src.shape[0])
    cok = (c >= 0) & (c < src.shape[1])
    out = np.full((dst_grid.ny, dst_grid.nx), np.nan, np.float32)
    rr, cc = np.clip(r, 0, src.shape[0] - 1), np.clip(c, 0, src.shape[1] - 1)
    vals = src[rr[:, None], cc[None, :]]
    out[:] = np.where(rok[:, None] & cok[None, :], vals, np.nan)
    return out


def compare_fv1(p50_arrival, p50_extent, fv1_arrival, tol_hr=TOL_HR, tol_frac=TOL_FRAC):
    """Cell-by-cell comparison of the P50 band arrival with the FV1 check arrival (hours) over
    the P50 band extent. Every P50 cell with an arrival counts: one the FV1 run never reaches
    counts as NOT within the tolerance (a slower or smaller FV1 flood must not confirm the
    study). Returns {"cells" (P50 cells with an arrival), "both_cells", "p50_only_cells",
    "fv1_reach_share", "within_share", "median_fv1_minus_p50_hr", "p90_abs_diff_hr",
    "tol_hr", "tol_frac", "confirmed"}; None when too few cells compare. The median and P90
    differences are over the cells both reach."""
    a = np.asarray(p50_arrival, dtype=np.float64)
    f = np.asarray(fv1_arrival, dtype=np.float64)
    ext = np.asarray(p50_extent, dtype=bool)
    cells = ext & np.isfinite(a)
    both = cells & np.isfinite(f)
    n, nb = int(cells.sum()), int(both.sum())
    if nb < MIN_COMPARE_CELLS:
        return None
    d = f[both] - a[both]
    tol = np.maximum(tol_hr, tol_frac * np.abs(f[both]))
    within = float(np.sum(np.abs(d) <= tol)) / float(n)
    return {"cells": n, "both_cells": nb, "p50_only_cells": n - nb,
            "fv1_reach_share": round(nb / float(n), 3), "within_share": round(within, 3),
            "median_fv1_minus_p50_hr": round(float(np.median(d)), 3),
            "p90_abs_diff_hr": round(float(np.percentile(np.abs(d), 90)), 3),
            "tol_hr": tol_hr, "tol_frac": tol_frac,
            "confirmed": within >= CONFIRM_SHARE}


def fv1_text(cmp_):
    if cmp_ is None:
        return "too few cells reached by both to compare"
    med = cmp_["median_fv1_minus_p50_hr"]
    way = ("no material median difference" if abs(med) <= SAME_HR else
           "FV1 arrives later than the study (the study is early, conservative for warning "
           "time)" if med > 0 else "FV1 arrives earlier than the study (the study is LATE: not "
           "conservative for warning time)")
    txt = ("{:.0%} of the {:,} P50 band cells within {:g} h or {:.0%} of the FV1 time; median "
           "FV1 minus P50 {:+.2f} h ({}); 90th percentile difference {:.2f} h".format(
               cmp_["within_share"], cmp_["cells"], cmp_["tol_hr"], cmp_["tol_frac"], med, way,
               cmp_["p90_abs_diff_hr"]))
    if cmp_.get("p50_only_cells"):
        txt += "; the FV1 run never reaches {:,} of them ({:.0%})".format(
            cmp_["p50_only_cells"], 1.0 - cmp_["fv1_reach_share"])
    return txt


# ----------------------------------------------------------------------------------------
# the bands
# ----------------------------------------------------------------------------------------
def clear_outputs(prob_folder):
    """Remove an earlier study's band products (table, GeoPackage, EAP_Bands folder), so a
    rerun with the bands off, or one that finishes no run, leaves no stale band behind (the
    Word report picks the table up)."""
    import shutil
    for name in (CSV_NAME, GPKG_NAME):
        try:
            os.remove(os.path.join(prob_folder, name))
        except OSError:
            pass
    shutil.rmtree(os.path.join(prob_folder, FOLDER), ignore_errors=True)


def band_arrays(stats, name, arrival_m, no_velocity=False):
    """SI arrays (m, m/s, hours; NaN = dry / not reached) of one band from blockwise_stats.
    no_velocity: no run wrote a velocity (a build with no .maxVc): the band velocity is all
    NaN, so its raster is left out and a Hazard classification refuses instead of reading the
    zeros the percentile of 'dry = 0' gives."""
    _n, _m, dq, aq = next(b for b in BANDS if b[0] == name)
    d = np.asarray(stats["depth"][dq], dtype=np.float32)
    v = np.asarray(stats["velocity_q"][dq], dtype=np.float32)
    a = np.asarray(stats["arrival_q"][aq], dtype=np.float32)
    wet = np.isfinite(d) & (d > 1e-4)
    ext = np.isfinite(d) & (d >= np.float32(arrival_m))
    return {"depth": np.where(wet, d, np.nan).astype(np.float32),
            "velocity": (np.full(d.shape, np.nan, np.float32) if no_velocity else
                         np.where(wet & np.isfinite(v), v, np.nan).astype(np.float32)),
            "arrival": np.where(ext, a, np.nan).astype(np.float32)}, ext


def _structure_arrivals(rec, grid, arrays, arrival_m):
    if rec is None or not len(rec):
        return None, None
    m = (rec.kind == impmod.KIND_STRUCTURE) & rec.in_bounds(grid.bounds)
    if not m.any():
        return None, None
    sub = rec.subset(m)
    d = sub.sample(grid, arrays["depth"])
    a = sub.sample(grid, arrays["arrival"])
    ok = np.isfinite(d) & (d >= arrival_m) & np.isfinite(a)
    if not ok.any():
        return None, None
    return round(float(np.min(a[ok])), 2), round(float(np.median(a[ok])), 2)


def _r(v, nd=1):
    return "" if v is None else round(float(v), nd)


def write_bands(out, st, dam, grid, writer, stats, classify=None, fv1=None, log=None,
                no_velocity=False):
    """Write the three bands (rasters, band.json, table, polygons); returns the band rows.
    `out` is the ProbabilisticResult (gets eap_* attributes). `fv1` is None or
    {"arrival": hours array on grid, "cell_m", "folder"} from the FV1 check run."""
    log = log or (lambda m: None)
    arrival_m = st.arrival_depth_ft * FT
    folder = os.path.join(out.folder, FOLDER)
    os.makedirs(folder, exist_ok=True)
    basis = arrival_basis(st)
    cell_ac = grid.dx ** 2 / ACRE
    rows, ext_feats, zone_feats = [], [], []
    crs = getattr(writer, "work_srs", None)
    band_arrays_by = {}
    for name, meaning, dq, aq in BANDS:
        arrays, ext = band_arrays(stats, name, arrival_m, no_velocity)
        band_arrays_by[name] = (arrays, ext)
        bf = os.path.join(folder, name)
        from . import probabilistic as probmod
        probmod.write_run_rasters(bf, grid, writer, arrays)
        d = arrays["depth"]
        row = {"band": name, "meaning": meaning, "depth_percentile": dq,
               "velocity_percentile": dq, "arrival_percentile": aq,
               "extent_ac": _r(ext.sum() * cell_ac),
               "ac_ge_1ft": _r((np.nan_to_num(d) >= FT).sum() * cell_ac),
               "ac_ge_3ft": _r((np.nan_to_num(d) >= 3 * FT).sum() * cell_ac),
               "max_depth_ft": _r(np.nanmax(d) / FT if np.isfinite(d).any() else 0.0, 2),
               "latest_arrival_hr": _r(np.nanmax(arrays["arrival"])
                                       if np.isfinite(arrays["arrival"]).any() else None, 2),
               "arrival_basis": basis["scheme"]}
        rec = st.receptors
        if rec is not None and len(rec):
            summ, _ = impmod.summarize(rec, grid, arrays, arrival_m)
            row.update({"structures_flooded": summ.get("structure", {}).get("flooded", 0),
                        "structures_depth_ge_3ft": summ.get("structure", {}).get(
                            "depth_ge_3ft", 0),
                        "road_km_flooded": summ.get("road", {}).get("flooded", 0.0),
                        "rail_km_flooded": summ.get("rail", {}).get("flooded", 0.0)})
            first, med = _structure_arrivals(rec, grid, arrays, arrival_m)
            row["first_structure_arrival_hr"] = "" if first is None else first
            row["median_structure_arrival_hr"] = "" if med is None else med
        if classify is not None:
            try:
                row["hazard_class"] = classify(bf)
            except Exception as e:              # the classification is an extra
                row["hazard_class"] = "error: {}".format(str(e)[:80])
        else:
            row["hazard_class"] = "not classified (turn on Classify)"
        rows.append(row)
        # polygons
        polys = products.mask_polygons(grid, ext, min_cells=4, simplify=0.8)
        if polys:
            props = {"dam_id": dam.dam_id, "band": name, "meaning": meaning,
                     "acres": round(sum(products.polygon_area_m2(p) for p in polys) / ACRE, 1),
                     "arrival_depth_ft": st.arrival_depth_ft}
            ext_feats.append((polys, props))
        a = arrays["arrival"]
        for h in getattr(st, "arrival_contours_hr", ()) or ():
            mk = np.isfinite(a) & (a <= h)
            zp = products.mask_polygons(grid, mk, min_cells=4, simplify=1.0)
            if zp:
                zone_feats.append((zp, {"dam_id": dam.dam_id, "band": name,
                                        "hours_after_breach": float(h)}))
    # FV1 confirmation
    fv1_cmp = None
    out.eap_fv1_ran = bool(fv1 is not None and fv1.get("arrival") is not None)
    out.eap_fv1_clock_short = bool(fv1 and fv1.get("clock_too_short"))
    if basis["confirmed"]:
        conf = "yes (study engine)"
    elif fv1 is not None and fv1.get("arrival") is not None:
        p50a, p50e = band_arrays_by["P50"][0]["arrival"], band_arrays_by["P50"][1]
        fv1_cmp = compare_fv1(p50a, p50e, fv1["arrival"])
        fa = np.asarray(fv1["arrival"], dtype=np.float64)
        p = os.path.join(folder, FV1_ARRIVAL_NAME)
        writer(grid.like(fa, np.nan), p)
        out.rasters[os.path.join(FOLDER, FV1_ARRIVAL_NAME)] = p
        diff = np.where(p50e & np.isfinite(fa) & np.isfinite(p50a), fa - p50a, np.nan)
        p = os.path.join(folder, FV1_DIFF_NAME)
        writer(grid.like(diff, np.nan), p)
        out.rasters[os.path.join(FOLDER, FV1_DIFF_NAME)] = p
        if fv1_cmp is not None:
            fv1_cmp["clock_too_short"] = out.eap_fv1_clock_short
        if fv1_cmp is None:
            conf = "no (FV1 check: too few cells to compare)"
        elif fv1_cmp["confirmed"]:
            conf = "yes (FV1 check)"
        else:
            conf = "no (FV1 check differs)"
    elif fv1 is not None and fv1.get("error"):
        conf = "no (FV1 check failed)"
    else:
        conf = "no (ACC-family, not checked)"
    for r in rows:
        r["arrival_fv1_confirmed"] = conf
    # band.json (after the comparison so it carries the verdict)
    for r in rows:
        meta = {"format": BAND_FORMAT, "format_version": 1,
                "tool": "ND Dam Breach Runner " + workflow.VERSION,
                "created": datetime.datetime.now().isoformat(timespec="seconds"),
                "dam_id": dam.dam_id, "band": r["band"], "meaning": r["meaning"],
                "depth_percentile": r["depth_percentile"],
                "velocity_percentile": r["velocity_percentile"],
                "arrival_percentile": r["arrival_percentile"], "runs": out.completed,
                "seed": out.seed, "rasters": {k: workflow.FINAL_NAMES[k]
                                              for k in ("depth", "velocity", "arrival")},
                "units": {"depth": "ft", "velocity": "ft/s",
                          "arrival": "hours after breach initiation"},
                "arrival_depth_ft": st.arrival_depth_ft, "scenario": st.scenario,
                "arrival_basis": basis, "arrival_fv1_confirmed": r["arrival_fv1_confirmed"],
                "fv1_check": fv1_cmp, "hazard_class": r.get("hazard_class"),
                "note": BAND_NOTE}
        with open(os.path.join(folder, r["band"], BAND_JSON), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
    # table
    import csv
    out.eap_bands_csv = os.path.join(out.folder, CSV_NAME)
    with open(out.eap_bands_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    # polygons: GeoPackage when OGR is there, GeoJSON always
    out.eap_vectors = {}
    if ext_feats:
        p = os.path.join(folder, EXTENT_GEOJSON)
        products.write_geojson(p, [products.geojson_polygons(pl, pr) for pl, pr in ext_feats],
                               crs)
        out.eap_vectors["extents"] = p
    if zone_feats:
        p = os.path.join(folder, ZONES_GEOJSON)
        products.write_geojson(p, [products.geojson_polygons(pl, pr) for pl, pr in zone_feats],
                               crs)
        out.eap_vectors["arrival_zones"] = p
    if ext_feats or zone_feats:
        layers = {}
        if ext_feats:
            layers["eap_band_extent"] = ("polygon", ext_feats)
        if zone_feats:
            layers["eap_band_arrival_zones"] = ("polygon", zone_feats)
        try:
            g = products.write_gpkg(os.path.join(out.folder, GPKG_NAME), layers, crs)
        except Exception as e:                  # GeoJSON is there either way
            g = None
            log("EAP band GeoPackage not written: {}".format(e))
        if g:
            out.eap_vectors["gpkg"] = g
    out.eap_bands = rows
    out.eap_bands_folder = folder
    out.eap_basis = basis
    out.eap_fv1 = fv1_cmp
    out.eap_fv1_confirmed = conf
    return rows


def report_md(out, st):
    """The 'EAP uncertainty bands' section of Probabilistic_Report.md (list of lines)."""
    rows = getattr(out, "eap_bands", None)
    if not rows:
        return []
    basis = out.eap_basis
    md = ["## EAP uncertainty bands", "",
          "Three flood maps from the spread over the runs, for the EAP inundation map and "
          "notification table. Use the P90 band for the inundation boundary and the first "
          "warning times; the P10 and P50 bands show how much the breach and roughness "
          "uncertainty moves them.", "",
          "| Band | Extent ac | Ac >= 1 ft | Ac >= 3 ft | Max depth ft | Structures | "
          "Structures >= 3 ft | Road km | Rail km | First arrival at a structure hr | Median "
          "hr | Class | Arrival FV1-confirmed |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append("| {} {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            r["band"], r["meaning"].split(":")[0], r["extent_ac"], r["ac_ge_1ft"],
            r["ac_ge_3ft"], r["max_depth_ft"], r.get("structures_flooded", ""),
            r.get("structures_depth_ge_3ft", ""), r.get("road_km_flooded", ""),
            r.get("rail_km_flooded", ""), r.get("first_structure_arrival_hr", ""),
            r.get("median_structure_arrival_hr", ""), r.get("hazard_class", ""),
            r.get("arrival_fv1_confirmed", "")))
    cls = [r.get("hazard_class") for r in rows if r.get("hazard_class") and not str(
        r["hazard_class"]).startswith(("error:", "not classified"))]
    md.append("")
    if len(set(cls)) > 1:
        md.append("- CHANGES THE HAZARD CLASS across the bands: " + ", ".join(
            "{} {}".format(r["band"], r["hazard_class"]) for r in rows) + ".")
    elif cls:
        md.append("- The hazard class is {} in every band.".format(cls[0]))
    md.append("- Arrival basis: {}.".format(basis["note"].rstrip(".")))
    if getattr(out, "eap_fv1_ran", False) and out.eap_fv1 is None:
        md.append("- FV1 check (one Boann FV1 run of the central breach, {:g} m cells): {}. "
                  "Verdict: {}. Check the FV1 run in {} and the P50 band before using these "
                  "times in an EAP.".format(getattr(out, "eap_fv1_cell_m", 0) or 0,
                                            fv1_text(None), out.eap_fv1_confirmed, FV1_FOLDER))
    elif out.eap_fv1 is not None:
        md.append("- FV1 check (one Boann FV1 run of the central breach, {:g} m cells): {}. "
                  "Verdict: {}.".format(getattr(out, "eap_fv1_cell_m", 0) or 0,
                                        fv1_text(out.eap_fv1), out.eap_fv1_confirmed))
        if out.eap_fv1.get("clock_too_short"):
            md.append("- The FV1 run was still spreading at the end of the study's clock, so it "
                      "may not reach the far end of the P50 band: rerun the study with a longer "
                      "simulation duration before reading a 'no' here as ACC being early.")
        if out.eap_fv1["median_fv1_minus_p50_hr"] > SAME_HR and not out.eap_fv1["confirmed"]:
            md.append("- The study's arrivals are EARLIER than FV1. For the EAP timing table "
                      "use the FV1 check arrival ({}) or rerun the study with FV1; the "
                      "study's early arrivals are conservative for warning time but overstate "
                      "how fast the flood moves.".format(FV1_ARRIVAL_NAME))
    elif not basis["confirmed"]:
        md.append("- Arrivals are NOT FV1-confirmed{}. Rerun with the FV1 check on, or run the "
                  "study with Boann FV1, before using these times in an EAP.".format(
                      " (the FV1 check failed: {})".format(getattr(out, "eap_fv1_error", ""))
                      if getattr(out, "eap_fv1_error", "") else ""))
    ff = getattr(out, "eap_fast_flow", None)
    if ff and ff.get("flagged"):
        md.append("- The base run's ACC fast-flow check is flagged ({:.0%} of the main flow path "
                  "at Froude 0.8 or more): expect ACC arrivals to be early on this site."
                  .format(ff.get("share", 0)))
    md += ["- " + BAND_NOTE,
           "- Files: {} (table), {} (Depth (Max).tif ft, Velocity (Max).tif ft/s, Arrival "
           "Time.tif hours and band.json per band; ND Dam Hazard classifies these folders){}."
           .format(out.eap_bands_csv, out.eap_bands_folder,
                   "; polygons " + ", ".join(sorted(out.eap_vectors.values()))
                   if out.eap_vectors else ""), ""]
    return md
