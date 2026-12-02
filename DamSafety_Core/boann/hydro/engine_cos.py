"""Boann COS: local-inertial with Sridharan-style adaptive weighting factor θ.

Sridharan et al. (2020). θ is computed per face from the local Courant number:
    θ = max(0, 1 - min(|u|, sqrt(g h)) * Δt / Δx)
More numerical diffusion where velocities are high; approaches pure local-inertial
on mild slopes. Linear CFL condition is unchanged.
"""
from . import engine as acc_engine

NAME = "Boann COS (Sridharan adaptive-θ local inertial)"
VERSION = "0.3.0"

def run_par(par_path, **kw):
    """Run a deck with the COS solver.

    Host path is still the ACC engine; the adaptive-θ form lives in
    kernels_cos.metal (mf_face_cos). A dedicated kernel dispatch follows.
    """
    return acc_engine.run_par(par_path, **kw)
