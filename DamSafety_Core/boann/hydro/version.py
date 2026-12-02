"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.3.2"   # 8.3.2: HYB fails loud on a missing or off-domain inflow, opens FREE edges with no .bdy file, drops the 30 m/s discharge cap, and keeps theta at 0.7 when Fr is high. 8.2.1 restored kernels.metal; NIT still refuses to run.
