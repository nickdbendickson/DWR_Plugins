# Boann flood engines

## Solvers (Boann 8.3.8)

- **COA** (`gpu-coa`) — Sridharan-style adaptive θ local-inertial. Sets `Params.adaptive`.
- **COC** (`gpu-coc`) — implicit upwind convective inertia, depth-ramped. Sets `Params.convective`. A uniform discharge is not decayed.
- **COH** (`gpu-coh`) — adaptive θ plus that convective term. Sets `Params.hybrid`.
- **NIT** (`gpu-nit`) — name reserved for Nithila Devi et al. 2024 subgrid tables. Refuses to run. It does not publish an ACC depth under this name. Use `gpu` or `gpu-subli`.
- **HYB** (`hyb`, `froude`) — Froude-switched local-inertial / convective, NumPy only. Not `gpu-hyb` (there is no Metal kernel). A missing inflow or start depth raises. A negative inflow stops at a dry cell. The step stops at each inflow sample, so one long step cannot drop a limb. FREE edges open without a `.bdy`, including a one-cell-wide edge. The hydrograph holds its last value, as ACC does. maxVc is the limited face speed, and a face shallower than 1 cm publishes none. A tighter `cfl` and `1Dfriction` are read. Nodata cells stay nodata.

COA, COC and COH are the ACC face update with one flag. The flag stays 0 for ACC, SGC, FV, FV2 and DG2, so those results are unchanged. 8.2.0 had replaced `kernels.metal` with a stub that did not compile; 8.2.1 restores the kernel body.
