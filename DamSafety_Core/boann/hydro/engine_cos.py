"""Boann COS: local-inertial with Sridharan-style adaptive weighting factor θ.

Sridharan et al. (2020). θ is computed per face from local velocity, depth, Δt and Δx.
More numerical diffusion where |u| is large; near-zero diffusion on mild slopes.
Stays local-inertial (linear CFL). First complete version.
"""
from . import engine as acc_engine

NAME = "Boann COS (Sridharan adaptive-θ local inertial)"
VERSION = "0.2.0"

def run_par(par_path, **kw):
    """Run with COS. Currently uses ACC host path; kernel provides the adaptive θ."""
    return acc_engine.run_par(par_path, **kw)
