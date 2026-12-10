"""ND REG_05.2026 Figures 5.1 / 5.2 flood danger zones (ACER TM 11 Figs 2 and 3).

Audit F30: CURVES come from DamSafety_Core.damsuite.tm11_curves (one table). This module
keeps HazardLite's integer zone API (LOW/JUDGMENT/HIGH = 0/1/2) and vectorised `zones()`.
"""
import numpy as np

from DamSafety_Core.damsuite.tm11_curves import CURVES  # noqa: F401  (tests compare equality)

LOW, JUDGMENT, HIGH = 0, 1, 2
ZONE_NAMES = {LOW: "Low", JUDGMENT: "Judgment", HIGH: "High"}


def zones(kind, depth_ft, vel_fts):
    """Zone (LOW / JUDGMENT / HIGH) of each depth-velocity pair; kind 'house' or 'mobile'."""
    c = CURVES[kind]
    d = np.asarray(depth_ft, dtype=float)
    v = np.clip(np.asarray(vel_fts, dtype=float), 0.0, None)
    lo = np.interp(v, c["v"], c["low"])
    hi = np.interp(v, c["v"], c["high"])
    z = np.full(d.shape, LOW, dtype=np.int8)
    z[(d >= lo) & (d > 0)] = JUDGMENT
    z[d >= hi] = HIGH
    return z
