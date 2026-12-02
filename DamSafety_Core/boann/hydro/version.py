"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.2.3"   # 8.2.3: comments and a docstring example name the maintainer by handle (no code change). 8.2.2: COC/COH convective term is implicit upwind. The old (q - qup) form decayed a uniform discharge as q/(1+cx) and always used the lower-index neighbour. ACC still leaves the flag at 0.
