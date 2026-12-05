"""The sub-grid tables and solvers on a rectangular channel (RESEARCH).

The sub-grid FV tables (subgrid.py) and solvers (subfv_ref.py local-inertial, subfv_hllc_ref.py
HLLC) resolve whatever channel the fine DEM holds. On a rectangular channel (Boann 8.6.0: these
checks used to lean on the retired sub-grid-channel engine's reference; they now stand alone):

  - STORAGE is the rectangular closed form exactly, below AND above bank (below bank
    V = w*dx*depth; above bank V = w*dx*D + dx^2*(stage above bank)), to machine precision;
  - a wide prismatic channel reaches the SAME steady in-channel depth with the local-inertial and
    the HLLC sub-grid solvers (two schemes on the same tables), and both sit near the Manning
    normal depth of the channel alone.

Run standalone:  PYTHONPATH=. python3 DamSafety_Runner/tests/test_subgrid_rect_channel.py
"""
import numpy as np

from nd_breach_runner.tests.registry import test
from nd_breach_runner.core.metalflood import subgrid as sg
from nd_breach_runner.core.metalflood import subfv_ref as sv
from nd_breach_runner.core.metalflood import subfv_hllc_ref as hv


def _rect_channel_cell(dx, r, chan_rows, D, zf, n):
    """One coarse cell whose fine DEM is a rectangular channel: chan_rows sub-rows D below the
    floodplain zf. Returns (tables, w)."""
    dem = np.full((r, r), float(zf))
    lo = (r - chan_rows) // 2
    dem[lo:lo + chan_rows, :] = zf - D
    t = sg.build_from_fine(dem, np.full((r, r), float(n)), dx, r)
    return t, chan_rows * dx / r


@test
def subgrid_storage_matches_rect_closed_form():
    """A rectangular-channel sub-grid cell has the closed-form stage->volume curve, below and above bank."""
    dx, r, chan_rows, D, zf, n = 20.0, 8, 4, 3.0, 100.0, 0.03
    t, w = _rect_channel_cell(dx, r, chan_rows, D, zf, n)
    worst = 0.0
    for level in [zf - D + 0.05, zf - D + 1.0, zf - 2.0, zf - 0.02, zf, zf + 0.5, zf + 2.0]:
        v_sub = sg.cell_volume(np.array([[level]]), t.s, t.asub)[0, 0]
        bed = zf - D
        closed = (w * dx * max(level - bed, 0.0) if level <= zf
                  else w * dx * D + dx * dx * (level - zf))
        worst = max(worst, abs(v_sub - closed))
    assert worst < 1e-9, "sub-grid storage vs the closed form off by {:.3e} m3".format(worst)


def _subfv_channel_depth(cls, nx, dx, r, chan_rows, D, n, S0, Q, steps):
    """Steady mid-reach in-channel depth of a prismatic rectangular channel run with a sub-grid solver."""
    lo = (r - chan_rows) // 2
    dem = np.zeros((r, nx * r))
    for j in range(nx):
        base = 100.0 - S0 * dx * j
        dem[:, j * r:(j + 1) * r] = base
        dem[lo:lo + chan_rows, j * r:(j + 1) * r] = base - D
    t = sg.build_from_fine(dem, np.full((r, nx * r), n), dx, r)
    free = hv.FREE_E if cls is hv.SubFVHLLCRef else sv.FREE_E
    fv = cls(t, free_mask=free)
    src = np.zeros((t.ny, t.nx))
    src[0, 0] = Q
    for _ in range(steps):
        if cls is hv.SubFVHLLCRef:
            dt = 0.3 * dx / fv.max_wave_speed()
        else:
            dt = 0.4 * dx / np.sqrt(sg.G * fv.max_depth())
        fv.step(dt, src=src)
    jmid = nx // 2
    return float(fv.eta[0, jmid] - t.zbed[0, jmid])


def _manning_normal_depth(w, n, S0, Q):
    """Normal depth of a rectangular channel of width w carrying Q, hydraulic radius = depth (the
    sub-grid per-sub-column form), by bisection."""
    lo, hi = 1e-6, 50.0
    for _ in range(200):
        h = 0.5 * (lo + hi)
        if w * h ** (5.0 / 3.0) * np.sqrt(S0) / n < Q:
            lo = h
        else:
            hi = h
    return 0.5 * (lo + hi)


@test
def subgrid_channel_solvers_agree_on_steady_depth():
    """A wide rectangular channel reaches the same steady in-channel depth with the local-inertial
    and the HLLC sub-grid solvers, and both are near the channel's Manning normal depth."""
    nx, dx, r, chan_rows, D, n, S0, Q = 50, 20.0, 8, 6, 3.0, 0.035, 0.002, 5.0
    w = chan_rows * dx / r
    d_acc = _subfv_channel_depth(sv.SubFVRef, nx, dx, r, chan_rows, D, n, S0, Q, 7000)
    d_fv = _subfv_channel_depth(hv.SubFVHLLCRef, nx, dx, r, chan_rows, D, n, S0, Q, 9000)
    d_n = _manning_normal_depth(w, n, S0, Q)
    print("  local inertial {:.4f} m, HLLC {:.4f} m, Manning normal {:.4f} m".format(d_acc, d_fv, d_n))
    # 2026-12-04: local inertial 0.4465 m = normal depth to 4 dp; HLLC 0.4371 m (2.1% low, its
    # wave-speed flux on a coarse face). Boann 8.9.0: the exact implicit friction settles the HLLC at
    # 0.4304 m (3.6% low). The old semi-implicit cf = 1 + a over-damped and had been hiding part of the
    # sub-grid HLLC's own shallow bias (test_subgrid_hllc's analytic normal depth: +0.2% before, -1.1%
    # now), so the 4% bands below have less headroom, not a looser scheme.
    assert abs(d_acc - d_n) / d_n < 0.005, (d_acc, d_n)
    assert abs(d_fv - d_n) / d_n < 0.04, (d_fv, d_n)
    assert abs(d_acc - d_fv) / d_acc < 0.04, (d_acc, d_fv)


def _main():
    fns = [subgrid_storage_matches_rect_closed_form, subgrid_channel_solvers_agree_on_steady_depth]
    import traceback
    f = 0
    for fn in fns:
        try:
            fn()
            print("ok   ", fn.__name__)
        except Exception:
            f += 1
            print("FAIL ", fn.__name__)
            traceback.print_exc()
    print("\n{} tests, {} failed".format(len(fns), f))
    return 1 if f else 0


if __name__ == "__main__":
    import sys
    sys.exit(_main())
