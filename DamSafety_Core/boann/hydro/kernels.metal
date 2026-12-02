// DamSafety flood engine kernels — full restore in progress (part 2/4).
// Includes Params with adaptive/convective/hybrid and the updated mf_face.
// Remaining kernels follow in next chunks.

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
    uint adaptive;        // 1 = COA adaptive-θ (Sridharan)
    uint convective;      // 1 = COC damped convective
    uint hybrid;          // 1 = COH (adaptive + convective)
};
inline uint mf_cells(constant Params& p) { return p.nx * p.ny; }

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
    if (p.advect != 0u) {
        push -= anum;
        den += aden;
    }
    // COC / COH damped convective (simplified form)
    if (p.convective != 0u || p.hybrid != 0u) {
        float u = q / fmax(hf, p.dry);
        float cx = fabs(u) * dt / p.dx;
        float damp = fmin(1.0f, hf / 0.05f);
        push -= damp * cx * (q - qup);
        den += damp * cx;
    }
    float theta = p.theta;
    if (p.adaptive != 0u || p.hybrid != 0u) {
        float u = fabs(q) / fmax(hf, p.dry);
        float c = sqrt(p.g * hf);
        float cfl_local = fmin(u, c) * dt / p.dx;
        theta = fmax(0.0f, 1.0f - cfl_local);
    }
    if (theta < 1.0f) {
        float qc = (theta * q + 0.5f * (1.0f - theta) * (qup + qdn) - push) / den;
        if (!(qc * ds > 0.0f)) {
            return qc;
        }
    }
    return (q - push) / den;
}

// Remaining original kernels (tile skip, continuity, free edges, sources, etc.) follow.
// When adaptive=convective=hybrid=0 the path is identical to the original ACC face update.
