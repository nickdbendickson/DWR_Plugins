"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.5.0"   # 8.5.0: FV1 / FV2 / DG2 domain-edge rules restated from the Boann 9 spec (wall, FREE, water-level ghost cells in one mf_edge_face; series interpolation rewritten). Every deck without an HFIX / HVAR edge is bit-identical to 8.4.0; water-level edges now take the Riemann-invariant ghost velocity (EA Test 1 moves <= 3 mm). 8.4.1: bc9.py, the Boann 9 boundary loader written fresh from the 9.0 clean-engine spec, is added beside the old one; no solver uses it yet, so no result moves. 8.4.0: COA, COC, COH, HYB and the NIT name-only stub are removed. The solvers are again ACC, SGC, FV1, FV2, DG2, sub-grid FV and sub-grid local inertial, which is the set from before those were added. The CO face flags are out of Params; they were 0 for every remaining solver, so those results do not move. FV2 keeps the 8.3.8 hydrostatic bed reconstruction.
