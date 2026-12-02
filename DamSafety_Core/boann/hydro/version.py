"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.3.3"   # 8.3.3: HYB fails on a missing start depth, writes nodata outside the DEM, records face speeds (not a cancelling average), and drops a centred discharge that flows uphill. The dry-inflow step uses the critical-depth bound.
