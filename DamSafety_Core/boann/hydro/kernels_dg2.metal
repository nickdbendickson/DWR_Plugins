// DamSafety shock-capturing flood kernels, DG2: a well-balanced, positivity-preserving second-order
// Runge-Kutta discontinuous Galerkin (RKDG2) solver for the 2-D shallow-water equations, one GPU
// thread per cell or face. It is the discontinuous-Galerkin companion of kernels_fv2.metal (the
// 2nd-order MUSCL finite-volume scheme): same HLLC flux, same Audusse well-balancing, same
// buffers-as-numpy design, same SSP-RK2 time stepping and CPU build path. The difference is the
// 2nd-order representation: DG2 carries, per cell and per conserved variable, a local planar
// expansion (an element-average coefficient and an x- and a y-slope coefficient) that is EVOLVED as
// its own unknown through the Galerkin weak form, rather than reconstructed from the neighbours each
// step (MUSCL). This is the "slope-decoupled" DG2 of Kesserwani et al. (2018) and Shaw et al.
// (2021): the x-slope evolves from the x-direction fluxes, the y-slope from the y-direction
// fluxes, so it maps onto the raster the same way the finite-volume schemes do.
//
// Numerics:
//   - per cell and per variable w in {h, hu, hv}: three modal coefficients (w0, w1x, w1y) in the
//     orthonormal Legendre basis {1, sqrt(3) xi, sqrt(3) eta}, xi,eta in [-1,1] over the cell. The
//     value at the +x cell edge is w0 + sqrt(3) w1x, at -x it is w0 - sqrt(3) w1x; the two internal
//     x-Gauss points (xi = +/- 1/sqrt(3)) carry w0 +/- w1x. Likewise in y. The modal coefficients
//     are stored packed, three per cell: Uh[3 i + 0] = h0, Uh[3 i + 1] = h1x, Uh[3 i + 2] = h1y;
//   - the bed z is piecewise constant per cell (its cell average, relative to the lowest cell), as
//     in kernels_fv2.metal: the sub-cell free-surface variation lives in the h slopes, and a lake at
//     rest has eta = z + h flat so every h slope is zero and DG2 reduces exactly to FV1 there;
//   - MUSCL is replaced by the DG weak form. At each interface the + and - edge states are the two
//     cells' modal edge values; Audusse et al. (2004) hydrostatic reconstruction (face bed
//     z_face = max(z_L, z_R), h* = max(0, eta_edge - z_face)) then an HLLC flux (identical mf_hllc as
//     the FV kernels). The element-average coefficient is updated from the interface fluxes exactly
//     as FV2 (with the Audusse bed source per face); each slope coefficient is updated from the
//     interface fluxes weighted by the edge basis value sqrt(3) MINUS the physical flux at the two
//     internal Gauss points, which is the DG2 volume term. The "combined" face momentum
//     (HLLC flux + Audusse source) is used for both the average and the slope, which makes the slope
//     equation well balanced: at rest every face and internal flux is 0.5 g (eta - z_cell)^2 and the
//     weighted combination cancels, so the slopes stay zero;
//   - Boann 8.12.0: between two valid cells the face depths and bed terms are the surface
//     reconstruction method's (Xia, Liang, Ming & Hou 2017, as kernels_fv.metal mf_srm) on the
//     modal edge depths, with each cell's minmod bed slope along the face normal. With the
//     piecewise-constant bed, Audusse turned every face of a slope into a step: a thin sheet sat
//     45 % too shallow on a 2 % plane and 2-3x too deep on 30 %. A lake at rest and a pond below a
//     wet crest keep the Audusse form (deta = 0, dzs = 0), as in FV1;
//   - positivity / wetting-drying: a cell at or below the dry depth is treated as first order (its
//     slopes are read as zero), and every reconstructed edge/Gauss depth is clamped to >= 0;
//   - edge / Gauss VELOCITIES are reconstructed as primitives (Runner 3.67.0): u at a reconstruction
//     point is u0 + fac (w1_hu - u0 w1_h) / h0 (fac = +/-sqrt(3) at an edge, +/-1 at an internal Gauss
//     point), with the cell-mean depth h0 as the denominator (mf_pvel). Before, the point velocity was
//     the reconstructed point discharge divided by the reconstructed point depth eta_point - z, which
//     on a steep bank collapses to a few mm under a full cell's discharge: the velocity (and so the
//     result) swung with the last bit of float32 rounding, which is why DG2 on the Metal GPU differed
//     from the CPU build by ~1 cm. This is the FV2 fix of Runner 3.66.0, carried to DG2;
//   - an optional local slope limiter (Params.limiter != 0, deck keyword "limitslopes"):
//     a minmod limiter of the modal slopes against the neighbour element-average jumps, limiting the
//     free surface eta for mass (so it stays well balanced) and the discharge slopes directly. Off
//     by default in the plain scheme, which Kesserwani et al. (2018) report is
//     better for typical flood flows; on, it is applied only where it actually clips a slope;
//   - SSP-RK2 (Heun) in time, exactly as kernels_fv2.metal: U* = F(U^n + dt L(U^n));
//     U^{n+1} = 1/2 U^n + 1/2 F(U* + dt L(U*)), F the implicit friction inside each stage
//     (Boann 8.12.0); dt set once from U^n;
//   - dt = min(initial_tstep, cfl dx / max_cell(|u|+c, |v|+c)), cfl capped at MF_DG2_CFL = 1/3 (the
//     RKDG2 linear-stability limit, below the finite-volume 0.45), computed on the GPU every step;
//   - domain edges use first-order ghost cells (Boann 9 spec, "FV1, FV2 and DG2 edge rules"; see
//     mf_edge_face): closed = reflective wall; FREE = transmissive for OUTFLOW only (an inward
//     velocity is cut to 0); HFIX / HVAR = a water-level ghost from the outgoing Riemann
//     invariant [Toro 2001];
//
// Compiled two ways, exactly like kernels_fv2.metal: by Metal at run time on a Mac, and as C++ with
// mf_shim.h (cpu_kernels_dg2.cpp) everywhere else. Every kernel shares one argument list
// (MF_ARGS_DG2, 30 buffers 0..29 + Params at 30, Metal's 31-slot cap) so one dispatcher
// serves all.

#ifndef MF_CPU
#include <metal_stdlib>
using namespace metal;
#define B(i) [[buffer(i)]]
#define GID [[thread_position_in_grid]]
#endif

#define MF_NODATA (-9999.0f)
#define MF_TEPS 1.0e-3f
#define MF_DG2_CFL 0.3333333f    // RKDG2 linear-stability ceiling (1/3), below the FV 0.45
#define MF_HVEL 1.0e-6f          // depth below which a cell carries no velocity (desingularisation)
#define MF_SLOPE_EPS 1.0e-6f     // FREE-edge normal-depth floor deadband: a surface flat to
//                                 within this slope has no drainage drive (sqrt(slope) ill-
//                                 conditioned as slope -> 0); below it the transmissive flux stands.
#define MF_SQ3 1.7320508075688772f   // sqrt(3): edge value = w0 +/- sqrt(3) w1
#define MF_DRYSLOPE 1.0e-3f      // at/below this cell-average depth a cell is first order (slopes 0)

// edges in Params.free_mask (shared with kernels.metal)
#define MF_N 1u
#define MF_S 2u
#define MF_E 4u
#define MF_W 8u

// words of the state buffer (shared with kernels_fv2.metal)
#define S_T 0
#define S_DT 1
#define S_WMAX 2
#define S_WNEXT 3
#define S_VIN 4
#define S_VOUT 5
#define S_CLIP 6
#define S_STEPS 7
#define S_MINDT 8
#define S_RMIN 9
#define S_RMAX 10
#define S_CMIN 11
#define S_CMAX 12
#define S_QIN 13
#define S_QOUT 14
#define S_LASTDT 15
#define S_STAGE 16     // uint: current RK2 stage (0 = predictor, 1 = corrector)
#define S_TILES 18     // uint: 0 = every cell runs; 1 = the host turned the skip on (this batch's first redraw scans every cell); 2 = k_tgrow_dg2 has written ton
#define S_WORDS 32
#define MF_FIX 1.0e-4f

// Dry-tile skip. Same tiles as FV1 (MF_TILE 16, state word 18). Exact when all three hold
// (tests/test_boann_fv_tiles.py, bit for bit):
// 1. A dry element (average depth 0) stays dry. mf_sx / mf_sy return 0 at or below MF_DRYSLOPE
//    and mf_pvel returns 0 at or below MF_HVEL, so the edge state is zero depth and zero velocity
//    even if a slope coefficient were nonzero. k_limit_dg2, when it runs, writes a dry cell's six
//    slope coefficients to 0. A cell with any of the nine coefficients nonzero is a seed, so a
//    cell the skip leaves out already holds nine zeros. The positivity clip stores +0 for all
//    nine when the average is not positive. A face between two dry cells therefore has a zero
//    flux, and the volume integral of a zero state is zero (the two Gauss mass fluxes sum to
//    twice the mean discharge).
// 2. Two stages a step, each one faces-and-cont sweep: R = 2. The limiter reads one neighbour,
//    and only while the cell is above MF_DRYSLOPE, so that read does not write the neighbour.
//    Chunk 4 and a 1-tile ring cover 4 * 2 + 2 = 10 cells; an off cell is at least 17 away.
// 3. Uh0, Uhu0, Uhv0 are written by k_save_dg2 at stage 0, and the face fluxes by k_faces_dg2,
//    before k_cont_dg2 reads them. A face runs when either cell beside it is on.
// Reductions still include every lane with a dry cell's values. S_TILES is 1 for the batch's
// first redraw and 2 after k_tgrow_dg2.
#define MF_TILE 16u
#define MF_TILE_RING 1u

struct Params {
    uint nx, ny;
    uint r0, c0;
    uint wr, wc;
    uint free_mask;
    uint n_src;
    uint n_series;
    uint limiter;         // DG2: 0 = no slope limiter (default), 1 = local minmod ("limitslopes")
    uint clip_end;
    uint pad2;
    float dx;
    float dt0;
    float alpha;          // CFL factor from the deck (capped at MF_DG2_CFL internally)
    float g;
    float dry;            // 1e-3 m: below this a cell carries no momentum
    float maxhflow;       // unused by the DG scheme (kept for the layout)
    float velmin;         // unused
    float arr_depth;      // depth that counts as arrival (inittm_depth)
    float t0;
    float t_end;
    float theta;          // unused
    float pad4;
    uint n_wl;            // water-level (HFIX / HVAR) edge faces, s_cell / s_series [n_src ..)
    uint src_cfl;         // unused (the ACC engine's inflow-aware step; keeps the layout)
    uint advect;          // unused (the ACC engine's advection term, Boann 8.1.0; keeps the layout)
};

// Buffer layout for the DG2 scheme (its own order, 0..29; Params at 30). The three conserved
// variables and their previous-step copy are stored packed (three modal coefficients per cell):
// Uh/Uhu/Uhv and Uh0/Uhu0/Uhv0 each hold 3*cells floats. The bed z is one float per cell (piecewise
// constant). The interface fluxes fxh..fyhv are as in the FV kernels. tseed and ton are the
// dry-tile skip (one uint per tile). fs (Boann 8.12.0) is each face's normal momentum flux plus
// bed term as its + side sees it (x faces, then y faces). 30 buffers plus Params = Metal's 31 slots.
inline uint mf_cells(constant Params& p) { return p.nx * p.ny; }

#define MF_ARGS_DG2 \
    device const float* z B(0), \
    device const float* n2 B(1), \
    device float* Uh B(2), \
    device float* Uhu B(3), \
    device float* Uhv B(4), \
    device float* src B(5), \
    device float* hmax B(6), \
    device float* tmax B(7), \
    device float* arr B(8), \
    device float* vmax B(9), \
    device const uchar* ok B(10), \
    device const uint* s_cell B(11), \
    device const uint* s_series B(12), \
    device const uint* ser_off B(13), \
    device const float* ser_t B(14), \
    device const float* ser_q B(15), \
    device uint* cursor B(16), \
    device uint* st B(17), \
    device float* fxh B(18), \
    device float* fxhu B(19), \
    device float* fxhv B(20), \
    device float* fyh B(21), \
    device float* fyhu B(22), \
    device float* fyhv B(23), \
    device float* Uh0 B(24), \
    device float* Uhu0 B(25), \
    device float* Uhv0 B(26), \
    device float* fs B(27), \
    device uint* tseed B(28), \
    device uint* ton B(29), \
    constant Params& p B(30), \
    uint2 gid GID

struct F3 { float h, mn, mt; };   // flux: mass, normal momentum, tangential momentum

// -- helpers ------------------------------------------------------------------------------

inline float mf_vel(float hq, float hh) {
    return (hh > MF_HVEL) ? hq / hh : 0.0f;
}

inline float mf_minmod(float a, float b) {
    if (a > 0.0f && b > 0.0f) { return fmin(a, b); }
    if (a < 0.0f && b < 0.0f) { return fmax(a, b); }
    return 0.0f;
}

inline float mf_minmod3(float a, float b, float c) {
    return mf_minmod(a, mf_minmod(b, c));
}

// one implicit Manning retardation of the discharge q (tangential discharge qt) at depth h over dt
// (Boann 8.9.0): q / cf, cf = (1 + sqrt(1 + 4a)) / 2, a = g n^2 dt |u| / h^(4/3), the exact solve of
// q = q* - dt g n^2 |q| q / h^(7/3) (was 1 + a, which over-damps thin films); 0 velocity at or
// below MF_HVEL (the FV form, so a uniform cell gives exactly what the element average gets).
// gauss = true at a Gauss point: a point whose clamped depth is at or below MF_HVEL carries no
// discharge (as the depth clip), so a thin front edge keeps no unretarded discharge slope.
inline float mf_fric_q(float q, float qt, float h, float n2, float dt, float g, bool gauss) {
    if (h <= MF_HVEL) { return gauss ? 0.0f : q; }
    float spd = sqrt(q * q + qt * qt) / h;
    float a = g * n2 * dt * spd / pow(h, 4.0f / 3.0f);
    return q / (1.0f + 2.0f * a / (1.0f + sqrt(1.0f + 4.0f * a)));   // cf = (1 + sqrt(1 + 4a)) / 2, no cancellation near 1
}

inline float mf_mm(float a, float b) {          // minmod
    return (a * b <= 0.0f) ? 0.0f : ((fabs(a) < fabs(b)) ? a : b);
}

// Face depths and bed terms of the surface reconstruction method (Boann 8.9.0; Xia, Liang, Ming
// & Hou 2017, Water Resources Research 53:3730, as coded in their HiPIMS / SynxFlow GPU kernel).
// Plain Audusse (2004) cuts the face depth to the water above max(zL, zR). Where a thin film runs
// down a slope whose bed step per cell is taller than the film, that makes every face a small
// dam break onto a dry bed and drops the slope force: sheet flow then sits at a depth set by the
// depth alone (27 % too shallow on a 2 % plane, 70-80 % too deep at 30 %), and deep flow down a
// slope runs ~2.5 % deep. SRM splits the bed step into the part a smooth slope explains (from each
// cell's minmod bed slope, mL / mR = dx * slope along the face normal) and the unresolved
// discontinuity (clip). Only the smooth part may raise a face depth (deta), and only toward the
// lower surface, so a pond below a wet crest or a sharp embankment step still sees Audusse's wall:
// no water climbs a step. A lake at rest has deta = 0 and dz* = 0 and takes the Audusse form
// bit for bit. sL / sR are the face depths for the Riemann solver; bL / bR the bed terms added to
// the - side (bL) and + side (bR) normal momentum flux.
// The larger Froude number of a face's two sides (0 for a side at or below MF_HVEL): mf_srm
// keeps the surface reconstruction in moving water and fades it in still deep water.
inline float mf_froude(float uL, float vL, float hL, float uR, float vR, float hR, float g) {
    float fL = hL > MF_HVEL ? sqrt((uL * uL + vL * vL) / (g * hL)) : 0.0f;
    float fR = hR > MF_HVEL ? sqrt((uR * uR + vR * vR) / (g * hR)) : 0.0f;
    return fmax(fL, fR);
}

struct SRM { float sL, sR, bL, bR; };
inline SRM mf_srm(float zL, float hL, float zR, float hR, float mL, float mR, float fr, float g) {
    SRM o;
    float etaL = zL + hL, etaR = zR + hR;
    float zf = fmax(zL, zR);
    float clip = (zR - 0.5f * mR) - (zL + 0.5f * mL);    // unresolved step (- side's view)
    float dz = 0.5f * (mL + mR);                          // resolved part, = zR - zL - clip
    // Still deep water fades to Audusse (Boann 8.10.0). The raise below takes the surface to follow
    // the bed, as in sheet flow; it also lets still water hold a surface step up to dz between two
    // cells with no restoring force, so float32 noise random-walked the surface at bed pits under
    // a still pond (I-94 fill deck, 1.5 m over 4-9 cm pits: 1.1 cm after 3 h, 3 mm/s; Audusse
    // 1e-6 m). The raise stays in full where the shallower side is no deeper than 3 face steps
    // |zR - zL| (every thin-film plane case: h / step <= 2.5) or the faster side's Froude number
    // fr is 0.1 or more (sheet flow, a chute: deep supercritical flow on a 2 % plane went unsteady
    // under Audusse, +34 %), and goes at 6 steps and Fr 0.05; a flat face (step 0) is Audusse.
    float stepf = fabs(zR - zL);
    float fdeep = (stepf > 0.0f)
        ? fmin(1.0f, fmax(0.0f, (6.0f * stepf - fmin(hL, hR)) / (3.0f * stepf)))
        : 0.0f;
    float fmove = fmin(1.0f, fmax(0.0f, (fr - 0.05f) / 0.05f));
    float fade = (stepf > 0.0f) ? fmax(fdeep, fmove) : 0.0f;
    float detaL = fade * fmax(0.0f, fmin(dz, etaR - etaL));
    float detaR = fade * fmax(0.0f, fmin(-dz, etaL - etaR));
    o.sL = fmax(0.0f, etaL + detaL - zf);
    o.sR = fmax(0.0f, etaR + detaR - zf);
    // dzs: the part of the face bed above this side's water that exerts no pressure on it. Next to
    // a dry neighbour it is all of it (Audusse's wall); next to wet water only the unresolved jump.
    // SynxFlow switches at a neighbour depth of 1e-10 m, which leaves a lake whose beach carries
    // any film (rain, a receding flood) with a permanent false shoreline current (0.13-0.2 m/s in
    // a 1-D check, Audusse 1e-5). Blending by the depth ratio w = min(1, h_neighbour / h) keeps
    // sheet flow (similar depths, w ~ 1) exact and gives a deep lake against a thin beach film
    // (w ~ 0) the dry form; the residual then decays with the draining film like Audusse's.
    float wL = (hR < 1.0e-10f) ? 0.0f : ((hL > 0.0f) ? fmin(1.0f, hR / hL) : 1.0f);
    float wR = (hL < 1.0e-10f) ? 0.0f : ((hR > 0.0f) ? fmin(1.0f, hL / hR) : 1.0f);
    float dryL = fmax(0.0f, zf - etaL), dryR = fmax(0.0f, zf - etaR);
    float dzsL = wL * fmax(0.0f, fmin(clip, zf - etaL)) + (1.0f - wL) * dryL;
    float dzsR = wR * fmax(0.0f, fmin(-clip, zf - etaR)) + (1.0f - wR) * dryR;
    float hg = 0.5f * g;
    // Audusse's float form wherever the SRM term equals it: nothing raised and the face all above
    // this side's water (dzs = 0), or a plain wall (s = 0 beside a dry neighbour, w = 0: then
    // dzs = zf - eta and (s + h)(zf - dzs - z) = h^2 exactly, but not in float32 at a high bed,
    // where the rounding drove a still puddle in a hollow on a hillside at ~1e-5 m/s^2). A lake at
    // rest and every such face stay bit for bit as before. A film at or below MF_HVEL also keeps
    // Audusse's (~0) term: it carries no velocity, so friction never acts on it, and the SRM slope
    // force would pile up momentum there step after step and release it as a speed spike when the
    // cell rewets (1-D film of 5e-7 m on a 10 % slope: hu/h ~1600 m/s after 1000 s).
    bool audL = hL <= MF_HVEL || (detaL == 0.0f && dzsL == 0.0f) || (o.sL == 0.0f && wL == 0.0f);
    bool audR = hR <= MF_HVEL || (detaR == 0.0f && dzsR == 0.0f) || (o.sR == 0.0f && wR == 0.0f);
    o.bL = audL ? hg * (hL * hL - o.sL * o.sL) : hg * (o.sL + hL) * (zf - dzsL - zL);
    o.bR = audR ? hg * (hR * hR - o.sR * o.sR) : hg * (o.sR + hR) * (zf - dzsR - zR);
    return o;
}

// HLLC flux across a face, in the face-normal frame (identical to kernels_fv2.metal / kernels_fv.metal).
inline F3 mf_hllc(float hL, float hnL, float htL, float hR, float hnR, float htR, float g) {
    F3 f;
    bool dryL = hL <= 0.0f;
    bool dryR = hR <= 0.0f;
    if (dryL && dryR) {
        f.h = 0.0f; f.mn = 0.0f; f.mt = 0.0f;
        return f;
    }
    float cL = sqrt(g * fmax(hL, 0.0f));
    float cR = sqrt(g * fmax(hR, 0.0f));
    float SL, SR;
    if (dryL) {
        SL = hnR - 2.0f * cR;
        SR = hnR + cR;
    } else if (dryR) {
        SL = hnL - cL;
        SR = hnL + 2.0f * cL;
    } else {
        float ustar = 0.5f * (hnL + hnR) + cL - cR;
        float cstar = 0.5f * (cL + cR) + 0.25f * (hnL - hnR);
        SL = fmin(hnL - cL, ustar - cstar);
        SR = fmax(hnR + cR, ustar + cstar);
    }
    float FhL = hL * hnL;
    float FmL = hL * hnL * hnL + 0.5f * g * hL * hL;
    float FhR = hR * hnR;
    float FmR = hR * hnR * hnR + 0.5f * g * hR * hR;
    if (SL >= 0.0f) {
        f.h = FhL; f.mn = FmL; f.mt = FhL * htL;
        return f;
    }
    if (SR <= 0.0f) {
        f.h = FhR; f.mn = FmR; f.mt = FhR * htR;
        return f;
    }
    float inv = 1.0f / (SR - SL);
    float Fh = (SR * FhL - SL * FhR + SL * SR * (hR - hL)) * inv;
    float Fm = (SR * FmL - SL * FmR + SL * SR * (hR * hnR - hL * hnL)) * inv;
    float num = SL * hR * (hnR - SR) - SR * hL * (hnL - SL);
    float den = hR * (hnR - SR) - hL * (hnL - SL);
    float Sstar = (fabs(den) > 1.0e-12f) ? num / den : 0.5f * (SL + SR);
    f.h = Fh;
    f.mn = Fm;
    f.mt = Fh * (Sstar >= 0.0f ? htL : htR);
    return f;
}

// -- water-level (stage) boundary --------------------------------------------------------
// As kernels.metal: water-level face j (0 <= j < n_wl) is s_cell[n_src + j] = its edge position
// (W: row, E: ny + row, N: 2 ny + column, S: 2 ny + nx + column) and s_series[n_src + j] = its
// level series (relative to the bed reference). k_begin writes each face's level into
// src[cells + position] at the step start; a position that is not a water-level face holds
// MF_WL_NONE. A deck without water levels has n_wl = 0, src has no slots past the cells, and none
// of this runs.
#define MF_WL_NONE (-1.0e30f)
#define MF_WL_CUT (-1.0e29f)        // a slot above this holds a level
#define S_QBIN 19      // uint, atomic: inflow through the water-level edges this step (MF_FIX m3/s)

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

// -- domain-edge ghost cells (Boann 9 spec, "FV1, FV2 and DG2 edge rules") ------------------
// An edge face is solved exactly like an interior face: a ghost state is built outside the grid
// from the edge cell's own state, and the face takes the same HLLC flux [Toro 2001] between the
// two. The ghost bed is the edge cell's bed, so the Audusse reconstruction [Audusse et al. 2004]
// leaves both depths as they are. The ghost is piecewise constant, so an FV2 / DG2 edge face is
// first order. Velocities are in grid axes; sgn is +1 when the outward normal points along the
// + axis (E and S edges) and -1 when it points along the - axis (W and N edges).
struct Gh { float h, un, ut; };   // ghost depth, normal velocity, tangential velocity

// closed edge: the mirror image of the edge cell (reflection: normal velocity reversed)
inline Gh mf_ghost_wall(float hi, float un, float ut) {
    Gh q;
    q.h = hi;
    q.un = -un;
    q.ut = ut;
    return q;
}

// FREE edge, outflow only: the normal velocity both sides of the face carry. The outward part is
// kept, raised to the normal-depth floor und >= 0 (mf_free_und) and an inward part is cut to 0,
// so the face passes the physical flux of the edge cell's state and never draws water in.
inline float mf_free_un(float un, float und, float sgn) {
    float uo = un;
    if (und > 0.0f) {
        uo = sgn > 0.0f ? fmax(un, und) : fmin(un, -und);
    }
    return sgn > 0.0f ? fmax(uo, 0.0f) : fmin(uo, 0.0f);
}

// HFIX / HVAR edge: water level lev over the edge cell's bed zi. Ghost depth max(lev - zi, 0).
// Subcritical flow: the characteristic leaving the domain carries the Riemann invariant
// u_out + 2 sqrt(g h) to the boundary, so the ghost's outward velocity is
// u_out + 2 (sqrt(g hi) - sqrt(g hg)) [Toro 2001, boundary conditions]. Supercritical outflow
// (u_out >= sqrt(g hi)) takes no condition from outside: the ghost copies the cell. A dry ghost,
// or a ghost next to a dry cell, is at rest (the HLLC dry-bed solution then fills the cell).
// At rest with the level equal to the surface the ghost equals the cell: a lake stays at rest.
inline Gh mf_ghost_level(float lev, float zi, float hi, float un, float ut, float sgn, float g) {
    Gh q;
    q.ut = ut;
    float uo = sgn * un;                      // the cell's normal velocity, + out of the domain
    float ci = sqrt(g * hi);
    if (hi > MF_HVEL && uo >= ci) {
        q.h = hi;
        q.un = un;
        return q;
    }
    q.h = fmax(lev - zi, 0.0f);
    if (q.h <= 0.0f || hi <= MF_HVEL) {
        q.un = 0.0f;
        return q;
    }
    q.un = sgn * (uo + 2.0f * (ci - sqrt(g * q.h)));
    return q;
}

// a water-level face's outward sign (edge position: W rows, then E rows, then N, then S columns)
inline float mf_wl_sgn(uint pos, constant Params& p) {
    return (pos < p.ny || (pos >= 2u * p.ny && pos < 2u * p.ny + p.nx)) ? -1.0f : 1.0f;
}

// whether a water-level face's normal is the x axis (W / E) rather than y (N / S)
inline bool mf_wl_xnormal(uint pos, constant Params& p) {
    return pos < 2u * p.ny;
}

// time series k at time tm (s): linear between the two knots that bracket tm, held at the first
// and last values outside the series, 0 for an empty series. cursor[k] remembers the bracket of
// the previous call (time only moves forward), so a long series is not searched from the start.
inline float mf_series(uint k, float tm, device const uint* ser_off,
                       device const float* ser_t, device const float* ser_q,
                       device uint* cursor) {
    uint first = ser_off[k];
    uint end = ser_off[k + 1];
    if (end <= first) {
        return 0.0f;
    }
    uint last = end - 1u;
    if (tm <= ser_t[first]) {
        return ser_q[first];
    }
    if (tm >= ser_t[last]) {
        return ser_q[last];
    }
    // bracket [a, a + 1] with ser_t[a] < tm <= ser_t[a + 1]; restart if the remembered one is past tm
    uint a = cursor[k];
    if (a < first || a >= last || ser_t[a] > tm) {
        a = first;
    }
    while (a + 1u < last && ser_t[a + 1u] < tm) {
        a += 1u;
    }
    cursor[k] = a;
    float t0 = ser_t[a];
    float span = ser_t[a + 1u] - t0;
    float w = span > 0.0f ? (tm - t0) / span : 1.0f;
    return ser_q[a] + w * (ser_q[a + 1u] - ser_q[a]);
}

// the modal slope of a cell's variable, read as 0 when the cell is at or below the dry depth (a
// dry / near-dry cell is first order: positivity-preserving at a wet/dry front). `comp` is 1 for the
// x-slope, 2 for the y-slope within the packed triplet.
inline float mf_sx(device const float* U, uint i, float h0c) {
    return (h0c > MF_DRYSLOPE) ? U[3u * i + 1u] : 0.0f;
}
inline float mf_sy(device const float* U, uint i, float h0c) {
    return (h0c > MF_DRYSLOPE) ? U[3u * i + 2u] : 0.0f;
}

// velocity at a reconstruction point, as a PRIMITIVE (quotient rule): u = q0/h0 + fac*(sq - u0*sh)/h0,
// where sq, sh are the cell's modal discharge and depth slopes and fac is the basis value at the point
// (+/-sqrt(3) at an edge, +/-1 at an internal Gauss point). This never divides a reconstructed point
// discharge by a reconstructed point depth, which on a steep bank collapses to a few mm and makes the
// velocity (and so the result) swing with the last bit of float32 rounding - the GPU-vs-CPU gap PierreD
// saw on DG2 (1 cm), the same cause as the FV2 fix in Runner 3.66.0. The cell-mean depth h0c is the
// denominator, so the edge/Gauss velocity stays bounded by the cell's.
inline float mf_pvel(float q0, float h0c, float sq, float sh, float fac) {
    if (h0c <= MF_HVEL) { return 0.0f; }
    float u0 = q0 / h0c;
    return u0 + fac * (sq - u0 * sh) / h0c;
}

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

inline bool mf_face_x(device const uint* st, device const uint* ton, uint gx, uint gy,
                      constant Params& p) {
    if (gy >= p.wr) {
        return false;
    }
    bool right = mf_on(st, ton, gx, gy, p);
    bool left = gx > 0u && mf_on(st, ton, gx - 1u, gy, p);
    return left || right;
}

inline bool mf_face_y(device const uint* st, device const uint* ton, uint gx, uint gy,
                      constant Params& p) {
    if (gx >= p.wc) {
        return false;
    }
    bool south = mf_on(st, ton, gx, gy, p);
    bool north = gy > 0u && mf_on(st, ton, gx, gy - 1u, p);
    return north || south;
}

// -- kernels --------------------------------------------------------------------------------

// one thread each: set the RK2 stage for the dispatches that follow in the plan.
kernel void k_stage_p_dg2(MF_ARGS_DG2) { st[S_STAGE] = 0u; }
kernel void k_stage_c_dg2(MF_ARGS_DG2) { st[S_STAGE] = 1u; }

// one thread: at stage 0, the step's dt from the CFL condition (max wave speed of U^n over the
// window, DG2's CFL = 1/3) and the source rates at the start of the step. At stage 1 dt is reused.
kernel void k_begin_dg2(MF_ARGS_DG2) {
    device float* sf = (device float*)st;
    uint stage = st[S_STAGE];
    if (stage == 0u) {
        float t = sf[S_T];
        float rem = p.t_end - t;
        if (!(rem > MF_TEPS)) {
            sf[S_DT] = 0.0f;
            return;
        }
        float wm = as_type<float>(st[S_WMAX]);
        // water levels at the step start, written where k_faces reads them
        for (uint j = 0; j < p.n_wl; ++j) {
            uint k = p.n_src + j;
            float lev = mf_series(s_series[k], p.t0 + t, ser_off, ser_t, ser_q, cursor);
            src[mf_cells(p) + s_cell[k]] = lev;
            uint e = mf_wl_cell(s_cell[k], p);
            // the ghost's own wave speed counts in the CFL (spec ghost, see mf_ghost_level)
            float he = Uh[3u * e];
            bool xn = mf_wl_xnormal(s_cell[k], p);
            float ue = mf_vel(Uhu[3u * e], he);
            float ve = mf_vel(Uhv[3u * e], he);
            Gh gq = mf_ghost_level(lev, z[e], he, xn ? ue : ve, xn ? ve : ue,
                                   mf_wl_sgn(s_cell[k], p), p.g);
            wm = fmax(wm, sqrt(gq.un * gq.un + gq.ut * gq.ut) + sqrt(p.g * gq.h));
        }
        float cfl = fmin(p.alpha, MF_DG2_CFL);
        float dt = p.dt0;
        if (wm > 1.0e-6f) {
            dt = fmin(dt, cfl * p.dx / wm);
        }
        if (p.clip_end != 0u && dt >= rem) {
            dt = rem;
        }
        sf[S_DT] = dt;
        float tm = p.t0 + t;
        for (uint i = 0; i < p.n_src; ++i) {
            src[s_cell[i]] = 0.0f;
        }
        float qin = 0.0f;
        for (uint i = 0; i < p.n_src; ++i) {
            float q = mf_series(s_series[i], tm, ser_off, ser_t, ser_q, cursor);
            src[s_cell[i]] += q;
            qin += q;
        }
        sf[S_QIN] = qin;
        sf[S_VIN] += qin * dt;
    }
    st[S_WNEXT] = 0u;
    // the edge outflow is summed over BOTH stages: the Heun blend U^n+1 = (U^n + U* + dt L(U*)) / 2
    // moves 0.5 dt (F(U^n) + F(U*)) through each face, so k_end books half the two-stage sum
    // (counting only the corrector's flux mis-booked up to ~1 % of a draining basin's volume)
    if (stage == 0u) {
        st[S_QOUT] = 0u;
        st[S_QBIN] = 0u;
    }
}

// every cell of the window: at the predictor (stage 0) save U^n (all three modal coefficients of
// each variable) for the RK2 blend, before k_cont_dg2 overwrites the state. A no-op at the corrector.
kernel void k_save_dg2(MF_ARGS_DG2) {
    device float* sf = (device float*)st;
    if (sf[S_DT] <= 0.0f || st[S_STAGE] != 0u || !mf_on(st, ton, gid.x, gid.y, p)) {
        return;
    }
    uint r = p.r0 + gid.y;
    uint c = p.c0 + gid.x;
    uint i = r * p.nx + c;
    uint j = 3u * i;
    for (uint m = 0u; m < 3u; ++m) {
        Uh0[j + m] = Uh[j + m];
        Uhu0[j + m] = Uhu[j + m];
        Uhv0[j + m] = Uhv[j + m];
    }
}

// every cell of the window: the optional local slope limiter (Params.limiter != 0). A minmod limiter
// of the modal slopes against the neighbour element-average jumps: the free surface eta = z + h for
// the mass slope (so a limited lake stays well balanced), the discharges directly. Applied before
// the face sweep of each RK stage, only where a slope is actually clipped. A no-op when limiter == 0.
kernel void k_limit_dg2(MF_ARGS_DG2) {
    device float* sf = (device float*)st;
    if (sf[S_DT] <= 0.0f || p.limiter == 0u || !mf_on(st, ton, gid.x, gid.y, p)) {
        return;
    }
    uint nx = p.nx;
    uint ny = p.ny;
    uint r = p.r0 + gid.y;
    uint c = p.c0 + gid.x;
    uint i = r * nx + c;
    if (ok[i] == 0) { return; }
    float h0c = Uh[3u * i + 0u];
    if (h0c <= MF_DRYSLOPE) {       // dry / near-dry: already first order, nothing to limit
        Uh[3u * i + 1u] = 0.0f; Uh[3u * i + 2u] = 0.0f;
        Uhu[3u * i + 1u] = 0.0f; Uhu[3u * i + 2u] = 0.0f;
        Uhv[3u * i + 1u] = 0.0f; Uhv[3u * i + 2u] = 0.0f;
        return;
    }
    // the edge value is w0 +/- sqrt(3) w1, so the modal slope that matches a neighbour-average jump
    // dW is dW / sqrt(3). Limit sqrt(3) w1 against the one-sided jumps, then divide back.
    float etaC = z[i] + h0c;
    bool hlx = (c > 0u) && ok[i - 1u] != 0;
    bool hhx = (c + 1u < nx) && ok[i + 1u] != 0;
    float dEtaL = hlx ? (etaC - (z[i - 1u] + Uh[3u * (i - 1u)])) : 0.0f;
    float dEtaR = hhx ? ((z[i + 1u] + Uh[3u * (i + 1u)]) - etaC) : 0.0f;
    Uh[3u * i + 1u] = mf_minmod3(MF_SQ3 * Uh[3u * i + 1u], dEtaL, dEtaR) / MF_SQ3;
    float dUL = hlx ? (Uhu[3u * i] - Uhu[3u * (i - 1u)]) : 0.0f;
    float dUR = hhx ? (Uhu[3u * (i + 1u)] - Uhu[3u * i]) : 0.0f;
    Uhu[3u * i + 1u] = mf_minmod3(MF_SQ3 * Uhu[3u * i + 1u], dUL, dUR) / MF_SQ3;
    float dVL = hlx ? (Uhv[3u * i] - Uhv[3u * (i - 1u)]) : 0.0f;
    float dVR = hhx ? (Uhv[3u * (i + 1u)] - Uhv[3u * i]) : 0.0f;
    Uhv[3u * i + 1u] = mf_minmod3(MF_SQ3 * Uhv[3u * i + 1u], dVL, dVR) / MF_SQ3;
    bool hly = (r > 0u) && ok[i - nx] != 0;
    bool hhy = (r + 1u < ny) && ok[i + nx] != 0;
    float dEtaN = hly ? (etaC - (z[i - nx] + Uh[3u * (i - nx)])) : 0.0f;
    float dEtaS = hhy ? ((z[i + nx] + Uh[3u * (i + nx)]) - etaC) : 0.0f;
    Uh[3u * i + 2u] = mf_minmod3(MF_SQ3 * Uh[3u * i + 2u], dEtaN, dEtaS) / MF_SQ3;
    float dUN = hly ? (Uhu[3u * i] - Uhu[3u * (i - nx)]) : 0.0f;
    float dUS = hhy ? (Uhu[3u * (i + nx)] - Uhu[3u * i]) : 0.0f;
    Uhu[3u * i + 2u] = mf_minmod3(MF_SQ3 * Uhu[3u * i + 2u], dUN, dUS) / MF_SQ3;
    float dVN = hly ? (Uhv[3u * i] - Uhv[3u * (i - nx)]) : 0.0f;
    float dVS = hhy ? (Uhv[3u * (i + nx)] - Uhv[3u * i]) : 0.0f;
    Uhv[3u * i + 2u] = mf_minmod3(MF_SQ3 * Uhv[3u * i + 2u], dVN, dVS) / MF_SQ3;
}

// FREE-edge outflow floor: the Manning normal-depth velocity that the water-surface slope to the
// inner cell drives, so a flooded basin that decelerates into a FREE boundary still drains instead
// of ponding. 0 when the surface does not slope outward, and at an established outflow the cell's
// own velocity already exceeds it, so the transmissive outflow is only ever raised, never cut.
inline float mf_free_und(float etac, float etain, float hc, float n2c, float dx) {
    float slope = (etain - etac) / dx;
    // deadband: a surface flat to within MF_SLOPE_EPS has no drainage drive, and sqrt(slope) is
    // ill-conditioned as slope -> 0, so below it the transmissive flux stands (keeps engines matched).
    if (slope <= MF_SLOPE_EPS || hc <= MF_HVEL) {
        return 0.0f;
    }
    return sqrt(slope) * pow(hc, 2.0f / 3.0f) / sqrt(fmax(n2c, 1e-12f));
}

// one domain-edge face, built from the spec's ghost table and solved with the interior HLLC flux,
// the ghost on the outward side. lev: the face's water level (> MF_WL_CUT on an HFIX / HVAR face);
// fr: the edge is FREE (else closed); hi, un, ut, zi, n2i: the edge cell (grid-axis velocities);
// etain: the surface of the cell one step inward, has_in false on a one-cell-wide grid; sgn: the
// outward sign. The flux is in grid axes. qout / qin collect the volume rate per unit width that
// leaves / enters through the face (FREE and water-level faces; a closed face passes none).
inline F3 mf_edge_face(float lev, bool fr, bool has_in, float etain, float zi, float hi, float un,
                       float ut, float n2i, float sgn, float dx, float g,
                       thread float* qout, thread float* qin) {
    F3 fl;
    fl.h = 0.0f; fl.mn = 0.0f; fl.mt = 0.0f;
    bool level = lev > MF_WL_CUT;
    Gh gq;
    if (level) {
        gq = mf_ghost_level(lev, zi, hi, un, ut, sgn, g);
    } else if (!(hi > MF_HVEL)) {
        return fl;                    // a dry cell at a FREE or closed edge: nothing crosses
    } else if (fr) {
        float und = has_in ? mf_free_und(zi + hi, etain, hi, n2i, dx) : 0.0f;
        un = mf_free_un(un, und, sgn);
        gq.h = hi;
        gq.un = un;
        gq.ut = ut;
    } else {
        gq = mf_ghost_wall(hi, un, ut);
    }
    fl = sgn > 0.0f ? mf_hllc(hi, un, ut, gq.h, gq.un, gq.ut, g)
                    : mf_hllc(gq.h, gq.un, gq.ut, hi, un, ut, g);
    if (level || fr) {
        float qo = sgn > 0.0f ? fl.h : -fl.h;      // mass flux out of the domain
        *qout += fmax(qo, 0.0f);
        if (level) {
            *qin += fmax(-qo, 0.0f);
        }
    }
    return fl;
}

// every face of the window: HLLC flux of the DG2 modal edge states, Audusse hydrostatically
// reconstructed. Same face ownership and domain-edge ghosting as kernels_fv2.metal; each side's edge
// value is w0 +/- sqrt(3) w1 (the modal value at the shared edge). The Audusse bed source is added in
// k_cont_dg2 (per cell, from the same modal edge depths).
kernel void k_faces_dg2(MF_ARGS_DG2) {
    device float* sf = (device float*)st;
    float dt = sf[S_DT];
    if (dt <= 0.0f) {
        return;
    }
    uint nx = p.nx;
    uint ny = p.ny;
    uint r = p.r0 + gid.y;
    uint c = p.c0 + gid.x;
    float g = p.g;
    float outflow = 0.0f;
    float wlin = 0.0f;               // water in through a water-level edge
    bool xon = mf_face_x(st, ton, gid.x, gid.y, p);
    bool yon = mf_face_y(st, ton, gid.x, gid.y, p);

    if (xon) {                        // x-face at (row r, face column c), 0..nx
        uint f = r * (nx + 1u) + c;
        F3 fl;
        fl.h = 0.0f; fl.mn = 0.0f; fl.mt = 0.0f;
        float bxL = 0.0f, bxR = 0.0f;        // SRM bed terms (interior faces between valid cells)
        float axL = 0.0f, axR = 0.0f;        // Audusse-form bed terms on SRM's s, for the slope equation
        if (c > 0u && c < nx) {       // interior face between l (+x edge) and rr (-x edge)
            uint l = r * nx + c - 1u;
            uint rr = l + 1u;
            if (ok[l] != 0 && ok[rr] != 0) {
                float h0l = Uh[3u * l], h0r = Uh[3u * rr];
                float sel = mf_sx(Uh, l, h0l), ser = mf_sx(Uh, rr, h0r);
                float etaL = z[l] + h0l + MF_SQ3 * sel;      // L's +x edge
                float etaR = z[rr] + h0r - MF_SQ3 * ser;     // R's -x edge
                float mL = (c >= 2u && ok[l - 1u] != 0) ? mf_mm(z[l] - z[l - 1u], z[rr] - z[l]) : 0.0f;
                float mR = (c + 1u < nx && ok[rr + 1u] != 0) ? mf_mm(z[rr] - z[l], z[rr + 1u] - z[rr]) : 0.0f;
                float uL = mf_pvel(Uhu[3u * l], h0l, mf_sx(Uhu, l, h0l), sel,  MF_SQ3);
                float vL = mf_pvel(Uhv[3u * l], h0l, mf_sx(Uhv, l, h0l), sel,  MF_SQ3);
                float uR = mf_pvel(Uhu[3u * rr], h0r, mf_sx(Uhu, rr, h0r), ser, -MF_SQ3);
                float vR = mf_pvel(Uhv[3u * rr], h0r, mf_sx(Uhv, rr, h0r), ser, -MF_SQ3);
                float hLe = fmax(0.0f, etaL - z[l]), hRe = fmax(0.0f, etaR - z[rr]);
                SRM sr = mf_srm(z[l], hLe, z[rr], hRe, mL, mR,
                                mf_froude(uL, vL, hLe, uR, vR, hRe, g), g);
                float hLs = sr.sL;
                float hRs = sr.sR;
                fl = mf_hllc(hLs, uL, vL, hRs, uR, vR, g);
                bxL = sr.bL;
                bxR = sr.bR;
                axL = 0.5f * g * (hLe * hLe - hLs * hLs);
                axR = 0.5f * g * (hRe * hRe - hRs * hRs);
            } else if (ok[l] != 0 && Uh[3u * l] > MF_HVEL) {  // NoData on the right: a wall, as at the domain edge
                float wn = mf_vel(Uhu[3u * l], Uh[3u * l]);
                float wt = mf_vel(Uhv[3u * l], Uh[3u * l]);
                fl = mf_hllc(Uh[3u * l], wn, wt, Uh[3u * l], -wn, wt, g);
            } else if (ok[rr] != 0 && Uh[3u * rr] > MF_HVEL) {  // NoData on the left: a wall
                float wn = mf_vel(Uhu[3u * rr], Uh[3u * rr]);
                float wt = mf_vel(Uhv[3u * rr], Uh[3u * rr]);
                fl = mf_hllc(Uh[3u * rr], -wn, wt, Uh[3u * rr], wn, wt, g);
            }
        } else {                      // domain edge: W (c == 0, cell on the + side) or E (c == nx)
            bool west = c == 0u;
            uint ii = west ? r * nx : r * nx + nx - 1u;
            if (ok[ii] != 0) {
                float lev = p.n_wl != 0u ? src[mf_cells(p) + (west ? r : ny + r)] : MF_WL_NONE;
                float hi = Uh[3u * ii];
                uint jn = nx > 1u ? (west ? ii + 1u : ii - 1u) : ii;   // one step inward
                fl = mf_edge_face(lev, (p.free_mask & (west ? MF_W : MF_E)) != 0u, nx > 1u,
                                  z[jn] + Uh[3u * jn], z[ii], hi, mf_vel(Uhu[3u * ii], hi),
                                  mf_vel(Uhv[3u * ii], hi), n2[ii], west ? -1.0f : 1.0f, p.dx, g,
                                  &outflow, &wlin);
            }
        }
        fxh[f] = fl.h;
        fxhu[f] = fl.mn + bxL;       // normal momentum flux + bed term as the - side (L) sees it
        fs[f] = fl.mn + bxR;         // ... and as the + side (R) sees it (used between valid cells)
        uint nfs = ny * (nx + 1u) + (ny + 1u) * nx;   // x + y faces: fs holds three such runs
        fs[nfs + f] = fl.mn + axL;          // slope-equation flux, - side (Boann 8.12.0, see k_cont)
        fs[2u * nfs + f] = fl.mn + axR;     // ... + side
        fxhv[f] = fl.mt;
    }

    if (yon) {                        // y-face at (face row r, col c), 0..ny. Normal = y (south +).
        uint f = r * nx + c;
        F3 fl;
        fl.h = 0.0f; fl.mn = 0.0f; fl.mt = 0.0f;
        float byU = 0.0f, byD = 0.0f;        // SRM bed terms (interior faces between valid cells)
        float ayU = 0.0f, ayD = 0.0f;        // Audusse-form bed terms on SRM's s, for the slope equation
        if (r > 0u && r < ny) {
            uint u = (r - 1u) * nx + c;
            uint d = u + nx;
            if (ok[u] != 0 && ok[d] != 0) {
                float h0u = Uh[3u * u], h0d = Uh[3u * d];
                float seu = mf_sy(Uh, u, h0u), sed = mf_sy(Uh, d, h0d);
                float etaU = z[u] + h0u + MF_SQ3 * seu;      // U's +y edge
                float etaD = z[d] + h0d - MF_SQ3 * sed;      // D's -y edge
                float mU = (r >= 2u && ok[u - nx] != 0) ? mf_mm(z[u] - z[u - nx], z[d] - z[u]) : 0.0f;
                float mD = (r + 1u < ny && ok[d + nx] != 0) ? mf_mm(z[d] - z[u], z[d + nx] - z[d]) : 0.0f;
                float nU = mf_pvel(Uhv[3u * u], h0u, mf_sy(Uhv, u, h0u), seu,  MF_SQ3);
                float tU = mf_pvel(Uhu[3u * u], h0u, mf_sy(Uhu, u, h0u), seu,  MF_SQ3);
                float nD = mf_pvel(Uhv[3u * d], h0d, mf_sy(Uhv, d, h0d), sed, -MF_SQ3);
                float tD = mf_pvel(Uhu[3u * d], h0d, mf_sy(Uhu, d, h0d), sed, -MF_SQ3);
                float hUe = fmax(0.0f, etaU - z[u]), hDe = fmax(0.0f, etaD - z[d]);
                SRM sr = mf_srm(z[u], hUe, z[d], hDe, mU, mD,
                                mf_froude(nU, tU, hUe, nD, tD, hDe, g), g);
                float hUs = sr.sL;
                float hDs = sr.sR;
                fl = mf_hllc(hUs, nU, tU, hDs, nD, tD, g);
                byU = sr.bL;
                byD = sr.bR;
                ayU = 0.5f * g * (hUe * hUe - hUs * hUs);
                ayD = 0.5f * g * (hDe * hDe - hDs * hDs);
            } else if (ok[u] != 0 && Uh[3u * u] > MF_HVEL) {  // NoData on the south: a wall, as at the domain edge
                float wn = mf_vel(Uhv[3u * u], Uh[3u * u]);
                float wt = mf_vel(Uhu[3u * u], Uh[3u * u]);
                fl = mf_hllc(Uh[3u * u], wn, wt, Uh[3u * u], -wn, wt, g);
            } else if (ok[d] != 0 && Uh[3u * d] > MF_HVEL) {  // NoData on the north: a wall
                float wn = mf_vel(Uhv[3u * d], Uh[3u * d]);
                float wt = mf_vel(Uhu[3u * d], Uh[3u * d]);
                fl = mf_hllc(Uh[3u * d], -wn, wt, Uh[3u * d], wn, wt, g);
            }
        } else {                      // domain edge: N (r == 0, cell on the + side) or S (r == ny)
            bool north = r == 0u;
            uint ii = north ? c : (ny - 1u) * nx + c;
            if (ok[ii] != 0) {
                float lev = p.n_wl != 0u ? src[mf_cells(p) + 2u * ny + (north ? c : nx + c)] : MF_WL_NONE;
                float hi = Uh[3u * ii];
                uint jn = ny > 1u ? (north ? ii + nx : ii - nx) : ii;   // one step inward
                fl = mf_edge_face(lev, (p.free_mask & (north ? MF_N : MF_S)) != 0u, ny > 1u,
                                  z[jn] + Uh[3u * jn], z[ii], hi, mf_vel(Uhv[3u * ii], hi),
                                  mf_vel(Uhu[3u * ii], hi), n2[ii], north ? -1.0f : 1.0f, p.dx, g,
                                  &outflow, &wlin);
            }
        }
        fyh[f] = fl.h;
        fyhu[f] = fl.mt;
        fyhv[f] = fl.mn + byU;       // normal momentum flux + bed term as the - side (U) sees it
        fs[ny * (nx + 1u) + f] = fl.mn + byD;   // ... and as the + side (D), after the x faces
        uint nfs = ny * (nx + 1u) + (ny + 1u) * nx;
        fs[nfs + ny * (nx + 1u) + f] = fl.mn + ayU;         // slope-equation flux, - side
        fs[2u * nfs + ny * (nx + 1u) + f] = fl.mn + ayD;    // ... + side
    }

    float tot = simd_sum(outflow);
    if (simd_is_first() && tot != 0.0f) {
        atomic_fetch_add_explicit((device atomic_uint*)(st + S_QOUT),
                                  uint(tot * p.dx / MF_FIX + 0.5f), memory_order_relaxed);
    }
    if (p.n_wl != 0u) {
        float tin = simd_sum(wlin);
        if (simd_is_first() && tin != 0.0f) {
            atomic_fetch_add_explicit((device atomic_uint*)(st + S_QBIN),
                                      uint(tin * p.dx / MF_FIX + 0.5f), memory_order_relaxed);
        }
    }
}

// every cell of the window: the DG2 RK2 update of all three modal coefficients of each variable. The
// element-average coefficient is updated from the interface fluxes (with the Audusse bed source) as
// FV2; each slope coefficient from the interface fluxes weighted by sqrt(3) minus the physical flux
// at the two internal Gauss points (the DG2 volume term). The friction acts inside each stage
// (Boann 8.12.0); the depth >= 0 clip and the running maxima on the element average, the maxima on
// the corrector stage.
kernel void k_cont_dg2(MF_ARGS_DG2) {
    device float* sf = (device float*)st;
    float dt = sf[S_DT];
    if (dt <= 0.0f) {
        return;
    }
    uint stage = st[S_STAGE];
    uint nx = p.nx;
    uint ny = p.ny;
    uint r = p.r0 + gid.y;
    uint c = p.c0 + gid.x;
    uint i = r * nx + c;
    uint j = 3u * i;
    // a skipped cell stays at nine zeros and joins the stage-1 reductions with zeros (see MF_TILE).
    // Stage 0 has no reduction: every thread returns together, on or off.
    float nh0 = 0.0f;
    float clip = 0.0f;
    float wcell = 0.0f;
    if (mf_on(st, ton, gid.x, gid.y, p)) {
    uint fx = r * (nx + 1u) + c;
    float dx = p.dx;
    float g = p.g;
    float half_g = 0.5f * g;

    // current-stage modal coefficients (slopes zeroed when the cell is dry / near-dry)
    float h0 = Uh[j], hu0 = Uhu[j], hv0 = Uhv[j];
    float hx = mf_sx(Uh, i, h0), hy = mf_sy(Uh, i, h0);
    float ux = mf_sx(Uhu, i, h0), uy = mf_sy(Uhu, i, h0);
    float vx = mf_sx(Uhv, i, h0), vy = mf_sy(Uhv, i, h0);

    // -- Audusse bed source per face, from this cell's own modal edge depths (as FV2) --------
    float etaI = z[i] + h0;
    float etaxR = etaI + MF_SQ3 * hx, etaxL = etaI - MF_SQ3 * hx;
    float etayD = etaI + MF_SQ3 * hy, etayU = etaI - MF_SQ3 * hy;
    float zxR = fmax(z[i], (c + 1u < nx) ? z[i + 1u] : z[i]);
    float zxL = fmax((c > 0u) ? z[i - 1u] : z[i], z[i]);
    float zyD = fmax(z[i], (r + 1u < ny) ? z[i + nx] : z[i]);
    float zyU = fmax((r > 0u) ? z[i - nx] : z[i], z[i]);
    float hxR = fmax(0.0f, etaxR - zxR), hxL = fmax(0.0f, etaxL - zxL);
    float hyD = fmax(0.0f, etayD - zyD), hyU = fmax(0.0f, etayU - zyU);
    float hcxR = fmax(0.0f, etaxR - z[i]), hcxL = fmax(0.0f, etaxL - z[i]);
    float hcyD = fmax(0.0f, etayD - z[i]), hcyU = fmax(0.0f, etayU - z[i]);
    float SxR = half_g * (hcxR * hcxR - hxR * hxR);
    float SxL = half_g * (hcxL * hcxL - hxL * hxL);
    float SyD = half_g * (hcyD * hcyD - hyD * hyD);
    float SyU = half_g * (hcyU * hcyU - hyU * hyU);

    // "combined" face fluxes (HLLC + bed source) used by both the average and the slope updates.
    // Boann 8.12.0: on a face between two valid cells k_faces_dg2 already added the surface
    // reconstruction method's bed term for each side (fxhu / fyhv the - side's, fs the + side's),
    // from the stage's state before any cell updates, so the cell takes those; walls (NoData
    // neighbour) and domain edges keep the Audusse term above.
    uint xfaces = ny * (nx + 1u);
    float ChuE = (c + 1u < nx && ok[i + 1u] != 0) ? fxhu[fx + 1u] : fxhu[fx + 1u] + SxR;
    float ChuW = (c > 0u && ok[i - 1u] != 0) ? fs[fx] : fxhu[fx] + SxL;
    float ChvS = (r + 1u < ny && ok[i + nx] != 0) ? fyhv[i + nx] : fyhv[i + nx] + SyD;
    float ChvN = (r > 0u && ok[i - nx] != 0) ? fs[xfaces + i] : fyhv[i] + SyU;
    // The slope (first-moment) equations take the bed term in Audusse's form on the same SRM
    // depth s, hg (h_edge^2 - s^2), not SRM's: SRM's term is a force spread over the cell, which
    // has no first moment, so in the slope equation it pushed the discharge slope by sqrt(3) times
    // the whole bed force every stage (a uniform sheet on a slope: dhux = -sqrt(3) dt g h S), held
    // back only by the limiter (unlimited, the 2 % plane sat 6-8 % off and the 30 % plane went
    // unsteady). Audusse's form is 0 for a uniform sheet (s = h_edge) and equals SRM's wherever no
    // raise or unresolved step applies, so a lake at rest is unchanged bit for bit.
    uint nfs = xfaces + (ny + 1u) * nx;
    float ChuEs = (c + 1u < nx && ok[i + 1u] != 0) ? fs[nfs + fx + 1u] : ChuE;
    float ChuWs = (c > 0u && ok[i - 1u] != 0) ? fs[2u * nfs + fx] : ChuW;
    float ChvSs = (r + 1u < ny && ok[i + nx] != 0) ? fs[nfs + xfaces + i + nx] : ChvS;
    float ChvNs = (r > 0u && ok[i - nx] != 0) ? fs[2u * nfs + xfaces + i] : ChvN;

    // -- internal Gauss-point physical fluxes (cell's own bed; xi,eta = +/- 1/sqrt(3)) -------
    // x direction: states w0 +/- w1x
    float hxp = fmax(0.0f, h0 + hx), hxm = fmax(0.0f, h0 - hx);
    float huxp = hu0 + ux, huxm = hu0 - ux;
    // (hv at the x-Gauss points is no longer formed: the tangential velocity vxp/vxm is primitive)
    float uxp = mf_pvel(hu0, h0, ux, hx,  1.0f), uxm = mf_pvel(hu0, h0, ux, hx, -1.0f);
    float vxp = mf_pvel(hv0, h0, vx, hx,  1.0f), vxm = mf_pvel(hv0, h0, vx, hx, -1.0f);
    float Fh_xp = huxp,                         Fh_xm = huxm;                       // mass
    float Fhu_xp = huxp * uxp + half_g * hxp * hxp, Fhu_xm = huxm * uxm + half_g * hxm * hxm;
    float Fhv_xp = huxp * vxp,                  Fhv_xm = huxm * vxm;                // tangential
    // y direction: states w0 +/- w1y
    float hyp = fmax(0.0f, h0 + hy), hym = fmax(0.0f, h0 - hy);
    // (hu at the y-Gauss points is no longer formed: the tangential velocity uyp/uym is primitive)
    float hvyp = hv0 + vy, hvym = hv0 - vy;
    float vyp = mf_pvel(hv0, h0, vy, hy,  1.0f), vym = mf_pvel(hv0, h0, vy, hy, -1.0f);
    float uyp = mf_pvel(hu0, h0, uy, hy,  1.0f), uym = mf_pvel(hu0, h0, uy, hy, -1.0f);
    float Gh_yp = hvyp,                         Gh_ym = hvym;                       // mass
    float Ghv_yp = hvyp * vyp + half_g * hyp * hyp, Ghv_ym = hvym * vym + half_g * hym * hym;
    float Ghu_yp = hvyp * uyp,                  Ghu_ym = hvym * uym;                // tangential

    float invdx = dt / dx;
    float s3 = MF_SQ3 * invdx;

    // -- residuals L(U) for the three modal coefficients of each variable --------------------
    // element average (coefficient 0): interface-flux divergence + source (as FV2)
    float dh0  = -invdx * ((fxh[fx + 1u] - fxh[fx]) + (fyh[i + nx] - fyh[i]));
    float dhu0 = -invdx * ((ChuE - ChuW) + (fyhu[i + nx] - fyhu[i]));
    float dhv0 = -invdx * ((fxhv[fx + 1u] - fxhv[fx]) + (ChvS - ChvN));
    // x-slope (coefficient 1): sqrt(3) (interface sum) - sqrt(3) (internal Gauss sum), x only
    float dhx  = -s3 * ((fxh[fx + 1u] + fxh[fx]) - (Fh_xp + Fh_xm));
    float dhux = -s3 * ((ChuEs + ChuWs) - (Fhu_xp + Fhu_xm));
    float dhvx = -s3 * ((fxhv[fx + 1u] + fxhv[fx]) - (Fhv_xp + Fhv_xm));
    // y-slope (coefficient 2): y only
    float dhy  = -s3 * ((fyh[i + nx] + fyh[i]) - (Gh_yp + Gh_ym));
    float dhuy = -s3 * ((fyhu[i + nx] + fyhu[i]) - (Ghu_yp + Ghu_ym));
    float dhvy = -s3 * ((ChvSs + ChvNs) - (Ghv_yp + Ghv_ym));

    float srcterm = src[i] * dt / (dx * dx);     // point source into the element average

    // -- stage state U + dt L(U), the implicit friction F on it, then the SSP-RK2 blend ------
    // Boann 8.12.0: U* = F(U^n + dt L(U^n)), U^{n+1} = 1/2 U^n + 1/2 F(U* + dt L(U*)), as FV2
    // (kernels_fv2.metal, 8.11.0). With friction only on the blend, the frictionless predictor
    // drove a thin sheet on a slope far past its steady speed once the slope force was right
    // (with SRM faces the inflow-fed plane then sat 20-85 % too shallow); a steady uniform sheet
    // is a fixed point of either stage. Friction is applied piecewise planar (Shaw et al. 2021,
    // Eq. 12a-c): the average from the element-centre state, each discharge slope from the
    // retarded discharges at its two Gauss points. A stage state with no water carries no
    // momentum; where the stage was overdrawn the blended average is retarded instead.
    float nhu0, nhv0, nhx, nhux, nhvx, nhy, nhuy, nhvy;
    float th0 = h0 + dh0 + srcterm, thu0 = hu0 + dhu0, thv0 = hv0 + dhv0;
    float thx = hx + dhx, thux = ux + dhux, thvx = vx + dhvx;
    float thy = hy + dhy, thuy = uy + dhuy, thvy = vy + dhvy;
    if (th0 > MF_HVEL) {
        float hcxm = fmax(0.0f, th0 - thx), hcxp = fmax(0.0f, th0 + thx);
        float hcym = fmax(0.0f, th0 - thy), hcyp = fmax(0.0f, th0 + thy);
        float qxa = mf_fric_q(thu0, thv0, th0, n2[i], dt, g, false);
        float qya = mf_fric_q(thv0, thu0, th0, n2[i], dt, g, false);
        float qxXm = mf_fric_q(thu0 - thux, thv0 - thvx, hcxm, n2[i], dt, g, true);
        float qxXp = mf_fric_q(thu0 + thux, thv0 + thvx, hcxp, n2[i], dt, g, true);
        float qyXm = mf_fric_q(thv0 - thvx, thu0 - thux, hcxm, n2[i], dt, g, true);
        float qyXp = mf_fric_q(thv0 + thvx, thu0 + thux, hcxp, n2[i], dt, g, true);
        float qxYm = mf_fric_q(thu0 - thuy, thv0 - thvy, hcym, n2[i], dt, g, true);
        float qxYp = mf_fric_q(thu0 + thuy, thv0 + thvy, hcyp, n2[i], dt, g, true);
        float qyYm = mf_fric_q(thv0 - thvy, thu0 - thuy, hcym, n2[i], dt, g, true);
        float qyYp = mf_fric_q(thv0 + thvy, thu0 + thuy, hcyp, n2[i], dt, g, true);
        thu0 = qxa;  thv0 = qya;
        thux = 0.5f * (qxXp - qxXm);  thvx = 0.5f * (qyXp - qyXm);
        thuy = 0.5f * (qxYp - qxYm);  thvy = 0.5f * (qyYp - qyYm);
    }
    if (th0 <= MF_HVEL) {
        thu0 = 0.0f; thv0 = 0.0f; thux = 0.0f; thvx = 0.0f; thuy = 0.0f; thvy = 0.0f;
    }
    if (stage == 0u) {
        nh0 = th0; nhu0 = thu0; nhv0 = thv0;
        nhx = thx; nhux = thux; nhvx = thvx;
        nhy = thy; nhuy = thuy; nhvy = thvy;
    } else {
        nh0  = 0.5f * (Uh0[j]       + th0);
        nhu0 = 0.5f * (Uhu0[j]      + thu0);
        nhv0 = 0.5f * (Uhv0[j]      + thv0);
        nhx  = 0.5f * (Uh0[j + 1u]  + thx);
        nhux = 0.5f * (Uhu0[j + 1u] + thux);
        nhvx = 0.5f * (Uhv0[j + 1u] + thvx);
        nhy  = 0.5f * (Uh0[j + 2u]  + thy);
        nhuy = 0.5f * (Uhu0[j + 2u] + thuy);
        nhvy = 0.5f * (Uhv0[j + 2u] + thvy);
        if (th0 <= MF_HVEL && nh0 > MF_HVEL) {
            float qx0 = nhu0, qy0 = nhv0;   // both components see the pre-friction speed
            nhu0 = mf_fric_q(qx0, qy0, nh0, n2[i], dt, g, false);
            nhv0 = mf_fric_q(qy0, qx0, nh0, n2[i], dt, g, false);
            nhux = 0.0f; nhvx = 0.0f; nhuy = 0.0f; nhvy = 0.0f;
        }
    }
    if (nh0 <= 0.0f) {
        clip = -nh0 * dx * dx;
        nh0 = 0.0f;
        nhu0 = 0.0f; nhv0 = 0.0f;
        nhx = 0.0f; nhux = 0.0f; nhvx = 0.0f;
        nhy = 0.0f; nhuy = 0.0f; nhvy = 0.0f;
    }
    if (ok[i] == 0) {
        nh0 = 0.0f; nhu0 = 0.0f; nhv0 = 0.0f;
        nhx = 0.0f; nhux = 0.0f; nhvx = 0.0f;
        nhy = 0.0f; nhuy = 0.0f; nhvy = 0.0f;
    }
    Uh[j] = nh0;   Uh[j + 1u] = nhx;   Uh[j + 2u] = nhy;
    Uhu[j] = nhu0; Uhu[j + 1u] = nhux; Uhu[j + 2u] = nhuy;
    Uhv[j] = nhv0; Uhv[j + 1u] = nhvx; Uhv[j + 2u] = nhvy;
    }

    // the predictor's clip is a half-step transient; every thread returns before any
    // reduction (stage 0 has none). Maxima are the corrector's, and only in an on tile.
    if (stage == 0u) {
        return;
    }
    if (mf_on(st, ton, gid.x, gid.y, p)) {
    float th = (p.t0 + sf[S_T] + dt) / 3600.0f;
    float vmagn = 0.0f;
    if (nh0 > MF_HVEL) {
        float un = mf_vel(Uhu[j], nh0);
        float vn = mf_vel(Uhv[j], nh0);
        float cc = sqrt(p.g * nh0);
        wcell = fmax(fabs(un) + cc, fabs(vn) + cc);
        vmagn = sqrt(un * un + vn * vn);
    }
    if (nh0 > p.dry) {
        if (nh0 > hmax[i]) {
            hmax[i] = nh0;
            tmax[i] = th;
        }
        if (nh0 > p.arr_depth && arr[i] == MF_NODATA) {
            arr[i] = th;
        }
    }
    if (vmagn > vmax[i]) {
        vmax[i] = vmagn;
    }
    if (nh0 > p.dry) {
        float dv = nh0 * vmagn;
        uint jd = mf_cells(p) + i;
        if (dv > vmax[jd]) {
            vmax[jd] = dv;
        }
    }
    }

    bool wet = nh0 > 0.0f;
    float wm = simd_max(wcell);
    uint rmin = simd_min(wet ? r : 0xffffffffu);
    uint rmax = simd_max(wet ? r : 0u);
    uint cmin = simd_min(wet ? c : 0xffffffffu);
    uint cmax = simd_max(wet ? c : 0u);
    float cl = simd_sum(clip);
    if (simd_is_first()) {
        if (wm > 0.0f) {
            atomic_fetch_max_explicit((device atomic_uint*)(st + S_WNEXT), as_type<uint>(wm),
                                      memory_order_relaxed);
        }
        if (wet) {
            atomic_fetch_min_explicit((device atomic_uint*)(st + S_RMIN), rmin, memory_order_relaxed);
            atomic_fetch_max_explicit((device atomic_uint*)(st + S_RMAX), rmax, memory_order_relaxed);
            atomic_fetch_min_explicit((device atomic_uint*)(st + S_CMIN), cmin, memory_order_relaxed);
            atomic_fetch_max_explicit((device atomic_uint*)(st + S_CMAX), cmax, memory_order_relaxed);
        }
        if (cl > 0.0f) {
            atomic_fetch_add_explicit((device atomic_uint*)(st + S_CLIP),
                                      uint(cl / MF_FIX + 0.5f), memory_order_relaxed);
        }
    }
}

// one thread: close the step (only after the corrector stage).
kernel void k_end_dg2(MF_ARGS_DG2) {
    device float* sf = (device float*)st;
    float dt = sf[S_DT];
    if (dt <= 0.0f) {
        return;
    }
    sf[S_T] = sf[S_T] + dt;
    st[S_STEPS] = st[S_STEPS] + 1u;
    sf[S_MINDT] = fmin(sf[S_MINDT], dt);
    sf[S_LASTDT] = dt;
    sf[S_VOUT] += 0.5f * float(st[S_QOUT]) * MF_FIX * dt;   // half the two-stage sum (k_begin)
    if (st[S_QBIN] != 0u) {         // water-level inflow, half the two-stage sum as the outflow
        float qb = 0.5f * float(st[S_QBIN]) * MF_FIX;
        sf[S_QIN] += qb;
        sf[S_VIN] += qb * dt;
    }
    st[S_WMAX] = st[S_WNEXT];
}

// -- dry-tile skip (see MF_TILE) ---------------------------------------------------------------

kernel void k_tclear_dg2(MF_ARGS_DG2) {
    uint ntx = (p.wc + MF_TILE - 1u) / MF_TILE;
    uint nty = (p.wr + MF_TILE - 1u) / MF_TILE;
    if (gid.x < ntx && gid.y < nty) {
        tseed[gid.y * ntx + gid.x] = 0u;
    }
}

kernel void k_tseed_dg2(MF_ARGS_DG2) {
    if (gid.x >= p.wc || gid.y >= p.wr) {
        return;
    }
    uint nx = p.nx;
    uint ntx = (p.wc + MF_TILE - 1u) / MF_TILE;
    uint tile = (gid.y / MF_TILE) * ntx + gid.x / MF_TILE;
    if (st[S_TILES] != 2u || ton[tile] != 0u) {
        uint j = 3u * ((p.r0 + gid.y) * nx + (p.c0 + gid.x));
        bool seed = false;
        for (uint m = 0u; m < 3u; ++m) {
            if (Uh[j + m] != 0.0f || Uhu[j + m] != 0.0f || Uhv[j + m] != 0.0f) {
                seed = true;
            }
        }
        if (seed) {
            atomic_fetch_max_explicit((device atomic_uint*)(tseed + tile),
                                      1u, memory_order_relaxed);
        }
    }
    if (gid.x == 0u && gid.y == 0u) {
        for (uint k = 0; k < p.n_src; ++k) {
            uint sr = s_cell[k] / nx;
            uint sc = s_cell[k] % nx;
            if (sr >= p.r0 && sr < p.r0 + p.wr && sc >= p.c0 && sc < p.c0 + p.wc) {
                atomic_fetch_max_explicit((device atomic_uint*)(tseed + ((sr - p.r0) / MF_TILE)
                                                                * ntx + (sc - p.c0) / MF_TILE),
                                          1u, memory_order_relaxed);
            }
        }
        // a water-level edge cell is a seed like a source: water can come in there at any step
        for (uint j = 0; j < p.n_wl; ++j) {
            uint e = mf_wl_cell(s_cell[p.n_src + j], p);
            uint sr = e / nx;
            uint sc = e % nx;
            if (sr >= p.r0 && sr < p.r0 + p.wr && sc >= p.c0 && sc < p.c0 + p.wc) {
                atomic_fetch_max_explicit((device atomic_uint*)(tseed + ((sr - p.r0) / MF_TILE)
                                                                * ntx + (sc - p.c0) / MF_TILE),
                                          1u, memory_order_relaxed);
            }
        }
    }
}

kernel void k_tgrow_dg2(MF_ARGS_DG2) {
    uint ntx = (p.wc + MF_TILE - 1u) / MF_TILE;
    uint nty = (p.wr + MF_TILE - 1u) / MF_TILE;
    if (gid.x >= ntx || gid.y >= nty) {
        return;
    }
    uint on = 0u;
    uint y0 = gid.y > MF_TILE_RING ? gid.y - MF_TILE_RING : 0u;
    uint y1 = gid.y + MF_TILE_RING < nty ? gid.y + MF_TILE_RING : nty - 1u;
    uint x0 = gid.x > MF_TILE_RING ? gid.x - MF_TILE_RING : 0u;
    uint x1 = gid.x + MF_TILE_RING < ntx ? gid.x + MF_TILE_RING : ntx - 1u;
    for (uint y = y0; y <= y1; ++y) {
        for (uint x = x0; x <= x1; ++x) {
            if (tseed[y * ntx + x] != 0u) {
                on = 1u;
            }
        }
    }
    ton[gid.y * ntx + gid.x] = on;
    if (gid.x == 0u && gid.y == 0u) {
        st[S_TILES] = 2u;
    }
}
