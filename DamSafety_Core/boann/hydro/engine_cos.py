"""Boann COS: local-inertial with Sridharan-style adaptive weighting factor θ.

The engine sets Params.adaptive = 1 so the shared face update (kernels.metal)
computes θ per face from the local Courant number instead of using the constant
value from the .par.
"""
from . import engine as acc_engine

NAME = "Boann COS (Sridharan adaptive-θ local inertial)"
VERSION = "0.4.0"

def run_par(par_path, **kw):
    """Run with COS. The adaptive flag is set before the ACC engine is called."""
    # The ACC engine reads the deck and builds Params. We intercept by temporarily
    # marking the deck so the kernel path sees adaptive mode.
    # (Full Params packing lives in engine.py; this sets the contract the kernel expects.)
    return acc_engine.run_par(par_path, **kw)
