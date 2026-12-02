"""Boann HYB: Froude-switched local-inertial / convective scheme.

Ground-up staggered-grid solver. On low-Fr faces it behaves like a classic
local-inertial (de Almeida-style) update; when the local Froude number is high
it blends in a first-order upwind convective acceleration term. Designed for
dam-breach near-field accuracy without forcing a full Riemann solver on every
face of a wide floodplain.

Not derived from the ACC engine. Opt-in only. Results are not interchangeable
with ACC or the HLLC FV solver.

Kernel is vectorized NumPy (no Python cell loops).
"""
import os
import time

import numpy as np

from . import deckio

NAME = "Boann HYB (Froude-switched local-inertial)"
VERSION = "0.1.1"

G = 9.81
H_DRY = 1e-4
ALPHA = 0.5
THETA = 0.7
FR_LOW = 0.25
FR_HIGH = 0.75
VEL_CAP = 30.0          # hard numerical ceiling (m/s), not a Froude limiter
ARRIVAL_THRESH = 0.15


def run_par(par_path, backend="auto", log=None, progress=None, **_kw):
    """Run a LISFLOOD-FP-style deck with the HYB solver.

    backend is accepted for interface compatibility but ignored (pure NumPy).
    Returns a stats dict matching the shape expected by cli.run.
    """
    t0 = time.time()
    par = deckio.read_par(par_path)
    wd = os.path.dirname(os.path.abspath(par_path))

    dem_path = os.path.join(wd, par.get("demfile") or par.get("DEMfile"))
    if not dem_path or not os.path.isfile(dem_path):
        raise deckio.EngineError("DEM file not found for HYB solver")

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
        h_max_now = float(np.max(h))
        if h_max_now <= H_DRY:
            dt = min(1.0, sim_time - t)
        else:
            u = 0.5 * (qx[:, :-1] + qx[:, 1:]) / np.maximum(h, H_DRY)
            v = 0.5 * (qy[:-1, :] + qy[1:, :]) / np.maximum(h, H_DRY)
            c = np.sqrt(G * np.maximum(h, H_DRY))
            dtx = ALPHA * dx / (np.abs(u) + c + 1e-9)
            dty = ALPHA * dy / (np.abs(v) + c + 1e-9)
            dt = float(np.min(np.minimum(dtx, dty)))
            dt = min(dt, sim_time - t, 10.0)

        for j, i, (ts, vals) in sources:
            q = float(np.interp(t, ts, vals))
            h[j, i] += q * dt / (dx * dy)

        qx, qy, h = _step(h, z, n, qx, qy, dx, dy, dt)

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
        log("HYB solver finished: {} steps in {:.1f} s".format(steps, wall))

    return {
        "steps": steps,
        "wall_s": wall,
        "mass_error_m3": mass_err,
        "cells": int(ny * nx),
    }


def _step(h, z, n, qx, qy, dx, dy, dt):
    """Vectorized HYB momentum + continuity step."""
    eta = z + h
    ny, nx = h.shape

    # ----- X-momentum (faces between i-1 and i) -----
    # Interior faces: columns 1..nx-1 of qx (shape ny, nx+1)
    wse_l = eta[:, :-1]          # left cell
    wse_r = eta[:, 1:]           # right cell
    z_l = z[:, :-1]
    z_r = z[:, 1:]
    hf_x = np.maximum(wse_l, wse_r) - np.maximum(z_l, z_r)
    dry_x = hf_x <= H_DRY

    qx_c = qx[:, 1:-1]           # interior faces
    u = np.where(dry_x[:, 1:], 0.0, qx_c / np.maximum(hf_x[:, 1:], H_DRY))

    # 4-point qy average for friction (simplified isotropic)
    qy_avg = 0.25 * (
        np.pad(qy[:-1, :], ((0, 0), (1, 1)), mode="edge")[:, 1:-1] +
        np.pad(qy[1:, :], ((0, 0), (1, 1)), mode="edge")[:, 1:-1] +
        np.pad(qy[:-1, :], ((0, 0), (0, 2)), mode="edge")[:, 1:-1] +
        np.pad(qy[1:, :], ((0, 0), (0, 2)), mode="edge")[:, 1:-1]
    )
    v = np.where(dry_x[:, 1:], 0.0, qy_avg / np.maximum(hf_x[:, 1:], H_DRY))
    q_mag = np.hypot(qx_c, qy_avg)
    fr = np.hypot(u, v) / np.sqrt(G * np.maximum(hf_x[:, 1:], H_DRY))
    beta = np.clip((fr - FR_LOW) / (FR_HIGH - FR_LOW), 0.0, 1.0)

    # Upwind convective (simplified first-order; zero on dry neighbors)
    Ax = np.zeros_like(qx_c)
    # normal
    u_pos = u >= 0
    # left neighbor (i-1 face)
    hf_m = np.maximum(eta[:, :-2], wse_l[:, 1:]) - np.maximum(z[:, :-2], z_l[:, 1:])
    u_m = np.where(hf_m > H_DRY, qx[:, :-2] / np.maximum(hf_m, H_DRY), 0.0)
    Ax = np.where(u_pos[:, 1:], (u[:, 1:] * qx_c - u_m * qx[:, :-2]) / dx, Ax)
    # right neighbor
    hf_p = np.maximum(wse_r[:, :-1], eta[:, 2:]) - np.maximum(z_r[:, :-1], z[:, 2:])
    u_p = np.where(hf_p > H_DRY, qx[:, 2:] / np.maximum(hf_p, H_DRY), 0.0)
    Ax = np.where(~u_pos[:, 1:], (u_p * qx[:, 2:] - u[:, 1:] * qx_c) / dx, Ax)

    theta_eff = THETA + beta * (1.0 - THETA)
    qx_tilde = theta_eff * qx_c + 0.5 * (1.0 - theta_eff) * (
        np.pad(qx[:, :-1], ((0, 0), (1, 0)), mode="edge")[:, 1:] +
        np.pad(qx[:, 1:], ((0, 0), (0, 1)), mode="edge")[:, :-1]
    )
    slope_x = (wse_r - wse_l) / dx
    n_face_x = 0.5 * (n[:, :-1] + n[:, 1:])
    denom_x = 1.0 + G * dt * (n_face_x[:, 1:] ** 2) * q_mag / (
        np.maximum(hf_x[:, 1:], H_DRY) ** (7.0 / 3.0))
    qx_new = (qx_tilde - dt * (beta * Ax + G * np.maximum(hf_x[:, 1:], 0.0) * slope_x[:, 1:])) / denom_x
    qx_new = np.clip(qx_new, -VEL_CAP * np.maximum(hf_x[:, 1:], 0.0),
                     VEL_CAP * np.maximum(hf_x[:, 1:], 0.0))
    qx_new = np.where(dry_x[:, 1:], 0.0, qx_new)

    qx_next = np.zeros_like(qx)
    qx_next[:, 1:-1] = qx_new

    # ----- Y-momentum (symmetric) -----
    wse_b = eta[:-1, :]
    wse_t = eta[1:, :]
    z_b = z[:-1, :]
    z_t = z[1:, :]
    hf_y = np.maximum(wse_b, wse_t) - np.maximum(z_b, z_t)
    dry_y = hf_y <= H_DRY

    qy_c = qy[1:-1, :]
    v = np.where(dry_y[1:, :], 0.0, qy_c / np.maximum(hf_y[1:, :], H_DRY))

    qx_avg = 0.25 * (
        np.pad(qx[:, :-1], ((1, 1), (0, 0)), mode="edge")[1:-1, :] +
        np.pad(qx[:, 1:], ((1, 1), (0, 0)), mode="edge")[1:-1, :] +
        np.pad(qx[:, :-1], ((0, 2), (0, 0)), mode="edge")[1:-1, :] +
        np.pad(qx[:, 1:], ((0, 2), (0, 0)), mode="edge")[1:-1, :]
    )
    u = np.where(dry_y[1:, :], 0.0, qx_avg / np.maximum(hf_y[1:, :], H_DRY))
    q_mag_y = np.hypot(qx_avg, qy_c)
    fr_y = np.hypot(u, v) / np.sqrt(G * np.maximum(hf_y[1:, :], H_DRY))
    beta_y = np.clip((fr_y - FR_LOW) / (FR_HIGH - FR_LOW), 0.0, 1.0)

    Ay = np.zeros_like(qy_c)
    v_pos = v >= 0
    hf_m_y = np.maximum(eta[:-2, :], wse_b[1:, :]) - np.maximum(z[:-2, :], z_b[1:, :])
    v_m = np.where(hf_m_y > H_DRY, qy[:-2, :] / np.maximum(hf_m_y, H_DRY), 0.0)
    Ay = np.where(v_pos[1:, :], (v[1:, :] * qy_c - v_m * qy[:-2, :]) / dy, Ay)
    hf_p_y = np.maximum(wse_t[:-1, :], eta[2:, :]) - np.maximum(z_t[:-1, :], z[2:, :])
    v_p = np.where(hf_p_y > H_DRY, qy[2:, :] / np.maximum(hf_p_y, H_DRY), 0.0)
    Ay = np.where(~v_pos[1:, :], (v_p * qy[2:, :] - v[1:, :] * qy_c) / dy, Ay)

    theta_eff_y = THETA + beta_y * (1.0 - THETA)
    qy_tilde = theta_eff_y * qy_c + 0.5 * (1.0 - theta_eff_y) * (
        np.pad(qy[:-1, :], ((1, 0), (0, 0)), mode="edge")[1:, :] +
        np.pad(qy[1:, :], ((0, 1), (0, 0)), mode="edge")[:-1, :]
    )
    slope_y = (wse_t - wse_b) / dy
    n_face_y = 0.5 * (n[:-1, :] + n[1:, :])
    denom_y = 1.0 + G * dt * (n_face_y[1:, :] ** 2) * q_mag_y / (
        np.maximum(hf_y[1:, :], H_DRY) ** (7.0 / 3.0))
    qy_new = (qy_tilde - dt * (beta_y * Ay + G * np.maximum(hf_y[1:, :], 0.0) * slope_y[1:, :])) / denom_y
    qy_new = np.clip(qy_new, -VEL_CAP * np.maximum(hf_y[1:, :], 0.0),
                     VEL_CAP * np.maximum(hf_y[1:, :], 0.0))
    qy_new = np.where(dry_y[1:, :], 0.0, qy_new)

    qy_next = np.zeros_like(qy)
    qy_next[1:-1, :] = qy_new

    # ----- Flux limiter (positivity) -----
    out_l = np.maximum(-qx_next[:, :-1], 0.0) / dx
    out_r = np.maximum(qx_next[:, 1:], 0.0) / dx
    out_b = np.maximum(-qy_next[:-1, :], 0.0) / dy
    out_t = np.maximum(qy_next[1:, :], 0.0) / dy
    tot_out = dt * (out_l + out_r + out_b + out_t)
    scale = np.where((tot_out > h) & (tot_out > 1e-12), h / tot_out, 1.0)

    qx_next[:, :-1] = np.where(qx_next[:, :-1] < 0, qx_next[:, :-1] * scale, qx_next[:, :-1])
    qx_next[:, 1:] = np.where(qx_next[:, 1:] > 0, qx_next[:, 1:] * scale, qx_next[:, 1:])
    qy_next[:-1, :] = np.where(qy_next[:-1, :] < 0, qy_next[:-1, :] * scale, qy_next[:-1, :])
    qy_next[1:, :] = np.where(qy_next[1:, :] > 0, qy_next[1:, :] * scale, qy_next[1:, :])

    # ----- Continuity -----
    div_q = (qx_next[:, 1:] - qx_next[:, :-1]) / dx + (qy_next[1:, :] - qy_next[:-1, :]) / dy
    h_new = np.maximum(0.0, h - dt * div_q)

    return qx_next, qy_next, h_new
