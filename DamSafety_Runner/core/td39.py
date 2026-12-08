"""3.146.0: checks from HEC Training Document 39, "Using HEC-RAS for Dam Break Studies"
(USACE HEC, August 2014).

level_pool_error  Fread (2006), TD-39 Figure 1: the error in the rising limb / peak of the
                  outflow hydrograph from routing a reservoir as a level pool instead of with
                  full dynamic (unsteady) routing, from three dimensionless numbers:
                      sigma_l = Dr / Lr               (average depth / pool length)
                      sigma_v = hydrograph volume / reservoir volume
                      sigma_t = Lr / (3600 Tr sqrt(g Dr))   (Tr = time of rise, hours; ft, s)
                  The chart's curves (sigma_l 0.0004, 0.002, 0.004; sigma_v 0.1 and 0.8 at
                  0.0004, where they spread) are read off the figure every 0.1 of sigma_t and
                  interpolated (log sigma_l, linear sigma_v and sigma_t). Outside the chart the
                  value is held at its edge and said so. A screening estimate, as the chart is.

Plain Python; nothing here imports QGIS.
"""
import math

G_FT = 32.174

SIGMA_T = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)
# E_q (%) read off TD-39 Figure 1
CURVES = {
    0.0004: {0.1: (0.0, 7.0, 12.0, 16.0, 20.0, 24.0, 28.0, 32.5, 37.0, 41.0, 45.0),
             0.8: (0.0, 6.0, 10.0, 12.5, 15.0, 17.0, 19.5, 22.0, 24.5, 27.0, 30.0)},
    0.002: {0.1: (0.0, 5.0, 5.5, 7.0, 8.5, 10.0, 11.5, 13.5, 15.5, 17.5, 20.0)},
    0.004: {0.1: (0.0, 4.5, 5.0, 5.5, 6.5, 8.0, 9.5, 11.0, 12.5, 14.0, 16.0)},
}
SIGMA_L = (0.0004, 0.002, 0.004)
SIGMA_V = (0.1, 0.8)


def _interp(x, xs, ys):
    if x <= xs[0]:
        return ys[0]
    for i in range(1, len(xs)):
        if x <= xs[i]:
            f = (x - xs[i - 1]) / (xs[i] - xs[i - 1])
            return ys[i - 1] + f * (ys[i] - ys[i - 1])
    return ys[-1]


def _curve(sl, sv):
    c = CURVES[sl]
    if len(c) == 1:
        return c[0.1]
    lo, hi = c[0.1], c[0.8]
    f = min(max((sv - 0.1) / 0.7, 0.0), 1.0)
    return tuple(a + f * (b - a) for a, b in zip(lo, hi))


def level_pool_error(dr_ft, lr_ft, tr_hr, sigma_v):
    """Fread's level-pool routing error (TD-39 Figure 1). Returns a dict: eq_pct (%),
    sigma_l, sigma_v, sigma_t and 'outside' (list of what was held at the chart's edge), or
    None when an input is missing or not positive."""
    try:
        dr, lr, tr, sv = float(dr_ft), float(lr_ft), float(tr_hr), float(sigma_v)
    except (TypeError, ValueError):
        return None
    if not (dr > 0 and lr > 0 and tr > 0 and sv > 0):
        return None
    sl = dr / lr
    st = lr / (3600.0 * tr * math.sqrt(G_FT * dr))
    outside = []
    if st > 1.0:
        outside.append("sigma_t {:.2f} > 1 (held at 1: the error is larger)".format(st))
    if sl < SIGMA_L[0]:
        outside.append("sigma_l {:.5f} < 0.0004 (held at 0.0004: the error is larger)".format(sl))
    if sl > SIGMA_L[-1]:
        outside.append("sigma_l {:.4f} > 0.004 (held at 0.004: the error is smaller)".format(sl))
    if not SIGMA_V[0] <= sv <= SIGMA_V[1]:
        outside.append("sigma_v {:.2f} outside 0.1-0.8 (held at the edge)".format(sv))
    stc = min(st, 1.0)
    slc = min(max(sl, SIGMA_L[0]), SIGMA_L[-1])
    ys = [_interp(stc, SIGMA_T, _curve(s, sv)) for s in SIGMA_L]
    eq = _interp(math.log10(slc), [math.log10(s) for s in SIGMA_L], ys)
    return {"eq_pct": round(eq, 1), "sigma_l": round(sl, 6), "sigma_v": round(sv, 3),
            "sigma_t": round(st, 3), "outside": outside,
            "inputs": {"dr_ft": round(dr, 2), "lr_ft": round(lr, 1), "tr_hr": round(tr, 3)}}


def level_pool_text(r):
    """One line for a report."""
    if not r:
        return "not computed (pool length, depth or time of rise missing)"
    t = ("about {eq_pct:g} % on the rising limb / peak (sigma_l {sigma_l:g}, sigma_v "
         "{sigma_v:g}, sigma_t {sigma_t:g})".format(**r))
    if r["outside"]:
        t += "; outside the chart: " + "; ".join(r["outside"])
    return t


# 3.146.0, TD-39 "Manning's n Values Immediately below Dam": the breach flood carries sediment
# and debris and is very turbulent, which raises the water surface; a reasonable approach is
# double the normal n directly below the dam, back to normal where that recedes.
NEAR_DAM_N_FULL_FT = 1000.0
NEAR_DAM_N_END_FT = 5280.0


def near_dam_factor(dist_ft, factor, full_ft=NEAR_DAM_N_FULL_FT, end_ft=NEAR_DAM_N_END_FT):
    """The n multiplier at distances (ft) from the dam: `factor` out to full_ft, then straight
    down to 1 at end_ft, 1 beyond."""
    import numpy as np
    d = np.asarray(dist_ft, float)
    f = float(factor)
    if f == 1.0:
        return np.ones_like(d)
    full, end = float(full_ft), max(float(end_ft), float(full_ft) + 1e-6)
    t = np.clip((d - full) / (end - full), 0.0, 1.0)
    return f + (1.0 - f) * t


def near_dam_manning(like, base, dam_xy, factor, full_ft=NEAR_DAM_N_FULL_FT,
                     end_ft=NEAR_DAM_N_END_FT, m_per_unit=1.0):
    """A Manning grid on `like` (core.grid.Grid): `base` (a Grid of n on the same cells, or a
    number) times near_dam_factor of each cell's distance from dam_xy. m_per_unit is the grid
    CRS's metres per unit."""
    import numpy as np
    from .units import FT
    xs, ys = np.meshgrid(like.x_centers(), like.y_centers())
    dist_ft = np.hypot(xs - float(dam_xy[0]), ys - float(dam_xy[1])) * float(m_per_unit) / FT
    mult = near_dam_factor(dist_ft, factor, full_ft, end_ft)
    if hasattr(base, "data"):
        data = np.where(base.valid(), base.data * mult, base.data)
        return base.like(data)
    return like.like(np.full(like.data.shape, float(base)) * mult)
