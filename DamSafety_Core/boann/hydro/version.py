"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.2.2"   # 8.2.2: comments and a docstring example name the maintainer by handle (no code change). 8.2.1: kernels.metal restored (8.2.0 had left a stub, so nothing compiled). ACC keeps adaptive=convective=hybrid=0, so the face update is the 8.1.0 update. COA/COC/COH set those flags. NIT refuses to run until the subgrid tables exist.
