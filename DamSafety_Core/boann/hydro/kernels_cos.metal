// Boann COS kernels — Sridharan-style adaptive θ local-inertial face update.
//
// Based on Sridharan et al. (2020), Water Resources Research.
// θ is computed per face from the local Courant number so that more numerical
// diffusion is applied where |u| is large and less (approaching the pure
// local-inertial limit) where slopes are mild.
//
// θ = max(0, 1 - min(|u|, sqrt(g * h_f)) * dt / dx)
// clamped to [0, 1]. The rest of the scheme (friction, donor-cell limiter,
// free edges, dry-tile skip, time-step control) is identical to ACC.

#ifndef MF_CPU
#include <metal_stdlib>
using namespace metal;
#define B(i) [[buffer(i)]]
#define GID [[thread_position_in_grid]]
#endif

// Pull in the shared ACC definitions, helpers and most kernels.
// We only override the face update below.
#include "kernels.metal"

// -- COS adaptive-θ face update -------------------------------------------------
// Replaces the fixed-theta (or constant-theta) update used by ACC.
// Everything else (mf_vface, free edges, source terms, tile skip, etc.) is
// left untouched.

inline float mf_face_cos(float q, float qup, float qdn, float qperp,
                         float zl, float hl, float zr, float hr,
                         bool wet_ok, float n2f, float dt,
                         constant Params& p) {
    float hf = fmax(zl + hl, zr + hr) - fmax(zl, zr);
    if (!wet_ok || !(hf > p.dry)) {
        return 0.0f;
    }
    hf = fmin(hf, p.maxhflow);
    float ds = ((zr - zl) + (hr - hl)) / p.dx;

    // local velocity and wave speed for the adaptive weight
    float u = fabs(q) / fmax(hf, p.dry);
    float c = sqrt(p.g * hf);
    float cfl_local = fmin(u, c) * dt / p.dx;
    float theta = fmax(0.0f, 1.0f - cfl_local);   // Sridharan-style adaptive θ
    theta = fmin(theta, 1.0f);

    float qv = p.fric2d != 0u ? sqrt(q * q + qperp * qperp) : fabs(q);
    float den = 1.0f + p.g * dt * n2f * qv / pow(hf, 7.0f / 3.0f);
    float push = p.g * hf * dt * ds;

    // centred weighting with adaptive θ (falls back to pure local-inertial when θ == 1)
    if (theta < 1.0f) {
        float qc = (theta * q + 0.5f * (1.0f - theta) * (qup + qdn) - push) / den;
        // same uphill check as ACC / LISFLOOD-FP
        if (!(qc * ds > 0.0f)) {
            return qc;
        }
    }
    return (q - push) / den;
}

// Note: the actual kernel dispatch sites that call mf_face must be updated
// to call mf_face_cos when the COS solver is selected. For the first complete
// version the host still routes through the ACC engine; a follow-up will
// point the COS engine at a dedicated set of kernels that invoke mf_face_cos.
// This file establishes the numerical form.
