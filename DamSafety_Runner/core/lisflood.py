"""LISFLOOD-FP (Bates et al.; University of Bristol) tier: write the inputs,
run the executable, read the envelopes back.

Uses the inertial ("acceleration") floodplain solver on a raster, with the
breach hydrograph as a point source just downstream of the dam and free
(uniform-flow) outflow on all four domain edges.

Arrival time needs the `inittm_depth` keyword added by scripts/patch_lisflood.py,
the patch the release workflow applies. Without it LISFLOOD-FP
ignores the keyword and records arrival at its internal wet/dry depth (about
1 mm); `check_lisflood()` tells the two apart."""
import json
import math
import os
import subprocess
import sys
import time

import numpy as np

from .grid import Grid
from .units import ACFT, ACRE, CFS, FT, ARRIVAL_DEPTH_FT

# Windows: no console window for a child program (QGIS is a GUI program, so each console
# program it starts opens its own window, and closing that window kills the run)
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}   # CREATE_NO_WINDOW


ARRIVAL_TOL_M = 0.001    # LISFLOOD-FP writes depth to 3 decimals
# audit P3 (3.16.10): the dtype of the result grids read_results returns (depth, velocity,
# arrival, WSE). The files hold 3 decimals from a single-precision solver; float32 keeps every
# digit of them and halves the four full-domain arrays. Elevation grids stay float64.
RESULT_DTYPE = np.float32

# The line LISFLOOD-FP prints when it does not have the arrival-depth patch (it then ignores
# the inittm_depth keyword and records arrival at the first wetting, about 1 mm).
PATCH_MISSING_MARKER = "Unknown parameter ignored: inittm_depth"
PATCH_MISSING_MSG = (
    "This LISFLOOD-FP build does not have the arrival-depth patch (it ignored "
    "'inittm_depth'), so arrival times would mark the first millimetre of water "
    "instead of the arrival depth. Rebuild it with scripts/build_lisflood_linux.sh on Linux "
    "or scripts/build_lisflood_macos.sh on macOS (both apply scripts/patch_lisflood.py; a "
    "plain CMake build of your own needs that patch first) and set the new executable in "
    "Processing > Options > Providers > ND Dam Breach Runner, or tick 'Accept an unpatched "
    "LISFLOOD-FP build' there to run anyway with unreliable arrival times.")
PATCH_MISSING_WARNING = (
    "LISFLOOD-FP has no arrival-depth patch and 'Accept an unpatched build' is on: "
    "arrival times mark the first wetting (about 1 mm), NOT the arrival depth, so any "
    "hazard warning time from this run is unreliable. Build a patched LISFLOOD-FP for a "
    "defensible run.")


# 3.26.0: the line the patched LISFLOOD-FP prints when its sub-grid channel (SGC) solver starts
# with the arrival-depth patch (scripts/patch_lisflood.py edit 4). Without it the SGC solver
# records arrival at the first millimetre, measured from the channel BED, so a channel that
# starts full would "arrive" at t = 0 everywhere: an SGC run is refused, whatever
# allow_unpatched says.
SGC_PATCH_MARKER = "nd-breach-runner: SGC arrival depth"
SGC_PATCH_MISSING_MSG = (
    "This LISFLOOD-FP build does not have the sub-grid channel part of the arrival-depth patch "
    "(scripts/patch_lisflood.py, Runner 3.26.0 or later), so its sub-grid channel solver would "
    "record arrival at the first millimetre of water in the channel. Rebuild LISFLOOD-FP with "
    "the current scripts/build_lisflood_linux.sh / build_lisflood_macos.sh, or turn sub-grid "
    "channels off.")


def patch_missing(logtxt):
    """True when a LISFLOOD-FP log shows it ignored the arrival-depth keyword."""
    return PATCH_MISSING_MARKER in (logtxt or "")

# v3.4.0: the floodplain solver keyword written to the .par file. "acceleration" is the
# local-inertial solver used everywhere by default; "fv1" is the first-order finite-volume
# (shallow-water, shock-capturing) solver of LISFLOOD-FP 8, whose velocities near the breach
# are not limited by the inertial approximation (used by the near-dam refine option). Neither
# has been run against a real executable here: nothing in this plugin was run in a real QGIS
# or with a real LISFLOOD-FP.
EDGE_LETTERS = ("N", "S", "E", "W")
SOLVER_ACC = "acceleration"
SOLVER_FV1 = "fv1"
# 3.16.0: the main run's solver is a choice among the solvers that write everything the
# hazard classification needs - maximum velocity (.maxVc) and arrival time honouring the
# arrival-depth patch (inittm_depth) - with ACC the default (PierreD, 2026-11-06). FV2 is the
# second-order finite-volume and MWDG2 the adaptive multiwavelet DG2 solver of LISFLOOD-FP 8;
# both run with the slope limiter ("limitslopes") unless limit_slopes is off. FV1 is NOT
# offered for the main run: LISFLOOD-FP 8.1 writes no maximum velocity and no arrival time for
# it (it stays the near-dam refine's solver, which keeps the ACC velocities). Plain DG2 is not
# offered either: it needs slope-coefficient DEMs this plugin does not make.
SOLVER_FV2 = "fv2"
SOLVER_MWDG2 = "mwdg2"
SOLVERS = (SOLVER_ACC, SOLVER_FV1, SOLVER_FV2, SOLVER_MWDG2)      # what the .par may hold
MAIN_SOLVERS = (SOLVER_ACC, SOLVER_FV2, SOLVER_MWDG2)             # what the main run may use
LIMIT_SLOPES_SOLVERS = (SOLVER_FV2, SOLVER_MWDG2)
SOLVER_LABELS = {SOLVER_ACC: "ACC (local inertial, default)",
                 SOLVER_FV1: "FV1 (first-order finite volume)",
                 SOLVER_FV2: "FV2 (second-order finite volume, slope limiter)",
                 SOLVER_MWDG2: "MWDG2 (adaptive multiwavelet DG2, slope limiter)"}
SOLVER_SHORT = {SOLVER_ACC: "ACC", SOLVER_FV1: "FV1", SOLVER_FV2: "FV2", SOLVER_MWDG2: "MWDG2"}
SOLVER_ALIASES = {"acc": SOLVER_ACC, "acceleration": SOLVER_ACC, "inertial": SOLVER_ACC,
                  "lia": SOLVER_ACC, "fv2": SOLVER_FV2, "fv2-ll": SOLVER_FV2,
                  "fv2ll": SOLVER_FV2, "mwdg2": SOLVER_MWDG2, "mwdg2-ll": SOLVER_MWDG2,
                  "mwdg2ll": SOLVER_MWDG2}
SOLVER_REFUSED = {"fv1": "FV1 writes no maximum velocity or arrival time",
                  "dg2": "DG2 needs slope-coefficient DEMs this plugin does not make",
                  "hwfv1": "HWFV1 is CUDA-only in LISFLOOD-FP 8.3 and is not tested with this "
                           "plugin",
                  "acc_nugrid": "ACC_NUGRID is CUDA-only in LISFLOOD-FP 8.3"}
SOLVER_ENV = "NDBREACH_LISFLOOD_SOLVER"

# 3.165.0: in LISFLOOD-FP 8.3 the FV2, MWDG2, HWFV1 and ACC_NUGRID solvers exist only in the CUDA
# code (source/lisflood.cpp dispatches them inside "#ifdef CUDA", and only for a .par that has
# the "cuda" keyword). A build without CUDA (every build scripts/build_lisflood_*.sh makes) still
# parses the keywords and prints no warning, then runs the legacy explicit solver (IterateQ) with
# time steps of 1e-4 to 1e-5 s: an FV2 run that takes hours, with the legacy solver's answer
# (Windows PC run, 2026-12-13; docs/CHANGELOG.md). Such a run is refused, never swapped.
CUDA_ONLY_SOLVERS = (SOLVER_FV2, SOLVER_MWDG2)
# printed by every LISFLOOD-FP 8.x build when pars.cpp reads "fv2" (so: this file is LISFLOOD-FP)
LISFLOOD_FV2_MARKER = b"Using FV2 2D SWE solver"
# printed by lisflood 8.x cuda/cuda_simulate.cu only: the build has the CUDA solvers
LISFLOOD_CUDA_MARKER = b"Using CUDA device"
_CUDA_PROBED = {}


def lisflood_has_cuda(exe):
    """Whether the LISFLOOD-FP executable `exe` was built with CUDA: True / False, or None when
    that cannot be told (no such file, unreadable, or not a LISFLOOD-FP 8.x program). The file
    is only read (a few hundred KB to a few MB, once per path, size and time stamp), never run,
    so no GPU is touched. A LISFLOOD-FP build without "Using CUDA device" in it was compiled
    without the CUDA solvers."""
    try:
        path = os.path.abspath(str(exe))
        stt = os.stat(path)
    except (OSError, TypeError, ValueError):
        return None
    key = (path, stt.st_size, stt.st_mtime_ns)
    if key in _CUDA_PROBED:
        return _CUDA_PROBED[key]
    is_lisflood = has_cuda = False
    tail = max(len(LISFLOOD_FV2_MARKER), len(LISFLOOD_CUDA_MARKER)) - 1
    try:
        with open(path, "rb") as f:
            prev = b""
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                buf = prev + chunk
                is_lisflood = is_lisflood or LISFLOOD_FV2_MARKER in buf
                has_cuda = has_cuda or LISFLOOD_CUDA_MARKER in buf
                if is_lisflood and has_cuda:
                    break
                prev = buf[-tail:]
    except OSError:
        return None
    res = (has_cuda if is_lisflood else None)
    if len(_CUDA_PROBED) > 64:
        _CUDA_PROBED.clear()
    _CUDA_PROBED[key] = res
    return res


def cuda_only_solver_problem(exe, solver):
    """The message that refuses `solver` on the LISFLOOD-FP build `exe`, or "" when the build
    can run it (a CUDA build, a solver that has a CPU code path, or a build that cannot be told:
    check_lisflood still tries it). 3.165.0: a CPU build would run the legacy solver instead."""
    if solver not in CUDA_ONLY_SOLVERS or is_inprocess(exe) or lisflood_has_cuda(exe) is not False:
        return ""
    return ("LISFLOOD-FP {} needs a CUDA build: in LISFLOOD-FP 8.3 the FV2, MWDG2, HWFV1 and "
            "ACC_NUGRID solvers exist only in the CUDA code, and {} has no CUDA, so it would "
            "ignore the {} keyword and silently run the legacy solver with tiny time steps (hours, "
            "and not {}'s answer). Choose ACC (the solver this build runs on the CPU; FV1 and DG2 also "
            "have CPU code but are not offered for the main run), or a Boann engine "
            "(Boann FV2 or DG2 run on any CPU or GPU).".format(
                SOLVER_SHORT.get(solver, solver), exe, SOLVER_SHORT.get(solver, solver),
                SOLVER_SHORT.get(solver, solver)))


def solver_from_text(text, default=SOLVER_ACC):
    """The main-run solver keyword for a name ("ACC", "fv2", "mwdg2-ll" ...); empty =
    `default`. Any other name raises ModelError: the run never falls back to another solver."""
    t = str(text or "").strip().lower()
    if not t:
        return default
    if t not in SOLVER_ALIASES:
        why = SOLVER_REFUSED.get(t)
        raise ModelError("LISFLOOD-FP solver '{}' cannot be used for the main run{} - choose "
                         "ACC, FV2 or MWDG2".format(text, " ({})".format(why) if why else ""))
    return SOLVER_ALIASES[t]


def solver_from_env(default=SOLVER_ACC):
    """The solver named by the NDBREACH_LISFLOOD_SOLVER environment variable, else `default`."""
    return solver_from_text(os.environ.get(SOLVER_ENV, ""), default)
# 3.15.1: stable settings for the ACC (local-inertial) solver. With LISFLOOD-FP's defaults (theta
# 1.0, no numerical diffusion, Bates et al. 2010; cfl 0.7, a time step from the wave celerity
# only) the scheme can go unstable on a fine grid and MAKE water: the depth is clipped where a
# cell empties past zero. DWR-2865 at 10 m: the water level checkerboarded +-3 m in a deep
# pond 2 km below the dam, 0.21 M m3 injected and 1.37 M m3 in the model after 8.3 h (+567%),
# flood 838 ac instead of 213 ac. DWR-4031 at 10 m: fast shallow flow at the breach, +36%
# while the hydrograph went in. theta 0.7 (de Almeida et al. 2012, the q-centred scheme's
# recommended value) cures the first and not the second; theta 0.7 with cfl 0.5 cures both
# (0.0% / -0.2%). A run whose LISFLOOD-FP volume error is over STABILITY_RETRY_PCT is run
# again with them (workflow.run_dam); a run that balances is never changed.
STABLE_THETA = 0.7
STABLE_CFL = 0.5
# Boann's shock-capturing engines (FV1 / FV2 / DG2 / sub-grid FV) clamp the Courant number to their
# own ceiling (FV 0.45, DG2 1/3), so STABLE_CFL 0.5 re-ran them unchanged and theta means nothing
# to them. Their mass is lost where a thin cell empties past zero in one step (the depth >= 0 clip
# MAKES water); a smaller step cures it. Real Lake Delhi 2010, sub-grid FV at r = 8: default 2.3 M m3
# clipped (2.1 % of the inflow), CFL 0.25 nothing clipped (volume error 2.5 m3), 50 % more steps.
STABLE_CFL_SHOCK = 0.25


def stable_cfl(exe):
    """The Courant number the mass-balance re-run uses for this engine (see STABLE_CFL_SHOCK)."""
    return STABLE_CFL_SHOCK if is_gpu_shock(exe) else STABLE_CFL


STABILITY_RETRY_PCT = 1.0
STABILITY_MARKER = "stable_settings.json"

# 3.88.0: an ACC run can go unstable WITHOUT losing its mass balance, so the volume test above
# never sees it. Lake Delhi 2010 at 10 m (4.6 M cells, Boann ACC, theta 1 / cfl 0.7): at the breach
# peak the water level checkerboards in the deep pool, the deepest water reads 38 m against
# 13.5 m, the run is 8.1 ft high at the 8 USGS high-water marks, and the volume error is 703 m3
# of 1.1e8. A Courant number of 0.5 alone cures it (+0.34 ft at the marks; 0.35 gives the same
# flood, so the step is converged); theta 0.7 alone does not, and theta 0.7 with cfl 0.5 damps the
# flood and slows its front. The test: among the cells at least CHECKER_MIN_DEPTH_M deep whose
# four neighbours are too, the share whose PEAK water level stands above, or below, ALL FOUR
# neighbours by more than CHECKER_JUMP_M. A sound peak surface has no such cell (0.00 % on every
# sound run tried, one stray cell at most: plain ACC, sub-grid runs at r = 2, 4 and 8); the
# unstable ones have 0.08 to 2.7 % (18 to 2,300 cells). A run over CHECKER_RETRY_PCT is run again with CHECKER_CFL (workflow.run_dam) and theta
# is left alone. CHECKER_MIN_ROUGH keeps a handful of cells (the mound on an inflow cell) from
# counting, and CHECKER_MIN_CELLS a flood too small to judge.
CHECKER_MIN_DEPTH_M = 0.3
CHECKER_JUMP_M = 0.1
CHECKER_RETRY_PCT = 0.05
CHECKER_MIN_CELLS = 200
CHECKER_MIN_ROUGH = 10
CHECKER_CFL = STABLE_CFL
DEFAULT_CFL = 0.7           # LISFLOOD-FP's own when the .par names none
# 3.105.0 (Boann 8.0.0): the Courant number of every local-inertial (ACC-family) run when the user
# set none. Boann's ACC, SGC and sub-grid local-inertial engines default to it themselves
# (engine.ACC_CFL); LISFLOOD-FP's own ACC exe gets "cfl 0.6" written into its .par. At 0.7 the ACC
# step goes unstable at grid scale where the flow is fast (45 degree valley: 11-15 ft, 18-22 ft/s
# spikes in LISFLOOD-FP 8.3 and Boann alike); 0.6 matches CFL 0.5 there for 1.5-14 % more steps.
ACC_CFL = 0.6


def acc_default_cfl(exe):
    """The CFL an ACC-family run of `exe` takes when the .par names none: ACC_CFL, except the
    built-in numpy engine, which has its own fixed step (and ignores cfl)."""
    return DEFAULT_CFL if is_builtin(exe) else ACC_CFL


def is_acc_family(exe, solver=None):
    """3.114.0: True for the runs whose Courant number defaults to ACC_CFL: Boann ACC, Boann
    sub-grid local inertial, and LISFLOOD-FP's own exe on its ACC solver (with or without its
    sub-grid channels). False for the built-in engine (its own fixed
    step), Boann's shock-capturing engines (FV1, FV2, DG2, sub-grid FV: their kernels cap the CFL
    lower) and LISFLOOD-FP's FV2 / MWDG2 solvers."""
    if not exe or is_builtin(exe):
        return False
    if (solver or SOLVER_ACC) != SOLVER_ACC:
        return False
    if is_gpu_any(exe):
        return is_gpu(exe) or is_gpu_subli(exe)
    return True


def run_cfl(st):
    """3.114.0: the Courant number a run of LisfloodSettings `st` uses - its own (written to the
    .par) when set, else ACC_CFL for an ACC-family engine, which then takes it as its own default
    (Boann 8.0.0) - for the run's stats. None for every other run without a CFL of its own (the
    built-in engine, LISFLOOD-FP FV2 / MWDG2; a Boann shock-capturing engine caps its own)."""
    solver = getattr(st, "solver", SOLVER_ACC)
    if solver != SOLVER_ACC:
        return None
    cfl = getattr(st, "cfl", None)
    if cfl is not None:
        return float(cfl)
    return acc_default_cfl(st.exe) if is_acc_family(getattr(st, "exe", None), solver) else None


def boann_version():
    """Boann's version (hydro/version.BOANN_VERSION); "" when it cannot be read."""
    try:
        from .metalflood.version import BOANN_VERSION
        return str(BOANN_VERSION)
    except Exception:                                            # noqa - a key part, never fatal
        return ""


# 3.114.0: a settings workbook (damsuite.settings) that sets the run tool's CFL at or over this, on
# an ACC-family engine, is pointed out in the run log: it overrides the 0.6 default (ACC_CFL), most
# likely from a workbook saved before Runner 3.105.0 / Boann 8.0.0. 0.65 still spiked in the tests
# behind 3.105.0. A warning only; the workbook's value is used.
WORKBOOK_CFL_WARN = 0.65


def workbook_cfl_warning(applied, user_cfl, exe, solver=None, workbook=""):
    """The run-log warning when the settings workbook set this tool's CFL (`applied`: the
    [(parameter, value)] the workbook set, suite_settings_tools.apply_file_defaults) to
    WORKBOOK_CFL_WARN or more, the run still uses that value (`user_cfl`) and the engine is ACC
    family (is_acc_family). None otherwise."""
    wb = None
    for key, value in applied or ():
        if key == "CFL":
            try:
                wb = float(value)
            except (TypeError, ValueError):
                wb = None
    if wb is None or user_cfl is None or wb < WORKBOOK_CFL_WARN:
        return None
    try:
        if abs(float(user_cfl) - wb) > 1e-9:
            return None                                # the dialog's own value, not the workbook's
    except (TypeError, ValueError):
        return None
    if not is_acc_family(exe, solver):
        return None
    return ("The suite settings workbook{} sets the flood solver's CFL to {:g}, which overrides "
            "the ACC-family default of {:g} (ACC, sub-grid channels and sub-grid local inertial, "
            "since Runner 3.105.0 / Boann 8.0.0). At 0.65 and above the ACC step was seen to go "
            "unstable where the flow is fast. If the workbook was saved before 3.105.0, clear its "
            "CFL row (empty = the engine's default); if you meant {:g}, nothing needs to change."
            ).format(" ({})".format(workbook) if workbook else "", wb, ACC_CFL, wb)
# 3.106.0: fast-flow check on a finished ACC-family run. ACC (local inertial) leaves out momentum
# advection, so where the flow runs fast through a steep, winding channel it does not bank water up
# at bends and below drops: it holds less water in the channel and sends the flood on early. Soukup
# Dam (DWR 2653, 2 m lidar ravine, 6 h): ACC stored 17 % less water and wetted 18 % less ground than
# FV1, DG2 and FV2 (which agree to about 1 %), and arrived 1-4 h early on the plain downstream.
# The check looks at the main flow path - the FAST_FLOW_TOP_PCT % of wet cells (peak depth >=
# FAST_FLOW_MIN_DEPTH_M) with the largest peak unit discharge (peak speed x peak depth) - and the
# share of them whose peak Froude number (peak speed / sqrt(g x peak depth)) is FAST_FLOW_FROUDE or
# more. Calibration: a synthetic steep winding ravine (4 m and 8 m, ACC 0.4 h early by mile 5) gives
# 59-96 %; a straight 1 % / 0.25 % strip, where ACC matches FV1, gives 0-14 % even with 20 cm bed
# roughness. Over FAST_FLOW_SHARE the run is flagged (a warning; nothing is rerun).
FAST_FLOW_TOP_PCT = 2.0
FAST_FLOW_MIN_DEPTH_M = 0.3
FAST_FLOW_FROUDE = 0.8
FAST_FLOW_SHARE = 0.25
FAST_FLOW_MIN_CELLS = 50


def fast_flow_check(depth_m, speed_ms):
    """The ACC fast-flow measure of a run's peak depth (m) and peak speed (m/s) grids: {"share",
    "cells", "median_froude", "flagged"}, or None when too few cells are wet to judge."""
    h = np.asarray(depth_m, dtype=np.float64)
    v = np.asarray(speed_ms, dtype=np.float64)
    ok = np.isfinite(h) & np.isfinite(v) & (h >= FAST_FLOW_MIN_DEPTH_M)
    if ok.sum() < FAST_FLOW_MIN_CELLS * 100.0 / FAST_FLOW_TOP_PCT:
        return None
    q = np.where(ok, v * h, -1.0)
    cut = np.percentile(q[ok], 100.0 - FAST_FLOW_TOP_PCT)
    top = ok & (q >= cut)
    if top.sum() < FAST_FLOW_MIN_CELLS:
        return None
    fr = v[top] / np.sqrt(9.81 * h[top])
    share = float(np.mean(fr >= FAST_FLOW_FROUDE))
    return {"share": round(share, 3), "cells": int(top.sum()),
            "median_froude": round(float(np.median(fr)), 2), "flagged": share > FAST_FLOW_SHARE}


def fast_flow_warning(info):
    """The report line for a flagged fast-flow check."""
    return ("ACC fast-flow check: {:.0f} % of the main flow path peaks at a Froude number of {:g} "
            "or more (median {:.2f}). ACC (local inertial) leaves out momentum advection, so in "
            "fast, steep, winding reaches under 10 m deep it holds too little water in the channel "
            "and the flood arrives early downstream (Soukup Dam: 17 % less water held in the ravine, "
            "1-4 h early on the plain). Depth class is usually close where the water is under 10 m "
            "(33 ft) deep, not where it is deeper; for arrival times (EAP) rerun with Boann "
            "FV1 (gpu-fv) on a {:g} m cell, or with DG2. The steep_fv1 setting makes that FV1 run "
            "automatically.".format(100.0 * info["share"], FAST_FLOW_FROUDE,
                                    info["median_froude"], STEEP_FV1_CELL_M))


DEEP_ACC_M = 10.0          # as in Boann's outputs.manifest_warnings


def deep_acc_warning(depth_m, exe):
    """The report line for a Boann ACC, quadtree ACC or NIT run with water over DEEP_ACC_M deep,
    else None. Boann puts its own only into its command line's run.json. LISFLOOD-FP and the
    built-in engine keep the 10 m limit on the flow that Boann 18.0.0 dropped."""
    deep = float(np.max(np.nan_to_num(depth_m), initial=0.0))   # nanmax: no initial before numpy 1.22
    if not (deep > DEEP_ACC_M and (is_gpu(exe) or is_gpu_accq(exe) or is_gpu_subli(exe))):
        return None
    return ("Deep water check: the water is {:.0f} ft ({:.1f} m) deep at its deepest. Boann ACC and "
            "NIT can pile a fast front up far too deep (2 to 6 times FV1's depth in tests): in "
            "valleys that fall about 1 in 100 or more, all the way down from a dam that fails at "
            "once, and where a level edge rises quickly. Run it again with Boann FV1 (gpu-fv) before "
            "using these depths, or a class from them. A pool at rest is not affected.".format(
                deep / 0.3048, deep))


# 3.112.0: where a flagged run is sent. Soukup Dam (DWR-2653), whole domain, 24 h, real 3DEP
# lidar: Boann FV1 on 4 m cells against FV1 on 2 m cells arrived within 0.01 h over the first
# 5 mi and 0.1-0.7 h EARLY on the 5-10 mi plain (the ACC family: 4-7 h early at 9-10 mi), wet
# area +4 %, in 61 min against 914. On the 3 mi ravine window FV1 at 4 m held 981,000 m3 at 2 h
# against DG2 at 2 m's 978,000 (ACC at 2 m: 813,000). Coarser than 4 m was not tested.
STEEP_FV1_CELL_M = 4.0


def steep_fv1_engine(exe):
    """The engine a flagged fast-flow run is repeated on - Boann FV1 (GPU_FV_EXE) - or None when
    exe is not one of Boann's ACC engines without channels (ACC, sub-grid local inertial). The
    built-in engine and LISFLOOD-FP have no FV1 that writes a velocity and an arrival time, and
    FV1 has no sub-grid channels, so those runs keep the warning alone."""
    return GPU_FV_EXE if (is_gpu(exe) or is_gpu_subli(exe)) else None


STABILITY_KIND_MASS = "mass_balance"
STABILITY_KIND_CHECKER = "checkerboard"


def checkerboard(wse, depth, min_depth=CHECKER_MIN_DEPTH_M, jump=CHECKER_JUMP_M):
    """How checkerboarded a run's peak water surface is: (share %, cells judged, rough cells).
    `wse` and `depth` are the peak water level and the peak depth (m, same shape; NaN = dry). A
    cell is judged when it and its four neighbours are deeper than `min_depth`; it is rough when
    its level is above all four neighbours, or below all four, by more than `jump`. The share is
    None when fewer than CHECKER_MIN_CELLS cells can be judged."""
    w = np.asarray(wse)
    d = np.asarray(depth)
    if w.ndim != 2 or w.shape != d.shape or min(w.shape) < 3:
        return None, 0, 0
    with np.errstate(invalid="ignore"):
        deep = np.isfinite(w) & (d > min_depth)
        ok = (deep[1:-1, 1:-1] & deep[:-2, 1:-1] & deep[2:, 1:-1]
              & deep[1:-1, :-2] & deep[1:-1, 2:])
        n = int(ok.sum())
        if n < CHECKER_MIN_CELLS:
            return None, n, 0
        c = w[1:-1, 1:-1]
        hi = np.maximum(np.maximum(w[:-2, 1:-1], w[2:, 1:-1]),
                        np.maximum(w[1:-1, :-2], w[1:-1, 2:]))
        lo = np.minimum(np.minimum(w[:-2, 1:-1], w[2:, 1:-1]),
                        np.minimum(w[1:-1, :-2], w[1:-1, 2:]))
        rough = int((ok & ((c - hi > jump) | (lo - c > jump))).sum())
    return round(100.0 * rough / n, 3), n, rough


def is_checkerboard(stats):
    """True when a run's stats (read_results) say its peak water surface is checkerboarded."""
    pct = (stats or {}).get("checkerboard_pct")
    return (pct is not None and pct > CHECKER_RETRY_PCT
            and int((stats or {}).get("checkerboard_rough_cells") or 0) >= CHECKER_MIN_ROUGH)


# 3.101.0: one cell, or a few, can blow up while the rest of the peak surface stays sound, too few to
# pass CHECKER_MIN_ROUGH. Absaraka (DWR-2801) at 30 m, Boann ACC on Runner 3.57.0: 17.33 ft and
# 20 ft/s on one flat water-body cell in Casselton, where every other engine read 5.6 to 6.9 ft,
# and it alone made that run's TM-11 High. A re-run is not worth it for a handful of cells (and
# the mound on an inflow cell looks the same at CHECKER_JUMP_M), so such cells are REPORTED: a
# spike is a judged cell (as checkerboard(): deeper than min_depth with four neighbours that are
# too) whose peak water level stands more than SPIKE_JUMP_M above, or below, all four neighbours,
# more than SPIKE_SOURCE_CELLS cells from every inflow cell. A sound peak surface has none: the
# test decks and both Absaraka runs on main (2026-11-25) have 0.
SPIKE_JUMP_M = 0.5
SPIKE_SOURCE_CELLS = 3
SPIKE_LIST_MAX = 5


def spikes(wse, depth, sources=(), min_depth=CHECKER_MIN_DEPTH_M, jump=SPIKE_JUMP_M,
           near=SPIKE_SOURCE_CELLS):
    """Isolated spikes in a run's peak water surface: (count, [(row, col, jump_m), ...]), the list
    largest first and at most SPIKE_LIST_MAX long; jump_m is how far the cell stands above all four
    neighbours (> 0) or below them (< 0). `sources` are the (row, col) of the inflow cells; a cell
    within `near` cells of one (rows and columns) is left out."""
    w = np.asarray(wse)
    d = np.asarray(depth)
    if w.ndim != 2 or w.shape != d.shape or min(w.shape) < 3:
        return 0, []
    with np.errstate(invalid="ignore"):
        deep = np.isfinite(w) & (d > min_depth)
        ok = (deep[1:-1, 1:-1] & deep[:-2, 1:-1] & deep[2:, 1:-1]
              & deep[1:-1, :-2] & deep[1:-1, 2:])
        c = w[1:-1, 1:-1]
        hi = np.maximum(np.maximum(w[:-2, 1:-1], w[2:, 1:-1]),
                        np.maximum(w[1:-1, :-2], w[1:-1, 2:]))
        lo = np.minimum(np.minimum(w[:-2, 1:-1], w[2:, 1:-1]),
                        np.minimum(w[1:-1, :-2], w[1:-1, 2:]))
        up = np.where(ok, c - hi, 0.0)
        down = np.where(ok, lo - c, 0.0)
    keep = np.zeros(w.shape, dtype=bool)
    keep[1:-1, 1:-1] = (up > jump) | (down > jump)
    for r, cc in sources or ():
        keep[max(0, r - near):r + near + 1, max(0, cc - near):cc + near + 1] = False
    rows, cols = np.nonzero(keep)
    if not len(rows):
        return 0, []
    sj = np.where(up[rows - 1, cols - 1] > jump, up[rows - 1, cols - 1],
                  -down[rows - 1, cols - 1])
    order = np.argsort(-np.abs(sj), kind="stable")[:SPIKE_LIST_MAX]
    return int(len(rows)), [(int(rows[i]), int(cols[i]), float(sj[i])) for i in order]


def bci_sources(path, dem):
    """(row, col) of the point sources (P lines) of a .bci the Runner wrote, on `dem` (the .bci is
    in local coordinates: lower-left corner at 0, 0)."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                p = line.split()
                if len(p) >= 3 and p[0] == "P":
                    x, y = float(p[1]), float(p[2])
                    out.append((int(np.floor((dem.ny * dem.dx - y) / dem.dx)),
                                int(np.floor(x / dem.dx))))
    except (OSError, ValueError):
        pass
    return out


def checker_cfl(user_cfl=None):
    """The Courant number of the re-run of a checkerboarded ACC run: CHECKER_CFL, or the user's own
    when that is already smaller."""
    return min(float(user_cfl), CHECKER_CFL) if user_cfl else CHECKER_CFL

# Audit P2 (2026-11-07): the LISFLOOD-FP child had no wall-clock limit, so a solver that hung or
# collapsed its time step held QGIS's run for ever. Every run now has one: the setting
# (LISFLOOD_MAX_WALL_S / model.max_wall_s; 0 = automatic) as given, else WALL_ESTIMATE_FACTOR x
# the run-time estimate of core/estimate.py when this computer's speed is known (a calibrate()
# rate on the run), else DEFAULT_MAX_WALL_S. The automatic limit is never under WALL_FLOOR_S.
DEFAULT_MAX_WALL_S = 24 * 3600.0
WALL_ESTIMATE_FACTOR = 6.0
WALL_FLOOR_S = 3600.0
WALL_SETTING_HINT = ("'LISFLOOD-FP: longest wall-clock time for one run' (LISFLOOD_MAX_WALL_S, "
                     "the CLI's model.max_wall_s; 0 = automatic)")
# CFL collapse detection: LISFLOOD-FP's time step is cfl x cell / sqrt(g x depth) (ACC), so a
# step this short means water deeper than DT_COLLAPSE_DEPTH_M somewhere - numerical garbage on
# a North Dakota flood (DWR-2865's checkerboarding made +567% water, 3.15.1). The run logs the
# step each progress tick and warns ONCE when it falls below dt_collapse_s(); it never stops.
DT_COLLAPSE_DEPTH_M = 100.0
G_M_S2 = 9.80665


def wall_limit_s(max_wall_s=None, cells=None, sim_time_s=None, cell_m=None, rate=None,
                 cal_cell_m=10.0):
    """The wall-clock limit (s) of one LISFLOOD-FP run: `max_wall_s` when it is a number over 0;
    else WALL_ESTIMATE_FACTOR x core/estimate.seconds_for(...) when `rate` (cell-seconds per wall
    second from calibrate()) and the run's size are known, at least WALL_FLOOR_S; else
    DEFAULT_MAX_WALL_S. Always a positive number: no run is left without a limit."""
    try:
        v = float(max_wall_s or 0.0)
    except (TypeError, ValueError):
        v = 0.0
    if v > 0:
        return v
    try:
        if rate and cells and sim_time_s and cell_m:
            from .estimate import seconds_for
            one = seconds_for(float(cells), float(sim_time_s), float(cell_m), float(rate),
                              cal_cell_m)
            if one > 0 and math.isfinite(one):
                return max(WALL_FLOOR_S, WALL_ESTIMATE_FACTOR * one)
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    return DEFAULT_MAX_WALL_S


def dt_collapse_s(cell_m, cfl=None):
    """The time step below which a run is flagged: the CFL step of `cell_m` with
    DT_COLLAPSE_DEPTH_M of water (cfl: the run's, run_cfl(); else DEFAULT_CFL, LISFLOOD-FP's own
    when the .par names none - its FV2 / MWDG2 solvers; an ACC run always names one since 3.105.0)."""
    c = float(cfl) if cfl else DEFAULT_CFL
    return c * float(cell_m) / math.sqrt(G_M_S2 * DT_COLLAPSE_DEPTH_M)


def _wall_limit_text(limit_s, elapsed_s):
    return ("LISFLOOD-FP ran for {:.2f} h of wall time, past this run's limit of {:.2f} h, and "
            "was stopped. The limit is {} - automatic means {:g} x the run-time estimate when "
            "this computer's LISFLOOD-FP speed is known (the Estimate tool / the CLI's "
            "model.lisflood_rate), else {:.0f} h. If the run was healthy, raise the setting; if "
            "the log shows the time step collapsing, the solver went unstable - try a coarser "
            "cell or the ACC stable settings (theta 0.7, CFL 0.5).").format(
                elapsed_s / 3600.0, limit_s / 3600.0, WALL_SETTING_HINT, WALL_ESTIMATE_FACTOR,
                DEFAULT_MAX_WALL_S / 3600.0)

# ---------------------------------------------------------------------------------------------
# Built-in engine (M5, suite 1.14.1 parity). core/builtin_lisflood.py is the same local-inertial
# equations in numpy, so a run works out of the box WITHOUT a LISFLOOD-FP binary. It is a
# screening approximation, NOT LISFLOOD-FP, and it is STRICTLY OPT-IN: the run guard still errors
# when no engine is chosen (see algorithms.find_lisflood). The word "builtin" selects it; its
# "executable" is its .py file, so every "is the executable there" check and the run manifest keep
# working. resolve_exe() deliberately does NOT fall back to the built-in on an empty value (unlike
# the nd_ sibling): choosing it is always an explicit act, so the numpy approximation can never be
# substituted silently for LISFLOOD-FP in a hazard classification.
HERE = os.path.dirname(os.path.abspath(__file__))
BUILTIN_EXE = os.path.join(HERE, "builtin_lisflood.py")
BUNDLED_DIR = os.path.join(os.path.dirname(HERE), "bin")
BUILTIN_WORDS = ("builtin", "built-in", "built in", "internal")


def _boann_dir():
    """Boann's engine folder. Runner 3.101.1 (DamSafety Core 1.7.0): Boann lives once, in DamSafety
    Core (DamSafety_Core/boann/hydro); core/metalflood here is only the shim onto it. Found by
    import spec (the Core's own package folder), else the sibling plugin folder."""
    try:
        import importlib.util
        spec = importlib.util.find_spec("DamSafety_Core.boann.hydro")
        if spec is not None and spec.submodule_search_locations:
            return os.path.abspath(list(spec.submodule_search_locations)[0])
    except (ImportError, ValueError):
        pass
    return os.path.join(os.path.dirname(os.path.dirname(HERE)), "DamSafety_Core", "boann", "hydro")


BOANN_DIR = _boann_dir()
# Before Runner 3.101.1 the engine "executables" were <Runner>/core/metalflood/engine*.py; a saved
# setting or an older manifest may still hold that path: resolve_exe maps it to the same file here.
# 3.22.0: Boann, the GPU flood engine (core/metalflood): LISFLOOD-FP 8.3's ACC scheme as GPU kernels, run on the
# Apple GPU through Metal, on an Intel Arc on Windows through OpenCL (Boann 14.19.0), or on other
# computers through the CPU build of the same kernels (every core; shipped prebuilt, else compiled
# once; boann_plan). Like the built-in engine it is chosen only by name, never as a
# fallback, and its "executable" is its engine.py so the existence checks and the manifest work.
GPU_EXE = os.path.join(BOANN_DIR, "engine.py")
GPU_WORDS = ("gpu", "metal", "gpu engine", "metalflood")
# 3.23.0: Boann's shock-capturing solver (core/metalflood/engine_fv): a well-balanced,
# positivity-preserving HLLC finite-volume solver of the full 2-D shallow-water equations, run on
# the same Metal/CPU kernel machinery. It resolves hydraulic jumps and dam-break fronts the ACC
# scheme diffuses; like the others it is chosen only by name, never as a fallback.
GPU_FV_EXE = os.path.join(BOANN_DIR, "engine_fv.py")
GPU_FV_WORDS = ("gpu-fv", "metal-fv", "shock", "hllc", "gpu shock", "shock-capturing")
# 3.33.0: Boann's 2nd-order shock-capturing solver (core/metalflood/engine_fv2): the same HLLC
# finite-volume scheme run with MUSCL slope-limited reconstruction (2nd order in space) and SSP-RK2
# (2nd order in time), so it holds a dam-break bore and a hydraulic jump even sharper than FV1.
# Chosen only by name, never as a fallback.
GPU_FV2_EXE = os.path.join(BOANN_DIR, "engine_fv2.py")
GPU_FV2_WORDS = ("gpu-fv2", "metal-fv2", "fv2", "muscl", "shock2", "gpu shock 2", "shock 2nd order",
                 "second order")
# 3.34.0: Boann's 2nd-order discontinuous-Galerkin solver (core/metalflood/engine_dg2): the
# "slope-decoupled" RKDG2 of Kesserwani et al. 2018 (the scheme in LISFLOOD-FP 8.0), which evolves a
# per-cell planar expansion (element average + x/y slopes) through the Galerkin weak form rather than
# reconstructing the slopes from the neighbours. Its local slope limiter ("limitslopes") is on by
# default for float32 rest stability; 'nolimitslopes' in the .par runs it unlimited. By name only.
GPU_DG2_EXE = os.path.join(BOANN_DIR, "engine_dg2.py")
GPU_DG2_WORDS = ("gpu-dg2", "metal-dg2", "dg2", "rkdg2", "galerkin", "gpu dg2",
                 "discontinuous galerkin")
# 3.36.0-3.130.0: Boann had a sub-grid-channel solver (gpu-sgc). 3.131.0 (Boann 8.8.0) retires it
# (step 4 of the Boann 9.0 clean-engine plan). Its words and its old engine file stay known so a
# saved setting, script or older manifest gets SGC_RETIRED_MSG instead of being read as a path.
# LISFLOOD-FP's own sub-grid channels (the SGC tick box, run by LISFLOOD-FP) are not affected.
GPU_SGC_WORDS = ("gpu-sgc", "metal-sgc", "sgc", "boann-sgc", "gpu sgc", "subgrid channels",
                 "sub-grid channels")
SGC_RETIRED_MSG = (
    "Boann's sub-grid channels engine (gpu-sgc) was retired in Runner 3.131.0 (Boann 8.8.0). "
    "Choose \"Boann, sub-grid local inertial\" (gpu-subli), which keeps a coarse cell's fine "
    "terrain, or a full-resolution Boann engine on a cell fine enough to resolve the channel. "
    "LISFLOOD-FP's own sub-grid channels (the Sub-grid river channels tick box with LISFLOOD-FP "
    "as the engine) still run.")
# 3.42.0: Boann's sub-grid finite-volume solver (core/metalflood/engine_subfv): the HLLC
# shock-capturing scheme run on a COARSE grid whose cells each keep their r x r fine (LiDAR)
# sub-cells as stage tables (Devi & Kuiry 2024), so a coarse run conveys and stores the channel a
# flat coarse cell loses and still writes a fine-resolution inundation map. The deck DEM is the fine
# grid; a 'subgrid <r>' keyword sets the coarsening factor. Shock-capturing family. By name only.
GPU_SUBFV_EXE = os.path.join(BOANN_DIR, "engine_subfv.py")
GPU_SUBFV_WORDS = ("gpu-subfv", "metal-subfv", "subfv", "subgrid-fv", "sub-grid fv", "gpu subfv",
                   "subgrid finite volume")
# 3.79.0: Boann's sub-grid LOCAL-INERTIAL solver: the local-inertial scheme run on a COARSE grid
# whose cells each keep their r x r fine (LiDAR) sub-cells as stage tables, after Nithila Devi &
# Kuiry (2024). The deck DEM is the fine grid; 'subgrid <r>' sets the coarsening factor (as for
# sub-grid FV). ACC family, not shock-capturing. By name only.
# Boann 9.0.0: the engine behind these words is NIT (engine_nit.py, clean-room, same paper, plus the
# hidden-barrier scan and channel sinuosity); the old subli words select it. 'upwind' is ignored.
GPU_SUBLI_EXE = os.path.join(BOANN_DIR, "engine_nit.py")
GPU_SUBLI_OLD_EXE = os.path.join(BOANN_DIR, "engine_subli.py")
GPU_SUBLI_WORDS = ("gpu-nit", "nit", "metal-nit", "gpu-subli", "metal-subli", "subli", "subgrid-li",
                   "sub-grid li", "gpu subli", "subgrid local inertial", "sub-grid local inertial")

# 3.144.0: Boann on a block quadtree (Boann quadtree design phase Q6): fine cells where the ground
# or the deck needs them (relief, gauges, inflow points, breaklines), cells of 2, 4 or 8 DEM cells
# a side elsewhere, results written at the DEM cell. FV1 on the quadtree is the shock-capturing
# family; ACC on the quadtree is for subcritical floodplain flow (on steep fast fronts its peaks
# come out lower than the uniform ACC's). 3.145.0: ACC on the quadtree takes the culvert links
# (takes_culvert_links); FV1 on the quadtree does not get them from the Runner yet (its culverts
# are cut into the DEM, as for FV1). 3.151.0 (Boann 13.6.0): both take an in-terrain breach (the
# breach cells kept fine). By name only.
GPU_FVQ_EXE = os.path.join(BOANN_DIR, "engine_fvq.py")
GPU_FVQ_WORDS = ("gpu-fvq", "metal-fvq", "fvq", "fv1q", "quadtree", "shock quadtree",
                 "quadtree fv1", "fv quadtree")
GPU_ACCQ_EXE = os.path.join(BOANN_DIR, "engine_accq.py")
GPU_ACCQ_WORDS = ("gpu-accq", "metal-accq", "accq", "acc-quadtree", "quadtree acc",
                  "acc quadtree")

# 3.44.0: "Recommended (auto)": the engine is picked for this computer, by an explicit choice only
# (never as a silent fallback for a named engine). A Mac with an Apple GPU runs Boann's ACC scheme
# (the same scheme as LISFLOOD-FP 8.3, matched within millimetres under 10 m deep, many times faster
# there); any
# other computer runs LISFLOOD-FP when one is installed, else Boann ACC (on an Intel Arc on Windows,
# else its CPU build). The run report names the engine that ran, so the choice is always on the
# record.
AUTO_WORDS = ("auto", "recommended", "recommended (auto)", "automatic")
# 3.91.0 (PierreD 2026-11-24, on the DWR-2801 2 m LiDAR test): where "Recommended (auto)" would run
# Boann ACC and the model cell is this fine or finer, it runs Boann's sub-grid local inertial at its
# default r = 4 instead (solver cells 4 x the model cell, depths still written at the model cell).
# DWR-2801 at 2 m (88 M cells, 24 h, M2 Pro): against the plain 2 m run (121 min) sub-grid r4 was
# within 0.08 ft in the median cell, 0.23 ft at the 90th percentile, CSI 0.93, in 7.8 min, where
# plain ACC on 8 m cells was 0.24 / 0.83 ft, CSI 0.75, in 1.2 min. Coarser cells keep plain ACC
# (the gain needs ground detail the solver cell cannot see). LISFLOOD-FP is never swapped out.
AUTO_SUBLI_MAX_CELL_M = 3.0


def is_auto_word(v):
    return str(v or "").strip().lower() in AUTO_WORDS


def auto_fine_cell(cell_m):
    """True when a model cell of cell_m metres is fine enough for "Recommended (auto)" to run
    Boann's sub-grid local inertial instead of Boann ACC (3.91.0; AUTO_SUBLI_MAX_CELL_M)."""
    try:
        c = float(cell_m)
    except (TypeError, ValueError):
        return False
    return 0.0 < c <= AUTO_SUBLI_MAX_CELL_M + 1e-9


def choose_auto(lisflood_exe="", cell_m=None):
    """(engine exe, one line why) for "Recommended (auto)"; exe is "" when nothing can run.
    lisflood_exe is the LISFLOOD-FP the caller found (setting or auto-detect), if any. cell_m is
    the model cell (m); 3.91.0: where Boann ACC would run on a cell of AUTO_SUBLI_MAX_CELL_M or
    finer, Boann's sub-grid local inertial (r = 4) runs instead. None = not known (plain ACC)."""
    fine = auto_fine_cell(cell_m)
    subli_why = (" Model cell {:g} m: Boann sub-grid local inertial (r = 4), solver cells {:g} m "
                 "that keep the {:g} m ground".format(float(cell_m or 0), 4 * float(cell_m or 0),
                                                       float(cell_m or 0)) if fine else "")
    try:
        from .metalflood import backends as mfb
        gpu, why = mfb.metal_available()
        cpu = bool(mfb.prebuilt_available() or mfb.find_compiler())
    except Exception as e:  # pragma: no cover - backend import trouble: LISFLOOD-FP only
        gpu, why, cpu = False, str(e), False
    if gpu:
        if fine:
            return GPU_SUBLI_EXE, ("Recommended (auto): Boann on {}.".format(
                                       gpu_backend_note(GPU_SUBLI_EXE)) + subli_why +
                                   " (as close to the fine run as plain ACC on the fine cells, "
                                   "many times faster)")
        return GPU_EXE, ("Recommended (auto): Boann ACC on {}, a local-inertial scheme like "
                         "LISFLOOD-FP's and many times faster here".format(
                             gpu_backend_note(GPU_EXE)))
    if lisflood_exe and os.path.isfile(str(lisflood_exe)):
        return str(lisflood_exe), ("Recommended (auto): LISFLOOD-FP (installed here; no Apple "
                                   "GPU: {})".format(why))
    if cpu:
        if fine:
            return GPU_SUBLI_EXE, ("Recommended (auto): Boann on {} (no LISFLOOD-FP found and no "
                                   "Apple GPU: {}).".format(gpu_backend_note(GPU_SUBLI_EXE), why) +
                                   subli_why)
        return GPU_EXE, ("Recommended (auto): Boann ACC on {} (no LISFLOOD-FP found and no Apple "
                         "GPU: {})".format(gpu_backend_note(GPU_EXE), why))
    return "", ("Recommended (auto) found no flood engine: no Apple GPU, no LISFLOOD-FP and no "
                "Boann CPU build. Install LISFLOOD-FP with the suite installer.")


def bundled_platform(system=None, machine=None):
    """The bin/<platform> folder name for this computer (or the given uname-style names), or
    None when no build is made for it: windows-x64, linux-x64, macos-arm64, macos-x64.
    3.16.11 (2026-11-07, release workflow): the GitHub release zip of the Runner carries
    bin/linux-x64/lisflood, bin/windows-x64/lisflood.exe and bin/macos-arm64/lisflood (built
    from LISFLOOD-FP 8.3 with scripts/patch_lisflood.py by .github/workflows/release.yml); a
    checkout or a zip built by tools/build_release.py alone has no bin/ and this returns the
    name all the same, bundled_exe() then finds no file."""
    import platform
    system = (system or ("windows" if os.name == "nt" else sys.platform)).lower()
    mach = (machine or platform.machine()).lower()
    if mach in ("x86_64", "amd64"):
        arch = "x64"
    elif mach in ("arm64", "aarch64"):
        arch = "arm64"
    else:
        return None
    if system.startswith("win"):
        return "windows-x64" if arch == "x64" else None
    if system.startswith("linux"):
        return "linux-x64" if arch == "x64" else None
    if system.startswith("darwin") or system.startswith("mac"):
        return "macos-" + arch
    return None


def bundled_exe():
    """The LISFLOOD-FP bundled with this plugin for this computer (bin/<platform>/, see
    bundled_platform), or None: a plain checkout ships no bin/ dir, so this is None there. The
    execute bit an install from ZIP drops is put back."""
    import stat
    plat = bundled_platform()
    if plat is None:
        return None
    p = os.path.join(BUNDLED_DIR, plat, "lisflood.exe" if os.name == "nt" else "lisflood")
    if not os.path.isfile(p):
        return None
    if os.name != "nt" and not os.access(p, os.X_OK):
        try:
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            return None
    return p


def is_builtin(exe):
    return bool(exe) and os.path.abspath(str(exe)) == BUILTIN_EXE


def is_gpu(exe):
    return bool(exe) and os.path.abspath(str(exe)) == GPU_EXE


def is_gpu_fv(exe):
    return bool(exe) and os.path.abspath(str(exe)) == GPU_FV_EXE


def is_gpu_fv2(exe):
    return bool(exe) and os.path.abspath(str(exe)) == GPU_FV2_EXE


def is_gpu_dg2(exe):
    return bool(exe) and os.path.abspath(str(exe)) == GPU_DG2_EXE


def is_gpu_subfv(exe):
    return bool(exe) and os.path.abspath(str(exe)) == GPU_SUBFV_EXE


def is_gpu_subli(exe):
    return bool(exe) and os.path.abspath(str(exe)) == GPU_SUBLI_EXE


def is_gpu_fvq(exe):
    """3.144.0: Boann FV1 on a block quadtree"""
    return bool(exe) and os.path.abspath(str(exe)) == GPU_FVQ_EXE


def is_gpu_accq(exe):
    """3.144.0: Boann ACC on a block quadtree"""
    return bool(exe) and os.path.abspath(str(exe)) == GPU_ACCQ_EXE


def is_gpu_quadtree(exe):
    return is_gpu_fvq(exe) or is_gpu_accq(exe)


def takes_culvert_links(exe, fv=False):
    """3.145.0: the engines the Runner hands its culverts as Boann culvert links (the rest get
    them cut into the DEM): Boann ACC (3.133.0) and ACC on a quadtree (Boann 12.4.0). fv
    (3.153.0, opt-in NDBREACH_BOANN_CULVERT_LINKS=all): also Boann FV1 (Boann 10.7.0), FV1 on
    the quadtree (Boann 12.4.0), DG2 (3.156.0, Boann 14.4.0), FV2 (Boann 14.10.0) and sub-grid
    FV (Boann 14.11.0)."""
    return is_gpu(exe) or is_gpu_accq(exe) or (bool(fv) and (is_gpu_fv(exe) or is_gpu_fvq(exe)
                                                             or is_gpu_dg2(exe) or is_gpu_fv2(exe)
                                                             or is_gpu_subfv(exe)))


def is_gpu_fv_any(exe):
    """Either shock-capturing finite-volume scheme (FV1 1st order or FV2 2nd order)."""
    return is_gpu_fv(exe) or is_gpu_fv2(exe)


def is_gpu_shock(exe):
    """Any of Boann's shock-capturing solvers: FV1, FV2 (finite volume), DG2 (discontinuous
    Galerkin) or the sub-grid finite-volume scheme - as opposed to the diffusive ACC scheme or the
    built-in engine."""
    return (is_gpu_fv(exe) or is_gpu_fv2(exe) or is_gpu_dg2(exe) or is_gpu_subfv(exe)
            or is_gpu_fvq(exe))


def is_gpu_any(exe):
    """Any GPU engine: the ACC scheme, the sub-grid local-inertial scheme, or any shock-capturing
    scheme (FV1, FV2, DG2 or sub-grid FV)."""
    return (is_gpu(exe) or is_gpu_fv(exe) or is_gpu_fv2(exe)
            or is_gpu_dg2(exe) or is_gpu_subfv(exe) or is_gpu_subli(exe)
            or is_gpu_quadtree(exe))


def boann_solver(exe):
    """Boann's own word for the solver of an engine path ("acc" for plain ACC)."""
    return ("fvq" if is_gpu_fvq(exe) else "accq" if is_gpu_accq(exe) else
            "dg2" if is_gpu_dg2(exe) else
            "subfv" if is_gpu_subfv(exe) else "nit" if is_gpu_subli(exe) else
            "fv2" if is_gpu_fv2(exe) else
            "fv" if is_gpu_fv(exe) else "acc")


# By default Boann's local-inertial solvers are float64 on the CPU build and float32 on a GPU, and
# the finite-volume ones (FV1, FV2, DG2, sub-grid FV, quadtree FV1) are float32 everywhere;
# boann_precision_word changes that (3.189.0, Boann 16.1.0).
BOANN_F64_ON_CPU = ("acc", "accq", "nit")
BOANN_RUN_FILE = "boann_run.json"           # the device a pass ran on, beside its lisflood.log
BOANN_DEVICE_WORDS = ("auto", "cpu", "cpu32", "metal", "opencl")
BOANN_PRECISIONS = ("auto", "single", "double")


def boann_word(exe=None):
    """The device word of DAMSAFETY_MF_BACKEND for the engine exe (None = Boann ACC), the one both
    boann_plan and _run_gpu use. cpu32 is ACC's float32 CPU build: for Boann's finite-volume
    solvers and NIT it is their ordinary CPU build here, as it was before Boann 16.1.0 (ask for
    single precision to run NIT in float32), and an unknown word is a ModelError."""
    w = (os.environ.get("DAMSAFETY_MF_BACKEND") or "auto").strip().lower() or "auto"
    if w not in BOANN_DEVICE_WORDS:
        raise ModelError("DAMSAFETY_MF_BACKEND={}: Boann knows no such device; use {} or {}.".format(
            w, ", ".join(BOANN_DEVICE_WORDS[:-1]), BOANN_DEVICE_WORDS[-1]))
    return "cpu" if w == "cpu32" and boann_solver(exe) not in ("acc", "accq") else w


def boann_precision_word(asked=None, exe=None):
    """3.189.0: "auto", "single" or "double" (one of BOANN_PRECISIONS) for the engine exe: the run's
    own setting (RunSettings.boann_precision), else DAMSAFETY_MF_PRECISION, else "auto", which is
    what each solver always ran in. A word Boann does not know is a ModelError, and so is double
    with DAMSAFETY_MF_BACKEND=cpu32, the single-precision CPU build."""
    from .metalflood import precision as mfp
    try:
        w = mfp.wanted(asked)
    except ValueError as e:
        raise ModelError("Boann's precision: {}.".format(e))
    boann_word(exe)                               # an unknown device word stops here too
    if w == "double" and (os.environ.get("DAMSAFETY_MF_BACKEND") or "").strip().lower() == "cpu32":
        raise ModelError("Boann was asked for double precision and for its single-precision CPU "
                         "build (DAMSAFETY_MF_BACKEND=cpu32): use cpu.")
    return w


def _opencl_double():
    """True when the OpenCL device Boann would use computes in double precision."""
    from .metalflood import opencl_backend as mfo
    return bool(mfo.has_double(mfo._load(), mfo._pick(mfo.devices())[1]))


def boann_plan(exe=None, precision=None):
    """(backend, words): the device Boann would use here for the engine exe (None = Boann ACC),
    by Boann's own rule (backends.make_backend): boann_word, where "auto" is a Mac's GPU, else
    (Boann 14.19.0) an Intel Arc on Windows for ACC, FV1, FV2, DG2 and sub-grid FV, else the CPU
    build. precision: the run's own word (boann_precision_word); an Apple GPU has no double, nor
    has every OpenCL device, so "auto" is then the CPU build.
    backend: "metal", "opencl", "cpu", "cpu32", or "" when nothing can run. What a run
    did use is in its stats (boann_device): an Arc that cannot start falls back to the CPU."""
    from .metalflood import backends as mfb
    key = boann_solver(exe)
    want = boann_word(exe)
    prec = boann_precision_word(precision, exe)
    double = prec == "double"
    fp = "float64" if double else "float32"
    metal, why = mfb.metal_available()
    if double and want == "metal":
        return "", "nothing: DAMSAFETY_MF_BACKEND=metal, but {}".format(mfb.NO_METAL_DOUBLE)
    if metal and not double and want in ("auto", "metal"):
        return "metal", "the Apple GPU ({}; float32)".format(why)
    arc = (want == "auto" and sys.platform == "win32"
           and {"acc": "acc9g"}.get(key, key) in mfb.AUTO_ARC)
    if arc or want == "opencl":
        from .metalflood import opencl_backend as mfo
        try:
            ok, name = mfo.arc_available() if arc else mfo.opencl_available()
            if ok and double and not _opencl_double():
                ok, name = False, "{} has no double precision".format(name)
        except mfb.BackendError as e:           # DAMSAFETY_MF_CL_DEVICE names no device here
            ok, name = False, str(e)
        if ok:
            return "opencl", "the GPU, {} (OpenCL; {})".format(name, fp)
        if want == "opencl":
            return "", "nothing: DAMSAFETY_MF_BACKEND=opencl, but {}".format(name)
    if want == "metal":
        return "", "nothing: DAMSAFETY_MF_BACKEND=metal, but there is no Metal GPU ({})".format(why)
    if mfb.prebuilt_available() or mfb.find_compiler():
        f64 = double or (prec == "auto" and key in BOANN_F64_ON_CPU and want != "cpu32")
        # cpu32: Boann's name for the float32 CPU build of ACC and quadtree ACC
        return ("cpu32" if key in ("acc", "accq") and not f64 else "cpu",
                "the CPU build of the GPU kernels ({}), every core where built with OpenMP".format(
                    "float64" if f64 else "float32"))
    return "", "nothing: no Metal GPU ({}) and no C++ compiler for the CPU build".format(why)


def _write_boann_run(workdir, stats):
    """Keep the device a Boann pass ran on in BOANN_RUN_FILE (its stats' backend / device)."""
    stats = stats if isinstance(stats, dict) else {}
    dev = str(stats.get("device") or "")
    kind = str(stats.get("backend") or "")
    prec = stats.get("precision") or (
        "float64" if kind == "cpu" and "float64" in dev else "float32")
    rec = {"boann_backend": kind, "boann_device": dev, "boann_precision": prec,
           "boann_version": boann_version()}
    with open(os.path.join(workdir, BOANN_RUN_FILE), "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1)
    return rec


def boann_run_record(workdir):
    """{"boann_backend", "boann_device", "boann_precision", "boann_version"} of the Boann pass run
    in workdir, {} when it has none (another engine, or a pass before this was kept)."""
    try:
        with open(os.path.join(workdir, BOANN_RUN_FILE), encoding="utf-8") as f:
            rec = json.load(f)
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}


def boann_devices(stats):
    """The distinct devices of Boann passes, from their stats, in order: ["device, precision"].
    A pass before the device was kept (an older checkpoint), or of another engine, gives none."""
    return list(dict.fromkeys("{}, {}".format(s["boann_device"], s.get("boann_precision"))
                              for s in stats if (s or {}).get("boann_device")))


def boann_engine_text(name):
    """A Boann engine's NAME without the ", on the GPU via Metal" four of them carry on every
    device (the device a run used is in BOANN_RUN_FILE)."""
    return str(name).replace(", on the GPU via Metal", "")


def boann_info(exe):
    """Boann's version and the solver an engine word / path picks, for the run manifest
    (software.boann, beside the Runner's own version): {"version", "solver", "engine",
    "engine_version"}; None when exe is not a Boann engine (LISFLOOD-FP, built-in)."""
    if not is_gpu_any(exe):
        return None
    from .metalflood.version import BOANN_VERSION
    from .metalflood import cli as _cli
    key = boann_solver(exe)
    info = {"version": BOANN_VERSION, "solver": key}
    try:
        mod = _cli.solver_module(key)
        info.update(engine=boann_engine_text(mod.NAME), engine_version=mod.VERSION)
    except Exception:
        pass
    return info


def is_inprocess(exe):
    """True for the engines that run inside this process (built-in, GPU), not as a program."""
    return is_builtin(exe) or is_gpu_any(exe)


def gpu_backend_note(exe=None, precision=None):
    """Which device Boann will use here for the engine exe, in words (for logs)."""
    try:
        return boann_plan(exe, precision)[1]
    except Exception as e:  # a description only
        return "unknown ({})".format(e)


def _legacy_boann(v):
    """The engine file in DamSafety_Core/boann/hydro for a pre-3.97.1 path
    <anything>/core/metalflood/engine*.py (a saved setting, a re-run of an older manifest), else
    None. Only Boann's own engine file names are mapped."""
    if not v:
        return None
    norm = v.replace("\\", "/")
    base = norm.rsplit("/", 1)[-1]
    if not norm.endswith("core/metalflood/" + base):
        return None
    new = os.path.join(BOANN_DIR, base)
    if new == GPU_SUBLI_OLD_EXE:
        return GPU_SUBLI_EXE
    return new if new in (GPU_EXE, GPU_FV_EXE, GPU_FV2_EXE, GPU_DG2_EXE,
                          GPU_SUBFV_EXE, GPU_SUBLI_EXE, GPU_FVQ_EXE, GPU_ACCQ_EXE) else None


def _is_retired_sgc(v):
    """3.131.0: True for a word or a saved engine path that picks the retired gpu-sgc engine."""
    if v.lower() in GPU_SGC_WORDS:
        return True
    norm = v.replace("\\", "/")
    return norm.endswith(("core/metalflood/engine_sgc.py", "boann/hydro/engine_sgc.py"))


def resolve_exe(exe):
    """The flood engine for a setting or parameter value. The word "builtin" (any BUILTIN_WORDS
    spelling) selects the built-in engine; anything else is returned verbatim. An empty value
    stays empty on purpose: the caller's guard then raises, so the built-in is never used unless
    the user asked for it. 3.131.0: the retired gpu-sgc engine raises ModelError(SGC_RETIRED_MSG)."""
    v = (str(exe).strip() if exe else "")
    if _is_retired_sgc(v):
        raise ModelError(SGC_RETIRED_MSG)
    legacy = _legacy_boann(v)
    if legacy:
        return legacy
    if v and os.path.abspath(v) == GPU_SUBLI_OLD_EXE:
        return GPU_SUBLI_EXE  # Boann 9.0.0: a saved path to the old sub-grid LI engine runs NIT
    if v.lower() in BUILTIN_WORDS:
        return BUILTIN_EXE
    if v.lower() in GPU_FVQ_WORDS:
        return GPU_FVQ_EXE
    if v.lower() in GPU_ACCQ_WORDS:
        return GPU_ACCQ_EXE
    if v.lower() in GPU_DG2_WORDS:
        return GPU_DG2_EXE
    if v.lower() in GPU_SUBFV_WORDS:
        return GPU_SUBFV_EXE
    if v.lower() in GPU_SUBLI_WORDS:
        return GPU_SUBLI_EXE
    if v.lower() in GPU_FV2_WORDS:
        return GPU_FV2_EXE
    if v.lower() in GPU_FV_WORDS:
        return GPU_FV_EXE
    if v.lower() in GPU_WORDS:
        return GPU_EXE
    return v


def describe_exe(exe):
    """One line for logs and reports: which program runs the floods."""
    if is_builtin(exe):
        return "the built-in engine (local inertial, in numpy; NOT LISFLOOD-FP)"
    if is_gpu(exe):
        return "Boann, fast (ACC scheme; NOT LISFLOOD-FP)"
    if is_gpu_fvq(exe):
        return ("Boann, shock-capturing on a quadtree (HLLC finite volume, fine cells where the "
                "ground needs them; NOT LISFLOOD-FP)")
    if is_gpu_accq(exe):
        return ("Boann, fast on a quadtree (ACC local inertial, fine cells where the ground needs "
                "them; NOT LISFLOOD-FP)")
    if is_gpu_subfv(exe):
        return ("Boann, sub-grid finite volume (coarse HLLC with per-cell LiDAR sub-cells; "
                "NOT LISFLOOD-FP)")
    if is_gpu_subli(exe):
        return ("Boann, sub-grid local inertial NIT (coarse local inertial with per-cell LiDAR "
                "sub-cells; NOT LISFLOOD-FP)")
    if is_gpu_dg2(exe):
        return ("Boann, discontinuous Galerkin 2nd order (RKDG2 shallow water; "
                "NOT LISFLOOD-FP)")
    if is_gpu_fv2(exe):
        return ("Boann, shock-capturing 2nd order (MUSCL + SSP-RK2 HLLC finite-volume shallow "
                "water; NOT LISFLOOD-FP)")
    if is_gpu_fv(exe):
        return ("Boann, shock-capturing (HLLC finite-volume shallow water; "
                "NOT LISFLOOD-FP)")
    if exe and os.path.abspath(str(exe)).startswith(BUNDLED_DIR + os.sep):
        return "LISFLOOD-FP bundled with the plugin ({})".format(exe)
    return "LISFLOOD-FP at {}".format(exe)


def engine_label(exe):
    """A concise model name for the report "Model" row / final_model / manifest: it distinguishes
    the built-in screening engine from LISFLOOD-FP so a run can never be read as LISFLOOD-FP when
    it was not."""
    if is_builtin(exe):
        return "built-in engine (local inertial, numpy; NOT LISFLOOD-FP)"
    if is_gpu(exe):
        return "Boann, fast (ACC scheme; NOT LISFLOOD-FP)"
    if is_gpu_fvq(exe):
        return "Boann, shock-capturing on a quadtree (HLLC finite volume; NOT LISFLOOD-FP)"
    if is_gpu_accq(exe):
        return "Boann, fast on a quadtree (ACC local inertial; NOT LISFLOOD-FP)"
    if is_gpu_subfv(exe):
        return "Boann, sub-grid finite volume (coarse HLLC with LiDAR sub-cells; NOT LISFLOOD-FP)"
    if is_gpu_subli(exe):
        return ("Boann, sub-grid local inertial NIT (coarse local inertial with LiDAR sub-cells; "
                "NOT LISFLOOD-FP)")
    if is_gpu_dg2(exe):
        return "Boann, discontinuous Galerkin 2nd order (RKDG2; NOT LISFLOOD-FP)"
    if is_gpu_fv2(exe):
        return "Boann, shock-capturing 2nd order (MUSCL + SSP-RK2 HLLC finite volume; NOT LISFLOOD-FP)"
    if is_gpu_fv(exe):
        return "Boann, shock-capturing (HLLC finite volume; NOT LISFLOOD-FP)"
    return "LISFLOOD-FP"


def engine_name(exe):
    """A short noun for log lines and prose: "the built-in engine" or "LISFLOOD-FP"."""
    if is_gpu_fvq(exe):
        return "Boann (shock-capturing, quadtree)"
    if is_gpu_accq(exe):
        return "Boann (quadtree)"
    if is_gpu_dg2(exe):
        return "Boann (discontinuous Galerkin, 2nd order)"
    if is_gpu_fv2(exe):
        return "Boann (shock-capturing, 2nd order)"
    if is_gpu_fv(exe):
        return "Boann (shock-capturing)"
    if is_gpu_subfv(exe):
        return "Boann (sub-grid finite volume)"
    if is_gpu_subli(exe):
        return "Boann (sub-grid local inertial)"
    if is_gpu(exe):
        return "Boann"
    return "the built-in engine" if is_builtin(exe) else "LISFLOOD-FP"


class ModelError(RuntimeError):
    pass


class BoannDeviceError(ModelError):
    """The GPU a Boann pass ran on failed part way: the computer's fault, not the dam's."""


def _not_a_program(err):
    """True when the system refused to start a file because it is no program for it: Windows
    errors 193 ("not a valid Win32 application") and 216 ("not compatible with the version of
    Windows you're running": what a file named .exe that is no program gets, and a build for
    another kind of processor), 'Exec format error' elsewhere."""
    import errno
    return getattr(err, "winerror", None) in (193, 216) or err.errno == errno.ENOEXEC


class Cancelled(RuntimeError):
    pass


class LisfloodSettings:
    def __init__(self, exe, threads=0, manning_n=0.05, manning_grid=None,
                 arrival_depth_m=ARRIVAL_DEPTH_FT * FT, sim_time_s=6 * 3600.0, massint_s=300.0,
                 initial_tstep_s=10.0, velocity_min_depth_m=0.03, extra_par=None,
                 initial_depth=None, gauges=None, snapshot_s=None, extra_sources=None,
                 solver=SOLVER_ACC, closed_edges=(), allow_unpatched=False, theta=1.0,
                 cfl=None, limit_slopes=True, max_wall_s=0.0, rate=None, sgc=None, subgrid_r=None,
                 subgrid_upwind=False, terrain_breach=None, culverts=None, storm=None,
                 breaklines=None, boann_precision=None):
        if solver not in SOLVERS:
            raise ModelError("unknown LISFLOOD-FP solver '{}' (one of {})".format(
                solver, ", ".join(SOLVERS)))
        self.solver = solver                    # v3.4.0: "acceleration" (default) or "fv1"
        # 3.26.0: sub-grid river channels (core/sgc.Channels on this run's DEM) or None. LISFLOOD-FP
        # runs them in its own local-inertial SGC solver, so they go with ACC only.
        self.sgc = sgc
        if sgc is not None and solver != SOLVER_ACC:
            raise ModelError("sub-grid channels run with the ACC solver only (LISFLOOD-FP's SGC "
                             "model is local inertial), not {}".format(
                                 SOLVER_SHORT.get(solver, solver)))
        # 3.16.0: "limitslopes" for FV2 / MWDG2 (ignored by the other solvers)
        self.limit_slopes = bool(limit_slopes)
        # 3.15.1: ACC theta (1.0 = LISFLOOD-FP's own, nothing written) and cfl (None = nothing
        # written: the engine's own default, ACC_CFL 0.6 for Boann's ACC family since Boann 8.0.0;
        # the Runner writes cfl 0.6 for LISFLOOD-FP's ACC); STABLE_THETA / STABLE_CFL for a run
        # that lost its balance
        self.theta = float(theta)
        if not 0.0 < self.theta <= 1.0:
            raise ModelError("ACC theta must be in (0, 1], got {}".format(self.theta))
        self.cfl = None if cfl is None else float(cfl)
        if self.cfl is not None and not 0.0 < self.cfl <= 1.0:
            raise ModelError("ACC cfl must be in (0, 1], got {}".format(self.cfl))
        # 3.42.0: the sub-grid coarsening factor r (Boann's sub-grid FV and, 3.79.0, sub-grid
        # local-inertial engines only; None = their own default of 4). Written to the .par as
        # 'subgrid r' only for those engines.
        self.subgrid_r = None if subgrid_r is None else int(subgrid_r)
        if self.subgrid_r is not None and not 1 <= self.subgrid_r <= 8:
            raise ModelError("subgrid r must be 1..8, got {}".format(self.subgrid_r))
        # 3.79.0: the sub-grid local-inertial engine's upwind flux weighting (Devi & Kuiry 2024
        # Eq. 7-8), off by default; written to the .par as 'upwind' for that engine only.
        self.subgrid_upwind = bool(subgrid_upwind)
        # 3.133.0: culvert links (structures.boann_culverts specs, work CRS) for Boann's ACC
        # engine (Boann 10.6.0 'culvertfile'); written to <name>.culvert for that engine only.
        # The DEM then keeps these culverts uncut (structures.MODEL_BOANN_LINKS).
        self.culverts = list(culverts or [])
        # 3.147.0: a storm on the model grid with Boann's losses (core/storm_grid.py), or None
        self.storm = storm
        # 3.153.0: Boann breaklines [(name, (m, 3) x y crest_m)] in the work CRS
        # (core/boann_breaklines.py), written to <name>.breakline for the engines that take them
        self.breaklines = list(breaklines or [])
        # 3.189.0: "single" or "double" for a Boann engine; None = DAMSAFETY_MF_PRECISION, else
        # each solver's own (boann_precision_word)
        self.boann_precision = boann_precision
        # v3.11.0: domain edges written as closed walls ("N", "S", "E", "W") instead of free
        # outflow. The near-dam FV1 run closes the edges that face the reservoir: with FV1 a
        # free edge across ponded water brings water INTO the model (see core/refine.py).
        self.closed_edges = tuple(sorted({str(e).upper() for e in (closed_edges or ())}))
        bad = [e for e in self.closed_edges if e not in EDGE_LETTERS]
        if bad:
            raise ModelError("unknown domain edge(s) to close: {}".format(", ".join(bad)))
        self.exe = exe
        self.threads = threads
        self.manning_n = manning_n
        self.manning_grid = manning_grid
        self.arrival_depth_m = arrival_depth_m
        self.sim_time_s = sim_time_s
        self.massint_s = massint_s
        self.initial_tstep_s = initial_tstep_s
        self.velocity_min_depth_m = velocity_min_depth_m
        self.extra_par = extra_par or []
        self.initial_depth = initial_depth      # Grid of initial water depth (m) or None
        self.gauges = gauges or []              # [{"name", "xy", "direction", "width_m"}]
        self.snapshot_s = snapshot_s            # write depth snapshots this often (animation)
        # more point sources: [{"name", "xy", "t_s", "q_cms", optional "line"}], e.g. ambient
        # river flow entering the domain
        self.extra_sources = extra_sources or []
        # notch lowered into the bed (dict or None). None: the breach hydrograph is injected
        # as before. Set only when the run asked for a breach inside the terrain.
        self.terrain_breach = terrain_breach
        # Accept a LISFLOOD-FP build WITHOUT the arrival-depth patch (it ignores inittm_depth).
        # Off by default so _run() refuses such a build; on, the run proceeds with a loud warning
        # and `unpatched_used` is set, because arrival times then mark the first wetting (~1 mm)
        # rather than the arrival depth. For users who cannot build a patched LISFLOOD-FP (e.g. a
        # locked-down Mac).
        self.allow_unpatched = allow_unpatched
        self.unpatched_used = False
        # Audit P2: the wall-clock limit of this run (0 = automatic, see wall_limit_s) and this
        # computer's calibrate() rate (cell-seconds per wall second; None = unknown), which the
        # automatic limit scales from. _run fills wall_limit_used and dt_collapsed for the report.
        self.max_wall_s = float(max_wall_s or 0.0)
        self.rate = rate
        self.wall_limit_used = None
        self.dt_collapsed = None       # (t_s, tstep_s) at the first collapsed step, or None


class Envelopes:
    """Maximum depth (m), maximum speed (m/s), arrival (hr), max WSE (m) on the
    model grid, plus run statistics."""

    def __init__(self, depth, velocity, arrival_hr, wse, stats=None, notes=None, gauges=None,
                 dv=None):
        self.gauges = gauges or {}       # name -> (t_s, q_cms)
        self.depth = depth
        self.velocity = velocity
        self.arrival_hr = arrival_hr
        self.wse = wse
        self.dv = dv                     # peak depth x speed at one moment (m2/s), or None
        self.stats = stats or {}
        self.notes = notes or []


def inflow_cells(dem, inflow_xy, line=None):
    """Cells that share the breach inflow: the cells under `line` (a segment
    across the flow, about the breach width) or just the inflow cell. Spreading
    the inflow avoids an unrealistic velocity spike in a single cell."""
    cells = []
    r, c = dem.rc(*inflow_xy)
    if not dem.inside(r, c) or not dem.valid()[r, c]:
        raise ModelError("the breach inflow point is outside the DEM or on no-data")
    if line is not None:
        (x0, y0), (x1, y1) = line
        n = max(2, int(np.hypot(x1 - x0, y1 - y0) / (0.5 * dem.dx)) + 1)
        for t in np.linspace(0.0, 1.0, n):
            rr, cc = dem.rc(x0 + t * (x1 - x0), y0 + t * (y1 - y0))
            if dem.inside(rr, cc) and dem.valid()[rr, cc] and (rr, cc) not in cells:
                cells.append((rr, cc))
    if (r, c) not in cells:
        cells.append((r, c))
    return cells


def local_grid(dem):
    """The same cells with the lower-left corner at (0, 0). The default
    LISFLOOD-FP build is single precision, which resolves only 0.5 m at UTM
    northings of 5,000,000 m; local coordinates keep the boundary cells exact.
    Results are arrays, so they map straight back onto the real DEM."""
    return Grid(dem.data, 0.0, dem.ny * dem.dx, dem.dx, dem.nodata, dem.crs_wkt)


def gauge_section(center_xy, flow_dir, width_m):
    """A gauge that measures the flow along `flow_dir` (unit vector) across a
    section of `width_m` centred on `center_xy`. LISFLOOD-FP sections run along
    a grid axis: east/west gauges span north-south, north/south gauges span
    east-west. Returns a gauge dict."""
    ux, uy = flow_dir
    if abs(ux) >= abs(uy):
        direction = "E" if ux >= 0 else "W"
    else:
        direction = "N" if uy >= 0 else "S"
    return {"xy": tuple(center_xy), "direction": direction, "width_m": float(width_m)}


def _gauge_line(gx, gy, direction, width_m, nx, ny, dx):
    """One .gauge line (x, y, direction, length): the section centred on the gauge, as long as
    LISFLOOD-FP will measure. gx, gy are the centre in grid coordinates (lower-left origin).
    E/W sections run south from (x, y), N/S sections east.

    LISFLOOD-FP limits a section's cell count against the other axis (input.cpp, LoadGauges):
    an E/W section to (columns - 1 - the gauge's column), a N/S section to (rows - 1 - the
    gauge's row, counted from the top). Two things follow.
    * A section longer than the grid is across is read past the flux arrays and the discharge
      is garbage (1e297): it is clipped here, ending at least one cell short of the far edge.
    * LISFLOOD-FP keeps the first cells of a section it shortens, so a long section that
      starts at the grid's edge can end before it reaches the river and reads 0 for the whole
      run (3.20.4: Lake Delhi 2010, three of four gauges). The section is shortened here
      instead, to what LISFLOOD-FP allows, and stays centred on the gauge."""
    if direction in ("E", "W"):
        cap = max(nx - 1 - min(max(int(math.floor(gx / dx)), 0), nx - 1), 0) * dx
        half = 0.5 * min(width_m, cap)
        top = min(gy + half, (ny - 0.5) * dx)               # start inside the top row
        r0 = ny - 1 - int(math.floor(top / dx))             # LISFLOOD-FP's start row
        length = min(top - (gy - half), cap, (ny - 1 - r0) * dx)
        return gx, top, direction, max(length, 0.0)
    cap = min(max(int(math.floor(gy / dx)), 0), ny - 1) * dx
    half = 0.5 * min(width_m, cap)
    left = max(gx - half, 0.5 * dx)
    c0 = int(math.floor(left / dx))
    length = min((gx + half) - left, cap, (nx - 1 - c0) * dx)
    return left, gy, direction, max(length, 0.0)


def gauge_reach_m(gx, gy, direction, nx, ny, dx):
    """The longest section LISFLOOD-FP measures for a gauge here, in metres (see _gauge_line):
    it shrinks towards the east edge for E/W gauges and towards the south edge for N/S ones."""
    if direction in ("E", "W"):
        return max(nx - 1 - min(max(int(math.floor(gx / dx)), 0), nx - 1), 0) * dx
    return min(max(int(math.floor(gy / dx)), 0), ny - 1) * dx



def _near_line(x, y, line_xy, width_m):
    """True if (x, y) is within width_m/2 of any segment of the dam line."""
    half = width_m / 2.0
    pts = list(line_xy)
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        vx, vy = x1 - x0, y1 - y0
        L2 = vx * vx + vy * vy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((x - x0) * vx + (y - y0) * vy) / L2))
        d = ((x - (x0 + t * vx)) ** 2 + (y - (y0 + t * vy)) ** 2) ** 0.5
        if d <= half:
            return True
    return False


def raise_crest(dem, crest_xy, inflow_xy, top_m, length_m=200.0, width_m=12.0,
                line_xy=None):
    """Raise the crest to the top of dam in the model grid only.

    The dam line is burned across its length. A point and a length are only
    the fallback, and that fallback was raising one cell on a long embankment.
    Without a line, crest and inflow points that coincide give the wall no
    direction: nothing is raised (3.190.0; every cell used to count as crest).
    The source DEM is not changed.
    """
    if dem is None or top_m is None or (crest_xy is None and not line_xy):
        return 0
    use_line = line_xy is not None and len(list(line_xy)) >= 2
    vx = vy = px = py = 0.0
    half = 0.0
    if not use_line:
        vx = (inflow_xy[0] - crest_xy[0]) if inflow_xy else 0.0
        vy = (inflow_xy[1] - crest_xy[1]) if inflow_xy else 1.0
        if vx == 0 and vy == 0:
            return 0
        n = (vx * vx + vy * vy) ** 0.5 or 1.0
        px, py = -vy / n, vx / n
        vx, vy = vx / n, vy / n
        half = max(length_m, dem.dx) / 2.0
    data = dem.data
    # Evaluate the same hit test on every cell at once with numpy instead of a
    # per-cell Python double loop. x_centers()/y_centers() give the identical
    # cell-centre coordinates dem.xy(r, c) returns, and the arithmetic mirrors
    # the scalar path (and _near_line) exactly, so the raised DEM and the count
    # are byte-identical to the loop -- only faster.
    xs = dem.x_centers()[None, :]            # cell-centre x per column, shape (1, nx)
    ys = dem.y_centers()[:, None]            # cell-centre y per row, shape (ny, 1)
    if use_line:
        half_line = max(width_m, dem.dx) / 2.0
        hit = np.zeros(data.shape, dtype=bool)
        pts = list(line_xy)
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            sx, sy = x1 - x0, y1 - y0
            L2 = sx * sx + sy * sy
            if L2 == 0:
                t = 0.0
            else:
                t = np.clip(((xs - x0) * sx + (ys - y0) * sy) / L2, 0.0, 1.0)
            d = ((xs - (x0 + t * sx)) ** 2 + (ys - (y0 + t * sy)) ** 2) ** 0.5
            hit |= d <= half_line
    else:
        dx, dy = xs - crest_xy[0], ys - crest_xy[1]
        along = dx * px + dy * py
        across = np.abs(dx * vx + dy * vy)
        hit = (np.abs(along) <= half) & (across <= width_m / 2.0)
    raise_mask = hit & (data == data) & (data < top_m)
    data[raise_mask] = top_m
    return int(np.count_nonzero(raise_mask))

def breaklines_on_grid(st, dem_real, cancel=None):
    """3.154.0: the Boann breaklines of st that go into a deck on dem_real's grid: those that
    meet it (boann_breaklines.on_grid, Boann's own test, border included). Boann gives a line
    that misses the grid no crest face; since Boann 14.1.0 it stops a deck none of whose lines
    meets the grid while one lies far off it (as a file in another CRS), and warns on one whose
    lines all lie near it. The first pass's grid is small, so lines of the breaklines layer can
    miss it. Records st.breaklines_written = (lines written, lines given), None for an engine
    that takes no breaklines, and st.breakline_origin = the grid's lower-left corner (the
    deck's local 0, 0)."""
    st.breakline_origin = (dem_real.x0, dem_real.yll)
    st.breaklines_written = None
    bls = getattr(st, "breaklines", None)
    if not bls:
        return []
    from . import boann_breaklines as blmod
    if not blmod.takes(getattr(st, "exe", None)):
        return []
    on = blmod.on_grid(bls, dem_real.bounds, cancel=cancel)
    st.breaklines_written = (len(on), len(bls))
    return on


def nodata_edge_letters(dem):
    """3.167.0: the edges of `dem` whose every cell is NoData, e.g. ("W",) for a domain that runs
    past the terrain's footprint on the west. No water can cross such an edge, so write_inputs
    leaves it out of the .bci (a wall); Boann refuses a FREE line that covers no valid edge cell
    (bc9.load_boundaries), which stopped the Edenville-Sanford 30 m run at Sanford."""
    v = dem.valid()
    return tuple(e for e, cells in (("N", v[0, :]), ("S", v[-1, :]), ("E", v[:, -1]),
                                    ("W", v[:, 0])) if not cells.any())


def nodata_edges_message(st):
    """The log line for the edges write_inputs left out because they are all NoData (None when
    there are none)."""
    edges = tuple(getattr(st, "nodata_edges", ()) or ())
    if not edges:
        return None
    return ("The {} edge{} of the model domain {} no terrain (all NoData: the domain runs past the "
            "DEM), so {} written as a closed wall instead of a free boundary. Water cannot leave "
            "there; extend the DEM if the flood should.".format(
                "/".join(edges), "s" if len(edges) > 1 else "",
                "have" if len(edges) > 1 else "has", "they are" if len(edges) > 1 else "it is"))


def write_inputs(workdir, dem_real, inflow_xy, hydrograph, st, name="run", inflow_line=None,
                 cancel=None):
    if cancel is not None and cancel():
        raise Cancelled("cancelled")
    os.makedirs(workdir, exist_ok=True)
    tb = getattr(st, "terrain_breach", None)
    cells = inflow_cells(dem_real, inflow_xy, inflow_line) if tb is None else []
    dem = local_grid(dem_real)
    dem.write_asc(os.path.join(workdir, name + ".dem.asc"))
    xmin, ymin, xmax, ymax = dem.bounds
    with open(os.path.join(workdir, name + ".bci"), "w", encoding="utf-8") as f:
        for rr, cc in cells:
            px, py = dem.xy(rr, cc)
            f.write("P {:.3f} {:.3f} QVAR breach\n".format(px, py))
        closed = getattr(st, "closed_edges", ())      # a closed edge is simply not listed
        nodata_edges = nodata_edge_letters(dem)
        for edge, lo, hi in (("N", xmin, xmax), ("S", xmin, xmax),
                             ("E", ymin, ymax), ("W", ymin, ymax)):
            if edge not in closed and edge not in nodata_edges:
                f.write("{} {:.3f} {:.3f} FREE\n".format(edge, lo, hi))
    try:
        st.nodata_edges = nodata_edges
    except AttributeError:
        pass
    # QVAR at a point source is per unit width (m2/s); the code multiplies by
    # dx. Each of the n inflow cells carries 1/n of the breach outflow.
    t, q = hydrograph.resampled(30.0)      # keeps every original breakpoint
    n = len(cells)
    extra = []
    for k, src in enumerate(st.extra_sources):
        sname = "src{}".format(k + 1)
        try:
            sc = inflow_cells(dem_real, src["xy"], src.get("line"))
        except ModelError:
            raise ModelError("inflow '{}' is outside the DEM or on no-data".format(
                src.get("name", sname)))
        extra.append((sname, sc, np.asarray(src["t_s"], float), np.asarray(src["q_cms"], float)))
        with open(os.path.join(workdir, name + ".bci"), "a", encoding="utf-8") as f:
            for rr, cc in sc:
                px, py = dem.xy(rr, cc)
                f.write("P {:.3f} {:.3f} QVAR {}\n".format(px, py, sname))
    with open(os.path.join(workdir, name + ".bdy"), "w", encoding="utf-8") as f:
        if tb is None:
            f.write("breach hydrograph: m3/s / (cell size x {} inflow cells)\n".format(n))
            f.write("breach\n")
            f.write("{} seconds\n".format(len(t)))
            for tv, qv in zip(t, q):
                f.write("{:.6f} {:.4f}\n".format(qv / (dem.dx * n), tv))
        else:
            f.write("notch in the bed: no breach point source\n")
        for sname, sc, ts_, qs_ in extra:
            f.write("{}\n".format(sname))
            f.write("{} seconds\n".format(len(ts_)))
            for tv, qv in zip(ts_, qs_):
                f.write("{:.6f} {:.4f}\n".format(qv / (dem.dx * len(sc)), tv))
    lines = [
        "DEMfile {}.dem.asc".format(name),
        "resroot {}".format(name),
        "dirroot results",
        "sim_time {:.0f}".format(st.sim_time_s),
        "initial_tstep {:.3f}".format(st.initial_tstep_s),
        "massint {:.0f}".format(st.massint_s),
        "saveint {:.0f}".format(st.snapshot_s if st.snapshot_s else st.sim_time_s + 10.0),
        "bcifile {}.bci".format(name),
        "bdyfile {}.bdy".format(name),
        getattr(st, "solver", SOLVER_ACC),
    ]
    if getattr(st, "solver", SOLVER_ACC) in LIMIT_SLOPES_SOLVERS and \
            getattr(st, "limit_slopes", True):
        lines.append("limitslopes")
    lines += [
        "hazard",
        "elevoff",
        "inittm_depth {:.4f}".format(st.arrival_depth_m),
    ]
    if not st.snapshot_s:
        lines.insert(lines.index("elevoff") + 1, "depthoff")
    if getattr(st, "solver", SOLVER_ACC) == SOLVER_ACC:
        theta = float(getattr(st, "theta", 1.0) or 1.0)
        if theta < 1.0:
            lines.append("theta {:.3f}".format(theta))
        cfl = getattr(st, "cfl", None)
        if cfl is not None:
            lines.append("cfl {:.3f}".format(float(cfl)))
    # the sub-grid coarsening factor r (Boann's sub-grid FV and sub-grid local-inertial engines
    # only; empty = their own default). No other engine gets the keyword.
    sub_r = getattr(st, "subgrid_r", None)
    if sub_r is not None and (is_gpu_subfv(st.exe) or is_gpu_subli(st.exe)):
        lines.append("subgrid {}".format(int(sub_r)))
    if getattr(st, "subgrid_upwind", False) and is_gpu_subli(st.exe):
        lines.append("upwind")
    if st.manning_grid is not None:
        st.manning_grid.write_asc(os.path.join(workdir, name + ".n.asc"), fmt="%.4f")
        lines.append("manningfile {}.n.asc".format(name))
        lines.append("fpfric {:.4f}".format(st.manning_n))
    else:
        lines.append("fpfric {:.4f}".format(st.manning_n))
    sgc = getattr(st, "sgc", None)
    if sgc is not None:
        if sgc.width.shape != dem.data.shape:
            raise ModelError("the sub-grid channel grids do not match the DEM")
        if is_builtin(st.exe):
            raise ModelError("sub-grid channels need LISFLOOD-FP; the built-in engine has none")
        w_g, bank_g, bed_g = sgc.grids()
        for g, ext, fmt in ((w_g, ".sgcwidth.asc", "%.3f"), (bank_g, ".sgcbank.asc", "%.3f"),
                            (bed_g, ".sgcbed.asc", "%.3f")):
            local_grid(g).write_asc(os.path.join(workdir, name + ext), fmt=fmt)
        lines += ["SGCwidth {}.sgcwidth.asc".format(name),
                  "SGCbank {}.sgcbank.asc".format(name),
                  "SGCbed {}.sgcbed.asc".format(name),
                  "SGCn {:.4f}".format(sgc.channel_n)]
    init = None
    if st.initial_depth is not None:
        init = st.initial_depth.data
        if init.shape != dem.data.shape:
            raise ModelError("the initial depth grid does not match the DEM")
        init = np.where(np.isfinite(init), init, 0.0)
    if sgc is not None and sgc.start_depth.any():
        # the SGC start depth is measured from the channel bed: a channel that starts full adds
        # its own depth under whatever stands above the bank
        init = (init if init is not None else 0.0) + sgc.start_depth
    if init is not None:
        dem.like(init).write_asc(os.path.join(workdir, name + ".start"), fmt="%.3f")
        lines.append("startfile {}.start".format(name))
    if st.gauges:
        xmin_l, ymin_l = dem.x0, dem.yll
        with open(os.path.join(workdir, name + ".gauge"), "w", encoding="utf-8") as f:
            f.write("{}\n".format(len(st.gauges)))
            for g in st.gauges:
                gx, gy = g["xy"][0] - dem_real.x0, g["xy"][1] - dem_real.yll
                f.write("{:.3f} {:.3f} {} {:.3f}\n".format(
                    *_gauge_line(gx, gy, g["direction"], g["width_m"], dem.nx, dem.ny, dem.dx)))
        lines.append("gaugefile {}.gauge".format(name))
    lines += list(st.extra_par)
    if tb is not None:
        from .terrain_breach import write_deck
        lines.append(write_deck(workdir, name, dem, tb))
    cvs = getattr(st, "culverts", None)
    if cvs and takes_culvert_links(getattr(st, "exe", None), fv=True):  # 3.133.0 / 3.145.0 /
        # 3.153.0: links (the list is filled only when the run gives this engine links)
        from .structures import write_boann_culvert_file
        write_boann_culvert_file(os.path.join(workdir, name + ".culvert"), cvs,
                                 dem_real.x0, dem_real.yll)
        lines.append("culvertfile {}.culvert".format(name))
    if cancel is not None and cancel():
        raise Cancelled("cancelled")
    on = breaklines_on_grid(st, dem_real, cancel=cancel)  # 3.153.0: Boann breaklines
    if on:
        from . import boann_breaklines as blmod
        blmod.write(os.path.join(workdir, name + ".breakline"), on, dem_real.x0, dem_real.yll,
                    cancel=cancel)
        lines.append("breaklinefile {}.breakline".format(name))
    storm = getattr(st, "storm", None)
    if storm:                                          # 3.147.0: rain on the grid + losses
        from .storm_grid import write as write_storm
        lines += write_storm(workdir, name, storm, getattr(st, "exe", None), dem_real)
    par = os.path.join(workdir, name + ".par")
    with open(par, "w", encoding="utf-8") as f:
        f.write("# written by ND Dam Breach Runner\n")
        f.write("\n".join(lines) + "\n")
    return par


def _read_mass_rows(path):
    """Parse the LISFLOOD-FP .mass file ONCE. Returns a float ndarray of shape (n, 5) whose
    columns are [time_s, domain_vol_m3, Qin_cms, Qout_cms, interval_err_m3] (the .mass columns
    0, 5, 6, 8, 10) for every data row with >= 11 fields; an empty (0, 5) array when the file is
    missing or short. _read_mass / _read_series / late_inflow all read through this so read_results
    parses the (often multi-thousand-row) file once instead of three times."""
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            next(f)
            for line in f:
                p = line.split()
                if len(p) >= 11:
                    rows.append((float(p[0]), float(p[5]), float(p[6]),
                                 float(p[8]), float(p[10])))
    except (OSError, StopIteration, ValueError):
        pass
    return np.asarray(rows, dtype=float).reshape(-1, 5)


MASS_TAIL_BYTES = 4096      # the end of a .mass file read each progress tick (audit P4)


def read_mass_tail(path, tail_bytes=MASS_TAIL_BYTES):
    """The last COMPLETE data row of a LISFLOOD-FP .mass file while it is still being written:
    {"time_s", "tstep_s", "min_tstep_s", "steps", "vol_m3", "qin_cms"} (the .mass columns 0, 1,
    2, 3, 5, 6), or None when the file is missing, has no complete row yet, or the row cannot
    be parsed. Only the last `tail_bytes` of the file are read (seek to max(0, size - tail)),
    so the progress poll of a long run is a few kilobytes a second instead of the whole file
    (audit P4, 2026-11-07: the run loop re-parsed every row of a multi-thousand-row file every
    second). A trailing line without its newline is a partial write and is ignored; so is the
    header. _read_mass_rows still parses the whole file once at the end of the run."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            start = max(0, size - int(tail_bytes))
            f.seek(start)
            chunk = f.read()
    except (OSError, ValueError):
        return None
    if not chunk:
        return None
    text = chunk.decode("utf-8", errors="replace")
    lines = text.split("\n")
    if start > 0:
        lines = lines[1:]          # the first piece is the tail of a row cut by the seek
    if not text.endswith("\n"):
        lines = lines[:-1]         # a row still being written
    for line in reversed(lines):
        p = line.split()
        if len(p) < 7:
            continue
        try:
            return {"time_s": float(p[0]), "tstep_s": float(p[1]), "min_tstep_s": float(p[2]),
                    "steps": int(float(p[3])), "vol_m3": float(p[5]), "qin_cms": float(p[6])}
        except ValueError:
            continue               # the header, or a row the solver garbled
    return None


def _mass_summary(rows):
    """_read_mass's value from shared rows. The explicit loop reproduces the original exactly:
    sequential cum (left-to-right, not pairwise), qin_max/worst floored at 0.0 (so a negative Qin
    leaves qin_max == 0.0), last-row last_t/vol, all zeros for an empty file."""
    last_t = cum = vol = qin_max = worst = 0.0
    for t, v, qin, _qo, e in rows:
        last_t = float(t)
        vol = float(v)
        qin_max = max(qin_max, float(qin))
        e = float(e)
        cum += e
        worst = max(worst, abs(e))
    return last_t, cum, vol, qin_max, worst


def _series_cols(rows):
    """_read_series's value (time s, domain volume m3, inflow m3/s, outflow m3/s) from shared
    rows; shape-(0,) float64 arrays for an empty file, matching the old np.asarray([])."""
    return rows[:, 0], rows[:, 1], rows[:, 2], rows[:, 3]


def _read_mass(path):
    """Last time (s), cumulative volume error (m3, signed sum of the interval
    errors), last domain volume (m3), largest inflow (m3/s), largest single
    interval error (m3)."""
    return _mass_summary(_read_mass_rows(path))


def _read_series(path):
    """The mass file as arrays (time s, domain volume m3, inflow m3/s, outflow m3/s)."""
    return _series_cols(_read_mass_rows(path))


def _late_inflow(t, qi, t_end_s, tol_cms=0.5):
    """late_inflow's math on already-parsed series (so read_results needs no extra parse)."""
    if len(t) < 2:
        return 0.0, 0.0, 0.0
    late = t > t_end_s
    if not late.any():
        return 0.0, 0.0, 0.0
    tl, ql = t[late], qi[late]
    dt = np.diff(np.concatenate([[max(t_end_s, t[~late][-1] if (~late).any() else 0.0)], tl]))
    vol = float(np.sum(np.clip(ql - tol_cms, 0.0, None) * dt))
    k = int(np.argmax(ql))
    if ql[k] <= tol_cms:
        return 0.0, 0.0, 0.0
    return vol, float(ql[k]), float(tl[k])


def late_inflow(path, t_end_s, tol_cms=0.5):
    """Water that comes in through the domain edges after the hydrograph has ended, from
    the mass file. Returns (volume m3, largest inflow m3/s, time of the largest inflow s).
    Once the point source has stopped, the only inflow left is what a boundary adds, so
    anything above `tol_cms` is the boundary importing water (LISFLOOD-FP 8.1's FV1 free
    edge does this where water stands against it)."""
    t, _v, qi, _qo = _read_series(path)
    return _late_inflow(t, qi, t_end_s, tol_cms)


def _par_grid_size(par):
    """(cells, cell size m) of the DEM a .par file names (its ESRI ASCII header), or
    (None, None) when it cannot be read. Used for the automatic wall-clock limit and the
    collapsed-step threshold (audit P2); never for the hydraulics."""
    try:
        dem = None
        with open(par, encoding="utf-8", errors="replace") as f:
            for line in f:
                p = line.split()
                if len(p) >= 2 and p[0].lower() == "demfile":
                    dem = p[1]
                    break
        if not dem:
            return None, None
        path = dem if os.path.isabs(dem) else os.path.join(os.path.dirname(par), dem)
        hdr = {}
        with open(path, encoding="utf-8", errors="replace") as f:
            for _ in range(6):
                p = f.readline().split()
                if len(p) == 2:
                    hdr[p[0].lower()] = float(p[1])
        return int(hdr["ncols"]) * int(hdr["nrows"]), float(hdr["cellsize"])
    except (OSError, KeyError, ValueError):
        return None, None


def _run_builtin(workdir, par, st, progress=None, cancel=None, log=None):
    """Run core/builtin_lisflood.py in-process (the numpy local-inertial engine). Writes
    lisflood.log whose first line is the engine name, and surfaces the mass error and the
    donor-cell limiter's clipped volume so steep-terrain clipping cannot pass unnoticed."""
    from . import builtin_lisflood as bl
    t0 = time.time()
    lines = []

    def say(msg):
        lines.append(msg)
        if log:
            log(msg)

    def prog(t, sim):
        if progress:
            progress(min(100.0, 100.0 * t / sim), "built-in engine t = {:.2f} h".format(t / 3600.0))
    try:
        stats = bl.run_par(par, progress=prog, cancel=cancel, log=say)
    except bl.Cancelled:
        raise Cancelled("cancelled")
    except bl.EngineError as e:
        raise ModelError("built-in engine: {}".format(e))
    finally:
        with open(os.path.join(workdir, "lisflood.log"), "w", encoding="utf-8") as f:
            f.write(bl.NAME + "\n" + "\n".join(lines) + "\n")
    # surface the limiter loss: the donor-cell limiter keeps depth >= 0 (mass conserved) by
    # clipping outflow, which on steep terrain quietly removes conveyance; report it as a share
    # of what was injected so a reviewer sees when the screening result leaned on clipping.
    inj = float(stats.get("injected_m3") or 0.0)
    clip = float(stats.get("clipped_m3") or 0.0)
    if inj > 0 and clip > 0.01 * inj:
        say("Built-in engine: the stability limiter removed {:.3g} m3 ({:.1f}% of the {:.4g} m3 "
            "injected) on steep terrain; treat near-breach velocities and extent as "
            "screening-grade.".format(clip, 100.0 * clip / inj, inj))
    return time.time() - t0


def _run_gpu(workdir, par, st, progress=None, cancel=None, log=None):
    """Run core/metalflood in-process, on the device boann_plan names, and keep the device it ran
    on in BOANN_RUN_FILE. The scheme is chosen from st.exe: the local-inertial ACC engine, the 1st-order
    shock-capturing FV engine, the 2nd-order FV2 engine, or the 2nd-order DG2 (discontinuous
    Galerkin) engine. Writes lisflood.log whose first line is the engine name."""
    from . import metalflood as mf
    from .metalflood import backends as mfb
    t0 = time.time()
    lines = []
    exe = st.exe
    if is_gpu_fvq(exe):
        # 3.144.0: the quadtree engines are imported direct, as sub-grid FV is (below)
        from .metalflood import engine_fvq as _fvq
        runner, name, version = _fvq.run_par, _fvq.NAME, _fvq.VERSION
        tag = "Boann (shock-capturing, quadtree)"
    elif is_gpu_accq(exe):
        from .metalflood import engine_accq as _accq
        runner, name, version = _accq.run_par, _accq.NAME, _accq.VERSION
        tag = "Boann (quadtree)"
    elif is_gpu_dg2(exe):
        runner, name, version = mf.run_par_dg2, mf.DG2_NAME, mf.DG2_VERSION
        tag = "Boann (discontinuous Galerkin, 2nd order)"
    elif is_gpu_subfv(exe):
        # engine_subfv is Runner-only research, not re-exported from metalflood/__init__ (which
        # stays byte-identical with Screening, where this solver does not exist), so import direct.
        from .metalflood import engine_subfv as _subfv
        runner, name, version = _subfv.run_par, _subfv.NAME, _subfv.VERSION
        tag = "Boann (sub-grid finite volume)"
    elif is_gpu_subli(exe):
        # Runner-only as well (see sub-grid FV above), so imported direct. Boann 9.0.0: NIT.
        from .metalflood import engine_nit as _nit
        runner, name, version = _nit.run_par, _nit.NAME, _nit.VERSION
        tag = "Boann (sub-grid local inertial)"
    elif is_gpu_fv2(exe):
        runner, name, version = mf.run_par_fv2, mf.FV2_NAME, mf.FV2_VERSION
        tag = "Boann (shock-capturing, 2nd order)"
    elif is_gpu_fv(exe):
        runner, name, version = mf.run_par_fv, mf.FV_NAME, mf.FV_VERSION
        tag = "Boann (shock-capturing)"
    else:
        runner, name, version = mf.run_par, mf.NAME, mf.VERSION
        tag = "Boann"

    def say(msg):
        lines.append(msg)
        if log:
            log(msg)

    def prog(t, sim):
        if progress:
            progress(min(100.0, 100.0 * t / sim), "{} t = {:.2f} h".format(tag, t / 3600.0))
    backend = boann_word(exe)
    asked = getattr(st, "boann_precision", None)
    prec = boann_precision_word(asked, exe)
    more = {} if prec == "auto" else {"precision": prec}
    if backend == "auto" and os.environ.get("DAMSAFETY_MF_BACKEND"):
        os.environ["DAMSAFETY_MF_BACKEND"] = "auto"     # Boann reads it again, spaces and all
    # 3.154.0: Boann's breakline warnings of this run, kept beside lisflood.log for read_results
    # (a resumed run too); one from an earlier run never outlives it
    notes_path = os.path.join(workdir, BOANN_NOTES_FILE)
    for old in (notes_path, os.path.join(workdir, BOANN_RUN_FILE)):
        if os.path.exists(old):
            os.remove(old)
    wr = getattr(st, "breaklines_written", None)
    if wr and wr[0] < wr[1]:
        say("Breaklines: {} of the {} line(s) meet this pass's grid; the others are left out of "
            "its deck.".format(wr[0], wr[1]))
    try:
        stats = runner(par, progress=prog, cancel=cancel, log=say, backend=backend, **more)
        ran = boann_devices([_write_boann_run(workdir, stats)])
        if ran:
            say("{} ran on {}.".format(tag, ran[0]))
        # Boann 14.1.0 puts its breakline warnings only into the stats it returns
        bk = (stats.get("breaklines") if isinstance(stats, dict) else None) or {}
        ws = [str(w) for w in bk.get("warnings") or []]
        if ws:
            pre = boann_note_prefix(workdir)
            notes = [pre + w for w in ws] + [pre + _runner_breakline_sentence(st, " ".join(ws))]
            for n in notes:
                say(n)
            with open(notes_path, "w", encoding="utf-8") as f:
                json.dump(notes, f, indent=1)
    except mf.Cancelled:
        raise Cancelled("cancelled")
    except mf.EngineError as e:
        if _breakline_stop(st, e):
            # a short pointer first, then Boann's reason, which the batch summary (a message's
            # first 500 characters) keeps, then the Runner's whole sentence
            raise ModelError("{} Boann: {} {}".format(
                _breakline_pointer(tag), e, _runner_breakline_sentence(st, e)))
        raise ModelError("{}: {}".format(tag, e))
    except mfb.BackendError as e:
        # Boann falls back to the CPU only when 'auto' finds an Arc that cannot start or cannot
        # hold the grid; a GPU that fails part way (a driver reset, the computer's sleep) stops
        # the run, and no pass is tried again on the CPU in silence: one dam keeps one device
        kind, words = boann_plan(exe, asked)
        if kind not in ("metal", "opencl"):
            raise ModelError("{}: {}".format(tag, e))
        raise BoannDeviceError(
            "{}: the computer's device ({}) failed during the run: {}. Run it again with Resume "
            "on (it is off by default; --resume on the command line): Resume keeps the finished "
            "passes on the same device. To use the CPU instead, set the environment variable "
            "DAMSAFETY_MF_BACKEND=cpu before starting the program; the dam then starts "
            "over.".format(tag, words, e))
    finally:
        with open(os.path.join(workdir, "lisflood.log"), "w", encoding="utf-8") as f:
            f.write(boann_engine_text(name) + " " + version + "\n" + "\n".join(lines) + "\n")
    return time.time() - t0


BOANN_NOTE = "Boann breaklines"          # 3.154.0: the start of every Boann breakline note
BOANN_NOTES_FILE = "boann_breaklines.json"  # 3.154.0: a pass's notes, beside its lisflood.log


def boann_note_prefix(workdir):
    """3.154.0: the start of a Boann breakline note of the pass run in workdir: 'Boann
    breaklines (lisflood): ' for the domain passes, '(lisflood_base)' for the no-breach run. A
    later pass in the same folder replaces them (workflow.add_pass_notes)."""
    return "{} ({}): ".format(BOANN_NOTE, os.path.basename(os.path.normpath(workdir)))


def _runner_breakline_sentence(st, boann=""):
    """3.154.0: where the Runner takes a deck's breaklines from, for Boann's breakline stops and
    warnings (boann: their text), which name deck words the Runner writes again on every pass;
    the remedies in them that only a deck can take (crest_z, breakline_heights, decimetres,
    vertex z of 0) are said again for the Runner."""
    x0, y0 = getattr(st, "breakline_origin", None) or (0.0, 0.0)
    out = ("The Runner writes this pass's breakline file from layers.breaklines (the lines "
           "on its grid, in local coordinates: add {:.0f} to x, {:.0f} to y), each crest the "
           "highest ground across the line on model.breakline_dem (unit: "
           "model.breakline_dem_z; \"feet\" or \"us_feet\" for feet) or else the run's DEM "
           "(unit: dem.z_units), and writes it again every pass: fix crests there, not in the "
           "deck.".format(x0, y0))
    b = str(boann)
    if "crest_z" in b or "breakline_heights" in b:
        out += (" The deck words crest_z and breakline_heights are not Runner settings: every "
                "crest is the highest ground on that raster.")
    if "decimetres" in b:
        out += (" Heights in decimetres, centimetres or millimetres are that raster's: "
                "model.breakline_dem_z takes meters, feet or us_feet only, so convert the raster "
                "to metres.")
    if "third coordinate" in b:
        out += (" Vertex z of 0 come from that raster, not from the layer: it reads 0 under the "
                "line (a 0 fill, or a NoData value it does not declare).")
    return out


def _breakline_pointer(tag):
    """3.154.0: the start of a Boann breakline stop on the Runner, short enough that the batch
    summary (a message's first 500 characters) keeps Boann's reason after it."""
    return ("{} stopped on this pass's breaklines (the Runner takes their crests from "
            "model.breakline_dem, unit model.breakline_dem_z, else from the DEM, unit "
            "dem.z_units).".format(tag))


def _breakline_stop(st, e):
    """3.154.0: whether a Boann EngineError is a breakline stop (breakline.BreaklineError, which
    the engines raise again as EngineError) of a deck this pass gave breaklines."""
    wr = getattr(st, "breaklines_written", None)
    if not wr or not wr[0]:
        return False
    from .metalflood import breakline as mfbl
    seen, c = set(), e
    while c is not None and id(c) not in seen:
        if isinstance(c, mfbl.BreaklineError):
            return True
        seen.add(id(c))
        c = c.__cause__ or c.__context__
    return False


def _boann_notes(workdir, st):
    """3.154.0: the Boann breakline notes _run_gpu kept for the run in workdir, [] for an engine
    that takes no breaklines or a run without them."""
    p = os.path.join(workdir, BOANN_NOTES_FILE)
    if not getattr(st, "breaklines", None) or not os.path.exists(p):
        return []
    from . import boann_breaklines as blmod
    if not blmod.takes(getattr(st, "exe", None)):
        return []
    try:
        with open(p, encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return []
    return [str(n) for n in got] if isinstance(got, list) else []


def run(workdir, par, st, progress=None, cancel=None, log=None, name="run"):
    # Keep-awake runs beside the solver, not around it, so Cancel still reaches the model
    # and a missing systemd bus cannot stop the run.
    from ..damsuite.keepawake import keep_awake
    with keep_awake(engine_name(st.exe), log=log):
        return _run(workdir, par, st, progress, cancel, log, name)


def _run(workdir, par, st, progress=None, cancel=None, log=None, name="run"):
    exe = st.exe
    if is_builtin(exe):
        return _run_builtin(workdir, par, st, progress, cancel, log)
    if is_gpu_any(exe):
        return _run_gpu(workdir, par, st, progress, cancel, log)
    if not exe or not os.path.isfile(exe):
        raise ModelError("LISFLOOD-FP executable not found: {}".format(exe))
    env = dict(os.environ)
    if st.threads:
        env["OMP_NUM_THREADS"] = str(int(st.threads))
    log_path = os.path.join(workdir, "lisflood.log")
    mass = os.path.join(workdir, "results", name + ".mass")
    # audit P2: the wall-clock limit of this run (from the setting, else the estimate, else 24 h)
    # and the time step under which the solver has collapsed
    ncells, cell_m = _par_grid_size(par)
    limit_s = wall_limit_s(getattr(st, "max_wall_s", 0.0), ncells, st.sim_time_s, cell_m,
                           getattr(st, "rate", None))
    st.wall_limit_used = limit_s
    collapse_s = dt_collapse_s(cell_m, run_cfl(st)) if cell_m else None
    st.dt_collapsed = None
    if log:
        log("LISFLOOD-FP wall-clock limit for this run: {:.1f} h{}".format(
            limit_s / 3600.0, "" if getattr(st, "max_wall_s", 0.0) else " (automatic)"))
    from .wallclock import Deadline
    deadline = Deadline(limit_s, what="LISFLOOD-FP", log=log)
    t0 = time.time()
    last_dt_log = -1e9
    with open(log_path, "w", encoding="utf-8") as logf:
        try:
            proc = subprocess.Popen([exe, "-v", os.path.basename(par)], cwd=workdir, env=env,
                                    stdout=logf, stderr=subprocess.STDOUT, **NO_WINDOW)
        except OSError as e:
            if not _not_a_program(e):
                raise
            # 3.20.5: Windows says "[WinError 193] %1 is not a valid Win32 application" for a
            # file that is no program (a build for another system, a script, a download that
            # is a web page). Say which file and what is wrong with it.
            raise ModelError("LISFLOOD-FP could not be started: {} is not executable on this "
                             "computer (it is not a program this system can run: {})".format(
                                 exe, e))
        while proc.poll() is None:
            try:                        # a look each second, and at once when the run ends:
                proc.wait(timeout=1.0)  # calibrate() times a flood of a second or two
            except subprocess.TimeoutExpired:
                pass
            if cancel and cancel():
                proc.kill()
                proc.wait()
                raise Cancelled("cancelled")
            if deadline.expired():
                proc.kill()
                proc.wait()
                elapsed = deadline.elapsed()
                logf.write("\nStopped by ND Dam Breach Runner: wall-clock limit {:.0f} s "
                           "reached after {:.0f} s\n".format(limit_s, elapsed))
                raise ModelError(_wall_limit_text(limit_s, elapsed))
            row = read_mass_tail(mass) if (progress or log) else None   # the tail only (P4)
            if row is None:
                continue
            tt = row["time_s"]
            if progress:
                progress(min(100.0, 100.0 * tt / st.sim_time_s),
                         "LISFLOOD-FP t = {:.2f} h, dt {:.3g} s".format(tt / 3600.0,
                                                                       row["tstep_s"]))
            if log and time.time() - last_dt_log >= 60.0:     # the solver's own dt, once a minute
                last_dt_log = time.time()
                log("LISFLOOD-FP t = {:.2f} h: time step {:.4g} s (smallest so far {:.4g} s), "
                    "{:,} steps".format(tt / 3600.0, row["tstep_s"], row["min_tstep_s"],
                                        row["steps"]))
            if (collapse_s and st.dt_collapsed is None and row["tstep_s"] > 0
                    and row["tstep_s"] < collapse_s):
                st.dt_collapsed = (tt, row["tstep_s"])
                if log:
                    log("WARNING: LISFLOOD-FP's time step collapsed to {:.4g} s at t = {:.2f} h "
                        "(a {:g} m cell needs water over {:.0f} m deep for a step that short, "
                        "CFL {:g}): the solver is probably unstable and this run may hit its "
                        "{:.1f} h wall-clock limit. Check the volume error when it finishes; "
                        "the ACC stable settings (theta {:g}, CFL {:g}) or a coarser cell "
                        "usually cure it.".format(
                            row["tstep_s"], tt / 3600.0, cell_m, DT_COLLAPSE_DEPTH_M,
                            float(run_cfl(st) or DEFAULT_CFL), limit_s / 3600.0,
                            STABLE_THETA, STABLE_CFL))
    with open(log_path, errors="replace", encoding="utf-8") as f:
        logtxt = f.read()
    if proc.returncode != 0:
        raise ModelError("LISFLOOD-FP stopped with code {}:\n{}".format(proc.returncode,
                                                                      logtxt[-1500:]))
    if getattr(st, "sgc", None) is not None and SGC_PATCH_MARKER not in logtxt:
        raise ModelError(SGC_PATCH_MISSING_MSG)
    if patch_missing(logtxt):
        # 3.16.0: FV2 / MWDG2 are never run without the patch, whatever allow_unpatched says
        if getattr(st, "allow_unpatched", False) and \
                getattr(st, "solver", SOLVER_ACC) in (SOLVER_ACC, SOLVER_FV1):
            st.unpatched_used = True
            if log:
                log("WARNING: " + PATCH_MISSING_WARNING)
        else:
            raise ModelError(PATCH_MISSING_MSG)
    if log:
        log("LISFLOOD-FP finished in {:.1f} min".format((time.time() - t0) / 60.0))
    return time.time() - t0


def read_gauges(workdir, st, name="run"):
    """Discharge time series of the virtual gauges: {gauge name: (t_s, q_cms)}.
    The .discharge columns are in m3/s (checked against a steady inflow)."""
    path = os.path.join(workdir, "results", name + ".discharge")
    if not st.gauges or not os.path.exists(path):
        return {}
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.split()
            if len(p) == 1 + len(st.gauges):
                try:
                    rows.append([float(v) for v in p])
                except ValueError:
                    continue
    if not rows:
        return {}
    a = np.asarray(rows)
    out = {}
    for i, g in enumerate(st.gauges):
        out[g.get("name", "gauge{}".format(i + 1))] = (a[:, 0], np.clip(a[:, 1 + i], 0.0, None))
    return out


def _hydrograph_peak_cfs(hydrograph):
    """The breach inflow hydrograph's peak (cfs), or None when it has none."""
    try:
        q = float(hydrograph.peak_cfs)
    except Exception:
        return None
    return round(q, 0) if q > 0 else None


def read_results(workdir, dem, st, hydrograph, name="run"):
    res = os.path.join(workdir, "results")

    def load(ext, required=True):
        p = os.path.join(res, name + ext)
        if not os.path.exists(p):
            if required:
                raise ModelError("The flood model did not write {}".format(p))
            return None
        # audit P3 (3.16.10): the result files are read as float32. LISFLOOD-FP writes them
        # to 3 decimals (1 mm, 0.01 ft/s, 0.001 h) from its own single-precision arrays, so
        # float32 (7 significant digits: 0.0001 m at a 500 m WSE) loses nothing the file has
        # and halves the four full-domain arrays. Elevation grids stay float64 (grid.Grid).
        g = Grid.read_asc(p, dtype=RESULT_DTYPE)
        a = g.data
        a[a == RESULT_DTYPE(g.nodata)] = np.nan
        if a.shape != dem.data.shape:
            raise ModelError("{} has shape {} but the DEM is {}".format(p, a.shape,
                                                                        dem.data.shape))
        return a

    f32 = RESULT_DTYPE
    hmax = load(".max")
    vmax = load(".maxVc", required=False)
    dv = load(".maxDV", required=False)          # Boann only; missing is None, never an error
    vmax_written = vmax is not None
    dv_written = dv is not None
    arr = load(".inittm", required=False)
    wse = load(".mxe", required=False)
    notes = []
    hmax = np.where(np.isfinite(hmax), hmax, f32(0.0))
    sgc = getattr(st, "sgc", None)
    if sgc is not None:
        # 3.26.0: in a channel cell the SGC solver's depth is measured from the channel bed. The
        # Runner reports the depth ABOVE THE BANK (the ground a person or building stands on), so a
        # flood that stays inside the channel is not flooded ground; .mxe (bed-based) is not used.
        hmax = np.where(sgc.mask, np.clip(hmax - sgc.depth.astype(f32), f32(0.0), None),
                        hmax).astype(f32)
        wse = None
    # the thresholds are compared in float64 (as before 3.16.10) so a cell at exactly the
    # arrival depth is counted the same way the float64 read counted it
    hmax64 = hmax.astype(np.float64)
    wet = hmax64 >= st.arrival_depth_m - ARRIVAL_TOL_M
    if vmax is None:
        notes.append("The flood model wrote no maximum velocity (.maxVc).")
        vmax = np.full(hmax.shape, np.nan, dtype=f32)
    vmax = np.where(np.isfinite(vmax) & (hmax64 >= st.velocity_min_depth_m), vmax, f32(0.0))
    if dv is not None:
        dv = np.where(np.isfinite(dv) & (hmax64 >= st.velocity_min_depth_m), dv, f32(0.0))
    if arr is None:
        arr = np.full(hmax.shape, np.nan, dtype=f32)
    arr = np.where(np.isfinite(arr) & (arr >= 0) & wet, arr, f32(np.nan))
    if wse is None:
        # the DEM is float64: the sum is taken there and rounded once into float32
        wse = np.where(hmax > 0, dem.data + hmax64, np.nan).astype(f32)
    wse = np.where(hmax > 0, wse, f32(np.nan))
    # 3.88.0: how checkerboarded the peak surface is (not with sub-grid channels: their depth is
    # measured from the bank and the level above was rebuilt from it)
    chk_pct, chk_n, chk_rough = (None, 0, 0) if sgc is not None else checkerboard(wse, hmax)
    # 3.101.0: isolated spikes the checkerboard share is too small to see (spikes())
    n_spk, spk = (0, []) if sgc is not None else spikes(
        wse, hmax, bci_sources(os.path.join(workdir, name + ".bci"), dem))
    mass_rows = _read_mass_rows(os.path.join(res, name + ".mass"))   # parse the .mass file once
    last_t, verr, vol, qin_max, worst = _mass_summary(mass_rows)
    tb = getattr(st, "terrain_breach", None)
    if tb is not None:
        # the reservoir is already on the grid; the routed hydrograph was not injected
        injected = float(tb.get("pool_volume_m3") or 0.0)
    else:
        injected = hydrograph.volume_until(last_t) or hydrograph.volume_m3
    injected += sum(source_volume(src, last_t) for src in st.extra_sources)
    stats = {
        "cells": int(dem.data.size), "cell_size_m": dem.dx,
        "sim_time_hr": round(last_t / 3600.0, 2),
        "max_depth_ft": round(float(np.nanmax(hmax64)) / FT, 2),
        "max_velocity_fps": round(float(np.nanmax(vmax)) / FT, 2),
        "flooded_acres": round(float((hmax64 >= st.arrival_depth_m).sum()) * dem.dx ** 2
                               / ACRE, 1),
        "peak_inflow_cfs": round(qin_max / CFS, 0),
        # 3.13.2 (DWR-4031 toe10m): peak_inflow_cfs is the largest Qin at the .mass output
        # samples (every massint s), which can miss a short breach peak (1,570 against
        # the hydrograph's 1,696 cfs); the report gives the hydrograph peak as the inflow.
        # A notch in the bed injects nothing: the routed peak is reported separately.
        "peak_inflow_input_cfs": (None if tb is not None else _hydrograph_peak_cfs(hydrograph)),
        "massint_s": float(st.massint_s),
        "max_volume_error_pct": round(100.0 * abs(verr) / injected, 3) if injected else None,
        "worst_interval_error_pct": round(100.0 * worst / injected, 3) if injected else None,
        "injected_acft": round(injected / ACFT, 2),
        "in_domain_acft": round(vol / ACFT, 2),
        "initial_water_acft": 0.0,
        "velocity_written": vmax_written,
        "dv_written": dv_written,
        "solver": SOLVER_SHORT.get(getattr(st, "solver", SOLVER_ACC), getattr(st, "solver", "")),
        "acc_theta": getattr(st, "theta", 1.0) if st.solver == SOLVER_ACC else None,
        # 3.114.0: the CFL the run used, also when the engine took its own default (ACC_CFL;
        # was None then); acc_cfl_default says it was not written into the .par by the user
        "acc_cfl": run_cfl(st),
        "acc_cfl_default": (getattr(st, "cfl", None) is None and run_cfl(st) is not None),
        "checkerboard_pct": chk_pct, "checkerboard_cells": chk_n,
        "checkerboard_rough_cells": chk_rough,
        # 3.101.0: [x, y, jump ft] of the largest spikes, on the DEM's coordinates
        "spike_cells": n_spk,
        "spikes": [[round(dem.xy(r, c)[0], 1), round(dem.xy(r, c)[1], 1), round(j / FT, 2)]
                   for r, c, j in spk],
    }
    if tb is not None:
        from .terrain_breach import read_pool
        pool = read_pool(os.path.join(res, name + ".pool"))
        routed = tb.get("_routed_peak_cfs")
        stats["routed_peak_cfs_not_injected"] = None if not routed else round(float(routed), 0)
        stats["terrain_breach_pool_acft"] = round(float(tb.get("pool_volume_m3") or 0.0) / ACFT, 2)
        if pool is not None:
            stats["terrain_breach_peak_cfs"] = round(pool["peak_outflow_cms"] / CFS, 0)
            stats["terrain_breach_time_to_empty_hr"] = (
                None if pool["time_to_empty_s"] is None else round(pool["time_to_empty_s"] / 3600.0, 3))
    if st.initial_depth is not None:
        init_d = st.initial_depth.data
        stats["initial_water_acft"] = round(float(np.nansum(np.where(np.isfinite(init_d),
                                            init_d, 0.0))) * dem.dx ** 2 / ACFT, 2)
    if sgc is not None:
        stats["sgc"] = dict(sgc.info)
        stats["initial_water_acft"] = round(stats["initial_water_acft"]
                                            + sgc.start_volume_m3() / ACFT, 2)
        stats["sgc_capacity_acft"] = round(sgc.capacity_m3() / ACFT, 2)
        if st.gauges:
            # LISFLOOD-FP's flow sections (CalcVirtualGauge) sum the floodplain fluxes only; the
            # flow inside a sub-grid channel is not in them (Lake Delhi 2010: 18,800 cfs at a
            # bridge whose neighbours read 43,000)
            notes.append("With sub-grid channels, LISFLOOD-FP's flow sections (gauges) count only "
                         "the flow over the floodplain, not the flow inside the channels: the gauge "
                         "discharges are low and should not be used. Depths, water levels, "
                         "velocities and arrival times are not affected.")
    # v3.11.0: what the model holds against what was put in. A free FV1 edge can import water
    # (it grew to 6.5e10 m3 against 9.7e6 m3 injected at Elm River Dam 1); the near-dam refine
    # checks these before it merges anything. Only meaningful without ambient sources.
    t_ser, v_ser, qi_ser, qo_ser = _series_cols(mass_rows)
    if injected and len(v_ser):
        stats["max_domain_volume_ratio"] = round(float(v_ser.max()) / injected, 3)
    # H08: water that left the model through its downstream edges (LISFLOOD-FP Qout). The
    # domain-extension loop only tests how DEEP the water is on each edge; a wide, shallow sheet
    # can carry a large share of the breach volume out while every edge stays under the depth
    # tolerance, so the flood area and consequences are understated. Reported here and flagged
    # in workflow.run_dam. Negative Qout is boundary inflow (late_boundary_inflow_*).
    if len(qo_ser) and len(t_ser) == len(qo_ser):
        trap = getattr(np, "trapezoid", None) or np.trapz
        out_vol = float(trap(np.clip(qo_ser, 0.0, None), t_ser))
        stats["boundary_outflow_acft"] = round(out_vol / ACFT, 2)
        if injected:
            stats["boundary_outflow_pct"] = round(100.0 * out_vol / injected, 2)
    if not st.extra_sources:
        lv, lq, lt = _late_inflow(t_ser, qi_ser, float(hydrograph.duration_s))
        stats["late_boundary_inflow_acft"] = round(lv / ACFT, 2)
        stats["late_boundary_inflow_max_cfs"] = round(lq / CFS, 1)
        stats["late_boundary_inflow_pct"] = round(100.0 * lv / injected, 2) if injected else None
        if injected and lv > 0.02 * injected:
            notes.append(
                "Water came IN through the domain edges after the breach hydrograph ended "
                "({:,.0f} ac-ft, {:.1f}% of the {:,.0f} ac-ft injected; largest inflow {:,.0f} "
                "cfs at {:.1f} h). The edge is bringing water into the model, so the volumes "
                "and depths are not reliable. Close that edge or use the ACC solver.".format(
                    lv / ACFT, 100.0 * lv / injected,
                    injected / ACFT, lq / CFS, lt / 3600.0))
    try:                    # v3.10.27 (#91): reporting only
        from . import report_metrics
        stats.update(report_metrics.pass_stats(dem, hmax, vmax))
    except Exception:       # noqa: BLE001
        pass
    if stats["max_volume_error_pct"] and stats["max_volume_error_pct"] > 1.0:
        notes.append("The flood model's mass-balance error is {}% of the injected volume (limit "
                     "1%); try a smaller cell size or initial time step.".format(
                         stats["max_volume_error_pct"]))
    notes += [n for n in _boann_notes(workdir, st) if n not in notes]   # 3.154.0
    if getattr(st, "breaklines_written", None):
        stats["breaklines_written"] = list(st.breaklines_written)        # 3.154.0
    if is_gpu_any(getattr(st, "exe", None)):
        stats.update(boann_run_record(workdir))      # the device this pass ran on
    return Envelopes(dem.like(hmax, nodata=np.nan, dtype=f32), dem.like(vmax, nodata=np.nan, dtype=f32),
                     dem.like(arr, nodata=np.nan, dtype=f32), dem.like(wse, nodata=np.nan, dtype=f32),
                     stats, notes, read_gauges(workdir, st, name),
                     dem.like(dv, nodata=np.nan, dtype=f32) if dv is not None else None)


def source_volume(src, t_end):
    """Volume (m3) a constant or time-varying extra source adds up to t_end."""
    t = np.asarray(src["t_s"], float)
    q = np.asarray(src["q_cms"], float)
    tt = np.unique(np.concatenate([t[t < t_end], [min(t_end, t[-1])]]))
    qq = np.interp(tt, t, q)
    return float(np.sum(0.5 * (qq[1:] + qq[:-1]) * np.diff(tt))) if len(tt) > 1 else 0.0


def snapshot_files(workdir, name="run"):
    """Depth snapshots LISFLOOD-FP wrote (saveint): [(index, path)] in time order.
    File k holds the depth at k x saveint seconds."""
    res = os.path.join(workdir, "results")
    out = []
    if not os.path.isdir(res):
        return out
    pre = name + "-"
    for fn in os.listdir(res):
        if fn.startswith(pre) and fn.endswith(".wd"):
            try:
                out.append((int(fn[len(pre):-3]), os.path.join(res, fn)))
            except ValueError:
                continue
    return sorted(out)


def collect_snapshots(workdir, st, out_path, name="run", step=1, remove=True):
    """Pack the depth snapshots into one compressed .npz (float32, metres, NaN
    dry) with their times and delete the text files. Returns (times_s, path) or
    (None, None) when there are none."""
    files = snapshot_files(workdir, name)
    if not files or not st.snapshot_s:
        return None, None
    arrays, times = [], []
    for k, (idx, p) in enumerate(files):
        if k % max(1, int(step)) == 0:
            g = Grid.read_asc(p)
            a = g.data.astype(np.float32)
            a[(a == g.nodata) | (a <= 0.0)] = np.nan
            arrays.append(a)
            times.append(idx * st.snapshot_s)
        if remove:
            for ext in (".wd", ".Vx", ".Vy", ".Qx", ".Qy", ".elev", ".Vc", ".Hz"):
                try:
                    os.remove(p[:-3] + ext)
                except OSError:
                    pass
    np.savez_compressed(out_path, times_s=np.asarray(times), depth=np.stack(arrays))
    return np.asarray(times), out_path


def check_lisflood(exe, workdir, solver=SOLVER_ACC, sgc=False):
    """Run a 2 km synthetic channel for 20 minutes. Returns a dict with 'ok',
    'patched' (arrival-depth keyword honoured), 'velocity' (a maximum velocity was written) and
    'message'. 3.16.0: `solver` checks that solver (workflow.run_dam does before an FV2 / MWDG2
    run). 3.26.0: `sgc` runs it with sub-grid channels (full at the start), which also needs
    the SGC part of the patch (SGC_PATCH_MARKER in the log)."""
    from .breach import Hydrograph
    why = cuda_only_solver_problem(exe, solver)
    if why:
        return {"ok": False, "patched": False, "velocity": False, "message": why}
    os.makedirs(workdir, exist_ok=True)
    nr, nc, dx = 20, 100, 20.0
    X, Y = np.meshgrid((np.arange(nc) + 0.5) * dx, (np.arange(nr) + 0.5) * dx)
    z = 100.0 - 0.002 * X + 0.02 * np.abs(Y - nr * dx / 2)
    dem = Grid(z[::-1], 0.0, nr * dx, dx)
    hy = Hydrograph(np.array([0.0, 600.0, 1200.0]), np.array([30.0, 30.0, 0.0]), "test")
    chans = None
    if sgc:
        from . import sgc as sgcmod
        chans = sgcmod.build(dem, inflow_rc=dem.rc(30.0, nr * dx / 2 + 5), upstream_km2=50.0,
                             start="full")
    st = LisfloodSettings(exe, arrival_depth_m=0.3, sim_time_s=1200.0, massint_s=60.0,
                          initial_tstep_s=1.0, solver=solver, sgc=chans)
    try:
        par = write_inputs(workdir, dem, (30.0, nr * dx / 2 + 5), hy, st)
        run(workdir, par, st)
        env = read_results(workdir, dem, st, hy)
    except Exception as e:  # report, don't raise
        if sgc and SGC_PATCH_MISSING_MSG in str(e):
            return {"ok": True, "patched": False, "velocity": False, "message": str(e)}
        return {"ok": False, "patched": False, "velocity": False, "message": str(e)}
    p_init = os.path.join(workdir, "results", "run.inittm")
    if not os.path.exists(p_init):
        return {"ok": True, "patched": False, "velocity": bool(env.stats.get("velocity_written")),
                "message": "{} ran {} but wrote no arrival time.".format(
                    describe_exe(exe), SOLVER_SHORT.get(solver, solver))}
    raw = Grid.read_asc(p_init).data
    raw_wet = int((raw >= 0).sum())
    thr_wet = int(np.isfinite(env.arrival_hr.data).sum())
    # Patched: arrival is recorded only where the depth passed 0.3 m. Unpatched:
    # it is recorded wherever there was any water, which is far more cells.
    deep = int((env.depth.data >= 0.3 - ARRIVAL_TOL_M).sum())
    patched = raw_wet <= 1.03 * deep + 3
    who = ("The built-in engine" if is_builtin(exe)
           else "Boann (shock-capturing, quadtree)" if is_gpu_fvq(exe)
           else "Boann (quadtree)" if is_gpu_accq(exe)
           else "Boann (discontinuous Galerkin, 2nd order)" if is_gpu_dg2(exe)
           else "Boann (sub-grid finite volume)" if is_gpu_subfv(exe)
           else "Boann (sub-grid local inertial)" if is_gpu_subli(exe)
           else "Boann (shock-capturing, 2nd order)" if is_gpu_fv2(exe)
           else "Boann (shock-capturing)" if is_gpu_fv(exe)
           else "Boann" if is_gpu(exe) else "LISFLOOD-FP")
    msg = ("{} ran: {} cells reached 0.3 m.".format(who, thr_wet))
    on = "; ".join(boann_devices([env.stats]))         # the device it did run on
    if is_builtin(exe):
        msg += (" This is the built-in numpy screening engine (local inertial), NOT LISFLOOD-FP; "
                "its results are preliminary estimates.")
    if is_gpu(exe):
        msg += (" This is Boann (LISFLOOD-FP 8.3's ACC scheme on {}), NOT LISFLOOD-FP "
                "itself.".format(on))
    if is_gpu_fv(exe):
        msg += (" This is Boann, shock-capturing (HLLC finite-volume shallow water on "
                "{}), NOT LISFLOOD-FP itself.".format(on))
    if is_gpu_fv2(exe):
        msg += (" This is Boann, shock-capturing 2nd order (MUSCL + SSP-RK2 HLLC finite-volume "
                "shallow water on {}), NOT LISFLOOD-FP itself.".format(on))
    if is_gpu_dg2(exe):
        msg += (" This is Boann, discontinuous Galerkin 2nd order (RKDG2 shallow water on "
                "{}), NOT LISFLOOD-FP itself.".format(on))
    if is_gpu_subfv(exe):
        msg += (" This is Boann, sub-grid finite volume (coarse HLLC with per-cell LiDAR sub-cells "
                "on {}), NOT LISFLOOD-FP itself.".format(on))
    if is_gpu_subli(exe):
        msg += (" This is Boann, sub-grid local inertial NIT (coarse local inertial with per-cell "
                "LiDAR sub-cells on {}), NOT LISFLOOD-FP itself.".format(on))
    if is_gpu_quadtree(exe):
        msg += (" This is Boann, {} on a block quadtree (fine cells where the ground needs them, "
                "coarser cells elsewhere, on {}), NOT LISFLOOD-FP itself.".format(
                    "shock-capturing HLLC" if is_gpu_fvq(exe) else "ACC local inertial",
                    on))
    if not patched and not is_inprocess(exe):
        msg += (" The arrival-depth patch is NOT active (arrival time will be the first "
                "wetting, about 1 mm). Rebuild with scripts/build_lisflood_linux.sh on Linux or "
                "scripts/build_lisflood_macos.sh on macOS (both apply scripts/patch_lisflood.py).")
    return {"ok": True, "patched": patched, "velocity": bool(env.stats.get("velocity_written")),
            "message": msg}


RATES = {}       # audit P2: calibrate() rates of this session at CAL_CELL_M, by executable path
CAL_CELL_M = 10.0                # the cell size that known_rate() and wall_limit_s() mean


def known_rate(exe):
    """The calibrate() rate measured in this session for `exe` (cell-seconds per wall second at
    CAL_CELL_M, whatever cell size the test flood had), or None. workflow.run_dam uses it for the automatic wall-clock limit when the run settings
    carry no lisflood_rate (the Estimate tool or the wizard ran the test flood)."""
    if not exe:
        return None
    return RATES.get(os.path.abspath(str(exe)))


def calibrate(exe, workdir, threads=0, cell_m=10.0, sim_s=1800.0, boann_precision=None):
    """Time a synthetic breach flood to measure this computer's LISFLOOD-FP
    speed. Returns cell-seconds of simulation per wall second at `cell_m`
    (steps scale with 1/cell size), or None when it could not run. A Boann engine is timed in
    `boann_precision` (as RunSettings.boann_precision) and says why when it cannot run (ModelError)."""
    import time
    from .breach import Hydrograph
    os.makedirs(workdir, exist_ok=True)
    nr, nc = 160, 400
    X, Y = np.meshgrid((np.arange(nc) + 0.5) * cell_m, (np.arange(nr) + 0.5) * cell_m)
    z = 100.0 - 0.001 * X + 0.004 * np.abs(Y - nr * cell_m / 2)
    dem = Grid(z[::-1], 0.0, nr * cell_m, cell_m)
    hy = Hydrograph(np.array([0.0, 600.0, sim_s]), np.array([300.0, 300.0, 0.0]), "calibration")
    st = LisfloodSettings(exe, threads=threads, arrival_depth_m=0.3, sim_time_s=sim_s,
                          massint_s=300.0, boann_precision=boann_precision)
    try:
        par = write_inputs(workdir, dem, (40.0, nr * cell_m / 2 + 5), hy, st)
        t0 = time.time()
        run(workdir, par, st)
        dt = time.time() - t0
    except ModelError:
        if is_gpu_any(exe):
            raise
        return None
    except Exception:
        return None
    rate = nr * nc * sim_s / max(dt, 1e-3)
    if exe:
        # the time step grows with the cell, so the same computer shows twice the rate at 20 m
        RATES[os.path.abspath(str(exe))] = rate * CAL_CELL_M / cell_m
    return rate
