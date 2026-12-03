"""Boann HYB: Froude-switched local-inertial / convective scheme.

Ground-up staggered-grid solver. On low-Fr faces it behaves like a classic
local-inertial (de Almeida-style) update; when the local Froude number is high
it blends in a first-order upwind convective acceleration term.

Not derived from the ACC engine. Opt-in only. Pure NumPy (no GPU kernel).
Results are not interchangeable with ACC or the HLLC FV solver.
"""
import os
import time

import numpy as np

from . import deckio

NAME = "Boann HYB (Froude-switched local-inertial)"
VERSION = "0.1.12"  # 0.1.12: the step stops at each inflow sample. 0.1.11: a negative inflow stops at a dry cell.
G = 9.81
H_DRY = 1e-4
ALPHA = 0.5
THETA = 0.7
FR_LOW = 0.25
FR_HIGH = 0.75


def _refuse_unsupported(par, wd):
    """Stop rather than publish a depth that dropped part of the deck.

    Same rule as the other non-ACC engines: rainfall, an in-terrain breach file,
    and HFIX/HVAR stage lines are not in this solver.
    """
    if "rainfall" in par:
        raise deckio.EngineError(
            "the .par file asks for rainfall ('rainfall'), which Boann's HYB engine "
            "does not add yet; run it with Boann ACC (acceleration) or LISFLOOD-FP")
    if "breachfile" in par:
        raise deckio.EngineError(
            "the .par file has a breachfile, which Boann's HYB engine does not lower "
            "into the bed. Use the ACC engine or a shock-capturing engine (FV1, FV2 or DG2).")
    bci = par.get("bcifile") or par.get("bci")
    if not bci:
        return
    levels = deckio.read_bci_levels(os.path.join(wd, bci))
    if any(kind in ("HFIX", "HVAR") for _s, _a, _b, kind, _p in levels):
        raise deckio.EngineError(
            "the .bci file holds a water-level boundary (HFIX or HVAR), which Boann's HYB "
            "engine does not support yet. Use Boann ACC, FV1, FV2 or DG2, or LISFLOOD-FP.")


def _num(par, key, default):
    v = par.get(key)
    if v is None or v is True:
        return default
    return float(v)


def run_par(par_path, backend="auto", log=None, progress=None, **_kw):
    """Run a LISFLOOD-FP-style deck with the HYB solver.

    backend is accepted for interface compatibility but ignored (pure NumPy).
    Returns a stats dict matching the shape expected by cli.run.
    """
    t0 = time.time()
    par = deckio.read_par(par_path)
    wd = os.path.dirname(os.path.abspath(par_path))
    _refuse_unsupported(par, wd)

    dem_path = os.path.join(wd, par.get("demfile") or "")
    if not dem_path or not os.path.isfile(dem_path):
        raise deckio.EngineError("DEM file not found for HYB solver")

    z, xll, yll, dx, nodata = deckio._read_asc(dem_path)
    ny, nx = z.shape
    dy = dx
    valid = np.isfinite(z) & ~np.isclose(z, nodata, rtol=0.0, atol=1e-4)
    z = np.where(valid, z, 0.0)

    n_def = _num(par, "fpfric", 0.05)
    n = np.full((ny, nx), n_def, dtype=np.float64)
    nfile = par.get("manningfile") or par.get("nfile")
    if nfile:
        npth = os.path.join(wd, nfile)
        if not os.path.isfile(npth):
            raise deckio.EngineError(
                "Manning's n file not found for HYB solver ({})".format(nfile))
        n_arr, *_rest, n_nodata = deckio._read_asc(npth, shape=(ny, nx))
        # n <= 0 is not a roughness. ACC replaces it with fpfric.
        good = (np.isfinite(n_arr) & ~np.isclose(n_arr, n_nodata, rtol=0.0, atol=1e-4)
                & (n_arr > 0.0))
        n = np.where(good, n_arr, n)

    h = np.zeros((ny, nx), dtype=np.float64)
    start = par.get("startfile") or par.get("start")
    if start:
        sp = os.path.join(wd, start)
        if not os.path.isfile(sp):
            raise deckio.EngineError(
                "start-depth file not found for HYB solver ({})".format(start))
        h_arr, *_rest, h_nodata = deckio._read_asc(sp, shape=(ny, nx))
        good = np.isfinite(h_arr) & ~np.isclose(h_arr, h_nodata, rtol=0.0, atol=1e-4)
        h = np.where(good, np.maximum(h_arr, 0.0), 0.0)
    h = np.where(valid, h, 0.0)

    qx = np.zeros((ny, nx + 1), dtype=np.float64)
    qy = np.zeros((ny + 1, nx), dtype=np.float64)

    h_max = h.copy()
    vel_max = np.zeros_like(h)
    hv_max = np.zeros_like(h)
    t_arrival = np.full_like(h, -1.0)
    t_max = np.full_like(h, deckio.NODATA)
    arr_depth = _num(par, "inittm_depth", 0.0)
    arr_thresh = max(arr_depth, H_DRY)
    already = valid & (h >= arr_thresh)
    t_arrival[already] = 0.0
    # The initial pond is a real maximum. Leaving its time as nodata drops it from .maxtm
    # while .max still holds the depth.
    t_max[valid & (h > 0.0)] = 0.0

    if "sim_time" not in par and "simtime" not in par:
        raise deckio.EngineError("the .par file has no 'sim_time'")
    sim_time = _num(par, "sim_time", _num(par, "simtime", 0.0))
    massint = _num(par, "massint", 0.0)
    saveint = _num(par, "saveint", sim_time + 10.0)
    # saveint <= 0 used to keep next_snap at 0 and cut every step to 1 us.
    if not saveint > 0.0:
        saveint = sim_time + 10.0
    dt_max = _num(par, "initial_tstep", 10.0)
    if not dt_max > 0.0:
        raise deckio.EngineError(
            "initial_tstep must be positive (got {})".format(dt_max))
    cfl = _num(par, "cfl", ALPHA)
    if not (0.0 < cfl <= 1.0):
        raise deckio.EngineError("cfl must be in (0, 1] (cfl {})".format(cfl))
    # The scheme's step is ALPHA. A tighter deck cfl is honoured; a looser one is not.
    if cfl > ALPHA:
        cfl = ALPHA
    fric2d = "1dfriction" not in par
    root = os.path.join(wd, str(par.get("dirroot", "results")),
                        str(par.get("resroot", "run")))
    os.makedirs(os.path.dirname(root), exist_ok=True)

    sources = []
    free = set()
    bci = par.get("bcifile") or par.get("bci")
    bdy = par.get("bdyfile") or par.get("bdy")
    if bci:
        pts, free = deckio.read_bci(os.path.join(wd, bci))
        series = deckio.read_bdy(os.path.join(wd, bdy)) if bdy else {}
        ytop = yll + ny * dy
        for x, y, name in pts:
            # ASC row 0 is the north row (same index as builtin_lisflood).
            i = int(np.floor((x - xll) / dx))
            j = int(np.floor((ytop - y) / dy))
            if not (0 <= i < nx and 0 <= j < ny):
                raise deckio.EngineError(
                    "point source {} ({:.1f}, {:.1f}) is outside the DEM".format(name, x, y))
            if name not in series:
                raise deckio.EngineError("the .bdy file has no series '{}'".format(name))
            if not valid[j, i]:
                raise deckio.EngineError(
                    "point source {} ({:.1f}, {:.1f}) is on a nodata cell".format(name, x, y))
            sources.append((j, i, series[name]))

    t = 0.0
    steps = 0
    next_mass = massint if massint > 0 else sim_time + 1
    snap_k = 0
    next_snap = 0.0 if saveint <= sim_time else None
    vol_in = 0.0
    vol_out = 0.0
    vol0 = float(np.sum(h) * dx * dy)
    mass_err = 0.0
    last_dt = dt_max
    min_dt = dt_max
    qin = qout = 0.0
    mass_f = open(root + ".mass", "w")
    mass_f.write("Time         Tstep      MinTstep   NumTsteps    Area         Vol         "
                 "Qin         Hds        Qout          Qerror         Verror       "
                 "Rain-Inf+Evap\n")
    last_verr = 0.0

    def _mass_line(tt):
        nonlocal last_verr
        vol = float(np.sum(h) * dx * dy)
        verr = (vol + vol_out) - (vol0 + vol_in)
        area = float(((h > H_DRY) & valid).sum()) * dx * dy
        mass_f.write("{:<12.3f} {:<10.4f} {:<10.4f} {:<12d} {:<12.1f} {:<12.3f} {:<12.4f} "
                     "{:<10.4f} {:<13.4f} {:<14.6f} {:<12.4f} {:<12.4f}\n".format(
                         tt, last_dt, min_dt if steps else last_dt, steps, area, vol, qin,
                         0.0, qout, 0.0, verr - last_verr, 0.0))
        last_verr = verr
        mass_f.flush()

    _mass_line(0.0)
    physical = "physicalinflow" in par

    def add_sources(tt, step_dt):
        nonlocal vol_in
        q_now = 0.0
        cell = dx * dy
        for j, i, (ts, vals) in sources:
            q = _q_at(ts, vals, tt)                        # m2/s, per unit width; last value held
            dh = q * step_dt / dy                          # * cell width / cell area, as LISFLOOD QVAR
            # A negative ordinate can only take the water still in the cell. Leaving the
            # hole for the next step's max(0, h) deleted that deficit after vol_in had
            # already kept the full extraction, so the grid gained the difference.
            if h[j, i] + dh < 0.0:
                dh = -h[j, i]
            h[j, i] += dh
            taken = dh * cell
            vol_in += taken
            q_now += taken / step_dt if step_dt > 0.0 else 0.0
        return q_now

    while t < sim_time - 1e-9:
        if next_snap is not None and t >= next_snap - 1e-9:
            deckio._write_asc("{}-{:04d}.wd".format(root, snap_k), h, xll, yll, dx)
            snap_k += 1
            next_snap = snap_k * saveint if snap_k * saveint <= sim_time + 1e-9 else None
        wet = (h > H_DRY) & valid
        if not np.any(wet):
            dt = min(dt_max, sim_time - t)
        else:
            hc = np.maximum(h, H_DRY)
            # |u|+|v| from the signed average misses a face whose neighbour cancels it,
            # so the step also sees the faster face. That only shortens dt.
            u = np.where(wet, 0.5 * (qx[:, :-1] + qx[:, 1:]) / hc, 0.0)
            v = np.where(wet, 0.5 * (qy[:-1, :] + qy[1:, :]) / hc, 0.0)
            u_f = np.where(wet, np.maximum(np.abs(qx[:, :-1]), np.abs(qx[:, 1:])) / hc, 0.0)
            v_f = np.where(wet, np.maximum(np.abs(qy[:-1, :]), np.abs(qy[1:, :])) / hc, 0.0)
            c = np.sqrt(G * np.where(wet, h, 0.0))
            speed = np.maximum(np.abs(u) + np.abs(v), np.maximum(u_f, v_f)) + c
            dt = cfl * dx / float(max(speed.max(), 1e-9))
            dt = min(dt, dt_max, sim_time - t)
            if dt <= 0.0:
                break
        if next_snap is not None:
            dt = min(dt, max(next_snap - t, 1e-6))
        if massint > 0:
            dt = min(dt, max(next_mass - t, 1e-6))
        # Stop at the next hydrograph sample, then at the critical-depth inflow
        # bound (kernels.metal mf_src_dt). One step across a corner uses a single
        # ordinate for the whole step, so a limb is replaced by whatever the
        # midpoint hits: an early peak sampled after it has fallen becomes 0.
        # q is already m2/s. The second pass uses the shortened step, which is
        # the time the source is added at.
        for _pass in (0, 1):
            for _j, _i, (ts, _vals) in sources:
                if ts.size:
                    ahead = ts[ts > t + 1e-9]
                    if ahead.size:
                        gap = float(ahead.min() - t)
                        if gap > 0.0:
                            dt = min(dt, gap)
            for j, i, (ts, vals) in sources:
                q_line = abs(_q_at(ts, vals, t + 0.5 * dt))
                if not q_line > 0.0:
                    continue
                hc = (q_line * q_line / G) ** (1.0 / 3.0)
                hs = max(float(h[j, i]), hc)
                dt = min(dt, cfl * dx / (q_line / hs + (G * hs) ** 0.5))

        # Default is LISFLOOD's order: the limiter does not see this step's inflow
        # (physicalinflow puts it in before the step, which lowers the source cell).
        qin = add_sources(t + 0.5 * dt, dt) if physical else 0.0

        qx, qy, h, q_out, speed = _step(h, z, n, valid, qx, qy, dx, dy, dt, free, fric2d)
        if not physical:
            qin = add_sources(t + 0.5 * dt, dt)
        vol_out += q_out
        qout = q_out / dt if dt > 0.0 else 0.0
        last_dt = dt
        min_dt = min(min_dt, dt)
        h = np.where(valid, h, 0.0)

        deeper = h > h_max
        t_max[deeper] = (t + dt) / 3600.0
        h_max = np.maximum(h_max, h)
        new_arr = (t_arrival < 0) & (h >= arr_thresh)
        t_arrival[new_arr] = (t + dt) / 3600.0
        # LISFLOOD-FP UpdateV: the faster face, q / flow depth, not the average of the
        # two signed discharges over the cell depth (that average cancels and lowers maxVc).
        vel_max = np.maximum(vel_max, speed)
        hv_max = np.maximum(hv_max, np.where(h > deckio.DRY_M, h * speed, 0.0))

        t += dt
        steps += 1
        if progress and steps % 50 == 0:
            progress(t, sim_time)
        if t >= next_mass:
            _mass_line(t)
            next_mass += massint

    _mass_line(t)
    mass_f.close()
    vol = float(np.sum(h) * dx * dy)
    mass_err = (vol + vol_out) - (vol0 + vol_in)
    nod = deckio.NODATA
    deckio._write_asc(root + ".max", np.where(valid, h_max, nod), xll, yll, dx)
    deckio._write_asc(root + ".maxVc", np.where(valid, vel_max, nod), xll, yll, dx)
    deckio._write_asc(root + ".maxDV", np.where(valid, hv_max, nod), xll, yll, dx)
    deckio._write_asc(root + ".inittm", np.where(valid & (t_arrival >= 0), t_arrival, nod),
                      xll, yll, dx, fmt="%.4f")
    deckio._write_asc(root + ".maxtm", np.where(valid & (h_max > 0), t_max, nod),
                      xll, yll, dx, fmt="%.4f")
    deckio._write_asc(root + ".mxe", np.where(valid & (h_max > 0), z + h_max, nod),
                      xll, yll, dx)

    wall = time.time() - t0
    if log:
        log("HYB solver finished: {} steps in {:.1f} s".format(steps, wall))
    return {
        "steps": steps,
        "wall_s": wall,
        "mass_error_m3": mass_err,
        "cells": int(ny * nx),
    }


def _q_at(ts, vals, tt):
    """Per-unit-width discharge at tt.

    np.interp holds the first value before the series and the last value after it,
    as LISFLOOD-FP's InterpolateTimeSeries and kernels.metal mf_series. Returning 0
    past the last time dropped a tail every other Boann engine keeps.
    """
    if ts.size == 0:
        return 0.0
    return float(np.interp(tt, ts, vals))


def _face_q(q, hf, q_tilde, adv, slope, n_face, qmag, dt, adv_c=0.0):
    """Semi-implicit local-inertial update with optional convective term.

    The depth in the pressure term and in friction is capped at MaxHflow (10 m),
    as LISFLOOD-FP does. The stored depth is not.
    """
    dry = hf <= H_DRY
    hf_m = np.minimum(np.maximum(hf, 0.0), deckio.MAX_HFLOW)
    hf_s = np.maximum(hf_m, H_DRY)
    denom = 1.0 + G * dt * (n_face ** 2) * qmag / (hf_s ** (7.0 / 3.0)) + dt * adv_c
    push = dt * (adv + G * hf_m * slope)
    q_c = (q_tilde - push) / denom
    # LISFLOOD-FP: where the centred value flows up the surface slope, use the
    # semi-implicit update. Leaving the centred value in sends water uphill.
    q_plain = (q - push) / denom
    q_new = np.where(q_c * slope > 0.0, q_plain, q_c)
    return np.where(dry, 0.0, q_new)


def _face_speed(q, hf):
    """Recorded face velocity: discharge over the flow depth.

    The caller passes the discharge that survived the positivity limiter.
    A face shallower than 1 cm is left out, the same floor the built-in engine
    and ACC use, so a thin film cannot publish a large velocity.
    """
    hf_c = np.minimum(hf, deckio.MAX_HFLOW)
    out = np.zeros(q.shape, dtype=np.float64)
    ok = (q != 0.0) & (hf_c > deckio.VEL_MIN_DEPTH_M)
    np.divide(q, hf_c, out=out, where=ok)
    return out


def _open_neighbour(q_nb, q_face, edge):
    """At a wall the outside face is 0. ACC copies the face's own discharge into that slot
    so the centred stencil does not diffuse toward a false zero (kernels.metal k_faces)."""
    q_nb = np.array(q_nb, copy=True)
    slot = q_nb[edge]
    q_nb[edge] = np.where(slot == 0.0, q_face[edge], slot)
    return q_nb


def _free_out(q0, hc, etac, etain, nc, okc, dist, dt):
    """Outward discharge on a FREE edge (positive). Always leaves the domain.

    LISFLOOD-FP's acceleration edge with no slope given: the previous discharge
    and the water-surface slope to the inner neighbour are both taken as positive.
    """
    q0 = np.abs(q0)
    hs = np.where(hc > deckio.DRY_M, np.minimum(hc, deckio.MAX_HFLOW), 1.0)
    q = (q0 + G * dt * hs * np.abs(etac - etain) / dist) / (
        1.0 + G * dt * (nc ** 2) * q0 / hs ** (7.0 / 3.0))
    return np.where((hc > deckio.DRY_M) & okc, q, 0.0)


def _step(h, z, n, valid, qx, qy, dx, dy, dt, free, fric2d=True):
    """One HYB step. Returns (qx, qy, h, volume out through FREE edges, cell speed)."""
    eta = np.where(valid, z + h, z)
    ny, nx = h.shape

    # -- x faces between columns i and i+1 (qx columns 1..nx-1) --
    eta_l, eta_r = eta[:, :-1], eta[:, 1:]
    z_l, z_r = z[:, :-1], z[:, 1:]
    hf_x = np.maximum(eta_l, eta_r) - np.maximum(z_l, z_r)
    hf_x = np.where(valid[:, :-1] & valid[:, 1:], hf_x, 0.0)
    qx_c = qx[:, 1:-1]
    hf_s = np.maximum(hf_x, H_DRY)
    u = np.where(hf_x > H_DRY, qx_c / hf_s, 0.0)
    qy_avg = 0.25 * (qy[:-1, :-1] + qy[1:, :-1] + qy[:-1, 1:] + qy[1:, 1:])
    v = np.where(hf_x > H_DRY, qy_avg / hf_s, 0.0)
    fr = np.hypot(u, v) / np.sqrt(G * hf_s)
    beta = np.clip((fr - FR_LOW) / (FR_HIGH - FR_LOW), 0.0, 1.0)
    # Most valley faces are below the Froude ramp, where this term is multiplied by
    # zero. Building it there does not change the discharge.
    if np.any(beta > 0.0):
        uq = u * qx_c
        uq_pad = np.pad(uq, ((0, 0), (1, 1)))
        ax = np.where(u >= 0.0,
                      (uq_pad[:, 1:-1] - uq_pad[:, :-2]) / dx,
                      (uq_pad[:, 2:] - uq_pad[:, 1:-1]) / dx)
        tqx = v * qx_c
        tqx_n = np.vstack((np.zeros((1, tqx.shape[1])), tqx[:-1]))
        tqx_s = np.vstack((tqx[1:], np.zeros((1, tqx.shape[1]))))
        ax = ax + np.where(v >= 0.0, (tqx - tqx_n) / dy, (tqx_s - tqx) / dy)
        ax = np.where(beta > 0.0, ax, 0.0)
        # Own share of the upwind derivative is implicit. θ stays at 0.7 so the
        # de Almeida stabilizer is not removed as Fr rises.
        c_face = np.where(beta > 0.0, beta * (np.abs(u) / dx + np.abs(v) / dy), 0.0)
        adv = beta * ax - c_face * qx_c
    else:
        c_face = np.zeros_like(qx_c)
        adv = c_face

    if qx_c.shape[1] > 0:
        q_w = _open_neighbour(qx[:, :-2], qx_c, (slice(None), 0))
        q_e = _open_neighbour(qx[:, 2:], qx_c, (slice(None), -1))
        qx_tilde = THETA * qx_c + 0.5 * (1.0 - THETA) * (q_w + q_e)
    else:
        qx_tilde = qx_c
    slope_x = (eta_r - eta_l) / dx
    n_x = 0.5 * (n[:, :-1] + n[:, 1:])
    qmag_x = np.hypot(qx_c, qy_avg) if fric2d else np.abs(qx_c)
    qx_new = _face_q(qx_c, hf_x, qx_tilde, adv, slope_x, n_x, qmag_x, dt, c_face)

    qx_next = np.zeros_like(qx)
    qx_next[:, 1:-1] = qx_new

    # -- y faces between rows j and j+1 (qy rows 1..ny-1). +qy flows south. --
    eta_n, eta_s = eta[:-1, :], eta[1:, :]
    z_n, z_s = z[:-1, :], z[1:, :]
    hf_y = np.maximum(eta_n, eta_s) - np.maximum(z_n, z_s)
    hf_y = np.where(valid[:-1, :] & valid[1:, :], hf_y, 0.0)
    qy_c = qy[1:-1, :]
    hf_s = np.maximum(hf_y, H_DRY)
    v = np.where(hf_y > H_DRY, qy_c / hf_s, 0.0)
    qx_avg = 0.25 * (qx[:-1, :-1] + qx[:-1, 1:] + qx[1:, :-1] + qx[1:, 1:])
    u = np.where(hf_y > H_DRY, qx_avg / hf_s, 0.0)
    fr = np.hypot(u, v) / np.sqrt(G * hf_s)
    beta = np.clip((fr - FR_LOW) / (FR_HIGH - FR_LOW), 0.0, 1.0)
    if np.any(beta > 0.0):
        vq = v * qy_c
        vq_pad = np.pad(vq, ((1, 1), (0, 0)))
        ay = np.where(v >= 0.0,
                      (vq_pad[1:-1, :] - vq_pad[:-2, :]) / dy,
                      (vq_pad[2:, :] - vq_pad[1:-1, :]) / dy)
        tqy = u * qy_c
        tqy_w = np.hstack((np.zeros((tqy.shape[0], 1)), tqy[:, :-1]))
        tqy_e = np.hstack((tqy[:, 1:], np.zeros((tqy.shape[0], 1))))
        ay = ay + np.where(u >= 0.0, (tqy - tqy_w) / dx, (tqy_e - tqy) / dx)
        ay = np.where(beta > 0.0, ay, 0.0)
        c_face = np.where(beta > 0.0, beta * (np.abs(v) / dy + np.abs(u) / dx), 0.0)
        adv = beta * ay - c_face * qy_c
    else:
        c_face = np.zeros_like(qy_c)
        adv = c_face

    if qy_c.shape[0] > 0:
        q_n = _open_neighbour(qy[:-2, :], qy_c, (0, slice(None)))
        q_s = _open_neighbour(qy[2:, :], qy_c, (-1, slice(None)))
        qy_tilde = THETA * qy_c + 0.5 * (1.0 - THETA) * (q_n + q_s)
    else:
        qy_tilde = qy_c
    slope_y = (eta_s - eta_n) / dy
    n_y = 0.5 * (n[:-1, :] + n[1:, :])
    qmag_y = np.hypot(qx_avg, qy_c) if fric2d else np.abs(qy_c)
    qy_new = _face_q(qy_c, hf_y, qy_tilde, adv, slope_y, n_y, qmag_y, dt, c_face)

    qy_next = np.zeros_like(qy)
    qy_next[1:-1, :] = qy_new

    # FREE: outward only. A copied interior flux can point back in and add water.
    # A one-cell-wide domain has no interior neighbour; the ghost is dry at the
    # cell's own bed, so the slope is the depth over the cell and the edge drains.
    if "E" in free:
        inner = eta[:, -2] if nx >= 2 else z[:, -1]
        qx_next[:, -1] = _free_out(qx[:, -1], h[:, -1], eta[:, -1], inner,
                                   n[:, -1], valid[:, -1], dx, dt)
    if "W" in free:
        inner = eta[:, 1] if nx >= 2 else z[:, 0]
        qx_next[:, 0] = -_free_out(qx[:, 0], h[:, 0], eta[:, 0], inner,
                                   n[:, 0], valid[:, 0], dx, dt)
    if "S" in free:
        inner = eta[-2, :] if ny >= 2 else z[-1, :]
        qy_next[-1, :] = _free_out(qy[-1, :], h[-1, :], eta[-1, :], inner,
                                   n[-1, :], valid[-1, :], dy, dt)
    if "N" in free:
        inner = eta[1, :] if ny >= 2 else z[0, :]
        qy_next[0, :] = -_free_out(qy[0, :], h[0, :], eta[0, :], inner,
                                   n[0, :], valid[0, :], dy, dt)

    # Positivity: scale each cell's outgoing faces by the water it already holds.
    out_w = np.maximum(-qx_next[:, :-1], 0.0) / dx
    out_e = np.maximum(qx_next[:, 1:], 0.0) / dx
    out_n = np.maximum(-qy_next[:-1, :], 0.0) / dy
    out_s = np.maximum(qy_next[1:, :], 0.0) / dy
    tot_out = dt * (out_w + out_e + out_n + out_s)
    scale = np.ones_like(h)
    hot = (tot_out > h) & (tot_out > 1e-12)
    np.divide(h, tot_out, out=scale, where=hot)
    qx_next[:, :-1] = np.where(qx_next[:, :-1] < 0.0, qx_next[:, :-1] * scale, qx_next[:, :-1])
    qx_next[:, 1:] = np.where(qx_next[:, 1:] > 0.0, qx_next[:, 1:] * scale, qx_next[:, 1:])
    qy_next[:-1, :] = np.where(qy_next[:-1, :] < 0.0, qy_next[:-1, :] * scale, qy_next[:-1, :])
    qy_next[1:, :] = np.where(qy_next[1:, :] > 0.0, qy_next[1:, :] * scale, qy_next[1:, :])

    div = ((qx_next[:, 1:] - qx_next[:, :-1]) / dx
           + (qy_next[1:, :] - qy_next[:-1, :]) / dy)
    h_new = np.maximum(0.0, h - dt * div)
    h_new = np.where(valid, h_new, 0.0)

    q_out = (float(np.maximum(qx_next[:, -1], 0.0).sum()) * dy
             + float(np.maximum(-qx_next[:, 0], 0.0).sum()) * dy
             + float(np.maximum(qy_next[-1, :], 0.0).sum()) * dx
             + float(np.maximum(-qy_next[0, :], 0.0).sum()) * dx) * dt
    # Face speed from the discharge that survived the limiter. Interior faces
    # use the face depth; boundary faces use the edge cell depth, so a FREE
    # outflow is not dropped from the edge cell. Faces under 1 cm are zero.
    vxf = np.zeros_like(qx)
    vyf = np.zeros_like(qy)
    if qx_next[:, 1:-1].size:
        vxf[:, 1:-1] = _face_speed(qx_next[:, 1:-1], hf_x)
    vxf[:, 0] = _face_speed(qx_next[:, 0], h[:, 0])
    vxf[:, -1] = _face_speed(qx_next[:, -1], h[:, -1])
    if qy_next[1:-1, :].size:
        vyf[1:-1, :] = _face_speed(qy_next[1:-1, :], hf_y)
    vyf[0, :] = _face_speed(qy_next[0, :], h[0, :])
    vyf[-1, :] = _face_speed(qy_next[-1, :], h[-1, :])
    vx = np.maximum(np.abs(vxf[:, :-1]), np.abs(vxf[:, 1:]))
    vy = np.maximum(np.abs(vyf[:-1, :]), np.abs(vyf[1:, :]))
    speed = np.where(valid, np.hypot(vx, vy), 0.0)
    return qx_next, qy_next, h_new, q_out, speed
