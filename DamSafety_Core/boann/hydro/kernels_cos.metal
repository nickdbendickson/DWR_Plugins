// Boann COS kernels: Sridharan-style adaptive θ local-inertial face update.
// First scaffolding version. Full adaptive-θ implementation to follow.
// See Sridharan et al. (2020), Water Resources Research.
//
// Currently identical to kernels.metal (ACC). The face update will be replaced
// with an adaptive θ = max(0, 1 - min(|u|, sqrt(g*h)) * dt / dx) form.

#include "kernels.metal"
