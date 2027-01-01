"""HEC-RAS 2D as a Runner engine (design: docs/HEC-RAS_2D_engine_plan.md, PR #68).

OFF BY DEFAULT. Nothing here runs unless the caller asks for it; the LISFLOOD-FP and ANUGA
paths never import this module.

    detect()          what is installed: the Wine prefix with Windows HEC-RAS 6.6, the
                      RasMapperLib driver programs, the official Linux RasUnsteady, h5py
    write_project()   hecras_model.build_model() + (default) the run's breach hydrograph as a
                      2D flow-hydrograph boundary at the run's inflow point (the same forcing
                      LISFLOOD-FP and ANUGA get), to the end of the simulation, with the
                      reservoir dry and no breach in the plan (see "Inflow modes" below)
    preprocess()      terrain HDF; Ras.exe -c pass 1 (the geometry HDF with the 2D mesh);
                      terrain association and 2D property tables (RasMapperLib drivers under
                      Wine); Ras.exe -c pass 2, stopped as soon as the .b##/.x##/.p##.tmp.hdf
                      run inputs exist. Each step's output is checked.
    compute()         the official Linux RasUnsteady on those inputs -> <name>.p01.hdf
    results()         the .p01.hdf maxima on the Runner grid as the workflow's final arrays
                      (SI: m, m/s, hours after breach initiation; NaN where dry)
    write_results()   those arrays under workflow.FINAL_NAMES (ft, ft/s, h) so ND Dam Hazard
                      reads the same files as after a LISFLOOD-FP or ANUGA run

First real dam (Absaraka DWR-2801, TIER 2, 2026-10-18, on c232f65 with the step order now in
preprocess() and Min Courant 0.45): 64,090 computation points (65,739 cells in the results),
100 ft cells, 40 h, ~27 min on 1 core. RasUnsteady: volume error 2.7 ac-ft (0.17 %), max cell
water-surface error 2.27 ft at Downstream cell 6495. That cell is an ordinary interior 100 x
100 ft cell (not a small or boundary cell): ~2,060 ft inside the perimeter, ~7,900 ft from the
inflow BC and ~37,000 ft from the normal-depth outflow, on a sharp terrain step (cell minimum
1020.2 ft, neighbours 1027-1028.6 ft), at the wetting front ~5.1 h in, max depth ~4 ft. Only 10
cells exceed 0.5 ft. No numerics were changed for it; finer cells or breaklines along such
steps are the usual HEC-RAS remedy if it matters.

Linux chain (proven on HEC's Muncie example, 2026-10-16, max WSE within 0.009 ft of HEC's):
Windows HEC-RAS 6.6 installed in a 64-bit Wine prefix with .NET 4.8; `Ras.exe /regserver`
and `RegAsm /codebase RasMapperLib.dll` done once; the VB6 OCXs from the installer
registered; the driver programs terrain.exe, mesh.exe and drv.exe (sources in
tools/hecras_wine/) built and copied INTO the HEC-RAS folder, next to its GDAL.

TERMS AND CONDITIONS (TCU): Ras.exe shows HEC's TCU dialog and Wine does not keep the
acceptance. This module never clicks it. Accepting it is the user's decision; a user who has
accepted it can point NDBREACH_HECRAS_TCU_HOOK at their own script (for example one that
clicks "I agree" with xdotool), which preprocess() starts next to Ras.exe and names in the
log. Without it, Ras.exe waits on the dialog. preprocess() stops it at the wall-clock limit
only when NDBREACH_HECRAS_TIMEOUT_S is set, with a message saying so; with no limit (the
default since Runner 3.10.48) it waits for ever. For unattended batches, set the hook or a
limit.

Settings (environment variables, or the `env` dict of each function):
    NDBREACH_HECRAS_WINEPREFIX   the Wine prefix (required on Linux)
    NDBREACH_HECRAS_WINDOWS_DIR  HEC-RAS folder inside it (default <prefix>/drive_c/HEC/RAS66)
    NDBREACH_HECRAS_LINUX_DIR    the unzipped Linux_RAS_v66 folder (bin/, libs/)
    NDBREACH_HECRAS_DISPLAY      X display for Wine (default :77; an Xvfb is NOT started here)
    NDBREACH_HECRAS_TCU_HOOK     optional, see above
    NDBREACH_HECRAS_TIMEOUT_S    wall-clock limit in s. Unset, empty or 0 (the default since
                                 Runner 3.10.48): in an interactive run the RasUnsteady
                                 compute has NO limit and runs until it finishes (it was
                                 max(2 h, 3 x the estimate) capped at 48 h), and so does each
                                 Wine preprocess step (no 1800 s cap either: NO limit
                                 anywhere; a waiting Wine dialog then waits for ever, see
                                 NDBREACH_HECRAS_TCU_HOOK). audit R6 (3.16.7): an UNATTENDED
                                 run (the batch tool, the ndbreach CLI batch, the chain) uses
                                 BATCH_TIMEOUT_S (12 h) per compute and per preprocess step
                                 instead, so one stuck dam cannot hold a queue for ever;
                                 'none' / 'off' / 'no' / 'unlimited' removes that limit too.
                                 A positive number limits the compute AND each preprocess
                                 step to it. Anything else (text, negative) is ignored with
                                 a note in the log. The limit is on the WALL clock
                                 (core/wallclock.py): a paused / forked VM counts, a clock
                                 stepped back never makes it fire early
    NDBREACH_HECRAS_KILL_GRACE_S seconds between SIGTERM and SIGKILL when a step times out
                                 (default 60); the timeout is in run.log and run_report.json
                                 ('hecras_timeout') before anything is stopped
    NDBREACH_HECRAS_OMP_STACKSIZE  OpenMP worker-thread stack for RasUnsteady (Runner
                                 3.10.75): KMP_STACKSIZE and OMP_STACKSIZE get this value
                                 (default 1g) unless already set in the environment;
                                 'off' leaves both unset (see omp_stack_env)
    NDBREACH_HECRAS_INFLOW_MODE  'auto' (default), 'hydrograph' or 'breach' (see write_project)
    NDBREACH_HECRAS_BASE_FLOW_CFS  base flow of the inflow hydrograph (default 0, see below)
    NDBREACH_HECRAS_TAIL         'recession' (default) or 'hold' (see inflow_series)
    NDBREACH_HECRAS_BASE_FLOW_CFS also takes a share of the breach peak, e.g. '1%' (3.148.0,
                                 HEC TD-39: about 1 % of the peak, never over 10 %)
    NDBREACH_HECRAS_BREACH_CHECK  on: a hydrograph-mode build also writes the breach model
                                 (HEC-RAS computes the breach itself from the full pool) in
                                 <model folder>/breach_check, to compare HEC-RAS's breach peak
                                 with the plugin's (3.148.0, HEC TD-39; default off)

Inflow modes (write_project):
  auto        (the default) 'hydrograph' when the run has a usable inflow point (the run's,
              or one walked downstream by build_model); otherwise 'breach', with the reason
              in run_report.json 'hecras_inflow' (status 'fallback_breach'), a logged warning
              and a sentence in the run report and the EAP preview. 'hydrograph' and 'breach'
              set explicitly are strict: 'hydrograph' without an inflow point fails.
  hydrograph  the run's breach hydrograph is a 2D flow-hydrograph BC at the run's inflow point
              (the forcing LISFLOOD-FP and ANUGA get). The plan has NO breach and the
              reservoir storage area starts DRY (the lowest elevation of its storage curve)
              with no lateral inflow: the reservoir water is already in the hydrograph, so a
              full pool would only be a second copy of it (any base flow into it, or any
              downstream water above the crest, would spill over the weir and be counted
              twice). The dam stays as the weir; water can only reach the dry storage area if
              the 2D water surface rises above the dam crest.
  breach      build_model's own dam-breach model: the pool at the run's starting level, the
              breach on the SA/2D connection with the run's breach parameters and trigger
              (hecras_model.breach_block); no inflow BC.
"""
import datetime
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time

import numpy as np

try:                                   # POSIX only: the RasUnsteady stack limit (3.10.75)
    import resource
except ImportError:                    # pragma: no cover - Windows
    resource = None

from . import atomicio, hecras, wallclock
from .units import ARRIVAL_DEPTH_FT

ENV_PREFIX = "NDBREACH_HECRAS_WINEPREFIX"
ENV_WINDIR = "NDBREACH_HECRAS_WINDOWS_DIR"
ENV_LINUX = "NDBREACH_HECRAS_LINUX_DIR"
ENV_DISPLAY = "NDBREACH_HECRAS_DISPLAY"
ENV_TCU = "NDBREACH_HECRAS_TCU_HOOK"
ENV_TIMEOUT = "NDBREACH_HECRAS_TIMEOUT_S"
# audit R6 (2026-11-07): the wall-clock limit of an UNATTENDED HEC-RAS run (ndbreach:batch, the
# CLI batch, the chain's Runner stage and Windows launcher) when NDBREACH_HECRAS_TIMEOUT_S gives
# none: 12 h per RasUnsteady compute and per Wine preprocess step. The longest calibrated
# compute (DWR-3161, 68,949 cells, 32 h) is about 3 h; an unattended queue with no limit
# stalled for ever on one dam (a Wine TCU dialog, a diverged solver). An interactive single run
# keeps 'no limit unless set' (3.10.48).
BATCH_TIMEOUT_S = 12 * 3600.0
DRIVERS = ("terrain.exe", "mesh.exe", "drv.exe")
WINDOWS_DEFAULT_SUB = os.path.join("drive_c", "HEC", "RAS66")
INFLOW_BC_NAME = "Breach Inflow"
INFLOW_BC_HALF_FT = 150.0          # half-length of the inflow BC line across the flow
INFLOW_BC_SLOPE = 0.001            # energy slope HEC-RAS distributes the inflow with
ENV_MODE = "NDBREACH_HECRAS_INFLOW_MODE"
ENV_BASE = "NDBREACH_HECRAS_BASE_FLOW_CFS"
ENV_TAIL = "NDBREACH_HECRAS_TAIL"
ENV_BREACH_CHECK = "NDBREACH_HECRAS_BREACH_CHECK"
BREACH_CHECK_DIR = "breach_check"
BASE_FLOW_MAX_FRAC = 0.10          # TD-39: never above 10 % of the peak
INFLOW_MODES = ("auto", "hydrograph", "breach")
MODE_AUTO = "auto"
TAILS = ("recession", "hold")
HDF_NAME = "{name}.p01.hdf"


class HecRasEngineError(RuntimeError):
    """A clear, user-facing failure of the HEC-RAS 2D engine."""


class HecRasTimeout(HecRasEngineError):
    """RasUnsteady ran out of time. .info: what was recorded (timeout, wall and monotonic
    elapsed, clock jumps, how it was stopped, the partial results HDF); it is also in
    linux_run/timeout.json, run.log and (run_stage) run_report.json 'hecras_timeout'."""

    def __init__(self, msg, info=None):
        super().__init__(msg)
        self.info = info or {}


def _env(env):
    return os.environ if env is None else env


NO_LIMIT_WORDS = ("none", "off", "no", "unlimited")


def timeout_setting(env=None, default=None):
    """NDBREACH_HECRAS_TIMEOUT_S read once: (seconds or None, note). None = no explicit limit:
    the variable is unset, empty, 0 (also '0.0', 'none', 'off') or not a positive number; the
    note then says which, and an invalid value is named so the log shows it was ignored.

    audit R6 (2026-11-07) `default`: the limit an unattended run uses when the variable gives
    none (BATCH_TIMEOUT_S from the batch / chain / CLI batch; None = no limit, the interactive
    rule). Only the words 'none' / 'off' / 'no' / 'unlimited' remove it: unset, empty, 0 and
    an invalid value all fall back to the default, and the note says so."""
    raw = _env(env).get(ENV_TIMEOUT)
    txt = "" if raw is None else str(raw).strip()
    if not txt:
        return _default(default, "{} unset".format(ENV_TIMEOUT))
    if txt.lower() in NO_LIMIT_WORDS:
        return None, "{}={} (no limit)".format(ENV_TIMEOUT, txt)
    try:
        v = float(txt)
    except ValueError:
        return _default(default, "{}={!r} is not a number; ignored".format(ENV_TIMEOUT, txt))
    if v != v or v in (float("inf"),):
        return _default(default, "{}={!r} ignored".format(ENV_TIMEOUT, txt))
    if v == 0:
        return _default(default, "{}=0".format(ENV_TIMEOUT))
    if v < 0:
        return _default(default, "{}={!r} is negative; ignored".format(ENV_TIMEOUT, txt))
    return v, "{}={:g}".format(ENV_TIMEOUT, v)


def _default(default, why):
    """(default limit, note) when NDBREACH_HECRAS_TIMEOUT_S gives none (audit R6)."""
    if default is None:
        return None, why + " (no limit)"
    return float(default), ("{}; unattended default {} - set {} to change it, '{}' for no "
                            "limit".format(why, _hm(default), ENV_TIMEOUT, NO_LIMIT_WORDS[0]))


def unattended_default(unattended):
    """The `default` for timeout_setting(): BATCH_TIMEOUT_S for an unattended run (the batch
    tool, the CLI batch, the chain), None (no limit unless set) for an interactive one."""
    return BATCH_TIMEOUT_S if unattended else None


def _timeout(env, default=None):
    """Each Wine preprocess step's wall-clock limit: the explicit NDBREACH_HECRAS_TIMEOUT_S,
    else `default` (audit R6: BATCH_TIMEOUT_S unattended), else None = no limit (3.10.48; it
    was 1800 s)."""
    return timeout_setting(env, default)[0]


def _timeout_override(env):
    """NDBREACH_HECRAS_TIMEOUT_S as seconds, or None when unset / not a positive number."""
    return timeout_setting(env)[0]


# ---------------------------------------------------------------------------- compute time
# RasUnsteady wall time ~ COMPUTE_K_S x cells x simulated seconds / base computation interval
# (one core, SWE-ELM, adaptive Courant step; the base interval stands for the step HEC-RAS
# starts from and halves/doubles around). Calibrated 2026-10-18 on this box (1 core):
#   DWR-3161  68,949 cells, 32 h, 3 s base step: 65 % in 7,200 s -> ~11,100 s  k = 4.2e-6
#   Absaraka  64,090 cells, 40 h, 6 s base step: ~21 min (1,260 s)             k = 0.8e-6
# k is the slower of the two (a wet, flat tailwater keeps the adaptive step small). The
# estimate is logged; since 3.10.48 it is NOT a limit: without NDBREACH_HECRAS_TIMEOUT_S the
# compute runs until it finishes. (3.10.17-3.10.47 stopped it at COMPUTE_SAFETY x the
# estimate, at least 2 h, at most 48 h, which killed long runs; the constants stay for the
# message a timeout prints and for old reports.)
# The time step itself is never coarsened here: the adaptive Courant step governs.
COMPUTE_K_S = 4.2e-6
COMPUTE_SAFETY = 3.0
COMPUTE_MIN_S = 2 * 3600.0          # no longer applied (3.10.48)
COMPUTE_MAX_S = 48 * 3600.0         # no longer applied (3.10.48)


def compute_estimate_s(cells, sim_hours, base_dt_s, k=COMPUTE_K_S):
    """Estimated RasUnsteady wall time (s): k x cells x sim seconds / base step."""
    return float(k) * float(cells) * float(sim_hours) * 3600.0 / max(float(base_dt_s), 1e-3)


def compute_timeout(cells, sim_hours, base_dt_s, env=None, default=None):
    """(timeout_s or None, estimate_s or None, how). The timeout is NDBREACH_HECRAS_TIMEOUT_S
    when it is a positive number; otherwise `default` (audit R6: BATCH_TIMEOUT_S for an
    unattended run), otherwise None = no wall-clock limit (3.10.48: unset, empty, 0 or an
    invalid value; `how` says which). The estimate is only for the log."""
    est = (compute_estimate_s(cells, sim_hours, base_dt_s)
           if cells and sim_hours and base_dt_s else None)
    ov, note = timeout_setting(env, default)
    return ov, est, limit_how(ov, note)


def limit_how(timeout, note):
    """The 'how' text of a limit for the log and limit_record(): 'no limit: ...', '... (explicit
    limit)' or, audit R6, 'unattended batch default: ...'."""
    if timeout is None:
        return "no limit: " + note
    if "unattended default" in note:
        return "unattended batch default: " + note
    return "{} (explicit limit)".format(note)


def limit_text(timeout):
    """'none' or 'N s (x.x h)' for logs and reports."""
    return "none" if timeout is None else _hm(timeout)


def within_text(timeout, word="within"):
    """'within N s' / 'with no time limit' for messages about a step that may have no limit
    (3.10.54: timeout=None since 3.10.48; '{:.0f}'.format(None) raised a TypeError that hid
    the real failure, run queue c4_hecras_v2e_gmsh_r)."""
    if timeout is None:
        return "with no time limit"
    try:
        return "{} {:.0f} s".format(word, float(timeout))
    except (TypeError, ValueError):
        return "{} {} s".format(word, timeout)


def limit_record(timeout, est, how):
    """run_report.json / hecras_stage.json 'hecras_time_limit' (3.10.48)."""
    return {"limit_s": timeout, "limit": limit_text(timeout), "how": how,
            "estimate_s": round(est, 1) if est else None,
            "applies_to": "the RasUnsteady compute and each Wine preprocess step"}


def _interval_s(label):
    """'3SEC' / '1MIN' / '1HOUR' -> seconds, or None."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(SEC|MIN|HOUR|DAY)", str(label or "").upper())
    if not m:
        return None
    return float(m.group(1)) * {"SEC": 1, "MIN": 60, "HOUR": 3600, "DAY": 86400}[m.group(2)]


def plan_timing(project_dir, name, plan="01"):
    """{'cells', 'sim_hours', 'base_dt_s'} of a project's plan (None for what is unknown):
    the plan's Simulation Date and Computation Interval, the 2D cells of its geometry HDF
    (else hecras_engine.json 'cells')."""
    out = {"cells": None, "sim_hours": None, "base_dt_s": None}
    geom = "01"
    try:
        with open(os.path.join(project_dir, "{}.p{}".format(name, plan)), encoding="ascii",
                  errors="replace") as f:
            txt = f.read()
    except OSError:
        txt = ""
    for line in txt.splitlines():
        k, _, v = line.partition("=")
        if k == "Computation Interval":
            out["base_dt_s"] = _interval_s(v)
        elif k == "Simulation Date":
            f_ = [x.strip() for x in v.split(",")]
            try:
                a = datetime.datetime.strptime(f_[0] + f_[1].zfill(4), "%d%b%Y%H%M")
                b = datetime.datetime.strptime(f_[2] + f_[3].zfill(4), "%d%b%Y%H%M")
                out["sim_hours"] = (b - a).total_seconds() / 3600.0
            except (ValueError, IndexError):
                pass
        elif k == "Geom File":
            geom = v.strip().lstrip("gG") or geom
    st = geometry_hdf_state(os.path.join(project_dir, "{}.g{}.hdf".format(name, geom)))
    if st["cells"] > 0:
        out["cells"] = int(st["cells"])
        return out
    # no h5py / no HDF: the geometry text's 'Storage Area 2D Points=' (summed over 2D areas)
    n = 0
    try:
        with open(os.path.join(project_dir, "{}.g{}".format(name, geom)), encoding="ascii",
                  errors="replace") as f:
            for line in f:
                if line.startswith("Storage Area 2D Points="):
                    try:
                        n += int(line.split("=", 1)[1].strip() or 0)
                    except ValueError:
                        pass
    except OSError:
        pass
    if n > 0:
        out["cells"] = n
        return out
    try:
        with open(os.path.join(project_dir, "hecras_engine.json"), encoding="utf-8") as f:
            out["cells"] = json.load(f).get("cells")
    except (OSError, ValueError):
        pass
    return out


_SIMTIME = re.compile(r"^\s*SIMTIME=\s*([0-9.Ee+-]+)\s*$", re.M)


def last_simtime_hr(text):
    """The last 'SIMTIME=' (hours into the simulation) RasUnsteady printed, or None."""
    m = None
    for m in _SIMTIME.finditer(text or ""):
        pass
    try:
        return float(m.group(1)) if m else None
    except ValueError:
        return None


def _hm(sec):
    """'N s (x.x h)'; 'no limit' for None (3.10.54: never a TypeError in an error path)."""
    if sec is None:
        return "no limit"
    return "{:.0f} s ({:.1f} h)".format(sec, sec / 3600.0)


def compute_timeout_message(timeout, elapsed, text, sim_hours, estimate=None):
    """The error when RasUnsteady ran out of time: % done and the timeout that would do."""
    t = last_simtime_hr(text)
    frac = (t / sim_hours) if (t is not None and sim_hours) else None
    msg = "Linux RasUnsteady did not finish in {}".format(_hm(timeout))
    if frac and frac > 0:
        need = elapsed / frac
        sug = int(math.ceil(1.25 * need / 900.0) * 900)        # 25 % margin, 15 min steps
        msg += (": it reached {:.2f} h of the {:g} h simulation ({:.0f} % done), so it needs "
                "about {} in all. Set {}={} (or more) and re-run.".format(
                    t, sim_hours, 100 * frac, _hm(need), ENV_TIMEOUT, sug))
    else:
        msg += (" and printed no simulation time (stuck before the unsteady computations?); "
                "see run.log.")
    if estimate:
        msg += " (Estimate before the run: {}.)".format(_hm(estimate))
    return msg


# detect
def detect(env=None, platform=None, isfile=os.path.isfile, isdir=os.path.isdir,
           which=shutil.which):
    """What the HEC-RAS 2D engine can use here. Returns a dict:
    available (bool), platform, wine, prefix, windows_dir, ras_exe, drivers {name: path or ''},
    linux_dir, rasunsteady, h5py (bool), missing [text], reason (text; '' when available)."""
    e = _env(env)
    plat = platform or sys.platform
    out = {"platform": plat, "wine": "", "prefix": "", "windows_dir": "", "ras_exe": "",
           "drivers": {}, "linux_dir": "", "rasunsteady": "", "h5py": False, "missing": []}
    miss = out["missing"]
    try:
        import h5py  # noqa: F401
        out["h5py"] = True
    except ImportError:
        miss.append("h5py in this Python (pip install h5py) - needed to read the results")
    if plat.startswith("win"):
        miss.append("native Windows runs are not wired yet (planned); use the Linux chain "
                    "or the HEC-RAS export tool")
    elif plat == "darwin":
        miss.append("HEC-RAS has no macOS build; use the HEC-RAS export tool")
    else:
        out["wine"] = which("wine") or ""
        if not out["wine"]:
            miss.append("wine (64-bit) on PATH")
        elif not which("wineserver"):
            # M19: wineserver ships with Wine; name it up front, not on the first compile.
            miss.append("wineserver on PATH (part of the Wine install)")
        prefix = (e.get(ENV_PREFIX) or "").strip()
        if not prefix or not isdir(prefix):
            miss.append("{} = a Wine prefix with Windows HEC-RAS 6.6".format(ENV_PREFIX))
        else:
            out["prefix"] = prefix
        wdir = (e.get(ENV_WINDIR) or "").strip() or (
            os.path.join(prefix, WINDOWS_DEFAULT_SUB) if prefix else "")
        if wdir and isfile(os.path.join(wdir, "Ras.exe")):
            out["windows_dir"] = wdir
            out["ras_exe"] = os.path.join(wdir, "Ras.exe")
        else:
            miss.append("Ras.exe in {} ({})".format(wdir or "<prefix>/" + WINDOWS_DEFAULT_SUB,
                                                    ENV_WINDIR))
        for d in DRIVERS:
            p = os.path.join(wdir, d) if wdir else ""
            out["drivers"][d] = p if (p and isfile(p)) else ""
            if not out["drivers"][d]:
                miss.append("{} in the HEC-RAS folder (build it from tools/hecras_wine/)".format(d))
        ldir = (e.get(ENV_LINUX) or "").strip()
        exe = os.path.join(ldir, "bin", "RasUnsteady") if ldir else ""
        if exe and isfile(exe):
            out["linux_dir"], out["rasunsteady"] = ldir, exe
        else:
            miss.append("{} = the unzipped HEC-RAS 6.6 Linux folder (bin/RasUnsteady)"
                        .format(ENV_LINUX))
    out["available"] = not miss
    out["reason"] = "" if not miss else "HEC-RAS 2D is not available: " + "; ".join(miss) + "."
    return out


def require(env=None, **kw):
    d = detect(env, **kw)
    if not d["available"]:
        raise HecRasEngineError(d["reason"] + " Nothing was run.")
    return d


# project writer
def inflow_bc_line(xy, direction, half=INFLOW_BC_HALF_FT):
    """A short straight BC line through `xy` across the flow `direction` (any length)."""
    d = np.asarray(direction, dtype=float)
    n = float(np.hypot(*d))
    if not n:
        raise HecRasEngineError("no flow direction at the inflow point")
    px, py = -d[1] / n, d[0] / n
    x, y = float(xy[0]), float(xy[1])
    return [(x - px * half, y - py * half), (x + px * half, y + py * half)]


def inflow_bc_geometry_lines(line, area, num, lines_xy, name32, name16):
    """The geometry (.g01) lines of the inflow BC line, in build_model's own format."""
    mid = ((line[0][0] + line[-1][0]) / 2.0, (line[0][1] + line[-1][1]) / 2.0)
    return (["BC Line Name=" + name32(INFLOW_BC_NAME), "BC Line Storage Area=" + name16(area),
             "BC Line Start Position= {} , {} ".format(num(line[0][0], 4), num(line[0][1], 4)),
             "BC Line Middle Position= {} , {} ".format(num(mid[0], 4), num(mid[1], 4)),
             "BC Line End Position= {} , {} ".format(num(line[-1][0], 4), num(line[-1][1], 4)),
             "BC Line Arc= {} ".format(len(line))] + lines_xy(line, 2) +
            ["BC Line Text Position= {} , {} ".format(num(mid[0], 4), num(mid[1], 4))])


def add_inflow_to_geometry(text, bc_lines, cr="\r\n"):
    """Inserts the BC line block before the geometry's closing 'LCMann Time=' lines."""
    key = cr + "LCMann Time="
    i = text.find(key)
    if i < 0:
        raise HecRasEngineError("geometry text has no 'LCMann Time=' line")
    return text[:i] + cr + cr.join(bc_lines) + text[i:]


def inflow_unsteady_lines(area, interval, values, lines8, name16, name32,
                          slope=INFLOW_BC_SLOPE):
    blank16, blank8 = " " * 16, " " * 8
    return (["Boundary Location={},{},{},{},{},{},{},{}".format(
        blank16, blank16, blank8, blank8, blank16, name16(area), blank16, name32(INFLOW_BC_NAME)),
        "Interval=" + interval, "Flow Hydrograph= {} ".format(len(values))] + lines8(values) +
        ["Flow Hydrograph Slope= {} ".format(slope), "DSS Path=", "Use DSS=False",
         "Use Fixed Start Time=False", "Fixed Start Date/Time=,", "Is Critical Boundary=False",
         "Critical Boundary Flow="])


def add_inflow_to_unsteady(text, bc_lines, hold_wse=None, cr="\r\n"):
    """Appends the flow-hydrograph BC; with `hold_wse`, sets the reservoir's initial level
    to it (the weir crest) so the storage area adds nothing and the hydrograph is the only
    breach flow."""
    lines = text.split(cr)
    if lines and lines[-1] == "":
        lines = lines[:-1]
    if hold_wse is not None:
        for k, l in enumerate(lines):
            if l.startswith("Initial Storage Elev="):
                name = l.split("=", 1)[1].split(",")[0]
                lines[k] = "Initial Storage Elev={},{}".format(name, _num3(hold_wse))
    i = next((k for k, l in enumerate(lines) if l.startswith("Met Point Raster Parameters")
              or l.startswith("Precipitation Mode")), len(lines))
    return cr.join(lines[:i] + bc_lines + lines[i:]) + cr


def _num3(v):
    s = "{:.3f}".format(float(v)).rstrip("0").rstrip(".")
    return s or "0"


def drop_breach_from_plan(text, cr="\r\n"):
    """Removes the 'Breach Loc=' ... block so the dam does not breach in the hydrograph mode
    (the breach is in the inflow hydrograph)."""
    lines = text.split(cr)
    i = next((k for k, l in enumerate(lines) if l.startswith("Breach Loc=")), None)
    if i is None:
        return text
    return cr.join(lines[:i]) + cr


def hydrograph_series(hy, units_flow, dt_min=hecras.DEFAULT_STEP_MIN):
    """(interval label, values in project flow units) of the Runner's breach hydrograph,
    on the record only (no extension; see inflow_series)."""
    from .units import CFS
    _t_hr, q_cfs, _info = hecras.resample_hydrograph(hy, dt_min)
    return hecras.ras_interval_label(dt_min), [round(units_flow(float(v) * CFS), 2)
                                               for v in q_cfs]


class _Record:
    def __init__(self, t_s, q_cms, t_ref_s=0.0):
        self.t_s, self.q_cms, self.t_ref_s = t_s, q_cms, t_ref_s


def extended_record(hy, sim_hours, base_flow_cfs=0.0, tail="recession"):
    """The breach hydrograph from time 0 to the end of the simulation (sim_hours), never
    stepping to zero. The record's trailing zero (the Runner ends its hydrograph when the
    reservoir is empty: Absaraka 250 -> 0 cfs at 2.47 h) is dropped and, after the last
    positive value q_last at t_last:
      'recession' (default)  q_last decays to the base flow at the record's own recession
                             rate (k from the falling limb: q halves as it did before t_last),
                             then the base flow is held; adds little volume.
      'hold'                 the base flow is held, or q_last when no base flow is set (adds
                             q_last x the remaining time: Absaraka ~300 cfs x 37.5 h = ~930
                             ac-ft, more than half the breach volume - use it knowingly).
    Every value is at least the base flow. Returns (record, info)."""
    from .units import CFS
    if tail not in TAILS:
        raise HecRasEngineError("tail must be one of " + ", ".join(TAILS))
    base = max(float(base_flow_cfs or 0.0), 0.0) * CFS
    t = np.asarray(hy.t_s, dtype=float)
    q = np.clip(np.asarray(hy.q_cms, dtype=float), 0.0, None)
    end_s = float(sim_hours) * 3600.0
    pos = np.nonzero(q > 0)[0]
    if not len(pos):
        raise HecRasEngineError("the breach hydrograph has no flow")
    il = int(pos[-1])
    t_last, q_last = float(t[il]), float(q[il])
    t, q = t[:il + 1], q[:il + 1]
    ip = int(np.argmax(q))
    k = None
    if tail == "recession" and il > ip:
        # the recession rate over the last halving of the falling limb
        j = ip
        for jj in range(il - 1, ip - 1, -1):
            if q[jj] >= 2.0 * q_last:
                j = jj
                break
        if t_last > t[j] and q[j] > q_last:
            k = math.log(q[j] / q_last) / (t_last - t[j])
    if tail == "recession" and not (k and k > 0):
        k = math.log(2.0) / max(t_last - float(t[ip]), 600.0)
    hold = base if (tail == "recession" or base > 0) else q_last
    if end_s > t_last:
        dt = 60.0
        tt = t_last + np.arange(1, int(math.ceil((end_s - t_last) / dt)) + 1) * dt
        tt[-1] = max(tt[-1], end_s)
        if tail == "recession" and q_last > hold:
            qq = hold + (q_last - hold) * np.exp(-k * (tt - t_last))
        else:
            qq = np.full(len(tt), hold)
        t, q = np.concatenate([t, tt]), np.concatenate([q, qq])
    q = np.maximum(q, base)
    rec = _Record(t, q, float(getattr(hy, "t_ref_s", 0.0) or 0.0))
    vol = (lambda tt_, qq_: float(np.trapezoid(qq_, tt_)) if hasattr(np, "trapezoid")
           else float(np.trapz(qq_, tt_)))
    v0 = vol(np.asarray(hy.t_s, float), np.clip(np.asarray(hy.q_cms, float), 0, None))
    from .units import ACFT
    info = {"tail": tail, "base_flow_cfs": base / CFS, "record_end_hr": t_last / 3600.0,
            "last_flow_cfs": q_last / CFS, "held_cfs": hold / CFS,
            "recession_per_hr": (k * 3600.0 if (tail == "recession" and k) else None),
            "volume_record_acft": v0 / ACFT, "volume_extended_acft": vol(t, q) / ACFT}
    return rec, info


def inflow_series(hy, units_flow, sim_hours, dt_min=hecras.DEFAULT_STEP_MIN, base_flow_cfs=0.0,
                  tail="recession"):
    """(interval label, values in project flow units, info): the breach hydrograph on the
    HEC-RAS data interval from the simulation start to its end - exactly
    sim_hours * 60 / dt_min + 1 values - with the tail of extended_record()."""
    from .units import CFS
    lab = hecras.ras_interval_label(dt_min)
    if lab is None:
        raise HecRasEngineError("{:g} min is not a HEC-RAS data interval".format(dt_min))
    rec, info = extended_record(hy, sim_hours, base_flow_cfs, tail)
    _t_hr, q_cfs, rinfo = hecras.resample_hydrograph(rec, dt_min)
    n = int(round(float(sim_hours) * 60.0 / float(dt_min))) + 1
    q_cfs = np.asarray(q_cfs, float)[:n]
    if len(q_cfs) < n:
        q_cfs = np.concatenate([q_cfs, np.full(n - len(q_cfs), q_cfs[-1])])
    info.update({"interval": lab, "n": n, "dt_min": float(dt_min),
                 "sim_hours": float(sim_hours), "end_hr": (n - 1) * float(dt_min) / 60.0,
                 "volume_exported_acft": rinfo["volume_exported_acft"],
                 "first_cfs": float(q_cfs[0]), "final_cfs": float(q_cfs[-1])})
    return lab, [round(units_flow(float(v) * CFS), 2) for v in q_cfs], info


def _mode(inflow_mode, env):
    m = (inflow_mode or (_env(env).get(ENV_MODE) or "").strip().lower() or MODE_AUTO)
    if m not in INFLOW_MODES:
        raise HecRasEngineError("inflow_mode must be 'auto', 'hydrograph' or 'breach' (got "
                                "{!r}; {})".format(m, ENV_MODE))
    return m


def _float_env(env, key, default):
    v = (_env(env).get(key) or "").strip()
    if not v:
        return default
    try:
        return float(v)
    except ValueError:
        raise HecRasEngineError("{}={!r} is not a number".format(key, v))


def inflow_missing_message(status):
    """TIER 2 fix: why hydrograph mode has no inflow point: none recorded, or the run's point
    was rejected and none valid was found downstream."""
    st = status or {}
    if st.get("status") == "rejected":
        xy = st.get("run_xy")
        msg = "the run's inflow point (run_report.json 'inflow_point'{}) was rejected: {}".format(
            ", {:.1f}, {:.1f}".format(*xy) if xy else "", st.get("why") or "not usable")
        if st.get("searched_ft"):
            msg += ("; no point at least a quarter of the dam height below the top of dam was "
                    "found within {:,.0f} ft downstream along the flow path or the DEM's "
                    "steepest descent".format(st["searched_ft"]))
            if st.get("lowest_ground_ft") is not None:
                msg += (" (it must be at most {:.1f} ft; the lowest ground found off the "
                        "embankment is {:.1f} ft, {:,.0f} ft downstream)".format(
                            st.get("need_ground_ft") or float("nan"), st["lowest_ground_ft"],
                            st.get("lowest_at_ft") or 0.0))
        if st.get("search_error"):
            msg += " (search failed: {})".format(st["search_error"])
        if st.get("side_problems"):
            msg += ("; CHECK THE DAM POINT: the point and the run's flow line disagree ({})"
                    .format("; ".join(st["side_problems"])))
        return msg + ". Check the dam point, or use inflow_mode='breach'."
    return ("the run has no inflow point (run_report.json 'inflow_point'); "
            "use inflow_mode='breach'")


def fallback_sentence(status):
    """The report sentence for an 'auto' run that fell back to the breach model."""
    st = status or {}
    head = "HEC-RAS modeled the breach at the dam (no inflow hydrograph) because "
    if st.get("searched_ft"):
        drop = st.get("need_drop_ft")
        msg = head + "no inflow point {}was found within {:,.0f} ft downstream".format(
            "at least {:.1f} ft below the top of dam ".format(drop) if drop is not None else
            "low enough below the top of dam ", st["searched_ft"])
        if st.get("lowest_ground_ft") is not None:
            msg += " (lowest ground {:.1f} ft at {:,.0f} ft)".format(
                st["lowest_ground_ft"], st.get("lowest_at_ft") or 0.0)
        return msg + "."
    if st.get("status") == "missing" or not st:
        return head + "the run recorded no inflow point."
    return head + "the run's inflow point was rejected ({}).".format(st.get("why") or
                                                                    "not usable")


def side_conflict_message(status):
    st = status or {}
    return ("inflow mode 'auto' did not fall back to the breach model: the run's inflow "
            "point{} looks like a dam-point / downstream-side problem ({}). Check the dam "
            "point (and the DWR dam line) and re-run the Runner (3.10.18 keeps the inflow on "
            "the downstream side), or set {}=breach to model the breach at the dam anyway."
            .format(" ({:.1f}, {:.1f})".format(*st["run_xy"]) if st.get("run_xy") else "",
                    "; ".join(st.get("side_problems") or []), ENV_MODE))


def _record_side_conflict(dam_folder, status):
    rp = os.path.join(dam_folder, hecras.MODEL_FOLDER, hecras.RUN_REPORT_JSON)
    try:
        with open(rp, encoding="utf-8") as f:
            r = json.load(f)
        r["hecras_inflow"] = dict(r.get("hecras_inflow") or {}, status="side_conflict",
                                  side_problems=status.get("side_problems"),
                                  note=side_conflict_message(status))
        tmp = rp + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(r, f, indent=2, default=str)
        os.replace(tmp, rp)
    except (OSError, ValueError):
        pass


def _record_fallback(dam_folder, status, sentence, reason, blocked=None):
    """run_report.json 'hecras_inflow' -> status 'fallback_breach' (keeps the search record:
    the original status, the reason and the lowest ground found), or 'fallback_blocked' with
    the site-check problems (`blocked`) when the breach model failed them."""
    rp = os.path.join(dam_folder, hecras.MODEL_FOLDER, hecras.RUN_REPORT_JSON)
    rec = dict(status or {})
    rec.update(status="fallback_breach", fallback_from=(status or {}).get("status", "missing"),
               reason=reason, note=sentence, inflow_mode="breach", inflow_mode_requested="auto")
    if blocked:
        rec.update(status="fallback_blocked", inflow_mode=None, site_problems=list(blocked),
                   note=sentence + " The breach model failed the site checks, so no HEC-RAS "
                   "model was built.")
    try:
        with open(rp, encoding="utf-8") as f:
            r = json.load(f)
        r["hecras_inflow"] = dict(r.get("hecras_inflow") or {}, **rec)
        tmp = rp + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(r, f, indent=2, default=str)
        os.replace(tmp, rp)
    except (OSError, ValueError):
        pass
    return rec


def write_project(dam_folder, out_folder=None, options=None, inflow_mode=None,
                  build=None, load=None, log=None, env=None, base_flow_cfs=None, tail=None):
    """Builds the HEC-RAS project of a finished run (hecras_model.build_model). inflow_mode
    (default NDBREACH_HECRAS_INFLOW_MODE, else 'auto'): see the module docstring. 'auto' is
    'hydrograph' when there is an inflow point, else 'breach' (res['inflow_fallback']).
    'hydrograph' forces the 2D area with the run's breach hydrograph at the run's inflow
    point from the simulation start to its end (inflow_series), with a dry reservoir and no
    breach; 'breach' keeps build_model's storage area + SA/2D breach unchanged. Returns
    build_model's dict plus 'inflow_mode' and 'inflow_bc'."""
    from . import hecras_model as hm
    import copy
    build = build or hm.build_model
    load = load or hecras.load_run
    log = log or (lambda m: None)
    inflow_mode = _mode(inflow_mode, env)
    if base_flow_cfs is None:
        base_flow_cfs = _env(env).get(ENV_BASE)
        if base_flow_cfs is not None and not str(base_flow_cfs).strip():
            base_flow_cfs = None
    if base_flow_cfs is None:
        base_flow_cfs = (options or {}).get("base_flow_cfs") or 0.0
    tail = (tail or (_env(env).get(ENV_TAIL) or "").strip().lower() or "recession")
    if tail not in TAILS:
        raise HecRasEngineError("tail must be 'recession' or 'hold' (got {!r}; {})".format(
            tail, ENV_TAIL))
    # the site checks guard the breach model; the hydrograph plan (and 'auto' until it knows it
    # needs the breach model) builds with them as notes, see hecras_model.SITE_SCOPES
    bopts = dict(options or {})
    if inflow_mode in ("hydrograph", MODE_AUTO):
        bopts["site_scope"] = "hydrograph"
    res = build(dam_folder, out_folder, options=bopts, log=log)
    res["inflow_mode_requested"] = inflow_mode
    res["inflow_fallback"] = None
    if inflow_mode == MODE_AUTO:
        if res["info"].get("inflow_xy_model") is None:
            st = res["info"].get("inflow_status") or {}
            if st.get("side_problems"):
                # not a quiet fallback: the run's inflow point is on the wrong side of the dam
                # or far from it, so the dam point or the downstream side is probably wrong
                _record_side_conflict(dam_folder, st)
                msg = side_conflict_message(st)
                log("ERROR: " + msg)
                raise HecRasEngineError(msg)
            sentence = fallback_sentence(st)
            reason = inflow_missing_message(st).split(". Check the dam point")[0].split(
                "; use inflow_mode")[0]
            # the breach model, with the site checks that guard it
            bopts["site_scope"] = "breach"
            try:
                res = dict(build(dam_folder, out_folder, options=bopts, log=log),
                           inflow_mode_requested=MODE_AUTO, inflow_fallback=None)
            except hm.HecRasSiteError as e:
                _record_fallback(dam_folder, st, sentence, reason, blocked=e.problems)
                log("ERROR: inflow mode 'auto' found no inflow point ({}) and fell back to the "
                    "breach model, which fails the site checks; no HEC-RAS model was "
                    "built.".format(reason))
                raise
            res["inflow_fallback"] = _record_fallback(dam_folder, st, sentence, reason)
            log("WARNING: " + sentence + " Reason: " + reason + ".")
            rd = (res.get("paths") or {}).get("readme")
            if rd and os.path.exists(rd):
                with open(rd, "a", encoding="utf-8") as f:
                    f.write("\n- **Inflow mode 'auto' fell back to the breach model.** {} "
                            "Reason: {}.\n".format(sentence, reason))
            inflow_mode = "breach"
        else:
            inflow_mode = "hydrograph"
    res["inflow_mode"] = inflow_mode
    res["inflow_bc"] = None
    sp = (res["info"].get("inflow_status") or {}).get("side_problems")
    if sp and inflow_mode == "breach":
        log("WARNING: CHECK THE DAM POINT: the run's inflow point and its flow line disagree "
            "({}); the breach model at the dam was asked for explicitly.".format("; ".join(sp)))
    if inflow_mode == "breach":
        b = res["model"].breach or {}
        log("HEC-RAS inflow: dam breach in the plan ({} connection, trigger water surface "
            "{}); the reservoir starts at {}.".format(
                "2D-to-2D" if getattr(res["model"], "reservoir_mode", "") == "2d" else "SA/2D",
                b.get("trigger_wse"), res["model"].initial_wse))
        _write_engine_json(res, inflow_mode, None, None)
        return res
    m, info, paths = res["model"], res["info"], res["paths"]
    xy = info.get("inflow_xy_model")
    if xy is None:
        raise HecRasEngineError(inflow_missing_message(info.get("inflow_status")))
    a, b = np.asarray(m.conn_line[0], float), np.asarray(m.conn_line[-1], float)
    along = b - a
    direction = np.asarray(xy, float) - (a + b) / 2.0       # dam -> inflow, downstream
    if float(np.hypot(*direction)) < 1e-6:
        direction = np.array([-along[1], along[0]])
    line = inflow_bc_line(xy, direction)
    hy = load(dam_folder)[0]
    base_flow_cfs, base_how = base_flow_value(base_flow_cfs, hy)
    if base_how:
        log("HEC-RAS inflow base flow: " + base_how)
    interval, vals, sinfo = inflow_series(hy, m.units.flow, m.sim_hours,
                                          base_flow_cfs=base_flow_cfs, tail=tail)
    with open(paths["g01"], encoding="ascii", newline="") as f:
        g = f.read()
    g = add_inflow_to_geometry(g, inflow_bc_geometry_lines(line, hm.AREA_NAME, hm.num,
                                                           hm.lines_xy, hm.name32, hm.name16))
    # the reservoir: dry, no lateral inflow (its water is in the hydrograph)
    dry = copy.copy(m)
    dry_wse = (min(e for e, _ in m.elev_volume) if m.elev_volume else
               (min(e for _, e in m.weir) if m.weir else m.initial_wse))
    dry.initial_wse = dry_wse
    dry.inflow, dry.base_flow = None, 0.0
    u = hm.unsteady_text(dry)
    u = add_inflow_to_unsteady(u, inflow_unsteady_lines(hm.AREA_NAME, interval, vals, hm.lines8,
                                                        hm.name16, hm.name32))
    with open(paths["p01"], encoding="ascii", newline="") as f:
        p = f.read()
    p = drop_breach_from_plan(p)
    for k, t in (("g01", g), ("u01", u), ("p01", p)):
        with open(paths[k], "w", encoding="ascii", newline="") as f:
            f.write(t)
    res["inflow_bc"] = {"line": [list(map(float, q)) for q in line], "interval": interval,
                        "n": len(vals), "peak": max(vals) if vals else 0.0,
                        "t_ref_hr": float(getattr(hy, "t_ref_s", 0.0) or 0.0) / 3600.0,
                        "reservoir_initial_wse": dry_wse, "series": sinfo}
    _write_engine_json(res, inflow_mode, res["inflow_bc"], info)
    log("HEC-RAS inflow: breach hydrograph ({} values at {}, 0 to {:g} h; after the record "
        "({:.2f} h) '{}' tail to {:.1f} cfs; volume {:.1f} ac-ft vs the record's {:.1f}) on a "
        "BC line at the run's inflow point; the reservoir starts dry ({:.2f}) and the plan has "
        "no breach.".format(len(vals), interval, sinfo["end_hr"], sinfo["record_end_hr"], tail,
                            sinfo["final_cfs"], sinfo["volume_exported_acft"],
                            sinfo["volume_record_acft"], dry_wse))
    _readme_hydrograph_note(paths.get("readme"), float(getattr(hy, "peak_cfs", 0.0) or 0.0),
                            dry_wse, base_how)
    if _on(_env(env).get(ENV_BREACH_CHECK)) or (options or {}).get("breach_check"):
        res["breach_check"] = _breach_check(dam_folder, res, options, build, load, log, env)
    return res


def _on(v):
    return str(v or "").strip().lower() in ("1", "on", "true", "yes")


def base_flow_value(v, hy):
    """3.148.0: (cfs, how) of a base-flow setting: a number of cfs, or a share of the breach
    hydrograph's peak ('1%', '0.01' is cfs). HEC TD-39 (2014): start with about 1 % of the peak
    and never go above 10 %, which would raise the computed peak and stage."""
    t = str(v if v is not None else "").strip()
    if not t:
        return 0.0, ""
    if t.endswith("%"):
        try:
            f = float(t[:-1]) / 100.0
        except ValueError:
            raise HecRasEngineError("{} must be cfs or a share of the peak like '1%' (got "
                                    "{!r})".format(ENV_BASE, v))
        if not 0.0 <= f <= BASE_FLOW_MAX_FRAC:
            raise HecRasEngineError("{} {} is outside 0-10 % of the peak (HEC TD-39: never "
                                    "above 10 %)".format(ENV_BASE, t))
        peak = float(getattr(hy, "peak_cfs", 0.0) or 0.0)
        return f * peak, "{} of the {:,.0f} cfs breach peak = {:,.1f} cfs".format(
            t, peak, f * peak)
    try:
        cfs = float(t)
    except ValueError:
        raise HecRasEngineError("{} must be cfs or a share of the peak like '1%' (got {!r})"
                                .format(ENV_BASE, v))
    peak = float(getattr(hy, "peak_cfs", 0.0) or 0.0)
    how = ""
    if peak > 0 and cfs > BASE_FLOW_MAX_FRAC * peak:
        how = ("{:,.0f} cfs is over 10 % of the {:,.0f} cfs breach peak; HEC TD-39 warns that "
               "raises the computed peak and stage".format(cfs, peak))
    return max(cfs, 0.0), how


def _readme_hydrograph_note(readme, peak_cfs, dry_wse, base_how):
    """3.148.0: README_HECRAS.md says, at the top, that this plan is the hydrograph model (no
    breach in HEC-RAS, dry reservoir), so its breach rows read as the breach that made the
    hydrograph."""
    if not readme or not os.path.exists(readme):
        return
    with open(readme, encoding="utf-8") as f:
        text = f.read()
    note = ("\n> **Inflow mode: hydrograph.** This plan has NO breach: the plugin's routed breach "
            "hydrograph ({:,.0f} cfs peak) enters the 2D area on the 'Breach Inflow' line, and "
            "the reservoir storage area starts dry at {:.2f}. The breach rows below (width, "
            "slopes, weir coefficient, progression) describe the breach that made that "
            "hydrograph, not a breach HEC-RAS computes. For HEC-RAS's own breach from the full "
            "pool set NDBREACH_HECRAS_BREACH_CHECK=on (a second model in breach_check/) or "
            "NDBREACH_HECRAS_INFLOW_MODE=breach.{}\n".format(
                peak_cfs, dry_wse,
                (" Base flow: " + base_how + ".") if base_how else ""))
    lines = text.split("\n", 1)
    text = lines[0] + "\n" + note + ("\n" + lines[1] if len(lines) > 1 else "")
    atomicio.write_text(readme, text)


def _breach_check(dam_folder, res, options, build, load, log, env):
    """3.148.0 (HEC TD-39 'Recommended Approach'): the breach model (HEC-RAS breaches the dam
    from the full pool) in <model folder>/breach_check, beside the hydrograph model, so HEC-RAS's
    own breach peak and its flow through the breach can be compared with the plugin's routed
    breach. A failure is logged and recorded, never raised: the hydrograph model stands."""
    out = os.path.join(res["folder"], BREACH_CHECK_DIR)
    try:
        r = write_project(dam_folder, out, options=dict(options or {}, breach_check=False),
                          inflow_mode="breach", build=build, load=load, log=log,
                          env=dict(_env(env), **{ENV_BREACH_CHECK: ""}))
        ref = (r.get("info") or {}).get("plugin_reference") or {}
        log("HEC-RAS breach check model: {} (compare its 'Dam' connection flow with the "
            "plugin's {} cfs)".format(out, ref.get("peak_cfs")))
        return {"folder": out, "plugin_peak_cfs": ref.get("peak_cfs"), "error": None}
    except Exception as e:               # the check never breaks the main model
        log("WARNING: the HEC-RAS breach check model was not built: {}".format(e))
        return {"folder": out, "plugin_peak_cfs": None, "error": str(e)}


def results_t0_hr(res):
    """v3.10.22: the plan time (h) the arrival times count from: the breach initiation in the
    inflow hydrograph (hydrograph mode), else the breach's set start time (build_model's
    sunny-day warm-up), else 0."""
    bc = res.get("inflow_bc")
    if bc:
        return float(bc.get("t_ref_hr") or 0.0)
    bs = ((res.get("info") or {}).get("breach_start") or {})
    if bs.get("mode") == "time" and bs.get("start_hr"):
        return float(bs["start_hr"])
    return 0.0


def _write_engine_json(res, inflow_mode, inflow_bc, info):
    info = info or res.get("info") or {}
    atomicio.write_text(os.path.join(res["folder"], "hecras_engine.json"), json.dumps(
        {"inflow_mode": inflow_mode, "inflow_bc": inflow_bc,
         "cells": info.get("cells"), "comp_interval": info.get("comp_interval"),
         "inflow_mode_requested": res.get("inflow_mode_requested", inflow_mode),
         "inflow_fallback": res.get("inflow_fallback"),
         "time_step": info.get("time_step"), "sim_hours": info.get("sim_hours"),
         "model_wkt": info.get("model_wkt"), "work_wkt": info.get("work_wkt")}, indent=1))


# preprocess / compute (Linux: Wine + official Linux RasUnsteady)
def to_wine_path(path, prefix):
    """C:\\... for a path inside <prefix>/drive_c, else Z:\\... (Wine's root drive)."""
    p = os.path.abspath(path)
    dc = os.path.join(os.path.abspath(prefix), "drive_c")
    if p == dc or p.startswith(dc + os.sep):
        return "C:\\" + os.path.relpath(p, dc).replace("/", "\\").lstrip(".\\") \
            if p != dc else "C:\\"
    return "Z:" + p.replace("/", "\\")


def wine_env(d, env=None):
    e = dict(_env(env))
    for k in ("PROJ_LIB", "PROJ_DATA", "GDAL_DATA", "GDAL_DRIVER_PATH", "PYTHONPATH",
              "PYTHONHOME", "LD_LIBRARY_PATH"):
        e.pop(k, None)
    w = to_wine_path(d["windows_dir"], d["prefix"])
    e.update({"WINEPREFIX": d["prefix"], "WINEDEBUG": "-all",
              "DISPLAY": _env(env).get(ENV_DISPLAY) or ":77",
              "WINEPATH": "{0}\\GDAL\\bin64;{0}\\x64".format(w),
              "GDAL_DATA": "{}\\GDAL\\common\\data".format(w)})
    e.update(omp_stack_env(env)[0])       # 3.10.75: Wine hands them to RasUnsteady.exe
    return e


def _run(cmd, cwd, env, timeout, what, ok=None, log=None, cancel=None):
    """audit M18 (3.17.7): `cancel` is polled while the Wine step runs (with or without a
    limit); a cancel stops the process group (wallclock.stop_group) and raises
    lisflood.Cancelled."""
    log = log or (lambda m: None)
    log("HEC-RAS: " + what)
    try:
        r = wallclock.run(cmd, cwd=cwd, env=env, timeout=timeout, grace=wallclock.grace_s(env),
                          log=log, what=what, cancel=cancel)
    except subprocess.TimeoutExpired as x:
        stop = getattr(x, "stop", None) or {}
        raise HecRasEngineError("{} did not finish {} (wall clock){}".format(
            what, within_text(timeout, "in"), "; stopped with " + ", then ".join(stop["sent"])
            if stop.get("sent") else ""))
    except OSError as e:
        raise HecRasEngineError("{} could not start: {}".format(what, e))
    text = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0 or (ok and ok not in text) or "FAIL" in text:
        tail = "\n".join(text.strip().splitlines()[-8:])
        why = ("exit {}".format(r.returncode) if r.returncode != 0 else
               "exit 0 but it printed FAIL" if "FAIL" in text else
               "exit 0 but it never printed '{}'".format(ok))
        raise HecRasEngineError("{} failed ({}):\n{}".format(what, why, tail))
    return text


def _append(path, text):
    """Adds a line to a log; never raises (the timeout must be logged whatever fails)."""
    try:
        with open(path, "a", errors="replace") as f:
            f.write("\n" + text.rstrip("\n") + "\n")
    except Exception:
        pass


def _read_text(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


# ---------------------------------------------------------------- stack limit (3.10.75) ------
# DWR-2801 NickReview (2026-10-24, Runner 3.10.68, 421,317 cells): the Linux RasUnsteady died
# with exit 174, SIGSEGV in GridGeometry.f90:151 ("Reading 2D Area(s)"), under the default
# 8 MB stack; run by hand after `ulimit -s unlimited` it read the 2D area. RasUnsteady (Intel
# Fortran) puts big automatic arrays on the stack, so compute() now raises RLIMIT_STACK for
# its child: the soft limit to unlimited where the hard limit allows it, else to the hard limit.
# Set in the child before exec (preexec_fn), so it holds through nice, a wrapper shell or Wine.
def _rlim_text(v):
    if resource is None or v == resource.RLIM_INFINITY or v is None or v < 0:
        return "unlimited"
    return "{:g} MB".format(v / 1048576.0) if v >= 1048576 else "{:d} KB".format(int(v // 1024))


def stack_limit_plan():
    """What compute() will set for RasUnsteady: (target_soft or None, text). None when this
    system has no RLIMIT_STACK (not POSIX)."""
    if resource is None or not hasattr(resource, "RLIMIT_STACK"):
        return None, "unchanged (no RLIMIT_STACK on this system)"
    soft, hard = resource.getrlimit(resource.RLIMIT_STACK)
    target = resource.RLIM_INFINITY if hard == resource.RLIM_INFINITY else hard
    if target == soft:
        return target, "{} (already the hard limit)".format(_rlim_text(soft))
    return target, "{} (was {}; hard limit {})".format(_rlim_text(target), _rlim_text(soft),
                                                       _rlim_text(hard))


def raise_stack_limit():
    """preexec_fn for RasUnsteady: RLIMIT_STACK soft limit to unlimited, or to the hard limit
    when unlimited is not allowed. Never raises (a child that cannot raise it runs as before)."""
    if resource is None or not hasattr(resource, "RLIMIT_STACK"):
        return
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_STACK)
    except (ValueError, OSError):
        return
    for want in (resource.RLIM_INFINITY, hard):
        try:
            resource.setrlimit(resource.RLIMIT_STACK, (want, hard))
            return
        except (ValueError, OSError):
            continue


# ------------------------------------------------- OpenMP thread stacks (3.10.75) ------
# DWR-2801 NickReview (2026-10-25 02:12Z): with the stack unlimited and the bridges refined,
# RasUnsteady still died (forrtl 174, SIGSEGV) at PROGRESS 0.50 - in the Intel OpenMP worker
# threads, whose stacks are not covered by `ulimit -s` (4 MB default). By hand with
# KMP_STACKSIZE=OMP_STACKSIZE=1g it stepped on. compute() (and the Wine env, for the
# RasUnsteady.exe that Ras.exe -c starts; and the Windows launcher) now set both, keeping
# any value the user already set.
ENV_OMP_STACK = "NDBREACH_HECRAS_OMP_STACKSIZE"
OMP_STACK_VARS = ("KMP_STACKSIZE", "OMP_STACKSIZE")
OMP_STACK_DEFAULT = "1g"
_OMP_STACK_RE = re.compile(r"^\s*\d+\s*[bBkKmMgG]?\s*$")


def omp_stack_env(env=None):
    """The OpenMP stack variables for RasUnsteady: ({var: value} to put in its env, info).
    A variable already set (non-empty) in `env` (default os.environ) is kept as it is. The
    others get NDBREACH_HECRAS_OMP_STACKSIZE, else 1g; 'off' / 'none' / '0' sets nothing,
    a value that is not N[b|k|m|g] is ignored (1g) with a note in info["note"]."""
    e = _env(env)
    want = (e.get(ENV_OMP_STACK) or "").strip()
    note = ""
    if want.lower() in ("off", "none", "0", "no", "false"):
        want = None
    elif not want:
        want = OMP_STACK_DEFAULT
    elif not _OMP_STACK_RE.match(want):
        note = "{}={!r} is not N[b|k|m|g]; using {}".format(ENV_OMP_STACK, want,
                                                            OMP_STACK_DEFAULT)
        want = OMP_STACK_DEFAULT
    else:
        want = want.replace(" ", "").lower()
    put, info = {}, {"note": note} if note else {}
    for k in OMP_STACK_VARS:
        have = (e.get(k) or "").strip()
        if have:
            info[k], info[k + "_from"] = have, "environment"
        elif want:
            put[k] = info[k] = want
            info[k + "_from"] = ENV_OMP_STACK if e.get(ENV_OMP_STACK) else "default"
        else:
            info[k], info[k + "_from"] = None, ENV_OMP_STACK + " off"
    return put, info


def omp_stack_text(info):
    t = " ".join("{}={} ({})".format(k, info.get(k) or "unset", info.get(k + "_from"))
                 for k in OMP_STACK_VARS)
    return t + ("; " + info["note"] if info.get("note") else "")


def _run_logged(cmd, cwd, env, timeout, log_path, sim_hours, estimate, log=None,
                deadline=None, stop=None, poll_s=2.0, preexec_fn=None, cancel=None):
    """RasUnsteady with its output going to `log_path` as it runs (watchable, appended, so the
    lines added here are never overwritten). The timeout is on the wall clock
    (wallclock.Deadline); timeout=None (3.10.48, the default) waits until RasUnsteady exits,
    with no limit. On a timeout, in this order: the timeout is written to run.log and
    log() (before anything that can fail), then the process group gets SIGTERM,
    NDBREACH_HECRAS_KILL_GRACE_S (default 60 s) to exit, then SIGKILL; HecRasTimeout is raised
    with compute_timeout_message() and .info. `deadline` / `stop` are for the tests.
    audit M18 (3.17.7): `cancel` (QGIS feedback / the CLI's Ctrl-C flag) is polled in the same
    wallclock.wait loop; a cancel stops the process group through wallclock.stop_group (the
    grace above), notes it in run.log and raises lisflood.Cancelled. No default limit is
    added: the run stays unbounded unless NDBREACH_HECRAS_TIMEOUT_S is set."""
    log = log or (lambda m: None)
    what, ok = "Linux RasUnsteady", "Finished Unsteady Flow Simulation"
    log("HEC-RAS: " + what)
    grace = wallclock.grace_s(env)
    try:
        open(log_path, "w").close()
        with open(log_path, "a", errors="replace") as out:
            kw = {"preexec_fn": preexec_fn} if preexec_fn is not None else {}
            p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT,
                                 start_new_session=True, **kw)
    except OSError as e:
        raise HecRasEngineError("{} could not start: {}".format(what, e))
    dl = (deadline or wallclock.Deadline)(timeout, what="RasUnsteady", log=log)
    try:
        rc = wallclock.wait(p, dl, poll_s=poll_s,
                            **({"cancel": cancel, "grace": grace, "log": log}
                               if cancel is not None else {}))
    except wallclock._cancelled_error():
        _append(log_path, "[ndbreach] CANCELLED {}: cancel requested; the process group was "
                "stopped (wallclock.stop_group).".format(
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
        raise
    if rc is None:
        elapsed = dl.elapsed()
        info = dict(dl.summary(), what=what, grace_s=grace, stop=None, stop_error=None)
        try:
            msg = compute_timeout_message(timeout, elapsed, _read_text(log_path), sim_hours,
                                          estimate)
        except Exception as e:                       # never lose the timeout itself
            msg = "Linux RasUnsteady did not finish {} ({}: {})".format(
                within_text(timeout, "in"), type(e).__name__, e)
        info["message"] = msg
        head = ("[ndbreach] TIMEOUT {}: {} Wall clock {:.0f} s, monotonic {:.0f} s since "
                "the start ({}). Stopping it: SIGTERM to the process group, SIGKILL after "
                "{:.0f} s.".format(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), msg,
                                   info["wall_elapsed_s"], info["monotonic_elapsed_s"],
                                   info["started"], grace))
        _append(log_path, head)                      # (1) run.log, before any cleanup
        try:
            log("ERROR: " + msg)                     # (2) the Runner log
        except Exception:
            pass
        try:                                         # (3) only now: stop it
            info["stop"] = (stop or wallclock.stop_group)(p, grace, log=log)
        except Exception as e:
            info["stop_error"] = "{}: {}".format(type(e).__name__, e)
            try:
                p.kill()
            except Exception:
                pass
        st = info["stop"] or {}
        _append(log_path, "[ndbreach] stopped: {}; exited after {}.{}".format(
            ", then ".join(st.get("sent") or []) or "no signal sent",
            st.get("exited_after") or "unknown",
            " Stop error: " + info["stop_error"] if info["stop_error"] else ""))
        raise HecRasTimeout(msg, info)
    text = _read_text(log_path)
    if rc != 0 or ok not in text or "FAIL" in text:
        tail = "\n".join(text.strip().splitlines()[-8:])
        why = ("exit {}".format(rc) if rc != 0 else
               "exit 0 but it printed FAIL" if "FAIL" in text else
               "exit 0 but it never printed '{}'".format(ok))
        raise HecRasEngineError("{} failed ({}):\n{}".format(what, why, tail))
    el = dl.elapsed()
    log("HEC-RAS compute: RasUnsteady finished in {}{}.".format(
        _hm(el), " (estimate {})".format(_hm(estimate)) if estimate else ""))
    return text


def write_rasmap_terrain(rasmap_path, terrain_rel="Terrain\\Terrain.hdf", name="Terrain"):
    """Registers the terrain HDF in the project's .rasmap (replaces '<Terrains />')."""
    with open(rasmap_path, encoding="utf-8", newline="") as f:
        t = f.read()
    layer = ('<Terrains Checked="True" Expanded="True">\r\n    <Layer Name="{}" Type="TerrainLayer" '
             'Checked="True" Filename=".\\{}" />\r\n  </Terrains>').format(name, terrain_rel)
    if "<Terrains />" in t:
        t = t.replace("<Terrains />", layer)
    elif "TerrainLayer" not in t:
        raise HecRasEngineError("the .rasmap has no <Terrains /> element")
    with open(rasmap_path, "w", encoding="utf-8", newline="") as f:
        f.write(t)


# ---------------------------------------------------------------------------- output checks
PROPS_DATASETS = ("Cells Volume Elevation Values", "Faces Area Elevation Values")


def geometry_hdf_state(path):
    """What a geometry HDF (<name>.g##.hdf) holds, read-only: {'exists', 'size', 'cells'
    (sum of 'Cell Count' over the 2D areas), 'areas' {name: {'cells', 'props'}}, 'terrain'
    (the associated terrain file, '' if none), 'props' (every 2D area has non-empty
    Cells Volume Elevation / Faces Area Elevation tables), 'error' ('' or why it could not
    be read)}. Never raises."""
    out = {"exists": os.path.isfile(path), "size": 0, "cells": 0, "areas": {}, "terrain": "",
           "props": False, "error": ""}
    if not out["exists"]:
        return out
    out["size"] = os.path.getsize(path)
    if not out["size"]:
        out["error"] = "empty file"
        return out
    try:
        import h5py
    except ImportError:
        out["error"] = "h5py is not installed"
        return out
    try:
        try:
            f = h5py.File(path, "r", locking=False)
        except TypeError:                                  # h5py < 3.5
            f = h5py.File(path, "r")
        with f:
            geo = f.get("Geometry")
            if geo is None:
                out["error"] = "no Geometry group"
                return out
            t = geo.attrs.get("Terrain Filename", b"")
            out["terrain"] = (t.decode("utf-8", "replace") if isinstance(t, bytes) else str(t)).strip()
            areas = geo.get("2D Flow Areas")
            if areas is None or "Attributes" not in areas:
                return out
            att = areas["Attributes"][()]
            names = att.dtype.names or ()
            for row in np.atleast_1d(att):
                nm = row["Name"] if "Name" in names else b""
                nm = (nm.decode("utf-8", "replace") if isinstance(nm, bytes) else str(nm)).strip()
                n = int(row["Cell Count"]) if "Cell Count" in names else 0
                g = areas.get(nm)
                props = bool(g is not None and all(
                    k in g and int(np.prod(g[k].shape)) > 0 for k in PROPS_DATASETS))
                out["areas"][nm] = {"cells": n, "props": props}
            out["cells"] = sum(a["cells"] for a in out["areas"].values())
            out["props"] = bool(out["areas"]) and all(a["props"] for a in out["areas"].values())
    except Exception as e:                                 # a file still being written
        out["error"] = "{}: {}".format(type(e).__name__, e)
    return out


def g01_points(path):
    """{area name: (n, 2) 'Storage Area 2D Points'} of a geometry text file (16-character
    x and y, 2 pairs a line)."""
    out = {}
    with open(path, encoding="latin-1") as f:
        L = f.read().replace("\r", "").split("\n")
    area = None
    k = 0
    while k < len(L):
        ln = L[k]
        if ln.startswith("Storage Area="):
            area = ln.split("=", 1)[1].split(",")[0].strip()
        elif ln.startswith("Storage Area 2D Points=") and area is not None:
            n = int(ln.split("=", 1)[1].strip() or 0)
            xy = []
            k += 1
            while len(xy) < n and k < len(L):
                row = L[k]
                for c in range(0, len(row) // 32 * 32, 32):
                    xy.append((float(row[c:c + 16]), float(row[c + 16:c + 32])))
                k += 1
            out[area] = np.asarray(xy[:n], float).reshape(-1, 2)
            continue
        k += 1
    return out


def seed_check(project_dir, name, geom="01", log=None, write=True):
    """v3.10.22, after Ras.exe built the mesh: HEC-RAS's cells against the computation points
    the package gave it (it keeps a given layout: Muncie 10,824 of 10,824 within 6e-11 ft):
    cell count, one-to-one match, the largest move, and the spacing of the cells. Written to
    <project>/run_report.json 'seed_check' {area: {...}}. Never raises; {'error'} instead."""
    from . import hecras_seeds as hs
    g = os.path.join(project_dir, "{}.g{}".format(name, geom))
    ghdf = g + ".hdf"
    rep = {}
    try:
        import h5py
        seeds = g01_points(g)
        with h5py.File(ghdf, "r") as f:
            areas = f["Geometry/2D Flow Areas"]
            att = areas["Attributes"][()]
            for row in np.atleast_1d(att):
                nm = row["Name"]
                nm = (nm.decode("utf-8", "replace") if isinstance(nm, bytes) else str(nm)).strip()
                n = int(row["Cell Count"])
                c = areas[nm]["Cells Center Coordinate"][()][:n, :2]
                per = areas[nm]["Perimeter"][()][:, :2] if "Perimeter" in areas[nm] else None
                s = seeds.get(nm)
                if s is None:
                    rep[nm] = {"error": "no 'Storage Area 2D Points' for {} in {}".format(
                        nm, os.path.basename(g))}
                    continue
                rep[nm] = hs.fidelity(s, c, per)
    except Exception as e:                                 # noqa: BLE001 - a report, not a gate
        rep = {"error": "{}: {}".format(type(e).__name__, e)}
    for nm, r in rep.items():
        if isinstance(r, dict) and "ok" in r:
            (log or (lambda m: None))(
                "HEC-RAS seed check {}: {:,} points, {:,} cells, {:,} moved over {:g}, largest "
                "move {:g}; {}".format(nm, r["seeds"], r["cells"], r["moved_over_tol"], r["tol"],
                                       r["max_move"], "OK" if r["ok"] else "MISMATCH"))
    if write:
        rp = os.path.join(project_dir, hecras.RUN_REPORT_JSON)
        try:
            cur = json.load(open(rp, encoding="utf-8")) if os.path.isfile(rp) else {}
        except (OSError, ValueError):
            cur = {}
        cur["seed_check"] = rep
        with open(rp, "w", encoding="utf-8") as fh:
            json.dump(cur, fh, indent=1, default=str)
    return rep


def data_errors(project_dir, name, plan):
    """The text of HEC-RAS's '<name>.p<plan>.data_errors.txt' ('' when there is none)."""
    p = os.path.join(project_dir, "{}.p{}.data_errors.txt".format(name, plan))
    if not os.path.isfile(p):
        return ""
    try:
        with open(p, encoding="latin-1") as f:
            return f.read().strip()
    except OSError:
        return ""


def _require_geometry(ghdf, step, need_cells=True, need_terrain=False, need_props=False,
                      project_dir=None, name=None, plan=None):
    """Raises HecRasEngineError when `step` (exit code 0 or not) left the geometry HDF without
    what the next step needs. Returns the geometry_hdf_state()."""
    st = geometry_hdf_state(ghdf)
    base = os.path.basename(ghdf)
    why = None
    if not st["exists"] or not st["size"]:
        why = "{} was not written".format(base)
    elif st["error"]:
        why = "{} could not be read ({})".format(base, st["error"])
    elif need_cells and st["cells"] <= 0:
        why = "{} has no 2D cells (no mesh)".format(base)
    elif need_terrain and not st["terrain"]:
        why = "{} has no terrain associated".format(base)
    elif need_props and not st["props"]:
        bad = [k for k, a in st["areas"].items() if not a["props"]] or ["the 2D areas"]
        why = "{} has no 2D property tables for {}".format(base, ", ".join(bad))
    if why:
        de = data_errors(project_dir, name, plan) if project_dir else ""
        raise HecRasEngineError("HEC-RAS {}: {} although the step reported success.{}".format(
            step, why, (" HEC-RAS data errors ({}.p{}.data_errors.txt): {}".format(
                name, plan, de[:600]) if de else "")))
    return st


# ---------------------------------------------------------------------------- preprocess
STEPS = ("terrain", "geometry", "assoc", "props", "ras")


def preprocess(project_dir, name, plan="01", geom="01", d=None, env=None, steps=None,
               terrain_tif=None, prj=None, mesh=None, log=None, poll_s=2.0, default_timeout=None,
               cancel=None):
    """Makes the run inputs <name>.p<plan>.tmp.hdf, .b<plan>, .x<plan> in `project_dir`
    (which must be inside the Wine prefix's drive_c, as the chain was proven there).

    Default steps, in order (the order proven on Absaraka, 2026-10-18, for a project
    build_model wrote, which has no geometry HDF yet):
      'terrain'   terrain.exe from terrain_tif + prj into Terrain/Terrain.hdf, registered in
                  the .rasmap
      'geometry'  Ras.exe -c (pass 1), stopped as soon as <name>.g<geom>.hdf holds the 2D
                  mesh (Absaraka: 65,739 cells, ~14 s); skipped when that HDF already has
                  cells (e.g. HEC's own examples)
      'assoc'     terrain association (drv.exe assoc = SetGeometryAssociation; ~4 s)
      'props'     2D property tables (drv.exe props; ~22 s)
      'ras'       Ras.exe -c (pass 2), stopped once the run inputs exist (~39 s)
    Optional: 'complete' (drv.exe complete = CompleteGeometryCommand: completes an EXISTING
    geometry HDF from the text; it prints OK but writes nothing when there is none) and
    'mesh' (mesh.exe; `mesh` = (area name, seeds csv path), on an existing geometry HDF).
    After every step the expected output is checked (geometry HDF with 2D cells > 0, terrain
    associated, property tables written, run inputs present) and a missing one fails with a
    clear message even when the program exited 0. Returns {step: seconds}.
    audit M18 (3.17.7): `cancel` reaches every Wine step and Ras.exe -c (lisflood.Cancelled)."""
    d = d or require(env)
    ck = {"cancel": cancel} if cancel is not None else {}   # audit M18 (fakes take none)
    e = wine_env(d, env)
    to, _note = timeout_setting(env, default_timeout)      # audit R6: default_timeout unattended
    (log or (lambda m: None))("HEC-RAS preprocess: wall-clock limit per step {} [{}].".format(
        limit_text(to), limit_how(to, _note)))
    W = lambda p: to_wine_path(p, d["prefix"])
    wdir = d["windows_dir"]
    nice = ["nice", "-n", "19"] if shutil.which("nice") else []
    wine = nice + [d["wine"] or "wine"]
    steps = list(steps or STEPS)
    ghdf = os.path.join(project_dir, "{}.g{}.hdf".format(name, geom))
    terrain_hdf = os.path.join(project_dir, "Terrain", "Terrain.hdf")
    chk = dict(project_dir=project_dir, name=name, plan=plan)
    times = {}
    for s in steps:
        t0 = time.time()
        if s == "terrain":
            if not (terrain_tif and prj):
                raise HecRasEngineError("terrain step needs terrain_tif and prj")
            os.makedirs(os.path.dirname(terrain_hdf), exist_ok=True)
            _run(wine + [os.path.join(wdir, "terrain.exe"), W(wdir), W(prj), W(terrain_tif),
                         W(os.path.dirname(terrain_hdf)), "Terrain"], wdir, e, to,
                 "terrain HDF (RasMapperLib, Wine)", ok="OK", log=log, **ck)
            if not (os.path.isfile(terrain_hdf) and os.path.getsize(terrain_hdf) > 0):
                raise HecRasEngineError("HEC-RAS terrain HDF: {} was not written although "
                                        "terrain.exe reported OK.".format(terrain_hdf))
            rm = os.path.join(project_dir, name + ".rasmap")
            if os.path.exists(rm):
                write_rasmap_terrain(rm)
        elif s == "geometry":
            st = geometry_hdf_state(ghdf)
            if st["cells"] > 0 and not st["error"]:
                (log or (lambda m: None))("HEC-RAS: {} already has the mesh ({:,} cells); "
                                          "Ras.exe pass 1 skipped".format(
                                              os.path.basename(ghdf), st["cells"]))
            else:
                ras_compile(project_dir, name, plan, d, e, to, log, poll_s,
                            until=geometry_ready(ghdf), what="geometry HDF with the 2D mesh",
                            **ck)
            st = _require_geometry(ghdf, "geometry (Ras.exe -c pass 1)", **chk)
            (log or (lambda m: None))("HEC-RAS: geometry HDF with {:,} 2D cells".format(
                st["cells"]))
            seed_check(project_dir, name, geom, log=log)
        elif s == "mesh":
            area, seeds = mesh
            _run(wine + [os.path.join(wdir, "mesh.exe"), W(ghdf), area, "csv", W(seeds)], wdir, e,
                 to, "2D mesh (RasMapperLib, Wine)", log=log, **ck)
            _require_geometry(ghdf, "2D mesh (mesh.exe)", **chk)
        elif s == "complete":
            if not os.path.isfile(ghdf):
                raise HecRasEngineError(
                    "drv.exe complete needs an existing {} (it reports OK but writes nothing "
                    "without one); use the 'geometry' step (Ras.exe -c) on a new project."
                    .format(os.path.basename(ghdf)))
            _run(wine + [os.path.join(wdir, "drv.exe"), W(wdir), "complete", W(ghdf),
                         W(os.path.join(project_dir, name + ".rasmap"))], wdir, e, to,
                 "geometry HDF from the text geometry (RasMapperLib, Wine)", ok="OK", log=log,
                 **ck)
            _require_geometry(ghdf, "geometry completion (drv.exe complete)", **chk)
        elif s == "assoc":
            _require_geometry(ghdf, "terrain association: input", **chk)
            _run(wine + [os.path.join(wdir, "drv.exe"), W(wdir), "assoc", W(ghdf), W(terrain_hdf)],
                 wdir, e, to, "terrain association (RasMapperLib, Wine)", ok="OK", log=log,
                 **ck)
            _require_geometry(ghdf, "terrain association (drv.exe assoc)", need_terrain=True,
                              **chk)
        elif s == "props":
            _require_geometry(ghdf, "2D property tables: input", **chk)
            _run(wine + [os.path.join(wdir, "drv.exe"), W(wdir), "props", W(ghdf)], wdir, e, to,
                 "2D property tables (RasMapperLib, Wine)", ok="tables complete", log=log,
                 **ck)
            _require_geometry(ghdf, "2D property tables (drv.exe props)", need_props=True, **chk)
        elif s == "ras":
            ras_compile(project_dir, name, plan, d, e, to, log, poll_s, **ck)
        else:
            raise HecRasEngineError("unknown preprocess step " + repr(s))
        times[s] = round(time.time() - t0, 1)
    return times


COMPUTE_MESSAGES = "Results/Summary/Compute Messages (text)"
COMPUTE_MESSAGES_MAX = 1500


def _h5_text(v):
    """An HDF string dataset / attribute value as text ('' for None)."""
    if v is None:
        return ""
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, np.ndarray):
        return "\n".join(_h5_text(x) for x in v.ravel().tolist())
    if isinstance(v, (list, tuple)):
        return "\n".join(_h5_text(x) for x in v)
    return str(v)


def compute_messages(project_dir, name, plan="01"):
    """3.10.54: HEC-RAS's own account of a compile or run, read-only: the plan HDF's
    'Results/Summary/Compute Messages (text)' and the Summary 'Solution' attribute, from
    <name>.p<plan>.hdf (Ras.exe renames p<plan>.tmp.hdf to it when it stops on an error,
    c4_hecras_v2e_gmsh_r) or else <name>.p<plan>.tmp.hdf; failing those, the text file
    <name>.p<plan>.computeMsgs.txt. Returns {'text', 'solution', 'source', 'error'}; never
    raises."""
    out = {"text": "", "solution": "", "source": "", "error": ""}
    base = os.path.join(project_dir, "{}.p{}".format(name, plan))
    errs = []
    for path in (base + ".hdf", base + ".tmp.hdf"):
        if not (os.path.isfile(path) and os.path.getsize(path) > 0):
            continue
        try:
            import h5py
        except ImportError:
            errs.append("h5py is not installed")
            break
        try:
            try:
                f = h5py.File(path, "r", locking=False)
            except TypeError:                                  # h5py < 3.5
                f = h5py.File(path, "r")
            with f:
                txt = _h5_text(f[COMPUTE_MESSAGES][()]) if COMPUTE_MESSAGES in f else ""
                summ = f.get("Results/Summary")
                sol = _h5_text(summ.attrs.get("Solution")) if summ is not None else ""
        except Exception as e:
            errs.append("{}: {}: {}".format(os.path.basename(path), type(e).__name__, e))
            continue
        txt = txt.replace("\r\n", "\n").replace("\r", "\n").strip("\x00 \n")
        if txt or sol:
            out.update(text=txt, solution=sol.strip("\x00 "), source=os.path.basename(path))
            return out
    for path in (base + ".computeMsgs.txt", base + ".comp_msgs.txt"):
        if os.path.isfile(path):
            try:
                with open(path, encoding="latin-1") as fh:
                    txt = fh.read().strip()
            except OSError as e:
                errs.append(str(e))
                continue
            if txt:
                out.update(text=txt, source=os.path.basename(path))
                return out
    out["error"] = "; ".join(errs)
    return out


def compute_messages_excerpt(text, limit=COMPUTE_MESSAGES_MAX):
    """The Compute Messages for an error message: the ERROR lines and what follows them first
    (HEC-RAS puts the cause there), then the rest, at most `limit` characters."""
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]
    keys = ("error", "not allowed", "failed", "stopping", "unsuccessful", "instabilit")
    first = next((i for i, ln in enumerate(lines) if any(k in ln.lower() for k in keys)), None)
    if first is not None:
        lines = lines[first:] + (["(earlier lines:)"] + lines[:first] if first else [])
    t = " | ".join(lines)
    return t if len(t) <= limit else t[:limit - 3] + "..."


def run_inputs(project_dir, name, plan):
    return [os.path.join(project_dir, "{}.{}".format(name, x)) for x in
            ("b" + plan, "x" + plan, "p{}.tmp.hdf".format(plan))]


def geometry_ready(ghdf):
    """A poll function: true once the geometry HDF has 2D cells and its size did not change
    since the previous poll (Ras.exe may still be writing it)."""
    last = [None]

    def ready():
        st = geometry_hdf_state(ghdf)
        prev, last[0] = last[0], st["size"]
        return st["cells"] > 0 and not st["error"] and prev == st["size"]
    return ready


def ras_compile(project_dir, name, plan, d, e, timeout, log=None, poll_s=2.0, until=None,
                what=None, cancel=None):
    """Ras.exe -c through a .bat (Wine mangles quoted arguments otherwise); stopped
    (wineserver -k) as soon as `until()` is true - by default: the run inputs exist and
    RasUnsteady.exe has started. A HEC-RAS data-errors file is reported in the error.
    audit M18 (3.17.7): a true `cancel()` (e.g. while HEC's Terms and Conditions dialog
    waits) raises lisflood.Cancelled; the finally below stops Ras.exe, the hook and
    wineserver as on every other exit."""
    log = log or (lambda m: None)
    inputs_ok = (lambda: all(os.path.exists(p) and os.path.getsize(p) > 0
                             for p in run_inputs(project_dir, name, plan)))
    after_exit = until
    if until is None:
        for p in run_inputs(project_dir, name, plan):
            if os.path.exists(p):
                os.remove(p)
        until = (lambda: inputs_ok() and _rasunsteady_running())
        after_exit = inputs_ok
        what = what or "run inputs ({})".format(", ".join(
            os.path.basename(p) for p in run_inputs(project_dir, name, plan)))
        final = True
    else:
        final = False
    de_path = os.path.join(project_dir, "{}.p{}.data_errors.txt".format(name, plan))
    if os.path.exists(de_path):
        os.remove(de_path)
    bat = os.path.join(project_dir, "_ndbreach_ras_c.bat")
    with open(bat, "w", newline="") as f:
        f.write('"{}" -c "{}" "{}"\r\n'.format(
            to_wine_path(d["ras_exe"], d["prefix"]),
            to_wine_path(os.path.join(project_dir, name + ".prj"), d["prefix"]),
            to_wine_path(os.path.join(project_dir, "{}.p{}".format(name, plan)), d["prefix"])))
    hook = None
    tcu = (e.get(ENV_TCU) or "").strip()
    log("HEC-RAS: Ras.exe -c ({})".format("geometry and plan compile" if final else
                                          "pass 1: " + what))
    proc = subprocess.Popen([d["wine"] or "wine", "cmd", "/c", to_wine_path(bat, d["prefix"])],
                            cwd=project_dir, env=e, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    done = exited = False
    dl = wallclock.Deadline(timeout, what="Ras.exe -c", log=log)     # wall clock, see wallclock
    try:
        if tcu:
            log("HEC-RAS: starting the user's TCU hook " + tcu)
            cmd = ["/bin/bash", tcu] if tcu.endswith(".sh") else [tcu]
            try:
                hook = subprocess.Popen(cmd, env=e, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
            except OSError as x:
                raise HecRasEngineError("the TCU hook {} could not start: {}".format(tcu, x))
        while not dl.expired():
            time.sleep(max(0.01, min(poll_s, dl.remaining())))
            if cancel is not None and cancel():
                log("HEC-RAS: cancel requested; stopping Ras.exe -c.")
                raise wallclock._cancelled_error()("cancelled")
            if until():
                time.sleep(2.0 if final else 0.0)
                done = True
                break
            if proc.poll() is not None:
                exited = True
                done = bool(after_exit())
                break
    finally:
        # M19: kill the children first and guard everything - a missing wineserver (deterministic
        # FileNotFoundError) or a reap-race in p.kill() must not replace the pending compile error.
        for p in (proc, hook):
            try:
                if p is not None and p.poll() is None:
                    p.kill()
            except Exception:
                pass
        try:
            subprocess.run(["wineserver", "-k"], env=e, timeout=60, capture_output=True)
        except Exception as _x:
            log("WARNING: wineserver -k did not finish cleanly: {}: {}".format(
                type(_x).__name__, _x))
    de = data_errors(project_dir, name, plan)
    if final and de:
        raise HecRasEngineError("Ras.exe -c reported HEC-RAS data errors ({}): {}".format(
            os.path.basename(de_path), de[:800]))
    if not done:
        if de:
            raise HecRasEngineError("Ras.exe -c stopped on HEC-RAS data errors ({}): {}".format(
                os.path.basename(de_path), de[:800]))
        cm = compute_messages(project_dir, name, plan) if (final and exited) else {}
        if cm.get("text"):
            raise HecRasEngineError(
                "Ras.exe -c exited without writing the {}; HEC-RAS reported{} in {} "
                "(Results/Summary/Compute Messages): {}".format(
                    what, " '{}'".format(cm["solution"]) if cm.get("solution") else "",
                    cm["source"], compute_messages_excerpt(cm["text"])))
        raise HecRasEngineError(
            "Ras.exe -c wrote no {} {}{}. If HEC's Terms and Conditions dialog is "
            "waiting, it must be accepted by the user (see {}).".format(
                what, within_text(timeout),
                " (Ras.exe exited; no Compute Messages in the plan HDF{})".format(
                    ": " + cm["error"] if cm.get("error") else "")
                if final and exited else "", ENV_TCU))


def _rasunsteady_running():
    try:
        r = subprocess.run(["pgrep", "-fi", "rasunsteady.exe"], capture_output=True, timeout=10)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return True


def strip_cr(path):
    with open(path, "rb") as f:
        b = f.read()
    with open(path, "wb") as f:
        f.write(b.replace(b"\r\n", b"\n"))


def partial_hdf_state(path):
    """What a results HDF RasUnsteady did not finish holds (read-only, never raises):
    {'path', 'size', 'readable', 'groups' (top level), 'has_results', 'error'}."""
    out = {"path": path, "size": 0, "readable": False, "groups": [], "has_results": False,
           "error": ""}
    try:
        out["size"] = os.path.getsize(path)
        import h5py
        try:
            f = h5py.File(path, "r", locking=False)
        except TypeError:
            f = h5py.File(path, "r")
        with f:
            out["groups"] = sorted(f.keys())
            out["has_results"] = "Results" in f
        out["readable"] = True
    except Exception as e:
        out["error"] = "{}: {}".format(type(e).__name__, e)
    return out


def keep_partial(work, tmp, name, plan, log=None):
    """After a timeout: renames RasUnsteady's half-written <name>.p<plan>.tmp.hdf in `work` to
    <name>.p<plan>.partial.hdf (never used as results) and says what it holds. RasUnsteady
    writes the Time / Breaching / volume series only at the end, so they are usually missing
    even when it exits cleanly on SIGTERM. Never raises; None when there is no file."""
    src = os.path.join(work, tmp)
    if not os.path.exists(src):
        return None
    dst = os.path.join(work, "{}.p{}.partial.hdf".format(name, plan))
    try:
        os.replace(src, dst)
    except OSError:
        dst = src
    st = partial_hdf_state(dst)
    try:
        (log or (lambda m: None))(
            "HEC-RAS compute: partial results kept as {} ({:,} bytes, {}). Not used as "
            "results.".format(os.path.basename(dst), st["size"],
                              "readable, groups: " + ", ".join(st["groups"]) if st["readable"]
                              else "not readable: " + st["error"]))
    except Exception:
        pass
    return st


def record_timeout(dam_folder, info, log=None):
    """run_stage after a RasUnsteady timeout: the partial HDF copied to <dam>/_hecras/, the
    timeout in _hecras/hecras_stage.json and in _breach_model/run_report.json as
    'hecras_timeout'. Each part on its own; never raises."""
    info = dict(info or {})
    keep = os.path.join(dam_folder, "_hecras")
    ph = (info.get("partial_hdf") or {}).get("path")
    try:
        os.makedirs(keep, exist_ok=True)
        if ph and os.path.exists(ph):
            shutil.copy2(ph, keep)
            info["partial_hdf_kept_as"] = os.path.join(keep, os.path.basename(ph))
    except Exception as e:
        info["partial_hdf_copy_error"] = "{}: {}".format(type(e).__name__, e)
    try:
        atomicio.write_text(os.path.join(keep, "hecras_stage.json"),
                            json.dumps({"engine": "hecras", "status": "timeout", "timeout": info}, indent=1,
                                       default=str))
    except Exception:
        pass
    rp = os.path.join(dam_folder, "_breach_model", "run_report.json")
    try:
        with open(rp, encoding="utf-8") as f:
            rep = json.load(f)
        rep["hecras_timeout"] = info
        with open(rp + ".tmp", "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1, default=str)
        os.replace(rp + ".tmp", rp)
    except Exception as e:
        try:
            (log or (lambda m: None))("WARNING: the HEC-RAS timeout could not be added to {} "
                                      "({}: {})".format(rp, type(e).__name__, e))
        except Exception:
            pass
    return info


def record_limit(dam_folder, lim, log=None):
    """run_report.json 'hecras_time_limit' (limit_record(): 'none' or N s, how, the estimate),
    added before adopt_final_engine rewrites the report from it. Never raises."""
    if not lim:
        return
    rp = os.path.join(dam_folder, "_breach_model", "run_report.json")
    try:
        with open(rp, encoding="utf-8") as f:
            rep = json.load(f)
        rep["hecras_time_limit"] = lim
        with open(rp + ".tmp", "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=1, default=str)
        os.replace(rp + ".tmp", rp)
    except Exception as e:
        try:
            (log or (lambda m: None))("WARNING: the HEC-RAS wall-clock limit could not be added "
                                      "to {} ({}: {})".format(rp, type(e).__name__, e))
        except Exception:
            pass


def compute(project_dir, name, plan="01", d=None, env=None, work_dir=None, log=None,
            limit=None, default_timeout=None, cancel=None):
    """Official Linux RasUnsteady on the preprocessed inputs; returns the results HDF path
    (<name>.p<plan>.hdf in work_dir, default <project>/linux_run). The wall-clock limit is
    compute_timeout(): none unless NDBREACH_HECRAS_TIMEOUT_S is a positive number (3.10.48),
    else `default_timeout` (audit R6: BATCH_TIMEOUT_S for an unattended run); it is logged,
    and a dict passed as `limit` gets limit_record(). audit M18 (3.17.7): `cancel` stops
    RasUnsteady (wallclock.stop_group) and raises lisflood.Cancelled."""
    d = d or require(env)
    log = log or (lambda m: None)
    work = work_dir or os.path.join(project_dir, "linux_run")
    os.makedirs(work, exist_ok=True)
    ins = run_inputs(project_dir, name, plan)
    for p in ins:
        if not os.path.exists(p):
            raise HecRasEngineError("missing run input {} (run preprocess first)".format(p))
        shutil.copy2(p, work)
    for p in ins[:2]:
        strip_cr(os.path.join(work, os.path.basename(p)))
    L = d["linux_dir"]
    e = dict(_env(env))
    e["LD_LIBRARY_PATH"] = ":".join(os.path.join(L, s) for s in ("libs", "libs/mkl", "libs/rhel_8"))
    tmp = os.path.basename(ins[2])
    nice = ["nice", "-n", "19"] if shutil.which("nice") else []
    pt = plan_timing(project_dir, name, plan)
    timeout, est, how = compute_timeout(pt["cells"], pt["sim_hours"], pt["base_dt_s"], env,
                                        default_timeout)
    log("HEC-RAS compute: {} cells, {} h simulated, {} base step (adaptive Courant step "
        "governs); estimated RasUnsteady time {}; wall-clock limit {} [{}].".format(
            "{:,}".format(pt["cells"]) if pt["cells"] else "?",
            "{:g}".format(pt["sim_hours"]) if pt["sim_hours"] else "?",
            "{:g} s".format(pt["base_dt_s"]) if pt["base_dt_s"] else "?",
            _hm(est) if est else "unknown", limit_text(timeout), how))
    if limit is not None:                      # run_stage puts it in run_report.json
        limit.update(limit_record(timeout, est, how))
    # 3.10.75: the stack limit RasUnsteady gets (DWR-2801: SIGSEGV under the 8 MB default)
    stack_target, stack_text = stack_limit_plan()
    log("HEC-RAS compute: stack limit for RasUnsteady {}.".format(stack_text))
    if limit is not None:
        limit["stack_limit"] = stack_text
    # 3.10.75: Intel OpenMP worker-thread stacks (DWR-2801: forrtl 174 at PROGRESS 0.50)
    omp_put, omp_info = omp_stack_env(env)
    e.update(omp_put)
    log("HEC-RAS compute: OpenMP thread stacks for RasUnsteady {}.".format(
        omp_stack_text(omp_info)))
    if limit is not None:
        limit["omp_stacksize"] = omp_info
    try:
        _run_logged(nice + [d["rasunsteady"], tmp, "x" + plan], work, e, timeout,
                    os.path.join(work, "run.log"), pt["sim_hours"], est, log=log,
                    preexec_fn=raise_stack_limit if stack_target is not None else None,
                    **({"cancel": cancel} if cancel is not None else {}))
    except HecRasTimeout as x:
        x.info.update(estimate_s=est, timeout_how=how, cells=pt["cells"],
                      sim_hours=pt["sim_hours"])
        x.info["partial_hdf"] = keep_partial(work, tmp, name, plan, log=log)
        try:
            atomicio.write_text(os.path.join(work, "timeout.json"), json.dumps(x.info, indent=1, default=str))
        except Exception:
            pass
        raise
    out = os.path.join(work, "{}.p{}.hdf".format(name, plan))
    os.replace(os.path.join(work, tmp), out)
    return out


# results -> the Runner grid
TERRAIN_Z_SETTING = "'Terrain elevation units' (CLI: hecras-reexport --terrain-z)"


def own_terrain_unit(terrain, stage):
    """The elevation unit the Runner wrote its own HEC-RAS terrain in, or "": the run's
    _hecras/hecras_stage.json names the terrain (terrain_tif) and the model CRS (model_wkt), and
    hecras_model.write_terrain writes the model's project unit - feet for a feet model CRS,
    metres for a metre one (hecras_model.crs_units). Not the run report's dem_z_to_m: that is
    the DEM's unit, which the export converts to the project unit."""
    from . import gdal_io
    stage = stage or {}
    t, wkt = stage.get("terrain_tif"), stage.get("model_wkt")
    if not (terrain and t and wkt):
        return ""
    path = gdal_io._file(terrain)
    try:
        same = os.path.samefile(path, t)
    except OSError:
        same = os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(t))
    lin = gdal_io.linear_unit_m(wkt) if same else None
    if lin is None:
        return ""
    if abs(lin - 1.0) < 1e-9:
        return gdal_io.Z_METERS
    if abs(lin - 0.3048) < 1e-6 or abs(lin - 1200.0 / 3937.0) < 1e-6:
        return gdal_io.Z_FEET
    return ""


def terrain_z_factor(terrain, z=None, stage=None):
    """(metres per terrain elevation unit, how, warning) of a HEC-RAS terrain. z: an explicit
    unit (gdal_io.Z_CHOICES) as given; else the unit the raster records; else, for the
    Runner's own terrain (own_terrain_unit, from the run's hecras_stage.json `stage`), the unit
    it was written in; else the CRS's linear unit as before Runner 3.10.88, with a warning
    naming the unit used (gdal_io.z_factor_or_guess). 3.10.89 review round 3: an untagged
    terrain (a RAS Mapper terrain in State Plane feet or UTM metres) stopped the import and the
    re-export, naming a 'DEM elevation units' those tools do not have."""
    from . import gdal_io
    z = z or gdal_io.Z_AUTO
    if gdal_io.base_choice(z) == gdal_io.Z_AUTO:
        try:
            got = gdal_io.recorded_z_unit(terrain)[0]
        except Exception:                                # noqa - unreadable: the read says so
            got = None
        own = own_terrain_unit(terrain, stage) if got == "" else ""
        if own:
            return (gdal_io._TO_M[own], "{} (the Runner's own HEC-RAS terrain, written in the "
                    "model's project units)".format(gdal_io.ZU.NAMES[own]), "")
    f, how, warn = gdal_io.z_factor_or_guess(terrain, z, TERRAIN_Z_SETTING)
    return f, how, ("HEC-RAS terrain " + warn) if warn else ""


# 3.10.92: how the terrain is read onto the output grid for the depth: the value at the
# centre of each grid cell (nearest source cell, no averaging). The WSE of a grid cell is
# the nearest HEC-RAS cell's to that same centre (hecras.cell_index), so depth, wet mask and
# arrival are all of one point; an average over a 30 m cell would mix the ground of the
# neighbouring HEC-RAS cells (other water surfaces) into it. 'average' was 3.10.79's.
TERRAIN_SAMPLE = "pixel_centre"
_SAMPLE_ALG = {"pixel_centre": "near", "average": "average"}
# 3.10.92: which terrain the 'terrain' depth basis reads: 'auto' (default) = the run's DEM
# (run_report.json input_files DEM, the 1 m LiDAR) when it is finer than the HEC-RAS model
# terrain (which hecras_model coarsens past max_terrain_cells), else the model terrain;
# 'dem' / 'model' force one (falling back to the other when it is missing)
TERRAIN_SOURCE_ENV = "NDBREACH_HECRAS_DEPTH_TERRAIN"
TERRAIN_SOURCES = ("auto", "dem", "model")
FINER_RATIO = 1.5


def terrain_on_grid(terrain, like_grid, z=None, stage=None, notes=None, sample=TERRAIN_SAMPLE):
    """3.10.79: the terrain HEC-RAS used (its GeoTIFF, any CRS, ft or m elevations) on the
    grid of `like_grid` (its CRS), in ft; NaN where it has no data. 3.10.92: sampled at each
    grid cell's centre (TERRAIN_SAMPLE; 'average' as 3.10.79). z: the elevation unit
    (gdal_io.Z_CHOICES), default from the raster (terrain_z_factor: its record, the Runner's
    record of its own terrain - stage, the run's hecras_stage.json - else its CRS's unit with
    a warning). `notes` (a list) receives how the unit was read and any warning."""
    from . import gdal_io
    a = gdal_io.read_like(terrain, like_grid, alg=_SAMPLE_ALG.get(sample, "near"))
    f, how, warn = terrain_z_factor(terrain, z, stage)
    if notes is not None:
        notes.append("HEC-RAS terrain elevations: {}.".format(how))
        if warn:
            notes.append(warn)
    return a * (f / 0.3048)


def terrain_source(env=None):
    """NDBREACH_HECRAS_DEPTH_TERRAIN: 'auto' (default), 'dem' or 'model'. Raises
    HecRasEngineError for anything else."""
    raw = str(_env(env).get(TERRAIN_SOURCE_ENV, "") or "auto").strip().lower()
    if raw not in TERRAIN_SOURCES:
        raise HecRasEngineError("{} {!r}: use 'auto', 'dem' or 'model'".format(
            TERRAIN_SOURCE_ENV, raw))
    return raw


def run_dem(run_dir):
    """(path or None, run report {}) of the run's DEM: run_dir/_breach_model/run_report.json
    settings.input_files.DEM (relative paths from run_dir)."""
    rep = _read_json(os.path.join(run_dir, hecras.MODEL_FOLDER, hecras.RUN_REPORT_JSON)) \
        if run_dir else {}
    p = ((rep.get("settings") or {}).get("input_files") or {}).get("DEM")
    if p and not os.path.isabs(p):
        p = os.path.join(run_dir, p)
    return (p if p and os.path.exists(p) else None), rep


def _quiet_open(path):
    """The raster opened without GDAL printing errors (a header read only)."""
    from . import gdal_io
    gdal = gdal_io._gdal()[0]
    gdal.PushErrorHandler("CPLQuietErrorHandler")
    try:
        return gdal_io.GS.open_raster(path)
    finally:
        gdal.PopErrorHandler()


def _cell_m(path):
    """A raster's cell size in metres (None when its CRS is not projected / unreadable)."""
    from . import gdal_io
    try:
        ds = _quiet_open(path)
        gt, wkt = ds.GetGeoTransform(), ds.GetProjection()
        ds = None
    except Exception:                                    # noqa - unknown: not compared
        return None
    u = gdal_io.linear_unit_m(wkt) if wkt else None
    return abs(gt[1]) * u if u else None


def vertical_datum(path):
    """The vertical CRS a raster records (a compound CRS), or ''."""
    try:
        ds = _quiet_open(path)
        srs = ds.GetSpatialRef()
        ds = None
        if srs is not None and srs.IsCompound():
            return str(srs.GetAttrValue("VERT_CS") or srs.GetAttrValue("VERT_DATUM") or
                       "compound CRS")
    except Exception:                                    # noqa - not recorded
        pass
    return ""


def fine_terrain_on_grid(run_dir, like_grid, model_terrain=None, z=None, stage=None,
                         notes=None, warnings=None, given=False, env=None, source=None,
                         sample=TERRAIN_SAMPLE, reader=None):
    """3.10.92: the ground (ft, (ny, nx) on like_grid) of the 'terrain' depth basis, and a
    record of it, or (None, record) when there is no terrain.

    The ground is the run's fine terrain at the centre of each grid cell (TERRAIN_SAMPLE):
    the run's DEM (run_dem: the 1 m LiDAR the HEC-RAS terrain was written from, with the
    run's dem_z_to_m and its reservoir carve depth subtracted as hecras_model.build_model
    does) when it is finer than the HEC-RAS model terrain `model_terrain`, else that model
    terrain (terrain_on_grid). NDBREACH_HECRAS_DEPTH_TERRAIN 'dem' / 'model' forces one.
    given=True: `model_terrain` was chosen by the user (hecras-reexport --terrain) and is
    used as it is; source: 'auto' / 'dem' / 'model' instead of the variable. Both are written with no vertical shift, so they are on the DEM's datum,
    the datum of the model's WSE (hecras.datum_check verifies it on the depth).
    `notes` / `warnings` (lists) receive what was read and any warning.

    3.10.92 review of #204: sample 'average' = the mean ground over each grid cell (the
    'terrain_mean' basis). `reader` (a list) receives a callable (x0, ytop, dx, nx, ny) ->
    the same ground (ft, carve subtracted) on any finer grid in like_grid's CRS (nearest
    terrain cell), for the 'terrain_max' and 'fine' bases (hecras_fine)."""
    from . import gdal_io
    from . import hecras_model as hm
    from . import reservoir_carve as rcarve
    notes = notes if notes is not None else []
    warnings = warnings if warnings is not None else []
    mt = model_terrain if model_terrain and os.path.exists(str(model_terrain)) else None
    want = "model" if given else (source or terrain_source(env))
    dem, report = (None, {}) if given else run_dem(run_dir)
    dem_cell = _cell_m(dem) if dem else None
    mt_cell = _cell_m(mt) if mt else None
    alg = _SAMPLE_ALG.get(sample, "near")
    rec = {"sample": sample, "source_setting": want, "source": None, "path": None,
           "cell_m": None, "run_dem": dem, "run_dem_cell_m": dem_cell, "model_terrain": mt,
           "model_terrain_cell_m": mt_cell, "z": None, "carve": None,
           "vertical_datum": None}
    finer = bool(dem and (mt is None or (dem_cell and mt_cell and
                                         dem_cell * FINER_RATIO < mt_cell)))
    use_dem = bool(dem) and (want == "dem" or (want == "auto" and finer) or mt is None)
    dx_m = like_grid.dx * ((gdal_io.linear_unit_m(like_grid.crs_wkt)
                            if like_grid.crs_wkt else None) or 1.0)
    t_ft = None
    if use_dem:
        try:
            a = gdal_io.read_like(dem, like_grid, alg=alg)
            zw = []
            f, how = hm._z_factor(report, dem, zw)
            warnings.extend(zw)
            t_ft = a * (f / 0.3048)
            ground_src = [dem, f / 0.3048, None]
            rc = report.get(rcarve.REPORT_KEY) or {}
            fn = (rc.get("files") or {}).get("depth")
            if rc.get("applied") and fn:
                cp = fn if os.path.isabs(fn) else os.path.join(run_dir, hecras.MODEL_FOLDER, fn)
                if os.path.exists(cp):
                    dep = gdal_io.read_like(cp, like_grid, alg=alg)
                    ground_src[2] = cp
                    dep = np.where(np.isfinite(dep) & (dep > 0), dep, 0.0)
                    t_ft = t_ft - dep / 0.3048
                    rec["carve"] = "the run's reservoir carve ({}) subtracted in {:,} grid " \
                        "cells".format(fn, int((dep > 0).sum()))
                else:
                    warnings.append("The run carved the reservoir bottom but its depth raster "
                                    "{} is missing: the terrain depth there is on the DEM as "
                                    "it is (the lidar water surface).".format(fn))
            rec.update(source="run_dem", path=dem, cell_m=dem_cell,
                       z="{} (the run's DEM elevation unit)".format(how or "metres"))
        except Exception as e:                           # noqa - the model terrain then
            warnings.append("The run's DEM {} could not be read for the terrain depth ({}: {}); "
                            "the HEC-RAS model terrain is used.".format(dem, type(e).__name__, e))
            t_ft = None
    if t_ft is None and mt is not None:
        tn = []
        t_ft = terrain_on_grid(mt, like_grid, z=z, stage=stage, notes=tn, sample=sample)
        ground_src = [mt, terrain_z_factor(mt, z, stage)[0] / 0.3048, None]
        rec.update(source="given" if given else "hecras_terrain", path=mt, cell_m=mt_cell,
                   z=tn[0] if tn else None)
        warnings.extend(tn[1:])
        if not given and dem and dem_cell and mt_cell and dem_cell * FINER_RATIO < mt_cell:
            warnings.append("The terrain depth is on the HEC-RAS model terrain ({:.2f} m cells), "
                            "coarser than the run's DEM ({:.2f} m).".format(mt_cell, dem_cell))
        elif not given and not dem:
            notes.append("The run's DEM is not recorded or not found (run_report.json "
                         "input_files DEM): the terrain depth is on the HEC-RAS model terrain.")
    if t_ft is None:
        return None, rec
    if reader is not None:
        reader.append(_ground_reader(ground_src[0], ground_src[1], ground_src[2],
                                     like_grid.crs_wkt))
    vd = vertical_datum(rec["path"])
    vd_mt = vertical_datum(mt) if mt and mt != rec["path"] else ""
    if vd and vd_mt and vd != vd_mt:
        warnings.append("TERRAIN DATUM MISMATCH: the terrain {} records the vertical datum {} "
                        "but the HEC-RAS model terrain {} records {}.".format(
                            rec["path"], vd, mt, vd_mt))
    rec["vertical_datum"] = vd or ("not recorded in the raster; the HEC-RAS terrain is written "
                                   "from the run's DEM with no vertical shift, so the WSE is on "
                                   "the DEM's datum (checked against the model's cell minimum "
                                   "elevations: datum_check)")
    cell = "{:.2f} m cells".format(rec["cell_m"]) if rec["cell_m"] else "cells of unknown size"
    notes.append("Terrain depth ground: {} {} ({}), {} each {:.1f} m "
                 "grid cell{}; elevations {}.".format(
                     {"run_dem": "the run's DEM", "hecras_terrain": "the HEC-RAS model terrain",
                      "given": "the terrain given"}[rec["source"]], rec["path"], cell,
                     "averaged over" if sample == "average" else "sampled at the centre of",
                     dx_m,
                     ("; " + rec["carve"]) if rec["carve"] else "", rec["z"]))
    return t_ft, rec


def _ground_reader(path, to_ft, carve=None, crs_wkt=None):
    """(x0, ytop, dx, nx, ny) -> the ground (ft) of raster `path` x to_ft on that grid (CRS
    crs_wkt), nearest terrain cell, minus the reservoir carve depth raster `carve` (m)."""
    from . import gdal_io

    from .grid import Grid

    def read(x0, ytop, dx, nx, ny):
        g = Grid(np.zeros((int(ny), int(nx)), dtype=np.float32), x0, ytop, dx, crs_wkt=crs_wkt)
        a = gdal_io.read_like(path, g, alg="near") * to_ft
        if carve:
            dep = gdal_io.read_like(carve, g, alg="near")
            a = a - np.where(np.isfinite(dep) & (dep > 0), dep, 0.0) / 0.3048
        return a
    read.path = path
    return read


def terrain_sample(basis):
    """How the terrain is read onto the output grid for a depth basis: 'average' for
    'terrain_mean', else at the grid cell's centre (the fine bases read it again finer)."""
    return "average" if basis == hecras.DEPTH_BASIS_TERRAIN_MEAN else TERRAIN_SAMPLE


def fine_options(basis, like_grid, tinfo, reader, folder=None, environ=None, rasters=None):
    """The `fine` dict of hecras.terrain_depth for the terrain_max / fine bases (None for the
    others or without a ground reader): k from the output cell and the terrain's cell size,
    the 'fine' aggregation (hecras_fine.FINE_AGG_ENV) and, for 'fine', the fine rasters
    written into `folder` unless NDBREACH_HECRAS_FINE_RASTER=0 or rasters=False."""
    from . import gdal_io, hecras_fine
    if basis not in hecras.FINE_BASES or not reader:
        return None
    dx_m = like_grid.dx * ((gdal_io.linear_unit_m(like_grid.crs_wkt)
                            if like_grid.crs_wkt else None) or 1.0)
    k = hecras_fine.sub_factor(dx_m, (tinfo or {}).get("cell_m"))
    on = hecras_fine.fine_rasters_on(rasters, environ)
    return {"ground": reader[0], "k": k, "agg": hecras_fine.fine_agg(None, environ),
            "rasters": hecras_fine.gdal_rasters(folder, like_grid.crs_wkt)
            if (basis == hecras.DEPTH_BASIS_FINE and folder and on) else None,
            "rasters_on": bool(on and basis == hecras.DEPTH_BASIS_FINE)}


def results(hdf, like_grid, arrival_m=ARRIVAL_DEPTH_FT * 0.3048, t0_hr=0.0, to_grid_xy=None, area=None,
            units=None, wet_m=0.003, terrain=None, info=None, depth_basis=None, fine=None,
            units_fallback=None):
    """The HEC-RAS maxima on the Runner grid as the workflow's final arrays, SI:
    {'depth' m, 'velocity' m/s, 'wse' m, 'arrival' h after breach initiation}, NaN where
    dry or outside the mesh. to_grid_xy(xy (n,2)) -> (n,2) maps the HEC-RAS model CRS to the
    grid's (None when they are the same).

    3.10.84 depth_basis (hecras.depth_basis: None = NDBREACH_HECRAS_DEPTH_BASIS, else
    'terrain' since 3.10.92): 'cell_min' = the nearest HEC-RAS cell's max WSE minus that
    cell's minimum terrain elevation; 'terrain' (the default) = minus the terrain at the
    centre of each grid cell, which needs `terrain` (a terrain GeoTIFF, read with
    terrain_on_grid, or an (ny, nx) array of the ground in ft on like_grid, e.g.
    fine_terrain_on_grid's); without one it falls back to 'cell_min' and says so in
    info['notes']. A terrain on another datum / unit raises hecras.DatumMismatch for
    'terrain' (hecras.datum_check). The wet mask and the arrival time always follow the depth used
    (hecras.terrain_depth). `info` (a dict) receives the read details, 'depth_basis',
    'depth_basis_requested', and the depth of the other basis (m) as 'other_depth_m' with
    'other_basis' (None when it cannot be made: 'terrain' without a terrain).

    3.10.92 review of #204: 'terrain_mean' (pass the MEAN ground per grid cell as `terrain`),
    'terrain_max' and 'fine' (they also need `fine`, fine_options(); without it they fall
    back to 'terrain' and say so). info 'fine' holds the fine record (hecras_fine)."""
    FT = 0.3048
    shape = (like_grid.ny, like_grid.nx)
    want = hecras.depth_basis(depth_basis)
    t_ft = None
    if terrain is not None:
        t_ft = terrain_on_grid(terrain, like_grid) if isinstance(terrain, str) else \
            np.asarray(terrain, dtype=float)
    basis = want if (want == hecras.DEPTH_BASIS_CELL_MIN or t_ft is not None) else \
        hecras.DEPTH_BASIS_CELL_MIN
    fell = None
    if basis in hecras.FINE_BASES and not (fine and fine.get("ground")):
        basis, fell = hecras.DEPTH_BASIS_TERRAIN, (
            "Depth basis '{}' was asked for but the fine terrain could not be read: the depth "
            "is the terrain at each grid cell's centre ('terrain').".format(want))
    a, minfo = hecras.terrain_depth(hdf, like_grid.x0, like_grid.y0, like_grid.dx,
                                    like_grid.nx, like_grid.ny, t_ft, area=area,
                                    units=units, arrival_depth_ft=arrival_m / FT,
                                    t0_hr=t0_hr, wet_ft=wet_m / FT, to_grid_xy=to_grid_xy,
                                    basis=basis, fine=fine, units_fallback=units_fallback)
    d_cmin = minfo.pop("depth_cell_min")
    d_terr = minfo.pop("depth_terrain")
    if fell:
        minfo["notes"] = list(minfo.get("notes") or []) + [fell]
    elif basis != want:
        minfo["notes"] = list(minfo.get("notes") or []) + [
            "Depth basis '{}' was asked for but there is no terrain: the depth is the "
            "HEC-RAS cell's minimum elevation basis ('cell_min').".format(want)]
    if info is not None:
        info.update(minfo)
        info["depth_basis_requested"] = want
        if basis == hecras.DEPTH_BASIS_CELL_MIN:
            info["other_basis"] = hecras.DEPTH_BASIS_TERRAIN if d_terr is not None else None
            info["other_depth_m"] = None if d_terr is None else d_terr * FT
        else:
            info["other_basis"] = hecras.DEPTH_BASIS_CELL_MIN
            info["other_depth_m"] = d_cmin * FT
    nan = np.full(shape, np.nan)
    d = np.asarray(a.get("depth", nan), float) * FT
    wet = np.isfinite(d) & (d > wet_m)
    arr = np.asarray(a.get("arrival", nan), float)
    return {"depth": np.where(wet, d, np.nan),
            "velocity": np.where(wet, np.asarray(a.get("velocity", nan), float) * FT, np.nan),
            "arrival": np.where(wet & np.isfinite(arr), np.clip(arr, 0.0, None), np.nan),
            "wse": np.where(wet, np.asarray(a.get("wse", nan), float) * FT, np.nan)}


# ---------------------------------------------------------------------------- run quality
# 3.173.0: HEC-RAS's own checks of a finished run, read from the plan HDF. Before, the run
# health card of a HEC-RAS tier run graded the LISFLOOD-FP screening pass (its volume error and
# its edge depth): nothing read HEC-RAS's volume accounting or the water standing against the
# 2D area's closed walls (docs/Fix_campaign_report.md section 14).
VOLUME_GROUP = "Results/Unsteady/Summary/Volume Accounting"         # HEC-RAS 6 and later
VOLUME_ATTRS = {"error": "Error", "error_pct": "Error Percent",
                "inflow": "Total Boundary Flux of Water In",
                "outflow": "Total Boundary Flux of Water Out",
                "start": "Volume Starting", "end": "Volume Ending"}
LEGACY_GROUP = "Results/Unsteady/Summary"                           # HEC-RAS 5.x
LEGACY_ATTRS = {"error": "Vol Accounting Error", "error_pct": "Vol Accounting Error Percentage"}
WALL_NEAR_CELLS = 2.0          # a perimeter cell this many cells from a BC line is at that line


def _attr_num(at, key):
    v = at.get(key)
    if v is None:
        return None
    try:
        v = float(np.asarray(v).reshape(-1)[0])
    except (TypeError, ValueError, IndexError):
        return None
    return v if math.isfinite(v) else None


def volume_accounting(f):
    """HEC-RAS's whole-model volume accounting of the run (an open h5py-like file), or None
    when the file has none: {'error', 'error_pct', 'inflow', 'outflow', 'start', 'end' (in
    'units', HEC-RAS's own, e.g. 'Acre Feet'), 'outflow_pct' (outflow over inflow, %),
    'source' (the group read)}. 'error_pct' is HEC-RAS's own 'Error Percent'."""
    for path, names in ((VOLUME_GROUP, VOLUME_ATTRS), (LEGACY_GROUP, LEGACY_ATTRS)):
        try:
            grp = f[path]
        except (KeyError, TypeError):
            continue
        at = hecras._attrs(grp)
        out = {k: _attr_num(at, a) for k, a in names.items()}
        if out.get("error_pct") is None:
            continue
        unit = at.get("Vol Accounting in", at.get("Vol Accounting"))
        unit = hecras._text(unit).strip() if unit is not None else ""
        out["units"] = re.sub(r"^\s*Volume Accounting in\s+", "", unit) or None
        vin, vout = out.get("inflow"), out.get("outflow")
        out["outflow_pct"] = (round(100.0 * vout / vin, 3) if vin and vout is not None
                              and vin > 0 else None)
        out["source"] = path
        return out
    return None


def _dist_to_lines(x, y, lines):
    """Distance from each (x, y) to the nearest segment of any polyline in `lines`."""
    best = np.full(len(x), np.inf)
    for ln in lines:
        p = np.asarray(ln, float).reshape(-1, 2)
        if len(p) == 1:
            best = np.minimum(best, np.hypot(x - p[0, 0], y - p[0, 1]))
            continue
        for (ax, ay), (bx, by) in zip(p[:-1], p[1:]):
            dx, dy = bx - ax, by - ay
            L2 = dx * dx + dy * dy
            t = np.clip(((x - ax) * dx + (y - ay) * dy) / L2, 0.0, 1.0) if L2 > 0 else 0.0
            best = np.minimum(best, np.hypot(x - (ax + t * dx), y - (ay + t * dy)))
    return best


def _real_cell_count(f, area, fallback):
    """'Cell Count' of the 2D area from Geometry/2D Flow Areas/Attributes (the cells after it
    in Cells Center Coordinate are HEC-RAS's perimeter ghost cells), else `fallback`."""
    try:
        att = np.atleast_1d(f["Geometry/2D Flow Areas/Attributes"][()])
        for row in att:
            if hecras._norm(hecras._text(row["Name"])) == hecras._norm(area):
                return int(row["Cell Count"])
    except Exception:                                    # noqa - an older or stand-in file
        pass
    return fallback


def wall_depth(f, mesh, area, lines=(), near=None, cat=None):
    """The deepest water (ft) in the 2D area's cells along a closed wall: the cells with a face
    on the perimeter (a face to a ghost cell or to no cell in Faces Cell Indexes) farther than
    `near` (model units) from every line in `lines` (the boundary-condition and connection
    lines, where water is meant to cross). None when the file has no face table.
    {'max_ft', 'xy' (where), 'wall_cells', 'wet_cells' (over 0.1 ft), 'near'}."""
    lay = hecras.discover(cat or hecras.Catalog(f), area)
    if lay["face_cells"] is None:
        return None
    fc = np.asarray(hecras._read(lay["face_cells"][1]))
    if fc.ndim != 2 or fc.shape[1] < 2:
        return None
    n = _real_cell_count(f, lay["area"], mesh.n)
    n = min(n, mesh.n)
    a, b = fc[:, 0].astype(np.int64), fc[:, 1].astype(np.int64)
    out_a = (a < 0) | (a >= n)
    out_b = (b < 0) | (b >= n)
    edge = np.concatenate([a[out_b & ~out_a], b[out_a & ~out_b]])
    cells = np.unique(edge[(edge >= 0) & (edge < n)])
    if lines and near:
        d = _dist_to_lines(mesh.x[cells], mesh.y[cells], lines)
        cells = cells[d > near]
    rec = {"wall_cells": int(len(cells)), "near": near, "max_ft": 0.0, "xy": None,
           "wet_cells": 0}
    if not len(cells):
        return rec
    dep = np.nan_to_num(np.asarray(mesh.fields["depth"], float)[cells], nan=0.0)
    k = int(np.argmax(dep))
    rec.update(max_ft=round(float(dep[k]), 2), wet_cells=int(np.sum(dep > 0.1)),
               xy=[round(float(mesh.x[cells[k]]), 1), round(float(mesh.y[cells[k]]), 1)])
    return rec


def run_quality(hdf, lines=(), near=None, area=None, units_fallback=None):
    """HEC-RAS's own checks of a finished run, for hecras_stage.json 'quality' and the run
    health card: {'volume': volume_accounting(), 'walls': wall_depth(), 'max_ws_error_ft',
    'notes'}. Never raises: what cannot be read is None with the reason in 'notes'."""
    out = {"volume": None, "walls": None, "max_ws_error_ft": None, "notes": []}
    try:
        f, close = hecras._open_hdf(hdf)
    except hecras.HecRasError as e:
        out["notes"].append(str(e))
        return out
    try:
        try:
            out["volume"] = volume_accounting(f)
            if out["volume"] is None:
                out["notes"].append("The plan HDF has no volume accounting ({}).".format(
                    VOLUME_GROUP))
        except Exception as e:                           # noqa - a report, not a gate
            out["notes"].append("Volume accounting: {}: {}".format(type(e).__name__, e))
        try:
            mesh = hecras.read_mesh(f, area, want_arrival=False, units_fallback=units_fallback)
            cat = hecras.Catalog(f)
            out["walls"] = wall_depth(f, mesh, mesh.info.get("area") or area, lines, near, cat)
            if out["walls"] is None:
                out["notes"].append("The plan HDF has no Faces Cell Indexes; the depth on the "
                                    "closed walls was not measured.")
            err = cat.find(("maximum", "water surface", "error"), area=mesh.info.get("area"))
            if err:
                v, _ = hecras._values(hecras._read(err[0][1]))
                v = hecras._clean(v[:mesh.n]) * hecras._unit_factor(
                    cat.units_of(err[0][0]) or units_fallback or "us")
                if np.isfinite(v).any():
                    out["max_ws_error_ft"] = round(float(np.nanmax(np.abs(v))), 3)
        except Exception as e:                           # noqa - a report, not a gate
            out["notes"].append("Closed-wall depth: {}: {}".format(type(e).__name__, e))
    finally:
        close()
    return out


def quality_log_lines(q):
    """The Runner log's lines for run_quality()'s record."""
    out = []
    v = (q or {}).get("volume")
    if v:
        out.append("HEC-RAS volume accounting: error {:.3g}% ({:,.1f} {}){}.".format(
            v["error_pct"], v.get("error") or 0.0, v.get("units") or "",
            "; {:.1f}% of the inflow left through the outflow lines".format(v["outflow_pct"])
            if v.get("outflow_pct") is not None else ""))
    w = (q or {}).get("walls")
    if w:
        out.append("HEC-RAS closed walls: deepest water {:.2f} ft{}; {:,} of {:,} wall cells "
                   "over 0.1 ft.".format(w["max_ft"], " at {:.1f}, {:.1f}".format(*w["xy"])
                                         if w.get("xy") else "", w["wet_cells"],
                                         w["wall_cells"]))
    if (q or {}).get("max_ws_error_ft") is not None:
        out.append("HEC-RAS largest cell water-surface error: {:.3g} ft.".format(
            q["max_ws_error_ft"]))
    out += ["WARNING: HEC-RAS run check: " + n for n in (q or {}).get("notes") or []]
    return out


def quality_lines(model, inflow_bc=None):
    """The lines where water is meant to cross the 2D area's edge, in model units: the
    normal-depth line, the extra outflow lines, the dam connection and the inflow BC line."""
    out = []
    for ln in ([getattr(model, "bc_line", None), getattr(model, "conn_line", None)] +
               [o.get("line") for o in (getattr(model, "outflow_lines", None) or [])] +
               [(inflow_bc or {}).get("line")]):
        if ln is not None and len(ln) >= 1:
            out.append([tuple(map(float, q[:2])) for q in ln])
    return out


def write_results(arrays, like_grid, writer, folder, names=None):
    """Writes the arrays under workflow.FINAL_NAMES in ft, ft/s and hours (what ND Dam Hazard
    reads). Returns {kind: path}."""
    from . import workflow
    names = names or workflow.FINAL_NAMES
    out = {}
    for kind, arr in arrays.items():
        p = os.path.join(folder, names[kind])
        writer(like_grid.like(workflow._to_us(kind, arr), np.nan), p)
        out[kind] = p
    return out


def transformer(src_wkt, dst_wkt):
    """xy (n,2) from one CRS to another with OSR (GDAL), or None when they are the same."""
    if not src_wkt or not dst_wkt or src_wkt == dst_wkt:
        return None
    from . import hecras_model as hm
    return hm.transformer(hm.srs_from(src_wkt), hm.srs_from(dst_wkt))


# the Runner stage (TIER_HECRAS)
LISFLOOD_PREFIX = "LISFLOOD-FP "


def run_stage(dam_folder, final_paths, writer, st, log=None, env=None, d=None,
              unattended=False, cancel=None):
    """After a LISFLOOD-FP run (workflow.run_dam with TIER_HECRAS): keeps its final rasters
    as 'LISFLOOD-FP <name>', builds, preprocesses and computes the HEC-RAS 2D model, and
    writes the HEC-RAS maxima under FINAL_NAMES on the same grid. Returns {'final': {kind:
    path}, 'warnings': [...], 'hdf': path, 'project': folder}. `unattended` (audit R6): a
    batch / chain / CLI-batch run, whose wall-clock limit defaults to BATCH_TIMEOUT_S.
    audit M18 (3.17.7): `cancel` (fb.cancel / the CLI's Ctrl-C flag) reaches the Wine
    preprocess and RasUnsteady; a cancel raises lisflood.Cancelled."""
    from . import gdal_io
    log = log or (lambda m: None)
    # 3.10.84: an unknown depth basis (RunSettings.hecras_depth_basis or NDBREACH_HECRAS_
    # DEPTH_BASIS) stops the stage here, before the model is built and computed
    try:
        hecras.depth_basis(getattr(st, "hecras_depth_basis", None))
    except hecras.HecRasError as e:
        raise HecRasEngineError(str(e))
    d = d or require(env)
    dp = final_paths.get("depth")
    if not dp or not os.path.exists(dp):
        raise HecRasEngineError("the LISFLOOD-FP run wrote no final depth raster (write_final)")
    like = gdal_io.read_grid(dp)
    for kind, p in final_paths.items():
        if p and os.path.exists(p):
            shutil.copy2(p, os.path.join(os.path.dirname(p),
                                         LISFLOOD_PREFIX + os.path.basename(p)))
    stamp = time.strftime("%Y%m%d_%H%M%S")
    proj = os.path.join(d["prefix"], "drive_c", "ndbreach",
                        "{}_{}".format(os.path.basename(os.path.normpath(dam_folder)), stamp))
    # v3.10.22: the Runner's 'Refine HEC-RAS mesh with Gmsh points' (off = the env / the grid)
    opts = {"mesh_seeds": "gmsh"} if getattr(st, "hecras_mesh_seeds", None) == "gmsh" else None
    # the Runner's 'HEC-RAS dam line follows the crest' unticked: the straight dam line
    if getattr(st, "hecras_dam_axis", None) == "straight":
        opts = dict(opts or {}, dam_axis="straight")
    r = write_project(dam_folder, proj, log=log, env=env, options=opts)   # NDBREACH_HECRAS_INFLOW_MODE
    name = r["model"].name
    dflt = unattended_default(unattended)                  # audit R6
    ck = {"cancel": cancel} if cancel is not None else {}   # audit M18
    times = preprocess(proj, name, d=d, env=env, terrain_tif=r["paths"]["terrain_tif"],
                       prj=r["paths"]["projection"], log=log, default_timeout=dflt, **ck)
    lim = {}
    try:
        hdf = compute(proj, name, d=d, env=env, log=log, limit=lim, default_timeout=dflt,
                      **ck)
    except HecRasTimeout as x:
        x.info = record_timeout(dam_folder, dict(x.info, project=proj), log=log)
        raise
    record_limit(dam_folder, lim, log=log)          # 3.10.48: 'none' or N s in the report
    keep = os.path.join(dam_folder, "_hecras")
    os.makedirs(keep, exist_ok=True)
    shutil.copy2(hdf, keep)
    tr = transformer(r["info"].get("model_wkt"), like.crs_wkt or r["info"].get("work_wkt"))
    # 3.10.92: depth, wet area and arrival from the actual terrain at each grid cell's centre
    # (default again: the run's fine DEM, fine_terrain_on_grid) or the HEC-RAS cell's minimum
    # terrain elevation (hecras_depth_basis / NDBREACH_HECRAS_DEPTH_BASIS = 'cell_min', the
    # 3.10.84 default); the terrain also gives the other basis for comparison in
    # hecras_stage.json
    terrain = r["paths"].get("terrain_tif")
    if not (terrain and os.path.exists(terrain)):
        terrain = None
    arrival_ft = float(getattr(st, "arrival_depth_ft", ARRIVAL_DEPTH_FT))
    tnotes, twarn = [], []
    want_basis = getattr(st, "hecras_depth_basis", None)
    basis_req = hecras.depth_basis(want_basis)
    sample = terrain_sample(basis_req)        # 3.10.92: 'terrain_mean' averages the ground
    reader = []
    try:
        t_ft, tinfo = fine_terrain_on_grid(
            dam_folder, like, model_terrain=terrain, notes=tnotes, warnings=twarn, env=env,
            stage={"terrain_tif": terrain, "model_wkt": r["info"].get("model_wkt")},
            sample=sample, reader=reader)
    except Exception as e:                       # noqa - the cell minimum then, said loudly
        t_ft, tinfo = None, {"source": None, "error": "{}: {}".format(type(e).__name__, e)}
        twarn.append("The terrain for the depth could not be read ({}); the depth is on the "
                     "HEC-RAS cell minimum.".format(tinfo["error"]))
    for n in tnotes + ["WARNING: " + w for w in twarn]:
        log(n)
    rinfo = {}
    datum_stop = fine_stop = None
    # 3.10.92: terrain_max / fine at the fine terrain's resolution; the fine rasters of
    # 'fine' go into _hecras/ (NDBREACH_HECRAS_FINE_RASTER=0 skips them)
    fine = fine_options(basis_req, like, tinfo, reader, folder=keep, environ=env)
    hu = hecras.project_units(r["info"].get("model_wkt"))
    t_fine = time.time()
    try:
        try:
            arr = results(hdf, like, arrival_m=arrival_ft * 0.3048, t0_hr=results_t0_hr(r),
                          to_grid_xy=tr, terrain=t_ft, info=rinfo, depth_basis=want_basis,
                          fine=fine, units_fallback=hu)
        except hecras.DatumMismatch:
            raise
        except hecras.HecRasError as e:
            if fine is None:
                raise
            # the fine basis could not be made (memory limit, no scipy): the model has run,
            # so keep the per-pixel terrain basis and say so loudly
            fine_stop = str(e)
            log("WARNING: " + fine_stop)
            rinfo = {}
            arr = results(hdf, like, arrival_m=arrival_ft * 0.3048, t0_hr=results_t0_hr(r),
                          to_grid_xy=tr, terrain=t_ft, info=rinfo,
                          depth_basis=hecras.DEPTH_BASIS_TERRAIN, units_fallback=hu)
            rinfo["depth_basis_requested"] = basis_req
    except hecras.DatumMismatch as e:
        # the model has run (maybe for hours): keep its results on the cell minimum and say
        # so loudly; the re-export (hecras-reexport) stops instead
        datum_stop = str(e)
        log("WARNING: " + datum_stop)
        rinfo = {}
        arr = results(hdf, like, arrival_m=arrival_ft * 0.3048, t0_hr=results_t0_hr(r),
                      to_grid_xy=tr, terrain=t_ft, info=rinfo,
                      depth_basis=hecras.DEPTH_BASIS_CELL_MIN, units_fallback=hu)
        rinfo["depth_basis_requested"] = hecras.depth_basis(want_basis)
    other_m = rinfo.pop("other_depth_m", None)
    compare = None
    if other_m is not None:
        acre = _cell_acres(like)
        compare = {"basis": rinfo.get("depth_basis"), "areas": _depth_areas(
            arr["depth"] / 0.3048, acre), "other_basis": rinfo.get("other_basis"),
            "other_areas": _depth_areas(other_m / 0.3048, acre)}
    final = write_results(arr, like, writer, dam_folder)
    cell = float(getattr(r["model"], "cell", 0.0) or 0.0)
    quality = run_quality(hdf, quality_lines(r["model"], r.get("inflow_bc")),
                          near=WALL_NEAR_CELLS * cell if cell > 0 else None, units_fallback=hu)
    for ln in quality_log_lines(quality):
        log(ln)
    # 3.212.0: read-only HEC-RAS QA of the finished plan HDF (size jumps, connected-cell
    # inverts, compute-message invert/weir/iteration records, steep channel faces, storage).
    # Failures here never stop a run that already computed; they go into quality and _hecras/.
    try:
        from . import hecras_qa
        g01 = next((os.path.join(proj, n) for n in os.listdir(proj)
                    if n.lower().endswith(".g01")), None) if os.path.isdir(proj) else None
        qa = hecras_qa.run_on_plan(hdf, out_dir=keep, g01=g01, units_fallback=hu)
        quality.update(hecras_qa.health_patch(qa))
        quality["qa"] = {k: qa.get(k) for k in ("status", "checks", "files", "area", "n_cells")
                         if k in qa}
        for ln in hecras_qa.log_lines(qa):
            log(ln)
    except Exception as e:                               # noqa - a report, not a gate
        quality.setdefault("notes", []).append(
            "HEC-RAS QA: {}: {}".format(type(e).__name__, e))
    rep = {"engine": "hecras", "hecras_version": "6.6", "platform": d["platform"],
           "quality": quality,
           "project": proj, "results_hdf": os.path.join(keep, os.path.basename(hdf)),
           "preprocess_s": times, "inflow_mode": r["inflow_mode"],
           "inflow_mode_requested": r.get("inflow_mode_requested"),
           "inflow_fallback": r.get("inflow_fallback"),
           "inflow_series": (r.get("inflow_bc") or {}).get("series"),
           "time_step": r["info"].get("time_step"),
           "hecras_time_limit": lim or None,
           "lisflood_rasters_kept_as": LISFLOOD_PREFIX + "<name>",
           # 3.10.79: what reexport_hecras_results needs to redo the rasters from the HDF
           "depth_basis": rinfo.get("depth_basis"),
           "depth_basis_requested": rinfo.get("depth_basis_requested"),
           "depth_basis_text": hecras.DEPTH_BASIS_TEXT.get(rinfo.get("depth_basis")),
           "depth_basis_compare": compare, "terrain_tif": terrain,
           # 3.10.92: the ground of the terrain basis (the run's DEM or the model terrain,
           # sampled at grid cell centres) and its datum / unit check
           "depth_terrain": tinfo, "terrain_sample": tinfo.get("sample") or sample,
           "datum_check": rinfo.get("datum_check"), "datum_stop": datum_stop,
           # 3.10.92: the terrain_max / fine record (fine points, aggregation, rasters, s)
           "depth_fine": _fine_record(rinfo.get("fine"), t_fine), "fine_stop": fine_stop,
           "depth_warnings": twarn + list(rinfo.get("datum_warnings") or []) +
           ([fine_stop] if fine_stop else []),
           "model_wkt": r["info"].get("model_wkt"), "t0_hr": results_t0_hr(r),
           "arrival_depth_ft": arrival_ft}
    atomicio.write_text(os.path.join(keep, "hecras_stage.json"), json.dumps(rep, indent=1))
    warns = ["Final rasters are from HEC-RAS 2D (preliminary engine; LISFLOOD-FP "
             "rasters kept as '{}...'). Review _hecras/hecras_stage.json."
             .format(LISFLOOD_PREFIX)]
    if r.get("inflow_fallback"):
        warns.append(r["inflow_fallback"]["note"])
    if datum_stop:
        warns.append("HEC-RAS depth is from each cell's minimum elevation: " + datum_stop)
    elif fine_stop:
        warns.append("HEC-RAS depth is from the terrain at each grid cell's centre: " +
                     fine_stop)
    elif rinfo.get("depth_basis_requested") in hecras.TERRAIN_BASES and t_ft is None:
        warns.append("HEC-RAS depth is from each cell's minimum elevation: the per-pixel "
                     "terrain basis was asked for but neither the run's DEM nor the model's "
                     "terrain GeoTIFF was found. Re-export with reexport_hecras_results and "
                     "the terrain.")
    warns.extend(twarn)
    if not datum_stop:
        warns.extend(rinfo.get("datum_warnings") or [])
    return {"final": final, "hdf": hdf, "project": proj, "report": rep, "warnings": warns}


# 3.10.79: re-export the rasters of a finished HEC-RAS run (no model run)
REEXPORT_JSON = "reexport.json"


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _find_terrain(dirs):
    """The model terrain GeoTIFF: <dir>/Terrain/*.tif, not HEC-RAS's processed
    'Terrain.<name>.tif' copies."""
    for d in dirs:
        if not d:
            continue
        td = os.path.join(d, "Terrain")
        if not os.path.isdir(td):
            continue
        tifs = sorted(n for n in os.listdir(td) if n.lower().endswith(".tif")
                      and not n.lower().startswith("terrain."))
        if tifs:
            return os.path.join(td, tifs[0])
    return None


def _fine_record(finfo, t_start=None):
    """The JSON record of hecras_fine's info: points, aggregation, rasters with their sizes
    on disk, and the seconds since t_start."""
    if not finfo:
        return None
    rec = dict(finfo)
    rec["raster_bytes"] = {k: (os.path.getsize(p) if os.path.exists(p) else None)
                           for k, p in (rec.get("rasters") or {}).items()}
    if t_start is not None:
        rec["seconds"] = round(time.time() - t_start, 1)
    return rec


def _depth_areas(d_ft, acre):
    """Wet / >= 0.1 ft / >= 1 ft areas (ac) of a depth grid in ft."""
    with np.errstate(invalid="ignore"):
        return {"wet_ac": float(np.sum(np.isfinite(d_ft) & (d_ft > 0.003 / 0.3048)) * acre),
                "ge_0p1ft_ac": float(np.sum(d_ft >= 0.1) * acre),
                "ge_1ft_ac": float(np.sum(d_ft >= 1.0) * acre)}


def reexport_hecras_results(run_dir, out_dir=None, hdf=None, terrain=None, like=None,
                            t0_hr=None, arrival_depth_ft=None, model_wkt=None,
                            terrain_z=None, overwrite=False, log=None, depth_basis=None,
                            fine_rasters=None):
    """Re-make the final HEC-RAS rasters of a finished run from its plan HDF and the model
    terrain (no HEC-RAS run): depth = max WSE minus the ground of the depth basis, the
    wet mask and arrival time on that depth (results(..., depth_basis=)).

    3.10.84 depth_basis: None = NDBREACH_HECRAS_DEPTH_BASIS, else 'terrain' (since 3.10.92;
    the actual terrain at each grid cell's centre: the run's fine DEM when it is finer than
    the model terrain, fine_terrain_on_grid); 'cell_min' = the cell's minimum terrain
    elevation (the 3.10.84 default). The terrain is read for both: with 'cell_min' it gives
    the comparison areas; it is required only for 'terrain'. A terrain on another vertical
    datum or unit than the model (hecras.datum_check) stops the 'terrain' basis
    (HecRasEngineError; NDBREACH_HECRAS_DATUM_CHECK=warn keeps it with a warning).

    run_dir: the dam folder (with _hecras/hecras_stage.json) or any folder holding the
    grid. Found there unless given: hdf (stage 'results_hdf', RESULTS_HDF_LOCATION.txt,
    _hecras/*.p??.hdf), terrain (given: used as it is; else the run's DEM when finer, else
    stage 'terrain_tif', <project>/Terrain/*.tif),
    like (the grid: 'Depth (Max).tif', else 'LISFLOOD-FP Depth (Max).tif'), model_wkt
    (stage, the project's hecras_engine.json, else the terrain's CRS), t0_hr (stage, else
    0) and arrival_depth_ft (stage, else 0.1). terrain_z: the terrain's elevation unit
    (gdal_io.Z_CHOICES; default terrain_z_factor: the raster's record, the stage's record of the
    Runner's own terrain, else the CRS's linear unit with a warning in 'warnings').

    Writes workflow.FINAL_NAMES and reexport.json (inputs, depth basis, areas old vs new)
    into out_dir, by default a NEW folder run_dir/_hecras/reexport_<UTC stamp>; it never
    replaces existing rasters unless overwrite=True. Returns the report dict.

    3.10.92 review of #204: also 'terrain_mean' (the mean ground over each grid cell),
    'terrain_max' (the deepest fine-terrain point of each grid cell; conservative) and 'fine'
    (the WSE interpolated between the cell centres minus the fine terrain, an approximation
    of RAS Mapper's sloped surface; writes hecras_fine.FINE_NAMES at the terrain's
    resolution too unless fine_rasters=False / NDBREACH_HECRAS_FINE_RASTER=0, and the grid
    cells by max or mean, NDBREACH_HECRAS_FINE_AGG). All run the same datum check."""
    from . import gdal_io, workflow
    say = log or (lambda m: None)
    run_dir = os.path.abspath(run_dir)
    stage = _read_json(os.path.join(run_dir, "_hecras", "hecras_stage.json"))
    proj = stage.get("project")
    if hdf is None:
        hdf = stage.get("results_hdf")
        if not (hdf and os.path.exists(hdf)):
            loc = os.path.join(run_dir, "_hecras", "RESULTS_HDF_LOCATION.txt")
            hdf = None
            if os.path.exists(loc):
                for line in open(loc, encoding="utf-8", errors="replace"):
                    m = re.search(r"(/\S.*?\.p\d\d\.hdf)", line)
                    if m and os.path.exists(m.group(1)):
                        hdf = m.group(1)
                        break
        if hdf is None:
            for d in (os.path.join(run_dir, "_hecras"), run_dir):
                if os.path.isdir(d):
                    c = sorted(n for n in os.listdir(d) if re.search(r"\.p\d\d\.hdf$", n))
                    if c:
                        hdf = os.path.join(d, c[0])
                        break
    if not (hdf and os.path.exists(hdf)):
        raise HecRasEngineError("no HEC-RAS plan HDF (.p01.hdf) found for {}; pass hdf=".format(
            run_dir))
    hdf_dir = os.path.dirname(os.path.abspath(hdf))
    proj = proj or os.path.dirname(hdf_dir)
    given = terrain is not None
    if terrain is None:
        terrain = stage.get("terrain_tif")
        if not (terrain and os.path.exists(terrain)):
            terrain = _find_terrain([proj, hdf_dir, os.path.dirname(hdf_dir),
                                     os.path.join(run_dir, "_hecras", "model")])
    basis = hecras.depth_basis(depth_basis)
    if given and not os.path.exists(str(terrain)):
        raise HecRasEngineError("the terrain {} does not exist".format(terrain))
    if not (terrain and os.path.exists(terrain)):
        terrain = None
    if terrain is None and not given and run_dem(run_dir)[0] is None and \
            basis in hecras.TERRAIN_BASES:
        raise HecRasEngineError("no terrain found for the 'terrain' depth basis (the run's DEM, "
                                "_breach_model/run_report.json input_files DEM, nor the HEC-RAS "
                                "terrain GeoTIFF <project>/Terrain/*.tif); pass terrain=, or "
                                "use the 'cell_min' depth basis")
    if like is None:
        for n in (workflow.FINAL_NAMES["depth"], LISFLOOD_PREFIX + workflow.FINAL_NAMES["depth"]):
            if os.path.exists(os.path.join(run_dir, n)):
                like = os.path.join(run_dir, n)
                break
    if not like:
        raise HecRasEngineError("no grid raster ('Depth (Max).tif') in {}; pass like=".format(
            run_dir))
    eng = _read_json(os.path.join(proj, "hecras_engine.json")) if proj else {}
    if model_wkt is None:
        model_wkt = stage.get("model_wkt") or eng.get("model_wkt")
        if not model_wkt and terrain:
            gdal, _ = gdal_io._gdal()
            ds = gdal_io.GS.open_raster(terrain)
            model_wkt = ds.GetProjection() or None
            ds = None
    if t0_hr is None:
        t0_hr = stage.get("t0_hr")
        if t0_hr is None:
            t0_hr = float(((eng.get("inflow_bc") or {}).get("t_ref_hr")) or 0.0)
    if arrival_depth_ft is None:
        arrival_depth_ft = float(stage.get("arrival_depth_ft") or ARRIVAL_DEPTH_FT)

    if out_dir is None:
        out_dir = os.path.join(run_dir, "_hecras", "reexport_" +
                               datetime.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ"))
    out_dir = os.path.abspath(out_dir)
    names = workflow.FINAL_NAMES
    from . import hecras_fine
    clash = [n for n in list(names.values()) + [REEXPORT_JSON] +
             (list(hecras_fine.FINE_NAMES.values()) if basis == hecras.DEPTH_BASIS_FINE else [])
             if os.path.exists(os.path.join(out_dir, n))]
    if clash and not overwrite:
        raise HecRasEngineError("{} already holds {}; choose another out_dir or pass "
                                "overwrite=True".format(out_dir, ", ".join(clash)))

    grid = gdal_io.read_grid(like)
    tr = transformer(model_wkt, grid.crs_wkt) if model_wkt and grid.crs_wkt else None
    tnotes, twarn = [], []
    # an explicit terrain_z is the unit of the HEC-RAS terrain: that terrain is read then
    zsrc = "model" if terrain_z and gdal_io.base_choice(terrain_z) != gdal_io.Z_AUTO else None
    sample = terrain_sample(basis)
    reader = []
    t_ft, tinfo = fine_terrain_on_grid(run_dir, grid, model_terrain=terrain, z=terrain_z,
                                       stage=stage, notes=tnotes, warnings=twarn, given=given,
                                       source=zsrc, sample=sample, reader=reader)
    if t_ft is None and basis in hecras.TERRAIN_BASES:
        raise HecRasEngineError("the terrain for the 'terrain' depth basis could not be read "
                                "({}); pass terrain=, or use the 'cell_min' depth basis".format(
                                    "; ".join(twarn) or "no terrain"))
    for n in tnotes + ["WARNING: " + w for w in twarn]:
        say(n)
    info = {}
    say("Reading {} (depth basis {})".format(hdf, basis))
    hst = os.stat(hdf)          # 3.10.84: recorded, so a later model run shows it is stale
    fine = fine_options(basis, grid, tinfo, reader, folder=out_dir, rasters=fine_rasters)
    if basis in hecras.FINE_BASES and fine is None:
        raise HecRasEngineError("the fine terrain for the '{}' depth basis could not be read; "
                                "pass terrain=, or use the 'terrain' basis".format(basis))
    t_fine = time.time()
    try:          # 3.10.92: a terrain on another datum / unit stops the terrain basis here
        arr = results(hdf, grid, arrival_m=float(arrival_depth_ft) * 0.3048,
                      t0_hr=float(t0_hr), to_grid_xy=tr, terrain=t_ft, info=info,
                      depth_basis=basis, fine=fine,
                      units_fallback=hecras.project_units(model_wkt))
    except hecras.HecRasError as e:     # DatumMismatch, the fine basis's limit / scipy
        raise HecRasEngineError(str(e))
    for w in info.get("datum_warnings") or []:
        say("WARNING: " + w)
    os.makedirs(out_dir, exist_ok=True)
    writer = gdal_io.GeoTiffWriter(grid.crs_wkt)
    paths = write_results(arr, grid, writer, out_dir)

    acre = _cell_acres(grid)
    other_m = info.pop("other_depth_m", None)
    new_ft = arr["depth"] / 0.3048
    by_basis = {info.get("depth_basis"): _depth_areas(new_ft, acre)}
    if other_m is not None:
        by_basis[info.get("other_basis")] = _depth_areas(other_m / 0.3048, acre)
    ver = getattr(workflow, "VERSION", None)
    rep = {"reexport": "hecras", "runner": ver,
           "when_utc": datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z",
           "run_dir": run_dir, "results_hdf": hdf, "terrain_tif": terrain, "grid": like,
           # 3.10.84: the HDF as it was read (DamSafety Hazard 2.18.63 skips a re-export whose
           # HDF has changed since, e.g. the model was run again into the same _hecras copy)
           "results_hdf_stat": {"size": int(hst.st_size), "mtime": float(hst.st_mtime)},
           "t0_hr": float(t0_hr), "arrival_depth_ft": float(arrival_depth_ft),
           "depth_basis": info.get("depth_basis"),
           "depth_basis_stage": stage.get("depth_basis"),
           "method": hecras.DEPTH_BASIS_TEXT.get(info.get("depth_basis")) +
           ("; nearest HEC-RAS cell per grid cell"
            if info.get("depth_basis") not in hecras.FINE_BASES else "") +
           "; wet and arrival on that depth",
           "no_terrain_cells": info.get("no_terrain_cells"),
           # 'areas_new' = the basis written; one entry per basis that could be made
           "areas_new": by_basis[info.get("depth_basis")], "areas_by_basis": by_basis,
           "areas_old_cell_min": by_basis.get(hecras.DEPTH_BASIS_CELL_MIN),
           "areas_terrain": by_basis.get(hecras.DEPTH_BASIS_TERRAIN),
           # 3.10.92: the ground of the terrain basis and its datum / unit check
           "depth_terrain": tinfo, "terrain_sample": tinfo.get("sample") or sample,
           "datum_check": info.get("datum_check"),
           # 3.10.92: the terrain_max / fine record (fine points, aggregation, rasters, s)
           "depth_fine": _fine_record(info.get("fine"), t_fine),
           "outputs": dict(paths, **{"fine_" + k: v for k, v in
                                     ((info.get("fine") or {}).get("rasters") or {}).items()}), "notes": tnotes + list(info.get("notes", [])),
           # review round 3: a terrain whose unit had to be assumed (terrain_z_factor)
           "terrain_z": tinfo.get("z"),
           "warnings": twarn + list(info.get("datum_warnings") or [])}
    atomicio.write_text(os.path.join(out_dir, REEXPORT_JSON), json.dumps(rep, indent=1))
    say("Wrote {}".format(out_dir))
    return rep


def _cell_acres(grid):
    """Area of one grid cell in acres (the grid CRS's linear unit)."""
    from . import gdal_io
    unit = (gdal_io.linear_unit_m(grid.crs_wkt) if grid.crs_wkt else None) or 1.0
    return (grid.dx * unit) ** 2 / 4046.8564224
