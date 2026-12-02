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
#define MF_FIX 1.0e-4f

#define MF_TILE 16u

struct Params {
    uint nx, ny;
    uint r0, c0;
    uint wr, wc;
    uint free_mask;
    uint n_src;
    uint n_series;
    uint fric2d;
    uint clip_end;
    uint inflow_lf_order;
    float dx;
    float dt0;
    float alpha;
    float g;
    float dry;
    float maxhflow;
    float velmin;
    float arr_depth;
    float t0;
    float t_end;
    float theta;
    uint rain;
    uint n_wl;
    uint src_cfl;
    uint advect;
    uint adaptive;        // 1 = COA adaptive-θ
    uint convective;      // 1 = COC damped convective
    uint hybrid;          // 1 = COH (adaptive + convective)
};
inline uint mf_cells(constant Params& p) { return p.nx * p.ny; }

// (continuation in next chunk)
