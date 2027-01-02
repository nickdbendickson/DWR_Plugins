"""Runs one dam from breach hydrograph to result rasters.

1. Breach hydrograph (ND 5.1.1): sunny day with piping / overtopping
   parameters or TR-60, or the flood-inflow scenario (PMF inflow routed
   through the reservoir with and without a breach).
2. Initial domain: a steepest-descent trace from the breach inflow point,
   buffered on both sides.
3. LISFLOOD-FP over that domain. Wherever the flood leaves an edge of the
   domain deeper than the tolerance, or, once outflow_extend_pct of the breach
   volume has left, an edge that carries a real share of that outflow even when
   its max depth is not over the tolerance, that edge moves out and the model
   runs again (ND 5.1.1(f): extend downstream until further impacts would not
   change the hazard classification). The log and the report name which rule
   flagged the edge (depth, the outflow percentage, or both). With receptor layers the extension stops
   where no structure, road or rail lies in the flood's path. v3.2.0, optional
   (st.class_stop, stoprule.py): an edge is also accepted where the breach
   flood's depth, or its rise over the no-breach baseline, has died out along
   the flow path near it (ND Dam Hazard's termination point) and no receptor
   lies beyond. The duration is also extended (1.5x, the same domain run) while
   the flood is still spreading at the end - v3.20.9: by AREA, see
   spread_still_moving - at most MAX_CLOCK_EXTENSIONS times per domain run.
4. Flood scenario: the no-breach baseline runs on the final domain, and the
   incremental depth and water-surface rise are worked out.
5. Optionally ANUGA on a mesh around the LISFLOOD-FP flood extent, refined
   near the dam and around culverts. Its results become the final rasters.
6. Rasters in the dam folder, in feet, ft/s and hours, named so the ND
   hazard classification plugin finds them: "Depth (Max).tif",
   "Velocity (Max).tif", "Arrival Time.tif", "WSE (Max).tif".
7. Products: flood polygons, arrival contours, receptor list, an EAP map preview
   (v3.2.0: the EAP map is ND Dam Hazard's map book; st.eap_map) and a
   self-contained HTML report.
8. v3.2.0 (st.dam_record, set by the rundam / batch tools): the values the run
   used and a "modelled" status go into <dam folder>/dam.json (damjson.py);
   another tool's value is never overwritten, a conflict is a report warning.

The GIS parts (reading the DEM, writing GeoTIFFs) come in through the
`terrain` and `writer` objects so this module runs without QGIS."""
import contextlib
import copy
import datetime
import hashlib
import json
import math
import os
import re
import time

import numpy as np

from . import model_terrain                 # 3.17.7
from . import run_health                    # 3.46.0
from . import breach as brmod
from . import conditioning as cond
from . import flood as floodmod
from . import impacts as impmod
from . import structures as structmod
from . import storm_grid as stormmod         # 3.147.0
from . import boann_breaklines as blmod      # 3.153.0
from . import terrain
from . import crest_snap                         # 3.192.0
from . import grid_default as griddef
from .grid import Grid
from . import crestburn
from . import lisflood as lfmod
from . import sgc as sgcmod
from . import pothole_fill as potmod             # 3.35.0
from . import anuga_model as anmod
from . import stoprule
from . import vdatum_run as vdrun
from . import dam_point_check as dpc             # 3.20.11
from . import dwr_lines                          # 3.20.13
from . import domain_sizing as dsz                  # 3.167.0
from ..damsuite import midcrest as mcmod
from .units import FT, MILE, ACFT, CFS, ARRIVAL_DEPTH_FT

def _metadata_version():
    """The plugin version from metadata.txt (the single source of truth)."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "metadata.txt")
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip().lower().startswith("version="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return "unknown"


VERSION = _metadata_version()

TIER_LISFLOOD = "lisflood"
TIER_BOTH = "lisflood+anuga"
# HEC-RAS 2D (design #68): LISFLOOD-FP as for TIER_LISFLOOD, then the HEC-RAS 2D stage
# (core/hecras_engine.run_stage) replaces the final rasters. Appended so 0 and 1 keep their meaning.
TIER_HECRAS = "lisflood+hecras"
TIERS = (TIER_LISFLOOD, TIER_BOTH, TIER_HECRAS)

SCENARIO_SUNNY = "sunny"
SCENARIO_FLOOD = "flood"
# 3.19.0: the flood (PMF) inflow routed through the spillways, the outlets and over the crest
# with NO breach; that outflow is the flood modelled downstream
SCENARIO_FLOOD_NO_BREACH = "flood_no_breach"
FLOOD_SCENARIOS = (SCENARIO_FLOOD, SCENARIO_FLOOD_NO_BREACH)


def no_breach_tier_problem(scenario, tier):
    """'' or why this scenario cannot run with these models: the HEC-RAS 2D stage models the
    breach, so the no-breach flood has nothing to build there. For the callers that start the
    HEC-RAS stage (the tools, the CLI, the wizard); run_dam itself never looks at that tier."""
    if scenario == SCENARIO_FLOOD_NO_BREACH and tier == TIER_HECRAS:
        return ("The flood scenario with no breach is not built as a HEC-RAS 2D model (that "
                "stage models the breach). Choose LISFLOOD-FP only or LISFLOOD-FP then ANUGA.")
    return ""


SCENARIOS = (SCENARIO_SUNNY, SCENARIO_FLOOD, SCENARIO_FLOOD_NO_BREACH)
SCENARIO_TEXT = {SCENARIO_SUNNY: "sunny day",
                 SCENARIO_FLOOD: "flood inflow (PMF) with and without the breach",
                 SCENARIO_FLOOD_NO_BREACH: "flood inflow (PMF) through the spillways and over "
                                           "the crest, NO breach"}

MODEL_FOLDER = "_breach_model"
FINAL_NAMES = {"depth": "Depth (Max).tif", "velocity": "Velocity (Max).tif",
               "arrival": "Arrival Time.tif", "wse": "WSE (Max).tif"}
# Boann only, and only when RunSettings.write_peak_dv is on. Not in FINAL_NAMES: that dict
# also builds the baseline names, the QA names and the self-test's required rasters.
PEAK_DV_NAME = "D x V (Max).tif"
BASELINE_NAMES = {k: "Baseline " + v for k, v in FINAL_NAMES.items()}
# written by the ND 5.2 classification tool from the final rasters; removed when they change
STALE_ON_RERUN = ("Hazard Classification (ND 5.2).md", "Hazard Classification (ND 5.2).json",
                  "Hazard Classification Findings.csv", "Hazard Classification Findings.geojson",
                  "ND Fig 5.1 Houses.svg", "ND Fig 5.2 Mobile Homes.svg")
INCREMENT_NAMES = {"depth": "Incremental Depth (Max).tif", "wse": "Incremental WSE Rise (Max).tif"}
QA_NAMES = {"depth": "hmax_ft.tif", "velocity": "vmax_fps.tif", "arrival": "arr_hr.tif",
            "wse": "wsemax_ft.tif"}
WET_M = 0.003          # a cell counts as flooded above 0.01 ft
OUTFLOW_WARN_PCT = 5.0     # H08: warn when at least this share of the breach volume leaves the model
MAX_SIM_S = 336 * 3600.0   # longest simulation the automatic duration will ask for
# Grok audit 3.1 (3.16.8, signed off by PierreD 2026-11-07; the ND Runner's 3.26.5 rule): the
# domain grows on the H08 outflow too - once RunSettings.outflow_extend_pct (default
# OUTFLOW_WARN_PCT) of the breach volume has left, an edge carrying at least
# OUTFLOW_EDGE_SHARE of the leaving water (terrain.edge_flux_shares) moves out, even under
# the edge tolerance
OUTFLOW_EDGE_SHARE = 0.10
STATE_FILE = "state.json"
# 3.15.0 (ND Runner 3.27.7 / 3.28.0): a coarse model cell over a wide, shallow flood over-spreads
# on flat terrain, because averaging fine terrain onto a big cell lowers road embankments and
# fills ditches, so water that finer grids keep in the channels and road ditches sheets across
# the floodplain instead. (Calibrated on DWR-2801: 20 m floods ~1.7x the area of an 8 ft
# reference, shrinking to ~1.2x at 5 m, with the median depth rising as the cell gets finer.)
GRID_SPREAD_WARN_CELL_M = 10.0     # only when the model cell is coarser than this
GRID_SPREAD_WARN_MIN_AC = 1000.0   # skip small floods (a finer grid changes little there)
GRID_SPREAD_WARN_MEDIAN_FT = 1.0   # the wide-shallow signature: median wet depth at or below this
# With RunSettings.grid_refine on (the default) the run is repeated on the same domain at
# GRID_REFINE_CELL_M, which becomes the record, and at GRID_CHECK_CELL_M as a convergence check
# (DWR-2801: 10 m is the record cell PierreD chose, 5 m the check; ACER TM 11 lives GROW as the
# grid refines, so the coarse run understates them).
GRID_REFINE_CELL_M = 10.0
# 3.136.0 (PierreD 2026-12-07, Boann settings review): the Runner's starting model cell is 4 m
# (was 10 m). Boann ACC on 4 m cells is the everyday run; on DWR-2801 the CSI against DSS-WISE
# rose 0.36 -> 0.43 -> 0.57 from 20 -> 10 -> 5 m, and Soukup (DWR-2653) FV1 4 m matched the 2 m
# reference. A saved setting or a typed cell is kept as given.
DEFAULT_CELL_M = 4.0
# 3.15.0 / 3.197.0: crest burn is on in the GUI tool, the Processing default, RunSettings and
# the CLI template. One constant so those four cannot drift. A study that turns it off does so
# explicitly (CREST_BURN / model.crest_burn / the window check box).
CREST_BURN_DEFAULT = True
# 3.136.0: the "Final run (EAP)" preset: Boann shock-capturing FV1 on FINAL_RUN_CELL_M cells (a
# finer cell the engineer set is kept). FV1 is the engine every outside check of Boann measured
# (Soukup B24, Malpasset, Toce, EA suite) and gives the velocities the depth x velocity hazard uses.
FINAL_RUN_CELL_M = 4.0
GRID_CHECK_CELL_M = 0.0           # check run OFF by default (PierreD, 2026-11-06): on DWR-2801
GRID_CHECK_SUGGESTED_M = 5.0      # a 5 m check of a 10.5 M-cell domain took ~14 h; set 5 to opt in
GRID_CHECK_MAX_CELLS = 40e6        # skip the check run when its grid would be larger than this
GRID_CHECK_DIFF_PCT = 25.0         # warn when the check's flooded area differs by more than this


def grid_spread_flagged(cell_m, flooded_acres, median_depth_ft):
    """True when the run shows the coarse-grid over-spread signature (see GRID_SPREAD_WARN_*):
    the model cell is coarser than 10 m AND the flood is wide (>= 1,000 ac) AND shallow in the
    median (<= 1.0 ft). Pure predicate so it can be unit-tested without a LISFLOOD run."""
    return (cell_m > GRID_SPREAD_WARN_CELL_M
            and flooded_acres >= GRID_SPREAD_WARN_MIN_AC
            and median_depth_ft <= GRID_SPREAD_WARN_MEDIAN_FT)


def _carve_default():
    from . import reservoir_carve
    return reservoir_carve.env_mode()


def _bed_default():
    from . import reservoir_bed
    return reservoir_bed.env_method()


class RunSettings:
    # 3.39.0 / 3.88.0: the Courant number and ACC theta a user sets (the run tool's CFL / THETA,
    # the CLI's model.cfl / model.theta); None = each engine's own. Class attributes on purpose:
    # they reach the checkpoint key (as_dict) only for a run that sets them, exactly as before
    # 3.88.0, so every earlier checkpoint still resumes.
    user_cfl = None
    user_theta = None
    # 3.189.0: "single" or "double" for a Boann engine (the run tool's BOANN_PRECISION, the CLI's
    # model.boann_precision); None = DAMSAFETY_MF_PRECISION, else each solver's own
    boann_precision = None

    def __init__(self, **kw):
        self.tier = TIER_LISFLOOD
        self.breach_method = brmod.METHOD_PIPING
        self.overrides = brmod.BreachOverrides()
        self.user_hydrograph = None
        # the library default stays 10 m; the run tool, the window, the wizard and the command
        # line start at DEFAULT_CELL_M (3.136.0)
        self.cell_size_m = 10.0
        self.planning_cell_m = 30.0
        self.manning_n = 0.05            # uniform fallback where there is no n raster / NLCD class (shared default, Core defaults.json); prefer a land-cover raster
        self.manning_scale = 1.0         # multiplies the Manning raster too (sensitivity)
        # 3.148.0 (HEC TD-39): n x near_dam_n_factor within near_dam_n_full_ft of the dam, back
        # to 1 by near_dam_n_end_ft (sediment, debris, turbulence just below a breach). 1 = off
        self.near_dam_n_factor = 1.0
        self.near_dam_n_full_ft = 1000.0
        self.near_dam_n_end_ft = 5280.0
        self.arrival_depth_ft = ARRIVAL_DEPTH_FT    # 0.1 ft since 3.10.53 (was 1 ft)
        self.edge_tolerance_ft = 1.0
        # Grok audit 3.1 (3.16.8): once this % of the breach volume has left the model, the
        # edges it leaves through also move out, however shallow (0 = off, the depth rule
        # alone as before)
        self.outflow_extend_pct = OUTFLOW_WARN_PCT
        self.initial_length_mi = 5.0
        self.half_width_mi = 1.0
        self.expand_step_mi = 3.0
        self.max_extent_mi = 20.0      # = algorithms.DEFAULT_MAX_EXTENT_MI (was 60 before 2026-10)
        # 3.167.0: the first domain from the breach volume (core/domain_sizing.py). False = the two
        # numbers above, as before. The command line sets these when the config leaves the key
        # out (or null); a number the user gave is never replaced.
        self.initial_length_auto = False
        self.half_width_auto = False
        self.first_domain_depth_ft = dsz.DEPTH_FT
        # 3.167.0: a flagged edge moves out in proportion to the share of the breach volume that
        # left through it (expand_step_mi is the least, expand_max_step_factor x it the most),
        # and growth stops AT max_extent_mi instead of past it. False = the fixed step.
        self.proportional_growth = True
        self.expand_max_step_factor = dsz.MAX_STEP_FACTOR
        self.qa_maps = "inflow+depth"  # QA PNGs: off | inflow | inflow+depth (core/qa_maps.py)
        self.qa_basemap = "auto"       # 3.11.0: under the QA maps: auto | imagery | hillshade
        self.qa_basemap_labels = True  # 3.11.0: Esri street / town labels over the QA maps
        self.max_iterations = 6
        self.sim_time_hr = None          # None = automatic
        self.sim_max_hr = None           # None = the built-in cap; a number is the longest clock
        self.front_speed_mps = 0.5       # for the automatic duration
        self.lisflood_exe = ""
        self.anuga_python = ""
        self.threads = 0
        self.allow_unpatched = False     # run a LISFLOOD-FP without the arrival-depth patch
        self.anuga_fine_area_m2 = 100.0
        self.anuga_coarse_area_m2 = 1000.0
        self.anuga_near_field_mi = 1.0
        self.anuga_buffer_m = 500.0
        self.anuga_algorithm = "DE0"
        # hidden: "default" (ANUGA's own mesh, unchanged), "gmsh" (core/gmsh_mesher.py; needs
        # gmsh in the ANUGA environment; a rejected gmsh mesh stops the run) or
        # "gmsh_or_default" (a rejected gmsh mesh falls back to the default, with a WARNING
        # and a line in run_report). NDBREACH_ANUGA_MESHER (or ANUGA_MESHER) sets it.
        self.anuga_mesher = (os.environ.get("NDBREACH_ANUGA_MESHER")
                             or os.environ.get("ANUGA_MESHER") or "default")
        # optional dict of gmsh sizes (gmsh_mesher.build_mesh, e.g. min_area_tol,
        # culvert_area_m2; 3.10.69 far-field sizing: grade_dist_m, line_min_area_m2,
        # max_area_m2, refine_footprint ('wet' or rings), refine_footprint_pad_m) and
        # embankment options (anuga_model.EMBANKMENT_DEFAULTS)
        self.anuga_gmsh = None
        # 3.10.31: the ANUGA bed. "fine" = the DEM source at its own cell size (read in blocks)
        # sampled at the triangle vertices, so road and dam crowns on mesh lines survive;
        # "model_grid" = the model-cell DEM at the centroids (before 3.10.31). LISFLOOD-FP
        # always uses the model grid. NDBREACH_ANUGA_ELEVATION (or ANUGA_ELEVATION) sets it;
        # NDBREACH_ANUGA_ELEVATION_CELL_M fixes the fine cell size (0 = the source's own).
        self.anuga_elevation = (os.environ.get("NDBREACH_ANUGA_ELEVATION")
                                or os.environ.get("ANUGA_ELEVATION") or "fine")
        self.anuga_elevation_cell_m = 0.0
        try:
            self.anuga_elevation_cell_m = float(os.environ.get("NDBREACH_ANUGA_ELEVATION_CELL_M")
                                                or 0.0)
        except ValueError:
            pass
        # 3.10.38: ANUGA checkpoints. anuga_checkpoint_min None = automatic: every 30
        # wall-clock minutes for a long run (>= 12 h simulated or >= 50,000 triangles
        # expected; anuga_model.resolve_checkpoints), none otherwise; 0 = off; > 0 = always,
        # that often (or every anuga_checkpoint_steps yield steps of 300 s). The newest
        # anuga_checkpoint_keep are kept. anuga_partial_min writes anuga/anuga_partial.npz (the
        # envelope so far) that often (None = 10 min when checkpoints are on) and after each
        # checkpoint. anuga_resume continues the same ANUGA job from its newest checkpoint
        # (also when the run resumes, st.resume, with checkpoints on). Env:
        # NDBREACH_ANUGA_CHECKPOINT_MIN (0 = off), _CHECKPOINT_STEPS, _CHECKPOINT_KEEP,
        # _PARTIAL_MIN, _RESUME (or ANUGA_CHECKPOINT_MIN...). The hydraulics are the same.
        self.anuga_checkpoint_min = _env_number("ANUGA_CHECKPOINT_MIN", None)
        self.anuga_checkpoint_steps = int(_env_number("ANUGA_CHECKPOINT_STEPS", 0))
        self.anuga_checkpoint_keep = int(_env_number("ANUGA_CHECKPOINT_KEEP", 2))
        self.anuga_keep_fine_maxima = False
        self.anuga_keep_fine_support = False
        self.anuga_partial_min = _env_number("ANUGA_PARTIAL_MIN", None)
        self.anuga_resume = _env_flag("ANUGA_RESUME")
        # 3.10.70: the ANUGA worker's read-only time-step diagnostic: 0 = off, N = a row of
        # anuga/timestep_diag.csv (internal dt, the limiting triangle, a structure near it)
        # every N yield steps; NDBREACH_ANUGA_DT_DIAG=0|1 / _DT_DIAG_EVERY=N win (read below)
        self.anuga_dt_diag = 0
        _tol = os.environ.get("NDBREACH_ANUGA_GMSH_MIN_AREA_TOL")
        if _tol:
            try:
                self.anuga_gmsh = {"min_area_tol": float(_tol)}
            except ValueError:
                pass
        self.keep_model_files = True
        # scenario
        self.scenario = SCENARIO_SUNNY
        self.flood = None                # flood.FloodInputs for the flood scenario
        self.baseline = True             # flood scenario: also run without the breach
        self.incr_thresholds_ft = (1.0, 2.0, 3.0)
        # things in the flow path
        self.receptors = None            # impacts.Receptors
        self.impact_look_ahead_mi = 5.0
        self.structures = []             # structures.Structure
        self.road_lines = []             # road polylines in the work CRS (culvert guesses)
        # 3.15.0: crest-burn terrain prep (crestburn.py): each model cell a road or rail line
        # crosses is raised to the highest 1 m elevation inside it, so the embankment crest the
        # cell average loses stays in the model. On by default; the lines are road_lines +
        # rail_lines (or crest_burn_lines when given); the 1 m source is crest_burn_dem, else
        # the run's own DEM when it is 2 m or finer, else the suite data folder's DEM (USGS 3DEP
        # 1 m for the road cells it does not cover), else USGS 3DEP 1 m downloaded into the
        # suite's terrain cache (crest_burn_download).
        self.crest_burn = CREST_BURN_DEFAULT
        self.crest_burn_dem = ""
        self.crest_burn_lines = []
        self.crest_burn_data_folder = ""
        self.crest_burn_download = True
        self.crest_burn_http = None      # http_get for the 3DEP download (None = urllib)
        # 3.15.0: when the finished run shows the grid-spread signature (grid_spread_flagged),
        # run again on the same domain at grid_refine_cell_m and keep THAT as the record, then
        # a grid_check_cell_m run on the same domain as a convergence check (0 = no check)
        self.grid_refine = True
        self.grid_refine_cell_m = GRID_REFINE_CELL_M
        self.grid_check_cell_m = GRID_CHECK_CELL_M
        # 3.112.0: when the finished run's ACC fast-flow check is flagged (lisflood.fast_flow_check)
        # and the engine is Boann ACC or sub-grid local inertial, run the dam again with Boann FV1
        # on steep_fv1_cell_m cells (the run's own cell when that is coarser) and keep THAT as the
        # record (_steep_fv1_rerun). Off by default; NDBREACH_STEEP_FV1=on turns it on for every
        # run. seed_plan is where that FV1 run starts: the first run's domain and clock, which it
        # may still grow. None of the three is in as_dict at these values.
        self.steep_fv1 = _env_off("STEEP_FV1") is False
        self.steep_fv1_cell_m = lfmod.STEEP_FV1_CELL_M
        # 3.136.0: set by apply_final_run (the "Final run (EAP)" preset); not in as_dict when off
        self.final_run = False
        # 3.147.0: a storm on the model grid (core/storm_grid.py): a CSV of hour, mm/h (or a
        # .rain file), with Boann's losses ({} = all of it runs off). Boann engines only; off
        # (empty) by default, so nothing is written and no result moves.
        self.storm_rain = ""
        self.storm_losses = {}
        self.seed_plan = None
        self.rail_lines = []             # rail polylines in the work CRS (gmsh embankment lines)
        self.culvert_candidates = []     # listed in culvert_candidates.csv
        # culvert matching: inventory records (culvert_guess.inventory_record dicts, work CRS)
        # size a guess within culvert_match_m; matched guesses are cut into the DEM only
        # when culvert_burn_matched is set (screening values chosen by the engineer)
        self.culvert_inventory = []
        self.culvert_match_m = 75.0
        # 3.138.0: SARP / USGS crossing points (in culvert_inventory, kind "crossing") snap to
        # the flow path and to these CHANNEL_LINES lines (work CRS)
        self.culvert_channel_lines = []
        # 3.138.0: what the SARP / USGS crossing points may do (tag a road-crossing guess, add a
        # crossing of their own; USGS points on trails / private roads separately), whether the
        # crossings they add are modelled as culverts, and whether guessed / matched culverts may
        # be cut into the DEM (off: only as Boann culvert links or ANUGA culverts)
        self.culvert_xing_tag = True
        self.culvert_xing_add = True
        self.culvert_xing_minor_tag = True
        self.culvert_xing_minor_add = False
        self.culvert_xing_model = True
        self.culvert_cut = True
        # 3.191.0: inventory-sized (NBI / NDDOT) culverts are cut by default; guessed
        # 1.2 x 0.9 m boxes are listed only (Nick 2026-12-27: real inventory, not guesses)
        self.culvert_burn_matched = True
        # 3.193.0: inventory culverts inside the domain on a road / rail line are crossings
        # even off the traced flow path (culvert_guess.inventory_crossings); False = only those
        # near the trace, as before
        self.culvert_inventory_all = True
        # 3.204.0: optional user-supplied culverts (inventory-like dicts from USER_CULVERTS /
        # layers.user_culverts). Empty by default: a run that does not name a layer is unchanged.
        # Merged with culvert_inventory (user wins within culvert_match_m) in the setup log.
        self.user_culverts = []
        # 3.14.0: unmatched guesses cut into the DEM as guessed / unverified culverts
        # (culvert_guess.guess_structures); False = listed only. Off by default since 3.191.0.
        self.culvert_burn_guesses = False
        # 3.191.0: raise the dam crest cells to the top of dam in the model grid. Off by
        # default (Nick 2026-12-27 crestfix: zero crest cells raised when crest burn is off).
        self.raise_crest = False
        # 3.133.0: Boann's ACC engine models culverts as culvert links (HDS-5 inlet / outlet
        # control, Boann 10.6.0) instead of open cuts; NDBREACH_BOANN_CULVERT_LINKS=0 cuts them
        # as before. Bridges and notches are cut either way; other engines are unaffected.
        self.boann_culvert_links = structmod.boann_links_setting(True)
        # 3.153.0: opt-in culvert links for Boann FV1 / FV1 on the quadtree too
        self.boann_culvert_links_fv = structmod.boann_links_fv_setting()
        # 3.153.0: road / rail / levee breaklines for Boann ([(name, (n, 2) xy)] in the model CRS;
        # core/boann_breaklines.py): each line's crest from breakline_dem (a finer terrain, e.g.
        # 1 m lidar; None = the terrain source) across breakline_width_m; empty = none, as before
        self.boann_breaklines = []
        self.breakline_dem = None
        self.breakline_dem_z = "auto"
        self.breakline_width_m = None
        self.invert_tol_m = 3.0 * 0.3048  # 3.5: inventory inverts within this of the LiDAR bed are used
        self.edits = None                # conditioning.Edits (channels, ponds, notches)
        self.refine_lines = []           # polylines used as ANUGA mesh edges
        # outputs and run control
        self.products = True
        self.arrival_contours_hr = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0)
        self.resume = False
        self.gauges = []                 # [{"name", "xy"}]: discharge past these points
        self.gauge_massint_s = 60.0
        self.fixed_plan = None           # dict from a previous run: reuse inflow point and domain
        self.write_final = True          # write the rasters into the dam folder
        self.ambient_cfs = 0.0           # steady stream flow when the event starts (added at the inflow)
        self.spinup_hr = 2.0             # ambient flow runs this long before the breach hydrograph
        self.input_files = {}            # {label: path} of the inputs, recorded in the run manifest
        self.breach_xy = None            # point on the crest where the breach starts (default: dam_xy)
        self.inflow_width_m = None       # width the inflow is spread over (default: the breach width)
        self.inflow_max_from_dam_m = None  # v3.12.10: farthest inflow pick from the dam line
                                           # (default terrain.INFLOW_MAX_FROM_DAM_M, 150 m)
        self.inflow_toe_band_m = None    # v3.12.10: (min, max) m downstream of the dam line the
                                         # inflow (lowest ground) is looked for; None (default):
                                         # 5 m to H x (downstream slope + 1) (v3.13.0, PierreD;
                                         # terrain.toe_band_for_dam)
        self.inflow_toe_ds_slope_h = None  # v3.13.0: downstream slope (H:1V) for that outer limit;
                                         # None: the dam's DS_SLOPE / F_DS, else 3:1 (4H)
        self.inflow_toe_min_outer_m = None  # ... the outer limit at least this (default 15 m)
        self.inflow_toe_cell_m = None    # ... on the DEM read at this cell (default 1 m, or the
                                         # DEM's own cell when coarser)
        self.user_hydrograph_obj = None  # breach.Hydrograph used as given (nested runs)
        self.user_baseline_obj = None    # its no-breach counterpart, for the incremental rasters
        self.snapshot_frames = 0         # >0: depth snapshots for an animation (about this many frames)
        self.animation = False           # render GIF / MP4 / frame files from the snapshots
        self.keep_arrays = False         # keep the result arrays on the RunResult
        # v3.2.0: stop extending the domain when the class stops changing (stoprule.py);
        # off by default. The values are ND Dam Hazard's termination-point defaults:
        # screening values chosen by the engineer, not requirements.
        self.class_stop = False
        self.class_stop_threshold_ft = stoprule.DEFAULT_THRESHOLD_FT
        self.class_stop_confirm = stoprule.DEFAULT_CONFIRM
        self.class_stop_station_mi = stoprule.DEFAULT_STATION_MI
        self.class_stop_search_ft = stoprule.DEFAULT_SEARCH_FT
        # v3.2.0: this tool's EAP map is a preview; ND Dam Hazard's map book is the EAP map.
        # "auto" = draw the preview only when ND Dam Hazard is not installed, "mapbook" =
        # never, "svg" = always (products.EAP_CHOICES)
        self.eap_map = "auto"
        # v3.2.0: write <dam folder>/dam.json after the run (the rundam / batch tools set it):
        # None, or {"point": {"lon", "lat", "x", "y", "crs"}, "read": [log lines],
        # "top_source": "parameter" | "record", "nid_id": text}
        self.dam_record = None
        # v3.4.0: LISFLOOD-FP floodplain solver keyword ("acceleration" everywhere by default;
        # "fv1" is what the near-dam refine uses for its fine run)
        self.lisflood_solver = lfmod.SOLVER_ACC
        # 3.16.0: the main run's solver is a choice - ACC (default), FV2 or MWDG2. The
        # NDBREACH_LISFLOOD_SOLVER environment variable sets the default for every run; the
        # tools' Solver parameter and the CLI's model.lisflood_solver win over it. FV2 / MWDG2
        # run with LISFLOOD-FP's slope limiter (limitslopes) unless lisflood_limit_slopes is off.
        try:
            self.lisflood_solver = lfmod.solver_from_env(lfmod.SOLVER_ACC)
        except lfmod.ModelError as e:
            self.lisflood_solver = lfmod.SOLVER_ACC   # run_dam refuses (lisflood_solver_error)
            self.lisflood_solver_error = str(e)
        self.lisflood_limit_slopes = True
        # 3.26.0: LISFLOOD-FP sub-grid river channels (core/sgc.py; off by default). On, every
        # LISFLOOD-FP pass of the main run gets channels built from its own DEM: cells draining
        # sgc_min_area_km2 or more, bankfull width / depth from drainage area (W = a A^b,
        # D = c A^f, sgc_curve, the ND USGS curve by default
        # since 3.53.0, Bieger et al. 2015 before), Manning n sgc_channel_n.
        # sgc_upstream_sqmi = the drainage area at the dam (sq mi; 0 = not known), added at the
        # breach inflow so the channel below the dam is sized for its watershed. sgc_start:
        # "auto" (channels on hydro-flattened water start full, the rest empty), "empty", "full".
        # ACC only; needs the patched LISFLOOD-FP (scripts/patch_lisflood.py edit 4).
        self.lisflood_sgc = os.environ.get("NDBREACH_LISFLOOD_SGC", "0").strip().lower() in (
            "1", "true", "yes", "on")
        self.sgc_min_area_km2 = sgcmod.DEFAULT_MIN_AREA_KM2
        self.sgc_upstream_sqmi = 0.0
        self.sgc_channel_n = sgcmod.DEFAULT_CHANNEL_N
        self.sgc_start = "auto"
        self.sgc_curve = list(sgcmod.DEFAULT_CURVE)
        # 3.49.0: Boann sub-grid FV (gpu-subfv) coarsening factor r (1-8). None = the engine's
        # own default (4). The QGIS run tool sets it from SUBGRID_R, the CLI from model.subgrid_r.
        self.user_subgrid_r = None
        # 3.79.0: Boann sub-grid local inertial (gpu-subli) only: the paper's upwind flux weighting
        # (off by default). The CLI sets it from model.subgrid_upwind. Boann 9.0.0: the NIT engine
        # behind gpu-subli has no weighting and ignores the deck word.
        self.user_subgrid_upwind = False
        # 3.35.0: closed depressions (potholes) of the model DEM start this share (0-1) full,
        # each to the one flat level that holds that share of its volume (core/pothole_fill.py,
        # 4-connected like the engines' faces). 0 = dry, the default (no change); 1 = full to the
        # spill level. The water is initial water like a pond: it is taken off the depths that
        # are reported and classified.
        self.pothole_start_fill = 0.0
        # Peak depth x velocity (m2/s at one moment) as "D x V (Max).tif", ft2/s. Off: it does
        # not change the flood, and a run that does not ask for it writes no raster. Boann
        # writes the grid; other engines leave it missing.
        self.write_peak_dv = False
        # The dam and a full reservoir are built into the DEM and a notch is lowered into the
        # bed while the run goes, instead of injecting the breach hydrograph. Off (default):
        # today's order, and the key below leaves it out so an older checkpoint still resumes.
        self.breach_in_terrain = False
        # 3.15.1: a LISFLOOD-FP ACC run whose volume error is over lfmod.STABILITY_RETRY_PCT is run
        # again with lfmod.STABLE_THETA / STABLE_CFL, and every later run of the dam uses them
        # (on by default; NDBREACH_STABILITY_RETRY=0 turns it off). A run that balances is
        # never changed.
        self.lisflood_stability_retry = os.environ.get(
            "NDBREACH_STABILITY_RETRY", "1").strip() not in ("0", "false", "no", "off")
        # Audit P2 (2026-11-07): wall-clock limits. max_wall_s is the longest one LISFLOOD-FP
        # run may take (0 = automatic: lfmod.WALL_ESTIMATE_FACTOR x the run-time estimate when
        # lisflood_rate - this computer's calibrate() speed - is known, else 24 h); on expiry the
        # child is killed and the run stops with ModelError. max_total_wall_s is the budget of
        # all the LISFLOOD-FP passes of the domain-growth loop together (0 = automatic:
        # max_iterations x the per-run limit): when the next pass would start past it, the
        # loop stops with a plain message instead of growing the domain again. Neither changes a
        # run that finishes, so both stay out of the run key.
        self.max_wall_s = _env_number("LISFLOOD_MAX_WALL_S", 0.0) or 0.0
        self.max_total_wall_s = _env_number("LISFLOOD_MAX_TOTAL_WALL_S", 0.0) or 0.0
        self.lisflood_rate = None
        # v3.4.0: near-dam refine (refine.py): when a receptor lies within refine_dist_mi of
        # the breach and the final rasters come from the ACC run, re-run that stretch on a
        # fine FV1 grid (refine_cell_m; 0 = half the main cell) and merge it in. Off by
        # default; the distance and cell are the engineer's screening values.
        self.refine_near = False
        self.refine_dist_mi = 1.0
        self.refine_cell_m = 0.0
        # v3.10.20: carve the reservoir bottom into the DEM from the storage curve where the
        # LiDAR shows a water surface (core/reservoir_carve.py): "off" (default) | "auto" |
        # "on"; NDBREACH_RESERVOIR_CARVE overrides the default
        self.reservoir_carve = _carve_default()
        # 3.113.0: the bed the carve builds (core/reservoir_bed.py): "bowl" (default, the
        # 3.10.20 shoreline-distance bowl) | "valley" (thalweg to the dam invert + conditioned
        # spline; turns an "off" carve on). NDBREACH_RESERVOIR_BED overrides the default.
        # reservoir_water: the LiDAR class-9 water (Finder's water_count raster or polygons)
        # for the shoreline; empty = NDBREACH_RESERVOIR_WATER, else the DEM's flat water sheet
        self.reservoir_bed = _bed_default()
        self.reservoir_water = None
        # v3.10.22: HEC-RAS 2D computation points: "grid" (default) | "gmsh" (optional; falls
        # back to the grid without gmsh; core/hecras_seeds.py)
        self.hecras_mesh_seeds = "grid"
        # v3.10.22 (crest dam line): the HEC-RAS dam line: "crest" (default; traced along the
        # embankment crest from the DEM) | "straight" (the old line across the flow;
        # core/hecras_crest.py)
        self.hecras_dam_axis = "crest"
        # v3.10.84: what the HEC-RAS mapped depth is measured from: None (default) =
        # NDBREACH_HECRAS_DEPTH_BASIS, else "terrain" (v3.10.92, the default again: the max WSE
        # minus the run's fine DEM at the centre of each grid cell); "cell_min" = minus the
        # cell's minimum terrain elevation (the 3.10.84 default). Wet area and arrival use the
        # same depth (core/hecras.depth_basis). v3.10.92 review of #204: also "terrain_mean"
        # (minus the mean terrain over each grid cell), "terrain_max" (the deepest fine-terrain
        # point per grid cell; conservative) and "fine" (WSE interpolated between wet cell
        # centres minus the fine terrain, an approximation of RAS Mapper; core/hecras_fine.py)
        self.hecras_depth_basis = None
        # v3.10.27 (#91): water-body mask for the run report only (core/report_metrics.py): a
        # vector file path (several separated by ;;), a list of polygons in the work CRS, or
        # "off". None = NDBREACH_WATERBODY_MASK, else the dam folder's / the suite's waterbody
        # layer when there is one. Never changes the model.
        self.water_mask = None
        # 3.12.0: the source datum of the dam elevations (core/vdatum_run.py): "auto" (dam.json
        # / the inventory's stated datum, NGVD29 when none is stated), "NAVD88" or "NGVD29";
        # elev_datum_stated is that stated text; vertical_datum is the conversion record once
        # applied (set once per run: never converted twice)
        self.elev_datum = "auto"
        self.elev_datum_stated = None
        self.vertical_datum = None
        # 3.12.5: the dam (crest) line a batch run picked from CREST_LINE for the mid-crest dam
        # point (damsuite.midcrest) when the dam has no crest_line_xy. Not in as_dict
        self.midcrest_line = None
        # 3.20.11: the dam point checked on the DEM before it is used (core/dam_point_check.py):
        # "move" (the default since 3.20.13: a clear misplacement uses the embankment found
        # as the dam line, every gate must pass, else a warning; a point on the embankment but
        # off its centre moves along to the centre), "warn" (never moves; a REVIEW warning says
        # where the embankment is and whether "move" would use it) or "off" (as 3.20.10).
        # NDBREACH_DAM_POINT_CHECK wins over this (_dam_point_mode). Never in the run key.
        self.dam_point_check = dpc.DEFAULT_MODE
        # 3.169.0 (ND00199, 2026-12-13): where the breach goes on a dam line. "midcrest" (the
        # line's length midpoint, the highest ground across it), "toe" (the crest opposite the
        # breach inflow at the downstream toe: the maximum section) or "highest" (the highest
        # crest on the line). A breach position (breach_xy) wins over all of them.
        # 3.192.0 (Nick, Absaraka 2026-12-27): the default is "main", the mid-crest of the main
        # embankment - the maximum section's crest, as "toe" finds it - because the length
        # midpoint of a DWR line that runs on along a wing dike lands on the dike (ND00199: 76 m
        # up the 4-8 ft north dike). Without a dam line "main" is "midcrest". "midcrest" is left
        # out of the report's settings and the run key, so a run that asks for it keys as before.
        self.breach_site = "main"
        # 3.192.0: the dam line (DWR / DAM_LINES) moved onto the crest ridge within this many
        # metres of it before it is used (core/crest_snap.py); 0 = the line as drawn
        self.dam_line_ridge_snap_m = crest_snap.SEARCH_M
        # the other inventory dams near this one [(id, (x, y)[, height ft])] and the other dams' crest lines
        # (work CRS), so the check never moves a dam onto its neighbour. Not in as_dict
        self.dam_point_others = None
        self.dam_point_lines = None
        for k, v in kw.items():
            if not hasattr(self, k):
                raise TypeError("unknown setting {}".format(k))
            setattr(self, k, v)
        # 3.10.69: gmsh far-field sizing from NDBREACH_ANUGA_GMSH_GRADE_DIST_M,
        # _LINE_MIN_AREA_M2, _MAX_AREA_M2, _REFINE_FOOTPRINT and _REFINE_PAD_M (they win over
        # the same anuga_gmsh keys; none set = anuga_gmsh unchanged). Read here so they are
        # part of the settings (run key, run_report). Bad values stop the gmsh mesh with a
        # clear error (anuga_model.check_gmsh_options); the default mesher ignores them.
        self.anuga_gmsh = anmod.gmsh_env_options(self.anuga_gmsh)
        self.anuga_dt_diag = anmod.dt_diag_setting(self.anuga_dt_diag)

    def as_dict(self):
        d = {}
        for k, v in self.__dict__.items():
            if k == "overrides":
                d[k] = v.__dict__
            elif k == "flood":
                d[k] = None if v is None else {
                    "trigger": v.trigger, "trigger_value": v.trigger_value,
                    "normal_pool_ft": v.normal_pool_ft, "crest_length_ft": v.crest_length_ft,
                    "spillway": v.spillway is not None, "inflow_peak_cfs": round(
                        float(v.inflow_q_cms.max()) / CFS, 0),
                    "baseline_csv": v.baseline_csv,
                    "outlets": [(c.name, c.invert_m, c.width_m, c.height_m, c.cd,
                                 c.schedule) for c in (v.outlets or [])],
                    "spillway_schedule": v.spillway_schedule}
                if v is not None and getattr(v, "aux_spillway", None) is not None:
                    d[k]["aux_spillway"] = v.aux_text       # 3.19.0 (only when one is given)
                # H12: the embankment-crest weir coefficient, recorded only when it is not the
                # default (flood.CREST_C_US), so a default run's key and run_report are unchanged
                if v is not None and abs(float(getattr(v, "crest_c_us", floodmod.CREST_C_US))
                                         - floodmod.CREST_C_US) > 1e-9:
                    d[k]["crest_c_us"] = round(float(v.crest_c_us), 3)
            elif k == "receptors":
                d[k] = None if v is None else len(v)
            elif k == "structures":
                d[k] = [s.to_dict() for s in v]
            elif k == "road_lines":
                d[k] = [[(round(float(p[0]), 1), round(float(p[1]), 1))
                         for p in np.asarray(ln)] for ln in (v or [])]
            elif k == "culvert_candidates":
                continue
            elif k == "rail_lines":
                if v:
                    d[k] = len(v)
            elif k in ("culvert_inventory", "crest_burn_lines", "culvert_channel_lines"):
                d[k] = len(v or [])
            elif k == "user_culverts":
                if not v:
                    continue             # 3.204.0: off - the report and checkpoint stay as before
                from .culvert_guess import user_settings_key
                d[k] = user_settings_key(v)
            elif k == "crest_burn_http":
                d[k] = v is not None
            elif k == "edits":
                d[k] = None if v is None else {"channels": len(v.channels), "ponds": len(v.ponds),
                                              "notches": len(v.notches),
                                              "tailwater": [round(float(x.wse_m), 3) for x in v.stages],
                                              "buildings": len(getattr(v, "buildings", [])),
                                              "embankments": len(getattr(v, "embankments", []))}
            elif k in ("refine_lines", "fixed_plan"):
                d[k] = len(v) if k == "refine_lines" else (v is not None)
            elif k == "dam_record":
                d[k] = v is not None
            elif k in ("vertical_datum", "elev_datum_stated", "midcrest_line",
                       "dam_point_others", "dam_point_lines"):
                continue                 # 3.12.0: run_report["vertical_datum"] records them
            elif k == "dam_point_check" and v in (dpc.DEFAULT_MODE, None, ""):
                continue                 # 3.20.11 default: the report stays as before
            elif k == "breach_site" and v in ("midcrest", None, ""):
                continue                 # 3.169.0 default: the report and the run key stay as before
            elif k == "elev_datum" and v in ("auto", None, ""):
                continue                 # 3.12.0: the default - the report stays as before
            elif k in ("anuga_mesher", "anuga_gmsh") and v in ("default", None):
                continue                 # default mesh: the report stays as before
            elif (k == "anuga_elevation" and v == "fine") or (k == "anuga_elevation_cell_m"
                                                              and not v):
                continue                 # 3.10.31 defaults: run_report["anuga_elevation_source"]
            elif k in ANUGA_CHECKPOINT_DEFAULTS and v == ANUGA_CHECKPOINT_DEFAULTS[k]:
                continue                 # checkpoint defaults: run_report["anuga_checkpoint"]
            elif k == "anuga_dt_diag" and not v:
                continue                 # v3.10.70: off - the report stays as before
            elif k == "reservoir_carve" and v in ("off", None, ""):
                continue                 # v3.10.20: off - the report stays as before
            elif (k == "reservoir_bed" and v in ("bowl", None, "")) or \
                    (k == "reservoir_water" and not v):
                continue                 # 3.113.0: the defaults - the report stays as before
            elif k == "write_peak_dv" and not v:
                continue                 # off: the report stays as before (the raster is optional)
            elif k == "boann_culvert_links" and v:
                continue                 # 3.133.0 default: engine_key / boann_culvert_links say it
            elif k == "boann_culvert_links_fv" and not v:
                continue                 # 3.153.0: off (the default) - as before
            elif k == "boann_breaklines":
                if not v:
                    continue             # 3.153.0: none - the report and key stay as before
                d[k] = {"lines": len(v), "xy_sum": round(float(sum(
                    float(np.sum(np.asarray(xy, float))) for _n, xy in v)), 0)}
            elif k in ("breakline_dem", "breakline_width_m") and not v:
                continue                 # 3.153.0: not set
            elif k == "breakline_dem_z" and v in ("auto", None, ""):
                continue                 # 3.153.0: the default
            elif k == "breach_in_terrain" and not v:
                continue                 # off: the report stays as before (the flood is unchanged)
            elif k == "hecras_mesh_seeds" and v in ("grid", None, ""):
                continue                 # v3.10.22: the default - the report stays as before
            elif k == "hecras_dam_axis" and v in ("crest", None, ""):
                continue                 # the default - the report stays as before
            elif k == "hecras_depth_basis" and v in (None, ""):
                continue                 # v3.10.84: not set - hecras_stage.json records it
            elif k == "water_mask":
                if v in (None, ""):
                    continue             # v3.10.27: not set - the report stays as before
                d[k] = v if isinstance(v, str) else "polygons ({})".format(len(v))
            elif k in _WALL_KEYS and not v:
                continue                 # audit P2: automatic - the report stays as before
            elif k == "boann_precision" and v in ("auto", None, ""):
                continue                 # 3.189.0: each solver's own - the report stays as before
            elif k == "steep_fv1" and not v:
                continue                 # 3.112.0: off - the report stays as before
            elif k == "final_run" and not v:
                continue                 # 3.136.0: off - the report stays as before
            elif k in ("storm_rain", "storm_losses") and not v:
                continue                 # 3.147.0: no storm - the report stays as before
            elif k == "steep_fv1_cell_m" and (not getattr(self, "steep_fv1", False)
                                              or v == lfmod.STEEP_FV1_CELL_M):
                continue                 # 3.112.0: off or the default cell - as before
            elif k == "seed_plan":
                if v is None:
                    continue             # 3.112.0: not a steep-site FV1 run - as before
                d[k] = {"bounds": [float(x) for x in v["bounds"]],
                        "sim_time": float(v["sim_time"])}
            else:
                d[k] = v
        return d


# audit P2: the wall-clock limits and the measured speed never change a run that finishes
_WALL_KEYS = ("max_wall_s", "max_total_wall_s", "lisflood_rate")


_CLASS_STOP_KEYS = ("class_stop", "class_stop_threshold_ft", "class_stop_confirm",
                    "class_stop_station_mi", "class_stop_search_ft")


_SOLVER_CHECKED = {}


def _check_solver(st, model_dir, log=None):
    """3.16.0: the main run's solver must be one that writes the maximum velocity and honours
    the arrival-depth patch (inittm_depth): ACC, FV2 or MWDG2 (PierreD, 2026-11-06). A bad name in
    NDBREACH_LISFLOOD_SOLVER, a solver other than ACC on the built-in engine, or a LISFLOOD-FP
    build that does not give FV2 / MWDG2 a velocity and a patched arrival time stops the run
    here - it never falls back to another solver. FV2 / MWDG2 are CUDA-only in LISFLOOD-FP 8.3
    (3.165.0): a build without CUDA would run the legacy solver instead, so it is refused before
    anything is run. FV2 / MWDG2 are tried once per executable on
    the 20-minute synthetic channel (lfmod.check_lisflood) before the first real run."""
    err = getattr(st, "lisflood_solver_error", "")
    if err:
        raise brmod.BreachInputError(err)
    solver = getattr(st, "lisflood_solver", lfmod.SOLVER_ACC)
    if solver == lfmod.SOLVER_FV1 and getattr(st, "near_dam_fv1", False):
        return              # the near-dam refine's own fine run (refine.fine_settings): it
        # keeps the ACC velocities and arrival times, so FV1's missing ones are not needed
    if solver not in lfmod.MAIN_SOLVERS:
        raise brmod.BreachInputError(
            "LISFLOOD-FP solver '{}' cannot be used for the main run - choose ACC, FV2 or "
            "MWDG2".format(solver))
    if getattr(st, "lisflood_sgc", False):
        # 3.26.0: sub-grid channels: LISFLOOD-FP's SGC model is local inertial (ACC only) and
        # the built-in engine has none
        if solver != lfmod.SOLVER_ACC:
            raise brmod.BreachInputError(
                "Sub-grid channels run with the ACC solver only (LISFLOOD-FP's SGC model is local "
                "inertial); choose ACC or turn sub-grid channels off.")
        if str(getattr(st, "sgc_start", "auto")) not in sgcmod.START_MODES:
            raise brmod.BreachInputError("Sub-grid channel start must be auto, empty or full.")
        if lfmod.is_inprocess(st.lisflood_exe):
            # The built-in engine and Boann's in-process engines have no channel model (3.128.0:
            # Boann's sub-grid-channel engine, gpu-sgc, is retired), so sub-grid channels with
            # them is a configuration error, not a binary to test.
            raise brmod.BreachInputError(
                "Sub-grid channels need LISFLOOD-FP; {} has no channel model (Boann's sub-grid "
                "channels engine was retired in Runner 3.131.0). Choose LISFLOOD-FP, or turn "
                "sub-grid channels off and use Boann sub-grid local inertial.".format(
                    lfmod.engine_name(st.lisflood_exe)))
        else:
            key = (os.path.abspath(str(st.lisflood_exe or "")), "sgc")
            chk = _SOLVER_CHECKED.get(key)
            if chk is None:
                if log:
                    log("Checking that this LISFLOOD-FP runs sub-grid channels with the "
                        "arrival-depth patch...")
                chk = lfmod.check_lisflood(st.lisflood_exe,
                                           os.path.join(model_dir, "solver_check_sgc"),
                                           lfmod.SOLVER_ACC, sgc=True)
                if chk.get("ok") and chk.get("patched"):
                    _SOLVER_CHECKED[key] = chk
            if not (chk.get("ok") and chk.get("patched")):
                raise brmod.BreachInputError(
                    "LISFLOOD-FP sub-grid channels cannot be used: {}".format(
                        chk.get("message", "") if not chk.get("ok") else lfmod.SGC_PATCH_MISSING_MSG))
    if solver == lfmod.SOLVER_ACC:
        return
    name = lfmod.SOLVER_SHORT.get(solver, solver)
    if lfmod.is_inprocess(st.lisflood_exe):
        raise brmod.BreachInputError(
            "{} runs only ACC; {} needs LISFLOOD-FP. Choose ACC or set the LISFLOOD-FP "
            "executable.".format(lfmod.engine_name(st.lisflood_exe).capitalize(), name))
    why = lfmod.cuda_only_solver_problem(st.lisflood_exe, solver)
    if why:
        raise brmod.BreachInputError(why)
    key = (os.path.abspath(str(st.lisflood_exe or "")), solver)
    chk = _SOLVER_CHECKED.get(key)
    if chk is None:
        if log:
            log("Checking that this LISFLOOD-FP runs {} with velocity and the arrival-depth "
                "patch...".format(name))
        chk = lfmod.check_lisflood(st.lisflood_exe,
                                   os.path.join(model_dir, "solver_check_" + solver), solver)
        if chk.get("ok") and chk.get("patched") and chk.get("velocity"):
            _SOLVER_CHECKED[key] = chk
    if not (chk.get("ok") and chk.get("patched") and chk.get("velocity")):
        why = ("it did not run: " + chk.get("message", "")) if not chk.get("ok") else \
            "it wrote no maximum velocity" if not chk.get("velocity") else \
            "the arrival-depth patch (inittm_depth) is not active in this build"
        raise brmod.BreachInputError(
            "LISFLOOD-FP {} cannot be used: {}. Choose ACC, or use a LISFLOOD-FP build with the "
            "arrival-depth patch (scripts/build_lisflood_macos.sh).".format(name, why))


_DOMAIN_KEY_DEFAULTS = {"initial_length_auto": False, "half_width_auto": False,
                        "first_domain_depth_ft": dsz.DEPTH_FT, "proportional_growth": True,
                        "expand_max_step_factor": dsz.MAX_STEP_FACTOR}


def key_settings(st):
    """st.as_dict() for checkpoint / run keys: without "resume", the EAP-map choice and the
    dam.json switch (they do not change the flood), and without the v3.2.0 class-stop
    settings while that rule is off - so a checkpoint of 3.1.x still resumes."""
    d = {k: v for k, v in st.as_dict().items() if k not in ("resume", "eap_map", "dam_record",
                                                            *ANUGA_CHECKPOINT_DEFAULTS,
                                                            "hecras_mesh_seeds",
                                                            "hecras_dam_axis",
                                                            "hecras_depth_basis",
                                                            "water_mask",
                                                            "anuga_dt_diag")}
    d.pop("near_dam_fv1", None)
    # 3.20.11: the dam point check reaches the key only through the dam point it gives
    # (dam_xy) and the dam's top (dam_to_dict), as DAM_LINES does
    for k in ("dam_point_check", "dam_point_others", "dam_point_lines"):
        d.pop(k, None)
    if not getattr(st, "class_stop", False):
        for k in _CLASS_STOP_KEYS:
            d.pop(k, None)
    # v3.4.0 keys are left out while they are at their defaults, so a 3.3.x checkpoint resumes
    if not getattr(st, "refine_near", False):
        for k in _REFINE_KEYS:
            d.pop(k, None)
    d.pop("lisflood_solver_error", None)
    # 3.169.0: the first-domain and growth settings are in the key only when they are off their
    # defaults, so a checkpoint written before them still resumes
    for k, default in _DOMAIN_KEY_DEFAULTS.items():
        if k in d and d[k] == default:
            d.pop(k)
    # 3.148.0: the breach weir coefficient and the VTG cohesive switch are in the key only when
    # set (an earlier checkpoint still resumes)
    ov = d.get("overrides")
    if isinstance(ov, dict):
        ov = dict(ov)
        if ov.get("weir_c") in (None, ""):
            ov.pop("weir_c", None)
        if not ov.get("vtg_cohesive"):
            ov.pop("vtg_cohesive", None)
        d["overrides"] = ov
    # 3.148.0: the near-dam roughness is in the key only when it is on
    if float(getattr(st, "near_dam_n_factor", 1.0) or 1.0) == 1.0:
        for k in ("near_dam_n_factor", "near_dam_n_full_ft", "near_dam_n_end_ft"):
            d.pop(k, None)
    # 3.26.0: the sub-grid channel settings change the flood only while channels are on
    if not getattr(st, "lisflood_sgc", False):
        for k in ("lisflood_sgc", "sgc_min_area_km2", "sgc_upstream_sqmi", "sgc_channel_n",
                  "sgc_start", "sgc_curve"):
            d.pop(k, None)
    # 3.49.0: the sub-grid FV coarsening factor is in the key only when it is set (a different r is
    # a different flood); left at the engine's default it stays out, so earlier checkpoints resume
    if getattr(st, "user_subgrid_r", None) is None:
        d.pop("user_subgrid_r", None)
    # 3.189.0: the precision of a Boann run is in engine_key (with the environment's word), and
    # means nothing to any other engine
    d.pop("boann_precision", None)
    # 3.79.0: likewise the sub-grid local-inertial flux weighting, off unless asked for
    if not getattr(st, "user_subgrid_upwind", False):
        d.pop("user_subgrid_upwind", None)
    # 3.35.0: dry potholes (the default) stay out of the key, so earlier checkpoints resume
    if not getattr(st, "pothole_start_fill", 0.0):
        d.pop("pothole_start_fill", None)
    # the peak depth x velocity raster does not change the flood, on or off
    d.pop("write_peak_dv", None)
    # a notch in the bed changes the flood, so it stays in the key when it is on
    if not getattr(st, "breach_in_terrain", False):
        d.pop("breach_in_terrain", None)
    if getattr(st, "lisflood_solver", lfmod.SOLVER_ACC) == lfmod.SOLVER_ACC:
        d.pop("lisflood_solver", None)
    # 3.16.0: only FV2 / MWDG2 read the slope limiter; on (the default) it stays out of the key
    if getattr(st, "lisflood_limit_slopes", True) or \
            getattr(st, "lisflood_solver", lfmod.SOLVER_ACC) not in lfmod.LIMIT_SLOPES_SOLVERS:
        d.pop("lisflood_limit_slopes", None)
    # 3.15.1: the stability re-run never changes a run that balances, so it stays out of the key
    # while on (a 3.15.0 checkpoint resumes)
    if getattr(st, "lisflood_stability_retry", True):
        d.pop("lisflood_stability_retry", None)
    # 3.15.0: the burn changes the terrain only when it is on; the download switch, the http
    # function and the data folder only say where the same 1 m ground comes from. The grid
    # refine settings never change one run (the refined runs carry their own cell size).
    for k in ("crest_burn_http", "crest_burn_download", "crest_burn_data_folder",
              "grid_refine", "grid_refine_cell_m", "grid_check_cell_m", *_WALL_KEYS):
        d.pop(k, None)
    # 3.112.0: likewise the steep-site switch never changes one run (the FV1 run carries its own
    # engine, cell and seed_plan, and seed_plan stays in ITS key)
    for k in ("steep_fv1", "steep_fv1_cell_m"):
        d.pop(k, None)
    # 3.136.0: the preset only picks the engine and the cell, which are keys of their own
    d.pop("final_run", None)
    if not getattr(st, "crest_burn", False):
        for k in ("crest_burn", "crest_burn_dem", "crest_burn_lines"):
            d.pop(k, None)
    # the inventory's bridges (_bridge_points) change the burn and the breaklines; a flood made
    # before they did may have them closed, so a dam that has some starts over
    if (getattr(st, "crest_burn", False) and (st.crest_burn_lines or st.road_lines or
                                              st.rail_lines)) or st.boann_breaklines:
        brs = crestburn.bridge_points(_inventory_bridges(st))
        if brs:
            d["inventory_bridges"] = [[round(v, 1) for v in b] for b in brs]
    ed = d.get("edits")
    if isinstance(ed, dict) and not ed.get("buildings"):
        d["edits"] = {k: v for k, v in ed.items() if k != "buildings"}
    ed = d.get("edits")
    if isinstance(ed, dict) and not ed.get("embankments"):
        d["edits"] = {k: v for k, v in ed.items() if k != "embankments"}
    return d


def engine_key(st):
    """3.114.0: what the flood engine itself brings to a run that key_settings cannot see, for the
    checkpoint key: {"flood_cfl"} the Courant number an ACC-family run uses (the user's, else the
    engine's default, lisflood.acc_default_cfl - 0.6 since Runner 3.105.0 / Boann 8.0.0, 0.7
    before), and {"boann_version", "boann_backend"} for every Boann engine: its version and the
    device it would run on here (lisflood.boann_plan), with "boann_precision" when single or double
    was asked for. A checkpoint written before 3.114.0
    has neither, so after a change of the default (or of Boann) it no longer matches: RESUME
    starts the dam over instead of reusing results made at the old default. {} for the built-in
    engine and LISFLOOD-FP's FV2 / MWDG2 solvers, whose earlier checkpoints still resume."""
    exe = getattr(st, "lisflood_exe", None)
    solver = getattr(st, "lisflood_solver", lfmod.SOLVER_ACC)
    k = {}
    if lfmod.is_acc_family(exe, solver):
        uc = getattr(st, "user_cfl", None)
        k["flood_cfl"] = float(uc) if uc is not None else lfmod.acc_default_cfl(exe)
    if lfmod.is_gpu_any(exe):
        k["boann_version"] = lfmod.boann_version()
        # the device too: a dam begun on the CPU (ACC: float64) does not go on on a GPU (float32)
        prec = getattr(st, "boann_precision", None)
        k["boann_backend"] = lfmod.boann_plan(exe, prec)[0]
        prec = lfmod.boann_precision_word(prec, exe)
        if prec != "auto":
            k["boann_precision"] = prec
    if boann_links_on(st):
        k["culvert_links"] = True        # 3.133.0: culverts are links, not cuts
    # 3.179.0: an ANUGA engine forced in the environment (NDBREACH_ANUGA_ENGINE: CPU ANUGA or
    # LiBan's GPU), so a run, or a finished worker, of the other engine is not adopted. The
    # ANUGA Python itself (LiBan or not) is already in the key (anuga_python); 'auto' and unset
    # add nothing, so earlier checkpoints still resume.
    eng = (os.environ.get("NDBREACH_ANUGA_ENGINE") or "").strip().lower()
    if eng and eng != "auto":
        k["anuga_engine"] = eng
    return k


def boann_links_on(st):
    """3.133.0: whether this run's flood engine models its culverts as Boann culvert links: the
    Boann ACC engine (3.145.0: or ACC on a quadtree), boann_culvert_links on, and at least one
    culvert among the structures."""
    return (bool(getattr(st, "boann_culvert_links", True))
            and lfmod.takes_culvert_links(getattr(st, "lisflood_exe", None),
                                          fv=getattr(st, "boann_culvert_links_fv", False))
            and getattr(st, "lisflood_solver", lfmod.SOLVER_ACC) == lfmod.SOLVER_ACC
            and any(s.kind == structmod.KIND_CULVERT for s in (getattr(st, "structures", None)
                                                                or [])))


def run_key_parts(dam, dam_xy, st, hydro_summary, inflow_xy):
    """The parts _hash turns into a dam's checkpoint key: the dam, its point, key_settings, the
    hydrograph, the inflow point and (3.114.0, only when it says something) engine_key."""
    parts = [brmod.dam_to_dict(dam) if dam is not None else None, dam_xy, key_settings(st),
             hydro_summary, inflow_xy]
    ek = engine_key(st)
    if ek:
        parts.append(ek)
    return parts


def _saved_checkpoint_key(model_dir):
    """The key in the dam's checkpoint (STATE_FILE), or None when there is none or it cannot be
    read; never raises."""
    try:
        with open(os.path.join(model_dir, STATE_FILE), encoding="utf-8") as f:
            v = json.load(f).get("key")
        return v if isinstance(v, str) else None
    except (OSError, ValueError, AttributeError):
        return None


_REFINE_KEYS = ("refine_near", "refine_dist_mi", "refine_cell_m")
# 3.10.38: ANUGA checkpoint settings and their defaults (automatic). They do not change the flood:
# left out of the run key and, at these values, of the settings in run_report.
ANUGA_CHECKPOINT_DEFAULTS = {"anuga_checkpoint_min": None, "anuga_checkpoint_steps": 0,
                             "anuga_checkpoint_keep": 2, "anuga_partial_min": None,
                             "anuga_resume": False}


def _env_number(name, default):
    """NDBREACH_<name> (or <name>) as a float; default when unset or not a number."""
    v = os.environ.get("NDBREACH_" + name) or os.environ.get(name)
    if v is not None and v.strip().lower() in ("off", "no", "false"):
        return 0.0
    try:
        return float(v) if v not in (None, "") else default
    except ValueError:
        return default


def _env_flag(name):
    v = os.environ.get("NDBREACH_" + name) or os.environ.get(name) or ""
    return v.strip().lower() in ("1", "true", "yes", "on")


def apply_final_run(st):
    """3.136.0: turn RunSettings st into the "Final run (EAP)" preset: Boann FV1 (gpu-fv) on
    FINAL_RUN_CELL_M cells, or the run's own cell when that is finer. The steep-site FV1 re-run is
    off (the run already is FV1). The run report records final_run = True. Returns st."""
    try:
        cell = float(st.cell_size_m or FINAL_RUN_CELL_M)
    except (TypeError, ValueError):
        cell = FINAL_RUN_CELL_M
    st.lisflood_exe = lfmod.GPU_FV_EXE
    st.cell_size_m = min(cell, FINAL_RUN_CELL_M)
    st.planning_cell_m = max(30.0, st.cell_size_m)
    st.steep_fv1 = False
    st.final_run = True
    return st


def _env_off(name):
    """3.20.11 (critique 13): NDBREACH_<name> (or <name>) as a switch that can also say off:
    True for off / 0 / no / false, False for on / 1 / yes / true, None when unset (or another
    word). _env_flag cannot tell "off" from "unset"."""
    v = (os.environ.get("NDBREACH_" + name) or os.environ.get(name) or "").strip().lower()
    if v in ("off", "0", "no", "false"):
        return True
    if v in ("on", "1", "yes", "true"):
        return False
    return None


def _dam_point_mode(st):
    """(mode, source) of the dam point check: NDBREACH_DAM_POINT_CHECK (off / 0 / no / false,
    warn, move / on / 1 / yes / true) wins over the run setting (a headless kill switch)."""
    off = _env_off("DAM_POINT_CHECK")
    if off is True:
        return "off", "environment"
    env = dpc.env_mode()
    if env is not None:
        return env, "environment"
    try:
        return dpc.normalize_mode(getattr(st, "dam_point_check", dpc.DEFAULT_MODE)), "setting"
    except ValueError:
        return dpc.DEFAULT_MODE, "setting (not understood: {!r})".format(
            getattr(st, "dam_point_check", None))


class RunResult:
    def __init__(self):
        self.dam_id = ""
        self.folder = ""
        self.final = {}           # kind -> path
        self.baseline = {}        # kind -> path (flood scenario)
        self.increment = {}       # kind -> path (flood scenario)
        self.qa = {}              # model -> {kind: path}
        self.report_md = ""
        self.report_json = ""
        self.report_html = ""
        self.hydrograph_csv = ""
        self.summary = {}
        self.warnings = []
        self.plan = None
        self.grid = None          # Grid of the final arrays
        self.final_si = None      # {kind: array} metres, m/s, hours, metres
        self.base_si = None
        self.gauges = {}          # name -> (t_s, q_cms)
        self.gauges_base = {}     # the same for the no-breach baseline run
        self.vectors = {}
        self.receptor_csv = ""
        self.eap_map = ""
        self.flood = None         # flood.FloodResult
        self.dam_point_check = None   # 3.20.11: the run_report "dam_point_check" block
        self.modelled_dam_xy = None   # 3.20.11: the mid-crest point when the check moved it
        self.t_ref_hr = 0.0       # breach initiation within the record (flood scenario)
        self.cascade_offset_h = 0.0
        self.animation = None     # animation.AnimationResult when frames were rendered
        self.manifest = ""        # path of run_manifest.json


class _Skip(Exception):
    """The dam does not fail in this flood: nothing to model."""


def _auto_sim_time(duration_s, bounds, st):
    if st.sim_time_hr:
        return st.sim_time_hr * 3600.0
    w, h = terrain.bounds_size(bounds)
    t = duration_s + math.hypot(w, h) / st.front_speed_mps
    return float(min(MAX_SIM_S, max(2 * 3600.0, t)))


def _to_us(kind, a):
    """Model results are SI; the rasters are ft, ft/s and hours."""
    if kind in ("depth", "velocity", "wse"):
        return a / FT
    return a


def _final_arrays(env, arrival_m, t_ref_hr=0.0, init=None, blank_start_arrival=False):
    """Result arrays (SI) with the wet/dry rules applied. `init` is the initial
    water depth of ponds (m): the depth shown is the water the flood adds above
    it. Arrival times count from breach initiation (t_ref_hr).
    blank_start_arrival: cells that already hold the arrival depth at the start
    (the reservoir, when a notch is lowered into the bed) get no arrival time.
    Off unless that option is on, so a pond run is unchanged."""
    d = env.depth.data
    if init is not None:
        d = np.where(np.isfinite(d), np.clip(d - np.nan_to_num(init.data), 0.0, None), d)
    wet = np.isfinite(d) & (d > WET_M)
    arr = env.arrival_hr.data - t_ref_hr
    arr = np.where(np.isfinite(arr), np.clip(arr, 0.0, None), np.nan)
    if blank_start_arrival and init is not None:
        started = np.nan_to_num(init.data) >= arrival_m - lfmod.ARRIVAL_TOL_M
        arr = np.where(started, np.nan, arr)
    out = {
        "depth": np.where(wet, d, np.nan),
        "velocity": np.where(wet, env.velocity.data, np.nan),
        "arrival": np.where(wet & (d >= arrival_m - lfmod.ARRIVAL_TOL_M), arr, np.nan),
        "wse": np.where(wet, env.wse.data, np.nan),
    }
    return out


def write_peak_dv_raster(dem, env, st, out_folder, writer, wet, refined, log=None):
    """Write PEAK_DV_NAME (ft2/s) or remove a stale copy. Off unless st.write_peak_dv.
    `wet` is the same mask _final_arrays uses (depth above the initial water, over WET_M).
    A near-dam refine keeps only depth, velocity, WSE and arrival, so the raster is not
    written then. Returns the path, or None. Never changes the flood."""
    path = os.path.join(out_folder, PEAK_DV_NAME)
    dv = getattr(env, "dv", None)
    on = bool(getattr(st, "write_peak_dv", False)) and not refined and dv is not None
    if not on:
        try:
            os.remove(path)
        except OSError:
            pass
        if getattr(st, "write_peak_dv", False) and dv is None and not refined and log:
            log("Peak depth x velocity was asked for, but this run has no .maxDV (this engine "
                "does not write it, or the run resumed from before that file existed). No {} "
                "was written.".format(PEAK_DV_NAME))
        return None
    data = np.where(wet, np.asarray(dv.data, dtype=float), np.nan) / (FT * FT)
    writer(dem.like(data, np.nan), path)
    return path


def compare(a_env, b_env, thr_m):
    """Agreement between two flood extents on the same grid."""
    da, db = a_env.depth.data, b_env.depth.data
    wa = np.isfinite(da) & (da >= thr_m)
    wb = np.isfinite(db) & (db >= thr_m)
    both = wa & wb
    union = wa | wb
    cell = a_env.depth.dx ** 2 / 4046.8564224
    out = {"lisflood_acres": round(float(wa.sum()) * cell, 1),
           "anuga_acres": round(float(wb.sum()) * cell, 1),
           "both_acres": round(float(both.sum()) * cell, 1),
           "fit_index_F": round(float(both.sum()) / max(1, union.sum()), 3)}
    if both.any():
        diff = (db - da)[both] / FT
        out.update({"depth_diff_mean_ft": round(float(diff.mean()), 2),
                    "depth_diff_abs_p90_ft": round(float(np.percentile(np.abs(diff), 90)), 2)})
        va, vb = a_env.velocity.data[both], b_env.velocity.data[both]
        out["velocity_diff_mean_fps"] = round(float(np.nanmean(vb - va)) / FT, 2)
    return out


# a gauge section shorter than this gets a warning (a flood plain can be wider)
GAUGE_SHORT_SECTION_M = 1000.0


def _direction_at(path, xy, span=200.0):
    """Unit vector of the flow path around the vertex nearest `xy`."""
    p = np.asarray(path)
    i = int(np.argmin(np.hypot(p[:, 0] - xy[0], p[:, 1] - xy[1])))
    step = max(1, int(round(span / max(1.0, np.hypot(*(p[1] - p[0])) if len(p) > 1 else 1.0))))
    a, b = p[max(0, i - step)], p[min(len(p) - 1, i + step)]
    d = b - a
    n = float(np.hypot(*d)) or 1.0
    return (d[0] / n, d[1] / n), i


def _hash(*parts):
    h = hashlib.sha1(usedforsecurity=False)
    for p in parts:
        h.update(json.dumps(p, sort_keys=True, default=str).encode())
    return h.hexdigest()[:16]


def _span(progress, lo, hi):
    def f(p, m=""):
        progress(lo + (hi - lo) * max(0.0, min(100.0, p)) / 100.0, m)
    return f


class _State:
    """Checkpoint after each LISFLOOD-FP run so an interrupted dam can resume."""

    def __init__(self, model_dir, key, enabled):
        self.path = os.path.join(model_dir, STATE_FILE)
        self.key = key
        self.enabled = enabled
        self.data = {"key": key}
        if enabled and os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    old = json.load(f)
                if old.get("key") == key:
                    self.data = old
                    self.resumed = True
                    return
            except (OSError, ValueError):
                pass
        self.resumed = False

    def save(self, **kw):
        self.data.update(kw)
        self.data["key"] = self.key
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, default=_json_default)

    def get(self, k, default=None):
        return self.data.get(k, default) if self.resumed else default


# 3.20.6: the first ANUGA pass's result, kept while the second (wider) pass runs, so a resumed
# run goes on with the second pass instead of computing the first again
ANUGA_PASS1_RESULT = "anuga_result_pass1.npz"


def anuga_passes(run_pass, state, workdir, ast, flooded, edge_tolerance_ft, log):
    """ANUGA on the mesh around the LISFLOOD-FP flood, and once more on a mesh twice as wide
    when that flood reaches the mesh edge deeper than edge_tolerance_ft.

    run_pass(k, flooded, reuse) -> (envelope, outer, fine) runs pass k (0, 1) in `workdir`.
    Returns (envelope, outer, fine, runs, warnings) of the last pass.

    3.20.6: both passes share `workdir`, so once the second pass had started a resumed run
    (st.resume, an ANUGA run stopped part way and continued later) found no checkpoint of the
    first pass and computed it again from the start before the second pass went on from its
    checkpoint (found by the Lake Delhi 2010 validation, run in six-hour legs: every leg spent
    its time on the first pass again). The first pass's result is now kept as
    ANUGA_PASS1_RESULT and recorded in the run's state; a resumed run uses it and goes straight
    on with the second pass."""
    runs, warns = [], []
    done = bool(state.resumed and state.get("anuga_done"))
    keep = os.path.join(workdir, ANUGA_PASS1_RESULT)
    pass1 = None if done else state.get("anuga_pass1")
    if pass1 and not os.path.isfile(keep):
        pass1 = None
    env = outer = fine = None
    for k in range(2):
        reuse = done and k == 0
        if k == 0 and pass1:
            import shutil
            shutil.copyfile(keep, os.path.join(workdir, "anuga_result.npz"))
            reuse = True
            log("ANUGA: the first pass (t = 0 to the end, on the mesh around the LISFLOOD-FP "
                "flood) finished in an earlier session; its result is used and the second "
                "pass, on the wider mesh, goes on.")
        env, outer, fine = run_pass(k, flooded, reuse)
        runs.append({"buffer_m": ast.buffer_m, "stats": env.stats})
        warns += [n for n in env.notes if n not in warns]
        edge_ft = env.stats.get("max_edge_depth_ft", 0.0)
        if edge_ft <= edge_tolerance_ft or k == 1:
            if edge_ft > edge_tolerance_ft:
                warns.append("ANUGA: the flood reaches the mesh boundary {:.1f} ft "
                             "deep; its extent is limited by the LISFLOOD-FP domain."
                             .format(edge_ft))
            break
        log("ANUGA flood reaches the mesh edge ({:.1f} ft); widening the mesh.".format(edge_ft))
        if k == 0 and not reuse:
            import shutil
            shutil.copyfile(os.path.join(workdir, "anuga_result.npz"), keep)
            state.save(anuga_pass1={"buffer_m": ast.buffer_m, "edge_ft": round(edge_ft, 2)})
        flooded = np.isfinite(env.depth.data) & (env.depth.data > 0.05) | flooded
        ast.buffer_m *= 2
    return env, outer, fine, runs, warns


def _detached_anuga_check(model_dir, key, log):
    """3.12.2 (DWR-2801): an ANUGA worker an earlier QGIS session started goes on after that
    session ends (core/anuga_detach.py). Before any model runs: one still running for other
    settings stops this run (two workers would share the folder); one for these settings is
    adopted when the ANUGA step comes (anuga_model.run: wait for it, then use its result)."""
    from . import anuga_detach as detach
    for sub in ("anuga", "anuga_base"):
        wd = os.path.join(model_dir, sub)
        if not os.path.isfile(detach.status_path(wd)):
            continue
        w = detach.worker_state(wd)
        stt = w["status"] or {}
        same = (stt.get("tag") or {}).get("run_key") == key
        if w["state"] == detach.RUNNING and not same:
            raise lfmod.ModelError(
                "An ANUGA worker started {} for other settings is still running in {} (pid {}). "
                "Nothing was run. Wait for it to finish, or stop it, then run again.".format(
                    stt.get("started_utc"), wd, stt.get("pid")))
        if same and (w["state"] == detach.RUNNING
                     or (w["state"] == detach.FINISHED and not w["processed"])):
            log("ANUGA ({}): the worker started {} (pid {}) is {}; this run uses its result "
                "instead of running ANUGA again.".format(
                    sub, stt.get("started_utc"), stt.get("pid"),
                    "still running" if w["state"] == detach.RUNNING else "finished"))


def attach_proposed(st, out_folder, dam, warnings, log):
    """Insert a proposed embankment from <out_folder>/dam.json onto every grid the
    models read. Nothing is done when the record has no such block, so a run of an
    existing dam keeps the same checkpoint key."""
    from . import damjson
    from . import proposed as prop
    rec, problem = damjson.load(out_folder)
    if problem:
        return
    # a sub-run's own folder does not name it: the block its tool attached from the dam folder
    spec = (((rec.extra or {}).get("proposed_embankment") if rec is not None else None)
            or getattr(st, "proposed", None))
    if not isinstance(spec, dict) or spec.get("phrase") != prop.PHRASE:
        return
    if not spec.get("line_xy") or spec.get("crest_m") in (None, ""):
        warnings.append("dam.json names a proposed embankment but has no crest line; "
                        "it was not inserted.")
        return
    st.proposed = spec
    if getattr(st, "edits", None) is None:
        st.edits = cond.Edits()
    if not any(isinstance(e, cond.EmbankmentInsert) for e in st.edits.embankments):
        st.edits.embankments.append(cond.EmbankmentInsert(spec))
    if not getattr(dam, "crest_length_ft", None) and spec.get("crest_len_m"):
        dam.crest_length_ft = float(spec["crest_len_m"]) / FT
        log("Crest length from the proposed embankment: {:.1f} ft.".format(dam.crest_length_ft))
    if prop.PHRASE not in warnings:
        warnings.append(prop.PHRASE)
    kind = spec.get("rim_kind")
    if kind and kind != "contained":
        rim = spec.get("rim_m")
        warnings.append(
            "Proposed dam: the pool leaves the basin ({}) below the design crest{}.".format(
                str(kind).replace("_", " "),
                "" if rim is None else " (rim {:.1f} ft)".format(float(rim) / FT)))



def _write_pass_products(out_folder, dem, env, arrival_m, writer, it, init=None):
    """Depth, velocity, and arrival rasters plus polygons for one finished pass.

    LISFLOOD has already written run.max, run.maxVc, and run.inittm. This copies
    them into the dam folder so a domain that is still growing still leaves a result.
    `init` (a Grid, or None) is the water already on the grid at the start. Passed
    only when a notch is lowered into the bed, so the reservoir is not drawn as the
    flood. None leaves this pass exactly as before.
    """
    import numpy as np
    from . import products
    os.makedirs(out_folder, exist_ok=True)
    crs = getattr(dem, "crs_wkt", None)

    def grid(obj):
        if obj is None:
            return None
        return np.asarray(getattr(obj, "data", obj), float)

    depth, vel, arr = grid(env.depth), grid(getattr(env, "velocity", None)), grid(getattr(env, "arrival", None))
    if init is not None and arr is None:
        hr = grid(getattr(env, "arrival_hr", None))
        if hr is not None:
            arr = hr * 3600.0
    if init is not None and depth is not None:
        raw = grid(init)
        raw = np.where(np.isfinite(raw), raw, 0.0)
        depth = np.where(np.isfinite(depth), np.clip(depth - raw, 0.0, None), depth)
        if arr is not None:
            started = raw >= arrival_m - lfmod.ARRIVAL_TOL_M
            arr = np.where(started, np.nan, arr)
    if not (getattr(env, "stats", {}) or {}).get("velocity_written", True):
        vel = None          # M21: the build wrote no .maxVc - emit no zeros-velocity pass product
    names = {"depth": "Depth (Max).tif", "velocity": "Velocity (Max).tif", "arrival": "Arrival Time.tif"}
    show = {}
    if depth is not None:
        show["depth"] = np.where(np.isfinite(depth) & (depth > 0), depth / FT, np.nan)
    if vel is not None:
        show["velocity"] = np.where(np.isfinite(vel) & (vel > 0), vel / FT, np.nan)
    if arr is not None:
        show["arrival"] = np.where(np.isfinite(arr) & (arr >= 0), arr / 3600.0, np.nan)
    for kind, a in show.items():
        writer(dem.like(a, np.nan), os.path.join(out_folder, names[kind]))
    with open(os.path.join(out_folder, "pass_{}_checkpoint.txt".format(it)), "w", encoding="utf-8") as f:
        f.write("Pass {} checkpoint. These rasters are this pass, not a finished flood.\n".format(it))
    if depth is None:
        return
    wet = np.isfinite(depth) & (depth >= arrival_m)
    layers = {}
    ext = products.mask_polygons(dem, wet, min_cells=4, simplify=0.8)
    if ext:
        props = {"pass": it, "kind": "extent", "arrival_depth_ft": round(arrival_m / FT, 2)}
        products.write_geojson(os.path.join(out_folder, "Flood Extent.geojson"),
                               [products.geojson_polygons(ext, props)], crs)
        layers["flood_extent"] = ("polygon", [(ext, props)])
    if vel is not None:
        vfeats, vlayer = [], []
        for lo, hi, label in ((0.0, 2.0, "0-2 ft/s"), (2.0, 5.0, "2-5 ft/s"), (5.0, 1e9, "over 5 ft/s")):
            mk = wet & np.isfinite(vel) & (vel / FT >= lo) & (vel / FT < hi)
            polys = products.mask_polygons(dem, mk, min_cells=2, simplify=0.8)
            if not polys:
                continue
            props = {"pass": it, "kind": "velocity", "class": label}
            vfeats.append(products.geojson_polygons(polys, props))
            vlayer.append((polys, props))
        if vfeats:
            products.write_geojson(os.path.join(out_folder, "Velocity Polygons.geojson"), vfeats, crs)
            layers["velocity"] = ("polygon", vlayer)
    if arr is not None:
        hours = np.where(np.isfinite(arr) & (arr >= 0), arr / 3600.0, np.nan)
        az = products._arrival_polys(dem, hours, (0.5, 1, 2, 4, 8))
        if az:
            feats, alayer = [], []
            for h, polys in az:
                props = {"pass": it, "kind": "arrival", "within_hr": h}
                feats.append(products.geojson_polygons(polys, props))
                alayer.append((polys, props))
            products.write_geojson(os.path.join(out_folder, "Arrival Zones.geojson"), feats, crs)
            layers["arrival_zones"] = ("polygon", alayer)
    if layers:
        products.write_gpkg(os.path.join(out_folder, "Breach Products.gpkg"), layers, crs)


def model_dem(terrain_src, structures, model, bounds, cell, refill_paths=(), edits_out=None):
    """The DEM an engine gets: the (conditioned) terrain read at the model's cell size, the
    refill paths, then the structure cuts applied AT THAT CELL SIZE (after any resampling,
    so an averaged or bilinear read cannot wash a narrow cut out).

    S3: when `edits_out` is a dict it receives the DEM-edits record for this grid -
    edits_out["source"] (the plain source DEM, read before the refill and the cuts),
    edits_out["model"] (the grid returned) and edits_out["counts"] (the per structure-cut
    cell counts, which model_dem otherwise throws away). The grid returned is unchanged, so
    callers that pass no edits_out are unaffected."""
    g = terrain_src.read(bounds, cell)
    if edits_out is not None:
        edits_out["source"] = g.like(g.data.copy())
    if refill_paths:
        from . import dem_refill
        for _p in refill_paths:
            if _p == dem_refill.HOLE_FILL:       # 3.74.0: enclosed holes from the ground around
                g, _n = dem_refill.fill_interior_holes(g)
            else:
                g = dem_refill.fill_grid(g, _p)
    cuts = structmod.structure_edits(structures or [], cell, model)
    counts = {}
    if cuts:
        g, _, counts = cond.Edits(notches=cuts).apply(g)
    if edits_out is not None:
        edits_out["counts"] = {k: int(v) for k, v in counts.items()}
        edits_out["model"] = g
    return g


def terrain_native_cell(terrain_src):
    """The terrain source's own cell size in work-CRS metres (None when unknown):
    terrain_src.native_cell_m() through the wrappers (conditioning, refill, carve)."""
    fn = getattr(terrain_src, "native_cell_m", None)
    if fn is None:
        return None
    try:
        v = fn()
        return float(v) if v else None
    except Exception:                               # noqa - unknown: prepare_elevation uses 2 m
        return None


def terrain_label(terrain_src):
    """A short name of the terrain source for the report (its DEM path when known)."""
    p = getattr(terrain_src, "dem_path", None)
    if p is None and hasattr(terrain_src, "base"):
        p = getattr(terrain_src.base, "dem_path", None)
    return str(p) if p else None


def anuga_checkpoint_line(ck):
    """One line for run_report.md from run_report["anuga_checkpoint"] (3.10.35 / 3.10.38)."""
    if ck.get("every_min"):
        how = "every {:g} min of wall time".format(ck["every_min"])
    elif ck.get("every_steps"):
        how = "every {} yield steps".format(ck["every_steps"])
    else:
        how = "none written"
    if (ck.get("rule") or {}).get("mode") == "auto":
        how += " (automatic: long run, {})".format(ck["rule"]["rule"])
    parts = [how, "{} saved".format(ck.get("checkpoints_saved", 0))]
    if ck.get("checkpoint_error"):
        parts.append("OFF: " + ck["checkpoint_error"])
    if ck.get("partial_flushes"):
        parts.append("partial results flushed {} times".format(ck["partial_flushes"]))
    if ck.get("resumed_from_t_s") is not None:
        parts.append("resumed from t = {:.2f} h".format(ck["resumed_from_t_s"] / 3600.0))
    elif ck.get("resume_skipped"):
        parts.append("not resumed: " + ck["resume_skipped"])
    return "; ".join(parts)


def anuga_threads_line(th):
    """One line for run_report.md from run_report["anuga_threads"] (3.10.47)."""
    txt = "{} OpenMP thread(s) ({})".format(th.get("used"), th.get("rule", ""))
    rep = th.get("anuga_reported")
    if rep is not None and rep != th.get("used"):
        txt += "; ANUGA reported {}".format(rep)
    if th.get("note"):
        txt += "; " + th["note"]
    return txt


def hecras_depth_basis_line(rec):
    """One line for run_report.md from hecras_stage.json's depth basis (3.10.84; 3.10.92: the
    terrain read and its datum check)."""
    b = rec.get("depth_basis")
    txt = {"cell_min": "cell minimum: max WSE minus the HEC-RAS cell's minimum terrain "
                       "elevation",
           "terrain": "per-pixel terrain (default): max WSE minus the terrain at the centre "
                      "of each grid cell",
           "terrain_mean": "terrain mean: max WSE minus the mean terrain over each grid cell",
           "terrain_max": "terrain max (conservative): the deepest fine-terrain point of each "
                          "grid cell",
           "fine": "fine (approximates RAS Mapper's sloped surface): WSE interpolated between "
                   "wet cell centres minus the fine terrain"}
    line = txt.get(b, str(b))
    tr = rec.get("depth_terrain") or {}
    if b in ("terrain", "terrain_mean", "terrain_max", "fine") and tr.get("source"):
        line += " ({}{})".format({"run_dem": "the run's DEM", "hecras_terrain":
                                  "the HEC-RAS terrain", "given": "the terrain given"}.get(
                                      tr["source"], tr["source"]),
                                 ", {:.2f} m cells".format(tr["cell_m"]) if tr.get("cell_m")
                                 else "")
    if rec.get("depth_basis_requested") and rec.get("depth_basis_requested") != b:
        line += " ({} asked for; {})".format(
            rec["depth_basis_requested"],
            "TERRAIN DATUM/UNIT MISMATCH" if rec.get("datum_stop") else
            "fine basis failed" if rec.get("fine_stop") else "no terrain")
    fi = rec.get("depth_fine") or {}
    if fi.get("fine_points_per_cell_side"):
        line += "; {k} x {k} points per grid cell, {a} aggregate".format(
            k=fi["fine_points_per_cell_side"], a=fi.get("aggregate") or "max")
    dc = rec.get("datum_check") or {}
    if dc.get("status") in ("mismatch", "suspect"):
        line += "; datum check: {} (median {:+.2f} ft)".format(dc["status"], dc["median_ft"])
    elif dc.get("status") == "ok":
        line += "; datum check ok"
    return line


def hecras_time_limit_line(lim):
    """One line for run_report.md from run_report["hecras_time_limit"] (3.10.48)."""
    txt = str(lim.get("limit") or "none")
    if lim.get("how"):
        txt += " ({})".format(lim["how"])
    if lim.get("estimate_s"):
        txt += "; estimated RasUnsteady time {:.0f} s ({:.1f} h)".format(
            lim["estimate_s"], lim["estimate_s"] / 3600.0)
    return txt


def _fmt_pct(value):
    """A percentage for an edge-flag sentence, to two decimals, trailing zeros dropped.
    5 and 30 stay whole; 22.85 and 22.96 keep the decimals (a near-integer is not rounded)."""
    return "{:.2f}".format(float(value)).rstrip("0").rstrip(".")


def _comma(edges):
    return ", ".join(str(e) for e in edges)


def _unique(edges):
    out, seen = [], set()
    for e in edges or ():
        if not e or e in seen:
            continue
        seen.add(e)
        out.append(e)
    return out


def _shallow_depth_text(edges, depth_ft, tol_ft):
    """Name the max depth of edges the depth rule did not flag, and that it is not over the
    tolerance. 'under' would be wrong for a depth equal to the tolerance (the depth rule is a
    strict greater-than)."""
    tol = "{:.1f} ft".format(float(tol_ft))
    bits = []
    if isinstance(depth_ft, dict):
        for e in edges:
            if e not in depth_ft or depth_ft[e] is None:
                bits = None
                break
            bits.append((e, float(depth_ft[e])))
    if not bits:
        return "max depth not over {}".format(tol)
    if len(bits) == 1:
        return "max depth {:.2f} ft, not over {}".format(bits[0][1], tol)
    return "max depth {}, not over {}".format(
        ", ".join("{} {:.2f} ft".format(e, d) for e, d in bits), tol)


def _outflow_clause(outflow_pct, extend_pct, shallow, tol_ft, edges, depth_ft):
    """The outflow-percentage half of an edge-flag reason. outflow_extend_pct is `extend_pct`."""
    if extend_pct is not None:
        rule = "over the {}% outflow rule".format(_fmt_pct(extend_pct))
    else:
        rule = "over the outflow rule"
    extra = []
    if outflow_pct is not None:
        extra.append("{}% of the breach volume left the model".format(_fmt_pct(outflow_pct)))
    if shallow:
        extra.append(_shallow_depth_text(edges, depth_ft, tol_ft))
    if extra:
        return "{} ({})".format(rule, "; ".join(extra))
    return rule


def edge_extension_reason(depth_edges, outflow_edges, tol_ft, outflow_pct=None,
                          extend_pct=None, depth_ft=None):
    """Why these edges extend the domain. Completes 'the flood leaves through ...'.

    depth_edges: max depth over tol_ft (the depth tolerance).
    outflow_edges: flagged because the boundary outflow is at least extend_pct
    (RunSettings.outflow_extend_pct) and the edge carries a real share of it. An edge in both
    lists met both rules. An edge only in outflow_edges is not over the depth tolerance, so the
    phrase does not call it deeper than tol_ft.
    depth_ft: optional {edge: max depth in feet} so a shallow edge's real depth is named.
    '' when nothing was flagged."""
    depth = _unique(depth_edges)
    outflow = _unique(outflow_edges)
    outflow_set = set(outflow)
    depth_set = set(depth)
    depth_only = [e for e in depth if e not in outflow_set]
    both = [e for e in depth if e in outflow_set]
    outflow_only = [e for e in outflow if e not in depth_set]
    tol = float(tol_ft)
    parts = []
    if depth_only:
        parts.append("{} deeper than {:.1f} ft".format(_comma(depth_only), tol))
    if both:
        parts.append("{} deeper than {:.1f} ft and {}".format(
            _comma(both), tol,
            _outflow_clause(outflow_pct, extend_pct, False, tol, both, depth_ft)))
    if outflow_only:
        parts.append("{} {}".format(
            _comma(outflow_only),
            _outflow_clause(outflow_pct, extend_pct, True, tol, outflow_only, depth_ft)))
    return "; ".join(parts)


def edge_over_labels(it, edges):
    """The report's Over cell. A shallow edge the outflow rule flagged is not left as a bare
    letter under a sentence that defines 'over' as deeper than the depth tolerance. Records
    from before edges_over_both keep the bare letters. edges_over_outflow is older and lists
    only the shallow edges, so a deep edge that also met the outflow share cannot be told
    from a depth-only edge."""
    edges = list(edges or [])
    if not edges:
        return "none"
    if not isinstance(it, dict) or "edges_over_both" not in it:
        return ", ".join(str(e) for e in edges)
    leak = set(it.get("edges_over_outflow") or [])
    both = set(it.get("edges_over_both") or [])
    labels = []
    for e in edges:
        if e in both:
            labels.append("{} (depth and outflow)".format(e))
        elif e in leak:
            labels.append("{} (outflow)".format(e))
        else:
            labels.append("{} (depth)".format(e))
    return ", ".join(labels)


def edge_flag_lines(runs, number_of):
    """One sentence per pass that flagged an edge, in the same words as the run log.
    number_of(it, i) is the pass number."""
    out = []
    for i, it in enumerate(runs or []):
        if not isinstance(it, dict):
            continue
        why = str(it.get("edge_extend_reason") or "").strip()
        if why:
            out.append("Pass {}: the flood leaves through {}.".format(number_of(it, i), why))
    return out


def max_extent_warning(max_extent_mi, over, why=""):
    """The warning when the domain hits the largest-domain cap with the flood still leaving.
    The default cap is 20 mi (60 mi before 2026-10); say so, so a large dam's truncated run is
    not read as complete (audit 2026-10-15). `why` is edge_extension_reason's phrase when the
    caller has it, so the warning names depth, the outflow rule, or both."""
    leaving = why or ", ".join(over)
    return ("TRUNCATED: the domain reached the maximum extent ({:.0f} mi) with the flood still "
            "leaving through {}; results (extent, depths, consequences) are cut off there and the "
            "hazard may be understated. Raise 'Largest domain side (mi)' (the default was 60 mi "
            "before 2026-10) and re-run.".format(float(max_extent_mi or 0), leaving))


# The domain-growth loop stops for one of two caps while the flood is still leaving the model.
# These name the two cap conditions so the loop and the tests read them the same way (a shallow
# sheet on flat terrain - common on the ND plains - never self-terminates, so the cap, not the
# flood, bounds the extent; the run report then carries cut_off + extent_is_minimum below).
def hit_run_cap(it, max_iterations, over):
    """The loop has used its last allowed domain run (max_iterations) and the flood is still
    leaving (`over` is non-empty). A clock/duration extension is not counted as a run."""
    return bool(over) and it == int(max_iterations)


# v3.20.9 (PierreD, 2026-11-16): the "flood still spreading" clock rule is AREA-BASED. Before, a
# single cell first wet (at the arrival depth) in the last 10% of the clock lengthened the clock
# 1.5x and re-ran the pass, with no limit on how often: a thin sheet creeping over flat ground
# kept DWR-4031 (6.9 ac-ft pond, ~53 ac wet) extending 4.3 -> 6.5 -> ... -> 32.8 h on one DEM
# and to 9 passes / a 93.7 h latest arrival on another, for a few cells at the fringe. Now the
# flood is still spreading only when a real share of the wet area is still being reached:
#   late_ac  = area first wet (arrival at >= the arrival depth, 0.1 ft) after
#              SPREAD_LATE_WINDOW x the clock (the same late window as before: the last 10%)
#   wet_ac   = area with an arrival (wet at >= the arrival depth) in this pass
#   spreading = (late_ac >= SPREAD_LATE_FRACTION x wet_ac and late_ac >= SPREAD_MIN_LATE_AC)
#               or late_ac >= SPREAD_LARGE_LATE_AC (whatever its share; v3.20.9 review)
#               and, when this domain run has an earlier, shorter-clock pass on the same DEM
#               and solver settings, wet_ac grew by >= SPREAD_GROWTH_FRACTION over that pass's
#               wet area (or by >= SPREAD_LARGE_LATE_AC).
# Cells already under pond water at the arrival depth when the run starts are left out of both
# areas (their arrival is ~0, so they would only dilute the late share).
# The growth test is a CONSISTENCY GUARD, not a third physical gate: in a deterministic re-run
# on the same DEM a cell first wet after 0.9 x 1.5T was dry at T, so the growth is at least the
# late area whenever the late test passes. It only bites when the two passes are not really
# comparable, and a pass that is known not to be (a 3DEP refill, the ACC stability switch, a
# record from before 3.20.9) is not compared at all (previous_pass_flooded_ac).
# There is deliberately NO depth floor above the arrival depth: thin real sheets (0.1-0.5 ft)
# decide road overtopping and wet structures on the ND plains.
SPREAD_LATE_WINDOW = 0.9        # "late" = first wet after 90% of the clock (the last 10%)
SPREAD_LATE_FRACTION = 0.01     # late area must be at least 1% of the wet area ...
SPREAD_GROWTH_FRACTION = 0.01   # ... and the wet area must have grown 1% since the last pass
# ... and the late area at least 0.25 ac: 11 cells at 10 m (0.0247 ac each), 2 cells at 30 m
# (0.222 ac each), 1 cell at 50 m (0.618 ac). It only matters for small floods (under 25 ac the
# 1% share is less than this), where one or two late fringe cells are noise in the wet/dry
# front, not a flood still on its way.
SPREAD_MIN_LATE_AC = 0.25
# v3.20.9 review: on a large flood the early-flooded valley fills the denominator, so a real
# thin sheet still advancing (e.g. 51 ac of a 20,000 ac flood in the last 3 h of a 30 h clock,
# 0.26%) never reaches the 1% share. A late area this large is a flood still on its way
# whatever its share (101 cells at 10 m, 113 at 30 m: not fringe noise).
SPREAD_LARGE_LATE_AC = 25.0
# At most this many clock extensions per domain run (the clock grows 1.5x each: 1.5^4 = 5.1x).
# Reaching it with the flood still spreading stops the loop with a warning (stop reason
# "clock-extension limit"), not silently.
MAX_CLOCK_EXTENSIONS = 4


def _spread_pct(x):
    return "{:.1f}%".format(100.0 * x) if abs(x) < 0.1 else "{:.0f}%".format(100.0 * x)


def spread_still_moving(arr_hr, hmax_m, sim_hr, cell_ac, prev_flooded_ac=None,
                        arrival_depth_m=ARRIVAL_DEPTH_FT * FT, late_window=SPREAD_LATE_WINDOW,
                        late_fraction=SPREAD_LATE_FRACTION, growth_fraction=SPREAD_GROWTH_FRACTION,
                        min_late_ac=SPREAD_MIN_LATE_AC, large_late_ac=SPREAD_LARGE_LATE_AC,
                        init_m=None):
    """v3.20.9: is the flood still spreading at the end of a LISFLOOD-FP pass? (the area rule
    above). arr_hr: arrival time (h) per cell, NaN where never wet at the arrival depth;
    hmax_m: the depth (m) a cell counts as wet by (the rise over any initial pond water), or
    None to trust arr_hr alone; sim_hr: this pass's clock (h); cell_ac: one cell's area (ac);
    prev_flooded_ac: the wet area of the earlier, shorter-clock pass of the same domain run on
    the same DEM (previous_pass_flooded_ac), None when there is none; init_m: the initial pond
    water depth (m) or None - cells already at the arrival depth under it are left out.
    Returns (still_spreading, info) with info = {late_ac, flooded_ac, late_frac, growth_frac,
    prev_flooded_ac, late_after_hr, still_spreading, reason}; `reason` is a plain phrase for
    the log ("12.3 ac (4.1%) first wet in the last 10% of the clock, wet area +6% since the
    last pass")."""
    arr = np.asarray(arr_hr, dtype=np.float64)
    thr = float(arrival_depth_m) - lfmod.ARRIVAL_TOL_M
    has = np.isfinite(arr) & (arr >= 0.0)
    depth_wet = None
    if hmax_m is not None:
        h = np.asarray(hmax_m, dtype=np.float64)
        depth_wet = np.isfinite(h) & (h >= thr)
        has &= depth_wet
    if init_m is not None:
        # v3.20.9 review: pond cells wet at the start have an arrival of ~0 and are never
        # "late"; counting them would only dilute the late share on pothole terrain
        i0 = np.asarray(init_m, dtype=np.float64)
        pond = np.isfinite(i0) & (i0 >= thr)
        has &= ~pond
        if depth_wet is not None:
            depth_wet = depth_wet & ~pond
    sim_hr = float(sim_hr)
    late_after = float(late_window) * sim_hr
    n_wet = int(has.sum())
    n_late = int((has & (arr > late_after)).sum())
    flooded_ac = n_wet * float(cell_ac)
    late_ac = n_late * float(cell_ac)
    late_frac = late_ac / flooded_ac if flooded_ac > 0 else 0.0
    growth = None
    if prev_flooded_ac is not None and float(prev_flooded_ac) > 0:
        growth = (flooded_ac - float(prev_flooded_ac)) / float(prev_flooded_ac)
    window = "the last {:.0f}% of the clock".format(100.0 * (1.0 - float(late_window)))
    late_txt = "{:.2f} ac ({} of the {:.1f} ac wet area) first wet in {}".format(
        late_ac, _spread_pct(late_frac), flooded_ac, window)
    large = late_ac >= float(large_late_ac) - 1e-9
    if large and late_frac < late_fraction:
        late_txt += " (under {} of the wet area, but at least the {:g} ac that counts at any " \
                    "share)".format(_spread_pct(late_fraction), float(large_late_ac))
    grown_ac = (flooded_ac - float(prev_flooded_ac)) if growth is not None else None
    if n_wet == 0:
        if (depth_wet is not None and depth_wet.any()
                and not np.isfinite(arr).any()):
            # v3.20.9 review: no .inittm (read_results leaves the arrival grid all NaN) - the
            # max-depth grid is wet, so do not say "nothing is wet"
            go, why = False, "no arrival times were written (the arrival grid is empty)"
        else:
            go, why = False, "nothing is wet at the arrival depth"
    elif n_late == 0:
        go, why = False, "nothing first wet in {}".format(window)
    elif late_frac < late_fraction and not large:
        go, why = False, "only {}, under {}".format(late_txt, _spread_pct(late_fraction))
    elif late_ac < min_late_ac and not large:
        go, why = False, "only {}, under the {:g} ac floor".format(late_txt, min_late_ac)
    elif prev_flooded_ac is not None and float(prev_flooded_ac) <= 0:
        go, why = True, "{}, wet area new since the last pass".format(late_txt)
    elif (growth is not None and growth < growth_fraction
          and not (large and grown_ac >= float(large_late_ac) - 1e-9)):
        g = 100.0 * growth
        g = 0.0 if abs(g) < 0.05 else g      # the stored wet area is rounded to 0.01 ac
        go, why = False, "{}, but the wet area {} since the last pass (under +{})".format(
            late_txt, "grew only {:+.1f}%".format(g) if g >= 0 else "shrank {:.1f}%".format(-g),
            _spread_pct(growth_fraction))
    else:
        go = True
        why = late_txt + (", wet area +{} since the last pass".format(_spread_pct(growth))
                          if growth is not None else "")
    info = {"late_ac": round(late_ac, 2), "flooded_ac": round(flooded_ac, 2),
            "late_frac": round(late_frac, 4),
            "growth_frac": round(growth, 4) if growth is not None else None,
            "prev_flooded_ac": (round(float(prev_flooded_ac), 2)
                                if prev_flooded_ac is not None else None),
            "late_after_hr": round(late_after, 2), "still_spreading": bool(go), "reason": why}
    return bool(go), info


def _stability_marker_kind(path):
    """Which re-run left the stable-settings marker of a LISFLOOD-FP folder (3.88.0): the
    checkerboard one (CFL only) or the mass-balance one (theta and CFL; also every marker written
    before 3.88.0, and one that cannot be read)."""
    try:
        with open(path) as f:
            kind = (json.load(f) or {}).get("kind")
    except (OSError, ValueError, AttributeError):
        kind = None
    return lfmod.STABILITY_KIND_CHECKER if kind == lfmod.STABILITY_KIND_CHECKER \
        else lfmod.STABILITY_KIND_MASS


def previous_pass_flooded_ac(iterations, run, sim_hr, stable_settings=False):
    """The wet area (ac, at the arrival depth) of the pass the spread rule compares with: the
    LAST recorded pass, when it belongs to the same domain run (`run`), ran a shorter clock than
    `sim_hr`, and was not superseded by a 3DEP refill (a refill re-runs the same domain run on a
    different DEM, so its wet area is not comparable). None otherwise (the first pass of a
    domain run, or the first pass after a refill). Note: rec["clock_extension"] says whether a
    pass was ITSELF an extension, not whether a previous pass exists, so it is not used here.
    v3.20.9 review: also None when the previous pass ran other solver settings (the ACC
    stability switch, `stable_settings` = this pass's) or has no `spread` record (a checkpoint
    from before 3.20.9: its stats.flooded_acres counts the total depth, initial pond water
    included and with no tolerance, so it is not the same measure - the growth test is then
    skipped rather than compared with it)."""
    if not iterations:
        return None
    prev = iterations[-1]
    if prev.get("run") != run or prev.get("followed_by_dem_refill"):
        return None
    if bool(prev.get("stable_settings")) != bool(stable_settings):
        return None
    if float(prev.get("sim_time_hr") or 0.0) >= round(float(sim_hr), 2) - 1e-6:
        return None
    v = (prev.get("spread") or {}).get("flooded_ac")
    return float(v) if v is not None else None


def clock_extensions_used(iterations, run):
    """How many clock extensions domain run `run` has had (passes recorded as extensions)."""
    return sum(1 for r in iterations or () if r.get("run") == run and r.get("clock_extension"))


def hit_clock_extension_cap(spreading, over, used, max_ext=MAX_CLOCK_EXTENSIONS):
    """The flood is still spreading inside the domain (no edge to grow: `over` empty) but this
    domain run has already had `max_ext` clock extensions: stop instead of lengthening again.
    With an edge over (the domain grows), the next pass is a new domain run, so no cap."""
    return bool(spreading) and not over and int(used) >= int(max_ext)


def clock_extension_cap_warning(max_ext, sim_hr, reason=""):
    # v3.20.9 review: name the duration to set (a chosen duration longer than this clock runs
    # that long; with a longest simulated time it can still lengthen from there)
    return ("Flood still spreading after {} clock extensions (clock {:.1f} h){}: the latest "
            "arrival times may be cut short; check Arrival Time.tif near the edge of the wet "
            "area, or set a simulation duration longer than {:.1f} h.".format(
                int(max_ext), float(sim_hr), " - {}".format(reason) if reason else "",
                float(sim_hr)))


def fixed_clock_spreading_warning(sim_hr, reason=""):
    """v3.20.9 review: a run that repeats an earlier run's plan (a probabilistic or sensitivity
    case, the finer-grid re-run, a nested fine run) keeps that run's clock and never lengthens
    it; when the flood is still spreading at its end, say so instead of staying silent."""
    return ("The flood is still spreading at the end of the fixed clock ({:.1f} h) this run "
            "reuses from the run it repeats{}: the latest arrival times may be cut short near "
            "the edge of the wet area.".format(
                float(sim_hr), " - {}".format(reason) if reason else ""))


def add_crest_raised_warning(warnings, nraise, how):
    """3.20.13: add the 'Crest raised' warning once per run, not once per LISFLOOD-FP pass (the
    old check looked for 'crest raised' in lower case and so never matched its own warning).
    Returns True when the warning was added."""
    if not nraise or any(str(w).lower().startswith("crest raised") for w in warnings):
        return False
    warnings.append("Crest raised to the top of dam in the model grid "
                    "({} cells, {}). The source DEM is unchanged.".format(nraise, how))
    return True


def latest_arrival_lower_bound(iterations, t_ref_hr=0.0):
    """v3.20.9 review: (flag, clock_hr, note) for the LAST LISFLOOD-FP pass. When some of its
    wet area was still first wet in the last 10% of the clock - the spread rule judged it not
    spreading (or a limit stopped it) - the run's latest arrival is a LOWER BOUND at the fringe:
    a longer clock could only make it later. clock_hr is that pass's clock from breach
    initiation (h); note is a plain sentence, '' when the flag is False."""
    if not iterations:
        return False, None, ""
    last = iterations[-1]
    sp = last.get("spread") or {}
    clock = last.get("sim_time_hr")
    clock = round(float(clock) - float(t_ref_hr or 0.0), 2) if clock is not None else None
    late = float(sp.get("late_ac") or 0.0)
    if late <= 0:
        return False, clock, ""
    return True, clock, (
        "a lower bound: {:.2f} ac ({} of the wet area) was first wet in the last {:.0f}% of the "
        "{:.1f} h model clock".format(
            late, _spread_pct(float(sp.get("late_frac") or 0.0)),
            100.0 * (1.0 - SPREAD_LATE_WINDOW), float(last.get("sim_time_hr") or 0.0)))


def hit_extent_cap(next_w_m, next_h_m, max_extent_m, over):
    """The next domain would exceed the largest-domain cap (max_extent, in metres) and the flood
    is still leaving."""
    return bool(over) and (next_w_m > max_extent_m or next_h_m > max_extent_m)


def extent_is_minimum(outflow_pct):
    """True when OUTFLOW_WARN_PCT% or more of the breach volume is still leaving the model when
    the run stops: the modelled flood area and the downstream consequences are then MINIMUMS, not
    the full flood. Reported as report['extent_is_minimum'] beside report['cut_off'] so a reader
    (or Grok Bot's re-baseline) keys off one field instead of parsing warnings."""
    return outflow_pct is not None and outflow_pct >= OUTFLOW_WARN_PCT


MIDCREST_FROM = "DEM at mid-crest (highest point across the dam line's midpoint, +-25 m)"


def place_midcrest(dam, st, dam_xy, read, cell_m=1.0):
    """3.12.5 (damsuite 1.18.2, PierreD 2026-10-28): the dam point at mid-crest - the dam line's
    midpoint by length, then the highest DEM point on the perpendicular profile +-25 m
    (damsuite.midcrest). The line is dam.crest_line_xy (DAM_LINES) or st.midcrest_line (a
    batch's CREST_LINE). Returns (xy, record): record keeps the original point
    (dam._point_original, set before prepare() snapped it to the line, else dam_xy) and the
    move. A breach position on the crest line (st.breach_xy) keeps the point where it is (the
    record has moved=False and the mid-crest DEM crest is still used). Without a line or DEM:
    (dam_xy, {"warning": ...}) - the point is used as given. 3.73.0 (batch 44 DWR-2976): a
    midpoint in a dip of the crest (a spillway, a road cut, the line running off the dam) moves
    to the middle of the line's longest level stretch (midcrest avoid_dip; rec["dip_note"])."""
    orig = getattr(dam, "_point_original", None) or dam_xy
    line = getattr(dam, "crest_line_xy", None) or getattr(st, "midcrest_line", None)
    base = {"original_xy": [round(float(orig[0]), 3), round(float(orig[1]), 3)]}
    if not line or len(line) < 2:
        base["warning"] = ("no dam line: the dam point is used as given (not moved to mid-crest) "
                           "and the crest is read from the DEM near it")
        return dam_xy, base
    pts = [(float(x), float(y)) for x, y in line]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    pad = mcmod.HALF_WIDTH_M + 5.0 + 3.0 * float(cell_m)
    try:
        g = read((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad), float(cell_m))
        z = np.where(g.valid(), g.data, np.nan)
        zfn = mcmod.bilinear(z, (g.x0, g.dx, 0.0, g.y0, 0.0, -g.dx))
        # 3.169.0: the highest crest on the line, not the length midpoint. A Core older than
        # 3.169.0's has no highest_site: the breach stays at mid-crest (and says so)
        highest = (getattr(mcmod, "highest_site", None)
                   if getattr(st, "breach_site", "midcrest") == "highest" and st.breach_xy is None
                   else None)
        rec = None if highest is None else highest(pts, zfn, original_xy=orig)
        if highest is None:
            rec = mcmod.midcrest(pts, zfn, original_xy=orig, avoid_dip=True)
            if getattr(st, "breach_site", "midcrest") == "highest" and st.breach_xy is None \
                    and rec is not None:
                rec["site_fallback"] = ("breach_site 'highest' needs a newer DamSafety Core "
                                        "(damsuite.midcrest.highest_site); the breach stays at "
                                        "mid-crest")
    except lfmod.Cancelled:
        raise
    except Exception as e:                                   # noqa - never stop a run for this
        base["warning"] = "mid-crest not read ({}: {}): the dam point is used as given".format(
            type(e).__name__, e)
        return dam_xy, base
    if rec is None:
        base["warning"] = "no DEM data across the dam line's midpoint: the dam point is used as given"
        return dam_xy, base
    rec["cell_m"] = float(cell_m)
    if st.breach_xy is not None:
        rec["moved"] = False
        rec["note"] = ("the breach position on the crest line is the dam point (not moved); the "
                       "crest elevation is the mid-crest DEM")
        return dam_xy, rec
    rec["moved"] = True
    return (float(rec["_xy"][0]), float(rec["_xy"][1])), rec


def snap_dam_line(dam, st, read, cell_m, report, warnings, log):
    """3.192.0: dam.crest_line_xy moved onto the crest ridge of the DEM (core/crest_snap.py)
    within st.dam_line_ridge_snap_m; the line as drawn is kept as dam._crest_line_drawn and the
    move goes in report["dam_line"]["ridge_snap"]. Never stops a run: without DEM data or a
    ridge the line stays as drawn (a warning)."""
    snap_m = float(getattr(st, "dam_line_ridge_snap_m", 0.0) or 0.0)
    line = getattr(dam, "crest_line_xy", None)
    if snap_m <= 0 or not line or len(line) < 2 or getattr(dam, "_crest_line_drawn", None):
        return None
    pts = [(float(x), float(y)) for x, y in line]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    pad = snap_m + 3.0 * float(cell_m) + 2.0
    try:
        g = read((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad), float(cell_m))
        z = np.where(g.valid(), g.data, np.nan)
        zfn = mcmod.bilinear(z, (g.x0, g.dx, 0.0, g.y0, 0.0, -g.dx))
        new, rec = crest_snap.snap_to_ridge(pts, zfn, search_m=snap_m)
    except lfmod.Cancelled:
        raise
    except Exception as e:                                   # noqa - never stop a run for this
        new, rec = None, {"error": "{}: {}".format(type(e).__name__, e), "search_m": snap_m}
    rec["cell_m"] = float(cell_m)
    report.setdefault("dam_line", {})["ridge_snap"] = rec
    if new is None:
        msg = ("Dam line: not snapped to the crest ridge ({}); the line is used as drawn."
               .format(rec.get("error") or "no ridge within {:.0f} m".format(snap_m)))
        warnings.append(msg)
        log(msg)
        return None
    dam._crest_line_drawn = pts
    dam.crest_line_xy = new
    log(crest_snap.summary_line(rec))
    return rec


def _toe_breach_site(dam, st, dam_xy, inflow_xy, raw_terrain, cs, report, warnings, log):
    """(dam_xy, record): breach_site "toe" - the dam point moved to the crest opposite the breach
    inflow (damsuite.midcrest.toe_site). The point stays where it was (record None, a warning)
    without a dam line or DEM data on it. Never stops a run."""
    line = getattr(dam, "crest_line_xy", None) or getattr(st, "midcrest_line", None)
    if not line or len(line) < 2:
        return dam_xy, None
    try:
        pts = [(float(x), float(y)) for x, y in line]
        pad = mcmod.HALF_WIDTH_M + 5.0 + 3.0 * min(cs, 1.0)
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        g = raw_terrain.read((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad),
                             min(cs, 1.0))
        zz = np.where(g.valid(), g.data, np.nan)
        ts = mcmod.toe_site(pts, mcmod.bilinear(zz, (g.x0, g.dx, 0.0, g.y0, 0.0, -g.dx)),
                            inflow_xy, original_xy=dam_xy)
    except lfmod.Cancelled:
        raise
    except Exception as e:                                   # noqa - never stop a run for this
        warnings.append("Breach site 'toe' not used ({}: {}); the breach stays at mid-crest."
                        .format(type(e).__name__, e))
        return dam_xy, None
    if ts is None:
        warnings.append("Breach site 'toe' not used (no DEM data across the dam line at the "
                        "toe); the breach stays at mid-crest.")
        return dam_xy, None
    new_xy = (float(ts["_xy"][0]), float(ts["_xy"][1]))
    report["dam_xy"] = [new_xy[0], new_xy[1]]
    report.setdefault("dam_point", {})["toe_site"] = mcmod.public(ts)
    log(mcmod.summary_line(ts))
    if ts.get("review"):
        warnings.append("REVIEW: Breach site: " + ts["review"] + ".")
    return new_xy, ts


def _dem_crest_near_point(read, dam_xy, cs):
    """The point-only top-of-dam read (as _run_dam_once): the 98th percentile of the DEM within
    30 m of the point, read +-60 m at min(cs, 3) m. Metres, or None (no DEM data)."""
    near = read((dam_xy[0] - 60, dam_xy[1] - 60, dam_xy[0] + 60, dam_xy[1] + 60), min(cs, 3.0))
    z = near.masked()
    X, Y = np.meshgrid(near.x_centers(), near.y_centers())
    sel = np.hypot(X - dam_xy[0], Y - dam_xy[1]) <= 30.0
    fin_z = z[sel & np.isfinite(z)]
    return float(np.nanpercentile(fin_z, 98)) if fin_z.size else None


def _quiet(*_a):
    return None


def _dpc_replay(dam, st, dam_xy, terrain_src, cs):
    """3.20.11: what the point-only path would do with the point as given (no line), on scratch
    warnings: the top read (the 98th percentile of the DEM near the point, whatever top a
    caller filled from the DEM: the preview, the single-dam tool and the cascade then replay
    the same top and agree) and _auto_inflow. A dict for dam_point_check.decide."""
    h_m = float(dam.dam_height_ft) * FT
    top_m = _dem_crest_near_point(terrain_src.read, dam_xy, cs)
    rp = {"top_m": float("nan") if top_m is None else top_m, "inflow_xy": None,
          "inflow_why": "", "method": "failed", "failed": True, "direction": None}
    if top_m is None:
        rp["inflow_why"] = "no DEM data at the point"
        return rp
    rad = max(90.0, 8.0 * h_m)
    search_rad = max(rad, 400.0)
    search_cell = min(cs, 20.0)
    local = terrain_src.read((dam_xy[0] - search_rad - 30, dam_xy[1] - search_rad - 30,
                              dam_xy[0] + search_rad + 30, dam_xy[1] + search_rad + 30),
                             search_cell)
    d0 = copy.copy(dam)
    d0.crest_line_xy = None
    st0 = copy.copy(st)
    st0.midcrest_line = None
    ai = _auto_inflow(terrain_src, local, d0, dam_xy, h_m, top_m, rad, search_rad, search_cell,
                      st0, [], _quiet)
    why = str(ai["why"] or "")
    method = ("toe band" if ai["toe_pick"] else "place_from_crest" if ai["from_crest"] else
              "find_inflow_point")
    if why.startswith(terrain.INFLOW_FAR):
        method += " (INFLOW_FAR)"
    elif why.startswith(terrain.NO_DOWNSTREAM):
        method += " (NO_DOWNSTREAM)"
    rp.update(inflow_xy=ai["xy"], inflow_why=why, direction=ai["ds_info"].get("direction"),
              failed=ai["xy"] is None, method="failed" if ai["xy"] is None else method)
    if ai["xy"] is not None:
        r, c = local.rc(*ai["xy"])
        if local.inside(r, c) and local.valid()[r, c]:
            rp["drop_m"] = top_m - float(local.data[r, c])
            rp["drop_h"] = rp["drop_m"] / h_m
    return rp


def _dpc_verify(dam, st, sv, terrain_src, cs, h_m):
    """3.20.11 V: the found line as a dam line on a copy of the dam: its mid-crest point and
    top (place_midcrest) and the toe-band inflow below it (_downstream_inflow). A dict with
    ok, the mid-crest point / top and the inflow."""
    line = sv["emb"]["line"]
    d2 = copy.copy(dam)
    d2.crest_line_xy = [tuple(p) for p in line]
    d2._point_original = None
    d2._crest_line_source = dpc.FOUND_LINE_SOURCE
    d2._dpc_ds_dir = _dpc_ds(sv)              # the run's downstream side, as after a move
    st2 = copy.copy(st)
    st2.breach_xy = None
    st2.midcrest_line = None
    L = mcmod.line_length(line)
    mid = mcmod.point_at(line, 0.5 * L)[0]
    xy, mc = place_midcrest(d2, st2, mid, terrain_src.read, min(cs, 1.0))
    out = {"ok": False}
    if "_z_m" not in mc:
        out["why"] = mc.get("warning", "no mid-crest")
        return out
    z_mc = float(mc["_z_m"])
    out.update(midcrest_xy=[round(xy[0], 2), round(xy[1], 2)], midcrest_ft=round(z_mc / FT, 2),
               _xy=(float(xy[0]), float(xy[1])), _z_m=z_mc)
    rad = max(90.0, 8.0 * h_m)
    search_rad = max(rad, 400.0)
    search_cell = min(cs, 20.0)
    local = terrain_src.read((xy[0] - search_rad - 30, xy[1] - search_rad - 30,
                              xy[0] + search_rad + 30, xy[1] + search_rad + 30), search_cell)
    ds = {}
    ixy, why = _downstream_inflow(terrain_src, local, d2, xy, h_m, z_mc, rad, search_cell, [],
                                  _quiet, out=ds,
                                  max_from_dam_m=getattr(st, "inflow_max_from_dam_m", None),
                                  **_toe_kwargs(d2, st2))
    out["inflow_how"] = why
    if ixy is None:
        out["why"] = "no inflow below the line"
        return out
    out["inflow_xy"] = [round(float(ixy[0]), 2), round(float(ixy[1]), 2)]
    out["toe_band"] = "toe" not in ds
    g2 = sv["g2"]
    zi = float(g2.sample_bilinear(np.array([ixy[0]]), np.array([ixy[1]]))[0])
    f = dpc.inflow_facts(sv, ixy)
    ok, dh = dpc.verify_ok(z_mc, zi, h_m, bool(f.get("on_pool_water") or f.get("in_pool")))
    out.update(ok=bool(ok and out["toe_band"]), drop_x_h=None if dh is None else round(dh, 2))
    if not out["toe_band"]:
        out["why"] = "the toe band along the line found no inflow"
    elif not ok:
        out["why"] = ("the inflow below it is {:.2f} x H below the mid-crest".format(dh)
                      if dh is not None else "no DEM at the inflow") + \
            (" and on the pond" if f.get("on_pool_water") or f.get("in_pool") else "")
    return out


def _dpc_ds(sv):
    """The found embankment's downstream side (pond to low ground), the mean over its crest
    cells, or None. A run on the found line takes this side for the toe-band inflow instead of
    terrain.downstream_direction, which can turn round on a full hydro-flattened reservoir or a
    closed low below the dam (validation 2026-11-17: DWR-2635, 2662, 2760)."""
    emb = sv.get("emb") or {}
    md = emb.get("mid_ds")
    if md is not None and len(md):
        m = np.asarray(md, float)
        m = m[np.all(np.isfinite(m), axis=1)]
        if len(m):
            v = m.mean(axis=0)
            n = math.hypot(v[0], v[1])
            if n > 0.2:
                return (float(v[0] / n), float(v[1] / n))
    d = emb.get("ds_dir")
    return (float(d[0]), float(d[1])) if d else None


def _dpc_converted_pool_ft(dam, st, dam_xy, crs):
    """The flood's normal pool (ft) as the run's datum conversion will make it, on copies: the
    run converts the dam elevations (vdatum_run.apply) only after the dam point check, and the
    batch tools and the CLI not before run_dam (review 2026-11-17: G7e never ran there). The
    same conversion as the run's (the record from the dam's lon / lat, its stated datum and the
    run's elevations); nothing on the dam or the settings changes. None when not converted."""
    fl = getattr(st, "flood", None)
    try:
        fl2 = copy.copy(fl)
        for k, v in (("spillway", None), ("outlets", [])):      # not read for the pool
            if hasattr(fl2, k):
                setattr(fl2, k, v)
        st2 = copy.copy(st)
        st2.flood = fl2
        st2.vertical_datum = None
        d2 = copy.copy(dam)
        ll = vdrun.lonlat_of(st, dam_xy, crs)
        vdrun.apply(d2, st2, ll[0] if ll else None, ll[1] if ll else None,
                    top_is_dem=dam.top_of_dam_ft is None, log=_quiet)
        v = getattr(fl2, "normal_pool_ft", None)
        return None if v is None else float(v)
    except Exception:                                   # noqa: BLE001 - no G7e, no stop
        return None


def _dpc_normal_pool_m(dam, st, dam_xy=None, crs=None):
    """G7e's normal pool (m, DEM datum) or None: after the datum conversion (the run's, or the
    same conversion on copies when it has not run yet: _dpc_converted_pool_ft), never a local
    datum (under 500 ft)."""
    fl = getattr(st, "flood", None)
    npft = getattr(fl, "normal_pool_ft", None) if fl is not None else None
    done = getattr(dam, "_vdatum_done", False) or \
        getattr(st, "vertical_datum", None) is not None
    if npft is not None and not done and not getattr(fl, "_vdatum_done", False):
        npft = _dpc_converted_pool_ft(dam, st, dam_xy, crs)
        done = True
    elif npft is not None and getattr(fl, "_vdatum_done", False):
        done = True
    if npft is None:
        npft = getattr(dam, "normal_pool_ft", None)
    try:
        if npft is not None and done and float(npft) > 500.0:
            return float(npft) * FT
    except (TypeError, ValueError):
        pass
    return None


def _dpc_parts(sv, h_m):
    """The on-crest parts of the found line for the crest raise (critique 6: a spillway notch or
    a low saddle on the line is not raised to the top of dam)."""
    emb = sv["emb"]
    g2 = sv["g2"]
    return dpc.on_crest_parts(
        emb["line"], lambda x, y: g2.sample_bilinear(np.asarray(x), np.asarray(y)),
        emb["crest_z_m"], dpc.end_tol_m(h_m))


_UNSET = object()


def _dpc_compute(dam, st, dam_xy, terrain_src, cs, mode, native, npool=_UNSET):
    """The check itself (reads, survey, replay, decision, V): the record with its private
    parts (_line, _parts, _moved_xy, _mid_xy). `npool`: G7e's normal pool (m) as the caller
    worked it out (_dpc_normal_pool_m), else worked out here. V runs on a move and, in warn
    mode, on an embankment that passed every gate (it would move only when V passes)."""
    t0 = time.time()
    h_m = float(dam.dam_height_ft) * FT
    sa = getattr(dam, "surface_area_top_ac", None)
    g2, g4, how = dpc.read_grids(terrain_src, dam_xy)
    sv = dpc.survey(g2, g4, dam_xy, h_m, sa)
    rp = _dpc_replay(dam, st, dam_xy, terrain_src, cs)
    sv["inflow"] = dpc.inflow_facts(sv, rp.get("inflow_xy"))
    cl = getattr(dam, "crest_length_ft", None)
    if npool is _UNSET:
        npool = _dpc_normal_pool_m(dam, st, dam_xy)
    dec = dpc.decide(sv, rp, h_m, sa_ac=sa, crest_length_m=(float(cl) * FT if cl else None),
                     normal_pool_m=npool, others=getattr(st, "dam_point_others", None),
                     other_lines=getattr(st, "dam_point_lines", None), mode=mode)
    ver = None
    moved_xy = None
    outcome = dec["outcome"]
    if outcome == "move" or dec.get("would_move"):
        # warn mode (review 2026-11-17): "would move" only when V passes as well
        ver = _dpc_verify(dam, st, sv, terrain_src, cs, h_m)
        if ver.get("ok"):
            if outcome == "move":
                outcome = "moved"
                moved_xy = ver["_xy"]
        elif dec.get("centre_snap"):
            # 3.20.13 C1: a point on the embankment stays where it is when V fails (a note)
            outcome = "kept"
            dec["kept_why"] = "on the embankment ({:.0f} m from its centre; not moved there: " \
                "{})".format(dec.get("centre_m") or 0.0, ver.get("why", "") or dpc.GATE_TEXT["V"])
            dec["gates_failed"].append(("V", "{}: {}".format(dpc.GATE_TEXT["V"],
                                                             ver.get("why", ""))))
            dec["triggers"] = []
        else:
            outcome = "review"
            dec["warn"] = True
            dec["would_move"] = False
            dec["gates_failed"].append(("V", "{}: {}".format(dpc.GATE_TEXT["V"],
                                                             ver.get("why", ""))))
    rec = dpc.record(outcome, mode, dam_xy, sv=sv, rp=rp, dec=dec,
                     verify=None if ver is None else {k: v for k, v in ver.items()
                                                      if not k.startswith("_")},
                     moved_xy=moved_xy, seconds=time.time() - t0, native_cell=native,
                     resampling=how, sa_ac=sa)
    rec["_warn"] = bool(dec.get("warn"))
    emb = sv.get("emb")
    if emb is not None and emb.get("line"):
        rec["_line"] = [tuple(p) for p in emb["line"]]
        if outcome == "moved":
            rec["_parts"] = _dpc_parts(sv, h_m)
            L = mcmod.line_length(emb["line"])
            rec["_mid_xy"] = tuple(mcmod.point_at(emb["line"], 0.5 * L)[0])
            rec["_moved_xy"] = moved_xy
            rec["_midcrest_ft"] = ver["midcrest_ft"]
            rec["_ds_dir"] = _dpc_ds(sv)
    return rec


def _write_found_line(rec, out_folder, crs, log):
    """inputs/dam_line_found.geojson in the dam folder (critique 17), or ""."""
    feat = dpc.found_line_geojson(rec)
    if feat is None or not out_folder:
        return ""
    try:
        from . import products
        from .nd_data import INPUT_SUBFOLDER
        d = os.path.join(out_folder, INPUT_SUBFOLDER)
        os.makedirs(d, exist_ok=True)
        return products.write_geojson(os.path.join(d, dpc.FOUND_LINE_FILE), [feat], crs=crs)
    except Exception as e:                                   # noqa: BLE001 - an extra
        log("Dam point check: the found line was not written: {}: {}".format(
            type(e).__name__, e))
        return ""


def _dam_point_check(dam, st, dam_xy, inflow_xy, terrain_src, cs, report, warnings, log,
                     out_folder=None, crs=None):
    """3.20.11: the dam point checked on the run's DEM (core/dam_point_check.py) before it is
    used. `terrain_src` is the source before the DEM edits (the run's raw_terrain; preview's
    unedited source). On a move: dam.crest_line_xy is the found line (the run then follows the
    dam-line path exactly as for a user dam line), dam._point_original the point given, a DEM
    top of dam (dam._top_from_dem) is cleared for the mid-crest top, and the line's midpoint is
    returned (place_midcrest then puts the point at mid-crest). Otherwise the point is returned
    as given. The result is kept on the dam (reruns of the same dam reuse it, no reads) and in a
    cache by dam, point and DEM stamp (preview and the run agree). Never stops a run: an error
    is recorded and the point is used as given."""
    mode, msrc = _dam_point_mode(st)
    prev = getattr(dam, "_point_check", None)
    if prev is not None:
        rec = prev
        log("Dam point check: the result for this dam is reused ({})".format(rec.get("outcome")))
    else:
        native = terrain_native_cell(terrain_src)
        ok, why = dpc.should_check(dam, st, inflow_xy, native, mode=mode)
        if not ok:
            rec = dpc.record("skipped", mode, dam_xy, skipped_because=why)
            rec["mode_source"] = msrc
            report["dam_point_check"] = dpc.public(rec)
            log(dpc.log_line(rec))
            return dam_xy
        key = rec = None
        npool = _UNSET
        try:
            # everything the decision reads besides the DEM (review 2026-11-17): the normal
            # pool of G7e, the other dams and crest lines of G7c, the toe band settings of V
            npool = _dpc_normal_pool_m(dam, st, dam_xy,
                                       crs or getattr(terrain_src, "work_srs", None))
            key = dpc.cache_key(dam, dam_xy, terrain_src, extra=(
                mode, round(float(cs), 3),
                None if npool is None else round(npool, 3),
                getattr(st, "inflow_max_from_dam_m", None),
                repr(getattr(st, "inflow_toe_band_m", None)),
                getattr(st, "inflow_toe_cell_m", None),
                getattr(st, "inflow_toe_min_outer_m", None),
                getattr(st, "inflow_toe_ds_slope_h", None), getattr(dam, "ds_slope_h", None),
                getattr(dam, "dwr_ds_slope_h", None),
                repr(getattr(st, "dam_point_others", None)),
                repr(getattr(st, "dam_point_lines", None))))
            rec = dpc.cache_get(key)
        except lfmod.Cancelled:
            raise
        except Exception as e:                           # noqa: BLE001 - no cache, no stop
            log("Dam point check: no cache ({}: {})".format(type(e).__name__, e))
            key = rec = None
        if rec is not None:
            rec = copy.deepcopy(rec)
            log("Dam point check: the result of this dam's earlier check (same point and DEM) "
                "is used")
        else:
            try:
                rec = _dpc_compute(dam, st, dam_xy, terrain_src, cs, mode, native,
                                   npool=npool)
                if rec.get("outcome") != "error":
                    dpc.cache_put(key, copy.deepcopy(rec))
            except lfmod.Cancelled:
                raise
            except Exception as e:                       # noqa: BLE001 - never stop the run
                rec = dpc.record("error", mode, dam_xy,
                                 error="{}: {}".format(type(e).__name__, e))
        rec["mode_source"] = msrc
        if rec.get("outcome") == "moved":
            if not getattr(dam, "_point_original", None):
                dam._point_original = (float(dam_xy[0]), float(dam_xy[1]))
            dam.crest_line_xy = list(rec["_line"])
            dam._crest_line_source = dpc.FOUND_LINE_SOURCE
            dam._crest_raise_parts = [list(p) for p in rec.get("_parts") or []]
            dam._dpc_ds_dir = rec.get("_ds_dir")
            if getattr(dam, "_top_from_dem", False):
                dam.top_of_dam_ft = None         # the mid-crest top, not the fill at the point
        dam._point_check = rec
        if out_folder and rec.get("outcome") in ("moved", "review") and rec.get("_line"):
            p = _write_found_line(rec, out_folder, crs, log)
            if p:
                rec["found_line_file"] = os.path.join("inputs", dpc.FOUND_LINE_FILE)
    report["dam_point_check"] = dpc.public(rec)
    log(dpc.log_line(rec))
    o = rec.get("outcome")
    if o == "moved":
        msg = dpc.warning_text(rec)
        if msg not in warnings:
            warnings.insert(0, msg)
        return rec["_mid_xy"]
    if o == "review" and rec.get("_warn"):
        msg = dpc.review_text(rec)
        if msg not in warnings:
            warnings.append(msg)
    return dam_xy


def precheck_dam_point(dam, st, dam_xy, inflow_xy, terrain_src, out_folder=None, crs=None,
                       log=None):
    """3.20.11 (review 2026-11-17): the dam point check before a caller uses a top of dam it
    filled from the DEM at the point (the single-dam tool's solve gate, the cascade's overtop
    routing and WSE trigger, the preview). On a move the top becomes the mid-crest top of the
    found line (still marked dam._top_from_dem), so the caller's decision and the run agree;
    run_dam then reuses the result on the dam (no second read). `terrain_src` is the source
    run_dam gets (unedited). The record, or None (a proposed dam). Never raises."""
    if getattr(st, "proposed", None):
        return None
    try:
        _dam_point_check(dam, st, dam_xy, inflow_xy, terrain_src, st.cell_size_m, {}, [],
                         log or _quiet, out_folder=out_folder, crs=crs)
    except Exception as e:                                   # noqa: BLE001 - never stop
        (log or _quiet)("Dam point check: not done ({}: {})".format(type(e).__name__, e))
        return None
    rec = getattr(dam, "_point_check", None)
    if rec is not None and rec.get("outcome") == "moved" and \
            rec.get("_midcrest_ft") is not None and \
            (dam.top_of_dam_ft is None or getattr(dam, "_top_from_dem", False)):
        dam.top_of_dam_ft = float(rec["_midcrest_ft"])
        dam._top_from_dem = True
    return rec


def _crest_raise_lines(dam, half_m=0.0):
    """The line(s) lisflood.raise_crest burns to the top of dam: the dam line, or (3.20.11,
    critique 6) only the on-crest parts of a line the dam point check found, each cut back by
    half_m (the burn's half-width) where it meets a gap, so a spillway notch or a low saddle on
    it stays open; [None] without a line (the point fallback)."""
    parts = getattr(dam, "_crest_raise_parts", None)
    if parts and getattr(dam, "_crest_line_source", None) == dpc.FOUND_LINE_SOURCE:
        parts = [p for p in parts if p and len(p) >= 2]
        if half_m and getattr(dam, "crest_line_xy", None):
            parts = dpc.trim_parts(parts, dam.crest_line_xy, half_m)
        return parts                       # [] (nothing on the crest): nothing is raised
    return [getattr(dam, "crest_line_xy", None)]


def _breach_crest_lines(dam, st, half_m=0.0):
    """Crest line(s) for a breach lowered into the terrain. The dam's own line when it has
    one (including a line trimmed around a spillway). A batch CREST_LINE (st.midcrest_line)
    stands in only when the dam has no line. The ordinary crest raise does not call this,
    so a run with the option off is unchanged."""
    lines = _crest_raise_lines(dam, half_m)
    if any(ln and len(ln) >= 2 for ln in lines) or lines == []:
        return lines
    mid = getattr(st, "midcrest_line", None)
    if mid and len(mid) >= 2:
        return [mid]
    return lines


def _notch_this_pass(tag, tb_on):
    """True when this pass cuts the notch. The no-breach baseline (tag "_base") stays intact
    even when breach-inside-the-terrain is on."""
    return bool(tb_on) and tag != "_base"


def _stage_notch_pass(dem, dam, st, dam_xy, inflow_xy, tb_geom, start_fn, warnings=None,
                      log=None):
    """A pass that cuts the notch (breach inside the terrain on, not the baseline): the crest
    goes up first, along the breach crest line(s), then the notch and the full reservoir are
    staged. start_fn() is the pass's ordinary start depth, taken after the raise. Returns
    (initial depth, terrain-breach spec). warnings / log: the crest-raised note (fresh runs
    only; a resume does not repeat it)."""
    from . import terrain_breach as tbmod
    lines = _breach_crest_lines(dam, st, max(12.0, dem.dx) / 2.0)
    top_m = (dam.top_of_dam_ft * FT) if getattr(dam, "top_of_dam_ft", None) else None
    if top_m and getattr(st, "raise_crest", False):
        nraise = 0
        for ln in lines:
            nraise += lfmod.raise_crest(
                dem, dam_xy, inflow_xy, top_m,
                length_m=(dam.crest_length_ft or 400.0) * FT, line_xy=ln)
        how = ("along the dam line" if any(ln and len(ln) >= 2 for ln in lines)
               else "at the crest point")
        if warnings is not None and add_crest_raised_warning(warnings, nraise, how) and log:
            log(warnings[-1])
    if tb_geom is None:
        raise brmod.BreachInputError(
            "Breach inside the terrain has no crest geometry for this pass. Turn it off.")
    tb_spec, tb_depth = tbmod.stage(dem, tb_geom, lines)
    return tbmod.add_depth(dem, start_fn(), tb_depth), tb_spec


def _raise_crest_after_start(dem, dam, st, tb_on, dam_xy, inflow_xy, warnings=None, log=None):
    """The crest raise of a pass that cuts no notch, made after its start depth. Option off:
    on the dam's own line, exactly as before the option existed. Option on (only the no-breach
    baseline gets here): on the same line(s) as the notch, a batch crest line when the dam has
    none, so the baseline dam is the breach pass's dam before the cut."""
    top_m = (dam.top_of_dam_ft * FT) if getattr(dam, "top_of_dam_ft", None) else None
    if not (top_m and getattr(st, "raise_crest", False)):
        return
    half = max(12.0, dem.dx) / 2.0
    lines = _crest_raise_lines(dam, half) if not tb_on else _breach_crest_lines(dam, st, half)
    nraise = 0
    for ln in lines:
        nraise += lfmod.raise_crest(
            dem, dam_xy, inflow_xy, top_m,
            length_m=(dam.crest_length_ft or 400.0) * FT, line_xy=ln)
    if warnings is not None and lines == [None] and inflow_xy is not None and \
            tuple(dam_xy) == tuple(inflow_xy):
        warnings.append("The crest was not raised to the top of dam in the model grid: the breach "
                        "inflow point is the dam point and there is no dam line, so the wall has "
                        "no direction. Give a dam line, or an inflow point below the dam.")
    if not tb_on:
        how = "along the dam line" if getattr(dam, "crest_line_xy", None) else "at the crest point"
    else:
        how = ("along the dam line" if any(ln and len(ln) >= 2 for ln in lines)
               else "at the crest point")
    if warnings is not None and add_crest_raised_warning(warnings, nraise, how) and log:
        log(warnings[-1])


def hecras_dam_xy(res, given_xy):
    """3.20.11 (critique 7): the dam point for the HEC-RAS stage and the final products of a
    finished run: the modelled (mid-crest) point when the dam point check moved it, else the
    point the caller gave (unchanged for every other dam)."""
    m = getattr(res, "modelled_dam_xy", None)
    return (float(m[0]), float(m[1])) if m is not None else given_xy


def _inventory_bridges(st):
    """The NBI / NDDOT bridges of the culvert inventory as crestburn.bridge_points dicts, the span
    the whole opening: the structure length, else spans x span (none recorded: no span). Left out:
    one over a road or railway only (the bank under it is solid); one that a structure of the run
    is named for (Hazard's "NBI <number> (...)": the user's line says where it is, and the road at
    the inventory's place is solid), with the other inventory's record of it; and one with a
    modelled user culvert at it (half its opening + INVENTORY_SNAP_M): the user's culvert wins."""
    from . import culvert_guess as _cg
    from . import hecras_bridges as _hbr
    names = [str(getattr(s, "name", "") or "") for s in getattr(st, "structures", None) or []]
    users = [u for u in getattr(st, "user_culverts", None) or []
             if u.get("kind") == "culvert" and u.get("span_ft")] if getattr(
                 st, "culvert_burn_matched", False) else []

    def near(a, b, m):
        return math.hypot(float(a["x"]) - b["x"], float(a["y"]) - b["y"]) <= m

    def named(b):
        rx = r"{} 0*{}( \(|$)".format(re.escape(b["source"]), re.escape(b["id"]))
        return b["id"] and any(re.match(rx, n) for n in names)

    brs = _hbr.report_records(r for r in getattr(st, "culvert_inventory", None) or []
                              if not r.get("over_land"))
    gone = [b for b in brs if named(b)]
    out = []
    for b in brs:
        span = b["length_ft"] or (_hbr.opening_ft(b) or (None,))[0]
        if b in gone or any(g["source"] != b["source"] and near(g, b, _cg.CROSSING_MERGE_M)
                            for g in gone) or any(
                near(u, b, 0.5 * FT * (span or 0.0) + _cg.INVENTORY_SNAP_M) for u in users):
            continue
        out.append({"kind": "bridge", "x": b["x"], "y": b["y"], "span_ft": span})
    return out


def _bridge_points(st):
    """(x, y, half span m) of the bridges the crest burn leaves open: the run's bridge
    structures (the middle of each line) and the inventory's bridges."""
    pts = crestburn.bridge_points(_inventory_bridges(st))
    # 3.138.0: SARP / USGS crossing points typed bridge stay open too
    from . import culvert_guess as _cg
    pts += crestburn.bridge_points(_cg.bridge_crossings(
        _cg.split_crossings(getattr(st, "culvert_inventory", None) or [])[1]))
    for s in getattr(st, "structures", None) or []:
        try:
            if s.kind != structmod.KIND_BRIDGE:
                continue
            ln = np.asarray(s.line, dtype=float)
            mid = ln.mean(axis=0)
            pts.append((float(mid[0]), float(mid[1]), max(float(s.width_m or 0.0) *
                                                          max(int(s.barrels or 1), 1),
                                                          float(np.hypot(*(ln[-1] - ln[0])))
                                                          if len(ln) > 1 else 0.0) / 2.0))
        except (TypeError, ValueError, AttributeError):
            continue
    return pts


def _crest_burn_setup(st, terrain_src, writer, report, log, cancel):
    """3.15.0: the CrestBurnTerrain wrapper for this run, or None (off, or no lines). Records
    report["crest_burn"] either way when the burn is on. 3.195.0: without a 1 m source the
    wrapper is still made, with `fine` None (it leaves the DEM as it is): a flood loaded from a
    checkpoint may have run on raised roads. _crest_burn_report writes what the flood ran on."""
    if not getattr(st, "crest_burn", False):
        return None
    lines = list(getattr(st, "crest_burn_lines", None) or []) or (
        list(getattr(st, "road_lines", None) or []) + list(getattr(st, "rail_lines", None) or []))
    entry = {"on": True, "lines": len(lines)}
    report["crest_burn"] = entry
    if not lines:
        entry["applied"] = False
        entry["why"] = "no road or rail lines were given (Roads / Railways layers)"
        log("Crest burn: no road or rail lines; the DEM is used as it is.")
        return None
    work = getattr(writer, "work_srs", None) or getattr(terrain_src, "work_srs", None)
    try:
        fine, note = crestburn.pick_source(
            getattr(st, "crest_burn_dem", "") or "", terrain_src, work,
            getattr(st, "crest_burn_data_folder", "") or "",
            getattr(st, "crest_burn_http", None), cancel, log,
            allow_download=getattr(st, "crest_burn_download", True))
    except Exception as e:                                         # noqa - never stop the run
        fine, note = None, "{}: {}".format(type(e).__name__, e)
    entry["source"] = note
    if fine is None:
        log("Crest burn: not applied, {}".format(note))
    else:
        log("Crest burn: {} road / rail line(s); 1 m crests from {}".format(len(lines), note))
    return crestburn.CrestBurnTerrain(terrain_src, lines, fine, log, why=note)


CREST_BURN_OFF = "Crest burn is on but was not applied"


def _flood_deck(model_dir):
    """The model ground the finished breach flood's engine read, or None: not kept, or written
    after the flood's results (by a later pass that was stopped)."""
    wd = os.path.join(model_dir, "lisflood")
    deck = os.path.join(wd, "run.dem.asc")
    try:
        if os.path.getmtime(deck) > os.path.getmtime(os.path.join(wd, "results", "run.max")):
            return None
        return Grid.read_asc(deck).data
    except (OSError, ValueError, KeyError, IndexError):
        return None


def _crest_burn_checkpoint(state, burner, cs, model_dir, unburned):
    """3.195.0: a resumed run. The run key does not say where the 1 m ground came from or whether
    it could be read, so the flood in the checkpoint may have run without the raised roads this
    run would give it (the tiles could not be downloaded, there was no data folder). The flood is
    kept, with its own ground: its water levels and any stage still to run (the no-breach flood,
    ANUGA) stand on that ground, and _crest_burn_report tells what it has and what it lacks.
    unburned(bounds): the engine's ground as it would be without the burn, before and after the
    dam crest is raised."""
    had = crestburn.unpack_ground(state.get("crest_burn"))
    if had is not None:
        burner.restore(had)
    elif state.get("lisflood_done"):
        # this saved warning says there was no 1 m source: at the flood, or only at a pass
        # before it or a Resume after it, so the deck counts first
        off = any(w.startswith(CREST_BURN_OFF) for w in state.get("warnings") or [])
        bounds = tuple(state.get("final_bounds"))
        with burner.paused():
            edited, bare = unburned(bounds)
        burner.recover(bounds, cs, _flood_deck(model_dir), edited, bare, off)


def _anuga_bed(dem_for, burner, state, run):
    """elevation_read of the ANUGA run in the folder `run`. 3.195.0: road cells its terrain has
    no 1 m ground for are noted in the checkpoint before that run starts, because a resumed run,
    and one that takes over from a session closed meanwhile, does not read the terrain again.
    The bed is the last terrain read, in blocks; crest profiles, read before it, can overlap."""
    roads = {}            # cell size -> {where a road cell is: why it has no 1 m ground, or ""}

    def read(bounds, cell):
        g = dem_for("anuga", bounds, cell)
        ground = burner.ground(g) if burner is not None else None
        seen = roads.setdefault(cell, {})
        if ground is not None and "road" in ground:
            row, col = np.divmod(ground["road"], g.data.shape[1])
            why = np.where(np.isin(ground["road"], ground["gaps"]),
                           ground["error"] or ground["source"], "")
            seen.update(zip(zip(np.rint(g.x0 / cell + col), np.rint(g.y0 / cell - row)),
                            why.tolist()))
        lacks = [w for w in seen.values() if w]
        note = [len(lacks), len(seen), lacks[0]] if lacks else ""
        gaps = dict(state.data.get("anuga_road_gaps") or {})
        if gaps.get(run, "") != note:
            gaps[run] = note
            state.save(anuga_road_gaps=gaps)
        return g
    return read


def _crest_burn_report(report, summary, warnings, burner, anuga_gaps=None):
    """3.195.0: report["crest_burn"], the summary line and the warning, from the ground the flood
    ran on (burner.flood) and never from a later read. The warning goes first: the dashboard and
    the hazard gate show only the first ones. anuga_gaps: {ANUGA run: [road cells its terrain has
    no 1 m ground for, all its road cells, why], or ""} (_anuga_bed)."""
    cbr = report.setdefault("crest_burn", {})
    cbr["by_cell_m"] = {"{:g}".format(k): v for k, v in sorted(burner.stats.items())}
    if burner.errors:
        cbr["errors"] = list(burner.errors)
    sources = [s for s in (burner.fine, getattr(burner.fine, "fallback", None))
               if getattr(s, "fetched", None) is not None]
    if sources:
        cbr["tiles_downloaded"] = sum(s.fetched for s in sources)
        cbr["tiles_cached"] = sum(getattr(s, "cached", 0) for s in sources)
    ground = burner.flood
    s = ground["stats"] if ground else {}
    if not s.get("needed"):
        cbr["applied"] = False
        cbr["why"] = ("there is no road or rail cell to raise in the flood's domain" if ground else
                      "the model cells are finer than {:g} m".format(crestburn.MIN_CELL_M))
        return
    spread = "keep the cell-averaged DEM, which on flat ground lets the flood spread over them."
    if burner.unknown:
        cbr["applied"] = None
        cbr["why"] = "the flood was made before Runner 3.195.0, and " + burner.unknown
        summary["crest_burn"] = "not known: " + cbr["why"]
        warnings.insert(0, "Crest burn is on, but it is not known whether this flood has raised "
                           "roads: {}. Run the dam again with Resume off to be sure.".format(
                               cbr["why"]))
        return
    needed, missing, over = s["needed"], s["fine_missing"], s["skipped_over_max"]
    cbr["source"] = ground["source"] or cbr.get("source", "")
    cbr["cells_checked"] = needed
    cbr["cells_without_1m_ground"] = missing
    cbr["cells_over_max_raise"] = over
    cbr["cells_from_3dep_fallback"] = s["from_fallback"]
    why = ""
    if missing == needed:
        why = ground["error"] or (
            "{} has no usable ground at the roads and railways (none, or more than {:g} m below the "
            "model's ground: check its elevation unit)".format(
                cbr["source"], crestburn.MAX_RAISE_M))
    elif not s["raised"] and 2 * over > needed - missing:
        why = ("{} stands more than {:g} m above the model's ground at {:,} of {:,} road and rail "
               "cells, so its elevation unit is probably wrong".format(
                   cbr["source"], crestburn.MAX_RAISE_M, over, needed - missing))
    cbr["applied"] = not why
    if why:
        cbr["why"] = why
        summary["crest_burn"] = "not applied: " + why
        warnings.insert(0, "{}: {}. Road and rail embankments {} Run the dam again with Resume "
                           "off once that is put right.".format(CREST_BURN_OFF, why, spread))
        return
    cbr["raised_cells"] = s["raised"]
    cbr["mean_raise_ft"] = round(s["mean_raise_m"] / FT, 2)
    summary["crest_burn"] = "{} road / rail cells raised {:.1f} ft on average ({})".format(
        s["raised"], s["mean_raise_m"] / FT, cbr["source"])
    anuga = max([g for g in (anuga_gaps or {}).values() if g], default=None)
    if anuga:
        cbr["anuga_terrain_without_1m_ground"] = "{} of {} cells: {}".format(*anuga)
        anuga = "{:,} of the {:,} road and rail cells of the finer terrain ANUGA reads ({})".format(
            *anuga)
    if missing:
        summary["crest_burn"] += "; no usable 1 m ground for {} of {}".format(missing, needed)
        warnings.insert(0, "Crest burn: there was no usable 1 m ground for {:,} of the {:,} road "
                           "and rail cells ({}). Embankments in those cells {} Run the dam again "
                           "with Resume off once there is 1 m ground for them.{}".format(
                               missing, needed, ground["error"] or cbr["source"], spread,
                               " There was none either for {}.".format(anuga) if anuga else ""))
    elif anuga:
        warnings.insert(0, "Crest burn: the flood has its raised roads, but there was no usable "
                           "1 m ground for {}. Embankments in those cells keep the averaged DEM "
                           "there.".format(anuga))


def _plan_copy(plan):
    out = dict(plan)
    out["bounds"] = tuple(plan["bounds"])
    out["inflow_xy"] = tuple(plan["inflow_xy"])
    out["path"] = [tuple(q) for q in plan["path"]]
    return out


def _read_report(res):
    try:
        with open(res.report_json, encoding="utf-8") as f:
            return json.load(f)
    except Exception:                                              # noqa
        return {}


def _wet_csi(a, b, thr_m):
    """CSI of two depth arrays on grids of the same bounds; the finer one is aggregated (a cell
    of the coarse grid is wet when any finer cell inside it is)."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if a.shape[0] > b.shape[0]:
        a, b = b, a
    k = int(round(b.shape[0] / float(a.shape[0])))
    if k < 1 or a.shape[0] * k != b.shape[0] or a.shape[1] * k != b.shape[1]:
        return None
    wa = np.isfinite(a) & (a >= thr_m)
    wb = (np.isfinite(b) & (b >= thr_m)).reshape(a.shape[0], k, a.shape[1], k).any(axis=(1, 3))
    hit = float((wa & wb).sum())
    den = hit + float((wa & ~wb).sum()) + float((~wa & wb).sum())
    return round(hit / den, 3) if den else None


def grid_refine_wanted(st):
    """3.15.0: True when this run may be repeated at a finer cell (see GRID_REFINE_CELL_M)."""
    return (bool(getattr(st, "grid_refine", False)) and st.fixed_plan is None
            and st.cell_size_m > getattr(st, "grid_refine_cell_m", GRID_REFINE_CELL_M)
            and st.cell_size_m > GRID_SPREAD_WARN_CELL_M)


def run_dam(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy=None,
            progress=None, log=None, cancel=None):
    """One breach run into `out_folder`, which the run claims first (core/runlock.py, audit
    2026-11-20): a second driver of the same dam folder (another QGIS session, a batch) stops with
    runlock.RunClaimError naming this run, instead of overwriting its checkpoints and reports.
    The same thread may claim a folder it holds (refine, sensitivity, nested). See _run_dam_claimed."""
    from . import runlock
    with runlock.claim(out_folder, "Runner flood run"):
        t0 = time.time()
        started = datetime.datetime.now().isoformat(timespec="seconds")
        try:
            res = _run_dam_claimed(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy,
                                   progress, log, cancel)
        except BaseException as e:
            _manifest_run_end(out_folder, dam, dam_xy, st, t0, started, error=e)
            raise
        _manifest_run_end(out_folder, dam, dam_xy, st, t0, started, res=res)
        return res


def _manifest_run_end(out_folder, dam, dam_xy, st, t0, started, res=None, error=None):
    """3.123.0: how the run ended, in run_manifest.json (provenance.run_block: start, end, wall
    time, status). A finished run stamps the manifest it wrote; a run that failed or was
    cancelled stamps the manifest it wrote itself, else writes one with no outputs (the
    previous manifest kept as provenance.PREVIOUS_NAME). Never raises: the manifest is an extra."""
    try:
        from . import provenance
        path = os.path.join(out_folder, MODEL_FOLDER, provenance.MANIFEST_NAME)
        if error is None:
            mp = getattr(res, "manifest", None) or ""
            if mp and os.path.isfile(mp):
                provenance.stamp_run(mp, provenance.run_block(started, t0, provenance.RUN_OK))
            return
        cancelled = isinstance(error, (lfmod.Cancelled, KeyboardInterrupt))
        run = provenance.run_block(
            started, t0, provenance.RUN_CANCELLED if cancelled else provenance.RUN_FAILED,
            error="{}: {}".format(type(error).__name__, error))
        try:
            mine = os.path.getmtime(path) >= t0       # written by this run (steep FV1, refine)
        except OSError:
            mine = False
        if mine:
            provenance.stamp_run(path, run)
            return
        if not os.path.isdir(os.path.dirname(path)):
            return                                   # the run stopped before it made its folder
        settings = None
        try:
            settings = st.as_dict()
        except Exception:                                        # noqa
            pass
        provenance.write_failure_manifest(
            path, "ND Dam Breach Runner " + VERSION, settings,
            brmod.dam_to_dict(dam) if dam is not None else None, dam_xy,
            getattr(st, "input_files", None), getattr(st, "lisflood_exe", ""),
            getattr(st, "anuga_python", ""), run, effective=_manifest_effective({}, {}, st))
    except Exception:                                            # noqa - never fail a run here
        pass


STEEP_FV1_MARKER = "steep_fv1.json"     # in the model folder: the FV1 run of a flagged dam


def steep_fv1_wanted(st):
    """3.112.0: True when a flagged ACC fast-flow check sends this run to Boann FV1
    (_steep_fv1_rerun): the setting is on, the engine is Boann ACC or sub-grid local inertial
    with the ACC solver and no sub-grid channels, and the run is not a fixed-plan case
    (sensitivity, nested, convergence), a near-dam refine run or already the FV1 run."""
    return (bool(getattr(st, "steep_fv1", False)) and st.fixed_plan is None
            and getattr(st, "seed_plan", None) is None
            and not getattr(st, "near_dam_fv1", False)
            and not getattr(st, "lisflood_sgc", False)
            and getattr(st, "lisflood_solver", lfmod.SOLVER_ACC) == lfmod.SOLVER_ACC
            and lfmod.steep_fv1_engine(st.lisflood_exe) is not None)


def _steep_fv1_key(dam, dam_xy, st, inflow_xy):
    """What the first (ACC) run of a dam is known by in STEEP_FV1_MARKER. It is taken before the
    run starts, so from the settings as they were given (the checkpoint key of _run_dam_once is
    taken later, after the bridge and invert checks have had their say)."""
    given = key_settings(st)
    ek = engine_key(st)                     # 3.114.0: the engine's CFL and Boann version too
    return _hash(brmod.dam_to_dict(dam) if dam is not None else None, dam_xy, given, inflow_xy,
                 *([ek] if ek else []))


def _steep_fv1_settings(st, seed, cell_m, resume=False):
    """The settings of the FV1 run of a flagged dam: Boann FV1 on cell_m cells, starting on the
    first run's domain and clock (seed), everything else the caller's. The ACC-only knobs (CFL,
    theta, sub-grid factor and weighting, inflow-aware step, this computer's measured ACC speed)
    are left at the FV1 engine's own."""
    import copy
    st2 = copy.copy(st)
    st2.lisflood_exe = lfmod.GPU_FV_EXE
    st2.cell_size_m = float(cell_m)
    st2.seed_plan = {"bounds": tuple(float(v) for v in seed["bounds"]),
                     "sim_time": float(seed["sim_time"])}
    st2.fixed_plan = None
    st2.steep_fv1 = False
    st2.grid_refine = False
    st2.resume = bool(resume)
    st2.user_cfl = None
    st2.user_theta = None
    st2.user_subgrid_r = None
    st2.user_subgrid_upwind = False
    st2.lisflood_rate = None
    return st2


def _steep_fv1_text(entry):
    tr = entry.get("trigger") or {}
    return ("FV1 used automatically: the {} run on {:g} m cells showed fast, steep flow on its "
            "main flow path ({:.0f} % of it peaks at a Froude number of {:g} or more), where ACC "
            "(local inertial) holds too little water and arrives early downstream. The dam was "
            "run again with Boann FV1 (shock-capturing, gpu-fv) on {:g} m cells and THAT run is "
            "the record ({:,.0f} ac over the arrival depth against {:,.0f} ac). The first run's "
            "report is kept as {}. Turn this off with the steep_fv1 setting.".format(
                entry.get("first_engine", "ACC"), entry.get("first_cell_m", 0.0),
                100.0 * float(tr.get("share", 0.0)), lfmod.FAST_FLOW_FROUDE,
                entry.get("record_cell_m", 0.0),
                entry.get("record_flooded_acres_over_arrival_depth") or 0,
                entry.get("first_flooded_acres_over_arrival_depth") or 0,
                MODEL_FOLDER + "/" + entry["first_report"] if entry.get("first_report")
                else "(not kept: it could not be copied)"))


def _steep_fv1_finish(res2, entry):
    entry = dict(entry)
    entry["record_flooded_acres_over_arrival_depth"] = \
        (res2.summary or {}).get("flooded_acres_over_arrival_depth")
    _amend_report_key(res2, "steep_fv1", entry, [_steep_fv1_text(entry)],
                      "{} at {:g} m re-run with Boann FV1 at {:g} m (record)".format(
                          entry.get("first_engine", "ACC"), entry.get("first_cell_m", 0.0),
                          entry.get("record_cell_m", 0.0)))
    return res2


def _steep_fv1_resume(key, dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy,
                      progress, log, cancel):
    """A resumed run whose FV1 run had already started (STEEP_FV1_MARKER of the same dam and
    settings) goes on with that FV1 run from its checkpoint instead of running ACC again (whose
    checkpoint the FV1 run replaced). None when there is nothing to pick up."""
    if not st.resume:
        return None
    try:
        with open(os.path.join(out_folder, MODEL_FOLDER, STEEP_FV1_MARKER),
                  encoding="utf-8") as f:
            mk = json.load(f)
    except (OSError, ValueError):
        return None
    try:
        if mk.get("key") != key:
            return None
        st2 = _steep_fv1_settings(st, mk["seed"], mk["entry"]["record_cell_m"], resume=True)
    except (KeyError, TypeError, ValueError):
        return None
    log("Resuming the Boann FV1 run of this dam (its first run was flagged by the ACC fast-flow "
        "check; {})".format(STEEP_FV1_MARKER))
    res2 = _run_dam_once(dam, dam_xy, st2, terrain_src, writer, out_folder, inflow_xy, progress,
                         log, cancel)
    return _steep_fv1_finish(res2, mk["entry"])


def _steep_fv1_rerun(res, key, dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy,
                     progress, log, cancel):
    """3.112.0: when the finished run's ACC fast-flow check is flagged (report["acc_fast_flow"],
    lisflood.fast_flow_check) and steep_fv1_wanted(st), the dam is run again with Boann FV1 on
    st.steep_fv1_cell_m cells (the run's own cell when that is coarser): the run a user would
    get by choosing gpu-fv and that cell, except that it starts on the first run's domain and
    clock - both may still grow, since FV1 holds more water in the steep reach and arrives later. That run replaces the first run's rasters in
    the dam folder as the record; the first run's report is kept as
    <model folder>/acc_<cell>m_run_report.json. An FV1 run that fails leaves the first run as the record,
    with a warning."""
    if getattr(res, "plan", None) is None:
        return res
    rep = _read_report(res)
    ff = rep.get("acc_fast_flow") or {}
    if not ff.get("flagged"):
        return res
    import shutil
    cs = float((rep.get("settings") or {}).get("cell_size_m") or st.cell_size_m)
    cell = max(cs, float(getattr(st, "steep_fv1_cell_m", 0.0) or lfmod.STEEP_FV1_CELL_M))
    model_dir = os.path.join(out_folder, MODEL_FOLDER)
    first_json = os.path.join(model_dir, "acc_{:g}m_run_report.json".format(cs))
    try:
        shutil.copyfile(res.report_json, first_json)
    except Exception:                                              # noqa
        first_json = ""
    entry = {"trigger": ff,
             "first_engine": ("Boann ACC" if lfmod.is_gpu(st.lisflood_exe)
                              else "Boann sub-grid local inertial"),
             "first_cell_m": cs, "record_engine": "Boann FV1", "record_cell_m": cell,
             "first_report": os.path.basename(first_json) if first_json else "",
             "first_flooded_acres_over_arrival_depth":
                 (res.summary or {}).get("flooded_acres_over_arrival_depth")}
    seed = {"bounds": [float(v) for v in res.plan["bounds"]],
            "sim_time": float(res.plan["sim_time"])}
    log("ACC fast-flow check flagged ({:.0f} % of the main flow path at a Froude number of {:g} "
        "or more): running again with Boann FV1 on {:g} m cells for the record".format(
            100.0 * float(ff.get("share", 0.0)), lfmod.FAST_FLOW_FROUDE, cell))
    try:
        _write_json(os.path.join(model_dir, STEEP_FV1_MARKER),
                    {"key": key, "seed": seed, "entry": entry})
    except Exception as e:                       # noqa: BLE001 - only a resume would miss it
        log("{} not written ({}): a resume would run ACC again".format(STEEP_FV1_MARKER, e))
    st2 = _steep_fv1_settings(st, seed, cell)
    try:
        res2 = _run_dam_once(dam, dam_xy, st2, terrain_src, writer, out_folder, inflow_xy,
                             progress, log, cancel)
    except lfmod.Cancelled:
        raise
    except Exception as e:                       # noqa: BLE001 - the first run stands
        entry["error"] = "{}: {}".format(type(e).__name__, e)
        _amend_report_key(res, "steep_fv1", entry, [
            "The Boann FV1 run the ACC fast-flow check asked for failed ({}), so the {} run "
            "stands as the record. Its arrival times downstream of the steep reach are likely "
            "early; run the dam with Boann FV1 (gpu-fv) on {:g} m cells before using them."
            .format(entry["error"], entry["first_engine"], cell)])
        try:
            os.remove(os.path.join(model_dir, STEEP_FV1_MARKER))
        except OSError:
            pass
        return res
    return _steep_fv1_finish(res2, entry)


def _run_dam_claimed(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy=None,
                     progress=None, log=None, cancel=None):
    """One breach run for the record: _run_dam_refined (the run, and its automatic finer grid),
    then, when the setting is on and the ACC fast-flow check flags it, the same dam on Boann FV1
    (_steep_fv1_rerun, 3.112.0)."""
    log = log or (lambda m: None)
    stormmod.prepare(st)                  # 3.210.0: the storm's soils layers, before any key
    if not steep_fv1_wanted(st):
        return _run_dam_refined(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy,
                                progress, log, cancel)
    # what this dam and these settings are known by in STEEP_FV1_MARKER, taken before any run
    # (a run records things on the settings it was given)
    key = _steep_fv1_key(dam, dam_xy, st, inflow_xy)
    res = _steep_fv1_resume(key, dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy,
                            progress, log, cancel)
    if res is not None:
        return res
    res = _run_dam_refined(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy,
                           progress, log, cancel)
    return _steep_fv1_rerun(res, key, dam, dam_xy, st, terrain_src, writer, out_folder,
                            inflow_xy, progress, log, cancel)


def _run_dam_refined(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy=None,
                     progress=None, log=None, cancel=None):
    """One breach run (see _run_dam_once). 3.15.0: when the finished run shows the coarse-grid
    over-spread signature (grid_spread_flagged) and st.grid_refine is on, the dam is run again
    on the SAME domain, inflow point and clock at st.grid_refine_cell_m (10 m), which replaces
    the coarse rasters in the dam folder as the record, and then, when set (off by default), at st.grid_check_cell_m (5 m)
    into a "Grid check <cell> m" subfolder as a convergence check. The coarse run's report is
    kept as model/coarse_<cell>m_run_report.json. A fixed-plan run (sensitivity, nested,
    convergence) is never refined."""
    log = log or (lambda m: None)
    if not grid_refine_wanted(st):
        return _run_dam_once(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy,
                             progress, log, cancel)
    keep = st.keep_arrays
    st.keep_arrays = True
    try:
        res = _run_dam_once(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy,
                            progress, log, cancel)
    finally:
        st.keep_arrays = keep
    rep = _read_report(res)
    chk = rep.get("grid_spread_check") or {}
    if not chk.get("flagged") or getattr(res, "plan", None) is None:
        if not keep:
            res.final_si = None
        return res
    import copy
    import shutil
    cs = st.cell_size_m
    fine = float(getattr(st, "grid_refine_cell_m", GRID_REFINE_CELL_M))
    model_dir = os.path.join(out_folder, MODEL_FOLDER)
    coarse_json = os.path.join(model_dir, "coarse_{:g}m_run_report.json".format(cs))
    try:
        shutil.copyfile(res.report_json, coarse_json)
    except Exception:                                              # noqa
        coarse_json = ""
    coarse_sum = dict(res.summary or {})
    log("Grid-spread signature at {:g} m ({:,.0f} ac, median {:.2f} ft): running again on the "
        "same domain at {:g} m for the record".format(cs, chk.get("flooded_acres", 0),
                                                      chk.get("median_depth_ft", 0), fine))
    st2 = copy.copy(st)
    st2.cell_size_m = fine
    st2.fixed_plan = _plan_copy(res.plan)
    st2.grid_refine = False
    st2.keep_arrays = True
    st2.resume = False
    res2 = _run_dam_once(dam, dam_xy, st2, terrain_src, writer, out_folder, inflow_xy,
                         progress, log, cancel)
    arrival_m = st.arrival_depth_ft * FT
    entry = {"trigger": chk, "coarse_cell_m": cs, "record_cell_m": fine,
             "coarse_report": os.path.basename(coarse_json) if coarse_json else "",
             "coarse_flooded_acres_over_arrival_depth":
                 coarse_sum.get("flooded_acres_over_arrival_depth"),
             "record_flooded_acres_over_arrival_depth":
                 (res2.summary or {}).get("flooded_acres_over_arrival_depth")}
    if res.final_si is not None and res2.final_si is not None:
        entry["csi_coarse_vs_record"] = _wet_csi(res.final_si["depth"], res2.final_si["depth"],
                                                 arrival_m)
    res.final_si = None
    check = float(getattr(st, "grid_check_cell_m", 0.0) or 0.0)
    notes = []
    if 0 < check < fine:
        b = st2.fixed_plan["bounds"]
        cells = (b[2] - b[0]) * (b[3] - b[1]) / (check * check)
        if cells > GRID_CHECK_MAX_CELLS:
            entry["check"] = {"cell_m": check, "skipped": "the {:g} m grid would have {:,.0f} "
                              "cells (limit {:,.0f})".format(check, cells, GRID_CHECK_MAX_CELLS)}
        else:
            log("Grid check: running the same domain at {:g} m".format(check))
            # The record is final now: note it in its report before the (long) check starts,
            # so a check that is stopped or crashes still leaves the record explained.
            _write_refine_entry(res2, dict(entry, check={"cell_m": check, "status": "running"}))
            st3 = copy.copy(st2)
            st3.cell_size_m = check
            st3.products = False
            st3.animation = False
            st3.snapshot_frames = 0
            st3.dam_record = None
            st3.refine_near = False
            st3.eap_map = "mapbook"
            sub = os.path.join(out_folder, "Grid check {:g} m".format(check))
            try:
                res3 = _run_dam_once(dam, dam_xy, st3, terrain_src, writer, sub, inflow_xy,
                                     progress, log, cancel)
                a2 = (res2.summary or {}).get("flooded_acres_over_arrival_depth") or 0.0
                a3 = (res3.summary or {}).get("flooded_acres_over_arrival_depth") or 0.0
                pct = 100.0 * (a3 - a2) / a2 if a2 else None
                ce = {"cell_m": check, "folder": sub, "flooded_acres_over_arrival_depth": a3,
                      "area_change_pct": None if pct is None else round(pct, 1),
                      "csi_record_vs_check": _wet_csi(res2.final_si["depth"],
                                                      res3.final_si["depth"], arrival_m)
                      if res3.final_si is not None else None}
                entry["check"] = ce
                if pct is not None and abs(pct) > GRID_CHECK_DIFF_PCT:
                    notes.append(
                        "Grid check: at {:g} m the flood covers {:,.0f} ac, {:+.0f}% from the "
                        "{:g} m record ({:,.0f} ac). The extent has not settled at {:g} m; "
                        "consider {:g} m for the record (folder '{}').".format(
                            check, a3, pct, fine, a2, fine, check, os.path.basename(sub)))
                res3.final_si = None
            except Exception as e:                                 # noqa - the record stands
                entry["check"] = {"cell_m": check, "error": "{}: {}".format(type(e).__name__, e)}
                notes.append("Grid check at {:g} m failed: {}: {}".format(
                    check, type(e).__name__, e))
    if not keep:
        res2.final_si = None
    text = ("Finer grid used automatically: the {:g} m run showed the coarse-grid over-spread "
            "signature ({:,.0f} ac at a median depth of {:.2f} ft), so the dam was run again on "
            "the same domain at {:g} m and THAT run is the record ({:,.0f} ac over the arrival "
            "depth vs {:,.0f} ac at {:g} m). Life-loss estimates (ACER TM 11) tend to GROW as the "
            "grid refines, so the coarse run would understate them.".format(
                cs, chk.get("flooded_acres", 0), chk.get("median_depth_ft", 0), fine,
                entry["record_flooded_acres_over_arrival_depth"] or 0,
                entry["coarse_flooded_acres_over_arrival_depth"] or 0, cs))
    _amend_report(res2, entry, [text] + notes)
    return res2


def _write_refine_entry(res, entry):
    """Put report["grid_refine"] into a finished run's report json (no other change)."""
    rep = _read_report(res)
    if not rep:
        return
    rep["grid_refine"] = entry
    try:
        _write_json(res.report_json, rep)
    except Exception as e:                       # noqa: BLE001 - L06: visible, not swallowed
        res.warnings = list(res.warnings or []) + [
            "grid-refine entry not written to {}: {}".format(res.report_json, e)]


def _amend_report(res, entry, texts):
    """Add report["grid_refine"] and the notes to a finished run's report files."""
    _amend_report_key(res, "grid_refine", entry, texts,
                      "{:g} m run re-run at {:g} m (record){}".format(
        entry["coarse_cell_m"], entry["record_cell_m"],
        "; {:g} m check {}".format(entry["check"]["cell_m"],
                                   "{:+.0f}% area".format(entry["check"]["area_change_pct"])
                                   if entry["check"].get("area_change_pct") is not None
                                   else "not run") if entry.get("check") else ""))


def _amend_report_key(res, key, entry, texts, summary_line=None):
    """Add report[key] (and summary[key] = summary_line, when given) and the notes to a finished
    run's report files (3.112.0: the body of _amend_report, shared with the steep-site FV1 run)."""
    res.warnings = list(res.warnings or []) + texts
    if res.summary is not None and summary_line is not None:
        res.summary[key] = summary_line
    rep = _read_report(res)
    if not rep:
        return
    rep[key] = entry
    rep["warnings"] = list(rep.get("warnings") or []) + texts
    if res.summary is not None:
        rep["summary"] = res.summary
    # L06: the JSON is the machine-readable record and does not depend on render_report, so write
    # it first and on its own - a render_report failure must never block it (the pre-L06 code
    # wrote the JSON, then rendered the markdown). Write atomically; surface a named warning
    # instead of swallowing so a lost on-disk record does not pass as a clean run.
    try:
        _write_json(res.report_json, rep)
    except Exception as e:                                         # noqa: BLE001 - extras only
        res.warnings = list(res.warnings or []) + [
            "run report json not updated ({}): {}".format(res.report_json, e)]
    # The markdown is rendered BEFORE its file is opened (so a render_report KeyError - it indexes
    # rep["summary"]/["hydrograph"] directly - cannot truncate run_report.md to zero length) and
    # written atomically; a render failure leaves the previous markdown intact and is reported.
    if getattr(res, "report_md", ""):
        try:
            md = render_report(rep)
            _write_text(res.report_md, md)
        except Exception as e:                                     # noqa: BLE001 - extras only
            res.warnings = list(res.warnings or []) + [
                "run report markdown not updated ({}): {}".format(res.report_md, e)]


def tailwater_breach_warning(dam_xy, dam, edits):
    """H12: a disclosure warning when a TAILWATER stage or a cascade downstream reservoir pool
    stands over the breach point. The breach outflow is routed as free weir / orifice discharge
    with no tailwater (breach.routed_hydrograph, flood.route_flood), so the submergence of the
    breach by downstream standing water is not reflected in the breach discharge. Reporting only:
    it reads nothing from the terrain and changes no computed number. Returns the warning text or
    None."""
    if edits is None or dam_xy is None:
        return None
    px, py = [float(dam_xy[0])], [float(dam_xy[1])]
    invert_ft = getattr(dam, "breach_bottom_ft", None)      # the breach bottom, else the dam toe
    if invert_ft is None:
        top, h = getattr(dam, "top_of_dam_ft", None), getattr(dam, "dam_height_ft", None)
        if top is not None and h:
            invert_ft = top - h
    stages = list(getattr(edits, "stages", None) or [])
    pools = [p for p in (getattr(edits, "ponds", None) or [])
             if getattr(p, "wse_m", None) is not None]
    for s in stages + pools:
        poly, wse_m = getattr(s, "polygon", None), getattr(s, "wse_m", None)
        if poly is None or wse_m is None:
            continue
        poly = np.asarray(poly, dtype=float)
        if poly.ndim != 2 or len(poly) < 3:
            continue
        if not bool(cond.points_in_polygon(px, py, poly)[0]):
            continue
        if invert_ft is not None and float(wse_m) / FT < invert_ft - 0.01:
            continue                 # the standing water is below the breach invert: no submergence
        return ("Tailwater disclosure: a downstream standing-water stage ({}, {:.1f} ft) covers "
                "the breach point. The breach outflow is routed as free weir / orifice discharge "
                "with no tailwater, so the submergence of the breach by this standing water is "
                "not reflected in the breach discharge. Confirm whether the tailwater affects the "
                "breach outflow for this run.".format(getattr(s, "name", "tailwater"),
                                                      float(wse_m) / FT))
    return None


def _run_dam_once(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy=None,
            progress=None, log=None, cancel=None):
    """dam: breach.DamData; dam_xy / inflow_xy in the working (metric) CRS.
    terrain_src.read(bounds, cell) -> Grid of elevations in metres (NaN = no data)
    terrain_src.manning(bounds, cell) -> Grid or None
    terrain_src.z_to_m : factor that converts DEM elevations to metres
    writer(grid, path) writes a raster in the output CRS."""
    t_start = time.time()
    progress = progress or (lambda p, m="": None)
    log = log or (lambda m: None)
    cancel = cancel or (lambda: False)
    from . import terrain_breach as tbmod
    tbmod.refuse(st)
    if st.breach_xy is not None:
        dam_xy = (float(st.breach_xy[0]), float(st.breach_xy[1]))
    res = RunResult()
    res.dam_id = dam.dam_id
    res.folder = out_folder
    model_dir = os.path.join(out_folder, MODEL_FOLDER)
    os.makedirs(model_dir, exist_ok=True)
    warnings = []
    _check_solver(st, model_dir, log)                                  # 3.16.0
    flood_mode = st.scenario in FLOOD_SCENARIOS
    no_breach = st.scenario == SCENARIO_FLOOD_NO_BREACH
    report = {"tool": "ND Dam Breach Runner " + VERSION,
              "run_started": datetime.datetime.now().isoformat(timespec="seconds"),
              "dam": brmod.dam_to_dict(dam), "dam_xy": list(dam_xy),
              "settings": st.as_dict(), "scenario": st.scenario,
              # v3.10.16: what the HEC-RAS model builder (core/hecras_model) needs to put the
              # run back in place: the model CRS and the DEM's elevation unit (m per unit)
              "work_crs": _work_crs_text(writer, terrain_src),
              "dem_z_to_m": _z_to_m_of(terrain_src),
              "policy": "North Dakota Dam Safety Standards Policy REG_05.2026, Section 5.1 "
                        "(breach analysis) and 5.4 (outputs)"}
    if getattr(st, "rail_lines", None):
        # 3.10.76: the rail centrelines (work CRS) for the HEC-RAS line bands (hecras_bands),
        # beside the settings, whose rail_lines stays a count (the run key is unchanged)
        report["rail_lines_xy"] = [[(round(float(p[0]), 1), round(float(p[1]), 1))
                                    for p in np.asarray(ln)] for ln in st.rail_lines]
    rs = _dem_resample_of(terrain_src)
    if rs is not None:
        report["dem_resample"] = rs
    arrival_m = st.arrival_depth_ft * FT
    tol_m = st.edge_tolerance_ft * FT
    cs = st.cell_size_m

    # 3.14.7: terrain-aware grid default on flat section-road plains (DWR-2801 / PierreD).
    # Classify a coarse DEM window around the dam; record report["terrain_grid"]; warn when
    # the cell is coarser than 10 m on a flat plain. Does not change the run's cell.
    # 3.209.0: this is the first DEM warp (4 km of a 1 m VRT). Arm Cancel so a click
    # at Run is not ignored until the classify finishes, and name the step.
    from . import gdal_io as gio
    gio.apply_cancel(terrain_src, cancel)
    progress(0, "classifying the terrain")
    try:
        _tg = griddef.from_terrain(terrain_src, dam_xy)
        report["terrain_grid"] = griddef.report_entry(_tg, cs)
        _tg_warn = griddef.coarse_cell_warning(cs, _tg["kind"])
        if _tg_warn:
            warnings.append(_tg_warn)
            log(_tg_warn)
    except lfmod.Cancelled:
        gio.apply_cancel(terrain_src, None)
        raise
    except Exception as _tg_err:
        report["terrain_grid"] = {"kind": griddef.KIND_UNKNOWN, "error": str(_tg_err)}

    # 3.15.0: crest-burn terrain prep (crestburn.py), under the edits so a channel, notch or
    # structure the engineer cuts still cuts through a burned road
    burner = _crest_burn_setup(st, terrain_src, writer, report, log, cancel)
    if burner is not None:
        terrain_src = burner

    # DEM edits (channels, ponds, notches, v3.4.0 buildings, v3.7.0 a proposed
    # embankment from dam.json) apply to everything the models read
    raw_terrain = terrain_src                  # the near-dam refine run wraps the edits itself
    attach_proposed(st, out_folder, dam, warnings, log)
    tbmod.refuse(st)                           # a proposed embankment may have been attached above
    if st.edits is not None and not st.edits.empty():
        terrain_src = cond.ConditionedTerrain(terrain_src, st.edits, default_n=st.manning_n)
        # S6a: a channel burn narrower than the model cell is floored to one cell wide
        try:
            _bw = cond.channel_width_warning(st.edits, cs)
        except Exception:                                    # noqa - a disclosure never stops a run
            _bw = None
        if _bw:
            warnings.append(_bw)
            log(_bw)
    has_ponds = st.edits is not None and st.edits.has_water()
    pot_frac = float(getattr(st, "pothole_start_fill", 0.0) or 0.0)
    if not 0.0 <= pot_frac <= 1.0:
        raise ValueError("pothole_start_fill must be 0-1, got {}".format(pot_frac))
    start_cache = {}

    def start_depth(dem, bnds, cell):
        """3.35.0: the run's initial water (m): the ponds, plus the potholes' start fill, or None.
        The potholes are found on the model DEM with the ponds' water on it. Built once per grid."""
        ponds = terrain_src.initial_depth(bnds, cell) if has_ponds else None
        if pot_frac <= 0.0:
            return ponds
        key = (dem.x0, dem.y0, dem.dx, dem.data.shape)
        if key not in start_cache:
            z = dem.masked().astype(np.float64)
            p0 = np.zeros_like(z) if ponds is None else np.nan_to_num(np.where(
                ponds.valid(), ponds.data, 0.0))
            extra, pinfo = potmod.start_fill(z + p0, pot_frac, dem.dx)
            total = p0 + np.nan_to_num(extra)
            start_cache[key] = dem.like(np.where(dem.valid(), total, dem.nodata))
            line = potmod.describe(pinfo)
            log(line)
            report["pothole_start_fill"] = dict(pinfo)
            if line not in warnings:
                warnings.append(line)
        return start_cache[key]

    def manning_for(bnds, cell, like=None):
        man = terrain_src.manning(bnds, cell) if hasattr(terrain_src, "manning") else None
        if man is not None and getattr(st, "manning_scale", 1.0) != 1.0:
            man = man.like(np.where(man.valid(), man.data * st.manning_scale, man.data))
        # 3.148.0 (HEC TD-39): rougher ground just below the dam, on request
        f = float(getattr(st, "near_dam_n_factor", 1.0) or 1.0)
        if f != 1.0 and (man is not None or like is not None):
            from . import td39
            base = man if man is not None else st.manning_n * getattr(st, "manning_scale", 1.0)
            man = td39.near_dam_manning(man if man is not None else like, base, dam_xy, f,
                                        st.near_dam_n_full_ft, st.near_dam_n_end_ft)
            line = ("Manning's n x{:g} within {:,.0f} ft of the dam, back to normal by {:,.0f} "
                    "ft (HEC TD-39: sediment, debris and turbulence below a breach)".format(
                        f, st.near_dam_n_full_ft, st.near_dam_n_end_ft))
            if line not in warnings:
                warnings.append(line)
                log(line)
            report["near_dam_n"] = {"factor": f, "full_ft": st.near_dam_n_full_ft,
                                    "end_ft": st.near_dam_n_end_ft}
        return man

    refill_paths = []

    def dem_for(model, bounds, cell):
        return model_dem(terrain_src, st.structures, model, bounds, cell, refill_paths)

    def flood_dem(bnds, cell):
        """3.133.0: (model DEM, culvert link specs) of a flood-engine pass. With Boann culvert
        links the culverts stay uncut and go to the deck as links; one the link cannot be
        placed for is cut as before. Otherwise every structure is cut and there are no links."""
        if not boann_links_on(st):           # read per pass: guessed culverts join later
            _cut_open["before"] = None
            _cut_open["notches"] = ()
            _cut_open["links"] = []
            return dem_for("lisflood", bnds, cell), []
        g = dem_for(structmod.MODEL_BOANN_LINKS, bnds, cell)
        specs, fallback, notes = structmod.boann_culverts(st.structures, g)
        if any(getattr(s, "no_cut", False) for s, _nm in fallback):    # 3.138.0
            for s, nm in fallback:
                if getattr(s, "no_cut", False):
                    notes.append("Culvert {}: left out (culvert_cut is off, so it is not cut "
                                 "into the DEM instead).".format(nm))
            fallback = [(s, nm) for s, nm in fallback if not getattr(s, "no_cut", False)]
        _cut_open["before"] = None
        _cut_open["notches"] = ()
        _cut_open["links"] = list(specs)      # 3.180.0: culvert links, for the breakline crests
        if fallback:
            # 3.160.0: remember the grid BEFORE the cut and the notches, so the breakline
            # crest through each cut can be lowered to the same invert (opened_breaklines).
            # The road crest is sampled from the uncut terrain; left alone it seals the notch.
            _notches = [s.notch(cell) for s, _nm in fallback]
            _cut_open["before"] = g.like(g.data.copy())
            _cut_open["notches"] = _notches
            g, _, _ = cond.Edits(notches=_notches).apply(g)
        for n in notes:
            if n not in warnings:
                warnings.append(n)
                log(n)
        report["boann_culvert_links"] = {
            "links": [sp["name"] for sp in specs],
            "cut_instead": [nm for _s, nm in fallback],
            "invert_source": {sp["name"]: sp["invert_source"] for sp in specs}}
        return g, specs

    _bl_cache = {}
    _cut_open = {"before": None, "notches": (), "links": []}

    def breaklines_for(dem):
        """3.153.0: the Boann breaklines of this run ([(name, (m, 3) x y crest_m)] in the model
        CRS), crest taken once from st.breakline_dem (else the terrain source); None without
        lines or on an engine that does not take them (said once in the warnings)."""
        lines = getattr(st, "boann_breaklines", None) or []
        if not lines:
            return None
        if "lines" in _bl_cache:
            return _bl_cache["lines"]
        _bl_cache["lines"] = None
        if not blmod.takes(st.lisflood_exe):
            n = ("Breaklines given ({} line(s)) but the flood engine is not Boann ACC, FV1 or a "
                 "Boann quadtree engine: it ran without them.".format(len(lines)))
            warnings.append(n)
            log(n)
            return None
        path = getattr(st, "breakline_dem", None)
        try:
            from . import gdal_io
            if path:
                zf = breakline_dem_factor(path, getattr(st, "breakline_dem_z", gdal_io.Z_AUTO))
            else:
                base = getattr(terrain_src, "base", terrain_src)
                path = getattr(terrain_src, "dem_path", None) or getattr(base, "dem_path", None)
                zf = getattr(terrain_src, "z_to_m", None) or getattr(base, "z_to_m", 1.0)
                if not path:
                    raise ValueError("the terrain source has no raster to take crests from; "
                                     "give breakline_dem")
            src = blmod.CrestSource(path, getattr(dem, "crs_wkt", None), zf)
            out = blmod.build(lines, src, getattr(st, "breakline_width_m", None)
                              or blmod.WIDTH_DEFAULT_M, log=log, cancel=cancel)
        except lfmod.Cancelled:
            raise
        except (ValueError, RuntimeError, ImportError) as e:
            raise lfmod.ModelError("Boann breaklines: {}".format(e))
        _bl_cache["lines"] = out or None
        report["boann_breaklines"] = dict(blmod.key(out) or {}, crest_raster=str(path),
                                          width_m=float(getattr(st, "breakline_width_m", None)
                                                        or blmod.WIDTH_DEFAULT_M))
        return _bl_cache["lines"]

    def bridge_culvert_cuts(lines):
        """3.180.0: the breaklines with the crest carried across the bare-earth cut where a
        culvert link crosses a road or rail line (boann_breaklines.bridge_culvert_cuts). A 1 m
        bare-earth crest raster shows the channel cut through the fill, so the sampled crest
        drops to the ditch floor and Boann leaves that face open beside the culvert. Only the
        culvert links of this pass count (a culvert cut into the DEM stays open), and a dip at
        a bridge or notch stays open. Without culvert links the lines are returned as they are."""
        links = _cut_open.get("links") or []
        if not lines or not links:
            # no bridges this pass, so the key cannot keep an earlier pass's records
            report["boann_breakline_culvert_bridges"] = []
            return lines
        openings = []
        try:
            # (x, y, half span): an inventory bridge is a point, and its opening can be tens of
            # metres wide, so the half span goes through with it
            openings += [(x, y, h) for x, y, h in _bridge_points(st)]
        except Exception:                                        # noqa - report only
            pass
        for s_ in getattr(st, "structures", None) or []:
            if s_.kind in (structmod.KIND_BRIDGE, structmod.KIND_NOTCH):
                ln = np.asarray(s_.line, dtype=float)
                if len(ln) >= 2:
                    openings.append((ln[0][0], ln[0][1], ln[-1][0], ln[-1][1]))
                elif len(ln) == 1:
                    openings.append((ln[0][0], ln[0][1]))
        bridged, recs = blmod.bridge_culvert_cuts(lines, links, openings, log=log, cancel=cancel)
        report["boann_breakline_culvert_bridges"] = recs
        return bridged

    def opened_breaklines(dem):
        """The run's breaklines, with the crest lowered to the notch invert where a fallback
        culvert was cut into the DEM. A line that crosses no such cut is unchanged."""
        lines = bridge_culvert_cuts(breaklines_for(dem))
        before, notches = _cut_open["before"], _cut_open["notches"]
        if not lines or not notches or before is None:
            return lines
        opened, n_low = blmod.open_for_cuts(lines, before, notches, cancel=cancel)
        left = blmod.crest_seals(opened, before, notches)
        report["boann_breakline_openings"] = {
            "vertices": int(n_low), "cuts": len(notches), "still_sealed": len(left)}
        if n_low:
            log("Opened the breakline crest through {} fallback culvert cut(s) ({} crest "
                "point(s) lowered to the notch invert) so the road or rail crest does not "
                "seal the DEM cut.".format(len(notches), n_low))
        if left:
            w = ("{} breakline(s) still seal a fallback culvert cut after the crest was "
                 "lowered (worst {:.2f} m above the notch invert, {}). The DEM notch is open "
                 "but Boann holds that crest on the cell edge, and on sub-grid FV raises "
                 "every sub-edge sill of the face back up to it.".format(
                     len(left), left[0]["above_m"], left[0]["name"]))
            if w not in warnings:
                warnings.append(w)
                log(w)
        return opened

    # --- 3.10.90: inventory bridges checked against the road they carry (DWR-3034) -----
    # moved to the road's opening only on evidence (core/bridge_snap); every move is a warning
    if st.structures and any(s.kind == structmod.KIND_BRIDGE for s in st.structures):
        from . import bridge_snap
        snap_entry, snap_notes, snap_warn, snap_moved = bridge_snap.check_run(
            st, raw_terrain.read)
        for n in snap_notes:
            log(n)
        for w in snap_warn:
            log(w)
            warnings.append(w)
        if snap_entry is not None:
            report["bridge_snap"] = snap_entry
            if snap_moved:
                report["settings"]["structures"] = [s.to_dict() for s in st.structures]

    # --- 3.5: inventory inlet / outlet elevations against the LiDAR -------------
    if st.structures:
        try:
            inv_notes = structmod.reconcile_inverts(st.structures, terrain_src.read,
                                                    getattr(st, "invert_tol_m", 3.0 * FT), min(cs, 3.0))
        except lfmod.Cancelled:
            raise
        except Exception as e:                                   # noqa - never stop the run for this
            inv_notes = ["inventory inverts not checked: {}".format(e)]
        for n in inv_notes:
            log(n)
        if inv_notes:
            report["structure_inverts"] = inv_notes
    struct_local = [s.invert_local for s in (st.structures or [])
                    if getattr(s, "invert_local", None)]

    # --- 3.12.5 (damsuite 1.18.2): the dam point at mid-crest (place_midcrest) ----------------
    mc_rec = None
    mc_why = "no mid-crest (proposed dam)"
    if not getattr(st, "proposed", None):
        # 3.20.13: a batch dam's DWR dam line (core/dwr_lines.py; set by the batch tools)
        crf = getattr(dam, "_crest_line_refused", None)
        if crf:
            # a CREST_LINE matched by structure id that failed the DWR line guard; the warning
            # says what places the dam instead (the DWR dam line, else the point)
            msg = crest_refused_text(dam, crf)
            if msg not in warnings:
                warnings.append(msg)
            log(msg)
            report["crest_line_refused"] = crf
        rpt = getattr(dam, "_record_point", None)
        if rpt:
            # 3.73.0: the batch point was far from the DWR record's x_coord / y_coord (the old
            # 4D latitude / longitude) and was moved there
            msg = "CHECK THE DAM POINT: " + dwr_lines.RECORD_MOVE.format(
                rpt["moved_m"], dwr_lines.RECORD_TEXT, rpt["xy"][0], rpt["xy"][1],
                dwr_lines.NEAR_M) + "."
            if msg not in warnings:
                warnings.append(msg)
            log(msg)
            report["record_point"] = dict(rpt)
        dli = getattr(dam, "_dam_line_info", None)
        if dli:
            report["dam_line"] = {k: v for k, v in dli.items()}
            if dli.get("refused"):
                msg = dwr_lines.warning_text(dli)
                if msg not in warnings:
                    warnings.append(msg)
                log(msg)
            elif dli.get("used"):
                log("Dam line: " + dwr_lines.describe(dli))
                snap_dam_line(dam, st, raw_terrain.read, min(cs, 1.0), report, warnings, log)
        # 3.20.11: the dam point checked on the DEM first (a clear misplacement gives the dam
        # line the rest of this block and the run follow, as a DAM_LINES line)
        dam_xy = _dam_point_check(dam, st, dam_xy, inflow_xy, raw_terrain, cs, report,
                                  warnings, log, out_folder=out_folder,
                                  crs=getattr(writer, "work_srs", None)
                                  or report.get("work_crs"))
        dam_xy, mc_rec = place_midcrest(dam, st, dam_xy, raw_terrain.read, min(cs, 1.0))
        report["dam_point"] = mcmod.public(mc_rec)
        report["dam_xy"] = [float(dam_xy[0]), float(dam_xy[1])]
        line = mcmod.summary_line(mc_rec)
        if line:
            log(line)
        if mc_rec.get("warning"):
            warnings.append("Dam point: " + mc_rec["warning"] + ".")
            mc_why = mc_rec["warning"]
            mc_rec = None if "z_m" not in mc_rec else mc_rec
        if mc_rec is not None and mc_rec.get("dip_note"):
            # 3.73.0: told as a warning so the run's reader checks the crest pick
            warnings.append("Dam point: " + mc_rec["dip_note"] + ". Check the top of dam.")
        if mc_rec is not None and not mc_rec.get("warning") and mc_rec.get("review"):
            # 3.12.5 (PierreD 2026-10-29): the highest point at the edge of the +-25 m profile -
            # the pick is kept (method unchanged) but flagged
            warnings.append("REVIEW: Dam point: " + mc_rec["review"] + ".")
            report["crest_pick_review"] = mc_rec["review"]
        dpc_rec = getattr(dam, "_point_check", None)
        if dpc_rec is not None:
            res.dam_point_check = report.get("dam_point_check")
            if dpc_rec.get("outcome") == "moved" and mc_rec is not None and "z_m" in mc_rec:
                res.modelled_dam_xy = (float(dam_xy[0]), float(dam_xy[1]))
                report["dam_point_check"]["modelled_xy"] = [round(float(dam_xy[0]), 2),
                                                            round(float(dam_xy[1]), 2)]
        elif report.get("dam_point_check"):
            res.dam_point_check = report["dam_point_check"]

    # --- 3.12.0: dam elevations NGVD29 -> NAVD88 (core/vdatum_run.py) ------------------
    # the rundam / batch tools convert in prepare() (before their DEM checks); this covers the
    # CLI, the wizard and any other caller. Never twice (see vdatum_run.apply).
    try:
        if st.vertical_datum is None or not getattr(dam, "_vdatum_done", False):
            ll = vdrun.lonlat_of(st, dam_xy, getattr(writer, "work_srs", None)
                                 or report.get("work_crs"))
            vdrun.apply(dam, st, ll[0] if ll else None, ll[1] if ll else None,
                        top_is_dem=dam.top_of_dam_ft is None, log=log)
        if struct_local:                     # 3.12.5: local (0-500 ft) culvert inverts
            st.vertical_datum["structures_local"] = struct_local
        if report.get("dam_point"):
            st.vertical_datum["dam_point"] = report["dam_point"]
        report["vertical_datum"] = vdrun.VD.public(st.vertical_datum)
        for k in ("top_of_dam_ft", "pmf_max_wse_ft", "breach_bottom_ft"):
            report["dam"][k] = getattr(dam, k, None)
        if report["settings"].get("flood") and st.flood is not None:
            report["settings"]["flood"].update(normal_pool_ft=st.flood.normal_pool_ft,
                                               trigger_value=st.flood.trigger_value)
        for w in st.vertical_datum.get("warnings") or []:
            if w not in warnings:
                warnings.append(w)
    except lfmod.Cancelled:
        raise
    except Exception as e:                                   # noqa - never stop the run for this
        warnings.append("Elevation datum not checked: {}: {}".format(type(e).__name__, e))

    # H12: a disclosure warning when a tailwater stage or a cascade downstream reservoir pool
    # stands over the breach point (the breach outflow is routed with no tailwater). Never stops
    # the run; adds no computed number.
    if not no_breach:
        try:
            tw_warn = tailwater_breach_warning(dam_xy, dam, st.edits)
        except Exception:                                   # noqa - a disclosure never stops a run
            tw_warn = None
        if tw_warn and tw_warn not in warnings:
            warnings.append(tw_warn)
            log(tw_warn)

    # --- top of dam from the DEM if not given ---------------------------------
    near = terrain_src.read((dam_xy[0] - 60, dam_xy[1] - 60, dam_xy[0] + 60, dam_xy[1] + 60),
                            min(cs, 3.0))
    z_note = getattr(terrain_src, "z_note", "")
    report["dem_elevation_units"] = z_note
    z_warn = units_warning(terrain_src)
    if z_warn:
        warnings.append(z_warn)
    z = near.masked()
    X, Y = np.meshgrid(near.x_centers(), near.y_centers())
    spec = getattr(st, "proposed", None)
    if spec:
        from .proposed import crest_check
        crest_dem_ft, err = crest_check(
            z, X, Y, dam_xy, float(spec["crest_m"]), float(spec.get("crest_width_m") or 0.0))
        if err:
            raise brmod.BreachInputError("{}: {}".format(dam.dam_id, err))
    elif mc_rec is not None:
        # 3.12.5: the DEM at mid-crest (place_midcrest), not the 98th percentile near the point
        crest_dem_ft = float(mc_rec["_z_m"]) / FT
        report["dem_crest_from"] = MIDCREST_FROM
        if getattr(dam, "_crest_line_source", None) == dpc.FOUND_LINE_SOURCE:
            report["dem_crest_from"] = MIDCREST_FROM + "; the dam line found by the dam point check"
    else:
        # the 98th percentile of the DEM within 30 m, not the single highest cell (nanmax):
        # nanmax can latch onto a nearby hill, road embankment or spike and read the crest
        # several feet high (matching the Screener's estimate_storage percentile approach)
        sel = np.hypot(X - dam_xy[0], Y - dam_xy[1]) <= 30.0
        fin_z = z[sel & np.isfinite(z)]
        crest_dem_ft = float(np.nanpercentile(fin_z, 98)) / FT if fin_z.size else None
        if crest_dem_ft is None:
            raise brmod.BreachInputError("{}: no DEM data at the dam point".format(dam.dam_id))
        report["dem_crest_from"] = "DEM near the dam point (98th percentile, 30 m)"
    report["dem_crest_ft"] = round(crest_dem_ft, 2)
    # --- 3.12.1 / damsuite 1.18.1: a local (assumed) datum - the top from the DEM ---------
    # (core/vdatum_run.apply_local): e.g. a top of dam of 100.0 ft on the plans' own datum
    if not spec and st.vertical_datum is not None:
        try:
            lc_ft, lc_from = crest_dem_ft, report.get("dem_crest_from", "DEM near the dam point")
            if mc_rec is None and getattr(dam, "crest_line_xy", None):
                c2, how2 = vdrun.dem_crest_on_line(terrain_src.read, dam.crest_line_xy,
                                                   min(cs, 1.0))
                if c2 is not None:
                    lc_ft, lc_from = c2, how2
            # 3.12.5 (PierreD 2026-10-29): 0 - 500 ft values are tied only to the mid-crest DEM
            # crest; without it (no dam line / no DEM across it) they are flagged for review
            pre_tie = list(st.vertical_datum.get("warnings") or [])
            # 3.12.5 (PierreD 2026-10-29, "in that case, use dem elevations"): 0 - 500 ft values
            # of a dam whose top is real (no local crest) -> the DEM low point at the toe
            toe_line = getattr(dam, "crest_line_xy", None) or getattr(st, "midcrest_line", None)
            vrec, changed = vdrun.apply_local(
                dam, st, lc_ft, lc_from, log, tie_ok=mc_rec is not None, no_tie=mc_why,
                dem_low=lambda: vdrun.dem_toe_low(raw_terrain.read, dam_xy, toe_line, dam,
                                                  min(cs, 1.0)))
            if changed:
                report["vertical_datum"] = vdrun.VD.public(vrec)
                for k in ("top_of_dam_ft", "pmf_max_wse_ft", "breach_bottom_ft"):
                    report["dam"][k] = getattr(dam, k, None)
                if report["settings"].get("flood") and st.flood is not None:
                    report["settings"]["flood"].update(normal_pool_ft=st.flood.normal_pool_ft,
                                                       trigger_value=st.flood.trigger_value)
                    if "trigger" in report["settings"]["flood"]:     # 3.12.5 guard: -> peak
                        report["settings"]["flood"]["trigger"] = st.flood.trigger
                    fd = report["settings"]["flood"]
                    if "outlets" in fd:             # DEM-derived / dropped outlet inverts
                        fd["outlets"] = [(c.name, c.invert_m, c.width_m, c.height_m, c.cd,
                                          c.schedule) for c in (st.flood.outlets or [])]
                    if "spillway" in fd:
                        fd["spillway"] = st.flood.spillway is not None
                # the pre-tie datum warnings the tie replaced (no near-duplicates)
                vdrun.merge_tie_warnings(warnings, pre_tie, vrec.get("warnings") or [])
                if vrec.get("band_dem"):            # the top is real: the crest is unchanged
                    report["band_dem"] = {"low_ft": vrec.get("dem_low_ft"),
                                          "how": vrec.get("dem_low_how")}
                else:
                    report["crest_source"] = "DEM (local datum): " + lc_from
        except Exception as e:                               # noqa - never stop the run for this
            warnings.append("Local datum not checked: {}: {}".format(type(e).__name__, e))
    if st.vertical_datum is not None:
        try:                        # 3.12.5: a 0 - 500 ft value never tied -> review
            if vdrun.finish_band(dam, st, "the local-datum tie did not run" if not spec else
                                 "proposed dam: no local-datum tie", log):
                report["vertical_datum"] = vdrun.VD.public(st.vertical_datum)
                for w in st.vertical_datum.get("warnings") or []:
                    if w not in warnings:
                        warnings.append(w)
        except Exception as e:                               # noqa
            warnings.append("Local datum review not checked: {}: {}".format(type(e).__name__, e))
    if st.vertical_datum is not None and st.vertical_datum.get("review"):
        report["datum_review"] = st.vertical_datum.get("review_reason") or True
        if report.get("crest_source", "").startswith("DEM (local datum)") and \
                st.vertical_datum.get("local_offset_ft") is None:
            report["crest_source"] = "DEM (local datum NOT tied - review)"
    if not spec and dam.top_of_dam_ft is not None and dam.dam_height_ft:
        diff = crest_dem_ft - dam.top_of_dam_ft
        if abs(diff) > max(0.6 * dam.dam_height_ft, 8.0):
            msg = ("{}: the crest read from the DEM ({}) is {:.1f} ft but the "
                   "top of dam is {:.1f} ft (difference {:+.1f} ft, dam height {:.1f} ft). "
                   "The inventory crest is kept. Check the datum and that the point is on the "
                   "crest. DEM units: {}."
                   ).format(dam.dam_id, report.get("dem_crest_from", "DEM near the dam point"),
                            crest_dem_ft, dam.top_of_dam_ft, diff,
                            dam.dam_height_ft, z_note or "unknown")
            warnings.append(msg)
            report["crest_source"] = "inventory crest; DEM near the point differs"
        if abs(diff) > 3.0:
            warnings.append("The DEM crest near the dam point ({:.1f} ft) differs from the top "
                            "of dam ({:.1f} ft) by {:+.1f} ft.".format(
                                crest_dem_ft, dam.top_of_dam_ft, diff))
    top_from_dem = dam.top_of_dam_ft is None
    if dam.top_of_dam_ft is None:
        dam.top_of_dam_ft = crest_dem_ft
        warnings.append("Top of dam not given: estimated from the {} ({:.1f} ft). Check it "
                        "against the as-built crest.".format(
                            report.get("dem_crest_from", "DEM near the dam point"),
                            dam.top_of_dam_ft))
        report["dam"]["top_of_dam_ft"] = dam.top_of_dam_ft

    # --- breach hydrograph(s) ------------------------------------------------------
    progress(1, "breach hydrograph")
    hy_nb = None
    fr = None
    if st.user_hydrograph_obj is not None:
        hy, hy_nb = st.user_hydrograph_obj, st.user_baseline_obj
        warnings.append("The inflow hydrograph was handed over from another model run and is "
                        "used as given.")
    elif flood_mode:
        hy, hy_nb, fr = _flood_hydrographs(dam, st, warnings)
        res.flood = fr
        report["flood"] = fr.summary if fr is not None else {"user_hydrographs": True}
        if hy is None:
            report["summary"] = {"dam_id": dam.dam_id, "final_model": "none",
                                 "breach_occurs": False, "flooded_acres": 0}
            if report.get("dam_point_check"):                     # 3.20.11
                report["summary"]["dam_point_check"] = dpc.batch_text(report["dam_point_check"])
            if report.get("dam_line"):                            # 3.20.13
                report["summary"]["dam_line"] = dwr_lines.batch_text(report["dam_line"])
            warnings += fr.notes
            if st.dam_record is not None and st.write_final:
                report["dam_record"] = _record_dam(dam, st, res, dam_xy, out_folder,
                                                   top_from_dem, "none", warnings, log,
                                                   crest_from=report.get("dem_crest_from", ""))
            _write_no_breach(res, report, warnings, model_dir, hy_nb)
            return res
    else:
        hy = brmod.make_hydrograph(dam, st.breach_method, st.overrides, st.user_hydrograph)
    amb_cms = max(0.0, float(st.ambient_cfs or 0.0)) * CFS
    spin_s = max(0.0, float(st.spinup_hr)) * 3600.0 if amb_cms > 0 else 0.0
    res.hydrograph_csv = os.path.join(model_dir, "breach_hydrograph.csv")
    hy.to_csv(res.hydrograph_csv)                   # as computed, before any spin-up shift
    hy_summary = hy.summary()                       # the report and the HEC-RAS export use this
    hy_pre, hy_nb_pre = hy, hy_nb                   # before the spin-up shift (refine run)
    if amb_cms > 0:
        if hy_nb is None and st.baseline:
            hy_nb = _zero_hydrograph(hy, "no breach (ambient flow only)")
        if hy_nb is not None:
            hy_nb.to_csv(os.path.join(model_dir, "no_breach_hydrograph.csv"))
        hy, hy_nb = _shift(hy, spin_s), _shift(hy_nb, spin_s)
        hy.to_csv(os.path.join(model_dir, "model_inflow_hydrograph.csv"))
        warnings.append(
            "Ambient stream flow of {:,.0f} cfs is added at the breach inflow from the start, "
            "with {:.1f} h of spin-up before the breach hydrograph. The depth and flooded "
            "area include the water the ambient flow already carries; the incremental rasters "
            "(with the breach minus ambient flow only) show what the failure adds.".format(
                st.ambient_cfs, st.spinup_hr))
        report["ambient"] = {"cfs": st.ambient_cfs, "spinup_hr": st.spinup_hr,
                             "breach_starts_in_model_at_hr": (hy.t_ref_s / 3600.0)}
    elif hy_nb is not None:
        hy_nb.to_csv(os.path.join(model_dir, "no_breach_hydrograph.csv"))
    t_ref_hr = hy.t_ref_s / 3600.0
    res.t_ref_hr = t_ref_hr
    has_base = bool(hy_nb is not None and st.baseline and (
        flood_mode or amb_cms > 0 or st.user_baseline_obj is not None))
    report["hydrograph"] = hy_summary
    warnings += hy.notes
    log("{} ({}): peak {:.0f} cfs at {:.2f} h{}, {:.0f} ac-ft".format(
        "Flood outflow, no breach" if no_breach else "Breach hydrograph",
        hy.method, hy.peak_cfs, hy.time_to_peak_hr,
        " after initiation (breach at {:.2f} h of the flood)".format(t_ref_hr)
        if flood_mode and not no_breach else "", hy.volume_m3 / ACFT))

    # 3.114.0: the key also names the engine's CFL and Boann's version (engine_key), so a
    # checkpoint made at the pre-3.105.0 default (CFL 0.7) is not resumed
    _parts = run_key_parts(dam, dam_xy, st, hy.summary(), inflow_xy)
    state = _State(model_dir, _hash(*_parts), st.resume)
    if st.resume and state.resumed:
        log("Resuming from the checkpoint in {}".format(model_dir))
    elif st.resume:
        _old = _saved_checkpoint_key(model_dir)
        # 3.179.0: a forced ANUGA engine alone (anuga_engine) is not a pre-3.114.0 checkpoint
        if _old is not None and len(_parts) > 5 and set(_parts[5]) == {"anuga_engine"} \
                and _old == _hash(*_parts[:5]):
            log("The checkpoint in {} was made without NDBREACH_ANUGA_ENGINE={}; it is not "
                "reused: starting over.".format(model_dir, _parts[5]["anuga_engine"]))
        elif _old is not None and len(_parts) > 5 and _old == _hash(*_parts[:5]):
            log("The checkpoint in {} was made before Runner 3.114.0, without the flood engine's "
                "CFL and Boann version in its key ({}); it may have run at the old default CFL "
                "0.7, so it is not reused: starting over.".format(
                    model_dir, ", ".join("{} {}".format(k, v) for k, v in _parts[5].items())))
        elif _old is not None and _old == _hash(*_parts[:2], {
                k: v for k, v in _parts[2].items() if k != "inventory_bridges"}, *_parts[3:]):
            log("The checkpoint in {} was made before the run left the bridges of the culvert "
                "inventory open; its flood may have them closed, so it is not reused: starting "
                "over.".format(model_dir))
        else:
            log("No matching checkpoint (nothing saved, or the settings{} changed): starting "
                "over.".format(", Boann's version or its device" if lfmod.is_gpu_any(
                    st.lisflood_exe) else ""))
    _detached_anuga_check(model_dir, state.key, log)       # 3.12.2

    # --- inflow point -------------------------------------------------------------
    h_m = dam.dam_height_ft * FT
    top_m = dam.top_of_dam_ft * FT
    plan = st.fixed_plan
    qa_ctx = {"breach_xy": tuple(dam_xy), "local": None, "radius_m": None}
    if plan is not None:
        inflow_xy = plan["inflow_xy"]
        report["inflow_point"] = {"xy": list(inflow_xy), "how": "from the base run"}
    else:
        rad = max(90.0, 8.0 * h_m)
        search_rad = max(rad, 400.0)
        search_cell = min(cs, 20.0)
        local = terrain_src.read((dam_xy[0] - search_rad - 30, dam_xy[1] - search_rad - 30,
                                  dam_xy[0] + search_rad + 30, dam_xy[1] + search_rad + 30),
                                 search_cell)
        qa_ctx["local"], qa_ctx["radius_m"] = local, rad
        if inflow_xy is None:
            # 3.20.11: the automatic placement is _auto_inflow, shared with preview() and the
            # dam point check's replay (behaviour unchanged)
            ai = _auto_inflow(terrain_src, local, dam, dam_xy, h_m, top_m, rad, search_rad,
                              search_cell, st, warnings, log, cancel=cancel)
            inflow_xy, why, toe_kw, toe_pick = ai["xy"], ai["why"], ai["toe_kw"], ai["toe_pick"]
            qa_ctx["downstream"] = ai["ds_info"].get("direction")
            if ai["from_crest"]:
                crest = ai["crest"]
                if inflow_xy is None:
                    raise brmod.BreachInputError("{}: could not place the breach inflow: {}"
                                                 .format(dam.dam_id, why))
                if crest is not None:
                    dam_xy = crest
                    report["crest_xy"] = [float(crest[0]), float(crest[1])]   # v3.10.16
                    warnings.append("Dam point was not on the embankment; crest moved to the "
                                    "nearest ground at the top of dam within {:.0f} m.".format(
                                        search_rad))
            report["inflow_point"] = {"xy": list(inflow_xy), "how": why}
            # 3.20.12: how the downstream side was decided (terrain.SIDE_* codes) and the
            # inflow water check
            for k in ("side_how", "side_water", "water_check"):
                if ai["ds_info"].get(k) is not None:
                    report["inflow_point"][k] = ai["ds_info"][k]
            if not toe_pick:             # v3.20.8: a toe-band pick is the toe by design
                _inflow_depth_check(local, inflow_xy, h_m, top_m, top_from_dem, warnings, log,
                                    has_line=toe_kw["toe_line"] is not None and len(
                                        toe_kw["toe_line"]) >= 2,
                                    out=report["inflow_point"])
        else:
            report["inflow_point"] = {"xy": list(inflow_xy), "how": "given"}
    log("Breach inflow at {:.1f}, {:.1f} ({})".format(inflow_xy[0], inflow_xy[1],
                                                      report["inflow_point"]["how"]))
    if (getattr(st, "breach_site", "midcrest") in ("toe", "main") and st.breach_xy is None
            and mc_rec is not None and mc_rec.get("moved") and plan is None):
        # 3.169.0: the breach on the crest opposite the toe inflow (the maximum section). The
        # toe band looks below the whole dam line, so the inflow point does not move with it.
        dam_xy, ts = _toe_breach_site(dam, st, dam_xy, inflow_xy, raw_terrain, cs, report,
                                      warnings, log)
        if ts is not None:
            qa_ctx["breach_xy"] = tuple(dam_xy)
    tb_on = bool(getattr(st, "breach_in_terrain", False))
    tb_geom = None
    if tb_on:
        tb_geom = tbmod.prepare(dam, hy, _breach_crest_lines(dam, st, 0.0), dam_xy,
                                qa_ctx.get("downstream"), inflow_xy)
    # --- v3.10.20: reservoir bottom carved from the storage curve (opt-in) -----------
    # the engines (model_dem: LISFLOOD-FP, ANUGA, the refine run) and the HEC-RAS terrain read
    # the carved copy from here on; the source DEM is never written
    from . import reservoir_carve as rcarve
    carve_st = st
    if tb_on and rcarve.normalize(getattr(st, "reservoir_carve", rcarve.MODE_OFF)) == rcarve.MODE_OFF:
        # the elevation model often stops at the water surface, and "off" is also the default,
        # so a full reservoir cannot be told from a flat sheet. Carve on a copy; `st` stays off.
        carve_st = copy.copy(st)
        carve_st.reservoir_carve = rcarve.MODE_AUTO
        report["terrain_breach_carve"] = "auto (the run's own reservoir carve stays off)"
        log("Breach inside the terrain: the reservoir bottom is carved where the ground looks "
            "like a water surface. The reservoir-carve setting on this run stays off.")
    terrain_src, raw_terrain = rcarve.run_hook(
        carve_st, dam, dam_xy, inflow_xy, terrain_src, raw_terrain, model_dir, report, warnings, log,
        downstream=qa_ctx.get("downstream"), crs_wkt=report.get("work_crs"))

    # --- initial domain from a flow trace --------------------------------------
    # 3.167.0: a first domain the user did not size comes from the breach volume
    _len_mi, _hw_mi, _first = dsz.resolve_first_domain(st, hy.volume_m3) if plan is None else (
        st.initial_length_mi, st.half_width_mi, None)
    L = _len_mi * MILE
    W = _hw_mi * MILE
    if _first:
        report["first_domain"] = _first
        log("First domain sized from the breach volume: {}. Length from the {}, half-width from "
            "the {}; a number in the settings is used as given.".format(
                _first["basis"], _first["length_from"], _first["half_width_from"]))
    _tail_pts = []
    if plan is not None:
        path, direction, bounds = plan["path"], plan["direction"], tuple(plan["bounds"])
        plen = plan.get("trace_length_m", 0.0)
        gio.apply_cancel(terrain_src, None)
    else:
        half = L + W + 2 * st.planning_cell_m
        gio.apply_cancel(terrain_src, cancel)
        try:
            if cancel():
                raise lfmod.Cancelled("cancelled")
            # 3.209.0: the planning-window warp of a 1 m VRT is the long cold step
            # (DWR-2801: ~100 s first time, 0.2 s from WarpCache). Name it; the
            # steepest-descent walk is "tracing" only after the DEM is in memory.
            progress(3, "reading the planning DEM")
            pl = terrain_src.read((inflow_xy[0] - half, inflow_xy[1] - half,
                                   inflow_xy[0] + half, inflow_xy[1] + half), st.planning_cell_m)
            if cancel():
                raise lfmod.Cancelled("cancelled")
            progress(3, "tracing the flow path")
            path, plen = terrain.trace_downstream(pl, inflow_xy, L, cancel=cancel)
        finally:
            gio.apply_cancel(terrain_src, None)
        direction = terrain.flow_direction(path)
        bounds = terrain.path_bounds(path + [dam_xy], W, snap=cs)
        if _first and _first.get("length_from") == "estimate":
            # 3.169.0: a sized first domain goes on past the trace's end in the flow direction and
            # spends less room upstream (domain_sizing.first_bounds); a length in the settings
            # keeps the box round the trace as it was
            bounds, _fb = dsz.first_bounds(path, dam_xy, W, L, plen, cs)
            _tail_pts = _fb.pop("tail_points")
            _first["bounds_plain"] = [float(v) for v in _fb.pop("bounds_plain")]
            _first["carried_on"] = _fb
            if _fb["tail_mi"]:
                log("First domain carried on {:.1f} mi past the trace's end, heading ({:+.2f}, "
                    "{:+.2f}); upstream side{}: {}.".format(
                        _fb["tail_mi"], _fb["heading"][0], _fb["heading"][1],
                        "" if len(_fb["upstream_sides"]) == 1 else "s",
                        ", ".join("{} {:.1f} mi buffer".format(k, _fb["buffer_mi"][k])
                                  for k in _fb["upstream_sides"]) or "none"))
        if getattr(st, "seed_plan", None):
            # 3.112.0: a steep-site FV1 run starts on the first run's domain, snapped out to
            # this run's cell; the growth loop below may still move its edges
            _sb = st.seed_plan["bounds"]
            bounds = (math.floor(min(bounds[0], _sb[0]) / cs) * cs,
                      math.floor(min(bounds[1], _sb[1]) / cs) * cs,
                      math.ceil(max(bounds[2], _sb[2]) / cs) * cs,
                      math.ceil(max(bounds[3], _sb[3]) / cs) * cs)
        d_start = math.hypot(path[0][0] - dam_xy[0], path[0][1] - dam_xy[1])
        d_end = math.hypot(path[-1][0] - dam_xy[0], path[-1][1] - dam_xy[1])
        if plen < 0.25 * L or d_end < d_start + 150.0:
            warnings.append(
                "The steepest-descent path from the breach inflow point is only {:.0f} m long "
                "and ends {:.0f} m from the dam. The inflow point may be in the reservoir or in "
                "a closed basin; give the breach inflow point explicitly (just below the "
                "dam).".format(plen, d_end))
    report["trace"] = {"length_mi": round(plen / MILE, 2), "points": len(path)}
    if tb_on and plan is None and tb_geom is not None:
        bounds, _tb_note = tbmod.union_bounds(bounds, terrain_src, tb_geom, dam, cs, cs)
        if _tb_note and _tb_note not in warnings:
            warnings.append(_tb_note)
            log(_tb_note)
    _b0 = bounds
    if plan is None and st.max_extent_mi:
        # 3.167.0: the first domain obeys max_extent_mi too (it was checked only when a domain
        # grew). The window keeps the dam and the inflow point and as much of the trace as fits.
        bounds, _cut = dsz.cap_bounds(
            bounds, st.max_extent_mi * MILE, [dam_xy, inflow_xy], list(path) + _tail_pts, cs,
            min(W, 0.05 * st.max_extent_mi * MILE))
        if _cut:
            _msg = ("The first domain was cut to the largest domain ({:.0f} mi, {}): it would "
                    "have been {:.0f} mi. The flood may leave it; raise max_extent_mi to give "
                    "it room.".format(st.max_extent_mi, " and ".join(_cut), max(
                        terrain.bounds_size(tuple(_b0))) / MILE))
            warnings.append(_msg)
            log(_msg)
            report["first_domain_cut_to_max_extent"] = {"axes": _cut, "max_extent_mi": st.max_extent_mi}
    if burner is not None:
        # 3.15.0: from here on the model reads are burned; the traced main channel and the
        # bridges stay as the DEM has them (crestburn.guard_cells)
        burner.arm([path], _bridge_points(st))
        if state.resumed:                # 3.195.0: before anything reads the flood's grid
            def _unburned(bnds):
                g = dem_for("lisflood", bnds, cs)
                edited = g.data.copy()
                _raise_crest_after_start(g, dam, st, tb_on, dam_xy, inflow_xy)
                return edited, g.data
            _crest_burn_checkpoint(state, burner, cs, model_dir, _unburned)
    _check_inflow_site(report, st, dam, dam_xy, inflow_xy, path, qa_ctx.get("downstream"),
                       plan is not None, warnings, log)
    np.savetxt(os.path.join(model_dir, "flow_trace.csv"), np.asarray(path), delimiter=",",
               header="x,y", comments="", fmt="%.2f")
    candidates = list(getattr(st, "culvert_candidates", None) or [])
    if not candidates:
        roads = getattr(st, "road_lines", None) or []
        if roads and len(path) >= 2:
            from .culvert_guess import guess_crossings
            candidates = guess_crossings(
                [[(float(p[0]), float(p[1])) for p in np.asarray(ln)] for ln in roads],
                [[(float(p[0]), float(p[1])) for p in path]])
    # 3.138.0: SARP / USGS crossing points place crossings (a road the roads layer lacks) and
    # type them (bridge / ford / culvert); they never size one (culvert_guess.apply_crossings)
    not_culverts = []
    from . import culvert_guess as _cg0
    _inv_all = list(getattr(st, "culvert_inventory", None) or [])
    # copies: placing moves x, y onto the road, and the bridge test measures from the given point
    _user = [dict(r) for r in getattr(st, "user_culverts", None) or []]
    _match_m = float(getattr(st, "culvert_match_m", _cg0.MATCH_M) or _cg0.MATCH_M)
    # 3.204.0: user culverts are placed after STRUCTURES filtering, then merged (user wins).
    # Merge waits until after placement so a user culvert skipped on a STRUCTURES line does
    # not stay in the inventory and size a leftover guess.
    if _user:
        n_user = sum(1 for r in _user if r.get("kind") == "culvert")
        report["user_culverts"] = {"loaded": n_user}
    _xpts = _cg0.split_crossings(_inv_all)[1]
    if _xpts and len(path) >= 2:
        _xlines = [[(float(p[0]), float(p[1])) for p in path]] + [
            [(float(p[0]), float(p[1])) for p in np.asarray(ln)]
            for ln in (getattr(st, "culvert_channel_lines", None) or [])]
        candidates, _xnotes = _cg0.apply_crossings(
            candidates, _xpts, _xlines, _match_m,
            tag=bool(getattr(st, "culvert_xing_tag", True)),
            add=bool(getattr(st, "culvert_xing_add", True)),
            minor_tag=bool(getattr(st, "culvert_xing_minor_tag", True)),
            minor_add=bool(getattr(st, "culvert_xing_minor_add", False)))
        for n in _xnotes:
            log(n)
        report["culvert_crossing_points"] = {
            "points": len(_xpts),
            "tagged": sum(1 for c in candidates if c.get("crossing_source") and
                          not c.get("from_crossing")),
            "added": sum(1 for c in candidates if c.get("from_crossing")),
            "sources": sorted({c.get("source") for c in _xpts})}
    _inv_culv = [r for r in _cg0.split_crossings(_inv_all)[0]
                 if (r.get("source") or "") != _cg0.USER_SOURCE
                 and not str(r.get("source") or "").startswith(_cg0.USER_SOURCE + " ")]
    _road_like = [xy for _n, xy in (getattr(st, "boann_breaklines", None) or [])] + \
        list(getattr(st, "road_lines", None) or []) + list(getattr(st, "rail_lines", None) or [])
    if _inv_culv and getattr(st, "culvert_inventory_all", True):
        if _road_like:
            _n0 = len(candidates)
            candidates, _inotes = _cg0.inventory_crossings(
                candidates, _inv_culv, _road_like, bounds, _match_m)
            for n in _inotes:
                log(n)
            report["culvert_inventory_off_path"] = {"added": len(candidates) - _n0}
    if candidates:
        from . import culvert_guess as cgmod
        match_m = float(getattr(st, "culvert_match_m", cgmod.MATCH_M) or cgmod.MATCH_M)
        # guesses and STRUCTURES together: a guess near an inventory structure is dropped
        if st.structures:
            candidates, dropped = cgmod.drop_near_structures(candidates, st.structures, match_m)
            if dropped:
                log("{} culvert guess(es) within {:.0f} m of a STRUCTURES line dropped".format(
                    len(dropped), match_m))
    if _user:
        from . import culvert_guess as cgmod
        candidates, _pnotes = cgmod.user_crossings(
            candidates, _user, _road_like, bounds, _match_m,
            structures=getattr(st, "structures", None))
        for n in _pnotes:
            log(n)
        placed_user = [r for r in _user if r.get("placed")]
        _n_inv = len(_inv_all)
        _inv_all, _unotes = cgmod.merge_user_inventory(_inv_all, placed_user, _match_m)
        for n in _unotes:
            log(n)
        st.culvert_inventory = _inv_all
        if report.get("user_culverts") is not None:
            report["user_culverts"]["placed"] = sum(
                1 for c in candidates if c.get("from_user"))
            report["user_culverts"]["inventory_dropped"] = _n_inv + len(placed_user) - len(_inv_all)
    if candidates:
        from . import culvert_guess as cgmod
        match_m = float(getattr(st, "culvert_match_m", cgmod.MATCH_M) or cgmod.MATCH_M)
        inv = cgmod.split_crossings(getattr(st, "culvert_inventory", None) or [])[0]
        if inv and candidates:
            candidates, mnotes = cgmod.match_inventory(candidates, inv, match_m)
            for n in mnotes:
                log(n)
                warnings.append(n)
        if candidates and _xpts:
            candidates, not_culverts, dnotes = cgmod.drop_not_culverts(candidates)
            for n in dnotes:
                log(n)
                warnings.append(n)
            if not_culverts:
                report["culvert_crossings_not_culverts"] = [
                    {"name": c.get("name"), "kind": c.get("kind"),
                     "crossing_source": c.get("crossing_source"),
                     "crossing_m": c.get("crossing_m")} for c in not_culverts]
    if candidates:
        from . import culvert_guess as cgmod
        n_match = sum(1 for c in candidates if c.get("match_m") is not None)
        n_inv_match = sum(1 for c in candidates if c.get("match_m") is not None
                          and not c.get("from_user"))
        burn = bool(getattr(st, "culvert_burn_matched", False))
        # H6-1: flag guessed cuts that cross the dam embankment (DWR dam line, not the point);
        # mark/report only - on_dam goes to the CSV and the report table, nothing is cut.
        n_on_dam = cgmod.mark_on_dam(candidates, getattr(dam, "crest_line_xy", None))
        csv_path = cgmod.write_candidates_csv(
            os.path.join(model_dir, "culvert_candidates.csv"), candidates + not_culverts)
        if n_on_dam:
            warnings.append(
                "{} guessed culvert cut(s) cross a DWR dam embankment line (marked on_dam in "
                "{}). A cut across a dam crest can lower it; review before using them.".format(
                    n_on_dam, os.path.basename(csv_path)))
            log(warnings[-1])
        if n_match:
            if burn:
                burned = cgmod.matched_structures(candidates)
                for b in burned:                     # 3.138.0
                    b.no_cut = not bool(getattr(st, "culvert_cut", True))
                try:
                    for n in cgmod.lidar_inverts(burned, terrain_src.read, min(cs, 1.0)):
                        log(n)
                except Exception as e:                           # noqa - never stop the run
                    log("matched culvert inverts not read from the LiDAR: {}".format(e))
                for m, b in zip([c for c in candidates if c.get("match_m") is not None],
                                burned):
                    m["invert_up_m"], m["invert_dn_m"] = b.invert_up_m, b.invert_dn_m
                st.structures = list(st.structures) + burned
            report["culvert_matches"] = cgmod.report_entries(candidates, burn)
            n_user_match = n_match - n_inv_match
            if n_user_match and not burn:
                warnings.append(
                    "{} user culvert(s) are listed in {} but NOT modelled: culvert_burn_matched / "
                    "CULVERT_BURN_MATCHED is off. Turn it on to use them.".format(
                        n_user_match, os.path.basename(csv_path)))
                log(warnings[-1])
            if n_inv_match:
                warnings.append(
                    "{} culvert guess(es) took their size from an inventory record within "
                    "{:.0f} m ({}); listed in {}.".format(
                        n_inv_match, float(getattr(st, "culvert_match_m", 75.0)),
                        "cut into the DEM" if burn else "not cut into the DEM; set "
                        "culvert_burn_matched to cut them", os.path.basename(csv_path)))
                log(warnings[-1])
        if len(candidates) > n_match:
            n_guess = len(candidates) - n_match
            if bool(getattr(st, "culvert_burn_guesses", False)):
                unmatched = [c for c in candidates if c.get("match_m") is None]
                if not bool(getattr(st, "culvert_xing_model", True)):
                    # 3.138.0: crossings placed by a SARP / USGS point are listed, not modelled
                    for c in unmatched:
                        if c.get("from_crossing"):
                            c["note"] = ("listed only: placed by a SARP / USGS crossing point; "
                                         "culvert_xing_model is off")
                    unmatched = [c for c in unmatched if not c.get("from_crossing")]
                gss = cgmod.guess_structures(unmatched)
                for g_ in gss:                       # 3.138.0
                    g_.no_cut = not bool(getattr(st, "culvert_cut", True))
                try:
                    for n in cgmod.lidar_inverts(gss, terrain_src.read, min(cs, 1.0)):
                        log(n)
                except Exception as e:                           # noqa - never stop the run
                    log("guessed culvert inverts not read from the LiDAR: {}".format(e))
                for c, g in zip(unmatched, gss):
                    c["invert_up_m"], c["invert_dn_m"] = g.invert_up_m, g.invert_dn_m
                    c["note"] = cgmod.GUESS_NOTE
                    c["burned"] = True
                st.structures = list(st.structures) + gss
                cgmod.write_candidates_csv(csv_path, candidates + not_culverts)
                report["culvert_guesses_cut"] = [
                    {"name": g.name, "width_m": g.width_m, "height_m": g.height_m,
                     "barrels": g.barrels, "shape": g.shape, "source": "guess",
                     "surveyed": False, "invert_up_m": g.invert_up_m,
                     "invert_dn_m": g.invert_dn_m, "on_dam": bool(c.get("on_dam"))}
                    for c, g in zip(unmatched, gss)]
                warnings.append(
                    "{} culvert candidate(s) where a road crosses a channel or the flow path "
                    "were cut into the DEM as GUESSED, UNVERIFIED culverts (one 1.2 x 0.9 m "
                    "box each, inverts from the LiDAR; size not surveyed). They are listed in "
                    "{}; the name starts with 'guess:'. Set culvert_burn_guesses "
                    "(CULVERT_BURN_GUESSES) off to list them only.".format(
                        n_guess, os.path.basename(csv_path)))
                if boann_links_on(st):           # 3.133.0
                    warnings[-1] += (" Boann's ACC engine models them as culvert links "
                                     "(HDS-5), not as cuts.")
            else:
                warnings.append(
                    "{} culvert candidate(s) where a road crosses a channel or the flow path. "
                    "They are listed in {} and are not cut into the DEM "
                    "(culvert_burn_guesses is off). "
                    "The name starts with 'guess:'. They were not surveyed.".format(
                        n_guess, os.path.basename(csv_path)))
            log(warnings[-1])
    if candidates and not bool(getattr(st, "culvert_cut", True)):
        warnings.append(
            "culvert_cut is off (CULVERT_CUT): guessed and inventory-matched culverts are not cut "
            "into the DEM. Boann's ACC engine (culvert links) and ANUGA still model them; an "
            "engine that can only cut (LISFLOOD-FP, Boann without culvert links) leaves them out.")
        log(warnings[-1])
    if candidates:
        # 3.138.0: the culverts this run models, as Boann's shared culvert file (boann prep)
        from . import culvert_guess as cgmod
        try:
            _cf, _nf = cgmod.write_shared_file(os.path.join(model_dir, cgmod.SHARED_FILE),
                                               candidates, report.get("work_crs"))
            if _cf:
                report["culvert_file"] = {"path": os.path.basename(_cf), "culverts": _nf}
                log("{} culvert(s) written to {} (Boann's shared culvert file)".format(
                    _nf, os.path.basename(_cf)))
        except Exception as e:                                   # noqa - never stop the run
            log("shared culvert file not written: {}".format(e))
    max_extent = st.max_extent_mi * MILE
    step = st.expand_step_mi * MILE
    duration_s = max(hy.duration_s, hy_nb.duration_s if hy_nb is not None else 0.0)
    sim_time = plan["sim_time"] if plan is not None else _auto_sim_time(duration_s, bounds, st)
    if plan is None and getattr(st, "seed_plan", None):
        # 3.112.0: and on the first run's clock at least (FV1 arrives later than ACC, so the
        # spread rule may lengthen it again)
        sim_time = max(sim_time, float(st.seed_plan["sim_time"]))
    width = hy.params.get("avg_breach_width_ft")
    inlet_w = st.inflow_width_m or max(cs, (width or 100.0) * FT)
    inline = anmod.inlet_line(inflow_xy, direction, inlet_w)
    if st.sim_time_hr:
        clock_s = st.sim_time_hr * 3600.0
        # 3.125.0 (D37): stop only when the outflow has not peaked yet. A 6 h clock on a flood
        # whose breach opens at 30 h used to finish as a success with no water. A clock that
        # covers the peak and only clips the tail still warns, as before, and still runs.
        peak_s = float(hy.t_s[int(hy.q_cms.argmax())]) if len(getattr(hy, "q_cms", ())) else 0.0
        if clock_s + 1.0 < peak_s:
            raise brmod.BreachInputError(
                "The simulation duration ({:.1f} h) ends before the breach hydrograph peaks "
                "({:.1f} h), so the breach would not reach the valley. Leave the duration "
                "automatic, or set it at least as long as the hydrograph. Nothing was solved."
                .format(st.sim_time_hr, peak_s / 3600.0))
        if clock_s < duration_s:
            warnings.append("The simulation duration ({:.1f} h) is shorter than the breach "
                            "hydrograph ({:.1f} h); the rest of the breach volume never enters the "
                            "model. Leave the duration automatic or lengthen it.".format(
                                st.sim_time_hr, duration_s / 3600.0))
    if st.structures:
        report["structures"] = structmod.describe(st.structures, boann_links_on(st))
        # v3.10.16: the structures as the run used them (inverts after the LiDAR check, matched
        # culverts added), for the HEC-RAS model builder
        report["structures_used"] = [s.to_dict() for s in st.structures]
        json.dump([s.to_dict() for s in st.structures],
                  open(os.path.join(model_dir, "structures.json"), "w", encoding="utf-8"), indent=2)
    # 3.162.0: the inventory's bridges (NBI / NDDOT, work CRS), for the HEC-RAS export's bridge
    # openings at guessed culverts (hecras_bridges; Absaraka D2). Report only: the run key and
    # the flood are unchanged
    from . import hecras_bridges as _hbr
    _ibr = _hbr.report_records(getattr(st, "culvert_inventory", None))
    if _ibr:
        report["inventory_bridges"] = _ibr

    # --- S7 (3.22.x): road / rail / STRUCTURES crossings still blocked after the cuts ------
    # Report only; never fails a run. Walk the flow path on the model DEM AFTER the culvert,
    # bridge and notch cuts and record where an embankment still walls the channel. This reads
    # the DEM and writes report["crossing_check"] and one warning only - it cuts nothing and
    # changes no breach, hydrograph, raster, extent, arrival, storage or routing value.
    try:
        _cross_lines = (list(getattr(st, "road_lines", None) or [])
                        + list(getattr(st, "rail_lines", None) or [])
                        + [s.line for s in (st.structures or [])])
        # 3.195.0: a finished flood keeps its own check (its warning is saved with it). A new one
        # would read the first domain's grid with the 1 m ground of today, not of the flood.
        _kept = state.get("crossing_check") if state.get("lisflood_done") else None
        if _kept is not None:
            if _kept:
                report["crossing_check"] = _kept
        elif _cross_lines and len(path) >= 2:
            # 3.157.0: check the DEM the flood engine gets. With Boann culvert links the
            # culverts are NOT cut (flood_dem); a crossing at a linked culvert is listed as
            # "linked" (capacity-limited), not as a wall. LISFLOOD-FP keeps the all-cut DEM.
            _open = []
            _fb_left = []
            if boann_links_on(st):
                _cc_dem = dem_for(structmod.MODEL_BOANN_LINKS, bounds, cs)
                _sp, _fb, _nt = structmod.boann_culverts(st.structures, _cc_dem)
                _fb_left = [(s, nm) for s, nm in _fb if not getattr(s, "no_cut", False)]
                if _fb_left:
                    _cc_dem, _, _ = cond.Edits(notches=[s.notch(cs) for s, _n in _fb_left]
                                               ).apply(_cc_dem)
                _open = [np.array([sp["up"], sp["dn"]], dtype=float) for sp in _sp]
            else:
                _cc_dem = dem_for("lisflood", bounds, cs)
                # every culvert was cut into this DEM; one the planning trace misses is
                # still a wall if the cut did not open it
                _fb_left = [(s, s.name or "culvert") for s in (st.structures or [])
                            if s.kind == structmod.KIND_CULVERT and not getattr(s, "no_cut", False)]
            _cc = structmod.crossing_barriers(_cc_dem, path, _cross_lines, cs, open_lines=_open)
            # 3.160.0: the planning trace is one steepest-descent line. A fallback culvert
            # off it (Absaraka 35TH ST SE: the trace had already left the channel) was never
            # measured. Walk each fallback culvert as well; a barrier already listed is kept.
            if _fb_left:
                _cc = structmod.merge_crossing_checks(
                    _cc, _cc_dem,
                    [structmod.extended_trace(s.line, cs) for s, _nm in _fb_left],
                    _cross_lines, cs, open_lines=_open)
            state.data["crossing_check"] = _cc or {}
            if _cc:
                for _b in _cc["barriers"] + _cc.get("linked_barriers", []):
                    _i = _b.get("line_index", -1)
                    _ns = len(_cross_lines) - len(st.structures or [])
                    if _i >= _ns and st.structures:
                        _b["structure"] = st.structures[_i - _ns].name
                report["crossing_check"] = _cc
                if _cc["blocked"]:
                    _what = ("road/rail" if (getattr(st, "road_lines", None)
                                             or getattr(st, "rail_lines", None)) else "structure")
                    _cw = ("{} " + _what + " crossing(s) are still blocked after "
                           "the culvert and bridge cuts (worst residual embankment {:.2f} m "
                           "above the upstream channel, at {:g} m cells), on the flow path or "
                           "at a culvert the flow path does not cross. The model holds that "
                           "embankment as a wall there; add or widen a culvert, bridge or "
                           "notch, or model at a finer cell. Report only; the run is "
                           "unchanged.").format(_cc["blocked"], _cc["worst_height_m"],
                                                _cc["cell_m"])
                    warnings.append(_cw)
                    log(_cw)
    except Exception as _cc_err:                 # noqa - a report check never stops the run
        log("crossing check skipped: {}".format(_cc_err))

    # --- LISFLOOD-FP run helper -----------------------------------------------------
    def gauge_list(bnds, gauges):
        gl = []
        for g in (gauges or []):
            gdir, _ = _direction_at(path, g["xy"])
            w_full = max(terrain.bounds_size(bnds))
            gg = lfmod.gauge_section(g["xy"], gdir, w_full)
            gg["name"] = g["name"]
            if not (bnds[0] < g["xy"][0] < bnds[2] and bnds[1] < g["xy"][1] < bnds[3]):
                msg = "Gauge '{}' is outside the model domain; no discharge record.".format(
                    g["name"])
                if msg not in warnings:
                    warnings.append(msg)
                continue
            # 3.20.4: LISFLOOD-FP measures a shorter section the nearer the gauge is to the
            # east (E/W gauges) or south (N/S gauges) edge of the model: say so when the
            # section is short enough to miss part of a flood
            reach = lfmod.gauge_reach_m(
                g["xy"][0] - bnds[0], g["xy"][1] - bnds[1], gg["direction"],
                int(round((bnds[2] - bnds[0]) / cs)), int(round((bnds[3] - bnds[1]) / cs)), cs)
            if reach < min(w_full, GAUGE_SHORT_SECTION_M):
                msg = ("Gauge '{}' is {:,.0f} m from the {} edge of the model, and LISFLOOD-FP "
                       "measures a section no longer than that there ({:,.0f} m, centred on "
                       "the gauge): flow further out is not in its record. Move the gauge or "
                       "extend the model that way.".format(
                           g["name"], reach, "east" if gg["direction"] in ("E", "W") else "south",
                           reach))
                if msg not in warnings:
                    warnings.append(msg)
            gl.append(gg)
        return gl

    def extra_sources(sim_s):
        if amb_cms <= 0:
            return []
        return [{"name": "ambient", "xy": inflow_xy, "line": inline,
                 "t_s": [0.0, sim_s + 3600.0], "q_cms": [amb_cms, amb_cms]}]

    frames = int(st.snapshot_frames or (24 if st.animation else 0))

    def snap_for(sim_s):
        return max(60.0, round(sim_s / frames / 60.0) * 60.0) if frames > 0 else None

    def closed_edges():
        """H6 / v3.11.0: the near-dam FV1 refine run closes the box edges that face the
        reservoir, so an FV1 free edge cannot import reservoir water into the fine grid.
        Returns () for an ordinary run (st.close_upstream_edges unset)."""
        if getattr(st, "close_upstream_edges", False):
            from . import refine as refmod
            return refmod.upstream_edges(direction)
        return ()

    # 3.15.1: stable ACC settings once a run of this dam lost its mass balance (lfmod.STABLE_*).
    # A resumed run picks them up from the marker its LISFLOOD-FP folder was left with.
    # 3.88.0: "kind" says which re-run engaged them: the mass balance (theta and CFL) or a
    # checkerboarded peak surface (lfmod.checkerboard: the CFL only).
    stability = {"on": False, "kind": None, "events": []}
    _marker0 = os.path.join(model_dir, "lisflood", lfmod.STABILITY_MARKER)
    if state.resumed and os.path.exists(_marker0):
        stability["on"] = True
        stability["kind"] = _stability_marker_kind(_marker0)

    def stable_kw():
        # 3.41.0: the sub-grid FV coarsening factor is a mesh choice, not a stability knob, so it is
        # forwarded whether or not the stability fallback is engaged (only theta/cfl change then).
        kw = {}
        if getattr(st, "user_subgrid_r", None) is not None:
            kw["subgrid_r"] = int(st.user_subgrid_r)
        if getattr(st, "user_subgrid_upwind", False):
            kw["subgrid_upwind"] = True
        if getattr(st, "boann_precision", None):
            kw["boann_precision"] = st.boann_precision
        if stability["on"] and stability["kind"] == lfmod.STABILITY_KIND_CHECKER and \
                getattr(st, "lisflood_solver", lfmod.SOLVER_ACC) == lfmod.SOLVER_ACC:
            # 3.88.0: a checkerboarded run is cured by the smaller time step alone; theta stays
            # the user's (or the engine's own 1.0), so the flood is not damped
            if getattr(st, "user_theta", None) is not None:
                kw["theta"] = float(st.user_theta)
            kw["cfl"] = lfmod.checker_cfl(getattr(st, "user_cfl", None))
            return kw
        if stability["on"] and getattr(st, "lisflood_solver", lfmod.SOLVER_ACC) == \
                lfmod.SOLVER_ACC:
            kw["theta"] = lfmod.STABLE_THETA
            kw["cfl"] = lfmod.stable_cfl(st.lisflood_exe)
            return kw
        # 3.39.0: the Courant number / theta the user set in the run tool (None = engine default).
        # The stability fallback above still wins once a run has lost its mass balance.
        if getattr(st, "user_theta", None) is not None:
            kw["theta"] = float(st.user_theta)
        if getattr(st, "user_cfl", None) is not None:
            kw["cfl"] = float(st.user_cfl)
        elif getattr(st, "lisflood_solver", lfmod.SOLVER_ACC) == lfmod.SOLVER_ACC and \
                not lfmod.is_builtin(st.lisflood_exe) and not lfmod.is_gpu_any(st.lisflood_exe):
            # 3.105.0: LISFLOOD-FP's own ACC exe runs at CFL 0.6, as Boann's ACC family does by
            # its own default (Boann 8.0.0); LISFLOOD-FP 8.3 would take 0.7
            kw["cfl"] = lfmod.ACC_CFL
        return kw

    # audit P2: the wall-clock record of every LISFLOOD-FP pass (report["lisflood_wall"]) and the
    # one warning when a pass's time step collapsed (the run itself goes on)
    wall = report.setdefault("lisflood_wall", {"runs": [], "budget_s": None})
    wall_t0 = time.time()

    def _note_wall(lst, what):
        ent = {"run": what, "limit_s": getattr(lst, "wall_limit_used", None)}
        dc = getattr(lst, "dt_collapsed", None)
        if dc:
            ent["dt_collapsed_at_hr"] = round(dc[0] / 3600.0, 3)
            ent["dt_collapsed_s"] = dc[1]
            msg = ("LISFLOOD-FP's time step collapsed to {:.3g} s at {:.2f} h of {} (a sign the "
                   "solver went unstable); check the volume error and the depth pattern near "
                   "the deepest water.".format(dc[1], dc[0] / 3600.0, what))
            if msg not in warnings:
                warnings.append(msg)
        wall["runs"].append(ent)

    def wall_budget_s():
        """The budget (s) of all LISFLOOD-FP passes of the growth loop together: the setting,
        else max_iterations x the per-run limit the first pass ran under (the estimate-scaled
        limit when this computer's speed is known, else 24 h)."""
        v = float(getattr(st, "max_total_wall_s", 0.0) or 0.0)
        if v > 0:
            return v
        first = (wall["runs"][0].get("limit_s") if wall["runs"] else None) or \
            lfmod.wall_limit_s(getattr(st, "max_wall_s", 0.0))
        return float(st.max_iterations) * float(first)

    sgc_cache = {}

    def sgc_for(dem, tag=""):
        """3.26.0: the sub-grid channels of this pass's DEM (None while they are off). Built once
        per grid (the stability re-run and a resume reuse them)."""
        if not getattr(st, "lisflood_sgc", False) or getattr(st, "near_dam_fv1", False):
            return None
        key = (dem.x0, dem.y0, dem.dx, dem.data.shape)
        ch = sgc_cache.get(key)
        if ch is None:
            up_km2 = float(getattr(st, "sgc_upstream_sqmi", 0.0) or 0.0) * 2.589988110336
            ch = sgcmod.build(dem, inflow_rc=dem.rc(*inflow_xy), upstream_km2=up_km2 or None,
                              min_area_km2=float(st.sgc_min_area_km2),
                              curve=tuple(float(v) for v in st.sgc_curve),
                              channel_n=float(st.sgc_channel_n), start=str(st.sgc_start))
            sgc_cache[key] = ch
            line = sgcmod.describe(ch.info)
            log(line + " (lisflood{})".format(tag))
            report["sgc"] = dict(ch.info)
            if not ch.info.get("upstream_km2") and line not in warnings:
                warnings.append(line)
        return ch

    def flood_dem_held(tag, bnds):
        """3.195.0: flood_dem; the crest burn keeps what it did to this grid for the rest of the
        run. The breach flood's is what the report says, and the checkpoint keeps it from the
        next save on."""
        if burner is None:
            return flood_dem(bnds, cs)
        if not tag:
            burner.flood = None
        dem, cv_links = flood_dem(bnds, cs)
        ground = burner.hold(dem)
        if not tag:
            burner.flood = ground
            if ground is not None and not burner.unknown:
                state.data["crest_burn"] = crestburn.pack_ground(ground)
        return dem, cv_links

    def lisflood_run(tag, hyd, bnds, sim_s, prog, gauges=None, snap=None):
        dem, cv_links = flood_dem_held(tag, bnds)
        man = manning_for(bnds, cs, dem)
        # A notch in the bed needs the crest up before the reservoir is staged. Off, the
        # crest is raised after the start depth, as before, so that order does not move.
        tb_spec = None
        # The no-breach baseline (tag "_base") keeps the intact dam: no notch, and the crest
        # is raised after the start depth, below. Every other pass with the option on stages
        # the notch, which needs the crest up first.
        if _notch_this_pass(tag, tb_on):
            init, tb_spec = _stage_notch_pass(dem, dam, st, dam_xy, inflow_xy, tb_geom,
                                              lambda: start_depth(dem, bnds, cs), warnings, log)
        else:
            init = start_depth(dem, bnds, cs)
        gl = gauge_list(bnds, gauges)
        chans = sgc_for(dem, tag)

        def settings():
            return lfmod.LisfloodSettings(
                st.lisflood_exe, st.threads, st.manning_n, man, arrival_m,
                sim_s, massint_s=st.gauge_massint_s if gl else 300.0,
                initial_depth=init, gauges=gl, snapshot_s=snap,
                extra_sources=extra_sources(sim_s),
                solver=getattr(st, "lisflood_solver", lfmod.SOLVER_ACC),
                closed_edges=closed_edges(),
                allow_unpatched=getattr(st, "allow_unpatched", False),
                limit_slopes=getattr(st, "lisflood_limit_slopes", True),
                max_wall_s=getattr(st, "max_wall_s", 0.0) or 0.0,          # audit P2
                rate=getattr(st, "lisflood_rate", None) or lfmod.known_rate(st.lisflood_exe),
                sgc=chans,
                terrain_breach=tb_spec,
                culverts=cv_links,
                storm=stormmod.settings_storm(st, log),
                breaklines=opened_breaklines(dem),
                **stable_kw())
        lst = settings()
        wd = os.path.join(model_dir, "lisflood" + tag)
        if snap:        # snapshots of an earlier (smaller) run must not mix with these
            for _i, fp in lfmod.snapshot_files(wd):
                for ext in (".wd", ".Vx", ".Vy"):
                    try:
                        os.remove(fp[:-3] + ext)
                    except OSError:
                        pass
        # Off: raised after the start depth, on the dam's own line, as before. On, only the
        # no-breach baseline gets here (the breach pass raised before staging, above).
        if not _notch_this_pass(tag, tb_on):
            _raise_crest_after_start(dem, dam, st, tb_on, dam_xy, inflow_xy, warnings, log)
        marker = os.path.join(wd, lfmod.STABILITY_MARKER)
        if not stability["on"] and os.path.exists(marker):
            os.remove(marker)
        par = lfmod.write_inputs(wd, dem, inflow_xy, hyd, lst, inflow_line=inline, cancel=cancel)
        _nd_msg = lfmod.nodata_edges_message(lst)
        if _nd_msg:
            log(_nd_msg)
            if _nd_msg not in warnings:
                warnings.append(_nd_msg)
        if model_terrain.enabled(st):            # 3.17.7: the grid this pass runs on
            model_terrain.write_lisflood_terrain(dem, wd, log)
        runtime = lfmod.run(wd, par, lst, prog, cancel, log)
        _note_wall(lst, "lisflood" + tag)
        if getattr(lst, "unpatched_used", False):
            if lfmod.PATCH_MISSING_WARNING not in warnings:
                warnings.append(lfmod.PATCH_MISSING_WARNING)
            report["lisflood_unpatched"] = True
        env = lfmod.read_results(wd, dem, lst, hyd)
        err = env.stats.get("max_volume_error_pct")
        # 3.88.0: the mass-balance re-run also takes over from the CFL-only settings of a
        # checkerboard re-run (it is the stronger cure)
        if (stability["kind"] != lfmod.STABILITY_KIND_MASS
                and getattr(st, "lisflood_stability_retry", True)
                and lst.solver == lfmod.SOLVER_ACC and err is not None
                and err > lfmod.STABILITY_RETRY_PCT):
            stability["on"] = True
            stability["kind"] = lfmod.STABILITY_KIND_MASS
            eng_nm = lfmod.engine_name(st.lisflood_exe)   # "LISFLOOD-FP" or the Boann engine
            log("{} lost its mass balance ({:.1f}% of the injected volume); running "
                "it again with theta {:g} and CFL {:g}.".format(eng_nm, err, lfmod.STABLE_THETA,
                                                                lfmod.stable_cfl(st.lisflood_exe)))
            lst = settings()
            par = lfmod.write_inputs(wd, dem, inflow_xy, hyd, lst, inflow_line=inline, cancel=cancel)
            runtime += lfmod.run(wd, par, lst, prog, cancel, log)
            _note_wall(lst, "lisflood" + tag + " (stable re-run)")
            env = lfmod.read_results(wd, dem, lst, hyd)
            err2 = env.stats.get("max_volume_error_pct")
            ev = {"run": "lisflood" + tag, "error_pct": err, "stable_error_pct": err2,
                  "theta": lfmod.STABLE_THETA, "cfl": lfmod.stable_cfl(st.lisflood_exe)}
            stability["events"].append(ev)
            report["lisflood_stability"] = {"stable_settings": True,
                                            "kind": lfmod.STABILITY_KIND_MASS,
                                            "theta": lfmod.STABLE_THETA,
                                            "cfl": lfmod.stable_cfl(st.lisflood_exe),
                                            "events": stability["events"]}
            warnings.append(
                "{} lost its mass balance with its default settings (volume error "
                "{:.1f}% of the injected volume: the solver made water). The run was repeated "
                "with theta {:g} and CFL {:g} (volume error now {}%), and every later run of "
                "this dam uses them. The results come from the repeated run.".format(
                    eng_nm, err, lfmod.STABLE_THETA, lfmod.stable_cfl(st.lisflood_exe),
                    "?" if err2 is None else "{:.2f}".format(err2)))
        # 3.88.0: a run can go unstable and KEEP its mass balance: its peak water surface is a
        # checkerboard (lfmod.checkerboard). The plain ACC engines are run again with a smaller
        # time step (CFL only); the others, and a run already at that CFL, are flagged.
        _old = stability.setdefault("checker_msgs", {}).pop(tag, None)
        if _old in warnings:                 # this pass replaces the last one of the same grid
            warnings.remove(_old)
        if (report.get("lisflood_checkerboard") or {}).get("run") == "lisflood" + tag:
            report.pop("lisflood_checkerboard", None)
        if lst.solver == lfmod.SOLVER_ACC and chans is None \
                and lfmod.is_checkerboard(env.stats):
            eng_nm = lfmod.engine_name(st.lisflood_exe)
            pct = env.stats.get("checkerboard_pct")
            cfl_new = lfmod.checker_cfl(getattr(st, "user_cfl", None))
            cfl_now = lst.cfl if lst.cfl is not None else lfmod.acc_default_cfl(st.lisflood_exe)
            can_rerun = (not stability["on"] and getattr(st, "lisflood_stability_retry", True)
                         and not lfmod.is_gpu_shock(st.lisflood_exe)
                         and not lfmod.is_builtin(st.lisflood_exe)
                         and cfl_new < cfl_now - 1e-9)
            if can_rerun:
                stability["on"] = True
                stability["kind"] = lfmod.STABILITY_KIND_CHECKER
                log("{}'s peak water surface is checkerboarded ({:.2f}% of its deep cells stand "
                    "above or below all four neighbours): the run went unstable. Running it again "
                    "with CFL {:g}.".format(eng_nm, pct, cfl_new))
                lst = settings()
                par = lfmod.write_inputs(wd, dem, inflow_xy, hyd, lst, inflow_line=inline, cancel=cancel)
                runtime += lfmod.run(wd, par, lst, prog, cancel, log)
                _note_wall(lst, "lisflood" + tag + " (stable re-run)")
                env = lfmod.read_results(wd, dem, lst, hyd)
                pct2 = env.stats.get("checkerboard_pct")
                ev = {"run": "lisflood" + tag, "kind": lfmod.STABILITY_KIND_CHECKER,
                      "checkerboard_pct": pct, "stable_checkerboard_pct": pct2,
                      "theta": lst.theta, "cfl": lst.cfl}
                stability["events"].append(ev)
                report["lisflood_stability"] = {"stable_settings": True,
                                                "kind": lfmod.STABILITY_KIND_CHECKER,
                                                "theta": lst.theta, "cfl": lst.cfl,
                                                "events": stability["events"]}
                warnings.append(
                    "{} went unstable with its default time step: its peak water surface was a "
                    "checkerboard ({:.2f}% of the deep cells stood above or below all four "
                    "neighbours by more than {:g} m) although its volume balanced. The run was "
                    "repeated with CFL {:g} ({}% now), and every later run of this dam uses it. "
                    "The results come from the repeated run.".format(
                        eng_nm, pct, lfmod.CHECKER_JUMP_M, cfl_new,
                        "?" if pct2 is None else "{:.2f}".format(pct2)))
            if lfmod.is_checkerboard(env.stats):
                msg = ("{}'s peak water surface is a checkerboard ({:.2f}% of the deep cells "
                       "stand above or below all four neighbours by more than {:g} m): the "
                       "solver went unstable, and the depths and water levels of lisflood{} are "
                       "not reliable where the water is deep.{}".format(
                           eng_nm, env.stats.get("checkerboard_pct"), lfmod.CHECKER_JUMP_M, tag,
                           "" if lfmod.is_builtin(st.lisflood_exe) else
                           " Run it again with a smaller CFL (the run tool's CFL setting, or "
                           "model.cfl in the command-line config)."))
                warnings.append(msg)
                stability["checker_msgs"][tag] = msg
                report["lisflood_checkerboard"] = {
                    "run": "lisflood" + tag, "pct": env.stats.get("checkerboard_pct"),
                    "cells": env.stats.get("checkerboard_rough_cells")}
        # 3.101.0: a few cells that blew up while the rest of the peak surface is sound
        # (lfmod.spikes; Absaraka's 17 ft Casselton cell on 3.57.0) are too few to re-run for:
        # they are reported, with where they are, on every engine
        _old = stability.setdefault("spike_msgs", {}).pop(tag, None)
        if _old in warnings:                 # this pass replaces the last one of the same grid
            warnings.remove(_old)
        if (report.get("lisflood_spikes") or {}).get("run") == "lisflood" + tag:
            report.pop("lisflood_spikes", None)
        n_spk = int(env.stats.get("spike_cells") or 0)
        if n_spk and not lfmod.is_checkerboard(env.stats):
            where = env.stats.get("spikes") or []
            msg = ("{}'s peak water surface has {} isolated spike{} in lisflood{}: a cell whose "
                   "peak water level stands more than {:.1f} ft above or below all four "
                   "neighbours, away from the inflow ({}). That is the solver blowing up in "
                   "one place, not the flood: the depth, velocity and hazard at {} are not "
                   "reliable. Check {} on the maps; a run with a smaller CFL (the run tool's "
                   "CFL setting, or model.cfl in the command-line config) normally removes "
                   "{}.".format(
                       lfmod.engine_name(st.lisflood_exe), n_spk, "" if n_spk == 1 else "s",
                       tag, lfmod.SPIKE_JUMP_M / FT,
                       "; ".join("{:+.1f} ft at {:.0f}, {:.0f}".format(j, x, y)
                                 for x, y, j in where[:3]),
                       "that cell" if n_spk == 1 else "those cells",
                       "it" if n_spk == 1 else "them", "it" if n_spk == 1 else "them"))
            warnings.append(msg)
            log(msg)
            stability["spike_msgs"][tag] = msg
            report["lisflood_spikes"] = {"run": "lisflood" + tag, "cells": n_spk,
                                         "where_x_y_jump_ft": where}
        if stability["on"] and lst.solver == lfmod.SOLVER_ACC:
            with open(marker, "w") as f:
                json.dump({"theta": lst.theta, "cfl": lst.cfl,
                           "kind": stability["kind"] or lfmod.STABILITY_KIND_MASS}, f)
            report.setdefault("lisflood_stability", {"stable_settings": True,
                                                     "kind": stability["kind"]
                                                     or lfmod.STABILITY_KIND_MASS,
                                                     "theta": lst.theta, "cfl": lst.cfl,
                                                     "events": stability["events"]})
        # 3.16.0: a main-run solver other than ACC must write the maximum velocity (checked
        # before the run by _check_solver; this catches a build that stops doing so)
        if lst.solver != lfmod.SOLVER_ACC and not getattr(st, "near_dam_fv1", False) and \
                not env.stats.get("velocity_written", True):
            raise lfmod.ModelError(
                "LISFLOOD-FP's {} run wrote no maximum velocity (.maxVc), which the hazard "
                "classification needs. Use ACC.".format(
                    lfmod.SOLVER_SHORT.get(lst.solver, lst.solver)))
        if tb_spec is not None:
            _tb_pool = tbmod.read_pool(os.path.join(wd, "results", "run.pool"))
            report["terrain_breach"] = tbmod.report_entry(tb_spec, _tb_pool, dem.dx)
            for _tb_note in (tbmod.storage_warning(tb_spec),
                             tbmod.resolution_warning(tb_spec, dem.dx)):
                if _tb_note and _tb_note not in warnings:
                    warnings.append(_tb_note)
                    log(_tb_note)
        return env, dem, init, runtime, wd, lst


    def load_lisflood(tag, hyd, bnds, sim_s):
        """Results of a finished run (resume)."""
        dem, cv_links = flood_dem_held(tag, bnds)
        man = manning_for(bnds, cs, dem)
        tb_spec = None
        if _notch_this_pass(tag, tb_on):
            init, tb_spec = _stage_notch_pass(dem, dam, st, dam_xy, inflow_xy, tb_geom,
                                              lambda: start_depth(dem, bnds, cs))
        else:
            init = start_depth(dem, bnds, cs)
            # The baseline run raised the crest after the start depth and did not cut a notch.
            # (Option off, a resume reads the grid as it always has, without the raise.)
            if tag == "_base" and tb_on:
                _raise_crest_after_start(dem, dam, st, tb_on, dam_xy, inflow_xy)
        gl = gauge_list(bnds, st.gauges)
        lst = lfmod.LisfloodSettings(st.lisflood_exe, st.threads, st.manning_n, man, arrival_m,
                                     sim_s, massint_s=st.gauge_massint_s if gl else 300.0,
                                     initial_depth=init, gauges=gl,
                                     extra_sources=extra_sources(sim_s),
                                     solver=getattr(st, "lisflood_solver", lfmod.SOLVER_ACC),
                                     closed_edges=closed_edges(),
                                     limit_slopes=getattr(st, "lisflood_limit_slopes", True),
                                     sgc=sgc_for(dem, tag),
                                     terrain_breach=tb_spec,
                                     culverts=cv_links,
                                     storm=stormmod.settings_storm(st),
                                     breaklines=opened_breaklines(dem),
                                     **stable_kw())
        wd = os.path.join(model_dir, "lisflood" + tag)
        lfmod.breaklines_on_grid(lst, dem)       # 3.154.0: the lines its deck held
        env = lfmod.read_results(wd, dem, lst, hyd)
        if tb_spec is not None:
            _tb_pool = tbmod.read_pool(os.path.join(wd, "results", "run.pool"))
            report["terrain_breach"] = tbmod.report_entry(tb_spec, _tb_pool, dem.dx)
            for _tb_note in (tbmod.storage_warning(tb_spec),
                             tbmod.resolution_warning(tb_spec, dem.dx)):
                if _tb_note and _tb_note not in warnings:
                    warnings.append(_tb_note)
                    log(_tb_note)
        return env, dem, init

    # M5: a run on the built-in engine is a SCREENING approximation, not LISFLOOD-FP. Say so
    # prominently before anything runs, so the numbers are never mistaken for LISFLOOD-FP's.
    if lfmod.is_builtin(st.lisflood_exe):
        bmsg = ("This run uses the BUILT-IN screening engine (local inertial, in numpy), NOT "
                "LISFLOOD-FP. The results are preliminary estimates: near-breach velocities may "
                "be understated (which can lower the depth-velocity hazard zone) and nothing has "
                "been validated against LISFLOOD-FP. Do not use them as the basis of a final "
                "hazard classification or loss-of-life determination without a LISFLOOD-FP run.")
        if bmsg not in warnings:
            warnings.append(bmsg)
            log(bmsg)
    # the device Boann is expected to use; after the passes the report names the one(s) used
    boann_on = (lfmod.gpu_backend_note(st.lisflood_exe, getattr(st, "boann_precision", None))
                if lfmod.is_gpu_any(st.lisflood_exe) else "")
    if lfmod.is_gpu(st.lisflood_exe):
        # 3.168.0: Boann's ACC is the suite's own clean-room local-inertial solver (Boann 8.7.0+),
        # and the final run for a result you sign is Boann FV1 (Runner 3.136.0), not LISFLOOD-FP
        gmsg = ("This run uses Boann, fast (ACC: the local-inertial scheme of Bates et al. 2010, "
                "on {}), not LISFLOOD-FP itself. It matches LISFLOOD-FP 8.3 within millimetres "
                "across the test cases (DWR-2801 at 30 m, Lake Delhi 2010) where the water is "
                "under 10 m (33 ft) deep; LISFLOOD-FP limits the flow of deeper water and Boann does "
                "not, so there the two differ. ACC is for "
                "screening and everyday runs: for an EAP map or a class you sign, run it again "
                "with 'Final run (EAP): Boann FV1 on 4 m cells' ticked.".format(boann_on))
        if gmsg not in warnings:
            warnings.append(gmsg)
            log(gmsg)
    if lfmod.is_gpu_subli(st.lisflood_exe):
        lmsg = ("This run uses Boann NIT, sub-grid local inertial (on {}), not LISFLOOD-FP "
                "itself: the local-inertial scheme on cells {} times the DEM cell, each keeping "
                "its DEM sub-cells as exact stage tables (after Nithila Devi & Kuiry 2024), with "
                "hidden road and levee crests raised into the faces. Depth and water-surface "
                "rasters are written at the DEM cell; arrival time is that of the DEM cell's own "
                "level in its coarse cell and velocity that of the coarse cell. Each coarse cell "
                "holds one flat water level, so thin sheet flow over sloping fields runs down the "
                "ditches instead of spreading: the flood edge is narrower and arrives early "
                "(Soukup ravine, 16 m cells: 85% of the FV1 4 m wet area, about 10 min early). "
                "Confirm a final hazard classification with a LISFLOOD-FP or FV1 run."
                .format(boann_on, getattr(st, "user_subgrid_r", None) or 4))
        if lmsg not in warnings:
            warnings.append(lmsg)
            log(lmsg)
    if lfmod.is_gpu_shock(st.lisflood_exe):
        if lfmod.is_gpu_dg2(st.lisflood_exe):
            _scheme = "discontinuous Galerkin 2nd order (an RKDG2 solver of"
        elif lfmod.is_gpu_fv2(st.lisflood_exe):
            _scheme = "shock-capturing 2nd order (an HLLC finite-volume solver of"
        elif lfmod.is_gpu_subfv(st.lisflood_exe):
            _scheme = ("sub-grid finite volume (a coarse HLLC solver, each cell keeping its LiDAR "
                       "sub-cells as stage tables, of")
        elif lfmod.is_gpu_fvq(st.lisflood_exe):
            _scheme = ("shock-capturing on a block quadtree (an HLLC finite-volume solver, fine "
                       "cells where the ground needs them, of")
        else:
            _scheme = "shock-capturing (an HLLC finite-volume solver of"
        fmsg = ("This run uses Boann, {} the 2-D shallow-water equations, on {}), not LISFLOOD-FP "
                "itself. It is well balanced (lake at rest to machine precision) and reproduces the "
                "analytical dam-break (Ritter) solution; it is a different numerical scheme from "
                "LISFLOOD-FP, checked against HEC-RAS 2D, TRITON and laboratory dam breaks (see "
                "docs/USER_GUIDE.md, Which flood engine to pick).".format(_scheme, boann_on))
        if fmsg not in warnings:
            warnings.append(fmsg)
            log(fmsg)

    # --- LISFLOOD-FP with domain extension ----------------------------------------
    iterations = list(state.get("iterations", []))
    lf_env, dem, init_grid = None, None, None
    lst, wd = None, None
    lf_span = (5.0, 60.0 if not has_base else 45.0)
    start_it = state.get("next_it")        # H09: the domain-run number to resume at; the pass
    if start_it is None:                    # count no longer tracks it (clock/refill passes append
        start_it = len(iterations) + 1      # an entry without advancing `it`). Old checkpoints: fall back.
    saved_warn = state.get("warnings")
    if state.resumed and saved_warn:
        # what the crest burn did is written once, at the end (_crest_burn_report)
        warnings += [w for w in saved_warn if w not in warnings
                     and not w.startswith("Crest burn")]
    if state.resumed and iterations:
        bounds = tuple(state.get("next_bounds", bounds))
        sim_time = state.get("next_sim_time", sim_time)
    edge_info_all = []
    class_stop_all = []
    pre_base = None           # a no-breach run made for the class-stop rule (reused if final)
    if state.resumed and state.get("lisflood_done"):
        bounds = tuple(state.get("final_bounds"))
        sim_time = state.get("final_sim_time", sim_time)
        lf_env, dem, init_grid = load_lisflood("", hy, bounds, sim_time)
        log("Results loaded from the checkpoint ({}).".format(lfmod.engine_name(st.lisflood_exe)))
        start_it = st.max_iterations + 1
    max_it = 1 if plan is not None else st.max_iterations
    it = start_it
    refilled = False
    hole_filled = False                      # 3.74.0: enclosed holes filled from their rim
    hole_held = False
    stop_reason = None
    while it <= max_it:
        if cancel():
            raise lfmod.Cancelled("cancelled")
        base = lf_span[0] + (lf_span[1] - lf_span[0]) * (it - 1) / max_it
        span = (lf_span[1] - lf_span[0]) / max_it

        def prog(p, m, base=base, span=span, it=it):
            progress(base + span * p / 100.0, "run {}: {}".format(it, m))

        nx_ = int(round((bounds[2] - bounds[0]) / cs))
        ny_ = int(round((bounds[3] - bounds[1]) / cs))
        log("Run {} with {}: {:.1f} x {:.1f} mi, {:,} cells, {:.1f} h".format(
            it, lfmod.engine_name(st.lisflood_exe),
            (bounds[2] - bounds[0]) / MILE, (bounds[3] - bounds[1]) / MILE, nx_ * ny_,
            sim_time / 3600.0))
        lf_env, dem, init_grid, runtime, wd, lst = lisflood_run("", hy, bounds, sim_time, prog,
                                                                st.gauges, snap_for(sim_time))
        cover = float(np.isfinite(dem.masked()).mean())
        depth_eff = lf_env.depth.data
        if init_grid is not None:
            depth_eff = np.clip(depth_eff - np.nan_to_num(init_grid.data), 0.0, None)
        edges = terrain.edge_depths(depth_eff, dem.valid())
        depth_over = [e for e in terrain.EDGES if edges[e] > tol_m]
        # Grok audit 3.1 (3.16.8; ND 3.26.5): the depth rule alone let a wide sheet under the
        # tolerance carry 36-40% of the breach volume out of the model at Absaraka (DWR-2801)
        # with the domain never growing there. When outflow_extend_pct or more of the volume
        # has left, every edge that carries a real share of it (and is wet past the arrival
        # depth) moves out too. outflow_hit includes a deep edge that also meets the share, so
        # the log can say both rules; leak is only the edges the depth rule did not already flag.
        outflow_hit = []
        leak = []
        out_now = lf_env.stats.get("boundary_outflow_pct")
        ext_pct = getattr(st, "outflow_extend_pct", 0.0) or 0.0
        depth_ft = {k: round(v / FT, 2) for k, v in edges.items()}

        def edge_why(current):
            if not current:
                return ""
            return edge_extension_reason(
                [e for e in depth_over if e in current],
                [e for e in outflow_hit if e in current],
                st.edge_tolerance_ft, out_now, ext_pct if ext_pct else None, depth_ft)

        if plan is None and ext_pct > 0 and out_now is not None and out_now >= ext_pct:
            shares = terrain.edge_flux_shares(depth_eff, dem.valid())
            outflow_hit = [e for e in terrain.EDGES if edges[e] > arrival_m
                           and shares[e] >= OUTFLOW_EDGE_SHARE]
            leak = [e for e in outflow_hit if e not in depth_over]
            if leak:
                log("Flood leaves through {}; {} moves out too.".format(
                    edge_extension_reason([], leak, st.edge_tolerance_ft, out_now,
                                          ext_pct, depth_ft),
                    "that edge" if len(leak) == 1 else "those edges"))
        over = depth_over + leak
        phrase = edge_why(over)
        arr_max = float(np.nanmax(lf_env.arrival_hr.data)) if np.isfinite(
            lf_env.arrival_hr.data).any() else 0.0
        # v3.20.9: the area-based spread rule (spread_still_moving) replaces "any one cell
        # first wet in the last 10% of the clock". Wet = the rise over any initial pond water
        # (depth_eff) at the arrival depth; compared with the previous pass of this domain run
        # on the same DEM (never across a 3DEP refill or the ACC stability switch); cells under
        # pond water at the arrival depth from the start are left out (review).
        stable_now = bool(stability["on"])
        still_moving, spread = spread_still_moving(
            lf_env.arrival_hr.data, depth_eff, sim_time / 3600.0, dem.dx ** 2 / 4046.8564224,
            previous_pass_flooded_ac(iterations, it, sim_time / 3600.0, stable_now), arrival_m,
            init_m=init_grid.data if init_grid is not None else None)
        # 3.13.2 (DWR-4031 toe10m): "run" is the domain run (a clock extension keeps it,
        # by design); "pass" numbers every LISFLOOD-FP pass so the report can tell them apart.
        # v3.20.9: a re-run after a 3DEP refill keeps the run number too but is not a clock
        # extension (the previous pass is marked followed_by_dem_refill).
        rec = {"run": it, "pass": len(iterations) + 1,
               "clock_extension": bool(iterations) and iterations[-1].get("run") == it
               and not iterations[-1].get("followed_by_dem_refill"),
               "bounds": [round(b, 1) for b in bounds],
               "size_mi": [round((bounds[2] - bounds[0]) / MILE, 2),
                           round((bounds[3] - bounds[1]) / MILE, 2)],
               "cells": int(dem.data.size), "dem_coverage": round(cover, 4),
               "sim_time_hr": round(sim_time / 3600.0, 2), "runtime_min": round(runtime / 60, 1),
               "edge_max_depth_ft": depth_ft,
               "edges_over_tolerance": over, "edges_over_outflow": leak,
               "edges_over_both": [e for e in depth_over if e in set(outflow_hit)],
               "edge_extend_reason": phrase,
               "latest_arrival_hr": round(arr_max, 2),
               "spread": spread, "stable_settings": stable_now,
               "stats": lf_env.stats}
        iterations.append(rec)
        add_pass_notes(warnings, lf_env.notes, wd)        # 3.154.0
        # a finished pass has run.max / run.maxVc / run.inittm. Copy them now so a
        # growing domain still leaves depth, velocity, and arrival rasters and polygons.
        if st.write_final:    # per-run rasters off (the probabilistic/Monte-Carlo default):
            try:              # do not write Depth/Velocity/Arrival(Max)/Extent into every run
                _write_pass_products(out_folder, dem, lf_env, arrival_m, writer, it,
                                     init_grid if getattr(st, "breach_in_terrain", False) else None)
            except Exception as _e:
                log("Could not write pass {} products: {}".format(it, _e))
        nodata = ~dem.valid()
        touch_n = 0
        if nodata.any():
            from scipy.ndimage import binary_dilation
            touch = binary_dilation(nodata, structure=np.ones((3, 3), bool)) & (
                np.nan_to_num(lf_env.depth.data) > WET_M)
            touch_n = int(touch.sum())
            if touch_n and not refilled and plan is None:
                from . import dem_refill
                xs, ys = [], []
                rr, cc = np.nonzero(touch)
                for r, c in zip(rr, cc):
                    x, y = dem.xy(int(r), int(c))
                    xs.append(x); ys.append(y)
                cap = None
                if st.max_extent_mi:
                    half = st.max_extent_mi * MILE / 2.0
                    cap = (dam_xy[0] - half, dam_xy[1] - half, dam_xy[0] + half, dam_xy[1] + half)
                box = dem_refill.hole_bounds(xs, ys, MILE, cap)
                if box is None:
                    hole_held = True
                    stop_reason = "no-data outside the {:.0f} mi cap".format(st.max_extent_mi or 0)
                else:
                    tile = os.path.join(model_dir, "dem_refill.tif")
                    try:
                        # audit (fix I): a 3DEP refill reprojects the fetched tile into the DEM's
                        # CRS; an untagged terrain passes crs=None and fetch_3dep then defaults to
                        # EPSG:5070 - the Edenville-Sanford 2020 storm warped off-map and left a 0 m
                        # pit below Midland. Refuse at the refill with the real cause (covers the
                        # no-CRS ASCII path too), rather than defaulting; #397's check_tile still
                        # guards a tile that carries a CRS but holds no ground.
                        _dem_crs = getattr(dem, "crs_wkt", None)
                        if not _dem_crs:
                            raise ValueError(
                                "the terrain has no coordinate system, so a 3DEP refill cannot be "
                                "reprojected into it without silently defaulting to EPSG:5070; tag "
                                "the DEM's CRS, e.g. gdal_edit.py -a_srs EPSG:26914 <dem>")
                        dem_refill.fetch_3dep(box, cs, tile, crs=_dem_crs)
                        dem_refill.check_tile(tile)      # 3.20.14: no 0 m pit from a tile of no ground
                        refill_paths.append(tile)
                        refilled = True
                        # v3.20.9: the next pass re-runs this domain run on the refilled DEM:
                        # not a clock extension, and not comparable for the spread rule
                        rec["followed_by_dem_refill"] = True
                        msg = ("Wet cells sit on DEM no-data ({:,} cells). Requested one 3DEP "
                               "refill of that footprint plus 1 mile and will run again. "
                               "Dry no-data was left alone.".format(touch_n))
                        log(msg)
                        if msg not in warnings:
                            warnings.append(msg)
                        state.save(iterations=iterations, next_bounds=list(bounds),
                                   next_sim_time=sim_time, warnings=warnings, lisflood_done=False,
                                   next_it=it)
                        continue
                    except Exception as ex:
                        hole_held = True
                        stop_reason = "3DEP refill failed ({})".format(ex)
                        log(stop_reason)
            elif touch_n and refilled:
                hole_held = True
                stop_reason = "no-data after one refill"
            # 3.74.0 (batch 44, DWR-2631: Low against a record of Significant, the flood held
            # back by 28 wet cells of a 1 m LiDAR gap the 3DEP refill did not close): before
            # calling the run held, fill the ENCLOSED holes the flood touches from the ground
            # around them (dem_refill.fill_interior_holes) and run the same domain run again,
            # once. A hole on the DEM's outer edge or over HOLE_FILL_MAX_AC acres is left: it
            # still holds the run, with the warning below.
            if hole_held and touch_n and not hole_filled and plan is None:
                from . import dem_refill
                from scipy.ndimage import binary_dilation as _bd
                _fillable, _left = dem_refill.interior_holes(dem)
                _wet = np.nan_to_num(lf_env.depth.data) > WET_M
                _hit = _fillable & _bd(_wet, structure=np.ones((3, 3), bool))
                if _hit.any():
                    hole_filled = True
                    hole_held = False
                    refill_paths.append(dem_refill.HOLE_FILL)
                    rec["followed_by_dem_refill"] = True
                    msg = ("Wet cells sit on DEM no-data that {} did not fill ({:,} cells). The "
                           "enclosed holes the flood reaches ({:,} no-data cells, each at most "
                           "{:.0f} ac and inside surveyed ground) were filled from the ground "
                           "around them, and the same domain run was run again. Check the "
                           "filled cells (QA/DEM edits) if a channel or road runs through one."
                           .format("the 3DEP refill" if refilled else "a 3DEP refill",
                                   touch_n, int(_fillable.sum()),
                                   dem_refill.HOLE_FILL_MAX_AC))
                    log(msg)
                    if msg not in warnings:
                        warnings.append(msg)
                    stop_reason = None
                    state.save(iterations=iterations, next_bounds=list(bounds),
                               next_sim_time=sim_time, warnings=warnings, lisflood_done=False,
                               next_it=it)
                    continue
        if hole_held and not any("held up by a hole" in w for w in warnings):
            warnings.append(
                "Depth is held up by a hole in the terrain ({:,} wet cells still on no-data, {}). "
                "LISFLOOD-FP treats no-data as high ground. This is not a clock cutoff."
                .format(touch_n, stop_reason or "second hole"))
            break
        # receptors decide which edges still matter (ND 5.1.1(f))
        if over and st.receptors is not None and len(st.receptors) and plan is None:
            # 3.195.0: on the plain DEM, like the first flow trace (crestburn.py)
            with burner.paused() if burner is not None else contextlib.nullcontext():
                need, info = impmod.edge_decisions(
                    st.receptors, terrain_src, dem, depth_eff, over, tol_m,
                    st.impact_look_ahead_mi * MILE, st.planning_cell_m, cancel=cancel)
            rec["edge_decisions"] = info
            edge_info_all.append({"run": it, "edges": info})
            for e in over:
                if e not in need:
                    i = info[e]
                    msg = ("The flood leaves through the {} edge {:.1f} ft deep, but {}; the "
                           "domain stops growing there (ND 5.1.1(f)). Confirm nothing that "
                           "would change the classification lies beyond.".format(
                               e, i["edge_depth_ft"], i["reason"]))
                    log(msg)
                    if msg not in warnings:
                        warnings.append(msg)
            over = [e for e in over if e in need]
            rec["edges_over_after_receptors"] = over
        # v3.2.0: stop where the class stops changing (optional rule, stoprule.py)
        if over and st.class_stop and plan is None:
            has_layers = st.receptors is not None and len(st.receptors) > 0
            rinfo = rec.get("edge_decisions") or {}
            base_eff, fpath = None, None
            if not has_layers or any(not rinfo.get(e, {}).get("extend", True) for e in over):
                if has_base:
                    log("Class-stop rule: running the no-breach flood on this domain for the "
                        "rise over the baseline.")
                    b_env, _bd, _bi, rt_b0, _bw, _bl = lisflood_run(
                        "_base", hy_nb, bounds, sim_time, prog, st.gauges)
                    pre_base = {"bounds": tuple(bounds), "sim_time": sim_time, "env": b_env,
                                "runtime": rt_b0}
                    base_eff = b_env.depth.data
                    if init_grid is not None:
                        base_eff = np.clip(base_eff - np.nan_to_num(init_grid.data), 0.0, None)
                try:
                    fpath = stoprule.flow_path(dem, inflow_xy, cancel=cancel)
                except lfmod.Cancelled:
                    raise
                except (ValueError, IndexError) as ex:
                    fpath = None
                    log("Class-stop rule: the flow path could not be traced ({}).".format(ex))
            decs = {}
            for e in over:
                decs[e] = stoprule.judge_edge(
                    e, dem, depth_eff, fpath, base_eff, st.class_stop_threshold_ft,
                    st.class_stop_confirm, st.class_stop_station_mi, st.class_stop_search_ft,
                    receptors=rinfo.get(e) if has_layers else None)
                msg = "Class-stop rule, {} edge ({:.1f} ft deep at the edge): {}.".format(
                    e, edges[e] / FT, decs[e]["reason"])
                log(msg)
                if decs[e]["accept"]:
                    msg += (" The domain stops growing there (ND 5.1.1(f)). Confirm that "
                            "nothing beyond it would change the classification.")
                    if msg not in warnings:
                        warnings.append(msg)
            rec["class_stop"] = decs
            class_stop_all.append({"run": it, "edges": decs})
            over = [e for e in over if not decs[e]["accept"]]
            rec["edges_over_after_class_stop"] = over
        # Name the rule that still applies after receptors and the class-stop rule. A shallow
        # edge the outflow rule added must not be called deeper than the depth tolerance.
        phrase = edge_why(over)
        if phrase:
            rec["edge_extend_reason"] = phrase
        else:
            rec.pop("edge_extend_reason", None)
        if plan is not None:
            if over:
                warnings.append("The flood leaves the base domain through {} in this case.".format(
                    phrase or ", ".join(over)))
            elif still_moving:
                # v3.20.9 review: a plan run never lengthens its clock; say when it should have
                warnings.append(fixed_clock_spreading_warning(sim_time / 3600.0,
                                                              spread["reason"]))
                log(warnings[-1])
            break
        if not over and not still_moving:
            # v3.20.9: two conditions stop here - the edges (the domain is big enough) and the
            # spread rule (the clock is long enough); say both, so a stop the spread rule made
            # is not credited to the edges alone
            log("Flood stays inside the domain (edge depths below {:.1f} ft, or nothing "
                "downstream to reach) and is no longer spreading: {}.".format(
                    st.edge_tolerance_ft, spread["reason"]))
            break
        # v3.20.9: at most MAX_CLOCK_EXTENSIONS clock extensions per domain run, on the
        # automatic and the chosen-duration path alike (the domain-growth path is unaffected:
        # with an edge over, the next pass is a new domain run)
        if hit_clock_extension_cap(still_moving, over, clock_extensions_used(iterations, it)):
            stop_reason = "clock-extension limit"
            warnings.append(clock_extension_cap_warning(MAX_CLOCK_EXTENSIONS, sim_time / 3600.0,
                                                        spread["reason"]))
            log(warnings[-1])
            break
        if hit_run_cap(it, st.max_iterations, over):
            stop_reason = "domain-run limit"
            warnings.append(
                "Stopped after {} domain runs with the flood leaving through {}. A clock "
                "extension is not counted as a run. The duration cap did "
                "not stop this run.".format(it, phrase or ", ".join(over)))
            break
        if over and getattr(st, "proportional_growth", True):
            # 3.167.0: each flagged edge moves out by the share of the breach volume that left
            # through it (core/domain_sizing.py), and growth stops at max_extent_mi
            _evol = dsz.edge_volumes(terrain.edge_flux_shares(depth_eff, dem.valid()),
                                     lf_env.stats.get("boundary_outflow_acft"),
                                     lf_env.stats.get("boundary_outflow_pct"), hy.volume_m3)
            _steps = dsz.growth_steps(over, bounds, dam_xy, step, hy.volume_m3, _evol,
                                      getattr(st, "expand_max_step_factor", dsz.MAX_STEP_FACTOR))
            new_bounds, _grow_cap, _moved = dsz.grow_bounds(
                bounds, _steps, max_extent if st.max_extent_mi else None, cs)
            rec["growth_mi"] = {e: round(v / MILE, 2) for e, v in
                                dsz.applied_steps(bounds, new_bounds, _steps).items()}
            rec["edge_volume_pct"] = {e: round(100.0 * _evol.get(e, 0.0) / hy.volume_m3, 1)
                                      for e in over} if hy.volume_m3 > 0 else {}
            if not _moved:
                stop_reason = "maximum extent ({:.0f} mi)".format(st.max_extent_mi)
                warnings.append(max_extent_warning(st.max_extent_mi, over, phrase))
                break
            if _grow_cap:
                log("Growth held to the largest domain ({:.0f} mi).".format(st.max_extent_mi))
        else:
            new_bounds = terrain.expand_bounds(bounds, over, step)
            w, h = terrain.bounds_size(new_bounds)
            if hit_extent_cap(w, h, max_extent, over):
                stop_reason = "maximum extent ({:.0f} mi)".format(st.max_extent_mi)
                warnings.append(max_extent_warning(st.max_extent_mi, over, phrase))
                break
        # audit P2: the cumulative wall-clock budget of the growth loop. Every pass so far ran
        # under its own limit; when their wall time together has used the budget, the next
        # (larger or longer) pass is not started: this pass's results stand, labelled. Checked
        # before the domain or the clock is changed, so the checkpoint names the domain run.
        spent = time.time() - wall_t0
        budget = wall_budget_s()
        wall["budget_s"] = budget
        wall["spent_s"] = round(spent, 1)
        if spent >= budget:
            stop_reason = "wall-clock budget"
            warnings.append(
                "Stopped after {} LISFLOOD-FP pass(es) and {:.1f} h of wall time, the budget "
                "for the domain-growth loop ({:.1f} h = {}), with the flood {}. The results are "
                "this pass's; the domain and clock were not extended again. Raise "
                "'LISFLOOD-FP: wall-clock budget for all runs' (LISFLOOD_MAX_TOTAL_WALL_S; 0 = "
                "automatic, Most LISFLOOD-FP runs x the per-run limit) to let it go on.".format(
                    len(iterations), spent / 3600.0, budget / 3600.0,
                    "the setting" if getattr(st, "max_total_wall_s", 0.0) else
                    "{} runs x the per-run limit".format(st.max_iterations),
                    "leaving through {}".format(phrase or ", ".join(over)) if over
                    else "still spreading inside the domain"))
            log(warnings[-1])
            break
        if over:
            log("Flood leaves through {}; extending.".format(phrase or ", ".join(over)))
            if rec.get("growth_mi"):
                log("Edges move out: {}.".format(", ".join(
                    "{} {:.1f} mi{}".format(e, v, " ({:.0f}% of the breach volume left through it)"
                                            .format(rec["edge_volume_pct"][e])
                                            if rec.get("edge_volume_pct", {}).get(e) else "")
                    for e, v in sorted(rec["growth_mi"].items()))))
            bounds = new_bounds
        new_sim = sim_time
        cap_s = MAX_SIM_S if not st.sim_max_hr else min(MAX_SIM_S, float(st.sim_max_hr) * 3600.0)
        if not st.sim_time_hr:
            new_sim = min(cap_s, max(_auto_sim_time(duration_s, bounds, st),
                                     sim_time * (1.5 if still_moving else 1.0)))
        elif still_moving and sim_time < cap_s - 1.0 and st.sim_max_hr:
            # a chosen duration still lengthens, up to the longest clock, while the
            # flood is spreading (v3.20.9: the same area rule as the automatic path)
            new_sim = min(cap_s, sim_time * 1.5)
        if not over and new_sim <= sim_time * 1.001:
            stop_reason = "duration cap"
            warnings.append("The flood is still advancing after {:.0f} h, the duration cap; "
                            "results stop there. Edges were under {:.1f} ft. This is a clock "
                            "cutoff, not the domain-run limit.".format(
                                sim_time / 3600.0, st.edge_tolerance_ft))
            break
        sim_time = new_sim
        if not over:
            # v3.20.9: say why (the spread rule's numbers) and which extension this is
            log("Flood still spreading: {}; extending the clock to {:.1f} h without using a "
                "domain run (clock extension {} of at most {}).".format(
                    spread["reason"], sim_time / 3600.0,
                    clock_extensions_used(iterations, it) + 1, MAX_CLOCK_EXTENSIONS))
            state.save(iterations=iterations, next_bounds=list(bounds), next_sim_time=sim_time,
                       warnings=warnings, lisflood_done=False, next_it=it)
            continue
        it += 1
        state.save(iterations=iterations, next_bounds=list(bounds), next_sim_time=sim_time,
                   warnings=warnings, lisflood_done=False, next_it=it)
        continue
    if lf_env is None:
        # H09: the while body never ran, so no result was produced - a desynced checkpoint
        # (iterations recorded beyond max_iterations, next_it absent on an old resume). Fail
        # loudly instead of writing lisflood_done=True with a never-simulated clock (which a
        # later resume would load at the wrong footprint) and then hitting lf_env.gauges.
        raise lfmod.ModelError(
            "the checkpoint in {} is out of step with the run plan; delete {} "
            "and run again".format(model_dir, STATE_FILE))
    state.save(iterations=iterations, lisflood_done=True, final_bounds=list(bounds),
               final_sim_time=sim_time, warnings=warnings)
    report["lisflood_runs"] = iterations
    report["spread_rule"] = {"late_window": SPREAD_LATE_WINDOW,       # v3.20.9
                             "late_fraction": SPREAD_LATE_FRACTION,
                             "growth_fraction": SPREAD_GROWTH_FRACTION,
                             "min_late_ac": SPREAD_MIN_LATE_AC,
                             "large_late_ac": SPREAD_LARGE_LATE_AC,
                             "max_clock_extensions": MAX_CLOCK_EXTENSIONS}
    if stop_reason:
        report["cut_off"] = {
            "reason": stop_reason,
            # not the engine's own sentence: Boann's says "shock-capturing"
            "detail": next((w for w in warnings if not w.startswith("This run uses") and (
                "still" in w.lower() or "cap" in w.lower() or "limit" in w.lower()
                or "hole" in w.lower())), stop_reason)
        }
    # H08: a wide shallow sheet can carry a large share of the breach volume off the model
    # through its edges while every edge stays under the depth tolerance, so the modelled flood
    # area and the downstream consequences are minimums. Surface the boundary outflow (Qout) and
    # warn. (Grok audit 3.1, 3.16.8: the domain-extension rule that grows the model to catch it
    # is in the loop above - outflow_extend_pct; this names what still left at the end.)
    out_pct = lf_env.stats.get("boundary_outflow_pct")
    out_acft = lf_env.stats.get("boundary_outflow_acft")
    if out_pct is not None:
        report["boundary_outflow_pct"] = out_pct
        report["boundary_outflow_acft"] = out_acft
        # First-class flag: the extent is a minimum when a significant share is still leaving at
        # the stop. Tie it to the cut-off (if the loop halted at a run/extent/wall-clock cap) so
        # a cap-truncated flood on flat terrain can't be read as the final answer.
        report["extent_is_minimum"] = extent_is_minimum(out_pct)
        if extent_is_minimum(out_pct) and report.get("cut_off"):
            report["cut_off"]["outflow_pct_at_stop"] = out_pct
        if out_pct >= OUTFLOW_WARN_PCT:
            msg = ("{:.0f}% of the breach volume ({:,.0f} ac-ft) left the model through its "
                   "edges when the run stopped{}, so the flood area and the downstream "
                   "consequences are minimums. Extend the model downstream (more runs, a "
                   "larger step or a larger first domain), or confirm nothing that would "
                   "change the classification lies beyond it."
                   .format(out_pct, out_acft or 0.0,
                           " ({})".format(report["cut_off"]["reason"])
                           if report.get("cut_off") else ""))
            if msg not in warnings:
                warnings.append(msg)
    snap_npz = os.path.join(model_dir, "depth_snapshots.npz")
    if frames > 0 and lst is not None and lst.snapshot_s:
        try:
            times, _p = lfmod.collect_snapshots(wd, lst, snap_npz)
            report["animation_frames"] = 0 if times is None else int(len(times))
        except Exception as e:
            warnings.append("Could not pack the depth snapshots: {}: {}".format(
                type(e).__name__, e))
    if edge_info_all:
        report["receptor_edge_decisions"] = edge_info_all
    if st.class_stop:
        report["class_stop_rule"] = {
            "threshold_ft": st.class_stop_threshold_ft, "confirm": st.class_stop_confirm,
            "station_mi": st.class_stop_station_mi, "search_ft": st.class_stop_search_ft,
            "note": stoprule.DEFAULTS_NOTE, "decisions": class_stop_all}
    res.gauges = dict(lf_env.gauges)
    for name, (tt, qq) in res.gauges.items():
        with open(os.path.join(model_dir, "gauge_{}.csv".format(_safe(name))), "w", encoding="utf-8") as f:
            f.write("time_hr,discharge_cfs\n")
            for a, b in zip(tt, qq):
                f.write("{:.5f},{:.3f}\n".format(a / 3600.0, b / CFS))
    res.plan = {"inflow_xy": tuple(inflow_xy), "path": path, "direction": direction,
                "bounds": tuple(bounds), "sim_time": sim_time, "trace_length_m": plen}

    def write_qa(tag, env, model, init):
        fa = _final_arrays(env, arrival_m, t_ref_hr, init,
                           blank_start_arrival=bool(getattr(st, "breach_in_terrain", False)))
        # M21: a build that wrote no .maxVc must not leave a zeros velocity QA raster in the model
        # folder either - the Hazard plugin autodetects _breach_model/*_vmax_fps.tif as the velocity
        # raster, which would satisfy its pre-flight and defeat the defence. Skip (and drop any
        # stale copy of) the velocity QA raster for such an env; depth / arrival / wse are kept.
        env_no_vel = not (getattr(env, "stats", {}) or {}).get("velocity_written", True)
        res.qa.setdefault(model, {})
        for kind, arr in fa.items():
            p = os.path.join(model_dir, "{}{}_{}".format(model, tag, QA_NAMES[kind]))
            if kind == "velocity" and env_no_vel:
                try:
                    os.remove(p)
                except OSError:
                    pass
                res.qa[model].pop("baseline_velocity" if tag else "velocity", None)
                continue
            writer(dem.like(_to_us(kind, arr), np.nan), p)
            res.qa[model]["baseline_" + kind if tag else kind] = p
        return fa

    lf_final = write_qa("", lf_env, "lisflood", init_grid)
    final_env, final_model, final_arrays = lf_env, lfmod.engine_label(st.lisflood_exe), lf_final
    lf_base_env = None
    lf_base_arrays = None

    # --- no-breach baseline (flood scenario) ----------------------------------------
    if has_base:
        progress(46, "no-breach baseline")
        if state.resumed and state.get("baseline_done"):
            lf_base_env, _, _ = load_lisflood("_base", hy_nb, bounds, sim_time)
            res.gauges_base = dict(lf_base_env.gauges)
        elif pre_base is not None and tuple(pre_base["bounds"]) == tuple(bounds) and \
                pre_base["sim_time"] == sim_time:
            lf_base_env = pre_base["env"]          # already run for the class-stop rule
            state.save(baseline_done=True)
            report["baseline_runtime_min"] = round(pre_base["runtime"] / 60.0, 1)
        else:
            lf_base_env, _, _, rt_b, _, _ = lisflood_run("_base", hy_nb, bounds, sim_time,
                                                          _span(progress, 46, 60), st.gauges)
            state.save(baseline_done=True)
            report["baseline_runtime_min"] = round(rt_b / 60.0, 1)
        lf_base_arrays = write_qa("_base", lf_base_env, "lisflood", init_grid)
        res.gauges_base = dict(lf_base_env.gauges)
        add_pass_notes(warnings, lf_base_env.notes, os.path.join(model_dir, "lisflood_base"))

    # the device(s) the passes did run on (an Arc that cannot start or hold the grid falls back)
    _stats = [p.get("stats") or {} for p in iterations] + [getattr(lf_base_env, "stats", None) or {}]
    devices = lfmod.boann_devices(_stats)
    if devices:
        report["boann_devices"] = devices
        # once each: a resumed run's saved warnings already hold the corrected sentence
        warnings[:] = list(dict.fromkeys(
            w.replace("on " + boann_on, "on " + "; ".join(devices)) for w in warnings))
    if len({s["boann_backend"] for s in _stats if s.get("boann_backend")}) > 1:
        msg = ("Boann's passes of this dam did not all run on the same device: {}. Peak depths "
               "normally agree within millimetres; to have one device throughout, set "
               "DAMSAFETY_MF_BACKEND=cpu and run the dam again.".format("; ".join(devices)))
        if msg not in warnings:
            warnings.append(msg)
            log(msg)

    # --- ANUGA ------------------------------------------------------------------------
    an_base_env = None
    if st.tier == TIER_BOTH:
        if sim_time > 48 * 3600.0:
            warnings.append("ANUGA will simulate {:.0f} h; that can take a very long time. "
                            "Consider LISFLOOD-FP only for long floods.".format(
                                sim_time / 3600.0))
        dem_a = dem_for("anuga", bounds, cs)
        flooded = np.isfinite(lf_env.depth.data) & (lf_env.depth.data > 0.05)
        man_a = manning_for(dem_a.bounds, cs, dem_a)
        ast = anmod.AnugaSettings(st.anuga_python, st.threads, st.manning_n, man_a,
                                  arrival_m, sim_time, 300.0, st.anuga_near_field_mi * MILE,
                                  st.anuga_fine_area_m2, st.anuga_coarse_area_m2,
                                  st.anuga_buffer_m, st.anuga_algorithm)
        ast.mesher = getattr(st, "anuga_mesher", "default") or "default"
        ast.gmsh = getattr(st, "anuga_gmsh", None)
        # gmsh only: road / rail centrelines on an embankment become mesh lines
        emb_kw = {}
        if anmod.mesher_mode(ast) in anmod.GMSH_MESHERS:
            emb_kw = {"embankment_lines": list(getattr(st, "road_lines", None) or [])
                      + list(getattr(st, "rail_lines", None) or []),
                      "terrain_read": terrain_src.read}
        # 3.10.31: ANUGA's bed from the finest terrain (the same conditioning, refills and
        # structure cuts as the model DEM, at the source's own cell size); LISFLOOD-FP
        # keeps the model grid
        ast.elevation = getattr(st, "anuga_elevation", "fine") or "fine"
        ast.elevation_cell_m = getattr(st, "anuga_elevation_cell_m", 0.0) or None
        # 3.10.38: ANUGA checkpoints / partial results / resume; None = the automatic rule
        # (anuga_model.resolve_checkpoints: on for a long run)
        ast.checkpoint_min = getattr(st, "anuga_checkpoint_min", None)
        ast.checkpoint_steps = int(getattr(st, "anuga_checkpoint_steps", 0) or 0)
        ast.checkpoint_keep = int(getattr(st, "anuga_checkpoint_keep", 2) or 2)
        ast.keep_fine_maxima = bool(getattr(st, "anuga_keep_fine_maxima", False))
        ast.keep_fine_support = bool(getattr(st, "anuga_keep_fine_support", False))
        ast.partial_min = getattr(st, "anuga_partial_min", None)
        ast.resume = bool(getattr(st, "anuga_resume", False))
        ast.resume_with_run = bool(st.resume)
        ast.dt_diag = int(getattr(st, "anuga_dt_diag", 0) or 0)   # 3.10.70; never the results
        emb_kw.update(elevation_native_m=terrain_native_cell(terrain_src),
                      elevation_label=terrain_label(terrain_src))
        width_m = max(3 * cs, inlet_w)
        hy_a, hy_nb_a = _with_flow(hy, amb_cms, sim_time), _with_flow(hy_nb, amb_cms, sim_time)
        # a finished ANUGA of a resumed run is reused (the baseline below too)
        reuse = bool(state.resumed and state.get("anuga_done"))

        def run_pass(k, flooded_k, reuse_k):
            def aprog(p, m, k=k):
                progress(60 + 10 * k + 10 * p / 100.0, m)
            return anmod.run(
                os.path.join(model_dir, "anuga"), dem_a, flooded_k, inflow_xy, direction, width_m,
                hy_a, ast, aprog, cancel, log, structures=st.structures, initial_depth=init_grid,
                refine_lines=st.refine_lines, reuse=reuse_k,
                run_key=state.key if k == 0 else None,
                elevation_read=_anuga_bed(dem_for, burner, state, "anuga"), **emb_kw)
        an_env, outer, fine, a_runs, a_warn = anuga_passes(
            run_pass, state, os.path.join(model_dir, "anuga"), ast, flooded,
            st.edge_tolerance_ft, log)
        warnings += [n for n in a_warn if n not in warnings]
        state.save(anuga_done=True)
        report["anuga_runs"] = a_runs
        report["anuga_elevation_source"] = an_env.stats.get("elevation_source")
        if an_env.stats.get("fine_maxima"):
            report["anuga_fine_maxima"] = an_env.stats["fine_maxima"]
        if an_env.stats.get("culvert_inverts"):     # 3.10.71: culvert inverts / enquiry
            report["anuga_culvert_inverts"] = an_env.stats["culvert_inverts"]
        if an_env.stats.get("checkpoint"):          # only when checkpoints were on
            report["anuga_checkpoint"] = an_env.stats["checkpoint"]
        if an_env.stats.get("threads"):             # 3.10.47: ANUGA's OpenMP threads
            report["anuga_threads"] = an_env.stats["threads"]
        if an_env.stats.get("dt_diag"):             # 3.10.70: only when the diagnostic ran
            report["anuga_dt_diag"] = an_env.stats["dt_diag"]
        anuga_mesh = _anuga_mesh_report(a_runs)
        report["anuga_mesh"] = anuga_mesh
        if anuga_mesh.get("rejected_line"):
            line = anuga_mesh["rejected_line"]
            if line in warnings:
                warnings.remove(line)
            warnings.insert(0, line)             # first in "Things to check"
        an_final = write_qa("", an_env, "anuga", init_grid)
        report["comparison"] = compare(lf_env, an_env, arrival_m)
        res.qa["diff"] = {}
        dd = np.where(np.isfinite(an_env.depth.data) | np.isfinite(lf_env.depth.data),
                      (np.nan_to_num(an_env.depth.data) - np.nan_to_num(lf_env.depth.data)) / FT,
                      np.nan)
        p = os.path.join(model_dir, "diff_depth_anuga_minus_lisflood_ft.tif")
        writer(dem.like(dd, np.nan), p)
        res.qa["diff"]["depth"] = p
        final_env, final_model, final_arrays = an_env, "ANUGA", an_final
        if has_base:
            progress(82, "ANUGA baseline")
            fl_b = np.isfinite(lf_env.depth.data) & (lf_env.depth.data > 0.05)
            an_base_env, _, _ = anmod.run(
                os.path.join(model_dir, "anuga_base"), dem_a, fl_b, inflow_xy, direction,
                width_m, hy_nb_a, ast, _span(progress, 82, 92), cancel, log,
                structures=st.structures, initial_depth=init_grid, refine_lines=st.refine_lines,
                reuse=reuse, run_key=state.key,
                elevation_read=_anuga_bed(dem_for, burner, state, "anuga_base"), **emb_kw)
            lf_base_arrays = write_qa("_base", an_base_env, "anuga", init_grid)
            bm = (an_base_env.stats or {}).get("mesh") or {}
            report["anuga_mesh"]["baseline"] = bm
            if bm.get("rejected") and bm.get("requested") in anmod.GMSH_MESHERS:
                line = "no-breach baseline: " + anmod.rejected_line(bm["rejected"])
                report["anuga_mesh"].setdefault("rejected_line", line)
                if line not in warnings:
                    warnings.insert(0, line)

    # --- v3.4.0: what the DEM conditioning did (report + manifest) -------------------------
    if isinstance(terrain_src, cond.ConditionedTerrain):
        report["dem_conditioning"] = {
            "edits": {k: int(v) for k, v in terrain_src.last_counts.items()},
            "manning_edits": {k: int(v) for k, v in terrain_src.last_manning_counts.items()},
            "buildings": cond.describe_buildings(st.edits, terrain_src.last_counts
                                                 or terrain_src.last_manning_counts),
            "note": "cell counts are on the last grid the models read; the source DEM is "
                    "never changed"}
    # --- H9 (v3.22.0): land-cover Manning's n coverage, reporting only (no n value changes) --
    _mc = getattr(terrain_src, "manning_coverage", None)
    mcov = None
    if callable(_mc):
        try:
            mcov = _mc()
        except Exception:                             # noqa: BLE001 - reporting only
            mcov = None
    if mcov and mcov.get("total_cells"):
        report["manning_coverage"] = dict(mcov)
        _ml = ("Manning's n from the land-cover raster: {:,} of {:,} cells took the default "
               "n = {} because the raster did not cover them.".format(
                   int(mcov.get("default_cells", 0)), int(mcov["total_cells"]),
                   mcov.get("default_n", st.manning_n)))
        log(_ml)
        if (mcov.get("default_cells") and mcov["default_cells"] > 0.25 * mcov["total_cells"]
                and _ml not in warnings):
            warnings.append(_ml)
    # --- v3.4.0: near-dam refine on a fine FV1 grid -----------------------------------------
    fin = final_arrays
    # M21 (product-write defence, signed off 2026-11-10): a LISFLOOD-FP build that wrote no
    # maximum-velocity raster (.maxVc) leaves env.velocity an all-zeros grid (read_results), which
    # would be published as velocity 0 and class velocity-driven shallow-fast cells LOW off the
    # v=0 ACER TM-11 curves. Instead omit the velocity product and report the maximum velocity as
    # unavailable (None), so the downstream Hazard pre-flight refuses (a loud stop beats a silent
    # under-classification). No shipped engine triggers it: the built-in engine always writes
    # .maxVc and ANUGA always has velocity, and the flag defaults True; only a non-conforming
    # user-supplied LISFLOOD-FP binary does. The mid-run hard-stop is deliberately NOT added.
    no_velocity = not getattr(final_env, "stats", {}).get("velocity_written", True)
    if no_velocity:
        vmsg = ("The flood model produced no maximum-velocity raster (.maxVc), so the velocity "
                "product is omitted and the maximum velocity is reported as unavailable; the "
                "hazard classification will require a velocity raster or the depth-only (1D) "
                "criterion.")
        if vmsg not in warnings:
            warnings.append(vmsg)
            log(vmsg)
    # 3.106.0: ACC fast-flow check (lisflood.fast_flow_check): an ACC-family run whose main flow
    # path runs at a high Froude number holds too little water there and arrives early downstream
    if (not no_velocity and final_env is lf_env
            and getattr(st, "lisflood_solver", lfmod.SOLVER_ACC) == lfmod.SOLVER_ACC
            and not lfmod.is_gpu_shock(st.lisflood_exe)):
        try:
            ff = lfmod.fast_flow_check(getattr(final_env.depth, "data", final_env.depth),
                                       getattr(final_env.velocity, "data", final_env.velocity))
        except (ValueError, TypeError) as e:
            ff = None
            log("ACC fast-flow check skipped: {}".format(e))
        if ff is not None:
            report["acc_fast_flow"] = ff
            if ff["flagged"]:
                fmsg = lfmod.fast_flow_warning(ff)
                if fmsg not in warnings:
                    warnings.append(fmsg)
                    log(fmsg)
    deep = (lfmod.deep_acc_warning(getattr(final_env.depth, "data", final_env.depth),
                                   st.lisflood_exe) if final_env is lf_env else None)
    if deep and deep not in warnings:
        warnings.append(deep)
        log(deep)
    if getattr(st, "refine_near", False):
        from . import refine as refmod
        decision = refmod.decide(st, final_model, st.receptors, st.structures, dam_xy)
        if not decision["refine"]:
            log("Near-dam refine not applied: {}.".format(decision["reason"]))
            report["refine_near_dam"] = {"applied": False, "reason": decision["reason"],
                                         "dist_mi": decision["dist_mi"],
                                         "fine_cell_m": decision["fine_cell_m"],
                                         "counts": decision.get("counts")}
        else:
            progress(86, "near-dam refine (FV1 fine grid)")
            try:
                # 3.195.0: the fine run wraps this source in a crest burn of its own
                with burner.paused() if burner is not None else contextlib.nullcontext():
                    fin, base_m, rinfo = refmod.run_refine(
                        dam, dam_xy, st, raw_terrain, writer, model_dir, hy_pre, hy_nb_pre,
                        inflow_xy, path, sim_time, dem, fin, lf_base_arrays, decision,
                        _span(progress, 86, 92), log, cancel)
                if lf_base_arrays is not None and base_m is not None:
                    lf_base_arrays = base_m
                report["refine_near_dam"] = rinfo
                if rinfo.get("warning"):
                    warnings.append("Near-dam refine: " + rinfo["warning"])
                if rinfo.get("applied"):
                    warnings.append("Near-dam refine: " + rinfo["summary"] + " Review the fine "
                                    "run's own report ({}).".format(rinfo["fine_report"]))
            except lfmod.Cancelled:
                raise
            except (lfmod.ModelError, brmod.BreachInputError, ValueError, OSError) as e:
                msg = ("Near-dam refine failed ({}: {}); the ACC results are kept everywhere."
                       .format(type(e).__name__, e))
                log(msg)
                warnings.append(msg)
                report["refine_near_dam"] = {"applied": False, "reason": msg,
                                             "dist_mi": decision["dist_mi"],
                                             "fine_cell_m": decision["fine_cell_m"]}

    # --- final rasters for the classification plugin ------------------------------
    progress(93, "writing rasters")
    dem_edits_mask = None            # S3: footprint of the DEM edits for the products layer
    dem_edits_counts = {}            # S3: structure-cut counts kept from model_dem
    if st.write_final:
        # A hazard classification of the previous rasters no longer applies. A rerun that
        # changes scenario (e.g. a sunny-day run into a folder left by a flood run) must not
        # keep the previous run's Baseline / Incremental rasters: they belong to a different
        # scenario and would be read as this run's. Clear them here; they are written again
        # below only when this run actually has a baseline.
        for stale in (list(STALE_ON_RERUN) + list(BASELINE_NAMES.values())
                      + list(INCREMENT_NAMES.values()) + [PEAK_DV_NAME]
                      + ["LISFLOOD-FP " + PEAK_DV_NAME]):
            try:
                os.remove(os.path.join(out_folder, stale))
            except OSError:
                pass
        if st.products:     # v3.2.0: the preview is drawn again below only when wanted
            from .products import EAP_NAMES
            for stale in EAP_NAMES:
                try:
                    os.remove(os.path.join(out_folder, stale))
                except OSError:
                    pass
        for kind, arr in fin.items():
            p = os.path.join(out_folder, FINAL_NAMES[kind])
            if kind == "velocity" and no_velocity:   # M21: omit the velocity product (and drop
                for stale in (p, os.path.join(out_folder, "Velocity Polygons.geojson")):
                    try:                              # any stale pass / prior copy) so the Hazard
                        os.remove(stale)              # pre-flight refuses a zeros velocity grid
                    except OSError:
                        pass
                res.final.pop("velocity", None)
                continue
            writer(dem.like(_to_us(kind, arr), np.nan), p)
            res.final[kind] = p
        wet = np.isfinite(fin["depth"])
        refined = bool((report.get("refine_near_dam") or {}).get("applied"))
        dv_path = write_peak_dv_raster(dem, final_env, st, out_folder, writer, wet, refined, log)
        if dv_path:
            res.final["dv"] = dv_path
        # S3: raster + layer record of the DEM edits baked into the published model DEM
        try:
            _ei = {}
            _em = structmod.MODEL_BOANN_LINKS if boann_links_on(st) else "lisflood"
            model_dem(terrain_src, st.structures, _em, dem.bounds, dem.dx,
                      refill_paths, edits_out=_ei)
            _src = _ei.get("source")
            dem_edits_counts = _ei.get("counts", {}) or {}
            if _src is not None and _src.data.shape == dem.data.shape:
                with np.errstate(invalid="ignore"):
                    _diff = np.where(dem.valid() & _src.valid(),
                                     dem.data - _src.data, np.nan)
                    _diff = np.where(_diff != 0.0, _diff, np.nan)
                _m = np.isfinite(_diff)
                if _m.any():
                    dem_edits_mask = _m
                    _p = os.path.join(out_folder,
                                      "{}_dem_edits.tif".format(_safe(dam.dam_id)))
                    writer(dem.like(_diff, np.nan), _p)
                    report["dem_edits"] = {
                        "raster": os.path.basename(_p),
                        "cells": int(_m.sum()),
                        "structure_cuts": {k: int(v) for k, v in dem_edits_counts.items()},
                        "note": "model/engine DEM minus the plain source DEM, in work-CRS "
                                "metres; a cell differs where the refill and the structure "
                                "cuts lowered the ground. The source DEM is never changed."}
        except Exception as _e:          # a record extra; never lose the run for it
            log("DEM-edits record skipped: {}: {}".format(type(_e).__name__, _e))
    incr = None
    if lf_base_arrays is not None:
        thr_m = [t * FT for t in st.incr_thresholds_ft]
        inc_d, inc_w, inc_stats = floodmod.incremental(
            fin["depth"], lf_base_arrays["depth"], fin["wse"], lf_base_arrays["wse"], thr_m)
        incr = {"depth": inc_d, "wse": inc_w}
        if st.write_final:
            for kind, arr in lf_base_arrays.items():
                p = os.path.join(out_folder, BASELINE_NAMES[kind])
                writer(dem.like(_to_us(kind, arr), np.nan), p)
                res.baseline[kind] = p
            for kind, arr in incr.items():
                p = os.path.join(out_folder, INCREMENT_NAMES[kind])
                writer(dem.like(_to_us(kind, arr), np.nan), p)
                res.increment[kind] = p
        cell_ac = dem.dx ** 2 / 4046.8564224
        report["incremental"] = {
            "thresholds_ft": list(st.incr_thresholds_ft),
            "acres_at_or_above": {"{:g} ft".format(t): round(inc_stats[t * FT] * cell_ac, 1)
                                  for t in st.incr_thresholds_ft},
            "note": "incremental = depth (or water-surface elevation) with the breach minus the "
                    "same flood without it; compare with the ND REG_05.2026 6.4 criteria"}
        res.base_si = lf_base_arrays
    res.grid = dem
    if st.animation and os.path.exists(snap_npz):
        progress(94, "animation")
        try:
            from . import animation
            ar = animation.render_run(
                snap_npz, dem, os.path.join(out_folder, "Animation"), t_ref_hr,
                title="{} breach flood".format(dam.dam_id), dam_xy=dam_xy,
                geotiff_writer=writer if st.write_final else None)
            res.animation = ar
            report["animation"] = {"gif": ar.gif, "mp4": ar.mp4, "frames": len(ar.frames),
                                   "geotiff_index": ar.index_json, "notes": ar.notes}
            if final_model == "ANUGA":
                warnings.append("The animation shows the LISFLOOD-FP flood; the final rasters "
                                "come from ANUGA.")
        except Exception as e:
            warnings.append("Could not render the animation: {}: {}".format(type(e).__name__, e))
    if st.keep_arrays:
        # M21: when the build wrote no .maxVc, store velocity as all-NaN (not the zeros grid) so the
        # keep_arrays consumers (sensitivity preview, cascade, probabilistic, nested) treat it as
        # absent - the ND 5.2 preview then passes velocity None into nd_hazard and fails closed
        # rather than classifying off the v=0 ACER TM-11 curves.
        res.final_si = ({**fin, "velocity": np.full_like(fin["velocity"], np.nan)}
                        if no_velocity else fin)
    d = fin["depth"]
    cell_ac = dem.dx ** 2 / 4046.8564224

    # --- receptors -----------------------------------------------------------------------
    if st.receptors is not None and len(st.receptors):
        rsum, rrows = impmod.summarize(st.receptors, dem,
                                       ({**fin, "velocity": None} if no_velocity else fin),
                                       arrival_m)
        report["receptors"] = rsum
        res.receptor_csv = os.path.join(model_dir, "receptors_flooded.csv")
        impmod.write_rows(res.receptor_csv, rrows)
        if incr is not None:
            inc_rows = {}
            v = st.receptors.sample(dem, incr["depth"])
            inb = st.receptors.in_bounds(dem.bounds)
            for t in st.incr_thresholds_ft:
                m = inb & np.isfinite(v) & (v >= t * FT)
                inc_rows["{:g} ft".format(t)] = impmod.count_text(st.receptors, m)
            report["receptors_incremental"] = inc_rows
        log("Reaches: {}".format(rsum.get("receptors_flooded")))

    summary = {
        "dam_id": dam.dam_id, "final_model": final_model,
        "lisflood_solver": lfmod.SOLVER_SHORT.get(getattr(st, "lisflood_solver", lfmod.SOLVER_ACC),
                                                  getattr(st, "lisflood_solver", "")),
        "peak_breach_cfs": round(hy.peak_cfs, 0), "breach_method": hy.method,
        "storage_at_failure_acft": hy.params.get("storage_at_failure_acft"),
        "flooded_acres": round(float(np.isfinite(d).sum()) * cell_ac, 1),
        "flooded_acres_over_arrival_depth": round(float((d >= arrival_m).sum()) * cell_ac, 1),
        "max_depth_ft": round(float(np.nanmax(d)) / FT, 2) if np.isfinite(d).any() else 0,
        "max_velocity_fps": (None if no_velocity else
                             (round(float(np.nanmax(fin["velocity"])) / FT, 2)
                              if np.isfinite(fin["velocity"]).any() else 0)),
        "latest_arrival_hr": (round(float(np.nanmax(fin["arrival"])), 2)
                              if np.isfinite(fin["arrival"]).any() else None),
        "lisflood_runs": len(iterations),
        "domain_mi": iterations[-1]["size_mi"] if iterations else None,
        "scenario": st.scenario, "breach_occurs": not no_breach,
        "units": "depth ft, velocity ft/s, arrival hours after {}, WSE ft".format(
            "the start of the inflow" if no_breach else "breach initiation"),
    }
    if no_breach:
        # 3.19.0: a flood WAS modelled (final_model is set), but the dam does not fail in it.
        # breach_occurs False keeps ND Dam Hazard's model gate and the dam record from reading
        # these rasters as a failure flood.
        summary["no_breach_scenario"] = True
    # v3.20.9 review: when the last LISFLOOD-FP pass still had area first wet in the last 10%
    # of its clock, the latest arrival is a lower bound (shown in run_report.md / the docx;
    # HEC-RAS sizes its window from the clock instead of the arrival)
    lb, lb_clock, lb_note = latest_arrival_lower_bound(iterations, t_ref_hr)
    if lb and summary.get("latest_arrival_hr") is not None:
        summary["latest_arrival_lower_bound"] = True
        summary["latest_arrival_note"] = lb_note
        summary["lisflood_clock_hr"] = lb_clock
        log("Latest arrival {} h is {}.".format(summary["latest_arrival_hr"], lb_note))
    if "receptors" in report:
        summary["receptors_flooded"] = report["receptors"].get("receptors_flooded")
    # v3.10.27 (#91): depth-threshold areas, representative velocities, water-body mask
    water_mask = _report_metrics(summary, report, st, dem,
                                 ({**fin, "velocity": None} if no_velocity else fin),
                                 cell_ac, arrival_m, out_folder,
                                 getattr(writer, "work_srs", None), warnings, log)
    if report.get("anuga_mesh"):
        summary["anuga_mesher"] = report["anuga_mesh"]["used"]
        if report["anuga_mesh"].get("rejected_line"):
            summary["anuga_mesh_rejected"] = report["anuga_mesh"]["rejected_line"]
    es = report.get("anuga_elevation_source") or {}
    if es.get("mode") == "fine":
        summary["anuga_elevation"] = "{:g} m terrain at the triangle vertices".format(es["cell_m"])
    elif es.get("mode") == "model_grid":
        summary["anuga_elevation"] = "model grid ({:g} m) at the centroids ({})".format(
            es.get("cell_m", 0), es.get("reason", ""))
    if report.get("anuga_culvert_inverts"):        # 3.10.71
        summary["anuga_culverts"] = anmod.culvert_invert_summary(
            report["anuga_culvert_inverts"])["line"]
    ack = report.get("anuga_checkpoint") or {}
    if ack:
        summary["anuga_checkpoint"] = anuga_checkpoint_line(ack)
    ath = report.get("anuga_threads") or {}
    if ath:
        summary["anuga_threads"] = anuga_threads_line(ath)
    if "incremental" in report:
        summary["incremental_acres"] = report["incremental"]["acres_at_or_above"]
    if report.get("refine_near_dam", {}).get("applied"):
        summary["refine_near_dam"] = report["refine_near_dam"]["summary"]
    if report.get("dem_conditioning"):
        summary["buildings"] = report["dem_conditioning"]["buildings"].split(".")[0]
    # M5 labeling: one authoritative engine name for every report surface (md / HTML / docx /
    # run_report.json / manifest), so a built-in-engine run is never presented as LISFLOOD-FP.
    _builtin_run = lfmod.is_builtin(st.lisflood_exe)
    report["flood_engine"] = ("Built-in engine (local inertial, numpy; NOT LISFLOOD-FP)"
                              if _builtin_run else
                              lfmod.engine_label(st.lisflood_exe)
                              if lfmod.is_gpu_quadtree(st.lisflood_exe) else
                              "Boann, fast (ACC scheme; NOT LISFLOOD-FP)"
                              if lfmod.is_gpu(st.lisflood_exe) else
                              "Boann, sub-grid finite volume (coarse HLLC with LiDAR sub-cells; "
                              "NOT LISFLOOD-FP)"
                              if lfmod.is_gpu_subfv(st.lisflood_exe) else
                              "Boann, sub-grid local inertial NIT (coarse local inertial with "
                              "LiDAR sub-cells; NOT LISFLOOD-FP)"
                              if lfmod.is_gpu_subli(st.lisflood_exe) else
                              "Boann, discontinuous Galerkin 2nd order (RKDG2; NOT LISFLOOD-FP)"
                              if lfmod.is_gpu_dg2(st.lisflood_exe) else
                              "Boann, shock-capturing 2nd order (MUSCL + SSP-RK2 HLLC finite volume; "
                              "NOT LISFLOOD-FP)"
                              if lfmod.is_gpu_fv2(st.lisflood_exe) else
                              "Boann, shock-capturing (HLLC finite volume; NOT LISFLOOD-FP)"
                              if lfmod.is_gpu_fv(st.lisflood_exe) else "LISFLOOD-FP (inertial solver)")
    report["flood_engine_short"] = lfmod.engine_name(st.lisflood_exe)
    summary["flood_engine_short"] = report["flood_engine_short"]
    # 3.15.0 (ND 3.27.7): a coarse cell over a wide, shallow flood on flat terrain can
    # over-spread the extent (see GRID_SPREAD_WARN_*); run_dam re-runs it finer (grid_refine)
    wet = np.isfinite(d) & (d >= arrival_m)
    if wet.any() and plan is None:
        area_ac = float(wet.sum()) * cell_ac
        median_depth_ft = float(np.median(d[wet])) / FT
        flagged = grid_spread_flagged(cs, area_ac, median_depth_ft)
        report["grid_spread_check"] = {
            "cell_m": round(cs, 2), "flooded_acres": round(area_ac, 1),
            "median_depth_ft": round(median_depth_ft, 2),
            "flagged": flagged}
        if flagged:
            warnings.append(
                "Coarse grid on a wide, shallow flood: the model cell is {:.0f} m and the "
                "flood is {:,.0f} ac with a median depth of only {:.1f} ft. On flat, "
                "multi-channel terrain a cell this coarse averages road embankments and "
                "ditches away, so the water sheets across the floodplain and the extent can "
                "be over-predicted. Re-run at 10 m or finer, or use the sensitivity tool's "
                "cell-size convergence check, before relying on the extent.".format(
                    cs, area_ac, median_depth_ft))
    if burner is not None:
        _crest_burn_report(report, summary, warnings, burner, state.data.get("anuga_road_gaps"))
    if report.get("dam_point_check"):                      # 3.20.11: the batch column
        summary["dam_point_check"] = dpc.batch_text(report["dam_point_check"])
    if report.get("dam_line"):                             # 3.20.13: the batch column
        summary["dam_line"] = dwr_lines.batch_text(report["dam_line"])
    dpc.pin_first(warnings)            # 3.20.11 (critique 18): the move stays the first warning
    report["summary"] = summary
    report["warnings"] = warnings
    report["outputs"] = {"final": res.final, "baseline": res.baseline,
                         "increment": res.increment, "qa": res.qa,
                         "hydrograph": res.hydrograph_csv}
    res.summary = summary
    res.warnings = warnings

    # --- products -------------------------------------------------------------------------
    if st.products:
        progress(95, "vector products, EAP map and report")
        try:
            from . import products
            products.write_products(res, report, st, dam, dam_xy, dem, fin, incr, hy, hy_nb,
                                    path, out_folder, model_dir, arrival_m,
                                    crs=getattr(writer, "work_srs", None),
                                    dem_edits_mask=dem_edits_mask)
        except Exception as e:          # products are extras; never lose the run for them
            warnings.append("Could not write the vector products / map: {}: {}".format(
                type(e).__name__, e))
    _qa_maps(report, st, dam, dam_xy, inflow_xy, top_m, qa_ctx, path, dem, fin, out_folder,
             warnings, log, water_mask=water_mask)
    if st.dam_record is not None and st.write_final:
        report["dam_record"] = _record_dam(dam, st, res, dam_xy, out_folder, top_from_dem,
                                           summary["final_model"], warnings, log, dem, d,
                                           cut_off=report.get("cut_off"),
                                           crest_from=report.get("dem_crest_from", ""))
    report["run_finished"] = datetime.datetime.now().isoformat(timespec="seconds")
    report["elapsed_min"] = round((time.time() - t_start) / 60.0, 1)
    res.report_json = os.path.join(model_dir, "run_report.json")
    report["quick_try"] = _quick_try(model_dir, st)          # 3.168.0: the sample's first try
    report["health"] = run_health.assess(report)             # 3.46.0: the run health card
    _write_json(res.report_json, report)
    res.report_md = os.path.join(model_dir, "run_report.md")
    with open(res.report_md, "w", encoding="utf-8") as f:
        f.write(render_report(report))
    if st.products:
        try:
            from . import products
            res.report_html = products.write_html_report(report, model_dir, res)
        except Exception as e:
            warnings.append("Could not write the HTML report: {}".format(e))
    try:
        from . import provenance
        man = provenance.build_manifest(
            report["tool"], report["settings"], report["dam"], dam_xy, report.get("inflow_point"),
            report.get("hydrograph"), st.input_files,
            provenance.flatten_outputs(("", res.final), ("baseline ", res.baseline),
                                       ("incremental ", res.increment),
                                       ("", {"hydrograph": res.hydrograph_csv})),
            st.lisflood_exe, st.anuga_python, started=report["run_started"],
            extra=_manifest_extra(report, summary, warnings),
            effective=_manifest_effective(report, summary, st))
        res.manifest = provenance.write_manifest(os.path.join(model_dir, provenance.MANIFEST_NAME),
                                                 man)
    except Exception as e:      # the manifest is an extra; never lose the run for it
        warnings.append("Could not write the run manifest: {}: {}".format(type(e).__name__, e))
    if model_terrain.enabled(st):                # 3.17.7: next to the results, for review
        model_terrain.publish(model_dir, out_folder, log)
    if not st.keep_model_files:
        _clean(model_dir)
    progress(100, "done")
    return res


# a later final engine (TIER 2: HEC-RAS 2D after LISFLOOD-FP)
SCREENING_PREFIX = "LISFLOOD-FP "
FINAL_VECTOR_NAMES = ("Flood Polygons (Max Depth).geojson", "Flood Extent.geojson",
                      "Arrival Zones.geojson", "Velocity Polygons.geojson",
                      "Incremental Depth Polygons.geojson", "Breach Products.gpkg",
                      "EAP Inundation Map (preview).svg")


def final_summary(fin, cell_ac, arrival_m, base=None, final_model=None, grid=None,
                  receptors=None, mask=None, mask_source=None, crs=None):
    """The run summary's flood figures from the FINAL arrays (SI): flooded acres (and over
    the arrival depth), max depth, max velocity, latest arrival. `base` (the old summary) is
    copied first; `final_model` replaces its final_model. v3.10.27 (#91): with `grid`, also
    the report_metrics fields (depth-threshold areas, P95 / P99 velocity, the max-velocity
    cell, velocity at `receptors`, and the masked figures when `mask` is given); the old
    values of those fields are dropped first so none is left over from the screening pass."""
    s = dict(base or {})
    d, v, a = fin["depth"], fin["velocity"], fin["arrival"]
    with np.errstate(invalid="ignore"):
        s.update({
            "flooded_acres": round(float(np.isfinite(d).sum()) * cell_ac, 1),
            "flooded_acres_over_arrival_depth": round(float((d >= arrival_m).sum()) * cell_ac, 1),
            "max_depth_ft": round(float(np.nanmax(d)) / FT, 2) if np.isfinite(d).any() else 0,
            "max_velocity_fps": (round(float(np.nanmax(v)) / FT, 2) if np.isfinite(v).any()
                                 else None),   # M21: absent velocity -> None, not a false 0
            "latest_arrival_hr": (round(float(np.nanmax(a)), 2) if np.isfinite(a).any()
                                  else None)})
    if grid is not None:
        from . import report_metrics as rm
        for k in [k for k in s if rm.is_metric_key(k)]:
            s.pop(k, None)
        s.update(rm.flood_metrics(fin, grid, cell_ac, arrival_m, receptors=receptors, mask=mask,
                                  mask_source=mask_source, crs=crs))
    if final_model:
        s["final_model"] = final_model
    return s


def adopt_final_engine(out_folder, final_model, st=None, dam_xy=None, log=None):
    """After a later engine (core/hecras_engine.run_stage) has written its maxima under
    FINAL_NAMES in `out_folder`: makes every reported figure come from those rasters, as a
    TIER 1 run does for ANUGA inside run_dam.

    - the LISFLOOD-FP vector products (flood polygons, extent, arrival zones, GeoPackage,
      EAP preview) are kept as 'LISFLOOD-FP <name>' and made again from the final rasters
    - run_report.json 'summary' is recomputed from the final rasters (area, max depth, max
      velocity, latest arrival, receptors); the screening figures move to
      'screening_pass_lisflood' (with incremental and near-dam refine results, which only
      LISFLOOD-FP made)
    - run_report.md / .html are written again; dam.json gets a 'modelled' status with the
      final model and its extent
    Returns the new summary. Needs GDAL."""
    from . import gdal_io, products
    import types
    log = log or (lambda m: None)
    model_dir = os.path.join(out_folder, "_breach_model")
    rp = os.path.join(model_dir, "run_report.json")
    with open(rp, encoding="utf-8") as f:
        report = json.load(f)
    if report.get("screening_pass_lisflood"):
        raise ValueError("the run report already went through adopt_final_engine")
    paths = {k: os.path.join(out_folder, v) for k, v in FINAL_NAMES.items()}
    g = gdal_io.read_grid(paths["depth"])
    fin = {"depth": g.data * FT}
    for k in ("velocity", "arrival", "wse"):
        if os.path.exists(paths[k]):
            a = gdal_io.read_like(paths[k], g, "near")
            fin[k] = a if k == "arrival" else a * FT
        else:
            fin[k] = np.full(g.data.shape, np.nan)
    unit = gdal_io.linear_unit_m(g.crs_wkt) or 1.0
    cell_ac = (g.dx * unit) ** 2 / 4046.8564224
    sets = report.get("settings") or {}
    arrival_ft = float(getattr(st, "arrival_depth_ft", None) or sets.get("arrival_depth_ft") or ARRIVAL_DEPTH_FT)
    arrival_m = arrival_ft * FT
    old = dict(report.get("summary") or {})
    # M5: the screening pass may have run on the opt-in built-in engine; label its kept vector
    # products and notes with the engine that actually produced them, never a bare 'LISFLOOD-FP'.
    scr_model = old.get("final_model") or "LISFLOOD-FP"
    scr_prefix = ("built-in engine " if "built-in" in str(scr_model).lower() else SCREENING_PREFIX)
    screening = {"model": scr_model, "summary": old,
                 "note": "The screening pass that laid out the domain and the HEC-RAS model. "
                         "Every figure in 'summary', the flood polygons and the hazard class "
                         "come from {}.".format(final_model),
                 "vectors": {}}
    for k in ("receptors", "receptors_incremental", "incremental", "refine_near_dam",
              "water_mask"):
        if k in report:
            screening[k] = report[k]
    # keep the screening vector products under the LISFLOOD-FP prefix
    for nm in FINAL_VECTOR_NAMES:
        src = os.path.join(out_folder, nm)
        if os.path.exists(src):
            dst = os.path.join(out_folder, scr_prefix + nm)
            os.replace(src, dst)
            screening["vectors"][nm] = dst
    rec = getattr(st, "receptors", None) if st is not None else None
    # v3.10.27 (#91): the depth-threshold / velocity / mask figures from the final rasters too
    from . import report_metrics as rm
    mask, minfo = None, None
    try:
        mask, minfo = rm.build_mask(g, getattr(st, "water_mask", None) if st is not None else None,
                                    g.crs_wkt, out_folder=out_folder, log=log)
    except Exception as e:      # noqa: BLE001 - reporting only
        log("Water-body mask not used: {}: {}".format(type(e).__name__, e))
    msrc = "; ".join(os.path.basename(x) for x in (minfo or {}).get("sources") or [])
    summary = final_summary(fin, cell_ac, arrival_m, old, final_model, grid=g,
                            receptors=rec if rec is not None and len(rec) else None,
                            mask=mask, mask_source=msrc or None, crs=gdal_io.epsg_of(g.crs_wkt))
    if minfo is not None:
        report["water_mask"] = minfo
        if mask is not None:
            gj = rm.write_mask_geojson(g, mask, out_folder, crs=gdal_io.epsg_of(g.crs_wkt))
            if gj:
                minfo["polygons"] = gj
    else:
        report.pop("water_mask", None)
    for k in ("incremental_acres", "refine_near_dam", "receptors_flooded"):
        summary.pop(k, None)
    if rec is not None and len(rec):
        rsum, rrows = impmod.summarize(rec, g, fin, arrival_m)
        report["receptors"] = rsum
        impmod.write_rows(os.path.join(model_dir, "receptors_flooded.csv"), rrows)
        summary["receptors_flooded"] = rsum.get("receptors_flooded")
    else:
        report.pop("receptors", None)
    report.pop("receptors_incremental", None)
    report.pop("refine_near_dam", None)
    if "incremental" in report:
        report["incremental"] = dict(report["incremental"], note=(
            report["incremental"].get("note", "") + ". From the {} screening pass: "
            "{} ran the breach only (no no-breach run).".format(scr_prefix.strip(), final_model)))
    hin = report.get("hecras_inflow") or {}
    fallback = hin.get("note") if hin.get("status") == "fallback_breach" else ""
    if fallback:
        summary["hecras_inflow"] = "breach at the dam (fallback)"
        log("WARNING: " + fallback)
    htl = report.get("hecras_time_limit") or {}       # 3.10.48 (hecras_engine.record_limit)
    if htl:
        summary["hecras_time_limit"] = hecras_time_limit_line(htl)
    # 3.10.84: what the HEC-RAS depth (and so wet area and arrival) is measured from
    hst = {}
    try:
        with open(os.path.join(out_folder, "_hecras", "hecras_stage.json"),
                  encoding="utf-8") as f:
            hst = json.load(f) or {}
    except (OSError, ValueError):
        hst = {}
    if isinstance(hst, dict) and hst.get("depth_basis"):
        report["hecras_depth_basis"] = {k: hst.get(k) for k in (
            "depth_basis", "depth_basis_requested", "depth_basis_text", "depth_basis_compare",
            "depth_terrain", "terrain_sample", "datum_check", "datum_stop", "depth_warnings",
            "depth_fine", "fine_stop")}
        summary["hecras_depth_basis"] = hecras_depth_basis_line(hst)
    if isinstance(hst, dict) and isinstance(hst.get("quality"), dict):
        report["hecras_quality"] = hst["quality"]      # 3.173.0: graded by run_health
    report["summary"] = summary
    report["screening_pass_lisflood"] = screening
    report["final_engine"] = {"model": final_model, "figures_from": dict(paths),
                              "adopted": datetime.datetime.now().isoformat(timespec="seconds")}
    # vector products from the final rasters
    dxy = dam_xy if dam_xy is not None else report.get("dam_xy")
    dam_ns = types.SimpleNamespace(dam_id=old.get("dam_id") or report.get("dam", {}).get("dam_id"),
                                   name=(report.get("dam") or {}).get("name", ""))
    st_ns = types.SimpleNamespace(
        scenario=getattr(st, "scenario", None) or old.get("scenario"),
        arrival_contours_hr=tuple(getattr(st, "arrival_contours_hr", None)
                                  or RunSettings().arrival_contours_hr),
        receptors=rec, incr_thresholds_ft=(),
        eap_map=getattr(st, "eap_map", None) or products.EAP_AUTO, eap_note=fallback)
    res_ns = types.SimpleNamespace(vectors={}, eap_map="", flood=None, gauges={}, plan={})
    old_vectors = dict((report.get("outputs") or {}).get("vectors") or {})
    warnings = list(report.get("warnings") or [])
    try:
        products.write_products(res_ns, report, st_ns, dam_ns, dxy, g, fin, None, None, None,
                                None, out_folder, model_dir, arrival_m,
                                crs=gdal_io.epsg_of(g.crs_wkt), unit_m=unit, plots=False)
    except Exception as e:
        warnings.append("Could not write the {} vector products: {}: {}".format(
            final_model, type(e).__name__, e))
    msg = ("Every figure in this report, the flood polygons and the hazard class come from {}; "
           "the {} screening pass is under 'screening_pass_lisflood' and its "
           "vector products are kept as '{}...'.".format(final_model, scr_prefix.strip(), scr_prefix))
    if msg not in warnings:
        warnings.append(msg)
    if fallback and fallback not in warnings:
        warnings.insert(0, fallback)
    dpc.pin_first(warnings)                  # 3.20.11: the dam point move stays first
    report["warnings"] = warnings
    vec = {k: v for k, v in old_vectors.items() if os.path.basename(str(v)) not in
           FINAL_VECTOR_NAMES}
    vec.update(res_ns.vectors)
    report.setdefault("outputs", {})["final"] = dict(paths)
    report["outputs"]["vectors"] = vec
    report["health"] = run_health.assess(report)             # 3.46.0: the run health card
    _write_json(rp, report)
    with open(os.path.join(model_dir, "run_report.md"), "w", encoding="utf-8") as f:
        f.write(render_report(report))
    try:
        products.write_html_report(report, model_dir, types.SimpleNamespace(
            eap_map=res_ns.eap_map, vectors=vec, dam_id=dam_ns.dam_id))
    except Exception as e:
        log("Could not write the HTML report again: {}".format(e))
    # dam.json: a 'modelled' status with the final model
    try:
        from . import damjson
        result = {"breach_occurs": True, "scenario": summary.get("scenario"),
                  "final_model": final_model,
                  "final_rasters": [os.path.relpath(p, out_folder).replace(os.sep, "/")
                                    for p in paths.values()],
                  "manifest": damjson.MANIFEST_REL, "run_report": damjson.REPORT_REL,
                  "screening_model": screening["model"]}
        if dxy is not None:
            result["extent_ft"] = damjson.extent_ft(g, fin["depth"], dxy, WET_M)
        if summary.get("domain_mi"):
            result["domain_mi"] = summary["domain_mi"]
        if os.path.exists(os.path.join(out_folder, "dam.json")):
            damjson.record_run(out_folder, {}, result)
    except Exception as e:
        log("dam.json not updated for {}: {}: {}".format(final_model, type(e).__name__, e))
    log("Run summary from {}: {:,} ac, max depth {} ft, max velocity {} ft/s (LISFLOOD-FP "
        "screening pass: {} ac, {} ft, {} ft/s).".format(
            final_model, summary["flooded_acres"], summary["max_depth_ft"],
            summary["max_velocity_fps"], old.get("flooded_acres"), old.get("max_depth_ft"),
            old.get("max_velocity_fps")))
    return summary


def preview(dam, dam_xy, st, terrain_src, inflow_xy=None, out_folder=None, cancel=None):
    """What a run would model, without running any flood model: the breach
    hydrograph, the first domain and simulation time. Used for the run-time
    estimate."""
    # H05: preview is a read-only estimate (run time / plan). Work on a copy so a crest it has to
    # estimate for the hydrograph is never written back onto the caller's dam - otherwise the real
    # run skips its own crest estimator and records the pre-flight guess as a surveyed crest.
    dam = copy.copy(dam)
    warnings = []
    cancel = cancel or (lambda: False)
    cs = st.cell_size_m
    if out_folder:
        attach_proposed(st, out_folder, dam, warnings, lambda _m: None)
    if st.breach_xy is not None:
        dam_xy = (float(st.breach_xy[0]), float(st.breach_xy[1]))
    src0 = terrain_src                     # 3.20.11: the dam point check reads it unedited
    if st.edits is not None and not st.edits.empty():
        terrain_src = cond.ConditionedTerrain(terrain_src, st.edits)
    # 3.20.11 (critique 9): the dam point check as the run does it, on the unedited source;
    # its result is cached by dam, point and DEM, so the run that follows gets the same answer
    pc = {}
    if not getattr(st, "proposed", None):
        _dam_point_check(dam, st, dam_xy, inflow_xy, src0, cs, pc, warnings, _quiet)
        rec = getattr(dam, "_point_check", None)
        if rec is not None and rec.get("outcome") == "moved":
            dam_xy = tuple(rec.get("_moved_xy") or rec["_mid_xy"])
            if rec.get("_midcrest_ft") is not None and (
                    dam.top_of_dam_ft is None or getattr(dam, "_top_from_dem", False)):
                dam.top_of_dam_ft = float(rec["_midcrest_ft"])
    near = terrain_src.read((dam_xy[0] - 60, dam_xy[1] - 60, dam_xy[0] + 60, dam_xy[1] + 60),
                            min(cs, 3.0))
    z = near.masked()
    X, Y = np.meshgrid(near.x_centers(), near.y_centers())
    sel = np.hypot(X - dam_xy[0], Y - dam_xy[1]) <= 30.0
    if not np.isfinite(z[sel]).any() and not getattr(st, "proposed", None):
        raise brmod.BreachInputError("{}: no DEM data at the dam point".format(dam.dam_id))
    if getattr(st, "proposed", None) and dam.top_of_dam_ft is None:
        dam.top_of_dam_ft = float(st.proposed["crest_m"]) / FT
    elif dam.top_of_dam_ft is None:
        # H05: the suite crest rule (98th percentile of the DEM within 30 m), never the single
        # highest cell (nanmax) - a nearby hill, road crown or spike reads the crest several feet
        # high, which can let the dam route the PMF without overtopping and be dropped silently.
        dam.top_of_dam_ft = float(np.nanpercentile(z[sel & np.isfinite(z)], 98)) / FT
    flood_mode = st.scenario in FLOOD_SCENARIOS
    hy_nb = None
    if flood_mode:
        hy, hy_nb, _ = _flood_hydrographs(dam, st, warnings)
        if hy is None:
            return {"breach_occurs": False, "warnings": warnings}
    else:
        hy = brmod.make_hydrograph(dam, st.breach_method, st.overrides, st.user_hydrograph)
    h_m = dam.dam_height_ft * FT
    top_m = dam.top_of_dam_ft * FT
    if inflow_xy is None:
        rad = max(90.0, 8.0 * h_m)
        search_rad = max(rad, 400.0)
        search_cell = min(cs, 20.0)
        local = terrain_src.read((dam_xy[0] - search_rad - 30, dam_xy[1] - search_rad - 30,
                                  dam_xy[0] + search_rad + 30, dam_xy[1] + search_rad + 30),
                                 search_cell)
        ai = _auto_inflow(terrain_src, local, dam, dam_xy, h_m, top_m, rad, search_rad,
                          search_cell, st, warnings, lambda *_a: None, cancel=cancel)
        inflow_xy, why = ai["xy"], ai["why"]
        if ai["from_crest"]:
            crest = ai["crest"]
            if inflow_xy is None:
                raise brmod.BreachInputError("{}: could not place the breach inflow: {}".format(
                    dam.dam_id, why))
            if crest is not None:
                dam_xy = crest
                warnings.append("Dam point was not on the embankment; crest moved to the nearest "
                                "ground at the top of dam within {:.0f} m.".format(search_rad))
    L = st.initial_length_mi * MILE
    W = st.half_width_mi * MILE
    half = L + W + 2 * st.planning_cell_m
    from . import gdal_io as gio
    gio.apply_cancel(terrain_src, cancel)
    try:
        if cancel():
            raise lfmod.Cancelled("cancelled")
        pl = terrain_src.read((inflow_xy[0] - half, inflow_xy[1] - half,
                               inflow_xy[0] + half, inflow_xy[1] + half), st.planning_cell_m)
        if cancel():
            raise lfmod.Cancelled("cancelled")
        path, plen = terrain.trace_downstream(pl, inflow_xy, L, cancel=cancel)
    finally:
        gio.apply_cancel(terrain_src, None)
    bounds = terrain.path_bounds(path + [dam_xy], W, snap=cs)
    duration_s = max(hy.duration_s, hy_nb.duration_s if hy_nb is not None else 0.0)
    if st.ambient_cfs and st.ambient_cfs > 0:
        duration_s += max(0.0, float(st.spinup_hr)) * 3600.0
    sim_time = _auto_sim_time(duration_s, bounds, st)
    w, h = terrain.bounds_size(bounds)
    # breach_occurs here means "there is a flood to model" (a no-breach flood scenario has one)
    return {"breach_occurs": True, "no_breach_scenario": st.scenario == SCENARIO_FLOOD_NO_BREACH,
            "cells": int(round(w / cs)) * int(round(h / cs)),
            "size_mi": (w / MILE, h / MILE), "cell_m": cs, "sim_time_s": sim_time,
            "peak_cfs": hy.peak_cfs, "inflow_xy": inflow_xy,
            "baseline": bool((flood_mode or (st.ambient_cfs or 0) > 0) and st.baseline
                             and (hy_nb is not None or not flood_mode)),
            "trace_mi": plen / MILE, "warnings": warnings, "path": path, "bounds": bounds,
            "direction": terrain.flow_direction(path), "dam_xy": tuple(dam_xy),
            "dam_point_check": pc.get("dam_point_check")}


def _shift(h, spin_s):
    """The hydrograph delayed by spin_s: its first value is held for that long so the model
    starts from the ambient flow, and the breach initiation moves with it."""
    if h is None or spin_s <= 0:
        return h
    t = np.concatenate([[0.0], np.asarray(h.t_s, float) + spin_s])
    q = np.concatenate([[float(h.q_cms[0])], np.asarray(h.q_cms, float)])
    return brmod.Hydrograph(t, q, h.method, h.params, h.notes, h.t_ref_s + spin_s)


def _zero_hydrograph(h, label):
    """No outflow over the same record: the baseline of a sunny-day run that has ambient flow."""
    return brmod.Hydrograph(np.array([0.0, float(h.t_s[-1])]), np.zeros(2), label,
                            {"scenario": label}, [], t_ref_s=h.t_ref_s)


def _with_flow(h, q_cms, horizon_s):
    """The hydrograph plus a steady flow, held until horizon_s (for models that take a single
    inflow series, ANUGA)."""
    if h is None or q_cms <= 0:
        return h
    t = np.unique(np.concatenate([np.asarray(h.t_s, float), [max(horizon_s, h.t_s[-1] + 1.0)]]))
    q = np.interp(t, h.t_s, h.q_cms, right=0.0) + q_cms
    return brmod.Hydrograph(t, q, h.method, h.params, h.notes, h.t_ref_s)


def _safe(name):
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in str(name))


def require_breach(st, what):
    """3.19.0: tools that vary or compare the breach (sensitivity, probabilistic) have nothing
    to do in the no-breach flood scenario."""
    if getattr(st, "scenario", None) == SCENARIO_FLOOD_NO_BREACH:
        raise brmod.BreachInputError(
            "{} varies the breach, and the scenario chosen has none. Choose the sunny-day "
            "scenario or the flood scenario with the breach.".format(what))


def _flood_hydrographs(dam, st, warnings):
    """(with-breach hydrograph, no-breach hydrograph, FloodResult). The first is
    None when the dam does not fail."""
    fi = st.flood
    if fi is None:
        raise brmod.BreachInputError("the flood scenario needs the inflow hydrograph")
    if st.scenario == SCENARIO_FLOOD_NO_BREACH:
        # 3.19.0: the routed outflow with no failure is the flood. It comes back as the first
        # hydrograph (what the models run) with no baseline: there is nothing to subtract.
        fr = floodmod.route_flood(dam, st.breach_method, st.overrides, fi, breach=False)
        warnings.append(
            "The no-breach outflow enters the model at the breach inflow point at the toe of "
            "the dam, not at the spillway outlet or along the crest. Close to the dam the "
            "flood path is approximate; further downstream it is the routed outflow.")
        return fr.no_breach, None, fr
    if st.breach_method == brmod.METHOD_USER:
        if not st.user_hydrograph or not fi.baseline_csv:
            raise brmod.BreachInputError(
                "with your own hydrographs the flood scenario needs both: the outflow with the "
                "breach and the outflow without it, each starting at breach initiation")
        hy = brmod.read_user_hydrograph(st.user_hydrograph)
        nb = floodmod.hydrograph_from_csv(fi.baseline_csv, "no-breach hydrograph")
        warnings.append("Your own hydrographs are used as given: time zero is breach initiation "
                        "in both.")
        return hy, nb, None
    fr = floodmod.route_flood(dam, st.breach_method, st.overrides, fi)
    if not fr.failed:
        return None, fr.no_breach, fr
    return fr.with_breach, fr.no_breach, fr


def _write_no_breach(res, report, warnings, model_dir, hy_nb):
    dpc.pin_first(warnings)                  # 3.20.11: the dam point move stays first
    report["warnings"] = warnings
    report["run_finished"] = datetime.datetime.now().isoformat(timespec="seconds")
    res.summary = report["summary"]
    res.warnings = warnings
    if hy_nb is not None:
        hy_nb.to_csv(os.path.join(model_dir, "no_breach_hydrograph.csv"))
    res.report_json = os.path.join(model_dir, "run_report.json")
    report["health"] = run_health.assess(report)             # 3.46.0: the run health card
    _write_json(res.report_json, report)
    res.report_md = os.path.join(model_dir, "run_report.md")
    from . import damjson
    with open(res.report_md, "w", encoding="utf-8") as f:
        f.write("# Breach model run: {}\n\nThe dam does not fail in this flood.\n\n{}\n".format(
            res.dam_id, "\n".join("- " + w for w in warnings)))
        if report.get("vertical_datum"):
            f.write("\n" + "\n".join(vdrun.report_lines(report["vertical_datum"])) + "\n")
        if report.get("dam_record"):
            f.write("\n" + "\n".join(damjson.report_lines(report["dam_record"])) + "\n")


def _assumptions(st, version, log, warnings, dam=None):
    """Core 1.2.0: the suite-wide assumptions this run used (damsuite.shared_defaults keys), for
    dam.json's "assumptions" entry, so a Crest hand-off and a Runner run of the same dam can be
    checked against the same starting values. Where the run differs from the shared defaults
    file it is logged (a per-run choice is allowed; it is just said). None when Core is too old."""
    try:
        from ..damsuite import shared_defaults as SD
    except Exception:                                            # noqa - Core < 1.2.0
        return None
    flood_mode = st.scenario in FLOOD_SCENARIOS
    mode, method = SD.from_runner_method(st.breach_method)
    used = {"failure_mode": mode, "breach_method": method, "manning_n": float(st.manning_n)}
    if st.scenario == SCENARIO_FLOOD_NO_BREACH:
        # 3.19.0: the flood with no failure uses no breach equation at all
        used.update(failure_mode=None, breach_method=None)
    elif flood_mode:
        vw = floodmod.pmf_vw_source(st.flood)
        used["pmf_breach_volume"] = {v: k for k, v in floodmod.PMF_VW.items()}.get(vw)
    else:
        # 3.19.0: the pool the run started at (START_POOL). Top of dam unless the user chose the
        # normal pool; an elevation the user stated is neither of the shared file's two choices
        rule = getattr(dam, "start_wse_rule", "") \
            if getattr(dam, "start_below_top_ft", None) is not None else ""
        used["sunny_day_start_pool"] = {"": "max_pool",
                                        brmod.START_NORMAL: "normal_pool"}.get(rule)
    entry = SD.assumptions(used, "ndbreach", version,
                           note="manning_n is the n where there is no n raster / NLCD class")
    for line in SD.differs_text(entry):
        log("Shared defaults: " + line)
    if not flood_mode and used.get("sunny_day_start_pool") == "max_pool" and \
            entry["shared_values"].get("sunny_day_start_pool") == "normal_pool":
        # 3.19.0: the run tools start from the shared value (START_POOL); this run was changed
        # back to the top of dam, or came from a tool without the choice
        w = ("The shared defaults file says a sunny-day breach starts at the normal pool; this "
             "run started at the top of dam (maximum pool). Choose 'Normal pool' under 'Sunny "
             "day: the pool when the breach starts' to follow the shared defaults.")
        log(w)
        if w not in warnings:
            warnings.append(w)
    elif not flood_mode and used.get("sunny_day_start_pool") is None:
        log("Shared defaults: this run started at an elevation you stated, {:.2f} ft below the "
            "top of dam.".format(float(getattr(dam, "start_below_top_ft", 0.0) or 0.0)))
    for p in SD.load().problems:
        log("Shared defaults: " + p)
    return entry


def _record_dam(dam, st, res, dam_xy, out_folder, top_from_dem, final_model, warnings, log,
                grid=None, depth=None, cut_off=None, crest_from=""):
    """v3.2.0: write what the run used into <dam folder>/dam.json (damjson.record_run) and add
    its "modelled" status. Conflicts with another tool's values become warnings. Never fails
    the run."""
    from . import damjson
    dr = st.dam_record or {}
    try:
        top_source = "dem" if top_from_dem else dr.get("top_source", "parameter")
        vals = damjson.values_used(dam, st, top_source, dr.get("point"), dr.get("nid_id"))
        vrec = getattr(st, "vertical_datum", None)        # 3.12.0: NGVD29 -> NAVD88
        vals, vnote = vdrun.damjson_values(vrec, vals, damjson.load(out_folder)[0])

        def rel(p):
            return os.path.relpath(p, out_folder).replace(os.sep, "/")
        breach = final_model != "none"
        result = {"breach_occurs": breach, "scenario": st.scenario,
                  "final_model": final_model,
                  "final_rasters": [rel(p) for p in res.final.values()],
                  "manifest": damjson.MANIFEST_REL, "run_report": damjson.REPORT_REL}
        if cut_off:
            result["cut_off"] = cut_off
        if res.baseline:
            result["baseline_rasters"] = [rel(p) for p in res.baseline.values()]
        if breach and grid is not None and depth is not None:
            result["extent_ft"] = damjson.extent_ft(grid, depth, dam_xy, WET_M)
            w, h = terrain.bounds_size(grid.bounds)
            result["domain_mi"] = [round(w / MILE, 2), round(h / MILE, 2)]
        # a top of dam this plugin estimated from the DEM is written with a note that marks it
        # as an estimate (and, when damjson supplies it, a "DEM estimate" datum), so a later run
        # re-estimates it instead of trusting one run's guess as a surveyed crest
        dem_note = ""
        if top_from_dem:
            fmt = getattr(damjson, "DEM_ESTIMATE_NOTE",
                          "estimated by this plugin from the {}; not a surveyed or as-built "
                          "crest")
            dem_note = fmt.format(crest_from or "DEM near the dam point")
        extra = {"vertical_datum": vdrun.VD.public(vrec)} if vrec else {}
        assume = _assumptions(st, damjson.plugin_version(), log, warnings, dam=dam)
        if assume:
            extra["assumptions"] = assume
        info = damjson.record_run(out_folder, vals, result, dr.get("read"),
                                  dem_top_note=dem_note, extra=extra or None)
        if vnote:
            info["datum_note"] = vnote
        if assume:
            info["assumptions"] = assume
    except Exception as e:           # the record is an extra; never lose the run for it
        info = {"error": "dam.json not updated: {}: {}".format(type(e).__name__, e),
                "warnings": [], "read": list(dr.get("read") or [])}
        info["warnings"].append(info["error"])
    for w in info.get("warnings") or []:
        log(w)
        if w not in warnings:
            warnings.append(w)
    return info


def _work_crs_text(writer, terrain_src):
    """v3.10.16: the run's model CRS as text (EPSG code or WKT), or None."""
    for obj in (writer, terrain_src, getattr(terrain_src, "base", None)):
        v = getattr(obj, "work_srs", None) if obj is not None else None
        if v:
            return str(v)
    return None


def units_warning(terrain_src):
    """The run report's 'DEM elevation units' warning, or "". 3.10.89: from the structured flag
    terrain_src.z_check (why the unit needs checking, e.g. gdal_io.NO_SAMPLE), not from the word
    'check' in the units note - a detected note names its Download DEM facts file, so a DEM
    named '..._check_...' warned."""
    z_check = str(getattr(terrain_src, "z_check", "") or "")
    if not z_check:
        return ""
    return ("DEM elevation units: {} - {}. Set 'DEM elevation units' explicitly if this is "
            "wrong; a feet DEM read as metres gives a wrong flood without any error.".format(
                getattr(terrain_src, "z_note", "") or "unknown", z_check))


def _z_to_m_of(terrain_src):
    """v3.10.16: metres per DEM elevation unit, or None when the terrain does not say."""
    v = getattr(terrain_src, "z_to_m", None)
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


ROAD_NEAR_M = 30.0      # v3.10.18: a road this close to the dam point may be the embankment


def crest_refused_text(dam, crf):
    """3.20.13: the warning of a CREST_LINE matched by structure id that the guard refused,
    worded from what places the dam instead: its DWR dam line (a batch), another dam line
    given (DAM_LINES), else the point as given (which the dam point check may still move)."""
    dli = getattr(dam, "_dam_line_info", None) or {}
    if getattr(dam, "crest_line_xy", None):
        if dli.get("used"):
            return "{}. The DWR dam line is used instead ({}).".format(
                crf, dwr_lines.describe(dli))
        return "{}. The dam line given is used instead{}.".format(
            crf, " ({})".format(dam._crest_line_source)
            if getattr(dam, "_crest_line_source", None) else "")
    return "{}. The dam point is used as given (the dam point check may still move " \
        "it).".format(crf)


def _check_inflow_site(report, st, dam, dam_xy, inflow_xy, path, downstream, from_plan,
                       warnings, log):
    """v3.10.18: the inflow point against the flow trace (terrain.inflow_side_check) and the
    dam point against the road layer. A disagreement is a prominent warning (the dam point
    or the downstream side is probably wrong) and is recorded in run_report.json:
    inflow_point.side_check and dam_point_checks."""
    if from_plan:
        return
    chk = terrain.inflow_side_check(dam_xy, inflow_xy, path, downstream,
                                    crest_line=getattr(dam, "crest_line_xy", None),
                                    max_from_dam_m=getattr(st, "inflow_max_from_dam_m", None))
    report.setdefault("inflow_point", {})["side_check"] = chk
    if not chk["ok"]:
        msg = ("{}: the breach inflow point ({:.1f}, {:.1f}) and the flow trace disagree on "
               "the downstream side: {}. The dam point or the downstream side is probably "
               "wrong; give the inflow point (just below the dam){}.".format(
                   terrain.SIDE_PROBLEM, inflow_xy[0], inflow_xy[1], "; ".join(chk["problems"]),
                   # 3.20.13: a dam line is already given (DAM_LINES, a DWR line in a batch,
                   # or the line the dam point check found): check it rather than ask for one
                   " or check the dam line ({})".format(
                       getattr(dam, "_crest_line_source", None) or "the dam line given")
                   if getattr(dam, "crest_line_xy", None) else
                   " or the DWR dam line (DAM_LINES)"))
        warnings.insert(0, msg)
        log(msg)
    if chk.get("far"):
        # v3.12.10: DWR-4031's first run put the inflow 393 m away in a farmyard draw
        msg = ("{}: {} ({:.1f}, {:.1f}). Give the inflow point (just below the dam) if it is "
               "not the downstream toe.".format(terrain.INFLOW_FAR, chk["far"], inflow_xy[0],
                                                inflow_xy[1]))
        if not any(w.startswith("Breach inflow: " + terrain.INFLOW_FAR) for w in warnings):
            warnings.insert(0, msg)
        log(msg)
    roads = getattr(st, "road_lines", None) or []
    rd = terrain.nearest_line_distance(dam_xy, roads) if roads else None
    line = getattr(dam, "crest_line_xy", None)
    ld = terrain.nearest_line_distance(dam_xy, [line]) if line else None
    report["dam_point_checks"] = {"road_m": None if rd is None else round(rd, 1),
                                  "dam_line_m": None if ld is None else round(ld, 1)}
    found = getattr(dam, "_crest_line_source", None) == dpc.FOUND_LINE_SOURCE
    what = "the dam line found on the DEM" if found else "the DWR dam line"
    if line:
        # v3.10.22: the DWR dam line (run CRS), for the HEC-RAS dam line along the crest
        report["crest_line_xy"] = [[round(float(x), 3), round(float(y), 3)] for x, y in line]
        if found:                       # 3.20.11: HEC-RAS labels it as found, not "yours"
            report["crest_line_source"] = dpc.FOUND_LINE_SOURCE
    if rd is not None and rd <= ROAD_NEAR_M:
        if line:
            # v3.10.22: say "on the dam line" only when the dam point is (it may not be)
            where = ("which is on {}".format(what) if ld is not None and ld <= ROAD_NEAR_M else
                     "{:.0f} m from {}".format(ld, what) if ld is not None else
                     ("with a dam line found on the DEM" if found else
                      "with a DWR dam line given"))
            msg = ("A road runs {:.0f} m from the dam point, {}: the road is on (or beside) "
                   "this embankment; the crest comes from the dam line.".format(rd, where))
        else:
            msg = ("A road runs {:.0f} m from the dam point: the embankment in the DEM may be "
                   "the road's fill rather than the dam (DWR-3161 sits on the ND-23 fill). "
                   "Check the dam point, or give the DWR dam line (DAM_LINES) so the crest "
                   "comes from the dam line.".format(rd))
        report["dam_point_checks"]["note"] = msg
        warnings.append(msg)
        log(msg)


def _auto_inflow(terrain_src, local, dam, dam_xy, h_m, top_m, rad, search_rad, search_cell, st,
                 warnings, log, cancel=None):
    """3.20.11: the automatic breach inflow, as _run_dam_once placed it before (lines taken out
    unchanged so preview() and the dam point check's replay use the same sequence):
    _downstream_inflow (the toe band along a dam line, else find_inflow_point), then
    terrain.place_from_crest when that found nothing. Returns {"xy", "why", "crest" (the crest
    place_from_crest moved to, or None), "from_crest" (it ran), "ds_info", "toe_kw",
    "toe_pick" (the toe band placed it)}; "xy" is None when both failed (the callers raise)."""
    ds_info = {}
    toe_kw = _toe_kwargs(dam, st)
    xy, why = _downstream_inflow(terrain_src, local, dam, dam_xy, h_m, top_m, rad,
                                 search_cell, warnings, log, out=ds_info,
                                 max_from_dam_m=getattr(st, "inflow_max_from_dam_m", None),
                                 cancel=cancel, **toe_kw)
    # out["toe"] is set only when the toe band did not place it
    toe_pick = xy is not None and "toe" not in ds_info
    crest, from_crest = None, False
    if xy is None:
        from_crest = True
        xy, crest, why = terrain.place_from_crest(local, dam_xy, h_m, top_m, search_rad,
                                                  downstream=ds_info.get("direction"),
                                                  cancel=cancel)
    return {"xy": xy, "why": why, "crest": crest, "from_crest": from_crest,
            "ds_info": ds_info, "toe_kw": toe_kw, "toe_pick": toe_pick}


def _toe_kwargs(dam, st):
    """v3.12.10: the toe-band settings of _downstream_inflow: the dam line (DAM_LINES, else a
    batch's CREST_LINE), the band and the fine cell."""
    return {"toe_line": getattr(dam, "crest_line_xy", None) or getattr(st, "midcrest_line", None),
            "toe_band_m": getattr(st, "inflow_toe_band_m", None),
            "toe_cell_m": getattr(st, "inflow_toe_cell_m", None),
            "toe_min_outer_m": getattr(st, "inflow_toe_min_outer_m", None),
            **_toe_slope(dam, st)}


def _toe_slope(dam, st):
    """v3.13.0: the downstream slope of the toe band's outer limit H x (slope + 1) and where it
    is from: the setting (inflow_toe_ds_slope_h), the dam's DS_SLOPE / F_DS, the DWR record's
    downstream_slope (dam.dwr_ds_slope_h, core/dwr_slope.apply_to_dam; PierreD: "downstream slope
    data is in dwr data"), else None (3:1 and a warning)."""
    for v, src in ((getattr(st, "inflow_toe_ds_slope_h", None), "the run setting"),
                   (getattr(dam, "ds_slope_h", None), "DS_SLOPE / F_DS"),
                   (getattr(dam, "dwr_ds_slope_h", None),
                    getattr(dam, "dwr_ds_slope_note", None) or "the DWR record")):
        try:
            z = float(v)
        except (TypeError, ValueError):
            continue
        if z > 0 and math.isfinite(z):
            return {"toe_ds_slope_h": z, "toe_ds_slope_src": src}
    why = getattr(dam, "dwr_ds_slope_note", None)
    return {"toe_ds_slope_h": None, "toe_ds_slope_src": "no DS_SLOPE / F_DS; {}".format(
        why or "no DWR record downstream_slope")}


def _inflow_depth_check(local, inflow_xy, h_m, top_m, top_from_dem, warnings, log,
                        has_line=False, out=None):
    """v3.20.8: a warning only (the pick is kept): the automatic breach inflow's ground, read
    on the search grid (`local`), is more than terrain.INFLOW_DEEP_FACTOR times the dam height
    below the top of dam. DWR-3034 (no dam line): 53.3 ft below the 30.7 ft dam's top, 1.74 H,
    maybe a deeper coulee beside the dam. Not run on a toe-band pick (read on the fine DEM).
    `has_line`: a dam line was given (the toe band did not place it), so the advice does not
    ask for one. `out` (run_report.json inflow_point) gets depth_below_top_h and, with the
    warning, depth_check. Skipped quietly when the height, top or ground is not known.
    Returns the message, or None."""
    try:
        h, top = float(h_m), float(top_m)
        r, c = local.rc(inflow_xy[0], inflow_xy[1])
        if not local.inside(r, c) or not local.valid()[r, c]:
            return None
        z = float(local.data[r, c])
    except (TypeError, ValueError, AttributeError, IndexError):
        return None
    if not (math.isfinite(h) and math.isfinite(top) and math.isfinite(z)) or h <= 0:
        return None
    drop = top - z
    if out is not None:
        out["depth_below_top_h"] = round(drop / h, 2)
    if drop <= terrain.INFLOW_DEEP_FACTOR * h:
        return None
    msg = ("{}: the breach inflow is {:.1f} ft below the top of dam, {:.1f} times the dam "
           "height ({:.1f} ft): it may be in a deeper drainage beside the dam, or the top of "
           "dam{} may be high. Check qa_inflow_map.png, or give the inflow point{}.".format(
               terrain.INFLOW_DEEP, drop / FT, drop / h, h / FT,
               " estimated from the DEM" if top_from_dem else "",
               "" if has_line else " or a dam line"))
    if out is not None:
        out["depth_check"] = msg
    warnings.insert(0, msg)              # first in "Things to check", as the other CHECK flags
    log(msg)
    return msg


def _toe_inflow(terrain_src, toe_line, direction, h_m, top_m, pool, dam_xy, band_m=None,
                cell_m=None, max_from_dam_m=None):
    """v3.12.10: terrain.toe_band_inflow on the fine DEM read around the dam line."""
    lo, hi = terrain.INFLOW_TOE_BAND_M if band_m is None else (float(band_m[0]),
                                                               float(band_m[1]))
    cap = terrain.INFLOW_MAX_FROM_DAM_M if max_from_dam_m is None else float(max_from_dam_m)
    cell = float(cell_m) if cell_m else terrain.INFLOW_TOE_CELL_M
    native = terrain_native_cell(terrain_src)
    if native and native > cell:
        cell = native
    a = np.asarray(toe_line, dtype=float).reshape(-1, 2)
    # room for the band to widen up to the cap (terrain.INFLOW_TOE_WIDEN_M)
    pad = max(hi, min(cap, hi + 60.0)) + 3.0 * cell
    fine = terrain_src.read((a[:, 0].min() - pad, a[:, 1].min() - pad,
                             a[:, 0].max() + pad, a[:, 1].max() + pad), cell)
    return terrain.toe_band_inflow(fine, a, direction, h_m, top_m, band_m=(lo, hi), pool=pool,
                                   max_from_dam_m=min(cap, hi + 60.0), dam_xy=dam_xy)


def _water_window(terrain_src, line, pad_m=None, cover_xy=None):
    """3.20.12: terrain.water_window on the run's terrain (its own cell when coarser)."""
    return terrain.water_window(terrain_src.read, line, terrain_native_cell(terrain_src),
                                pad_m=pad_m, cover_xy=cover_xy)


def _covers(g, xy):
    if g is None or xy is None:
        return False
    r, c = g.rc(xy[0], xy[1])
    return 2 <= r < g.ny - 2 and 2 <= c < g.nx - 2


def _side_conflict_warning(conflict, warnings, log):
    """3.20.12 (review): terrain.downstream_direction kept the old rule's side against the
    water test (info "side_conflict": a dry reservoir with a pond below the dam, or a small pond
    higher than larger water on the other side), or (lead) took the water's side against the old
    rules (kind terrain.CONFLICT_WATER_KEPT): CHECK THE INFLOW SIDE with both readings, first
    in "Things to check". Returns the record for run_report.json
    inflow_point.water_check.side_conflict (with the warning), or None."""
    if not conflict:
        return None
    if conflict.get("kind") == terrain.CONFLICT_WATER_KEPT:
        # 3.20.12 (lead): the water's side, against the old rules: kept, never silently
        msg = ("{}: {}. The run took the side away from that water as downstream. Look at "
               "qa_inflow_map.png, or give the inflow point (just below the dam).".format(
                   terrain.INFLOW_SIDE, terrain.side_conflict_text(conflict)))
        warnings.insert(0, msg)
        log(msg)
        return dict(conflict, warning=msg)
    if conflict.get("kind") == terrain.CONFLICT_NO_OTHER_RULE and \
            str(conflict.get("why", "")).startswith("the pool / ground rules could not be run"):
        # 3.20.12 (final review): the old rules raised; the water's side, unchecked
        msg = ("{}: {}. The run took the side away from that water as downstream. Look at "
               "qa_inflow_map.png, or give the inflow point (just below the dam).".format(
                   terrain.INFLOW_SIDE, conflict["why"]))
        warnings.insert(0, msg)
        log(msg)
        return dict(conflict, warning=msg)
    kept, water = conflict.get("kept") or {}, conflict.get("water") or {}
    msg = ("{}: the reservoir's flat water and the pool / ground rules disagree on the downstream "
           "side of the dam line; the run kept {} ({}). The water test reads: {}. Check "
           "qa_inflow_map.png, or give the inflow point (just below the dam).".format(
               terrain.INFLOW_SIDE, "the pool / ground rule's side"
               if kept.get("side_how") != terrain.SIDE_WATER else "the higher water's side",
               kept.get("how"), conflict.get("why") or water.get("why")))
    warnings.insert(0, msg)
    log(msg)
    return dict(conflict, warning=msg)


def _flip_blocked(pool_grid, pmask, side_how, toe_line, dam_xy, xy2, lvl, cancel=None):
    """3.20.12 (review): why the inflow water check must not move the pick to `xy2` on the
    other side of the dam line, or None: it is in the pool (pool_mask, `pmask`) that decided the
    side (terrain.SIDE_POOL / SIDE_POOL_POINT), or in a closed depression of `pool_grid` whose
    fill brings it to `lvl` (the first pick's water) or above (a dry reservoir behind the dam,
    not its toe)."""
    if pool_grid is None or xy2 is None:
        return None
    r, c = pool_grid.rc(xy2[0], xy2[1])
    if not pool_grid.inside(r, c):
        return None
    if pmask is not None and side_how in (terrain.SIDE_POOL, terrain.SIDE_POOL_POINT):
        dec = terrain.pool_at_dam(pmask, pool_grid, dam_xy, toe_line)
        if dec[r, c]:
            return "its toe is in the pool behind the dam that decided the side"
    z = pool_grid.masked()
    filled = terrain.priority_flood(z, cancel=cancel)
    f = filled[r, c] - z[r, c]
    if np.isfinite(f) and f > terrain.POOL_SHALLOW_M and filled[r, c] >= lvl:
        return ("its toe is in a closed depression that fills to {:.1f} ft, above that "
                "water".format(filled[r, c] / FT))
    return None


def _inflow_water_check(terrain_src, toe_line, direction, how, xy, why, h_m, top_m, pool,
                        dam_xy, band_m, cell_m, max_from_dam_m, wgrid, warnings, log, out,
                        pool_grid=None, pmask=None, side_how=None, cancel=None):
    """3.20.12, the inflow water check (PierreD, 2026-11-17: the breach inflow landed on the
    reservoir with a dam line given): after the side is chosen, a toe-band pick on
    hydro-flattened water no more than terrain.INFLOW_WATER_DROP x H below the top of dam that
    touches the dam line on the inflow's side (terrain.inflow_water_hit) may be the reservoir.
      - The other side holds higher flat water against the line (by WATER_LEVEL_TIE_M), not
        much smaller (terrain.WATER_SIDE_AREA_RATIO): the inflow's water is below the reservoir
        (a lake at the toe): kept.
      - Else the toe band on the other side: used when its pick is not on such water itself and
        its ground is at least WATER_LEVEL_TIE_M below the first pick's water (that water is
        then held up by the dam); a warning says so. When that ground is at least
        WATER_LEVEL_TIE_M above the water, the dam does not hold the water up (a lake at the
        toe, DWR-5420): kept.
      - Else (the other side found nothing, is on flat water too, or its toe is within
        WATER_LEVEL_TIE_M of the water: DWR-3161, one level both sides; review: or its toe is
        in the pool that decided the side, or in a closed depression filling to that water or
        above, a dry reservoir: _flip_blocked) kept, with a CHECK THE INFLOW SIDE warning
        (first in "Things to check").
    Recorded in `out` (run_report.json inflow_point): water_check, and side_how
    terrain.SIDE_FLIPPED on a flip. Returns (xy, why, direction, how), changed only on a flip.
    Never stops the run."""
    rec = {}
    try:
        g = wgrid if _covers(wgrid, xy) else _water_window(terrain_src, toe_line, cover_xy=xy)
        hit = terrain.inflow_water_hit(g, toe_line, direction, h_m, top_m, xy)
    except lfmod.Cancelled:
        raise
    except Exception as e:                       # noqa: BLE001
        rec = {"ok": None, "why": "not checked: {}: {}".format(type(e).__name__, e)}
        hit = None
    if out is not None:
        out["water_check"] = rec
    if hit is None:
        if not rec:
            rec.update(ok=True, on_water=False)
        return xy, why, direction, how
    lvl, tie = hit["level_m"], terrain.WATER_LEVEL_TIE_M
    rec.update(ok=False, on_water=True, level_ft=round(lvl / FT, 2),
               below_top_h=hit["below_top_h"], area_ac=hit["area_ac"],
               other_level_ft=(None if hit["other_level_m"] is None else
                               round(hit["other_level_m"] / FT, 2)))
    what = "flat water at {:.1f} ft, {:.2f} H below the top of dam, against the dam line".format(
        lvl / FT, hit["below_top_h"])
    if (hit["other_level_m"] is not None and hit["other_level_m"] >= lvl + tie and
            hit.get("other_area_ac") is not None and
            hit["other_area_ac"] >= terrain.WATER_SIDE_AREA_RATIO * hit["area_ac"]):
        rec.update(ok=True, kept=("the other side holds higher flat water ({:.1f} ft): the "
                                  "inflow's water is below the reservoir".format(
                                      hit["other_level_m"] / FT)))
        log("Breach inflow water check: the inflow is on {}; kept ({}).".format(what,
                                                                                rec["kept"]))
        return xy, why, direction, how
    flip = (-direction[0], -direction[1])
    reason = None
    try:
        # the pool mask (`pool`, as pool_mask found it) is not the reservoir on the side now
        # taken as downstream (terrain.pool_downstream_off)
        xy2, why2 = _toe_inflow(terrain_src, toe_line, flip, h_m, top_m,
                                terrain.pool_downstream_off(pool, toe_line, flip), dam_xy,
                                band_m, cell_m, max_from_dam_m)
    except lfmod.Cancelled:
        raise
    except Exception as e:                       # noqa: BLE001
        xy2, why2 = None, "{}: {}".format(type(e).__name__, e)
    if xy2 is None:
        reason = "the toe band there found nothing ({})".format(why2)
    else:
        try:
            g2 = g if _covers(g, xy2) else _water_window(terrain_src, toe_line, cover_xy=xy2)
            hit2 = terrain.inflow_water_hit(g2, toe_line, flip, h_m, top_m, xy2)
            r, c = g2.rc(xy2[0], xy2[1])
            z2 = float(g2.data[r, c]) if g2.inside(r, c) and g2.valid()[r, c] else float("nan")
        except lfmod.Cancelled:
            raise
        except Exception as e:                   # noqa: BLE001
            hit2, z2 = None, float("nan")
            reason = "not read: {}: {}".format(type(e).__name__, e)
        if reason is None:
            if hit2 is not None:
                reason = ("its toe is on flat water too ({:.1f} ft, {:.2f} H below the top of "
                          "dam)".format(hit2["level_m"] / FT, hit2["below_top_h"]))
            elif not math.isfinite(z2):
                reason = "no DEM at its toe"
            elif z2 >= lvl + tie:
                # the water is lower than the other side's toe: the dam does not hold it up
                # (DWR-5420: Chase Lake 0.9 H below the 5 ft dam's top, at its toe)
                rec.update(ok=True, kept=("the other side's toe ({:.1f} ft) is higher than "
                                          "this water: the dam does not hold it up".format(
                                              z2 / FT)), other_toe_ft=round(z2 / FT, 2))
                log("Breach inflow water check: the inflow is on {}; kept ({}).".format(
                    what, rec["kept"]))
                return xy, why, direction, how
            elif z2 > lvl - tie:
                reason = ("its toe ({:.1f} ft) is within {:.1f} ft of that water".format(
                    z2 / FT, tie / FT))
    if reason is None:
        try:
            reason = _flip_blocked(pool_grid, pmask, side_how, toe_line, dam_xy, xy2, lvl,
                                   cancel=cancel)
        except lfmod.Cancelled:
            raise
        except Exception as e:                   # noqa: BLE001 - then do not move it
            reason = "its toe's pool not checked: {}: {}".format(type(e).__name__, e)
    if reason is None:
        rec.update(ok=True, flipped=True, first_xy=[round(float(xy[0]), 2), round(float(xy[1]), 2)],
                   first_side=how, other_toe_ft=round(z2 / FT, 2))
        msg = ("Breach inflow: moved to the other side of the dam line. On the side first taken "
               "as downstream ({}) the toe was on {}, which is likely the reservoir; the other "
               "side's toe is {:.1f} ft lower than that water. Check qa_inflow_map.png.".format(
                   how, what, (lvl - z2) / FT))
        warnings.append(msg)
        log(msg)
        if out is not None:
            out["side_how"] = terrain.SIDE_FLIPPED
            out["direction"] = flip
        how2 = ("turned round by the inflow water check: the toe on the side first taken ({}) "
                "was on the reservoir's flat water, {:.1f} ft, {:.2f} H below the top of "
                "dam".format(how, lvl / FT, hit["below_top_h"]))
        if out is not None:
            out["how"] = how2
        return xy2, why2, flip, how2
    msg = ("{}: the breach inflow ({:.1f}, {:.1f}) is on {}, on the side the run took as "
           "downstream ({}). It may be the reservoir. The other side was not used: {}. Check "
           "qa_inflow_map.png, or give the inflow point (just below the dam).".format(
               terrain.INFLOW_SIDE, xy[0], xy[1], what, how, reason))
    rec.update(warning=msg, other_side=reason)
    warnings.insert(0, msg)
    log(msg)
    return xy, why, direction, how


def _downstream_inflow(terrain_src, local, dam, dam_xy, h_m, top_m, rad, cell, warnings, log,
                       out=None, max_from_dam_m=None, toe_line=None, toe_band_m=None,
                       toe_cell_m=None, toe_ds_slope_h=None, toe_min_outer_m=None,
                       toe_ds_slope_src=None, cancel=None):
    """find_inflow_point limited to the downstream side of the crest and outside the pool
    (core/terrain.downstream_direction, pool_mask). The pool needs terrain well past the
    reservoir, so it is read on its own (POOL_HALF_M around the dam, at the search cell).
    v3.12.10 (PierreD): with a dam line (`toe_line`) and a downstream side, the inflow is the
    lowest ground at the downstream toe (terrain.toe_band_inflow along the full line on the 1 m
    DEM, outside the pool, widened while it is the dam's face). v3.13.0 (PierreD): the band runs
    5 m to H x (downstream slope + 1) out (terrain.toe_band_for_dam; 3:1 when the slope is not
    known; `toe_band_m` overrides it);
    find_inflow_point (with its 150 m cap) is the fallback, with a warning, when there is no
    line or the band has no valid cell."""
    if toe_line is None:
        toe_line = getattr(dam, "crest_line_xy", None)
    half = terrain.POOL_HALF_M
    pool_grid = pool = pmask = direction = None
    try:
        pool_grid = terrain_src.read((dam_xy[0] - half, dam_xy[1] - half,
                                      dam_xy[0] + half, dam_xy[1] + half), cell)
        # v3.12.10: with the shallow (hydro-flattened) pool against the dam line
        # L05: keep the raw mask so downstream_direction can reuse it (one priority_flood, not two)
        pmask = terrain.pool_mask(pool_grid, h_m, dam_xy, top_m,
                                  getattr(dam, "crest_line_xy", None))
        pool = pool_grid.like(pmask.astype(float), nodata=-1.0)
    except Exception as e:                       # noqa: BLE001 - the pool is a refinement
        log("Pool behind the dam not found ({}); the inflow search uses the side test only."
            .format(e))
    found = dpc.found_line_side(dam)
    has_line = toe_line is not None and len(toe_line) >= 2
    # 3.20.12: the DEM at 2 m round the dam line: the reservoir's flat water decides the side
    # (terrain.water_side) and the toe pick is checked against it (_inflow_water_check)
    wgrid = None
    if has_line:
        try:
            wgrid = _water_window(terrain_src, toe_line)
        except Exception as e:                   # noqa: BLE001 - a refinement
            log("Flat water round the dam line not read ({}: {}); the side comes from the pool "
                "and the ground.".format(type(e).__name__, e))
    side_info = {}
    try:
        if found is not None:
            direction, how = found
            side_info["side_how"] = terrain.SIDE_FOUND_LINE
        else:
            crest_xy = None
            if pool_grid is not None:
                # v3.10.16: the crest of this dam (ground at the top of dam), not the highest
                # ground in the circle (a hill)
                crest_xy = terrain.embankment_crest(local, dam_xy, h_m, top_m,
                                                    max(rad, 400.0))[0]
            direction, how = terrain.downstream_direction(
                pool_grid, dam_xy, h_m, crest_line=getattr(dam, "crest_line_xy", None),
                crest_xy=crest_xy, top_m=top_m, pool=pmask,      # L05: reuse the mask above
                water_grid=wgrid, water_line=toe_line, info=side_info,
                surface_ac=getattr(dam, "surface_area_top_ac", None), water_read=terrain_src.read)
    except Exception as e:                       # noqa: BLE001
        direction, how = None, "downstream direction failed: {}".format(e)
        side_info["side_how"] = terrain.SIDE_NONE
    log("Downstream side of the crest: {}".format(
        "({:.2f}, {:.2f}), {}".format(direction[0], direction[1], how) if direction else how))
    if out is not None:                  # v3.10.18: place_from_crest keeps to this side too
        out["direction"], out["how"] = direction, how
        out["side_how"] = side_info.get("side_how", terrain.SIDE_NONE)
        if side_info.get("water"):
            out["side_water"] = side_info["water"]
    conflict = _side_conflict_warning(side_info.get("side_conflict"), warnings, log)
    # 3.20.12 (review, DWR-2791): a side not taken from the pool mask - the reservoir's flat
    # water or the found line - leaves the mask's cells below the dam (a borrow pit, a road-held
    # low: the false pool) out of the reservoir, so the toe band can reach the real toe there
    pool_raw = pool
    if has_line and direction is not None and side_info.get("side_how") in terrain.SIDES_NOT_POOL:
        pool = terrain.pool_downstream_off(pool_raw, toe_line, direction)
    if toe_line is not None and len(toe_line) >= 2 and direction is not None:
        band_how = None
        if toe_band_m is None:
            toe_band_m, band_how, known = terrain.toe_band_for_dam(
                h_m, toe_ds_slope_h, min_outer_m=toe_min_outer_m,
                cap_m=max_from_dam_m)
            if toe_ds_slope_src:
                band_how += "; slope: {}".format(toe_ds_slope_src)
            if not known:
                msg = ("Breach inflow: toe band {:.0f}-{:.0f} m ({}); check the inflow "
                       "point.".format(toe_band_m[0], toe_band_m[1], band_how))
                warnings.append(msg)
                log(msg)
            elif toe_ds_slope_h is None:      # v3.13.0 (PierreD): 3:1 when no slope is known
                msg = ("Breach inflow: the dam's downstream slope is not known ({}); the toe "
                       "band uses {:g}:1, {:.0f}-{:.0f} m. Give DS_SLOPE / F_DS to check it."
                       .format(toe_ds_slope_src or "no DS_SLOPE / F_DS",
                               terrain.INFLOW_TOE_DS_SLOPE_DEFAULT, toe_band_m[0],
                               toe_band_m[1]))
                warnings.append(msg)
                log(msg)
            log("Breach inflow toe band: {:.0f}-{:.0f} m downstream of the dam line ({})".format(
                toe_band_m[0], toe_band_m[1], band_how))
        if out is not None:
            out["toe_band_m"], out["toe_band_how"] = tuple(toe_band_m), band_how
        try:
            xy, why = _toe_inflow(terrain_src, toe_line, direction, h_m, top_m, pool, dam_xy,
                                  toe_band_m, toe_cell_m, max_from_dam_m)
        except Exception as e:                   # noqa: BLE001 - the old search is the fallback
            xy, why = None, "{}: {}: {}".format(terrain.NO_TOE, type(e).__name__, e)
        if xy is not None:
            xy, why, direction, how = _inflow_water_check(
                terrain_src, toe_line, direction, how, xy, why, h_m, top_m, pool_raw, dam_xy,
                toe_band_m, toe_cell_m, max_from_dam_m, wgrid, warnings, log, out,
                pool_grid=pool_grid, pmask=pmask, side_how=side_info.get("side_how"),
                cancel=cancel)
            if conflict is not None and out is not None:
                out["water_check"] = dict(out.get("water_check") or {}, side_conflict=conflict)
            return xy, "{}, downstream side ({})".format(why, how)
        toe_why = why
    elif toe_line is None or len(toe_line) < 2:
        toe_why = "{}: no dam line (DAM_LINES or CREST_LINE)".format(terrain.NO_TOE)
    else:
        toe_why = "{}: the downstream side of the dam line is not known".format(terrain.NO_TOE)
    msg = ("Breach inflow: not placed at the downstream toe ({}); the lowest ground near the "
           "dam point is used instead (within {:.0f} m of the dam {}). Check it, or give the "
           "inflow point.".format(toe_why, terrain.INFLOW_MAX_FROM_DAM_M if max_from_dam_m is None
                                  else float(max_from_dam_m),
                                  "line" if getattr(dam, "crest_line_xy", None) else "point"))
    warnings.append(msg)
    log(msg)
    if out is not None:
        out["toe"] = toe_why
        if conflict is not None:
            out["water_check"] = dict(out.get("water_check") or {}, side_conflict=conflict)
    xy, why = terrain.find_inflow_point(
        local, dam_xy, h_m, top_m, rad, downstream=direction, pool=pool,
        crest_line=getattr(dam, "crest_line_xy", None),
        max_from_dam_m=max_from_dam_m)
    if why.startswith(terrain.INFLOW_FAR):
        # v3.12.10: the low ground is far from the dam (DWR-4031: 393 m, a farmyard draw)
        warnings.insert(0, "Breach inflow: {}. Give the inflow point (just below the dam) if "
                           "this is not the downstream toe.".format(why))
        log(warnings[0])
    if why.startswith(terrain.NO_DOWNSTREAM):
        warnings.append("Breach inflow: {}. Give the inflow point (just below the dam) if this "
                        "is not the downstream toe.".format(why))
        log(warnings[-1])
    elif xy is not None and direction is not None:
        why = "{}, downstream side ({})".format(why, how)
    return xy, why


def _report_metrics(summary, report, st, grid, fin, cell_ac, arrival_m, out_folder, crs,
                    warnings, log):
    """v3.10.27 (#91): the report_metrics fields into `summary` and the water-body mask into
    report['water_mask']. Reporting only, never fails the run. Returns the mask (or None)."""
    from . import report_metrics as rm
    mask = None
    try:
        crs_wkt = getattr(grid, "crs_wkt", None) or crs
        mask, info = rm.build_mask(grid, getattr(st, "water_mask", None), crs_wkt,
                                   out_folder=out_folder, log=log)
        if info is not None:
            report["water_mask"] = info
            for p in info.get("problems") or []:
                warnings.append(p)
        src = "; ".join(os.path.basename(x) for x in (info or {}).get("sources") or [])
        summary.update(rm.flood_metrics(fin, grid, cell_ac, arrival_m,
                                        receptors=getattr(st, "receptors", None), mask=mask,
                                        mask_source=src or None, crs=crs))
        if mask is not None and out_folder and getattr(st, "write_final", True):
            gj = rm.write_mask_geojson(grid, mask, out_folder, crs=crs)
            if gj:
                report["water_mask"]["polygons"] = gj
    except Exception as e:      # noqa: BLE001 - extra figures never cost the run
        msg = "Run-report metrics (#91) not computed: {}: {}".format(type(e).__name__, e)
        warnings.append(msg)
        log(msg)
    return mask


def _qa_maps(report, st, dam, dam_xy, inflow_xy, top_m, qa_ctx, path, dem, fin, out_folder,
             warnings, log, water_mask=None):
    """The QA PNGs (core/qa_maps.py) into the dam's output folder. Never fails the run."""
    try:
        from . import qa_maps
        mode = qa_maps.normalize(getattr(st, "qa_maps", None))
        if mode == qa_maps.QA_OFF or not out_folder:
            report["qa_maps"] = {"mode": mode}
            return
        depth = fin.get("depth") if isinstance(fin, dict) else None
        if depth is not None and dem is not None and np.shape(depth) != dem.data.shape:
            depth = None
        info, problems = qa_maps.write_qa_maps(
            mode, out_folder, getattr(dam, "dam_id", "") or "dam", qa_ctx.get("local") or dem,
            tuple(dam_xy), tuple(inflow_xy) if inflow_xy is not None else None, top_m,
            radius_m=qa_ctx.get("radius_m"), trace=path,
            crest_line=getattr(dam, "crest_line_xy", None), breach_xy=qa_ctx.get("breach_xy"),
            model_grid=dem, depth_m=depth, metrics=report.get("summary"),
            water_mask=water_mask, basemap=getattr(st, "qa_basemap", None) or "auto",
            basemap_labels=bool(getattr(st, "qa_basemap_labels", True)),
            avoid=_qa_cache_avoid(st, out_folder),
            point_check=report.get("dam_point_check"))       # 3.20.11
        report["qa_maps"] = info
        for p in problems:
            warnings.append(p)
            log(p)
        if info.get("inflow_map") or info.get("depth_map"):
            log("QA maps ({:.1f} s): {}".format(info.get("seconds", 0.0), ", ".join(
                os.path.basename(info[k]) for k in ("inflow_map", "depth_map") if info.get(k))))
    except Exception as e:  # noqa: BLE001 - QA maps are extras
        warnings.append("QA maps not written: {}: {}".format(type(e).__name__, e))


def _qa_cache_avoid(st, out_folder):
    """Folders the QA base-map tile cache must never be inside: the run's output folder and the
    folders of its inputs (3.11.0)."""
    out = [out_folder] if out_folder else []
    for k in ("dem_path", "dem", "terrain_path", "manning_path", "input_folder"):
        v = getattr(st, k, None)
        if isinstance(v, str) and v:
            out.append(v if os.path.isdir(v) else os.path.dirname(v))
    return tuple(out)


def _dem_resample_of(terrain_src):
    """{"method", "source"} of the DEM warp (GdalTerrain, also inside a ConditionedTerrain)."""
    t = terrain_src
    for _i in range(4):
        if t is None:
            return None
        if getattr(t, "resample", None):
            return {"method": t.resample, "source": getattr(t, "resample_source", "parameter")}
        t = getattr(t, "base", None)
    return None


def _manifest_extra(report, summary, warnings):
    """The manifest's "extra" block. v3.4.0 adds the near-dam refine and the DEM conditioning
    (buildings) so the manifest says what the rasters were made with."""
    extra = {"warnings": len(warnings), "final_model": summary["final_model"]}
    h = report.get("health") or run_health.assess(report)    # 3.111.0: the submittal flags
    extra["run_health"] = {"status": h.get("status"), "flags": run_health.flags_of(h),
                           "volume_ratio": h.get("volume_ratio"),
                           "max_edge_depth_ft": h.get("max_edge_depth_ft")}
    extra["lisflood_solver"] = report["settings"].get("lisflood_solver", lfmod.SOLVER_ACC)
    r = report.get("refine_near_dam")
    if r is not None:
        extra["refine_near_dam"] = {
            "applied": bool(r.get("applied")), "reason": r.get("reason"),
            "dist_mi": r.get("dist_mi"), "fine_cell_m": r.get("fine_cell_m"),
            "solver": r.get("solver"), "cells_replaced": r.get("cells_replaced"),
            "receptors_inside": (r.get("counts") or {}).get("total")}
    if report.get("dem_resample"):
        extra["dem_resample"] = dict(report["dem_resample"])
    if report.get("qa_maps"):
        extra["qa_maps"] = dict(report["qa_maps"])
    if report.get("anuga_culvert_inverts"):        # 3.10.71: where the inverts came from
        cs = anmod.culvert_invert_summary(report["anuga_culvert_inverts"])
        extra["anuga_culverts"] = {k: cs[k] for k in ("culverts", "invert_source", "enquiry_gap_m",
                                                      "enquiry_in_inlet", "enquiry_ends")}
    c = report.get("dem_conditioning")
    if c is not None:
        extra["dem_conditioning"] = {"buildings": c["buildings"], "edits": c["edits"],
                                     "manning_edits": c["manning_edits"]}
    return extra


def _manifest_effective(report, summary, st):
    """3.123.0: the manifest's "effective" block - the settings that decided the flood as the run
    used them (after the tool, the settings workbook and the defaults): engine, solver, cell,
    Manning n, the CFL used (the last LISFLOOD-FP / Boann pass's acc_cfl, else engine_key's),
    starting pool and breach. The full settings stay in "settings". Never raises."""
    eff = {}
    try:
        sett = report.get("settings") or {}
        g = lambda k, dflt=None: sett.get(k, getattr(st, k, dflt))   # noqa: E731
        exe = g("lisflood_exe", "")
        runs = report.get("lisflood_runs") or []
        stats = (runs[-1].get("stats") if runs and isinstance(runs[-1], dict) else None) or {}
        ek = engine_key(st)
        eff = {"engine": report.get("flood_engine_short") or lfmod.engine_name(exe),
               "engine_label": report.get("flood_engine"),
               "engine_exe": exe or None,
               "final_model": (summary or {}).get("final_model"),
               "lisflood_solver": g("lisflood_solver"),
               "solver": stats.get("solver"),
               "scenario": report.get("scenario", g("scenario")),
               "cell_size_m": stats.get("cell_size_m") or g("cell_size_m"),
               "manning_n": g("manning_n"),
               "acc_cfl": stats.get("acc_cfl", ek.get("flood_cfl")),
               "acc_cfl_default": stats.get("acc_cfl_default",
                                            getattr(st, "user_cfl", None) is None
                                            if "flood_cfl" in ek else None),
               "acc_theta": stats.get("acc_theta"),
               "boann_version": ek.get("boann_version"),
               "boann_devices": report.get("boann_devices"),
               "passes": len(runs),
               "anuga_runs": len(report.get("anuga_runs") or []) or None}
        dam = report.get("dam") or {}
        eff["start_pool"] = {"rule": dam.get("start_wse_rule") or "top of dam",
                             "below_top_ft": dam.get("start_below_top_ft"),
                             "top_of_dam_ft": dam.get("top_of_dam_ft")}
        hy = report.get("hydrograph")
        if hy:
            eff["breach"] = dict(hy)
        try:
            from ..damsuite import settings as _DS
            wb = _DS.current_path()
            if wb:
                eff["settings_workbook"] = wb
        except Exception:                                        # noqa
            pass
    except Exception as e:                                       # noqa - a record, never a stop
        eff["error"] = "{}: {}".format(type(e).__name__, e)
    return eff


def _json_default(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, np.bool_):
        return bool(o)
    return str(o)


def _clean(model_dir):
    for sub in ("lisflood", "lisflood_base", "anuga", "anuga_base"):
        d = os.path.join(model_dir, sub)
        if not os.path.isdir(d):
            continue
        for root, _dirs, files in os.walk(d):
            for fn in files:
                if fn.endswith((".asc", ".npz", ".msh", ".Vx", ".Vy", ".wd", ".Qx", ".Qy",
                                ".start")):
                    try:
                        os.remove(os.path.join(root, fn))
                    except OSError:
                        pass


def _anuga_mesh_report(a_runs):
    """run_report["anuga_mesh"]: the mesher asked for and the one actually used (the last
    ANUGA pass), every pass's mesh, and the 'gmsh mesh rejected: ...' line if any pass fell
    back to the default mesh."""
    meshes = [(r.get("stats") or {}).get("mesh") or {} for r in a_runs]
    last = meshes[-1] if meshes else {}
    out = {"requested": last.get("requested", "default"), "used": last.get("used", "default"),
           "passes": meshes}
    g = last.get("gmsh")
    if g:
        out["gmsh"] = g
    if last.get("embankments"):
        out["embankments"] = last["embankments"]
    for k in ("sizing", "refine_footprint"):       # 3.10.69: only when a sizing option is set
        if last.get(k):
            out[k] = last[k]
    rej = [m.get("rejected") for m in meshes if m.get("rejected")
           and m.get("requested") in ("gmsh", "gmsh_or_default")]
    if rej:
        from . import anuga_model as _am
        out["rejected"] = rej[-1]
        out["rejected_line"] = _am.rejected_line(rej[-1])
    return out


def scr_has_final(r):
    """A report whose figures come from a later engine (adopt_final_engine)."""
    return bool(r.get("final_engine") or r.get("screening_pass_lisflood"))


def add_pass_notes(warnings, notes, workdir):
    """3.154.0: add a flood pass's notes (lfmod.read_results) to the run's warnings, in place.
    Boann's breakline notes describe that pass's deck (the lines that meet its grid), so they
    replace the notes of the last pass run in the same folder (lfmod.boann_note_prefix), as the
    checkerboard and spike messages do: the report keeps the final pass's, also after a
    resume."""
    pre = lfmod.boann_note_prefix(workdir)
    warnings[:] = [w for w in warnings if not w.startswith(pre)]
    warnings.extend(n for n in notes if n not in warnings)


def breakline_dem_factor(path, choice):
    """3.154.0: the factor to metres of the crest raster model.breakline_dem (gdal_io
    z_to_m_factor). Its ValueError names the run DEM's setting; for this raster the setting is
    model.breakline_dem_z."""
    from . import gdal_io
    try:
        return gdal_io.z_to_m_factor(path, choice)[0]
    except ValueError as e:
        raise ValueError("the crest raster model.breakline_dem ({}) needs its elevation unit "
                         "in model.breakline_dem_z (meters, feet or us_feet); the DEM's setting "
                         "the message below names does not reach it. {}".format(path, e))


def _breaklines_final_pass(r):
    """3.154.0: the report's sentence on the lines the final pass's deck held."""
    runs = r.get("lisflood_runs") or []
    wr = ((runs[-1].get("stats") or {}).get("breaklines_written")
          if runs and isinstance(runs[-1], dict) else None)
    if not wr or len(wr) != 2:
        return ""
    if wr[0] == wr[1]:
        return " The final pass's deck held all {} of them.".format(wr[1])
    return (" The final pass's deck held {} of them: a pass's deck holds only the lines that "
            "meet its grid.".format(wr[0]))


def _quick_try(model_dir, st):
    """3.168.0: True for the sample dam's quick first try (sample.json in the dam folder and the
    clock held to the first try's 6 h or less), whose cut-off flood is expected."""
    try:
        folder = os.path.dirname(os.path.normpath(model_dir))
        cap = getattr(st, "sim_max_hr", None)
        return bool(os.path.isfile(os.path.join(folder, "sample.json")) and cap is not None
                    and float(cap) <= 6.0 + 1e-6)
    except Exception:                                          # noqa: BLE001 - a label only
        return False


def render_report(r):
    from .report_docx import (pass_number, domain_run_text, peak_inflow_text,   # stdlib only
                              run_assumption_lines, headline_peak_inputs)
    s = r["summary"]
    h = r["hydrograph"]
    lines = ["# Breach model run: {}".format(s["dam_id"]), "",
             "{} · {} · finished {}".format(r["tool"], r["policy"], r["run_finished"]), ""]
    # 3.46.0: one pass / warn / fail line before anything else (core/run_health.py)
    _card = run_health.card_line(r.get("health") or run_health.assess(r),
                                 quick_try=bool(r.get("quick_try")))
    if _card:
        lines += [_card, ""]
    # 3.111.0: a run whose volume balance, edge depth, mass balance or extent is off gets a
    # warning a reviewer cannot miss (the manifest's extra.run_health carries the same flags)
    _banner = run_health.banner_lines(r.get("health") or run_health.assess(r),
                                      quick_try=bool(r.get("quick_try")))
    if _banner:
        lines += _banner + [""]
    _bed = run_health.reservoir_lines(r)           # 3.113.0: fitted curve beside the curve
    if _bed:
        lines += _bed + [""]
    lines += ["## Result", "",
             "| | |", "|---|---|",
             "| Scenario | {} |".format(SCENARIO_TEXT.get(s.get("scenario"), "sunny day")),
             "| Final rasters from | {} |".format(s["final_model"]),
             "| {} | {:,.0f} cfs ({}) |".format(
                 "Peak outflow, NO breach" if s.get("no_breach_scenario")
                 else "Peak breach outflow", s["peak_breach_cfs"], s["breach_method"]),
             "| Storage at failure | {} |".format(
                 "not applicable (no breach)" if s.get("no_breach_scenario")
                 else "{} ac-ft".format(s["storage_at_failure_acft"])),
             "| Flooded area | {:,} ac ({:,} ac deeper than the arrival depth) |".format(
                 s["flooded_acres"], s["flooded_acres_over_arrival_depth"]),
             "| Maximum depth / velocity | {} ft / {} ft/s |".format(s["max_depth_ft"],
                                                                  s["max_velocity_fps"]),
             "| Latest arrival | {} h after {}{} |".format(
                 s["latest_arrival_hr"], "the start of the inflow" if s.get("no_breach_scenario")
                 else "breach initiation",
                 # v3.20.9 review: say when it is a lower bound (area still first wet late)
                 " ({})".format(s["latest_arrival_note"])
                 if s.get("latest_arrival_lower_bound") and s.get("latest_arrival_note") else ""),
             "| Domain | {} x {} mi after {} run(s) of {} |".format(
                 s["domain_mi"][0], s["domain_mi"][1], s["lisflood_runs"],
                 r.get("flood_engine_short", "LISFLOOD-FP"))]
    if r.get("boann_devices"):
        lines.append("| Boann ran on | {} |".format("; ".join(r["boann_devices"])))
    if (r.get("dam_line") or {}).get("source"):           # 3.20.13
        lines.append("| Dam line | {} |".format(dwr_lines.describe(r["dam_line"])))
    _dl = dpc.report_line(r.get("dam_point_check"))      # 3.20.11 (critique 17)
    if _dl:
        lines.append("| Dam location | {} |".format(_dl))
    if r.get("boundary_outflow_pct") is not None:      # Grok audit 3.1 (3.16.8)
        lines.append("| Breach volume that left the model | {:.0f}% ({:,.0f} ac-ft) |".format(
            r["boundary_outflow_pct"], r.get("boundary_outflow_acft") or 0.0))
    from . import report_metrics as _rm
    lines += _rm.report_lines(s)        # v3.10.27 (#91); nothing for an older report
    if s.get("receptors_flooded"):
        lines.append("| Reaches | {} |".format(s["receptors_flooded"]))
    if s.get("refine_near_dam"):
        lines.append("| Near the dam (v3.4.0) | {} |".format(s["refine_near_dam"]))
    if s.get("buildings"):
        lines.append("| Buildings (v3.4.0) | {} |".format(s["buildings"]))
    if s.get("anuga_mesher"):
        am = r.get("anuga_mesh") or {}
        g = am.get("gmsh") or {}
        txt = s["anuga_mesher"]
        if s["anuga_mesher"] == "gmsh" and g:
            txt = "gmsh ({:,} triangles, smallest {:g} m2, minimum angle {:g} deg)".format(
                g.get("triangles", 0), g.get("min_area_m2", 0), g.get("min_angle_deg", 0))
        elif am.get("requested") not in (None, "default", s["anuga_mesher"]):
            txt += " (asked for {})".format(am.get("requested"))
        lines.append("| ANUGA mesh | {} |".format(txt))
    if s.get("anuga_elevation"):
        lines.append("| ANUGA bed elevation | {} |".format(s["anuga_elevation"]))
    if s.get("anuga_checkpoint"):
        lines.append("| ANUGA checkpoints | {} |".format(s["anuga_checkpoint"]))
    if s.get("anuga_threads"):
        lines.append("| ANUGA threads | {} |".format(s["anuga_threads"]))
    if s.get("hecras_time_limit"):
        lines.append("| HEC-RAS wall-clock limit | {} |".format(s["hecras_time_limit"]))
    if s.get("hecras_depth_basis"):
        lines.append("| HEC-RAS depth basis | {} |".format(s["hecras_depth_basis"]))
    hq = r.get("hecras_quality") if isinstance(r.get("hecras_quality"), dict) else {}
    qa = hq.get("qa") if isinstance(hq.get("qa"), dict) else {}
    if qa.get("status"):
        qa_txt = qa["status"].upper()
        md = (qa.get("files") or {}).get("md")
        if md:
            qa_txt += " ({})".format(md)
        lines.append("| HEC-RAS QA | {} |".format(qa_txt))
    lines.append("")
    # A5 (v3.22.0): one line naming the inputs behind the headline routed breach peak
    _peak_inputs = headline_peak_inputs(r)
    if _peak_inputs:
        lines += [_peak_inputs, ""]
    # H4b (v3.22.0): a concrete list of what this run actually used, built from the report
    lines += ["## Assumptions used in this run", ""]
    lines += ["- {}: {}".format(k, v) for k, v in run_assumption_lines(r)]
    lines.append("")
    if s.get("anuga_mesh_rejected"):
        lines += ["## ANUGA mesh", "", "**" + s["anuga_mesh_rejected"] + "**", ""]
    hin = r.get("hecras_inflow") or {}
    if scr_has_final(r) and hin.get("status") == "fallback_breach" and hin.get("note"):
        lines += ["**HEC-RAS inflow:** " + hin["note"], ""]
    elif scr_has_final(r) and hin.get("status") == "moved":
        lines += ["**HEC-RAS inflow:** the run's inflow point was moved {:,.0f} ft downstream "
                  "along {} (ground {} ft) for the HEC-RAS inflow hydrograph.".format(
                      hin.get("moved_ft") or 0, hin.get("how", "the flow path"),
                      hin.get("ground_ft")), ""]
    scr = r.get("screening_pass_lisflood")
    if scr:
        ss = scr.get("summary") or {}
        lines += ["## Screening pass ({})".format(scr.get("model", "LISFLOOD-FP")), "",
                  scr.get("note", ""), "", "| | |", "|---|---|",
                  "| Flooded area | {:,} ac ({:,} ac deeper than the arrival depth) |".format(
                      ss.get("flooded_acres") or 0, ss.get("flooded_acres_over_arrival_depth") or 0),
                  "| Maximum depth / velocity | {} ft / {} ft/s |".format(
                      ss.get("max_depth_ft"), ss.get("max_velocity_fps")),
                  "| Latest arrival | {} h after breach initiation |".format(
                      ss.get("latest_arrival_hr"))]
        if ss.get("receptors_flooded"):
            lines.append("| Reaches | {} |".format(ss["receptors_flooded"]))
        lines.append("")
    warns = list(r.get("warnings") or [])
    # v3.20.9 review: "spreading" is the loop's word now (the wall-clock budget and the
    # clock-extension limit warnings say it), and those two limits are matched by name, not by
    # whatever other word their sentence happens to contain
    clk = any("clock extensions (clock" in w for w in warns)         # v3.20.9
    budget = any("of wall time, the budget for the domain-growth loop" in w for w in warns)
    fixed = any("end of the fixed clock" in w for w in warns)
    cut = clk or budget or fixed or any(
        "still" in w.lower() and ("advanc" in w.lower() or "moving" in w.lower()
                                  or "spreading" in w.lower() or "edge" in w.lower())
        for w in warns)
    if cut:
        hole = any("held up by a hole" in w for w in warns)
        cap = any("duration cap" in w for w in warns)
        runs = any("domain runs" in w for w in warns)
        if hole:
            why = "Wet cells are still on DEM no-data after one refill. Depth is held up by a hole, not by the clock."
        elif clk:
            why = ("The clock-extension limit ({} per domain run) stopped the clock while the flood was still "
                   "spreading. Latest arrival times near the edge of the wet area may be cut short. This is "
                   "not the duration cap or the domain-run limit.".format(MAX_CLOCK_EXTENSIONS))
        elif budget:
            why = ("The wall-clock budget for the domain-growth loop stopped the run while the flood was "
                   "still spreading or leaving an edge. The area, depth and latest arrival times below "
                   "may be incomplete. This is not the duration cap or the domain-run limit.")
        elif cap:
            why = "The duration cap stopped the clock while water was still moving. This is not the domain-run limit."
        elif runs:
            why = "The domain-run limit stopped the run while water was still leaving an edge. The duration cap did not stop it."
        elif fixed:
            why = ("This run reuses the clock of the run it repeats and never lengthens it, and the flood "
                   "was still spreading at its end. Latest arrival times near the edge of the wet area "
                   "may be cut short.")
        else:
            why = "The flood was still moving when the run stopped. The area and depth below are incomplete."
        reason = "DEM hole" if hole else ("clock-extension limit" if clk else (
            "wall-clock budget" if budget else ("duration cap" if cap else (
                "domain-run limit" if runs else ("fixed clock" if fixed else "still moving")))))
        r["cut_off"] = {"reason": reason, "detail": why}
        lines += ["## Results cut off", "", why, ""]
    if warns:
        lines += ["## Things to check", ""] + ["- " + w for w in warns] + [""]
    lines += ["## Flood outflow, no breach" if s.get("no_breach_scenario")
              else "## Breach (ND 5.1.1)", ""]
    for k in ("starting_wse_ft", "starting_wse_rule", "breach_bottom_ft", "hw_ft", "hb_ft",
              "storage_at_failure_acft", "storage_exponent_m", "breach_parameters",
              "failure_mode", "avg_breach_width_ft", "bottom_width_ft", "side_slope_h",
              "formation_time_hr", "pipe_initial_dia_ft", "pipe_collapse_dia_ft",
              "pipe_phase_hr", "tr60_peak_cfs", "tr60_rule", "breach_factor_br_ac",
              "embankment_area_ft2", "rise_time_hr", "base_time_hr", "shape",
              "xu_zhang_2009_failure_time_hr", "froehlich_1995_peak_cfs",
              "mlm_1984_peak_cfs", "xu_zhang_2009_peak_cfs", "tr60_peak_cfs_check",
              "tr60_rule_check", "regression_peak_range_cfs", "peak_cfs",
              "time_to_peak_hr", "volume_acft", "source",
              "peak_pool_ft", "peak_pool_hr", "freeboard_at_peak_ft", "aux_spillway",
              "aux_spillway_peak_cfs"):
        if k in h and h[k] is not None:
            lines.append("- {}: {}".format(k.replace("_", " "), h[k]))
    if "flood" in r and r["flood"]:
        lines += ["", "## Flood inflow scenario", ""]
        for k, v in r["flood"].items():
            lines.append("- {}: {}".format(k.replace("_", " "), v))
    if "incremental" in r:
        i = r["incremental"]
        lines += ["", "## Incremental effect of the breach", "",
                  "Area where the breach adds at least: " + ", ".join(
                      "{} — {} ac".format(k, v) for k, v in i["acres_at_or_above"].items()),
                  "", i["note"]]
        if "receptors_incremental" in r:
            lines += ["", "Receptors with an incremental depth of at least: " + "; ".join(
                "{} — {}".format(k, v) for k, v in r["receptors_incremental"].items())]
    lines += ["", "Breach inflow point: {:.1f}, {:.1f} ({}).".format(
        r["inflow_point"]["xy"][0], r["inflow_point"]["xy"][1], r["inflow_point"]["how"]), "",
        "## Downstream extent (ND 5.1.1(f))", "",
        "Each run checks the deepest water on every domain edge. An edge deeper than {} ft "
        "moves out by {} mi and the model runs again{}.{}".format(
            r["settings"]["edge_tolerance_ft"], r["settings"]["expand_step_mi"],
            "; with receptor layers an edge is left alone when no structure, road or rail lies "
            "in the flood's path within {} mi".format(r["settings"]["impact_look_ahead_mi"])
            if r["settings"].get("receptors") else "",
            # Grok audit 3.1 (3.16.8): the shallow-outflow rule, named in the report
            " Once {}% of the breach volume has left the model, an edge the water leaves "
            "through moves out too, however shallow (Grok audit 3.1 rule).".format(
                r["settings"]["outflow_extend_pct"])
            if r["settings"].get("outflow_extend_pct") else ""), "",
        "| Pass | Domain run | Size (mi) | Cells | Hours | Edge depth N/S/E/W (ft) | Over "
        "| Minutes |",
        "|---|---|---|---|---|---|---|---|"]
    for i, it in enumerate(r["lisflood_runs"]):
        e = it["edge_max_depth_ft"]
        lines.append("| {} | {} | {} x {} | {:,} | {} | {}/{}/{}/{} | {} | {} |".format(
            pass_number(it, i), domain_run_text(r["lisflood_runs"], i),
            it["size_mi"][0], it["size_mi"][1], it["cells"], it["sim_time_hr"],
            e["N"], e["S"], e["E"], e["W"],
            edge_over_labels(it, it.get("edges_over_after_class_stop", it.get(
                "edges_over_after_receptors", it.get("edges_over_tolerance"))) or []),
            it["runtime_min"]))
    flagged = edge_flag_lines(r["lisflood_runs"], pass_number)
    if flagged:
        lines += [""] + ["- " + ln for ln in flagged]
    # v3.20.9: why each pass did or did not lengthen the clock (the area-based spread rule)
    runs_ = r["lisflood_runs"]

    def _spread_note(i, it):
        # v3.20.9 review: a pass whose spread result did not decide a clock extension says so
        if it.get("followed_by_dem_refill"):
            return " (wet cells on DEM no-data: the same domain run was re-run on the 3DEP-refilled DEM, not a clock decision)"
        if i + 1 < len(runs_) and runs_[i + 1].get("run") != it.get("run"):
            return " (an edge was over, so the domain grew; this only set whether the clock grew 1.5x with it)"
        return ""
    spr = [(pass_number(it, i), it["spread"], _spread_note(i, it)) for i, it in enumerate(runs_)
           if isinstance(it.get("spread"), dict)]
    if spr:
        lines += ["", "Clock rule (v3.20.9): the clock is lengthened while at least {:g}% of the "
                  "wet area (and {:g} ac), or {:g} ac at any share, is first wet in the last "
                  "{:.0f}% of the clock; a pass is compared with the last pass of the same domain "
                  "run (same DEM and solver settings) only as a consistency check that the wet "
                  "area grew ({:g}% or {:g} ac); at most {} clock extensions per domain run.".format(
                      100 * SPREAD_LATE_FRACTION, SPREAD_MIN_LATE_AC, SPREAD_LARGE_LATE_AC,
                      100 * (1 - SPREAD_LATE_WINDOW), 100 * SPREAD_GROWTH_FRACTION,
                      SPREAD_LARGE_LATE_AC, MAX_CLOCK_EXTENSIONS)]
        lines += ["- Pass {}: {} - {}{}.".format(
            n, "still spreading" if sp.get("still_spreading") else "not spreading",
            sp.get("reason", ""), note) for n, sp, note in spr]
    last = r["lisflood_runs"][-1]["stats"]
    lines += ["", "{} (last pass): max volume error {}% of the breach volume, {}.".format(
        r.get("flood_engine_short", "LISFLOOD-FP"), last.get("max_volume_error_pct"),
        peak_inflow_text(last)), ""]
    cs = r.get("class_stop_rule")
    if cs:
        lines += ["## Class-stop rule (v3.2.0)", "",
                  "An edge the flood leaves deeper than the tolerance is accepted when, along "
                  "the flow path near it, the breach flood's depth (or, with a no-breach "
                  "baseline, its rise over the baseline) stays below {} ft - ND Dam Hazard's "
                  "termination point (a station below the threshold confirmed by {} more; a "
                  "station every {} mi, deepest wet cell within {} ft) lies inside the domain "
                  "and every station from it to the edge is below - and no structure, road or "
                  "rail lies within the receptor swath beyond the edge. {}".format(
                      cs["threshold_ft"], cs["confirm"], cs["station_mi"], cs["search_ft"],
                      cs["note"]), ""]
        if not cs.get("decisions"):
            lines += ["No edge needed the rule (the flood stayed inside the domain or the "
                      "receptor rule decided).", ""]
        for run in cs.get("decisions") or []:
            for e, dec in sorted(run["edges"].items()):
                lines.append("- Run {}, {} edge: {}.".format(run["run"], e, dec["reason"]))
                tab = stoprule.station_table(dec)
                if tab and dec.get("accept"):
                    lines += [""] + tab + [""]
        lines.append("")
    if r.get("refine_near_dam") is not None:
        from . import refine as refmod
        lines += refmod.report_lines(r["refine_near_dam"])
    if r.get("dem_conditioning"):
        c = r["dem_conditioning"]
        lines += ["## DEM conditioning", "", "- " + c["buildings"]]
        for k, v in sorted(c.get("edits", {}).items()):
            lines.append("- {}: {:,} cells".format(k, v))
        for k, v in sorted(c.get("manning_edits", {}).items()):
            lines.append("- Manning's n {}: {:,} cells".format(k, v))
        lines += ["- " + c["note"], ""]
    # H9 (v3.22.0): land-cover Manning's n coverage, if n came from a raster
    mc = r.get("manning_coverage")
    if isinstance(mc, dict) and mc.get("total_cells"):
        lines += ["## Manning's n coverage", "",
                  "- {:,} of {:,} cells took the default n = {} because the land-cover "
                  "raster did not cover them.".format(
                      int(mc.get("default_cells", 0)), int(mc["total_cells"]),
                      mc.get("default_n", 0.05)), ""]
    if r.get("structures"):
        lines += ["## Structures", ""] + ["- " + x for x in r["structures"]] + [""]
    if r.get("bridge_snap"):
        from . import bridge_snap
        lines += bridge_snap.report_lines(r["bridge_snap"])
    if r.get("boann_culvert_links"):                  # 3.133.0
        bl = r["boann_culvert_links"]
        lines += ["## Culverts as Boann culvert links", "",
                  "Boann modelled these culverts as culvert links (HDS-5 inlet and "
                  "outlet control between the two ends) and left the embankment uncut there: "
                  "{}.".format(", ".join(bl.get("links") or []) or "none")]
        if bl.get("cut_instead"):
            lines += ["", "Cut into the DEM instead (no link could be placed): {}.".format(
                ", ".join(bl["cut_instead"]))]
        op = r.get("boann_breakline_openings") or {}
        if op.get("vertices"):
            lines += ["",
                      "The breakline crest was lowered to the notch invert through {} of those "
                      "cuts ({} crest point(s)), so the road or rail crest does not seal the "
                      "DEM notch. A crest left at the road would hold the water there: Boann "
                      "keeps a face above both cut cells, and on sub-grid FV raises every "
                      "sub-edge sill of that face back up to the crest.".format(
                          op.get("cuts"), op.get("vertices"))]
        if op.get("still_sealed"):
            lines += ["",
                      "{} breakline(s) still stand above a fallback cut after that lowering; "
                      "see Things to check.".format(op["still_sealed"])]
        lines += [""]
    if r.get("boann_breaklines"):                     # 3.153.0
        bk = r["boann_breaklines"]
        lines += ["## Breaklines (Boann)", "",
                  "{} line(s), {} crest points: each line's crest is the highest ground across a "
                  "{:g} m transect on {}; Boann holds the water at that crest on the cell edges "
                  "the line runs along where it stands above both cells.{} Boann's breakline "
                  "warnings, if any, are under Things to check.".format(
                      bk.get("lines"), bk.get("points"), bk.get("width_m", 8.0),
                      bk.get("crest_raster"), _breaklines_final_pass(r)),
                  ""]
    if r.get("culvert_matches"):
        lines += ["## Culvert matches", "",
                  "Road-crossing guesses sized from an inventory record within the match "
                  "distance. Burned = cut into the model DEM.", "",
                  "| Guess | Source | Match (m) | Span (ft) | Rise (ft) | Barrels | Shape | Burned "
                  "| Inverts up / down (ft) |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for m in r["culvert_matches"]:
            iu, idn = m.get("invert_up_m"), m.get("invert_dn_m")
            inv = "{:.1f} / {:.1f}".format(iu / FT, idn / FT) if (iu is not None and
                                                                   idn is not None) else ""
            lines.append("| {} | {} | {:.1f} | {:.1f} | {:.1f} | {} | {} | {} | {} |".format(
                str(m.get("name", "")).replace("|", "/"), m.get("source", ""),
                float(m.get("match_m") or 0.0), float(m.get("width_m") or 0.0) / FT,
                float(m.get("height_m") or 0.0) / FT, m.get("barrels", ""),
                m.get("shape", ""), "yes" if m.get("burned") else "no", inv))
        plan = [m for m in r["culvert_matches"] if m.get("plan_inverts_ft")]
        if plan:
            lines += ["", "Plan-datum inverts (NDDOT Center Line Pipes, LEFT / RIGHT_ELEV_E as "
                      "recorded): reported only, not used - the inverts above are from the "
                      "LiDAR.", ""]
            for m in plan:
                le, rt = (list(m["plan_inverts_ft"]) + [None, None])[:2]
                lines.append("- {}: left {} ft, right {} ft ({}). {}".format(
                    m.get("source", ""), "?" if le is None else "{:.1f}".format(le),
                    "?" if rt is None else "{:.1f}".format(rt),
                    "datum: " + str(m.get("invert_datum") or "plan"),
                    m.get("plan_datum_note") or ""))
        lines.append("")
    if r.get("culvert_guesses_cut"):
        lines += ["## Guessed culverts cut into the DEM (unverified)", "",
                  "Road-crossing guesses with no inventory record, cut into the model DEM at an "
                  "assumed size. GUESSED: location from the road x channel crossing, size not "
                  "surveyed. Set culvert_burn_guesses (CULVERT_BURN_GUESSES) off to leave them "
                  "out.", "",
                  "| Guess | Span (ft) | Rise (ft) | Barrels | Shape | Inverts up / down (ft) "
                  "| On dam |",
                  "|---|---|---|---|---|---|---|"]
        for m in r["culvert_guesses_cut"]:
            iu, idn = m.get("invert_up_m"), m.get("invert_dn_m")
            inv = "{:.1f} / {:.1f}".format(iu / FT, idn / FT) if (iu is not None and
                                                                   idn is not None) else ""
            lines.append("| {} | {:.1f} | {:.1f} | {} | {} | {} | {} |".format(
                str(m.get("name", "")).replace("|", "/"), float(m.get("width_m") or 0.0) / FT,
                float(m.get("height_m") or 0.0) / FT, m.get("barrels", ""), m.get("shape", ""),
                inv, "yes" if m.get("on_dam") else "no"))
        lines.append("")
    cxp = r.get("culvert_crossing_points")
    if cxp or r.get("culvert_crossings_not_culverts") or r.get("culvert_file"):
        lines += ["## Road crossings from SARP / USGS and the shared culvert file", ""]
        if cxp:
            lines.append("- {} SARP / USGS crossing point(s) within the search ({}): {} tag a "
                         "road-crossing guess, {} placed a crossing of their own on the flow "
                         "path. They give location and type (culvert / bridge / ford), never a "
                         "size.".format(cxp.get("points", 0), ", ".join(cxp.get("sources") or []),
                                        cxp.get("tagged", 0), cxp.get("added", 0)))
        for m in r.get("culvert_crossings_not_culverts") or []:
            lines.append("- Not cut as a culvert ({}): {} ({} m)".format(
                m.get("kind"), str(m.get("crossing_source") or "").replace("|", "/"),
                m.get("crossing_m")))
        cf = r.get("culvert_file")
        if cf:
            lines.append("- {} modelled culvert(s) written to {} (Boann's shared culvert file: "
                         "`boann prep deck` / `boann prep check` read it).".format(
                             cf.get("culverts"), cf.get("path")))
        lines.append("")
    if r.get("receptors"):
        lines += ["## Receptors", ""]
        for k, v in r["receptors"].items():
            if isinstance(v, dict):
                v = ", ".join("{} {}".format(a.replace("_", " "), b) for a, b in v.items())
            lines.append("- {}: {}".format(k.replace("_", " "), v))
        lines.append("")
    if "anuga_runs" in r:
        lines += ["## ANUGA", ""]
        for a in r["anuga_runs"]:
            st = a["stats"]
            vb = st.get("volume_balance") or {}
            lines.append("- mesh buffer {} m: {:,} triangles, {} min, deepest water at the mesh "
                         "edge {} ft{}".format(a["buffer_m"], st.get("triangles", 0),
                                               st.get("runtime_min"), st.get("max_edge_depth_ft"),
                                               "; water in the domain at the end / supplied {} "
                                               "({} edges)".format(vb["ratio"], st.get(
                                                   "boundary", "transmissive"))
                                               if vb.get("ratio") is not None else ""))
        c = r.get("comparison", {})
        lines += ["", "Comparison with LISFLOOD-FP (cells deeper than the arrival depth): "
                  "LISFLOOD-FP {} ac, ANUGA {} ac, both {} ac, fit index F = {}; mean depth "
                  "difference (ANUGA - LISFLOOD-FP) {} ft, 90th percentile |difference| {} ft."
                  .format(c.get("lisflood_acres"), c.get("anuga_acres"), c.get("both_acres"),
                          c.get("fit_index_F"), c.get("depth_diff_mean_ft"),
                          c.get("depth_diff_abs_p90_ft")), ""]
    lines += ["## Outputs", ""]
    for kind, p in r["outputs"]["final"].items():
        lines.append("- {}: {}".format(kind, p))
    for kind, p in r["outputs"].get("baseline", {}).items():
        lines.append("- baseline {}: {}".format(kind, p))
    for kind, p in r["outputs"].get("increment", {}).items():
        lines.append("- incremental {}: {}".format(kind, p))
    for kind, p in r["outputs"].get("vectors", {}).items():
        lines.append("- {}: {}".format(kind.replace("_", " "), p))
    if r["outputs"].get("eap_map"):
        lines.append("- EAP inundation map preview (the EAP map is ND Dam Hazard's map book on "
                     "aerial imagery): {}".format(r["outputs"]["eap_map"]))
    elif r.get("eap_map_note"):
        lines.append("- EAP map: {}".format(r["eap_map_note"]))
    if r.get("vertical_datum"):
        lines += [""] + vdrun.report_lines(r["vertical_datum"])
    if r.get("dam_record"):
        from . import damjson
        lines += [""] + damjson.report_lines(r["dam_record"])
    lines += ["", "Units: {}.".format(s["units"]),
              "These rasters are the input for the ND hazard classification; this tool does "
              "not classify the dam.", ""]
    return _display_units_md("\n".join(lines))


def _display_units_md(md):
    """Core 1.1.0: under the suite's SI display units the report text is converted (pipe tables
    column by column, quantities in the text) and says so; run_report.json, the rasters and the
    CSVs keep US units. Under US, or with an older Core, `md` comes back unchanged."""
    try:
        from ..damsuite import display_units as DU
    except Exception:                                             # noqa - Core older than 1.1.0
        return md
    if DU.system() != DU.SI:
        return md
    out = DU.convert_markdown(md)
    lines = out.split("\n")
    lines = [ln for ln in lines if not ln.startswith("Units: ")]
    lines.insert(min(2, len(lines)), DU.report_note() + "\n")
    return "\n".join(lines)


class HecRasStageError(Exception):
    """The HEC-RAS 2D stage of Models = LISFLOOD-FP then HEC-RAS 2D failed (the
    LISFLOOD-FP results stay in the dam folder)."""


def _manifest_mark_removed(manifest_path, removed_path, why):
    """Mark an output that a later stage deleted as missing in run_manifest.json (and re-seal
    it), so verify_manifest does not report the file as lost. Best effort: the manifest is an
    extra and never fails a run."""
    if not manifest_path or not os.path.isfile(manifest_path):
        return
    try:
        from . import provenance
        with open(manifest_path, encoding="utf-8") as f:
            m = json.load(f)
        hit = False
        for rec in (m.get("outputs") or {}).values():
            if (isinstance(rec, dict) and rec.get("path")
                    and os.path.normcase(os.path.abspath(rec["path"]))
                    == os.path.normcase(os.path.abspath(removed_path))):
                rec["missing"] = True
                rec["removed_by"] = why
                hit = True
        if hit:
            m["manifest_sha256"] = provenance.digest_of(m)
            provenance.write_manifest(manifest_path, m)
    except Exception:
        pass


def run_hecras_stage(folder, res, writer, st, dam_xy, log, engine=None, unattended=False, *,
                     cancel=None):
    """3.10.66: the HEC-RAS 2D stage after workflow.run_dam (Models = LISFLOOD-FP then
    HEC-RAS 2D), shared by 'Run breach model for one dam', the batch and the ndbreach CLI
    (both used to skip it): runs hecras_engine.run_stage, puts its final rasters in `res.final`, adds its warnings and
    re-makes the run report from the final engine (workflow.adopt_final_engine). Raises
    HecRasStageError with a message that says the LISFLOOD-FP results are kept.

    audit R6 (3.16.7) `unattended`: True from the batch tool, the CLI batch and so the chain
    (which runs ndbreach:batch): the HEC-RAS wall clock then defaults to
    hecras_engine.BATCH_TIMEOUT_S (12 h) per compute and per preprocess step when
    NDBREACH_HECRAS_TIMEOUT_S gives none, so one stuck dam cannot hold the queue for ever. A
    single interactive run keeps no limit unless the variable is set.

    audit M18 (3.17.7) `cancel` (keyword-only; `engine` stays the 7th positional): a callable
    (fb.cancel in QGIS, the Ctrl-C flag in the CLI) handed to hecras_engine.run_stage, which
    polls it during the Wine preprocess and RasUnsteady; a cancel stops the process group and
    raises lfmod.Cancelled (not a HecRasStageError) for the caller's existing cancel path.
    No default wall-clock limit is added (the 3.10.48 decision stands)."""
    if engine is None:
        from . import hecras_engine as engine
    t0, started = time.time(), datetime.datetime.now().isoformat(timespec="seconds")
    # the record of an earlier stage: kept in place, a stage that fails now still counts as done
    stage = os.path.join(folder, "_hecras", "hecras_stage.json")
    if os.path.isfile(stage):
        os.replace(stage, stage[:-len(".json")] + ".previous.json")
    try:
        hr = _run_hecras_stage(folder, res, writer, st, dam_xy, log, engine, unattended, cancel)
    except BaseException as e:
        _manifest_hecras(res, engine, t0, started, None, e)
        raise
    _manifest_hecras(res, engine, t0, started, hr, None)
    return hr


def _manifest_hecras(res, engine, t0, started, hr, error):
    """3.123.0: the HEC-RAS 2D stage in run_manifest.json: "stages"."hecras_2d" (start, end,
    wall time, status, the project, the plan HDF and Ras.exe with SHA-256) and the final rasters
    it replaced re-hashed in "outputs" (they kept their names, so the screening pass's hashes
    no longer match them). Never raises."""
    mp = getattr(res, "manifest", "") or ""
    if not mp or not os.path.isfile(mp):
        return
    from . import provenance
    if error is None:
        status = provenance.RUN_OK
    elif isinstance(error, (lfmod.Cancelled, KeyboardInterrupt)):
        status = provenance.RUN_CANCELLED
    else:
        status = provenance.RUN_FAILED
    stage = provenance.run_block(started, t0, status,
                                 None if error is None else "{}: {}".format(
                                     type(error).__name__, error))
    try:
        d = engine.detect() if hasattr(engine, "detect") else {}
        if d.get("ras_exe"):
            stage["ras_exe"] = dict(path=d["ras_exe"], **provenance.file_digest(d["ras_exe"]))
        if d.get("wine"):
            stage["wine"] = d["wine"]
    except Exception:                                            # noqa
        pass
    if hr:
        stage["project"] = hr.get("project")
        if hr.get("hdf"):
            stage["hdf"] = dict(path=hr["hdf"], **provenance.file_digest(hr["hdf"]))

    def change(m):
        m.setdefault("stages", {})["hecras_2d"] = stage
        if not hr:
            return
        outs = m.setdefault("outputs", {})
        by_path = {os.path.normcase(os.path.abspath(r["path"])): k for k, r in outs.items()
                   if isinstance(r, dict) and r.get("path")}
        for kind, p in (hr.get("final") or {}).items():
            if not p or not os.path.exists(p):
                continue
            label = by_path.get(os.path.normcase(os.path.abspath(p)), "HEC-RAS " + kind)
            outs[label] = dict(path=p, **provenance.file_digest(p))
            outs[label]["from"] = "HEC-RAS 2D stage"
    provenance.update_manifest(mp, change)


def _run_hecras_stage(folder, res, writer, st, dam_xy, log, engine, unattended, cancel):
    kw = {"cancel": cancel} if cancel is not None else {}
    # Boann may have written a peak depth x velocity raster into res.final. HEC-RAS does not
    # produce one, so the stage is handed the finals without it: run_stage keeps a
    # "LISFLOOD-FP <name>" copy of every raster it is given, and a kept Boann D x V copy
    # would be read by Hazard as the dam's D x V beside the HEC-RAS depths.
    stage_final = {k: v for k, v in res.final.items() if k != "dv"}
    try:
        if unattended:
            hr = engine.run_stage(folder, stage_final, writer, st, log, unattended=True, **kw)
        else:
            hr = engine.run_stage(folder, stage_final, writer, st, log, **kw)
    except engine.HecRasEngineError as e:
        raise HecRasStageError("HEC-RAS 2D stage failed (the LISFLOOD-FP results are in the "
                               "dam folder): {}".format(e))
    res.final.update(hr["final"])
    # HEC-RAS ran: its depths are the final ones, so the Boann D x V no longer matches them.
    # Drop it from the finals and delete the file (only after the stage succeeded, so a failed
    # stage leaves the screening results whole).
    dv_path = res.final.pop("dv", None)
    if dv_path:
        try:
            os.remove(dv_path)
        except OSError:
            pass
        if not os.path.exists(dv_path):
            note = ("The Boann peak depth x velocity raster was removed: the final depths are "
                    "from HEC-RAS, which does not make that raster.")
            if callable(log):
                log(note)
        else:
            # still on disk (e.g. locked by an open layer): Hazard would read it beside the
            # HEC-RAS depths, so this must reach the report, not only the log
            note = ("The Boann peak depth x velocity raster could not be removed ({}). It is "
                    "not from the HEC-RAS run: delete it before classifying hazard with these "
                    "depths.".format(dv_path))
            res.warnings.append(note)
            if callable(log):
                log(note)
        _manifest_mark_removed(getattr(res, "manifest", ""), dv_path, "HEC-RAS 2D stage")
    res.warnings.extend(hr["warnings"])
    # every reported figure from the final engine (the screening pass is kept)
    try:
        res.summary = adopt_final_engine(folder, "HEC-RAS 2D", st, dam_xy, log)
    except Exception as e:
        raise HecRasStageError(
            "HEC-RAS 2D ran, but the run report and flood polygons could not be made "
            "from its rasters ({}: {}); they still show the LISFLOOD-FP screening "
            "pass.".format(type(e).__name__, e))
    return hr


# the run report of a finished run (REPORT_REL in damjson); written only after every pass is
# done, so its presence tells a finished run from a cancelled one that left pass rasters
RUN_REPORT_REL = os.path.join(MODEL_FOLDER, "run_report.json")


def _tmp_name(path):
    """<path>.<pid>.<thread>.tmp, in the same folder: unique per writer (audit 2026-11-20). A fixed
    <path>.tmp let two drivers of one folder write the same temp file and rename each other's half
    documents into place."""
    import threading
    return "{}.{}.{}.tmp".format(path, os.getpid(), threading.get_ident())


def _write_json(path, obj):
    """Replace `path` only after the whole document is on disk.

    A plain open/write leaves a truncated file if the process is killed mid-dump.
    run_finished() does not treat a truncated run_report.json as a finished run, so
    a kill during the write must not replace a good report with a half file (and
    must not leave a half file that an older skip test counted as done)."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = _tmp_name(path)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, default=_json_default)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:                                   # L06: do not leave a half .tmp behind
            os.remove(tmp)
        except OSError:
            pass
        raise


def _write_text(path, text):
    """Replace `path` with `text` only after the whole document is on disk (as _write_json),
    so a kill or I/O error mid-write never leaves a truncated or zero-length file in place."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = _tmp_name(path)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def run_finished(folder):
    """True only when the dam folder holds a FINISHED run, not merely a pass.

    Every finished LISFLOOD-FP pass writes Depth/Velocity/Arrival (Max).tif under the final
    names so a cancel does not lose work, but only a run that reaches the end writes the run
    report. The queue's skip test and the window's results-ready test used to look at the depth
    raster alone, so a dam cancelled in its second pass was reported "already run" and skipped,
    with its first-pass rasters left as the result. Requiring the run report fixes that. A rerun
    that did not end well leaves the old report beside its own first-pass rasters: its manifest
    says so, or its claim is still there when the process was stopped from outside."""
    from . import provenance, runlock
    if not folder or os.path.exists(runlock.lock_path(folder)):
        return False
    try:
        with open(os.path.join(folder, MODEL_FOLDER, provenance.MANIFEST_NAME),
                  encoding="utf-8") as fh:
            if (json.load(fh).get("run") or {}).get("status") in (
                    provenance.RUN_FAILED, provenance.RUN_CANCELLED):
                return False
    except Exception:                      # no manifest, or not readable: the report decides
        pass
    for k in ("depth", "velocity", "arrival"):
        if not os.path.isfile(os.path.join(folder, FINAL_NAMES[k])):
            return False
    rep = os.path.join(folder, RUN_REPORT_REL)
    if not os.path.isfile(rep):
        return False
    try:                                   # a report without run_finished is an interrupted run
        with open(rep, encoding="utf-8") as fh:
            return bool(json.load(fh).get("run_finished"))
    except Exception:                      # truncated or damaged: not finished, re-run
        return False


def hecras_done(folder):
    """True when the dam folder holds a finished HEC-RAS 2D stage: _hecras/hecras_stage.json
    with its results HDF (a timed-out stage writes the file too, with status 'timeout' and no
    results - that is not finished)."""
    path = os.path.join(folder, "_hecras", "hecras_stage.json")
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return False
    return (isinstance(rec, dict) and rec.get("status") != "timeout"
            and bool(rec.get("results_hdf")))
