"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.3.6"   # 8.3.6: HYB stops a negative inflow at a dry cell. The old path dug a hole, then the next step's depth clip filled it back in and the mass balance kept the extraction.
