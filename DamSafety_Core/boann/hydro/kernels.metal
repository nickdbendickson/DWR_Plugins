// DamSafety flood engine kernels: the local-inertial scheme of LISFLOOD-FP's default
// "acceleration" solver (Bates, Horritt and Fewtrell 2010), one GPU thread per cell or face.
//
// This one source is compiled two ways:
//   - by Metal at run time on a Mac (backends.MetalBackend, Apple GPU, float32);
//   - as C++ with mf_shim.h (cpu_kernels.cpp, backends.CpuBackend), the CPU build used in the
//     cloud tests and on computers without Metal.
// So it keeps to what both accept: plain functions, B(i)/GID for the Metal attributes, the
// metal:: math names that <cmath> also has, and simd_* / atomic_* calls the shim maps to
// serial code. Every kernel has the same argument list (MF_ARGS) so one dispatcher serves all.
//
// Scheme (the same as core/builtin_lisflood.py, which runs it in numpy, float64):
//   q_face = (q - g h_f dt dS) / (1 + g dt n^2 |q| / h_f^(7/3)),  h_f = max(eta) - max(z)
//   no flow where h_f <= 1 mm; h_f capped at 10 m (LISFLOOD-FP's MaxHflow);
//   FREE edges: outward discharge from the edge depth and the slope to the inner cell;
//   donor-cell limiter: a cell never sends more water than it holds (depth >= 0, mass kept);
//   dt = min(initial_tstep, alpha dx / sqrt(g h_max)), computed on the GPU every step.
//
// Float32 care: z is stored relative to the lowest valid cell (engine.py), and the water-
// surface slope is (z_r - z_l) + (h_r - h_l), never eta_r - eta_l of two large numbers.

#ifndef MF_CPU
#include <metal_stdlib>
using namespace metal;
#define B(i) [[buffer(i)]]
#define GID [[thread_position_in_grid]]
#endif

#define MF_NODATA (-9999.0f)
#define MF_TEPS 1.0e-3f           // s: closer than this to the batch's end time = arrived

// edges in Params.free_mask
#define MF_N 1u
#define MF_S 2u
#define MF_E 4u
#define MF_W 8u

// words of the state buffer (uint; the float ones are read through a float pointer)
#define S_T 0          // float: time since the batch started (s)
#define S_DT 1         // float: this step's dt (0 = the batch already reached its end time)
#define S_HMAX 2       // uint (float bits): deepest water now, sets the next dt
#define S_HNEXT 3      // uint (float bits), atomic: deepest water after this step
#define S_VIN 4        // float: volume injected by the sources in this batch (m3)
#define S_VOUT 5       // float: volume out through the free edges in this batch (m3)
#define S_CLIP 6       // uint, atomic: volume the depth >= 0 clip added in this batch (MF_FIX m3)
#define S_STEPS 7      // uint: steps taken in this batch
#define S_MINDT 8      // float: shortest dt in this batch
#define S_RMIN 9       // uint, atomic: wet rows / columns seen in this batch
#define S_RMAX 10
#define S_CMIN 11
#define S_CMAX 12
#define S_QIN 13       // float: inflow of the sources this step (m3/s)
#define S_QOUT 14      // uint, atomic: outflow through the free edges this step (MF_FIX m3/s)
#define S_LASTDT 15    // float: dt of the last step taken
#define S_RAIN 16      // float: rainfall rate this step (m/s), added to every valid cell
#define S_RAIND 17     // float: rainfall depth added in this batch (m; x valid cells x dx^2 = m3)
#define S_TILES 18     // uint: 0 = every cell runs; 1 = the host turned the skip on (this batch's first redraw scans every cell); 2 = k_tgrow has written ton (a later redraw may leave out a tile that was off)
#define S_QBIN 19      // uint, atomic: inflow through the water-level edges this step (MF_FIX m3/s)
#define S_WORDS 32
// The two sums over many threads (edge outflow, clipped volume) are added as fixed-point uints:
// not every Apple GPU has float atomics (the CI runner's paravirtual GPU has none). Each SIMD
// group's sum is rounded to 1e-4 (m3/s, m3) before it is added: unbiased, and 4.3e5 at most.
#define MF_FIX 1.0e-4f

// Dry-tile skip (Runner 3.90.0, Boann 5.5.0), the GPU twin of the CPU build's dry-cell skip
// (cpu_kernels.cpp mf_rows). The window is cut into MF_TILE x MF_TILE cell tiles. Every few steps
// (the engine's SKIP_CHUNK, 8) k_tclear / k_tseed / k_tgrow mark the tiles holding a seed - a wet
// cell, a cell beside a face whose discharge or recorded velocity is not zero, or a source cell -
// and the 8 tiles around each. Water moves at most one cell per step, so a cell in an unmarked
// tile is more than MF_TILE > SKIP_CHUNK + 1 cells from every seed: it stays dry for the chunk,
// the faces beside it keep exactly 0, and its maxima do not move, which is what the full window
// computes there. The grid kernels skip those cells (k_limit and k_cont still take part in their
// SIMD-group reductions with the values a dry cell gives, so the groups and sums are unchanged).
// Same numbers bit for bit, as test_boann_gpu_tiles checks. Rain wets every cell: no skip.
// The host sets S_TILES to 1 once per batch, so the first redraw reads every cell (the window
// may have moved, and ton is not cleared between batches). k_tgrow then sets S_TILES to 2 after
// it writes ton, and a later redraw in the same batch does not re-read a cell whose tile was
// off. The window does not move inside a batch, and an off tile stays dry for the chunk, so a
// new seed can appear only in a tile that was on. The next batch starts at 1 again (full scan).
// Thread (0, 0) still marks every source. k_tclear still runs.
#define MF_TILE 16u

struct Params {
    uint nx, ny;          // grid columns, rows
    uint r0, c0;          // window origin (row, column)
    uint wr, wc;          // window rows, columns
    uint free_mask;       // MF_N | MF_S | MF_E | MF_W
    uint n_src;           // source cells
    uint n_series;        // inflow series
    uint fric2d;          // 1: friction from the 2-D discharge vector (LISFLOOD-FP 8 default)
    uint clip_end;        // 1: the last step is cut to land on t_end (the end of the run only;
                          // like LISFLOOD-FP, output times are passed, not landed on)
    uint inflow_lf_order; // 1 (default): a point source's water is withheld from the step's
                          // donor-cell limiter, so the limiter caps outflow at the water the cell
                          // held at step start (LISFLOOD-FP's DryCheck-then-source order) and the
                          // breach-inflow cell matches LISFLOOD-FP to the mm. 0: the source counts
                          // as available water the same step (mass-conserving, a lower, CFL-
                          // independent breach-cell depth) - see k_scale.
    float dx;             // cell size (m)
    float dt0;            // initial_tstep: the longest step (s)
    float alpha;          // CFL factor (0.7)
    float g;              // 9.80665
    float dry;            // 1e-3 m: no flow on shallower faces
    float maxhflow;       // 10 m
    float velmin;         // unused (kept for the layout): velocities follow LISFLOOD-FP
    float arr_depth;      // depth that counts as arrival (inittm_depth)
    float t0;             // model time at the batch start (s)
    float t_end;          // batch end, relative to t0 (s)
    float theta;          // q-centred weighting (de Almeida et al. 2012); 1 = Bates et al. 2010
    uint rain;            // 1: series n_series is a rainfall rate (m/s, LISFLOOD-FP's "rainfall"
                          // .rain file), added to every valid cell each step (Runner 3.60.0)
    uint n_wl;            // water-level (HFIX / HVAR) edge faces, s_cell / s_series [n_src ..)
                          // (Boann 6.8.0; 0 = none, and nothing below reads them)
    uint src_cfl;         // 1: inflow-aware time step ("sourcecfl" in the .par; Boann 6.13.0):
                          // see mf_src_dt. 0 (default): the step is LISFLOOD-FP 8.3's
    uint advect;          // 1: the advection (convective acceleration) term in the face update
                          // ("advection" in the .par; Boann 8.1.0): see mf_adv_x. 0 (default):
                          // LISFLOOD-FP 8.3's local-inertial update, which leaves it out
    uint adaptive;        // 1 = COS adaptive-θ (Sridharan et al. 2020); 0 = constant p.theta
};
inline uint mf_cells(constant Params& p) { return p.nx * p.ny; }

#define MF_ARGS \
    device const float* z B(0), \
    device const float* n2 B(1), \
    device float* h B(2), \
    device float* qx B(3), \
    device float* qy B(4), \
    device float* src B(5), \
    device float* scl B(6), \
    device float* hmax B(7), \
    device float* tmax B(8), \
    device float* arr B(9), \
    device float* vmax B(10), \
    device const uchar* ok B(11), \
    device const uint* s_cell B(12), \
    device const uint* s_series B(13), \
    device const uint* ser_off B(14), \
    device const float* ser_t B(15), \
    device const float* ser_q B(16), \
    device uint* cursor B(17), \
    device uint* st B(18), \
    device float* qxo B(19), \
    device float* qyo B(20), \
    device float* vxf B(21), \
    device float* vyf B(22), \
    device uint* tseed B(23), \
    device uint* ton B(24), \
    constant Params& p B(25), \
    uint2 gid GID

// -- water-level (stage) boundary, Boann 6.8.0 ----------------------------------------------
// A water-level face j (0 <= j < n_wl) is s_cell[n_src + j] = its edge position (W: row,
// E: ny + row, N: 2 ny + column, S: 2 ny + nx + column) and s_series[n_src + j] = its level
// series (relative to the bed reference). k_begin writes each face's level at the step start into
// src[cells + position]; a position that is not a water-level face holds MF_WL_NONE. A deck
// without water levels has n_wl = 0: src has no slots past the cells and none of this runs.
#define MF_WL_NONE (-1.0e30f)
#define MF_WL_CUT (-1.0e29f)        // a slot above this holds a level

// the edge cell of edge position pos
inline uint mf_wl_cell(uint pos, constant Params& p) {
    if (pos < p.ny) {
        return pos * p.nx;                                   // W
    }
    pos -= p.ny;
    if (pos < p.ny) {
        return pos * p.nx + p.nx - 1u;                       // E
    }
    pos -= p.ny;
    if (pos < p.nx) {
        return pos;                                          // N
    }
    return (p.ny - 1u) * p.nx + (pos - p.nx);                // S
}

// LISFLOOD-FP 8.3's acceleration HFIX / HVAR edge face (boundary.cpp BCs): the ghost surface
// stands at the level lev over the edge cell's bed zc; hflow = max(hc, lev - zc); no flow below
// the dry depth; the discharge from the surface step (lev - zc) - hc over dx, with the 1-D
// Manning term. sgn = +1 on the N / W edges (inflow is +), -1 on the E / S edges (inflow is -).
inline float mf_wl_q(float q0, float lev, float zc, float hc, float n2c, bool okc, float sgn,
                     float dt, constant Params& p) {
    float hflow = fmax(hc, lev - zc);
    if (!okc || !(hflow > p.dry)) {
        return 0.0f;
    }
    float dh = (lev - zc) - hc;
    return (q0 + sgn * p.g * dt * hflow * dh / p.dx)
        / (1.0f + p.g * dt * n2c * fabs(q0) / pow(hflow, 7.0f / 3.0f));
}

// -- helpers ------------------------------------------------------------------------------

// local-inertial update of one interior face between cells l and r (r is the + side), as
// LISFLOOD-FP 8.3's CalcFPQxAcc: q the face's last discharge (m2/s), qup / qdn the faces before
// and after it along the flow axis (q-centred scheme, used when theta < 1), qperp the mean of
// the four crossing faces around it (friction from the 2-D discharge vector when fric2d)
inline float mf_face(float q, float qup, float qdn, float qperp, float zl, float hl, float zr,
                     float hr, bool wet_ok, float n2f, float dt, float anum, float aden,
                     constant Params& p) {
    float hf = fmax(zl + hl, zr + hr) - fmax(zl, zr);
    if (!wet_ok || !(hf > p.dry)) {
        return 0.0f;
    }
    hf = fmin(hf, p.maxhflow);
    float ds = ((zr - zl) + (hr - hl)) / p.dx;
    float qv = p.fric2d != 0u ? sqrt(q * q + qperp * qperp) : fabs(q);
    float den = 1.0f + p.g * dt * n2f * qv / pow(hf, 7.0f / 3.0f);
    float push = p.g * hf * dt * ds;
    if (p.advect != 0u) {       // advection (mf_adv_x / mf_adv_y): upstream discharges in, own share
        push -= anum;           // implicit
        den += aden;
    }
    float theta = p.theta;
    if (p.adaptive != 0u) {
        // Sridharan-style adaptive θ (COS)
        float u = fabs(q) / fmax(hf, p.dry);
        float c = sqrt(p.g * hf);
        float cfl_local = fmin(u, c) * dt / p.dx;
        theta = fmax(0.0f, 1.0f - cfl_local);
    }
    if (theta < 1.0f) {
        float qc = (theta * q + 0.5f * (1.0f - theta) * (qup + qdn) - push) / den;
        // LISFLOOD-FP: where the centred value flows uphill, the semi-implicit one is used
        if (!(qc * ds > 0.0f)) {
            return qc;
        }
    }
    return (q - push) / den;
}

// the face velocity LISFLOOD-FP records for maxVc: the new discharge over the flow depth it was
// computed with (capped at maxhflow), before any limiting; 0 where there is no flow
inline float mf_vface(float q, float zl, float hl, float zr, float hr, constant Params& p) {
    if (q == 0.0f) {
        return 0.0f;
    }
    float hf = fmin(fmax(zl + hl, zr + hr) - fmax(zl, zr), p.maxhflow);
    return q / hf;
}

// LISFLOOD-FP's FREE edge with no slope given: magnitude of the outward discharge from the
// edge cell's depth hc and the water-surface slope to its inner neighbour
inline float mf_free(float q0, float hc, float etac, float etain, float n2c, bool okc,
                            float dt, constant Params& p) {
    if (!(okc && hc > p.dry)) {
        return 0.0f;
    }
    q0 = fabs(q0);
    float hs = fmin(hc, p.maxhflow);
    return (q0 + p.g * dt * hs * fabs(etac - etain) / p.dx)
        / (1.0f + p.g * dt * n2c * q0 / pow(hs, 7.0f / 3.0f));
}

// one inflow series at time tm, as LISFLOOD-FP's InterpolateTimeSeries: linear, the first value
// before the start and the last value after the end
inline float mf_series(uint k, float tm, device const uint* ser_off,
                              device const float* ser_t, device const float* ser_q,
                              device uint* cursor) {
    uint a = ser_off[k];
    uint b = ser_off[k + 1];
    if (b <= a) {
        return 0.0f;
    }
    if (tm >= ser_t[b - 1]) {
        return ser_q[b - 1];
    }
    if (tm <= ser_t[a]) {
        return ser_q[a];
    }
    uint j = cursor[k];
    if (j < a || j + 1 >= b || ser_t[j] > tm) {
        j = a;
    }
    while (j + 2 < b && ser_t[j + 1] < tm) {
        j += 1u;
    }
    cursor[k] = j;
    float span = ser_t[j + 1] - ser_t[j];
    float f = span > 0.0f ? (tm - ser_t[j]) / span : 1.0f;
    return ser_q[j] + f * (ser_q[j + 1] - ser_q[j]);
}

// whether the grid kernels' thread (gx, gy) of the window runs: always unless the host turned the
// dry-tile skip on for this batch; then only in a marked tile. A face thread goes with the cell
// east of its x-face / south of its y-face (the window's last cell for the closing faces).
inline bool mf_on(device const uint* st, device const uint* ton, uint gx, uint gy,
                  constant Params& p) {
    if (st[S_TILES] == 0u) {
        return true;
    }
    uint tx = (gx < p.wc ? gx : p.wc - 1u) / MF_TILE;
    uint ty = (gy < p.wr ? gy : p.wr - 1u) / MF_TILE;
    uint ntx = (p.wc + MF_TILE - 1u) / MF_TILE;
    return ton[ty * ntx + tx] != 0u;
}


// The inflow-aware time step ("sourcecfl" in the .par, Params.src_cfl; Boann 6.13.0). A point
// source of Q (m3/s) into a cell of width dx pushes water out of that cell at about q / h_s on top
// of the wave speed sqrt(g h_s), with q = Q / dx (m2/s) and h_s the cell's depth, taken at least
// at critical depth (q^2 / g)^(1/3) (an empty cell fills to it within a step or two). So the step
// is also held to cfl dx / (q / h_s + sqrt(g h_s)) at every source cell. The plain CFL, from the
// deepest water only, does not see this: on Lake Delhi at 10 m (9 breach cells, ~443 m3/s each at
// the peak) it let the breach cells overshoot and checkerboard 3.5 km of valley at CFL 0.7, while
// with this bound CFL 0.7 gives the CFL 0.35 flood to 1 mm in fewer steps than CFL 0.5. It binds
// while a source pours in faster than the deepest water's wave speed (a breach, a filling cell);
// it moves the source cell and its near field, and turns nothing on without "sourcecfl".
inline float mf_src_dt(float dt, float qs, float hs, float dx, float alpha, float g) {
    float q = fabs(qs) / dx;
    if (!(q > 0.0f)) {
        return dt;
    }
    float hc = pow(q * q / g, 1.0f / 3.0f);
    float h = fmax(hs, hc);
    return fmin(dt, alpha * dx / (q / h + sqrt(g * h)));
}


// -- advection (convective acceleration), opt-in: "advection" in the .par (Boann 8.1.0) ---------
// LISFLOOD-FP's local-inertial scheme drops the advection terms of the momentum equation (Bates
// et al. 2010). That is safe on a slow floodplain but not in a steep winding ravine: there the full
// shallow-water codes (FV1, DG2) carry momentum round each bend, bank water up on the outside and
// slow the flow, while ACC runs about twice as fast and holds ~25 % less water (Soukup, DWR-2653;
// synthetic bends-and-drops ravine, ACC 0.75 of FV1's peak ravine volume).
// With p.advect the face update carries last step's discharge with the flow, u dq/dx + v dq/dy
// (advective form), first-order upwind on the staggered grid, with the face's own share implicit:
//   q_new = (q + cx q_xup + cy q_yup - g h_f dt dS) / (1 + cx + cy + friction),
//   cx = |u| dt / dx, cy = |v| dt / dx,
// u = q / h_f, v the mean of the four crossing faces over h_f, q_xup the discharge on the next
// face upstream along the flow axis (by the sign of u) and q_yup on the next parallel face upstream
// across it (by the sign of v); likewise for a y face. Without the pressure push it is a weighted
// mean of q and the upstream discharges, so it cannot create momentum or run away at any step
// (an explicit conservative form spiked on the ravine floor: 15 m depths, 100+ m/s). Guards:
//   - each face carries a weight w in [0, 1], the product of two linear ramps: depth, 0 at
//     MF_ADV_H0 (0.5 cm) to 1 at MF_ADV_H1 (1.5 cm), and bed step |dz| / h_f, 1 at MF_ADV_S0
//     (0.25) to 0 at MF_ADV_S1 (0.75); an edge face, a face beside NoData and one off the grid
//     have w = 0. A term carries the weights of both its faces (cx -> w w_up cx), so no momentum
//     comes in from a wet / dry front, a wall, a drop or a point source. Ramps, not on / off
//     switches (8.1.0 as first reviewed): with a switch a face hovering at the threshold flipped
//     the whole term on float round-off, so a 1e-6 change of inflow (or another device) moved
//     single cells by ~3 cm; with the ramps that sensitivity is plain ACC's;
//   - the step stays LISFLOOD-FP's, cfl dx / sqrt(g h_max).
#define MF_ADV_H0 0.005f          // m: depth ramp, weight 0 at or below ...
#define MF_ADV_H1 0.015f          // ... 1 at or above
#define MF_ADV_S0 0.25f           // bed step / flow depth: weight 1 at or below ...
#define MF_ADV_S1 0.75f           // ... 0 at or above (at a drop the face's flow depth is the
                                  // depth over the lip, no
