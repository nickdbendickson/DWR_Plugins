"""Boann COC: local-inertial + partial / damped convective inertia.

The shared packing path in engine.py sets Params.convective = 1 when the solver key is 'coc'.
mf_face then adds a depth-ramped first-order upwind convective term.
"""
from . import engine as acc_engine

NAME = "Boann COC (partial / damped convective inertia)"
VERSION = "0.2.0"

def run_par(par_path, **kw):
    return acc_engine.run_par(par_path, **kw)
