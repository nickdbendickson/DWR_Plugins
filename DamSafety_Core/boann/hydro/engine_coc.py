"""Boann COC: local-inertial plus a depth-ramped first-order upwind convective term.

run_par asks the shared ACC engine to set Params.convective = 1. The term is
damp * (|u| dt / dx) * (q - q_up), with damp = min(1, hf / 0.05), and the same
factor in the friction denominator. ACC leaves the flag at 0.
"""
from . import engine as acc_engine

NAME = "Boann COC (partial / damped convective inertia)"
VERSION = "0.3.0"

def run_par(par_path, **kw):
    kw["convective"] = 1
    return acc_engine.run_par(par_path, **kw)
