"""Boann's own version: one number for the whole engine family.

Bump it when anything in this folder changes what a run computes or what the command line accepts
(minor for a new solver, option or output; patch for a fix; major when an existing result moves).
"""
BOANN_VERSION = "8.6.0"   # 8.6.0: NIT (engine_nit.py), the sub-grid local-inertial solver written clean-room from the Boann 9.0 spec, replaces the 3.79-8.4 sub-grid local inertial behind --solver subli / gpu-subli (now a deprecated alias for nit); its results move (Lake Delhi 30 m, n 0.06: +1.39 ft at the marks vs +1.60). The old engine files stay until the retire step. 8.4.1: bc9.py, the Boann 9 boundary loader written fresh from the 9.0 clean-engine spec, is added beside the old one; no solver uses it yet, so no result moves. 8.4.0: COA, COC, COH, HYB and the NIT name-only stub are removed. The solvers are again ACC, SGC, FV1, FV2, DG2, sub-grid FV and sub-grid local inertial, which is the set from before those were added. The CO face flags are out of Params; they were 0 for every remaining solver, so those results do not move. FV2 keeps the 8.3.8 hydrostatic bed reconstruction.
