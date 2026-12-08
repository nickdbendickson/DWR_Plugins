"""Breach hydrograph, following North Dakota Dam Safety Standards Policy
REG_05.2026, Section 5.1.1:

* sunny day: starting water surface at the top of dam, or at the maximum
  reservoir level reached by the PMF if that is lower; no additional reservoir
  inflow and no coincident downstream flooding;
* breach parameters from an assumed piping (or overtopping) failure, OR the
  peak breach discharge from NRCS TR-60.

The flood-inflow (PMF) scenario, where the reservoir keeps receiving inflow and
the spillway keeps discharging, is in `flood.py` and uses the pieces here.

Everything is plain Python + numpy so it can be tested without QGIS.
Inputs are US customary units; the routing runs in SI.
"""
import math
import dataclasses
from dataclasses import dataclass, field, asdict
from typing import List, Optional

import numpy as np

from .units import FT, ACFT, ACRE, CFS, G

METHOD_PIPING = "piping"
METHOD_PIPING_ORIFICE = "piping_orifice"
METHOD_OVERTOPPING = "overtopping"
METHOD_F95_PIPING = "froehlich1995_piping"
METHOD_F95_OVERTOPPING = "froehlich1995_overtopping"
METHOD_MLM = "mlm1984"
METHOD_VTG = "vtg1990"
METHOD_TR60 = "tr60"
METHOD_TR60_CURVE = "tr60_curvilinear"
METHOD_USER = "user"
METHOD_XZ_PIPING = "xu_zhang2009_piping"
METHOD_XZ_OVERTOPPING = "xu_zhang2009_overtopping"

METHOD_LABELS = {
    METHOD_PIPING: "Piping failure, Froehlich (2008) parameters, routed",
    METHOD_PIPING_ORIFICE: "Piping failure with a pipe (orifice) phase, Froehlich (2008) size "
                           "and time",
    METHOD_OVERTOPPING: "Overtopping failure, Froehlich (2008) parameters, routed",
    METHOD_F95_PIPING: "Piping failure, Froehlich (1995) parameters, routed",
    METHOD_F95_OVERTOPPING: "Overtopping failure, Froehlich (1995) parameters, routed",
    METHOD_MLM: "MacDonald & Langridge-Monopolis (1984) earthfill parameters, routed",
    METHOD_VTG: "Von Thun & Gillette (1990) parameters, routed",
    METHOD_TR60: "NRCS TR-60 peak breach discharge, triangular hydrograph",
    METHOD_TR60_CURVE: "NRCS TR-60 peak breach discharge, curvilinear hydrograph",
    METHOD_USER: "My own hydrograph (CSV: time hr, discharge cfs)",
    # 3.21.0: appended after METHOD_USER so the Processing enum indices of the older methods
    # (saved models, settings) do not move
    METHOD_XZ_PIPING: "Piping failure, Xu & Zhang (2009) width and side slope, routed",
    METHOD_XZ_OVERTOPPING: "Overtopping failure, Xu & Zhang (2009) width and side slope, routed",
}
METHODS = tuple(METHOD_LABELS)
ROUTED_METHODS = (METHOD_PIPING, METHOD_PIPING_ORIFICE, METHOD_OVERTOPPING, METHOD_F95_PIPING,
                  METHOD_F95_OVERTOPPING, METHOD_MLM, METHOD_VTG, METHOD_XZ_PIPING,
                  METHOD_XZ_OVERTOPPING)
OVERTOPPING_METHODS = (METHOD_OVERTOPPING, METHOD_F95_OVERTOPPING, METHOD_XZ_OVERTOPPING)
TR60_METHODS = (METHOD_TR60, METHOD_TR60_CURVE)

# Broad-crested trapezoidal weir, as used by DAMBRK/BREACH (Fread):
# Q = 3.1 b h^1.5 + 2.45 z h^2.5 in US units; the SI equivalents are below.
WEIR_C_BOTTOM_SI = 3.1 * FT ** 0.5          # ~1.711
WEIR_C_SIDE_SI = 2.45 * FT ** 0.5           # ~1.353
# 3.147.0 (HEC TD-39, 2014, Table 2 and its breach-process text): the breach weir coefficient
# for an earthen dam is 2.6 (broad-crested, long crest) when the peak comes in the widening
# phase - medium to large storage that cuts the breach down to the stream bed - and 3.2
# (sharp-crested) when the peak comes while the breach is still cutting down (little water
# for the dam's height). BreachOverrides.weir_c "td39" picks one of the two from the routed
# hydrograph itself: routed with 2.6, a peak before TD39_PEAK_FRAC of the formation time
# means the breach was still cutting down, so it is routed again with 3.2. The side term
# keeps Fread's 2.45 / 3.1 ratio. None (the default) keeps Fread's 3.1 / 2.45.
WEIR_C_FREAD = 3.1
WEIR_C_SIDE_RATIO = 2.45 / 3.1
WEIR_C_BROAD, WEIR_C_SHARP = 2.6, 3.2
WEIR_C_TD39 = "td39"
TD39_PEAK_FRAC = 0.9
WEIR_C_MIN, WEIR_C_MAX = 2.0, 3.5
# 3.147.0 (TD-39 "Recommended Approach"): the breach outflow when the breach is fully formed.
# With the breach growing steadily to its full size the peak normally comes at that moment, so
# "still at the peak" (>= HIGH of it) is flagged only when the breach has also let out less
# than RELEASED_LOW of the flood volume by then (it reached full size before it could drain
# much: possibly too small or formed too fast); <= LOW of the peak = possibly too big or
# formed too slowly.
FORMATION_END_HIGH, FORMATION_END_LOW, FORMATION_RELEASED_LOW = 0.98, 0.10, 0.10

VW_CURVE_TOL = 0.05     # 3.16.2: curve vs maximum storage, note above 5 %
# 3.16.4: where Vw (breach equations) comes from: sunny day = maximum storage, PMF = the pool
VW_MAX_STORAGE, VW_POOL = "max_storage", "pool"
# 3.19.0: a sunny-day run whose starting pool the user STATED (normal pool, an elevation): the
# storage at that pool. The default sunny day (top of dam, ND 5.1.1) keeps VW_MAX_STORAGE.
VW_START = "start_pool"
VW_SOURCES = (VW_MAX_STORAGE, VW_POOL, VW_START)
VW_SOURCE_TEXT = {VW_MAX_STORAGE: "maximum storage (DWR), sunny day",
                  VW_POOL: "storage at the pool when the breach starts (PMF, ND standards)",
                  VW_START: "storage at the stated starting pool (sunny day, your choice)"}
# what the starting pool of a sunny-day run is (DamData.start_wse_rule)
START_TOP, START_NORMAL, START_STATED = "top", "normal", "stated"
START_POOLS = (START_TOP, START_NORMAL, START_STATED)
START_POOL_TEXT = {START_NORMAL: "normal pool, your choice",
                   START_STATED: "stated elevation, your choice"}
# Froehlich (2008) coefficients by failure mode.
FROEHLICH_2008 = {
    "piping": {"ko": 1.0, "z": 0.7},
    "overtopping": {"ko": 1.3, "z": 1.0},
}
FROEHLICH_1995 = {
    "piping": {"ko": 1.0, "z": 0.9},
    "overtopping": {"ko": 1.4, "z": 1.4},
}

# 3.21.0: Xu, Y. & Zhang, L.M. (2009) Breaching parameters for earth and rockfill dams.
# J. Geotech. Geoenviron. Eng. 135(12), 1957-1970; coefficients as tabulated in the HEC-RAS
# Hydraulic Reference Manual, "Estimating Breach Parameters". Each regression is
#   Y = a (hd/hr)^p (Vw^(1/3)/hw)^r exp(b3 + b4 + b5),  hr = 15 m,
# b3 by dam type, b4 by failure mode, b5 by erodibility. Y is Bave/hb (average width), Bt/hb
# (top width), Tf/(1 h) (failure time) and Qp/sqrt(g Vw^(5/3)) (peak outflow).
XZ_HR_M = 15.0
XZ_DAM_TYPES = ("homogeneous", "core_wall", "concrete_faced")
XZ_DAM_TYPE_TEXT = {"homogeneous": "homogeneous / zoned fill", "core_wall": "core wall",
                    "concrete_faced": "concrete faced"}
XZ_ERODIBILITY = ("high", "medium", "low")
XZ_MODES = ("overtopping", "piping")
XZ_COEF = {
    "avg_width": (0.787, 0.133, 0.652, (-0.226, -0.041, 0.026), (0.149, -0.389),
                  (0.291, -0.14, -0.391)),
    "top_width": (1.062, 0.092, 0.508, (-0.089, 0.061, 0.088), (0.299, -0.239),
                  (0.411, -0.062, -0.289)),
    "time": (0.304, 0.707, 1.228, (-0.189, -0.327, -0.674), (-0.579, -0.611),
             (-1.205, -0.564, 0.579)),
    "peak": (0.175, 0.199, -1.274, (-0.649, -0.503, -0.591), (-0.705, -1.039),
             (-0.007, -0.375, -1.362)),
}


class BreachInputError(ValueError):
    pass


@dataclass
class DamData:
    """What the breach analysis needs, in US customary units."""
    dam_id: str
    dam_height_ft: float
    storage_top_acft: float                      # storage at the top of dam
    top_of_dam_ft: float                         # elevation (same datum as the DEM)
    surface_area_top_ac: Optional[float] = None  # at the top of dam
    pmf_max_wse_ft: Optional[float] = None       # max reservoir level in the PMF
    breach_bottom_ft: Optional[float] = None     # default: top of dam - dam height
    crest_width_ft: Optional[float] = None       # for TR-60 / MLM embankment area
    us_slope_h: Optional[float] = None           # upstream face, H in H:1V
    ds_slope_h: Optional[float] = None           # downstream face, H in H:1V
    valley_width_ft: Optional[float] = None      # TR-60 narrow-valley check
    name: str = ""
    crest_length_ft: Optional[float] = None      # embankment crest length (overtopping)
    # 3.19.0: a sunny-day starting pool the user stated instead of the ND 5.1.1 rule (top of
    # dam), as its depth BELOW the top of dam (ft). Relative on purpose: a vertical-datum
    # conversion or a DEM-estimated crest moves the top of dam and the pool together. None =
    # the rule. start_wse_rule is START_NORMAL or START_STATED (the report text).
    start_below_top_ft: Optional[float] = None
    start_wse_rule: str = ""

    def validate(self):
        problems = []
        if not self.dam_height_ft or self.dam_height_ft <= 0:
            problems.append("dam height must be greater than 0")
        if not self.storage_top_acft or self.storage_top_acft <= 0:
            problems.append("storage at the top of dam must be greater than 0")
        if self.top_of_dam_ft is None:
            problems.append("top of dam elevation is required")
        if self.surface_area_top_ac is not None and self.surface_area_top_ac <= 0:
            problems.append("surface area must be greater than 0 when given")
        if self.start_below_top_ft is not None and self.start_below_top_ft < -0.005:
            problems.append("the starting pool is {:.2f} ft above the top of dam; a pool above "
                            "the crest needs the flood scenario (an inflow)".format(
                                -self.start_below_top_ft))
        if problems:
            raise BreachInputError("{}: {}".format(self.dam_id, "; ".join(problems)))


@dataclass
class BreachOverrides:
    """Optional user values that replace the computed breach parameters."""
    avg_width_ft: Optional[float] = None
    formation_hr: Optional[float] = None
    side_slope_h: Optional[float] = None
    tr60_rise_hr: Optional[float] = None
    # pipe (orifice) phase of METHOD_PIPING_ORIFICE
    pipe_time_fraction: float = 0.5        # share of the formation time spent as a pipe
    pipe_initial_dia_ft: float = 0.5
    pipe_collapse_frac: float = 0.15       # pipe diameter at roof collapse / breach height
    pipe_cd: float = 0.6
    vtg_erodible: bool = True              # Von Thun & Gillette formation time
    # 3.147.0 (TD-39): Von Thun & Gillette side slopes are 1H:1V, or 0.5H:1V for cohesive soils
    vtg_cohesive: bool = False
    # 3.147.0: breach weir coefficient (US units): None = Fread's 3.1 (bottom) / 2.45 (sides),
    # "td39" = 2.6 or 3.2 by breach phase at the peak (TD-39), or a number (sides scaled)
    weir_c: object = None
    xz_dam_type: str = "homogeneous"       # Xu & Zhang (2009): homogeneous, core_wall, concrete_faced
    xz_erodibility: str = "medium"         # Xu & Zhang (2009): high, medium, low
    depth_fraction: Optional[float] = None  # partial breach: breach depth / dam height (0.1-1)


@dataclass
class Hydrograph:
    t_s: np.ndarray            # seconds from the start of the record
    q_cms: np.ndarray          # outflow, m3/s
    method: str
    params: dict = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    t_ref_s: float = 0.0       # breach initiation within the record (arrival times count from here)

    @property
    def peak_cms(self):
        return float(self.q_cms.max()) if len(self.q_cms) else 0.0

    @property
    def peak_cfs(self):
        return self.peak_cms / CFS

    @property
    def time_to_peak_hr(self):
        return (float(self.t_s[int(np.argmax(self.q_cms))]) - self.t_ref_s) / 3600.0

    @property
    def duration_s(self):
        return float(self.t_s[-1])

    @property
    def volume_m3(self):
        return float(np.trapezoid(self.q_cms, self.t_s)) if hasattr(np, "trapezoid") \
            else float(np.trapz(self.q_cms, self.t_s))

    def to_csv(self, path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("time_hr,discharge_cfs\n")
            for t, q in zip(self.t_s, self.q_cms):
                f.write("{:.5f},{:.3f}\n".format(t / 3600.0, q / CFS))

    def resampled(self, dt_s):
        """Breakpoints for the flood models: every original breakpoint plus a
        regular grid every dt_s. The models interpolate linearly between
        breakpoints, so a short or sharply peaked hydrograph is reproduced
        exactly instead of being clipped by the grid. Ends with a zero."""
        t_end = float(self.t_s[-1])
        grid = np.arange(0.0, t_end, dt_s)
        orig = np.unique(np.asarray(self.t_s, dtype=float))
        # regular points too close to a breakpoint would print as the same time in the model
        # files (LISFLOOD-FP stops on "Time Series invalid time values"); the breakpoints
        # themselves are kept exactly (they hold the peak). Nearest breakpoint by a sorted
        # search, so long routed hydrographs (thousands of breakpoints) are checked too.
        if len(orig) > 1:
            k = np.clip(np.searchsorted(orig, grid), 1, len(orig) - 1)
            near = np.minimum(np.abs(grid - orig[k - 1]), np.abs(grid - orig[k]))
        else:
            near = np.abs(grid - orig[0])
        t = np.unique(np.concatenate([orig, grid[near > 0.002], [t_end]]))
        # breakpoints closer than that to each other (a routed record) print as one time too
        t = t[np.concatenate([[True], np.diff(t) > 0.002])]
        if t[-1] != t_end:
            t[-1] = t_end
        q = np.interp(t, self.t_s, self.q_cms, right=0.0)
        if q[-1] != 0.0:
            t = np.append(t, t[-1] + dt_s)
            q = np.append(q, 0.0)
        return t, q

    def volume_until(self, t_s):
        """Volume (m3) released up to t_s seconds."""
        t = np.unique(np.concatenate([self.t_s[self.t_s < t_s], [min(t_s, self.t_s[-1])]]))
        q = np.interp(t, self.t_s, self.q_cms)
        return float(np.trapezoid(q, t)) if hasattr(np, "trapezoid") else float(np.trapz(q, t))

    def thinned(self, max_points=2500, tol=0.004, max_volume_error=0.002):
        """Fewer breakpoints (Douglas-Peucker on the normalised curve) with the
        peak kept and the volume within `max_volume_error`; long routed
        hydrographs have thousands of steps."""
        if len(self.t_s) <= max_points:
            return self
        from .terrain import douglas_peucker
        ts, qs = self.t_s[-1] or 1.0, max(self.peak_cms, 1e-12)
        pts = np.column_stack([self.t_s / ts, self.q_cms / qs])
        v0 = self.volume_m3
        i = int(np.argmax(self.q_cms))
        tol_k = tol
        while True:
            keep = douglas_peucker(pts, tol_k)
            t = keep[:, 0] * ts
            q = keep[:, 1] * qs
            if not np.any(np.isclose(t, self.t_s[i])):      # the peak is always kept
                j = int(np.searchsorted(t, self.t_s[i]))
                t = np.insert(t, j, self.t_s[i])
                q = np.insert(q, j, self.q_cms[i])
            q = np.clip(q, 0.0, None)
            vol = float(np.trapezoid(q, t)) if hasattr(np, "trapezoid") else float(np.trapz(q, t))
            if v0 <= 0 or abs(vol - v0) <= max_volume_error * v0 or tol_k < 1e-7:
                break
            tol_k *= 0.5
        return Hydrograph(t, q, self.method, self.params, self.notes, self.t_ref_s)

    def summary(self):
        d = dict(self.params)
        d.update({"method": self.method, "peak_cfs": round(self.peak_cfs, 1),
                  "time_to_peak_hr": round(self.time_to_peak_hr, 3),
                  "duration_hr": round(self.duration_s / 3600.0, 3),
                  "volume_acft": round(self.volume_m3 / ACFT, 2)})
        if self.t_ref_s:
            d["breach_initiation_hr"] = round(self.t_ref_s / 3600.0, 3)
        return d


def read_csv_series(path, what="hydrograph", y_scale=1.0, x_scale=1.0):
    """Two numeric columns; header lines and blank lines are skipped."""
    xs, ys = [], []
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = [p.strip() for p in line.replace(";", ",").split(",")]
            if len(parts) < 2:
                parts = line.split()
            if len(parts) < 2:
                continue
            try:
                xv, yv = float(parts[0]), float(parts[1])
            except ValueError:
                continue
            xs.append(xv * x_scale)
            ys.append(yv * y_scale)
    if len(xs) < 2:
        raise BreachInputError("the {} file needs at least two numeric rows: {}".format(what, path))
    return np.asarray(xs), np.asarray(ys)


def read_user_hydrograph(path):
    """CSV with time (hours) and discharge (cfs) in the first two columns.
    A header line is allowed."""
    t, q = read_csv_series(path, "hydrograph", CFS, 3600.0)
    if np.any(np.diff(t) <= 0):
        raise BreachInputError("hydrograph times must increase")
    t = t - t[0]
    q = np.clip(q, 0.0, None)
    if q[-1] > 0:
        t = np.append(t, t[-1] + max(60.0, t[-1] - t[-2]))
        q = np.append(q, 0.0)
    return Hydrograph(t, q, METHOD_USER, {"source": path})


# ----------------------------------------------------------------------------
# Reservoir
# ----------------------------------------------------------------------------
class Reservoir:
    """Storage as a power law of depth above the reservoir bottom:
    V(y) = Vt (y / Ht)^m, with m chosen so the surface area at the top of dam
    matches (dV/dy = SA at y = Ht  =>  m = SA * Ht / Vt). Above the top of dam
    the same curve is extended.

    LiDAR does not see below the water surface, so the reservoir is described
    by its storage and surface area rather than by the DEM."""

    def __init__(self, bottom_m, top_m, v_top_m3, sa_top_m2=None):
        self.bottom = float(bottom_m)
        self.top = float(top_m)
        self.ht = self.top - self.bottom
        if self.ht <= 0:
            raise BreachInputError("the breach bottom must be below the top of dam")
        self.vt = float(v_top_m3)
        self.notes = []
        if sa_top_m2:
            m = sa_top_m2 * self.ht / self.vt
            if m < 1.0 or m > 6.0:
                self.notes.append(
                    "Storage-area exponent {:.2f} from storage, surface area and height is "
                    "outside 1-6; limited to that range. Check the storage and area values."
                    .format(m))
            self.m = min(6.0, max(1.0, m))
        else:
            self.m = 2.0
            self.notes.append("No surface area given: storage assumed to vary with depth "
                              "squared (m = 2).")

    def volume(self, wse):
        y = np.clip(np.asarray(wse, dtype=float) - self.bottom, 0.0, None)
        return self.vt * (y / self.ht) ** self.m

    def wse(self, volume):
        v = np.clip(np.asarray(volume, dtype=float), 0.0, None)
        return self.bottom + self.ht * (v / self.vt) ** (1.0 / self.m)


def _positive(name, value, allow_zero=False):
    """`value` as a float, or ValueError in plain words when it is not a positive finite number
    (zero allowed with allow_zero). v0.11.1 / 3.4.1: the equations below would otherwise return
    NaN or complex numbers, or divide by zero, for a missing / negative / zero input."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError("{} must be a number (got {!r})".format(name, value)) from None
    if not math.isfinite(v) or v < 0 or (v == 0 and not allow_zero):
        raise ValueError("{} must be a {} finite number (got {!r})".format(
            name, "non-negative" if allow_zero else "positive", value))
    return v


# ----------------------------------------------------------------------------
# Breach parameters and peak-discharge equations
# ----------------------------------------------------------------------------
def froehlich_2008(vw_m3, hb_m, mode="piping"):
    """Average breach width (m), formation time (s) and side slope (H:1V).
    Froehlich, D.C. (2008) J. Hydraulic Engineering 134(12)."""
    vw_m3, hb_m = _positive("reservoir volume Vw", vw_m3), _positive("breach height hb", hb_m)
    c = FROEHLICH_2008[mode]
    b_avg = 0.27 * c["ko"] * vw_m3 ** 0.32 * hb_m ** 0.04
    tf = 63.2 * math.sqrt(vw_m3 / (G * hb_m ** 2))
    return b_avg, tf, c["z"]


def froehlich_1995(vw_m3, hb_m, mode="piping"):
    """Froehlich (1995) average breach width (m), formation time (s), side slope.
    Bave = 0.1803 Ko Vw^0.32 hb^0.19; tf = 0.00254 Vw^0.53 hb^-0.90 (hours);
    Ko 1.4 overtopping / 1.0 piping; side slopes 1.4 / 0.9 H:1V."""
    vw_m3, hb_m = _positive("reservoir volume Vw", vw_m3), _positive("breach height hb", hb_m)
    c = FROEHLICH_1995[mode]
    b_avg = 0.1803 * c["ko"] * vw_m3 ** 0.32 * hb_m ** 0.19
    tf = 0.00254 * vw_m3 ** 0.53 * hb_m ** -0.90 * 3600.0
    return b_avg, tf, c["z"]


def froehlich_1995_peak(vw_m3, hw_m):
    """Froehlich (1995) regression for peak breach outflow, m3/s (a check)."""
    vw_m3, hw_m = _positive("reservoir volume Vw", vw_m3), _positive("water height hw", hw_m)
    return 0.607 * vw_m3 ** 0.295 * hw_m ** 1.24


MLM_SIDE_SLOPE = 0.5      # 3.147.0: MacDonald & Langridge-Monopolis' trapezoid (HEC TD-39)


def mlm_1984(vw_m3, hw_m, embankment_area_m2, hb_m=None, crest_m=None, z3=None):
    """MacDonald & Langridge-Monopolis (1984), earthfill: eroded volume
    Ver = 0.0261 (Vw hw)^0.769 (m3), formation time tf = 0.0179·Ver^0.364 (hr).
    3.147.0 (HEC TD-39, 2014): the breach is a trapezoid with 0.5H:1V sides; its bottom width
    is the one that erodes Ver out of the embankment (State of Washington 1992):
    Wb = (Ver - hb^2 (C Zb + hb Zb Z3 / 3)) / (hb (C + hb Z3 / 2)), C the crest width, Z3 the
    upstream plus downstream face slopes; average width Wb + Zb hb. Without hb / C / Z3 the
    average width is Ver over the embankment cross-section (the earlier rule)."""
    vw_m3, hw_m = _positive("reservoir volume Vw", vw_m3), _positive("water height hw", hw_m)
    embankment_area_m2 = _positive("embankment cross-section area", embankment_area_m2)
    ver = 0.0261 * (vw_m3 * hw_m) ** 0.769
    tf = 0.0179 * ver ** 0.364 * 3600.0
    zb = MLM_SIDE_SLOPE
    if hb_m and crest_m is not None and z3 is not None:
        wb = (ver - hb_m ** 2 * (crest_m * zb + hb_m * zb * z3 / 3.0)) / (
            hb_m * (crest_m + hb_m * z3 / 2.0))
        return max(wb, 0.0) + zb * hb_m, tf, zb
    return ver / embankment_area_m2, tf, zb


def vtg_1990(vw_m3, hw_m, erodible=True, cohesive=False):
    """Von Thun & Gillette (1990): Bave = 2.5 hw + Cb (m), Cb from the reservoir
    size; tf = 0.015 hw (easily erodible) or 0.02 hw + 0.25 (erosion resistant)
    in hours; side slopes 1H:1V, or 0.5H:1V for cohesive soils (3.147.0, HEC TD-39; before,
    0.5 always).
    Von Thun, J.L. & Gillette, D.R. (1990) Guidance on breach parameters.
    Internal memorandum, U.S. Bureau of Reclamation, Denver, CO."""
    vw_m3, hw_m = _positive("reservoir volume Vw", vw_m3), _positive("water height hw", hw_m)
    acft = vw_m3 / ACFT
    if acft < 1000.0:
        cb = 6.1
    elif acft < 5000.0:
        cb = 18.3
    elif acft < 10000.0:
        cb = 42.7
    else:
        cb = 54.9
    b = 2.5 * hw_m + cb
    tf_h = 0.015 * hw_m if erodible else 0.02 * hw_m + 0.25
    return b, tf_h * 3600.0, (0.5 if cohesive else 1.0)


def _xz(what, vw_m3, hw_m, hd_m, dam_type, mode, erodibility):
    """One Xu & Zhang (2009) regression, the dimensionless value Y (see XZ_COEF)."""
    vw_m3, hw_m = _positive("reservoir volume Vw", vw_m3), _positive("water height hw", hw_m)
    hd_m = _positive("dam height hd", hd_m)
    if dam_type not in XZ_DAM_TYPES:
        raise BreachInputError("Xu & Zhang dam type must be one of {} (got {!r})".format(
            ", ".join(XZ_DAM_TYPES), dam_type))
    if mode not in XZ_MODES:
        raise BreachInputError("Xu & Zhang failure mode must be one of {} (got {!r})".format(
            ", ".join(XZ_MODES), mode))
    if erodibility not in XZ_ERODIBILITY:
        raise BreachInputError("Xu & Zhang erodibility must be one of {} (got {!r})".format(
            ", ".join(XZ_ERODIBILITY), erodibility))
    a, p, r, b3, b4, b5 = XZ_COEF[what]
    e = (b3[XZ_DAM_TYPES.index(dam_type)] + b4[XZ_MODES.index(mode)]
         + b5[XZ_ERODIBILITY.index(erodibility)])
    return a * (hd_m / XZ_HR_M) ** p * (vw_m3 ** (1.0 / 3.0) / hw_m) ** r * math.exp(e)


def xu_zhang_2009(vw_m3, hb_m, hw_m, hd_m, mode="piping", dam_type="homogeneous",
                  erodibility="medium"):
    """Xu & Zhang (2009): average breach width (m), side slope (H:1V) from the top-width
    regression, z = (Bt - Bave) / hb for a trapezoid, and their failure time (s).
    The failure time is reported, not routed: HEC (Hydraulic Reference Manual) notes it
    includes initiation and post-erosion time and should not be used as the breach
    formation time."""
    hb_m = _positive("breach height hb", hb_m)
    b_avg = hb_m * _xz("avg_width", vw_m3, hw_m, hd_m, dam_type, mode, erodibility)
    b_top = hb_m * _xz("top_width", vw_m3, hw_m, hd_m, dam_type, mode, erodibility)
    z = round((b_top - b_avg) / hb_m, 2)
    tf = 3600.0 * _xz("time", vw_m3, hw_m, hd_m, dam_type, mode, erodibility)
    return b_avg, z, tf


def xu_zhang_2009_peak(vw_m3, hw_m, hd_m, mode="piping", dam_type="homogeneous",
                       erodibility="medium"):
    """Xu & Zhang (2009) regression for peak breach outflow, m3/s (a check)."""
    y = _xz("peak", vw_m3, hw_m, hd_m, dam_type, mode, erodibility)
    return y * math.sqrt(G * vw_m3 ** (5.0 / 3.0))


def mlm_1984_peak(vw_m3, hw_m):
    """MacDonald & Langridge-Monopolis (1984) best-fit peak breach outflow, m3/s (a check):
    Q = 1.154 (Vw hw)^0.412 (HEC-RAS Hydraulic Reference Manual; their envelope is 3.85)."""
    vw_m3, hw_m = _positive("reservoir volume Vw", vw_m3), _positive("water height hw", hw_m)
    return 1.154 * (vw_m3 * hw_m) ** 0.412


def usbr_1982_peak(hw_m):
    """USBR (1982) peak breach outflow, m3/s (a check): Q = 19.1 hw^1.85. This is an ENVELOPE
    (upper-bound) relation over the case data, not a best fit, so it is reported as a conservative
    ceiling, not mixed into the best-fit range (USBR, Guidelines for Defining Inundation Areas,
    1982; as tabulated in HR Wallingford HRPP770 and the HEC-RAS Hydraulic Reference Manual)."""
    hw_m = _positive("water height hw", hw_m)
    return 19.1 * hw_m ** 1.85


def froehlich_2016_peak(vw_m3, hw_m, hb_m, wave_m, mode="piping"):
    """Froehlich (2016b) peak breach outflow, m3/s (a check): Qp = 0.0175 km kh
    (g hw Vw hb^2 / Wave)^0.5, km = 1.85 overtopping / 1 piping, kh = 1 for hb <= 6.1 m else
    (hb/6.1)^(1/8). Needs the average breach width Wave (m).
    Froehlich, D.C. (2016b) Predicting peak discharge from gradually breached
    embankment dams. J. Hydrologic Engineering 21(11), 04016041."""
    vw_m3, hw_m = _positive("reservoir volume Vw", vw_m3), _positive("water height hw", hw_m)
    hb_m, wave_m = _positive("breach height hb", hb_m), _positive("average breach width Wave", wave_m)
    km = 1.85 if mode == "overtopping" else 1.0
    kh = 1.0 if hb_m <= 6.1 else (hb_m / 6.1) ** (1.0 / 8.0)
    return 0.0175 * km * kh * math.sqrt(G * hw_m * vw_m3 * hb_m ** 2 / wave_m)


def zhong_2020_peak(vw_m3, hw_m, hb_m, hd_m, core_wall=False):
    """Zhong et al. (2020) peak breach outflow, m3/s (a check): Qp = sqrt(g) hw^-0.5 Vw
    (Vw^(1/3)/hw)^a (hw/hb)^b hd^c exp(d), with (a, b, c, d) = (-1.58, -0.76, 0.1, -4.55) for a
    homogeneous or zoned-fill dam and (-1.51, -1.09, -0.12, -3.61) for a core-wall dam."""
    vw_m3, hw_m = _positive("reservoir volume Vw", vw_m3), _positive("water height hw", hw_m)
    hb_m, hd_m = _positive("breach height hb", hb_m), _positive("dam height hd", hd_m)
    a, b, c, d = (-1.51, -1.09, -0.12, -3.61) if core_wall else (-1.58, -0.76, 0.1, -4.55)
    return (math.sqrt(G) * hw_m ** -0.5 * vw_m3
            * (vw_m3 ** (1.0 / 3.0) / hw_m) ** a * (hw_m / hb_m) ** b
            * hd_m ** c * math.exp(d))


def azmi_2026_peak(vw_m3, hw_m, hb_m, hd_m, wave_m, mode="piping", dam_type="homogeneous",
                   erodibility="medium"):
    """Azmi (2026) updated data-fusion peak breach outflow, m3/s (a check):
    Qp = 0.3048 F16 + 0.4804 XZ9 + 0.1674 Z20 (Natural Hazards 122:499, Table 5: the median of
    100,000 cross-validation fits of a linear blend of Froehlich 2016b, Xu & Zhang 2009 and
    Zhong 2020). F16 takes the run's average breach width as Wave."""
    f16 = froehlich_2016_peak(vw_m3, hw_m, hb_m, wave_m, mode)
    xz9 = xu_zhang_2009_peak(vw_m3, hw_m, hd_m, mode, dam_type, erodibility)
    z20 = zhong_2020_peak(vw_m3, hw_m, hb_m, hd_m, core_wall=(dam_type == "core_wall"))
    return 0.3048 * f16 + 0.4804 * xz9 + 0.1674 * z20


def embankment_area_ft2(height_ft, crest_ft, us_h, ds_h):
    """Cross-section area of the embankment at the breach (ft2), trapezoid."""
    return height_ft * (crest_ft + 0.5 * (us_h + ds_h) * height_ft)


def tr60_peak_cfs(vs_acft, hw_ft, a_ft2=None, valley_width_ft=None):
    """NRCS TR-60 peak breach discharge (cfs) and the governing equation.

    Qmax = 1100 Br^1.35 with Br = Vs Hw / A (acres); not less than 3.2 Hw^2.5
    and need not exceed 65 Hw^1.85. For Hw >= 103 ft, 65 Hw^1.85 applies.
    In a narrow valley (L < 65 Hw^0.35 / 0.416) the upper limit is
    0.416 L Hw^1.5."""
    vs_acft, hw_ft = _positive("storage Vs", vs_acft, allow_zero=True), _positive("water height Hw", hw_ft)
    q_min = 3.2 * hw_ft ** 2.5
    q_max = 65.0 * hw_ft ** 1.85
    upper = "65 Hw^1.85"
    if valley_width_ft:
        t_width = 65.0 * hw_ft ** 0.35 / 0.416
        if valley_width_ft < t_width:
            q_max = 0.416 * valley_width_ft * hw_ft ** 1.5
            upper = "0.416 L Hw^1.5 (narrow valley)"
    if hw_ft >= 103.0:
        return q_max, upper, None
    if not a_ft2:
        return None, "needs the embankment cross-section area", None
    br = vs_acft * hw_ft / a_ft2
    q = 1100.0 * br ** 1.35
    rule = "1100 Br^1.35"
    if q < q_min:
        q, rule = q_min, "3.2 Hw^2.5 (lower limit)"
    if q > q_max:
        q, rule = q_max, upper + " (upper limit)"
    return q, rule, br


# ----------------------------------------------------------------------------
# Context shared by the hydrograph methods
# ----------------------------------------------------------------------------
def starting_wse_ft(dam):
    """ND 5.1.1: top of dam, or the PMF maximum reservoir level if lower. A starting pool the
    user stated (DamData.start_below_top_ft: normal pool or an elevation, held as its depth
    below the top of dam) replaces the rule."""
    if getattr(dam, "start_below_top_ft", None) is not None:
        return (dam.top_of_dam_ft - max(0.0, dam.start_below_top_ft),
                START_POOL_TEXT.get(dam.start_wse_rule, START_POOL_TEXT[START_STATED]))
    if dam.pmf_max_wse_ft is not None and dam.pmf_max_wse_ft < dam.top_of_dam_ft:
        return dam.pmf_max_wse_ft, "PMF maximum reservoir level (lower than top of dam)"
    return dam.top_of_dam_ft, "top of dam"


class _Ctx:
    """Shared set-up for the hydrograph methods (SI units)."""


def _common(dam, wse0_m=None, wse0_rule=None, vw_source=None):
    """The reservoir bottom is the top of dam minus the dam height. The breach
    bottom defaults to it but may be higher; storage below the breach bottom
    (dead storage) stays behind the dam. wse0_m is the pool level at breach
    initiation (default: the sunny-day rule)."""
    dam.validate()
    c = _Ctx()
    c.top_m = dam.top_of_dam_ft * FT
    res_bottom_m = c.top_m - dam.dam_height_ft * FT
    bottom_ft = (dam.breach_bottom_ft if dam.breach_bottom_ft is not None
                 else dam.top_of_dam_ft - dam.dam_height_ft)
    c.bottom_m = max(bottom_ft * FT, res_bottom_m)
    c.res = Reservoir(res_bottom_m, c.top_m, dam.storage_top_acft * ACFT,
                      dam.surface_area_top_ac * ACRE if dam.surface_area_top_ac else None)
    if wse0_m is None:
        wse0_ft, wse0_rule = starting_wse_ft(dam)
        c.wse0_m = wse0_ft * FT
        # 3.19.0: a STATED sunny-day pool states the storage too (Vw = storage at that pool);
        # the default top-of-dam start keeps the DWR maximum storage below
        if vw_source is None and getattr(dam, "start_below_top_ft", None) is not None:
            vw_source = VW_START
    else:
        c.wse0_m = float(wse0_m)
        wse0_ft = c.wse0_m / FT
    if c.wse0_m <= c.bottom_m:
        raise BreachInputError("{}: the starting water surface is not above the breach bottom"
                               .format(dam.dam_id))
    c.vs = float(c.res.volume(c.wse0_m))                   # storage at failure
    # 3.16.4 (PierreD, 2026-11-06 8:41 PM CST): Vw in the breach equations depends on the
    # scenario. Sunny day (the default): the dam's maximum storage as given (DWR MAX_STORAGE,
    # storage_top_acft), unless the user states another. PMF / flood inflow (core/flood.py
    # passes VW_POOL): as the ND Dam Safety Standards state it, the storage at the pool when
    # the breach starts (the elevation-volume curve, c.vs). The curve's storage at the
    # starting pool always sets the routed reservoir.
    vw_source = vw_source or VW_MAX_STORAGE
    if vw_source not in VW_SOURCES:
        raise BreachInputError("vw_source must be one of {} (got {!r})".format(
            ", ".join(VW_SOURCES), vw_source))
    c.vw_source = vw_source
    c.vw = c.vs if vw_source in (VW_POOL, VW_START) else float(dam.storage_top_acft) * ACFT
    c.v_dead = float(c.res.volume(c.bottom_m))             # below the breach bottom
    c.v_release = c.vs - c.v_dead
    c.notes = list(c.res.notes)
    if vw_source == VW_MAX_STORAGE and c.vw > 0 and abs(c.vs - c.vw) > VW_CURVE_TOL * c.vw:
        # the curve is anchored at the maximum storage at the top of dam, so this only says
        # the pool starts away from the crest; it is not a check of the curve
        c.notes.append("Sunny day: the breach equations use Vw = the maximum storage "
                       "{:,.0f} acre-ft (DWR); the routed reservoir starts at {:.1f} ft, "
                       "which holds {:,.0f} acre-ft on the elevation-volume curve "
                       "({:+.0f} %).".format(c.vw / ACFT, c.wse0_m / FT, c.vs / ACFT,
                                             100.0 * (c.vs / c.vw - 1.0)))
    if vw_source == VW_START:
        c.notes.append("Sunny day from a starting pool you chose: {:.1f} ft ({}), {:.1f} ft below "
                       "the top of dam, holding {:,.0f} acre-ft on the elevation-volume curve. The "
                       "breach equations use that storage as Vw. ND 5.1.1 has the sunny-day "
                       "breach start at the top of dam; this run is NOT that case, so do not "
                       "use it alone for a hazard classification under the ND standards.".format(
                           c.wse0_m / FT, wse0_rule, (c.top_m - c.wse0_m) / FT, c.vs / ACFT))
    if bottom_ft * FT < res_bottom_m - 1e-6:
        c.notes.append("The breach bottom is below the reservoir bottom (top of dam minus dam "
                       "height); it was raised to the reservoir bottom.")
    c.params = {
        "starting_wse_ft": round(wse0_ft, 2), "starting_wse_rule": wse0_rule,
        "breach_bottom_ft": round(c.bottom_m / FT, 2),
        "hw_ft": round((c.wse0_m - c.bottom_m) / FT, 2),
        "hb_ft": round((c.top_m - c.bottom_m) / FT, 2),
        "storage_at_failure_acft": round(c.vs / ACFT, 2),
        "vw_acft": round(c.vw / ACFT, 2),
        "vw_source": VW_SOURCE_TEXT[vw_source],
        "dead_storage_acft": round(c.v_dead / ACFT, 2),
        "releasable_acft": round(c.v_release / ACFT, 2),
        "storage_exponent_m": round(c.res.m, 3),
    }
    return c


def _embankment_area(dam, height_ft=None):
    # M15: height_ft lets a caller measure the cross-section over the breach height (crest to
    # breach bottom) instead of the full dam height. Defaults to the full dam height, so the
    # TR-60 callers (held at the full section) are unchanged.
    if dam.crest_width_ft and dam.us_slope_h and dam.ds_slope_h:
        return embankment_area_ft2(dam.dam_height_ft if height_ft is None else height_ft,
                                   dam.crest_width_ft, dam.us_slope_h, dam.ds_slope_h)
    return None


def breach_parameters(method, c, dam, ov):
    """Average width (m), formation time (s), side slope, source text, mode
    ('piping' or 'overtopping'), notes."""
    hb = c.top_m - c.bottom_m
    hw = c.wse0_m - c.bottom_m
    notes = []
    mode = "piping"
    if method in (METHOD_PIPING, METHOD_PIPING_ORIFICE):
        b, tf, z = froehlich_2008(c.vw, hb, "piping")
        src = "Froehlich (2008), piping"
    elif method == METHOD_OVERTOPPING:
        mode = "overtopping"
        b, tf, z = froehlich_2008(c.vw, hb, "overtopping")
        src = "Froehlich (2008), overtopping"
    elif method == METHOD_F95_PIPING:
        b, tf, z = froehlich_1995(c.vw, hb, "piping")
        src = "Froehlich (1995), piping"
    elif method == METHOD_F95_OVERTOPPING:
        mode = "overtopping"
        b, tf, z = froehlich_1995(c.vw, hb, "overtopping")
        src = "Froehlich (1995), overtopping"
    elif method == METHOD_MLM:
        # M15 (MLM, signed off 2026-11-09): measure the embankment cross-section A over the
        # BREACH height (crest to breach bottom), not the full dam height. MLM's average width is
        # eroded volume / A, so a partial (raised-bottom) breach that kept the full-section A
        # published a width biased LOW. A full breach snaps to the dam height, so those runs stay
        # bit-identical. (TR-60's A is held at the full section pending ND DWR sign-off.)
        h_bf = dam.dam_height_ft if hb >= dam.dam_height_ft * FT - 0.03 else hb / FT
        a_ft2 = _embankment_area(dam, h_bf)
        if a_ft2 is None:
            a_ft2 = embankment_area_ft2(h_bf, 12.0, 3.0, 3.0)
            notes.append("MacDonald & Langridge-Monopolis needs the embankment cross-section "
                         "(crest width and slopes); none given, so a 12 ft crest with 3H:1V "
                         "slopes was assumed. Enter the real geometry.")
        crest_ft, us_h, ds_h = dam.crest_width_ft, dam.us_slope_h, dam.ds_slope_h
        if not (crest_ft and us_h and ds_h):
            crest_ft, us_h, ds_h = 12.0, 3.0, 3.0
        b, tf, z = mlm_1984(c.vw, hw, a_ft2 * FT * FT, hb_m=h_bf * FT, crest_m=crest_ft * FT,
                            z3=us_h + ds_h)
        src = "MacDonald & Langridge-Monopolis (1984), earthfill"
        # M2 (v3.22.0): the units the MLM regressions are locked to, appended verbatim; the
        # failure time is tf = 0.0179 Ver^0.364. Text only - no coefficient or value changes.
        notes.append("MacDonald & Langridge-Monopolis: 0.5H:1V sides, the bottom width that "
                     "erodes Ver out of the embankment (crest width and face slopes; HEC TD-39). "
                     "Failure time tf = 0.0179·Ver^0.364. "
                     "SI only: Vout in m3, hw in m, Ver in m3.")
        if hb < dam.dam_height_ft * FT - 0.03:
            notes.append("Partial breach ({:.1f} ft deep vs the {:.0f} ft dam): the MLM "
                         "embankment cross-section is measured over the breach height, not the "
                         "full dam section.".format(hb / FT, dam.dam_height_ft))
        # M15 width sanity: the breach-height cross-section can make the MLM eroded-volume
        # regression return an average width wider than the embankment itself for a shallow
        # PARTIAL breach - a sign it is outside its basis. Flag it only for a partial breach (so a
        # full breach stays bit-identical, note included); the value is still published (do not
        # silently clamp a regulated number).
        if (dam.crest_length_ft and not ov.avg_width_ft and hb < dam.dam_height_ft * FT - 0.03
                and b / FT > dam.crest_length_ft):
            notes.append("MLM average breach width {:.0f} ft exceeds the {:.0f} ft embankment "
                         "crest length - the eroded-volume regression is likely outside its "
                         "basis for this partial breach; verify.".format(
                             b / FT, dam.crest_length_ft))
    elif method in (METHOD_XZ_PIPING, METHOD_XZ_OVERTOPPING):
        mode = "overtopping" if method == METHOD_XZ_OVERTOPPING else "piping"
        b, z, tf_xz = xu_zhang_2009(c.vw, hb, hw, dam.dam_height_ft * FT, mode,
                                    ov.xz_dam_type, ov.xz_erodibility)
        _, tf, _ = froehlich_2008(c.vw, hb, mode)
        src = "Xu & Zhang (2009), {}, {} dam, {} erodibility; formation time Froehlich " \
              "(2008)".format(mode, XZ_DAM_TYPE_TEXT[ov.xz_dam_type], ov.xz_erodibility)
        c.params["xu_zhang_2009_failure_time_hr"] = round(tf_xz / 3600.0, 3)
        notes.append("Xu & Zhang (2009) give the breach width and side slope. Their failure "
                     "time ({:.2f} h) includes the breach initiation and the erosion after the "
                     "peak, so, as HEC advises, the routed formation time is Froehlich (2008) "
                     "{} ({:.2f} h). Override it if the dam's review gives another."
                     .format(tf_xz / 3600.0, mode, tf / 3600.0))
        if z < 0:
            notes.append("Xu & Zhang top width came out narrower than their average width; "
                         "side slope set to 0 (vertical).")
            z = 0.0
        if ov.xz_erodibility == "medium" and ov.xz_dam_type == "homogeneous":
            notes.append("Xu & Zhang dam type and erodibility are the defaults (homogeneous / "
                         "zoned fill, medium erodibility); set them from the embankment "
                         "materials if known.")
    elif method == METHOD_VTG:
        coh = bool(getattr(ov, "vtg_cohesive", False))
        b, tf, z = vtg_1990(c.vw, hw, ov.vtg_erodible, coh)
        src = "Von Thun & Gillette (1990), {}".format("easily erodible" if ov.vtg_erodible
                                                       else "erosion resistant")
        notes.append("Von Thun & Gillette side slope {}H:1V ({}; HEC TD-39); override it if "
                     "needed.".format(z, "cohesive soils" if coh else
                                      "0.5H:1V for cohesive soils"))
    else:
        raise BreachInputError("not a routed breach method: {}".format(method))
    if ov.avg_width_ft:
        b = ov.avg_width_ft * FT
        src += "; width from user"
    if ov.formation_hr:
        tf = ov.formation_hr * 3600.0
        src += "; formation time from user"
    if ov.side_slope_h is not None:
        z = ov.side_slope_h
        src += "; side slope from user"
    return b, tf, z, src, mode, notes


def _weir(b, z, h, cb=WEIR_C_BOTTOM_SI, cs=WEIR_C_SIDE_SI):
    if h <= 0:
        return 0.0
    return cb * b * h ** 1.5 + cs * z * h ** 2.5


def weir_c_value(weir_c):
    """The bottom weir coefficient (US units) of a BreachOverrides.weir_c: None = Fread's 3.1,
    a number as given ("td39" is resolved by the router, its first try is 2.6)."""
    if weir_c is None or weir_c == "":
        return WEIR_C_FREAD
    if isinstance(weir_c, str) and weir_c.strip().lower() == WEIR_C_TD39:
        return WEIR_C_BROAD
    try:
        c = float(weir_c)
    except (TypeError, ValueError):
        raise BreachInputError("breach weir coefficient must be a number or 'td39', not {!r}"
                               .format(weir_c))
    if not WEIR_C_MIN <= c <= WEIR_C_MAX:
        raise BreachInputError("breach weir coefficient {:g} is outside {:g}-{:g} (US units)"
                               .format(c, WEIR_C_MIN, WEIR_C_MAX))
    return c


def is_td39(weir_c):
    return isinstance(weir_c, str) and weir_c.strip().lower() == WEIR_C_TD39


class BreachOpening:
    """The opening in the embankment as a function of time since initiation.

    Weir opening: a trapezoid whose crest lowers from the water surface (or
    the top of dam, if the pool is above it) to the breach bottom, and whose
    bottom width grows to `b_bottom`, both linearly over the formation time.

    With `pipe` set (piping with an orifice phase): a circular pipe at the
    breach bottom grows from d0 to dc over pipe_frac * tf and flows as an
    orifice; then the roof collapses and the opening becomes a weir channel at
    the breach bottom whose width grows from dc to b_bottom and whose side
    slopes grow from 0 to z by tf."""

    def __init__(self, top_m, bottom_m, wse_start_m, b_bottom, z, tf, pipe=None, weir_c_us=None):
        self.top, self.bottom = float(top_m), float(bottom_m)
        self.zc0 = min(float(wse_start_m), self.top)
        self.b_bottom, self.z, self.tf = float(b_bottom), float(z), float(tf)
        self.pipe = pipe            # None or (d0_m, dc_m, tc_s, cd)
        self.set_weir_c(weir_c_us)

    def set_weir_c(self, weir_c_us=None):
        """3.147.0: the bottom weir coefficient in US units (None = Fread's 3.1 / 2.45)."""
        if weir_c_us is None:
            self.weir_c_us, self.cb, self.cs = WEIR_C_FREAD, WEIR_C_BOTTOM_SI, WEIR_C_SIDE_SI
        else:
            self.weir_c_us = float(weir_c_us)
            self.cb = self.weir_c_us * FT ** 0.5
            self.cs = self.cb * WEIR_C_SIDE_RATIO

    def _w(self, b, z, h):
        return _weir(b, z, h, self.cb, self.cs)

    def q(self, t, wse):
        if self.pipe is None:
            frac = min(1.0, t / self.tf)
            zb = self.zc0 - frac * (self.zc0 - self.bottom)
            return self._w(self.b_bottom * frac, self.z, wse - zb)
        d0, dc, tc, cd = self.pipe
        if t < tc:
            d = d0 + (dc - d0) * t / tc
            h = wse - self.bottom
            if h <= 0:
                return 0.0
            if wse >= self.bottom + d:
                return cd * (math.pi * d * d / 4.0) * math.sqrt(2.0 * G * (h - d / 2.0))
            return self._w(d, 0.0, h)
        s = 1.0 if self.tf <= tc else min(1.0, (t - tc) / (self.tf - tc))
        b = dc + max(0.0, self.b_bottom - dc) * s
        return self._w(b, self.z * s, wse - self.bottom)

    def top_width(self, t, wse):
        """Approximate width of the water surface across the opening (m)."""
        if self.pipe is None:
            frac = min(1.0, t / self.tf)
            zb = self.zc0 - frac * (self.zc0 - self.bottom)
            h = max(0.0, wse - zb)
            return self.b_bottom * frac + 2.0 * self.z * h
        d0, dc, tc, cd = self.pipe
        if t < tc:
            return 0.0
        s = 1.0 if self.tf <= tc else min(1.0, (t - tc) / (self.tf - tc))
        return dc + max(0.0, self.b_bottom - dc) * s + 2.0 * self.z * s * max(0.0, wse - self.bottom)


def make_opening(method, c, dam, ov, wse_start_m):
    """Opening geometry and the parameter dict entries for a routed method."""
    b_avg, tf, z, src, mode, notes = breach_parameters(method, c, dam, ov)
    hb = c.top_m - c.bottom_m
    b_bottom = b_avg - z * hb
    if b_bottom < 0:
        notes.append("The average breach width is narrower than a triangle of this height and "
                     "side slope; bottom width set to 0.")
        b_bottom = 0.0
    tf = max(tf, 60.0)
    if mode == "overtopping" and wse_start_m < c.top_m - 0.03:
        notes.append("Overtopping breach parameters with the pool {:.1f} ft BELOW the crest when "
                     "the breach starts: water cannot overtop the dam from there, so this is "
                     "the overtopping breach size and time applied to a pool that could not "
                     "cause it (a sensitivity case). "
                     "Use the flood scenario (an inflow that raises the pool over the crest) for "
                     "an overtopping failure, or a piping method for a pool below the crest."
                     .format((c.top_m - wse_start_m) / FT))
    # Absaraka audit: the mirror case - the pool already OVER the crest when the breach starts
    # (a flood start) sized with a piping method's parameters. Overtopping forms give larger
    # openings (11-29% higher peaks on a synthetic dam), so say so; nothing is switched.
    if mode == "piping" and wse_start_m > c.top_m + 0.03:
        notes.append("Piping breach parameters with the pool {:.1f} ft ABOVE the crest when the "
                     "breach starts: the dam is overtopping, and an overtopping method (or the "
                     "overtopping form of this one) usually gives a wider opening and a higher "
                     "peak. Kept as chosen; consider the overtopping form for this scenario."
                     .format((wse_start_m - c.top_m) / FT))
    pipe = None
    p = {}
    if method == METHOD_PIPING_ORIFICE:
        d0 = max(0.02, ov.pipe_initial_dia_ft * FT)
        dc = min(max(ov.pipe_collapse_frac * hb, 2.0 * d0), 0.6 * hb)
        tc = min(max(ov.pipe_time_fraction, 0.05), 0.95) * tf
        pipe = (d0, dc, tc, ov.pipe_cd)
        p.update({"pipe_initial_dia_ft": round(d0 / FT, 2), "pipe_collapse_dia_ft": round(dc / FT, 2),
                  "pipe_phase_hr": round(tc / 3600.0, 3), "pipe_cd": ov.pipe_cd})
        notes.append("Pipe phase: the pipe sits at the breach bottom, grows linearly to the "
                     "collapse diameter, then the roof falls in and the opening widens as a "
                     "weir channel. The pipe size, the collapse diameter and the share of the "
                     "formation time are assumptions; adjust them to the geotechnical review.")
    wc = getattr(ov, "weir_c", None)
    opening = BreachOpening(c.top_m, c.bottom_m, wse_start_m, b_bottom, z, tf, pipe,
                            None if wc in (None, "") else weir_c_value(wc))
    p.update({"breach_parameters": src, "failure_mode": mode,
              "avg_breach_width_ft": round(b_avg / FT, 1),
              "bottom_width_ft": round(b_bottom / FT, 1), "side_slope_h": z,
              "formation_time_hr": round(tf / 3600.0, 3)})
    return opening, p, notes


# ----------------------------------------------------------------------------
# Sunny-day hydrographs
# ----------------------------------------------------------------------------
def apply_partial(dam, ov):
    """A dam whose breach bottom is raised for a partial breach (`ov.depth_fraction` of the
    dam height, measured down from the top of dam). The storage below the breach bottom stays
    behind the dam. Without the option, or when the bottom the user gave is already higher,
    the dam is returned unchanged."""
    f = getattr(ov, "depth_fraction", None) if ov is not None else None
    if not f or f >= 0.999:
        return dam
    if f < 0.05:
        raise BreachInputError("{}: the partial breach depth must be at least 5% of the dam "
                               "height".format(dam.dam_id))
    if dam.top_of_dam_ft is None or not dam.dam_height_ft:
        return dam
    bottom = dam.top_of_dam_ft - f * dam.dam_height_ft
    if dam.breach_bottom_ft is not None and dam.breach_bottom_ft >= bottom:
        return dam
    return dataclasses.replace(dam, breach_bottom_ft=bottom)


def routed_hydrograph(dam, method=METHOD_PIPING, overrides=None, dt_s=None, max_hours=240.0):
    """Level-pool routing through the opening (no inflow, no tailwater: sunny
    day, no downstream flooding)."""
    ov = overrides or BreachOverrides()
    dam = apply_partial(dam, ov)
    c = _common(dam)
    res, wse0_m, vs, params = c.res, c.wse0_m, c.vs, c.params
    opening, p, bnotes = make_opening(method, c, dam, ov, wse0_m)
    tf = opening.tf
    notes = list(c.notes) + bnotes
    dt0 = dt_s
    ts, qs, t, v, dt_s = _route_sunny(opening, res, vs, c, max_hours, dt0)
    wc = getattr(ov, "weir_c", None)
    if is_td39(wc):
        # TD-39: routed with the broad-crested 2.6; a peak before the breach is (nearly) fully
        # formed means the peak came while it was still cutting down -> sharp-crested 3.2
        t_pk = ts[int(np.argmax(qs))]
        phase = "widening phase (peak at {:.2f} h of the {:.2f} h formation)".format(
            t_pk / 3600.0, tf / 3600.0)
        if t_pk < TD39_PEAK_FRAC * tf:
            opening.set_weir_c(WEIR_C_SHARP)
            ts, qs, t, v, dt_s = _route_sunny(opening, res, vs, c, max_hours, dt0)
            phase = "cutting-down phase (with 2.6 the peak came at {:.2f} h of the {:.2f} h " \
                    "formation)".format(t_pk / 3600.0, tf / 3600.0)
        notes.append("Breach weir coefficient {:g} (HEC TD-39 Table 2 and breach process: "
                     "2.6 broad-crested when the peak comes in the widening phase, 3.2 "
                     "sharp-crested while the breach is still cutting down); peak in the {}."
                     .format(opening.weir_c_us, phase))
    p["breach_weir_c"] = round(opening.weir_c_us, 2)
    p["breach_weir_c_basis"] = ("TD-39 by breach phase" if is_td39(wc) else
                                "Fread broad-crested 3.1 / 2.45" if wc in (None, "") else "user")
    _formation_end_check(ts, qs, tf, p, notes)
    left = v - c.v_dead
    if left > 0.01 * c.v_release:
        notes.append("The breach outflow was stopped after {:.0f} h with {:.0f} ac-ft ({:.1f}%) "
                     "of the releasable storage still in the reservoir (low head over a large "
                     "reservoir). The flood volume is that much smaller than the storage; "
                     "raise the breach width or check the dam height and storage."
                     .format(t / 3600.0, left / ACFT, 100.0 * left / c.v_release))
    params.update(p)
    params.update({
        "released_acft": round((c.vs - v) / ACFT, 2),
        "froehlich_1995_peak_cfs": round(froehlich_1995_peak(c.vw, wse0_m - c.bottom_m) / CFS, 0),
    })
    hy = Hydrograph(np.asarray(ts), np.asarray(qs), method, params, notes)
    _add_tr60_check(dam, hy)
    _add_peak_range(dam, hy, ov)
    return hy


def _formation_end_check(ts, qs, tf, p, notes):
    """3.147.0, HEC TD-39 "Recommended Approach": the breach outflow when the breach reaches
    its full size. Records formation_end_q_frac (outflow then / peak) and
    formation_end_released_frac (share of the breach volume out by then); a note when the
    breach may be too small or fast, or too big or slow (FORMATION_END_*). Nothing changes."""
    ts, qs = np.asarray(ts, float), np.asarray(qs, float)
    if not len(qs) or qs.max() <= 0 or not tf or ts[-1] < tf:
        return
    q_end = float(np.interp(tf, ts, qs))
    frac = q_end / float(qs.max())
    vol = np.concatenate([[0.0], np.cumsum(0.5 * (qs[1:] + qs[:-1]) * np.diff(ts))])
    rel = float(np.interp(tf, ts, vol)) / vol[-1] if vol[-1] > 0 else 0.0
    p["formation_end_q_frac"] = round(frac, 3)
    p["formation_end_released_frac"] = round(rel, 3)
    if frac >= FORMATION_END_HIGH and rel < FORMATION_RELEASED_LOW:
        notes.append("Breach check (HEC TD-39): the breach reached full size with the outflow "
                     "still at its peak and only {:.0%} of the flood out, so it may be too small "
                     "or form too fast for this reservoir; review the width and formation time "
                     "unless the site limits the breach.".format(rel))
    elif frac <= FORMATION_END_LOW:
        notes.append("Breach check (HEC TD-39): the outflow has fallen to {:.0%} of its peak "
                     "before the breach is fully formed, so the breach may be too large or form "
                     "too slowly; review the width and formation time.".format(frac))


def _route_sunny(opening, res, vs, c, max_hours, dt_s):
    """Level-pool routing of the releasable storage through `opening` (no inflow)."""
    tf = opening.tf
    if dt_s is None:
        dt_s = min(10.0, tf / 300.0)

    def q_at(t, v):
        return opening.q(t, float(res.wse(v)))

    t, v = 0.0, vs
    ts, qs = [0.0], [q_at(0.0, vs)]
    t_max = max_hours * 3600.0
    qpeak = 0.0
    while t < t_max:
        q1 = q_at(t, v)
        v_half = max(0.0, v - 0.5 * dt_s * q1)
        q2 = q_at(t + 0.5 * dt_s, v_half)
        dv = min(v, dt_s * q2)
        v -= dv
        t += dt_s
        q = q_at(t, v)
        ts.append(t)
        qs.append(q)
        qpeak = max(qpeak, q)
        if t > tf and (v - c.v_dead < 0.002 * c.v_release
                       or (qpeak > 0 and q < 0.002 * qpeak)):
            break
        # coarser steps on the recession
        if t > 2 * tf:
            dt_s = min(60.0, dt_s * 1.02)
    if qs[-1] > 0:
        ts.append(ts[-1] + dt_s)
        qs.append(0.0)
    return ts, qs, t, v, dt_s


def piping_hydrograph(dam, overrides=None, dt_s=None, max_hours=240.0):
    """Piping-mode Froehlich (2008) breach, routed (the default method)."""
    return routed_hydrograph(dam, METHOD_PIPING, overrides, dt_s, max_hours)


def curvilinear_shape(qp, tr, volume, n=200):
    """Curvilinear breach hydrograph: a smooth (sin^2) rise to the peak at tr
    and an exponential recession whose time constant makes the volume equal
    `volume`. Returns None when the volume is too small for that shape."""
    qp, tr = _positive("peak discharge", qp), _positive("time to peak", tr)
    volume = _positive("hydrograph volume", volume, allow_zero=True)
    # rise: qp * tr / 2; recession cut at 7 time constants: qp * k * (1 - e^-7)
    k = (volume / qp - 0.5 * tr) / (1.0 - math.exp(-7.0))
    if k <= 0.05 * tr:
        return None
    t_rise = np.linspace(0.0, tr, n)
    q_rise = qp * np.sin(0.5 * math.pi * t_rise / tr) ** 2
    t_rec = tr + np.linspace(0.0, 7.0 * k, 2 * n)[1:]
    q_rec = qp * np.exp(-(t_rec - tr) / k)
    t = np.concatenate([t_rise, t_rec, [t_rec[-1] + 0.005 * k]])
    q = np.concatenate([q_rise, q_rec, [0.0]])
    return t, q


def tr60_hydrograph(dam, overrides=None, shape="triangular", wse0_m=None, wse0_rule=None,
                    vw_source=None):
    """TR-60 peak with a hydrograph whose volume equals the releasable storage
    (the storage above the breach bottom). Triangular, or curvilinear (sin^2
    rise, exponential recession). The rise time is the Froehlich (2008) piping
    formation time unless given."""
    ov = overrides or BreachOverrides()
    dam = apply_partial(dam, ov)
    c = _common(dam, wse0_m, wse0_rule, vw_source)
    top_m, bottom_m, wse0_m, vs, params = c.top_m, c.bottom_m, c.wse0_m, c.vs, c.params
    a = _embankment_area(dam)
    q_cfs, rule, br = tr60_peak_cfs(c.vw / ACFT, (wse0_m - bottom_m) / FT, a, dam.valley_width_ft)
    if q_cfs is None:
        raise BreachInputError("{}: TR-60 needs the crest width and the upstream and "
                               "downstream slopes to compute the embankment area"
                               .format(dam.dam_id))
    qp = q_cfs * CFS
    if ov.tr60_rise_hr:
        tr = ov.tr60_rise_hr * 3600.0
    else:
        _, tr, _ = froehlich_2008(c.vw, top_m - bottom_m, "piping")
    tb = 2.0 * c.v_release / qp
    notes = list(c.notes)
    # M15 (disclosure, corrected 2026-11-10 to NRCS TR-210-60): TR-60 DEFINES A (the Br = Vs*Hw/A
    # denominator) as "the cross-sectional area of embankment at the assumed location of breach,
    # usually the template section" - the dam's full design cross-section at the breach, a fixed
    # geometric property, NOT re-measured over the breach depth. So the full-height A is the
    # method-correct value, not a low bias (unlike MLM, whose A is the genuinely eroded breach
    # cross-section); the reduced head Hw already lowers the partial-breach peak. TR-60's regression
    # is calibrated for a breach to the foundation, so a raised-bottom breach is an application
    # OUTSIDE its basis - an extrapolation, not an error to correct. A stays the full section.
    if (top_m - bottom_m) < dam.dam_height_ft * FT - 0.03:
        notes.append("Partial breach ({:.1f} ft deep vs the {:.0f} ft dam): TR-60 defines the "
                     "breach factor Br = Vs*Hw/A with A the dam's template (full-height) cross-"
                     "section at the breach - held at the full section by the method, not "
                     "re-measured over the breach depth - while the reduced head Hw lowers the "
                     "peak. TR-60 is calibrated for a breach to the foundation, so this partial "
                     "breach is outside its basis; treat the TR-60 peak as an extrapolation and "
                     "confirm the basis with ND DWR.".format((top_m - bottom_m) / FT,
                                                             dam.dam_height_ft))
    if tr >= tb:
        tr = 0.25 * tb
        notes.append("Rise time longer than the triangle base allowed by the volume; set to "
                     "a quarter of the base.")
    curve = curvilinear_shape(qp, tr, c.v_release) if shape == "curvilinear" else None
    if shape == "curvilinear" and curve is None:
        notes.append("The releasable volume is too small for a curvilinear shape with this "
                     "peak; a triangle was used.")
    if curve is not None:
        t, q = curve
        params.update({"shape": "curvilinear (sin^2 rise, exponential recession), volume = "
                                "releasable storage",
                       "base_time_hr": round(float(t[-1]) / 3600.0, 3)})
    else:
        t = np.array([0.0, tr, tb])
        q = np.array([0.0, qp, 0.0])
        params.update({"shape": "triangular, volume = releasable storage",
                       "base_time_hr": round(tb / 3600.0, 3)})
    params.update({"tr60_peak_cfs": round(q_cfs, 0), "tr60_rule": rule,
                   "breach_factor_br_ac": None if br is None else round(br, 2),
                   "embankment_area_ft2": None if a is None else round(a, 0),
                   "rise_time_hr": round(tr / 3600.0, 3),
                   "shape_note": "TR-60 gives the peak only; TR-66 postulates triangular and "
                                 "curvilinear shapes without publishing ordinates. The rise "
                                 "time is the Froehlich (2008) formation time. Use your own CSV "
                                 "if ND DWR expects another shape."})
    hy = Hydrograph(t, q, METHOD_TR60_CURVE if curve is not None else METHOD_TR60, params, notes)
    _add_peak_range(dam, hy, ov)
    return hy


def _add_tr60_check(dam, hy):
    """Report the TR-60 peak next to the routed peak, when it can be computed."""
    try:
        vs = hy.params.get("vw_acft", hy.params["storage_at_failure_acft"])
        hw = hy.params["hw_ft"]
        q, rule, _ = tr60_peak_cfs(vs, hw, _embankment_area(dam), dam.valley_width_ft)
        if q is not None:
            hy.params["tr60_peak_cfs_check"] = round(q, 0)
            hy.params["tr60_rule_check"] = rule
    except Exception:  # a check only
        pass


def _add_peak_range(dam, hy, ov=None):
    """3.21.0: the peak breach outflow from each regression the run can evaluate, and their
    range, next to the hydrograph's own peak. Peak-flow regressions carry a large scatter
    (roughly a factor of 2 to 3 either way), so the range is reported, not a single value.
    Checks only: nothing here changes the hydrograph."""
    try:
        p = hy.params
        vw = float(p.get("vw_acft", p.get("storage_at_failure_acft"))) * ACFT
        hw = float(p["hw_ft"]) * FT
        hd = float(dam.dam_height_ft) * FT
        if vw <= 0 or hw <= 0 or hd <= 0:
            return
        ov = ov or BreachOverrides()
        mode = p.get("failure_mode") or (
            "overtopping" if hy.method in OVERTOPPING_METHODS else "piping")
        mode = mode if mode in XZ_MODES else "piping"
        peaks = {"Froehlich (1995)": froehlich_1995_peak(vw, hw) / CFS,
                 "MacDonald & Langridge-Monopolis (1984)": mlm_1984_peak(vw, hw) / CFS,
                 "Xu & Zhang (2009), {}".format(mode): xu_zhang_2009_peak(
                     vw, hw, hd, mode, ov.xz_dam_type, ov.xz_erodibility) / CFS}
        tr60 = p.get("tr60_peak_cfs_check", p.get("tr60_peak_cfs"))
        if tr60:
            peaks["NRCS TR-60"] = float(tr60)
        wave_ft, hb_ft = p.get("avg_breach_width_ft"), p.get("hb_ft")
        if wave_ft and hb_ft:                                  # Azmi 2026 F16 term needs the width
            peaks["Azmi (2026) data fusion"] = azmi_2026_peak(
                vw, hw, float(hb_ft) * FT, hd, float(wave_ft) * FT, mode,
                ov.xz_dam_type, ov.xz_erodibility) / CFS
            p["azmi_2026_peak_cfs"] = round(peaks["Azmi (2026) data fusion"], 0)
        lo, hi = min(peaks.values()), max(peaks.values())
        p["xu_zhang_2009_peak_cfs"] = round(peaks["Xu & Zhang (2009), {}".format(mode)], 0)
        p["mlm_1984_peak_cfs"] = round(peaks["MacDonald & Langridge-Monopolis (1984)"], 0)
        p["regression_peaks_cfs"] = {k: round(v, 0) for k, v in peaks.items()}
        envelope = usbr_1982_peak(hw) / CFS
        p["usbr_1982_envelope_peak_cfs"] = round(envelope, 0)
        p["regression_peak_range_cfs"] = "{:,.0f} to {:,.0f} ({}); USBR (1982) envelope " \
            "(a conservative upper-bound ceiling, not a best fit and not inside the range): " \
            "{:,.0f} cfs".format(lo, hi, "; ".join(peaks), envelope)
        basis = "{} dam, {} erodibility".format(
            XZ_DAM_TYPE_TEXT[ov.xz_dam_type], ov.xz_erodibility)
        if ov.xz_dam_type == "homogeneous" and ov.xz_erodibility == "medium":
            basis += " (the defaults)"
        hy.notes.append("The peak-flow regression range uses the Xu & Zhang (2009) {} basis for "
                        "its Xu & Zhang and Azmi (2026) terms; set the dam type and erodibility "
                        "from the embankment materials if known.".format(basis))
        q = hy.peak_cfs
        if q > 0:
            hy.notes.append("The routed breach peak {:,.0f} cfs is {:.2f}x the low end and "
                            "{:.2f}x the high end of the peak-flow regression range "
                            "({:,.0f} to {:,.0f} cfs) and {:.2f}x the USBR (1982) envelope "
                            "({:,.0f} cfs).".format(q, q / lo, q / hi, lo, hi, q / envelope,
                                                    envelope))
            if q > 1.5 * hi or q < lo / 1.5:
                hy.notes.append("That routed peak is more than 1.5x {} the regression range. "
                                "The regressions scatter widely, so this is not an error by "
                                "itself; review the breach width and formation time against the "
                                "embankment.".format("above" if q > hi else "below"))
    except Exception:  # a check only
        pass


def make_hydrograph(dam, method=METHOD_PIPING, overrides=None, user_csv=None):
    """Sunny-day breach hydrograph for any method."""
    if method in ROUTED_METHODS:
        return routed_hydrograph(dam, method, overrides)
    if method == METHOD_TR60:
        return tr60_hydrograph(dam, overrides)
    if method == METHOD_TR60_CURVE:
        return tr60_hydrograph(dam, overrides, shape="curvilinear")
    if method == METHOD_USER:
        if not user_csv:
            raise BreachInputError("a hydrograph CSV is required for the user method")
        hy = read_user_hydrograph(user_csv)
        if dam is not None:
            try:
                c = _common(dam)
                hy.params.update(c.params)
                if hy.volume_m3 > 1.05 * c.v_release:
                    hy.notes.append("The hydrograph volume ({:.0f} ac-ft) is more than the "
                                    "releasable storage ({:.0f} ac-ft)."
                                    .format(hy.volume_m3 / ACFT, c.v_release / ACFT))
            except BreachInputError:
                pass
        return hy
    raise BreachInputError("unknown breach method: {}".format(method))


def dam_from_dict(d):
    keys = DamData.__dataclass_fields__.keys()
    return DamData(**{k: d[k] for k in keys if k in d})


def dam_to_dict(dam):
    """The dam as a dict. The stated starting pool is left out when it is not used, so the
    record (and the checkpoint key made from it) of a default run is what it was before 3.19.0."""
    d = asdict(dam)
    if d.get("start_below_top_ft") is None:
        d.pop("start_below_top_ft", None)
        d.pop("start_wse_rule", None)
    return d


def set_start_pool(dam, kind, wse_ft=None, top_ft=None):
    """Set the sunny-day starting pool of `dam` from the user's choice. kind: START_TOP (the
    ND 5.1.1 rule, nothing is set), START_NORMAL or START_STATED with the pool elevation
    wse_ft. top_ft is the top of dam ON THE SAME DATUM as wse_ft (default: dam.top_of_dam_ft);
    the pool is held as its depth below it."""
    if kind in (None, "", START_TOP):
        dam.start_below_top_ft, dam.start_wse_rule = None, ""
        return dam
    if kind not in START_POOLS:
        raise BreachInputError("starting pool must be one of {} (got {!r})".format(
            ", ".join(START_POOLS), kind))
    what = "normal pool" if kind == START_NORMAL else "starting pool"
    if wse_ft is None:
        raise BreachInputError("{}: give the {} elevation (ft) to start the breach there".format(
            dam.dam_id, what))
    top = dam.top_of_dam_ft if top_ft is None else top_ft
    if top is None:
        raise BreachInputError(
            "{}: give the top of dam elevation too. The {} is taken as its depth below the top "
            "of dam, so both must be stated on the same datum.".format(dam.dam_id, what))
    below = float(top) - float(wse_ft)
    if below < -0.005:
        raise BreachInputError(
            "{}: the {} ({:.2f} ft) is above the top of dam ({:.2f} ft); a pool above the crest "
            "needs the flood scenario (an inflow)".format(dam.dam_id, what, wse_ft, top))
    dam.start_below_top_ft, dam.start_wse_rule = max(0.0, below), kind
    return dam
