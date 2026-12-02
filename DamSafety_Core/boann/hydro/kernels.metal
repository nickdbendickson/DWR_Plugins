// DamSafety flood engine kernels — adaptive-θ (COS), damped convective (COP), hybrid (COH).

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
    uint adaptive;        // 1 = COS adaptive-θ
    uint convective;      // 1 = COP damped convective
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

    // existing opt-in advection (Boann 8.1.0)
    if (p.advect != 0u) {
        push -= anum;
        den += aden;
    }

    // COP / COH: additional damped convective term (first-order upwind, depth/bed-step ramped)
    if (p.convective != 0u || p.hybrid != 0u) {
        float u = q / fmax(hf, p.dry);
        float cx = fabs(u) * dt / p.dx;
        // simple damping ramp: stronger near wet-dry and large bed steps (placeholder form)
        float damp = fmin(1.0f, hf / 0.05f);   // ramp up from 0 at dry to 1 at 5 cm
        push -= damp * cx * (q - qup);         // upwind contribution (simplified)
        den += damp * cx;
    }

    float theta = p.theta;
    if (p.adaptive != 0u || p.hybrid != 0u) {
        // Sridharan-style adaptive θ (COS / COH)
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

// Remaining kernels follow.
