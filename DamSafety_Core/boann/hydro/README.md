# Boann flood engines

## New solvers (Boann 8.2.0)

- **COS** (`gpu-cos`) — Sridharan-style adaptive θ local-inertial.
- **COP** (`gpu-cop`) — partial / damped convective inertia.
- **COH** (`gpu-coh`) — hybrid of the two.

All three stay inside the local-inertial family (linear CFL). The face-update logic lives in `kernels.metal` (`mf_face`). The host sets the corresponding flag (`adaptive`, `convective` or `hybrid`) when packing `Params`.
