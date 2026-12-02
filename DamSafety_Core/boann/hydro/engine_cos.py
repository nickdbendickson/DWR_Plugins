"""Boann COS solver: local-inertial with Sridharan-style adaptive weighting factor θ.

Based on Sridharan et al. (2020), Water Resources Research. Adaptive θ computed from local
velocity, depth, grid and time step; more diffusion where velocities are high.
Stays inside the local-inertial family (linear CFL).
"""
from . import engine as acc_engine

NAME = "Boann COS (Sridharan adaptive-θ local inertial)"
VERSION = "0.1.0"

def run_par(par_path, **kw):
    """Run a deck with the COS solver.

    For the first scaffolding release this delegates to the ACC engine.
    The adaptive-θ face update lives in kernels_cos.metal (to be completed).
    """
    return acc_engine.run_par(par_path, **kw)
