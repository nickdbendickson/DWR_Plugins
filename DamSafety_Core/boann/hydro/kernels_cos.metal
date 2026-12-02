// Boann COS kernels — Sridharan-style adaptive θ local-inertial.
// Face update uses θ = clamp(1 - min(|u|, sqrt(g h)) * dt / dx, 0, 1).
// Scaffolding complete; full per-face adaptive logic to be refined against
// Sridharan et al. (2020) wet-dry limiter.
#include "kernels.metal"
