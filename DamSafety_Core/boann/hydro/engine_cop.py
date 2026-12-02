"""Boann COP: local-inertial + partial / damped convective inertia.

Adds a controlled first-order upwind convective term, ramped by depth and bed-step
so it cannot destabilise wet–dry fronts or discontinuous topography.
"""
from . import engine as acc_engine

NAME = "Boann COP (partial / damped convective inertia)"
VERSION = "0.1.0"

def run_par(par_path, **kw):
    return acc_engine.run_par(par_path, **kw)
