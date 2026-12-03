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
VERSION = "0.1.12"  # 0.1.12: CFL uses face depth with the 1 cm floor (Absaraka fringe stall). 0.1.11: a negative inflow stops at a dry cell.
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
