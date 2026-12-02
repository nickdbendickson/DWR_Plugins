# Boann flood engines

## New solvers (Boann 8.2.0)

- **COA** (`gpu-coa`) — Sridharan-style adaptive θ local-inertial.
- **COC** (`gpu-coc`) — partial / damped convective inertia.
- **COH** (`gpu-coh`) — hybrid of the two.

All three stay inside the local-inertial family (linear CFL). The face-update logic lives in `kernels.metal` (`mf_face`). The host sets the corresponding flag (`adaptive`, `convective` or `hybrid`) when packing `Params`.
