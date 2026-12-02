"""Boann COA: local-inertial with Sridharan-style adaptive weighting factor θ.

When this solver is selected the shared packing path in engine.py must set
Params.adaptive = 1. mf_face then computes θ from the local Courant number.
"""
from . import engine as acc_engine

NAME = "Boann COA (Sridharan adaptive-θ local inertial)"
VERSION = "0.5.0"

def run_par(par_path, **kw):
    return acc_engine.run_par(par_path, **kw)
