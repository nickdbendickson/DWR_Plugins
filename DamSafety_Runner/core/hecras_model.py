"""A complete HEC-RAS 2D dam-breach model from a finished breach run.

The model is laid out the way HEC's tutorial "Dam Breach - Simple 2D Geometry" and HEC's own
example project (BaldEagleCrkMulti2D, plan "SA to 2D Dam Break Run") lay it out:

* the reservoir is a STORAGE AREA with an elevation-volume curve (the plugin's own storage
  curve, `breach.Reservoir`: the same storage at the top of dam, the same surface area);
* the dam is an SA/2D AREA CONNECTION between the storage area and the 2D area: a weir
  along the dam line at the top of dam (or the ground where that is higher), with the breach
  in the plan (centre station, final bottom width and elevation, side slopes, formation time,
  failure mode, water-surface trigger);
* downstream is a 2D FLOW AREA whose perimeter is the run's flooded extent, widened by a side
  buffer, with an extra buffer at the downstream end of the inundation, and cut off straight
  along the dam line;
* a NORMAL DEPTH boundary where the valley leaves the 2D area, with the slope of the
  valley there;
* v3.12.0: the run's road culverts, bridges and notches that lie in the 2D area are SA/2D
  AREA CONNECTIONS INSIDE the 2D area (both sides the same 2D area, the way HEC-RAS models a
  road embankment with culverts in a 2D area): a weir along the road from the terrain, a
  culvert group for a culvert, a gap in the weir for a bridge or notch (see
  `structure_connection`). NOT opened in HEC-RAS; the README lists what to check;
* the plan starts the reservoir at the run's starting water surface and breaches at once
  (sunny day), or routes the run's inflow hydrograph and breaches at the run's trigger level
  (flood scenario).

Written (text files in the HEC-RAS 6.x format, CRLF line ends):

    <name>.prj         project (units, files)
    <name>.g01         geometry: storage area, 2D area perimeter and its computation points,
                       SA/2D connection (weir profile), normal-depth BC line; v3.12.0: a
                       connection inside the 2D area for each culvert, bridge and notch
    <name>.u01         unsteady flow: initial reservoir level, inflow, normal depth
    <name>.p01         plan: simulation window, time step, 2D equation set, breach
    <name>.rasmap      RAS Mapper file pointing at the projection
    GIS/Projection.prj the model's coordinate system (ESRI WKT)
    Terrain/<name> Terrain.tif   the DEM in the model's coordinate system and vertical units
    GIS/HECRAS Layout.gpkg       the same geometry as GIS layers, to check in QGIS
    README_HECRAS.md   what was built, the values and where they came from, and the steps
                       left to do in HEC-RAS

What only HEC-RAS can make (it is a proprietary, versioned binary format): the RAS terrain
(Terrain/<name>.hdf, made in RAS Mapper from the GeoTIFF), and the preprocessed geometry
(<name>.g01.hdf: the mesh faces and the hydraulic property tables, computed from the
computation points and the terrain). The README lists those steps.

Units follow the model's coordinate system: a CRS in feet (US survey or international) gives
an English-units model (ft, acre-ft, cfs), a CRS in metres an SI model (m, 1000 m3, m3/s).
By default the model uses the DEM's CRS when that is in feet, else North Dakota State Plane
(NAD83, international feet, North or South zone by latitude) for a dam in North Dakota, else
the run's metric CRS. Everything (dam point, flood extent, DEM) is transformed into it.

The pure-text writers at the top use the standard library and numpy only; `build_model`
needs GDAL/OGR (part of QGIS).
"""
import datetime
import json
import math
import os
import re

import numpy as np

from . import breach as brmod
from . import conditioning as cond             # v3.12.0: polygon and polyline helpers
from . import hecras
from . import structures as structmod          # v3.12.0: the run's culverts and bridges
from .units import ACFT, CFS, FT, US_FT, MILE

PROGRAM_VERSION = "6.10"
SA_NAME = "Reservoir"
AREA_NAME = "Downstream"
CONN_NAME = "Dam"
BC_NAME = "DS Normal Depth"
START_DATE = "01JAN2000"
MAX_WEIR_POINTS = 450          # HEC-RAS allows 500 station-elevation points on a weir
MAX_ARC_POINTS = 400
# 3.10.85: HEC-RAS stops when the normal-depth BC line touches the 2D perimeter ("BC Line
# intersects the perimeter ... it must be entirely outside"), so it is drawn this many cells
# outside the perimeter, along it (found running the export in HEC-RAS 6.6 itself)
BC_OFFSET_CELLS = 0.25
CR = "\r\n"

# v3.12.0: culverts, bridges and notches as connections inside the 2D area. The keyword lines
# are copied from HEC's own example geometries (HEC-RAS 6.6 example projects):
#   internal connection (both sides the 2D area, weir, routing type, outlet rating curve line):
#     2D Unsteady Flow Hydraulics/BaldEagleCrkMulti2D/BaldEagleDamBrk.g09 'Sayers Dam', and
#     BaldEagleDamBrk.g03 'Lower Levee' (weir equation for the overflow: 'Conn OverFlow
#     Method 2D=False', 'Conn Weir WD=10', 'Conn Weir Coef=2.6', 'Conn Weir Is Ogee= 0 ')
#   culvert group 'Connection Culv=', barrel stations, 'Conn Culv Bottom n=' (the routing type
#   there, 3, is NOT for a connection inside a 2D area - see ROUTING_WEIR_CULVERTS below):
#     Applications Guide/Example 17 - Unsteady Flow Application/Diamond.g01 'Pyramid to Eagle'
#     1D Unsteady Flow Hydraulics/Storage Area Hydraulic Connection/Beaver_LS_SAConn.g01
# The fields of 'Connection Culv=' were read against the geometry HDF HEC-RAS 6.3 wrote for
# Diamond and Beaver_LS_SAConn: shape, RISE, SPAN (blank for a circular pipe), length,
# Manning's n, entrance loss, exit loss, FHWA chart, FHWA scale, upstream invert, downstream
# invert, number of barrels, group name (12 characters), solution flag (0), upstream distance
# (blank on a connection); then one upstream / downstream station pair per barrel in
# 8-character fields. In those storage-area files a culvert counts only with 'Conn Routing
# Type= 3' (OrleansEx.g04 has a culvert with type 1 and HEC-RAS 6.3 left it out of the HDF);
# inside a 2D area type 3 stops HEC-RAS 6.6, see ROUTING_WEIR_CULVERTS below.
CULVERT_GROUP = "Culvert #1"
# 3.10.56 fix (Absaraka chain abs2801v2egrcv: "The SA 2D Connection at BNSF KO KO-01 cu has an
# error with the connection. Check that the "To:" is set correctly."): a connection inside a 2D
# area is 'Conn Routing Type= 1' (weir, gates, culverts) WITH or without culverts, as HEC's
# BaldEagleDamBrk internal levees and HEC-RAS-computed culverts on them are. Type 3 (copied from
# the storage-area examples above) made HEC-RAS 6.6 read every culvert connection as a family of
# rating curves ('Use RC Family' 1 in the geometry HDF) with no curves, and stop. The barrels
# keep HEC-RAS's default centerline (across the line at the barrel's station, the barrel length
# long, headwater end on the right of the line: barrel_ends(), which the cell checks use; it
# matched the centerlines HEC-RAS 6.6 wrote for that run to the hundredth of a foot).
ROUTING_WEIR_CULVERTS = 1
# Runner shape -> (HEC-RAS shape code, FHWA chart, FHWA scale, entrance loss coefficient):
# a concrete pipe with a square edge in a headwall (chart 1 scale 1, Ke 0.5) and a box with
# wingwalls flared 30 to 75 degrees (chart 8 scale 1, Ke 0.4), HEC-RAS's typical values
CULVERT_TYPES = {"pipe": (1, 1, 1, 0.5), "box": (2, 8, 1, 0.4)}
CULVERT_EXIT_LOSS = 1.0
STRUCT_WEIR_COEF = 2.6         # road overflow, US units (HEC-RAS's default weir coefficient)
STRUCT_RISE_FT = 10.0          # the connection line runs along the road until the ground is
STRUCT_MAX_HALF_FT = 1000.0    # this far above the road at the structure, or this far each side
STRUCT_EDGE_CELLS = 2.0        # 3.10.56: both ends of a connection line at least this many cells
#                                inside the 2D perimeter (KO-01 at Absaraka ended 114 ft = about
#                                one cell from it and HEC-RAS stopped: "check that the To: is set")
# 3.138.0: no computation point within this x a culvert's total opening (barrels x span, with
# the barrel gaps) of the culvert's barrels on its connection line, so the cells the culvert
# discharges into are about 2-3 x its opening (Absaraka 12-07, HEC-RAS 7.0.2: NBI 9122230, two
# 9.8 ft boxes into 20 ft road-band cells on a ditch side, sat at the iteration limit with a
# 1 ft water-surface error every step). NDBREACH_HECRAS_CULVERT_CLEAR (0 = off).
CULVERT_CLEAR_FRAC = 1.25
CULVERT_CLEAR_ENV = "NDBREACH_HECRAS_CULVERT_CLEAR"
STRUCT_ADVERSE_FT = 0.5        # a culvert whose outlet invert is this much above its inlet is noted
# 3.149.0 (Absaraka hec_3137_g14, HEC-RAS 7.0.2, 12-08: 1,919 lines at the 20-iteration limit in
# 2 simulated hours, all in the band cells beside four culvert connections; the water there
# went over and back under a 1,500-2,000 ft weir crest 0.1-1.4 ft above the cell beds on 57-72%
# of steps, and the step halved and doubled 512 times):
# * the flow over a culvert's road takes the 2D equations ('Conn OverFlow Method 2D=True', as
#   the dam connection of an overtopping breach), not the weir equation, so a weir crest near the water surface does
#   not switch on and off every step (NDBREACH_HECRAS_STRUCT_OVERFLOW_2D, 0 = weir equation);
# * the connection line ends where the road stands less than STRUCT_CLIP_FT above the ground on
#   both sides (no embankment there), instead of running up to STRUCT_MAX_HALF_FT each way over
#   flat ground (NDBREACH_HECRAS_STRUCT_CLIP_FT, 0 = off);
# * a culvert whose size was not surveyed (a guess) is left out when the road in the terrain at
#   the crossing is lower than the top of its barrel: the DEM already runs the water through
#   the road there, so the guessed barrel adds a second opening and nothing holds water back
#   against it (NDBREACH_HECRAS_DROP_GUESS_NO_FILL, 0 = keep);
# * a culvert invert taken from the terrain or a guess sits on its cell's bed (FIT_MARGIN_FT
#   above it) and the outlet is no higher than the inlet (all four had adverse barrels, one
#   climbing 3.9 ft in 105 ft); surveyed inverts are kept (NDBREACH_HECRAS_SEAT_INVERTS, 0 = off).
STRUCT_OVERFLOW_2D_ENV = "NDBREACH_HECRAS_STRUCT_OVERFLOW_2D"
# 3.201.0 (Raleigh DWR-2710, HEC-RAS 6.6): with the 2D equations on the dam connection, a piping
# breach reported up to 41,753 cfs through the pipe while no water left the reservoir or reached
# the toe for 20 minutes. When the pipe collapsed, the full pool went through an opening most of
# its final width: 80,891 cfs, against 54,300 cfs with the weir equation. So a piping breach takes
# the weir equation at the dam. An overtopping breach drains from the start on the 2D equations
# (70,400 cfs in the same test) and keeps them. 1 or 0 sets either method for every breach.
DAM_OVERFLOW_2D_ENV = "NDBREACH_HECRAS_DAM_OVERFLOW_2D"
STRUCT_CLIP_FT = 1.0
STRUCT_CLIP_ENV = "NDBREACH_HECRAS_STRUCT_CLIP_FT"
STRUCT_CLIP_SIDE_FT = 25.0     # the ground each side is read this far beyond the road's top
DROP_GUESS_NO_FILL_ENV = "NDBREACH_HECRAS_DROP_GUESS_NO_FILL"
SEAT_INVERTS_ENV = "NDBREACH_HECRAS_SEAT_INVERTS"
# 3.149.0 (HEC-RAS "Barrel GIS Data", 6.6 culvert editor; keywords read from a geometry HEC-RAS
# 6.6 saved, 12-08: 'Conn Culvert Barrel=<n>,<name>,<points>' + the X Y points after the barrel
# station line; 'Conn Culv Depth Blocked=' after 'Conn Culv Bottom n=' / 'Conn Culv Bottom
# Depth='; HEC-RAS stored Default Centerline 0 and the depth in the geometry HDF): each barrel
# gets its own line, its ends at the lowest ground within BARREL_REACH_CELLS cells beyond the
# barrel's own half length on each side (the channel, not the road shoulder), so it drains the
# cell that holds the water (Absaraka NBI 9116181: the default barrel ended 1.25 ft above its
# cell bed and went wet and dry every step). NDBREACH_HECRAS_BARREL_GIS=0 leaves HEC-RAS's
# default barrels. Depth Blocked (sediment) is an option only: NDBREACH_HECRAS_CULVERT_DEPTH_
# BLOCKED in ft (0 = none, the default), at most BLOCKED_MAX_FRAC of the rise.
BARREL_GIS_ENV = "NDBREACH_HECRAS_BARREL_GIS"
BARREL_REACH_CELLS = 1.0
DEPTH_BLOCKED_ENV = "NDBREACH_HECRAS_CULVERT_DEPTH_BLOCKED"
BLOCKED_MAX_FRAC = 0.9
# 3.155.0: each barrel GIS end in a full-size cell (HEC-RAS 2D guidance: connect culvert ends to
# full cells with normal volumes, not small edge cells; Absaraka hec_3137_g14's step cycling sat in
# the 50 ft band cells beside culvert connections). A cell is full at BARREL_FULL_FRAC of the
# nominal cell area; an end in a smaller cell moves outward along its barrel to the lowest ground
# within one cell past the first full cell, no farther than BARREL_ANCHOR_MAX_CELLS cells.
BARREL_ANCHOR_ENV = "NDBREACH_HECRAS_BARREL_ANCHOR"
BARREL_FULL_FRAC = 0.5
BARREL_ANCHOR_MAX_CELLS = 3.0


def barrel_anchor(environ=None):
    """3.155.0: True (default) = barrel GIS ends sit in full-size cells."""
    return _env_flag(BARREL_ANCHOR_ENV, True, environ)


def barrel_gis(environ=None):
    """3.149.0: True (default) = each culvert barrel gets its own GIS line."""
    return _env_flag(BARREL_GIS_ENV, True, environ)


def depth_blocked_ft(environ=None):
    """3.149.0: NDBREACH_HECRAS_CULVERT_DEPTH_BLOCKED in ft (default 0 = none)."""
    env = os.environ if environ is None else environ
    v = str(env.get(DEPTH_BLOCKED_ENV, "")).strip()
    if v == "":
        return 0.0
    try:
        f = float(v)
    except ValueError:
        raise HecRasModelError("{} must be a number of feet (got {!r})".format(
            DEPTH_BLOCKED_ENV, v))
    if not 0.0 <= f <= 50.0:
        raise HecRasModelError("{} must be 0 to 50 ft (got {!r})".format(DEPTH_BLOCKED_ENV, v))
    return f


def _env_flag(name, default=True, environ=None):
    env = os.environ if environ is None else environ
    v = str(env.get(name, "")).strip().lower()
    if v == "":
        return default
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    raise HecRasModelError("{} must be 1 or 0 (got {!r})".format(name, v))


def struct_overflow_2d(environ=None):
    """3.149.0: True (default) = the flow over a structure connection takes the 2D equations."""
    return _env_flag(STRUCT_OVERFLOW_2D_ENV, True, environ)


def dam_overflow_2d(breach, environ=None):
    """3.201.0: whether the dam connection takes the 2D equations. By default not for a piping
    breach, whose pipe flow HEC-RAS 6.6 then reports but does not move (DAM_OVERFLOW_2D_ENV)."""
    return _env_flag(DAM_OVERFLOW_2D_ENV, not (breach or {}).get("piping"), environ)


def drop_guess_no_fill(environ=None):
    """3.149.0: True (default) = leave out a guessed culvert with no road over its barrel."""
    return _env_flag(DROP_GUESS_NO_FILL_ENV, True, environ)


def seat_inverts(environ=None):
    """3.149.0: True (default) = terrain / guessed culvert inverts sit on their cells' beds."""
    return _env_flag(SEAT_INVERTS_ENV, True, environ)


def struct_clip_ft(environ=None):
    """3.149.0: STRUCT_CLIP_FT, or NDBREACH_HECRAS_STRUCT_CLIP_FT (0 = off)."""
    env = os.environ if environ is None else environ
    v = str(env.get(STRUCT_CLIP_ENV, "")).strip()
    if v == "":
        return STRUCT_CLIP_FT
    try:
        f = float(v)
    except ValueError:
        raise HecRasModelError("{} must be a number (got {!r})".format(STRUCT_CLIP_ENV, v))
    if not 0.0 <= f <= 20.0:
        raise HecRasModelError("{} must be 0 to 20 (got {!r})".format(STRUCT_CLIP_ENV, v))
    return f


def is_guess(s):
    """3.149.0: a structure whose size was not surveyed (a culvert guess, an OSM crossing)."""
    return (str(getattr(s, "source", "") or "") == "guess"
            or getattr(s, "surveyed", True) is False)

# computation intervals HEC-RAS offers (seconds), and their labels
COMP_INTERVALS = ((0.1, "0.1SEC"), (0.2, "0.2SEC"), (0.25, "0.25SEC"), (0.3, "0.3SEC"),
                  (0.4, "0.4SEC"), (0.5, "0.5SEC"), (1, "1SEC"), (2, "2SEC"), (3, "3SEC"),
                  (4, "4SEC"), (5, "5SEC"), (6, "6SEC"), (10, "10SEC"), (12, "12SEC"),
                  (15, "15SEC"), (20, "20SEC"), (30, "30SEC"), (60, "1MIN"), (120, "2MIN"),
                  (180, "3MIN"), (240, "4MIN"), (300, "5MIN"), (600, "10MIN"))
NICE_CELLS = (5, 6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 60, 75, 100, 125, 150, 200, 250, 300,
              400, 500)

# Adaptive (Courant) time step of the plan, HEC-RAS 6.x 'Computation Time Step' lines. The
# keywords, their order and the 'Use Courant=' layout are copied from HEC's own 6.x example
# BaldEagleCrkMulti2D/BaldEagleDamBrk.p06 (Example_Projects_6_6; Max Courant=1, Min
# Courant=0.45, Count To Double=4, Max Doubling=1, Max Halving=0). The Computation Interval is
# the base step; HEC-RAS halves it (at most max_halving times) when the Courant number
# passes max, and doubles it (at most max_doubling times) after count_to_double steps below
# min. max None = the equation's Courant target (1 SWE, 2 DWE); min None = 0.45 x max
# (0.45 SWE, 0.9 DWE). HEC-RAS 6.6 refuses min >= 0.5 x max ('The advanced time step control
# requires that the Minimum Courant is < 0.5 Maximum Courant'; Absaraka, max 1 / min 0.5),
# so courant_lines() raises for it.
COURANT_MIN_RATIO = 0.45
COURANT_DEFAULTS = {"adaptive": True, "max": None, "min": None, "count_to_double": 4,
                    "max_doubling": 3, "max_halving": 3, "residence": 0}

EQ_SWE, EQ_DWE = "swe", "dwe"
EQUATIONS = {EQ_SWE: (1, "Shallow water equations (SWE-ELM)"),
             EQ_DWE: (0, "Diffusion wave")}


# v3.10.22: solver tolerances written in the plan. "default" is what 3.10.20 wrote; "tight"
# halves the water-surface and volume tolerances and allows more iterations (option
# tolerances), to bring the volume accounting error down (Absaraka 3.10.17 package: 1.05 %)
TOLERANCES = {"default": {"ztol": 0.02, "zsatol": 0.02, "d2_ztol": 0.01, "d2_voltol": 0.01,
                          "d2_maxiter": 20},
              "tight": {"ztol": 0.01, "zsatol": 0.01, "d2_ztol": 0.005, "d2_voltol": 0.005,
                        "d2_maxiter": 30}}
# v3.10.22: sunny day: the breach starts at a set time after a short quiet warm-up (the pool at
# its starting level), not by a trigger level a hundredth below the starting pool.
# 3.116.0 (PierreD 2026-12-01: "The breach needs to occur at 0, after the warmup"): the breach
# starts at model time 0:00; the 2D warm-up (hecras_solver ic_time_hr, 'UNET D2 TotalICTime')
# runs before t = 0, so HEC-RAS's times and the plugin's line up. breach_warmup_hr still sets
# a later start.
BREACH_WARMUP_HR = 0.0
BREACH_START_MODES = ("time", "wse")
# 3.116.0 (PierreD 2026-12-01, Soukup run3 on HEC-RAS 6.6): the reservoir inside the 2D area
# ('2d': its terrain, carved to the storage curve where the DEM holds less, an IC point at the
# starting pool, the dam a 2D-to-2D connection on the crest) or the old storage area
# ('storage_area', SA/2D connection). '2d' is used for the sunny-day breach model; a flood run
# (inflow into the reservoir) and the engine's hydrograph plan (dry reservoir) keep the
# storage area. Run2 (storage area, 0.5 h warm-up) let 474 ac-ft past the dam before t = 0;
# run3 (reservoir in 2D) had none.
RESERVOIR_MODES = ("2d", "storage_area")
IC_POINT_NAME = "Reservoir pool"
RES2D_SHORE_CELLS = 2.0          # the 2D area reaches this many cells past the pool's shoreline
RES2D_IC_DAM_CELLS = 3.0         # the IC point at least this many cells from the dam line
RES2D_VOLUME_WARN = 0.25         # a pool on the terrain this far off the storage curve: WARNING
# 3.120.0: the dam connection with the reservoir in the 2D area runs on past the dam's ends to
# ground this far above the level (top of dam, else the starting pool) that HEC-RAS's initial
# fill reaches, so the pool cannot fill round it into the valley (Soukup run4, 2026-12-01)
SEAL_MARGIN_FT = 0.5
SEAL_MAX_STOPS = 4               # high ground past at most this many dips at each end
SEAL_HOLD_CELLS = 2.0            # the high ground at least this many 2D cells long
SEAL_CAP_FT = 3000.0             # at most max(this, 3 x the dam line) past each end
HEC_BREACH_MODES = ("match_plugin", "failure_mode")
SPILLWAY_WEIR_COEF = 2.6        # US units; the dam connection's own weir coefficient
SPILLWAY_INTERVAL_MIN = 5       # the reservoir's warm-up inflow series


class HecRasModelError(ValueError):
    pass


# Units
class Units:
    """Project units of the HEC-RAS model, from the linear unit of its CRS."""

    def __init__(self, si):
        self.si = bool(si)
        self.L = 1.0 if self.si else FT            # metres per project length unit

    @property
    def label(self):
        return "SI Units" if self.si else "English Units"

    @property
    def len_name(self):
        return "m" if self.si else "ft"

    @property
    def vol_name(self):
        return "1000 m3" if self.si else "acre-ft"

    @property
    def q_name(self):
        return "m3/s" if self.si else "cfs"

    def length(self, m):
        return float(m) / self.L

    def from_ft(self, ft):
        return None if ft is None else float(ft) * FT / self.L

    def volume(self, m3):
        return float(m3) / (1000.0 if self.si else ACFT)

    def flow(self, cms):
        return float(cms) if self.si else float(cms) / CFS

    def weir_coef(self, c_us):
        """A US-units weir coefficient (ft^0.5/s) in the project units."""
        return float(c_us) * math.sqrt(FT) if self.si else float(c_us)


# Text formatting
def f8(v):
    """A number in an 8-character field (hecras.field8: decimals dropped to fit; a value that
    cannot fit raises HecRasModelError). None or NaN is a blank field."""
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return " " * 8
    try:
        return hecras.field8(v, 8)
    except hecras.FixedWidthError as e:
        raise HecRasModelError(str(e))


def f16(v):
    """A coordinate in a 16-character field, with as many decimals as fit in 15 so that
    neighbouring numbers never run together."""
    v = float(v)
    for d in (8, 7, 6, 5, 4, 3, 2, 1, 0):
        s = "{:.{}f}".format(v, d)
        if len(s) <= 15:
            return s.rjust(16)
    raise HecRasModelError("coordinate {} is too large for HEC-RAS".format(v))


def num(v, nd=3):
    """Short number text for 'key=value' lines."""
    if v is None:
        return ""
    s = "{:.{}f}".format(float(v), nd).rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def name16(s):
    s = str(s)
    if len(s) > 16 or not s.strip() or any(c in s for c in ",=\r\n"):
        raise HecRasModelError("HEC-RAS names are 1 to 16 characters without , or =: "
                               "{!r}".format(s))
    return s.ljust(16)


def name32(s):
    s = str(s)
    if len(s) > 32 or any(c in s for c in ",=\r\n"):
        raise HecRasModelError("bad boundary-line name {!r}".format(s))
    return s.ljust(32)


def lines8(values, per_line=10):
    vals = list(values)
    return ["".join(f8(x) for x in vals[i:i + per_line]) for i in range(0, len(vals), per_line)]


def lines_xy(points, per_line=2):
    """Coordinate pairs, `per_line` points to a line, 16-character fields."""
    pts = [(float(x), float(y)) for x, y in points]
    out = []
    for i in range(0, len(pts), per_line):
        out.append("".join(f16(x) + f16(y) for x, y in pts[i:i + per_line]))
    return out


def comp_interval(dt_s):
    """The largest HEC-RAS computation interval not above dt_s: (seconds, label)."""
    best = COMP_INTERVALS[0]
    for s, lab in COMP_INTERVALS:
        if s <= dt_s + 1e-9:
            best = (s, lab)
    return best


def nice_cell(c):
    for v in NICE_CELLS:
        if v >= c - 1e-9:
            return float(v)
    return float(NICE_CELLS[-1])


def ras_date(hours, start=START_DATE):
    """('01JAN2000', '0000') for a time `hours` after the start date at 00:00."""
    t0 = datetime.datetime.strptime(start, "%d%b%Y")
    t = t0 + datetime.timedelta(hours=float(hours))
    return t.strftime("%d%b%Y").upper(), t.strftime("%H%M")


def safe_name(s, n=24):
    s = re.sub(r"[^A-Za-z0-9_]+", "_", str(s)).strip("_") or "Dam"
    return s[:n]


# Model description (filled by build_model, or by hand in the tests)
class Model:
    """Everything the writers need, in project units and the model CRS."""

    def __init__(self):
        self.name = "Dam"
        self.title = "Dam breach"
        self.units = Units(False)
        self.perimeter = []          # 2D area perimeter, not closed, counter-clockwise
        self.points = np.zeros((0, 2))   # 2D computation points
        self.cell = 100.0
        self.nominal_cell = None     # Point Generation Data; None = cell
        self.manning_n = 0.05
        self.reservoir = []          # storage-area outline (display only)
        self.elev_volume = []        # [(elevation, volume)]
        # 3.116.0: 'storage_area' (the reservoir is a storage area, SA/2D dam connection) or
        # '2d' (the reservoir inside the 2D area, a 2D-to-2D dam connection and IC points
        # [(name, x, y)] at initial_wse in place of the storage area's initial elevation)
        self.reservoir_mode = "storage_area"
        self.ic_points = []
        self.conn_line = []          # connection line, left to right looking downstream
        self.weir = []               # [(station, elevation)] along conn_line
        self.weir_width = 20.0
        self.weir_coef = 2.6
        self.bc_line = []            # normal-depth BC line along the perimeter
        self.bc_slope = 0.001
        # 3.10.85: more normal-depth lines where the run's flood reaches the perimeter
        # [{'name', 'line', 'slope'}] (hecras_solver, outflow)
        self.outflow_lines = []
        self.d1d2_maxiter = 0        # 3.10.85: 'UNET D1D2 MaxIter' (hecras_solver)
        # 3.159.0: None = Advanced Convergence off; else {'ws_max_tol', 'ws_rms_tol',
        # 'stall_tol'} (hecras_solver adv_*; adv_conv_lines())
        self.adv_conv = None
        # 3.10.85 (hecras_solver): 'UNET D2 Cores' (0 = all), the 2D initial-condition
        # ramp-up ('UNET D2 TotalICTime' hours, 0 = off; 'RampUpFraction') and the breach
        # progression curve ('linear' | 'sine')
        self.d2_cores = 0
        self.ic_time_hr = 0.0
        self.ic_ramp_frac = 0.1
        self.breach_progression = "linear"
        self.initial_wse = None
        self.inflow = None           # (interval label, [values]) or None for base flow
        self.base_flow = 0.0
        self.sim_hours = 24.0
        self.comp_interval = "5SEC"
        # adaptive time step (see courant_lines()); None = fixed Computation Interval
        self.courant = dict(COURANT_DEFAULTS)
        self.output_interval = "5MIN"       # 3.137.0: was 1MIN (5x fewer hydrograph writes)
        self.mapping_interval = "5MIN"
        self.detail_interval = "1HOUR"
        self.equation = EQ_SWE
        self.breach = {}             # see breach_block()
        self.projection_name = "Projection.prj"
        self.terrain_name = ""
        self.description = []
        self.structures = []         # v3.12.0: structure_connection() dicts
        self.tolerances = dict(TOLERANCES["default"])   # v3.10.22: solver tolerances (plan)
        self.breaklines = []         # v3.10.22: [{'name', 'line', 'near', 'far'}] in the 2D area
        self.conn_cellsize = None    # v3.10.22: (near, far) along the dam connection

    def bounds(self):
        pts = list(self.perimeter) + list(self.reservoir)
        a = np.asarray(pts, dtype=float)
        return float(a[:, 0].min()), float(a[:, 1].min()), float(a[:, 0].max()), \
            float(a[:, 1].max())


# Writers
def _centroid(pts):
    a = np.asarray(pts, dtype=float)
    return float(a[:, 0].mean()), float(a[:, 1].mean())


def project_text(m):
    L = ["Proj Title=" + m.title, "Current Plan=p01", "Default Exp/Contr=0.3,0.1", m.units.label,
         "Geom File=g01", "Unsteady File=u01", "Plan File=p01", "Y Axis Title=Elevation",
         "X Axis Title(PF)=Main Channel Distance", "X Axis Title(XS)=Station",
         "BEGIN DESCRIPTION:"] + list(m.description) + [
        "END DESCRIPTION:", "DSS Start Date=", "DSS Start Time=", "DSS End Date=",
        "DSS End Time=", "DSS File=dss", "DSS Export Filename=", "DSS Export Rating Curves= 0 ",
        "DSS Export Rating Curve Sorted= 0 ", "DSS Export Volume Flow Curves= 0 ",
        "DXF Filename=", "DXF OffsetX= 0 ", "DXF OffsetY= 0 ", "DXF ScaleX= 1 ",
        "DXF ScaleY= 10 ", "GIS Export Profiles= 0 "]
    return CR.join(L) + CR


def geometry_text(m, now=None):
    now = now or datetime.datetime.now()
    xmin, ymin, xmax, ymax = m.bounds()
    pad = 0.05 * max(xmax - xmin, ymax - ymin)
    L = ["Geom Title=" + m.title, "Program Version=" + PROGRAM_VERSION,
         "Viewing Rectangle= {} , {} , {} , {} ".format(num(xmin - pad, 2), num(xmax + pad, 2),
                                                       num(ymax + pad, 2), num(ymin - pad, 2)),
         ""]
    # --- 2D flow area ------------------------------------------------------------------
    cx, cy = _centroid(m.perimeter)
    L.append("Storage Area={},{},{}".format(name16(AREA_NAME), num(cx, 4), num(cy, 4)))
    L.append("Storage Area Surface Line= {} ".format(len(m.perimeter)))
    L += [s.ljust(48) for s in lines_xy(m.perimeter, 1)]
    L += ["Storage Area Type= 0 ", "Storage Area Area=", "Storage Area Min Elev=",
          "Storage Area Is2D=-1",
          "Storage Area Point Generation Data=,,{0},{0}".format(
              num(m.nominal_cell if getattr(m, "nominal_cell", None) else m.cell)),
          "Storage Area 2D Points= {} ".format(len(m.points))]
    L += lines_xy(m.points, 2)
    L += ["Storage Area 2D PointsPerimeterTime=" + now.strftime("%d%b%Y %H:%M:%S"),
          "Storage Area Mannings={}".format(num(m.manning_n, 4)),
          "2D Cell Volume Filter Tolerance=0.01", "2D Cell Minimum Area Fraction=0.01",
          "2D Face Profile Filter Tolerance=0.01",
          "2D Face Area Elevation Profile Filter Tolerance=0.01",
          "2D Face Area Elevation Conveyance Ratio=0.02", "2D Face Area Laminar Depth=0.2", ""]
    res2d = getattr(m, "reservoir_mode", "storage_area") == "2d"
    # --- reservoir storage area (3.116.0: none when the reservoir is in the 2D area) -------
    if not res2d:
        cx, cy = _centroid(m.reservoir)
        L.append("Storage Area={},{},{}".format(name16(SA_NAME), num(cx, 4), num(cy, 4)))
        L.append("Storage Area Surface Line= {} ".format(len(m.reservoir)))
        L += [s.ljust(48) for s in lines_xy(m.reservoir, 1)]
        L += ["Storage Area Type= 1 ", "Storage Area Area=", "Storage Area Min Elev=",
              "Storage Area Vol Elev= {} ".format(len(m.elev_volume))]
        flat = []
        for e, v in m.elev_volume:
            flat += [e, v]
        L += lines8(flat)
        L += ["Storage Area Is2D=0", ""]
    # --- v3.10.22: 2D breaklines (BaldEagleDamBrk.g03 / Muncie.g04 layout); the computation
    # points already follow them (hecras_breaklines.enforce) ------------------------------
    for b in m.breaklines:
        L += ["BreakLine Name=" + str(b["name"]),
              "BreakLine CellSize Min={}".format(num(b["near"], 2)),
              "BreakLine CellSize Max={}".format(num(b["far"], 2)),
              "BreakLine Near Repeats={}".format(int(b.get("repeats", 0))),
              "BreakLine Protection Radius=-1",
              "BreakLine Polyline= {} ".format(len(b["line"]))]
        L += lines_xy(b["line"], 2)
    # --- the dam: SA/2D connection, or (3.116.0, reservoir in 2D) a 2D-to-2D connection
    # inside the 2D area (Soukup run3 on HEC-RAS 6.6: Up SA = Dn SA = the 2D area) ---------
    cx, cy = _centroid(m.conn_line)
    L.append("Connection={},{},{}".format(name16(CONN_NAME), num(cx, 4), num(cy, 4)))
    L.append("Connection Desc=Dam crest from the ND Dam Breach Runner" +
             (", inside the 2D area" if res2d else ""))
    L.append("Connection Line={}".format(len(m.conn_line)))
    L += lines_xy(m.conn_line, 2)
    L.append("Connection Last Edited Time=" + now.strftime("%b/%d/%Y %H:%M:%S"))
    if m.conn_cellsize:
        L += ["Conn CellSize Min={}".format(num(m.conn_cellsize[0], 2)),
              "Conn CellSize Max={}".format(num(m.conn_cellsize[1], 2))]
    L += ["Conn Near Repeats=1",
          "Connection Up SA=" + name16(AREA_NAME if res2d else SA_NAME),
          "Connection Dn SA=" + name16(AREA_NAME),
          "Conn Routing Type= 1 ", "Conn Use RC Family=False",
          "Conn OverFlow Method 2D={}".format("True" if dam_overflow_2d(m.breach) else "False"),
          "Conn Weir WD={}".format(num(m.weir_width, 2)),
          "Conn Weir Coef={}".format(num(m.weir_coef, 3)),
          "Conn Simple Spill Pos Coef=0.05", "Conn Simple Spill Neg Coef=0.05",
          "Conn Weir SE= {} ".format(len(m.weir))]
    flat = []
    for s, e in m.weir:
        flat += [s, e]
    L += lines8(flat)
    L += ["Conn Outlet Rating Curve= 0 ,False,,"]
    # --- v3.12.0: culverts, bridges and notches inside the 2D area ----------------------
    for c in m.structures:
        L += structure_block(c, now)
    # --- normal-depth boundary lines (3.10.85: the main one, then the outflow edges) -------
    for name, bc in [(BC_NAME, m.bc_line)] + [(o_["name"], o_["line"]) for o_ in
                                               (getattr(m, "outflow_lines", None) or [])]:
        if len(bc) < 2:                     # 3.162.0: outflow 'none' (a closed perimeter)
            continue
        mid = bc[len(bc) // 2]
        L += ["BC Line Name=" + name32(name), "BC Line Storage Area=" + name16(AREA_NAME),
              "BC Line Start Position= {} , {} ".format(num(bc[0][0], 4), num(bc[0][1], 4)),
              "BC Line Middle Position= {} , {} ".format(num(mid[0], 4), num(mid[1], 4)),
              "BC Line End Position= {} , {} ".format(num(bc[-1][0], 4), num(bc[-1][1], 4)),
              "BC Line Arc= {} ".format(len(bc))]
        L += lines_xy(bc, 2)
        L += ["BC Line Text Position= {} , {} ".format(num(mid[0], 4), num(mid[1], 4))]
    # --- 3.116.0: initial-condition points (the reservoir pool in the 2D area); their
    # levels are 'IC Point Elev=' in the .u01 (Soukup run3, HEC-RAS 6.6) ------------------
    icp = getattr(m, "ic_points", None) or []
    for name, x, y in icp:
        L += ["IC Point Name=" + ic_point_name(name),
              "IC Point Position={},{}".format(num(x, 4), num(y, 4))]
    if icp:
        L.append("")
    L += ["LCMann Time=Dec/30/1899 00:00:00", "LCMann Region Time=Dec/30/1899 00:00:00",
          "LCMann Table=0", "Chan Stop Cuts=-1 ", "", "", "",
          "Use User Specified Reach Order=0", "GIS Ratio Cuts To Invert=-1",
          "GIS Limit At Bridges=0", "Composite Channel Slope=5"]
    return CR.join(L) + CR


def barrel_ends(c):
    """3.10.56: the (headwater end, tailwater end) of each culvert barrel of connection `c`, as
    HEC-RAS lays a barrel with no centerline of its own: at the barrel's station on the
    connection line, across it, the barrel length long. The line is drawn left to right looking
    downstream, so the headwater side is on its right."""
    cv = c.get("culvert") or {}
    if cv.get("gis"):                    # 3.149.0: the barrels' own lines
        return [(tuple(u), tuple(d)) for u, d in cv["gis"]]
    A = np.asarray(c["line"][0], float)
    B = np.asarray(c["line"][-1], float)
    L = float(np.hypot(*(B - A))) or 1.0
    t = (B - A) / L
    down = np.array([-t[1], t[0]])                 # left of the line = downstream
    h = 0.5 * float(cv.get("length") or 0.0)
    out = []
    for sb in cv.get("stations", []):
        P = A + t * float(sb)
        out.append((tuple(P - down * h), tuple(P + down * h)))
    return out


def structure_block(c, now):
    """v3.12.0: the geometry lines of one structure inside the 2D area (a dict from
    `structure_connection`): an SA/2D area connection from the 2D area to itself, laid out as
    HEC's internal structure 'Sayers Dam' (BaldEagleDamBrk.g09) - connection line, weir
    station-elevation, outlet rating curve line - with, for a culvert, the culvert group as
    HEC's Diamond.g01 and Beaver_LS_SAConn.g01 write it (see CULVERT_GROUP above for the
    fields). NOT opened in HEC-RAS: the README lists what to check there."""
    cx, cy = _centroid(c["line"])
    culv = c.get("culvert")
    L = ["Connection={},{},{}".format(name16(c["name"]), num(cx, 4), num(cy, 4)),
         "Connection Desc=" + c["desc"],
         "Connection Line={}".format(len(c["line"]))]
    L += lines_xy(c["line"], 2)
    L += ["Connection Last Edited Time=" + now.strftime("%b/%d/%Y %H:%M:%S"),
          "Conn Near Repeats=1",
          "Connection Up SA=" + name16(AREA_NAME), "Connection Dn SA=" + name16(AREA_NAME),
          # 1 = weir, gates and culverts, inside a 2D area (BaldEagleDamBrk.g03 'Lower Levee');
          # NOT 3 (a family of rating curves there: HEC-RAS stops, "check the To:")
          "Conn Routing Type= {} ".format(ROUTING_WEIR_CULVERTS),
          # 3.149.0: the 2D equations over the road by default (STRUCT_OVERFLOW_2D_ENV)
          "Conn Use RC Family=False",
          "Conn OverFlow Method 2D={}".format("True" if c.get("overflow_2d") else "False"),
          "Conn Weir WD={}".format(num(c["weir_width"], 2)),
          "Conn Weir Coef={}".format(num(c["weir_coef"], 3)),
          "Conn Weir Is Ogee= 0 ",
          "Conn Simple Spill Pos Coef=0.05", "Conn Simple Spill Neg Coef=0.05",
          "Conn Weir SE= {} ".format(len(c["weir"]))]
    flat = []
    for s, e in c["weir"]:
        flat += [s, e]
    L += lines8(flat)
    if culv:
        pipe = culv["shape"] == CULVERT_TYPES["pipe"][0]
        L.append("Connection Culv={},{},{},{},{},{},{},{},{},{},{}, {} ,{}, 0 ,".format(
            culv["shape"], num(culv["rise"], 3), "" if pipe else num(culv["span"], 3),
            num(culv["length"], 2), num(culv["n"], 4), num(culv["entrance"], 3),
            num(culv["exit"], 3), culv["chart"], culv["scale"], num(culv["inv_up"], 2),
            num(culv["inv_dn"], 2), int(culv["barrels"]), CULVERT_GROUP.ljust(12)))
        st = []
        for s in culv["stations"]:
            st += [s, s]                         # upstream and downstream station of a barrel
        L += lines8(st)
        for i, (u, d) in enumerate(culv.get("gis") or [], 1):
            # 3.149.0: Barrel GIS Data, as HEC-RAS 6.6 saves it
            L.append("Conn Culvert Barrel={},Barrel #{},2".format(i, i))
            L += lines_xy([u, d], 2)
        L.append("Conn Culv Bottom n={}".format(num(culv["n"], 4)))
        if culv.get("depth_blocked"):
            L.append("Conn Culv Depth Blocked={}".format(num(culv["depth_blocked"], 3)))
    L.append("Conn Outlet Rating Curve= 0 ,False,,")
    return L


_MET = """Met Point Raster Parameters=,,,,
Precipitation Mode=Disable
Wind Mode=No Wind Forces
Air Density Mode=
Met BC=Precipitation|Expanded View=0
Met BC=Precipitation|Point Interpolation=Nearest
Met BC=Precipitation|Gridded Source=DSS
Met BC=Evapotranspiration|Expanded View=0
Met BC=Evapotranspiration|Point Interpolation=Nearest
Met BC=Evapotranspiration|Gridded Source=DSS
Met BC=Wind Speed|Expanded View=0
Met BC=Wind Speed|Point Interpolation=Nearest
Met BC=Wind Speed|Gridded Source=DSS
Met BC=Wind Direction|Expanded View=0
Met BC=Wind Direction|Point Interpolation=Nearest
Met BC=Wind Direction|Gridded Source=DSS
Met BC=Wind Velocity X|Expanded View=0
Met BC=Wind Velocity X|Point Interpolation=Nearest
Met BC=Wind Velocity X|Gridded Source=DSS
Met BC=Wind Velocity Y|Expanded View=0
Met BC=Wind Velocity Y|Point Interpolation=Nearest
Met BC=Wind Velocity Y|Gridded Source=DSS
Met BC=Air Density|Mode=Constant
Met BC=Air Density|Expanded View=0
Met BC=Air Density|Constant Value=1.225
Met BC=Air Density|Constant Units=kg/m3
Met BC=Air Density|Point Interpolation=Nearest
Met BC=Air Density|Gridded Source=DSS
Met BC=Air Temperature|Expanded View=0
Met BC=Air Temperature|Point Interpolation=Nearest
Met BC=Air Temperature|Gridded Source=DSS
Met BC=Humidity|Expanded View=0
Met BC=Humidity|Point Interpolation=Nearest
Met BC=Humidity|Gridded Source=DSS
Met BC=Air Pressure|Expanded View=0
Met BC=Air Pressure|Point Interpolation=Nearest
Met BC=Air Pressure|Gridded Source=DSS
Non-Newtonian Method= 0 ,
Non-Newtonian Constant Vol Conc=0
Non-Newtonian Yield Method= 0 ,
Non-Newtonian Yield Coef=0, 0
User Yeild=   0
Non-Newtonian Sed Visc= 0 ,
Non-Newtonian Obrian B=0
User Viscosity=0
User Viscosity Ratio=0
Herschel-Bulkley Coef=0, 0
Clastic Method= 0 ,
Coulomb Phi=0
Voellmy X=0
Non-Newtonian Hindered FV= 0
Non-Newtonian FV K=0
Non-Newtonian ds=0
Non-Newtonian Max Cv=0
Non-Newtonian Bulking Method= 0 ,
Non-Newtonian High C Transport= 0 , """


def _bc_tail():
    return ["DSS Path=", "Use DSS=False", "Use Fixed Start Time=False",
            "Fixed Start Date/Time=,", "Is Critical Boundary=False", "Critical Boundary Flow="]


def ic_point_name(s):
    """3.116.0: an IC point name (HEC-RAS 6.6 writes it unpadded: 'IC Point Name=Reservoir
    pool' / 'IC Point Elev=Reservoir pool,1490.7')."""
    s = str(s)
    if len(s) > 32 or not s.strip() or any(c in s for c in ",=\r\n"):
        raise HecRasModelError("bad IC point name {!r}".format(s))
    return s


def unsteady_text(m):
    blank16, blank8, blank32 = " " * 16, " " * 8, " " * 32
    L = ["Flow Title=" + m.title, "Program Version=" + PROGRAM_VERSION, "Use Restart= 0 "]
    if getattr(m, "reservoir_mode", "storage_area") == "2d":
        # 3.116.0: the pool is in the 2D area: its level at the IC point(s), no storage area
        # and no inflow to it (Soukup run3, HEC-RAS 6.6)
        if m.inflow:
            raise HecRasModelError("a reservoir inflow needs the reservoir as a storage area "
                                   "(option reservoir='storage_area')")
        L += ["IC Point Elev={},{}".format(ic_point_name(name), num(m.initial_wse, 3))
              for name, _, _ in (m.ic_points or [])]
    else:
        L.append("Initial Storage Elev={},{}".format(name16(SA_NAME), num(m.initial_wse, 3)))
        # inflow to the reservoir
        L.append("Boundary Location={},{},{},{},{},{},{},{}".format(
            blank16, blank16, blank8, blank8, blank16, name16(SA_NAME), blank16, blank32))
        if m.inflow:
            interval, vals = m.inflow
        else:
            interval = "1HOUR"
            vals = [m.base_flow] * (int(math.ceil(m.sim_hours)) + 2)
        L.append("Interval=" + interval)
        L.append("Lateral Inflow Hydrograph= {} ".format(len(vals)))
        L += lines8(vals)
        L += _bc_tail()
    # normal depth where the valley leaves the 2D area
    for name, slope in ([(BC_NAME, m.bc_slope)] if len(m.bc_line) >= 2 else []) + [
            (o_["name"], o_["slope"]) for o_ in (getattr(m, "outflow_lines", None) or [])]:
        L.append("Boundary Location={},{},{},{},{},{},{},{}".format(
            blank16, blank16, blank8, blank8, blank16, name16(AREA_NAME), blank16, name32(name)))
        L.append("Friction Slope={},0".format(num(slope, 6)))
    L += _MET.split("\n")
    return CR.join(L) + CR


def breach_block(m):
    b = m.breach
    piping = bool(b.get("piping"))
    geom = [num(b["center_station"], 2), num(b["bottom_width"], 2), num(b["bottom_elev"], 2),
            num(b["left_slope"], 3), num(b["right_slope"], 3), "True" if piping else "False",
            num(b.get("piping_coef", 0.5), 3),
            num(b["piping_elev"], 2) if piping and b.get("piping_elev") is not None else "",
            num(b["formation_hr"], 3), num(b["weir_coef"], 3)]
    blank16, blank8 = " " * 16, " " * 8
    return ["Breach Loc={},{},{},True,{}".format(blank16, blank16, blank8, name16(CONN_NAME)),
            "Breach Method= 0 ",
            "Breach Geom=" + ",".join(geom),
            breach_start_line(b),
            ] + breach_progression_lines(getattr(m, "breach_progression", "linear")) + [
            "Simplified Physical Breach Downcutting= 2 ", f8(0) + f8(0) + f8(1) + f8(1),
            "Simplified Physical Breach Widening= 2 ", f8(0) + f8(0) + f8(1) + f8(1),
            "Starting Notch Depth= 3.402823E+38 ", "Initial Piping Diameter= 3.402823E+38 ",
            "Mass Wasting Options= 0 ", "Mass Wasting Width= 3.402823E+38 ",
            "Mass Wasting Duration= 3.402823E+38 ",
            "Mass Wasting Final Bottom Elevation= 3.402823E+38 ",
            "Breach Use User Defined Growth Ratio=0", "Breach User Defined Growth Ratio=1"]


def breach_progression_lines(kind):
    """'Breach Progression= n ' and its (time fraction, breach fraction) pairs, 10 fields to
    a line: linear = the two points (0,0)-(1,1); sine = HEC's sine-wave curve (3.10.85)."""
    from . import hecras_solver as hsol
    pts = hsol.sine_progression() if kind == "sine" else [(0, 0), (1, 1)]
    return ["Breach Progression= {} ".format(len(pts))] + lines8(
        [v for p in pts for v in p])


def breach_start_line(b):
    """v3.10.22: 'Breach Start=' - a set time (HEC's L40_Levee_Outflow_H.p06 layout:
    False,,<date>,<HHMM>,...) when b['start_mode'] is 'time', else the water-surface trigger
    (BaldEagleDamBrk layout)."""
    if b.get("start_mode") == "time":
        d, t = ras_date(float(b.get("start_hr") or 0.0))
        return "Breach Start=False,,{},{},False,,,0".format(d, t)
    return "Breach Start=True,{},,,False,,,0".format(num(b["trigger_wse"], 3))


def _g(v):
    return "{:g}".format(float(v))


# 3.159.0: HEC-RAS 6.6+ Advanced Convergence (2D), plan keys read from the string table of
# HEC-RAS 6.6's Ras.exe (in this order, between 'UNET D2 Max Iterations=' and 'UNET D2
# Equation='): 'UNET D2 Advanced Convergence=', 'UNET D2 WS Max Tol=', 'UNET D2 WS RMS Tol=',
# 'UNET D2 WS Stall Tol='. VERIFIED 2026-12-09 against a plan HEC-RAS saved with the box ticked
# (Nick's PC, absaraka_hecras_1m/ND00199.p01, Program Version=6.10): HEC writes
# 'UNET D2 Advanced Convergence=-1', 'UNET D2 WS Max Tol=0.15', 'UNET D2 WS RMS Tol=0.002',
# 'UNET D2 WS Stall Tol=1' (no padding), right after Max Iterations, in both D2 blocks.
ADV_CONV_ON = "-1"


def adv_conv_lines(m):
    """The four Advanced Convergence plan lines of one D2 block; [] when m.adv_conv is unset
    (off: the plan is byte-identical to 3.158.0 and earlier)."""
    a = getattr(m, "adv_conv", None)
    if not a:
        return []
    return ["UNET D2 Advanced Convergence=" + ADV_CONV_ON,
            "UNET D2 WS Max Tol={}".format(_g(a["ws_max_tol"])),
            "UNET D2 WS RMS Tol={}".format(_g(a["ws_rms_tol"])),
            "UNET D2 WS Stall Tol={}".format(_g(a["stall_tol"]))]


def _d2_block(m, eq):
    tol = getattr(m, "tolerances", None) or TOLERANCES["default"]
    return ["UNET D2 Name=" + name16(AREA_NAME), "UNET D2 Theta= 1 ", "UNET D2 Theta Warmup= 1 ",
            "UNET D2 Z Tol= {} ".format(_g(tol["d2_ztol"])),
            "UNET D2 Volume Tol= {} ".format(_g(tol["d2_voltol"])),
            "UNET D2 Max Iterations= {} ".format(int(tol["d2_maxiter"]))] + adv_conv_lines(m) + [
            "UNET D2 Equation= {} ".format(eq),
            "UNET D2 TotalICTime=" + (_g(m.ic_time_hr) if getattr(m, "ic_time_hr", 0) else ""),
            "UNET D2 RampUpFraction=" + _g(getattr(m, "ic_ramp_frac", 0.1)),
            "UNET D2 TimeSlices= 1 ",
            "UNET D2 Turbulence Formulation=Non-Conservative (original)",
            "UNET D2 Eddy Viscosity=", "UNET D2 Transverse Eddy Viscosity=",
            "UNET D2 Smagorinsky Mixing=0", "UNET D2 BCVolumeCheck=0", "UNET D2 Latitude=",
            "UNET D2 Cores={}".format(int(getattr(m, "d2_cores", 0) or 0)),
            "UNET D2 SolverType=PARDISO (Direct)"]


def courant_lines(c, equation=EQ_SWE):
    """The plan's 'Computation Time Step' lines (HEC's BaldEagleDamBrk.p06 layout). With
    c['adaptive'] false (or c None) they are HEC's fixed-step lines (Muncie.p03)."""
    if not c or not c.get("adaptive"):
        return ["Computation Time Step Use Courant=        0",
                "Computation Time Step Use Time Series=    0",
                "Computation Time Step Max Courant=", "Computation Time Step Min Courant=",
                "Computation Time Step Count To Double=0", "Computation Time Step Max Doubling=0",
                "Computation Time Step Max Halving=0",
                "Computation Time Step Residence Courant=0"]
    cmax = float(c.get("max") or (1.0 if equation == EQ_SWE else 2.0))
    cmin = float(c.get("min") if c.get("min") is not None else COURANT_MIN_RATIO * cmax)
    if not (0 < cmin < 0.5 * cmax - 1e-12):
        raise HecRasModelError("adaptive time step: HEC-RAS needs 0 < min Courant < 0.5 x max "
                               "Courant (got min {:g}, max {:g}; e.g. min {:g})".format(
                                   cmin, cmax, COURANT_MIN_RATIO * cmax))
    ints = []
    for k in ("count_to_double", "max_doubling", "max_halving"):
        v = int(c.get(k) or 0)
        if v < 0:
            raise HecRasModelError("adaptive time step: {} must be 0 or more".format(k))
        ints.append(v)
    return ["Computation Time Step Use Courant=        -1",
            "Computation Time Step Use Time Series=    0",
            "Computation Time Step Max Courant=" + num(cmax, 3),
            "Computation Time Step Min Courant=" + num(cmin, 3),
            "Computation Time Step Count To Double={}".format(ints[0]),
            "Computation Time Step Max Doubling={}".format(ints[1]),
            "Computation Time Step Max Halving={}".format(ints[2]),
            "Computation Time Step Residence Courant={}".format(num(c.get("residence") or 0, 3))]


def courant_precheck(o, sv):
    """L04 (3.16.16): raise HecRasModelError if the adaptive-step Courant min/max pair - as it
    will reach courant_lines() at m.courant - is invalid, BEFORE build_model writes any file.

    hsol.settings() only validates the pair when BOTH halves are set explicitly; the max is
    otherwise filled from the equation much later (build_model, at m.courant). So a courant_min
    (or a time_step min) set alone slips through settings() and is not caught until courant_lines()
    at plan-write time - after write_terrain and both breach cuts have run and are then discarded.
    Only an explicit min can fail (a defaulted min is COURANT_MIN_RATIO x the max, always valid).
    This mirrors courant_lines' own rule exactly (validated == courant_lines over the full solver
    matrix: no false rejection), so it never blocks a build courant_lines would have accepted; it
    only moves the identical error up front. No computed value changes."""
    from . import hecras_solver as hsol
    ts = dict(COURANT_DEFAULTS)
    ts.update({k: v for k, v in (o.get("time_step") or {}).items() if v is not None})
    ts = hsol.apply_courant(ts, sv)
    if not (ts.get("adaptive") and sv["dt_mode"] != "fixed" and ts.get("min") is not None):
        return
    cour = o["courant"] or (1.0 if o["equation"] == EQ_SWE else 2.0)
    cmax = float((ts["max"] if ts["max"] is not None else cour)
                 or (1.0 if o["equation"] == EQ_SWE else 2.0))
    if not 0 < float(ts["min"]) < 0.5 * cmax - 1e-12:
        raise HecRasModelError(
            "{} ({:g}) must be under half of the max Courant ({:g}, the {} target); set {} too, "
            "or use e.g. {:g}".format(hsol.ENV["courant_min"], float(ts["min"]), cmax,
                                      o["equation"], hsol.ENV["courant_max"],
                                      COURANT_MIN_RATIO * cmax))


def plan_text(m):
    eq = EQUATIONS[m.equation][0]
    tol = getattr(m, "tolerances", None) or TOLERANCES["default"]
    d1, t1 = ras_date(0.0)
    d2, t2 = ras_date(m.sim_hours)
    L = ["Plan Title=" + m.title, "Program Version=" + PROGRAM_VERSION,
         "Short Identifier=" + "Breach".ljust(64),
         "Simulation Date={},{},{},{}".format(d1, t1, d2, t2),
         "Geom File=g01", "Flow File=u01", "Subcritical Flow", "K Sum by GR= 0 ",
         "Std Step Tol= 0.01 ", "Critical Tol= 0.01 ", "Num of Std Step Trials= 20 ",
         "Max Error Tol= 0.3 ", "Flow Tol Ratio= 0.001 ", "Split Flow NTrial= 30 ",
         "Split Flow Tol= 0.02 ", "Split Flow Ratio= 0.02 ", "Log Output Level= 0 ",
         "Friction Slope Method= 1 ", "Unsteady Friction Slope Method= 2 ",
         "Unsteady Bridges Friction Slope Method= 1 ", "Parabolic Critical Depth",
         "Global Vel Dist= 0 , 0 , 0 ", "Global Log Level= 0 ", "CheckData=True",
         "Encroach Param=-1 ,0,0, 0 ", "BEGIN DESCRIPTION:"] + list(m.description) + [
        "END DESCRIPTION:",
        "Computation Interval=" + m.comp_interval, "Output Interval=" + m.output_interval,
        "Instantaneous Interval=" + m.detail_interval, "Mapping Interval=" + m.mapping_interval,
        ] + courant_lines(m.courant, m.equation) + [
        "Run HTab=-1 ", "Run UNet=-1 ", "Run Sediment= 0 ", "Run PostProcess=-1 ",
        "Run WQNet= 0 ", "Run RASMapper= 0 ",
        "UNET Theta= 1 ", "UNET Theta Warmup= 1 ",
        "UNET ZTol= {} ".format(_g(tol["ztol"])), "UNET ZSATol= {} ".format(_g(tol["zsatol"])),
        "UNET QTol=", "UNET MxIter= {} ".format(int(tol.get("mxiter", 20))), "UNET Max Iter WO Improvement= 0 ",
        "UNET MaxInSteps= 0 ", "UNET DtIC= 0 ", "UNET DtMin= 0 ", "UNET MaxCRTS= 20 ",
        "UNET WFStab= 2 ", "UNET SFStab= 1 ", "UNET WFX= 1 ", "UNET SFX= 1 ",
        "UNET Gravity={}".format("9.80665" if m.units.si else "32.174"),
        "UNET 1D Methodology=Finite Difference", "UNET DSS MLevel= 4 ", "UNET Pardiso=0",
        "UNET DZMax Abort= 100 ", "UNET Use Existing IB Tables=-1 ",
        "UNET Froude Reduction=False", "UNET Froude Limit= 0.8 ", "UNET Froude Power= 4 ",
        "UNET D1 Cores= 0 ", "UNET D2 Coriolis=0",
        "UNET D2 Cores= {} ".format(int(getattr(m, "d2_cores", 0) or 0))]
    L += _d2_block(m, eq)[1:]
    L += _d2_block(m, eq)
    L += ["UNET D1D2 MaxIter= {} ".format(int(getattr(m, "d1d2_maxiter", 0) or 0)), "UNET D1D2 ZTol=0.01", "UNET D1D2 QTol=0.1",
          "UNET D1D2 MinQTol=1", "DSS File=dss", "Write IC File= 0 ",
          "Write IC File at Fixed DateTime=0", "IC Time=,,", "Write IC File Reoccurance=",
          "Write IC File at Sim End=0", "Echo Input=False", "Echo Parameters=False",
          "Echo Output=False", "Write Detailed= 0 ", "HDF Write Warmup=0",
          "HDF Write Time Slices=0", "HDF Flush=0", "HDF Compression= 1 ", "HDF Chunk Size= 1 ",
          "HDF Spatial Parts= 1 ", "HDF Use Max Rows=0", "HDF Fixed Rows= 1 "]
    L += breach_block(m)
    return CR.join(L) + CR


def rasmap_text(m):
    """RAS Mapper file: the projection and the geometry. The terrain is added in RAS Mapper
    (its terrain HDF is made there from the GeoTIFF in Terrain/)."""
    return ("<RASMapper>\n  <Version>2.0.0</Version>\n"
            '  <RASProjectionFilename Filename=".\\GIS\\{proj}" />\n'
            '  <Geometries Checked="True" Expanded="True">\n'
            '    <Layer Name="{title}" Type="RASGeometry" Checked="True" Expanded="True" '
            'Filename=".\\{geo}">\n'
            '      <Layer Type="RASStorageArea" Checked="True" />\n'
            '      <Layer Type="RASD2FlowArea" Checked="True" />\n'
            '      <Layer Type="StructureLayer" Checked="True" />\n'
            '      <Layer Type="RASBoundaryConditionLines" Checked="True" />\n'
            "    </Layer>\n  </Geometries>\n  <Terrains />\n"
            "  <Units>{units}</Units>\n</RASMapper>\n").format(
        proj=m.projection_name, title=xml_escape(m.title), geo="{}.g01.hdf".format(m.name),
        units=m.units.label).replace("\n", CR)


def xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def write_text_files(m, folder, now=None):
    """Writes the project, geometry, unsteady, plan and RAS Mapper files. Returns paths.

    now: optional fixed timestamp for the geometry edit-time stamps (Storage Area 2D
    PointsPerimeterTime / Connection Last Edited Time, incl. per-structure). It defaults to
    the wall clock, as before; a fixed value makes a build byte-reproducible (HEC-RAS
    overwrites these stamps on first open, so there is no operational difference)."""
    os.makedirs(folder, exist_ok=True)
    out = {}
    for ext, fn in (("prj", project_text), ("g01", geometry_text), ("u01", unsteady_text),
                    ("p01", plan_text), ("rasmap", rasmap_text)):
        p = os.path.join(folder, "{}.{}".format(m.name, ext))
        text = geometry_text(m, now) if fn is geometry_text else fn(m)
        with open(p, "w", newline="", encoding="ascii", errors="replace") as f:
            f.write(text)
        out[ext] = p
    return out


# Pure geometry helpers (numpy)
def ring_area(pts):
    a = np.asarray(pts, dtype=float)
    x, y = a[:, 0], a[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _offset_outward(ring, idx, dist):
    """3.10.85: the points ring[idx] of a closed ring moved `dist` outward, along the ring's
    normal there, so a line drawn along the perimeter lies just outside it."""
    ring = np.asarray(ring, float)
    n = len(ring)
    x, y = ring[:, 0], ring[:, 1]
    ccw = (np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y)) > 0
    out = []
    for i in idx:
        t = ring[(i + 1) % n] - ring[(i - 1) % n]
        L = math.hypot(t[0], t[1]) or 1.0
        # outward normal: right of the direction of travel on a counter-clockwise ring
        nx, ny = (t[1] / L, -t[0] / L) if ccw else (-t[1] / L, t[0] / L)
        out.append((ring[i][0] + nx * dist, ring[i][1] + ny * dist))
    return np.asarray(out)


def densify(pts, step, closed=False):
    a = [tuple(map(float, p)) for p in pts]
    if closed:
        a = a + [a[0]]
    out = []
    for p, q in zip(a[:-1], a[1:]):
        d = math.hypot(q[0] - p[0], q[1] - p[1])
        n = max(1, int(math.ceil(d / step)))
        for k in range(n):
            out.append((p[0] + (q[0] - p[0]) * k / n, p[1] + (q[1] - p[1]) * k / n))
    if not closed:
        out.append(a[-1])
    return out


def thin_ring(ring, min_step, keep=()):
    """Drops ring vertices closer than `min_step` to the last kept one (HEC-RAS cells along
    the perimeter get a face per perimeter segment, and at most 8 faces are allowed).
    Vertices in `keep` stay."""
    ring = np.asarray(ring, float)
    keep = set(int(k) for k in keep)
    out = [0]
    for i in range(1, len(ring)):
        if i in keep or np.hypot(*(ring[i] - ring[out[-1]])) >= min_step:
            out.append(i)
    # the closing segment
    while len(out) > 3 and out[-1] not in keep and \
            np.hypot(*(ring[out[-1]] - ring[out[0]])) < min_step:
        out.pop()
    out = np.asarray(out)
    return ring[out[despike_ring(ring[out], keep=[j for j, i in enumerate(out) if i in keep])]]


# 3.134.0: HEC-RAS 6.6 stops mesh generation with "Arithmetic operation resulted in an
# overflow" on a needle-sharp perimeter corner (Absaraka, Runner 3.133.0 export: one 11.3
# degree spike, 390 ft in and 544 ft out; deleting that one vertex let the mesh build, with
# or without road / rail bands). Corners sharper than PERIM_MIN_ANGLE_DEG are cut off the 2D
# area. With the tip gone, the corner left behind it (59 degrees, a 178.5 ft closing edge at
# 125 ft cells) still gave "1 face errors detected on the perimeter of the mesh"; deleting it
# too let the mesh build. So a neighbour of a cut tip goes as well while its own corner is
# sharper than PERIM_SPIKE_NEIGHBOUR_DEG.
PERIM_MIN_ANGLE_DEG = 20.0
PERIM_SPIKE_NEIGHBOUR_DEG = 90.0


def despike_ring(ring, min_deg=PERIM_MIN_ANGLE_DEG, neighbour_deg=PERIM_SPIKE_NEIGHBOUR_DEG,
                 keep=()):
    """Indexes of the vertices of a closed ring (not repeated at the end) left after the
    corners sharper than `min_deg` (the angle between the two edges at the vertex) are
    dropped, sharpest first, again until none is left, together with the vertices next to a
    dropped one whose corner is then sharper than `neighbour_deg`; vertices in `keep` stay,
    and the ring keeps at least 3 vertices."""
    ring = np.asarray(ring, float)
    keep = set(int(k) for k in keep)
    idx = list(range(len(ring)))
    touched = set()
    cos_min = np.cos(np.radians(min_deg))
    cos_nb = np.cos(np.radians(neighbour_deg))
    while len(idx) > 3:
        r = ring[idx]
        a = np.roll(r, 1, 0) - r
        b = np.roll(r, -1, 0) - r
        la, lb = np.hypot(*a.T), np.hypot(*b.T)
        with np.errstate(invalid="ignore", divide="ignore"):
            c = (a * b).sum(1) / (la * lb)
        c = np.where((la > 0) & (lb > 0), c, 1.0)   # a repeated vertex counts as a spike
        cand = [j for j in np.argsort(-c) if idx[j] not in keep and
                (c[j] > cos_min or (idx[j] in touched and c[j] > cos_nb))]
        if not cand:
            break
        j = cand[0]
        n = len(idx)
        touched.update((idx[(j - 1) % n], idx[(j + 1) % n]))
        touched.discard(idx[j])
        del idx[j]
    return idx


def point_segment_distance(px, py, seg):
    """Distance from points (arrays) to a polyline (list of (x, y)), vectorised."""
    s = np.asarray(seg, dtype=float)
    best = np.full(np.shape(px), np.inf)
    for (x1, y1), (x2, y2) in zip(s[:-1], s[1:]):
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        t = np.zeros_like(px) if L2 == 0 else np.clip(((px - x1) * dx + (py - y1) * dy) / L2,
                                                       0.0, 1.0)
        d = np.hypot(px - (x1 + t * dx), py - (y1 + t * dy))
        best = np.minimum(best, d)
    return best


def simplify_profile(st, el, tol, max_points):
    """Douglas-Peucker on a station-elevation profile (keeps the end points)."""
    st = np.asarray(st, float)
    el = np.asarray(el, float)
    while True:
        keep = np.zeros(len(st), bool)
        keep[0] = keep[-1] = True
        stack = [(0, len(st) - 1)]
        while stack:
            i, j = stack.pop()
            if j <= i + 1:
                continue
            x0, y0, x1, y1 = st[i], el[i], st[j], el[j]
            seg = st[i + 1:j]
            yi = y0 + (y1 - y0) * (seg - x0) / ((x1 - x0) or 1.0)
            err = np.abs(el[i + 1:j] - yi)
            k = int(np.argmax(err))
            if err[k] > tol:
                keep[i + 1 + k] = True
                stack += [(i, i + 1 + k), (i + 1 + k, j)]
        if keep.sum() <= max_points:
            return st[keep], el[keep]
        tol *= 1.5


def storage_curve(dam, units, n=40, above_ft=None):
    """[(elevation, volume)] of the plugin's storage law (breach.Reservoir), from the
    reservoir bottom to above the top of dam, in project units."""
    top_m = dam.top_of_dam_ft * FT
    bot_m = top_m - dam.dam_height_ft * FT
    res = brmod.Reservoir(bot_m, top_m, dam.storage_top_acft * ACFT,
                          dam.surface_area_top_ac * 4046.8564224
                          if dam.surface_area_top_ac else None)
    extra_ft = above_ft if above_ft is not None else max(5.0, 0.25 * dam.dam_height_ft)
    hi_m = top_m + extra_ft * FT
    if dam.pmf_max_wse_ft is not None:
        hi_m = max(hi_m, dam.pmf_max_wse_ft * FT + 2 * FT)
    # finer near the bottom, where the power law curves most
    f = np.linspace(0.0, 1.0, n) ** 1.5
    z = bot_m + f * (hi_m - bot_m)
    z = np.unique(np.concatenate([z, [top_m]]))
    # 3.116.0: the rows as the .g01 table writes them (f8: at most 2 decimals), each strictly
    # above the one before; a row that would repeat the one below is left out (Absaraka
    # 2026-12-01: two 0.00 acre-ft rows at the bottom and HEC-RAS refused the storage area)
    out = []
    for zz in z:
        e = float(f8(round(units.length(zz), 2)))
        v = float(f8(units.volume(float(res.volume(zz)))))
        if out and (e <= out[-1][0] or v <= out[-1][1]):
            if zz == top_m and len(out) > 1 and e > out[-2][0] and v > out[-2][1]:
                out[-1] = (e, v)                     # the top of dam row stays in the table
            continue
        out.append((e, v))
    return out, res


def breach_values(dam, params, units, crest_length_u):
    """Breach editor values (project units) from the run's parameters; same rules as the
    breach table of `hecras.breach_parameter_rows`. Returns (dict, notes)."""
    rows = {r["item"]: r for r in hecras.breach_parameter_rows(dam, params)}
    p = dict(params or {})
    notes = []
    bottom_ft = rows["Final bottom elevation"]["value"]
    width_ft = rows["Final bottom width"]["value"]
    z = rows["Left side slope"]["value"]
    tf = rows["Full formation time"]["value"]
    if z is None:
        z = 0.5
        notes.append("The breach method gives no side slope; 0.5H:1V was used (HEC-RAS "
                     "practice for earthen dams is 0.5 to 1).")
    if width_ft is None:
        width_ft = 3.0 * dam.dam_height_ft
        notes.append("The breach method gives no width; 3 x dam height ({:.0f} {}) was used."
                     .format(units.from_ft(width_ft), units.len_name))
    if tf is None:
        tf = p.get("rise_time_hr") or 1.0
        notes.append("The breach method gives no formation time; {:.2f} h (the plugin's "
                     "hydrograph rise) was used.".format(tf))
    # 3.16.1 (PierreD, 2026-11-06): piping unless the run says overtopping (TR-60, a user
    # hydrograph and older runs give no failure mode); Froehlich (2008) values fill the gaps
    mode = str(p.get("failure_mode") or "piping").lower()
    piping = mode == "piping"
    if not p.get("failure_mode"):
        notes.append("Breach: the run gives no failure mode; HEC-RAS Piping is the default.")
    if hecras.F08_AUTO in str(rows.get("Froehlich (2008) piping", {}).get("note", "")):
        notes.append("Breach: " + rows["Froehlich (2008) piping"]["note"])
    vd = p.get("vertical_datum")
    if isinstance(vd, dict):
        if vd.get("applied"):
            notes.append("Breach elevations are NAVD88: the given (DWR) values {:+.4f} ft "
                         "({}).".format(float(vd.get("shift_ft") or 0.0),
                                        vd.get("method") or "VERTCON"))
        elif vd.get("local"):
            # 3.16.4: a local-datum dam is tied to the DEM (NAVD88) instead of shifted
            notes.append("Breach elevations: the dam's local datum was tied to the NAVD88 DEM "
                         "({}).".format(vd.get("method") or "DEM tie"))
        elif str(vd.get("source_datum") or "").upper() not in ("", "NAVD88"):
            notes.append("WARNING: the run's elevations were not shifted to NAVD88 ({}); "
                         "check the breach elevations.".format(vd.get("method") or "?"))
    trig = p.get("breach_trigger")
    if trig in ("peak", "wse", "time"):
        trig_ft = p.get("pool_at_breach_ft")
        if trig == "time":
            notes.append("The run breached at a set time; HEC-RAS here breaches when the pool "
                         "reaches the level it had at that time ({} ft).".format(trig_ft))
    else:
        trig_ft = p.get("starting_wse_ft") or dam.top_of_dam_ft
    if trig_ft is None:
        trig_ft = dam.top_of_dam_ft
    wse0_ft = p.get("starting_wse_ft") or brmod.starting_wse_ft(dam)[0]
    b = {"bottom_elev": units.from_ft(bottom_ft), "bottom_width": units.from_ft(width_ft),
         "left_slope": float(z), "right_slope": float(z), "formation_hr": float(tf),
         "piping": piping, "piping_coef": float(p.get("pipe_cd") or hecras.PIPING_COEF),
         "piping_elev": None,
         # 3.148.0: the run's own breach weir coefficient (BreachOverrides.weir_c / HEC TD-39),
         # else the plugin's 3.1
         "weir_coef": units.weir_coef(float(p.get("breach_weir_c") or hecras.BREACH_WEIR_COEF)),
         "trigger_wse": None}
    if piping:
        pe = rows.get("Initial piping elevation", {}).get("value")
        if pe is None:
            hb = dam.top_of_dam_ft - bottom_ft
            pe = bottom_ft + 0.5 * hb
            notes.append("Initial piping elevation: half way up the breach ({:.1f} {}).".format(
                units.from_ft(pe), units.len_name))
        b["piping_elev"] = units.from_ft(pe)
    top_u = units.from_ft(dam.top_of_dam_ft)
    hb_u = top_u - b["bottom_elev"]
    max_bottom = crest_length_u - 2.0 * z * hb_u
    if crest_length_u > 0 and b["bottom_width"] > max_bottom:
        notes.append("The breach bottom width ({:.0f}) does not fit in the dam line ({:.0f}) "
                     "with its side slopes; it was limited to {:.0f}.".format(
                         b["bottom_width"], crest_length_u, max(max_bottom, 0.0)))
        b["bottom_width"] = max(max_bottom, 0.0)
    return b, wse0_ft, trig_ft, notes


# v3.12.0: culverts, bridges and notches inside the 2D area (numpy only)
STRUCT_FIELDS = ("width_m", "height_m", "barrels", "shape", "invert_up_m", "invert_dn_m",
                 "manning", "losses", "name")


def run_structures(report):
    """The run's culverts, bridges and notches as structures.Structure (line in the run's
    model CRS, upstream end first; sizes and inverts in metres) and where they come from:
    as the run used them ('structures_used', written by 3.12.0 runs after the inventory
    inverts were checked against the LiDAR), else as they were given to the run
    ('settings' > 'structures', in every run report since structures came in)."""
    raw = report.get("structures_used")
    src = "the run's culvert / bridge layer, as the run used it (inverts after its LiDAR check)"
    if not raw:
        raw = (report.get("settings") or {}).get("structures")
        src = ("the run's culvert / bridge layer as it was given to the run (a run before "
               "3.12.0 does not record the inverts its LiDAR check settled on)")
    out = []
    for d in raw or []:
        d = d if isinstance(d, dict) else {}
        try:
            line = np.asarray(d.get("line"), dtype=float).reshape(-1, 2)
        except (TypeError, ValueError):
            line = np.zeros((0, 2))
        out.append(structmod.Structure(str(d.get("kind") or ""), line,
                                       **{k: d[k] for k in STRUCT_FIELDS if k in d}))
    return out, (src if out else "")


def _fill_nan(v):
    v = np.asarray(v, dtype=float)
    ok = np.isfinite(v)
    if ok.all() or not ok.any():
        return v
    i = np.arange(len(v))
    return np.interp(i, i[ok], v[ok])


def _profile(st, el, tol, max_points):
    s2, e2 = simplify_profile(st, el, tol, max_points)
    return [(round(float(a), 2), round(float(b), 2)) for a, b in zip(s2, e2)]


def structure_crest(line, ground, step, flat=0.0):
    """Where a structure line crosses its embankment: the highest ground along it (sampled
    every `step`; the middle of the top where it is level within `flat`). Returns (point,
    index, along, z, dense points, notes), or None without terrain under the line."""
    dense = cond.densify(np.asarray(line, dtype=float).reshape(-1, 2), step)
    along = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(dense, axis=0).T))])
    zl = ground(dense)
    if not np.isfinite(zl).any():
        return None
    notes = []
    k = int(np.nanargmax(zl))
    top = np.isfinite(zl) & (zl >= zl[k] - flat)
    i0 = i1 = k
    while i0 > 0 and top[i0 - 1]:
        i0 -= 1
    while i1 < len(top) - 1 and top[i1 + 1]:
        i1 += 1
    k = int(np.argmin(np.abs(along - 0.5 * (along[i0] + along[i1]))))
    if along[k] < step or along[k] > along[-1] - step:
        k = int(np.argmin(np.abs(along - 0.5 * along[-1])))
        notes.append("its line crosses no high ground (embankment) in the terrain; the "
                     "connection is at the middle of the line")
    return dense[k], k, along, zl, dense, notes


def _barrel_lines(A, B, stations, length, ground, step, cell):
    """3.149.0: one line per barrel, across the connection line A-B at the barrel's station
    (headwater end on the right of the line looking from A to B, as barrel_ends), each end at the
    lowest ground from half the barrel length out to BARREL_REACH_CELLS cells beyond it (the
    nearest of equal lows). Returns [(headwater end, tailwater end)]."""
    A, B = np.asarray(A, float), np.asarray(B, float)
    t = (B - A) / (float(np.hypot(*(B - A))) or 1.0)
    down = np.array([-t[1], t[0]])
    h = 0.5 * float(length or 0.0)
    ss = np.arange(h, h + BARREL_REACH_CELLS * float(cell) + 0.5 * step, max(step, 1e-6))
    out = []
    for sb in stations:
        P = A + t * float(sb)
        ends = []
        for sign in (-1.0, 1.0):
            pts = P[None, :] + sign * ss[:, None] * down[None, :]
            z = ground(pts)
            k = int(np.nanargmin(z)) if np.isfinite(z).any() else 0
            ends.append(tuple(round(float(v), 3) for v in pts[k]))
        out.append((ends[0], ends[1]))
    return out


def anchor_barrel_ends(points, perimeter, conns, ground, cell, step, frac=BARREL_FULL_FRAC,
                       max_cells=BARREL_ANCHOR_MAX_CELLS):
    """3.155.0: move each barrel GIS end that lies in a cell smaller than `frac` x cell^2 (the
    final computation points' Voronoi cells clipped to the perimeter) outward along its barrel
    into a full-size cell: the lowest ground from the first full cell to one cell beyond it,
    within `max_cells` cells of the old end and inside the perimeter.

    3.172.0: when there is no full cell on the barrel line within reach (some ends ran parallel
    to the band of small cells and never cleared it), fall back to the nearest full-size cell
    within `max_cells` cells that lies outward from the barrel (not back past the other end) and
    inside the perimeter, stepping off the barrel line if need be. Only when that fails too is
    the end left in place.

    Changes the culverts' 'gis' in place. Returns {'ends', 'small', 'moved', 'left': [names],
    'moves': [{name, barrel, end, from, to, from_frac, to_frac, how ('along'|'nearest')}]}."""
    from scipy.spatial import cKDTree
    from . import boannmesh
    pts = np.asarray(points, float).reshape(-1, 2)
    per = np.asarray(perimeter, float)
    area = boannmesh.cells(pts, per)["area"]
    full_a = float(frac) * float(cell) ** 2
    tree = cKDTree(pts)
    stp = max(float(step), 0.05 * float(cell))
    ss = np.arange(0.0, float(max_cells) * float(cell) + 0.5 * stp, stp)
    rep = {"ends": 0, "small": 0, "moved": 0, "left": [], "moves": []}
    for c in conns:
        cv = c.get("culvert") or {}
        if not cv.get("gis"):
            continue
        new = []
        for b, (u, d) in enumerate(cv["gis"], 1):
            ends = [np.asarray(u, float), np.asarray(d, float)]
            out = []
            for k, e in enumerate(ends):
                rep["ends"] += 1
                o = ends[1 - k]
                L = float(np.hypot(*(e - o)))
                i0 = int(tree.query(e)[1])
                if area[i0] >= full_a or L <= 0:
                    out.append(tuple(e))
                    continue
                rep["small"] += 1
                dirn = (e - o) / L
                ray = e[None, :] + ss[:, None] * dirn[None, :]
                idx = tree.query(ray)[1]
                ok = (area[idx] >= full_a) & hbl_inside(ray, per)
                how = "along"
                if ok.any():
                    s0 = ss[int(np.argmax(ok))]
                    win = ok & (ss >= s0) & (ss <= s0 + float(cell))
                    z = np.asarray(ground(ray[win]), float)
                    j = int(np.nanargmin(z)) if np.isfinite(z).any() else 0
                    p = ray[win][j]
                else:
                    # no full cell on the barrel line within reach (the barrel runs along the
                    # band of small cells beside the connection): the nearest full-size cell
                    # within max_cells, inside the perimeter, on the same side of the connection
                    # line as the end (so it never hops across the road). Here the barrel runs
                    # along the road, so the road's sides are the sides of the connection line,
                    # not of the barrel; `dirn` cannot tell them apart.
                    how = "nearest"
                    p = None
                    pd = None
                    cline = c.get("line")
                    e_side = float(_line_side(e[None, :], cline)[0]) if cline else 0.0
                    for ci in tree.query_ball_point(e, float(max_cells) * float(cell)):
                        q = pts[ci]
                        dv = float(np.hypot(*(q - e)))
                        if dv <= 0 or area[ci] < full_a or not bool(hbl_inside(q[None, :], per)[0]):
                            continue
                        if cline is not None and e_side != 0.0 and \
                                float(_line_side(q[None, :], cline)[0]) not in (e_side, 0.0):
                            continue                                    # across the road
                        if pd is None or dv < pd:
                            p, pd = q, dv
                    if p is None:
                        rep["left"].append("{} barrel {}".format(c.get("name"), b))
                        out.append(tuple(e))
                        continue
                new_i = int(tree.query(p)[1])
                out.append(tuple(round(float(v), 3) for v in p))
                rep["moved"] += 1
                rep["moves"].append({"name": c.get("name"), "barrel": b,
                                     "end": "headwater" if k == 0 else "tailwater",
                                     "from": [round(float(v), 1) for v in e],
                                     "to": [round(float(v), 1) for v in p], "how": how,
                                     "from_frac": round(float(area[i0]) / float(cell) ** 2, 3),
                                     "to_frac": round(float(area[new_i]) / float(cell) ** 2, 3)})
            new.append((out[0], out[1]))
        cv["gis"] = new
    return rep


def hbl_inside(xy, per):
    from . import hecras_breaklines as hbl
    xy = np.asarray(xy, float).reshape(-1, 2)
    return hbl.inside(xy[:, 0], xy[:, 1], per)


def _line_side(P, line):
    """Sign of which side of polyline `line` each point of P (N, 2) lies on, by the nearest
    segment's left/right (cross product). 0 means on the line. Only the sign is meaningful."""
    ln = np.asarray(line, float).reshape(-1, 2)
    P = np.asarray(P, float).reshape(-1, 2)
    if len(ln) < 2:
        return np.zeros(len(P))
    A, B = ln[:-1], ln[1:]
    seg = B - A
    l2 = (seg ** 2).sum(1)
    l2[l2 == 0] = 1.0
    ap = P[:, None, :] - A[None, :, :]
    t = np.clip((ap * seg[None]).sum(2) / l2[None], 0.0, 1.0)
    proj = A[None] + t[..., None] * seg[None]
    j = ((P[:, None, :] - proj) ** 2).sum(2).argmin(1)
    cross = seg[j, 0] * (P[:, 1] - A[j, 1]) - seg[j, 1] * (P[:, 0] - A[j, 0])
    return np.sign(cross)


def structure_connection(s, line, ground, perimeter, cell, step, units, name, avoid=(),
                         neighbours=(), clip_ft=None, overflow_2d=None, drop_guess=None,
                         gis=None, blocked_ft=None, bridge=None):
    """One Runner structure (structures.Structure) as a connection inside the 2D area.

    `line` is the structure's line in the model CRS (upstream end first), `ground(xy)` the
    terrain the model uses (project units, NaN where there is none), `perimeter` the 2D area,
    `cell` its cell size, `step` the terrain cell (sampling step), `avoid` [(name, line)] the
    connection lines already placed, `neighbours` [(name, crest point)] of the other
    structures. Returns (dict, None), or (None, why it is left out).

    * The embankment crest is the highest ground along the structure line; the connection
      line crosses it there, perpendicular to the structure line, drawn left to right looking
      downstream, and runs along the road each way until the ground is STRUCT_RISE_FT above
      the crest at the structure, or STRUCT_MAX_HALF_FT, keeping STRUCT_EDGE_CELLS cells inside
      the 2D area
      and half way (less half a cell) from the crest of any other structure, so that two
      structures on one road get two connections that do not touch.
    * The weir is the terrain along that line (the road crest). 3.149.0: the 2D equations
      take the flow over it (struct_overflow_2d), or else HEC-RAS's weir equation; the line
      ends where the road stands less than STRUCT_CLIP_FT above the ground on both sides.
    * 3.149.0: a guessed culvert (is_guess) with the road in the terrain lower than the top of
      its barrel is left out (drop_guess_no_fill).
    * A culvert is one culvert group of the Runner's size, in project units: a box (shape 2,
      chart 8 scale 1) or a concrete pipe (shape 1, chart 1 scale 1), its line's length,
      Manning's n, the inverts the run used or else the terrain at the line's ends, and
      barrels side by side about the crest station.
    * A bridge or a notch is a gap in the weir as wide as its span (times barrels) down to the
      invert (the structure's, else the lowest ground near each end of its line, as the
      Runner's notch cut): an open cut, as LISFLOOD-FP had it - no deck, piers or pressure
      flow.
    * 3.162.0 (Absaraka D2): `bridge` (hecras_bridges.match: an inventory bridge at a guessed
      culvert's crossing): the guess culvert stays, and the bridge opening is cut into its weir
      down to the ground outside the deck, never below the bed (hecras_bridges.cut)."""
    line = np.asarray(line, dtype=float).reshape(-1, 2)
    kind = str(s.kind)
    culvert = kind == structmod.KIND_CULVERT
    if kind not in structmod.KINDS:
        return None, "unknown kind '{}'".format(kind)
    if len(line) < 2 or not np.isfinite(line).all() or cond.polyline_length(line) <= 0:
        return None, "needs a line with two ends"
    pipe = str(s.shape or "").lower() == "pipe"
    sizes = [s.width_m] + ([s.height_m] if culvert and not pipe else [])
    if any(v is None or not math.isfinite(float(v)) or float(v) <= 0 for v in sizes):
        return None, "no size (span{})".format(" / rise" if culvert and not pipe else "")
    nb = max(1, int(s.barrels or 1))
    per = np.asarray(perimeter, dtype=float)
    closed = list(map(tuple, per)) + [tuple(per[0])]
    if not cond.points_in_polygon(line[:, 0], line[:, 1], per).all():
        return None, "outside the downstream 2D area"
    step = max(float(step), 1e-6)
    span = units.length(s.width_m)
    group = nb * span * (1.1 if culvert else 1.0)      # width of the barrels or of the opening
    # --- the embankment crest along the structure line -----------------------------
    tol = units.from_ft(0.1)
    crest = structure_crest(line, ground, step, tol)
    if crest is None:
        return None, "no terrain under its line"
    C, k, along, zl, dense, notes = crest
    total = float(along[-1])
    zc = float(zl[k]) if np.isfinite(zl[k]) else float(np.nanmax(zl))
    t = dense[min(k + 1, len(dense) - 1)] - dense[max(k - 1, 0)]
    d = t / (np.hypot(*t) or 1.0)
    n_left = np.array([-d[1], d[0]])
    # --- connection line: along the road each way ------------------------------------
    rise = units.from_ft(STRUCT_RISE_FT)
    min_half = 0.5 * group + step
    clip_h = units.from_ft(struct_clip_ft() if clip_ft is None else clip_ft)
    clipped = []
    top0 = np.isfinite(zl) & (zl >= zc - units.from_ft(1.0))
    j0 = j1 = k
    while j0 > 0 and top0[j0 - 1]:
        j0 -= 1
    while j1 < len(top0) - 1 and top0[j1 + 1]:
        j1 += 1
    off = 0.5 * float(along[j1] - along[j0]) + units.from_ft(STRUCT_CLIP_SIDE_FT)
    ts = np.arange(step, max(units.from_ft(STRUCT_MAX_HALF_FT), min_half) + 0.5 * step, step)
    halves = []
    for side in (1.0, -1.0):
        pts = C[None, :] + side * n_left[None, :] * ts[:, None]
        z = ground(pts)
        ok = cond.points_in_polygon(pts[:, 0], pts[:, 1], per) & np.isfinite(z)
        ok &= point_segment_distance(pts[:, 0], pts[:, 1], closed) >= STRUCT_EDGE_CELLS * cell
        bad = np.nonzero(~ok)[0]
        end = int(bad[0]) if len(bad) else len(ts)            # points before this are usable
        why = "too close to the edge of the 2D area for a connection line across it"
        for other, q in neighbours:                         # stay on this structure's side
            near = np.nonzero(np.hypot(pts[:, 0] - q[0], pts[:, 1] - q[1]) <= ts + cell)[0]
            if len(near) and near[0] < end:
                end = int(near[0])
                why = ("too close to {} for a connection line of its own; add it to that "
                       "connection in HEC-RAS".format(other))
        if end == 0 or ts[end - 1] < min_half - 1e-9:
            return None, why
        high = np.nonzero(z[:end] >= zc + rise)[0]
        half = float(ts[high[0]]) if len(high) else float(ts[end - 1])
        if clip_h > 0:
            # 3.149.0: end where the road stands less than clip_h above the ground on both
            # sides for a cell's length (no embankment), past the culvert and two cells
            zu, zd = ground(pts + off * d[None, :]), ground(pts - off * d[None, :])
            low = (z - np.fmax(zu, zd)) < clip_h
            low &= np.isfinite(z) & (np.isfinite(zu) | np.isfinite(zd))
            run = max(1, int(math.ceil(cell / step)))
            first = int(np.searchsorted(ts, min_half + 2.0 * cell))
            for i in range(first, max(first, end - run + 1)):
                if low[i:i + run].all():
                    if float(ts[i]) < half:
                        half = float(ts[i])
                        clipped.append(round(half, 1))
                    break
        halves.append(max(half, min_half))
    A = C + n_left * halves[0]                 # left end looking downstream
    B = C - n_left * halves[1]
    length = halves[0] + halves[1]
    sc = halves[0]                             # station of the crest point
    probe = A[None, :] + (B - A)[None, :] * np.linspace(0.0, 1.0, 64)[:, None]
    for other, oline in avoid:
        if point_segment_distance(probe[:, 0], probe[:, 1], oline).min() < cell:
            return None, ("its connection line would cross or run along the one of {} (the same "
                          "road?); add it to that connection in HEC-RAS".format(other))
    # --- weir: the terrain along the connection line --------------------------------
    n = int(min(MAX_WEIR_POINTS * 8, max(10, math.ceil(length / step) + 1)))
    st = np.linspace(0.0, length, n)
    el = _fill_nan(ground(A[None, :] + (B - A)[None, :] * (st / length)[:, None]))
    # top width of the road: the crest along the structure line, within 1 ft of its top
    top = np.isfinite(zl) & (zl >= zc - units.from_ft(1.0))
    i0 = i1 = k
    while i0 > 0 and top[i0 - 1]:
        i0 -= 1
    while i1 < len(top) - 1 and top[i1 + 1]:
        i1 += 1
    weir_width = min(max(float(along[i1] - along[i0]), units.from_ft(10.0)), total)
    out = {"name": name, "kind": kind, "source_name": s.name or kind, "line": [tuple(A), tuple(B)],
           "structure_line": [tuple(p) for p in line], "crest": tuple(C), "crest_elev": zc,
           "weir_width": weir_width, "weir_coef": units.weir_coef(STRUCT_WEIR_COEF),
           "culvert": None, "gap": None, "notes": notes, "guess": is_guess(s),
           "overflow_2d": struct_overflow_2d() if overflow_2d is None else bool(overflow_2d)}
    if clipped:
        notes.append("connection line ended where the road stands less than {:g} {u} above the "
                     "ground on both sides ({} {u} from the crossing; {}=0 turns this off)"
                     .format(clip_h, ", ".join("{:g}".format(v) for v in clipped), STRUCT_CLIP_ENV,
                             u=units.len_name))
    label = re.sub(r"[\s,=]+", " ", str(s.name or kind)).strip()
    if culvert:
        road_el = el
        if bridge:
            # 3.162.0 (Absaraka D2): the inventory bridge's opening on the 2D faces
            from . import hecras_bridges as hbr
            el, bop = hbr.cut(st, el, A, B, sc, d, line, ground, bridge["width"], units, step)
            bop.update(bridge="{} {}".format(bridge.get("source") or "", bridge.get("id") or "")
                       .strip(), spans=bridge.get("spans"), each_ft=bridge.get("each_ft"),
                       dist_m=bridge.get("dist"))
            out["bridge_opening"] = bop
            if bop.get("points_cut"):
                notes.append("bridge {} at this crossing ({:.0f} m away; {} span(s) of {:.1f} ft): "
                             "its opening, {:.1f} {u} wide centred at station {:.0f}, cut into the "
                             "weir down to the ground outside the deck ({} point(s), up to {:.2f} "
                             "{u}; never below the bed {:.2f} {u}); the guessed culvert is kept"
                             .format(bop["bridge"], bridge.get("dist") or 0.0, bop["spans"],
                                     bop["each_ft"] or 0.0, bop["width"], bop["centre"],
                                     bop["points_cut"], bop["max_cut"], bop["bed"],
                                     u=units.len_name))
            else:
                notes.append("bridge {} at this crossing: the terrain already has its opening "
                             "(nothing cut{}); the guessed culvert is kept".format(
                                 bop["bridge"], "; " + bop["why"] if bop.get("why") else ""))
        out["weir"] = _profile(st, el, tol, MAX_WEIR_POINTS)
        zends = ground(line[[0, -1]])
        inv = [units.length(v) if v is not None else float(z)
               for v, z in zip((s.invert_up_m, s.invert_dn_m), zends)]
        if not all(math.isfinite(v) for v in inv):
            return None, "no terrain at an end of its line and no invert given"
        given = [v is not None for v in (s.invert_up_m, s.invert_dn_m)]
        shape, chart, scale, ke = CULVERT_TYPES["pipe" if pipe else "box"]
        rise_u = span if pipe else units.length(s.height_m)
        spacing = 1.1 * span
        stations = [round(sc + (i - 0.5 * (nb - 1)) * spacing, 2) for i in range(nb)]
        out["culvert"] = {"shape": shape, "chart": chart, "scale": scale, "entrance": ke,
                          "exit": CULVERT_EXIT_LOSS, "rise": rise_u, "span": span,
                          "length": round(cond.polyline_length(line), 2),
                          "n": float(s.manning or 0.013), "inv_up": round(inv[0], 2),
                          "inv_dn": round(inv[1], 2), "barrels": nb, "stations": stations,
                          "inverts_from": " / ".join("run" if g else "terrain" for g in given),
                          # 3.149.0: inverts not surveyed (terrain, or a guessed culvert's)
                          "seat": [bool(out["guess"] or not g) for g in given]}
        cv_ = out["culvert"]
        if (barrel_gis() if gis is None else gis):
            cv_["gis"] = _barrel_lines(A, B, stations, cv_["length"], ground, step, cell)
        blk = units.from_ft(depth_blocked_ft() if blocked_ft is None else blocked_ft)
        if blk > 0:
            cv_["depth_blocked"] = round(min(blk, BLOCKED_MAX_FRAC * rise_u), 3)
            if blk > BLOCKED_MAX_FRAC * rise_u:
                notes.append("depth blocked capped at {:g} x the rise ({:.2f} {u})".format(
                    BLOCKED_MAX_FRAC, cv_["depth_blocked"], u=units.len_name))
        road = road_el[np.abs(st - sc) <= 0.5 * group + step]
        no_fill = len(road) and float(road.min()) < max(inv) + rise_u - tol
        if no_fill and out["guess"] and not bridge and (drop_guess_no_fill() if drop_guess is None
                                                        else drop_guess):
            return None, ("a guessed culvert (size not surveyed) with no road over it in the "
                          "terrain: the road at the crossing ({:.1f} {u}) is below the top of the "
                          "barrel ({:.1f} {u}), so the DEM already carries the water through the "
                          "road and the 2D cells take it ({}=0 keeps it)"
                          .format(float(road.min()), max(inv) + rise_u, DROP_GUESS_NO_FILL_ENV,
                                  u=units.len_name))
        if no_fill:
            notes.append("the road in the terrain at the culvert ({:.1f} {u}) is lower than the "
                         "top of the barrel ({:.1f} {u}): the DEM may be cut through the road "
                         "here, or the size or inverts are off; check the weir and the culvert"
                         .format(float(road.min()), max(inv) + rise_u, u=units.len_name))
        if inv[1] - inv[0] >= units.from_ft(STRUCT_ADVERSE_FT):
            notes.append("adverse culvert: the outlet invert ({:.2f} {u}) is {:.2f} {u} above the "
                         "inlet ({:.2f} {u}) as the run had it (inverts from: {}); kept, the "
                         "headwater side is the first end of the structure line; check the "
                         "inverts in the field"
                         .format(inv[1], inv[1] - inv[0], inv[0], out["culvert"]["inverts_from"],
                                 u=units.len_name))
        out["desc"] = "Culvert {} from the ND Dam Breach Runner".format(label)
    else:
        # the gap floor: the invert at the crest, from the structure's inverts or the lowest
        # ground near each end of its line (the Runner's notch rule)
        near = max(span, 2.0 * step)
        lo, hi = zl[along <= near], zl[along >= total - near]
        inv = [units.length(v) if v is not None else (float(np.nanmin(z)) if np.isfinite(z).any()
                                                       else float("nan"))
               for v, z in zip((s.invert_up_m, s.invert_dn_m), (lo, hi))]
        if not all(math.isfinite(v) for v in inv):
            return None, "no terrain near an end of its line and no invert given"
        floor = inv[0] + (inv[1] - inv[0]) * float(along[k]) / (total or 1.0)
        a, b = sc - 0.5 * group, sc + 0.5 * group
        za, zb = float(np.interp(a, st, el)), float(np.interp(b, st, el))
        mid = (st > a) & (st < b)
        per_part = MAX_WEIR_POINTS // 3
        left = _profile(np.r_[st[st < a], a], np.r_[el[st < a], za], tol, per_part)
        gap = _profile(np.r_[a, st[mid], b], np.minimum(np.r_[za, el[mid], zb], floor), tol,
                       per_part)
        right = _profile(np.r_[b, st[st > b]], np.r_[zb, el[st > b]], tol, per_part)
        weir = []
        for p in left + gap + right:                # vertical walls: two points at a station
            if not weir or p != weir[-1]:
                weir.append(p)
        out["weir"] = weir
        out["gap"] = {"width": group, "floor": round(floor, 2),
                      "inverts_from": " / ".join("run" if v is not None else "terrain"
                                                 for v in (s.invert_up_m, s.invert_dn_m))}
        out["desc"] = "{} {} from the ND Dam Breach Runner (open gap)".format(
            kind.capitalize(), label)
    return out, None


# 3.10.75: the characters a connection name may have. HEC-RAS 6.6 refuses "," and "=" (the
# .g01 record separators) and "/" (DWR-2801 NickReview, 2026-10-24: 57 of 126 connections
# named from OpenStreetMap ids, 'OSM way/254643...', 'OSM node/1185946', stopped the plan with
# "the connection name has fore slashes(/) in it"); the names it took there had only letters,
# digits, spaces and ( ) - . so anything else becomes "_" (as the hand fix there did).
CONN_NAME_MAX = 16
CONN_NAME_BAD = re.compile(r"[^A-Za-z0-9 ()._\-]")


def connection_name_base(text):
    """A structure name as HEC-RAS takes it (no length limit yet): whitespace runs to one space,
    each run of other refused characters ("/", ",", "=", ...) to one "_"."""
    base = re.sub(r"\s+", " ", str(text or "")).strip()
    base = re.sub(r"_+", "_", CONN_NAME_BAD.sub("_", base)).strip(" _")
    return base or "Structure"


def connection_name(text, used):
    """A unique HEC-RAS connection name (at most CONN_NAME_MAX = 16 characters, only those
    CONN_NAME_BAD allows) from a structure name; a name already in `used` (case-insensitive,
    as HEC-RAS compares them) gets " 2", " 3", ... in its last characters. The original stays
    in the connection's "source_name" (README table, layout layer, report)."""
    base = connection_name_base(text)
    taken = {str(u).strip().lower() for u in used}
    nm, i = base[:CONN_NAME_MAX].strip(), 1
    while nm.lower() in taken:
        i += 1
        suffix = " {}".format(i)
        nm = base[:CONN_NAME_MAX - len(suffix)].rstrip() + suffix
    used.add(nm)
    return nm


# Building the model from a run (GDAL / OGR)
ND_LON = (-104.06, -96.55)
ND_LAT = (45.93, 49.01)
# NAD83 / North Dakota North (ft) and South (ft): North Dakota's State Plane is in
# international feet
ND_NORTH_FT, ND_SOUTH_FT = "EPSG:2265", "EPSG:2266"
ND_ZONE_SPLIT_LAT = 47.33     # approximate; the zone line follows county lines

DEFAULTS = {"side_buffer_ft": 1000.0, "end_buffer_ft": 2640.0, "cell_ft": 0.0,
            "target_cells": 100000, "equation": EQ_SWE, "base_flow_cfs": 0.0,
            "terrain_cell": 0.0, "max_terrain_cells": 150e6, "extent_depth_ft": 0.0,
            "manning_n": None, "courant": None,
            # adaptive time step, merged over COURANT_DEFAULTS ({"adaptive": False} = the
            # fixed Computation Interval); its 'max' defaults to the Courant target above
            "time_step": None,
            "structures": True,                 # v3.12.0: the run's culverts and bridges
            # 3.10.56: the culverts and bridges of another run (its dam folder or
            # run_report.json, e.g. the ANUGA run), faces on the connection lines, and the
            # weirs / culvert inverts no lower than their cells
            "structures_from": None, "structure_breaklines": True,
            "drop_dry_structures": False, "structure_cell_fit": True,
            # 3.10.75: a connection line with (almost) no cell faces along it stops the build
            # ('fail'), or is only reported ('warn'); under 90 % is always reported
            "structure_align_check": "fail",
            # TIER 2 fix: how far a rejected inflow point may be walked downstream
            "inflow_search_ft": 3000.0,
            # v3.10.22 (see the constants above build_model's helpers)
            "breach_start": None,               # None: 'time' (sunny day), 'wse' (flood)
            "breach_warmup_hr": BREACH_WARMUP_HR,
            # 3.16.1: 'failure_mode' (HEC Piping, Froehlich 2008) is the default; 'match_plugin'
            # writes Overtopping for the plugin's routed (weir) methods
            "hec_breach_mode": "failure_mode",
            # 3.17.10: keep the run's opening ('fill_missing'); 'overwrite' is opt-in
            "breach_f2008": "fill_missing",
            "warmup_hold": True,                # spillway: hold the pool during the warm-up
            "tolerances": "default",            # or 'tight', or a dict (TOLERANCES keys)
            "mesh_seeds": None,                 # None: NDBREACH_HECRAS_MESH_SEEDS, else 'grid'
            "breaklines": True,                 # dam, breach and channel breaklines (in the points)
            # v3.10.22: the dam line along the crest traced from the DEM ('crest') or the
            # straight line through the dam point across the flow ('straight', the old line);
            # the breach centre along it: breach_at ('auto' = the deepest dam section, 'toe',
            # 'lowest_crest', 'inflow' = the run's inflow point projected, the old rule) or
            # breach_station_ft (from the dam line's first end); dam_line_xy: a dam line of
            # your own (model CRS), which wins over the trace (see hecras_crest)
            "dam_axis": "crest", "breach_at": "auto", "breach_station_ft": None,
            "dam_line_xy": None,
            # 3.10.87: the coordinate system of dam_line_xy when it is not the model's (the
            # export tool's DAM_LINE layer passes its own)
            "dam_line_crs": None,
            # 3.10.76: bands of small cells along roads, rail, structures and breaklines
            # (hecras_bands; None = the NDBREACH_BAND* variables, else hecras_bands.DEFAULTS:
            # on, 3 rows of 20 ft each side, graded 1.5:1, wet area + 500 ft)
            "line_bands": None, "band_cell_ft": None, "band_rows": None, "band_grading": None,
            "band_classes": None, "band_extent": None, "band_wet_pad_ft": None,
            "band_lines": None,
            # 3.10.85: solver / plan settings (hecras_solver.settings: this dict, else the
            # NDBREACH_HECRAS_* variables, else hecras_solver.DEFAULTS)
            "solver": None,
            # 3.116.0: the reservoir inside the 2D area ('2d') or a storage area
            # ('storage_area'); with '2d' its bed is carved to the storage curve where the DEM
            # holds less ('on' | 'auto' | 'off'), as a 'bowl' or 'valley' bed (None: the run's
            # reservoir_bed setting, else the bowl)
            "reservoir": "2d", "reservoir_carve_hec": "on", "reservoir_bed": None,
            # 3.120.0: False leaves the run's run_report.json as it is (a package export)
            "record_run": True,
            # 3.162.0 (Absaraka A3): None = the NDBREACH_HECRAS_* variables, else the defaults.
            # bridge_openings ('on'): an inventory bridge at a guessed culvert's crossing cut
            # into its weir (hecras_bridges; bridge_inventory: point files, else the run's
            # inventory bridges; bridge_match_m 75); corner_cells ('merge' | 'check' | 'off'):
            # the corner cells where two line bands meet (hecras_corners; corner_pit_ft 1.0);
            # domain_extent [xmin, ymin, xmax, ymax] (in domain_extent_crs, else the model's
            # CRS): the 2D area widened to take in that box (off by default; with the solver
            # setting outflow='none' the perimeter is a closed wall: no normal-depth line)
            "bridge_openings": None, "bridge_inventory": None, "bridge_match_m": None,
            "corner_cells": None, "corner_pit_ft": None,
            "domain_extent": None, "domain_extent_crs": None}


DOMAIN_ENV = "NDBREACH_HECRAS_DOMAIN_EXTENT"
DOMAIN_CRS_ENV = "NDBREACH_HECRAS_DOMAIN_EXTENT_CRS"


def domain_extent(o, environ=None):
    """3.162.0: (xmin, ymin, xmax, ymax, crs text or None) of the build option domain_extent (a
    list, or the text 'xmin,ymin,xmax,ymax'), else NDBREACH_HECRAS_DOMAIN_EXTENT; None when
    unset. Raises HecRasModelError on a bad value."""
    env = os.environ if environ is None else environ
    v = (o or {}).get("domain_extent")
    if v in (None, "", []):
        v = env.get(DOMAIN_ENV) or None
    if v is None:
        return None
    if isinstance(v, str):
        v = [t for t in re.split(r"[,;\s]+", v.strip()) if t]
    try:
        x0, y0, x1, y1 = (float(t) for t in v)
    except (TypeError, ValueError):
        raise HecRasModelError("domain_extent must be four numbers xmin, ymin, xmax, ymax "
                               "(got {!r})".format(v))
    if not all(math.isfinite(t) for t in (x0, y0, x1, y1)) or not (x1 > x0 and y1 > y0):
        raise HecRasModelError("domain_extent needs xmin < xmax and ymin < ymax (got {!r})"
                               .format(v))
    crs = (o or {}).get("domain_extent_crs") or env.get(DOMAIN_CRS_ENV) or None
    return (x0, y0, x1, y1, crs)


def _surface_area(g):
    """The area of the polygons in an OGR geometry (0 for points and lines, which an
    intersection of two touching polygons can be)."""
    if g is None:
        return 0.0
    name = g.GetGeometryName()
    if name in ("POLYGON", "MULTIPOLYGON"):
        return float(g.GetArea())
    if name == "GEOMETRYCOLLECTION":
        return sum(_surface_area(g.GetGeometryRef(i)) for i in range(g.GetGeometryCount()))
    return 0.0


def _dam_piece(g, dam_xy):
    """The polygon of an OGR (multi)polygon the mesh keeps (as _rings does for the dam): the one
    holding dam_xy, else the nearest to it, else the largest."""
    polys = [(abs(p.GetArea()), p) for _, _, p in _rings(g)]
    if len(polys) <= 1 or dam_xy is None:
        return polys[0][1] if polys else g
    pt = _point(float(dam_xy[0]), float(dam_xy[1]))
    return min((p for _, p in polys), key=lambda q: q.Distance(pt))


def widen_domain(dom, ext, srs, step, dam_xy=None, simplify=None):
    """3.162.0: the 2D area polygon dom (OGR) united with the box ext (domain_extent, its corners
    taken into the model CRS srs when it has a CRS of its own; sides every step). Returns (the
    new polygon, info). 3.166.0: the mesh keeps only the piece of the area with the dam (dam_xy;
    the largest piece without it), so the box must overlap that piece by more than a cell and
    end up in one polygon with it; a shared corner or edge, or a sliver, left the box in a piece
    of its own and it was silently dropped. Raises HecRasModelError when it does not. Other
    pieces of a multi-piece area are left as they are (the mesh drops them either way). simplify:
    the Douglas-Peucker tolerance the caller applies to the union; applied here, before the
    one-polygon check, because it does not keep topology (a neck thinner than the tolerance can
    vanish and split the box off again)."""
    x0, y0, x1, y1, crs = ext
    ring = np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], float)
    ring = np.asarray(densify(ring, max(float(step), 1e-6), closed=True), float)
    if crs:
        ring = np.asarray(transformer(srs_from(crs), srs)(ring), float)
    box = _polygon([tuple(q) for q in ring])
    if not dom.Intersects(box):
        raise HecRasModelError("domain_extent does not touch the 2D area (the buffered flood "
                               "outline); give a box that overlaps it")
    gx0, gx1, gy0, gy1 = box.GetEnvelope()
    ref = _dam_piece(dom, dam_xy)
    shared_area = _surface_area(ref.Intersection(box))
    cell2 = max(float(step), 1e-6) ** 2
    if shared_area < min(cell2, 0.5 * box.GetArea()):
        raise HecRasModelError(
            "domain_extent only touches the part of the 2D area with the dam (the two overlap by "
            "{:,.0f} square model units; more than one cell, {:,.0f}, is needed), so it would "
            "not join it: the mesh keeps only the part of the area with the dam. Give a box that "
            "overlaps the buffered flood outline there by a few cells.".format(shared_area, cell2))
    tol = float(simplify or 0.0) * 1.01 + 1e-6 * math.sqrt(box.GetArea())
    core_box = box.Buffer(-tol)
    need = _surface_area(core_box)
    if need <= 0.0:
        raise HecRasModelError(
            "domain_extent is too thin to keep: its narrow side is under {:,.0f} model units "
            "(twice the {:,.0f} the mesh outline is simplified by, half a cell), so the mesh "
            "outline can lose it or cut it off from the area with the dam. Give a box at least "
            "a cell wide.".format(2.0 * tol, tol))
    a0 = dom.GetArea()
    new = dom.Union(box)
    if not new.IsValid():
        new = new.Buffer(0)
    if simplify:
        new = new.Simplify(float(simplify))
    joined = _dam_piece(new, dam_xy)
    # Simplify moves an edge by up to its tolerance (a shallow corner where the area's edge
    # meets the box's can go), so the box is held to the part of it further in than that
    # (core_box, above)
    if _surface_area(joined.Intersection(core_box)) < (1.0 - 1e-6) * need:
        raise HecRasModelError(
            "domain_extent and the part of the 2D area with the dam do not make one connected "
            "area; the mesh would keep only that part and drop the box. Give a box that overlaps "
            "the buffered flood outline there.")
    return new, {"box": [round(float(v), 2) for v in (gx0, gy0, gx1, gy1)], "crs": crs,
                 "area_before": round(a0, 1), "area_after": round(new.GetArea(), 1)}


def _ogr():
    from osgeo import gdal, ogr, osr
    return gdal, ogr, osr


def srs_from(text):
    _, _, osr = _ogr()
    s = osr.SpatialReference()
    if s.SetFromUserInput(str(text)) != 0:
        raise HecRasModelError("not a coordinate system: {}".format(str(text)[:80]))
    try:
        s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    except AttributeError:
        pass
    return s


def transformer(src, dst):
    """f(xy array (n, 2)) -> (n, 2) from srs `src` to srs `dst`."""
    _, _, osr = _ogr()
    if src.IsSame(dst):
        return lambda a: np.asarray(a, dtype=float).reshape(-1, 2)
    ct = osr.CoordinateTransformation(src, dst)

    def f(a):
        a = np.asarray(a, dtype=float).reshape(-1, 2)
        if not len(a):
            return a
        r = ct.TransformPoints([(float(x), float(y)) for x, y in a])
        return np.asarray([(p[0], p[1]) for p in r], dtype=float)
    return f


def crs_units(srs):
    """(Units, metres per CRS unit) of a projected CRS; error for a geographic one."""
    if not srs.IsProjected():
        raise HecRasModelError("the HEC-RAS model needs a projected coordinate system "
                               "(feet or metres), not a geographic one")
    u = srs.GetLinearUnits()
    if abs(u - FT) < 1e-6 or abs(u - US_FT) < 1e-6:
        return Units(False), u
    if abs(u - 1.0) < 1e-9:
        return Units(True), u
    raise HecRasModelError("the model coordinate system must be in feet or metres (its unit "
                           "is {} m)".format(u))


def choose_crs(requested, dem_wkt, lonlat, work_wkt):
    """(srs, why). requested > the DEM's CRS when it is in feet > ND State Plane (US ft) for
    a dam in North Dakota > the run's metric CRS."""
    if requested:
        return srs_from(requested), "chosen"
    if dem_wkt:
        s = srs_from(dem_wkt)
        if s.IsProjected() and abs(s.GetLinearUnits() - 1.0) > 1e-6:
            try:
                crs_units(s)
                return s, "the DEM's coordinate system (feet)"
            except HecRasModelError:
                pass
    if lonlat is not None:
        lon, lat = lonlat
        if ND_LON[0] <= lon <= ND_LON[1] and ND_LAT[0] <= lat <= ND_LAT[1]:
            code = ND_NORTH_FT if lat >= ND_ZONE_SPLIT_LAT else ND_SOUTH_FT
            return srs_from(code), ("North Dakota State Plane {} zone, NAD83, international feet "
                                    "({}); "
                                    "the zone is picked by latitude, choose the other one "
                                    "if your county is in it".format(
                                        "North" if code == ND_NORTH_FT else "South", code))
    if work_wkt:
        return srs_from(work_wkt), "the run's model coordinate system (metres)"
    raise HecRasModelError("no coordinate system for the HEC-RAS model: choose one")


def _epsg_text(srs):
    code = srs.GetAuthorityCode(None)
    name = srs.GetAuthorityName(None)
    return "{}:{}".format(name, code) if code and name else srs.GetName()


def _poly_from_mask(mask, x0, y0, cell, srs):
    """OGR (multi)polygon of the True cells of a north-up mask."""
    gdal, ogr, _ = _ogr()
    ny, nx = mask.shape
    ds = gdal.GetDriverByName("MEM").Create("", nx, ny, 1, gdal.GDT_Byte)
    ds.SetGeoTransform((x0, cell, 0.0, y0, 0.0, -cell))
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).WriteArray(mask.astype(np.uint8))
    vds = ogr.GetDriverByName("Memory").CreateDataSource("m")
    lyr = vds.CreateLayer("p", srs, ogr.wkbPolygon)
    lyr.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))
    gdal.Polygonize(ds.GetRasterBand(1), ds.GetRasterBand(1), lyr, 0, [], callback=None)
    out = ogr.Geometry(ogr.wkbMultiPolygon)
    for feat in lyr:
        if feat.GetField(0) == 1:
            out.AddGeometry(feat.GetGeometryRef().Clone())
    return out.UnionCascaded() if out.GetGeometryCount() else None


def _rings(geom):
    """Exterior rings of a (multi)polygon as numpy arrays (not closed), largest first."""
    from osgeo import ogr
    polys = []
    t = ogr.GT_Flatten(geom.GetGeometryType())
    if t == ogr.wkbPolygon:
        polys = [geom]
    elif t in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
        polys = [geom.GetGeometryRef(i) for i in range(geom.GetGeometryCount())
                 if ogr.GT_Flatten(geom.GetGeometryRef(i).GetGeometryType()) == ogr.wkbPolygon]
    out = []
    for p in polys:
        r = p.GetGeometryRef(0)
        a = np.asarray(r.GetPoints(), dtype=float)[:, :2]
        if len(a) > 1 and np.allclose(a[0], a[-1]):
            a = a[:-1]
        out.append((abs(p.GetArea()), a, p))
    out.sort(key=lambda t: -t[0])
    return out


def _reached(wet, x0, ytop, cell, xy):
    """3.10.85: True where a flooded cell of `wet` (north-up, origin x0 / ytop, cell size
    `cell`) is at or next to (8 neighbours) each point of `xy`."""
    ny, nx = wet.shape
    xy = np.asarray(xy, float).reshape(-1, 2)
    c = np.floor((xy[:, 0] - x0) / cell).astype(int)
    r = np.floor((ytop - xy[:, 1]) / cell).astype(int)
    out = np.zeros(len(xy), bool)
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            rr, cc = r + dr, c + dc
            inb = (rr >= 0) & (rr < ny) & (cc >= 0) & (cc < nx)
            out[inb] |= wet[rr[inb], cc[inb]]
    return out


def _polygon(pts):
    from osgeo import ogr
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in pts:
        ring.AddPoint_2D(float(x), float(y))
    ring.AddPoint_2D(float(pts[0][0]), float(pts[0][1]))
    p = ogr.Geometry(ogr.wkbPolygon)
    p.AddGeometry(ring)
    return p


def _line(pts):
    from osgeo import ogr
    g = ogr.Geometry(ogr.wkbLineString)
    for x, y in pts:
        g.AddPoint_2D(float(x), float(y))
    return g


def _point(x, y):
    from osgeo import ogr
    g = ogr.Geometry(ogr.wkbPoint)
    g.AddPoint_2D(float(x), float(y))
    return g


def _warp(path, srs, cell, bounds=None, alg="bilinear", src_nodata=None):
    """A raster in the model CRS on a north-up grid: (array with NaN, x0, ytop)."""
    gdal, _, _ = _ogr()
    from ..damsuite import gdalsafe as GS
    kw = dict(format="MEM", dstSRS=srs.ExportToWkt(), xRes=cell, yRes=cell,
              resampleAlg=alg, dstNodata=-9999.0, outputType=gdal.GDT_Float32,
              multithread=True, targetAlignedPixels=True)
    if bounds is not None:
        kw["outputBounds"] = bounds
    if src_nodata is not None:
        kw["srcNodata"] = src_nodata
    from .warp_opts import no_overviews, no_vshift   # 3.10.43: no source overviews
    # 3.10.89: values as stored (no vertical shift); the caller applies the DEM's unit
    out = GS.checked(gdal.Warp("", path, options=gdal.WarpOptions(
        **no_vshift(gdal, no_overviews(gdal, kw)))), "reprojecting {}".format(path))
    a = out.GetRasterBand(1).ReadAsArray().astype(np.float64)
    a[a == -9999.0] = np.nan
    gt = out.GetGeoTransform()
    return a, gt[0], gt[3]


def _tif_window(path, bounds, srs, max_cells=2000):
    """v3.12.0: the model's terrain GeoTIFF over `bounds` as (array with NaN, x0, ytop, cell),
    read as it is (the terrain HEC-RAS will have, not resampled again) when the window is at
    most `max_cells` across, else warped to a coarser cell."""
    gdal, _, _ = _ogr()
    ds = gdal.Open(path)
    gt = ds.GetGeoTransform()
    cell = abs(gt[1])
    if max(bounds[2] - bounds[0], bounds[3] - bounds[1]) / cell > max_cells:
        ds = None
        scs = max(bounds[2] - bounds[0], bounds[3] - bounds[1]) / max_cells
        a, x0, y0 = _warp(path, srs, scs, bounds=bounds, alg="bilinear")
        return a, x0, y0, scs
    c0 = max(0, int(math.floor((bounds[0] - gt[0]) / cell)))
    c1 = min(ds.RasterXSize, int(math.ceil((bounds[2] - gt[0]) / cell)))
    r0 = max(0, int(math.floor((gt[3] - bounds[3]) / cell)))
    r1 = min(ds.RasterYSize, int(math.ceil((gt[3] - bounds[1]) / cell)))
    if c1 - c0 < 2 or r1 - r0 < 2:
        ds = None
        return np.full((2, 2), np.nan), bounds[0], bounds[3], cell
    b = ds.GetRasterBand(1)
    a = b.ReadAsArray(c0, r0, c1 - c0, r1 - r0).astype(np.float64)
    nd = b.GetNoDataValue()
    if nd is not None:
        a[a == nd] = np.nan
    ds = None
    return a, gt[0] + c0 * cell, gt[3] - r0 * cell, cell


def _sample(a, x0, y0, cell, xy):
    """Bilinear sample of a north-up array at points (NaN outside)."""
    xy = np.asarray(xy, float).reshape(-1, 2)
    fx = (xy[:, 0] - x0) / cell - 0.5
    fy = (y0 - xy[:, 1]) / cell - 0.5
    ny, nx = a.shape
    c0 = np.clip(np.floor(fx).astype(int), 0, nx - 2) if nx > 1 else np.zeros(len(xy), int)
    r0 = np.clip(np.floor(fy).astype(int), 0, ny - 2) if ny > 1 else np.zeros(len(xy), int)
    tx = np.clip(fx - c0, 0, 1)
    ty = np.clip(fy - r0, 0, 1)
    c1 = np.minimum(c0 + 1, nx - 1)
    r1 = np.minimum(r0 + 1, ny - 1)
    v = (a[r0, c0] * (1 - tx) * (1 - ty) + a[r0, c1] * tx * (1 - ty) +
         a[r1, c0] * (1 - tx) * ty + a[r1, c1] * tx * ty)
    # where a corner is NaN, fall back to the nearest cell
    bad = ~np.isfinite(v)
    if bad.any():
        rr = np.clip(np.round(fy).astype(int), 0, ny - 1)
        cc = np.clip(np.round(fx).astype(int), 0, nx - 1)
        v[bad] = a[rr[bad], cc[bad]]
    out = (fx < -0.5) | (fy < -0.5) | (fx > nx - 0.5) | (fy > ny - 0.5)
    v[out] = np.nan
    return v


def _flood_fill(mask, seed_rc):
    """Cells of `mask` 4-connected to the seed (numpy only)."""
    r, c = seed_rc
    reach = np.zeros_like(mask, dtype=bool)
    if not mask[r, c]:
        return reach
    reach[r, c] = True
    while True:
        grown = reach.copy()
        grown[1:, :] |= reach[:-1, :]
        grown[:-1, :] |= reach[1:, :]
        grown[:, 1:] |= reach[:, :-1]
        grown[:, :-1] |= reach[:, 1:]
        grown &= mask
        if (grown == reach).all():
            return reach
        reach = grown


def _z_factor(report, dem_path, warn=None):
    """Metres per DEM elevation unit: the run's record (dem_z_to_m since 3.10.16, else its units
    note), else - a run report older than that - the unit the DEM records, else its CRS's
    linear unit as before 3.10.88 (gdal_io.z_factor_or_guess), with a warning appended to the
    list `warn`. 3.10.89 review round 3: that last case stopped the export, naming a 'DEM
    elevation units' this tool does not have."""
    note = str(report.get("dem_elevation_units") or "").lower()
    if report.get("dem_z_to_m"):
        return float(report["dem_z_to_m"]), report.get("dem_elevation_units") or ""
    if note.startswith("us survey feet"):
        return US_FT, note
    if note.startswith("feet"):
        return FT, note
    if note.startswith("metres"):
        return 1.0, note
    from . import gdal_io
    f, how, why = gdal_io.z_factor_or_guess(
        dem_path, gdal_io.Z_AUTO, "the DEM's unit tag (gdal_edit -units) and export again")
    if why and warn is not None:
        warn.append("The run report records no DEM elevation unit (a run before Runner 3.10.16): "
                    "DEM " + why)
    return f, how


def _work_crs(report, model_dir):
    if report.get("work_crs"):
        return report["work_crs"]
    qa = os.path.join(model_dir, "qa_dam_inflow_and_flow_path.geojson")
    if os.path.exists(qa):
        try:
            with open(qa, encoding="utf-8") as f:
                return json.load(f)["crs"]["properties"]["name"]
        except (KeyError, ValueError, TypeError, OSError):
            pass
    return None


def _flow_path(model_dir):
    qa = os.path.join(model_dir, "qa_dam_inflow_and_flow_path.geojson")
    try:
        with open(qa, encoding="utf-8") as f:
            for ft in json.load(f)["features"]:
                if ft["geometry"]["type"] == "LineString":
                    return np.asarray(ft["geometry"]["coordinates"], dtype=float)
    except (KeyError, ValueError, TypeError, OSError):
        pass
    return None


def _dam_lonlat(dam_folder):
    p = os.path.join(dam_folder, "dam.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        pt = d.get("point") or d.get("location") or {}
        if pt.get("lon") is not None and pt.get("lat") is not None:
            return float(pt["lon"]), float(pt["lat"])
    except (ValueError, OSError, AttributeError, TypeError):
        pass
    return None


def inflow_check(ground_m, top_m, height_m):
    """v3.10.16: why a run's breach inflow point is not below the dam ('' when it is). The
    inflow must sit at least a quarter of the dam height below the top of dam (the Runner's own
    rule is half; a quarter allows for a coarse DEM). Unknown ground is accepted."""
    if ground_m is None or not np.isfinite(ground_m) or not height_m:
        return ""
    if ground_m > top_m - 0.25 * height_m:
        return ("the ground there is {:.1f} ft, {} the {:.1f} ft top of dam".format(
            ground_m / FT, "{:.1f} ft above".format((ground_m - top_m) / FT) if ground_m >= top_m
            else "only {:.1f} ft below".format((top_m - ground_m) / FT), top_m / FT))
    return ""


INFLOW_FAR_FT = 1312.0       # 400 m: the Runner never places the inflow farther from the dam


def inflow_side_problems(dam_xy, inflow_xy, path=None, far=None, unit=""):
    """Why the run's inflow point looks like a dam-point / downstream-side problem: the flow
    line from it runs back over the dam point, the point is behind the dam relative to the
    flow line's direction, or it is farther from the dam point than the Runner ever puts it
    (`far`, model units). [] when none."""
    out = []
    P, Q = np.asarray(dam_xy, float), np.asarray(inflow_xy, float)
    d0 = float(np.hypot(*(Q - P)))
    if far is not None and d0 > far:
        out.append("the inflow point is {:,.0f} {u} from the dam point (the Runner places it "
                   "within {:,.0f} {u})".format(d0, far, u=unit))
    if path is not None and len(path) >= 2 and d0 > 1e-6:
        pa = np.asarray(path, float)
        dmin = float(np.hypot(pa[1:, 0] - P[0], pa[1:, 1] - P[1]).min())
        if dmin < 0.5 * d0:
            out.append("the flow line from the inflow point runs back over the dam point "
                       "({:,.0f} {u} from it)".format(dmin, u=unit))
        seg = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pa, axis=0).T))])
        far_i = int(np.searchsorted(seg, min(seg[-1], 3.0 * d0 + 1e-9)))
        v = pa[min(far_i, len(pa) - 1)] - pa[0]
        if float(np.hypot(*v)) > 1e-6 and float(np.dot(Q - P, v)) < 0:
            out.append("the inflow point is behind the dam relative to the flow line's "
                       "direction")
    return out


def inflow_drop_needed_m(top_m, height_m):
    """The highest ground (m) an inflow point may have: a quarter of the dam height below the
    top of dam (inflow_check)."""
    return float(top_m) - 0.25 * float(height_m)


def _walk_line(pts, start, step):
    """Points every `step` along polyline `pts` downstream of its point nearest `start`, with
    their distance along the line from there: [(xy, dist)]."""
    pts = np.asarray(pts, float)
    if len(pts) < 2:
        return []
    dens = np.asarray(densify([tuple(p) for p in pts], step))
    k = int(np.argmin(np.hypot(dens[:, 0] - start[0], dens[:, 1] - start[1])))
    seg = np.hypot(*np.diff(dens[k:], axis=0).T) if len(dens) - k > 1 else np.zeros(0)
    dist = np.concatenate([[0.0], np.cumsum(seg)])
    return [(dens[k + i], float(dist[i])) for i in range(len(dist))]


def _steepest_descent(start, ground, step, max_dist, n_dirs=16):
    """[(xy, dist)] from `start` downhill on `ground(xy (n,2)) -> z` in steps of `step`
    (looking up to 4 steps away across flats), until max_dist or no lower ground."""
    ang = np.linspace(0.0, 2 * np.pi, n_dirs, endpoint=False)
    unit = np.column_stack([np.cos(ang), np.sin(ang)])
    p = np.asarray(start, float)
    z = float(ground(p[None, :])[0])
    out, dist = [(p, 0.0)], 0.0
    while dist < max_dist and np.isfinite(z):
        moved = False
        for r in (step, 2 * step, 4 * step):
            cand = p + unit * r
            zc = ground(cand)
            if not np.isfinite(zc).any():
                continue
            i = int(np.nanargmin(zc))
            if zc[i] < z - 1e-6:
                p, z, dist, moved = cand[i], float(zc[i]), dist + r, True
                out.append((p, dist))
                break
        if not moved:
            break
    return out


def relocate_inflow(start, ground, need_m, dam_xy, min_off, max_dist, step, path=None,
                    diag=None):
    """TIER 2 fix: an inflow point downstream of a rejected one. Walks from `start` along the
    run's flow path (`path`, the Runner's downstream trace), else down the steepest descent
    of the DEM, to the first point whose ground (m, `ground(xy)`) is at most `need_m` and
    that is at least `min_off` from the dam point (off the embankment), within `max_dist`
    of walking. Returns {'xy', 'dist', 'ground_m', 'how'} or None; `diag` (a dict) gets the
    lowest ground seen off the embankment ('lowest_m', 'lowest_xy', 'lowest_dist')."""
    tries = []
    if path is not None and len(path) > 1:
        tries.append(("the run's downstream flow path", _walk_line(path, start, step)))
    tries.append(("the steepest descent of the DEM", _steepest_descent(start, ground, step,
                                                                        max_dist)))
    P = np.asarray(dam_xy, float)
    for how, cand in tries:
        cand = [(xy, d) for xy, d in cand if d <= max_dist + 1e-9]
        if not cand:
            continue
        z = ground(np.asarray([xy for xy, _ in cand], float))
        for (xy, d), zz in zip(cand, z):
            off = float(np.hypot(*(xy - P))) >= min_off
            if (diag is not None and off and np.isfinite(zz) and
                    zz < diag.get("lowest_m", np.inf)):
                diag.update(lowest_m=float(zz), lowest_xy=[float(v) for v in xy],
                            lowest_dist=float(d))
            if np.isfinite(zz) and zz <= need_m and off:
                return {"xy": np.asarray(xy, float), "dist": float(d), "ground_m": float(zz),
                        "how": how}
    return None


def record_inflow_status(report_path, status, srs, work, units, log=None):
    """TIER 2 fix: the HEC-RAS inflow point (used, moved downstream, rejected or missing) in the
    run's run_report.json as 'hecras_inflow', with the moved point in the run's CRS too.
    3.120.0: nothing when report_path is None."""
    if report_path is None:
        return
    rec = dict(status)
    if rec.get("xy_model") and work is not None:
        rec["xy"] = [round(float(v), 3) for v in transformer(srs, work)([rec["xy_model"]])[0]]
    rec["model_crs"] = _epsg_text(srs)
    rec["model_units"] = units.len_name
    try:
        with open(report_path, encoding="utf-8") as f:
            rep = json.load(f)
        rep["hecras_inflow"] = rec
        tmp = report_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=2, default=str)
        os.replace(tmp, report_path)
    except (OSError, ValueError) as e:
        if log:
            log("Could not record the HEC-RAS inflow point in {}: {}".format(report_path, e))
    return rec


def dam_length_ft(dam, dam_folder=None, override=None):
    """v3.10.16: (dam crest length in ft, where it came from) or (None, ''): the option, the
    run's crest length, else dam.json 'dam_length_ft'."""
    for v, src in ((override, "chosen"),
                   (getattr(dam, "crest_length_ft", None), "the run's crest length")):
        try:
            if v is not None and float(v) > 0:
                return float(v), src
        except (TypeError, ValueError):
            pass
    if dam_folder:
        try:
            with open(os.path.join(dam_folder, "dam.json"), encoding="utf-8") as f:
                v = (json.load(f).get("fields") or {}).get("dam_length_ft")
            if v is not None and float(v) > 0:
                return float(v), "dam.json dam_length_ft"
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    return None, ""


def trim_dam_line(A, B, P, length, min_length=0.0):
    """v3.10.16: the part of the edge A-B that is `length` long, centred on the dam point P
    projected onto it (moved along so it stays on A-B). Returns (A', B', length', note);
    the edge unchanged and note '' when no length is given or it is not shorter."""
    A = np.asarray(A, float)
    B = np.asarray(B, float)
    full = float(np.hypot(*(B - A)))
    if not length or full <= 0 or length >= full:
        return A, B, full, ""
    L = min(full, max(float(length), float(min_length)))
    ab = (B - A) / full
    s = float(np.dot(np.asarray(P, float) - A, ab))
    s = min(max(s, 0.5 * L), full - 0.5 * L)
    A2 = A + ab * (s - 0.5 * L)
    B2 = A + ab * (s + 0.5 * L)
    return A2, B2, L, ("{:,.0f} of the {:,.0f} long edge of the 2D area across the valley, "
                       "centred on the dam point".format(L, full))


def insert_on_ring(ring, pts, tol=None):
    """v3.10.16: the ring (not closed, (n, 2)) with each point inserted as a vertex on the
    segment it lies on (within `tol`, default 1e-6 of the ring's size); a point that is
    already a vertex is not repeated."""
    ring = [tuple(map(float, p)) for p in np.asarray(ring, float)]
    a = np.asarray(ring)
    size = float(np.ptp(a, axis=0).max()) if len(a) else 1.0
    tol = tol if tol is not None else max(size * 1e-6, 1e-6)
    for q in pts:
        q = (float(q[0]), float(q[1]))
        if any(math.hypot(q[0] - p[0], q[1] - p[1]) <= tol for p in ring):
            continue
        n = len(ring)
        best = None
        for i in range(n):
            p0, p1 = ring[i], ring[(i + 1) % n]
            dd = point_segment_distance(np.array([q[0]]), np.array([q[1]]), [p0, p1])[0]
            if best is None or dd < best[0]:
                best = (dd, i)
        if best is not None and best[0] <= max(tol, size * 1e-4):
            ring.insert(best[1] + 1, q)
    return np.asarray(ring, float)


def _dem_value_m(dem_path, srs, xy, z_to_m):
    """v3.10.16: the DEM elevation (m) at a point in the model CRS, or None."""
    try:
        from ..damsuite import gdalsafe as GS
        ds = GS.open_raster(dem_path)
        dsrs = srs_from(ds.GetProjection())
        x, y = transformer(srs, dsrs)([xy])[0]
        gt = ds.GetGeoTransform()
        c = int(math.floor((x - gt[0]) / gt[1]))
        r = int(math.floor((y - gt[3]) / gt[5]))
        if not (0 <= c < ds.RasterXSize and 0 <= r < ds.RasterYSize):
            return None
        b = ds.GetRasterBand(1)
        v = float(b.ReadAsArray(c, r, 1, 1)[0, 0])
        nd = b.GetNoDataValue()
        if (nd is not None and v == nd) or not np.isfinite(v):
            return None
        return v * float(z_to_m)
    except Exception:                       # noqa: BLE001 - a check, never a failure
        return None


# v3.10.17: site checks, breach invert vs the ground below the dam, dam line without a
# recorded length, simulation window (DWR-3161 HEC-RAS test: 36 % volume error)
# A run whose dam point, dam height or storage curve do not fit the terrain gives a HEC-RAS
# model that runs but means nothing (DWR-3161: breach bottom 1816.3 ft connected to cells at
# 1840.5 ft, 4 ft of relief for a 28 ft dam, storage curve to 1816 ft over 201 ac against a
# 30 ac outline with ground no lower than 1840.4 ft). build_model stops with HecRasSiteError
# on a gross mismatch; options={"allow_bad_site": True} or the environment variable
# ALLOW_BAD_SITE=1 builds it anyway and writes the problems into the notes.
ENV_ALLOW_BAD_SITE = "ALLOW_BAD_SITE"
SITE_BREACH_BELOW_TOE_FT = 5.0     # breach bottom more than this below the toe ground: stop
SITE_MIN_RELIEF_FRAC = 0.5         # top of dam - toe ground under half the dam height: stop
SITE_NOTE_RELIEF_FRAC = (0.8, 1.5)  # outside this (but not a stop): a note
STORAGE_STOP_DEPTH_FRAC = 0.25     # top of dam - lowest ground in the outline < 1/4 H: stop
STORAGE_NOTE_DEPTH_FRAC = 0.5      # ... < 1/2 H: a note (LiDAR sees a normal pool's surface)
STORAGE_STOP_AREA_RATIO = 0.2      # outline area / curve area at the top < 0.2: stop
STORAGE_NOTE_AREA_RATIO = (0.5, 2.0)
# dam line when no length is on record: the embankment crest along the 2D area's edge across
# the valley, i.e. where the ground is within max(3 ft, 10 % of H) of the top of dam, walking
# out from the dam point and stepping over gaps up to max(2 cells, DAM_LINE_GAP_FT) (an
# emergency spillway, a low spot), at most DAM_LINE_CAP_FT
DAM_LINE_CAP_FT = 3000.0
DAM_LINE_GAP_FT = 300.0            # stretches off the crest stepped over (spillway, low spot)
# simulation window: (the later of the end of the breach hydrograph and the run's latest
# arrival) + a drain allowance of 25 % of that (at least 2 h), at most SIM_CAP_HR
SIM_CAP_HR = 48.0
SIM_MIN_HR = 6.0
SIM_DRAIN_FRAC = 0.25
SIM_DRAIN_MIN_HR = 2.0
# The site checks guard the breach model (storage area + SA/2D breach + its storage curve).
# options={"site_scope": "hydrograph"} (hecras_engine's hydrograph-inflow plan: dry reservoir,
# no breach, the run's hydrograph on a BC line at the inflow point, which has its own check)
# turns them into notes; "breach" (default) stops on them.
SITE_SCOPES = ("breach", "hydrograph")
HYDRO_END_FRAC = 0.02              # the hydrograph 'ends' when it falls below 2 % of its peak
# v3.10.17: HEC-RAS's breach shape is not the plugin's (README and manifest say so)
BREACH_SHAPE_NOTE = (
    "Breach shape: the plugin's routed breach opens as a trapezoid that deepens from the crest "
    "and widens linearly over the formation time (an orifice phase first only for the "
    "'piping with a pipe phase' method). The HEC-RAS plan's own breach grows along its "
    "'Breach progression' curve (solver setting breach_progression, sine by default: slow "
    "start, fastest half way, slow finish), so 'linear' describes the plugin's routing and "
    "'sine' the HEC-RAS plan. HEC-RAS's 'Piping' failure mode in this plan starts "
    "as a pipe at the piping elevation that grows until the top collapses, then becomes the "
    "trapezoid; 'Overtopping' deepens from the top like the plugin. Expect the HEC-RAS peak and "
    "its timing to differ from the plugin's. Since Runner 3.16.1 the plan defaults to Piping "
    "with Froehlich (2008) values (hec_breach_mode 'failure_mode'); hec_breach_mode "
    "'match_plugin' writes Overtopping for the plugin's routed (weir) methods.")


class HecRasSiteError(HecRasModelError):
    """The run's dam, terrain and storage do not fit together; `problems` lists why."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__(
            "The HEC-RAS model was not built because the dam data do not match the ground: "
            + " ".join("({}) {}".format(i + 1, p) for i, p in enumerate(self.problems))
            + " Check the dam point, top of dam, dam height and storage, then re-run the "
            "Runner. To build the model anyway (for testing only), set {}=1 or the option "
            "allow_bad_site.".format(ENV_ALLOW_BAD_SITE))


def allow_bad_site(options=None, env=None):
    """True when the site checks may be overridden (option or ALLOW_BAD_SITE=1)."""
    if options and options.get("allow_bad_site"):
        return True
    v = str((os.environ if env is None else env).get(ENV_ALLOW_BAD_SITE, "")).strip().lower()
    return v in ("1", "true", "yes", "on")


def breach_site_check(bottom_ft, toe_ft, top_ft, height_ft):
    """The breach and the ground just below the dam. Returns (problems, notes), plain text.
    A problem stops the build: the breach bottom more than SITE_BREACH_BELOW_TOE_FT below the
    toe ground, or the top of dam less than SITE_MIN_RELIEF_FRAC x H above it."""
    problems, notes = [], []
    if toe_ft is None or not np.isfinite(toe_ft) or not height_ft:
        return problems, ["The ground below the dam could not be read; the breach was not "
                          "checked against it."]
    below = toe_ft - bottom_ft
    relief = top_ft - toe_ft
    frac = relief / float(height_ft)
    if below > SITE_BREACH_BELOW_TOE_FT:
        problems.append(
            "The breach bottom ({:.1f} ft) is {:.1f} ft below the ground just downstream of the "
            "dam ({:.1f} ft); HEC-RAS would connect it to cells far above it, the water cannot "
            "drain that low and the volume balance fails.".format(bottom_ft, below, toe_ft))
    if frac < SITE_MIN_RELIEF_FRAC:
        problems.append(
            "The top of dam ({:.1f} ft) is only {:.1f} ft above the ground just downstream of "
            "the dam ({:.1f} ft), {:.0f} % of the {:.1f} ft dam height: the DEM shows no "
            "embankment at the dam point.".format(top_ft, relief, toe_ft, 100 * frac, height_ft))
    elif not (SITE_NOTE_RELIEF_FRAC[0] <= frac <= SITE_NOTE_RELIEF_FRAC[1]):
        notes.append("The top of dam is {:.1f} ft above the ground just downstream of the dam "
                     "({:.0f} % of the {:.1f} ft dam height); check the dam height and the dam "
                     "point.".format(relief, 100 * frac, height_ft))
    return problems, notes


def storage_site_check(curve_min_ft, curve_area_ac, ground_min_ft, outline_area_ac, top_ft,
                       height_ft):
    """The storage curve against the terrain inside the reservoir outline (ground below the top
    of dam reached from just upstream). Returns (problems, notes, stats)."""
    problems, notes = [], []
    stats = {"curve_min_ft": round(float(curve_min_ft), 2),
             "curve_area_top_ac": (round(float(curve_area_ac), 1) if curve_area_ac else None),
             "ground_min_ft": (None if ground_min_ft is None else round(float(ground_min_ft), 2)),
             "outline_area_ac": (None if outline_area_ac is None else
                                 round(float(outline_area_ac), 1))}
    if ground_min_ft is None or not height_ft:
        notes.append("The reservoir is not visible in the DEM below the top of dam; the storage "
                     "curve was not checked against the terrain.")
        return problems, notes, stats
    depth = top_ft - ground_min_ft
    frac = depth / float(height_ft)
    stats["depth_frac"] = round(frac, 3)
    if frac < STORAGE_STOP_DEPTH_FRAC:
        problems.append(
            "Inside the reservoir outline the ground is never lower than {:.1f} ft, only {:.1f} "
            "ft below the top of dam, but the storage curve goes down to {:.1f} ft ({:.1f} ft "
            "dam height): the dam point does not sit at this reservoir.".format(
                ground_min_ft, depth, curve_min_ft, height_ft))
    elif frac < STORAGE_NOTE_DEPTH_FRAC:
        notes.append("The lowest ground inside the reservoir outline is {:.1f} ft, {:.1f} ft "
                     "above the bottom of the storage curve ({:.1f} ft); LiDAR shows a water "
                     "surface there, or the dam data are off.".format(
                         ground_min_ft, ground_min_ft - curve_min_ft, curve_min_ft))
    if curve_area_ac and outline_area_ac is not None:
        ratio = outline_area_ac / float(curve_area_ac)
        stats["area_ratio"] = round(ratio, 3)
        if ratio < STORAGE_STOP_AREA_RATIO:
            problems.append(
                "The ground below the top of dam upstream covers {:.1f} ac, against {:.1f} ac "
                "at the top of the storage curve ({:.0f} %).".format(
                    outline_area_ac, curve_area_ac, 100 * ratio))
        elif not (STORAGE_NOTE_AREA_RATIO[0] <= ratio <= STORAGE_NOTE_AREA_RATIO[1]):
            notes.append("The ground below the top of dam upstream covers {:.1f} ac, against "
                         "{:.1f} ac at the top of the storage curve; check the surface area "
                         "and the top of dam.".format(outline_area_ac, curve_area_ac))
    return problems, notes, stats


def site_gate(problems, allow, notes):
    """Raises HecRasSiteError for `problems` unless `allow`; then they go into `notes`."""
    if not problems:
        return
    if not allow:
        raise HecRasSiteError(problems)
    for p in problems:
        notes.append("SITE CHECK OVERRIDDEN ({}=1 / allow_bad_site): {} The results of this "
                     "model are not meaningful.".format(ENV_ALLOW_BAD_SITE, p))


def crest_segment(st, z, s0, top, tol, gap=0.0):
    """(s_lo, s_hi, ok): the embankment crest along the dam line: the stations around s0 where
    the ground (z) is within `tol` of the top of dam (NaN = unknown, counts as crest), walking
    out from s0 and stepping over stretches up to `gap` long that are not (an emergency
    spillway, a low spot, a road cut); one station more at each end ties it in. ok is False
    when no crest ground lies within `gap` of s0 (then s_lo = s_hi = s0's station)."""
    st = np.asarray(st, float)
    z = np.asarray(z, float)
    n = len(st)
    if n == 0:
        return 0.0, 0.0, False
    inb = ~(np.abs(z - top) > tol)
    k0 = int(np.argmin(np.abs(st - s0)))
    if not inb[k0]:
        cand = np.nonzero(inb & (np.abs(st - st[k0]) <= gap))[0]
        if not len(cand):
            return float(st[k0]), float(st[k0]), False
        k0 = int(cand[np.argmin(np.abs(st[cand] - st[k0]))])
    last = k0
    for i in range(k0 + 1, n):
        if inb[i]:
            last = i
        elif st[i] - st[last] > gap:
            break
    hi = min(last + 1, n - 1)
    last = k0
    for i in range(k0 - 1, -1, -1):
        if inb[i]:
            last = i
        elif st[last] - st[i] > gap:
            break
    lo = max(last - 1, 0)
    return float(st[lo]), float(st[hi]), True


def dam_line_part(A, B, s_lo, s_hi, s0, cap, min_length=0.0):
    """(A', B', length): the stations s_lo..s_hi of the edge A-B, at most `cap` long (centred
    on s0, kept inside s_lo..s_hi) and at least `min_length` (centred on s0, kept on A-B)."""
    A = np.asarray(A, float)
    B = np.asarray(B, float)
    full = float(np.hypot(*(B - A)))
    if full <= 0:
        return A, B, 0.0
    ab = (B - A) / full
    lo, hi = max(0.0, float(s_lo)), min(full, float(s_hi))
    if cap and hi - lo > cap:
        c = min(max(float(s0), lo + 0.5 * cap), hi - 0.5 * cap)
        lo, hi = c - 0.5 * cap, c + 0.5 * cap
    if hi - lo < min_length:
        L = min(full, float(min_length))
        c = min(max(float(s0), 0.5 * L), full - 0.5 * L)
        lo, hi = c - 0.5 * L, c + 0.5 * L
    return A + ab * lo, A + ab * hi, hi - lo


def hydrograph_end_hr(t_s, q, t_ref_s=0.0, frac=HYDRO_END_FRAC):
    """Hours after breach initiation at which the hydrograph has fallen below `frac` of its
    peak for good (its last time when it never does)."""
    t = np.asarray(t_s, float)
    q = np.asarray(q, float)
    if len(t) == 0:
        return 0.0
    pk = float(np.nanmax(q)) if np.isfinite(q).any() else 0.0
    if pk <= 0:
        return max(0.0, (float(t[-1]) - t_ref_s) / 3600.0)
    above = np.nonzero(q >= frac * pk)[0]
    k = int(above[-1]) if len(above) else len(t) - 1
    k = min(k + 1, len(t) - 1)          # the first sample below it
    return max(0.0, (float(t[k]) - t_ref_s) / 3600.0)


def simulation_hours(hydro_end_hr, arrival_hr, formation_hr=0.0, cap=SIM_CAP_HR,
                     minimum=SIM_MIN_HR):
    """(hours, how): the plan's simulation window. The later of the end of the breach
    hydrograph, the run's latest arrival and the breach formation time, plus a drain allowance
    of SIM_DRAIN_FRAC of that (at least SIM_DRAIN_MIN_HR); whole hours, between `minimum` and
    `cap`."""
    base = max(float(hydro_end_hr or 0.0), float(arrival_hr or 0.0), float(formation_hr or 0.0))
    drain = max(SIM_DRAIN_MIN_HR, SIM_DRAIN_FRAC * base)
    want = base + drain
    sim = float(min(max(math.ceil(want - 1e-9), minimum), cap))
    how = ("the later of the end of the breach hydrograph ({:.1f} h) and the run's latest "
           "arrival ({:.1f} h), plus {:.1f} h to drain".format(
               float(hydro_end_hr or 0.0), float(arrival_hr or 0.0), drain))
    if want > cap:
        how += ("; capped at {:g} h (the flood front may not reach the end of the 2D area; set "
                "the option sim_hours to run longer)".format(cap))
    return sim, how


def window_arrival_hr(summary):
    """v3.20.9 (Runner review): (hours, note) - the arrival the simulation window is sized from.
    The run's latest arrival, or, when the Runner marked it a lower bound (area still first wet
    in the last 10% of the LISFLOOD-FP clock: summary latest_arrival_lower_bound /
    lisflood_clock_hr, both from breach initiation), that clock when it is later; note says so
    ('' otherwise)."""
    s = summary or {}
    arr = float(s.get("latest_arrival_hr") or 0.0)
    clock = s.get("lisflood_clock_hr") if s.get("latest_arrival_lower_bound") else None
    if clock is not None and float(clock) > arr:
        return float(clock), ("; the run's latest arrival ({:g} h) is a lower bound, so the "
                              "LISFLOOD-FP clock ({:.1f} h) stands in for it".format(
                                  arr, float(clock)))
    return arr, ""


def cut_breach_channel(tif_path, A, ab, d, s_lo, s_hi, t_max, z_cut, side_slope=None,
                       z_top=None, t_min=0.0):
    """Lowers the terrain GeoTIFF (never raises it) to z_cut in the rectangle from the dam line
    A + ab*s (s_lo..s_hi) downstream (d) for 0..t_max: the breach opening through the
    downstream half of the embankment, so the 2D cells along the breach reach the breach
    bottom. v2d: with side_slope (H:V) and z_top, the sides rise from z_cut at that slope
    beyond s_lo / s_hi up to z_top (the breach's own side slopes), lowered only too; t_min < 0
    starts the cut upstream of the dam line (through the whole embankment), so that the
    interpolated terrain at the dam line is the breach bottom too.
    Returns {'cells', 'area', 'max_cut'} (area in the GeoTIFF's units squared)."""
    gdal, ogr, osr = _ogr()
    ds = gdal.Open(tif_path, gdal.GA_Update)
    gt = ds.GetGeoTransform()
    b = ds.GetRasterBand(1)
    nd = b.GetNoDataValue()
    A = np.asarray(A, float)
    ab = np.asarray(ab, float)
    d = np.asarray(d, float)
    wside = 0.0
    if side_slope and z_top is not None and z_top > z_cut:
        wside = float(side_slope) * (float(z_top) - float(z_cut))
    lo_, hi_ = s_lo - wside, s_hi + wside
    corners = np.array([A + ab * lo_ + d * t_min, A + ab * hi_ + d * t_min,
                        A + ab * hi_ + d * t_max, A + ab * lo_ + d * t_max])
    c0 = max(0, int(math.floor((corners[:, 0].min() - gt[0]) / gt[1])) - 1)
    c1 = min(ds.RasterXSize, int(math.ceil((corners[:, 0].max() - gt[0]) / gt[1])) + 1)
    r0 = max(0, int(math.floor((corners[:, 1].max() - gt[3]) / gt[5])) - 1)
    r1 = min(ds.RasterYSize, int(math.ceil((corners[:, 1].min() - gt[3]) / gt[5])) + 1)
    out = {"cells": 0, "area": 0.0, "max_cut": 0.0}
    if c1 <= c0 or r1 <= r0:
        ds = None
        return out
    a = b.ReadAsArray(c0, r0, c1 - c0, r1 - r0).astype(np.float64)
    xs = gt[0] + (np.arange(c0, c1) + 0.5) * gt[1]
    ys = gt[3] + (np.arange(r0, r1) + 0.5) * gt[5]
    X, Y = np.meshgrid(xs, ys)
    s = (X - A[0]) * ab[0] + (Y - A[1]) * ab[1]
    t = (X - A[0]) * d[0] + (Y - A[1]) * d[1]
    valid = np.isfinite(a)
    if nd is not None:
        valid &= a != nd
    zt = np.full(a.shape, float(z_cut))
    if wside > 0:
        off = np.maximum(s_lo - s, s - s_hi)
        zt = np.where(off > 0, z_cut + off / float(side_slope), z_cut)
    m = (s >= lo_) & (s <= hi_) & (t >= t_min) & (t <= t_max) & valid & (a > zt + 1e-9)
    if m.any():
        out = {"cells": int(m.sum()), "area": float(m.sum() * abs(gt[1] * gt[5])),
               "max_cut": float((a[m] - zt[m]).max())}
        a[m] = zt[m]
        b.WriteArray(a.astype(np.float32), c0, r0)
        b.FlushCache()
    ds = None
    return out


def breach_corner_margin(tcell, sb):
    """v2d: how far the flat breach cut runs past each bottom corner so that the dam-row cell
    centred on the corner (width sb) reaches the invert in HEC-RAS's interpolated terrain: the
    four terrain cells around a point span up to sqrt(2) x tcell across the dam, the corner
    cell reaches sb / 2 inside the corner, plus a quarter terrain cell."""
    return max(0.25 * tcell, math.sqrt(2.0) * tcell - 0.5 * sb + 0.25 * tcell)


# v3.10.22: breach start, spillway, the plugin's hydrograph on HEC-RAS's breach, solver
# tolerances, gmsh computation points
SPILLWAY_KEYS = (("spillway_crest_ft", "spillway_width_ft"),
                 ("emergency_spillway_crest_ft", "emergency_spillway_width_ft"))


def spillway_spec(dam_folder=None, options=None):
    """(crest ft, width ft, centre station ft or None, where from) or None: the options
    spillway_crest_ft / spillway_width_ft (/ spillway_station_ft), else dam.json fields
    spillway_crest_ft + spillway_width_ft (or emergency_spillway_...). The option spillway=False
    leaves it out."""
    o = options or {}
    if o.get("spillway") is False:
        return None
    if o.get("spillway_crest_ft") is not None and o.get("spillway_width_ft") is not None:
        return (float(o["spillway_crest_ft"]), float(o["spillway_width_ft"]),
                None if o.get("spillway_station_ft") is None else float(o["spillway_station_ft"]),
                "chosen")
    if dam_folder:
        try:
            with open(os.path.join(dam_folder, "dam.json"), encoding="utf-8") as f:
                fl = json.load(f).get("fields") or {}
        except (OSError, ValueError, AttributeError):
            fl = {}
        for kc, kw in SPILLWAY_KEYS:
            try:
                c, w = fl.get(kc), fl.get(kw)
                if c is not None and w is not None and float(w) > 0:
                    st = fl.get("spillway_station_ft")
                    return (float(c), float(w), None if st is None else float(st),
                            "dam.json {} / {}".format(kc, kw))
            except (TypeError, ValueError):
                pass
    return None


def spillway_stations(dam_len, width, breach_lo, breach_hi, station=None, margin=0.0):
    """(s1, s2) of a spillway `width` wide on the dam line (stations from its left end):
    centred on `station` when given, else at the end of the line farther from the breach
    (breach_lo..breach_hi, its top width), `margin` in from the end. (None, reason) when it
    does not fit without touching the breach."""
    width, dam_len = float(width), float(dam_len)
    if width <= 0:
        return None, "the spillway width is not above 0"
    if station is not None:
        s1, s2 = float(station) - 0.5 * width, float(station) + 0.5 * width
    elif (dam_len - breach_hi) >= breach_lo:
        s2 = dam_len - margin
        s1 = s2 - width
    else:
        s1 = margin
        s2 = s1 + width
    if s1 < 0 or s2 > dam_len:
        return None, ("the spillway ({:.0f} wide) does not fit on the {:.0f} dam line"
                      .format(width, dam_len))
    if s2 > breach_lo and s1 < breach_hi:
        return None, ("the spillway (stations {:.0f} to {:.0f}) would overlap the breach "
                      "({:.0f} to {:.0f})".format(s1, s2, breach_lo, breach_hi))
    return (s1, s2), ""


def add_spillway_notch(weir, s1, s2, crest, wall=0.25):
    """The weir profile [(station, elevation)] with a notch at `crest` from s1 to s2 (the
    profile elsewhere unchanged; `wall` sets how steep its sides are)."""
    st = np.array([a for a, _ in weir], float)
    el = np.array([b for _, b in weir], float)
    out = [(a, b) for a, b in weir if a < s1 - wall - 1e-9]
    lo = max(s1 - wall, 0.0)
    # M20: only add the upstream interpolated-ground point when it is a distinct station below s1.
    # When the spillway sits flush with the left end of the dam line (s1 - wall clamps to 0 and
    # round(s1,2)==0.00), lo rounds to s1, so the old unconditional append + the strictly-
    # increasing dedup dropped the notch's upstream wall (s1, crest) and HEC-RAS got a one-sided
    # ramp instead of the rectangular notch spill_info / the README declare. (A flush notch has no
    # upstream wall, exactly as the right-end case has no downstream wall.)
    if round(lo, 2) < round(s1, 2):
        out.append((round(lo, 2), round(float(np.interp(lo, st, el)), 2)))
    out += [(round(s1, 2), round(float(crest), 2)), (round(s2, 2), round(float(crest), 2))]
    hi = min(s2 + wall, float(st[-1]))
    out.append((round(hi, 2), round(float(np.interp(hi, st, el)), 2)))
    out += [(a, b) for a, b in weir if a > s2 + wall + 1e-9]
    clean = []
    for a, b in out:
        if clean and a <= clean[-1][0] + 1e-9:
            continue
        clean.append((a, b))
    return clean


def weir_flow(coef, width, head):
    """Q = C L H^1.5 (project units; 0 for no head)."""
    return float(coef) * float(width) * max(float(head), 0.0) ** 1.5


def warmup_inflow(sim_hours, start_hr, hold, base=0.0, step_min=SPILLWAY_INTERVAL_MIN):
    """(interval label, values): `hold` + base until the breach starts (it keeps the pool at
    its starting level while the spillway runs), then the base flow only."""
    dt = step_min / 60.0
    n = int(math.ceil(float(sim_hours) / dt)) + 2
    t = np.arange(n) * dt
    q = np.where(t <= float(start_hr) + 1e-9, float(hold) + float(base), float(base))
    return hecras.ras_interval_label(step_min), [round(float(v), 2) for v in q]


def plugin_reference(dam, params, bvals, units, start_hr=0.0):
    """The plugin's own breach routing (breach.routed_hydrograph) on HEC-RAS's breach: the
    bottom elevation, bottom width, side slopes and formation time of this plan (the bottom
    may have been raised to the toe ground), so the HEC-RAS breach flow can be compared with
    like. Returns a dict (t_hr from the breach start, q_cfs, peak, times) or None."""
    method = str(params.get("method") or "")
    if method not in brmod.ROUTED_METHODS:
        return None
    import dataclasses
    bottom_ft = float(bvals["bottom_elev"]) * units.L / FT
    z = float(bvals["left_slope"])
    hb_ft = float(dam.top_of_dam_ft) - bottom_ft
    avg_w = float(bvals["bottom_width"]) * units.L / FT + z * hb_ft
    d2 = dataclasses.replace(dam, breach_bottom_ft=bottom_ft)
    ov = brmod.BreachOverrides(avg_width_ft=avg_w, formation_hr=float(bvals["formation_hr"]),
                               side_slope_h=z)
    hy = brmod.routed_hydrograph(d2, method, ov)
    t_hr = np.asarray(hy.t_s, float) / 3600.0
    q = np.asarray(hy.q_cms, float) / CFS
    k = int(np.argmax(q))
    return {"method": method, "bottom_ft": round(bottom_ft, 2), "avg_width_ft": round(avg_w, 1),
            "side_slope": z, "formation_hr": float(bvals["formation_hr"]),
            "peak_cfs": round(float(q[k]), 1), "peak_hr_after_breach": round(float(t_hr[k]), 3),
            "peak_hr_in_plan": round(float(t_hr[k]) + float(start_hr), 3),
            "volume_acft": round(float(hy.volume_m3) / ACFT, 1),
            "run_peak_cfs": params.get("peak_cfs"), "start_hr": float(start_hr),
            "t_hr": t_hr, "q_cfs": q}


def record_run_report(report_path, key, value, log=None):
    """v3.10.22: one entry of the run's run_report.json (written atomically). 3.120.0: nothing
    when report_path is None (a package export leaves the source run as it is)."""
    if report_path is None:
        return
    try:
        with open(report_path, encoding="utf-8") as f:
            rep = json.load(f)
        rep[key] = value
        tmp = report_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=2, default=str)
        os.replace(tmp, report_path)
    except (OSError, ValueError) as e:
        if log:
            log("Could not record {} in {}: {}".format(key, report_path, e))


def dam_axis_of(options=None):
    """v3.10.22: 'crest' (default) or 'straight' from the option dam_axis."""
    from . import hecras_crest as hcrest
    v = (options or {}).get("dam_axis")
    v = "crest" if v in (None, "") else str(v).strip().lower()
    if v not in hcrest.DAM_AXES:
        raise HecRasModelError("dam_axis must be one of {} (got {!r})".format(
            ", ".join(hcrest.DAM_AXES), v))
    return v


def _dam_axis_rows(ax, L):
    """README rows for the dam line along the crest (or why it is straight)."""
    if not ax:
        return []
    if ax.get("used") != "crest":
        return ["| Dam line along the crest | not used | {} |".format(
            "the trace failed: " + ax["why"] + " (the straight line is used)" if ax.get("why")
            else "dam_axis='straight' (the straight line across the flow)")]
    return ["| Breach location | station {:,.1f} {} | {}; the crest there runs {:.0f} degrees "
            "off the straight line; the breach is cut at right angles to the crest (toward "
            "bearing {:.0f}) |".format(ax.get("final_breach_station", ax.get("breach_station", 0)),
                                       L, ax.get("breach_how", ""), ax.get("skew_deg") or 0.0,
                                       (ax.get("breach_frame") or {}).get(
                                           "downstream_bearing_deg",
                                           ax.get("downstream_bearing_deg") or 0.0))]


# 3.20.11: the label of a dam line the Runner's dam point check found on the DEM (it is used
# as a given line, but never called "your dam line": core/dam_point_check.FOUND_LINE_SOURCE)
FOUND_LINE_SOURCE = "dam line found on the DEM (dam point check)"
USER_LINE_SOURCES = ("your dam line", FOUND_LINE_SOURCE)


def report_line_source(report):
    """The label of the run report's crest_line_xy in the HEC-RAS model: the found line's own
    label (report crest_line_source, 3.20.11), else "your dam line"."""
    if (report or {}).get("crest_line_source") == FOUND_LINE_SOURCE:
        return FOUND_LINE_SOURCE
    return "your dam line"


def crest_dam_line(dem_path, srs, zf, units, dam, params, P, d, n_left, cell, tcell, o,
                   user_line=None, inflow_m=None, dam_folder=None, wet_xy=None, wet_cell=None,
                   user_line_source="your dam line"):
    """v3.10.22: the dam line along the embankment crest (model units, from A, the left end
    looking downstream, to B), the breach centre along it and how both were found. A user's
    dam line (user_line, model CRS) wins over the trace. Raises hecras_crest.CrestTraceError
    when the crest cannot be traced (build_model then uses the straight line).

    3.10.87: the old rule (hecras_crest.trace with relax=False: the highest ridge across the
    direction to the run's inflow point, at the top of dam on record) decides wherever it finds
    a crest, and its line is used as it was. Only where it finds none, only with the run's
    flooded area (wet_xy, the centres of its flooded cells, wet_cell wide) and only on a DEM
    whose cell is no coarser than the crest width on record, a line off that rule is tried -
    the crest at the DEM's level off the record or the dam point's own ridge
    (trace's relaxed paths), else from crest-high ground nearby that the ground climbs to from
    the dam point (hecras_crest.snap, within the toe distance plus half the crest width) - and
    used only with positive evidence that it is the dam (hecras_crest.evidence: near the dam
    point, the ground climbing to it, the flood below it and the valley's flow square to it,
    the pool behind it, no other embankment at any level beside, across, at the ends of it or
    between it and the pool or the flood - its scans on a wider read of the DEM, this window
    inside it -, not a part of the embankment). Otherwise the old rule's error is raised,
    saying what was tried."""
    from . import hecras_crest as hc
    axis = -np.asarray(n_left, float)                  # A -> B
    ft = units.from_ft(1.0)
    top_u = units.from_ft(dam.top_of_dam_ft)
    H = units.from_ft(dam.dam_height_ft)
    cw = units.from_ft(dam.crest_width_ft or 20.0)
    toe = units.from_ft((dam.ds_slope_h or 3.0) * dam.dam_height_ft +
                        0.5 * (dam.crest_width_ft or 20.0))
    want_ft, want_src = dam_length_ft(dam, dam_folder, o.get("dam_length_ft"))
    cap_ft = float(o.get("max_dam_line_ft") or DAM_LINE_CAP_FT)
    max_len = units.from_ft(want_ft) if want_ft else units.from_ft(cap_ft)
    step = max(float(tcell), units.from_ft(5.0))
    pad = max_len + 2.0 * toe + 4.0 * step + cell
    while (2 * pad / step) ** 2 > 6e6:
        step *= 1.5
    b = (P[0] - pad, P[1] - pad, P[0] + pad, P[1] + pad)
    za, zx0, zy0 = _warp(dem_path, srs, step, bounds=b, alg="bilinear")
    za = za * float(zf) / units.L

    def sample(xy, za=za, zx0=zx0, zy0=zy0, c=step):
        return _sample(za, zx0, zy0, c, xy)

    gap = max(2.0 * cell, units.from_ft(DAM_LINE_GAP_FT))
    rec = {"asked": "crest", "step": round(step, 2), "dam_length": round(max_len, 1),
           "dam_length_source": want_src or "the cap max_dam_line_ft ({:g} ft)".format(cap_ft),
           "dam_length_on_record": bool(want_ft)}
    if user_line is not None and len(user_line) >= 2:
        line = np.asarray(user_line, float).reshape(-1, 2)
        if (line[-1] - line[0]) @ axis < 0:
            line = line[::-1]
        line = hc.min_spacing(line, 0.5 * cell)
        rec.update(source=user_line_source or "your dam line", raw_points=int(len(user_line)))
        p0 = line[int(np.argmin(np.hypot(*(line - P).T)))]
    else:
        try:
            tr = hc.trace(sample, P, axis, top_u, H, step, toe, max_len, gap, ft=ft,
                          relax=False)
        except hc.CrestTraceError as e0:
            if wet_xy is None:
                raise
            far_ = {}
            # the DEM over a wider area, for the scans of a line off the old rule: the flow path
            # below it (1.5 line lengths downstream) and the scans back to the pool (DWR #195
            # audit round 4: max(1,500 ft, 1.5 line lengths) upstream and as far again for
            # another embankment, past the window read above) - the window's own samples inside
            # it, this read's outside; no data beyond far_box is outside the read, not the
            # DEM's edge
            h_ = pad + max(units.from_ft(hc.VALLEY_MIN_FT), 2.0 * max(
                units.from_ft(hc.UPSTREAM_SCAN_FT), 1.5 * max_len)) + 4.0 * toe
            far_box = (P[0] - h_, P[1] - h_, P[0] + h_, P[1] + h_)
            win = (b[0] + step, b[1] + step, b[2] - step, b[3] - step)

            def far(xy):
                if "f" not in far_:
                    fc = max(step, 2.0 * h_ / 2400.0)
                    fa, fx0, fy0 = _warp(dem_path, srs, fc, alg="bilinear", bounds=far_box)
                    fa = fa * float(zf) / units.L
                    far_["f"] = (lambda q, fa=fa, fx0=fx0, fy0=fy0, fc=fc:
                                 _sample(fa, fx0, fy0, fc, q))
                q = np.asarray(xy, float).reshape(-1, 2)
                inw = (q[:, 0] >= win[0]) & (q[:, 0] <= win[2]) & (q[:, 1] >= win[1]) & \
                    (q[:, 1] <= win[3])
                z = np.full(len(q), np.nan)
                if inw.any():
                    z[inw] = sample(q[inw])
                if not inw.all():
                    z[~inw] = far_["f"](q[~inw])
                return z

            def inside(xy):
                # the DEM's footprint: no data inside it is a pool (or a gap) left out of it
                if "i" not in far_:
                    far_["i"] = _dem_footprint(dem_path, srs)
                return hc.inside_polygon(far_["i"], xy)
            return _crest_off_rule(hc, e0, sample, rec, units, dam, params, o, P, d, axis,
                                   cell, step, toe, cw, top_u, H, max_len, gap, ft, wet_xy,
                                   float(wet_cell or cell), inflow_m, far, inside, far_box,
                                   max_len if want_ft else None)
        line = hc.tidy(tr["line"], step, cell, keep_len=max_len, centre=tr["p0"])
        p0 = tr["p0"]
        rec.update(source="traced from the DEM", raw_points=int(len(tr["line"])),
                   raw_length=round(float(hc.cumlen(tr["line"])[-1]), 1),
                   snap=round(tr["snap"], 2), tol=round(tr["tol"], 2), prom=round(tr["prom"], 2),
                   top_offset=0.0,
                   ends={k: {"stop": v[0], "walked": round(v[1], 1)} for k, v in tr["ends"].items()},
                   raw_line=[[round(float(x), 2), round(float(y), 2)] for x, y in tr["line"]])
    return _crest_breach(hc, line, sample, rec, units, dam, params, o, cell, toe, top_u, top_u,
                         H, step, axis, inflow_m, p0)


OFF_RULE_HOW = {
    "datum": "at the DEM's crest level, {off:.1f} {u} {dir} the top of dam on record (another "
             "vertical datum, or another embankment: a road beside the dam)",
    "own": "along the ridge the dam point is on, at the top of dam on record (a higher ridge "
           "lies across the direction to the run's inflow point there)",
    "snap": "from crest-high ground {q:,.0f} {u} from the dam point that the ground climbs to "
            "from it (no crest lies across the direction to the run's inflow point there)"}


def off_rule_angle_text(rec, u=""):
    """3.10.87 (DWR #195 audit round 4): the WARNING's angle of a dam line off the old rule -
    at the breach, to the run's flow at the valley's scale (evidence's flow_angle_deg: the
    direction from the dam point to the centroid of the run's flooded area), and, when the two
    disagree by more than 15 degrees, to the flooded area near the line (flow_angle_local_deg:
    from its middle, within the evidence's valley radius)."""
    fa = float(rec.get("flow_angle_deg") or 0.0)
    fl = float(rec.get("flow_angle_local_deg") or 0.0)
    txt = ("runs {:.0f} degrees off square to the run's flow at the valley's scale (the "
           "direction from the dam point to the centroid of the run's flooded area)".format(fa))
    if abs(fa - fl) > 15.0:
        radius = float(((rec.get("evidence") or {}).get("valley") or {}).get("radius") or 0.0)
        txt += ("; to the flooded area within {:,.0f} {} of its middle it runs {:.0f} degrees "
                "off square - the two disagree, so check which way the flow crosses it".format(
                    radius, u, fl))
    return txt


def _dem_footprint(dem_path, srs, n=32):
    """3.10.87: the outline of a DEM's grid (its extent, n points a side) in the model CRS."""
    from ..damsuite import gdalsafe as GS
    ds = GS.open_raster(dem_path)
    gt, nx, ny, wkt = ds.GetGeoTransform(), ds.RasterXSize, ds.RasterYSize, ds.GetProjection()
    ds = None
    u = np.linspace(0.0, 1.0, n, endpoint=False)
    px = np.concatenate([u * nx, np.full(n, nx), (1 - u) * nx, np.zeros(n)])
    py = np.concatenate([np.zeros(n), u * ny, np.full(n, ny), (1 - u) * ny])
    pts = np.column_stack([gt[0] + px * gt[1] + py * gt[2], gt[3] + px * gt[4] + py * gt[5]])
    return transformer(srs_from(wkt), srs)(pts) if wkt else pts


def _crest_off_rule(hc, e0, sample, rec, units, dam, params, o, P, d, axis, cell, step, toe,
                    cw, top_u, H, max_len, gap, ft, wet_xy, wet_cell, inflow_m, far=None,
                    inside=None, far_box=None, rec_len=None):
    """crest_dam_line, where the old rule found no crest (e0): the lines off it - the dam
    point's own trace with trace's relaxed paths, then a start from crest-high ground nearby
    (snap) - each used only with hecras_crest.evidence (far: the DEM over a wider area, for its
    scans, far_box its bounds; inside: the DEM's footprint; rec_len: the crest length on
    record) and with a clear deepest section. Raises CrestTraceError with e0's message and what
    was tried when none is."""
    P = np.asarray(P, float)
    if str(o.get("breach_at") or "auto").strip().lower() not in hc.BREACH_AT:
        # an option that is not valid: the old rule's error and so its fallback, as before
        # 3.10.87 (the straight line does not use the option; a traced one stops on it)
        raise e0
    if step > cw + 1e-6:
        # a DEM coarser than the crest cannot place it to within half its width: the crest
        # it shows off the record, or away from the dam point, is not evidence enough
        raise hc.CrestTraceError(
            "{}; no line off that rule was tried: the DEM's cell ({:,.1f} {u}) is coarser than "
            "the crest width on record ({:,.1f} {u})".format(e0, step, cw, u=units.len_name),
            on_ridge=e0.on_ridge)
    zP = float(sample(P[None, :])[0])
    va = hc.valley_axis(wet_xy, P)
    cands, tried, snap_tried, on_ridge = [], [], None, False
    try:
        tr = hc.trace(sample, P, axis, top_u, H, step, toe, max_len, gap, ft=ft, crest_w=cw,
                      dam_ground=zP)
        cands.append((tr, axis, None))
    except hc.CrestTraceError as e1:
        on_ridge = e1.on_ridge
    if on_ridge:
        tried.append("the dam point is on or beside a crest the trace did not follow (a ridge "
                     "or a level top off the record's level, or one at it that is no clear "
                     "crest), so no start from other high ground nearby was tried")
    else:
        reach = toe + 0.5 * cw + 0.5 * step
        sn = hc.snap(sample, P, top_u, max(units.from_ft(3.0), 0.1 * H), reach,
                     max(2.0 * toe, units.from_ft(150.0)), step,
                     allow=max(hc.DATUM_MIN_FT * ft, hc.DATUM_FRAC * H),
                     prom=max(hc.PROM_MIN_FT * ft, hc.PROM_FRAC * H))
        if sn is None:
            if not cands:
                tried.append("no crest-high ground that the ground climbs to from the dam point "
                             "within {:,.0f} {} (about the toe distance plus half the crest "
                             "width) to start from".format(reach, units.len_name))
                snap_tried = {"found": False, "within": round(reach, 1)}
        else:
            Q, t = sn
            if float(hc.left_normal(t) @ np.asarray(d, float)) < 0:
                t = -t
            snapped = {"from": [round(float(v), 2) for v in P],
                       "to": [round(float(v), 2) for v in Q],
                       "distance": round(float(np.hypot(*(Q - P))), 1),
                       "turn_deg": round(hc.angle_deg(t, axis), 1)}
            try:
                tr = hc.trace(sample, Q, t, top_u, H, step, toe, max_len, gap, ft=ft, crest_w=cw,
                              start_within=toe, dam_ground=zP)
                cands.append((tr, t, snapped))
            except hc.CrestTraceError as e2:
                why = "a start from crest-high ground {:,.0f} {} away was tried: {}".format(
                    snapped["distance"], units.len_name, e2)
                tried.append(why)
                snap_tried = dict(snapped, why=str(e2))
    for tr, ax_, snapped in cands:
        kind = "snap" if snapped else tr["how"] or "datum"
        line = hc.tidy(tr["line"], step, cell, keep_len=max_len, centre=tr["p0"])
        r_ = dict(rec, source="traced from the DEM", raw_points=int(len(tr["line"])),
                  raw_length=round(float(hc.cumlen(tr["line"])[-1]), 1),
                  snap=round(tr["snap"], 2), tol=round(tr["tol"], 2),
                  prom=round(tr["prom"], 2), top_offset=round(tr["top_offset"], 2),
                  ends={k: {"stop": v[0], "walked": round(v[1], 1)}
                        for k, v in tr["ends"].items()},
                  raw_line=[[round(float(x), 2), round(float(y), 2)] for x, y in tr["line"]],
                  off_rule=kind, off_rule_how=tr["how"] or None)
        if snapped:
            r_.update(snapped_from=snapped["from"], snapped_to=snapped["to"],
                      snap_distance=snapped["distance"], snap_turn_deg=snapped["turn_deg"])
        what = ("a start from crest-high ground {:,.0f} {} away".format(
            snapped["distance"], units.len_name) if snapped else
            "the crest {}".format("at the DEM's level ({:+.1f} {} off the record)".format(
                tr["top_offset"], units.len_name) if tr["how"] == "datum" else
                "on the dam point's own ridge"))
        try:
            line2, sc, r_ = _crest_breach(hc, line, sample, r_, units, dam, params, o, cell, toe,
                                          top_u, float(tr["top_used"]), H, step, ax_, inflow_m,
                                          tr["p0"], clear=True)
        except hc.CrestTraceError as e3:
            tried.append("{} was tried: {}".format(what, e3))
            if snapped:
                snap_tried = dict(snapped, why=str(e3))
            continue
        ok, ev = hc.evidence(line2, sc, sample, P, top_u, float(tr["top_used"]), tr["tol"],
                             tr["prom"], H, toe, cw, step, ft=ft, wet_xy=wet_xy,
                             wet_cell=wet_cell, far=far, inside=inside, far_box=far_box,
                             valley=va, rec_len=rec_len, raw=tr["line"])
        r_["evidence"] = ev
        if not ok:
            tried.append("{} was tried: the line it gives is not clearly the dam ({})".format(
                what, ev["why"]))
            if snapped:
                snap_tried = dict(snapped, why=ev["why"])
            continue
        r_.update(dam_point_to_line=ev["dam_point_to_line"],
                  flow_angle_deg=ev["flow_angle_deg"],
                  flow_angle_local_deg=ev["flow_angle_local_deg"],
                  flow_path_angle_deg=ev["flow_path_angle_deg"], off_rule_reason=str(e0))
        if snapped:
            r_.update(snap_reason=str(e0))
        return line2, sc, r_
    raise hc.CrestTraceError("; ".join([str(e0)] + tried), on_ridge=on_ridge,
                             snap_tried=snap_tried)


def _crest_breach(hc, line, sample, rec, units, dam, params, o, cell, toe, top_u, top_pick, H,
                  step, axis, inflow_m, p0, clear=False):
    """crest_dam_line: the breach centre along the dam line, the line made straight across the
    breach, and the record. 3.10.87: the breach is looked for where the crest is within the
    tolerance of the top of dam on record or of `top_pick`, the level the crest was traced at
    (the record for a dam line of your own), or in between; the breach and weir elevations keep
    the record. clear (a line off the old rule, with the breach at its deepest section): that
    section must be clear - the ground at the toe anywhere farther along the line than the
    breach's top width at least max(1 ft, 4 % of H) higher than the lowest - else
    CrestTraceError (two lows about as deep: where the breach goes is not clear on this
    line)."""
    L = float(hc.cumlen(line)[-1])
    if L < 2.0 * cell:
        raise hc.CrestTraceError("the dam line along the crest is only {:,.0f} {} long".format(
            L, units.len_name))
    pb = breach_values(dam, params, units, 0.0)[0]
    half_b = 0.5 * float(pb["bottom_width"])
    half_t = half_b + float(pb["left_slope"]) * max(0.0, top_u - float(pb["bottom_elev"]))
    tol = max(units.from_ft(3.0), 0.1 * H)
    method = str(o.get("breach_at") or "auto").strip().lower()
    if method not in hc.BREACH_AT:
        raise HecRasModelError("breach_at must be one of {} (got {!r})".format(
            ", ".join(hc.BREACH_AT), method))
    detail = {}
    if o.get("breach_station_ft") is not None:
        sc = min(max(units.from_ft(float(o["breach_station_ft"])), 0.0), L)
        how, method = "chosen (breach_station_ft)", "station"
    elif method == "inflow" and inflow_m is not None:
        sc = hc.station_of(line, inflow_m)
        how = "the run's breach inflow point projected onto the dam line"
    else:
        if method == "inflow":
            method = "auto"
        # 3.10.87: the embankment part of the line is where the crest is within the tolerance
        # of the top of dam on record or of the level the crest was traced at, or in between
        # (a crest traced at the DEM's level off the record keeps its deepest section, not only
        # its low spots at the record's level: a spillway notch)
        lo_, hi_ = min(top_u, top_pick), max(top_u, top_pick)
        sc, how, detail = hc.pick_breach(line, sample, toe, cell, half_b, half_t,
                                         0.5 * (lo_ + hi_), tol + 0.5 * (hi_ - lo_), method, step,
                                         apart=2.0 * half_t if clear else None,
                                         gain=units.from_ft(hc.FAN_GAIN))
        detail = dict(detail, crest_level_used=round(float(top_pick), 2),
                      crest_band=[round(float(lo_ - tol), 2), round(float(hi_ + tol), 2)])
        if clear and "toe_low" in detail:
            nxt = detail.get("toe_ground_apart")
            need = max(units.from_ft(1.0), 0.04 * H)
            if nxt is not None and nxt - detail["toe_low"] < need:
                raise hc.CrestTraceError(
                    "its deepest section is not clear: the ground at its toe {:,.0f} {u} along "
                    "it from the lowest ({:.2f}) is {:.2f}, within {:.1f} {u} of it".format(
                        detail["toe_ground_apart_distance"], detail["toe_low"], nxt, need,
                        u=units.len_name))
    bxy = hc.point_at(line, sc)
    # straight across the breach (its top width plus half a cell each side), so that the
    # breach is a rectangle in the crest's own frame there
    hw = half_t + 0.5 * cell
    s0, s1 = sc - hw, sc + hw
    cv = hc.cumlen(line)
    # a vertex just outside the span becomes its end (no sliver segment beside the breach)
    near0 = [c for c in cv[1:-1] if s0 - 0.5 * cell < c <= s0]
    near1 = [c for c in cv[1:-1] if s1 <= c < s1 + 0.5 * cell]
    s0 = min(near0) if near0 else s0
    s1 = max(near1) if near1 else s1
    line2 = hc.straighten(line, s0, s1)
    ins = [i for i, q in enumerate(line2) if min(np.hypot(*(q - hc.point_at(line, s0))),
                                                  np.hypot(*(q - hc.point_at(line, s1)))) < 1e-6]
    line2 = hc.min_spacing(line2, 0.5 * cell, keep=ins)
    if not hc.monotonic(line2, axis):
        raise hc.CrestTraceError("the dam line along the crest turns back across the valley "
                                 "(it does not advance from one end to the other)")
    sc = hc.station_of(line2, bxy)
    span_xy = (hc.point_at(line, s0), hc.point_at(line, s1))
    rec["straight_span"] = [round(hc.station_of(line2, q), 1) for q in span_xy]
    t_b = hc.tangent_at(line2, sc)
    skew = hc.angle_deg(t_b, axis)
    rec.update(used="crest", line=[[round(float(x), 2), round(float(y), 2)] for x, y in line2],
               vertices=int(len(line2)), length=round(float(hc.cumlen(line2)[-1]), 1),
               breach_station=round(sc, 1), breach_xy=[round(float(v), 2) for v in bxy],
               breach_how=how, breach_method=method, breach_detail=detail,
               skew_deg=round(skew, 1), crest_bearing_deg=round(hc.bearing_deg(t_b), 1),
               straight_bearing_deg=round(hc.bearing_deg(axis), 1),
               downstream_bearing_deg=round(hc.bearing_deg(hc.left_normal(t_b)), 1),
               p0=[round(float(v), 2) for v in p0])
    return line2, sc, rec


def split_below_dam(dom, line, probe, probe_up, up_dir, cell, depth):
    """3.116.0: the 2D area below the dam: `dom` split along `line` (the dam line across the 2D
    area, its ends on the area's edge) and the piece at `probe` (just downstream of the breach).
    Up to 3.115.0 everything upstream of the crest line extended straight across the whole
    model was cut off; at Soukup (2026-11-30) that line crossed the valley again where it
    bends back and cut off 1,898 of the 2,117 flooded acres. When the piece still reaches
    round to `probe_up` (just upstream of the breach), the ground upstream of the line, as
    wide as the line and up to `depth`, is taken off too. Returns (ring, how)."""
    ln = np.asarray(line, float).reshape(-1, 2)
    thin = _line([tuple(q) for q in ln]).Buffer(0.01 * cell, 2)
    down = dom.Difference(thin)

    def pick(geom):
        parts = _rings(geom) if geom is not None and not geom.IsEmpty() else []
        for _, ring, poly in parts:
            if poly.Contains(_point(*probe)) or poly.Distance(_point(*probe)) < cell:
                return ring, poly
        return (parts[0][1], parts[0][2]) if parts else (None, None)

    ring, poly = pick(down)
    if ring is None:
        raise HecRasModelError("nothing of the 2D area is left below the dam")
    how = "split along the dam line"
    if poly.Contains(_point(*probe_up)):
        u = np.asarray(up_dir, float)
        cutter = _polygon([tuple(q) for q in ln] + [tuple(ln[-1] + u * depth),
                                                    tuple(ln[0] + u * depth)])
        if not cutter.IsValid():
            cutter = cutter.Buffer(0)
        ring2, _ = pick(down.Difference(cutter))
        if ring2 is not None:
            ring = ring2
            how += ("; the 2D area reached round to the reservoir side, so the ground up to "
                    "{:,.0f} upstream of the line was taken off too".format(depth))
    return ring, how


def reservoir_2d_perimeter(down_ring, reservoir, dam_line, half_band, cell):
    """3.116.0: the 2D area with the reservoir in it: the area below the dam, the reservoir
    outline (ground at or below the top of dam reached from the dam) RES2D_SHORE_CELLS cells
    past its shoreline, and a band `half_band` each side of the dam line (and past its ends),
    so the dam connection lies inside the 2D area. Returns (ring, zone, why): `zone` (OGR
    polygon) is the reservoir and dam band, kept free of outflow lines; ring None with `why`
    when the pieces do not make one area holding the whole dam line."""
    dl = np.asarray(dam_line, float).reshape(-1, 2)
    rpoly = _polygon([tuple(q) for q in reservoir])
    if not rpoly.IsValid():
        rpoly = rpoly.Buffer(0)
    rpoly = rpoly.Buffer(RES2D_SHORE_CELLS * cell, 4)
    band = _line([tuple(q) for q in dl]).Buffer(half_band, 4)
    dpoly = _polygon([tuple(q) for q in down_ring])
    if not dpoly.IsValid():
        dpoly = dpoly.Buffer(0)
    # closed by half a cell (no slits or notches where the pieces meet), then simplified
    # keeping the topology (a plain Douglas-Peucker folded the edge back on itself where the
    # band meets the area below the dam: a cell cut in two that HEC-RAS refuses)
    u = dpoly.Union(rpoly).Union(band).Buffer(0).Buffer(0.5 * cell, 4).Buffer(-0.5 * cell, 4)
    zone = rpoly.Union(band)
    seg = np.hypot(*np.diff(dl, axis=0).T)
    along = np.r_[0.0, np.cumsum(seg)]
    mid = np.array([np.interp(0.5 * along[-1], along, dl[:, 0]),
                    np.interp(0.5 * along[-1], along, dl[:, 1])])
    hit = None
    for _, ring, poly in _rings(u):
        if poly.Contains(_point(*mid)):
            hit = poly
            break
    if hit is None:
        return None, zone, "the dam line is not inside the joined 2D area"
    out = _rings(hit.SimplifyPreserveTopology(cell / 4.0))
    if not out:
        return None, zone, "the joined 2D area is empty after simplifying"
    ring = out[0][1]
    if ring_area(ring) < 0:
        ring = ring[::-1]
    thin = thin_ring(ring, 0.9 * cell)
    rp = _polygon([tuple(q) for q in thin])
    if rp.IsValid():
        ring = thin
    else:
        rp = _polygon([tuple(q) for q in ring])
        if not rp.IsValid():
            return None, zone, "the joined 2D area's edge crosses itself"
    dens = np.asarray(densify(dl, max(cell / 4.0, 1e-6)))
    outside = [q for q in dens if not rp.Contains(_point(*q))]
    if outside:
        return None, zone, "{} of {} points along the dam line fall outside the joined 2D " \
            "area".format(len(outside), len(dens))
    return ring, zone, ""


def pick_ic_point(reach, zc, xs, ys, dam_line, ring, cell):
    """3.116.0: the reservoir's IC point: the lowest ground of the pool (`reach` on the grid
    zc with cell-centre coordinates xs, ys) inside the 2D area `ring` and at least
    RES2D_IC_DAM_CELLS cells from the dam line (so not in a dam-row cell); (xy, ground) or
    None."""
    from . import hecras_breaklines as hbl
    rr, cc = np.nonzero(reach)
    if not len(rr):
        return None
    xy = np.column_stack([np.asarray(xs)[cc], np.asarray(ys)[rr]])
    zz = zc[rr, cc]
    dd = point_segment_distance(xy[:, 0], xy[:, 1], [tuple(q) for q in dam_line])
    ins = hbl.inside(xy[:, 0], xy[:, 1], np.asarray(ring, float)) & np.isfinite(zz)
    for lim in (RES2D_IC_DAM_CELLS * cell, cell):
        ok = ins & (dd >= lim)
        if ok.any():
            k = int(np.argmin(np.where(ok, zz, np.inf)))
            return xy[k], float(zz[k])
    return None


def pool_volume(terrain_tif, srs, ring, wse, cell, max_cells=4.0e6):
    """3.116.0: (volume, area, lowest ground) of water at `wse` over the terrain inside the
    polygon `ring` (model units), on a grid of at least `cell` with at most max_cells cells."""
    gdal, ogr, _ = _ogr()
    r = np.asarray(ring, float)
    b = (r[:, 0].min(), r[:, 1].min(), r[:, 0].max(), r[:, 1].max())
    c = max(float(cell), math.sqrt((b[2] - b[0]) * (b[3] - b[1]) / max_cells))
    a, x0, ytop = _warp(terrain_tif, srs, c, bounds=b, alg="average")
    ny, nx = a.shape
    mds = gdal.GetDriverByName("MEM").Create("", nx, ny, 1, gdal.GDT_Byte)
    mds.SetGeoTransform((x0, c, 0.0, ytop, 0.0, -c))
    vds = ogr.GetDriverByName("Memory").CreateDataSource("p")
    lyr = vds.CreateLayer("p", srs, ogr.wkbPolygon)
    f_ = ogr.Feature(lyr.GetLayerDefn())
    f_.SetGeometry(_polygon([tuple(q) for q in r]))
    lyr.CreateFeature(f_)
    gdal.RasterizeLayer(mds, [1], lyr, burn_values=[1])
    m = mds.GetRasterBand(1).ReadAsArray().astype(bool) & np.isfinite(a)
    dep = np.where(m, np.maximum(float(wse) - a, 0.0), 0.0)
    wet = dep > 0
    return (float(dep.sum() * c * c), float(wet.sum() * c * c),
            float(np.nanmin(a[m])) if m.any() else None)


def ring_mask(ring, x0, ytop, cell, shape, srs=None):
    """3.120.0: the cells (north-up grid, top-left x0/ytop, square `cell`) whose centres lie
    inside the polygon `ring` (GDAL rasterize; `srs` both are in, when known)."""
    gdal, ogr, _ = _ogr()
    ny, nx = shape
    mds = gdal.GetDriverByName("MEM").Create("", nx, ny, 1, gdal.GDT_Byte)
    mds.SetGeoTransform((x0, cell, 0.0, ytop, 0.0, -cell))
    if srs is not None:
        mds.SetProjection(srs.ExportToWkt())
    vds = ogr.GetDriverByName("Memory").CreateDataSource("p")
    lyr = vds.CreateLayer("p", srs, ogr.wkbPolygon)
    f_ = ogr.Feature(lyr.GetLayerDefn())
    f_.SetGeometry(_polygon([tuple(q) for q in np.asarray(ring, float).reshape(-1, 2)]))
    lyr.CreateFeature(f_)
    gdal.RasterizeLayer(mds, [1], lyr, burn_values=[1])
    return mds.GetRasterBand(1).ReadAsArray().astype(bool)


def wall_mask(shape, x0, ytop, cell, line, width):
    """3.120.0: the cells (north-up grid) whose centres lie within `width` of the polyline: the
    dam line as a wall (reservoir_carve._line_mask, computed segment by segment over the
    segment's own window only)."""
    ny, nx = shape
    m = np.zeros(shape, bool)
    pts = np.asarray(line, float).reshape(-1, 2)
    for a, b in zip(pts[:-1], pts[1:]):
        lo = np.minimum(a, b) - width - cell
        hi = np.maximum(a, b) + width + cell
        c0 = max(0, int(math.floor((lo[0] - x0) / cell)))
        c1 = min(nx, int(math.ceil((hi[0] - x0) / cell)) + 1)
        r0 = max(0, int(math.floor((ytop - hi[1]) / cell)))
        r1 = min(ny, int(math.ceil((ytop - lo[1]) / cell)) + 1)
        if c0 >= c1 or r0 >= r1:
            continue
        X, Y = np.meshgrid(x0 + (np.arange(c0, c1) + 0.5) * cell,
                           ytop - (np.arange(r0, r1) + 0.5) * cell)
        ab = b - a
        L2 = float(np.dot(ab, ab))
        if L2 <= 0:
            dd = np.hypot(X - a[0], Y - a[1])
        else:
            t = np.clip(((X - a[0]) * ab[0] + (Y - a[1]) * ab[1]) / L2, 0.0, 1.0)
            dd = np.hypot(X - (a[0] + t * ab[0]), Y - (a[1] + t * ab[1]))
        m[r0:r1, c0:c1] |= dd <= width
    return m


def seal_stops(line, z, zx0, zy0, scell, level, hold, cap, axis):
    """3.120.0: where the dam connection can end past each end of `line` so that the pool
    cannot run round it. Returns [(t, stops), (t, stops)] for its start and its end: the
    direction past that end (its end segment, else `axis`, as hecras_crest.extend) and the
    distances along it where the ground (`z`, the layout terrain) has stayed at or above
    `level` for `hold`: on the first high ground, then past each further dip below `level` (a
    saddle or a spillway channel round the abutment), at most SEAL_MAX_STOPS, within `cap`.
    The line's own last `hold` counts: an end that is on such ground already stops at 0 (a
    line given back as it was built is not run on again). No stops when the ground never
    stays that high there (or the terrain ends first)."""
    from . import hecras_crest as hcrest
    p = np.asarray(line, float).reshape(-1, 2)
    ext = hcrest.extend(p, 1.0, axis)
    L = float(hcrest.cumlen(p)[-1])
    step = max(float(scell), 1e-9)
    s = np.arange(0.0, float(cap) + 0.5 * step, step)
    back = np.arange(min(float(hold), L), 0.0, -step)          # along the line, to its end
    out = []
    for k_end, (q, e) in enumerate(((p[0], ext[0]), (p[-1], ext[-1]))):
        t = e - q
        t = t / (np.hypot(*t) or 1.0)
        on = (hcrest.point_at(p, back if k_end == 0 else L - back).reshape(-1, 2)
              if len(back) else np.zeros((0, 2)))
        g = np.concatenate([_sample(z, zx0, zy0, scell, on) if len(on) else np.zeros(0),
                            _sample(z, zx0, zy0, scell, q[None, :] + s[:, None] * t[None, :])])
        ss = np.concatenate([-back, s])
        stops, run0 = [], None
        for k in range(len(ss)):
            if not np.isfinite(g[k]):
                if ss[k] >= 0:
                    break
                run0 = None
                continue
            if g[k] >= level:
                if run0 is None:
                    run0 = float(ss[k])
                if ss[k] >= 0 and float(ss[k]) - run0 >= hold - 1e-9 and \
                        (not stops or stops[-1] < run0):
                    stops.append(max(float(ss[k]), 0.0))
                    if len(stops) >= SEAL_MAX_STOPS:
                        break
            else:
                run0 = None
        out.append((t, stops))
    return out


def extend_line(line, t0, s0, t1, s1):
    """3.120.0: the polyline with a straight piece `s0` long past its start along t0 and `s1`
    past its end along t1 (none where 0)."""
    p = np.asarray(line, float).reshape(-1, 2)
    head = [p[0] + np.asarray(t0, float) * s0] if s0 > 0 else []
    tail = [p[-1] + np.asarray(t1, float) * s1] if s1 > 0 else []
    return np.vstack(head + [p] + tail)


def pool_fill(zc, x0, ytop, cell, level, wall_line, region, seed_mask):
    """3.120.0: the pool on the grid zc: the cells of `region` with ground at or below `level`,
    the dam line `wall_line` a wall, 4-connected to the lowest cell of `seed_mask` (the ground
    just upstream of the dam). None when no such cell."""
    from . import reservoir_carve as rc
    can = region & np.isfinite(zc) & (zc <= level)
    if wall_line is not None:
        can &= ~wall_mask(zc.shape, x0, ytop, cell, wall_line, 0.75 * cell)
    near = can & seed_mask
    if not near.any():
        return None
    cand = np.argwhere(near)
    seed = tuple(cand[int(np.argmin(zc[near]))])
    return rc._label4(can, seed)


def carve_hec_terrain(terrain_tif, srs, units, dam, P, d, crest_line, tcell, mode, method,
                      gis_dir, log=None, clip_ring=None):
    """3.116.0: the reservoir bed of the HEC-RAS terrain carved to the storage curve where the
    DEM holds less than the curve at the top of dam (reservoir_carve.plan_carve, as the run's
    own RESERVOIR_CARVE does; lowered only, the shoreline, the dam's upstream face and
    everything downstream unchanged). mode 'on' (default) | 'auto' | 'off'; method 'bowl' |
    'valley' (reservoir_bed). The depth raster is GIS/Reservoir carve depth.tif. Returns the
    carve report (reservoir_carve's) with 'note'. 3.120.0: `clip_ring` (the pool's outline)
    sets the footprint; without it, the ground upstream of the dam point as before."""
    from . import reservoir_carve as rc
    from . import reservoir_bed as rbed
    from .grid import Grid
    log = log or (lambda m: None)
    mode = rc.normalize(mode)
    method = rbed.normalize_method(method)
    if mode == rc.MODE_OFF:
        return {"mode": mode, "applied": False, "why": "off (option reservoir_carve_hec)",
                "note": ""}
    Lm = float(units.L)
    cv = rc.Curve(dam)
    rad_m = min(max(3.0 * math.sqrt(cv.area(cv.top)), rc.RADIUS_MIN_M), rc.RADIUS_MAX_M)
    cu = max(float(tcell), rc.carve_cell(rad_m) / Lm)
    ru = rad_m / Lm
    P = np.asarray(P, float)
    b = (P[0] - ru - 2 * cu, P[1] - ru - 2 * cu, P[0] + ru + 2 * cu, P[1] + ru + 2 * cu)
    a, x0, ytop = _warp(terrain_tif, srs, cu, bounds=b, alg="average")
    # plan_carve works in metres: the model frame scaled to metres (distances and elevations)
    g = Grid(np.where(np.isfinite(a), a * Lm, np.nan), x0 * Lm, ytop * Lm, cu * Lm)
    cl = None if crest_line is None else np.asarray(crest_line, float) * Lm
    clip = None
    if clip_ring is not None:
        # 3.120.0: the pool's own outline (the walled fill, lake arms included) in place of
        # the ground upstream of a straight line through the dam point
        clip = ring_mask(clip_ring, x0, ytop, cu, a.shape, srs)
    res = rc.plan_carve(g, dam, P * Lm, np.asarray(d, float), mode=mode, crest_line=cl,
                        radius_m=rad_m, method=method, clip=clip,
                        upstream_only=clip is None)
    rep = dict(res["report"])
    rep.pop("curve_table", None)
    rep.pop("stage_storage", None)
    if not res["applied"]:
        rep["note"] = ("Reservoir bed: not carved ({}); the HEC-RAS terrain holds the pool as "
                       "the DEM shows it.".format(res["why"]))
        return rep
    depth = res["depth"].data
    os.makedirs(gis_dir, exist_ok=True)
    dpath = os.path.join(gis_dir, "Reservoir carve depth.tif")
    rc.write_tif(Grid(np.where(depth > 0, depth, -9999.0), x0, ytop, cu, nodata=-9999.0),
                 dpath, srs.ExportToWkt())
    got = rc.carve_tif(terrain_tif, dpath, Lm)
    rep["files"] = {"depth": os.path.relpath(dpath, os.path.dirname(gis_dir))}
    rep["terrain_cells_lowered"] = got["cells"]
    rep["terrain_max_cut_ft"] = round(got["max_m"] / FT, 2)
    bf, af = rep.get("before") or {}, rep.get("after") or {}
    rep["note"] = ("Reservoir bed carved to the storage curve ({} bed, {}): the DEM held {:,.0f} "
                   "acre-ft below the top of dam against the curve's {:,.0f}; the carved "
                   "terrain holds {:,.0f} ({:+.1f} %). {:,} terrain cells lowered, by up to "
                   "{:.1f} ft (GIS/Reservoir carve depth.tif). The shoreline is the DEM's: the "
                   "pool's area at the top is {:,.0f} ac against the curve's {:,.0f} ac."
                   .format(rep.get("bed_method"), rep.get("why"),
                           bf.get("volume_top_acft") or 0.0,
                           (rep.get("curve") or {}).get("storage_top_acft") or 0.0,
                           af.get("volume_top_acft") or 0.0, af.get("volume_error_pct") or 0.0,
                           got["cells"], got["max_m"] / FT, af.get("area_top_ac") or 0.0,
                           (rep.get("curve") or {}).get("area_top_ac") or 0.0))
    log(rep["note"])
    return rep


class _Res2DFallback(Exception):
    """3.120.0: the reservoir cannot go in the 2D area (the pool would spill round the dam
    connection, no pool on the DEM, the pieces do not join); build_model builds the storage-area
    layout instead, with the reason as a warning."""


class _CvtFallback(Exception):
    """3.177.0: the CVT point layout failed after the CVT-only perimeter chamfer had already cut
    the perimeter (and the boundary lines were built on it). build_model rebuilds the export on
    the regular grid with the perimeter as it was, so a fallback never ships a moved boundary."""


BC_RECEPTOR_WARN_FT = 2640.0      # 3.148.0: half a mile


def _bc_receptor_distance(model_dir, to_model, m, units):
    """3.148.0 (HEC TD-39, "Downstream Boundary Conditions"): the normal-depth boundary should
    sit downstream of every place whose stage is counted, so its error cannot reach them. The
    distance (ft) from the run's flooded receptors (receptors_flooded.csv) to the nearest
    normal-depth outflow line; a warning under BC_RECEPTOR_WARN_FT. None without receptors or
    lines; never raises."""
    import csv
    try:
        path = os.path.join(model_dir, "receptors_flooded.csv")
        lines = [list(m.bc_line)] + [list(o_["line"]) for o_ in
                                     (getattr(m, "outflow_lines", None) or [])]
        lines = [np.asarray(ln, float)[:, :2] for ln in lines if ln and len(ln) >= 2]
        if not lines or to_model is None or not os.path.exists(path):
            return None
        with open(path, newline="", encoding="utf-8") as f:
            rows = [r for r in csv.DictReader(f) if r.get("x") and r.get("y")]
        if not rows:
            return None
        pts = np.asarray(to_model([(float(r["x"]), float(r["y"])) for r in rows]), float)
        best, who = None, None
        for ln in lines:
            d = point_segment_distance(pts[:, 0], pts[:, 1], ln)
            i = int(np.argmin(d))
            if best is None or d[i] < best:
                best, who = float(d[i]), rows[i]
        ft = best * units.L / FT
        out = {"nearest_ft": round(ft, 0), "receptor": "{} {}".format(
            who.get("kind", ""), who.get("id", "")).strip(), "receptors": len(rows)}
        if ft < BC_RECEPTOR_WARN_FT:
            out["warn"] = ("a flooded {} is {:,.0f} ft from a normal-depth boundary of the 2D "
                           "area; HEC TD-39 puts the downstream boundary below every place whose "
                           "stage is counted, so its assumed slope cannot change them. Extend "
                           "the area downstream or check the stage there.".format(
                               out["receptor"] or "receptor", ft))
        return out
    except Exception:
        return None


def _level_pool_error(dam, params, bvals, reservoir, A, B, units, res2d):
    """3.148.0: Fread's level-pool routing error (HEC TD-39 Figure 1, core/td39.py) for this
    reservoir: Dr = half the dam height, Lr = the farthest point of the reservoir outline from
    the middle of the dam (else the top-of-dam surface area over the crest length), Tr = the
    breach formation time (TD-39's chart is for an inflow's time of rise; the breach's rise is
    used here), sigma_v = the released volume over the storage. None when an input is missing;
    never raises (a report line only)."""
    from . import td39
    try:
        dr = 0.5 * float(dam.dam_height_ft)
        lr = None
        if reservoir is not None and len(reservoir) >= 3 and A is not None and B is not None:
            mid = (np.asarray(A, float) + np.asarray(B, float)) / 2.0
            r = np.asarray(reservoir, float)[:, :2]
            lr = float(np.max(np.hypot(r[:, 0] - mid[0], r[:, 1] - mid[1]))) * units.L / FT
        if not lr and dam.surface_area_top_ac and dam.crest_length_ft:
            lr = dam.surface_area_top_ac * 43560.0 / dam.crest_length_ft
        tr = float((bvals or {}).get("formation_hr") or params.get("formation_time_hr") or 0.0)
        rel = params.get("released_acft")
        sv = (float(rel) / float(dam.storage_top_acft)) if rel and dam.storage_top_acft else 1.0
        out = td39.level_pool_error(dr, lr, tr, sv)
        if out is not None:
            out["reservoir_in_2d"] = bool(res2d)
            out["lr_how"] = ("reservoir outline" if reservoir is not None and len(reservoir) >= 3
                             else "surface area / crest length")
        return out
    except Exception:
        return None


def build_model(dam_folder, out_folder=None, dem_path=None, crs=None, options=None,
                log=None, progress=None):
    """Builds the HEC-RAS model of a finished run in `out_folder` (default
    <dam folder>/_hecras/model). Returns a dict with the paths, the Model and notes.
    3.120.0: a reservoir that cannot be held in the 2D area is built as a storage area."""
    # 3.177.0: a CVT failure after the CVT-only chamfer rebuilds on the grid (_CvtFallback);
    # each fallback is taken at most once, in whichever order the tries hit them.
    opts = options
    while True:
        try:
            return _build_model_once(dam_folder, out_folder, dem_path, crs, opts, log, progress)
        except _Res2DFallback as e:
            if (opts or {}).get("_res2d_fallback"):
                raise
            (log or (lambda m: None))("Reservoir in the 2D area given up ({}); building the "
                                      "storage-area layout.".format(e))
            out = out_folder or os.path.join(dam_folder, "_hecras", "model")
            try:                                # the first try's carve, which this one lacks
                os.remove(os.path.join(out, "GIS", "Reservoir carve depth.tif"))
            except OSError:
                pass
            opts = dict(opts or {}, reservoir="storage_area", _res2d_fallback=str(e))
        except _CvtFallback as e:
            if (opts or {}).get("_cvt_fallback"):
                raise
            (log or (lambda m: None))("CVT computation points failed ({}); rebuilding on the "
                                      "regular grid with the perimeter unchanged.".format(e))
            opts = dict(opts or {}, _cvt_fallback=str(e))


def computation_points_row(info, L):
    """The README's "Computation points" row for the grid, gmsh and (3.176.0) CVT layouts."""
    ms = info.get("mesh_seeds") or {}
    used = ms.get("used")
    if used == "cvt":
        h = ms.get("cvt_h") or [None, None]
        what = "{:,} from a CVT (centroidal Voronoi)".format(info["cells"])
        how = ("size field {} - {} {}, scale {}, {} breakline junction(s); fixed perimeter row "
               "and breakline pairs; HEC-RAS rebuilds the cells from them".format(
                   h[0], h[1], L, ms.get("cvt_scale"), ms.get("cvt_junctions")))
    elif used == "gmsh":
        what = "{:,} from gmsh {}".format(info["cells"], ms.get("gmsh_version"))
        how = "refined along the dam, breach and channel; HEC-RAS makes the cells"
    else:
        what = "regular {:g} {} grid".format(info["cell"], L)
        if ms.get("cvt_failed"):
            how = "CVT asked for, failed: " + str(ms.get("cvt_why", ""))
        elif ms.get("asked") == "gmsh":
            how = "gmsh asked for, not available: " + ms.get("why", "")
        else:
            how = "the default"
    return "| Computation points | {} | {} |".format(what, how)


def _build_model_once(dam_folder, out_folder=None, dem_path=None, crs=None, options=None,
                      log=None, progress=None):
    """build_model's one try (3.120.0: build_model tries the reservoir in the 2D area first)."""
    log = log or (lambda m: None)
    progress = progress or (lambda p, m="": None)
    o = dict(DEFAULTS)
    o.update({k: v for k, v in (options or {}).items() if v is not None})
    notes = []
    progress(2, "reading the run")
    hy, dam, params = hecras.load_run(dam_folder)
    # 3.17.10: the default breach_f2008 is fill_missing (a finished opening is kept;
    # overwrite is opt-in). 3.16.4: with hec_breach_mode match_plugin and no explicit
    # breach_f2008 option it only fills (match_plugin copies the plugin's breach; an
    # Overtopping plan with piping widths and slopes would match neither)
    f08 = (options or {}).get("breach_f2008")
    if not f08:
        f08 = (hecras.F08_FILL if str(o.get("hec_breach_mode") or "").strip().lower()
               == "match_plugin" else o.get("breach_f2008"))
    if f08:
        params = dict(params, breach_f2008=f08)
    model_dir = os.path.join(dam_folder, hecras.MODEL_FOLDER)
    with open(os.path.join(model_dir, hecras.RUN_REPORT_JSON), encoding="utf-8") as f:
        report = json.load(f)
    settings = report.get("settings") or {}
    # 3.120.0: where the build records its checks in the run (None: a package export leaves the
    # source run's run_report.json as it is; Soukup 2026-12-01 rewrote run F's report)
    run_rep = (os.path.join(model_dir, hecras.RUN_REPORT_JSON)
               if o.get("record_run", True) not in (False, "off", "no", "false", 0) else None)
    # 3.116.0: the reservoir inside the 2D area (sunny-day breach model) or a storage area
    rmode = str(o.get("reservoir") or "2d").strip().lower().replace(" ", "_")
    rmode = {"sa": "storage_area", "storage": "storage_area", "2d_area": "2d"}.get(rmode, rmode)
    if rmode not in RESERVOIR_MODES:
        raise HecRasModelError("reservoir must be one of {} (got {!r})".format(
            ", ".join(RESERVOIR_MODES), o.get("reservoir")))
    scope_early = str(o.get("site_scope") or "breach").strip().lower()
    res2d = rmode == "2d" and scope_early == "breach" and report.get("scenario") != "flood"
    res2d_info = {"asked": rmode, "used": "2d" if res2d else "storage_area"}
    if o.get("_res2d_fallback"):
        # 3.120.0: the reservoir-in-2D try gave up; this is the storage-area layout
        res2d_info.update(asked="2d", why=str(o["_res2d_fallback"]))
        notes.append("WARNING: Reservoir: a storage area (SA/2D dam connection), because the "
                     "reservoir could not be held in the 2D area: {}.".format(
                         o["_res2d_fallback"]))
        log(notes[-1])
    if rmode == "2d" and not res2d:
        res2d_info["why"] = ("the flood inflow enters the reservoir"
                             if report.get("scenario") == "flood" else
                             "the hydrograph plan starts with a dry reservoir and no breach")
        if report.get("scenario") == "flood":
            notes.append("Reservoir: a storage area (SA/2D dam connection), because {}; the "
                         "reservoir in the 2D area is for the sunny-day breach.".format(
                             res2d_info["why"]))
    depth_path = os.path.join(dam_folder, "Depth (Max).tif")
    if not os.path.exists(depth_path):
        raise HecRasModelError("the dam folder has no 'Depth (Max).tif' (run with the final "
                               "rasters written)")
    dem_path = dem_path or (settings.get("input_files") or {}).get("DEM")
    if not dem_path or not os.path.exists(dem_path):
        raise HecRasModelError("the DEM of the run was not found ({}); choose it".format(
            dem_path or "not recorded"))

    # --- coordinate systems --------------------------------------------------------
    gdal, ogr, osr = _ogr()
    from ..damsuite import gdalsafe as GS
    from . import hecras_seeds as hseeds
    from . import hecras_breaklines as hbl
    seeds_mode = hseeds.mode_of(o)               # v3.10.22: raises on a bad value, before work
    # 3.177.0: the mesh layout (grid / gmsh vs the opt-in CVT) and the perimeter chamfer are
    # resolved here, before any work, and logged on every export (with where each came from), so
    # a variable left in a launch script shows in the run log. A bad chamfer value in the
    # environment alone is ignored with a note; a bad build option stops the build.
    from . import hecras_perim as hperim
    from . import boannmesh_cvt as cvt
    mesh_mode, mesh_src = cvt.mesh_mode(o)
    if o.get("_cvt_fallback"):
        mesh_mode, mesh_src = "hec", "CVT failed on the first try: " + str(o["_cvt_fallback"])
    try:
        pc_cfg, pc_warn = hperim.settings_for_export(o)
    except hperim.PerimChamferError as e:
        raise HecRasModelError(str(e))
    pc_auto = pc_cfg["mode"] is None
    pc_on = (mesh_mode == "cvt") if pc_auto else bool(pc_cfg["mode"])
    log("HEC-RAS mesh layout: {} ({}); perimeter chamfer {} ({}).".format(
        "CVT" if mesh_mode == "cvt" else "grid/gmsh", mesh_src, "on" if pc_on else "off",
        "follows the layout" if pc_auto else "set by option or " + hperim.MODE_ENV))
    if pc_warn:
        notes.append("WARNING: " + pc_warn)
        log(notes[-1])
    if o.get("_cvt_fallback"):
        _lay = "gmsh" if seeds_mode == "gmsh" else "regular grid"
        notes.append("WARNING: CVT computation points were asked for but failed ({}). The model "
                     "was rebuilt on the {} layout with the perimeter as it was (the CVT-only "
                     "perimeter chamfer was undone), so this export is today's {} layout, not "
                     "the CVT one{}.".format(o["_cvt_fallback"], _lay, _lay,
                                             " (if gmsh is not available, the grid; see the "
                                             "computation points note)" if seeds_mode == "gmsh"
                                             else ""))
        log(notes[-1])
    from . import hecras_bands as hband
    try:
        bcfg = hband.settings(o)                 # 3.10.76: raises on a bad value, before work
    except hband.BandError as e:
        raise HecRasModelError(str(e))
    band_channel = bcfg["on"] and "channel" in bcfg["classes"]
    from . import hecras_crest as hcrest
    axis_mode = dam_axis_of(o)                   # v3.10.22: raises on a bad value, before work
    from . import hecras_solver as hsol
    try:
        sv = hsol.settings(o)                    # 3.10.85: raises on a bad value, before work
    except hsol.SolverSettingError as e:
        raise HecRasModelError(str(e))
    courant_precheck(o, sv)                       # L04: reject a half-set Courant pair before any
                                                  # file is written (see the function)
    # 3.162.0: the bridge-opening, corner-cell and domain settings, checked before any work
    from . import hecras_bridges as hbr
    from . import hecras_corners as hcorn
    try:
        brcfg = hbr.settings(o)
        ccfg = hcorn.settings(o)
    except (hbr.BridgeError, hcorn.CornerError) as e:
        raise HecRasModelError(str(e))
    dext = domain_extent(o)
    dem_ds = GS.open_raster(dem_path)
    dem_wkt = dem_ds.GetProjection()
    dem_gt = dem_ds.GetGeoTransform()
    dem_nodata = dem_ds.GetRasterBand(1).GetNoDataValue()
    dem_ds = None
    work_text = _work_crs(report, model_dir)
    lonlat = _dam_lonlat(dam_folder)
    dam_xy_work = report.get("dam_xy")
    geo = srs_from("EPSG:4269")
    if work_text and dam_xy_work:
        work = srs_from(work_text)
        lonlat = tuple(transformer(work, geo)([dam_xy_work])[0])
    else:
        work = None
        notes.append("The run did not record its model coordinate system; the dam point "
                     "comes from dam.json and the flow direction from the flooded area.")
    if lonlat is None and work is None:
        raise HecRasModelError("the run records no coordinate system for the dam point and "
                               "there is no dam.json point")
    srs, why = choose_crs(crs, dem_wkt, lonlat, work_text)
    units, u_m = crs_units(srs)
    log("HEC-RAS model coordinate system: {} ({}); {}".format(_epsg_text(srs), why,
                                                              units.label))
    to_model = transformer(work, srs) if work is not None else None
    P = (to_model([dam_xy_work])[0] if to_model is not None else
         transformer(geo, srs)([lonlat])[0])
    if settings.get("breach_xy") and to_model is not None:
        P = to_model([settings["breach_xy"]])[0]
    elif report.get("crest_xy") and to_model is not None:
        P = to_model([report["crest_xy"]])[0]          # v3.10.16: the run moved the crest
    inflow = (report.get("inflow_point") or {}).get("xy")
    inflow_m = to_model([inflow])[0] if (inflow and to_model is not None) else None
    path_m = None
    fp = _flow_path(model_dir)
    if fp is not None and to_model is not None:
        path_m = to_model(fp)
    # v3.10.16: an inflow point that is not below the dam (runs before 3.10.16 could put it on
    # a hill next to the dam, DWR-3161) must not set the flow direction or the breach centre
    use_path_dir = True
    inflow_status = {"status": "missing" if inflow is None else "used",
                     "run_xy": list(inflow) if inflow else None}
    if inflow is not None and to_model is None:
        inflow_status.update(status="rejected", why="the run records no coordinate system")
    if inflow_m is not None:
        # the run's point against the run's flow line: a point behind the dam (DWR-3161,
        # Runner 3.10.16) means the dam point or the downstream side is wrong, not only that
        # the ground is too high
        side = inflow_side_problems(P, inflow_m, path_m, units.from_ft(INFLOW_FAR_FT),
                                    units.len_name)
        if side:
            inflow_status["side_problems"] = side
            notes.append("CHECK THE DAM POINT: the run's breach inflow point and its flow "
                         "line disagree: {}. The dam point or the downstream side the Runner "
                         "chose is probably wrong (Runner 3.10.18 checks this); the point is "
                         "not used and not walked, and the flow direction comes from the "
                         "flooded area.".format("; ".join(side)))
            log(notes[-1])
            inflow_status.update(status="rejected", why="CHECK THE DAM POINT: " +
                                 "; ".join(side))
            inflow_m = None
            use_path_dir = False
    if inflow_m is not None:
        zf = _z_factor(report, dem_path)[0]
        g_m = _dem_value_m(dem_path, srs, inflow_m, zf)
        top_m, h_m = dam.top_of_dam_ft * FT, dam.dam_height_ft * FT
        why_bad = inflow_check(g_m, top_m, h_m)
        if why_bad:
            inflow_status.update(status="rejected", why=why_bad)
            log("Inflow point not used: " + why_bad)
            use_path_dir = False          # the flow trace started at that point too
            # TIER 2 fix: walk it downstream (flow path, else steepest descent) to ground at
            # least a quarter of the dam height below the top of dam, off the embankment
            mx = units.from_ft(float(o["inflow_search_ft"]))
            step = max(units.from_ft(5.0), mx / 600.0)
            off = units.from_ft(0.5 * float(dam.crest_width_ft or 20.0) +
                               (dam.ds_slope_h or 3.0) * dam.dam_height_ft)
            moved, diag = None, {}
            try:
                b = (inflow_m[0] - mx - 4 * step, inflow_m[1] - mx - 4 * step,
                     inflow_m[0] + mx + 4 * step, inflow_m[1] + mx + 4 * step)
                wc = max(step, 2.0 * mx / 1500.0)
                ga, gx0, gy0 = _warp(dem_path, srs, wc, bounds=b, alg="bilinear")
                ground = (lambda xy, ga=ga, gx0=gx0, gy0=gy0, wc=wc:
                          _sample(ga, gx0, gy0, wc, xy) * zf)
                moved = relocate_inflow(inflow_m, ground, inflow_drop_needed_m(top_m, h_m), P,
                                        off, mx, step, path_m, diag)
            except Exception as e:            # noqa: BLE001 - reported as not found
                inflow_status["search_error"] = "{}: {}".format(type(e).__name__, e)
            if moved is not None:
                inflow_status.update(
                    status="moved", xy_model=[float(v) for v in moved["xy"]],
                    moved=round(moved["dist"], 1), moved_ft=round(moved["dist"] * units.L / FT, 1),
                    ground_ft=round(moved["ground_m"] / FT, 2), how=moved["how"],
                    original_ground_ft=(round(g_m / FT, 2) if g_m is not None else None))
                msg = ("The run's breach inflow point was moved {:,.0f} ft downstream along {} "
                       "to {:.1f}, {:.1f} ({}), ground {:.1f} ft ({:.1f} ft below the top of "
                       "dam): at the run's point {}.".format(
                           inflow_status["moved_ft"], moved["how"], moved["xy"][0],
                           moved["xy"][1], units.len_name, moved["ground_m"] / FT,
                           (top_m - moved["ground_m"]) / FT, why_bad))
                notes.append(msg)
                log("Inflow point moved: " + msg)
                inflow_m = np.asarray(moved["xy"], float)
            else:
                inflow_status["searched_ft"] = float(o["inflow_search_ft"])
                inflow_status["need_ground_ft"] = round(inflow_drop_needed_m(top_m, h_m) / FT, 2)
                inflow_status["need_drop_ft"] = round(0.25 * h_m / FT, 2)
                if "lowest_m" in diag:
                    inflow_status.update(lowest_ground_ft=round(diag["lowest_m"] / FT, 2),
                                         lowest_xy_model=diag["lowest_xy"],
                                         lowest_at_ft=round(diag["lowest_dist"] * units.L / FT,
                                                            1))
                notes.append("The run's breach inflow point was not used: {}; no point at "
                             "least a quarter of the dam height below the top of dam was found "
                             "within {:,.0f} ft downstream. The flow direction comes from the "
                             "flooded area and the breach centre from the lowest ground at the "
                             "toe. Check the dam point and re-run the Runner.".format(
                                 why_bad, float(o["inflow_search_ft"])))
                inflow_m = None

    # --- flooded extent in the model CRS -----------------------------------------
    progress(10, "flooded extent")
    side = units.from_ft(o["side_buffer_ft"])
    end = units.from_ft(o["end_buffer_ft"])
    run_cell_u = units.length(float(settings.get("cell_size_m") or 10.0))
    acell = max(run_cell_u, side / 8.0, units.from_ft(20.0))
    dep, dx0, dy0 = _warp(depth_path, srs, acell, alg="max")
    thr = o["extent_depth_ft"]
    wet = np.isfinite(dep) & (dep > thr)
    band_wet = (wet, dx0, dy0, acell)             # 3.10.76: the line bands' 'wet' extent
    if not wet.any():
        raise HecRasModelError("the run's Depth (Max).tif has no flooded cells")
    ny, nx = wet.shape
    X = dx0 + (np.arange(nx) + 0.5) * acell
    Y = dy0 - (np.arange(ny) + 0.5) * acell
    # flow direction at the dam: towards the inflow point, else the path, else the flood
    d = None
    for q in ([inflow_m] if inflow_m is not None else []) + (
            [path_m[min(len(path_m) - 1, 5)]] if (path_m is not None and len(path_m) > 1
                                                  and use_path_dir) else []):
        v = np.asarray(q, float) - P
        if np.hypot(*v) > 1e-6:
            d = v / np.hypot(*v)
            break
    rr, cc = np.nonzero(wet)
    wx, wy = X[cc], Y[rr]
    dist = np.hypot(wx - P[0], wy - P[1])
    if d is None:
        near = dist <= np.percentile(dist, 10)
        v = np.array([wx[near].mean() - P[0], wy[near].mean() - P[1]])
        d = v / (np.hypot(*v) or 1.0)
        notes.append("Flow direction at the dam taken from the flooded area near it.")
    n_left = np.array([-d[1], d[0]])
    wet_poly = _poly_from_mask(wet, dx0, dy0, acell, srs)
    # the end of the inundation: the flooded cells farthest from the dam
    far = dist >= dist.max() - max(end, 3 * acell)
    endmask = np.zeros_like(wet)
    endmask[rr[far], cc[far]] = True
    end_poly = _poly_from_mask(endmask, dx0, dy0, acell, srs)
    progress(20, "2D area perimeter")
    dom = wet_poly.Buffer(side, 4)
    if end_poly is not None and end > side:
        dom = dom.Union(end_poly.Buffer(end, 4))
    # cell size of the 2D area
    area_u2 = dom.GetArea()
    cell = units.from_ft(float(o["cell_ft"] or 0.0))
    if not cell:
        lo, hi = (units.from_ft(25.0), units.from_ft(500.0))
        cell = nice_cell(min(hi, max(lo, math.sqrt(area_u2 / float(o["target_cells"])))))
    dom = dom.Simplify(cell / 4.0)
    # 3.10.85: clip the 2D area to the ANUGA mesh outline (same domain and the same free
    # outflow edges as the ANUGA run), else keep the buffered flood outline
    outflow_info = {"mode": sv["outflow"], "clip": {"used": False}, "lines": []}
    if sv["outflow"] in ("auto", "anuga"):
        mpath = hsol.anuga_outline(model_dir, sv)
        why_nc = None
        if mpath is None:
            why_nc = "the run has no ANUGA mesh outline ({})".format(hsol.ANUGA_MESH_CSV)
        else:
            try:
                if to_model is None:
                    raise ValueError("the run did not record its model coordinate system")
                mpoly = _polygon([tuple(q) for q in to_model(hsol.read_outline(mpath))])
                if not mpoly.IsValid():
                    mpoly = mpoly.Buffer(0)
                clipped = dom.Intersection(mpoly)
                probe0 = P + d * max(2 * acell, cell)
                if clipped is None or clipped.IsEmpty() or clipped.GetArea() <= 0:
                    why_nc = "the ANUGA mesh outline does not overlap the 2D area"
                elif clipped.Distance(_point(*probe0)) >= cell:
                    why_nc = "the ANUGA mesh outline leaves out the ground just below the dam"
                else:
                    a0 = dom.GetArea()
                    dom = clipped.Simplify(cell / 4.0)
                    outflow_info["clip"] = {"used": True, "path": mpath,
                                            "area_kept": round(dom.GetArea() / a0, 4)}
                    notes.append("2D area clipped to the ANUGA mesh outline ({}): {:.0%} of the "
                                 "buffered flood outline kept.".format(
                                     os.path.basename(mpath), dom.GetArea() / a0))
            except (OSError, ValueError, hsol.SolverSettingError) as e:
                why_nc = "the ANUGA mesh outline could not be read: {}".format(e)
        if why_nc:
            outflow_info["clip"] = {"used": False, "why": why_nc}
            notes.append(("WARNING: " if sv["outflow"] == "anuga" else "") +
                         "2D area not clipped to an ANUGA mesh: {}; the buffered flood outline "
                         "is used, with normal-depth outflow edges where the flood reaches "
                         "it.".format(why_nc))
    # 3.162.0 (Absaraka 78 h build): the 2D area widened to take in domain_extent (e.g. the lowland
    # a longer run fills past the old normal-depth line); the cell size stays the flood outline's
    domain_info = None
    if dext is not None:
        dom, domain_info = widen_domain(dom, dext, srs, cell, dam_xy=P, simplify=cell / 4.0)
        notes.append("2D area widened to take in domain_extent {} ({}): {:,.0f} -> {:,.0f} acres; "
                     "cell size {:g} {u} as for the flood outline{}.".format(
                         domain_info["box"], domain_info["crs"] or "model CRS",
                         domain_info["area_before"] * units.L ** 2 / 4046.8564224,
                         domain_info["area_after"] * units.L ** 2 / 4046.8564224, cell,
                         "; closed perimeter (outflow 'none')" if sv["outflow"] == "none"
                         else "", u=units.len_name))
        log(notes[-1])
    # v3.10.22: the dam line along the embankment crest, traced from the DEM (dam_axis='crest'),
    # else (or when the trace fails) the straight line through the dam point across the flow
    crest_line, crest_sc, crest_rec = None, None, {"asked": axis_mode, "used": "straight"}
    if axis_mode == "crest":
        zf_c = _z_factor(report, dem_path)[0]
        dsrs_c = srs_from(dem_wkt) if dem_wkt else srs
        tcell_c = float(o["terrain_cell"] or 0.0) or abs(dem_gt[1]) * (
            dsrs_c.GetLinearUnits() if dsrs_c.IsProjected() else 111320.0) / units.L
        user_line = None
        user_src = "your dam line"
        if o.get("dam_line_xy"):
            user_line = np.asarray(o["dam_line_xy"], float).reshape(-1, 2)
            if o.get("dam_line_crs"):
                user_line = transformer(srs_from(o["dam_line_crs"]), srs)(user_line)
        elif report.get("crest_line_xy") and to_model is not None:
            user_line = to_model(report["crest_line_xy"])
            user_src = report_line_source(report)                       # 3.20.11
        # 3.10.87: the dam point and the flow frame as they were, for the straight fallback
        # (notes about the dam line are added only after the last step that can give it up)
        P_in, d_in, n_left_in = P.copy(), d.copy(), n_left.copy()
        try:
            crest_line, crest_sc, crest_rec = crest_dam_line(
                dem_path, srs, zf_c, units, dam, params, P, d, n_left, cell, tcell_c, o,
                user_line=user_line, inflow_m=inflow_m, dam_folder=dam_folder,
                wet_xy=np.column_stack([wx, wy]), wet_cell=acell, user_line_source=user_src)
            off_rule = crest_rec.get("off_rule")
            if off_rule or crest_rec.get("source") in USER_LINE_SOURCES:
                # 3.10.87: a dam line off the old rule (the old rule found no crest at the dam
                # point), or your own: the cut, the pool, the storage check and the breach
                # frame follow that line - the dam point moves onto it (its nearest point),
                # the flow direction square to its chord
                t_ = crest_line[-1] - crest_line[0]
                t_ = t_ / (np.hypot(*t_) or 1.0)
                P = hcrest.point_at(crest_line, hcrest.station_of(crest_line, P_in))
                d = hcrest.left_normal(t_)
                n_left = np.array([-d[1], d[0]])
                crest_rec["dam_point_moved_to"] = [round(float(v), 2) for v in P]
            # the part inside the 2D area (the flooded area plus its buffer) only
            cl_geom = dom.Intersection(_line([tuple(q) for q in crest_line]))
            pieces = []
            for g_ in ([cl_geom] if ogr.GT_Flatten(cl_geom.GetGeometryType()) == ogr.wkbLineString
                       else [cl_geom.GetGeometryRef(i) for i in range(cl_geom.GetGeometryCount())]):
                if g_ is not None and g_.GetPointCount() >= 2:
                    pieces.append(np.asarray(g_.GetPoints(), float)[:, :2])
            full_c = float(hcrest.cumlen(crest_line)[-1])
            bxy_c = hcrest.point_at(crest_line, crest_sc)
            if not pieces:
                raise hcrest.CrestTraceError("the traced crest is outside the 2D area")
            piece = min(pieces, key=lambda q: float(point_segment_distance(
                np.array([bxy_c[0]]), np.array([bxy_c[1]]), q)[0]))
            if float(hcrest.cumlen(piece)[-1]) < full_c - 0.5 * cell:
                if (piece[-1] - piece[0]) @ (crest_line[-1] - crest_line[0]) < 0:
                    piece = piece[::-1]
                notes.append("Dam line: the traced crest reaches beyond the 2D area; {:,.0f} of "
                             "its {:,.0f} {} are used.".format(float(hcrest.cumlen(piece)[-1]),
                                                               full_c, units.len_name))
                crest_line = hcrest.min_spacing(piece, 0.5 * cell)
                crest_sc = hcrest.station_of(crest_line, bxy_c)
                crest_rec["clipped_to_2d_area"] = True
            crest_rec["dam_point_to_line"] = round(float(point_segment_distance(
                np.array([P_in[0]]), np.array([P_in[1]]), crest_line)[0]), 1)
            if off_rule:
                off = float(crest_rec.get("top_offset") or 0.0)
                how_ = OFF_RULE_HOW[off_rule].format(
                    off=abs(off), dir="above" if off > 0 else "below",
                    q=float(crest_rec.get("snap_distance") or 0.0), u=units.len_name)
                if off_rule == "snap" and off:
                    how_ += ", followed at the DEM's crest level, {:.1f} {} {} the top of dam " \
                        "on record".format(abs(off), units.len_name,
                                           "above" if off > 0 else "below")
                notes.append(
                    "WARNING: the dam line is not the old rule's (the highest ridge across the "
                    "direction to the run's inflow point, at the top of dam on record), which "
                    "found no crest at the dam point ({}). It was traced {}. It lies {:,.0f} {u} "
                    "from the dam point and, at the breach, {}.{} Check the dam line and the "
                    "breach in RAS Mapper; give the dam line (DAM_LINE / dam_line_xy) or use "
                    "dam_axis='straight' if it is not this dam.".format(
                        crest_rec.get("off_rule_reason", ""), how_,
                        crest_rec["dam_point_to_line"], off_rule_angle_text(crest_rec,
                                                                            units.len_name),
                        " The weir follows the higher of the terrain and the top of dam on "
                        "record (here the DEM's crest), and the breach elevations use the top "
                        "of dam on record." if off else "", u=units.len_name))
                log(notes[-1])
        except hcrest.CrestTraceError as e:
            # 3.10.87: the straight line goes through the dam point as given, across the flow
            # as guessed (not through a point moved onto a line that is not used)
            P, d, n_left = P_in, d_in, n_left_in
            why_ = str(e)
            if crest_rec.get("off_rule") and crest_rec.get("off_rule_reason"):
                # a line off the old rule that a later step gave up: the old rule's reason
                why_ = "{}; {} was tried: {}".format(
                    crest_rec["off_rule_reason"], "a start from crest-high ground {:,.0f} {} "
                    "away".format(crest_rec.get("snap_distance") or 0.0, units.len_name)
                    if crest_rec.get("snapped_to") else "a crest off the old rule", e)
            tried = getattr(e, "snap_tried", None)
            if tried is None and crest_rec.get("snapped_to"):
                tried = {"from": crest_rec.get("snapped_from"), "to": crest_rec["snapped_to"],
                         "distance": crest_rec["snap_distance"], "why": str(e)}
            crest_line, crest_sc = None, None
            crest_rec = {"asked": "crest", "used": "straight", "why": why_, "fallback": True}
            if tried is not None:
                crest_rec["snap_tried"] = tried
            notes.append("WARNING: the dam line could not be traced along the crest ({}); the "
                         "straight line through the dam point across the flow is used "
                         "(dam_axis='straight'). Check the breach location and the dam line in "
                         "RAS Mapper, or give a dam line (dam_line_xy).".format(why_))
            log(notes[-1])
    # reservoir search window, upstream of the dam
    if dam.surface_area_top_ac:
        res_r = 3.0 * math.sqrt(dam.surface_area_top_ac * 4046.8564224) / units.L
    else:
        res_r = 3.0 * math.sqrt(dam.storage_top_acft * ACFT / max(dam.dam_height_ft * FT * 0.4,
                                                                 0.1)) / units.L
    res_r = min(max(res_r, units.from_ft(2000.0)), units.length(8 * MILE))
    span = 4.0 * math.sqrt(max(area_u2, 1.0)) + 10 * side
    cut = _line([P - n_left * span, P + n_left * span])
    inter = dom.Intersection(cut)
    segs = []
    for g in ([inter] if ogr.GT_Flatten(inter.GetGeometryType()) == ogr.wkbLineString
              else [inter.GetGeometryRef(i) for i in range(inter.GetGeometryCount())]):
        pts = np.asarray(g.GetPoints(), float)[:, :2] if g.GetPointCount() else None
        if pts is not None and len(pts) >= 2:
            segs.append(pts)
    if not segs:
        raise HecRasModelError("the dam line does not cross the flooded area; check the dam "
                               "point")
    t_of = lambda p: float(np.dot(np.asarray(p) - P, n_left))
    seg = min(segs, key=lambda s: 0.0 if min(t_of(s[0]), t_of(s[-1])) <= 0 <= max(
        t_of(s[0]), t_of(s[-1])) else min(abs(t_of(s[0])), abs(t_of(s[-1]))))
    ta, tb = sorted((t_of(seg[0]), t_of(seg[-1])))
    A = P + n_left * tb           # left end looking downstream
    B = P + n_left * ta
    edge_line = None
    if crest_line is not None:
        # v3.10.22: cut along the crest, extended straight past its ends across the valley;
        # everything upstream of it (the pool) is left out of the 2D area. 3.116.0: only the
        # stretch of that line across the 2D area at the dam (edge_line) splits it
        ext = hcrest.extend(crest_line, span, -n_left)
        bxy_c = hcrest.point_at(crest_line, crest_sc)
        dn_c = hcrest.left_normal(hcrest.tangent_at(crest_line, crest_sc))
        probe = bxy_c + dn_c * max(2 * acell, cell)
        probe_up = bxy_c - dn_c * max(2 * acell, cell)
        ei = dom.Intersection(_line([tuple(q) for q in ext]))
        epieces = []
        for g_ in ([ei] if ogr.GT_Flatten(ei.GetGeometryType()) == ogr.wkbLineString
                   else [ei.GetGeometryRef(i) for i in range(ei.GetGeometryCount())]):
            if g_ is not None and g_.GetPointCount() >= 2:
                epieces.append(np.asarray(g_.GetPoints(), float)[:, :2])
        if epieces:
            edge_line = min(epieces, key=lambda q: float(point_segment_distance(
                np.array([bxy_c[0]]), np.array([bxy_c[1]]), q)[0]))
        cut_line, up_dir = (edge_line if edge_line is not None else ext), -dn_c
        A, B = crest_line[0].copy(), crest_line[-1].copy()
    else:
        probe = P + d * max(2 * acell, cell)
        probe_up = P - d * max(2 * acell, cell)
        cut_line, up_dir = np.array([A, B]), -d
    if res2d:
        # 3.120.0: the reservoir goes in the 2D area, so nothing is cut at the dam: the whole
        # flooded area is kept (Soukup run4 on 3.116.0: the cut along the crest line still
        # crossed the valley where it bends back, 1,900 of run3's 12,600 acres kept) and the
        # dam connection, sealed to high ground at both ends, parts the pool from the valley
        perim = None
        for _, ring_, poly_ in _rings(dom):
            if poly_.Contains(_point(*probe)) or poly_.Distance(_point(*probe)) < cell:
                perim = ring_
                break
        if perim is None:
            raise _Res2DFallback("the flooded area does not reach the ground just below the dam")
    else:
        perim, cut_how = split_below_dam(dom, cut_line, probe, probe_up, up_dir, cell, res_r)
        if cut_how != "split along the dam line":
            notes.append("2D area below the dam: " + cut_how + " (" + units.len_name + ").")
            log(notes[-1])
    if ring_area(perim) < 0:
        perim = perim[::-1]
    # make A and B perimeter vertices (they are, from the cut) and find the dam edge
    dA = np.hypot(*(perim - A).T)
    dB = np.hypot(*(perim - B).T)
    if (dA.min() > cell or dB.min() > cell) and not res2d:
        notes.append("The 2D area's edge at the dam is not straight; check the connection "
                     "line in RAS Mapper.")
    iA, iB = int(np.argmin(dA)), int(np.argmin(dB))
    if res2d:
        # 3.120.0: the dam line is inside the 2D area (its ends sealed below)
        perim = thin_ring(perim, 0.9 * cell)
        if crest_line is not None:
            A, B = crest_line[0].copy(), crest_line[-1].copy()
            dam_len = float(hcrest.cumlen(crest_line)[-1])
            crest_sc = min(max(hcrest.station_of(crest_line, bxy_c), 0.0), dam_len)
        else:
            dam_len = float(np.hypot(*(A - B)))        # trimmed to the dam below
    elif crest_line is not None:
        # every crest vertex is a perimeter vertex (from the cut) and stays one
        perim = insert_on_ring(perim, crest_line)
        kv = [int(np.argmin(np.hypot(*(perim - q).T))) for q in crest_line]
        perim = thin_ring(perim, 0.9 * cell, keep=kv)
        crest_line = np.array([perim[int(np.argmin(np.hypot(*(perim - q).T)))]
                               for q in crest_line])
        A, B = crest_line[0], crest_line[-1]
        dam_len = float(hcrest.cumlen(crest_line)[-1])
        crest_sc = min(max(hcrest.station_of(crest_line, bxy_c), 0.0), dam_len)
    else:
        perim = thin_ring(perim, 0.9 * cell, keep=(iA, iB))
        A = perim[int(np.argmin(np.hypot(*(perim - A).T)))]
        B = perim[int(np.argmin(np.hypot(*(perim - B).T)))]
        dam_len = float(np.hypot(*(A - B)))
    log("2D area: {:,.0f} {}2, dam line {:,.0f} {}".format(abs(ring_area(perim)),
                                                           units.len_name, dam_len,
                                                           units.len_name))

    # --- terrain in the model CRS --------------------------------------------------
    progress(35, "terrain")
    zf, znote = _z_factor(report, dem_path, warn=notes)
    dem_srs = srs_from(dem_wkt) if dem_wkt else srs
    dem_cell_u = abs(dem_gt[1]) * (dem_srs.GetLinearUnits() if dem_srs.IsProjected() else
                                   111320.0) / units.L
    xs = list(perim[:, 0]) + [P[0] - res_r, P[0] + res_r]
    ys = list(perim[:, 1]) + [P[1] - res_r, P[1] + res_r]
    margin = 2 * cell
    tb_ = (min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin)
    tcell = float(o["terrain_cell"] or 0.0) or dem_cell_u
    ncell = (tb_[2] - tb_[0]) * (tb_[3] - tb_[1]) / tcell ** 2
    if ncell > o["max_terrain_cells"]:
        tcell = math.sqrt((tb_[2] - tb_[0]) * (tb_[3] - tb_[1]) / o["max_terrain_cells"])
        tcell = math.ceil(tcell * 10) / 10.0
        notes.append("Terrain written at {:g} {} cells (the DEM's would make more than "
                     "{:,.0f} cells).".format(tcell, units.len_name, o["max_terrain_cells"]))
    out = out_folder or os.path.join(dam_folder, "_hecras", "model")
    os.makedirs(os.path.join(out, "GIS"), exist_ok=True)
    os.makedirs(os.path.join(out, "Terrain"), exist_ok=True)
    terrain_name = "{} Terrain".format(safe_name(dam.dam_id))
    terrain_tif = os.path.join(out, "Terrain", terrain_name + ".tif")
    write_terrain(dem_path, terrain_tif, srs, tcell, tb_, zf / units.L, dem_nodata,
                  "ft" if not units.si else "metre")
    # v3.10.20: the run carved the reservoir bottom from the storage curve (RESERVOIR_CARVE):
    # the same depth raster lowers this terrain, so the model and the site checks below see it
    from . import reservoir_carve as rcarve
    carve_note = rcarve.hecras_terrain_note(report, model_dir, terrain_tif, units.L)
    if carve_note:
        notes.append(carve_note)
        log(carve_note)
    # 3.116.0: with the reservoir in the 2D area, its bed is carved to the storage curve where
    # the DEM holds less (PierreD 2026-12-01). 3.120.0: after the pool's outline below
    hec_carve = None
    # the terrain at a coarser cell for the layout (at most about 20 million cells), and at
    # its own cell around the dam for the weir profile
    scell = max(tcell, math.sqrt((tb_[2] - tb_[0]) * (tb_[3] - tb_[1]) / 20e6))
    z, zx0, zy0 = _warp(terrain_tif, srs, scell, bounds=tb_, alg="average")
    top_u = units.from_ft(dam.top_of_dam_ft)

    # --- reservoir outline: ground below the top of dam reached from just upstream ---
    progress(50, "reservoir")
    rcell = max(scell, res_r / 300.0)
    k = max(1, int(round(rcell / scell)))
    zc = z[:z.shape[0] // k * k, :z.shape[1] // k * k]
    zc = np.nanmin(zc.reshape(zc.shape[0] // k, k, zc.shape[1] // k, k), axis=(1, 3)) \
        if k > 1 else zc
    rc_cell = scell * k
    k_rc = k
    RX = zx0 + (np.arange(zc.shape[1]) + 0.5) * rc_cell
    RY = zy0 - (np.arange(zc.shape[0]) + 0.5) * rc_cell
    GX, GY = np.meshgrid(RX, RY)
    upstream = ((GX - P[0]) * d[0] + (GY - P[1]) * d[1]) < -rc_cell
    lat = np.abs((GX - P[0]) * n_left[0] + (GY - P[1]) * n_left[1])
    within = np.hypot(GX - P[0], GY - P[1]) <= res_r
    can = upstream & within & np.isfinite(zc) & (zc <= top_u)
    near = can & (lat <= max(dam_len, 4 * rc_cell)) & (np.hypot(GX - P[0], GY - P[1]) <=
                                                        max(dam_len, 10 * rc_cell))
    reservoir = None
    res_obs = None          # v3.10.17: (lowest ground, area) inside the outline, model units
    res_reach = None        # 3.116.0: the pool's cells, for the IC point
    # 3.120.0: with the reservoir in the 2D area, the outline is the pool walled by the dam
    # line (below, once the dam line is final), not the ground upstream of a straight line
    # through the dam point, which left out lake arms bending round (Soukup run4: 64 ac)
    if near.any() and not res2d:
        cand = np.argwhere(near)
        zz = zc[near]
        seed = tuple(cand[int(np.argmin(zz))])
        reach = _flood_fill(can, seed)
        if reach.sum() >= 4:
            rp = _poly_from_mask(reach, zx0, zy0, rc_cell, srs)
            if rp is not None:
                rp = rp.Simplify(rc_cell)
                rings = _rings(rp)
                if rings:
                    reservoir = rings[0][1]
                    res_obs = (float(np.nanmin(zc[reach])), float(reach.sum()) * rc_cell ** 2)
                    res_reach = (reach, zc, RX, RY)
    if (reservoir is None or len(reservoir) < 3) and not res2d:
        sa = (dam.surface_area_top_ac * 4046.8564224 / units.L ** 2 if dam.surface_area_top_ac
              else dam_len ** 2)
        Lr = max(sa / max(dam_len, 1.0), cell)
        reservoir = np.array([A - d * cell, A - d * (cell + Lr), B - d * (cell + Lr),
                              B - d * cell])
        notes.append("The reservoir outline is a rectangle with the surface area at the top "
                     "of dam (the DEM did not show it); it is for display only.")
        res_obs = None
    if reservoir is not None:
        if ring_area(reservoir) < 0:
            reservoir = reservoir[::-1]
        if len(reservoir) > 500:
            reservoir = reservoir[np.linspace(0, len(reservoir) - 1, 500).astype(int)]

    # --- dam: connection line and weir profile ------------------------------------
    progress(60, "dam crest")
    # v3.10.16: the connection is the dam's own length (dam.json / the run) when that is
    # shorter than the 2D area's edge across the valley, centred on the dam point; the rest of
    # that edge is a closed boundary (the reservoir reaches the 2D area over the dam only)
    edge_A, edge_B = A, B
    if crest_line is not None:
        if edge_line is None:
            edge_line = crest_line
        dam_line_how = ("{:,.0f} {} along the embankment crest, {} ({} vertices; the crest at "
                        "the breach runs {:.0f} degrees off the straight line across the flow)"
                        .format(dam_len, units.len_name, crest_rec.get("source", "traced"),
                                len(crest_line), crest_rec.get("skew_deg") or 0.0))
        notes.append("Dam connection: " + dam_line_how + "; ends: " + "; ".join(
            "{} {}".format(k, v["stop"]) for k, v in (crest_rec.get("ends") or {}).items()) +
            (" (dam length {:,.0f} {} from {})".format(crest_rec["dam_length"], units.len_name,
                                                      crest_rec["dam_length_source"])
             if crest_rec.get("dam_length_on_record") else
             " (no dam length on record; give dam_length_ft in dam.json; the crest is followed "
             "to its ends, at most {:,.0f} {} (option max_dam_line_ft))".format(
                 crest_rec["dam_length"], units.len_name)) + ".")
        if (not crest_rec.get("dam_length_on_record") and crest_rec.get("dam_length")
                and (dam_len >= crest_rec["dam_length"] - 2.0 * cell or any(
                    v.get("stop") == "the dam length"
                    for v in (crest_rec.get("ends") or {}).values()))):
            dam_line_how += "; capped at {:,.0f} ft".format(
                crest_rec["dam_length"] / units.from_ft(1.0))
    else:
        want_ft, want_src = dam_length_ft(dam, dam_folder, o.get("dam_length_ft"))
        A, B, dam_len, tnote = trim_dam_line(edge_A, edge_B, P, units.from_ft(want_ft)
                                             if want_ft else None, 2.0 * cell)
        if tnote:
            notes.append("Dam connection: {} ({}).".format(tnote, want_src))
            if not res2d:
                perim = insert_on_ring(perim, [A, B])
        dam_line_how = ("{} ft from {}".format(round(want_ft), want_src) if want_ft else
                        "the 2D area's edge across the valley")
        if not want_ft:
            # v3.10.17: no length on record - only the part of the edge where the ground stays
            # near the top of dam around the dam point (DWR-3161: a 4,612 ft line over hills up to
            # 2043 ft for a 1844 ft dam), at most DAM_LINE_CAP_FT
            edge_len = float(np.hypot(*(edge_B - edge_A)))
            ab_e = (edge_B - edge_A) / (edge_len or 1.0)
            st_e = np.linspace(0.0, edge_len, max(2, int(math.ceil(edge_len / scell)) + 1))
            z_e = _sample(z, zx0, zy0, scell, edge_A[None, :] + st_e[:, None] * ab_e[None, :])
            s0 = min(max(float(np.dot(P - edge_A, ab_e)), 0.0), edge_len)
            tol_ft = max(3.0, 0.1 * dam.dam_height_ft)
            gap = max(2.0 * cell, units.from_ft(DAM_LINE_GAP_FT))
            s_lo, s_hi, ok_c = crest_segment(st_e, z_e, s0, top_u, units.from_ft(tol_ft), gap)
            cap_ft = float(o.get("max_dam_line_ft") or DAM_LINE_CAP_FT)
            # at least the breach's top width plus a cell each side
            pb = breach_values(dam, params, units, 0.0)[0]
            min_len = max(2.0 * cell, pb["bottom_width"] + 2.0 * pb["left_slope"] *
                          (top_u - pb["bottom_elev"]) + 2.0 * cell)
            A2, B2, L2 = dam_line_part(edge_A, edge_B, s_lo, s_hi, s0, units.from_ft(cap_ft),
                                       min_len)
            if L2 < edge_len - 1e-6:
                A, B, dam_len = A2, B2, L2
                if not res2d:
                    perim = insert_on_ring(perim, [A, B])
                if not ok_c:
                    dam_line_how = ("{:,.0f} {} around the dam point: no ground within {:.1f} ft of "
                                    "the top of dam (no embankment crest) near the dam point".format(
                                        L2, units.len_name, tol_ft))
                else:
                    dam_line_how = ("{:,.0f} of the {:,.0f} {} edge of the 2D area across the valley, "
                                    "where the ground is within {:.1f} ft of the top of dam (the "
                                    "embankment crest) around the dam point{}".format(
                                        L2, edge_len, units.len_name, tol_ft,
                                        "; capped at {:,.0f} ft".format(cap_ft)
                                        if s_hi - s_lo > units.from_ft(cap_ft) + 1e-6 else ""))
                notes.append("Dam connection: {} (no dam length on record; give dam_length_ft in "
                             "dam.json or the option dam_length_ft).".format(dam_line_how))
    toe_off = units.from_ft((dam.ds_slope_h or 3.0) * dam.dam_height_ft +
                            0.5 * (dam.crest_width_ft or 20.0))
    # 3.116.0: the upstream toe (reservoir in the 2D area: the breach cut runs through the
    # whole embankment, so the reservoir-side cells at the breach reach its bottom too)
    us_toe_off = units.from_ft((dam.us_slope_h or 3.0) * dam.dam_height_ft +
                               0.5 * (dam.crest_width_ft or 20.0))
    # 3.120.0: the reservoir in the 2D area: the dam connection runs on to high ground past
    # both ends, and the pool is the ground at or below the top of dam that the dam line walls
    # in. Soukup run4 (3.116.0, 2026-12-01): HEC-RAS's initial fill of the pool ran round the
    # 220 ft connection through the spillway saddle and put 10,446 acre-ft in the valley below
    # the dam at 0:00. A pool that still reaches the valley gives the storage-area layout
    dam_len_core, seal_s0, seal_info = dam_len, 0.0, None
    if res2d:
        progress(55, "reservoir in the 2D area: the dam line sealed to high ground")
        core = np.asarray(crest_line if crest_line is not None else [A, B], float)
        wse0_seal = units.from_ft(breach_values(dam, params, units, 0.0)[1])
        margin_u = units.from_ft(SEAL_MARGIN_FT)
        hold = max(SEAL_HOLD_CELLS * cell, 4.0 * scell)
        cap = min(max(res_r, hold), max(units.from_ft(SEAL_CAP_FT), 3.0 * dam_len_core))
        levels = [(top_u, "the top of dam")]
        if wse0_seal < top_u - units.from_ft(0.05):
            levels.append((wse0_seal, "the starting pool"))
        region = within | ring_mask(perim, zx0, zy0, rc_cell, zc.shape, srs)
        seed_m = (upstream & (lat <= max(dam_len_core, 4 * rc_cell)) &
                  (np.hypot(GX - P[0], GY - P[1]) <= max(dam_len_core, 10 * rc_cell)))
        # the valley just below the dam: probes from the breach along the flow
        if crest_line is not None:
            O_q, ab_q, d_q = hcrest.frame_at(core, crest_sc)
            base_q = O_q + ab_q * crest_sc
        else:
            base_q, d_q = P, d
        pq = np.array([base_q + d_q * (toe_off + k_ * cell) for k_ in range(8)])
        pc_ = np.floor((pq[:, 0] - zx0) / rc_cell).astype(int)
        pr_ = np.floor((zy0 - pq[:, 1]) / rc_cell).astype(int)
        okq = (pr_ >= 0) & (pr_ < zc.shape[0]) & (pc_ >= 0) & (pc_ < zc.shape[1])
        pr_, pc_ = pr_[okq], pc_[okq]
        found, tried, why_s = None, 0, "the DEM shows no reservoir basin upstream of the dam"
        for lev, lev_name in levels:
            ends = seal_stops(core, z, zx0, zy0, scell, lev + margin_u, hold, cap,
                              core[-1] - core[0])
            c0, c1 = ends[0][1] or [0.0], ends[1][1] or [0.0]
            for i_, j_ in sorted(((i_, j_) for i_ in range(len(c0)) for j_ in range(len(c1))),
                                 key=lambda ij: (ij[0] + ij[1], max(ij))):
                ln_ = extend_line(core, ends[0][0], c0[i_], ends[1][0], c1[j_])
                fill = pool_fill(zc, zx0, zy0, rc_cell, lev, ln_, region, seed_m)
                tried += 1
                if fill is None or fill.sum() < 4:
                    break                    # no pool at this level; the next level, if any
                if len(pr_) and fill[pr_, pc_].any():
                    why_s = ("the pool at {} ({:.2f} {}) reaches the valley below the dam round "
                             "the dam connection, even run on {:,.0f} {u} past its ends".format(
                                 lev_name, lev, units.len_name, max(c0[-1], c1[-1]),
                                 u=units.len_name))
                    continue
                found = (lev, lev_name, c0[i_], c1[j_], ln_, fill, bool(ends[0][1]),
                         bool(ends[1][1]))
                break
            if found is not None:
                break
        if found is None:
            raise _Res2DFallback(why_s)
        lev, lev_name, e0, e1, ln_, reach, hi0, hi1 = found
        seal_s0 = float(e0)
        if crest_line is not None:
            crest_line = ln_
            crest_sc = float(crest_sc) + seal_s0
            dam_len = float(hcrest.cumlen(crest_line)[-1])
        else:
            dam_len = float(np.hypot(*(ln_[-1] - ln_[0])))
        A, B = ln_[0].copy(), ln_[-1].copy()
        seal_info = {"level": round(float(lev), 2), "level_is": lev_name,
                     "margin_ft": SEAL_MARGIN_FT, "past_start": round(float(e0), 1),
                     "past_end": round(float(e1), 1), "high_ground": [hi0, hi1],
                     "dam_line": round(dam_len_core, 1), "connection": round(dam_len, 1),
                     "tries": tried}
        if e0 > 0 or e1 > 0:
            notes.append("Dam connection (reservoir in the 2D area): run on {:,.0f} {u} past "
                         "its start and {:,.0f} {u} past its end{}, {:,.0f} {u} in all, so "
                         "HEC-RAS's initial fill of the pool stops at it (Soukup run4: the "
                         "pool filled round a 220 ft connection into the valley). The weir "
                         "there follows the higher of the ground and the top of dam.".format(
                             e0, e1, " to ground {:.1f} ft above {} ({:.2f} {u})".format(
                                 SEAL_MARGIN_FT, lev_name, lev, u=units.len_name)
                             if (hi0 or hi1) else "", dam_len, u=units.len_name))
            log(notes[-1])
        if not (hi0 and hi1) or lev < top_u:
            why_w = []
            if lev < top_u:
                why_w.append("ground below the top of dam runs round it, so it was checked at "
                             "the starting pool ({:.2f} {u})".format(lev, u=units.len_name))
            if not (hi0 and hi1):
                why_w.append("the ground past {} does not stay {:.1f} ft above {} within "
                             "{:,.0f} {u}, so the line stops there".format(
                                 "both ends" if not (hi0 or hi1) else
                                 ("its start" if not hi0 else "its end"), SEAL_MARGIN_FT,
                                 lev_name, cap, u=units.len_name))
            notes.append("WARNING: CHECK THE DAM CONNECTION in RAS Mapper: {}. The pool does "
                         "not reach the valley below the dam round it at that level.".format(
                             "; ".join(why_w)))
            log(notes[-1])

        def _outline(reach_, zc_):
            rp_ = _poly_from_mask(reach_, zx0, zy0, rc_cell, srs)
            rings_ = _rings(rp_.Simplify(rc_cell)) if rp_ is not None else []
            if not rings_:
                raise _Res2DFallback("the pool's outline could not be drawn")
            return (rings_[0][1], (float(np.nanmin(zc_[reach_])),
                                   float(reach_.sum()) * rc_cell ** 2), (reach_, zc_, RX, RY))

        reservoir, res_obs, res_reach = _outline(reach, zc)
        if ring_area(reservoir) < 0:
            reservoir = reservoir[::-1]
        if len(reservoir) > 500:
            reservoir = reservoir[np.linspace(0, len(reservoir) - 1, 500).astype(int)]
        # the bed carved to the storage curve where the terrain's pool holds less (3.116.0),
        # over the pool's own outline (3.120.0)
        if (report.get(rcarve.REPORT_KEY) or {}).get("applied"):
            hec_carve = {"applied": False, "why": "the run's own reservoir carve is in the "
                         "terrain already"}
        else:
            from . import reservoir_bed as rbed_
            try:
                hec_carve = carve_hec_terrain(
                    terrain_tif, srs, units, dam, P, d, ln_, tcell,
                    o.get("reservoir_carve_hec") or "on",
                    o.get("reservoir_bed") or settings.get("reservoir_bed") or
                    rbed_.DEFAULT_METHOD, os.path.join(out, "GIS"), log, clip_ring=reservoir)
            except Exception as e:                    # noqa: BLE001 - the carve is a refinement
                hec_carve = {"applied": False, "why": "failed: {}: {}".format(
                    type(e).__name__, e), "note": "WARNING: the reservoir bed was not carved "
                    "({}: {}); the HEC-RAS terrain holds the pool as the DEM shows it.".format(
                        type(e).__name__, e)}
            if hec_carve.get("note"):
                notes.append(hec_carve["note"])
                log(hec_carve["note"])
            if hec_carve.get("applied"):
                # the layout terrain again, carved (the pool's lowest ground, the IC point)
                z, zx0, zy0 = _warp(terrain_tif, srs, scell, bounds=tb_, alg="average")
                zc2 = z[:z.shape[0] // k_rc * k_rc, :z.shape[1] // k_rc * k_rc]
                zc2 = np.nanmin(zc2.reshape(zc2.shape[0] // k_rc, k_rc, zc2.shape[1] // k_rc,
                                            k_rc), axis=(1, 3)) if k_rc > 1 else zc2
                res_obs = (float(np.nanmin(zc2[reach])), res_obs[1])
                res_reach = (reach, zc2, RX, RY)
    wcell = tcell if dam_len / tcell <= 20000 else dam_len / 20000.0
    pad = toe_off + max(4 * wcell, 1.5 * cell)
    dam_poly = np.asarray(crest_line if crest_line is not None else [A, B], float)  # v3.10.22
    if edge_line is None:
        edge_line = np.asarray([edge_A, edge_B], float)
    wb = (dam_poly[:, 0].min() - pad, dam_poly[:, 1].min() - pad, dam_poly[:, 0].max() + pad,
          dam_poly[:, 1].max() + pad)
    zw, wx0, wy0 = _warp(terrain_tif, srs, wcell, bounds=wb, alg="bilinear")
    npts = int(min(MAX_WEIR_POINTS * 8, max(10, dam_len / max(wcell, 1e-9))))
    if crest_line is not None:
        st = np.linspace(0.0, dam_len, npts)
        line = hcrest.point_at(dam_poly, st)
    else:
        line = np.linspace(0.0, 1.0, npts)[:, None] * (B - A)[None, :] + A[None, :]
        st = np.hypot(*(line - A).T)
    zl = _sample(zw, wx0, wy0, wcell, line)
    weir_z = np.where(np.isfinite(zl), np.maximum(zl, top_u), top_u)
    s2, e2 = simplify_profile(st, weir_z, units.from_ft(0.1), MAX_WEIR_POINTS)
    weir = [(round(float(a), 2), round(float(b), 2)) for a, b in zip(s2, e2)]
    if crest_line is not None:
        # the crest vertices (perimeter vertices) and points on the segments between them
        conn_line = [tuple(map(float, q)) for q in densify(dam_poly, max(dam_len / 16.0, cell))]
    else:
        conn_line = [tuple(A)] + [tuple(p) for p in densify([A, B], max(dam_len / 16.0, cell))[1:-1]] \
            + [tuple(B)]
    # TIER 2 fix: a moved inflow point must lie inside the 2D area
    if inflow_status["status"] == "moved" and inflow_m is not None:
        if not _polygon([tuple(q) for q in perim]).Contains(_point(*inflow_m)):
            inflow_status.update(status="rejected", why=inflow_status.get("why", "") +
                                 "; the point found downstream lies outside the 2D area")
            notes.append("The moved inflow point lies outside the 2D area; it is not used.")
            inflow_m = None

    # breach centre: where the run's breach inflow point (the low ground at the toe that
    # the runner found) projects onto the dam line; without it, the lowest ground along the
    # toe within the crest around the dam point
    ab = (B - A) / (dam_len or 1.0)
    sP = float(np.dot(P - A, ab))
    # TIER 2 fix: a point walked down the DEM (no flow path) may sit at the foot of a hill to
    # one side, so it moves the inflow only, not the breach centre
    if crest_line is not None:
        # v3.10.22: chosen along the traced crest (hecras_crest.pick_breach)
        sc = float(crest_sc)
        O_, ab_, d_ = hcrest.frame_at(dam_poly, sc)
        toe_xy = O_ + ab_ * sc + d_ * toe_off
        centre_how = crest_rec.get("breach_how") or "along the traced crest"
    elif inflow_m is not None and inflow_status.get("how") != "the steepest descent of the DEM":
        sc = float(np.dot(inflow_m - A, ab))
        toe_xy = inflow_m
        centre_how = "the run's breach inflow point projected onto the dam line"
    else:
        toe = line + d[None, :] * toe_off
        zt = _sample(zw, wx0, wy0, wcell, toe)
        crest_len_u = (units.from_ft(dam.crest_length_ft) if dam.crest_length_ft else
                       dam_len_core)
        win = np.abs(st - sP) <= max(0.5 * crest_len_u, 3 * tcell)
        if np.isfinite(zt[win]).any():
            k_ = int(np.nanargmin(np.where(np.isfinite(zt[win]), zt[win], np.inf)))
            sc = float(st[win][k_])
            toe_xy = toe[win][k_]
        else:
            sc, toe_xy = sP, P + d * toe_off
        centre_how = "lowest ground at the toe near the dam point"
    bvals, wse0_ft, trig_ft, bnotes = breach_values(dam, params, units, dam_len)
    notes += bnotes
    # v3.10.22: the HEC-RAS failure mode that opens the breach the way the plugin routed it
    hmode = str(o.get("hec_breach_mode") or "failure_mode").strip().lower()
    if hmode not in HEC_BREACH_MODES:
        raise HecRasModelError("hec_breach_mode must be one of {} (got {!r})".format(
            ", ".join(HEC_BREACH_MODES), hmode))
    method = str(params.get("method") or "")
    if hmode == "match_plugin" and bvals.get("piping") and method != brmod.METHOD_PIPING_ORIFICE:
        bvals["piping"] = False
        bvals["piping_elev"] = None
        notes[:] = [n for n in notes if not n.startswith("Initial piping elevation")]
        notes.append("Breach: HEC-RAS failure mode 'Overtopping' (the breach deepens from the "
                     "top and widens linearly), because the plugin's '{}' breach is routed that "
                     "way; HEC-RAS 'Piping' (a pipe that grows, then collapses) gives a later, "
                     "lower peak (option hec_breach_mode='failure_mode').".format(method))
    bvals["hec_mode"] = "piping" if bvals.get("piping") else "overtopping"
    half = 0.5 * bvals["bottom_width"] + bvals["left_slope"] * (top_u - bvals["bottom_elev"])
    # on the dam itself, not on the pieces run on to high ground (3.120.0; no pieces: the line)
    s_lo, s_hi = seal_s0, seal_s0 + dam_len_core
    sc = min(max(sc, s_lo + half), max(s_hi - half, s_lo + half))
    bvals["center_station"] = round(sc, 1)
    # v3.10.22: the straight frame at the breach (origin, along, downstream): the dam line's
    # own for the straight line; the crest segment's at the breach for the traced crest
    Ob, abb, db = hcrest.frame_at(dam_poly, sc) if crest_line is not None else (A, ab, d)
    bvals["trigger_wse"] = units.from_ft(trig_ft)
    if bvals["trigger_wse"] is not None and abs(trig_ft - wse0_ft) < 1e-6:
        # sunny day: breach as soon as the run starts (pool starts at the trigger)
        bvals["trigger_wse"] = units.from_ft(wse0_ft - 0.01)
    # --- v3.10.17: site checks; the breach invert against the ground below the dam -----
    # toe ground: the lowest ground just past the embankment toe across the breach (the 2D
    # cells the breach flows into), else the ground at the toe point
    bw = float(bvals["bottom_width"])
    half_w = max(0.5 * bw, cell)
    ss = np.linspace(sc - half_w, sc + half_w, max(3, int(math.ceil(2 * half_w / wcell)) + 1))
    tt = np.linspace(toe_off, toe_off + cell, max(3, int(math.ceil(cell / wcell)) + 1))
    SS, TT = np.meshgrid(ss, tt)
    band = (Ob[None, :] + SS.reshape(-1)[:, None] * abb[None, :] +
            TT.reshape(-1)[:, None] * db[None, :])
    zb_ = _sample(zw, wx0, wy0, wcell, band)
    gb = float(_sample(zw, wx0, wy0, wcell, [toe_xy])[0])
    toe_u = (float(np.nanmin(zb_)) if np.isfinite(zb_).any() else
             (gb if np.isfinite(gb) else None))
    to_ft = (lambda v: None if v is None else float(v) * units.L / FT)
    problems, snotes = breach_site_check(to_ft(bvals["bottom_elev"]), to_ft(toe_u),
                                         dam.top_of_dam_ft, dam.dam_height_ft)
    ev, res = storage_curve(dam, units)
    curve_area_ac = res.m * res.vt / res.ht / 4046.8564224
    if res_obs is not None:
        g_ft, a_ac = to_ft(res_obs[0]), res_obs[1] * units.L ** 2 / 4046.8564224
    else:
        g_ft = a_ac = None
    p2, n2, sstats = storage_site_check(res.bottom / FT, curve_area_ac, g_ft, a_ac,
                                        dam.top_of_dam_ft, dam.dam_height_ft)
    allow = allow_bad_site(o)
    scope = str(o.get("site_scope") or "breach").strip().lower()
    if scope not in SITE_SCOPES:
        raise HecRasModelError("site_scope must be one of {} (got {!r})".format(
            ", ".join(SITE_SCOPES), scope))
    if scope == "hydrograph":
        # the plan has no breach and a dry reservoir: these checks judge a model that is not
        # built; the inflow point has its own check (inflow_check)
        for q in problems + p2:
            notes.append("Site check for the breach model (not used: hydrograph-inflow plan, "
                         "no breach, dry reservoir): " + q)
    else:
        site_gate(problems + p2, allow, notes)
    notes += snotes + n2
    site = {"toe_ground_ft": None if toe_u is None else round(to_ft(toe_u), 2),
            "breach_bottom_run_ft": round(to_ft(bvals["bottom_elev"]), 2),
            "top_of_dam_ft": round(float(dam.top_of_dam_ft), 2),
            "dam_height_ft": round(float(dam.dam_height_ft), 2),
            "storage": sstats, "problems": problems + p2, "scope": scope,
            "overridden": bool(problems + p2) and scope == "breach",
            "breach_bottom_raised_ft": 0.0}
    # the breach must not open below the cells it flows into (HEC-RAS: 'weir breach lower than
    # the cells they are connected to'): raise its bottom to the toe ground. The storage below
    # cannot drain onto the ground there anyway; the note says how much stays behind.
    if toe_u is not None and bvals["bottom_elev"] < toe_u - 1e-6:
        old_b = bvals["bottom_elev"]
        new_b = math.ceil(toe_u * 100.0) / 100.0
        kept = float(res.volume(new_b * units.L)) / ACFT
        bvals["bottom_elev"] = new_b
        if bvals.get("piping") and bvals.get("piping_elev") is not None and \
                bvals["piping_elev"] <= new_b:
            bvals["piping_elev"] = round(new_b + 0.5 * (top_u - new_b), 2)
            notes.append("Initial piping elevation moved to {:.2f} {}, half way up the raised "
                         "breach.".format(bvals["piping_elev"], units.len_name))
        site["breach_bottom_raised_ft"] = round(to_ft(new_b - old_b), 2)
        notes.append("Breach bottom raised {:.1f} ft, from {:.2f} to {:.2f} {u}: the lowest "
                     "ground just downstream of the dam in the breach. HEC-RAS cannot drain the "
                     "reservoir below the ground the breach flows onto; {:,.0f} acre-ft ({:.0f} % "
                     "of the {:,.0f} acre-ft at the top of dam) stays in the reservoir.".format(
                         to_ft(new_b - old_b), old_b, new_b, kept,
                         100.0 * kept / max(dam.storage_top_acft, 1e-9), dam.storage_top_acft,
                         u=units.len_name))
        half = 0.5 * bvals["bottom_width"] + bvals["left_slope"] * (top_u - new_b)
        sc = min(max(sc, s_lo + half), max(s_hi - half, s_lo + half))
        bvals["center_station"] = round(sc, 1)
        if crest_line is not None:
            Ob, abb, db = hcrest.frame_at(dam_poly, sc)
    # the breach opening through the downstream half of the embankment, cut into the terrain
    # to the breach bottom (lowered only), so the 2D cells along the breach reach its bottom
    cut = None
    if o.get("breach_cut", True):
        cw = 0.5 * max(bw, 2.0 * tcell)
        cut = cut_breach_channel(terrain_tif, Ob, abb, db, sc - cw, sc + cw, toe_off + cell,
                                 bvals["bottom_elev"],
                                 t_min=-(us_toe_off + cell) if res2d else 0.0)
        cut.update(width=round(2 * cw, 1), length=round(toe_off + cell, 1),
                   z=round(bvals["bottom_elev"], 2))
        if res2d:
            cut["upstream_length"] = round(us_toe_off + cell, 1)
        if cut["cells"]:
            notes.append("Terrain: the breach opening ({:,.0f} {u} wide, {}from the dam line "
                         "{:,.0f} {u} downstream) is cut to the breach bottom {:.2f} {u} in the "
                         "terrain GeoTIFF ({:,} cells, lowered by up to {:.1f} {u}), so the 2D "
                         "cells at the breach reach its bottom.".format(
                             2 * cw, "{:,.0f} {} upstream and ".format(us_toe_off + cell,
                                                                     units.len_name)
                             if res2d else "", toe_off + cell, bvals["bottom_elev"],
                             cut["cells"], cut["max_cut"], u=units.len_name))
    site["breach_cut"] = cut
    # --- v3.10.22: the spillway as a notch in the dam weir ------------------------------
    spill_info = None
    sp = spillway_spec(dam_folder, o)
    if sp is not None:
        crest_u, width_u = units.from_ft(sp[0]), units.from_ft(sp[1])
        st_u = None if sp[2] is None else units.from_ft(sp[2])
        half_t = 0.5 * bvals["bottom_width"] + bvals["left_slope"] * (top_u - bvals["bottom_elev"])
        if crest_u >= top_u - 1e-6:
            notes.append("Spillway not added: its crest {:.2f} {} is not below the top of dam."
                         .format(crest_u, units.len_name))
        else:
            # 3.120.0: on the dam (stations from its start), not on the pieces run on past it
            ss_, why_ = spillway_stations(dam_len_core, width_u, sc - half_t - seal_s0,
                                          sc + half_t - seal_s0, st_u,
                                          margin=min(cell, max(0.0, 0.1 * dam_len_core)))
            if ss_ is not None:
                ss_ = (round(ss_[0] + seal_s0, 2), round(ss_[1] + seal_s0, 2))
            if ss_ is None:
                notes.append("Spillway not added: {}.".format(why_))
            else:
                weir = add_spillway_notch(weir, ss_[0], ss_[1], crest_u)
                spill_info = {"crest": round(crest_u, 2), "width": round(width_u, 2),
                              "stations": [round(ss_[0], 2), round(ss_[1], 2)],
                              "source": sp[3], "as": "notch in the dam connection's weir",
                              "weir_coef": units.weir_coef(SPILLWAY_WEIR_COEF)}
                notes.append("Spillway: a {:,.0f} {u} notch at {:.2f} {u} in the dam weir, "
                             "stations {:,.0f} to {:,.0f} ({}; {}). HEC-RAS counts the breach "
                             "flow inside the connection's 'Weir Flow' (Total - Weir is 0): "
                             "read the breach flow from the connection's 'Breaching Variables' "
                             "('Breach Flow'); the spillway is 'Total Flow' minus 'Breach "
                             "Flow'.".format(width_u, crest_u, ss_[0], ss_[1], sp[3],
                                                   "centred where given" if st_u is not None
                                                   else "at the end of the dam line farther "
                                                   "from the breach", u=units.len_name))

    # --- 3.116.0: the reservoir inside the 2D area -----------------------------------
    res_zone, ic_xy = None, None
    if res2d:
        progress(66, "reservoir in the 2D area")
        half_band = max(toe_off, us_toe_off, 2.5 * cell) + cell
        ring2, res_zone, why2 = reservoir_2d_perimeter(perim, reservoir, dam_poly, half_band,
                                                       cell)
        icp = None
        if ring2 is not None:
            icp = pick_ic_point(res_reach[0], res_reach[1], res_reach[2], res_reach[3],
                                dam_poly, ring2, cell)
            if icp is None:
                why2 = "no pool cell inside the 2D area away from the dam line for the IC point"
        if ring2 is None or icp is None:
            # 3.120.0: build_model builds the storage-area layout, with this as its warning
            raise _Res2DFallback(why2)
        else:
            a_down = abs(ring_area(perim))
            perim = ring2
            ic_xy, ic_ground = icp
            wse0_u = units.from_ft(wse0_ft)
            v_u, a_u, low_u = pool_volume(terrain_tif, srs, reservoir, wse0_u, tcell)
            v_ac = v_u * units.L ** 3 / ACFT
            _, res_c = storage_curve(dam, units)
            v_curve = float(res_c.volume(wse0_ft * FT)) / ACFT
            res2d_info.update(
                ic_point={"name": IC_POINT_NAME, "xy": [round(float(v), 3) for v in ic_xy],
                          "ground": round(ic_ground, 2), "wse": round(wse0_u, 2)},
                area=round(abs(ring_area(perim)), 1), area_below_dam=round(a_down, 1),
                pool_volume_acft=round(v_ac, 1), curve_volume_acft=round(v_curve, 1),
                pool_area_ac=round(a_u * units.L ** 2 / 4046.8564224, 1),
                pool_lowest=None if low_u is None else round(low_u, 2),
                half_band=round(half_band, 1), carve=hec_carve, seal=seal_info)
            notes.append(
                "Reservoir: inside the 2D area (Soukup run3 layout, HEC-RAS 6.6): the run's "
                "flooded area, not cut at the dam ({:,.0f} {u}2), joined with the pool {:g} "
                "cells past its shoreline and a band {:,.0f} {u} each side of the dam line "
                "({:,.0f} {u}2 in all); the dam is a 2D-to-2D connection on the crest, run on "
                "to high ground past its ends. The pool starts at {:.2f} "
                "{u} at the IC point '{}' ({:.1f}, {:.1f}; ground {:.2f} {u}). The terrain holds "
                "{:,.0f} acre-ft below that level inside the reservoir outline ({:,.0f} ac), the "
                "storage curve {:,.0f} acre-ft ({:+.0f} %).".format(
                    a_down, RES2D_SHORE_CELLS, half_band, abs(ring_area(perim)), wse0_u,
                    IC_POINT_NAME, ic_xy[0], ic_xy[1], ic_ground, v_ac,
                    res2d_info["pool_area_ac"], v_curve,
                    100.0 * (v_ac - v_curve) / max(v_curve, 1e-9), u=units.len_name))
            log(notes[-1])
            off_ = (v_ac - v_curve) / max(v_curve, 1e-9)
            if abs(off_) > RES2D_VOLUME_WARN:
                # the 2D area routes the terrain's pool, not the curve's: a pool far off the
                # curve gives a different breach (Soukup run3: 997 of 1,116 acre-ft, peak
                # 7,322 cfs against the plugin's 12,240)
                notes.append("WARNING: CHECK THE RESERVOIR: the pool on the HEC-RAS terrain "
                             "holds {:,.0f} acre-ft below the starting pool, {:+.0f} % against "
                             "the storage curve's {:,.0f}. {} Check the reservoir outline in "
                             "the layout, the dam's storage record and the DEM datum, or build "
                             "with reservoir='storage_area' to route the curve.".format(
                                 v_ac, 100.0 * off_, v_curve,
                                 "The carve could not make up the difference." if off_ < 0
                                 else "The terrain holds more than the curve (the carve only "
                                 "lowers ground)."))
                log(notes[-1])

    # --- 3.183.0: fill narrow inward (reflex) perimeter notches (core/hecras_perim) ---
    # Besides the sharp CONVEX corners the chamfer handles, a narrow CONCAVE needle (a one-
    # vertex inward notch about a cell wide) makes HEC-RAS place cells on both sides of its tip
    # that it cannot connect -> "N face errors detected on the perimeter of the mesh" (exit 6).
    # despike_ring drops convex needles and the chamfer skips reflex corners, so nothing caught
    # this. Here the tip is dropped (joining its neighbours) when that fills only a sub-cell
    # sliver, for EVERY layout (the default grid is the one that hit this on Absaraka ND00199).
    # Runs before the boundary lines, the computation points and the grid / gmsh / CVT layout
    # read `perim`; the dam connection and breach are protected (same as the chamfer below).
    if len(perim) >= 4:
        perim, _nf_info = hperim.fill_sharp_notches(
            perim, float(cell), protect_lines=[np.asarray(dam_poly, float)],
            protect_pts=[np.asarray(Ob + abb * sc, float)], protect_tol=2.0 * cell)
        _nf_note = hperim.notch_note(_nf_info, units.len_name)
        if _nf_note:
            notes.append(_nf_note)
            log(_nf_note)

    # --- 3.177.0: chamfer over-sharp perimeter corners (core/hecras_perim) ------------
    # HEC-RAS builds the 2D boundary faces from the perimeter polygon alone; a corner sharper
    # than ~40 deg at a ~100 ft cell slivers a boundary face ("face errors detected on the
    # perimeter of the mesh", exit 6). despike_ring drops corners sharper than 20 deg; the
    # 20-40 deg band is blunted here instead (set back along each edge), keeping the flooded
    # footprint, and before the boundary lines, the computation points, the CVT / gmsh layout
    # and the perimeter pre-check all read `perim`. Corners near the dam connection or the
    # breach are left (their vertices are snapped to by the crest / breach / structure steps).
    # On by default only with the CVT layout (so a CVT package needs no hand edit of the .g01);
    # the grid / gmsh default leaves it off and stays byte-identical.
    # (mesh_mode, pc_cfg, pc_on and pc_auto were resolved before any work, above.)
    pc_moved = 0
    if pc_on and len(perim) >= 3:
        perim, _pc_info = hperim.chamfer_ring(
            perim, min_deg=pc_cfg["deg"], setback=float(units.from_ft(pc_cfg["setback_ft"])),
            protect_lines=[np.asarray(dam_poly, float)],
            protect_pts=[np.asarray(Ob + abb * sc, float)], protect_tol=2.0 * cell)
        pc_moved = len(_pc_info["chamfered"])
        _pc_note = hperim.note(_pc_info, units.len_name)
        if _pc_note:
            notes.append(_pc_note)
            log(_pc_note)

    # --- boundary: normal depth where the valley leaves the 2D area ---------------
    progress(70, "downstream boundary")
    dens = np.asarray(densify(perim, cell / 2.0, closed=True))
    zp = _sample(z, zx0, zy0, scell, dens)
    dam_seg_d = point_segment_distance(dens[:, 0], dens[:, 1],
                                       dam_poly if res2d else edge_line)
    ok = np.isfinite(zp) & (dam_seg_d > side + cell)
    if res_zone is not None:
        # 3.116.0: no outflow line on the reservoir or round the dam. 3.120.0: nor on the run's
        # flooded area round the reservoir (the 2D area is no longer cut at the dam)
        zone_ = res_zone.Buffer(side + cell, 4)
        ok &= np.array([not zone_.Contains(_point(*q)) for q in dens])
    if not ok.any():
        raise HecRasModelError("no ground along the 2D perimeter away from the dam")
    zq = np.where(ok, zp, np.inf)
    i0 = int(np.argmin(zq))
    zmin = float(zq[i0])
    dmax = float(np.nanmax(dep[np.isfinite(dep)])) if np.isfinite(dep).any() else 1.0
    end_depth = dep[rr[far], cc[far]]
    h_bc = units.from_ft(max(10.0, 1.5 * float(np.nanmax(end_depth)) if len(end_depth) else 10.0))
    n = len(dens)
    lo = hi = i0
    lim = n // 3
    while hi - i0 < lim and ok[(hi + 1) % n] and zp[(hi + 1) % n] <= zmin + h_bc:
        hi += 1
    while i0 - lo < lim and ok[(lo - 1) % n] and zp[(lo - 1) % n] <= zmin + h_bc:
        lo -= 1
    idx = [(i % n) for i in range(lo, hi + 1)]
    if len(idx) < 2:
        idx = [(i0 - 1) % n, i0, (i0 + 1) % n]
    bc = _offset_outward(dens, idx, BC_OFFSET_CELLS * cell)
    if len(bc) > MAX_ARC_POINTS:
        bc = bc[np.linspace(0, len(bc) - 1, MAX_ARC_POINTS).astype(int)]
    exit_xy = dens[i0]
    # valley slope at the exit: along the run's flow path when known, else dam toe to exit
    slope, how = None, ""
    if path_m is not None and len(path_m) > 2:
        j = int(np.argmin(np.hypot(*(path_m - exit_xy).T)))
        if np.hypot(*(path_m[j] - exit_xy)) < 3 * side + end:
            along = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(path_m, axis=0).T))])
            back = units.from_ft(2640.0)
            k2 = int(np.searchsorted(along, along[j] - back))
            k2 = max(0, min(k2, j - 1))
            zz2 = _sample(z, zx0, zy0, scell, path_m[[k2, j]])
            Lp = along[j] - along[k2]
            if np.isfinite(zz2).all() and Lp > 0:
                slope, how = (zz2[0] - zz2[1]) / Lp, "along the run's flow path, the last " \
                    "{:,.0f} {} before the boundary".format(Lp, units.len_name)
    if slope is None or not slope > 0:
        ref = inflow_m if inflow_m is not None else (Ob + abb * sc + db * toe_off)
        zr = _sample(z, zx0, zy0, scell, [ref])[0]
        Lr2 = float(np.hypot(*(exit_xy - ref)))
        slope = (zr - zmin) / Lr2 if (np.isfinite(zr) and Lr2 > 0) else 0.001
        how = "average fall from the dam toe to the boundary (straight line)"
    slope = float(min(max(slope, 1e-4), 0.05))
    if sv["outflow"] == "none":
        # 3.162.0 (Absaraka 78 h build): no outflow at all - the perimeter is a closed wall, so
        # the water stays in the (widened) 2D area; the slope is only reported
        bc = np.zeros((0, 2))
        outflow_info["closed"] = True
        notes.append("Outflow: none (outflow 'none'): no normal-depth boundary; the whole "
                     "perimeter is a closed wall and the run's water stays in the 2D area. Make the "
                     "2D area wide enough (domain_extent) and the simulation long enough "
                     "(sim_hours) for the flood to come to rest.")
        log(notes[-1])
    # 3.10.85: normal-depth outflow edges wherever the run's flood reaches the perimeter (away
    # from the dam and from the main line), as the ANUGA run's own edges let water out
    outflow_lines = []
    if sv["outflow"] not in ("single", "none"):
        reached = _reached(wet, dx0, dy0, acell, dens)
        blocked = ~ok
        for i in idx:
            for k_ in range(-2, 3):
                blocked[(i + k_) % n] = True
        runs = hsol.wet_runs(reached, blocked, int(math.ceil(2.0 * sv["outflow_min_cells"])))
        for k_, r_ in enumerate(runs):
            ln_ = dens[r_]
            if len(ln_) > MAX_ARC_POINTS:
                ln_ = ln_[np.linspace(0, len(ln_) - 1, MAX_ARC_POINTS).astype(int)]
            outflow_lines.append({"name": hsol.OUTFLOW_NAME.format(k_ + 1),
                                  "line": [tuple(map(float, q)) for q in ln_], "slope": slope})
        outflow_info["lines"] = [{"name": q["name"], "points": len(q["line"]),
                                  "length": round(float(np.sum(np.hypot(*np.diff(
                                      np.asarray(q["line"]), axis=0).T))), 1)}
                                 for q in outflow_lines]
        outflow_info["perimeter_reached_frac"] = round(float(np.mean(reached & ok)), 4)
        if outflow_lines:
            notes.append("Outflow: {} more normal-depth line(s) ({:,.0f} {} of perimeter) where "
                         "the run's flood reaches the 2D area's edge, friction slope {:.5f} as "
                         "the main line.".format(len(outflow_lines), sum(
                             q["length"] for q in outflow_info["lines"]), units.len_name, slope))

    # --- 2D computation points -----------------------------------------------------
    progress(80, "2D computation points")
    pxmin, pymin = perim.min(axis=0)
    pxmax, pymax = perim.max(axis=0)
    gx0 = math.floor(pxmin / cell) * cell + cell / 2.0
    gy1 = math.ceil(pymax / cell) * cell - cell / 2.0
    gnx = int(math.ceil((pxmax - gx0) / cell)) + 1
    gny = int(math.ceil((gy1 - pymin) / cell)) + 1
    mds = gdal.GetDriverByName("MEM").Create("", gnx, gny, 1, gdal.GDT_Byte)
    mds.SetGeoTransform((gx0 - cell / 2.0, cell, 0.0, gy1 + cell / 2.0, 0.0, -cell))
    vds = ogr.GetDriverByName("Memory").CreateDataSource("p")
    lyr = vds.CreateLayer("p", srs, ogr.wkbPolygon)
    f_ = ogr.Feature(lyr.GetLayerDefn())
    f_.SetGeometry(_polygon(perim))
    lyr.CreateFeature(f_)
    gdal.RasterizeLayer(mds, [1], lyr, burn_values=[1])
    inside = mds.GetRasterBand(1).ReadAsArray().astype(bool)
    pr, pc = np.nonzero(inside)
    px = gx0 + pc * cell
    py = gy1 - pr * cell
    # drop points too close to the perimeter (they would make sliver cells)
    edge = np.zeros_like(inside)
    edge[1:-1, 1:-1] = ~(inside[:-2, 1:-1] & inside[2:, 1:-1] & inside[1:-1, :-2] &
                         inside[1:-1, 2:])
    edge |= inside & False
    edge[[0, -1], :] = True
    edge[:, [0, -1]] = True
    near_edge = edge[pr, pc]
    keep = np.ones(len(px), bool)
    if near_edge.any():
        dd = point_segment_distance(px[near_edge], py[near_edge],
                                    list(map(tuple, perim)) + [tuple(perim[0])])
        keep[np.nonzero(near_edge)[0][dd < 0.3 * cell]] = False
    pts = np.column_stack([px[keep], py[keep]])
    if len(pts) < 10:
        raise HecRasModelError("the 2D area has fewer than 10 cells at {} {}; choose a "
                               "smaller cell size".format(cell, units.len_name))

    # v3.10.22: gmsh point layout instead of the grid (optional; HEC-RAS still makes the cells)
    seeds_info = {"asked": seeds_mode, "used": "grid", "grid_points": int(len(pts))}
    # 3.176.0: opt-in CVT point layout (NDBREACH_HECRAS_MESH=cvt; core/boannmesh_cvt). Default
    # (unset / 'hec') never enters this branch, so the export stays byte-identical. The CVT points
    # replace the grid here, before the breakline enforcement, barrel anchoring, culvert notches
    # and the boannmesh gate below, so those all still run on the CVT points.
    if mesh_mode == "cvt":
        progress(82, "CVT computation points")
        try:
            structs = _seed_structures(o, report, to_model, perim, cell, terrain_tif, srs, units,
                                       log)
            bx = np.asarray(Ob + abb * sc, float).reshape(1, 2)
            # (not `dam`: that name is the run's DamData, read again further down)
            dam_line = [tuple(q) for q in dam_poly]
            feats = [(bx, toe_off + 10.0 * cell, 0.5 * cell),      # finer at the breach
                     (dam_line, 1.5 * cell, 0.6 * cell)]           # finer along the dam connection
            lines = [dam_line]
            if path_m is not None and use_path_dir:
                # the run's raw trace follows the DEM cells at right angles and has a vertex per
                # cell: simplify, smooth and resample it as the channel breaklines do (and keep
                # only its stretch inside the 2D area) before it steers the size field
                ch = hbl.channel_centre(path_m, perim, np.asarray(dam_poly, float), cell, cell,
                                        cell)
                if len(ch) >= 2:
                    ch = [tuple(q) for q in ch]
                    lines.append(ch)
                    feats.append((ch, 1.5 * cell, 0.75 * cell))
            for s in structs:
                lines.append(s["line"])
                feats.append((s["line"], 2.0 * cell, float(s["size"])))
            res = cvt.generate(perim, cell, lines=lines,
                               refine=cvt.refine_from_features(feats), target_count=len(pts))
        except Exception as e:                             # noqa: BLE001 - fall back to the grid
            cvt_why = "{}: {}".format(type(e).__name__, e)
            if pc_auto and pc_moved:
                # the chamfer was on only because of CVT and has already moved the perimeter
                # (and the boundary lines built on it): rebuild the whole export on the grid
                raise _CvtFallback(cvt_why)
            seeds_info.update(cvt_why=cvt_why, cvt_failed=True)
            notes.append("WARNING: CVT computation points were asked for but failed ({}); the "
                         "regular {:g} {} grid was used.{}".format(
                             cvt_why, cell, units.len_name,
                             " The perimeter chamfer stays on (set by option): {} corner(s) of "
                             "the 2D perimeter were moved, see the chamfer note.".format(pc_moved)
                             if pc_moved else ""))
            log(notes[-1])
        else:
            pts = res["points"]
            sf = res["sizefield"]
            seeds_info.update(used="cvt", grid_points=int(len(pts)),
                              cvt_scale=round(res["scale"], 3),
                              cvt_junctions=int(len(res["junctions"])),
                              cvt_h=[round(float(sf.H.min()), 2), round(float(sf.H.max()), 2)])
            notes.append("Computation points from a CVT ({:,} points; size field {:g}-{:g} {u}, "
                         "grade {:g}; {} breakline junction(s)). HEC-RAS rebuilds the cells from "
                         "them.".format(len(pts), float(sf.H.min()), float(sf.H.max()), cvt.GRADE,
                                        len(res["junctions"]), u=units.len_name))
            log(notes[-1])
    if seeds_mode == "gmsh" and seeds_info.get("used") != "cvt":
        progress(82, "gmsh computation points")
        try:
            spts, sinf = hseeds.make_seeds(
                perim, cell, options=o, dam_line=[tuple(q) for q in dam_poly], downstream=d,
                breach_xy=Ob + abb * sc, breach_len=toe_off + 2.0 * cell, breach_dir=db,
                channel=(path_m if (path_m is not None and use_path_dir) else None),
                structures=_seed_structures(o, report, to_model, perim, cell, terrain_tif, srs,
                                            units, log))
        except hseeds.SeedError as e:
            seeds_info["why"] = str(e)
            notes.append("gmsh computation points were asked for but not used ({}); the regular "
                         "{:g} {} grid was used.".format(e, cell, units.len_name))
            log("WARNING: " + notes[-1])
        else:
            pts = spts
            seeds_info.update(used="gmsh", **sinf)
            notes.append("Computation points from gmsh {} ({:,} points; spacing {:g} {u} along "
                         "the dam and breach, {:g} along the channel, {:g} elsewhere). HEC-RAS "
                         "makes the cells from them.".format(
                             sinf["gmsh_version"], len(pts), sinf["sizes"]["dam_spacing"],
                             sinf["sizes"]["channel_spacing"], cell, u=units.len_name))
            log(notes[-1])
    # v3.10.22: breaklines along the breach cut and the channel, an even row along the dam,
    # built into the points (HEC-RAS keeps a given point layout as it is and does not enforce
    # breaklines in it; see hecras_breaklines)
    bl_info, bl_lines, bl_dam = None, [], None
    if o.get("breaklines", True):
        if seeds_info.get("used") == "gmsh":
            zs = seeds_info.get("sizes") or {}
            bsp = {"dam": zs.get("dam_spacing"), "breach": zs.get("breach_spacing"),
                   "channel": zs.get("channel_spacing")}
        else:
            # 3.10.85: finer dam connection and breach rows when NDBREACH_HECRAS_CONN_SPACING
            # is set (conn_spacing x cell; auto = the breakline default, 0.5 cell)
            bsp = (None if sv["conn_spacing"] is None else
                   {"dam": sv["conn_spacing"] * cell, "breach": sv["conn_spacing"] * cell})
        bcw = 0.5 * max(bw, 2.0 * tcell)
        bplan = hbl.plan(perim, cell, [tuple(q) for q in dam_poly], db,
                         breach=(Ob + abb * sc, bcw, toe_off + cell, 0.5 * bw)
                         if cut is not None else None,
                         # 3.10.76: the channel band (class 'channel') takes the path
                         path=(path_m if (path_m is not None and use_path_dir
                                          and not band_channel) else None),
                         spacing=bsp, two_sided=res2d)
        n0 = len(pts)
        pts, bst = hbl.enforce(pts, perim, bplan)
        prot = bst.pop("_protected")
        bl_lines = [{"name": b["name"], "line": [tuple(map(float, q)) for q in b["line"]],
                     "near": float(b["near"]), "far": float(b["far"])} for b in bplan["lines"]]
        bl_dam = (float(bplan["dam"]["near"]), float(bplan["dam"]["far"]))
        bl_info = dict(bst, points_before=int(n0), dam_spacing=round(bl_dam[0], 2),
                       lines=[{"name": b["name"], "near": round(b["near"], 2),
                               "far": round(b["far"], 2),
                               "length": round(hbl.length(b["line"]), 1)} for b in bl_lines],
                       skipped=bplan["skipped"],
                       channel_length=bplan.get("channel_length"))
        bdam = (bplan["dam"] or {}).get("breach")
        if bdam:
            bl_info["breach_dam_spacing"] = round(float(bdam["near"]), 2)
            # v2d: the dam-row cells centred on the bottom corners straddle them; the flat cut
            # runs a little past each corner (breach_corner_margin), then the breach's side
            # slopes, so those cells reach the invert (v2c: a face on the corner, the cell
            # beside it 2.8-3.4 ft above the invert in HEC-RAS)
            if cut is not None:
                cm = breach_corner_margin(tcell, float(bdam["near"]))
                fh = max(bcw, float(bdam["half"]) + cm)
                cut2 = cut_breach_channel(terrain_tif, Ob, abb, db, sc - fh, sc + fh,
                                          toe_off + cell, bvals["bottom_elev"],
                                          side_slope=max(float(bvals.get("left_slope") or 0),
                                                         float(bvals.get("right_slope") or 0))
                                          or None, z_top=top_u,
                                          t_min=-(us_toe_off + cell) if res2d else -1.5 * tcell)
                up_c = (us_toe_off + cell) if res2d else 1.5 * tcell
                cut.update(corner_margin=round(cm, 2), flat_width=round(2 * fh, 1),
                           upstream=round(up_c, 1),
                           side_slope=bvals.get("left_slope"),
                           corner_cells=cut2["cells"],
                           corner_max_cut=round(cut2["max_cut"], 2))
                notes.append("Terrain: the breach cut runs {:.1f} {u} past each bottom corner "
                             "({:,.0f} {u} flat), then rises at the breach's side slope {:g}:1, "
                             "and starts {:.0f} {u} upstream of the dam line ({}), so the "
                             "dam-row cells centred on the corners reach the breach bottom "
                             "({:,} more terrain cells lowered, by up to {:.1f} {u})."
                             .format(cm, 2 * fh, float(bvals.get("left_slope") or 0),
                                     up_c, "through the whole embankment: the reservoir side is "
                                     "in the 2D area" if res2d else "outside the 2D area",
                                     cut2["cells"], cut2["max_cut"], u=units.len_name))
                log(notes[-1])
        notes.append("Breaklines: {} (length, cell size along it), and an even row of points "
                     "{:g} {u} apart along the dam{}; built into the computation points ({:,} "
                     "removed, {:,} added), because HEC-RAS keeps the points it is given and "
                     "does not enforce breaklines in them.{}".format(
                         "; ".join("{} {:,.0f} {u}, {:g} {u}".format(
                             b["name"], hbl.length(b["line"]), round(b["near"], 1),
                             u=units.len_name) for b in bl_lines) or "none",
                         bl_dam[0],
                         " ({:g} {u} across the breach, cells centred on its centre and on both "
                         "bottom corners, so that no cell face lies on a corner)".format(
                             round(float(bdam["near"]), 1), u=units.len_name) if bdam else "",
                         bst["points_removed"], bst["points_added"],
                         "".join(" No {}.".format(w) for w in bplan["skipped"]),
                         u=units.len_name))
        log(notes[-1])
    else:
        prot = None
        bplan = None
    # 3.10.76: bands of small cells along roads, rail, structures and breaklines (hecras_bands)
    band_info, band_g, banded = None, [], {}
    if bcfg["on"]:
        progress(83, "line bands")
        n0 = len(pts)
        pts, prot, band_info, band_g, banded = _line_bands(
            bcfg, o, report, settings, to_model, srs, units, perim, cell, pts, prot, dam_poly,
            [b["line"] for b in ((bplan or {}).get("lines") or []) if b.get("kind") == "breach"],
            band_wet, (path_m if (path_m is not None and use_path_dir) else None), terrain_tif,
            log)
        band_info["points_before"] = int(n0)
        if band_info.get("note"):
            notes.append(band_info["note"])
            log(notes[-1])
    # 3.138.0: room around each culvert, so the cells it discharges into are not smaller than
    # its opening (CULVERT_CLEAR_FRAC)
    cclear = None
    cfrac = culvert_clear_frac()
    if cfrac > 0 and o.get("structures"):
        feet = [c["culvert"] for c in _seed_structures(o, report, to_model, perim, cell,
                                                        terrain_tif, srs, units, log)
                if c.get("culvert")]
        if feet:
            from . import hecras_bands as hband_
            near_dam = [np.asarray(dam_poly, float)] + [
                np.asarray(b["line"], float) for b in ((bplan or {}).get("lines") or [])
                if b.get("kind") == "breach"]
            keep = ~hband_.far_from(near_dam, 2.0 * cell)(np.asarray(pts, float))
            n_before = len(pts)
            pts, prot_c, dropped, ncl = clear_culverts(pts, prot, feet, cfrac, keep)
            prot = None if prot is None else prot_c
            cclear = {"culverts": len(feet), "cleared": ncl, "points_removed": dropped,
                      "frac": cfrac, "points_before": int(n_before)}
            if dropped:
                notes.append("Culvert room: {:,} computation point(s) within {:g} x the "
                             "opening of {} culvert(s) removed, so the cells each culvert "
                             "discharges into are not smaller than its opening ({}=0 turns this "
                             "off).".format(dropped, cfrac, ncl, CULVERT_CLEAR_ENV))
                log(notes[-1])
    # v3.10.22: no cell with more than 8 faces (HEC-RAS's limit; Absaraka v2_gmsh failed its
    # property tables with "48 cell(s) with more than 8 sides"): the Voronoi pre-check on
    # every cell (clipped to the perimeter where it reaches it) and every face point, with a
    # nudge, then local removal; a layout that still fails stops the build here
    # v3.10.22 (v2c; v2b_gmsh: "1 face errors detected on the perimeter of the mesh"): and
    # on the perimeter, no cell cut in two, no sliver perimeter face, no perimeter corner on
    # a cell edge; for the grid and the gmsh points alike
    ptol = (units.from_ft(hbl.PERIM_SHORT_MIN), units.from_ft(hbl.PERIM_VERTEX_MIN))
    try:
        pts, prot, vfix = hbl.fix_faces(pts, perim, prot, clip=perimeter_clip(perim),
                                        perimeter_tol=ptol)
    except ImportError:                                 # pragma: no cover - no scipy
        vfix = None
    if vfix is not None:
        if vfix["nudged"] or vfix["removed"] or vfix.get("added"):
            notes.append("Voronoi pre-check: {:,} computation points nudged, {:,} removed "
                         "and {:,} added (a big cell split in two) that would have made cells "
                         "with more than {} faces (HEC-RAS's limit).".format(
                             vfix["nudged"], vfix["removed"], vfix.get("added", 0),
                             hbl.MAX_FACES))
            log(notes[-1])
        pf = vfix["perimeter_found"]
        if vfix["perimeter_nudged"] or vfix["perimeter_removed"]:
            notes.append("Perimeter pre-check: found {} cell(s) cut in two by the perimeter, "
                         "{} perimeter face(s) shorter than {:g} {u} (or 2 % of the spacing) "
                         "and {} perimeter corner(s) within {:g} {u} of a cell edge; {:,} "
                         "point(s) nudged and {:,} removed to clear them (HEC-RAS stops with "
                         "'face errors detected on the perimeter of the mesh').".format(
                             pf.get("split_cells", 0), pf.get("short_perimeter_faces", 0),
                             round(ptol[0], 2), pf.get("perimeter_corners_near_edge", 0),
                             round(ptol[1], 2), vfix["perimeter_nudged"],
                             vfix["perimeter_removed"], u=units.len_name))
            log(notes[-1])
        vc = vfix["check"]
        if vfix.get("perimeter_corners_left"):
            notes.append("WARNING: Perimeter pre-check: {} perimeter corner(s) still within {:g} "
                         "{} of a cell edge; HEC-RAS may stop with 'face errors detected on the "
                         "perimeter of the mesh'.".format(vfix["perimeter_corners_left"],
                                                          round(ptol[1], 2), units.len_name))
            log(notes[-1])
        if vfix["left"] or vc["facepoints_over"] or vfix["perimeter_left"]:
            raise HecRasModelError(
                "the computation points still make {:,} cells with more than {} faces, "
                "{:,} face points shared by more than 8 cells and {:,} perimeter cells that "
                "are cut in two or have a sliver perimeter face, after {:,} were nudged and "
                "{:,} removed; HEC-RAS would refuse this mesh. Build with breaklines=False or "
                "mesh_seeds='grid', or a larger cell size.".format(
                    vfix["left"], hbl.MAX_FACES, vc["facepoints_over"], vfix["perimeter_left"],
                    vfix["nudged"] + vfix["perimeter_nudged"],
                    vfix["removed"] + vfix["perimeter_removed"]))
        notes.append("Voronoi pre-check: {:,} cells ({:,} inside, {:,} clipped to the "
                     "perimeter), most sides {}, 0 over {}; face points: most {} cells, 0 over "
                     "8; perimeter: 0 cells cut in two, shortest perimeter face {} {u}, "
                     "nearest corner to a cell edge {} {u}.".format(
                         vc["cells"], vc["interior"], vc["boundary"], vc["max_sides"],
                         hbl.MAX_FACES, vc["max_cells_per_facepoint"],
                         vc.get("min_perimeter_face"), vc.get("min_corner_to_edge"),
                         u=units.len_name))
        log(notes[-1])
    # v2d: HEC-RAS's 'weir breach lower than the cells they are connected to', checked before
    # HEC-RAS (Absaraka v2c / v2c_gmsh: cell 62974 / 64879 above the invert at station 809.6,
    # volume errors 38.7 % / >= 12 %)
    # (not for hecras_engine's hydrograph-inflow plan, which has no breach)
    conn_sides = (1, -1) if res2d else (None,)          # 3.116.0: cells on both sides
    bcc = None if scope == "hydrograph" else breach_cells_precheck(
        pts, perim, conn_line, sc, bvals, top_u, terrain_tif, srs, cell, o,
        bool(cut and "corner_margin" in cut), units, sides=conn_sides)
    if bcc is not None:
        site["breach_cells"] = {k: v for k, v in bcc.items() if k != "cells"}
        notes.append(bcc["note"])
        log(notes[-1])
        record_run_report(run_rep,
                          "hecras_breach_cells", bcc, log)
        if bcc["action"] == "fail":
            raise HecRasModelError(bcc["note"] + " Build with breach_cell_check='warn' to write "
                                   "the model anyway.")
    # 3.10.54: HEC-RAS's 'SA 2D Connection ... has a weir elevation lower than the cells', checked
    # before HEC-RAS (check only: v2e_gmsh_r's notch at 1066.0 ft fronted cells at 1066.61 /
    # 1066.25 ft; the terrain and the notch are not changed here)
    # 3.10.54 review: never aborts the build in 'warn' or 'auto' mode; an error in the check itself
    # is a note and run_report.json 'hecras_weir_cells' {'action': 'not run', 'error': ...}
    wmode = weir_cell_check_mode(o)
    # 3.10.54 review 2: a bad weir_cell_fail_ft is a settings error (raised here, before the
    # guarded check), not "pre-check not run"
    if wmode != "off" and o.get("weir_cell_fail_ft") not in (None, ""):
        weir_cell_fail_ft(o)
    try:
        wcc = weir_cells_precheck(pts, perim, conn_line, weir, top_u, terrain_tif, srs, cell, o,
                                  units, sides=conn_sides)
    except Exception as e:                                       # noqa: BLE001
        if wmode == "fail":
            raise
        wcc = {"ok": None, "mode": wmode, "action": "not run",
               "error": "{}: {}".format(type(e).__name__, e)[:500],
               "note": "Weir-cell pre-check not run ({}: {}); the build carries on. HEC-RAS "
                       "still checks the dam connection itself.".format(type(e).__name__,
                                                                       str(e)[:200])}
    if wcc is not None:
        site["weir_cells"] = {k: v for k, v in wcc.items() if k != "cells"}
        notes.append(wcc["note"])
        log(notes[-1])
        record_run_report(run_rep,
                          "hecras_weir_cells", wcc, log)
        if wcc["action"] == "fail":
            raise HecRasModelError(wcc["note"] + " Build with weir_cell_check='warn' to write "
                                   "the model anyway, or raise weir_cell_fail_ft (now {} ft) if "
                                   "this margin is acceptable.".format(weir_cell_fail_ft(o)))
    n_faces = vfix["removed"] if vfix else 0
    seeds_info["removed_for_faces"] = int(n_faces)
    seeds_info["nudged_for_faces"] = int(vfix["nudged"]) if vfix else 0
    seeds_info["over_8_faces_left"] = int(vfix["left"]) if vfix else None
    if bl_info is not None:
        bl_info["points"] = int(len(pts))
    mc = mesh_check(perim, pts, cell)
    if mc is not None and vfix is not None:
        mc = dict(mc, voronoi_precheck=vfix["check"], nudged=vfix["nudged"],
                  removed=vfix["removed"], perimeter_found=vfix["perimeter_found"],
                  perimeter_nudged=vfix["perimeter_nudged"],
                  perimeter_removed=vfix["perimeter_removed"])
    # v3.10.22: the 2D area's nominal cell size is the median spacing of the points (gmsh)
    nominal_cell = cell
    if seeds_info.get("used") == "gmsh":
        sp_ = hseeds.spacing_stats(pts, perim)
        if sp_:
            seeds_info["spacing"] = sp_
            nominal_cell = sp_["median"]

    # --- v3.12.0: the run's culverts, bridges and notches inside the 2D area -------
    # 3.10.56: or those of another run (structures_from, e.g. the ANUGA run of the dam); the
    # loop lives in hecras_structures.connections (shared with add_to_package)
    from . import hecras_structures as hstr
    structs, ssrc, s_to_model = _model_structures(o, report, to_model, srs, log)
    if structs:
        progress(84, "culverts and bridges")
    # 3.162.0 (Absaraka D2): inventory bridges at guessed culverts' crossings
    bmatch, binfo = {}, {"on": brcfg["on"], "bridges": 0, "source": ""}
    if structs and brcfg["on"]:
        brs, bsrc = hbr.inventory(brcfg, report, to_model, srs)
        bmatch, binfo = hbr.match(structs, s_to_model, brs, units, brcfg["match_m"])
        binfo.update(on=True, source=bsrc, match_m=brcfg["match_m"])
    drop_dry = str(o.get("drop_dry_structures") or os.environ.get(hstr.DROP_DRY_ENV) or
                   "").strip().lower() in ("1", "on", "true", "yes")         # 3.148.0
    sinfo = dict(hstr.connections(structs, s_to_model, perim, cell, terrain_tif, srs, units, log,
                                  wet_mask=band_wet, drop_dry=drop_dry, bridges=bmatch),
                 source=ssrc)
    binfo["cut"] = [dict(c["bridge_opening"], connection=c["name"])
                    for c in sinfo["exported"] if c.get("bridge_opening")]
    sinfo["bridge_openings"] = binfo
    if binfo.get("matched"):
        notes.append("Bridge openings: {} inventory bridge(s) at guessed culverts' crossings ({}; "
                     "within {:g} m): {}. The guessed culvert stays and the opening is carried by "
                     "the 2D faces ({}=off turns this off).".format(
                         len(binfo["matched"]), binfo["source"], brcfg["match_m"], "; ".join(
                             "{} at '{}': {}".format(
                                 c["bridge"], c["connection"], "{} weir point(s) cut, up to "
                                 "{:.2f} {}".format(c["points_cut"], c["max_cut"], units.len_name)
                                 if c.get("points_cut") else "already open in the terrain")
                             for c in binfo["cut"]) or "none exported", hbr.OPEN_ENV))
        log(notes[-1])
    # 3.10.56: faces on every connection line (breaklines built into the points), then the
    # weir and culvert inverts no lower than the cells they connect (HEC-RAS refuses them)
    pts_pre_sbl, prot_pre_sbl = np.array(pts, float), prot
    if sinfo["exported"] and o.get("structure_breaklines", True):
        pts, sbl = hstr.connection_breaklines(pts, perim, sinfo["exported"], cell, units,
                                              conn_line, clip=perimeter_clip(perim),
                                              banded=banded)
        sinfo["breaklines"] = sbl
        mc = mesh_check(perim, pts, cell)
        notes.append("Structure breaklines: {} connection line(s) built into the computation "
                     "points ({:,} removed, {:,} added; {:,} points now){}.".format(
                         sbl["lines"], sbl.get("points_removed", 0), sbl.get("points_added", 0),
                         sbl["points"], "".join("; no breakline on {} ({})".format(
                             k["name"], k["why"]) for k in sbl["skipped"])))
        log(notes[-1])
    if sinfo.get("renamed"):
        notes.append("Structures: {} connection name(s) had characters HEC-RAS refuses (\"/\" "
                     "in OpenStreetMap ids) replaced: {}.".format(len(sinfo["renamed"]), "; ".join(
                         "'{}' = {}".format(x["name"], x["source_name"])
                         for x in sinfo["renamed"])))
        log(notes[-1])
    # 3.162.0 (Absaraka D4): corner cells where two line bands meet, on the points the
    # structure breaklines left (before the barrel anchor and the cell check read the cells).
    # 3.166.0: before the alignment check, so it reads the final points; the protected points
    # (breaklines, dam row, bands' first rows) never go
    corner_info = None
    if ccfg["mode"] != "off" and band_g:
        progress(85, "corner cells")
        keep_l = [np.asarray(c_["line"], float) for c_ in (sinfo.get("exported") or [])]
        keep_l += [np.asarray(dam_poly, float), np.asarray(conn_line, float)] + [
            np.asarray(b_["line"], float) for b_ in ((bplan or {}).get("lines") or [])
            if b_.get("kind") == "breach"]
        prot_corner = hcorn.carry_protected(pts_pre_sbl, prot_pre_sbl, pts)
        try:
            pts, corner_info = hcorn.run(
                pts, perim, [b_["line"] for b_ in band_g], units.from_ft(bcfg["cell_ft"]),
                hstr.read_raster(terrain_tif), units, mode=ccfg["mode"], pit_ft=ccfg["pit_ft"],
                keep_lines=keep_l, protected=prot_corner, cell=cell)
        except ImportError:                             # pragma: no cover - no scipy
            corner_info = None
        if corner_info and corner_info["points_removed"]:
            mc = mesh_check(perim, pts, cell)
        cnote = hcorn.note(corner_info, units)
        if cnote:
            notes.append(cnote)
            log(notes[-1])
    if sinfo["exported"]:
        # 3.10.75: each connection line on the cell faces HEC-RAS would make (DWR-2801: lines
        # 10-90 % on its faces where the old check said 100 %)
        # (3.166.0: read again when the corner merge removed points after the breaklines)
        aligned = (None if (corner_info or {}).get("points_removed") else
                   (sinfo.get("breaklines") or {}).get("aligned")) or hstr.alignment(
            pts, sinfo["exported"], units, cell=cell)
        sinfo["aligned"] = aligned
        a_warn, a_fail = hstr.alignment_notes(aligned)
        if a_warn:
            notes.append("Structures: connection line(s) under {:.0%} on cell faces (HEC-RAS "
                         "may refuse them or move flow off the line; check them in RAS Mapper): "
                         "{}.".format(hstr.ALIGN_WARN, ", ".join(a_warn)))
            log(notes[-1])
        if a_fail:
            # without the structure breaklines (structure_breaklines=False, the user's own
            # choice) it is only reported
            if (str(o.get("structure_align_check", "fail")).lower() == "warn"
                    or not o.get("structure_breaklines", True)):
                notes.append("Structures: NO cell faces along: " + "; ".join(a_fail) + ".")
                log(notes[-1])
            else:
                raise HecRasModelError(hstr.PROBLEMS_HEAD + "; ".join(a_fail) + " (build with "
                                       "structure_align_check='warn' to write it anyway)")
    # 3.155.0: barrel GIS ends in full-size cells, on the final points (before the cell check,
    # which seats the inverts on the cells the ends now connect to)
    sinfo["barrel_anchor"] = None
    if (sinfo["exported"] and barrel_gis() and barrel_anchor()
            and any((c.get("culvert") or {}).get("gis") for c in sinfo["exported"])):
        try:
            from . import hecras_breaklines as hbl_
            _tr = hstr.read_raster(terrain_tif)
            ba = anchor_barrel_ends(pts, perim, sinfo["exported"],
                                    lambda xy: hbl_.bilinear(_tr, xy), cell, tcell)
        except ImportError:                             # pragma: no cover - no scipy / osgeo
            ba = None
        sinfo["barrel_anchor"] = ba
        if ba and ba["small"]:
            near = sum(1 for m in ba["moves"] if m.get("how") == "nearest")
            notes.append("Barrel ends: {} of {} barrel GIS end(s) were in cells under {:.0%} of a "
                         "full cell; {} moved to a full-size cell (HEC-RAS 2D guidance: connect "
                         "culverts to full cells){}{}. {}=0 turns this off.".format(
                             ba["small"], ba["ends"], BARREL_FULL_FRAC, ba["moved"],
                             ", {} of them to the nearest full cell off the barrel line".format(near)
                             if near else "",
                             "; left in place (no full cell within {:g} cells): {}".format(
                                 BARREL_ANCHOR_MAX_CELLS, ", ".join(ba["left"]))
                             if ba["left"] else "", BARREL_ANCHOR_ENV))
            log(notes[-1])
    # 3.158.0: culvert notches: a known invert well below its end cell's bed gets a graded
    # ditch cut into the terrain (core/hecras_notch.py) instead of the culvert being raised
    sinfo["notches"] = None
    if sinfo["exported"] and o.get("structure_cell_fit", True):
        from . import hecras_notch as hnotch
        if hnotch.notch_on():
            ck0 = hstr.cells_check(pts, perim, sinfo["exported"], hstr.read_raster(terrain_tif))
            nplan = hnotch.plan(sinfo["exported"], ck0, cell, units, guesses=hnotch.notch_guess())
            if nplan:
                hnotch.cut(terrain_tif, nplan, cell, tcell)
                done = [n for n in nplan if n.get("cells")]
                sinfo["notches"] = [{k: v for k, v in n.items() if k != "polygon"}
                                    for n in nplan]
                if done:
                    hnotch.write_geojson(os.path.join(out, "GIS", hnotch.NOTCH_FILE), done,
                                         crs=_epsg_text(srs))
                notes.append("Culvert notches: {} barrel end(s) with a known invert {:g} {u} or "
                             "more below their cell's bed; {} got a graded ditch cut into the "
                             "terrain (bed at the invert, falling away from the barrel at its "
                             "own slope, {:.0f} {u}3 removed in all; GIS/{}) instead of the "
                             "culvert being raised: {}. {}=0 turns this off.".format(
                                 len(nplan), round(units.from_ft(hnotch.NOTCH_MIN_FT), 2),
                                 len(done), sum(n["volume"] for n in done), hnotch.NOTCH_FILE,
                                 "; ".join("{} barrel {} {} (was {:.2f} {u} below, cut up to "
                                           "{:.2f} {u}, {:.0f} {u} long)".format(
                                               n["name"], n["barrel"],
                                               "inlet" if n["end"] == "up" else "outlet",
                                               n["below"], n["cut_max"], n["length"],
                                               u=units.len_name) for n in done) or "none",
                                 hnotch.NOTCH_ENV, u=units.len_name))
                log(notes[-1])
    if sinfo["exported"] and o.get("structure_cell_fit", True):
        traster = hstr.read_raster(terrain_tif)
        sck = hstr.cells_check(pts, perim, sinfo["exported"], traster)
        sinfo["fit"] = hstr.fit_to_cells(sinfo["exported"], sck, units)
        sck2 = hstr.cells_check(pts, perim, sinfo["exported"], traster) if sinfo["fit"] else sck
        sinfo["cells_check"] = hstr.check_summary(sck2)
        # 3.10.56: what HEC-RAS would refuse (names, line, barrel ends, inverts) stops the build
        probs = hstr.connection_problems(sinfo["exported"], sck2, perim,
                                         other_names=[AREA_NAME, SA_NAME, CONN_NAME], cell=cell)
        if probs:
            raise HecRasModelError(hstr.PROBLEMS_HEAD + "; ".join(probs))
        if sinfo["fit"]:
            notes.append("Structures: {} weir stretch(es) / culvert invert(s) raised to the "
                         "lowest ground of the cell they connect (HEC-RAS refuses a weir or a "
                         "culvert below its cells): {}.".format(len(sinfo["fit"]), "; ".join(
                             hstr.change_text(x, units) for x in sinfo["fit"])))
            log(notes[-1])

    # --- simulation timing ---------------------------------------------------------
    summ = report.get("summary") or {}
    # v3.20.9 (Runner review): a lower-bound latest arrival gives way to the LISFLOOD-FP clock
    arr, arr_note = window_arrival_hr(summ)
    # v3.10.17: from the end of the breach hydrograph and the latest arrival, plus a drain
    # allowance, capped (was 1.25 x the longer of the record and arrival + formation + 2 h)
    t_end = hydrograph_end_hr(hy.t_s, hy.q_cms, hy.t_ref_s) if len(hy.t_s) else 6.0
    if o.get("sim_hours"):
        sim, sim_how = float(o["sim_hours"]), "chosen"
    else:
        sim, sim_how = simulation_hours(t_end, float(arr), bvals["formation_hr"],
                                        cap=float(o.get("sim_cap_hr") or SIM_CAP_HR))
        sim_how += arr_note
    vmax_fps = float(summ.get("max_velocity_fps") or 10.0)
    hmax_ft = float(summ.get("max_depth_ft") or dmax or 10.0)
    cour = o["courant"] or (1.0 if o["equation"] == EQ_SWE else 2.0)
    # HEC-RAS's Courant number is V dt / dx (velocity, not wave celerity)
    cell_ft = cell * units.L / FT
    dt = cour * cell_ft / max(vmax_fps, 5.0)
    dt_courant = dt                              # 3.10.85: capped below (hecras_solver)
    # v3.10.22: when the breach starts. Sunny day: at a set time after a short warm-up with the
    # 3.150.0: boannmesh, the FINAL points checked as HEC-RAS will mesh them (the structure
    # breaklines move points after the Voronoi pre-check above), a hard gate, plus the
    # quality figures and GIS/mesh_cells.geojson; and the README's pre-check rows read it
    # (hec_3137_g14's README said "not run (no scipy)" because mesh_check was rebuilt above)
    bmesh = _boannmesh_final(pts, perim, nominal_cell, ptol, srs, units, out, notes, log,
                             ends=[(c.get("name"), e) for c in (sinfo.get("exported") or [])
                                   for ud in ((c.get("culvert") or {}).get("gis") or [])
                                   for e in ud], base_cell=cell, chamfer=pc_cfg)
    if bmesh is not None:
        mc = dict(mc or {}, voronoi_precheck=bmesh["check"],
                  nudged=(vfix or {}).get("nudged", 0), removed=(vfix or {}).get("removed", 0),
                  perimeter_found=(vfix or {}).get("perimeter_found"),
                  perimeter_nudged=(vfix or {}).get("perimeter_nudged", 0),
                  perimeter_removed=(vfix or {}).get("perimeter_removed", 0),
                  boannmesh=bmesh)
    # pool at its starting level (the plugin's breach starts at its t = 0 with the pool there,
    # so the HEC-RAS times are the plugin's plus the warm-up); flood: the run's trigger level
    scen = report.get("scenario")
    smode = str(o.get("breach_start") or ("wse" if scen == "flood" else "time")).strip().lower()
    if smode not in BREACH_START_MODES:
        raise HecRasModelError("breach_start must be 'time' or 'wse' (got {!r})".format(smode))
    start_hr = None
    if smode == "time":
        if scen == "flood":
            start_hr = round(float(hy.t_ref_s or 0.0) / 60.0) / 60.0
        else:
            w = float(o.get("breach_warmup_hr") if o.get("breach_warmup_hr") is not None
                      else BREACH_WARMUP_HR)
            if not 0.0 <= w <= 6.0:
                raise HecRasModelError("breach_warmup_hr must be 0 to 6 h (got {:g})".format(w))
            start_hr = round(w * 60.0) / 60.0
            if not o.get("sim_hours") and start_hr > 0:
                sim += start_hr
                sim_how = (sim_how or "") + "; plus the {:g} h before the breach".format(
                    start_hr)
        if o.get("sim_hours") and sim <= start_hr:
            raise HecRasModelError("sim_hours ({:g}) must be longer than the breach start "
                                   "({:g} h)".format(sim, start_hr))
    bvals["start_mode"], bvals["start_hr"] = smode, start_hr

    # --- inflow (flood scenario) ---------------------------------------------------
    inflow_series = None
    flood = settings.get("flood")
    if report.get("scenario") == "flood":
        src = (settings.get("input_files") or {}).get("PMF inflow hydrograph")
        if src and os.path.exists(src):
            t_h, q_cfs = brmod.read_csv_series(src, "inflow hydrograph")
            step_min = 15 if (t_h[-1] - t_h[0]) <= 120 else 60
            tt = np.arange(0.0, sim + step_min / 60.0, step_min / 60.0)
            qq = np.interp(tt, t_h - t_h[0], q_cfs, right=float(q_cfs[-1]))
            inflow_series = (hecras.ras_interval_label(step_min),
                             [round(units.flow(v * CFS), 2) for v in qq])
        else:
            notes.append("Flood scenario: the inflow hydrograph file was not found; the "
                         "reservoir gets the base flow only. Enter the inflow in HEC-RAS.")
        notes.append("Flood scenario: the outlets are not in the HEC-RAS dam; the spillway "
                     "is the notch in the dam weir." if spill_info else
                     "Flood scenario: the spillway and outlets are not in the HEC-RAS dam "
                     "(the weir is the top of dam); add them to the connection, or give "
                     "spillway_crest_ft and spillway_width_ft.")
        if flood and flood.get("normal_pool_ft") is not None and inflow_series:
            wse0_ft = float(flood["normal_pool_ft"])

    hold = None
    if (spill_info and inflow_series is None and smode == "time" and start_hr and
            o.get("warmup_hold", True) and not res2d):
        # the spillway runs from the start; an inflow equal to its flow at the starting pool
        # until the breach starts keeps the pool there (and wets the channel below it); then
        # no inflow (sunny day)
        hold = weir_flow(spill_info["weir_coef"], spill_info["width"],
                         units.from_ft(wse0_ft) - spill_info["crest"])
        inflow_series = warmup_inflow(sim, start_hr, hold,
                                      units.flow(o["base_flow_cfs"] * CFS))
        spill_info["warmup_inflow"] = round(hold, 1)
        notes.append("Reservoir inflow {:,.0f} {} (the spillway's flow at the starting pool) "
                     "until the breach starts at {:g} h, then none: the pool stays at its "
                     "starting level through the warm-up.".format(hold, units.q_name, start_hr))

    # --- the model -----------------------------------------------------------------
    m = Model()
    m.name = safe_name(dam.dam_id)
    m.title = "{} breach".format(dam.dam_id)[:60]
    m.units = units
    m.perimeter = [tuple(p) for p in perim]
    m.points = pts
    m.breaklines = bl_lines + band_g            # v3.10.22; 3.10.76: the line bands
    m.conn_cellsize = bl_dam
    m.cell = cell
    m.nominal_cell = nominal_cell                 # v3.10.22: median point spacing (gmsh)
    m.manning_n = float(o["manning_n"] or settings.get("manning_n") or 0.05)
    m.reservoir = [tuple(p) for p in reservoir]
    ev, res = storage_curve(dam, units)
    m.elev_volume = ev
    m.reservoir_mode = "2d" if res2d else "storage_area"       # 3.116.0
    m.ic_points = [(IC_POINT_NAME, float(ic_xy[0]), float(ic_xy[1]))] if res2d else []
    m.conn_line = conn_line
    m.weir = weir
    m.weir_width = units.from_ft(dam.crest_width_ft or 20.0)
    m.weir_coef = units.weir_coef(sv["dam_weir_coef"])     # 3.10.85: NDBREACH_HECRAS_DAM_WEIR_COEF
    m.bc_line = [tuple(p) for p in bc]
    m.bc_slope = slope
    m.initial_wse = units.from_ft(wse0_ft)
    m.inflow = inflow_series
    m.base_flow = units.flow(o["base_flow_cfs"] * CFS)
    if res2d and m.base_flow > 0:
        notes.append("Base flow {:g} cfs not modelled: the reservoir is in the 2D area and has "
                     "no inflow line (option reservoir='storage_area' takes a reservoir "
                     "inflow).".format(float(o["base_flow_cfs"])))
    m.sim_hours = sim
    ts = dict(COURANT_DEFAULTS)
    ts.update({k: v for k, v in (o.get("time_step") or {}).items() if v is not None})
    ts = hsol.apply_courant(ts, sv)              # 3.10.85: NDBREACH_HECRAS_COURANT_* etc.
    if ts["max"] is None:
        ts["max"] = cour
    if ts["min"] is None:
        ts["min"] = round(COURANT_MIN_RATIO * float(ts["max"]), 4)
    dt_s, dt_lab, ts, dt_how = hsol.time_step(dt_courant, sv, comp_interval, ts)
    m.comp_interval = dt_lab
    m.courant = ts
    m.outflow_lines = outflow_lines              # 3.10.85
    m.d1d2_maxiter = int(sv["d1d2_maxiter"])
    m.adv_conv = ({"ws_max_tol": float(sv["adv_ws_max_tol"]),
                   "ws_rms_tol": float(sv["adv_ws_rms_tol"]),
                   "stall_tol": float(sv["adv_stall_tol"])} if sv["adv_conv"] else None)
    m.d2_cores, cores_how = hsol.cores(int(len(pts)), sv)       # 3.10.85
    m.ic_time_hr = float(sv["ic_time_hr"])
    # 3.116.0: the dam connection passes water at the starting pool when its weir (a
    # spillway notch, or a low point) is below it
    weir_low = min(float(z) for _, z in weir) if weir else None
    weir_q0 = (weir_low is not None and weir_low < m.initial_wse - units.from_ft(0.01))
    if (sv["_source"].get("ic_time_hr") == "default" and m.ic_time_hr > 0 and
            ((not res2d and scope == "breach") or weir_q0)):
        # 3.116.0: with the reservoir as a storage area HEC-RAS holds it at its starting level
        # through the 2D warm-up and it drains into the 2D area before t = 0 (Soukup run2:
        # 474 acre-ft below the dam at t = 0; Absaraka, outside review 2026-12-01: its 120 ft
        # spillway notch at 1066.00 passed 2,500 cfs through the 0.5 h warm-up, 103 acre-ft
        # of water made in the 2D area, against none without the warm-up), so no warm-up
        # unless asked for. With the reservoir in the 2D area a weir below the pool drains
        # the pool before t = 0 instead, so the breach would not start at the starting pool
        m.ic_time_hr = 0.0
        if res2d:
            why_ = ("the dam connection's weir is at {:.2f} {u} ({}), below the starting pool "
                    "{:.2f} {u}, so the pool would drain through it during the warm-up and the "
                    "breach would start below the starting pool").format(
                        weir_low, "the spillway notch" if spill_info else "its lowest point",
                        m.initial_wse, u=units.len_name)
        else:
            why_ = ("the reservoir is a storage area, which HEC-RAS holds at its starting level "
                    "through the warm-up, so {} into the 2D area before t = 0").format(
                        "the water its dam connection passes at that level (weir at {:.2f} "
                        "{}) would be added".format(weir_low, units.len_name) if weir_q0
                        else "it would drain")
        notes.append("2D warm-up off ('UNET D2 TotalICTime' blank): {} (set ic_time_hr to "
                     "have one).".format(why_))
        log(notes[-1])
    m.ic_ramp_frac = float(sv["ic_ramp_frac"])
    m.breach_progression = sv["breach_progression"]
    log("HEC-RAS 2D cores: {} ({}); IC ramp-up {:g} h (fraction {:g}); breach progression "
        "{}".format(m.d2_cores or "all", cores_how, m.ic_time_hr, m.ic_ramp_frac,
                    m.breach_progression))
    m.equation = o["equation"]
    m.breach = bvals
    m.terrain_name = terrain_name
    m.description = ["Built by the ND Dam Breach Runner from the run in {}.".format(
        os.path.basename(os.path.normpath(dam_folder)))]
    m.structures = sinfo["exported"]            # v3.12.0
    for c_ in m.structures:                     # 3.10.85: the weir / culvert settings
        c_["weir_coef"] = units.weir_coef(sv["struct_weir_coef"])
        cv_ = c_.get("culvert")
        if cv_:
            cv_["entrance"] = (sv["culvert_ke_pipe"] if cv_["shape"] == CULVERT_TYPES["pipe"][0]
                               else sv["culvert_ke_box"])
            cv_["exit"] = sv["culvert_exit_loss"]
    tol = o.get("tolerances") or "default"      # v3.10.22
    if isinstance(tol, dict):
        tname, tvals = "custom", dict(TOLERANCES["default"], **tol)
    elif str(tol).lower() in TOLERANCES:
        tname, tvals = str(tol).lower(), dict(TOLERANCES[str(tol).lower()])
    else:
        raise HecRasModelError("tolerances must be one of {} or a dict (got {!r})".format(
            ", ".join(TOLERANCES), tol))
    # 3.10.85: max_iter (default 40, the most HEC-RAS takes) for the 2D and the 1D / storage
    # area iterations, unless a tolerances dict names d2_maxiter itself
    if not (isinstance(tol, dict) and "d2_maxiter" in tol):
        tvals["d2_maxiter"] = int(sv["max_iter"])
    tvals.setdefault("mxiter", int(sv["max_iter"]))
    m.tolerances = tvals
    # v3.10.22: the plugin's routing on this plan's breach, to compare the breach flow with
    try:
        pref = plugin_reference(dam, params, bvals, units, start_hr or 0.0)
    except (brmod.BreachInputError, ValueError, TypeError, KeyError) as e:
        pref = None
        notes.append("The plugin's hydrograph on the HEC-RAS breach was not computed: {}"
                     .format(e))

    # --- write -------------------------------------------------------------------
    progress(88, "writing files")
    paths = write_text_files(m, out)
    esri = srs.Clone()
    esri.MorphToESRI()
    paths["projection"] = os.path.join(out, "GIS", m.projection_name)
    with open(paths["projection"], "w", encoding="utf-8") as f:
        f.write(esri.ExportToWkt())
    # terrain GeoTIFF: only what the model needs (2D area and reservoir) plus a margin
    paths["terrain_tif"] = terrain_tif
    # v3.10.56: the terrain must still carry the model's EPSG code and unit (a rewrite without
    # the PROJ database gave an unnamed metre CRS and HEC-RAS's terrain step failed)
    from . import hecras_terrain_crs as htc
    htc.check_terrain(terrain_tif, paths["projection"])
    paths["layout"] = write_layout(os.path.join(out, "GIS", "HECRAS Layout.gpkg"), m, srs,
                                   bc_slope_how=how, P=P, skipped=sinfo["skipped"])
    # v3.10.22: the dam line and the breach along it, in the README and run_report.json
    # the breach's station along the dam line (as breach_station_ft takes it); 3.120.0: on a
    # connection run on past the dam's start, HEC-RAS's station is seal_s0 more
    crest_rec.update(final_breach_station=round(float(sc - seal_s0), 1),
                     connection_breach_station=round(float(sc), 1),
                     final_breach_xy=[round(float(v), 2) for v in (Ob + abb * sc)],
                     breach_frame={"along_bearing_deg": round(hcrest.bearing_deg(abb), 1),
                                   "downstream_bearing_deg": round(hcrest.bearing_deg(db), 1)},
                     connection_length=round(float(dam_len), 1), units=units.len_name,
                     model_crs=_epsg_text(srs))
    if crest_line is not None:
        notes.append("Breach centre at station {:,.1f} {u} of the dam line{}: {}. The crest "
                     "there runs {:.0f} degrees off the straight line across the flow (bearing "
                     "{:.0f} against {:.0f}); the breach cut is a rectangle across the crest, "
                     "downstream at bearing {:.0f}.".format(
                         sc - seal_s0, " (station {:,.1f} of the dam connection, which starts "
                         "{:,.1f} {u} before the dam)".format(sc, seal_s0, u=units.len_name)
                         if seal_s0 > 0 else "",
                         crest_rec.get("breach_how"), crest_rec.get("skew_deg") or 0.0,
                         crest_rec.get("crest_bearing_deg") or 0.0,
                         crest_rec.get("straight_bearing_deg") or 0.0,
                         hcrest.bearing_deg(db), u=units.len_name))
        log(notes[-1])
    record_run_report(run_rep, "hecras_dam_line",
                      dict(crest_rec, folder=out), log)
    lp_err = _level_pool_error(dam, params, bvals, reservoir, A, B, units, res2d)   # 3.148.0
    bc_dist = _bc_receptor_distance(model_dir, to_model, m, units)                   # 3.148.0
    if bc_dist and bc_dist.get("warn"):
        notes.append("WARNING: " + bc_dist["warn"])
        log(notes[-1])
    info = {"crs": _epsg_text(srs), "crs_why": why, "units": units.label,
            "len_name": units.len_name, "cell": cell, "cell_chosen": bool(o["cell_ft"]),
            "cells": int(len(pts)), "area": abs(ring_area(perim)),
            "dam_line": dam_len, "terrain_cell": tcell, "dem_z": znote,
            "comp_interval": dt_lab, "time_step": dict(m.courant), "sim_hours": sim, "bc_slope": slope,
            "bc_slope_how": how, "centre_how": centre_how, "initial_wse": m.initial_wse,
            "breach": bvals,
            "side_buffer": side, "end_buffer": end, "weir_points": len(weir),
            "storage_exponent": res.m, "manning_n": m.manning_n,
            "equation": EQUATIONS[m.equation][1], "scenario": report.get("scenario"),
            "edits": settings.get("edits"), "dem": dem_path, "mesh_check": mc,
            "structures": sinfo,                # v3.12.0
            "level_pool_error": lp_err,         # 3.148.0 (HEC TD-39 Figure 1, Fread 2006)
            "bc_receptor_distance": bc_dist,    # 3.148.0 (HEC TD-39 downstream boundary)
            # HEC-RAS 2D engine (hecras_engine): the inflow point and the CRSs, for the
            # hydrograph-inflow mode and for putting the results back on the run's grid
            "inflow_xy_model": (None if inflow_m is None else [float(v) for v in inflow_m]),
            "inflow_status": inflow_status,
            # v3.10.17
            "site": site, "sim_how": sim_how, "hydrograph_end_hr": round(t_end, 2),
            "dam_line_how": dam_line_how, "breach_shape_note": BREACH_SHAPE_NOTE,
            "dam_axis": crest_rec,              # v3.10.22
            # v3.10.22
            "breach_start": {"mode": smode, "start_hr": start_hr,
                             "trigger_wse": bvals.get("trigger_wse"),
                             "ic_time_hr": m.ic_time_hr},
            "reservoir": res2d_info,            # 3.116.0
            "hec_breach_mode": hmode, "spillway": spill_info,
            "tolerances": {"name": tname, "values": tvals}, "mesh_seeds": seeds_info,
            # 3.10.85
            "solver": {"settings": {k: v for k, v in sv.items() if k != "_source"},
                       "source": sv["_source"], "time_step_how": dt_how,
                       "d2_cores": m.d2_cores, "cores_how": cores_how,
                       "courant_estimate_s": round(float(dt_courant), 3),
                       "changed_from_previous": [list(t) for t in hsol.changed(sv)]},
            "outflow": outflow_info,
            "breaklines": bl_info,
            "line_bands": band_info,            # 3.10.76
            "culvert_room": cclear,             # 3.138.0
            "corner_cells": corner_info,        # 3.162.0 (Absaraka D4)
            "domain_extent": domain_info,       # 3.162.0 (Absaraka 78 h build)
            "plugin_reference": (None if pref is None else
                                 {k: v for k, v in pref.items() if k not in ("t_hr", "q_cfs")}),
            "model_wkt": srs.ExportToWkt(),
            "work_wkt": (work.ExportToWkt() if work is not None else None)}
    paths["readme"] = write_readme(os.path.join(out, "README_HECRAS.md"), m, info, notes, dam,
                                   params)
    record_inflow_status(run_rep, inflow_status,
                         srs, work, units, log)
    # v3.10.22: the mesh-point setting (and the gmsh version) in the run's run_report.json
    record_run_report(run_rep, "hecras_mesh_seeds",
                      dict(seeds_info, folder=out), log)
    progress(100, "done")
    return {"folder": out, "paths": paths, "model": m, "info": info, "notes": notes,
            "plugin_reference": pref}


BREACH_CELL_CHECK_MODES = ("auto", "fail", "warn", "off")


def _breach_cells_row(bc, L):
    if not bc:
        return "not run"
    return "{}: {} cell(s) on the bottom, stations {:,.1f} to {:,.1f}, invert {:.2f} {u}, " \
        "highest {:+.2f} {u}; {} above it".format(
            bc.get("action", "?").upper(), bc.get("bottom_cells"), bc["reach"][0], bc["reach"][1],
            bc["invert"], bc.get("worst_above") or 0.0, bc.get("bad"), u=L)


def merge_breach_checks(rs, sides):
    """3.116.0: one breach-cell check from the checks of each side of a dam connection inside
    the 2D area (sides +1 / -1: left / right of the line); a single check is returned as is."""
    if len(rs) == 1:
        return rs[0]
    tops = [r["worst_above"] for r in rs if r["worst_above"] is not None]
    out = dict(rs[0])
    out.update(ok=all(r["ok"] for r in rs), bad=sum(r["bad"] for r in rs),
               bottom_cells=sum(r["bottom_cells"] for r in rs),
               side_warn=sum(r["side_warn"] for r in rs),
               worst_above=max(tops) if tops else None,
               cells=[dict(c, face_side=s) for r, s in zip(rs, sides) for c in r["cells"]],
               bad_cells=[dict(c, face_side=s) for r, s in zip(rs, sides)
                          for c in r["bad_cells"]],
               sides=[{"face_side": s, "ok": r["ok"], "bad": r["bad"],
                       "worst_above": r["worst_above"]} for r, s in zip(rs, sides)])
    return out


def breach_cells_precheck(pts, perim, conn_line, sc, bvals, top_u, terrain_tif, srs, cell, o,
                          cut_on, units, sides=(None,)):
    """v2d: every cell fronting the final breach bottom on the dam connection must reach the
    final invert (hecras_breaklines.breach_cell_check on the written terrain). Option
    breach_cell_check: 'auto' (default: fail when the corner-centred dam row and the corner
    cut were built, which should always make them reach it; warn otherwise, e.g. without
    breaklines or the cut), 'fail', 'warn' or 'off'. Returns the result
    with 'action' ('ok', 'warn' or 'fail') and 'note', or None when off or not possible."""
    from . import hecras_breaklines as hbl
    mode = str(o.get("breach_cell_check") or "auto").strip().lower()
    if mode not in BREACH_CELL_CHECK_MODES:
        raise HecRasModelError("breach_cell_check must be one of {} (got {!r})".format(
            ", ".join(BREACH_CELL_CHECK_MODES), mode))
    if mode == "off" or not bvals or bvals.get("bottom_width") is None:
        return None
    half = 0.5 * float(bvals["bottom_width"])
    pad = 4.0 * cell + float(bvals.get("left_slope") or 0) * max(0.0, top_u - bvals["bottom_elev"])
    cl = np.asarray(conn_line, float)
    lo_xy = cl.min(axis=0) - pad
    hi_xy = cl.max(axis=0) + pad
    try:
        ras = _tif_window(terrain_tif, (lo_xy[0], lo_xy[1], hi_xy[0], hi_xy[1]), srs,
                          max_cells=6000)
        rs = [hbl.breach_cell_check(pts, perim, cl, sc - half, sc + half, bvals["bottom_elev"],
                                    ras, top=top_u,
                                    side_slope=float(bvals.get("left_slope") or 0) or None,
                                    tol=units.from_ft(hbl.BREACH_CELL_TOL),
                                    station_tol=units.from_ft(hbl.BREACH_STATION_TOL),
                                    step=units.from_ft(0.1), face_side=s_) for s_ in sides]
        r = merge_breach_checks(rs, sides)
    except ImportError:                                 # pragma: no cover - no scipy
        return None
    r["terrain_cell"] = round(float(ras[3]), 3)
    r["mode"] = mode
    if r["ok"]:
        r["action"] = "ok"
    elif mode == "fail" or (mode == "auto" and cut_on):
        r["action"] = "fail"
    else:
        r["action"] = "warn"
    L = units.len_name
    if r["ok"]:
        r["note"] = ("Breach-cell pre-check: OK, the {} cell(s) fronting the final breach bottom "
                     "(stations {:,.1f} to {:,.1f}) reach the invert {:.2f} {u} (highest {:+.2f} "
                     "{u}); HEC-RAS should not warn 'weir breach lower than the cells they are "
                     "connected to'.".format(r["bottom_cells"], r["reach"][0], r["reach"][1],
                                             r["invert"], r["worst_above"] or 0.0, u=L))
    else:
        r["note"] = ("Breach-cell pre-check {}: {} cell(s) fronting the final breach bottom "
                     "(stations {:,.1f} to {:,.1f}) sit above the invert {:.2f} {u}: {}. HEC-RAS "
                     "warns 'weir breach lower than the cells they are connected to' and the run "
                     "can lose or make water (Absaraka v2c: 38.7 % volume error).".format(
                         "FAILED" if r["action"] == "fail" else "WARNING", r["bad"],
                         r["reach"][0], r["reach"][1], r["invert"],
                         "; ".join("cell {} (stations {:,.1f}-{:,.1f}) lowest ground {:.2f}, "
                                   "{:+.2f} {u}".format(c["cell"], c["from"], c["to"],
                                                        c["min_elev"], c["above"], u=L)
                                   for c in r["bad_cells"]), u=L))
    r.pop("bad_cells", None)
    return r


WEIR_CELL_CHECK_MODES = ("warn", "auto", "fail", "off")
WEIR_CELL_TOL_FT = 0.01
WEIR_CELL_AUTO_FAIL_FT = 0.1     # 'auto' fails above this (c4: +0.25 / +0.61 ft), warns below


def weir_cell_check_mode(o):
    """The weir_cell_check option, validated ('warn' when not set)."""
    mode = str(o.get("weir_cell_check") or "warn").strip().lower()
    if mode not in WEIR_CELL_CHECK_MODES:
        raise HecRasModelError("weir_cell_check must be one of {} (got {!r})".format(
            ", ".join(WEIR_CELL_CHECK_MODES), mode))
    return mode


def weir_cell_fail_ft(o):
    """'auto' threshold in ft (option weir_cell_fail_ft, default WEIR_CELL_AUTO_FAIL_FT)."""
    v = o.get("weir_cell_fail_ft")
    if v is None or v == "":
        return WEIR_CELL_AUTO_FAIL_FT
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise HecRasModelError("weir_cell_fail_ft must be a number of feet (got {!r})".format(v))
    if not (v >= 0.0 and np.isfinite(v)):
        raise HecRasModelError("weir_cell_fail_ft must be >= 0 ft (got {!r})".format(v))
    return v


def weir_cell_action(mode, bad, fail_above):
    """Pure: 'ok' / 'warn' / 'fail' for the bad rows ('above' in model units). 'auto' fails only
    when a cell sits more than `fail_above` (model units) above the weir."""
    if not bad:
        return "ok"
    if mode == "fail":
        return "fail"
    if mode == "auto" and max(r["above"] for r in bad) > fail_above:
        return "fail"
    return "warn"


def weir_cell_rows(runs, zmin, weir, tol=0.0):
    """Pure: for each connection cell run (cell, station from, station to) with a lowest-ground
    value in `zmin`, the lowest weir elevation over its face (the profile interpolated at both
    ends and any vertex between) and how far the cell sits above it. HEC-RAS refuses a dam
    connection whose weir is lower than a cell it connects to ('SA 2D Connection ... has a weir
    elevation lower than the cells ... This is not allowed', run queue c4_hecras_v2e_gmsh_r).
    Returns (rows, bad rows)."""
    st = np.array([a for a, _ in weir], float)
    el = np.array([b for _, b in weir], float)
    rows = []
    for c, a, b in runs:
        z = zmin.get(int(c))
        if z is None or not np.isfinite(z):
            continue
        inner = el[(st > a) & (st < b)]
        w = float(min(np.interp([a, b], st, el).min(), inner.min() if len(inner) else np.inf))
        rows.append({"cell": int(c), "from": round(float(a), 2), "to": round(float(b), 2),
                     "weir_min": round(w, 3), "min_elev": round(float(z), 3),
                     "above": round(float(z) - w, 3)})
    bad = [r for r in rows if r["above"] > tol]
    return rows, bad


def weir_cells_precheck(pts, perim, conn_line, weir, top_u, terrain_tif, srs, cell, o, units,
                        sides=(None,)):
    """3.10.54, CHECK ONLY (the terrain and the weir are not changed): the cells along the dam
    connection where the weir is below the top of dam (the spillway notch; elsewhere the weir is
    the top of dam or the ground above it) against their lowest ground on the written terrain,
    as HEC-RAS checks them. Option weir_cell_check: 'warn' (default; a note and
    run_report.json 'hecras_weir_cells'), 'auto' (fail only when a cell is more than
    weir_cell_fail_ft, default 0.1 ft, above the weir; warn below that), 'fail' (stop the
    build) or 'off'. Returns the result
    with 'action' and 'note', or None when off, without a notch or not possible."""
    from . import hecras_breaklines as hbl
    mode = weir_cell_check_mode(o)
    if mode == "off" or not weir:
        return None
    st = np.array([a for a, _ in weir], float)
    el = np.array([b for _, b in weir], float)
    below = top_u - units.from_ft(0.05)       # the weir is written to 0.01; notches are far lower
    if not (el < below).any():
        return None
    try:
        # 3.116.0: sides (1, -1): a dam connection inside the 2D area, cells on both sides
        runs = [r_ for s_ in sides for r_ in hbl.connection_cells(
            pts, perim, conn_line, units.from_ft(0.1), face_side=s_)]
    except ImportError:                                 # pragma: no cover - no scipy
        return None
    low = []
    for c, a, b in runs:
        inner = el[(st > a) & (st < b)]
        w = min(np.interp([a, b], st, el).min(), inner.min() if len(inner) else np.inf)
        if w < below:
            low.append((c, a, b))
    if not low:
        return None
    cl = np.asarray(conn_line, float)
    seg = np.hypot(*np.diff(cl, axis=0).T)
    along = np.r_[0.0, np.cumsum(seg)]
    ss = np.array([x for _, a, b in low for x in (a, b)])
    xy = np.column_stack([np.interp(ss, along, cl[:, 0]), np.interp(ss, along, cl[:, 1])])
    pad = 6.0 * cell
    lo_xy, hi_xy = xy.min(axis=0) - pad, xy.max(axis=0) + pad
    ras = _tif_window(terrain_tif, (lo_xy[0], lo_xy[1], hi_xy[0], hi_xy[1]), srs, max_cells=6000)
    zmin = hbl.cell_min_elevations(pts, [c for c, _, _ in low], ras, perim)
    tol = units.from_ft(WEIR_CELL_TOL_FT)
    fail_above = units.from_ft(weir_cell_fail_ft(o))
    rows, bad = weir_cell_rows(low, zmin, weir, tol)
    L = units.len_name
    r = {"ok": not bad, "mode": mode, "cells": rows, "bad": len(bad), "tol": tol,
         "terrain_cell": round(float(ras[3]), 3),
         "action": weir_cell_action(mode, bad, fail_above)}
    if mode == "auto":
        r["fail_above"] = round(float(fail_above), 3)
    if not bad:
        r["note"] = ("Weir-cell pre-check: OK, the {} cell(s) along the dam connection where the "
                     "weir is below the top of dam (the spillway notch) reach the weir (highest "
                     "{:+.2f} {u}).".format(len(rows), max(x["above"] for x in rows) if rows
                                             else 0.0, u=L))
    else:
        r["note"] = ("Weir-cell pre-check {}: {} cell(s) along the dam connection sit above the "
                     "weir: {}. HEC-RAS stops with 'SA 2D Connection at Dam has a weir elevation "
                     "lower than the cells ... This is not allowed' (run queue "
                     "c4_hecras_v2e_gmsh_r). Lower the terrain in those cells to the weir, or "
                     "check the spillway crest and stations; the builder does not change "
                     "either.".format(
                         "FAILED" if r["action"] == "fail" else "WARNING", len(bad),
                         "; ".join("cell {} (stations {:,.1f}-{:,.1f}) lowest ground {:.2f}, "
                                   "weir {:.2f}, {:+.2f} {u}".format(
                                       x["cell"], x["from"], x["to"], x["min_elev"],
                                       x["weir_min"], x["above"], u=L) for x in bad)))
    return r


def _boannmesh_final(pts, perim, cell, ptol, srs, units, out, notes, log, ends=None,
                     base_cell=None, chamfer=None):
    """3.150.0: core/boannmesh.gate on the final computation points (the hard gate HEC-RAS
    would otherwise stop on) + its quality figures; the flagged cells (or all, or none:
    NDBREACH_HECRAS_MESH_CELLS) in GIS/mesh_cells.geojson. None without scipy / osgeo.
    3.185.0: `chamfer` is this build's resolved perimeter chamfer (pc_cfg), which gate() needs
    to name a remedy the configured chamfer can actually carry out."""
    from . import boannmesh as bmesh
    try:
        g = bmesh.gate(pts, perim, cell, clip=perimeter_clip(perim), perimeter_tol=ptol,
                       sharp_fail=True, culvert_ends=ends, base_cell=base_cell,
                       chamfer=chamfer)
    except ImportError:                                 # pragma: no cover - no scipy / osgeo
        notes.append("boannmesh: final mesh check not run (no scipy or GDAL in this Python).")
        log(notes[-1])
        return None
    if not g["ok"]:
        raise HecRasModelError(
            "boannmesh: the final computation points make a mesh HEC-RAS would refuse: {}. "
            "Build with structure_breaklines=False, breaklines=False or mesh_seeds='grid', or "
            "a larger cell size.".format("; ".join(g["why"])))
    res = {"ok": True, "check": g["check"], "quality": g["quality"], "warn": g["warn"],
           "culvert_ends": g.get("culvert_ends"),
           "cells_file": None}
    if g["warn"]:
        # 3.182.0: the wrapper used to add "HEC-RAS usually meshes these" to every warning. The
        # 20-40 deg perimeter-corner line added in this release cites a build HEC-RAS 7.0.2
        # refused, so a blanket reassurance over it told the engineer both that the export may
        # stop and that it usually does not. Each warning now carries its own likelihood.
        notes.append("WARNING: boannmesh: {} (check them in GIS/{} if HEC-RAS stops on the "
                     "perimeter).".format("; ".join(g["warn"]), bmesh.CELLS_FILE))
        log(notes[-1])
    mode = bmesh.cells_mode()
    if mode != "off":
        path = os.path.join(out, "GIS", bmesh.CELLS_FILE)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            n = bmesh.write_geojson(path, pts, g, crs=_epsg_text(srs), mode=mode, cell=cell)
            res["cells_file"] = {"path": os.path.join("GIS", bmesh.CELLS_FILE), "cells": n,
                                 "mode": mode}
        except OSError as e:
            log("boannmesh: {} not written ({})".format(bmesh.CELLS_FILE, e))
    notes.append("boannmesh (final points, as HEC-RAS will mesh them): passes HEC-RAS's limits "
                 "(most sides {}, face points most {} cells, perimeter clean); {}.{}".format(
                     g["check"]["max_sides"], g["check"]["max_cells_per_facepoint"],
                     bmesh.summary_text(g, units.len_name),
                     " Cells in GIS/{} ({}).".format(bmesh.CELLS_FILE, mode)
                     if res["cells_file"] else ""))
    log(notes[-1])
    return res


def _boannmesh_row(mc, L):
    b = (mc or {}).get("boannmesh")
    if not b:
        return "not run"
    q = b["quality"]
    return ("{c:,} cells; smallest {s} of a full cell ({sc} under 5 % of their neighbours); "
            "largest size jump across a face {r}x ({rj} over 4x); {pp} points within 2 % of a cell of the "
            "perimeter; {ce}{fl:,} cells flagged{f}").format(
        ce="{} of {} culvert ends in cells under half a full cell; ".format(
            b["culvert_ends"]["small"], b["culvert_ends"]["ends"])
        if (b.get("culvert_ends") or {}).get("ends") else "",
        c=q["cells"], s=q["smallest_cell_fraction"], sc=q["small_cells"],
        r=q["max_neighbour_ratio"], rj=q["size_jumps"], pp=q["points_on_perimeter"],
        fl=q["flagged_cells"],
        f=" (GIS/{})".format(os.path.basename(b["cells_file"]["path"]))
        if b.get("cells_file") else "")


def mesh_check(perimeter, points, cell):
    """A stand-in for HEC-RAS's mesh checks on the cells along the perimeter: the Voronoi
    cell of each point clipped to the perimeter. Returns {'cells_checked', 'max_faces',
    'over_8_faces', 'smallest_fraction'} or None without scipy."""
    try:
        from scipy.spatial import Voronoi
    except ImportError:
        return None
    pts = np.asarray(points, float)
    per = np.asarray(perimeter, float)
    poly = _polygon(per)
    # far-away mirror points close every region
    xmin, ymin = per.min(axis=0) - 10 * cell
    xmax, ymax = per.max(axis=0) + 10 * cell
    frame = [(xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax)]
    from . import hecras_breaklines as _hbl
    vor = _hbl.centred_voronoi(np.vstack([pts, frame]))  # 3.10.82: qhull round-off
    d = point_segment_distance(pts[:, 0], pts[:, 1], list(map(tuple, per)) + [tuple(per[0])])
    edge = np.nonzero(d < 1.5 * cell)[0]
    worst, over, small = 0, 0, 1.0
    for i in edge:
        reg = vor.regions[vor.point_region[i]]
        if not reg or -1 in reg:
            continue
        cellpoly = _polygon(vor.vertices[reg]).Intersection(poly)
        if cellpoly is None or cellpoly.IsEmpty():
            continue
        rings = _rings(cellpoly)
        if not rings:
            continue
        nf = len(rings[0][1])
        worst = max(worst, nf)
        over += nf > 8
        small = min(small, cellpoly.GetArea() / cell ** 2)
    return {"cells_checked": int(len(edge)), "max_faces": int(worst), "over_8_faces": int(over),
            "smallest_fraction": round(float(small), 3)}


def write_terrain(dem_path, path, srs, cell, bounds, factor, src_nodata, zunit, rows=512):
    """The DEM warped into the model CRS on a `cell` grid over `bounds`, elevations times
    `factor` (to project units), as a tiled Float32 GeoTIFF. The warp is a virtual raster
    read in blocks of rows, so a large terrain never has to fit in memory."""
    gdal, _, _ = _ogr()
    from ..damsuite import gdalsafe as GS
    drv = gdal.GetDriverByName("GTiff")
    if os.path.exists(path):
        drv.Delete(path)
    kw = dict(format="VRT", dstSRS=srs.ExportToWkt(), xRes=cell, yRes=cell,
              outputBounds=bounds, resampleAlg="bilinear", dstNodata=-9999.0,
              outputType=gdal.GDT_Float32)
    if src_nodata is not None:
        kw["srcNodata"] = src_nodata
    from .warp_opts import no_overviews, no_vshift   # 3.10.43: the terrain from the full-res DEM
    # 3.10.89: values as stored (no vertical shift): `factor` is the only unit conversion
    vrt = GS.checked(gdal.Warp("", dem_path, options=gdal.WarpOptions(
        **no_vshift(gdal, no_overviews(gdal, kw)))), "reprojecting the DEM {}".format(dem_path))
    nx, ny = vrt.RasterXSize, vrt.RasterYSize
    ds = GS.checked(drv.Create(path, nx, ny, 1, gdal.GDT_Float32,
                               options=["COMPRESS=DEFLATE", "TILED=YES", "PREDICTOR=3",
                                        "BIGTIFF=IF_SAFER"]), "creating {}".format(path))
    ds.SetGeoTransform(vrt.GetGeoTransform())
    ds.SetProjection(srs.ExportToWkt())
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(-9999.0)
    src = vrt.GetRasterBand(1)
    for r0 in range(0, ny, rows):
        n = min(rows, ny - r0)
        a = src.ReadAsArray(0, r0, nx, n).astype(np.float32)
        ok = a != -9999.0
        if abs(factor - 1.0) > 1e-12:
            a[ok] = a[ok] * np.float32(factor)
        b.WriteArray(a, 0, r0)
    b.SetUnitType(zunit)
    b.FlushCache()
    ds = vrt = None
    return path


def _write_tif(path, a, x0, y0, cell, srs, zunit):
    gdal, _, _ = _ogr()
    from ..damsuite import gdalsafe as GS
    drv = gdal.GetDriverByName("GTiff")
    if os.path.exists(path):
        drv.Delete(path)
    ds = GS.checked(drv.Create(path, a.shape[1], a.shape[0], 1, gdal.GDT_Float32,
                               options=["COMPRESS=DEFLATE", "TILED=YES", "PREDICTOR=3",
                                        "BIGTIFF=IF_SAFER"]), "creating {}".format(path))
    ds.SetGeoTransform((x0, cell, 0.0, y0, 0.0, -cell))
    ds.SetProjection(srs.ExportToWkt())
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(-9999.0)
    b.SetUnitType(zunit)
    b.WriteArray(np.where(np.isfinite(a), a, -9999.0).astype(np.float32))
    b.FlushCache()
    ds = None
    return path


def write_layout(path, m, srs, bc_slope_how="", P=None, skipped=()):
    """The model's geometry as GeoPackage layers in the model CRS, to check in QGIS.
    v3.12.0: with structures, 'Structure connections' (the connection lines in the 2D area)
    and 'Structures from the run' (each run structure's line, exported or why not)."""
    _, ogr, _ = _ogr()
    drv = ogr.GetDriverByName("GPKG")
    if os.path.exists(path):
        drv.DeleteDataSource(path)
    ds = drv.CreateDataSource(path)

    def layer(name, gtype, rows):
        lyr = ds.CreateLayer(name, srs, gtype)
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
    u = m.units.len_name
    layer("2D flow area", ogr.wkbPolygon, [(_polygon(m.perimeter), {
        "name": AREA_NAME, "cell_size": float(m.cell), "cells": str(len(m.points)),
        "manning_n": float(m.manning_n), "units": u})])
    if getattr(m, "reservoir_mode", "storage_area") == "2d":
        # 3.116.0: the reservoir is in the 2D area; the pool starts at the IC point's level
        layer("Reservoir (in the 2D area)", ogr.wkbPolygon, [(_polygon(m.reservoir), {
            "name": SA_NAME, "note": "outline of the pool on the terrain (display only); the "
            "2D area holds it and the IC point sets its starting level"})])
        layer("IC points", ogr.wkbPoint, [(_point(x, y), {
            "name": n, "wse": float(m.initial_wse), "units": u}) for n, x, y in m.ic_points])
    else:
        layer("Reservoir storage area", ogr.wkbPolygon, [(_polygon(m.reservoir), {
            "name": SA_NAME, "note": "display only; HEC-RAS uses the elevation-volume curve"})])
    b = m.breach
    layer("Dam connection", ogr.wkbLineString, [(_line(m.conn_line), {
        "name": CONN_NAME, "breach_center_sta": float(b["center_station"]),
        "breach_bottom_width": float(b["bottom_width"]),
        "breach_bottom_elev": float(b["bottom_elev"]), "units": u})])
    layer("Normal depth boundary", ogr.wkbLineString, ([(_line(m.bc_line), {
        "name": BC_NAME, "friction_slope": float(m.bc_slope), "slope_from": bc_slope_how})]
        if len(m.bc_line) >= 2 else []) + [
        (_line(q["line"]), {"name": q["name"], "friction_slope": float(q["slope"]),
                            "slope_from": "as " + BC_NAME})
        for q in (getattr(m, "outflow_lines", None) or [])])
    # breach centre on the line
    A = np.asarray(m.conn_line[0])
    B = np.asarray(m.conn_line[-1])
    L = float(np.hypot(*(B - A))) or 1.0
    c = A + (B - A) * float(b["center_station"]) / L
    rows = [(_point(*c), {"what": "breach centre"})]
    if P is not None:
        rows.append((_point(*P), {"what": "dam point of the run"}))
    layer("Breach centre", ogr.wkbPoint, rows)
    # v3.12.0: culverts, bridges and notches
    if m.structures:
        layer("Structure connections", ogr.wkbLineString, [(_line(c["line"]), {
            "name": c["name"], "kind": c["kind"], "structure": c["source_name"],
            "hecras": "culvert group" if c["culvert"] else "weir with an open gap",
            "units": u}) for c in m.structures])
    rows = [(_line(c["structure_line"]), {"name": c["source_name"], "kind": c["kind"],
                                          "exported": "yes", "connection": c["name"]})
            for c in m.structures]
    rows += [(_line(sk["line"]), {"name": sk["name"], "kind": sk["kind"], "exported": "no",
                                  "connection": sk["why"]})
             for sk in skipped if len(sk["line"]) >= 2]
    if rows:
        layer("Structures from the run", ogr.wkbLineString, rows)
    ds = None
    return path


def adv_conv_row(info):
    """3.159.0: the README row of Advanced Convergence, only when it is on (a default package
    keeps its README byte for byte)."""
    sv = (info.get("solver") or {}).get("settings") or {}
    if not sv.get("adv_conv"):
        return None
    return ("| Advanced Convergence (3.159.0) | on (HEC-RAS 6.6+) | WS max tolerance {:g}, RMS "
            "{:g}, stalling {:g} %; plan key value {} (matches a plan HEC-RAS saved with the "
            "box ticked). Stops a stalled 2D iteration early; compare a run with it off before "
            "using it for a breach study |".format(
                sv["adv_ws_max_tol"], sv["adv_ws_rms_tol"], sv["adv_stall_tol"], ADV_CONV_ON))


def solver_row(info):
    """3.10.85: the README row of the solver settings (hecras_solver)."""
    sv = (info.get("solver") or {}).get("settings") or {}
    if not sv:
        return "| Solver settings | as before 3.10.85 | |"
    src = (info.get("solver") or {}).get("source") or {}
    own = sorted(k for k, v in src.items() if v != "default")
    return ("| Solver settings (3.10.85) | {} iterations (2D and 1D), step {} {:g} s, "
            "{} SA/2D iterations | dam / breach rows {} x cell; weir coef dam {:g}, "
            "structures {:g}; culvert Ke pipe {:g} / box {:g}, exit {:g}; variable time step "
            "{}; 2D cores {} ({}); IC ramp-up {:g} h (fraction {:g}); breach progression {}; "
            "{} |".format(
                sv["max_iter"], sv["dt_mode"], sv["dt_s"], sv["d1d2_maxiter"],
                ("auto (0.5)" if sv["conn_spacing"] is None else "{:g}".format(sv["conn_spacing"])),
                sv["dam_weir_coef"], sv["struct_weir_coef"],
                sv["culvert_ke_pipe"], sv["culvert_ke_box"], sv["culvert_exit_loss"],
                "on" if sv.get("adaptive", True) else "off",
                (info.get("solver") or {}).get("d2_cores") or "all",
                (info.get("solver") or {}).get("cores_how") or "",
                sv.get("ic_time_hr", 0.0), sv.get("ic_ramp_frac", 0.1),
                sv.get("breach_progression", "linear"),
                "set: " + ", ".join(own) if own else "defaults (NDBREACH_HECRAS_* to change)"))


def outflow_row(info, L):
    """3.10.85: the README row of the outflow edges and the ANUGA clip."""
    of = info.get("outflow") or {}
    if not of:
        return "| Outflow edges | none (before 3.10.85) | |"
    clip = of.get("clip") or {}
    lines = of.get("lines") or []
    return "| Outflow edges | {} | {}; {} |".format(
        "{} line(s), {:,.0f} {}".format(len(lines), sum(q["length"] for q in lines), L)
        if lines else "none", "mode " + str(of.get("mode")),
        "2D area clipped to the ANUGA mesh ({:.0%} kept)".format(clip.get("area_kept") or 0)
        if clip.get("used") else "not clipped: " + str(clip.get("why") or "off"))


def _td39_text(r):
    from . import td39
    return td39.level_pool_text(r)


def _time_step_text(m):
    c = m.courant or {}
    base = "base step: Courant number (V dt / dx) about {:g} at the run's peak velocity".format(
        float(c.get("max") or (1 if m.equation == EQ_SWE else 2)))
    if not c.get("adaptive"):
        return base + "; fixed step"
    cmax = float(c.get("max") or (1.0 if m.equation == EQ_SWE else 2.0))
    cmin = float(c["min"]) if c.get("min") is not None else COURANT_MIN_RATIO * cmax
    return (base + "; adaptive (Courant {:g} to {:g}, halved up to {} times, doubled up to {} "
            "times after {} steps below the minimum)".format(
                cmin, cmax, int(c.get("max_halving") or 0), int(c.get("max_doubling") or 0),
                int(c.get("count_to_double") or 0)))


def _site_rows(site, L):
    """v3.10.17: README rows for the site checks."""
    if not site:
        return []
    st = site.get("storage") or {}
    rows = ["| Ground just below the dam (breach) | {} ft | lowest ground just past the toe "
            "across the breach; top of dam {} ft, dam height {} ft |".format(
                site.get("toe_ground_ft"), site.get("top_of_dam_ft"), site.get("dam_height_ft")),
            "| Reservoir in the DEM | lowest ground {} ft, {} ac below the top of dam | storage "
            "curve: bottom {} ft, {} ac at the top |".format(
                st.get("ground_min_ft"), st.get("outline_area_ac"), st.get("curve_min_ft"),
                st.get("curve_area_top_ac"))]
    if site.get("breach_bottom_raised_ft"):
        rows.append("| Breach bottom raised | {} ft | to the ground the breach flows onto |"
                    .format(site["breach_bottom_raised_ft"]))
    cut = site.get("breach_cut") or {}
    if cut.get("cells"):
        rows.append("| Terrain cut at the breach | {} x {} {}, to {} | so the 2D cells at the "
                    "breach reach its bottom |".format(cut.get("width"), cut.get("length"), L,
                                                       cut.get("z")))
        if cut.get("corner_margin") is not None:
            rows.append("| Breach cut past the corners | {} {} each side ({} {} flat), then "
                        "side slope {}:1 | so the dam-row cells centred on the bottom corners "
                        "reach the invert |".format(cut["corner_margin"], L, cut.get("flat_width"),
                                                   L, cut.get("side_slope")))
    if site.get("problems") and site.get("scope") == "hydrograph":
        rows.append("| Site checks (breach model) | {} problem(s), not applied | hydrograph-"
                    "inflow plan: no breach, dry reservoir |".format(len(site["problems"])))
    if site.get("overridden"):
        rows.append("| **Site checks** | **FAILED, overridden** | ALLOW_BAD_SITE / allow_bad_site;"
                    " the results are not meaningful |")
    return rows


def reservoir_row(m, info, L):
    """3.116.0: the README row on the reservoir (storage area curve, or the pool in 2D)."""
    if getattr(m, "reservoir_mode", "storage_area") != "2d":
        return ("| Reservoir curve | {} points | the plugin's storage law: storage at the top of "
                "dam, surface area, dam height (exponent {:.2f}) |".format(
                    len(m.elev_volume), info["storage_exponent"]))
    r = info.get("reservoir") or {}
    c = r.get("carve") or {}
    return ("| Reservoir | in the 2D area: {:,.0f} acre-ft below the starting pool on the "
            "terrain, {:,.0f} ac | the storage curve holds {:,.0f} acre-ft there; bed {} |".format(
                r.get("pool_volume_acft") or 0.0, r.get("pool_area_ac") or 0.0,
                r.get("curve_volume_acft") or 0.0,
                "carved to the curve ({} bed)".format(c.get("bed_method"))
                if c.get("applied") else "as the DEM shows it ({})".format(
                    c.get("why") or "not carved")))


README_STEPS_HEADING = "## Steps left to do in HEC-RAS (6.x)"


def write_readme(path, m, info, notes, dam, params):
    u = m.units
    L = u.len_name
    b = info["breach"]
    res2d = getattr(m, "reservoir_mode", "storage_area") == "2d"
    lines = [
        "# HEC-RAS model: {}".format(m.title), "",
        (("Built by the ND Dam Breach Runner with the reservoir inside the 2D flow area: one "
          "2D area holds the pool (its terrain, the bed carved to the storage curve where the "
          "DEM holds less) and the valley below; the dam is a 2D-to-2D connection on the crest "
          "with the breach, and an IC point starts the pool at its level. ")
         if res2d else
         ("Built by the ND Dam Breach Runner the way HEC's tutorial *Dam Breach - Simple 2D "
          "Geometry* builds a model: the reservoir is a storage area, the dam is an SA/2D "
          "connection with the breach, and the valley below is a 2D flow area. ")) +
        "**The values are the plugin's screening estimates; review them before a "
        "submittal.**", "",
        "## Files", "",
        "| File | What |", "|---|---|",
        "| `{0}.prj` | HEC-RAS project ({1}) |".format(m.name, u.label),
        "| `{0}.g01` | Geometry: {4}2D area ({1:,} cells of {2:g} {3}), dam "
        "connection, boundary line{5} |".format(m.name, info["cells"], info["cell"], L,
                                                "" if res2d else "storage area, ",
                                                ", IC point" if res2d else ""),
        "| `{0}.u01` | Unsteady flow: {1}, normal depth |".format(
            m.name, "the pool's level at the IC point" if res2d else "initial pool, inflow"),
        "| `{0}.p01` | Plan: {1:g} h, {2} time step, {3}, the breach |".format(
            m.name, info["sim_hours"], info["comp_interval"], info["equation"]),
        "| `{0}.rasmap` | RAS Mapper: projection and geometry |".format(m.name),
        "| `GIS/Projection.prj` | Coordinate system {} |".format(info["crs"]),
        "| `Terrain/{0}.tif` | DEM in that system, elevations in {1}, {2:g} {1} cells |".format(
            m.terrain_name, L, info["terrain_cell"]),
        "| `GIS/HECRAS Layout.gpkg` | The same geometry as layers, to check in QGIS |", "",
        README_STEPS_HEADING, "",
        "HEC-RAS makes two files itself, in its own binary format: the terrain and the "
        "preprocessed geometry.", "",
        "1. Open `{}.prj` in HEC-RAS. Open RAS Mapper; if it asks for the projection, choose "
        "`GIS/Projection.prj`.".format(m.name),
        "2. RAS Mapper: *Project > Create a New RAS Terrain*, add `Terrain/{}.tif`, save it in "
        "`Terrain/` (vertical units {}).".format(m.terrain_name, L),
        "3. Right-click the geometry > *Manage Geometry Associations* (6.x: Geometry > "
        "Terrain) and pick that terrain.",
        "4. Still in RAS Mapper, right-click the 2D flow area > *Edit 2D Area Properties* and "
        "press *Generate Computation Points* only if you want a different cell size; the "
        "points are already there. Then *Geometry > Compute Property Tables* (or let the "
        "plan's geometry preprocessor do it). Check the mesh messages.",
        "5. (Optional) Land cover: the 2D area uses one Manning's n ({:g}). If the run used "
        "an NLCD or Manning raster, make a RAS land cover layer and associate it.".format(
            m.manning_n),
        "6. Open the plan `{}.p01` and *Compute*. Then compare the HEC-RAS results with the "
        "plugin's: *Import HEC-RAS 2D results as rasters* reads the `.p01.hdf`.".format(m.name),
        "",
        "## Values and where they come from", "",
        "| Item | Value | From |", "|---|---|---|",
        "| Coordinate system | {} | {} |".format(info["crs"], info["crs_why"]),
        "| DEM elevations | {} | {} |".format(L, info["dem_z"]),
        "| 2D area | {:,.0f} {}2 | flooded extent of the run + {:,.0f} {} each side + {:,.0f} {} "
        "at the end of the inundation, cut along the dam line{} |".format(
            info["area"], L, info["side_buffer"], L, info["end_buffer"], L,
            ", joined with the reservoir and a band along the dam" if res2d else ""),
        "| Cell size | {:g} {} | {} |".format(info["cell"], L,
                                             "chosen" if info.get("cell_chosen") else
                                             "about {:,} cells".format(DEFAULTS["target_cells"])),
        "| Manning's n | {:g} | the run's default n |".format(m.manning_n),
        reservoir_row(m, info, L),
        "| Initial pool | {:.2f} {} | the run's starting water surface{} |".format(
            info["initial_wse"], L, " (IC point '{}')".format(IC_POINT_NAME) if res2d else ""),
        "| Dam weir | {} points along {:,.0f} {} | top of dam {:.2f}, or the ground where "
        "higher; coefficient {:g} |".format(info["weir_points"], info["dam_line"], L,
                                            u.from_ft(dam.top_of_dam_ft), m.weir_coef),
        "| Breach centre station | {:.1f} {} | {} |".format(b["center_station"], L,
                                                          info["centre_how"]),
        "| Breach bottom width / elevation | {:.1f} / {:.2f} {} | the run's breach "
        "parameters |".format(b["bottom_width"], b["bottom_elev"], L),
        "| Side slopes | {:g} H:1V | the run |".format(b["left_slope"]),
        "| Formation time | {:g} h, linear | the run |".format(b["formation_hr"]),
        "| Failure mode | {} | {} |".format(
            "Piping" if b["piping"] else "Overtopping",
            "the plugin's breach shape (hec_breach_mode match_plugin)"
            if info.get("hec_breach_mode", "failure_mode") == "match_plugin" else
            "the run (default piping, Froehlich 2008)"),
        "| Flow at the dam | {} | {} |".format(
            *(("2D equations", "the breach opens from the top" if not b["piping"] else
               "{}=1; HEC-RAS 6.6 may hold the reservoir back until the pipe collapses".format(
                   DAM_OVERFLOW_2D_ENV)) if dam_overflow_2d(b) else
              ("weir equation", "a piping breach: with the 2D equations HEC-RAS 6.6 reports the "
               "pipe flow but moves no water until the pipe collapses, so the peak is too high"
               if b["piping"] else "{}=0".format(DAM_OVERFLOW_2D_ENV)))),
        "| Breach weir coefficient | {:g} | the plugin's breach weir (HEC-RAS default 2.6) |"
        .format(b["weir_coef"]),
        breach_start_row(b, info, L),
        "| Spillway | {} | {} |".format(
            "not modelled" if not info.get("spillway") else
            "{width:g} {L} notch at {crest:.2f} {L}, stations {s0:,.0f}-{s1:,.0f}".format(
                L=L, s0=info["spillway"]["stations"][0], s1=info["spillway"]["stations"][1],
                **info["spillway"]),
            "give spillway_crest_ft and spillway_width_ft (options or dam.json)"
            if not info.get("spillway") else info["spillway"]["source"] + (
                "; inflow {:,.0f} {} until the breach starts keeps the pool".format(
                    info["spillway"]["warmup_inflow"], u.q_name)
                if info["spillway"].get("warmup_inflow") else "")),
        ("| Downstream boundary | none: closed perimeter (outflow 'none') | the valley slope "
         "{:.5f} is only reported |".format(info["bc_slope"])
         if (info.get("outflow") or {}).get("closed") else
         "| Downstream boundary | normal depth, slope {:.5f} | {} |".format(
             info["bc_slope"], info["bc_slope_how"])),
        "| Boundary vs flooded receptors (HEC TD-39) | {} | the normal-depth boundary should be "
        "below every place whose stage is counted |".format(
            "nearest flooded {receptor}: {nearest_ft:,.0f} ft".format(
                **info["bc_receptor_distance"]) if info.get("bc_receptor_distance") else
            "no receptors in the run"),
        "| Level-pool routing error (Fread, HEC TD-39 Fig. 1) | {} | {} |".format(
            _td39_text(info.get("level_pool_error")),
            ("the reservoir is in the 2D area (full dynamic routing)"
             if (info.get("level_pool_error") or {}).get("reservoir_in_2d") else
             "the reservoir is a storage area (level pool); Tr = breach formation time")),
        "| Time step | {} | {} |".format(info["comp_interval"], _time_step_text(m) + (
            "; " + (info.get("solver") or {}).get("time_step_how")
            if (info.get("solver") or {}).get("time_step_how") else "")),
        solver_row(info),
    ] + ([adv_conv_row(info)] if adv_conv_row(info) else []) + [
        outflow_row(info, L),
        "| Solver tolerances | {} | UNET ZTol {ztol:g}, ZSATol {zsatol:g}; 2D Z {d2_ztol:g}, "
        "volume {d2_voltol:g}, {d2_maxiter} iterations |".format(
            (info.get("tolerances") or {}).get("name", "default"),
            **((info.get("tolerances") or {}).get("values") or TOLERANCES["default"])),
        computation_points_row(info, L),
        "| Breaklines | {} | {} |".format(
            ", ".join(b["name"] for b in (info.get("breaklines") or {}).get("lines", []))
            or "none", "built into the computation points: pairs of points across each line "
            "(faces on the line) and an even row along the dam; re-enforce them in RAS Mapper "
            "only if you move them" if info.get("breaklines") else "off (option breaklines)"),
        "| Plugin breach peak on this breach | {} | {} |".format(
            "{:,.0f} cfs at {:.2f} h after the breach starts".format(
                info["plugin_reference"]["peak_cfs"],
                info["plugin_reference"]["peak_hr_after_breach"])
            if info.get("plugin_reference") else "not computed",
            "the plugin's routing with this plan's breach bottom, width, slopes and time "
            "(compare with the HEC-RAS breach flow); the run's own peak was {}".format(
                (info.get("plugin_reference") or {}).get("run_peak_cfs"))),
        "| Mesh check (cells along the perimeter) | {} |  Voronoi cells clipped to the "
        "perimeter, as HEC-RAS builds them |".format(
            "not run (no scipy)" if not info.get("mesh_check") else
            "{cells_checked} checked, most faces {max_faces}, over 8 faces {over_8_faces}, "
            "smallest {smallest_fraction:g} of a full cell".format(**info["mesh_check"])),
        "| Voronoi pre-check (every cell) | {} | HEC-RAS refuses a cell with more than 8 "
        "sides; points nudged or removed locally before writing |".format(
            "not run (no scipy)" if not (info.get("mesh_check") or {}).get("voronoi_precheck")
            else "{cells:,} cells, most sides {max_sides}, over 8: {over_interior} inside + "
            "{over_boundary} on the perimeter; face points: most {max_cells_per_facepoint} "
            "cells, over 8: {facepoints_over}".format(**info["mesh_check"]["voronoi_precheck"])
            + "; {} nudged, {} removed".format(info["mesh_check"]["nudged"],
                                               info["mesh_check"]["removed"])),
        "| Perimeter pre-check | {} | HEC-RAS stops on a perimeter cell cut in two or a "
        "sliver perimeter face ('face errors detected on the perimeter of the mesh'); "
        "points nudged or removed locally before writing |".format(
            "not run (no scipy)" if not (info.get("mesh_check") or {}).get("voronoi_precheck")
            else "found {f[split_cells]} cut in two, {f[short_perimeter_faces]} sliver faces, "
            "{f[perimeter_corners_near_edge]} corners on a cell edge; {n} nudged, {r} removed; "
            "now {c[split_cells]} / {c[short_perimeter_faces]} / "
            "{c[perimeter_corners_near_edge]}, shortest perimeter face {c[min_perimeter_face]}, "
            "nearest corner to an edge {c[min_corner_to_edge]}".format(
                f=info["mesh_check"].get("perimeter_found") or {
                    "split_cells": 0, "short_perimeter_faces": 0,
                    "perimeter_corners_near_edge": 0},
                c=info["mesh_check"]["voronoi_precheck"],
                n=info["mesh_check"].get("perimeter_nudged", 0),
                r=info["mesh_check"].get("perimeter_removed", 0))),
        "| Mesh quality (boannmesh, final points) | {} | the cells as HEC-RAS will build them "
        "after every point edit: tiny cells and big jumps in cell size across a face make "
        "HEC-RAS cut its time step; flagged cells in the GeoJSON |".format(
            _boannmesh_row(info.get("mesh_check"), L)),
        "| Breach-cell pre-check | {} | every cell fronting the final breach bottom on the "
        "dam connection reaches the invert (HEC-RAS: 'weir breach lower than the cells they "
        "are connected to'; Absaraka v2c: 38.7 % volume error) |".format(
            _breach_cells_row((info.get("site") or {}).get("breach_cells"), L)),
        "| Simulation | {:g} h from {} 00:00 | {} |".format(
            info["sim_hours"], START_DATE, info.get("sim_how") or ""),
        "| Dam line | {:,.0f} {} | {} |".format(info["dam_line"], L,
                                              info.get("dam_line_how") or ""),
        ] + _dam_axis_rows(info.get("dam_axis"), L) + _site_rows(info.get("site"), L) + ["",
        "## Not carried over from the run", "",
        "- DEM edits made for the run (channels, ponds, notches, buildings, a proposed "
        "embankment) are not in the terrain: add them in RAS Mapper as terrain "
        "modifications if they matter.",
        ("- Outlets: not modelled; the spillway is the notch above." if info.get("spillway") else
         "- Spillways and outlets: the dam is a weir at the top of dam. Give the spillway crest "
         "and width (spillway_crest_ft, spillway_width_ft) to add it as a notch."),
        "- HEC-RAS routes the breach itself (weir flow through the opening); its peak will "
        "differ from the plugin's {:,.0f} cfs.".format(float(params.get("peak_cfs") or 0)),
        "- " + BREACH_SHAPE_NOTE,
        ""]
    # v3.12.0: culverts, bridges and notches (nothing is added when the run had none)
    k = lines.index("## Not carried over from the run")
    lines[k:k] = structures_readme(m, info.get("structures"))
    if notes:
        lines += ["## Notes", ""] + ["- " + n for n in notes] + [""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


def breach_start_row(b, info, L):
    """v3.10.22: the README row on when the breach starts."""
    if b.get("start_mode") == "time":
        ic = float((info.get("breach_start") or {}).get("ic_time_hr") or 0.0)
        st = float(b.get("start_hr") or 0.0)
        if info["scenario"] == "flood":
            how = "the run's breach initiation in the flood record"
        elif st <= 0:
            # 3.116.0 (PierreD 2026-12-01): the breach at 0:00, after the warm-up
            how = ("sunny day: the breach starts at 0:00{}; the plugin's times and HEC-RAS's "
                   "line up".format(", after a {:g} h 2D warm-up that HEC-RAS runs before t = 0 "
                                    "('UNET D2 TotalICTime')".format(ic) if ic > 0 else ""))
        else:
            how = ("sunny day: {:g} h with the pool at its starting level, then the breach; add "
                   "{:g} h to the plugin's times to compare".format(st, st))
        return "| Breach start | at {:g} h (set time) | {} |".format(st, how)
    return "| Breach trigger | water surface {:.2f} {} | {} |".format(
        b["trigger_wse"], L, "the run's trigger" if info["scenario"] == "flood" else
        "sunny day: the breach starts with the run")


def _model_structures(o, report, to_model, srs, log):
    """The structures build_model exports: the run's, or those of o['structures_from'] (3.10.56).
    Returns (structs, source text, their transformer to the model CRS)."""
    from . import hecras_structures as hstr
    if o.get("structures") and o.get("structures_from"):
        structs, ssrc, s_wtext, snotes = hstr.load_run_structures(o["structures_from"])
        for n_ in snotes:
            log("Structures: " + n_)
        return structs, ssrc, (transformer(srs_from(s_wtext), srs) if s_wtext else None)
    structs, ssrc = run_structures(report) if o["structures"] else ([], "")
    return structs, ssrc, to_model


def _seed_structures(o, report, to_model, perim, cell, terrain_tif, srs, units, log):
    """3.10.75: the connection lines for the gmsh seeds ([{'line', 'size'}], size =
    hecras_structures.structure_spacing of the line), so the points are graded down to the
    breakline spacing at every culvert / bridge. The same connections as the build makes later
    (hecras_structures.connections; the terrain may differ only by the breach cut), found here
    silently; [] without structures or structure breaklines, or on any error (the seeds are
    then as before)."""
    if not (o.get("structures") and o.get("structure_breaklines", True)):
        return []
    from . import hecras_structures as hstr
    try:
        structs, _, s_to_model = _model_structures(o, report, to_model, srs, lambda m: None)
        if not structs:
            return []
        sinfo = hstr.connections(structs, s_to_model, perim, cell, terrain_tif, srs, units)
    except Exception as e:                             # noqa: BLE001 - seeds then as before
        log("gmsh seeds: no structure refinement ({}: {})".format(type(e).__name__, e))
        return []
    out = []
    for c in sinfo["exported"]:
        ln = np.asarray(c["line"], float)
        out.append({"name": c["name"], "line": ln.tolist(), "size": hstr.structure_spacing(
            float(np.hypot(*(ln[-1] - ln[0]))), cell, units),
            "culvert": culvert_footprint(ln, c.get("culvert"))})
    return out


def _point_at_station(line, st):
    """The point `st` along a polyline (clamped to its ends)."""
    ln = np.asarray(line, float).reshape(-1, 2)
    seg = np.hypot(*np.diff(ln, axis=0).T)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    st = min(max(float(st), 0.0), float(cum[-1]))
    k = min(int(np.searchsorted(cum, st, side="right")) - 1, len(seg) - 1)
    t = 0.0 if seg[k] <= 0 else (st - cum[k]) / seg[k]
    return ln[k] + t * (ln[k + 1] - ln[k])


def culvert_footprint(line, culv):
    """3.138.0: (x, y, total opening) of a connection's culvert group: the middle of its barrel
    stations on the connection line and barrels x span plus the gaps between them; None
    without a culvert."""
    if not culv or not culv.get("stations"):
        return None
    st = [float(v) for v in culv["stations"]]
    span = float(culv.get("span") or 0.0)
    if span <= 0:
        return None
    xy = _point_at_station(line, 0.5 * (min(st) + max(st)))
    return (float(xy[0]), float(xy[1]), float(max(st) - min(st) + span))


def culvert_clear_frac(environ=None):
    """CULVERT_CLEAR_FRAC, or NDBREACH_HECRAS_CULVERT_CLEAR (0 = off)."""
    env = os.environ if environ is None else environ
    v = str(env.get(CULVERT_CLEAR_ENV, "")).strip()
    if v == "":
        return CULVERT_CLEAR_FRAC
    try:
        f = float(v)
    except ValueError:
        raise HecRasModelError("{} must be a number (got {!r})".format(CULVERT_CLEAR_ENV, v))
    if not 0.0 <= f <= 10.0:
        raise HecRasModelError("{} must be 0 to 10 (got {!r})".format(CULVERT_CLEAR_ENV, v))
    return f


def clear_culverts(pts, prot, footprints, frac, keep=None):
    """3.138.0: the computation points with none within frac x the total opening of each
    culvert (footprints [(x, y, opening)]); `keep` (bool per point) are never dropped (the dam
    row and breach cells). Returns (points, protected, dropped count, culverts cleared)."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    prot = np.zeros(len(pts), bool) if prot is None else np.asarray(prot, bool)
    keep = np.zeros(len(pts), bool) if keep is None else np.asarray(keep, bool)
    drop = np.zeros(len(pts), bool)
    n = 0
    for f in footprints or []:
        if not f or frac <= 0:
            continue
        x, y, w = f
        r = frac * float(w)
        hit = (np.hypot(pts[:, 0] - x, pts[:, 1] - y) < r) & ~keep
        if hit.any():
            n += 1
            drop |= hit
    return pts[~drop], prot[~drop], int(drop.sum()), n


def _overflow_text(sinfo, u):
    """3.149.0: how the flow over the roads at the structures is computed."""
    ex = sinfo.get("exported") or []
    n2d = sum(1 for c in ex if c.get("overflow_2d"))
    if ex and n2d == len(ex):
        return ("Flow over the road takes the 2D equations ('Use 2D for Overflow'; {}=0 for the "
                "weir equation, coefficient {:g}). The line ends where the road stands less "
                "than {:g} ft above the ground on both sides (no embankment; {}=0 turns this "
                "off).".format(STRUCT_OVERFLOW_2D_ENV, u.weir_coef(STRUCT_WEIR_COEF),
                               struct_clip_ft(), STRUCT_CLIP_ENV))
    return ("Flow over the road is the weir equation (coefficient {:g}), not the 2D equations "
            "({}=1 for the 2D equations).".format(u.weir_coef(STRUCT_WEIR_COEF),
                                                   STRUCT_OVERFLOW_2D_ENV))


def structures_readme(m, sinfo):
    """v3.12.0: the README section on the run's culverts, bridges and notches: what became of
    each one and what to check in HEC-RAS. [] when the run had none."""
    if not sinfo or not (sinfo.get("exported") or sinfo.get("skipped")):
        return []
    u = m.units
    L = u.len_name
    out = [
        "## Culverts, bridges and notches", "",
        "From {}. Each one that lies in the 2D area is an SA/2D area connection *inside* the "
        "2D area (upstream and downstream both `{}`), the way HEC-RAS models a road embankment "
        "with culverts in a 2D area. Its connection line crosses the embankment where the "
        "structure line is highest, perpendicular to that line, and runs along the road each "
        "way until the ground is {:g} ft above the road at the structure (at most {:,.0f} ft "
        "each side, and one cell inside the 2D area). The weir is the terrain along that line "
        "(the road crest). {}"
        .format(sinfo["source"], AREA_NAME, STRUCT_RISE_FT, STRUCT_MAX_HALF_FT,
                _overflow_text(sinfo, u)), "",
        "**These connections follow the keyword lines of HEC's own example geometries but have "
        "NOT been opened in HEC-RAS. Check every one (below) before you run the plan.**", ""]
    ex = sinfo.get("exported") or []
    if ex:
        out += ["| Connection | Structure | In HEC-RAS | Opening | Inverts US / DS ({0}) | "
                "Length ({0}) | Weir |".format(L), "|---|---|---|---|---|---|---|"]
        for c in ex:
            weir = "{} points along {:,.0f} {}, road top {:,.0f} {} wide".format(
                len(c["weir"]), float(np.hypot(*np.subtract(c["line"][1], c["line"][0]))), L,
                c["weir_width"], L)
            cv, gp = c["culvert"], c["gap"]
            if cv:
                pipe = cv["shape"] == CULVERT_TYPES["pipe"][0]
                how = ("culvert group: {} (shape {}), FHWA chart {} scale {}, n {:g}, entrance "
                       "loss {:g}, exit loss {:g}".format(
                           "concrete pipe" if pipe else "box", cv["shape"], cv["chart"],
                           cv["scale"], cv["n"], cv["entrance"], cv["exit"]))
                size = ("{} x {} {} diameter".format(cv["barrels"], num(cv["rise"], 2), L) if pipe
                        else "{} x {} x {} {} (span x rise)".format(
                            cv["barrels"], num(cv["span"], 2), num(cv["rise"], 2), L))
                inv = "{:.2f} / {:.2f} ({})".format(cv["inv_up"], cv["inv_dn"], cv["inverts_from"])
                length = "{:,.0f}".format(cv["length"])
            else:
                how = "weir with an open gap (no deck, piers or pressure flow)"
                size = "gap {} {} wide".format(num(gp["width"], 1), L)
                inv = "gap floor {:.2f} ({})".format(gp["floor"], gp["inverts_from"])
                length = ""
            out.append("| {} | {} `{}` | {} | {} | {} | {} | {} |".format(
                c["name"], c["kind"], c["source_name"], how, size, inv, length, weir))
        out.append("")
        gs = [c["name"] for c in ex if c.get("guess")]
        if gs:
            # 3.149.0: the guesses need field data (HEC's culvert notes assume surveyed data)
            out += ["**Guessed, size not surveyed - needs field data (shape, size, inverts, "
                    "road profile) before the results near it are relied on: {} of {}: {}.**"
                    .format(len(gs), len(ex), ", ".join(gs)), ""]
        for c in ex:
            out += ["- {}: {}.".format(c["name"], n) for n in c["notes"]]
        out += ["- Inverts: 'run' is the structure's invert as the run used it, 'terrain' the "
                "ground at that end of its line (a culvert) or the lowest ground near that end "
                "(a gap).", "- The barrels sit side by side about the crossing of the two "
                "lines, {:g} x the span apart, on HEC-RAS's default barrel centrelines (across "
                "the connection line). The Runner's own lines are in the layout GeoPackage "
                "(layer 'Structures from the run').".format(1.1)]
        if any((c.get("culvert") or {}).get("gis") for c in ex):
            out += ["- Barrel GIS Data (3.149.0): each barrel has its own line across the "
                    "connection, its ends at the lowest ground within {:g} cell beyond the "
                    "barrel's half length on each side, so it drains the channel cell rather "
                    "than the road shoulder ({}=0 for HEC-RAS's default barrels).".format(
                        BARREL_REACH_CELLS, BARREL_GIS_ENV)]
        nb_ = [c["name"] for c in ex if (c.get("culvert") or {}).get("depth_blocked")]
        if nb_:
            out += ["- Depth Blocked (option {}): {} culvert(s) blocked from the invert up to "
                    "the depth given (sediment).".format(DEPTH_BLOCKED_ENV, len(nb_))]
        out += [""]
    ren = sinfo.get("renamed") or []
    if ren:
        out += ["Renamed for HEC-RAS (3.10.75; HEC-RAS refuses \"/\", \",\" and \"=\" in a "
                "connection name and takes at most {} characters; the original name, with its "
                "OpenStreetMap / NBI id, is in the Structure column above and here):".format(
                    CONN_NAME_MAX), ""]
        out += ["- `{}` = `{}`".format(x["name"], x["source_name"]) for x in ren] + [""]
    al = (sinfo.get("breaklines") or {}).get("aligned") or sinfo.get("aligned") or {}
    if al:
        low = sorted((v, k) for k, v in al.items() if v < 0.90)
        out += ["Connection lines on cell faces (3.10.75; the share of each line on the faces "
                "HEC-RAS makes from these points, faces shorter than a tenth of the spacing "
                "merged as HEC-RAS does): {} of {} at 90 % or more{}.".format(
                    len(al) - len(low), len(al), "; under 90 %: " + ", ".join(
                        "{} {:.0%}".format(k, v) for v, k in low) if low else ""), ""]
    fit = sinfo.get("fit") or []
    if fit:
        out += ["Fitted to the cells they connect (3.10.56; HEC-RAS refuses a weir or a culvert "
                "invert below the lowest ground of a connected cell; 3.149.0: an invert that was "
                "not surveyed also sits on its cell's bed, with no adverse barrel, {}=0 turns "
                "that off; the terrain is unchanged):".format(SEAT_INVERTS_ENV),
                ""]
        out += ["- " + _hstr_change_text(x, u) + "." for x in fit] + [""]
    if ex:
        out += ["Mapping limits (3.10.56): HEC-RAS's culvert group is FHWA inlet / outlet "
                "control with entrance and exit losses; ANUGA's Boyd operator uses one loss "
                "coefficient (the run's `losses`) and its own inverts (used here). A bridge is "
                "an open gap in the road weir down to its invert, as ANUGA and LISFLOOD-FP cut "
                "it into the DEM: no deck, low chord, piers or pressure flow. {}".format(
                    _overflow_text(sinfo, u)), ""]
    sk = sinfo.get("skipped") or []
    if sk:
        out += ["Not exported (add them in HEC-RAS if they matter):", ""]
        out += ["- {} ({}): {}.".format(x["name"], x["kind"], x["why"]) for x in sk] + [""]
    if ex:
        out += [
            "What to check in HEC-RAS:", "",
            "1. Geometric Data: open each connection above in the SA/2D Area Connection editor. "
            "Check the connection line (it should cross the road at the structure), the weir "
            "station-elevation (the road crest, with no cut at a culvert: see the notes), the "
            "weir width and coefficient, and the culvert data: shape, span, rise, length, "
            "Manning's n (top and bottom), entrance and exit loss, FHWA chart and scale (set "
            "for a concrete pipe or a box with flared wingwalls; change them for corrugated "
            "metal or another inlet), upstream and downstream inverts, number of barrels and "
            "their centreline stations. Make sure the culvert group is listed for the "
            "connection. Replace an open gap with a bridge or culverts if you have the data.",
            ("2. RAS Mapper: the 2D cells need faces along every connection line. "
             "3.10.56: the connection lines are breaklines built into the computation points "
             "(a pair of points half a spacing each side of each line, so the faces lie on "
             "it; {}). Do not regenerate the points; if you move a connection, enforce its "
             "breakline in RAS Mapper.".format("; ".join(
                 "{} {:.0%} on faces".format(k, v) for k, v in
                 ((sinfo.get("breaklines") or {}).get("on_faces") or {}).items()) or "see the notes")
             if (sinfo.get("breaklines") or {}).get("lines") else
             "2. RAS Mapper: the 2D cells need faces along every connection line. The "
             "computation points here were laid out without the structures: put breaklines "
             "on the connection lines (or regenerate the points) so the mesh follows them."),
            "3. Compute the property tables (Geometry > Compute Property Tables, or the plan's "
            "geometry preprocessor) and read the messages for each connection.",
            "4. After the run, compare the water upstream of each road with the run's maximum "
            "depth there.", ""]
    return out


def _hstr_change_text(x, units):
    from . import hecras_structures as hstr
    return hstr.change_text(x, units)


def perimeter_clip(perimeter):
    """v3.10.22: clip(corners) for hecras_breaklines.voronoi_precheck (moved to
    core/boannmesh.perimeter_clip in 3.150.0)."""
    from . import boannmesh
    return boannmesh.perimeter_clip(perimeter)


def _dist_to_dam(line, dam_poly, cell):
    """The least distance from a line to the dam line."""
    from . import hecras_breaklines as hbl
    q = hbl.resample(np.asarray(line, float), 0.1 * cell)
    return float(hbl.poly_dist(q[:, 0], q[:, 1], np.asarray(dam_poly, float)).min())


def _band_read_lines(paths, srs):
    """3.10.76: the line features of vector files (band_lines), in the model CRS."""
    gdal, ogr, osr = _ogr()
    out = []
    for path in paths or []:
        ds = ogr.Open(str(path))
        if ds is None:
            raise HecRasModelError("band_lines: cannot open {}".format(path))
        for li in range(ds.GetLayerCount()):
            lyr = ds.GetLayer(li)
            lsr = lyr.GetSpatialRef()
            ct = None
            if lsr is not None:
                for s_ in (lsr, srs):
                    try:
                        s_.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                    except AttributeError:                 # pragma: no cover - GDAL 2
                        pass
                ct = osr.CoordinateTransformation(lsr, srs)
            for ft in lyr:
                g = ft.GetGeometryRef()
                if g is None:
                    continue
                g = g.Clone()
                if ct is not None:
                    g.Transform(ct)
                parts = [g] if g.GetGeometryCount() == 0 else [
                    g.GetGeometryRef(i) for i in range(g.GetGeometryCount())]
                for p in parts:
                    xy = np.asarray(p.GetPoints() or [], float)
                    if len(xy) >= 2:
                        out.append(xy[:, :2])
        ds = None
    return out


def _line_bands(bcfg, o, report, settings, to_model, srs, units, perim, cell, pts, prot,
                dam_poly, breach_lines, band_wet, path_m, terrain_tif, log):
    """3.10.76: the line bands (hecras_bands) in the computation points: the lines of each
    class in bcfg['classes'] (structures: the connection lines the build makes later; roads:
    the run's road_lines; rail: report rail_lines_xy; breakline: band_lines files; channel:
    the flow path), clipped to the 2D area, away from the dam line and the breach cut, and
    (extent 'wet') to the run's wet area plus the pad. Returns (points, protected, info,
    BreakLine blocks for the .g, {structure name: line} banded)."""
    from . import hecras_bands as hband
    from . import hecras_breaklines as hbl
    from . import hecras_structures as hstr
    s = units.from_ft(bcfg["cell_ft"])
    rows, grading = int(bcfg["rows"]), float(bcfg["grading"])
    edge = hband.band_edge(s, rows, grading, cell)
    u = units.len_name
    pts = np.asarray(pts, float)
    pr = np.zeros(len(pts), bool) if prot is None else np.asarray(prot, bool)
    # away from the dam line and the breach cut: they keep their own rows (hecras_breaklines)
    avoid = [np.asarray(dam_poly, float)] + [np.asarray(b, float) for b in breach_lines or []]
    clear = max(hstr.DAM_CLEAR_CELLS * cell, edge + 0.5 * cell)
    tests = [hband.far_from(avoid, clear)]
    wet_test = None
    if bcfg["extent"] == "wet" and band_wet is not None:
        wet, x0, ytop, acell = band_wet
        wm = hband.dilate(wet, units.from_ft(bcfg["wet_pad_ft"]) / acell)
        wet_test = hband.mask_test(wm, x0, ytop, acell)
    lines, ranks, per, g_out, banded, skipped = [], [], {}, [], {}, []

    def tr(ls):
        out = []
        for ln in ls or []:
            a = np.asarray(ln, float).reshape(-1, 2)
            if len(a) >= 2:
                out.append(np.asarray(to_model(a.tolist()), float).reshape(-1, 2)[:, :2])
        return out
    for cls in hband.CLASSES:
        if cls not in bcfg["classes"]:
            continue
        raw, names = [], None
        if cls == "structure":
            names = []
            for c in _seed_structures(o, report, to_model, perim, cell, terrain_tif, srs,
                                      units, log):
                ln = np.asarray(c["line"], float)
                if _dist_to_dam(ln, dam_poly, cell) < hstr.DAM_CLEAR_CELLS * cell:
                    skipped.append("{} (near the dam line)".format(c.get("name")))
                    continue
                ext = hstr.extended_line(ln, hstr.BREAKLINE_END_EXT * s)
                pc = hband.clip([ext], perim, s, tests)
                if len(pc) == 1 and hbl.length(pc[0]) >= 0.99 * hbl.length(ext):
                    raw.append(ext)
                    names.append(c.get("name"))
                    banded[c.get("name")] = ln.tolist()
                else:
                    skipped.append("{} (at the edge of the 2D area or the breach)".format(
                        c.get("name")))
            pcs = raw
        else:
            if to_model is None and cls in ("road", "rail"):
                continue
            if cls == "road":
                raw = tr(settings.get("road_lines"))
            elif cls == "rail":
                raw = tr(report.get("rail_lines_xy"))
            elif cls == "breakline":
                raw = _band_read_lines(bcfg["lines"], srs)
            elif cls == "channel" and path_m is not None:
                raw = [np.asarray(path_m, float)]
            pcs = hband.clip(raw, perim, s, tests + ([wet_test] if wet_test else []))
            g_out += hband.g_lines(pcs, cls, s, cell, rows)
        per[cls] = {"lines": len(raw), "pieces": len(pcs),
                    "length": round(sum(hbl.length(p) for p in pcs), 1)}
        lines += pcs
        ranks += [hband.CLASSES.index(cls)] * len(pcs)
    info = {"on": True, "spacing": s, "rows": rows, "grading": grading,
            "classes": per, "extent": bcfg["extent"],
            "wet_pad": (units.from_ft(bcfg["wet_pad_ft"]) if bcfg["extent"] == "wet" else None),
            "skipped": skipped, "structures_banded": sorted(banded)}
    if not lines:
        info.update(points_removed=0, points_added=0, points=int(len(pts)),
                    note="Line bands: no {} lines in the 2D area{}.".format(
                        "/".join(bcfg["classes"]),
                        " (wet area)" if wet_test else ""))
        return pts, prot, info, [], {}
    hard = pr & ~hband.far_from(avoid, 2.0 * clear)(pts)
    pts2, prot2, st = hband.apply(pts, perim, lines, s, rows, grading, cell, pr, hard,
                                  ranks=ranks)
    info.update(st)
    L = sum(v["length"] for v in per.values())
    info["note"] = (
        "Line bands: {rows} row(s) of {s:g} {u} cells each side of the lines ({cls}; {L:,.0f} "
        "{u} in all{wet}), graded out at {g:g}:1 to the {c:g} {u} cells ({e:,.0f} {u} each "
        "side in all); {r:,} points removed, {a:,} added ({p:,} points now).{sk}".format(
            rows=rows, s=round(s, 2), u=u, cls=", ".join(
                "{} {:,.0f} {}".format(k, v["length"], u) for k, v in per.items()), L=L,
            wet=(", in the wet area + {:,.0f} {}".format(info["wet_pad"], u) if wet_test else ""),
            g=grading, c=round(cell, 2), e=edge, r=st["points_removed"], a=st["points_added"],
            p=st["points"], sk=(" Not banded: " + "; ".join(skipped) + "." if skipped else "")))
    return pts2, prot2, info, g_out, banded
