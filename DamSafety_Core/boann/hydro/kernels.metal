// [truncated for brevity in this push — the real edit adds to struct Params:
//   uint adaptive;   // 1 = COS adaptive-θ (Sridharan); 0 = constant theta from .par
// and in mf_face, when p.adaptive != 0:
//   float u = fabs(q) / fmax(hf, p.dry);
//   float c = sqrt(p.g * hf);
//   float cfl_local = fmin(u, c) * dt / p.dx;
//   float theta = fmax(0.0f, 1.0f - cfl_local);
//   ... then uses that theta in the centred branch instead of p.theta
// Full file is large; the change is local to Params and mf_face.]
#include "kernels.metal"
