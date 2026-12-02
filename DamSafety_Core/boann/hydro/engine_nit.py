"""Boann NIT: subgrid local-inertial formulation after Nithila Devi et al. 2024.

Registered so the name cannot be mistaken for a finished solver. The volume and
face-area tables are not built. This module refuses to run rather than publish
the coarse ACC depths under the NIT name. Use ACC (gpu) or sub-grid local
inertial (gpu-subli) until the tables exist.
"""
from .deckio import EngineError

NAME = "Boann NIT (Nithila Devi subgrid local-inertial, 2024)"
VERSION = "0.1.1"

def run_par(par_path, **kw):
    raise EngineError(
        "Boann NIT is not implemented: the subgrid volume and face-area tables "
        "(Nithila Devi et al. 2024) are not built, so this solver will not run the "
        "coarse ACC grid under the NIT name. Use Boann ACC (gpu) or sub-grid local "
        "inertial (gpu-subli).")
