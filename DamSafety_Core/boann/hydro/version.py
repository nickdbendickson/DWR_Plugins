"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.3.5"   # 8.3.5: COC/COH advect upstream (uniform flow no longer decays as q/(1+cx)). HYB holds the last hydrograph value, records the limited face speed, honours a tighter cfl and 1Dfriction, and rejects a non-positive initial_tstep or saveint.
