// Boann 9 local-inertial (ACC) kernels.
//
// Written clean-room from the Boann 9.0 clean-engine spec (signed off 2026-12-04) and the papers
// it cites: the local-inertial momentum update of Bates, Horritt & Fewtrell (2010) [B10] with
// the neighbour weighting of de Almeida, Bates, Freer & Souvignet (2012) [A12] and semi-implicit
// Manning friction. The structure follows Segais's clean-room core (segais/core). Section names
// in the comments ("spec: ...") are the spec's.
//
// One source, three builds:
//   - Metal (Apple GPU) and OpenCL (opencl_backend.translate): real = float;
//   - CPU, float64 (cpu_kernels_acc9.cpp, A9_F64): the reference and the CPU engine;
//   - CPU, float32 (cpu_kernels_acc9_f32.cpp): the GPU's arithmetic on the CPU, for tests.
// On the CPU every reduction is a per-row accumulator summed in row order by k_end, so a run is
// bit-identical at any thread count (spec: Reductions). On a GPU the totals are summed with
// integer (fixed-point) atomics and the maximum wave speed with an atomic max on float bits.
//
// Grid (spec: Grid, state and constants): h, z, n at cell centres, row 0 north; qx (ny, nx+1)
// on the face west of each cell, positive east; qy (ny+1, nx) on the face north of each cell,
// positive south. Kernels run on a window (r0, c0, wr, wc) of the grid that holds every cell that
// can get wet within the batch; faces run on the window's closure.
//
// One step (spec: One step, in order), one dispatch each:
//   k_begin  dt from the last observed state, cut to land on the batch's end time; sample every
//            series at mid-step; each cell's positive point inflow for the limiter
//   k_tiles  which tiles of the grid can see water this step (the dry-tile skip, below)
//   k_faces  every interior and open edge face from the old state (Jacobi)
//   k_scale  positivity factor of each cell (available water = held + this step's inflow + rain)
//   k_limit  every face scaled by its donor cell's factor; edge inflow / outflow totals
//   k_cont   continuity
//   k_src    point inflows in deck order
//   k_post   rainfall on every valid cell, then the clamp at 0 (clamped volume reported)
//   k_lvl    point levels (only when the deck has them)
//   k_obs    maxima, arrival, and the wave speed that sets the next dt
//   k_end    time, totals
//
// Dry-tile skip (speed only; the result is the same bit for bit with it off, which
// DAMSAFETY_ACC9_SKIP=0 does). The grid is cut into A9_TS x A9_TS tiles. k_obs stamps a tile
// when one of its cells is wet (h > H_DRY) in the state it observes. A step runs a tile only when
// a tile in its 3 x 3 block was wet in the step's starting state or the state before it; every
// other tile is skipped by k_faces .. k_obs. Why nothing changes: a face carries water only when
// the cell on its higher side is wet (hf <= that cell's depth), so every face touching a skipped
// tile would come out 0 this step; and the step before it already set them to 0 (its starting
// state was dry there too), so the stored discharges the skipped faces keep are the 0 a full
// step would write. A tile with a point source or an edge held at a level is always run (the
// host stamps it UINT_MAX), and with rain every tile is run.

#ifndef MF_CPU
#include <metal_stdlib>
using namespace metal;
#define B(i) [[buffer(i)]]
#define GID [[thread_position_in_grid]]
#endif

#if defined(A9_F64)
typedef double real;
typedef unsigned long long a9_u64;
#define RL(x) x
#else
typedef float real;
#define RL(x) x##f
#endif

// CPU builds (not OpenCL, which also defines MF_CPU) sum per row; GPUs use atomics
#if defined(MF_CPU) && !defined(MF_OCL)
#define A9_ROWS 1
#endif

// edge kinds (spec: Edge kinds)
#define A9_CLOSED 0u
#define A9_FREE 1u
#define A9_LEVEL 2u
// point source kinds
#define A9_QVAR 0u
#define A9_PLEVEL 1u

// words of st (real)
#define S_T 0         // time since the batch started (s), at the end of the last step
#define S_DT 1        // this step's dt; 0 once the batch is done
#define S_TMID 2      // mid-step time since the batch started (s)
#define S_SMAX 3      // largest sqrt(g h) + |u| over wet cells in the last observed state (m/s)
#define S_DONE 4      // 1 once the batch reached its end (or soft stop) time
#define S_LAST 5      // 1 when this step lands on the end time
#define S_RDEPTH 6    // this step's rainfall depth (m)
#define S_VIN 7       // volume in during the batch: sources, point levels (signed), edges (m3)
#define S_VOUT 8      // volume out through edges during the batch (m3)
#define S_CLIP 9      // volume the clamp at 0 added during the batch (m3)
#define S_RAIN 10     // rainfall depth summed over the batch's steps (m)
#define S_STEPS 11    // steps taken in the batch
#define S_MINDT 12    // smallest dt in the batch
#define S_LASTDT 13   // the last step's dt
#define S_QIN 14      // the last step's inflow rate: sources + edges (m3/s)
#define S_QOUT 15     // the last step's edge outflow rate (m3/s)
#define S_QSRC 16     // this step's point-inflow rate (m3/s), signed
#define S_WORDS 24

// words of ust (uint, GPU atomics only)
#define U_SMAX 0      // float bits of the step's largest wave speed
#define U_EIN 1       // edge inflow rate, A9_FIXQ units
#define U_EOUT 2      // edge outflow rate, A9_FIXQ units
#define U_CLIP 3      // clamped volume, A9_FIXV units
#define U_NSTEP 4     // steps taken since the run started, plus 2 (the host starts it at 2)
#define U_WORDS 8
#define A9_FIXQ 1.0e-4f   // m3/s per unit of the edge rate totals
#define A9_FIXV 1.0e-6f   // m3 per unit of the clamped total

// row accumulators (CPU): A9_RW words per row of a dispatch
#define R_EIN 0
#define R_EOUT 1
#define R_CLIP 2
#define R_SMAX 3
#define A9_RW 8       // a 64-byte line per row of doubles, so cores do not share lines

// dry-tile skip: tiles of A9_TS x A9_TS cells, aligned to the grid; the faces of row ny / column
// nx fall in tile row ny / A9_TS (column nx / A9_TS). tile[t] holds tile t's stamp (the state
// index + 1 of the last state it was wet in; UINT_MAX: always run), tile[NT + t] whether this
// step runs it.
#define A9_TSH 3u
#define A9_TS 8u

struct Params {
    uint nx, ny;
    uint r0, c0, wr, wc;  // the window
    uint n_src;           // point sources (inflows and levels), deck order
    uint n_series;
    uint fric2d;          // 1: 2-D friction magnitude; 0: |q| (spec: ACC face update)
    uint rain;            // series index + 1 of the rainfall rate (m/s); 0: no rain
    uint mode;            // 0: steps; 1: observe only (the t = 0 sample)
    uint pad;
    real dx;
    real dt_max;          // initial_tstep
    real alpha;           // min(cfl, CFL_MAX)
    real g;
    real h_dry;           // H_DRY
    real h_vel;           // H_VEL
    real h_max;           // H_MAX
    real theta;           // [A12] weighting
    real arr_depth;       // inittm_depth
    real t_end;           // end of the batch, since the batch start (s): steps land on it
    real t_soft;          // no step starts at or after this (a mass-row time); >= t_end when unused
    real t_base;          // absolute time at the batch start (s)
};

#define A9_ARGS \
    device const real* z B(0), \
    device const real* nm B(1), \
    device const uchar* ok B(2), \
    device real* h B(3), \
    device real* qx B(4), \
    device real* qy B(5), \
    device real* qxn B(6), \
    device real* qyn B(7), \
    device real* fac B(8), \
    device real* inq B(9), \
    device real* hmax B(10), \
    device real* tmax B(11), \
    device real* arr B(12), \
    device real* vmax B(13), \
    device real* dvmax B(14), \
    device real* emax B(15), \
    device const uint* s_cell B(16), \
    device const uint* s_kind B(17), \
    device const uint* s_ser B(18), \
    device const real* ser_ab B(19), \
    device const uint* ekind B(20), \
    device const uint* eser B(21), \
    device real* st B(22), \
    device uint* ust B(23), \
    device real* rows B(24), \
    device uint* tile B(25), \
    constant Params& p B(26), \
    uint2 gid GID

// -- helpers -----------------------------------------------------------------------------------

inline real a9_max(real a, real b) { return a >= b ? a : b; }
inline real a9_min(real a, real b) { return a <= b ? a : b; }

// h^(-7/3) for h in (H_DRY, H_MAX], the friction term's depth power: y = h^(-1/3) by Newton's
// method from an exponent-bit seed (y <- y (4 - h y^3) / 3, which needs no division), then y^7.
// Every build uses only IEEE + and * (no library pow or cbrt, whose accuracy differs between
// GPUs). The seed is within 3.5 % on every h; four steps reach float64 rounding, three float32.
inline real a9_inv73(real hh) {
#if defined(A9_F64)
    real y = as_type<double>(0x553EF0D844D013AAull - as_type<a9_u64>(hh) / 3ull);
    for (int k = 0; k < 4; ++k) {
        y = y * (RL(4.0) - hh * (y * y * y)) * RL(0.3333333333333333);
    }
#else
    real y = as_type<float>(0x54A22F00u - as_type<uint>(hh) / 3u);
    for (int k = 0; k < 3; ++k) {
        y = y * (RL(4.0) - hh * (y * y * y)) * RL(0.33333334);
    }
#endif
    real y2 = y * y;
    return y * (y2 * y2 * y2);
}

// value of series s at time t since the batch start (the host gives each series' straight line
// over the batch, which holds no knot inside it: spec: Time series)
inline real a9_series(device const real* ser_ab, uint s, real t) {
    return ser_ab[2u * s] + ser_ab[2u * s + 1u] * t;
}

// edge position index: N [0, nx), S [nx, 2nx), W [2nx, 2nx+ny), E [2nx+ny, 2nx+2ny)
inline uint a9_epos_n(uint c, uint nx) { return c; }
inline uint a9_epos_s(uint c, uint nx) { return nx + c; }
inline uint a9_epos_w(uint r, uint nx) { return 2u * nx + r; }
inline uint a9_epos_e(uint r, uint nx, uint ny) { return 2u * nx + ny + r; }

// Interior face (spec: ACC face update, steps 1-8), between cell L (west / north) and R.
// q: this face's previous discharge; qa, qb: the previous discharges one face before and after
// along the flow direction; qp: mean of the four transverse faces touching this face; nf2: the
// squared mean Manning n of the two cells.
inline real a9_face(real etaL, real etaR, real zL, real zR, real q, real qa, real qb, real qp,
                    real nf2, real dt, constant Params& p) {
    real hf = a9_max(etaL, etaR) - a9_max(zL, zR);
    if (hf <= p.h_dry) {
        return RL(0.0);
    }
    real hc = a9_min(hf, p.h_max);
    real S = (etaR - etaL) / p.dx;
    real Q = p.fric2d != 0u ? sqrt(q * q + qp * qp) : fabs(q);
    real denom = RL(1.0) + p.g * dt * nf2 * Q * a9_inv73(hc);
    real press = p.g * hc * dt * S;
    real th = p.theta;
    real qw = th * q + (RL(1.0) - th) * RL(0.5) * (qa + qb);
    real qn = (qw - press) / denom;
    // no flow against the surface gradient: the weighting diffuses momentum [A12], it must not
    // push water uphill (spec: step 8)
    if (th < RL(1.0) && ((qn > RL(0.0) && S > RL(0.0)) || (qn < RL(0.0) && S < RL(0.0)))) {
        qn = (q - press) / denom;
    }
    return qn;
}

// Open edge face (spec: Edge kinds), as discharge positive OUT of the grid. kind FREE or LEVEL;
// level: the water level outside (LEVEL); qo: the previous discharge, outward positive; qp: mean
// of the cell's own two transverse faces; n2c: the cell's own Manning n squared; eta_in: the inner
// neighbour's surface (the cell's own bed when it has none).
inline real a9_edge(uint kind, real level, real hcell, real zc, real eta_in, real qo, real qp,
                    real n2c, real dt, constant Params& p) {
    real etac = zc + hcell;
    real hf, eg, qprev;
    if (kind == A9_FREE) {
        hf = hcell;
        eg = etac - fabs(etac - eta_in);
        qprev = fabs(qo);
    } else {
        eg = level;
        hf = a9_max(eg, etac) - zc;
        qprev = qo;
    }
    if (hf <= p.h_dry) {
        return RL(0.0);
    }
    real hc = a9_min(hf, p.h_max);
    real So = (etac - eg) / p.dx;       // outward surface fall over one cell
    real Q = p.fric2d != 0u ? sqrt(qprev * qprev + qp * qp) : fabs(qprev);
    real qn = (qprev + p.g * hc * dt * So) / (RL(1.0) + p.g * dt * n2c * Q * a9_inv73(hc));
    if (qn < RL(0.0) && (kind == A9_FREE || level < zc)) {
        qn = RL(0.0);                   // FREE: out only; a level under the bed only drains
    }
    return qn;
}

inline bool a9_stepping(device real* st, constant Params& p) {
    return p.mode == 0u && st[S_DT] > RL(0.0);
}

inline uint a9_tcols(constant Params& p) { return (p.nx >> A9_TSH) + 1u; }
inline uint a9_trows(constant Params& p) { return (p.ny >> A9_TSH) + 1u; }

// whether this step runs the tile holding cell (or face) r, c
inline bool a9_run(device uint* tile, uint r, uint c, constant Params& p) {
    uint nc = a9_tcols(p);
    return tile[a9_trows(p) * nc + (r >> A9_TSH) * nc + (c >> A9_TSH)] != 0u;
}

// -- the step ----------------------------------------------------------------------------------

kernel void k_begin(A9_ARGS) {
    if (gid.x != 0u || gid.y != 0u) {
        return;
    }
    st[S_DT] = RL(0.0);
    if (p.mode != 0u || st[S_DONE] != RL(0.0)) {
        return;                       // S_LAST keeps saying whether the batch landed on t_end
    }
    st[S_LAST] = RL(0.0);
    real t = st[S_T];
    real rem = p.t_end - t;
    if (t >= p.t_soft || rem <= RL(0.0)) {
        st[S_DONE] = RL(1.0);
        return;
    }
    real dt = p.dt_max;
    real smax = st[S_SMAX];
    if (smax > RL(0.0)) {
        dt = a9_min(dt, p.alpha * p.dx / smax);       // [B10]
    }
    if (dt >= rem) {
        dt = rem;                                     // land exactly on the batch end
        st[S_LAST] = RL(1.0);
    }
    st[S_DT] = dt;
    real tm = t + RL(0.5) * dt;
    st[S_TMID] = tm;
    // this step's positive point inflow per cell: water the cell may pass on in this step
    // (spec: positivity limiter, available water)
    real qsrc = RL(0.0);
    for (uint s = 0u; s < p.n_src; ++s) {
        if (s_kind[s] != A9_QVAR) {
            continue;
        }
        real q = a9_series(ser_ab, s_ser[s], tm) * p.dx;          // m3/s
        qsrc += q;
        if (q > RL(0.0)) {
            inq[s_cell[s]] += q * dt;
        }
    }
    st[S_QSRC] = qsrc;
    real rd = RL(0.0);
    if (p.rain != 0u) {
        rd = a9_max(a9_series(ser_ab, p.rain - 1u, tm), RL(0.0)) * dt;
    }
    st[S_RDEPTH] = rd;
}

// one thread per tile of the window's faces: run it this step? (the dry-tile skip, above)
kernel void k_tiles(A9_ARGS) {
    if (!a9_stepping(st, p)) {
        return;
    }
    const uint tr = (p.r0 >> A9_TSH) + gid.y, tc = (p.c0 >> A9_TSH) + gid.x;
    if (tr > ((p.r0 + p.wr) >> A9_TSH) || tc > ((p.c0 + p.wc) >> A9_TSH)) {
        return;
    }
    const uint nr = a9_trows(p), nc = a9_tcols(p);
    uint run = p.rain != 0u ? 1u : 0u;
    const uint need = ust[U_NSTEP];        // wet in state need - 1 or need (stamps are index + 1)
    const uint ra = tr > 0u ? tr - 1u : 0u, rb = tr + 1u < nr ? tr + 1u : tr;
    const uint ca = tc > 0u ? tc - 1u : 0u, cb = tc + 1u < nc ? tc + 1u : tc;
    for (uint y = ra; y <= rb && run == 0u; ++y) {
        for (uint x = ca; x <= cb; ++x) {
            if (tile[y * nc + x] >= need) {
                run = 1u;
                break;
            }
        }
    }
    tile[nr * nc + tr * nc + tc] = run;
}

kernel void k_faces(A9_ARGS) {
    if (!a9_stepping(st, p)) {
        return;
    }
    if (gid.x > p.wc || gid.y > p.wr) {
        return;
    }
    const uint nx = p.nx, ny = p.ny;
    const uint r = p.r0 + gid.y, c = p.c0 + gid.x;
    if (!a9_run(tile, r, c, p)) {
        return;                          // every face here is 0 and stays 0 (dry-tile skip)
    }
    const real dt = st[S_DT];
    // x face west of cell (r, c)
    if (gid.y < p.wr) {
        uint f = r * (nx + 1u) + c;
        real qn = RL(0.0);
        if (c > 0u && c < nx) {
            uint L = r * nx + c - 1u, R = L + 1u;
            if (ok[L] != 0 && ok[R] != 0) {
                real qp = (((qy[r * nx + c - 1u] + qy[(r + 1u) * nx + c - 1u]) + qy[r * nx + c]) +
                           qy[(r + 1u) * nx + c]) * RL(0.25);
                real nf = RL(0.5) * (nm[L] + nm[R]);
                qn = a9_face(z[L] + h[L], z[R] + h[R], z[L], z[R], qx[f], qx[f - 1u], qx[f + 1u],
                             qp, nf * nf, dt, p);
            }
        } else {
            // W edge (c == 0) or E edge (c == nx)
            bool west = c == 0u;
            uint cc = west ? 0u : nx - 1u;
            uint C = r * nx + cc;
            uint pos = west ? a9_epos_w(r, nx) : a9_epos_e(r, nx, ny);
            uint kind = ekind[pos];
            if (kind != A9_CLOSED && ok[C] != 0) {
                real eta_in = z[C];
                if (nx >= 2u) {
                    uint I = west ? C + 1u : C - 1u;
                    if (ok[I] != 0) {
                        eta_in = z[I] + h[I];
                    }
                }
                real level = kind == A9_LEVEL ? a9_series(ser_ab, eser[pos], st[S_TMID]) : RL(0.0);
                real qo = west ? -qx[f] : qx[f];
                real qp = (qy[r * nx + cc] + qy[(r + 1u) * nx + cc]) * RL(0.5);
                real out = a9_edge(kind, level, h[C], z[C], eta_in, qo, qp, nm[C] * nm[C], dt, p);
                qn = west ? -out : out;
            }
        }
        qxn[f] = qn;
    }
    // y face north of cell (r, c)
    if (gid.x < p.wc) {
        uint f = r * nx + c;
        real qn = RL(0.0);
        if (r > 0u && r < ny) {
            uint L = (r - 1u) * nx + c, R = r * nx + c;
            if (ok[L] != 0 && ok[R] != 0) {
                uint wf = (r - 1u) * (nx + 1u) + c;      // x faces of the north cell
                uint sf = r * (nx + 1u) + c;             // x faces of the south cell
                real qp = (((qx[wf] + qx[wf + 1u]) + qx[sf]) + qx[sf + 1u]) * RL(0.25);
                real nf = RL(0.5) * (nm[L] + nm[R]);
                qn = a9_face(z[L] + h[L], z[R] + h[R], z[L], z[R], qy[f], qy[f - nx], qy[f + nx],
                             qp, nf * nf, dt, p);
            }
        } else {
            // N edge (r == 0) or S edge (r == ny)
            bool north = r == 0u;
            uint rr = north ? 0u : ny - 1u;
            uint C = rr * nx + c;
            uint pos = north ? a9_epos_n(c, nx) : a9_epos_s(c, nx);
            uint kind = ekind[pos];
            if (kind != A9_CLOSED && ok[C] != 0) {
                real eta_in = z[C];
                if (ny >= 2u) {
                    uint I = north ? C + nx : C - nx;
                    if (ok[I] != 0) {
                        eta_in = z[I] + h[I];
                    }
                }
                real level = kind == A9_LEVEL ? a9_series(ser_ab, eser[pos], st[S_TMID]) : RL(0.0);
                real qo = north ? -qy[f] : qy[f];
                uint xf = rr * (nx + 1u) + c;
                real qp = (qx[xf] + qx[xf + 1u]) * RL(0.5);
                real out = a9_edge(kind, level, h[C], z[C], eta_in, qo, qp, nm[C] * nm[C], dt, p);
                qn = north ? -out : out;
            }
        }
        qyn[f] = qn;
    }
}

kernel void k_scale(A9_ARGS) {
    if (!a9_stepping(st, p)) {
        return;
    }
    if (gid.x >= p.wc || gid.y >= p.wr) {
        return;
    }
    const uint nx = p.nx;
    const uint r = p.r0 + gid.y, c = p.c0 + gid.x;
    if (!a9_run(tile, r, c, p)) {
        return;
    }
    const uint C = r * nx + c;
    real f = RL(1.0);
    if (ok[C] != 0) {
        uint xw = r * (nx + 1u) + c;
        real qw = qxn[xw], qe = qxn[xw + 1u], qn = qyn[C], qs = qyn[C + nx];
        real out = ((a9_max(-qw, RL(0.0)) + a9_max(qe, RL(0.0))) + a9_max(-qn, RL(0.0))) +
                   a9_max(qs, RL(0.0));
        real dt = st[S_DT];
        real vout = dt * p.dx * out;
        real avail = h[C] * p.dx * p.dx + inq[C] + st[S_RDEPTH] * p.dx * p.dx;
        if (vout > avail) {
            f = avail / vout;
        }
    }
    fac[C] = f;
}

kernel void k_limit(A9_ARGS) {
    if (!a9_stepping(st, p)) {
        return;
    }
    const uint nx = p.nx, ny = p.ny;
    const uint r = p.r0 + gid.y, c = p.c0 + gid.x;
    const bool in_win = gid.x <= p.wc && gid.y <= p.wr;
    const bool go = in_win && a9_run(tile, r, c, p);
    real ein = RL(0.0), eout = RL(0.0);     // edge rates (m3/s) through this thread's faces
    if (go && gid.y < p.wr) {
        uint f = r * (nx + 1u) + c;
        real q = qxn[f];
        if (c == 0u) {
            if (q < RL(0.0)) {
                q *= fac[r * nx];
                eout += -q * p.dx;
            } else {
                ein += q * p.dx;
            }
        } else if (c == nx) {
            if (q > RL(0.0)) {
                q *= fac[r * nx + nx - 1u];
                eout += q * p.dx;
            } else {
                ein += -q * p.dx;
            }
        } else {
            q *= q > RL(0.0) ? fac[r * nx + c - 1u] : fac[r * nx + c];
        }
        qx[f] = q;
    }
    if (go && gid.x < p.wc) {
        uint f = r * nx + c;
        real q = qyn[f];
        if (r == 0u) {
            if (q < RL(0.0)) {
                q *= fac[c];
                eout += -q * p.dx;
            } else {
                ein += q * p.dx;
            }
        } else if (r == ny) {
            if (q > RL(0.0)) {
                q *= fac[(ny - 1u) * nx + c];
                eout += q * p.dx;
            } else {
                ein += -q * p.dx;
            }
        } else {
            q *= q > RL(0.0) ? fac[(r - 1u) * nx + c] : fac[r * nx + c];
        }
        qy[f] = q;
    }
#if defined(A9_ROWS)
    if (ein != RL(0.0)) {                // only edge faces carry a total: no store elsewhere
        rows[gid.y * A9_RW + R_EIN] += ein;
    }
    if (eout != RL(0.0)) {
        rows[gid.y * A9_RW + R_EOUT] += eout;
    }
#else
    uint ui = uint(ein / A9_FIXQ + 0.5f), uo = uint(eout / A9_FIXQ + 0.5f);
    ui = simd_sum(ui);
    uo = simd_sum(uo);
    if (simd_is_first()) {
        if (ui != 0u) {
            atomic_fetch_add_explicit((device atomic_uint*)&ust[U_EIN], ui, memory_order_relaxed);
        }
        if (uo != 0u) {
            atomic_fetch_add_explicit((device atomic_uint*)&ust[U_EOUT], uo, memory_order_relaxed);
        }
    }
#endif
}

kernel void k_cont(A9_ARGS) {
    if (!a9_stepping(st, p)) {
        return;
    }
    if (gid.x >= p.wc || gid.y >= p.wr) {
        return;
    }
    const uint nx = p.nx;
    const uint r = p.r0 + gid.y, c = p.c0 + gid.x;
    const uint C = r * nx + c;
    if (ok[C] != 0 && a9_run(tile, r, c, p)) {
        uint xw = r * (nx + 1u) + c;
        real div = ((qx[xw + 1u] - qx[xw]) + qy[C + nx]) - qy[C];
        // no clamp yet: the limiter let the cell pass on this step's inflow and rain, which
        // k_src and k_post add next; k_post clamps (spec gap, see k_post)
        h[C] = h[C] - (st[S_DT] / p.dx) * div;
    }
}

// point inflows, in deck order (spec: Sources); one thread
kernel void k_src(A9_ARGS) {
    if (gid.x != 0u || gid.y != 0u || !a9_stepping(st, p)) {
        return;
    }
    real dt = st[S_DT], tm = st[S_TMID];
    real a = p.dx * p.dx;
    real vin = RL(0.0);
    for (uint s = 0u; s < p.n_src; ++s) {
        if (s_kind[s] != A9_QVAR) {
            continue;
        }
        uint C = s_cell[s];
        real dh = a9_series(ser_ab, s_ser[s], tm) * p.dx * dt / a;
        real held = a9_max(h[C], RL(0.0));
        if (dh < -held) {
            dh = -held;                  // a negative source cannot take more than the cell holds
        }
        h[C] = h[C] + dh;
        vin += dh * a;
        inq[C] = RL(0.0);
    }
    st[S_VIN] += vin;
}

// rainfall on every valid cell, then the clamp at 0 (spec: Dry cells, positivity and continuity).
// Spec gap, chose to clamp here rather than straight after continuity: the positivity limiter
// counts the step's point inflow and rain as the cell's water (spec: One step, item 5), so after
// continuity alone a breach cell can sit below 0 by up to that inflow; clamping before the inflow
// is added would throw it away. Clamped here, after inflow and rain, the clamp removes rounding
// only, as the spec intends, and what it adds is still reported (vol_clipped).
kernel void k_post(A9_ARGS) {
    if (!a9_stepping(st, p)) {
        return;
    }
    real clip = RL(0.0);
    if (gid.x < p.wc && gid.y < p.wr && a9_run(tile, p.r0 + gid.y, p.c0 + gid.x, p)) {
        const uint C = (p.r0 + gid.y) * p.nx + p.c0 + gid.x;
        if (ok[C] != 0) {
            real hn = h[C] + st[S_RDEPTH];
            if (hn < RL(0.0)) {
                clip = -hn * p.dx * p.dx;
                hn = RL(0.0);
            }
            h[C] = hn;
        }
    }
#if defined(A9_ROWS)
    if (clip != RL(0.0)) {
        rows[gid.y * A9_RW + R_CLIP] += clip;
    }
#else
    uint uc = uint(clip / A9_FIXV + 0.5f);
    uc = simd_sum(uc);
    if (simd_is_first() && uc != 0u) {
        atomic_fetch_add_explicit((device atomic_uint*)&ust[U_CLIP], uc, memory_order_relaxed);
    }
#endif
}

// point levels (spec: Point boundaries): the cell's surface is set to max(level, bed); one thread
kernel void k_lvl(A9_ARGS) {
    if (gid.x != 0u || gid.y != 0u || !a9_stepping(st, p)) {
        return;
    }
    real tm = st[S_TMID];
    real a = p.dx * p.dx;
    real vin = RL(0.0);
    for (uint s = 0u; s < p.n_src; ++s) {
        if (s_kind[s] != A9_PLEVEL) {
            continue;
        }
        uint C = s_cell[s];
        real hn = a9_max(a9_series(ser_ab, s_ser[s], tm) - z[C], RL(0.0));
        vin += (hn - h[C]) * a;
        h[C] = hn;
    }
    st[S_VIN] += vin;
}

// speed |q| / hf of one face, 0 when hf <= H_VEL (spec: Outputs, .maxVc)
inline real a9_speed(real q, real hf, constant Params& p) {
    return hf > p.h_vel ? fabs(q) / hf : RL(0.0);
}

// maxima, arrival and the wave speed of the new state (spec: Outputs and maxima, Time step)
kernel void k_obs(A9_ARGS) {
    if (p.mode == 0u && st[S_DT] <= RL(0.0)) {
        return;
    }
    const uint nx = p.nx, ny = p.ny;
    real s = RL(0.0);
    if (gid.x < p.wc && gid.y < p.wr &&
        (p.mode != 0u || a9_run(tile, p.r0 + gid.y, p.c0 + gid.x, p))) {
        const uint r = p.r0 + gid.y, c = p.c0 + gid.x;
        const uint C = r * nx + c;
        if (ok[C] != 0) {
            real hc = h[C], zc = z[C], etac = zc + hc;
            uint xw = r * (nx + 1u) + c;
            real hw = hc, he = hc, hn = hc, hs = hc;       // edge faces: the cell's own depth
            if (c > 0u) {
                uint W = C - 1u;
                hw = a9_max(z[W] + h[W], etac) - a9_max(z[W], zc);
            }
            if (c + 1u < nx) {
                uint E = C + 1u;
                he = a9_max(z[E] + h[E], etac) - a9_max(z[E], zc);
            }
            if (r > 0u) {
                uint N = C - nx;
                hn = a9_max(z[N] + h[N], etac) - a9_max(z[N], zc);
            }
            if (r + 1u < ny) {
                uint S = C + nx;
                hs = a9_max(z[S] + h[S], etac) - a9_max(z[S], zc);
            }
            real ux = a9_max(a9_speed(qx[xw], hw, p), a9_speed(qx[xw + 1u], he, p));
            real uy = a9_max(a9_speed(qy[C], hn, p), a9_speed(qy[C + nx], hs, p));
            real vel = sqrt(ux * ux + uy * uy);
            real t = p.t_base + st[S_T] + st[S_DT];
            if (hc > hmax[C]) {
                hmax[C] = hc;
                tmax[C] = t;
            }
            if (arr[C] < RL(0.0) && hc > p.arr_depth) {
                arr[C] = t;
            }
            if (vel > vmax[C]) {
                vmax[C] = vel;
            }
            real dv = hc * vel;
            if (dv > dvmax[C]) {
                dvmax[C] = dv;
            }
            if (hc > p.h_dry) {
                if (etac > emax[C]) {
                    emax[C] = etac;
                }
                s = sqrt(p.g * hc) + a9_max(ux, uy);
                // stamp the tile wet in the state seen here: index ust[U_NSTEP] + 1 after a
                // step, ust[U_NSTEP] at the t = 0 sample; stamps are index + 1
                uint stamp = ust[U_NSTEP] + (p.mode == 0u ? 2u : 1u);
                uint t = (r >> A9_TSH) * a9_tcols(p) + (c >> A9_TSH);
                if (tile[t] < stamp) {
                    tile[t] = stamp;     // every writer of this step writes the same stamp
                }
            }
        }
    }
#if defined(A9_ROWS)
    if (gid.x < p.wc && gid.y < p.wr && s > rows[gid.y * A9_RW + R_SMAX]) {
        rows[gid.y * A9_RW + R_SMAX] = s;
    }
#else
    real sm = simd_max(s);
    if (simd_is_first() && sm > RL(0.0)) {
        atomic_fetch_max_explicit((device atomic_uint*)&ust[U_SMAX], as_type<uint>(sm),
                                  memory_order_relaxed);
    }
#endif
}

kernel void k_end(A9_ARGS) {
    if (gid.x != 0u || gid.y != 0u) {
        return;
    }
    real ein = RL(0.0), eout = RL(0.0), clip = RL(0.0), smax = RL(0.0);
#if defined(A9_ROWS)
    for (uint y = 0u; y <= p.wr; ++y) {
        device real* rw = rows + y * A9_RW;
        ein += rw[R_EIN];
        eout += rw[R_EOUT];
        clip += rw[R_CLIP];
        smax = a9_max(smax, rw[R_SMAX]);
        rw[R_EIN] = RL(0.0);
        rw[R_EOUT] = RL(0.0);
        rw[R_CLIP] = RL(0.0);
        rw[R_SMAX] = RL(0.0);
    }
#else
    ein = (real)(ust[U_EIN]) * A9_FIXQ;
    eout = (real)(ust[U_EOUT]) * A9_FIXQ;
    clip = (real)(ust[U_CLIP]) * A9_FIXV;
    smax = as_type<float>(ust[U_SMAX]);
    ust[U_EIN] = 0u;
    ust[U_EOUT] = 0u;
    ust[U_CLIP] = 0u;
    ust[U_SMAX] = 0u;
#endif
    if (p.mode != 0u) {
        st[S_SMAX] = smax;               // the t = 0 sample
        return;
    }
    real dt = st[S_DT];
    if (dt <= RL(0.0)) {
        return;
    }
    st[S_SMAX] = smax;
    ust[U_NSTEP] = ust[U_NSTEP] + 1u;
    st[S_T] = st[S_T] + dt;
    st[S_STEPS] = st[S_STEPS] + RL(1.0);
    st[S_MINDT] = st[S_STEPS] > RL(1.0) ? a9_min(st[S_MINDT], dt) : dt;
    st[S_LASTDT] = dt;
    st[S_VIN] += ein * dt;
    st[S_VOUT] += eout * dt;
    st[S_CLIP] += clip;
    st[S_RAIN] += st[S_RDEPTH];
    st[S_QIN] = st[S_QSRC] + ein;
    st[S_QOUT] = eout;
    if (st[S_LAST] != RL(0.0)) {
        st[S_DONE] = RL(1.0);
    }
}
