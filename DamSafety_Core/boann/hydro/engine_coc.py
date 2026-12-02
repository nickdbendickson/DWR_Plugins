"""Boann COC: local-inertial + partial / damped convective inertia.

When this solver is selected the shared packing path in engine.py must set
Params.convective = 1. mf_face then adds a depth-ramped first-order upwind convective term.
"""
from . import engine as acc_engine

NAME = "Boann COC (partial / damped convective inertia)"
VERSION = "0.2.0"

def run_par(par_path, **kw):
    return acc_engine.run_par(par_path, **kw)
