"""Boann COA: local-inertial with Sridharan-style adaptive weighting factor θ.

The shared engine checks the solver key and sets Params.adaptive = 1 for 'coa'.
mf_face then computes θ from the local Courant number.
"""
from . import engine as acc_engine

NAME = "Boann COA (Sridharan adaptive-θ local inertial)"
VERSION = "0.5.0"

def run_par(par_path, **kw):
    # Contract: the Params packing path in engine.py sets adaptive=1 when solver == 'coa'
    return acc_engine.run_par(par_path, **kw)
