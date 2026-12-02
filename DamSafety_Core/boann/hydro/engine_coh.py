"""Boann COH: hybrid of adaptive-θ (COS) and damped convective (COP).

Combines Sridharan adaptive weighting with a further-modulated convective term.
"""
from . import engine as acc_engine

NAME = "Boann COH (hybrid adaptive-θ + damped convective)"
VERSION = "0.1.0"

def run_par(par_path, **kw):
    return acc_engine.run_par(par_path, **kw)
