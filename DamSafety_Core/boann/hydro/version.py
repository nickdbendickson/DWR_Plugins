"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.3.4"   # 8.3.4: HYB fails on a missing start depth, writes nodata outside the DEM, records the face speed (no 1 cm cutoff), drops an uphill centred discharge, and stops a hydrograph at its last time instead of holding it.
