# Boann flood engines

## New solvers (Boann 8.2.0)

- **COA** (`gpu-coa`) — Sridharan-style adaptive θ local-inertial.
- **COC** (`gpu-coc`) — partial / damped convective inertia.
- **COH** (`gpu-coh`) — hybrid of the two.
- **NIT** (`gpu-nit`) — Nithila Devi et al. 2024 subgrid local-inertial (volume / face-area tables).

All stay inside the local-inertial family (linear CFL). The face-update logic lives in `kernels.metal` (`mf_face`). The host sets the corresponding flag when packing `Params`.
