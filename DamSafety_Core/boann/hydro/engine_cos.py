"""Boann COS: local-inertial with Sridharan-style adaptive weighting factor θ.

When this solver is selected the host sets Params.adaptive = 1 before the
kernels run. mf_face in kernels.metal then computes
    θ = max(0, 1 - min(|u|, sqrt(g*h)) * dt / dx)
per face instead of the constant theta from the .par file.
"""
from . import engine as acc_engine

NAME = "Boann COS (Sridharan adaptive-θ local inertial)"
VERSION = "0.5.0"

def run_par(par_path, **kw):
    """Run a deck with the COS solver (adaptive θ).

    The shared ACC engine is used for host/batch/output logic. The adaptive
    flag is expected to be set in the Params packing path when the solver key
    is 'cos'. (See engine.py Params construction.)
    """
    return acc_engine.run_par(par_path, **kw)
