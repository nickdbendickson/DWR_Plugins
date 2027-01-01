#!/usr/bin/env python3
"""ND Dam Breach Runner from a terminal: no QGIS needed.

    python3 ndbreach_cli.py template > config.json     a starting configuration
    python3 ndbreach_cli.py check                      find and test LISFLOOD-FP and ANUGA
    python3 ndbreach_cli.py preflight config.json      the solve gate, before any flood
    python3 ndbreach_cli.py preflight config.json --json
    python3 ndbreach_cli.py hydrograph config.json     breach hydrograph only
    python3 ndbreach_cli.py estimate config.json       time a test flood, estimate the run
    python3 ndbreach_cli.py run config.json            one dam, the same outputs as in QGIS
    python3 ndbreach_cli.py batch dams.csv config.json a table of dams (--workers N: N at a time)
    python3 ndbreach_cli.py selftest                   what works on this computer
    python3 ndbreach_cli.py culvert-precheck --dam-folder DIR --out OUT
                                                       culvert inverts vs the fine ground
    python3 ndbreach_cli.py culvert-prep --structures S.gpkg --fine-dem DEM.vrt --output S_prep.gpkg
                                                       a corrected copy (big changes flagged)
    python3 ndbreach_cli.py hecras-reexport DAM_FOLDER [--out DIR]
                                                       HEC-RAS rasters again from the .p01.hdf
                                                       and the terrain (no model run)
    python3 ndbreach_cli.py hecras-qa PLAN.p01.hdf [--out DIR]
                                                       read-only HEC-RAS QA of a finished plan

Run it with any Python that has numpy. GeoTIFF and other GDAL-readable DEMs need GDAL's Python
bindings (`osgeo`), which QGIS's own Python has:

    /Applications/QGIS-LTR.app/Contents/MacOS/bin/python3 ndbreach_cli.py run config.json

Without GDAL the DEM can be an ESRI ASCII grid (.asc), read by the plugin's own reader, and the
rasters are written as ESRI ASCII grids (`Depth (Max).asc`, ...) instead of GeoTIFFs.

The configuration is one JSON file (`template` writes all keys). Relative paths in it are
relative to the file. Keys that start with an underscore are ignored, null means "not set".

  dem        path, z_units (auto|feet|us_feet|meters; feet_tag_wrong|us_feet_tag_wrong|
             meters_tag_wrong: that unit although the raster's unit tag says otherwise),
             crs (ASCII DEMs), work_crs, reader,
             resample (GDAL name, e.g. average; null = NDBREACH_DEM_RESAMPLE, else average)
  dam        dam_id, name, point [x, y], inflow_point and breach_point (where the breach
             starts on the crest; not moved to mid-crest) in the DEM's CRS, and the fields of
             breach.DamData (dam_height_ft, storage_top_acft, top_of_dam_ft, ...); the short
             names id, height_ft, storage_acft, top_ft, area_ac, pmf_ft, bottom_ft also work
  breach     method, user_csv, overrides (BreachOverrides fields: avg_width_ft, ...)
  scenario   type (sunny|flood|flood_no_breach|per_dam), inflow_csv, spillway_csv,
             normal_pool_ft, trigger, trigger_value, baseline_csv, baseline, incr_thresholds_ft;
             start_pool (top|normal|stated) + start_wse_ft for a sunny day that does not start
             at the top of dam; aux_crest_ft, aux_length_ft, aux_c: auxiliary spillway weir
  layers     GeoJSON files: receptor_points/roads/rail, structures (culverts, bridges, notches),
             user_culverts (optional; GeoJSON, CSV or GeoPackage; empty = off),
             channels, ponds, refine_lines, gauges, breaklines (Boann), and their options;
             vector_crs
  manning    n, raster, nlcd, nlcd_n
  model      tier, cell_size_m, threads, lisflood_exe, anuga_python and the other run settings
  output     folder, keep_model_files, products, resume
  batch      x_field, y_field, crs, fields (F_* -> column), skip_done

For the flood scenario a dam's folder `<output.folder>/<dam id>/inputs/` may hold pmf_inflow.csv,
spillway_rating.csv, baseline_outflow.csv and breach_hydrograph.csv, exactly as for the QGIS
tools; those files win over the paths in the configuration.

Exit status: 0 done, 1 a run or model failed, 2 bad input or usage, 3 a batch finished but some
dams failed, 130 cancelled (Ctrl-C once stops the model within a second or so).
"""
import argparse
import csv
import dataclasses
import difflib
import importlib
import importlib.util
import json
import math
import os
import re
import signal
import sys
import tempfile
import time
import traceback

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CliError(Exception):
    """Bad input: reported as `ndbreach: error: ...`, exit status 2."""


def _fail_import(e):
    sys.stderr.write("ndbreach: error: cannot load the plugin's core modules from {}: {}: {}\n"
                     "(numpy is required)\n".format(PLUGIN_DIR, type(e).__name__, e))
    sys.exit(2)


def _bootstrap():
    """Import the plugin folder as a package whatever the folder is called; the package's
    __init__ only defines classFactory, so QGIS is not needed."""
    name = "nd_breach_runner"
    mod = sys.modules.get(name)
    here = os.path.realpath(PLUGIN_DIR)
    # Core 1.0.0: the plugin's damsuite is a shim onto the DamSafety_Core plugin, installed next
    # to this one (python/plugins/, or the DWR_Plugins checkout): make its parent importable
    parent = os.path.dirname(here)
    if os.path.isdir(os.path.join(parent, "DamSafety_Core")) and parent not in sys.path:
        sys.path.append(parent)
    if mod is not None and os.path.realpath(os.path.dirname(
            getattr(mod, "__file__", "") or "")) == here:
        return name
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(PLUGIN_DIR, "__init__.py"), submodule_search_locations=[PLUGIN_DIR])
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return name


try:
    import numpy as np
    PKG = _bootstrap()
    brmod = importlib.import_module(PKG + ".core.breach")
    floodmod = importlib.import_module(PKG + ".core.flood")
    impmod = importlib.import_module(PKG + ".core.impacts")
    structmod = importlib.import_module(PKG + ".core.structures")
    bsnap = importlib.import_module(PKG + ".core.bridge_snap")
    condmod = importlib.import_module(PKG + ".core.conditioning")
    nd_data = importlib.import_module(PKG + ".core.nd_data")
    estmod = importlib.import_module(PKG + ".core.estimate")
    workflow = importlib.import_module(PKG + ".core.workflow")
    lfmod = importlib.import_module(PKG + ".core.lisflood")
    anmod = importlib.import_module(PKG + ".core.anuga_model")
    gdal_io = importlib.import_module(PKG + ".core.gdal_io")
    grid_mod = importlib.import_module(PKG + ".core.grid")
    units = importlib.import_module(PKG + ".core.units")
    bworkers = importlib.import_module(PKG + ".core.batch_workers")      # 3.20.0
    dwr_lines = importlib.import_module(PKG + ".core.dwr_lines")         # 3.20.13
    sflags = importlib.import_module(PKG + ".damsuite.structure_flags")
except Exception as _e:              # pragma: no cover
    _fail_import(_e)

Grid = grid_mod.Grid
FT, MILE = units.FT, units.MILE

# what the QGIS batch tool writes (algorithms.BATCH_FIELDS); keep in step
BATCH_FIELDS = ("Dam", "Folder", "Status", "Scenario", "Final_Model", "Peak_Breach_cfs",
                "Storage_At_Failure_acft", "Flooded_ac", "Max_Depth_ft", "Max_Velocity_fps",
                "Latest_Arrival_hr", "Receptors_Flooded", "Runs", "Domain_mi", "Minutes",
                "Warnings", "Message", "Structure_Flag", "Hazard_Of_Record",
                # v3.10.27 (#91): appended after 3.10.23's flag columns, so the columns above keep their places
                "Flooded_ge_0_1ft_ac", "Flooded_ge_1ft_ac", "Flooded_ge_2ft_ac",
                "Velocity_P95_fps", "Velocity_P99_fps", "Max_Velocity_Depth_ft",
                "Flooded_Masked_ac", "Flooded_ge_1ft_Masked_ac",
                # 3.20.11: appended, so the columns above keep their places
                "Dam_Point_Check",
                # 3.20.13: appended - the dam's DWR dam line (core/dwr_lines.py)
                "Dam_Line")


def _batch_metrics(s):
    """v3.10.27 (#91): the appended batch columns from a run summary ("" when absent)."""
    keys = (("Flooded_ge_0_1ft_ac", "flooded_acres_ge_0_1ft"),
            ("Flooded_ge_1ft_ac", "flooded_acres_ge_1ft"),
            ("Flooded_ge_2ft_ac", "flooded_acres_ge_2ft"),
            ("Velocity_P95_fps", "velocity_p95_fps"), ("Velocity_P99_fps", "velocity_p99_fps"),
            ("Max_Velocity_Depth_ft", "max_velocity_depth_ft"),
            ("Flooded_Masked_ac", "flooded_acres_masked"),
            ("Flooded_ge_1ft_Masked_ac", "flooded_acres_ge_1ft_masked"))
    return {col: ("" if s.get(k) is None else s.get(k)) for col, k in keys}
# columns of the dams table -> what the batch tool calls them (algorithms.BATCH_FIELD_KEYS)
BATCH_FIELD_KEYS = ("F_ID", "F_NAME", "F_HEIGHT", "F_STORAGE", "F_TOP", "F_AREA", "F_PMF",
                    "F_BOTTOM", "F_CREST", "F_US", "F_DS", "F_LENGTH", "F_POOL", "F_DATUM")
BATCH_TO_DAM = {"F_ID": "dam_id", "F_NAME": "name", "F_HEIGHT": "dam_height_ft",
                "F_STORAGE": "storage_top_acft", "F_TOP": "top_of_dam_ft",
                "F_AREA": "surface_area_top_ac", "F_PMF": "pmf_max_wse_ft",
                "F_BOTTOM": "breach_bottom_ft", "F_CREST": "crest_width_ft",
                "F_US": "us_slope_h", "F_DS": "ds_slope_h", "F_LENGTH": "crest_length_ft"}
X_NAMES = ("x", "xcoord", "x_coord", "pointx", "point_x", "easting", "east", "longitude",
           "long", "lon", "lng")
Y_NAMES = ("y", "ycoord", "y_coord", "pointy", "point_y", "northing", "north", "latitude",
           "lat")

# structure attribute names (algorithms.STRUCT_FIELD_SYNONYMS); keep in step
STRUCT_FIELD_SYNONYMS = {
    "S_KIND": ("type", "kind", "structure_type", "structtype"),
    "S_WIDTH": ("width", "span", "width_ft", "diameter", "dia", "span_ft"),
    "S_HEIGHT": ("height", "rise", "height_ft", "rise_ft"),
    "S_BARRELS": ("barrels", "n_barrels", "num_barrels", "cells"),
    "S_SHAPE": ("shape", "culvert_shape"),
    "S_INV_UP": ("invert_up", "inv_up", "upstream_invert", "invert_us"),
    "S_INV_DN": ("invert_dn", "inv_dn", "downstream_invert", "invert_ds"),
    "S_NAME": ("name", "id", "structure_id", "label"),
}
STRUCT_KEYS = tuple(STRUCT_FIELD_SYNONYMS)
STRUCT_KINDS = (structmod.KIND_CULVERT, structmod.KIND_BRIDGE, structmod.KIND_NOTCH)

DAM_ALIASES = {"id": "dam_id", "height_ft": "dam_height_ft", "storage_acft": "storage_top_acft",
               "top_ft": "top_of_dam_ft", "area_ac": "surface_area_top_ac",
               "pmf_ft": "pmf_max_wse_ft", "bottom_ft": "breach_bottom_ft"}
TIER_ALIASES = {"both": workflow.TIER_BOTH, "anuga": workflow.TIER_BOTH,
                "lisflood-only": workflow.TIER_LISFLOOD, "lisflood_only": workflow.TIER_LISFLOOD,
                "hecras": workflow.TIER_HECRAS}
SCENARIO_TYPES = (workflow.SCENARIO_SUNNY, workflow.SCENARIO_FLOOD, "per_dam",
                  workflow.SCENARIO_FLOOD_NO_BREACH)        # 3.19.0, appended
READERS = ("auto", "gdal", "asc")

# --------------------------------------------------------------------------------------
# the configuration file: sections, keys, and what each value must be
# --------------------------------------------------------------------------------------
# spec: ("num", min, max) ("int", min, max) ("bool",) ("str",) ("path",) ("nums",)
#       ("enum", choices) ("point",) ("dict",) ("any",)
MODEL_KEYS = {
    "tier": ("tier", ("enum", workflow.TIERS)),
    "cell_size_m": ("cell_size_m", ("num", 1.0, None)),
    "arrival_depth_ft": ("arrival_depth_ft", ("num", 0.01, None)),
    "edge_tolerance_ft": ("edge_tolerance_ft", ("num", 0.01, None)),
    "outflow_extend_pct": ("outflow_extend_pct", ("num", 0.0, 100.0)),   # Grok audit 3.1
    "initial_length_mi": ("initial_length_mi", ("num", 0.25, None)),
    "half_width_mi": ("half_width_mi", ("num", 0.1, None)),
    "expand_step_mi": ("expand_step_mi", ("num", 0.1, None)),
    # 3.167.0: first domain from the breach volume when initial_length_mi / half_width_mi are left
    # out (or null); growth in proportion to the volume that left through the edge
    "first_domain_depth_ft": ("first_domain_depth_ft", ("num", 0.01, None)),
    "proportional_growth": ("proportional_growth", ("bool",)),
    "expand_max_step_factor": ("expand_max_step_factor", ("num", 1.0, None)),
    "max_extent_mi": ("max_extent_mi", ("num", 1.0, None)),
    "qa_maps": ("qa_maps", ("enum", ("off", "inflow", "inflow+depth"))),
    "qa_basemap": ("qa_basemap", ("enum", ("auto", "imagery", "hillshade"))),
    "qa_basemap_labels": ("qa_basemap_labels", ("bool",)),
    "reservoir_carve": ("reservoir_carve", ("enum", ("off", "auto", "on"))),
    "reservoir_bed": ("reservoir_bed", ("enum", ("bowl", "valley"))),          # 3.113.0
    "reservoir_water": ("reservoir_water", ("path",)),
    "max_iterations": ("max_iterations", ("int", 1, None)),
    "sim_time_hr": ("sim_time_hr", ("num", 0.0, None)),
    # 3.122.0 (D48): the dialog's "Longest simulated time" (DURATION_MAX_HR). 0 or null = the
    # built-in cap (workflow.MAX_SIM_S, 336 h). Left out of a config = the dialog's 96 h
    # (see build_settings). The dialog's first domain is 4 mi; left out, that is used too.
    "sim_max_hr": ("sim_max_hr", ("num", 0.0, None)),
    "threads": ("threads", ("int", 0, None)),
    "lisflood_exe": ("lisflood_exe", ("path",)),
    "anuga_python": ("anuga_python", ("path",)),
    "anuga_fine_area_m2": ("anuga_fine_area_m2", ("num", 1.0, None)),
    "anuga_coarse_area_m2": ("anuga_coarse_area_m2", ("num", 1.0, None)),
    "anuga_near_field_mi": ("anuga_near_field_mi", ("num", 0.0, None)),
    "anuga_buffer_m": ("anuga_buffer_m", ("num", 0.0, None)),
    "arrival_contours_hr": ("arrival_contours_hr", ("nums",)),
    # 3.12.0: the datum of the dam elevations (algorithms.ELEV_DATUMS; core/vdatum_run.py)
    "elev_datum": ("elev_datum", ("enum", ("auto", "NAVD88", "NGVD29", "local"))),
    # 3.15.0
    "crest_burn": ("crest_burn", ("bool",)),
    "crest_burn_dem": ("crest_burn_dem", ("path",)),
    "grid_refine": ("grid_refine", ("bool",)),
    "grid_check_cell_m": ("grid_check_cell_m", ("num", 0.0, None)),
    # 3.20.11: the dam point checked on the DEM (core/dam_point_check.py)
    "dam_point_check": ("dam_point_check", ("enum", ("off", "warn", "move"))),
    # 3.169.0: where the breach goes on a dam line: midcrest (the length midpoint), toe (opposite
    # the toe inflow: the maximum section) or highest (the highest crest on the line); 3.192.0:
    # main (default), the main embankment's mid-crest (the maximum section, as toe)
    "breach_site": ("breach_site", ("enum", ("main", "midcrest", "toe", "highest"))),
    # 3.192.0: the dam line moved onto the crest ridge within this many metres (0 = as drawn)
    "dam_line_ridge_snap_m": ("dam_line_ridge_snap_m", ("num", 0.0, None)),
    # 3.16.0: ACC (default), FV2, MWDG2 (any case); NDBREACH_LISFLOOD_SOLVER sets the default
    "lisflood_solver": ("lisflood_solver", ("str",)),
    "lisflood_limit_slopes": ("lisflood_limit_slopes", ("bool",)),
    # 3.49.0: Boann sub-grid FV (gpu-subfv) coarsening factor r, 1-8 (the run tool's SUBGRID_R).
    # Left out = the engine's own default (4). Only that engine reads it.
    "subgrid_r": ("user_subgrid_r", ("int", 1, 8)),
    # 3.79.0: Boann sub-grid local inertial (gpu-subli) only: the paper's upwind flux weighting
    # (Devi & Kuiry 2024 Eq. 7-8). Off unless set; it reads deep on reaches that cross the grid.
    "subgrid_upwind": ("user_subgrid_upwind", ("bool",)),
    # 3.88.0: the flood solver's Courant number and the ACC scheme's theta (the run tool's CFL and
    # THETA). Left out = each engine's own (CFL 0.6 for the ACC family since 3.105.0 / Boann 8.0.0,
    # theta 1 for ACC). A smaller CFL is a smaller time step: the cure for a run whose peak water
    # surface checkerboards.
    "cfl": ("user_cfl", ("num", 0.05, 1.0)),
    "theta": ("user_theta", ("num", 0.05, 1.0)),
    # 3.188.0: the numbers a Boann engine computes in (Boann 16.1.0). Left out = the environment's
    # DAMSAFETY_MF_PRECISION, else each solver's own (auto)
    "boann_precision": ("boann_precision", ("enum", ("auto", "single", "double"))),
    # 3.112.0: when the ACC fast-flow check flags a Boann ACC (gpu) or sub-grid local-inertial
    # (gpu-subli) run - fast, steep flow, where ACC holds too little water and arrives early -
    # run the dam again with Boann FV1 on steep_fv1_cell_m cells (4 m; the run's own cell when
    # that is coarser) and keep that run as the record. Off by default.
    "steep_fv1": ("steep_fv1", ("bool",)),
    # 3.136.0: the "Final run (EAP)" preset (workflow.apply_final_run): Boann FV1 on 4 m cells,
    # or the model cell when finer; overrides lisflood_exe. Off by default.
    "final_run": ("final_run", ("bool",)),
    # 3.147.0: a storm on the model grid (core/storm_grid.py; Boann engines only): a CSV of
    # hour, mm/h or a .rain file, and Boann's losses as a table (method, cn, texture, saturation,
    # runon, recovery_hours, frozen, frozen_cap_mm, frozen_until_hr, snowmelt, swe_mm, words)
    "storm_rain": ("storm_rain", ("path",)),
    # 3.153.0: Boann breaklines (layers.breaklines): the crest raster (a finer terrain such as
    # 1 m lidar; null = the run's DEM), its elevation unit, and the transect width (m, default 8)
    "breakline_dem": ("breakline_dem", ("path",)),
    "breakline_dem_z": ("breakline_dem_z", ("enum", gdal_io.Z_CHOICES)),
    "breakline_width_m": ("breakline_width_m", ("num", 0.0, 100.0)),
    "storm_losses": ("storm_losses", ("dict",)),
    "steep_fv1_cell_m": ("steep_fv1_cell_m", ("num", 0.5, None)),
    # 3.26.0: LISFLOOD-FP sub-grid river channels (core/sgc.py; ACC only, off by default)
    "lisflood_sgc": ("lisflood_sgc", ("bool",)),
    "sgc_min_area_km2": ("sgc_min_area_km2", ("num", 0.01, None)),
    "sgc_upstream_sqmi": ("sgc_upstream_sqmi", ("num", 0.0, None)),
    "sgc_channel_n": ("sgc_channel_n", ("num", 0.005, 0.5)),
    "sgc_start": ("sgc_start", ("enum", ("auto", "empty", "full"))),
    "sgc_curve": ("sgc_curve", ("nums",)),
    # 3.35.0: closed depressions start this share full (core/pothole_fill.py; 0 = dry)
    "pothole_start_fill": ("pothole_start_fill", ("num", 0.0, 1.0)),
    # peak depth x velocity raster (Boann .maxDV -> "D x V (Max).tif", ft2/s). Off: no raster,
    # and the checkpoint key is unchanged because the flood is the same.
    "write_peak_dv": ("write_peak_dv", ("bool",)),
    # the dam and a full reservoir on the grid, a notch lowered into the bed. Off: the
    # hydrograph is injected and the checkpoint key is unchanged.
    "breach_in_terrain": ("breach_in_terrain", ("bool",)),
    # audit P2 (3.16.9): wall-clock limits (s; 0 = automatic) and this computer's LISFLOOD-FP
    # speed (cell-seconds per wall second, from `estimate`), which the automatic limit uses
    "max_wall_s": ("max_wall_s", ("num", 0.0, None)),
    "max_total_wall_s": ("max_total_wall_s", ("num", 0.0, None)),
    "lisflood_rate": ("lisflood_rate", ("num", 0.0, None)),
    # 3.208.0: match distance for user vs inventory culverts (help already named this key)
    "culvert_match_m": ("culvert_match_m", ("num", 1.0, None)),
}
SECTIONS = {
    "dem": {"path": ("path",), "z_units": ("enum", gdal_io.Z_CHOICES), "crs": ("str",),
            "work_crs": ("str",), "reader": ("enum", READERS),
            "resample": ("enum", gdal_io.RESAMPLE_METHODS)},
    "breach": {"method": ("enum", brmod.METHODS), "user_csv": ("path",), "overrides": ("dict",)},
    "scenario": {"type": ("enum", SCENARIO_TYPES), "inflow_csv": ("path",),
                 "spillway_csv": ("path",), "normal_pool_ft": ("num", None, None),
                 "trigger": ("enum", floodmod.TRIGGERS), "trigger_value": ("num", None, None),
                 "baseline_csv": ("path",), "baseline": ("bool",),
                 "incr_thresholds_ft": ("nums",),
                 # 3.19.0: sunny-day starting pool and the auxiliary spillway weir
                 "start_pool": ("enum", brmod.START_POOLS), "start_wse_ft": ("num", None, None),
                 "aux_crest_ft": ("num", None, None), "aux_length_ft": ("num", 0.0, None),
                 "aux_c": ("num", 0.1, 4.5)},
    "layers": {"receptor_points": ("path",), "receptor_roads": ("path",),
               "receptor_rail": ("path",), "lookahead_mi": ("num", 0.1, None),
               "structures": ("path",), "structure_fields": ("dict",),
               "structure_defaults": ("dict",), "user_culverts": ("path",),
               "channels": ("path",),
               "channel_width_ft": ("num", 1.0, None), "channel_depth_ft": ("num", 0.0, None),
               "ponds": ("path",), "pond_depth_ft": ("num", 0.1, None),
               "refine_lines": ("path",), "gauges": ("path",), "gauge_name_field": ("str",),
               "vector_crs": ("str",), "dam_lines": ("path",), "breaklines": ("path",)},
    "manning": {"n": ("num", 0.005, 1.0), "raster": ("path",), "nlcd": ("path",),
                "nlcd_n": ("any",),
                # 3.148.0 (HEC TD-39): rougher ground just below the dam (1 = off)
                "near_dam_factor": ("num", 1.0, 3.0), "near_dam_full_ft": ("num", 0.0, 50000.0),
                "near_dam_end_ft": ("num", 0.0, 100000.0)},
    "model": dict((k, v[1]) for k, v in MODEL_KEYS.items()),
    "output": {"folder": ("path",), "keep_model_files": ("bool",), "products": ("bool",),
               "resume": ("bool",)},
    "batch": {"x_field": ("str",), "y_field": ("str",), "crs": ("str",), "fields": ("dict",),
              "skip_done": ("bool",), "use_dwr_lines": ("bool",),
              "structure_id_field": ("str",)},
}
# 3.135.0: model keys the Runner no longer offers. A configuration that still sets one runs on:
# the key is skipped with a note on stderr. Boann 9.0.0's ACC engine already ignored both words.
RETIRED_MODEL_KEYS = {
    "source_cfl": "Boann's ACC time step always counts each inflow cell's water (Boann 9.0.0)",
    "acc_advection": "Boann's ACC engine has no advection term (Boann 9.0.0); for steep, winding "
                     "reaches use FV1 (model.steep_fv1 or the gpu-fv engine)",
}
DAM_KEYS = tuple(f.name for f in dataclasses.fields(brmod.DamData))
OVERRIDE_KEYS = tuple(f.name for f in dataclasses.fields(brmod.BreachOverrides))
TOP_KEYS = ("dem", "dam", "breach", "scenario", "layers", "manning", "model", "output", "batch")


def _suggest(word, choices):
    m = difflib.get_close_matches(str(word), list(choices), n=1, cutoff=0.6)
    return " (did you mean '{}'?)".format(m[0]) if m else ""


def _num_ok(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check_value(where, value, spec):
    """Validated value (None for null)."""
    if value is None:
        return None
    kind = spec[0]
    if kind in ("num", "int"):
        if not _num_ok(value):
            raise CliError("{} must be a number, not {!r}".format(where, value))
        if kind == "int" and int(value) != value:
            raise CliError("{} must be a whole number, not {!r}".format(where, value))
        lo, hi = spec[1], spec[2]
        if lo is not None and value < lo:
            raise CliError("{} must be at least {:g}, not {:g}".format(where, lo, value))
        if hi is not None and value > hi:
            raise CliError("{} must be at most {:g}, not {:g}".format(where, hi, value))
        return int(value) if kind == "int" else float(value)
    if kind == "bool":
        if not isinstance(value, bool):
            raise CliError("{} must be true or false, not {!r}".format(where, value))
        return value
    if kind in ("str", "path"):
        if not isinstance(value, str):
            raise CliError("{} must be text, not {!r}".format(where, value))
        return value
    if kind == "nums":
        if isinstance(value, (int, float)) and _num_ok(value):
            value = [value]
        if not isinstance(value, list) or not all(_num_ok(x) for x in value):
            raise CliError("{} must be a list of numbers, not {!r}".format(where, value))
        return [float(x) for x in value]
    if kind == "enum":
        v = TIER_ALIASES.get(value, value) if where.endswith("model.tier") else value
        if v not in spec[1]:
            raise CliError("{} is '{}', which is not one of: {}{}".format(
                where, value, ", ".join(spec[1]), _suggest(value, spec[1])))
        return v
    if kind == "point":
        if not (isinstance(value, list) and len(value) == 2 and all(_num_ok(x) for x in value)):
            raise CliError("{} must be [x, y], not {!r}".format(where, value))
        return [float(value[0]), float(value[1])]
    if kind == "dict":
        if not isinstance(value, dict):
            raise CliError("{} must be an object {{...}}, not {!r}".format(where, value))
        return value
    return value


class Config(object):
    """A validated configuration. `section(name)` gives a dict of the keys that are set."""

    def __init__(self, data, path=""):
        self.path = path
        self.base = os.path.dirname(os.path.abspath(path)) if path else os.getcwd()
        self.data = {}
        if not isinstance(data, dict):
            raise CliError("{}: the configuration must be a JSON object".format(path or "config"))
        for k in data:
            if k.startswith("_"):
                continue
            if k not in TOP_KEYS:
                raise CliError("{}: unknown section '{}'{}; sections are: {}".format(
                    path or "config", k, _suggest(k, TOP_KEYS), ", ".join(TOP_KEYS)))
        for name in TOP_KEYS:
            raw = data.get(name)
            if raw is None:
                self.data[name] = {}
                continue
            if not isinstance(raw, dict):
                raise CliError("'{}' must be an object {{...}}".format(name))
            self.data[name] = self._section(name, raw)

    def _section(self, name, raw):
        out = {}
        if name == "dam":
            allowed = set(DAM_KEYS) | set(DAM_ALIASES) | {"point", "inflow_point", "breach_point"}
        else:
            allowed = set(SECTIONS[name])
        for k, v in raw.items():
            if k.startswith("_"):
                continue
            where = "{}.{}".format(name, k)
            if name == "model" and k in RETIRED_MODEL_KEYS:
                sys.stderr.write("ndbreach: {} is no longer a setting and is ignored: {}\n".format(
                    where, RETIRED_MODEL_KEYS[k]))
                continue
            if k not in allowed:
                raise CliError("unknown key '{}'{}; the keys of '{}' are: {}".format(
                    where, _suggest(k, sorted(allowed)), name, ", ".join(sorted(allowed))))
            if name == "dam":
                key = DAM_ALIASES.get(k, k)
                if key in out and v is not None and out[key] is not None:
                    raise CliError("dam.{} and dam.{} are the same value; give one".format(
                        k, key))
                if k in ("point", "inflow_point", "breach_point"):
                    spec = ("point",)
                elif key in ("dam_id", "name"):
                    spec = ("str",)
                else:
                    spec = ("num", None, None)
                out[key] = _check_value(where, v, spec)
                continue
            out[k] = _check_value(where, v, SECTIONS[name][k])
        if name == "breach" and out.get("overrides"):
            for k, v in out["overrides"].items():
                if k.startswith("_"):
                    continue
                if k not in OVERRIDE_KEYS:
                    raise CliError("unknown key 'breach.overrides.{}'{}; the keys are: {}".format(
                        k, _suggest(k, OVERRIDE_KEYS), ", ".join(OVERRIDE_KEYS)))
                if k in ("vtg_erodible", "vtg_cohesive"):
                    _check_value("breach.overrides." + k, v, ("bool",))
                elif k == "weir_c":                                  # 3.148.0
                    if not brmod.is_td39(v):
                        try:
                            brmod.weir_c_value(v)
                        except brmod.BreachInputError as e:
                            raise CliError("breach.overrides.weir_c: {}".format(e))
                elif k in ("xz_dam_type", "xz_erodibility"):
                    _check_value("breach.overrides." + k, v, ("enum", brmod.XZ_DAM_TYPES
                                                              if k == "xz_dam_type"
                                                              else brmod.XZ_ERODIBILITY))
                else:
                    _check_value("breach.overrides." + k, v, ("num", None, None))
            out["overrides"] = {k: v for k, v in out["overrides"].items()
                                if not k.startswith("_") and v is not None}
        return {k: v for k, v in out.items() if v is not None}

    # -- access ---------------------------------------------------------------------------
    def section(self, name):
        return self.data.get(name, {})

    def get(self, section, key, default=None):
        return self.data.get(section, {}).get(key, default)

    def path_of(self, value):
        """A path from the configuration, ~ expanded and relative to the file."""
        if value in (None, ""):
            return ""
        p = os.path.expanduser(str(value))
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(self.base, p))

    def get_path(self, section, key):
        return self.path_of(self.get(section, key))


def load_config(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        raise CliError("cannot read the configuration {}: {}".format(path, e.strerror or e))
    try:
        data = json.loads(text)
    except ValueError as e:
        raise CliError("{} is not valid JSON: {}".format(path, e))
    return Config(data, path)


TEMPLATE = {
    "_help": "ND Dam Breach Runner command-line configuration. Keys starting with _ are ignored; "
             "null means not set; relative paths are relative to this file; all coordinates are "
             "in the DEM's CRS. `ndbreach_cli.py --help` describes every section.",
    "dem": {
        "_help": "GeoTIFF/VRT (needs GDAL) or ESRI ASCII .asc. z_units: auto|feet|us_feet|meters "
                 "(set it: auto only trusts what the raster records; feet_tag_wrong, "
                 "us_feet_tag_wrong, meters_tag_wrong: that unit although the raster's unit tag "
                 "says otherwise). crs is for .asc DEMs "
                 "(metric CRS). resample: how GeoTIFF/VRT terrain is resampled onto the model "
                 "grid (average|bilinear|near|cubic|...); null = the NDBREACH_DEM_RESAMPLE "
                 "environment variable, else average.",
        "path": "dem.tif", "z_units": "meters", "crs": None, "work_crs": None,
        "reader": "auto", "resample": None},
    "dam": {
        "_help": "point is the dam crest in the DEM's CRS; the rest are the fields of "
                 "breach.DamData (ft, ac-ft, acres, H in H:1V).",
        "dam_id": "ND00001", "name": "Example Dam", "point": [350000.0, 5230000.0],
        "inflow_point": None, "breach_point": None, "dam_height_ft": 25.0,
        "storage_top_acft": 500.0,
        "top_of_dam_ft": None, "surface_area_top_ac": 60.0, "pmf_max_wse_ft": None,
        "breach_bottom_ft": None, "crest_width_ft": None, "us_slope_h": None,
        "ds_slope_h": None, "valley_width_ft": None, "crest_length_ft": None},
    "breach": {
        "_help": "method: " + ", ".join(brmod.METHODS) + ". overrides: any of "
                 + ", ".join(OVERRIDE_KEYS) + ".",
        "method": brmod.METHOD_PIPING, "user_csv": None, "overrides": {}},
    "scenario": {
        "_help": "sunny: no inflow. flood: PMF inflow with and without the breach. "
                 "flood_no_breach: PMF inflow through the spillways and outlets and over the "
                 "crest, the dam stands. per_dam "
                 "(batch): flood where the dam's folder has inputs/pmf_inflow.csv. "
                 "trigger: peak|time|wse. start_pool (sunny): top (ND 5.1.1, the default) | "
                 "normal (normal_pool_ft) | stated (start_wse_ft); needs dam.top_of_dam_ft. "
                 "aux_crest_ft + aux_length_ft (+ aux_c, default 2.6): an auxiliary spillway "
                 "weir for the flood scenarios.",
        "type": "sunny", "inflow_csv": None, "spillway_csv": None, "normal_pool_ft": None,
        "trigger": "peak", "trigger_value": None, "baseline_csv": None, "baseline": True,
        "incr_thresholds_ft": [1.0, 2.0, 3.0],
        "start_pool": "top", "start_wse_ft": None,
        "aux_crest_ft": None, "aux_length_ft": None, "aux_c": None},
    "layers": {
        "_help": "GeoJSON files (points, lines or polygons) in the DEM's CRS, or with a crs "
                 "member / vector_crs 'EPSG:xxxx' (needs GDAL). structure_fields maps S_KIND, "
                 "S_WIDTH, S_HEIGHT, S_BARRELS, S_SHAPE, S_INV_UP, S_INV_DN, S_NAME to "
                 "property names; structure_defaults: kind, width_ft, height_ft. "
                 "user_culverts: optional GeoJSON, CSV or GeoPackage of culverts you supply "
                 "(points or lines; empty = off). Merged with the NBI / NDDOT inventory; a "
                 "user culvert within model.culvert_match_m (75 m) of an inventory culvert "
                 "replaces it. Schema: span_ft / width_ft / diameter (required), rise_ft, "
                 "shape (box/pipe), barrels, invert_up_ft / invert_dn_ft, name; CSV x,y or "
                 "lon,lat. breaklines: road / rail / levee lines whose crest Boann holds on "
                 "the cell edges (crest from model.breakline_dem).",
        "receptor_points": None, "receptor_roads": None, "receptor_rail": None,
        "lookahead_mi": 5.0, "structures": None, "structure_fields": {},
        "structure_defaults": {"kind": "culvert", "width_ft": 4.0, "height_ft": 4.0},
        "user_culverts": None,
        "channels": None, "channel_width_ft": 15.0, "channel_depth_ft": 1.0, "ponds": None,
        "pond_depth_ft": 5.0, "refine_lines": None, "gauges": None, "gauge_name_field": None,
        "vector_crs": None, "dam_lines": None, "breaklines": None},
    "manning": {
        "_help": "n where there is no raster; raster of n values, or an NLCD class raster "
                 "(nlcd, with nlcd_n overrides like {\"82\": 0.05}). near_dam_factor (1 = "
                 "off; HEC TD-39 suggests 2): n times this within near_dam_full_ft of the dam, "
                 "back to normal by near_dam_end_ft.",
        "n": 0.05, "raster": None, "nlcd": None, "nlcd_n": None, "near_dam_factor": 1.0,
        "near_dam_full_ft": 1000.0, "near_dam_end_ft": 5280.0},
    "model": {
        "_help": "tier: lisflood or lisflood+anuga. Paths left empty are auto-detected "
                 "(NDBREACH_LISFLOOD, NDBREACH_ANUGA_PYTHON, the usual install places). qa_maps: "
                 "off | inflow | inflow+depth (QA PNGs in the dam folder; default inflow+depth). "
                 "qa_basemap: auto | imagery | hillshade (under the QA maps: the aerial photo, "
                 "else the hillshade; default auto); qa_basemap_labels: street / town labels. "
                 "reservoir_carve: off | auto | on (carve the reservoir bottom from the storage "
                 "curve where the LiDAR shows a water surface; default off). reservoir_bed: "
                 "bowl | valley (the carved bed: the shoreline-distance bowl, or a thalweg to "
                 "the dam invert with spline sections; valley turns the carve on; default "
                 "bowl); reservoir_water: the LiDAR class-9 water raster or polygons for the "
                 "shoreline (default: the DEM's flat water). write_peak_dv: "
                 "write 'D x V (Max).tif' (ft2/s) from Boann's peak depth x velocity (total "
                 "water depth times speed at one moment, not depth above the arrival depth, "
                 "and not shifted by the breach-initiation time); default "
                 "off, and only a Boann run has the grid. breach_in_terrain: build the dam and "
                 "a full reservoir into the grid and lower a notch into the bed (sunny-day, "
                 "Boann ACC / FV1 / FV2 / DG2, a routed weir opening); default off, and off "
                 "leaves every result unchanged. max_wall_s / "
                 "max_total_wall_s: wall-clock limit of one LISFLOOD-FP run / budget of the "
                 "whole domain-growth loop, in seconds (0 = automatic: 6 x the run-time "
                 "estimate when lisflood_rate - the cell-seconds per second `estimate` "
                 "measures - is given, else 24 h; the budget is max_iterations x that). "
                 "initial_length_mi / half_width_mi: first domain downstream length and "
                 "half-width (mi); the dialog starts at 4 / 1. Leave a key out (or null) and the "
                 "first domain is sized from the breach volume (3.167.0: a nominal mean depth "
                 "first_domain_depth_ft, default 0.4 ft, spreads the volume over an area; the "
                 "domain is about 1.5 x the reach that area implies, never under 4 / 1 mi and "
                 "held to max_extent_mi); a number you give is used as written. "
                 "max_extent_mi also caps the first domain. proportional_growth (default true): "
                 "an edge the flood leaves through moves out by the share of the breach volume "
                 "that left through it (at least expand_step_mi, at most expand_max_step_factor "
                 "x it) and growth stops at max_extent_mi; false = the fixed expand_step_mi. "
                 "sim_max_hr: longest simulated time (hr) while the flood is still spreading; the dialog starts at 96, and so "
                 "does a config that leaves this out. 0 or null keeps the built-in 336 h cap. "
                 "breakline_dem / breakline_dem_z / breakline_width_m: the crest raster of "
                 "layers.breaklines (null = the DEM; a 1 m lidar raster is better), its "
                 "elevation unit, and the transect across each line (m, default 8); Boann ACC, "
                 "FV1 and quadtree engines only. culvert_match_m: metres; a user culvert within "
                 "this of an inventory culvert replaces it (default 75, the same as the QGIS "
                 "CULVERT_MATCH_M).",
        "tier": "lisflood", "cell_size_m": workflow.DEFAULT_CELL_M, "arrival_depth_ft": 0.1,
        "edge_tolerance_ft": 1.0, "outflow_extend_pct": workflow.OUTFLOW_WARN_PCT,
        "initial_length_mi": 4.0, "half_width_mi": 1.0,
        "expand_step_mi": 3.0, "max_extent_mi": 20.0, "qa_maps": "inflow+depth",
        "qa_basemap": "auto", "qa_basemap_labels": True, "reservoir_carve": "off",
        "reservoir_bed": "bowl", "reservoir_water": None,
        "write_peak_dv": False, "breach_in_terrain": False,
        "max_iterations": 6, "sim_time_hr": None, "sim_max_hr": 96.0,
        "threads": 0, "lisflood_exe": None, "anuga_python": None,
        "anuga_fine_area_m2": 100.0, "anuga_coarse_area_m2": 1000.0,
        "anuga_near_field_mi": 1.0, "anuga_buffer_m": 500.0,
        "arrival_contours_hr": [0.25, 0.5, 1.0, 2.0, 4.0, 8.0],
        "crest_burn": workflow.CREST_BURN_DEFAULT, "crest_burn_dem": None, "grid_refine": True,
        "breakline_dem": None, "breakline_dem_z": "auto", "breakline_width_m": None,
        "grid_check_cell_m": workflow.GRID_CHECK_CELL_M, "dam_point_check": workflow.dpc.DEFAULT_MODE,
        "breach_site": "main", "dam_line_ridge_snap_m": workflow.crest_snap.SEARCH_M,
        "max_wall_s": 0.0, "max_total_wall_s": 0.0, "lisflood_rate": None,
        "culvert_match_m": 75.0},
    "output": {
        "_help": "Each dam goes to <folder>/<Dam ID>/, as in the QGIS tools.",
        "folder": "dams", "keep_model_files": True, "products": True, "resume": False},
    "batch": {
        "_help": "For `batch DAMS.csv`: columns are matched by name (NIDID, DAM_HEIGHT, "
                 "MAX_STORAGE, ...); fields maps F_ID, F_NAME, F_HEIGHT, F_STORAGE, F_TOP, "
                 "F_AREA, F_PMF, F_BOTTOM, F_CREST, F_US, F_DS, F_LENGTH, F_POOL to columns. "
                 "Point columns x_field/y_field (auto: x/y, easting/northing, lon/lat) are in "
                 "the DEM's CRS unless crs says otherwise (needs GDAL). Values in the table "
                 "win over the 'dam' section, which only stands in for a column the table does "
                 "not have (a blank cell stays blank). use_dwr_lines (3.20.13): each dam's DWR dam line "
                 "(layers.dam_lines, else the offline pack's DWR_dam_lines; matched by the "
                 "structure id column - structure_id_field, else structure_id, a DWR-NNNN dam "
                 "ID or the NID in the DWR dams) is its dam line and the point goes to its "
                 "centre (needs GDAL); a Use_DWR_Line column of 0 turns it off for one dam.",
        "x_field": None, "y_field": None, "crs": None, "fields": {}, "skip_done": True,
        "use_dwr_lines": True, "structure_id_field": None},
}


def template_text():
    return json.dumps(TEMPLATE, indent=2) + "\n"


# --------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------
def safe_name(s):
    s = re.sub(r"[^\w\- ]+", "_", str(s)).strip()
    return s or "dam"


def num(v, default=None):
    """A table value as a float, or default for empty / text / NaN."""
    if v is None:
        return default
    if isinstance(v, str):
        v = v.strip().replace(",", "")
        if v == "" or v.lower() in ("null", "none", "nan", "na", "n/a"):
            return default
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return default if x != x else x


def have_gdal():
    try:
        from osgeo import gdal  # noqa: F401
        return True
    except Exception:
        return False


def say(msg=""):
    sys.stdout.write(str(msg) + "\n")
    sys.stdout.flush()


CANCEL = {"flag": False}


class Progress(object):
    """The workflow's progress / log / cancel callbacks, printed to stdout."""

    def __init__(self, lo=0.0, hi=100.0, quiet=False, prefix=""):
        self.lo, self.hi, self.quiet, self.prefix = lo, hi, quiet, prefix
        self._last = ""

    def progress(self, p, msg=""):
        if msg and msg != self._last and not self.quiet:
            pct = self.lo + (self.hi - self.lo) * max(0.0, min(100.0, p)) / 100.0
            say("{}[{:3.0f}%] {}".format(self.prefix, pct, msg))
            self._last = msg

    def log(self, msg):
        say(self.prefix + str(msg))

    def cancel(self):
        return CANCEL["flag"]


# --------------------------------------------------------------------------------------
# GeoJSON (vector inputs)
# --------------------------------------------------------------------------------------
class GeoLayer(object):
    """Features of one GeoJSON file as plain arrays: (kind, [ (n, 2) arrays ], properties) with
    kind point / line / polygon (outer ring only; a hole in a pond is an island)."""

    def __init__(self, path, features, epsg=None):
        self.path, self.features, self.epsg = path, features, epsg

    def field_names(self):
        names = []
        for _k, _p, props in self.features:
            for k in props:
                if k not in names:
                    names.append(k)
        return names

    def of_kind(self, kind):
        return [(parts, props) for k, parts, props in self.features if k == kind]

    def all_xy(self):
        arrs = [a for _k, parts, _p in self.features for a in parts]
        return np.vstack(arrs) if arrs else np.zeros((0, 2))


def _xy(coords):
    a = np.asarray(coords, dtype=float)
    if a.ndim == 1:
        a = a.reshape(1, -1)
    return a[:, :2]


def _geom_parts(g):
    """[(kind, [arrays])] of one GeoJSON geometry."""
    t = g.get("type")
    c = g.get("coordinates")
    if t == "Point":
        return [("point", [_xy(c)])]
    if t == "MultiPoint":
        return [("point", [_xy(p) for p in c])]
    if t == "LineString":
        return [("line", [_xy(c)])]
    if t == "MultiLineString":
        return [("line", [_xy(p) for p in c])]
    if t == "Polygon":
        return [("polygon", [_xy(c[0])])] if c else []
    if t == "MultiPolygon":
        return [("polygon", [_xy(p[0]) for p in c if p])]
    if t == "GeometryCollection":
        out = []
        for gg in g.get("geometries") or []:
            out += _geom_parts(gg)
        return out
    raise ValueError("unsupported geometry type {!r}".format(t))


def parse_geojson(data, path="<geojson>"):
    if not isinstance(data, dict):
        raise CliError("{}: not a GeoJSON object".format(path))
    t = data.get("type")
    if t == "FeatureCollection":
        feats = data.get("features") or []
    elif t == "Feature":
        feats = [data]
    elif t in ("Point", "MultiPoint", "LineString", "MultiLineString", "Polygon",
               "MultiPolygon", "GeometryCollection"):
        feats = [{"type": "Feature", "geometry": data, "properties": {}}]
    else:
        raise CliError("{}: not GeoJSON (type is {!r})".format(path, t))
    epsg = None
    crs = data.get("crs")
    if isinstance(crs, dict):
        name = str((crs.get("properties") or {}).get("name", ""))
        m = re.search(r"EPSG:+(\d+)", name, re.I)
        if m:
            epsg = "EPSG:" + m.group(1)
        elif "CRS84" in name.upper():
            epsg = "EPSG:4326"
    out = []
    for f in feats:
        g = f.get("geometry")
        if not g:
            continue
        props = f.get("properties") or {}
        try:
            for kind, parts in _geom_parts(g):
                parts = [p for p in parts if len(p)]
                if parts:
                    out.append((kind, parts, props))
        except (ValueError, TypeError, IndexError) as e:
            raise CliError("{}: bad geometry: {}".format(path, e))
    return GeoLayer(path, out, epsg)


def read_geojson(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except OSError as e:
        raise CliError("cannot read {}: {}".format(path, e.strerror or e))
    except ValueError as e:
        raise CliError("{} is not valid GeoJSON: {}".format(path, e))
    return parse_geojson(data, path)


# --------------------------------------------------------------------------------------
# coordinate frames
# --------------------------------------------------------------------------------------
class Frame(object):
    """From the DEM's CRS to the model CRS. Without GDAL both are the same CRS."""

    def __init__(self, dem_srs=None, work_srs=None, osr_module=None, dem_epsg=None):
        self.osr = osr_module
        self.dem_srs, self.work_srs = dem_srs, work_srs
        self.dem_epsg = dem_epsg
        self._cts = {}
        self.identity = dem_srs is None or work_srs is None or bool(dem_srs.IsSame(work_srs))

    def srs(self, text):
        if self.osr is None:
            raise CliError("changing coordinate systems ('{}') needs GDAL's Python bindings, "
                           "which this Python does not have".format(text))
        s = self.osr.SpatialReference()
        try:
            s.SetFromUserInput(text)
        except Exception as e:
            raise CliError("cannot understand the CRS '{}': {}".format(text, e))
        if hasattr(self.osr, "OAMS_TRADITIONAL_GIS_ORDER") and hasattr(
                s, "SetAxisMappingStrategy"):
            s.SetAxisMappingStrategy(self.osr.OAMS_TRADITIONAL_GIS_ORDER)
        return s

    @staticmethod
    def _srs_key(s):
        """A stable key of an SRS: its WKT and axis order. 3.20.13 review: the cache was keyed
        by id(), and an SRS freed after use (layer_to_work's) left its id behind for the next
        SRS made at the same address (the batch's DWR lines, per dam), which then got the other
        CRS's transformation."""
        try:
            axes = tuple(s.GetDataAxisToSRSAxisMapping())
        except Exception:                                 # noqa: BLE001 - an older GDAL
            axes = ()
        try:
            return s.ExportToWkt(), axes
        except Exception:                                 # noqa: BLE001 - no WKT: the object
            return "id", id(s)                            # (kept alive by the cache below)

    def _ct(self, src, dst):
        key = (self._srs_key(src), self._srs_key(dst))
        if key not in self._cts:
            # the SRS objects are kept with their transformation, so an id() key is never
            # taken over by another object
            self._cts[key] = (self.osr.CoordinateTransformation(src, dst), src, dst)
        return self._cts[key][0]

    def xy(self, x, y):
        """A point in the DEM's CRS -> the model CRS."""
        if self.identity:
            return (float(x), float(y))
        p = self._ct(self.dem_srs, self.work_srs).TransformPoint(float(x), float(y))
        return (float(p[0]), float(p[1]))

    def array(self, a, src=None):
        """(n, 2) coordinates in `src` (an SRS from .srs(); None = the DEM's CRS) -> the model
        CRS."""
        a = np.asarray(a, dtype=float).reshape(-1, 2)
        if src is None:
            if self.identity or not len(a):
                return a
            src = self.dem_srs
        if self.work_srs is None:
            return a
        if src.IsSame(self.work_srs) or not len(a):
            return a
        pts = self._ct(src, self.work_srs).TransformPoints([tuple(p) for p in a])
        return np.asarray([[p[0], p[1]] for p in pts], dtype=float)

    def to_dem(self, x, y, src):
        """A point in `src` -> the DEM's CRS."""
        if self.dem_srs is None or src.IsSame(self.dem_srs):
            return (float(x), float(y))
        p = self._ct(src, self.dem_srs).TransformPoint(float(x), float(y))
        return (float(p[0]), float(p[1]))


def layer_to_work(layer, frame, vector_crs=None, dem_is_projected=None):
    """The layer's coordinates in the model CRS, per feature. Vectors are taken to be in the
    DEM's CRS unless the file declares another (a `crs` member) or `vector_crs` is given."""
    declared = vector_crs or layer.epsg
    src = None
    if declared and frame.dem_epsg and declared.upper() == frame.dem_epsg.upper():
        declared = None
    if declared:
        src = frame.srs(declared)
    elif dem_is_projected:
        xy = layer.all_xy()
        if len(xy) and np.abs(xy[:, 0]).max() <= 180.0 and np.abs(xy[:, 1]).max() <= 90.0:
            raise CliError(
                "{}: the coordinates look like longitude/latitude but the DEM is in projected "
                "coordinates. Reproject the layer to the DEM's CRS, or set layers.vector_crs "
                "to 'EPSG:4326' (needs GDAL)".format(layer.path))
    out = []
    for kind, parts, props in layer.features:
        out.append((kind, [frame.array(p, src) for p in parts], props))
    return out


def in_box(arr, center, radius):
    """Does a coordinate array touch the square of half-side `radius` around `center`?"""
    if not len(arr):
        return False
    return not (arr[:, 0].max() < center[0] - radius or arr[:, 0].min() > center[0] + radius or
                arr[:, 1].max() < center[1] - radius or arr[:, 1].min() > center[1] + radius)


# --------------------------------------------------------------------------------------
# terrain without GDAL: ESRI ASCII grids
# --------------------------------------------------------------------------------------
class AscTerrain(object):
    """terrain_src for workflow.run_dam from an ESRI ASCII grid, in a metric CRS. Bilinear
    sampling onto the requested grid (nearest for Manning's n); the whole file is in memory,
    so this is for small DEMs and tests; use GDAL for anything big."""

    def __init__(self, dem_path, z_choice=gdal_io.Z_AUTO, manning_path=None, default_n=0.05,
                 manning_lut=None):
        try:
            self.grid = Grid.read_asc(dem_path)
        except (OSError, ValueError, KeyError) as e:
            raise CliError("cannot read the ESRI ASCII grid {}: {}: {}".format(
                dem_path, type(e).__name__, e))
        self.dem_path = dem_path
        self.default_n = default_n
        self.manning_lut = manning_lut
        self.manning_grid = None
        if manning_path:
            try:
                self.manning_grid = Grid.read_asc(manning_path)
            except (OSError, ValueError, KeyError) as e:
                raise CliError("cannot read the ESRI ASCII grid {}: {}: {}".format(
                    manning_path, type(e).__name__, e))
        z_choice = gdal_io.base_choice(z_choice)       # an ASCII grid records no tag to be wrong
        if z_choice == gdal_io.Z_FEET:
            self.z_to_m, self.z_note = FT, "feet (chosen)"
        elif z_choice == gdal_io.Z_US_FEET:
            self.z_to_m, self.z_note = units.US_FT, "US survey feet (chosen)"
        elif z_choice == gdal_io.Z_METERS:
            self.z_to_m, self.z_note = 1.0, "metres (chosen)"
        else:
            # 3.10.89: never a guess, as in a QGIS run (gdal_io.resolve_dem_z): an ESRI ASCII
            # grid records no elevation unit (before: metres, with a 'check' note)
            raise CliError("dem.z_units is auto, but the ESRI ASCII grid {} records no elevation "
                           "unit: set dem.z_units to meters, feet or us_feet".format(dem_path))

    @property
    def bounds(self):
        return self.grid.bounds

    def native_cell_m(self):
        """The ASCII grid's own cell size (3.10.31: ANUGA's bed is read at it)."""
        return float(self.grid.dx)

    def _sample(self, src, bounds, cell, method):
        xmin, ymin, xmax, ymax = bounds
        nx = int(round((xmax - xmin) / cell))
        ny = int(round((ymax - ymin) / cell))
        xs = xmin + (np.arange(nx) + 0.5) * cell
        ys = ymax - (np.arange(ny) + 0.5) * cell
        X, Y = np.meshgrid(xs, ys)
        if method == "near":
            r = np.floor((src.y0 - Y) / src.dx).astype(int)
            c = np.floor((X - src.x0) / src.dx).astype(int)
            ok = (r >= 0) & (r < src.ny) & (c >= 0) & (c < src.nx)
            a = src.masked()
            vals = np.where(ok, a[np.clip(r, 0, src.ny - 1), np.clip(c, 0, src.nx - 1)], np.nan)
        else:
            vals = src.sample_bilinear(X.ravel(), Y.ravel()).reshape(X.shape)
        return Grid(vals, xmin, ymax, cell)

    def read(self, bounds, cell):
        g = self._sample(self.grid, bounds, cell, "bilinear")
        g.data = g.data * self.z_to_m
        return g

    def manning(self, bounds, cell):
        if self.manning_grid is None:
            return None
        g = self._sample(self.manning_grid, bounds, cell, "near")
        if self.manning_lut:
            lut = dict(self.manning_lut)
            lut["default"] = self.default_n
            g.data = nd_data.nlcd_to_manning(g.data, lut)
            return g
        bad = ~np.isfinite(g.data) | (g.data <= 0) | (g.data > 1.0)
        g.data[bad] = self.default_n
        return g


class AscWriter(object):
    """writer for workflow.run_dam without GDAL: ESRI ASCII grids, `X.tif` -> `X.asc`."""

    def __init__(self, work_srs=None):
        self.work_srs = work_srs
        self.written = []

    def __call__(self, grid, path):
        out = os.path.splitext(path)[0] + ".asc"
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        g = Grid(np.where(np.isfinite(grid.data), grid.data, grid_mod.NODATA), grid.x0, grid.y0,
                 grid.dx)
        g.write_asc(out, fmt="%.4f")
        self.written.append(out)
        return out

    @staticmethod
    def actual(path):
        """The file that exists for a path the workflow reports."""
        if os.path.exists(path):
            return path
        a = os.path.splitext(path)[0] + ".asc"
        return a if os.path.exists(a) else path


class Setup(object):
    """Terrain, writer and coordinate frame for one dam."""

    def __init__(self, terrain, writer, frame, work_srs, dem_bounds, notes=()):
        self.terrain, self.writer, self.frame = terrain, writer, frame
        self.work_srs, self.dem_bounds, self.notes = work_srs, dem_bounds, list(notes)


def manning_options(cfg):
    m = cfg.section("manning")
    n = m.get("n", 0.05)
    raster, nlcd = cfg.path_of(m.get("raster")), cfg.path_of(m.get("nlcd"))
    kw = {}
    if raster and nlcd:
        raise CliError("give manning.raster or manning.nlcd, not both")
    if nlcd:
        try:
            kw["manning_lut"] = nd_data.manning_lut(m.get("nlcd_n") if m.get("nlcd_n") not in (
                None, "") else None, n)
        except (ValueError, TypeError, AttributeError) as e:
            raise CliError("manning.nlcd_n: {}".format(e))
    for what, p in (("manning.raster", raster), ("manning.nlcd", nlcd)):
        if p and not os.path.isfile(p):
            raise CliError("{} does not exist: {}".format(what, p))
    return n, raster or nlcd or None, kw


def check_in_dem(pt, bounds, what="the dam point"):
    xmin, ymin, xmax, ymax = bounds
    if not (xmin <= pt[0] <= xmax and ymin <= pt[1] <= ymax):
        raise CliError(
            "{} ({:.2f}, {:.2f}) is outside the DEM, which covers x {:.2f} to {:.2f}, "
            "y {:.2f} to {:.2f}. Coordinates must be in the DEM's CRS.".format(
                what, pt[0], pt[1], xmin, xmax, ymin, ymax))


def open_dem(cfg, dam_pt, cache=None):
    """Setup for a dam at `dam_pt` (in the DEM's CRS). Cached per model CRS."""
    d = cfg.section("dem")
    path = cfg.path_of(d.get("path"))
    if not path:
        raise CliError("dem.path is required")
    if not os.path.exists(path):
        raise CliError("the DEM does not exist: {}".format(path))
    ext = os.path.splitext(path)[1].lower()
    reader = d.get("reader", "auto")
    use_asc = reader == "asc" or (reader == "auto" and ext == ".asc")
    if use_asc:
        return _open_asc(cfg, d, path, dam_pt, cache)
    return _open_gdal(cfg, d, path, dam_pt, cache)


def _open_asc(cfg, d, path, dam_pt, cache):
    if d.get("work_crs"):
        raise CliError("dem.work_crs cannot be used with an ESRI ASCII DEM (it is read as it "
                       "is); use a GeoTIFF with GDAL to re-project")
    key = ("asc", path)
    if cache is not None and key in cache:
        s = cache[key]
    else:
        n, mpath, kw = manning_options(cfg)
        if mpath and os.path.splitext(mpath)[1].lower() != ".asc":
            raise CliError("with an ESRI ASCII DEM the Manning / NLCD raster must be .asc too "
                           "(GDAL reads other formats)")
        terrain = AscTerrain(path, d.get("z_units", gdal_io.Z_AUTO), mpath, n, **kw)
        crs = d.get("crs")
        writer, notes = None, []
        if crs and have_gdal():
            try:
                unit = gdal_io.linear_unit_m(crs)
            except Exception as e:
                raise CliError("cannot understand dem.crs '{}': {}".format(crs, e))
            if unit != 1.0:
                raise CliError("dem.crs '{}' is not projected in metres; the models need "
                               "metres".format(crs))
            writer = gdal_io.GeoTiffWriter(crs)
        else:
            writer = AscWriter(crs)
            notes.append("Writing ESRI ASCII rasters (.asc) instead of GeoTIFFs: {}.".format(
                "GDAL is not available" if not have_gdal() else "dem.crs is not given"))
        s = Setup(terrain, writer, Frame(dem_epsg=crs), crs or "(DEM CRS)", terrain.bounds, notes)
        if cache is not None:
            cache[key] = s
    check_in_dem(dam_pt, s.dem_bounds)
    return s


def _open_gdal(cfg, d, path, dam_pt, cache):
    if not have_gdal():
        raise CliError(
            "reading {} needs GDAL's Python bindings (osgeo), which this Python does not "
            "have. Run with QGIS's Python (macOS: /Applications/QGIS-LTR.app/Contents/MacOS/"
            "bin/python3), or convert the DEM to an ESRI ASCII grid (.asc).".format(path))
    gdal, osr = gdal_io._gdal()
    ds = gdal.Open(path)
    if ds is None:
        raise CliError("GDAL cannot open the DEM {}".format(path))
    wkt = ds.GetProjection()
    if not wkt:
        raise CliError("the DEM {} has no coordinate system; assign one first, e.g. "
                       "gdal_edit.py -a_srs EPSG:26914 {}".format(path, path))
    gt = ds.GetGeoTransform()
    bounds = (gt[0], gt[3] + gt[5] * ds.RasterYSize, gt[0] + gt[1] * ds.RasterXSize, gt[3])
    ds = None
    check_in_dem(dam_pt, bounds)
    frame0 = Frame(osr_module=osr)
    dem_srs = frame0.srs(wkt)
    work_text = d.get("work_crs")
    if not work_text:
        geo = frame0.srs("EPSG:4269")
        ll = frame0._ct(dem_srs, geo).TransformPoint(float(dam_pt[0]), float(dam_pt[1]))
        work_text = "EPSG:{}".format(gdal_io.utm_epsg(ll[0], ll[1]))
    key = ("gdal", path, work_text, d.get("resample"))
    if cache is not None and key in cache:
        return cache[key]
    work_srs = frame0.srs(work_text)
    if gdal_io.linear_unit_m(work_text) != 1.0:
        raise CliError("The model CRS must be projected in metres ({} is not)".format(work_text))
    n, mpath, kw = manning_options(cfg)
    kw["resample"] = d.get("resample")
    # 3.10.89: the unit as a QGIS run resolves it (gdal_io.resolve_dem_z): auto = the unit the
    # DEM records, never a guess from its CRS; an explicit unit the DEM's record contradicts stops
    try:
        zc, z_how = gdal_io.resolve_dem_z(path, d.get("z_units", gdal_io.Z_AUTO))
    except ValueError as e:
        raise CliError("{} (in the CLI config: dem.z_units = {}; the '... (the raster's unit tag "
                       "is wrong)' choices are feet_tag_wrong, us_feet_tag_wrong and "
                       "meters_tag_wrong)".format(e, "|".join(gdal_io.Z_CHOICES[:4])))
    try:
        terrain = gdal_io.GdalTerrain(path, work_text, zc, mpath, n, **kw)
    except ValueError as e:                            # a bad NDBREACH_DEM_RESAMPLE value
        raise CliError(str(e))
    z_how, z_warn = gdal_io.z_how_parts(z_how)
    if z_how:
        terrain.z_note = gdal_io.detected_z_note(zc, z_how)
    if z_warn:                  # review round 3: chosen against the DEM's tag - in the report
        terrain.z_check = z_warn
        say("WARNING: DEM elevation units: " + z_warn)
    unit = gdal_io.linear_unit_m(wkt)
    target, res = None, None
    if unit and not gdal_io.same_crs(wkt, work_text):
        target = gdal_io.epsg_of(wkt) or wkt
        res = cfg.get("model", "cell_size_m", workflow.DEFAULT_CELL_M) / unit
    writer = gdal_io.GeoTiffWriter(work_text, target, res)
    frame = Frame(dem_srs, work_srs, osr, gdal_io.epsg_of(wkt))
    s = Setup(terrain, writer, frame, work_text, bounds)
    if cache is not None:
        cache[key] = s
    return s


# --------------------------------------------------------------------------------------
# building a run from the configuration
# --------------------------------------------------------------------------------------
def dam_dict(cfg, row=None):
    """The dam section, overridden by the values of a table row. A None in the row is a blank
    cell of that dam (3.190.0): it stays blank, the dam section does not fill it."""
    d = dict(cfg.section("dam"))
    d.update(row or {})
    return d


def build_dam(d, need_top=False):
    kw = {}
    for f in dataclasses.fields(brmod.DamData):
        kw[f.name] = d.get(f.name)
    if not kw.get("dam_id"):
        raise CliError("dam.dam_id is required")
    kw["dam_id"] = str(kw["dam_id"]).strip()
    kw["name"] = kw.get("name") or ""
    for key, what in (("dam_height_ft", "the dam height (ft)"),
                      ("storage_top_acft", "the storage at the top of dam (ac-ft)")):
        if not kw.get(key) or kw[key] <= 0:
            raise CliError("dam.{} is required and must be greater than 0: {}".format(key, what))
    if need_top and kw.get("top_of_dam_ft") is None:
        kw["top_of_dam_ft"] = kw["dam_height_ft"]
    return brmod.DamData(**kw)


def breach_overrides(cfg):
    ov = dict(cfg.get("breach", "overrides", {}) or {})
    return brmod.BreachOverrides(**ov)


def find_models(cfg, opts, need_lisflood=True, need_anuga=None):
    """(lisflood exe, anuga python): command line, then the configuration, then auto-detect."""
    raw = str(getattr(opts, "lisflood", "") or cfg.get("model", "lisflood_exe", "") or "").strip()
    # 3.22.0: a word names a built-in engine instead of a file. Delegate to resolve_exe (the one
    # word->engine map) so every Boann engine is reachable here - builtin / gpu / gpu-fv / gpu-fv2 /
    # gpu-dg2 / gpu-subfv / gpu-subli. (Inlining the word list once left an engine unreachable
    # from the CLI, the same bug #450 fixed in the QGIS run tool's find_lisflood.) resolve_exe
    # returns a real engine .py path for a word and the string unchanged for a path, so a true
    # executable path falls through to the file resolution below. 3.131.0: the retired gpu-sgc
    # engine raises ModelError, reported as a CliError.
    try:
        resolved = lfmod.resolve_exe(raw) if raw else ""
    except lfmod.ModelError as e:
        raise CliError(str(e))
    if raw and lfmod.is_auto_word(raw):         # 3.44.0: "auto" / "recommended"
        # 3.91.0: on a model cell of 3 m or finer auto runs Boann sub-grid local inertial
        resolved, _why = lfmod.choose_auto(nd_data.detect_lisflood(),
                                           cfg.get("model", "cell_size_m", workflow.DEFAULT_CELL_M))
        print(_why, file=sys.stderr)
        if not resolved:
            raise CliError(_why)
    if resolved and resolved != raw:
        exe = resolved
    else:
        exe = (getattr(opts, "lisflood", "") or cfg.get_path("model", "lisflood_exe")
               or nd_data.detect_lisflood())
    py = (getattr(opts, "anuga_python", "") or cfg.get_path("model", "anuga_python")
          or nd_data.detect_anuga_python())
    tier = cfg.get("model", "tier", workflow.TIER_LISFLOOD)
    if need_anuga is None:
        need_anuga = tier == workflow.TIER_BOTH
    if need_lisflood and (not exe or not os.path.isfile(exe)):
        raise CliError(
            "no LISFLOOD-FP executable: set model.lisflood_exe, pass --lisflood, set "
            "NDBREACH_LISFLOOD, or build it with scripts/install_macos.sh. Found: '{}'".format(
                exe))
    if need_anuga and (not py or not os.path.isfile(py)):
        raise CliError("no ANUGA Python interpreter (needed for model.tier '{}'): set "
                       "model.anuga_python, pass --anuga-python or set NDBREACH_ANUGA_PYTHON. "
                       "Found: '{}'".format(tier, py))
    return exe, py


def build_settings(cfg, opts, need_models=True):
    st = workflow.RunSettings()
    st.cell_size_m = workflow.DEFAULT_CELL_M     # 3.136.0: a config without cell_size_m: 4 m
    for key, (attr, _spec) in MODEL_KEYS.items():
        if key in cfg.section("model"):
            v = cfg.get("model", key)
            if key in ("lisflood_exe", "anuga_python"):
                continue                                   # resolved by find_models
            if v is None and key in ("initial_length_mi", "half_width_mi"):
                continue                                   # null = left out: sized from the volume
            if v is None and key == "crest_burn":
                continue                                   # null = the GUI / RunSettings default (on)
            if key == "sim_time_hr" and not v:
                v = None                                   # 0 = automatic, as in QGIS
            if key == "sim_max_hr" and not v:
                v = None                                   # 0 / null = the built-in 336 h cap
            if key == "arrival_contours_hr":
                v = tuple(v)
            if key == "sgc_curve":                         # 3.26.0: a, b, c, f
                if len(v) != 4 or min(v) <= 0:
                    raise CliError("model.sgc_curve needs four positive numbers a, b, c, f "
                                   "(W = a A^b, D = c A^f; A km2, W and D m)")
                v = [float(x) for x in v]
            if key == "crest_burn_dem":
                v = v or ""
            if key == "breakline_dem":                     # 3.153.0: relative to the file
                v = cfg.path_of(v) if v and not str(v).startswith("/vsi") else (v or None)
            if key == "lisflood_rate" and not v:           # audit P2: 0 / null = unknown
                v = None
            if key == "lisflood_solver":                   # 3.16.0
                try:
                    v = workflow.lfmod.solver_from_text(v, st.lisflood_solver)
                except workflow.lfmod.ModelError as e:
                    raise CliError(str(e))
            if not hasattr(st, attr):
                raise CliError("this version of the plugin has no run setting '{}'".format(attr))
            setattr(st, attr, v)
    # D48: a config that does not name these uses the dialog, not RunSettings (5 mi and a
    # 336 h cap). QGIS always sends LENGTH_MI and DURATION_MAX_HR, so this is the CLI only.
    # A config that sets the key, including initial_length_mi 5, is left as written.
    model = cfg.section("model")
    # 3.167.0: a first-domain size the config leaves out (or sets to null) is estimated from the
    # breach volume (core/domain_sizing.py); the 4 mi / 1 mi stay the floor of that estimate. A
    # number in the config, including 4, is the domain as written.
    if model.get("initial_length_mi") is None:
        st.initial_length_mi = 4.0
        st.initial_length_auto = True
    if model.get("half_width_mi") is None:
        st.half_width_auto = True
    if "sim_max_hr" not in model:
        st.sim_max_hr = 96.0
    st.manning_n = cfg.get("manning", "n", st.manning_n)
    st.near_dam_n_factor = float(cfg.get("manning", "near_dam_factor", 1.0) or 1.0)   # 3.148.0
    st.near_dam_n_full_ft = float(cfg.get("manning", "near_dam_full_ft", 1000.0))
    st.near_dam_n_end_ft = float(cfg.get("manning", "near_dam_end_ft", 5280.0))
    if st.near_dam_n_end_ft < st.near_dam_n_full_ft:
        raise CliError("manning.near_dam_end_ft must be at least manning.near_dam_full_ft")
    try:                                   # 3.15.0: where USGS 3DEP 1 m tiles are cached
        st.crest_burn_data_folder = importlib.import_module(
            PKG + ".damsuite.suitedata").data_folder() or ""
    except Exception:                                          # noqa - the run says why
        pass
    if getattr(opts, "threads", None) is not None:
        st.threads = opts.threads
    if getattr(opts, "elev_datum", None):                      # 3.12.0
        st.elev_datum = opts.elev_datum
    st.lisflood_exe, st.anuga_python = find_models(cfg, opts, need_lisflood=need_models,
                                                   need_anuga=None if need_models else False)
    if need_models and st.tier == workflow.TIER_HECRAS:    # 3.10.66: checked before any run
        d = importlib.import_module(PKG + ".core.hecras_engine").detect()
        if not d["available"]:
            raise CliError(d["reason"] + " Nothing was run. Use model.tier 'lisflood' or set "
                           "up HEC-RAS (docs/HEC-RAS_2D_engine_plan.md).")
    st.planning_cell_m = max(30.0, st.cell_size_m)
    if getattr(st, "final_run", False):                    # 3.136.0
        workflow.apply_final_run(st)
        say("Final run (EAP): Boann FV1 on {:g} m cells".format(st.cell_size_m))
    st.overrides = breach_overrides(cfg)
    st.breach_method = cfg.get("breach", "method", st.breach_method)
    st.user_hydrograph = cfg.get_path("breach", "user_csv") or None
    out = cfg.section("output")
    st.keep_model_files = out.get("keep_model_files", st.keep_model_files)
    st.products = out.get("products", st.products)
    st.resume = bool(getattr(opts, "resume", False) or out.get("resume", False))
    st.impact_look_ahead_mi = cfg.get("layers", "lookahead_mi", st.impact_look_ahead_mi)
    sc = cfg.section("scenario")
    st.baseline = sc.get("baseline", st.baseline)
    if "incr_thresholds_ft" in sc:
        st.incr_thresholds_ft = tuple(sc["incr_thresholds_ft"])
    return st


def build_flood(cfg, dam, files, pool_ft=None):
    """FloodInputs for the flood scenario; a dam folder's files win over the configuration
    (same rules as the QGIS tools' flood_inputs)."""
    sc = cfg.section("scenario")
    inflow = files.get("pmf_inflow") or cfg.get_path("scenario", "inflow_csv")
    if not inflow:
        raise brmod.BreachInputError("the flood scenario needs the PMF inflow hydrograph "
                                     "(a CSV: time hr, discharge cfs)")
    spill = files.get("spillway") or cfg.get_path("scenario", "spillway_csv")
    pool = pool_ft if pool_ft is not None else sc.get("normal_pool_ft")
    trig = sc.get("trigger", floodmod.TRIGGER_PEAK)
    val = sc.get("trigger_value")
    if trig != floodmod.TRIGGER_PEAK and val is None:
        raise brmod.BreachInputError("give scenario.trigger_value (the failure time or pool "
                                     "elevation) for the chosen trigger")
    base = files.get("baseline") or cfg.get_path("scenario", "baseline_csv")
    for what, p in (("inflow", inflow), ("spillway rating", spill), ("baseline outflow", base)):
        if p and not os.path.isfile(p):
            raise CliError("the {} CSV does not exist: {}".format(what, p))
    fi = floodmod.FloodInputs.from_files(
        inflow, spill or None, normal_pool_ft=pool, crest_length_ft=dam.crest_length_ft,
        trigger=trig, trigger_value=val, baseline_csv=base or None)
    fi.set_aux_weir(sc.get("aux_crest_ft"), sc.get("aux_length_ft"), sc.get("aux_c"))   # 3.19.0
    return fi


class LayerCache(object):
    """GeoJSON files read once and converted per model CRS."""

    def __init__(self):
        self.raw = {}
        self.work = {}

    def read(self, path):
        if path not in self.raw:
            if not os.path.isfile(path):
                raise CliError("the layer does not exist: {}".format(path))
            self.raw[path] = read_geojson(path)
        return self.raw[path]

    def in_work(self, path, setup, vector_crs, dem_projected):
        key = (path, setup.work_srs)
        if key not in self.work:
            self.work[key] = layer_to_work(self.read(path), setup.frame, vector_crs,
                                           dem_projected)
        return self.work[key]


def _point_ids(feats, id_field):
    xy, ids = [], []
    for i, (parts, props) in enumerate(feats):
        for p in parts:
            for q in p:
                xy.append((float(q[0]), float(q[1])))
                ids.append(str(props.get(id_field)) if id_field and props.get(id_field)
                           is not None else str(i))
    return np.asarray(xy, dtype=float).reshape(-1, 2), ids


def _gpkg_crs_text(path, srs_id):
    """CRS text for a GeoPackage srs_id from gpkg_spatial_ref_sys (EPSG, ESRI, or WKT).
    srs_id is a table key, not always an EPSG code. None for undefined (0 / -1)."""
    import sqlite3
    from urllib.request import pathname2url
    try:
        sid = int(srs_id)
    except (TypeError, ValueError):
        return None
    if sid in (0, -1):
        return None
    row = None
    try:
        uri = "file:{}?mode=ro".format(pathname2url(os.path.abspath(path)))
        con = sqlite3.connect(uri, uri=True)
        try:
            row = con.execute(
                "SELECT organization, organization_coordsys_id, definition "
                "FROM gpkg_spatial_ref_sys WHERE srs_id = ?", (sid,)).fetchone()
        finally:
            con.close()
    except Exception:
        row = None
    if not row:
        return "EPSG:{}".format(sid)
    org, org_id, definition = row
    o = str(org or "").strip().upper()
    try:
        code = int(org_id)
    except (TypeError, ValueError):
        code = None
    wkt = str(definition or "").strip()
    if wkt.lower() == "undefined":
        wkt = ""
    if o == "EPSG" and code is not None:
        return "EPSG:{}".format(code)
    if o and o != "NONE" and code is not None:
        return "{}:{}".format(o, code)
    if wkt:
        return wkt
    return "EPSG:{}".format(sid)


def _user_gpkg_transform(frame, path, srs_id):
    """Point transform for one GeoPackage srs_id into the model CRS. An undefined or
    unreadable CRS is treated as the DEM CRS (same as CSV with no vector_crs), not as
    already in the work CRS."""
    text = _gpkg_crs_text(path, srs_id)
    src = None
    note = None
    if text:
        try:
            src = frame.srs(text)
        except Exception:
            src = None
    if src is None:
        note = ("layers.user_culverts: GeoPackage CRS could not be applied "
                "(srs_id {}); treating coordinates as the DEM CRS".format(srs_id))

    def _f(x, y, _src=src, _frame=frame):
        p = _frame.array([(x, y)], _src)
        return float(p[0][0]), float(p[0][1])
    return _f, note


def _user_rows_to_work(recs, setup, vector_crs, dem_projected):
    """CSV user culverts into the model CRS. GeoPackage rows are transformed in
    read_user_file; GeoJSON goes through cache.in_work."""
    if not recs:
        return recs
    src = setup.frame.srs(vector_crs) if vector_crs else None
    if src is None and dem_projected:
        xs = [abs(float(r["x"])) for r in recs]
        ys = [abs(float(r["y"])) for r in recs]
        if xs and ys and max(xs) <= 180.0 and max(ys) <= 90.0:
            raise CliError(
                "layers.user_culverts: the coordinates look like longitude/latitude but the "
                "DEM is in projected coordinates. Reproject the layer to the DEM's CRS, or "
                "set layers.vector_crs to 'EPSG:4326' (needs GDAL)")
    out = []
    for r in recs:
        r = dict(r)
        p = setup.frame.array([(r["x"], r["y"])], src)
        r["x"], r["y"] = float(p[0][0]), float(p[0][1])
        if r.get("line"):
            ln = setup.frame.array(r["line"], src)
            r["line"] = [(float(a), float(b)) for a, b in ln]
        out.append(r)
    return out


def apply_layers(st, cfg, setup, center_xy, cache, dem_projected=True):
    """Read the flow-path layers around the dam into `st` (the counterpart of the QGIS
    tools' apply_features). Returns notes."""
    ly = cfg.section("layers")
    notes = []
    radius = 0.75 * st.max_extent_mi * MILE
    vcrs = ly.get("vector_crs")

    def layer(key):
        p = cfg.path_of(ly.get(key))
        if not p:
            return None
        return cache.in_work(p, setup, vcrs, dem_projected)

    def near(feats, kind):
        out = [(parts, props) for k, parts, props in feats if k == kind
               and any(in_box(a, center_xy, radius) for a in parts)]
        return out

    def dropped(key, feats, kept):
        if feats and not kept:
            notes.append("layers.{}: none of its {} feature(s) lies within {:.0f} mi of the "
                         "dam; check that it is in the DEM's CRS".format(
                             key, len(feats), radius / MILE))

    rec = impmod.Receptors()
    road_lines, rail_lines = [], []
    for key, kind in (("receptor_points", impmod.KIND_STRUCTURE),
                      ("receptor_roads", impmod.KIND_ROAD),
                      ("receptor_rail", impmod.KIND_RAIL)):
        feats = layer(key)
        if feats is None:
            continue
        if kind == impmod.KIND_STRUCTURE:
            kept = near(feats, "point")
            xy, ids = _point_ids(kept, None)
            rec.add_points(xy, kind, ids)
        else:
            kept = near(feats, "line")
            lines = [np.asarray(p, dtype=float) for parts, _pr in kept for p in parts
                     if len(p) >= 2]
            rec.add_lines(lines, kind)
            (road_lines if kind == impmod.KIND_ROAD else rail_lines).extend(lines)
        dropped(key, feats, kept)
    st.receptors = rec if len(rec) else None
    # 3.10.90 (as algorithms.apply_features): the road / rail centrelines the inventory bridges
    # are checked against (core/bridge_snap) and the culvert guesses use
    st.road_lines = road_lines
    st.rail_lines = rail_lines
    if st.receptors is not None:
        notes.append("Receptors within {:.0f} mi of the dam: {}".format(
            radius / MILE, impmod.count_text(rec, np.ones(len(rec), bool))))
    # culverts, bridges, notches
    structs = []
    feats = layer("structures")
    if feats is not None:
        names = []
        for _k, _p, props in feats:
            for k in props:
                if k not in names:
                    names.append(k)
        chosen = dict(ly.get("structure_fields") or {})
        for k in chosen:
            if k not in STRUCT_KEYS:
                raise CliError("layers.structure_fields: unknown key '{}'{}; keys are: {}".format(
                    k, _suggest(k, STRUCT_KEYS), ", ".join(STRUCT_KEYS)))
        low = {n.lower(): n for n in names}
        fld = {}
        for key, syns in STRUCT_FIELD_SYNONYMS.items():
            # 3.133.0: a property named after the key itself (S_WIDTH ...) matches too, as the
            # QGIS tools' own field names do
            c = chosen.get(key) or next((low[s] for s in (key.lower(),) + tuple(syns)
                                         if s in low), "")
            if c and c not in names:
                raise CliError("layers.structure_fields.{}: the layer has no property '{}' "
                               "(it has: {})".format(key, c, ", ".join(names)))
            fld[key] = c
        dflt = ly.get("structure_defaults") or {}
        dk = dflt.get("kind", structmod.KIND_CULVERT)
        if dk not in STRUCT_KINDS:
            raise CliError("layers.structure_defaults.kind is '{}', not one of: {}".format(
                dk, ", ".join(STRUCT_KINDS)))
        dw = num(dflt.get("width_ft"), 4.0)
        dh = num(dflt.get("height_ft"), 4.0)
        kept = near(feats, "line")
        dropped("structures", feats, kept)
        i = 0
        for parts, at in kept:
            for line in parts:
                if len(line) < 2:
                    continue
                g = lambda k: at.get(fld[k]) if fld[k] else None
                ktxt = str(g("S_KIND") or "").lower()
                kind = (structmod.KIND_BRIDGE if "bridge" in ktxt else
                        structmod.KIND_NOTCH if any(w in ktxt for w in ("notch", "breach", "open"))
                        else structmod.KIND_CULVERT if ktxt else dk)
                shape_txt = str(g("S_SHAPE") or "").lower()
                shape = "pipe" if any(w in shape_txt for w in ("pipe", "round", "circ", "cmp")) \
                    else "box"
                w_ft = num(g("S_WIDTH"), dw)
                h_ft = w_ft if shape == "pipe" else num(g("S_HEIGHT"), dh)
                inv_u, inv_d = num(g("S_INV_UP")), num(g("S_INV_DN"))
                structs.append(structmod.Structure(
                    kind, line, w_ft * FT, h_ft * FT, int(num(g("S_BARRELS"), 1) or 1), shape,
                    inv_u * FT if inv_u is not None else None,
                    inv_d * FT if inv_d is not None else None,
                    name=str(g("S_NAME") or "{} {}".format(kind, i + 1))))
                # 3.10.90: the facility a bridge carries (road / rail) for the bridge check
                structs[-1].carries = bsnap.facility_kind(at)
                structmod.label_source(structs[-1], at)          # 3.14.1: OSM = mapped only
                i += 1
    st.structures = structs
    # 3.204.0: optional user culverts (empty = off; merged with inventory in the workflow)
    user_rows = []
    upath = cfg.path_of(ly.get("user_culverts"))
    if upath:
        cgmod = importlib.import_module(PKG + ".core.culvert_guess")
        parse_user_features, read_user_file = cgmod.parse_user_features, cgmod.read_user_file
        low = upath.lower()
        if low.endswith((".gpkg", ".csv")):
            mk = None
            _gpkg_notes = []
            if low.endswith(".gpkg") and getattr(setup.frame, "osr", None) is not None:
                def mk(srs_id, _fr=setup.frame, _path=upath, _notes=_gpkg_notes):
                    fn, note = _user_gpkg_transform(_fr, _path, srs_id)
                    if note:
                        _notes.append(note)
                    return fn
            try:
                recs, unotes = read_user_file(upath, make_transform=mk, strict=True)
            except ValueError as e:
                raise CliError("layers.user_culverts: {}".format(e))
            notes.extend(unotes)
            notes.extend(_gpkg_notes)
            if low.endswith(".csv") and recs:
                recs = _user_rows_to_work(recs, setup, vcrs, dem_projected)
            user_rows = [r for r in recs
                         if in_box(np.asarray([[r["x"], r["y"]]], dtype=float),
                                   center_xy, radius)]
            if recs and not user_rows:
                notes.append("layers.user_culverts: none of its {} culvert(s) lies within "
                             "{:.0f} mi of the dam; check that it is in the DEM's CRS".format(
                                 len(recs), radius / MILE))
        else:
            feats = cache.in_work(upath, setup, vcrs, dem_projected)
            items = []
            for kind, parts, props in feats:
                if kind == "line":
                    for ln in parts:
                        if len(ln) >= 2 and in_box(np.asarray(ln, dtype=float), center_xy, radius):
                            mid = (float(ln[0][0] + ln[-1][0]) / 2.0,
                                   float(ln[0][1] + ln[-1][1]) / 2.0)
                            items.append((props, mid,
                                          [(float(q[0]), float(q[1])) for q in ln]))
                elif kind == "point":
                    for ln in parts:
                        for q in ln:
                            xy = (float(q[0]), float(q[1]))
                            if in_box(np.asarray([xy], dtype=float), center_xy, radius):
                                items.append((props, xy, None))
            recs, unotes = parse_user_features(items)
            notes.extend(unotes)
            user_rows = recs
            if feats and not items:
                notes.append("layers.user_culverts: none of its {} feature(s) lies within "
                             "{:.0f} mi of the dam; check that it is in the DEM's CRS".format(
                                 len(feats), radius / MILE))
    st.user_culverts = user_rows
    # DEM conditioning
    ed = condmod.Edits()
    feats = layer("channels")
    if feats is not None:
        w = ly.get("channel_width_ft", 15.0) * FT
        dpt = ly.get("channel_depth_ft", 1.0) * FT
        kept = near(feats, "line")
        dropped("channels", feats, kept)
        i = 0
        for parts, _pr in kept:
            for line in parts:
                if len(line) >= 2:
                    i += 1
                    ed.channels.append(condmod.ChannelBurn(line, w, dpt,
                                                           name="channel {}".format(i)))
    feats = layer("ponds")
    if feats is not None:
        dpt = ly.get("pond_depth_ft", 5.0) * FT
        kept = near(feats, "polygon")
        dropped("ponds", feats, kept)
        i = 0
        for parts, _pr in kept:
            for ring in parts:
                if len(ring) >= 3:
                    i += 1
                    ed.ponds.append(condmod.PondLower(ring, dpt, name="pond {}".format(i)))
    st.edits = None if ed.empty() else ed
    feats = layer("refine_lines")
    st.refine_lines = []
    if feats is not None:
        kept = near(feats, "line")
        dropped("refine_lines", feats, kept)
        st.refine_lines = [p for parts, _pr in kept for p in parts if len(p) >= 2]
    # 3.153.0: Boann breaklines (road / rail / levee lines; crests from model.breakline_dem)
    feats = layer("breaklines")
    st.boann_breaklines = []
    if feats is not None:
        kept = near(feats, "line")
        dropped("breaklines", feats, kept)
        for parts, pr in kept:
            nm = str((pr or {}).get("name") or (pr or {}).get("NAME") or "")
            for p in parts:
                if len(p) >= 2:
                    st.boann_breaklines.append(
                        (nm or "line {}".format(len(st.boann_breaklines) + 1),
                         np.asarray(p, dtype=float)))
    feats = layer("gauges")
    st.gauges = []
    if feats is not None:
        gname = ly.get("gauge_name_field") or ""
        kept = near(feats, "point")
        dropped("gauges", feats, kept)
        xy, ids = _point_ids(kept, gname or None)
        st.gauges = [{"name": ids[i] if gname else "gauge {}".format(i + 1),
                      "xy": (float(xy[i][0]), float(xy[i][1]))} for i in range(len(xy))]
    if st.structures:
        notes.append("{} culvert/bridge/notch structure(s) read".format(len(st.structures)))
    if st.user_culverts:
        notes.append("{} user culvert(s) read".format(len(st.user_culverts)))
    return notes


class Prepared(object):
    """Everything run_dam needs for one dam."""

    def __init__(self, dam, st, setup, dam_xy, inflow_xy, folder, notes):
        self.dam, self.st, self.setup = dam, st, setup
        self.dam_xy, self.inflow_xy, self.folder, self.notes = dam_xy, inflow_xy, folder, notes


def prepare(cfg, opts, row=None, cache=None, layers=None, need_models=True, scenario=None,
            pool_ft=None):
    """Dam, settings, terrain and layers for one dam from the configuration (and a table row).
    `scenario` overrides scenario.type ('sunny' or 'flood'); 'per_dam' looks in the dam's folder."""
    d = dam_dict(cfg, row)
    dam = build_dam(d)
    pt = d.get("point")
    if not pt:
        raise CliError("the dam's point (dam.point = [x, y] in the DEM's CRS) is required")
    out_root = cfg.get_path("output", "folder")
    if not out_root:
        raise CliError("output.folder is required")
    folder = os.path.join(out_root, safe_name(dam.dam_id))
    setup = open_dem(cfg, pt, cache)
    dam_xy = setup.frame.xy(pt[0], pt[1])
    inflow_xy = None
    if d.get("inflow_point"):
        ip = d["inflow_point"]
        check_in_dem(ip, setup.dem_bounds, "the breach inflow point")
        inflow_xy = setup.frame.xy(ip[0], ip[1])
    st = build_settings(cfg, opts, need_models)
    if d.get("breach_point"):
        # 3.169.0: the QGIS tool's BREACH_POSITION for the command line - the breach starts here
        # (st.breach_xy): the dam point is not moved to mid-crest or by the check
        bp = d["breach_point"]
        check_in_dem(bp, setup.dem_bounds, "the breach point")
        st.breach_xy = setup.frame.xy(bp[0], bp[1])
    # 3.10.90 (as the QGIS tools' _record("DEM", ...)): run_report.json settings.input_files.DEM
    # is the road surface the ND 5.2 tool reads overtopping against (and the run manifest's)
    dem_path = cfg.path_of(cfg.section("dem").get("path"))
    if dem_path and os.path.isfile(dem_path):
        st.input_files = dict(getattr(st, "input_files", None) or {}, DEM=dem_path)
    files = nd_data.dam_input_files(folder)
    scen = scenario or cfg.get("scenario", "type", workflow.SCENARIO_SUNNY)
    if scen == "per_dam":
        scen = workflow.SCENARIO_FLOOD if "pmf_inflow" in files or cfg.get_path(
            "scenario", "inflow_csv") else workflow.SCENARIO_SUNNY
    st.scenario = scen
    if workflow.no_breach_tier_problem(st.scenario, st.tier):        # 3.19.0
        raise brmod.BreachInputError(workflow.no_breach_tier_problem(st.scenario, st.tier))
    if files.get("breach"):
        st.user_hydrograph = files["breach"]
    if st.breach_method == brmod.METHOD_USER:
        if not st.user_hydrograph:
            raise brmod.BreachInputError(
                "own-hydrograph method: give breach.user_csv or put breach_hydrograph.csv in "
                "the dam's inputs folder")
        if not os.path.isfile(st.user_hydrograph):
            raise CliError("the hydrograph CSV does not exist: {}".format(st.user_hydrograph))
    notes = list(setup.notes)
    # v3.13.0 (PierreD): the inflow toe band's downstream slope from the DWR record when F_DS /
    # dam.ds_slope_h is empty (the dam folder's DWR dams, else the suite's / offline pack's)
    n = importlib.import_module(PKG + ".core.dwr_slope").apply_to_dam(dam, folder)
    if n:
        notes.append(n)
    dem_projected = True
    notes += apply_layers(st, cfg, setup, dam_xy, layers or LayerCache(), dem_projected)
    if st.scenario in workflow.FLOOD_SCENARIOS:
        st.flood = build_flood(cfg, dam, files, pool_ft)
    else:                                                    # 3.19.0: sunny-day starting pool
        sc = cfg.section("scenario")
        kind = sc.get("start_pool") or brmod.START_TOP
        if kind != brmod.START_TOP:
            wse = (pool_ft if pool_ft is not None else sc.get("normal_pool_ft")) \
                if kind == brmod.START_NORMAL else sc.get("start_wse_ft")
            brmod.set_start_pool(dam, kind, wse)
            notes.append("Sunny day starts {:.2f} ft below the top of dam ({}), not at the top "
                         "of dam (ND 5.1.1).".format(dam.start_below_top_ft,
                                                     brmod.START_POOL_TEXT[kind]))
    prepared = Prepared(dam, st, setup, dam_xy, inflow_xy, folder, notes)
    prepared.dem_xy = (float(pt[0]), float(pt[1]))   # the point in the DEM file's CRS
    return prepared


# --------------------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------------------
def _describe_result(res, writer):
    say()
    say("Results: " + res.folder)
    labels = {"depth": "Depth (Max)", "velocity": "Velocity (Max)", "arrival": "Arrival Time",
              "wse": "WSE (Max)", "dv": "D x V (Max)"}
    actual = getattr(writer, "actual", lambda p: p)
    for k, p in res.final.items():
        say("  {:15s} {}".format(labels.get(k, k), actual(p)))
    if res.increment.get("depth"):
        say("  {:15s} {}".format("Incremental", actual(res.increment["depth"])))
    for k in ("report_md", "report_html", "eap_map"):
        p = getattr(res, k, "")
        if p and os.path.exists(p):
            say("  {:15s} {}".format(k.replace("_", " "), p))


def _print_summary(res):
    for w in res.warnings:
        say("Check: " + str(w))
    for k, v in res.summary.items():
        say("{}: {}".format(k, v))


def _flag_of(d, row=None):
    """3.10.23: the structure_flags entry of a dam (its dam_id / nid_id / structure_id, or a
    table row's NID / structure id columns); None when not flagged."""
    for k in ("dam_id", "nid_id"):
        e = sflags.lookup(d.get(k))
        if e:
            return e
    e = sflags.lookup(structure_id=d.get("structure_id"))
    if e:
        return e
    for k, v in (row or {}).items():
        lk = str(k).lower()
        if lk in ("nidid", "nid_id", "national_id", "national_i", "federal_id"):
            e = sflags.lookup(nid_id=v)
        elif lk in ("structure_id", "structure_"):
            e = sflags.lookup(structure_id=v)
        if e:
            return e
    return None


def _structure_points(structures):
    """Every vertex of the culvert / bridge lines as (x, y). Same as
    algorithms.structure_points; algorithms imports QGIS, so the CLI does not."""
    pts = []
    for s in ([] if structures is None else structures):
        line = getattr(s, "line", None)
        for p in ([] if line is None else line):
            pts.append((float(p[0]), float(p[1])))
    return pts


def _probe_top_ft(terrain, dam_xy):
    """The rundam gate's fill when the top of dam is empty: highest DEM point within 30 m.
    Returned, not written onto the dam. run_dam fills a missing top itself (98th percentile);
    writing the gate's value first would change that CLI result."""
    try:
        local = terrain.read((dam_xy[0] - 40, dam_xy[1] - 40,
                              dam_xy[0] + 40, dam_xy[1] + 40), 10.0)
        zz = local.masked()
        xx, yy = np.meshgrid(local.x_centers(), local.y_centers())
        sel = (np.hypot(xx - dam_xy[0], yy - dam_xy[1]) <= 30.0) & np.isfinite(zz)
        if sel.any():
            return float(np.nanmax(zz[sel])) / FT
    except Exception:                                      # noqa: BLE001 - the gate says why
        return None
    return None


def preflight_checks(p):
    """The rundam solve gate (algorithms.RunDamAlgorithm.processAlgorithm), without QGIS.

    Same checks: the DEM covers the dam, the hydrograph has a peak and a volume, the flood
    program starts (a .py engine is not smoked), and structure points that were kept fall in
    the study box. A failure stops the run. Nothing here is written onto the dam: a missing
    top of dam is filled only on a copy, and the dam-point check is not run (run_dam does
    that, and an earlier result in its cache would be reused)."""
    import copy
    sg = importlib.import_module(PKG + ".core.solve_gate")
    dam, st = p.dam, p.st
    xy = (float(p.dam_xy[0]), float(p.dam_xy[1]))
    gate = []
    files = getattr(st, "input_files", None) or {}
    dem_path = files.get("DEM") if isinstance(files, dict) else None
    dem_xy = getattr(p, "dem_xy", None) or xy
    if dem_path and os.path.isfile(dem_path):
        hit = sg.dem_covers_files([dem_path], dem_xy)
        # An ESRI ASCII grid carries no CRS. raster_info then fails "no CRS", but the CLI
        # has already opened that grid and refused a point outside it (check_in_dem). A
        # GeoTIFF with no CRS never gets here: open_dem rejects it. Do not stop a run the
        # ASCII reader accepts.
        if (hit["status"] == "fail" and hit.get("title") == "One CRS"
                and "no CRS" in (hit.get("detail") or "")):
            bounds = getattr(p.setup, "dem_bounds", None)
            if bounds and len(bounds) == 4:
                xmin, ymin, xmax, ymax = bounds
                x, y = dem_xy
                if xmin <= x <= xmax and ymin <= y <= ymax:
                    hit = sg.check(
                        "ok", "DEM covers the dam",
                        "the dam is inside the terrain the CLI opened (the file has no CRS tag)")
        gate.append(hit)
    else:
        gate.append(sg.check("fail", "DEM covers the dam", "no DEM file",
                             "Choose the terrain raster."))
    try:
        probe = dam
        if getattr(dam, "top_of_dam_ft", None) is None:
            probe = copy.copy(dam)
            filled = _probe_top_ft(p.setup.terrain, xy)
            if filled is not None:
                probe.top_of_dam_ft = filled
                probe._top_from_dem = True
        if st.scenario in workflow.FLOOD_SCENARIOS:
            hy, _nb, _fr = workflow._flood_hydrographs(probe, st, [])
        else:
            hy = brmod.make_hydrograph(probe, st.breach_method, st.overrides,
                                       st.user_hydrograph)
        if hy is None:
            stats = sg.check("fail", "Hydrograph", "the flood does not cause a breach",
                             "Check the inflow and the failure trigger.")
        else:
            stats = sg.hydro_stats(list(hy.t_s), list(hy.q_cms))
        gate.append(stats)
    except brmod.BreachInputError as e:
        gate.append(sg.check("fail", "Hydrograph", str(e),
                             "Check storage, height, and the breach parameters."))
    if st.lisflood_exe:
        gate.append(sg.lisflood_smoke(st.lisflood_exe, os.path.join(p.folder, "_smoke")))
    cap = float(st.max_extent_mi) * 1609.344
    box = (xy[0] - cap, xy[1] - cap, xy[0] + cap, xy[1] + cap)
    pts = _structure_points(getattr(st, "structures", None))
    if pts:
        gate.append(sg.structures_in_extent(pts, box))
    return gate


def _preflight_fail_text(checks):
    fails = [c for c in checks if c.get("status") == "fail"]
    if not fails:
        return ""
    lines = ["{}: {}".format(c["title"], c["detail"]) for c in fails]
    return "Preflight failed before the solve. " + " | ".join(lines)


def apply_preflight(p, as_json=False):
    """Print the gate and return 1 when a check failed, else 0. Does not start a flood.
    --json writes one object to stdout and nothing else there."""
    checks = preflight_checks(p)
    failed = _preflight_fail_text(checks)
    if as_json:
        sys.stdout.write(json.dumps({"ok": not failed, "checks": checks}) + "\n")
        sys.stdout.flush()
    else:
        for item in checks:
            say("{} {}: {}".format(item["status"].upper(), item["title"], item["detail"]))
    if failed:
        sys.stderr.write("ndbreach: {}\n".format(failed))
        return 1
    return 0


def cmd_run(args):
    cfg = load_config(args.config)
    if args.output:
        cfg.data["output"]["folder"] = os.path.abspath(args.output)
    flag = _flag_of(dam_dict(cfg))
    if flag and not sflags.allowed(getattr(args, "allow_flagged_structure", False)):
        raise CliError(sflags.refusal(flag, "breach run", dam_dict(cfg).get("dam_id"),
                                      "--allow-flagged-structure or {}=1".format(
                                          sflags.ENV_ALLOW)))
    if flag:
        say(sflags.overridden_text(flag, dam_dict(cfg).get("dam_id")))
    try:
        p = prepare(cfg, args)
    except brmod.BreachInputError as e:
        raise CliError(str(e))
    say("Model CRS {}; DEM elevations in {}".format(p.setup.work_srs,
                                                    getattr(p.setup.terrain, "z_note", "?")))
    for n in p.notes:
        say(n)
    _dwr_line_run(cfg, p)                                     # 3.167.0: as the batch does
    say("Dam {}: LISFLOOD-FP {}{}; scenario {}; cell {:g} m; output {}".format(
        p.dam.dam_id, p.st.lisflood_exe,
        " + ANUGA" if p.st.tier == workflow.TIER_BOTH else "", p.st.scenario,
        p.st.cell_size_m, p.folder))
    stopped = apply_preflight(p)
    if stopped:
        return stopped
    pr = Progress()
    t0 = time.time()
    try:
        res = workflow.run_dam(p.dam, p.dam_xy, p.st, p.setup.terrain, p.setup.writer, p.folder,
                               p.inflow_xy, pr.progress, pr.log, pr.cancel)
        _hecras_stage(p, res, pr.log)
    except workflow.HecRasStageError as e:
        sys.stderr.write("ndbreach: {}\n".format(e))
        return 1
    except lfmod.Cancelled:
        say("Cancelled.")
        return 130
    except brmod.BreachInputError as e:
        raise CliError(str(e))
    except lfmod.ModelError as e:
        sys.stderr.write("ndbreach: model error: {}\n".format(e))
        return 1
    _print_summary(res)
    _describe_result(res, p.setup.writer)
    say("Finished in {:.1f} min.".format((time.time() - t0) / 60.0))
    return 0


def _batch_others(points, i, xy, frame, radius_m=3000.0):
    """3.20.11: the other dams of a batch table within radius_m of row i (point xy, DEM CRS) as
    [(id, (x, y) in the work CRS, height ft or None)] for the dam point check (G7c), or None."""
    try:
        here = frame.xy(xy[0], xy[1])
    except Exception:                                   # noqa: BLE001
        return None
    out = []
    for pt in points or ():
        j, did, x, y = pt[:4]
        h = pt[4] if len(pt) > 4 else None
        if j == i:
            continue
        try:
            w = frame.xy(x, y)
        except Exception:                               # noqa: BLE001
            continue
        d = math.hypot(w[0] - here[0], w[1] - here[1])
        if 0.0 < d <= radius_m:
            out.append((did, (float(w[0]), float(w[1])), h))
    return out or None


def _hecras_stage(p, res, log, unattended=False):
    """3.10.66: model.tier 'hecras' (LISFLOOD-FP then HEC-RAS 2D) runs the HEC-RAS 2D stage
    after LISFLOOD-FP, as in QGIS (it was skipped). Raises workflow.HecRasStageError.
    `unattended` (audit R6): the batch command - the HEC-RAS wall clock then defaults to
    hecras_engine.BATCH_TIMEOUT_S (12 h) unless NDBREACH_HECRAS_TIMEOUT_S says otherwise."""
    if p.st.tier != workflow.TIER_HECRAS or not res.summary.get("breach_occurs", True):
        return
    log("HEC-RAS 2D stage\u2026 (the LISFLOOD-FP rasters are kept as 'LISFLOOD-FP <name>'{})"
        .format("; unattended: a 12 h wall-clock limit per compute and preprocess step unless "
                "NDBREACH_HECRAS_TIMEOUT_S says otherwise" if unattended else ""))
    # audit M18 (3.17.7): Ctrl-C (CANCEL["flag"], _install_sigint) stops the Wine preprocess
    # and RasUnsteady through wallclock.stop_group - start_new_session keeps the terminal's
    # SIGINT away from them - and lfmod.Cancelled reaches the command's cancel exit (130)
    # 3.20.11 (critique 7): the modelled point when the dam point check moved it
    workflow.run_hecras_stage(p.folder, res, p.setup.writer, p.st,
                              workflow.hecras_dam_xy(res, p.dam_xy), log,
                              unattended=unattended, cancel=lambda: CANCEL["flag"])


def cmd_hydrograph(args):
    cfg = load_config(args.config)
    d = dam_dict(cfg)
    try:
        dam = build_dam(d, need_top=True)
        hy = brmod.make_hydrograph(dam, cfg.get("breach", "method", brmod.METHOD_PIPING),
                                   breach_overrides(cfg),
                                   cfg.get_path("breach", "user_csv") or None)
    except brmod.BreachInputError as e:
        raise CliError(str(e))
    except OSError as e:
        raise CliError("cannot read the hydrograph CSV: {}".format(e))
    out = args.output_file
    if not out:
        root = cfg.get_path("output", "folder") or cfg.base
        out = os.path.join(root, safe_name(dam.dam_id), "breach_hydrograph.csv")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    hy.to_csv(out)
    say("Hydrograph: " + out)
    try:
        products = importlib.import_module(PKG + ".core.products")
        svg = os.path.splitext(out)[0] + ".svg"
        with open(svg, "w", encoding="utf-8", newline="") as f:
            f.write(products.hydrograph_plot(hy))
        say("Plot: " + svg)
    except Exception as e:
        say("No plot: {}".format(e))
    for k, v in hy.summary().items():
        say("{}: {}".format(k, v))
    for n in hy.notes:
        say("Check: " + n)
    return 0


def cmd_estimate(args):
    cfg = load_config(args.config)
    try:
        p = prepare(cfg, args)
        plan = workflow.preview(p.dam, p.dam_xy, p.st, p.setup.terrain, p.inflow_xy, p.folder)
    except brmod.BreachInputError as e:
        raise CliError(str(e))
    for n in p.notes:
        say(n)
    if not plan.get("breach_occurs"):
        say("The dam does not fail in this flood: there is nothing to model.")
        return 0
    say("Timing a test flood...")
    with tempfile.TemporaryDirectory(prefix="ndbreach_cal_") as tmp:
        try:
            rate = lfmod.calibrate(p.st.lisflood_exe, tmp, p.st.threads,
                                   boann_precision=p.st.boann_precision)
        except lfmod.ModelError as e:
            raise CliError("the test flood did not run: {}".format(e))
    if not rate:
        sys.stderr.write("ndbreach: the LISFLOOD-FP test flood did not run; use `check`\n")
        return 1
    est = estmod.estimate(plan, rate, p.st.tier == workflow.TIER_BOTH)
    for ln in estmod.describe(plan, est):
        say(ln)
    # audit P2: the measured speed sets the automatic wall-clock limit of a run (6 x the
    # estimate instead of 24 h) when the configuration carries it
    say("LISFLOOD-FP speed on this computer: {:.0f} cell-seconds per second (set "
        "model.lisflood_rate to this for an automatic wall-clock limit of {:g} x the "
        "estimate).".format(rate, lfmod.WALL_ESTIMATE_FACTOR))
    return 0


def cmd_preflight(args):
    """D46: the same solve gate `run` uses, and no flood. --json is one object on stdout."""
    cfg = load_config(args.config)
    if getattr(args, "output", ""):
        cfg.data["output"]["folder"] = os.path.abspath(args.output)
    try:
        p = prepare(cfg, args)
    except brmod.BreachInputError as e:
        raise CliError(str(e))
    for n in p.notes:
        if not args.json:
            say(n)
    return apply_preflight(p, as_json=bool(args.json))


def cmd_check(args):
    exe = args.lisflood or nd_data.detect_lisflood()
    py = args.anuga_python or nd_data.detect_anuga_python()
    lines, bad = [], False
    lines.append("OK Python {} at {}".format(sys.version.split()[0], sys.executable))
    lines.append("OK numpy {}".format(np.__version__))
    if have_gdal():
        from osgeo import gdal
        lines.append("OK GDAL {} (GeoTIFF, VRT and other formats readable)".format(
            gdal.VersionInfo("RELEASE_NAME")))
    else:
        lines.append("NOTE GDAL's Python bindings (osgeo) are not available here: only ESRI "
                     "ASCII DEMs work, and rasters are written as .asc. Use QGIS's Python "
                     "for GeoTIFFs.")
    with tempfile.TemporaryDirectory(prefix="ndbreach_check_") as tmp:
        if not exe:
            lines.append("PROBLEM LISFLOOD-FP not found. Build it with scripts/install_macos.sh "
                         "(or build_lisflood_macos.sh), or pass --lisflood / set "
                         "NDBREACH_LISFLOOD.")
            bad = True
        else:
            r = lfmod.check_lisflood(exe, os.path.join(tmp, "lisflood"))
            ok = r["ok"] and r.get("patched")
            bad = bad or not ok
            lines.append(("OK " if ok else "PROBLEM ") + "LISFLOOD-FP ({}): {}".format(
                exe, r["message"]))
            if r["ok"] and not r.get("velocity"):       # M21: a build that writes no .maxVc
                lines.append("PROBLEM LISFLOOD-FP ({}): the test run wrote no maximum velocity "
                             "(.maxVc) - the ACER depth-velocity hazard needs it, and a run on "
                             "this build would report velocity-driven HIGH cells as low. Use a "
                             "patched build (scripts/build_lisflood_*.sh) or the built-in "
                             "engine.".format(exe))
        if py:
            a = anmod.check_anuga(py, tmp)
            bad = bad or not a["ok"]
            lines.append(("OK " if a["ok"] else "PROBLEM ") + "ANUGA ({}): {}".format(
                py, a["message"]))
        else:
            lines.append("NOTE ANUGA: no conda environment named like 'anuga' found (only "
                         "needed for the ANUGA tier)")
    for ln in lines:
        (sys.stderr if ln.startswith("PROBLEM") else sys.stdout).write(ln + "\n")
    sys.stdout.flush()
    return 1 if bad else 0


def cmd_template(args):
    text = template_text()
    if args.output_file:
        with open(args.output_file, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        say("Wrote " + args.output_file)
    else:
        sys.stdout.write(text)
    return 0


def cmd_culvert_precheck(args):
    cp = importlib.import_module(PKG + ".core.culvert_precheck")
    return cp.main(args.rest)


def cmd_culvert_prep(args):
    """3.12.3: a corrected COPY of a structures layer from the culvert pre-check."""
    cp = importlib.import_module(PKG + ".core.culvert_prep")
    return cp.main(args.rest)


def cmd_hecras_qa(args):
    """3.212.0: read-only HEC-RAS QA of a finished plan HDF."""
    qa = importlib.import_module(PKG + ".core.hecras_qa")
    return qa.main(args.rest)


def cmd_hecras_reexport(args):
    """3.10.79: the HEC-RAS rasters of a finished run again from its plan HDF and terrain."""
    eng = importlib.import_module(PKG + ".core.hecras_engine")
    try:
        rep = eng.reexport_hecras_results(
            args.run_dir, out_dir=args.out or None, hdf=args.hdf or None,
            terrain=args.terrain or None, like=args.grid or None, t0_hr=args.t0_hr,
            arrival_depth_ft=args.arrival_depth_ft, terrain_z=args.terrain_z or None,
            overwrite=args.overwrite, log=say, depth_basis=args.depth_basis or None,
            fine_rasters=False if args.no_fine_raster else None)
    except (eng.HecRasEngineError, eng.hecras.HecRasError, ValueError) as e:
        raise CliError(str(e))
    say("depth basis written: {}".format(rep["depth_basis"]))
    tr = rep.get("depth_terrain") or {}
    if tr.get("source"):
        say("terrain: {} {} ({})".format(tr["source"], tr.get("path"), tr.get("sample")))
    dc = rep.get("datum_check") or {}
    if dc.get("status"):
        say("datum check: {}".format(dc["status"]))
    for w in rep.get("warnings") or []:
        say("WARNING: " + w)
    for k, a in rep["areas_by_basis"].items():
        say("{:<9} wet {:,.0f} ac, >=0.1 ft {:,.0f} ac, >=1 ft {:,.0f} ac".format(
            k, a["wet_ac"], a["ge_0p1ft_ac"], a["ge_1ft_ac"]))
    return 0


def cmd_anuga_status(args):
    """3.12.2: the detached ANUGA workers of a dam folder (core/anuga_detach.py). Exit 0 when
    none is waiting, 4 when one is running or finished without products ('run CONFIG
    --resume' with the same configuration finishes it)."""
    det = importlib.import_module(PKG + ".core.anuga_detach")
    folder = args.dam_folder
    waiting = False
    for sub in ("anuga", "anuga_base"):
        wd = os.path.join(folder, workflow.MODEL_FOLDER, sub)
        if not os.path.isfile(det.status_path(wd)):
            continue
        w = det.worker_state(wd)
        stt = w["status"] or {}
        lp = det.last_progress(stt.get("log") or os.path.join(wd, det.LOG_NAME))
        pend = w["state"] == det.RUNNING or (w["state"] == det.FINISHED and not w["processed"])
        waiting = waiting or pend
        say("{}: {}{} - pid {}, started {}{}{}".format(
            sub, w["state"], " (products built)" if w["processed"] else "", stt.get("pid"),
            stt.get("started_utc"), ", ended " + stt["ended_utc"] if stt.get("ended_utc") else "",
            ", last progress {:.1f} % {}".format(lp[0], lp[1]) if lp else ""))
    if not waiting:
        say("no ANUGA run is waiting in {}".format(folder))
        return 0
    say("finish it: ndbreach_cli.py run CONFIG --resume (the same configuration), or in QGIS "
        "'Finish an ANUGA run after QGIS closed' (qgis_process run ndbreach:finishanuga -- "
        "DAM_FOLDER=...)")
    return 4


def cmd_selftest(args):
    st = importlib.import_module(PKG + ".core.selftest")
    return st.main(args.rest)


# -- batch -----------------------------------------------------------------------------
def read_dams_table(path):
    """(headers, rows) of the dams CSV."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        raise CliError("cannot read the dams table {}: {}".format(path, e.strerror or e))
    if not text.strip():
        raise CliError("the dams table {} is empty".format(path))
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rd = csv.DictReader(text.splitlines(), dialect=dialect)
    rows = list(rd)
    heads = [h for h in (rd.fieldnames or []) if h is not None]
    if not heads or not rows:
        raise CliError("the dams table {} has no rows".format(path))
    return heads, rows


def map_columns(headers, cfg):
    """({F_KEY: column}, [messages], (x column, y column))"""
    auto, _how = nd_data.suggest_fields(headers)
    given = cfg.get("batch", "fields", {}) or {}
    fld, used = {}, []
    lower = {h.lower(): h for h in headers}
    for key in given:
        if key not in BATCH_FIELD_KEYS:
            raise CliError("batch.fields: unknown key '{}'{}; keys are: {}".format(
                key, _suggest(key, BATCH_FIELD_KEYS), ", ".join(BATCH_FIELD_KEYS)))
    for key in BATCH_FIELD_KEYS:
        chosen = given.get(key)
        if chosen:
            if chosen not in headers:
                raise CliError("batch.fields.{}: the table has no column '{}' (it has: {})".format(
                    key, chosen, ", ".join(headers)))
            fld[key] = chosen
        elif key in auto:
            fld[key] = auto[key]
            used.append("{} -> {}".format(key, auto[key]))
        else:
            fld[key] = ""

    def pick(explicit, names, what):
        if explicit:
            if explicit not in headers:
                raise CliError("batch.{}: the table has no column '{}' (it has: {})".format(
                    what, explicit, ", ".join(headers)))
            return explicit
        for n in names:
            if n in lower:
                return lower[n]
        return ""
    xc = pick(cfg.get("batch", "x_field"), X_NAMES, "x_field")
    yc = pick(cfg.get("batch", "y_field"), Y_NAMES, "y_field")
    return fld, used, (xc, yc)


def _batch_scenario(cfg, folder):
    t = cfg.get("scenario", "type", workflow.SCENARIO_SUNNY)
    if t == "per_dam":
        files = nd_data.dam_input_files(folder)
        return workflow.SCENARIO_FLOOD if "pmf_inflow" in files else workflow.SCENARIO_SUNNY
    return t


def cmd_batch(args):
    cfg = load_config(args.config)
    if args.output:
        cfg.data["output"]["folder"] = os.path.abspath(args.output)
    headers, rows = read_dams_table(args.dams)
    fld, used, (xc, yc) = map_columns(headers, cfg)
    if used:
        say("Columns matched by name: " + "; ".join(used))
    dflt = cfg.section("dam")
    area_note = nd_data.normal_area_note(headers, fld)              # 3.190.0
    first = not int(getattr(args, "only_row", 0) or 0)              # not in a worker's child
    if area_note and first:
        say(area_note)
    # 3.190.0: the dam section speaks for a column the table does not have, for every dam
    whole = ["{} = {}".format(dk, dflt[dk]) for key, dk in BATCH_TO_DAM.items()
             if not fld.get(key) and dflt.get(dk) not in (None, "")
             and not (key == "F_AREA" and area_note)]
    if whole and first:
        say("Check: the table has no column for these, so every dam gets the value of the "
            "config's dam section{}: {}".format(
                " (still the template's example dam)" if dflt.get("dam_id") ==
                TEMPLATE["dam"]["dam_id"] else "", "; ".join(whole)))
    for key, dk, what in (("F_ID", "dam_id", "the dam ID"),
                          ("F_HEIGHT", "dam_height_ft", "the dam height (ft)"),
                          ("F_STORAGE", "storage_top_acft", "the storage at the top of dam")):
        if not fld.get(key) and dflt.get(dk) is None:
            raise CliError("no column was found for {} ({}); name it in batch.fields, e.g. "
                           "\"batch\": {{\"fields\": {{\"{}\": \"YOUR_COLUMN\"}}}}".format(
                               what, key, key))
    if not (xc and yc):
        raise CliError("the dams table needs point columns (x and y in the DEM's CRS, or "
                       "lon/lat with batch.crs): name them in batch.x_field / batch.y_field. "
                       "Columns: {}".format(", ".join(headers)))
    out_root = cfg.get_path("output", "folder")
    if not out_root:
        raise CliError("output.folder is required")
    os.makedirs(out_root, exist_ok=True)
    if args.limit:
        rows = rows[:args.limit]
    skip_done = cfg.get("batch", "skip_done", True)
    cache, layers = {}, LayerCache()
    batch_crs = cfg.get("batch", "crs")
    dwr = _dwr_sources(cfg, headers)                                    # 3.20.13
    results = []
    n = max(1, len(rows))
    base_opts = args
    only_row = int(getattr(args, "only_row", 0) or 0)       # 3.20.0: a worker's one dam
    workers = 1 if only_row else bworkers.clamp_workers(getattr(args, "workers", 1))
    queue, seen = [], set()
    all_points = []          # 3.20.11: (row index, dam id, x, y in the DEM CRS, height ft or None)
    for j, r_ in enumerate(rows):
        xj, yj = num(r_.get(xc)), num(r_.get(yc))
        if xj is None or yj is None:
            continue
        try:
            if batch_crs:
                xj, yj = _batch_point_to_dem(cfg, cache, batch_crs, xj, yj)
        except Exception:                               # noqa: BLE001 - that row says why
            continue
        idj = (r_.get(fld["F_ID"]) or "").strip() if fld.get("F_ID") else ""
        hj = num(r_.get(fld["F_HEIGHT"])) if fld.get("F_HEIGHT") else None
        all_points.append((j, idj or "row{}".format(j + 1), xj, yj, hj))

    def run_one(i, row, dam_id, vals, folder, out, pr):
        """One dam in this process; True when the run was cancelled. 3.20.0: the body of the
        loop, so the dams a worker run could not take are run here afterwards."""
        say("=== {} ({}/{})".format(dam_id, i + 1, len(rows)))
        t0 = time.time()
        try:
            x, y = num(row.get(xc)), num(row.get(yc))
            if x is None or y is None:
                raise brmod.BreachInputError("no point coordinates ({}, {})".format(xc, yc))
            if batch_crs:
                x, y = _batch_point_to_dem(cfg, cache, batch_crs, x, y)
            vals["point"] = [x, y]
            scen = _batch_scenario(cfg, folder)
            pool = num(row.get(fld["F_POOL"])) if fld.get("F_POOL") else None
            p = prepare(cfg, base_opts, vals, cache, layers, True, scen, pool)
            if fld.get("F_DATUM"):                   # 3.12.0: the row's stated datum
                p.st.elev_datum_stated = (row.get(fld["F_DATUM"]) or "").strip()
                p.st.vertical_datum = None
            out["Scenario"] = p.st.scenario
            for note in p.notes:
                say(note)
            # 3.20.13: the dam's DWR dam line as its dam line, the point at its centre
            _dwr_line_cli(cfg, p, row, dam_id, dwr, layers)
            # 3.20.11: the table's other dams near this one, for the dam point check
            p.st.dam_point_others = _batch_others(all_points, i, (x, y), p.setup.frame)
            # 3.169.0: dam.inflow_point (and dam.breach_point) reach the run as they do in
            # "run" (batch passed None and ignored them). They are one point, so a table of
            # several dams cannot use them: they are dropped, and said.
            inflow_xy = p.inflow_xy
            if len(rows) > 1 and (inflow_xy is not None or p.st.breach_xy is not None):
                say("Check ({}): dam.inflow_point / dam.breach_point are one point and the table "
                    "has {} dams: not used (a batch of one dam uses them).".format(
                        dam_id, len(rows)))
                inflow_xy, p.st.breach_xy = None, None
            res = workflow.run_dam(p.dam, p.dam_xy, p.st, p.setup.terrain, p.setup.writer,
                                   p.folder, inflow_xy, pr.progress, pr.log, pr.cancel)
            _hecras_stage(p, res, pr.log, unattended=True)       # audit R6
            s = res.summary
            out["Dam_Point_Check"] = s.get("dam_point_check", "")       # 3.20.11
            out["Dam_Line"] = s.get("dam_line", "")                     # 3.20.13
            if not s.get("breach_occurs", True) and not s.get("no_breach_scenario"):
                out.update({"Status": "no breach",
                            "Message": "the dam does not fail in this flood"})
            else:
                out.update({"Status": "done", "Final_Model": s["final_model"],
                            "Peak_Breach_cfs": s["peak_breach_cfs"],
                            "Storage_At_Failure_acft": s["storage_at_failure_acft"],
                            "Flooded_ac": s["flooded_acres"], "Max_Depth_ft": s["max_depth_ft"],
                            "Max_Velocity_fps": s["max_velocity_fps"],
                            **_batch_metrics(s),
                            "Latest_Arrival_hr": s["latest_arrival_hr"],
                            "Receptors_Flooded": s.get("receptors_flooded", ""),
                            "Runs": s["lisflood_runs"],
                            "Domain_mi": "{} x {}".format(*s["domain_mi"]),
                            "Warnings": " | ".join(res.warnings)})
            for w in res.warnings:
                say("Check ({}): {}".format(dam_id, w))
        except lfmod.Cancelled:
            out.update({"Status": "cancelled"})
            return True
        except (lfmod.ModelError, brmod.BreachInputError, CliError,
                workflow.HecRasStageError) as e:
            out.update({"Status": "failed", "Message": str(e)[:500]})
            sys.stderr.write("ndbreach: {}: {}\n".format(dam_id, e))
        except Exception as e:
            out.update({"Status": "failed", "Message": "{}: {}".format(type(e).__name__, e)})
            sys.stderr.write("ndbreach: {}: {}\n".format(dam_id, traceback.format_exc()
                                                         if args.verbose else e))
        out["Minutes"] = round((time.time() - t0) / 60.0, 1)
        return False

    for i, row in enumerate(rows):
        if CANCEL["flag"]:
            break
        if only_row and i + 1 != only_row:
            continue
        vals = {}
        for key, dk in BATCH_TO_DAM.items():
            col = fld.get(key)
            if not col:
                continue
            raw = row.get(col)
            vals[dk] = ((raw or "").strip() or None) if dk in ("dam_id", "name") else num(raw)
        if fld.get("F_AREA"):
            vals["surface_area_top_ac"] = vals["surface_area_top_ac"] or None    # 0: not recorded
        elif area_note:
            vals["surface_area_top_ac"] = None
        # 3.190.0: a blank cell is this dam's missing value; the dam section (in the template an
        # example dam) does not fill it. A blank height or storage fails the dam
        blank = ["{} (the config's {} is not used)".format(dk, dflt[dk])
                 for dk in vals if vals[dk] is None and dflt.get(dk) not in (None, "")
                 and not (dk == "surface_area_top_ac" and area_note)]
        dam_id = str(vals.get("dam_id") or (not fld.get("F_ID") and dflt.get("dam_id"))
                     or "row{}".format(i + 1)).strip()
        vals["dam_id"] = dam_id
        folder = os.path.join(out_root, safe_name(dam_id))
        out = dict.fromkeys(BATCH_FIELDS, "")
        out.update({"Dam": dam_id, "Folder": folder})
        pr = Progress(100.0 * i / n, 100.0 * (i + 1) / n)
        flag = _flag_of(vals, row)                 # 3.10.23: a flagged structure is skipped
        if flag:
            out.update({"Structure_Flag": sflags.note(flag), "Hazard_Of_Record": "{} ({})".format(
                flag.get("hazard"), flag.get("hazard_source"))})
            if not sflags.allowed():
                out.update({"Status": "flagged", "Message": sflags.refusal(
                    flag, "breach run", dam_id, "{}=1".format(sflags.ENV_ALLOW))[:500]})
                say("{}: skipped, flagged structure: {}".format(dam_id, sflags.note(flag)))
                results.append(out)
                continue
            out["Structure_Flag"] += " (run allowed)"
        if skip_done and workflow.run_finished(folder) \
                and (cfg.get("model", "tier", workflow.TIER_LISFLOOD) != workflow.TIER_HECRAS
                     or workflow.hecras_done(folder)):
            out.update({"Status": "skipped", "Message": "already run (finished)"})
            results.append(out)
            continue
        if workers > 1 and folder in seen:                   # two workers, one folder
            out.update({"Status": "skipped",
                        "Message": "the same dam ID as an earlier row of the table"})
            results.append(out)
            continue
        seen.add(folder)
        results.append(out)
        if blank and first:
            say("Check ({}): blank in the table: {}".format(dam_id, "; ".join(blank)))
        if workers > 1:                                      # run after the list is known
            queue.append((i, row, dam_id, vals, folder, out, pr))
        elif run_one(i, row, dam_id, vals, folder, out, pr):
            break
    if queue:
        _batch_queue(args, cfg, out_root, queue, workers, run_one)
    results = [r for r in results if r["Status"]]            # cancelled before its turn
    path = getattr(args, "summary_file", "") or os.path.join(out_root, "Batch_Breach_Runs.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=BATCH_FIELDS)
        w.writeheader()
        w.writerows(results)
    counts = dict((k, sum(1 for r in results if r["Status"] == k))
                  for k in ("done", "failed", "skipped", "cancelled", "no breach", "flagged"))
    say("{done} run, {failed} failed, {skipped} skipped, {no breach} with no breach".format(
        **counts) + (", {} flagged structure(s) not run".format(counts["flagged"])
                     if counts["flagged"] else ""))
    say("Summary: " + path)
    if counts["cancelled"] or CANCEL["flag"]:
        return 130
    return 3 if counts["failed"] else 0


def _batch_queue(args, cfg, out_root, queue, workers, run_one):
    """3.20.0: run the queued dams as child processes of this same command, `workers` at a
    time (core/batch_workers.py). Each child is `batch ... --only-row N` and writes a one-row
    summary; its rows are filled in here. With one dam, or when the first child cannot be
    started, the dams run here one after another."""
    if len(queue) < 2:
        for job in queue:
            if CANCEL["flag"] or run_one(*job):
                break
        return
    used, each, text = bworkers.plan(workers, len(queue), args.threads or 0)
    work = bworkers.work_folder(out_root)
    say("Workers: {}; logs in {}".format(text, work))
    base = [sys.executable, os.path.abspath(__file__), "batch", os.path.abspath(args.dams),
            os.path.abspath(args.config), "--output", out_root, "--threads={}".format(each)]
    if args.resume:
        base.append("--resume")
    if args.verbose:
        base.append("--verbose")
    for flag, value in (("--lisflood", args.lisflood), ("--anuga-python", args.anuga_python),
                        ("--elev-datum", getattr(args, "elev_datum", None))):
        if value:
            base += [flag, str(value)]
    jobs, files = [], {}
    for i, _row, dam_id, _vals, _folder, _out, _pr in queue:
        out_csv, log = bworkers.job_paths(work, i + 1, safe_name(dam_id))
        try:
            os.remove(out_csv)
        except OSError:
            pass
        files[i] = (out_csv, log)
        jobs.append({"key": i, "name": dam_id, "log": log,
                     "cmd": base + ["--only-row", str(i + 1), "--summary-file", out_csv]})
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    results = bworkers.run_children(jobs, used, log=say, cancelled=lambda: CANCEL["flag"],
                                    timeout_s=60.0 * float(getattr(args, "worker_timeout_min",
                                                                   0) or 0), env=env)
    for i, _row, dam_id, _vals, _folder, out, _pr in queue:
        if i not in results:
            continue
        bworkers.fill_row(out, BATCH_FIELDS, results[i], *files[i])
        if out["Status"] == "failed":
            sys.stderr.write("ndbreach: {}: {}\n".format(dam_id, out["Message"]))


def _is_geojson(path):
    return str(path).lower().endswith((".geojson", ".json"))


def _dwr_sources(cfg, headers=()):
    """3.20.13: where the batch's DWR dam lines come from (core/dwr_lines.py): layers.dam_lines
    (GeoJSON as the other layers; a GeoPackage or another GDAL format through dwr_lines'
    reader, as the offline pack), else the offline pack's DWR_dam_lines (through its manifest).
    A file that cannot be read means no DWR lines, never a failed batch."""
    out = {"on": cfg.get("batch", "use_dwr_lines", True) is not False, "index": None,
           "why": "", "layer": cfg.path_of(cfg.section("layers").get("dam_lines")),
           "field": cfg.get("batch", "structure_id_field") or "", "nid": None}
    if out["field"] and headers and out["field"] not in headers:
        raise CliError("batch.structure_id_field: the table has no column '{}' (it has: "
                       "{})".format(out["field"], ", ".join(headers)))
    out["off_why"] = "off (batch.use_dwr_lines)"
    if out["on"] and dwr_lines.env_off():
        out["on"], out["off_why"] = False, "off ({})".format(dwr_lines.ENV)
    if not out["on"]:
        say("DWR dam lines: not used ({})".format(out["off_why"]))
        return out
    if out["layer"] and not _is_geojson(out["layer"]):
        # the plugin's DAM_LINES takes any OGR layer: a GeoPackage here too
        idx = dwr_lines.line_index(out["layer"], dwr_lines.SOURCE_LAYER)
        if idx is not None and idx.count and not _crs_readable(idx.crs):
            out["why"] = dwr_lines.unknown_crs_text(out["layer"], idx.crs)
            say("DWR dam lines: none ({}); the dam points are used as given".format(out["why"]))
        elif idx is not None and idx.count:
            out["index"] = idx
            say("DWR dam lines: {} lines from layers.dam_lines ({})".format(idx.count,
                                                                            out["layer"]))
        else:
            out["why"] = "no lines read from layers.dam_lines ({}{})".format(
                out["layer"], ": {}".format(idx.error) if idx is not None and idx.error else
                "" if idx is not None else ": not found")
            say("DWR dam lines: none ({}); the dam points are used as given".format(out["why"]))
        out["layer"] = None
    elif out["layer"]:
        say("DWR dam lines: layers.dam_lines ({})".format(out["layer"]))
    else:
        idx, path, label = dwr_lines.open_lines()          # never raises
        if idx is not None and not _crs_readable(idx.crs):
            # 3.20.13 review: said once here, not as 'not read' for every dam
            idx, label = None, dwr_lines.unknown_crs_text(path, idx.crs)
        if idx is not None:
            out["index"] = idx
            say("DWR dam lines: {} lines from {} ({})".format(idx.count, label, path))
        else:
            out["why"] = label
            say("DWR dam lines: none ({}); the dam points are used as given".format(out["why"]))
    cache = {}

    def nid(v):
        if "f" not in cache:
            cache["f"] = dwr_lines.nid_lookup_for(dwr_lines.dams_source())
        return cache["f"](v) if cache["f"] else ""
    out["nid"] = nid

    def record(sid):                           # 3.73.0: the DWR record's x_coord / y_coord
        if "r" not in cache:
            cache["r"] = dwr_lines.record_lookup_for(dwr_lines.dams_source())
        return cache["r"](sid) if cache["r"] else None
    out["record"] = record
    return out


def _crs_readable(text):
    """Can GDAL read this CRS text? (True without GDAL: the dams then say they need it.)"""
    if not text:
        return False
    if not have_gdal():
        return True
    try:
        _gdal, osr = gdal_io._gdal()
        s = osr.SpatialReference()
        return s.SetFromUserInput(str(text)) == 0
    except Exception:                                    # noqa: BLE001
        return False


def _dam_record(folder):
    """The dam folder's dam.json record (None when there is none or it cannot be read)."""
    try:
        return importlib.import_module(PKG + ".core.damjson").load(folder)[0]
    except Exception:                                    # noqa: BLE001
        return None


def _dwr_line_cli(cfg, p, row, dam_id, dwr, layers):
    """3.20.13: the dam's DWR dam line as its dam line (dwr_lines.resolve): p.dam_xy becomes the
    line's centre. As the QGIS batch's _dwr_line (the structure ids from the row and the dam
    folder's dam.json). A layer that cannot be read leaves the point as given, with a note."""
    dam = p.dam
    if not dwr["on"]:
        dwr_lines.not_used(dam, dwr["off_why"])
        return
    if getattr(dam, "crest_line_xy", None):
        dwr_lines.not_used(dam, "a dam line is given")
        return
    if dwr_lines.row_switch(row) is False:
        dwr_lines.not_used(dam, "off (Use_DWR_Line = 0)")
        say("{}: DWR dam line not used (Use_DWR_Line = 0)".format(dam_id))
        return
    ids = dwr_lines.structure_ids(dam_id, row, _dam_record(p.folder), field=dwr["field"],
                                  nid_lookup=dwr["nid"])
    layer = to_work = None
    try:
        if dwr["layer"]:
            feats = layers.in_work(dwr["layer"], p.setup,
                                   cfg.section("layers").get("vector_crs"), True)
            names = set()
            for _k, _parts, props in feats:
                names.update(props or {})
            # by SID_FIELDS priority, never the order of a set (3.20.13 review: a GeoJSON with
            # structure_id and dwr_id matched by one or the other from run to run)
            idf = dwr_lines.id_field_of(names)
            cx, cy = p.dam_xy
            r = dwr_lines.LAYER_RADIUS_M
            lines = [(np.asarray(part, dtype=float), props or {}) for k, parts, props in feats
                     if k == "line" for part in parts
                     if len(part) >= 2 and in_box(np.asarray(part, dtype=float), (cx, cy), r)]
            layer = (lines, idf)
        elif dwr["index"] is not None:
            fr = p.setup.frame
            crs = dwr["index"].crs
            if fr.dem_epsg and str(fr.dem_epsg).upper() == crs.upper() and \
                    (fr.identity or fr.work_srs is None):
                def to_work(pts):                    # the lines are in the DEM's (= model) CRS
                    return [(float(x), float(y)) for x, y in pts]
            elif fr.osr is None or fr.work_srs is None:
                dwr_lines.not_used(dam, "the DWR dam lines ({}) need GDAL to change coordinate "
                                        "systems".format(crs))
                say("{}: DWR dam line not used: no GDAL to convert its coordinates".format(
                    dam_id))
                return
            else:
                src = fr.srs(crs)

                def to_work(pts):
                    return [tuple(q) for q in fr.array(pts, src).tolist()]
    except Exception as e:                               # noqa: BLE001 - never fail the dam
        why = "DWR dam lines not read ({})".format(e)
        dwr_lines.not_used(dam, why)
        say("{}: {}; the dam point is used as given".format(dam_id, why))
        return
    new, info, warn = dwr_lines.resolve(dam, p.dam_xy, ids, dwr["index"], to_work, layer,
                                        dwr["why"], record=dwr.get("record"))
    if info and info.get("used"):
        p.dam_xy = (float(new[0]), float(new[1]))
        say("{}: {}".format(dam_id, info.get("text")))
    else:
        if warn:
            say("{}: {}".format(dam_id, warn))
        if getattr(dam, "_record_point", None):           # 3.73.0: moved to the DWR record x/y
            p.dam_xy = (float(new[0]), float(new[1]))


def _dwr_line_run(cfg, p):
    """3.167.0: the single-dam 'run' reads layers.dam_lines as the batch does (it ignored the
    layer; only 'batch' took it): the dam's line, matched by its structure id (dam.dam_id, a
    DWR-NNNN id or the NID), is the dam line and the point goes to its centre. The same code as
    the batch's (_dwr_sources, _dwr_line_cli). Only when layers.dam_lines names a file: unlike the
    batch, 'run' does not go to the offline pack's DWR dam lines, so a run without the layer is
    unchanged. batch.use_dwr_lines false (or NDBREACH_DWR_LINES off) turns it off here too."""
    if not cfg.section("layers").get("dam_lines"):
        return
    dwr = _dwr_sources(cfg)
    _dwr_line_cli(cfg, p, {}, p.dam.dam_id, dwr, LayerCache())


def _batch_point_to_dem(cfg, cache, crs_text, x, y):
    """A table point in `crs_text` -> the DEM's CRS (needs GDAL)."""
    if not have_gdal():
        raise CliError("batch.crs '{}' needs GDAL's Python bindings, which this Python does "
                       "not have".format(crs_text))
    gdal, osr = gdal_io._gdal()
    path = cfg.get_path("dem", "path")
    ds = gdal.Open(path)
    if ds is None or not ds.GetProjection():
        raise CliError("the DEM has no coordinate system to convert the table's points to")
    fr = Frame(osr_module=osr)
    dem = fr.srs(ds.GetProjection())
    src = fr.srs(crs_text)
    fr.dem_srs = dem
    return fr.to_dem(x, y, src)


# --------------------------------------------------------------------------------------
def build_parser():
    ap = argparse.ArgumentParser(
        prog="ndbreach_cli.py", description="ND Dam Breach Runner without QGIS (see the top of "
        "this file, or `template`, for the configuration).",
        epilog="exit status: 0 done, 1 run/model failed, 2 bad input, 3 batch had failures, "
               "4 (anuga-status) an ANUGA run is waiting, 130 cancelled")
    sub = ap.add_subparsers(dest="command")
    sub.required = True

    def models(p):
        p.add_argument("--lisflood", default="", help="LISFLOOD-FP executable")
        p.add_argument("--anuga-python", default="", help="ANUGA environment's python")
        p.add_argument("--threads", type=int, default=None,
                       help="model threads. 0 (default) = automatic: "
                       "LISFLOOD-FP uses all cores; ANUGA uses "
                       "NDBREACH_ANUGA_THREADS, else Apple Silicon performance cores, else CPUs - 2, at most 4. A count above the "
                       "CPUs is clamped to them for ANUGA")

    def datum(p):                                                 # 3.12.0
        p.add_argument("--elev-datum", choices=("auto", "NAVD88", "NGVD29", "local"), default=None,
                       help="datum of the dam elevations (overrides model.elev_datum). auto "
                       "(default): NGVD29 unless stated, converted to NAVD88 (the DEM) with "
                       "VERTCON at the dam; local: top of dam from the DEM, the rest kept "
                       "relative to it")

    p = sub.add_parser("run", help="run one dam (the same outputs as the QGIS tool)")
    p.add_argument("config")
    p.add_argument("--resume", action="store_true", help="reuse finished LISFLOOD-FP runs "
                   "(and, 3.12.2, wait for / use an ANUGA run that went on after the session "
                   "that started it ended; see anuga-status)")
    p.add_argument("--output", default="", help="output folder (overrides the configuration)")
    p.add_argument("--allow-flagged-structure", action="store_true",
                   help="run a flagged structure anyway (docs/Flagged_structures.md; results "
                        "for information only)")
    datum(p)
    models(p)
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("preflight", help="the solve gate on one dam, before any flood "
                       "(same checks `run` uses)")
    p.add_argument("config")
    p.add_argument("--json", action="store_true",
                   help="write one JSON object to stdout: ok, and each check")
    p.add_argument("--output", default="", help="output folder (overrides the configuration)")
    datum(p)
    models(p)
    p.set_defaults(func=cmd_preflight)
    p = sub.add_parser("hydrograph", help="breach hydrograph only (no DEM needed)")
    p.add_argument("config")
    p.add_argument("-o", "--output-file", default="", help="hydrograph CSV to write")
    p.set_defaults(func=cmd_hydrograph)
    p = sub.add_parser("estimate", help="time a test flood and estimate the run time")
    p.add_argument("config")
    models(p)
    p.set_defaults(func=cmd_estimate)
    p = sub.add_parser("check", help="find LISFLOOD-FP and ANUGA and test them")
    models(p)
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("template", help="print a starting configuration (redirect it to a file)")
    p.add_argument("-o", "--output-file", default="")
    p.set_defaults(func=cmd_template)
    p = sub.add_parser("batch", help="run a table of dams (CSV) with one configuration")
    p.add_argument("dams", metavar="DAMS.csv")
    p.add_argument("config", metavar="CONFIG.json")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--output", default="")
    p.add_argument("--limit", type=int, default=0, help="only the first N dams")
    p.add_argument("--verbose", action="store_true", help="tracebacks for unexpected errors")
    p.add_argument("--workers", type=int, default=1,
                   help="dams run at the same time, each in its own process with an equal "
                   "share of the cores (or --threads each). 1 (default) = one after another")
    p.add_argument("--worker-timeout-min", type=float, default=0.0,
                   help="stop a dam's worker after this many minutes (0 = no limit)")
    p.add_argument("--only-row", type=int, default=0, help=argparse.SUPPRESS)
    p.add_argument("--summary-file", default="", help=argparse.SUPPRESS)
    datum(p)
    models(p)
    p.set_defaults(func=cmd_batch)
    p = sub.add_parser("anuga-status", help="is a detached ANUGA run waiting in a dam "
                       "folder? (exit 4 when one is running or finished without products)")
    p.add_argument("dam_folder", metavar="DAM_FOLDER")
    p.set_defaults(func=cmd_anuga_status)
    p = sub.add_parser("selftest", help="test GDAL, the models and a small run on this computer")
    p.add_argument("rest", nargs=argparse.REMAINDER, help="options of core/selftest.py")
    p.set_defaults(func=cmd_selftest)
    p = sub.add_parser("culvert-precheck", help="before a run: culvert inverts against the fine "
                       "ground (read-only report)", add_help=False)
    p.add_argument("rest", nargs=argparse.REMAINDER, help="options of core/culvert_precheck.py "
                   "(--help lists them)")
    p.set_defaults(func=cmd_culvert_precheck)
    p = sub.add_parser("culvert-prep", help="a corrected COPY of the structures layer from the "
                       "culvert pre-check (big changes flagged for review)", add_help=False)
    p.add_argument("rest", nargs=argparse.REMAINDER, help="options of core/culvert_prep.py "
                   "(--help lists them)")
    p.set_defaults(func=cmd_culvert_prep)
    p = sub.add_parser("hecras-qa", help="read-only HEC-RAS QA of a finished plan HDF "
                       "(size jumps, connected-cell inverts, compute-message warnings, "
                       "steep channel faces, run health)", add_help=False)
    p.add_argument("rest", nargs=argparse.REMAINDER, help="options of core/hecras_qa.py "
                   "(--help lists them)")
    p.set_defaults(func=cmd_hecras_qa)
    p = sub.add_parser("hecras-reexport", help="HEC-RAS rasters again from a finished run's "
                       ".p01.hdf: depth = WSE minus the terrain (default) or the "
                       "cell minimum (no model run)")
    p.add_argument("run_dir", metavar="DAM_FOLDER",
                   help="the dam folder (with _hecras/hecras_stage.json and Depth (Max).tif)")
    p.add_argument("--out", default="", help="folder to write (default: a new "
                   "DAM_FOLDER/_hecras/reexport_<time> folder)")
    p.add_argument("--hdf", default="", help="plan HDF (default: from hecras_stage.json)")
    p.add_argument("--terrain", default="", help="terrain GeoTIFF to measure the depth "
                   "from, used as it is (default: the run's DEM when it is finer than the "
                   "HEC-RAS terrain, else <project>/Terrain/*.tif; "
                   "NDBREACH_HECRAS_DEPTH_TERRAIN=auto|dem|model)")
    p.add_argument("--grid", default="", help="raster whose grid to write on (default: the "
                   "folder's Depth (Max).tif)")
    p.add_argument("--terrain-z", default="", choices=["", "auto", "feet", "us_feet", "meters"],
                   help="HEC-RAS terrain elevation unit; given, that terrain is read, not the run's "
                   "DEM (default: the unit the raster records, else the "
                   "Runner's record of its own terrain, else its CRS's linear unit, with a "
                   "warning)")
    p.add_argument("--t0-hr", type=float, default=None, help="plan hour arrival counts from")
    p.add_argument("--arrival-depth-ft", type=float, default=None, help="arrival depth "
                   "(default 0.1 ft)")
    p.add_argument("--overwrite", action="store_true",
                   help="replace rasters already in --out")
    p.add_argument("--no-fine-raster", action="store_true",
                   help="with --depth-basis fine: skip Depth_fine / WSE_fine (Max).tif (also "
                   "NDBREACH_HECRAS_FINE_RASTER=0); NDBREACH_HECRAS_FINE_AGG=max|mean picks the "
                   "grid cell aggregate of the fine depth (default max)")
    p.add_argument("--depth-basis", default="",
                   choices=["", "terrain", "cell_min", "terrain_mean", "terrain_max", "fine"],
                   help="depth = max WSE minus the actual terrain at the centre of each grid "
                   "cell ('terrain', the default again from 3.10.92: the run's fine DEM) or "
                   "minus the cell's minimum terrain elevation ('cell_min', the 3.10.84 "
                   "default); 'terrain_mean' = minus the mean terrain over each grid cell; "
                   "'terrain_max' = the deepest fine-terrain point per grid cell "
                   "(conservative); 'fine' = WSE interpolated between wet cell centres minus "
                   "the fine terrain (an approximation of RAS Mapper's sloped surface); "
                   "default NDBREACH_HECRAS_DEPTH_BASIS, else terrain. A terrain on "
                   "another vertical datum or unit than the model stops 'terrain' "
                   "(NDBREACH_HECRAS_DATUM_CHECK=warn keeps it)")
    p.set_defaults(func=cmd_hecras_reexport)
    return ap


def _install_sigint():
    """First Ctrl-C asks the model to stop; a second one interrupts at once."""
    CANCEL["flag"] = False
    old = None

    def handler(signum, frame):
        if CANCEL["flag"]:
            raise KeyboardInterrupt
        CANCEL["flag"] = True
        sys.stderr.write("\nCancelling... (press Ctrl-C again to stop at once)\n")
    try:
        old = signal.signal(signal.SIGINT, handler)
    except (ValueError, OSError):        # not the main thread
        return None
    return old


def main(argv=None):
    ap = build_parser()
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "culvert-precheck":
        # its options start with -- (argparse's REMAINDER would not take them), passed as given
        return int(cmd_culvert_precheck(argparse.Namespace(rest=argv[1:])) or 0)
    if argv and argv[0] == "culvert-prep":
        return int(cmd_culvert_prep(argparse.Namespace(rest=argv[1:])) or 0)
    if argv and argv[0] == "hecras-qa":
        return int(cmd_hecras_qa(argparse.Namespace(rest=argv[1:])) or 0)
    args = ap.parse_args(argv)
    old = _install_sigint() if args.command in ("run", "batch", "estimate") else None
    try:
        return int(args.func(args) or 0)
    except CliError as e:
        sys.stderr.write("ndbreach: error: {}\n".format(e))
        return 2
    except brmod.BreachInputError as e:
        sys.stderr.write("ndbreach: error: {}\n".format(e))
        return 2
    except KeyboardInterrupt:
        sys.stderr.write("ndbreach: interrupted\n")
        return 130
    finally:
        if old is not None:
            try:
                signal.signal(signal.SIGINT, old)
            except (ValueError, OSError):
                pass


if __name__ == "__main__":
    sys.exit(main())
