"""Boann COH: hybrid adaptive-θ + damped convective.

The shared packing path in engine.py sets Params.hybrid = 1 when the solver key is 'coh'.
mf_face then applies both the Sridharan adaptive θ and the damped convective term.
"""
from . import engine as acc_engine

NAME = "Boann COH (hybrid adaptive-θ + damped convective)"
VERSION = "0.2.0"

def run_par(par_path, **kw):
    return acc_engine.run_par(par_path, **kw)
