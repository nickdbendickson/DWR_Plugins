// DamSafety flood engine kernels (part 1/3) — adaptive-θ flag added for COS.
// Full file continues in subsequent commits.

#ifndef MF_CPU
#include <metal_stdlib>
using namespace metal;
#define B(i) [[buffer(i)]]
#define GID [[thread_position_in_grid]]
#endif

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
    uint adaptive;        // 1 = COS adaptive-θ (Sridharan et al. 2020)
};

// mf_face will use p.adaptive in the next chunk
