"""Per-dam simulation driver and parallel batch runner.  numpy + subprocess only.

This copy does not import QGIS. A suppressed error goes to Python logging, or
to a logger or callable passed to `_log_suppressed` (or installed on
`_log_suppressed.logger`). `keep_awake` is a null context until a caller
replaces `damsuite_core.screening.runner.keep_awake` with the plugin's
display lock. `metalflood` (the GPU engine, a shim onto Boann) stays a lazy
import and is not part of this package: engine "gpu" then fails with that
stated in the result notes.

The QGIS tool supplies two callbacks, so this module never touches GDAL/QGIS:
    load_dem(center_xy, half_size_m, cell) -> (dem, gt)     conditioned terrain, EPSG:5070
    load_manning(gt, shape) -> array or None

For one dam `simulate()`:
  1. picks the cell size (automatic by reservoir size, or fixed);
  2. loads terrain, traces the downstream path and masks a corridor around it
     (everything else is a wall);
  3. runs the engine (LISFLOOD-FP ACC / FV1, built-in, or built-in with the
     reservoir in the grid);
  4. while the flood is still spreading at the end, runs longer (the built-in
     engine simply continues; LISFLOOD-FP is re-run);
  5. if the flood reaches the corridor wall, widens the corridor; if it
     reaches the terrain edge, loads a larger terrain clip; then repeats;
  6. checks every other dam line inside the flood: overtopped dams are
     reported, and (cascade = "breach") their own breach hydrograph is added,
     starting when the flood reaches them, and the run is repeated.
"""
import contextlib
import logging
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import numpy as np

from .science import domain as dm, solver_io as sio, triage as tg, reservoir as rsv
from .science.fv_engine import Engine
from .science.gridutil import xy_to_rc, rc_to_xy, rasterize_lines, rasterize_polygons, NODATA, dilate

# Windows: no console window for a child program (QGIS is a GUI program, so each console
# program it starts opens its own window, and closing that window kills the run)
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}   # CREATE_NO_WINDOW

# 0.21.0: "gpu" (appended) = the GPU engine (core/metalflood; since 0.63.1 a shim onto DamSafety_Core/boann/hydro): the
# LISFLOOD-FP ACC deck run in-process on the Apple GPU, or on the CPU build of its kernels
ENGINES = ("lisflood-acc", "lisflood-fv1", "builtin", "builtin-reservoir", "gpu")


def deck_engine(engine):
    """True for the engines that run the LISFLOOD-FP deck (LISFLOOD-FP itself, the GPU engine)."""
    return str(engine).startswith("lisflood") or engine == "gpu"
BUILDING_MODES = ("none", "raise", "manning")
M3S_PER_CFS = 0.3048 ** 3                  # 1 ft3/s = 0.028316846592 m3/s
FT = 0.3048

# buildings / baseline defaults are engineer-chosen screening values (YOUR values), not standards
DEFAULTS = dict(engine="lisflood-acc", exe=None, cell="auto", corridor=True,
                corridor_hw_m=600.0, radius_m=1500.0, radius_max_m=12000.0,
                sim_s=None, sim_max_s=96 * 3600.0, fv1_save_s=120.0,
                manning_default=0.05, n_mult=1.0, timeout_s=3600.0,
                cascade="flag", max_cascade=3, max_attempts=8, workdir=None, keep=False,
                threads_per_run=1, dem_cell=1.0, wet_m=0.05,
                baseline=False, baseline_cfs=0.0,
                buildings="none", bld_polys=None, building_raise_m=10.0 * FT, building_n=0.15)


def keep_awake(label, log=None):
    """Context for a solver run. This package has no display lock.

    Replace this function on the module (`runner.keep_awake = ...`) with the
    plugin's `damsuite.keepawake.keep_awake`. The default does not touch the
    machine, which is the same fallback `run_gpu` used when that import failed.
    """
    return contextlib.nullcontext()


def _log_suppressed(message, log=None):
    """Log an error that is deliberately not raised.

    `log` is a logging.Logger (its warning method is used) or a callable
    called with the message. When it is omitted, `_log_suppressed.logger`
    is used if one was installed, otherwise the module logger.
    """
    text = str(message)
    target = _log_suppressed.logger if log is None else log
    if target is None:
        logging.getLogger(__name__).warning("%s", text)
        return
    warning = getattr(target, "warning", None)
    if callable(warning):
        try:
            warning("%s", text)
        except TypeError:
            warning(text)
        return
    target(text)


_log_suppressed.logger = None


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- LISFLOOD-FP
def _stop(p, grace_s=10.0):
    """Terminate the solver, kill it if it has not ended after `grace_s`, and wait for it, so
    that its files are released before the run folder is removed (Windows locks open files)."""
    try:
        p.terminate()
        p.wait(timeout=grace_s)
    except Exception:                                            # noqa
        try:
            p.kill()
            p.wait(timeout=grace_s)
        except Exception as e:                                   # noqa
            _log_suppressed("Could not stop the solver process {}: {}".format(
                getattr(p, "pid", "?"), e))


def _tail(path, chars=300):
    try:
        with open(path, errors="replace", encoding="utf-8") as f:
            return f.read()[-chars:]
    except OSError:
        return ""


def run_lisflood(exe, par, cwd, timeout_s, cancel=None, threads=1):
    """Run LISFLOOD-FP in `cwd`. v0.11.1: its output goes to <cwd>/lisflood.log instead of a
    pipe that was only read at the end - a long run fills the pipe and the solver then waits
    for ever (until the timeout). Cancel / timeout now wait for the process to end."""
    env = dict(os.environ, OMP_NUM_THREADS=str(max(int(threads), 1)))
    log_path = os.path.join(cwd, "lisflood.log")
    t0 = time.time()
    with keep_awake("LISFLOOD-FP", log=None):
        with open(log_path, "w", encoding="utf-8") as logf:
            p = subprocess.Popen([exe, par], cwd=cwd, stdout=logf, stderr=subprocess.STDOUT, env=env,
                                 **NO_WINDOW)
            while p.poll() is None:
                if cancel is not None and cancel():
                    _stop(p)
                    raise Cancelled("cancelled")
                if time.time() - t0 > timeout_s:
                    _stop(p, grace_s=2.0)
                    raise TimeoutError(f"solver exceeded {timeout_s / 60:.0f} min")
                time.sleep(0.5)
    if p.returncode != 0:
        raise RuntimeError(f"solver exit {p.returncode}: {_tail(log_path)}")


def run_gpu(par, cwd, timeout_s, cancel=None):
    """Run Boann (the GPU engine) on `par` in `cwd` (in this process). Its log goes to <cwd>/lisflood.log;
    a timeout stops it like LISFLOOD-FP's."""
    try:
        from . import metalflood as mf
    except ImportError as exc:
        raise RuntimeError(
            "engine 'gpu' needs metalflood (the Boann shim); it is not in this package ({})".format(exc)
        ) from exc
    t0 = time.time()
    lines = []

    def stop():
        if cancel is not None and cancel():
            return True
        if time.time() - t0 > timeout_s:
            raise TimeoutError(f"Boann exceeded {timeout_s / 60:.0f} min")
        return False
    try:
        with keep_awake("Boann, the GPU flood engine", log=None):
            mf.run_par(os.path.join(cwd, par), cancel=stop, log=lines.append,
                       backend=os.environ.get("DAMSAFETY_MF_BACKEND") or "auto")
    except mf.Cancelled:
        raise Cancelled("cancelled")
    except mf.EngineError as e:
        raise RuntimeError(f"Boann: {e}")
    finally:
        with open(os.path.join(cwd, "lisflood.log"), "w", encoding="utf-8") as f:
            f.write(mf.NAME + " " + mf.VERSION + "\n" + "\n".join(lines) + "\n")


def _lisflood_case(dem, gt, cell, sources, man, sim_s, o, cancel, tag):
    ny, nx = dem.shape
    xll, yll = gt[0], gt[3] + ny * gt[5]
    run = tempfile.mkdtemp(prefix=f"lf_{tag}_", dir=o["workdir"])
    try:
        os.makedirs(os.path.join(run, "out"))
        sio.write_ascii_grid(os.path.join(run, "dem.asc"), dem, xll, yll, cell)
        if man is not None:
            sio.write_ascii_grid(os.path.join(run, "n.asc"), man, xll, yll, cell)
        srcs = [dict(pts=[rc_to_xy(gt, r, c) for r, c in s["cells"]], t=s["t"], q=s["q"],
                     start_s=s.get("start_s", 0.0)) for s in sources]
        sio.write_sources(os.path.join(run, "run.bci"), os.path.join(run, "run.bdy"), srcs, cell)
        solver = "fv1" if o["engine"] == "lisflood-fv1" else "acc"
        save = o["fv1_save_s"] if solver == "fv1" else sim_s
        sio.write_par(os.path.join(run, "run.par"), "dem.asc", "run", "out", sim_s, save, solver,
                      o["manning_default"] * o["n_mult"], "n.asc" if man is not None else None)
        if o["engine"] == "gpu":
            run_gpu("run.par", run, o["timeout_s"], cancel)
        else:
            run_lisflood(o["exe"], "run.par", run, o["timeout_s"], cancel, o["threads_per_run"])
        res = sio.read_results(os.path.join(run, "out"), "run", solver, save)
        return res
    finally:
        if not o["keep"]:
            shutil.rmtree(run, ignore_errors=True)


# ---------------------------------------------------------------- helpers
def injection_cells(gt, shape, breach_xy, flow_az, bb, hb, cell):
    ny, nx = shape
    xll, yll = gt[0], gt[3] + ny * gt[5]
    pts = sio.injection_points(breach_xy, flow_az, bb, hb, cell, xll, yll, nx, ny)
    return [xy_to_rc(gt, x, y) for x, y in pts]


def _hydro_end(t, q):
    q = np.asarray(q); t = np.asarray(t)
    nz = np.where(q > 1e-6)[0]
    return float(t[nz[-1]]) if len(nz) else float(t[-1])


def attempt_line(dam_id, attempt, max_attempts, radius_m, sim_s):
    """One line at the start of a flood attempt. Does not change the flood."""
    hours = 0.0 if not sim_s else float(sim_s) / 3600.0
    miles = float(radius_m) / 1609.344
    return "{}: attempt {} of {}, clip {:.0f} m ({:.2f} mi), simulated {:.1f} h".format(
        dam_id, attempt, max_attempts, float(radius_m), miles, hours)


def simulate(case, load_dem, load_manning=None, opts=None, log=None, cancel=None, progress=None):
    """Run one dam.  Returns a result dict (never raises for model problems)."""
    o = dict(DEFAULTS); o.update(opts or {})
    log = log or (lambda m: None)
    notes = []
    t_start = time.time()
    res = {"dam_id": case["dam_id"], "status": "FAILED", "engine": o["engine"], "notes": notes,
           "cascade": [], "attempts": 0}
    try:
        if o["engine"].startswith("lisflood") and not (o["exe"] and os.path.exists(o["exe"])):
            raise FileNotFoundError("LISFLOOD-FP executable not found")
        cell = (dm.auto_cell(case.get("vw_m3"), case.get("bavg_m"), o["dem_cell"])
                if o["cell"] == "auto" else float(o["cell"]))
        radius, corr_hw = float(o["radius_m"]), float(o["corridor_hw_m"])
        use_corr = bool(o["corridor"])
        extra = []                                 # cascade sources
        reservoir_mode = o["engine"] == "builtin-reservoir"
        sim_s = None
        last_valid, grew = 0, False
        out = on_edge = rset = bld = None
        growing = None                 # why the last attempt ended before a flood was run
        for attempt in range(1, o["max_attempts"] + 1):
            res["attempts"] = attempt
            if cancel is not None and cancel():
                raise Cancelled("cancelled")
            log(attempt_line(case["dam_id"], attempt, o["max_attempts"], radius, sim_s))
            if progress:
                # This attempt has not run yet. sim_s here is the clock about to be simulated
                # (or None), not time already completed.
                progress(0.0, float(o["sim_max_s"] or 0.0))
            dem, gt = load_dem(case["breach_xy"], radius, cell)
            valid0 = dem > NODATA + 1
            nvalid = int(valid0.sum()) * cell * cell
            if attempt > 1 and grew and nvalid < 1.02 * last_valid:
                # the larger clip added no terrain: the source has nothing beyond - stop growing
                o["radius_max_m"] = radius
                notes.append("no terrain beyond the clip; could not enlarge it")
            last_valid, grew = nvalid, False
            if attempt == 1 and valid0.mean() < 0.5:
                raise ValueError("less than half of the terrain clip has data")
            main = injection_cells(gt, dem.shape, case["breach_xy"], case["flow_az"],
                                   case.get("bb_m") or 10.0, case.get("hb_m") or 5.0, cell)
            if not main:
                raise ValueError("breach injection point falls outside the terrain")
            cr = int(np.mean([c[0] for c in main])); cc = int(np.mean([c[1] for c in main]))
            path, end_reason = tg.trace_path(dem, (cr, cc))
            path_len = len(path) * cell
            # Size the clip from the valley before paying for a flood that can
            # only hit the edge. Doubling happens on the trace, not after a run.
            # 0.16.0: enlarging from the trace before the first run is opt-in (pregrow).
            # Default off: Absaraka grew to the 40,000 ft cap and the flood was still cut off.
            if o.get("pregrow") and end_reason == "edge" and path and radius < o["radius_max_m"] - cell:
                grown = min(radius * 2.0, float(o["radius_max_m"]))
                if grown > radius + cell:
                    radius = grown
                    grew = True
                    log(f"{case['dam_id']}: downstream trace leaves the clip; "
                        f"enlarging to {radius:.0f} m before the flood run")
                    out, growing = None, f"the downstream trace leaves the clip (enlarged to {radius:.0f} m)"
                    continue

            # ---- reservoir in the grid (built-in engine only)
            rset = None
            if reservoir_mode:
                anotes = []                         # per-attempt notes (not repeated on retries)
                rset = _reservoir_setup(dem, gt, cell, case, anotes)
                res["attempt_notes"] = anotes
                if rset is None:
                    reservoir_mode = False
                    notes.append("reservoir-in-grid set-up failed; used hydrograph injection instead")
                elif rset == "grow":
                    if radius >= o["radius_max_m"]:
                        reservoir_mode = False
                        notes.append("reservoir larger than the maximum clip; used injection instead")
                    else:
                        radius = min(radius * 2, o["radius_max_m"])
                        out, growing = None, f"the reservoir reaches the terrain edge (clip enlarged to {radius:.0f} m)"
                        continue

            # ---- corridor
            if use_corr:
                mask = dm.corridor_mask(dem.shape, cell, path, (cr, cc), corr_hw)
                if rset:
                    mask |= dilate(rset["reservoir"] | rset["dam"], 3)
                dem_m = dm.apply_mask(dem, mask & valid0)
            else:
                dem_m = dem
            valid = dem_m > NODATA + 1
            man = load_manning(gt, dem.shape) if load_manning else None
            if man is not None:
                man = man * o["n_mult"]
            # ---- buildings as obstructions (raised DEM or rough cells at the footprints)
            dem_m, man, bld = _apply_buildings(dem_m, man, gt, valid, main, rset, o)
            sources = [] if (rset and not isinstance(rset, str)) else \
                [{"cells": main, "t": case["t"], "q": case["q"], "start_s": 0.0}]
            for s in extra:
                cells = injection_cells(gt, dem.shape, s["breach_xy"], s["flow_az"], s["bb_m"],
                                        s["hb_m"], cell)
                if cells:
                    sources.append({"cells": cells, "t": s["t"], "q": s["q"], "start_s": s["start_s"]})

            # ---- run, extending while the flood is still spreading
            if sim_s is None:
                t_end = max(_hydro_end(case["t"], case["q"]),
                            (case.get("tf_s") or 0) * 3 if reservoir_mode else 0.0)
                sim_s = float(o["sim_s"]) if o["sim_s"] else dm.initial_sim_time(
                    t_end + max([s["start_s"] for s in extra] or [0.0]), path_len)
            eng = None
            while True:
                if deck_engine(o["engine"]):
                    out = _lisflood_case(dem_m, gt, cell, sources, man, sim_s, o, cancel,
                                         str(case["dam_id"]).replace("/", "_"))
                else:
                    if eng is None:
                        eng = Engine(dem_m, cell, manning=man if man is not None
                                     else o["manning_default"] * o["n_mult"])
                        for s in sources:
                            eng.add_source(s["cells"], s["t"], s["q"], s.get("start_s", 0.0))
                        if rset and not isinstance(rset, str):
                            eng.set_reservoir(rset["reservoir"], case["start_elev"], rset["bed"])
                            eng.set_breach(rset["breach"], case["invert"], 0.0, case["tf_s"])
                    remaining = o["timeout_s"] - (time.time() - t_start)

                    def _clock(frac, _end=float(sim_s), _cap=float(o["sim_max_s"] or 0.0)):
                        # fv_engine calls this with the fraction of this solve already run.
                        # A progress error must not fail the flood.
                        if not progress:
                            return
                        try:
                            progress(max(0.0, float(frac)) * _end, _cap)
                        except Exception:                        # noqa
                            pass

                    out = eng.run(sim_s, max_wall_s=max(remaining, 1.0), cancel=cancel,
                                  progress=_clock)
                    out["dv_kind"] = "exact (every time step)"
                    if rset and not isinstance(rset, str):     # report the downstream flood only
                        keep = ~out["initial_wet"]
                        out = dict(out)
                        for k in ("depth", "vel", "dv"):
                            out[k] = np.where(keep, out[k], 0.0)
                        out["arrive_h"] = np.where(keep, out["arrive_h"], NODATA)
                depth, arrive = out["depth"], out["arrive_h"]
                if dm.still_growing(np.where(arrive == NODATA, 0.0, arrive), depth, sim_s) \
                        and sim_s < o["sim_max_s"]:
                    finished = float(sim_s)
                    sim_s = min(sim_s * 1.5, o["sim_max_s"])
                    log(f"{case['dam_id']}: flood still spreading, extending run to {sim_s / 3600:.1f} h")
                    if progress:
                        progress(finished, float(o["sim_max_s"] or 0.0))
                    continue
                break

            on_edge, on_wall = dm.touches_wall(depth, valid, o["wet_m"], terrain=valid0)
            if on_wall and use_corr:
                if corr_hw * 2 >= radius:
                    use_corr = False
                    log(f"{case['dam_id']}: flood reached the corridor wall; using the full clip")
                else:
                    corr_hw *= 2
                    log(f"{case['dam_id']}: flood reached the corridor wall; widening to {corr_hw:.0f} m")
                continue
            if on_edge and radius < o["radius_max_m"]:
                radius = min(radius * 2, o["radius_max_m"]); grew = True
                log(f"{case['dam_id']}: flood reached the terrain edge; enlarging clip to {radius:.0f} m")
                continue
            # Wet cells on no-data: one 3DEP refill of that footprint, not a clock extension.
            if not o.get("refilled") and o.get("terrain_fetch"):
                wet = depth > o["wet_m"]
                hole = ~valid0
                if hole.any() and wet.any():
                    from scipy.ndimage import binary_dilation
                    touch = binary_dilation(hole, structure=np.ones((3, 3), bool)) & wet
                    if touch.any():
                        o["refilled"] = True
                        notes.append("wet cells on no-data; one 3DEP refill requested")
                        log(f"{case['dam_id']}: {int(touch.sum())} wet cells on no-data; "
                            "requesting one terrain refill")
                        try:
                            o["terrain_fetch"](case, radius)
                        except Exception as ex:
                            if cancel is not None and cancel():
                                raise Cancelled("cancelled")    # 0.66.0: a stop is not a failed refill
                            notes.append("depth held up by a hole in the terrain ({})".format(ex))
                            break
                        continue

            # ---- cascade check
            new = _cascade(case, gt, dem.shape, out, o, res, extra)
            if new and len(extra) < o["max_cascade"]:
                extra.extend(new)
                sim_s = None                       # re-estimate: the later failures need time too
                log(f"{case['dam_id']}: cascade - adding failure of {', '.join(n['dam_id'] for n in new)}")
                continue
            break

        if out is None:
            # Every attempt ended while the clip was still being enlarged: there is no flood to
            # report, and gt, on_edge and the rest below belong to no run. Say so instead of
            # failing on an unbound name.
            raise RuntimeError(
                f"no flood was run in {o['max_attempts']} attempt(s): {growing}; raise max_attempts "
                f"or start from a larger clip (radius_m)")
        notes.extend(res.pop("attempt_notes", []))
        res.update({"status": "ok", "cell_m": cell, "sim_s": sim_s, "gt": gt,
                    "depth": out["depth"], "vel": out["vel"], "dv": out["dv"],
                    "arrive_h": out["arrive_h"], "dv_kind": out.get("dv_kind", ""),
                    "edge_flag": on_edge, "corridor_hw_m": corr_hw if use_corr else None,
                    "radius_m": radius, "mass": out.get("mass"),
                    "reservoir_in_grid": bool(rset and not isinstance(rset, str)),
                    "buildings": bld, "base_run": False})
        if on_edge:
            notes.append("flood reaches the terrain edge at the maximum clip - result truncated")
        if res.get("mass") and abs(res["mass"]["error_pct"]) > 0.5:
            notes.append(f"mass balance error {res['mass']['error_pct']:.2f}%")
        if bld["mode"] != "none":
            notes.append(bld["note"])
        # ---- no-breach baseline (steady ambient flow only) and the incremental flood
        if o["baseline"]:
            base = _baseline(dem_m, gt, cell, man, main, rset, case, sim_s, o, cancel, t_start, log)
            res.update({"base_run": True, "baseline_cfs": float(o["baseline_cfs"]),
                        "base_depth": base["depth"], "base_vel": base["vel"],
                        "incr_depth": _incr(out["depth"], base["depth"]),
                        "base_sim_s": base["sim_s"]})
            notes.append(base["note"])
            if base.get("mass") and abs(base["mass"]["error_pct"]) > 0.5:
                notes.append(f"baseline mass balance error {base['mass']['error_pct']:.2f}%")
    except Cancelled:
        res["status"] = "cancelled"
    except Exception as e:  # keep the batch going
        notes.extend(res.pop("attempt_notes", []))
        notes.append(str(e))
        if cancel is not None and cancel():
            res["status"] = "cancelled"   # 0.66.0: e.g. terrain.Cancelled from a 3DEP wait: a stop, not a failure
    res["run_s"] = time.time() - t_start
    return res


def _apply_buildings(dem_m, man, gt, valid, main, rset, o):
    """Buildings as obstructions (screening option, default off).

    'raise': the DEM is lifted by building_raise_m at the cells whose centre is inside a
    footprint (water flows around the block, a shadow forms behind it); 'manning': the cells
    get Manning's n = building_n x n_mult instead (water passes, slowed).  Cells of the breach
    injection, the modelled reservoir and the dam are never changed.  Returns (dem, man, info).
    """
    mode = o.get("buildings") or "none"
    polys = o.get("bld_polys") or []
    info = {"mode": mode, "cells": 0, "footprints": len(polys), "note": ""}
    if mode == "none" or not polys:
        if mode != "none":
            info["note"] = f"buildings: '{mode}' chosen but no footprint polygons near the dam - bare terrain"
        return dem_m, man, info
    if mode not in BUILDING_MODES:
        raise ValueError(f"unknown buildings mode {mode!r}")
    bm = rasterize_polygons(polys, gt, dem_m.shape) & valid
    for r, c in main:
        bm[r, c] = False
    if rset and not isinstance(rset, str):
        bm &= ~(rset["reservoir"] | rset["dam"])
    info["cells"] = int(bm.sum())
    if mode == "raise":
        dz = float(o["building_raise_m"])
        dem_m = np.where(bm, dem_m + dz, dem_m)
        info["note"] = (f"buildings: DEM raised {dz:.2f} m ({dz / FT:.0f} ft) at {info['cells']} cells "
                        f"({len(polys)} footprints near the dam; screening approximation)")
    else:
        nb = float(o["building_n"]) * float(o["n_mult"])
        if man is None:
            man = np.full(dem_m.shape, float(o["manning_default"]) * float(o["n_mult"]))
        man = np.where(bm, nb, man)
        info["note"] = (f"buildings: Manning n {nb:.3f} at {info['cells']} cells ({len(polys)} footprints "
                        f"near the dam; screening approximation)")
    return dem_m, man, info



def _incr(depth, base_d):
    """Breach minus baseline, nodata where either raster has no value.

    Clipping a nodata cell to 0 made a cell the breach reached look dry."""
    both = (depth > NODATA + 1) & (base_d > NODATA + 1)
    incr = np.full(depth.shape, NODATA, dtype=depth.dtype)
    incr[both] = np.clip(depth[both] - base_d[both], 0.0, None)
    return incr


def _baseline(dem_m, gt, cell, man, main, rset, case, sim_s, o, cancel, t_start, log):
    """No-breach baseline on the SAME domain: only a steady ambient flow (baseline_cfs) released
    at the breach injection cells (with the reservoir-in-grid engine the reservoir stays full
    and intact).  0 cfs = dry baseline, nothing is run.  Screening approximation of ND's
    flood-scenario comparison (breach flood vs the same flood without the breach); the real
    routing of the design flood is the Runner's / the engineer's.  Returns dict(depth, vel,
    sim_s, mass, note); depth and vel are the maxima of the run (steady state when it is
    reached: check the note and base_max_m)."""
    q = float(o["baseline_cfs"]) * M3S_PER_CFS
    shape = dem_m.shape
    if q <= 0.0:
        return {"depth": np.zeros(shape), "vel": np.zeros(shape), "sim_s": 0.0, "mass": None,
                "note": "no-breach baseline: dry (0 cfs) - the incremental depth equals the breach depth "
                        "(screening approximation of ND's flood-scenario comparison)"}
    valid = dem_m > NODATA + 1
    t_run = float(sim_s)
    src = {"cells": main, "t": [0.0, t_run], "q": [q, q], "start_s": 0.0}
    in_grid = bool(rset and not isinstance(rset, str))
    eng = None
    while True:
        if deck_engine(o["engine"]):
            src["t"] = [0.0, t_run]
            out = _lisflood_case(dem_m, gt, cell, [src], man, t_run, o, cancel,
                                 str(case["dam_id"]).replace("/", "_") + "_base")
        else:
            if eng is None:
                eng = Engine(dem_m, cell, manning=man if man is not None
                             else o["manning_default"] * o["n_mult"])
                eng.add_source(main, [0.0, o["sim_max_s"] * 4.0], [q, q])   # steady for any run length
                if in_grid:
                    eng.set_reservoir(rset["reservoir"], case["start_elev"], rset["bed"])
            remaining = o["timeout_s"] - (time.time() - t_start)
            out = eng.run(t_run, max_wall_s=max(remaining, 1.0), cancel=cancel)
            if in_grid:                               # downstream flood only, as the breach run
                keep = ~out["initial_wet"]
                out = dict(out)
                for k in ("depth", "vel"):
                    out[k] = np.where(keep, out[k], 0.0)
                out["arrive_h"] = np.where(keep, out["arrive_h"], NODATA)
        arr = np.where(out["arrive_h"] == NODATA, 0.0, out["arrive_h"])
        if dm.still_growing(arr, out["depth"], t_run) and t_run < o["sim_max_s"]:
            t_run = min(t_run * 1.5, o["sim_max_s"])
            log(f"{case['dam_id']}: baseline flow still spreading, extending to {t_run / 3600:.1f} h")
            continue
        break
    depth = np.where(valid, out["depth"], 0.0)
    vel = np.where(valid, out["vel"], 0.0)
    note = (f"no-breach baseline: steady ambient flow {o['baseline_cfs']:g} cfs ({q:.2f} m3/s) at the breach "
            f"site, run {t_run / 3600:.1f} h, max depth {float(depth.max()):.2f} m (screening approximation "
            f"of ND's flood-scenario comparison; the real design-flood routing is the Runner's)")
    return {"depth": depth, "vel": vel, "sim_s": t_run, "mass": out.get("mass"), "note": note}


def _reservoir_setup(dem, gt, cell, case, notes):
    need = ("dam_line_xy", "start_elev", "invert", "tf_s", "bavg_m")
    if any(case.get(k) is None for k in need):
        notes.append("reservoir-in-grid needs the dam line, crest, invert and breach parameters")
        return None
    br = xy_to_rc(gt, *case["breach_xy"])
    breach, line = rsv.breach_cells(dem, case["dam_line_xy"], gt, case["breach_xy"], case["bavg_m"],
                                    crest_elev=case["start_elev"], invert=case["invert"])
    dam = dilate(line, 1)
    seed = rsv.seed_upstream(dem, br, case["flow_az"], cell, exclude=dam)
    if seed is None:
        notes.append("no reservoir cell found upstream of the breach"); return None
    resmask, why = rsv.find_reservoir(dem, dam, seed, case["start_elev"])
    if why == "reservoir reaches the terrain edge":
        return "grow"
    if why or not resmask.any():
        notes.append(f"reservoir: {why or 'empty'}"); return None
    # leak check: reservoir must not wrap round to the downstream side
    dn = injection_cells(gt, dem.shape, case["breach_xy"], case["flow_az"], case.get("bb_m") or 10,
                         case.get("hb_m") or 5, cell)
    if any(resmask[r, c] for r, c in dn):
        notes.append("reservoir at the failure pool spills around the dam in the terrain")
        return None
    bed, info = dem, {}
    if case.get("pool_elev") is not None and case.get("v_below_m3"):
        bed, info = rsv.estimate_bed(dem, resmask, case["pool_elev"], case["v_below_m3"], cell)
        if info.get("water_cells"):
            notes.append(f"reservoir bed estimated: max depth {info['depth_max_m']:.1f} m")
    else:
        notes.append("no normal pool / storage: reservoir bed below the water surface not estimated")
    return {"reservoir": resmask, "breach": breach, "dam": dam, "bed": bed}


def _cascade(case, gt, shape, out, o, res, extra):
    new = []
    done = {e["dam_id"] for e in extra} | {c["dam_id"] for c in res["cascade"]}
    for od in case.get("others", []):
        if od["dam_id"] in done or od.get("line_xy") is None:
            continue
        cells = rasterize_lines([od["line_xy"]], gt, shape)
        if not cells.any():
            continue
        d_on = float(out["depth"][cells].max())
        if d_on <= o["wet_m"]:
            continue
        arr = out["arrive_h"][cells]
        arr = arr[arr != NODATA]
        t_arr = float(arr.min()) if len(arr) else None
        breached = (o["cascade"] == "breach" and od.get("t") is not None and t_arr is not None)
        res["cascade"].append({"dam_id": od["dam_id"], "depth_over_crest_m": d_on,
                               "arrival_h": t_arr, "breached": breached})
        if breached:
            new.append({"dam_id": od["dam_id"], "breach_xy": od["breach_xy"], "flow_az": od["flow_az"],
                        "bb_m": od.get("bb_m") or 10.0, "hb_m": od.get("hb_m") or 5.0,
                        "t": od["t"], "q": od["q"], "start_s": t_arr * 3600.0})
    return new


# ---------------------------------------------------------------- batch
def _guarded(worker, it):
    """worker(it); an exception the worker did not handle becomes that item's FAILED result
    (v0.11.1: in parallel mode it used to end the whole batch and lose the other dams)."""
    try:
        return worker(it)
    except Cancelled:
        return {"dam_id": it.get("dam_id") if isinstance(it, dict) else None, "status": "cancelled",
                "notes": ["cancelled"]}
    except Exception as e:                                       # noqa
        did = it.get("dam_id") if isinstance(it, dict) else None
        try:
            from .science import errors as er
            note = er.plain(e, did, "7")
        except Exception:                                        # noqa
            note = "{}: {}".format(type(e).__name__, e)
        return {"dam_id": did, "status": "FAILED", "notes": [note]}


def run_batch(items, worker, workers=1, cancel=None, on_done=None, tick=None):
    """Run worker(item) for all items with `workers` threads; on_done(item, result) in order of
    finishing. One item's error is that item's FAILED result, never the end of the batch.
    `tick` runs on this thread between dams, and about every 0.4 s while several dams run,
    so a log queue can be printed before a dam finishes."""
    results = []
    if workers <= 1:
        for it in items:
            if cancel is not None and cancel():
                break
            if tick:
                tick()
            r = _guarded(worker, it); results.append(r)
            if on_done: on_done(it, r)
            if tick:
                tick()
        return results
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_guarded, worker, it): it for it in items}
        pending = set(futs)
        try:
            while pending:
                if cancel is not None and cancel():
                    for g in pending:
                        g.cancel()
                    break
                done, pending = wait(pending, timeout=0.4, return_when=FIRST_COMPLETED)
                if tick:
                    tick()
                for f in done:
                    r = f.result(); results.append(r)
                    if on_done: on_done(futs[f], r)
                    if cancel is not None and cancel():
                        for g in pending:
                            g.cancel()
                        pending = set()
                        break
        finally:
            for g in futs:
                g.cancel()
    return results
