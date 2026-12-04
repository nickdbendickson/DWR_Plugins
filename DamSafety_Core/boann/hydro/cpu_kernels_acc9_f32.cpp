// CPU build of kernels_acc9.metal (float32: the GPU's arithmetic on the CPU, for tests).
// Each kernel is called once per "thread" in the order a GPU runs the dispatches of one step;
// rows of a dispatch are spread over the cores with OpenMP (mf_shim.h). Every total the kernels
// make is summed per row and then in row order (kernels_acc9.metal, k_end), so the result is the
// same bit for bit on any number of cores. backends.CpuBackend compiles this file at first use.
#include <algorithm>
#include "mf_shim.h"
#include "kernels_acc9.metal"

template <void (*K)(const float*, const float*, const uchar*, float*, float*, float*, float*, float*, float*, float*, float*, float*, float*, float*, float*, float*, const uint*, const uint*, const uint*, const float*, const uint*, const uint*, float*, uint*, float*, const Params&, uint2)>
static void a9_dispatch(void** b, const Params& p, uint w, uint hgt) {
    MF_PAR_FOR
    for (uint y = 0; y < hgt; ++y) {
        for (uint x = 0; x < w; ++x) {
            uint2 g = {x, y};
            K((const float*)b[0], (const float*)b[1], (const uchar*)b[2], (float*)b[3], (float*)b[4], (float*)b[5], (float*)b[6], (float*)b[7], (float*)b[8], (float*)b[9], (float*)b[10], (float*)b[11], (float*)b[12], (float*)b[13], (float*)b[14], (float*)b[15], (const uint*)b[16], (const uint*)b[17], (const uint*)b[18], (const float*)b[19], (const uint*)b[20], (const uint*)b[21], (float*)b[22], (uint*)b[23], (float*)b[24], p, g);
        }
    }
}

extern "C" {

int mf_abi_version(void) { return 1; }

int mf_params_size(void) { return (int)sizeof(Params); }

int a9_real_size(void) { return (int)sizeof(real); }

// n steps of the plan in backends.acc9_plan (mode 0), or the t = 0 sample (mode 1)
int mf_run_batch(void** b, const Params* pp, int nsteps) {
    const Params& p = *pp;
    if (p.mode != 0u) {
        a9_dispatch<k_obs>(b, p, p.wc, p.wr);
        a9_dispatch<k_end>(b, p, 1, 1);
        return 0;
    }
    for (int s = 0; s < nsteps; ++s) {
        a9_dispatch<k_begin>(b, p, 1, 1);
        a9_dispatch<k_faces>(b, p, p.wc + 1, p.wr + 1);
        a9_dispatch<k_scale>(b, p, p.wc, p.wr);
        a9_dispatch<k_limit>(b, p, p.wc + 1, p.wr + 1);
        a9_dispatch<k_cont>(b, p, p.wc, p.wr);
        a9_dispatch<k_src>(b, p, 1, 1);
        a9_dispatch<k_post>(b, p, p.wc, p.wr);
        a9_dispatch<k_lvl>(b, p, 1, 1);
        a9_dispatch<k_obs>(b, p, p.wc, p.wr);
        a9_dispatch<k_end>(b, p, 1, 1);
    }
    return 0;
}
}
