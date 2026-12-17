"""Boann thalweg channels (Boann 14.16.0): channel_dem thalweg (per-vertex inverts in the channel
file, DamSafety_Core/boann/hydro/channel.py), the lower-bed corner cell and the corner-only joins
between separate lines, and the 4-connected thalweg builder (DamSafety_Core/boann/grid/thalweg.py,
boann prep channels):

the channel file carries inverts as a third coordinate, an inverts list or text xyz / xyzw
lines; channel_dem thalweg puts each channel cell's bed at min(z, invert) with the bank at the
DEM (D = z - bed) whatever its plan share (a 0.95 cell is lowered all the way, where mean lowers
it D (1 - w)), keeps w and the face widths, takes the lowest invert at a junction and never
raises the ground; mean and invert decks ignore the inverts (bit for bit); a corner step goes
through the side cell with the lower bed and two lines meeting only at a corner are joined
through one; an ACC run with channel_dem thalweg, a culvert and a breakline keeps its mass, has
no NaN and runs its front faster than mean (float64 and float32); the builder traces a
4-connected chain on a synthetic incised 1 m DEM with 1 m-minimum inverts and the channel's own
half-depth width."""
import glob
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import channel as chn
from nd_breach_runner.core.metalflood import engine_acc9 as e9
from nd_breach_runner.core.metalflood.cases import read_asc
from nd_breach_runner.core.metalflood.culvert_cases import _asc
from nd_breach_runner.tests.registry import Skip, test


def _quiet(*_a, **_k):
    pass


def _fc(path, feats):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f)


def _feat(coords, **props):
    return {"type": "Feature", "properties": props,
            "geometry": {"type": "LineString", "coordinates": [list(c) for c in coords]}}


def _face_graph_connected(ch, a, b):
    """True when cells a and b are joined through channel faces (wx / wy > 0)."""
    ny, nx = ch.w.shape
    seen, todo = {a}, [a]
    while todo:
        r, c = todo.pop()
        if (r, c) == b:
            return True
        for rr, cc, open_ in ((r, c + 1, c + 1 < nx and ch.wx[r, c + 1] > 0),
                              (r, c - 1, c > 0 and ch.wx[r, c] > 0),
                              (r + 1, c, r + 1 < ny and ch.wy[r + 1, c] > 0),
                              (r - 1, c, r > 0 and ch.wy[r, c] > 0)):
            if open_ and (rr, cc) not in seen:
                seen.add((rr, cc))
                todo.append((rr, cc))
    return False


@test
def boann_thalweg_reads_inverts_and_widths():
    d = tempfile.mkdtemp(prefix="thw_")
    try:
        p = os.path.join(d, "a.geojson")
        _fc(p, [_feat([(0, 5, -1.0), (50, 5, -2.0)], name="z3", width=4.0),            # Z
                _feat([(0, 15, 9.0), (50, 15, 9.0)], name="list", width=4.0,          # list wins
                      inverts=[-0.5, -0.7], widths=[3.0, 5.0]),
                _feat([(0, 25), (50, 25)], name="plain", width=4.0, depth=0.6)])
        ls = chn.read_lines(p)
        assert [ln.name for ln in ls] == ["z3", "list", "plain"]
        assert np.allclose(ls[0].inverts, [-1.0, -2.0]) and ls[0].depth is None
        assert np.allclose(ls[1].inverts, [-0.5, -0.7]) and np.allclose(ls[1].widths, [3, 5])
        assert ls[2].inverts is None and ls[2].widths is None and ls[2].depth == 0.6
        assert ls[0].xy.shape == (2, 2)
        t = os.path.join(d, "a.txt")
        with open(t, "w") as f:
            f.write("a 4 - xyz 0 5 -1 50 5 -2\nb - - xyzw 0 5 -1 3 50 5 -2 5\nc 4 0.6 0 5 50 5\n")
        ls = chn.read_lines(t)
        assert np.allclose(ls[0].inverts, [-1, -2]) and ls[0].width == 4.0
        assert np.allclose(ls[1].widths, [3, 5]) and ls[1].width == 4.0     # the median
        assert ls[2].inverts is None
        for bad in ([_feat([(0, 5), (50, 5)], name="n", width=4.0, inverts=[1.0])],
                    [_feat([(0, 5), (50, 5)], name="n", width=4.0, inverts=[1.0, "x"])],
                    [_feat([(0, 5), (50, 5)], name="n", width=4.0, depth=0.5,
                           widths=[1.0, -1.0])]):
            _fc(p, bad)
            try:
                chn.read_lines(p)
                raise AssertionError("read a bad file")
            except chn.ChannelError:
                pass
        # thalweg needs inverts on every line; mean / invert need a depth
        _fc(p, [_feat([(0, 5), (50, 5)], name="n", width=4.0, depth=0.5)])
        try:
            chn.place(chn.read_lines(p), 5, 3, 10.0, 0.0, 30.0, mode="thalweg",
                      z=np.zeros((3, 5)))
            raise AssertionError("thalweg ran a line without inverts")
        except chn.ChannelError as e:
            assert "no inverts" in str(e)
        _fc(p, [_feat([(0, 5, -1), (50, 5, -1)], name="n", width=4.0)])
        try:
            chn.place(chn.read_lines(p), 5, 3, 10.0, 0.0, 30.0, mode="mean")
            raise AssertionError("mean ran a line without a depth")
        except chn.ChannelError as e:
            assert "no depth" in str(e)
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_thalweg_lowers_wide_channels_to_the_invert():
    """w 0.95 (a 9.5 m line in 10 m cells, at the cap) and w 0.9: thalweg bed = invert, D = z -
    invert; mean lifts it to z - D (1 - w). w and the face widths are the same in both."""
    nx, ny, dx = 12, 3, 10.0
    z = np.zeros((ny, nx))
    z[:, 6:] = 0.3
    out = {}
    for W in (9.5, 9.0):
        ln = chn.Line("w", [(0.0, 15.0), (125.0, 15.0)], W, 1.5,
                      inverts=np.array([-1.5, -1.5]))
        th = chn.place([ln], nx, ny, dx, 0.0, 30.0, mode="thalweg", z=z)
        mn = chn.place([ln], nx, ny, dx, 0.0, 30.0, mode="mean")
        assert np.array_equal(th.w, mn.w) and np.array_equal(th.wx, mn.wx)
        assert np.array_equal(th.wy, mn.wy)
        bt, bm = chn.inverts(z, th), chn.inverts(z, mn)
        assert np.allclose(bt[1], -1.5), bt[1]
        assert np.allclose(th.d[1], z[1] + 1.5) and np.all(th.d[[0, 2]] == 0.0)
        assert np.allclose(bm[1], z[1] - 1.5 * (1.0 - th.w[1]))
        assert np.array_equal(bt[[0, 2]], z[[0, 2]])
        out[W] = (bm[1, 0], bt[1, 0])
    assert abs(out[9.5][0] - (-1.5 * 0.05)) < 1e-12 and abs(out[9.0][0] - (-0.15)) < 1e-12


@test
def boann_thalweg_junction_lowest_invert_and_no_raise():
    nx, ny, dx = 9, 9, 10.0
    z = np.zeros((ny, nx))
    a = chn.Line("ew", [(0.0, 45.0), (95.0, 45.0)], 4.0, None, inverts=np.array([-0.5, -0.5]))
    b = chn.Line("ns", [(45.0, 0.0), (45.0, 95.0)], 4.0, None, inverts=np.array([-0.8, -0.8]))
    ch = chn.place([a, b], nx, ny, dx, 0.0, 90.0, mode="thalweg", z=z)
    bed = chn.inverts(z, ch)
    assert abs(bed[4, 4] + 0.8) < 1e-12 and abs(bed[4, 0] + 0.5) < 1e-12
    assert abs(bed[0, 4] + 0.8) < 1e-12 and abs(bed[8, 4] + 0.8) < 1e-12
    # an invert above the DEM leaves the ground where it is (D 0), with a note
    hi = chn.Line("hi", [(0.0, 5.0), (95.0, 5.0)], 4.0, None, inverts=np.array([0.3, -0.2]))
    ch = chn.place([hi], nx, ny, dx, 0.0, 90.0, mode="thalweg", z=z)
    bed = chn.inverts(z, ch)
    assert np.all(bed <= z) and bed[8, 0] == 0.0 and bed[8, 8] < 0.0
    assert ch.d[8, 0] == 0.0 and any("never raises" in n for n in ch.notes)
    # a vertex's invert sits in its cell exactly; the linear invert between vertices
    ln = chn.Line("v", [(5.0, 45.0), (45.0, 45.0), (85.0, 45.0)], 4.0, None,
                  inverts=np.array([-0.1, -0.9, -0.3]))
    bed = chn.inverts(z, chn.place([ln], nx, ny, dx, 0.0, 90.0, mode="thalweg", z=z))
    assert abs(bed[4, 0] + 0.1) < 1e-12 and abs(bed[4, 4] + 0.9) < 1e-12
    assert abs(bed[4, 8] + 0.3) < 1e-12 and -0.9 < bed[4, 2] < -0.1
    # an invert far below the DEM (units or datum) stops
    deep = chn.Line("deep", [(0.0, 5.0), (95.0, 5.0)], 4.0, None,
                    inverts=np.array([-30.0, -30.0]))
    try:
        chn.place([deep], nx, ny, dx, 0.0, 90.0, mode="thalweg", z=z)
        raise AssertionError("a 30 m cut was taken")
    except chn.ChannelError as e:
        assert "below the DEM" in str(e)


@test
def boann_thalweg_corner_step_takes_the_lower_side_cell():
    nx, ny, dx = 3, 3, 10.0
    z = np.zeros((ny, nx))
    z[1, 0] = -0.4                       # the side cell walk()'s tie rule does not take
    xy = [(5.0, 25.0), (15.0, 15.0)]    # through the corner (10, 20) exactly
    seq = [(r, c) for r, c, _ in chn.walk(np.array(xy), nx, ny, dx, 0.0, 30.0)]
    assert seq == [(0, 0), (0, 1), (1, 1)], seq
    ln = chn.Line("d", xy, 2.0, None, inverts=np.array([-1.0, -1.0]))
    th = chn.place([ln], nx, ny, dx, 0.0, 30.0, mode="thalweg", z=z)
    assert th.w[1, 0] > 0.0 and th.w[0, 1] == 0.0, th.w
    assert _face_graph_connected(th, (0, 0), (1, 1))
    mn = chn.place([chn.Line("d", xy, 2.0, 1.0)], nx, ny, dx, 0.0, 30.0, mode="mean")
    assert mn.w[0, 1] > 0.0 and mn.w[1, 0] == 0.0     # mean keeps walk()'s cell (bit for bit)
    # a long staircase on a random DEM: every corner cell is the lower of the two
    rng = np.random.default_rng(7)
    nx = ny = 30
    z = rng.normal(0.0, 0.3, (ny, nx))
    # an 8-connected route through cell centres (a flood path): a corner at every diagonal step
    rc = [(0, 0)]
    while rc[-1] != (29, 29):
        r, c = rc[-1]
        rc.append((r + 1, c + 1) if rng.random() < 0.6 else ((r + 1, c) if r < 29 and
                                                            rng.random() < 0.5 else
                                                            (r, min(c + 1, 29))))
        if rc[-1][0] > 29 or rc[-1][1] > 29:
            rc[-1] = (min(rc[-1][0], 29), min(rc[-1][1], 29))
    xy = np.array([((c + 0.5) * dx, 300.0 - (r + 0.5) * dx) for r, c in rc])
    ln = chn.Line("s", xy, 3.0, None, inverts=np.full(len(xy), -2.0))
    th = chn.place([ln], nx, ny, dx, 0.0, 300.0, mode="thalweg", z=z)
    seq = chn._walk(xy, nx, ny, dx, 0.0, 300.0, inv=ln.inverts,
                    pick=lambda cand, xm, ym: min(cand, key=lambda q: z[q]))
    ncorner = 0
    for k in range(1, len(seq) - 1):
        if seq[k][2] == 0.0:            # an inserted corner cell
            a, b = seq[k - 1], seq[k + 1]
            other = (a[0], b[1]) if (seq[k][0], seq[k][1]) == (b[0], a[1]) else (b[0], a[1])
            assert z[seq[k][0], seq[k][1]] <= z[other]
            assert th.w[seq[k][0], seq[k][1]] > 0.0
            ncorner += 1
    assert ncorner > 5, ncorner
    lab = list(zip(*np.nonzero(th.w)))
    assert _face_graph_connected(th, lab[0], lab[-1])


@test
def boann_thalweg_joins_lines_meeting_only_at_a_corner():
    nx, ny, dx = 8, 8, 10.0
    z = np.zeros((ny, nx))
    z[3, 4] = -0.2                       # the lower side cell of the (3, 3) / (4, 4) corner
    a = chn.Line("a", [(5.0, 45.0), (38.0, 45.0)], 3.0, 0.5, inverts=np.array([-1.0, -1.1]))
    # a ends in cell (3, 3); b starts in cell (4, 4): they meet only at a corner
    b = chn.Line("b", [(42.0, 35.0), (42.0, 5.0)], 3.0, 0.5, inverts=np.array([-1.3, -1.6]))
    mn = chn.place([a, b], nx, ny, dx, 0.0, 80.0, mode="mean")
    ea, sb = (3, 3), (4, 4)
    assert mn.w[ea] > 0 and mn.w[sb] > 0 and mn.w[3, 4] == 0 and mn.w[4, 3] == 0
    assert not _face_graph_connected(mn, ea, sb)
    th = chn.place([a, b], nx, ny, dx, 0.0, 80.0, mode="thalweg", z=z)
    assert th.w[3, 4] > 0.0 and th.w[4, 3] == 0.0, th.w
    assert _face_graph_connected(th, ea, sb)
    bed = chn.inverts(z, th)
    assert abs(bed[3, 4] - min(bed[ea], bed[sb])) < 1e-12
    assert any("joined" in n for n in th.notes)
    # off (channel_join 0), or ends further apart than the join distance: not joined
    th0 = chn.place([a, b], nx, ny, dx, 0.0, 80.0, mode="thalweg", z=z, join=0.0)
    assert th0.w[3, 4] == 0.0 and not _face_graph_connected(th0, ea, sb)
    th1 = chn.place([a, b], nx, ny, dx, 0.0, 80.0, mode="thalweg", z=z, join=3.0)
    assert th1.w[3, 4] == 0.0
    # already 4-connected through a side cell: nothing added
    c = chn.Line("c", [(45.0, 45.0), (45.0, 5.0)], 3.0, 0.5, inverts=np.array([-1.3, -1.6]))
    thc = chn.place([a, c], nx, ny, dx, 0.0, 80.0, mode="thalweg", z=z)
    assert not any("joined" in n for n in thc.notes)


@test
def boann_thalweg_mean_and_invert_decks_ignore_inverts_bit_for_bit():
    rng = np.random.default_rng(11)
    nx, ny, dx = 40, 30, 10.0
    z = rng.normal(0.0, 1.0, (ny, nx))
    plain, withz = [], []
    for k in range(12):
        xy = np.cumsum(rng.normal(0, 40, (5, 2)), 0) + [200, 150]
        w, dd = float(rng.uniform(1, 9)), float(rng.uniform(0.2, 2))
        plain.append(chn.Line("l%d" % k, xy, w, dd))
        withz.append(chn.Line("l%d" % k, xy, w, dd, inverts=rng.normal(-1, 0.3, 5)))
    for mode in ("mean", "invert"):
        a = chn.place(plain, nx, ny, dx, 0.0, 300.0, mode=mode)
        b = chn.place(withz, nx, ny, dx, 0.0, 300.0, mode=mode)
        for k in ("w", "d", "wx", "wy"):
            assert getattr(a, k).tobytes() == getattr(b, k).tobytes(), (mode, k)
        assert chn.inverts(z, a).tobytes() == chn.inverts(z, b).tobytes()
        assert b.bed is None and any("does not read" in n for n in b.notes)
        assert not any("does not read" in n for n in a.notes)


# -- ACC runs ----------------------------------------------------------------------------------
NX, NY, DX = 48, 5, 10.0
ROW = 2
WALL = 24                 # the road column: a breakline across the ditch, a culvert beneath
BANK_D = 1.5              # the channel's cut below the mean ground
W_M = 9.0                 # w 0.9: mean lowers it only 0.15 m
Q_IN = 2.0                # m3/s: over mean's 0.15 m banks, inside thalweg's 1.5 m cut


def _run(d, mode, backend, sim=1800.0):
    """A 10 m plane (slope 0.001) with a 9 m x 1.5 m incised channel along row 2, Q_IN m3/s in
    at the west, a FREE east edge on row 2, a 3 m road breakline across column 24 with a 1.2 x
    1.5 m box culvert under it, inverts at the channel bed."""
    os.makedirs(d, exist_ok=True)
    x = (np.arange(NX) + 0.5) * DX
    zrow = 5.0 + 0.001 * (NX * DX - x)
    z = np.tile(zrow, (NY, 1))
    yc = (NY - ROW - 0.5) * DX
    inv = zrow - BANK_D
    _asc(os.path.join(d, "dem.asc"), z, DX)
    pts = [(x[0] - 5.0, yc, inv[0] + 0.001 * 5.0)] + [(xi, yc, iv) for xi, iv in zip(x, inv)] + \
        [(NX * DX + 5.0, yc, inv[-1] - 0.001 * 5.0)]
    feat = _feat(pts, name="thalweg", width=W_M, depth=BANK_D)
    if mode != "thalweg":
        feat["geometry"]["coordinates"] = [[p[0], p[1]] for p in pts]
    _fc(os.path.join(d, "ch.geojson"), [feat])
    xw = (WALL + 0.5) * DX
    _fc(os.path.join(d, "bl.geojson"), [_feat([(xw, -1.0), (xw, NY * DX + 1.0)], name="road",
                                              crest_z=float(zrow[WALL] + 3.0))])
    # the culvert at the channel invert, 1.5 m high: its soffit at the bank, above both beds
    iu, idn = float(inv[WALL - 2]), float(inv[WALL + 2])
    with open(os.path.join(d, "run.culvert"), "w") as f:
        f.write("c1 {:g} {:g} {:g} {:g} shape=box span=1.2 rise=1.5 inv_up={:g} inv_dn={:g} "
                "length=30 n=0.013\n".format((WALL - 1.5) * DX, yc, (WALL + 2.5) * DX, yc, iu,
                                             idn))
    with open(os.path.join(d, "run.bci"), "w") as f:
        f.write("P 5.0 {0:g} QVAR inflow\nE {0:g} {0:g} FREE\n".format(yc))
    with open(os.path.join(d, "run.bdy"), "w") as f:
        f.write("steady\ninflow\n2 seconds\n{0:.6f} 0\n{0:.6f} {1:d}\n".format(Q_IN / DX,
                                                                            int(sim) + 1))
    par = ["DEMfile dem.asc", "sim_time {:g}".format(sim), "saveint {:g}".format(sim / 3),
           "massint 30", "initial_tstep 1", "fpfric 0.04", "dirroot res", "resroot run",
           "bcifile run.bci", "bdyfile run.bdy", "culvertfile run.culvert",
           "breaklinefile bl.geojson", "channelfile ch.geojson", "channel_dem " + mode]
    p = os.path.join(d, "run.par")
    with open(p, "w") as f:
        f.write("\n".join(par) + "\n")
    msgs = []
    st = e9.run_par(p, backend=backend, log=lambda m: msgs.append(str(m)))
    wds = [read_asc(f) for f in sorted(glob.glob(os.path.join(d, "res", "run-*.wd")))]
    return st, wds, msgs


@test
def boann_thalweg_acc_run_with_culvert_and_breakline():
    out = {}
    for backend in ("cpu", "cpu32"):
        for mode in ("thalweg", "mean"):
            d = tempfile.mkdtemp(prefix="thr_")
            try:
                st, wds, msgs = _run(d, mode, backend)
            finally:
                shutil.rmtree(d, ignore_errors=True)
            for wd in wds:
                assert np.all(np.isfinite(wd)), (backend, mode)
            vin = st.get("inflow_m3", None)
            tol = 1e-6 if backend == "cpu" else 5e-2
            assert abs(st["mass_error_m3"]) < tol, (backend, mode, st["mass_error_m3"], vin)
            assert st.get("culverts"), (backend, mode)
            if mode == "thalweg":
                assert any("bed at its line's invert" in m for m in msgs), msgs
            # the front: the furthest channel cell with 1 cm of stage at 600 s (wds[0]: 0 s)
            wet = np.nonzero(wds[1][ROW] > 0.01)[0]
            out[(backend, mode)] = (int(wet.max()) if wet.size else -1,
                                    float(np.nanmax(wds[-1][[ROW - 1, ROW + 1]])))
    for backend in ("cpu", "cpu32"):
        ft, fm = out[(backend, "thalweg")][0], out[(backend, "mean")][0]
        assert ft > fm, (backend, out)                 # the incised channel runs the front faster
        # the water stays in the 1.5 m cut in thalweg; mean spreads it over the banks
        assert out[(backend, "thalweg")][1] < 1e-3 < 0.05 < out[(backend, "mean")][1], out
    assert out[("cpu", "thalweg")][0] == out[("cpu32", "thalweg")][0], out


# -- the builder (boann prep channels) -----------------------------------------------------------
def _incised(n=200, f=1.0, width=6.0, depth=2.0, path="diag"):
    """A 1 m DEM of a gently sloping plane with a rectangular channel (width x depth) along a
    diagonal or an S-bend centreline; returns (fine, coarse mean 10 m, bed elevation fn)."""
    yy, xx = np.mgrid[0:n, 0:n] + 0.5
    x, y = xx * f, (n - yy) * f                 # cell-centre coordinates (top row y = n)
    base = 100.0 + 0.002 * x
    if path == "diag":
        dist = np.abs((x - 10.0) - (n - 10.0 - y)) / np.sqrt(2.0)   # the line x + y = n
    else:
        cx = 100.0 + 40.0 * np.sin(2 * np.pi * y / 200.0)
        dist = np.abs(x - cx) * np.cos(np.arctan(40.0 * 2 * np.pi / 200.0 *
                                                 np.cos(2 * np.pi * y / 200.0)))
    fine = np.where(dist <= width / 2.0, base - depth, base)
    coarse = fine.reshape(n // 10, 10, n // 10, 10).mean(axis=(1, 3))
    return fine, coarse


def _thalweg_mod():
    from DamSafety_Core.boann.grid import thalweg as T
    return T


@test
def boann_thalweg_builder_traces_a_4_connected_chain():
    T = _thalweg_mod()
    n = 200
    for path, guide in (("diag", [(10.0, 190.0), (190.0, 10.0)]),
                        ("bend", [(100.0 + 40.0 * np.sin(2 * np.pi * yv / 200.0), yv)
                                  for yv in np.linspace(195.0, 5.0, 60)])):
        fine, coarse = _incised(n, path=path)
        grid = T.Grid(coarse, 0.0, float(n), 10.0)
        fc, summ = T.build([guide], grid, T.Fine(fine, 0.0, float(n), 1.0))
        ft = fc["features"][0]
        co = np.array(ft["geometry"]["coordinates"])
        cells = [(int((n - y) // 10), int(x // 10)) for x, y, _ in co]
        assert len(set(cells)) == len(cells)
        for a, b in zip(cells[:-1], cells[1:]):          # 4-connected, step by step
            assert abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1, (path, a, b)
        for (r, c), (_, _, iv), ivp in zip(cells, co, ft["properties"]["inverts"]):
            blk = fine[r * 10:(r + 1) * 10, c * 10:(c + 1) * 10]
            assert abs(iv - blk.min()) < 1e-4 and iv == ivp, (path, r, c)
            assert blk.min() < blk.max() - 1.0, (path, r, c)    # every cell holds the channel
        W = np.array(ft["properties"]["widths"])
        assert abs(np.median(W) - 6.0) <= 1.0, (path, np.median(W))
        assert W.min() >= 1.0 and W.max() <= 9.0
        assert summ[0]["connectors"] >= (5 if path == "diag" else 1), summ
        # placed as channel_dem thalweg: every cell's bed at its 1 m minimum, one component
        d = tempfile.mkdtemp(prefix="thb_")
        try:
            p = os.path.join(d, "ch.geojson")
            T.write(p, fc)
            ch = chn.place(chn.read_lines(p), grid.nx, grid.ny, 10.0, 0.0, float(n),
                           mode="thalweg", z=coarse)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        bed = chn.inverts(coarse, ch)
        got = sorted(zip(*np.nonzero(ch.w)))
        assert got == sorted(cells), (path, len(got), len(cells))
        for (r, c), (_, _, iv) in zip(cells, co):
            assert abs(bed[r, c] - iv) < 1e-4
        assert _face_graph_connected(ch, cells[0], cells[-1])


@test
def boann_thalweg_builder_snaps_onto_the_channel():
    """A guide 20 m east of the channel: --snap 3 re-traces the route in the channel."""
    T = _thalweg_mod()
    n = 200
    fine, coarse = _incised(n, path="bend")
    grid = T.Grid(coarse, 0.0, float(n), 10.0)
    guide = [(120.0 + 40.0 * np.sin(2 * np.pi * yv / 200.0), yv) for yv in np.linspace(195, 5, 60)]
    loose, _ = T.build([guide], grid, T.Fine(fine, 0.0, float(n), 1.0))
    snapped, _ = T.build([guide], grid, T.Fine(fine, 0.0, float(n), 1.0), snap=3)
    def cut(fc):
        co = np.array(fc["features"][0]["geometry"]["coordinates"])
        cells = [(int((n - y) // 10), int(x // 10)) for x, y, _ in co]
        return np.array([coarse[q] - iv for q, (_, _, iv) in zip(cells, co)]), cells
    cl, _ = cut(loose)
    cs, cells = cut(snapped)
    assert np.median(cs) > 1.0 > np.median(cl), (np.median(cs), np.median(cl))
    for a, b in zip(cells[:-1], cells[1:]):
        assert abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1


@test
def boann_thalweg_prep_channels_cli():
    try:
        from osgeo import gdal
    except ImportError:
        raise Skip("GDAL is not installed")
    from DamSafety_Core.boann.grid import prep
    T = _thalweg_mod()
    n = 200
    fine, coarse = _incised(n, path="diag")
    d = tempfile.mkdtemp(prefix="thc_")
    try:
        _asc(os.path.join(d, "dem.asc"), coarse, 10.0)
        drv = gdal.GetDriverByName("GTiff")
        ds = drv.Create(os.path.join(d, "fine.tif"), n, n, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((5000.0, 1.0, 0.0, 9000.0 + n, 0.0, -1.0))   # a shifted frame
        ds.GetRasterBand(1).WriteArray(fine.astype(np.float32))
        ds = None
        _fc(os.path.join(d, "guide.geojson"), [_feat([(10.0, 190.0), (190.0, 10.0)],
                                                     name="reach")])
        said = []
        rc = prep.main(["channels", os.path.join(d, "dem.asc"), os.path.join(d, "ch.geojson"),
                        "--guide", os.path.join(d, "guide.geojson"), "--fine",
                        os.path.join(d, "fine.tif"), "--fine-origin", "5000", "9000",
                        "--z-unit", "m", "--fine-z-unit", "m"], say=said.append)
        assert rc == 0, said
        got = json.load(open(os.path.join(d, "ch.geojson")))
        want, _ = T.build([[(10.0, 190.0), (190.0, 10.0)]], T.Grid(coarse, 0.0, float(n), 10.0),
                          T.Fine(fine.astype(np.float32), 0.0, float(n), 1.0), names=["reach"])
        assert got["features"][0]["geometry"] == want["features"][0]["geometry"]
        assert got["features"][0]["properties"]["widths"] == \
            want["features"][0]["properties"]["widths"]
        assert any("channel_dem thalweg" in s for s in said), said
        assert not glob.glob(os.path.join(d, "*.aux.xml")) or \
            os.environ.get("GDAL_PAM_ENABLED", "YES").upper() != "NO"
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import TESTS
    for fn in TESTS:
        if fn.__module__ == "__main__" or fn.__module__.endswith("test_boann_channel_thalweg"):
            fn()
            print("ok", fn.__name__)
