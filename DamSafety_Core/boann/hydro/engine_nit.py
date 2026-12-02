"""Boann NIT: subgrid local-inertial formulation after Nithila Devi et al. 2024.

Uses precomputed subgrid volume and face-area tables looked up from water-surface
elevation. The face update itself remains local-inertial (can be combined with
COA/COC/COH flags). Currently a thin wrapper that delegates to the shared ACC path;
subgrid table support is the next implementation step.
"""
from . import engine as acc_engine

NAME = "Boann NIT (Nithila Devi subgrid local-inertial, 2024)"
VERSION = "0.1.0"

def run_par(par_path, **kw):
    return acc_engine.run_par(par_path, **kw)
