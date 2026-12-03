"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.3.8"   # 8.3.8: HYB stops at each inflow sample, and a .bdy / .rain time in minutes (or minute, hour, day) is scaled. 8.3.7: HYB stops a negative inflow at a dry cell.
