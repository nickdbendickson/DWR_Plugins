"""Boann hybrid: Froude-switched local-inertial / convective scheme.

Ground-up staggered-grid solver. On low-Fr faces it behaves like a classic
local-inertial (de Almeida-style) update; when the local Froude number is high
it blends in a first-order upwind convective acceleration term. Designed for
dam-breach near-field accuracy without forcing a full Riemann solver on every
face of a wide floodplain.

Not derived from the ACC engine. Opt-in only. Results are not interchangeable
with ACC or the HLLC FV solver.
"""
import os
import time

import numpy as np

from . import deckio

NAME = "Boann hybrid (Froude-switched local-inertial)"
VERSION = "0.1.0"

G = 9.81
H_DRY = 1e-4
ALPHA = 0.5
THETA = 0.7
FR_LOW = 0.25
FR_HIGH = 0.75
VEL_CAP = 30.0          # hard numerical ceiling (m/s), not a Froude limiter
ARRIVAL_THRESH = 0.15


def run_par(par_path, backend="auto", log=None, progress=None, **_kw):
    """Run a LISFLOOD-FP-style deck with the hybrid solver.

    backend is accepted for interface compatibility but ignored (pure NumPy).
    Returns a stats dict matching the shape expected by cli.run.
    """
    t0 = time.time()
    par = deckio.read_par(par_path)
    wd = os.path.dirname(os.path.abspath(par_path))

    dem_path = os.path.join(wd, par.get("demfile") or par.get("DEMfile"))
    if not dem_path or not os.path.isfile(dem_path):
        raise deckio.EngineError("DEM file not found for hybrid solver")

    z, xll, yll, dx, nodata = deckio._read_asc(dem_path)
    ny, nx = z.shape
    dy = dx

    # optional Manning
    n = np.full((ny, nx), 0.03, dtype=np.float64)
    nfile = par.get("manningfile") or par.get("nfile")
    if nfile:
        npth = os.path.join(wd, nfile)
        if os.path.isfile(npth):
            n_arr, *_ = deckio._read_asc(npth, shape=(ny, nx))
            n = np.where(np.isfinite(n_arr), n_arr, n)

    # initial depth (zero unless a start file is present)
    h = np.zeros((ny, nx), dtype=np.float64)
    start = par.get("startfile") or par.get("start")
    if start:
        sp = os.path.join(wd, start)
        if os.path.isfile(sp):
            h_arr, *_ = deckio._read_asc(sp, shape=(ny, nx))
            h = np.where(np.isfinite(h_arr), np.maximum(h_arr, 0.0), 0.0)

    # face discharges
    qx = np.zeros((ny, nx + 1), dtype=np.float64)
    qy = np.zeros((ny + 1, nx), dtype=np.float64)

    # outputs
    h_max = np.zeros_like(h)
    wse_max = np.full_like(h, nodata)
    vel_max = np.zeros_like(h)
    hv_max = np.zeros_like(h)
    t_arrival = np.full_like(h, -1.0)

    sim_time = float(par.get("sim_time") or par.get("simtime") or 3600.0)
    saveint = float(par.get("saveint") or 0.0)
    massint = float(par.get("massint") or 0.0)

    # simple point sources from .bci / .bdy (QVAR only, for now)
    sources = []
    bci = par.get("bcifile") or par.get("bci")
    bdy = par.get("bdyfile") or par.get("bdy")
    if bci and bdy:
        pts, _free = deckio.read_bci(os.path.join(wd, bci))
        series = deckio.read_bdy(os.path.join(wd, bdy))
        for x, y, name in pts:
            if name in series:
                # convert world coords to cell indices (approx)
                i = int(round((x - xll) / dx))
                j = int(round((y - yll) / dy))
                if 0 <= i < nx and 0 <= j < ny:
                    sources.append((j, i, series[name]))

    t = 0.0
    steps = 0
    next_save = saveint if saveint > 0 else sim_time + 1
    next_mass = massint if massint > 0 else sim_time + 1
    mass_err = 0.0
    vol0 = float(np.sum(h) * dx * dy)

    while t < sim_time - 1e-9:
        # adaptive dt
        h_max_now = float(np.max(h))
        if h_max_now <= H_DRY:
            dt = min(1.0, sim_time - t)
        else:
            # rough CFL using cell-centered velocities
            u = 0.5 * (qx[:, :-1] + qx[:, 1:]) / np.maximum(h, H_DRY)
            v = 0.5 * (qy[:-1, :] + qy[1:, :]) / np.maximum(h, H_DRY)
            c = np.sqrt(G * np.maximum(h, H_DRY))
            dtx = ALPHA * dx / (np.abs(u) + c + 1e-9)
            dty = ALPHA * dy / (np.abs(v) + c + 1e-9)
            dt = float(np.min(np.minimum(dtx, dty)))
            dt = min(dt, sim_time - t, 10.0)

        # sources
        for j, i, (ts, vals) in sources:
            q = float(np.interp(t, ts, vals))
            # distribute as depth increment over the cell (simple)
            h[j, i] += q * dt / (dx * dy)

        # momentum + continuity
        qx, qy, h = _step(h, z, n, qx, qy, dx, dy, dt)

        # outputs
        wet = h > H_DRY
        h_max = np.maximum(h_max, h)
        wse = z + h
        wse_max = np.where(wet, np.maximum(wse_max, wse), wse_max)
        u = 0.5 * (qx[:, :-1] + qx[:, 1:]) / np.maximum(h, H_DRY)
        v = 0.5 * (qy[:-1, :] + qy[1:, :]) / np.maximum(h, H_DRY)
        vel = np.hypot(u, v)
        vel_max = np.maximum(vel_max, vel)
        hv_max = np.maximum(hv_max, h * vel)
        new_arr = (t_arrival < 0) & (h >= ARRIVAL_THRESH)
        t_arrival[new_arr] = t

        t += dt
        steps += 1

        if progress and steps % 50 == 0:
            progress(t, sim_time)

        if t >= next_save:
            next_save += saveint
        if t >= next_mass:
            vol = float(np.sum(h) * dx * dy)
            mass_err = vol - vol0
            next_mass += massint

    # write results
    root = os.path.join(wd, str(par.get("dirroot", "results")),
                        str(par.get("resroot", "run")))
    os.makedirs(os.path.dirname(root), exist_ok=True)

    deckio._write_asc(root + ".max", h_max, xll, yll, dx)
    deckio._write_asc(root + ".maxVc", vel_max, xll, yll, dx)
    deckio._write_asc(root + ".maxDV", hv_max, xll, yll, dx)
    deckio._write_asc(root + ".inittm", np.where(t_arrival >= 0, t_arrival, nodata),
                      xll, yll, dx)
    deckio._write_asc(root + ".mxe", np.where(wse_max > nodata / 2, wse_max, nodata),
                      xll, yll, dx)

    wall = time.time() - t0
    if log:
        log("hybrid solver finished: {} steps in {:.1f} s".format(steps, wall))

    return {
        "steps": steps,
        "wall_s": wall,
        "mass_error_m3": mass_err,
        "cells": int(ny * nx),
    }


def _step(h, z, n, qx, qy, dx, dy, dt):
    """One hybrid momentum + continuity step. Returns new (qx, qy, h)."""
    ny, nx = h.shape
    eta = z + h

    # --- x-momentum ---
    qx_next = np.zeros_like(qx)
    for i in range(1, nx):
        for j in range(ny):
            wse_l, wse_r = eta[j, i - 1], eta[j, i]
            hf = max(wse_l, wse_r) - max(z[j, i - 1], z[j, i])
            if hf <= H_DRY:
                continue
            qx_c = qx[j, i]
            u = qx_c / hf
            # 4-point average of qy for isotropic friction
            j_m, j_p = max(0, j - 1), min(ny - 1, j + 1)
            qy_avg = 0.25 * (qy[j_m, i - 1] + qy[j_p, i - 1] +
                             qy[j_m, i] + qy[j_p, i])
            v = qy_avg / hf
            q_mag = np.hypot(qx_c, qy_avg)
            fr = np.hypot(u, v) / np.sqrt(G * hf)
            beta = float(np.clip((fr - FR_LOW) / (FR_HIGH - FR_LOW), 0.0, 1.0))

            Ax = 0.0
            if beta > 0.0:
                # first-order upwind convective terms
                if u >= 0.0 and i > 1:
                    hf_m = max(eta[j, i - 2], wse_l) - max(z[j, i - 2], z[j, i - 1])
                    if hf_m > H_DRY:
                        u_m = qx[j, i - 1] / hf_m
                        Ax += (u * qx_c - u_m * qx[j, i - 1]) / dx
                elif u < 0.0 and i < nx - 1:
                    hf_p = max(wse_r, eta[j, i + 1]) - max(z[j, i], z[j, i + 1])
                    if hf_p > H_DRY:
                        u_p = qx[j, i + 1] / hf_p
                        Ax += (u_p * qx[j, i + 1] - u * qx_c) / dx
                # transverse (simplified)
                if v >= 0.0:
                    Ax += (v * qx_c - v * qx[j, max(0, i - 1)]) / dy
                else:
                    Ax += (v * qx[j, min(nx, i + 1)] - v * qx_c) / dy

            theta_eff = THETA + beta * (1.0 - THETA)
            qx_tilde = theta_eff * qx_c + 0.5 * (1.0 - theta_eff) * (
                qx[j, max(0, i - 1)] + qx[j, min(nx, i + 1)])
            slope = (wse_r - wse_l) / dx
            n_face = 0.5 * (n[j, i - 1] + n[j, i])
            rf = hf
            denom = 1.0 + G * dt * (n_face * n_face) * q_mag / (
                hf * max(rf, H_DRY) ** (4.0 / 3.0))
            qx_new = (qx_tilde - dt * (beta * Ax + G * hf * slope)) / denom
            qx_next[j, i] = float(np.clip(qx_new, -VEL_CAP * hf, VEL_CAP * hf))

    # --- y-momentum (symmetric) ---
    qy_next = np.zeros_like(qy)
    for j in range(1, ny):
        for i in range(nx):
            wse_b, wse_t = eta[j - 1, i], eta[j, i]
            hf = max(wse_b, wse_t) - max(z[j - 1, i], z[j, i])
            if hf <= H_DRY:
                continue
            qy_c = qy[j, i]
            v = qy_c / hf
            i_m, i_p = max(0, i - 1), min(nx - 1, i + 1)
            qx_avg = 0.25 * (qx[j - 1, i_m] + qx[j - 1, i_p] +
                             qx[j, i_m] + qx[j, i_p])
            u = qx_avg / hf
            q_mag = np.hypot(qx_avg, qy_c)
            fr = np.hypot(u, v) / np.sqrt(G * hf)
            beta = float(np.clip((fr - FR_LOW) / (FR_HIGH - FR_LOW), 0.0, 1.0))

            Ay = 0.0
            if beta > 0.0:
                if v >= 0.0 and j > 1:
                    hf_m = max(eta[j - 2, i], wse_b) - max(z[j - 2, i], z[j - 1, i])
                    if hf_m > H_DRY:
                        v_m = qy[j - 1, i] / hf_m
                        Ay += (v * qy_c - v_m * qy[j - 1, i]) / dy
                elif v < 0.0 and j < ny - 1:
                    hf_p = max(wse_t, eta[j + 1, i]) - max(z[j, i], z[j + 1, i])
                    if hf_p > H_DRY:
                        v_p = qy[j + 1, i] / hf_p
                        Ay += (v_p * qy[j + 1, i] - v * qy_c) / dy
                if u >= 0.0:
                    Ay += (u * qy_c - u * qy[max(0, j - 1), i]) / dx
                else:
                    Ay += (u * qy[min(ny, j + 1), i] - u * qy_c) / dx

            theta_eff = THETA + beta * (1.0 - THETA)
            qy_tilde = theta_eff * qy_c + 0.5 * (1.0 - theta_eff) * (
                qy[max(0, j - 1), i] + qy[min(ny, j + 1), i])
            slope = (wse_t - wse_b) / dy
            n_face = 0.5 * (n[j - 1, i] + n[j, i])
            rf = hf
            denom = 1.0 + G * dt * (n_face * n_face) * q_mag / (
                hf * max(rf, H_DRY) ** (4.0 / 3.0))
            qy_new = (qy_tilde - dt * (beta * Ay + G * hf * slope)) / denom
            qy_next[j, i] = float(np.clip(qy_new, -VEL_CAP * hf, VEL_CAP * hf))

    # flux limiter (positivity)
    for j in range(ny):
        for i in range(nx):
            out_l = max(-qx_next[j, i], 0.0) / dx
            out_r = max(qx_next[j, i + 1], 0.0) / dx
            out_b = max(-qy_next[j, i], 0.0) / dy
            out_t = max(qy_next[j + 1, i], 0.0) / dy
            tot_out = dt * (out_l + out_r + out_b + out_t)
            if tot_out > h[j, i] and tot_out > 1e-12:
                scale = h[j, i] / tot_out
                if qx_next[j, i] < 0:
                    qx_next[j, i] *= scale
                if qx_next[j, i + 1] > 0:
                    qx_next[j, i + 1] *= scale
                if qy_next[j, i] < 0:
                    qy_next[j, i] *= scale
                if qy_next[j + 1, i] > 0:
                    qy_next[j + 1, i] *= scale

    # continuity
    h_new = h.copy()
    for j in range(ny):
        for i in range(nx):
            div_q = (qx_next[j, i + 1] - qx_next[j, i]) / dx + \
                    (qy_next[j + 1, i] - qy_next[j, i]) / dy
            h_new[j, i] = max(0.0, h[j, i] - dt * div_q)

    return qx_next, qy_next, h_new
