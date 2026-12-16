"""Boann width-aware channels (DamSafety_Core/boann/hydro/channel.py + the channel faces in
kernels_acc9.metal; Boann 14.14.0):

the stage curve and its inverse; a line placed on the grid gives the channel cells' plan share,
the faces it runs through (and the edge face it leaves by) and nothing across it; a channel as
wide as the cell is left out; a file whose lines miss the grid runs bit for bit as no file; still
water in and over a channel stays still and a closed box keeps its volume (float64 and the
float32 build); a narrow ditch on a 10 m grid carries the Manning flow of its own width (not of
the cell) and reads the same from a mean DEM and from an invert DEM; the engines that do not run
channels refuse the file."""
import glob
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import bc9
from nd_breach_runner.core.metalflood import breakline as bl
from nd_breach_runner.core.metalflood import channel as chn
from nd_breach_runner.core.metalflood import engine_acc9 as e9
from nd_breach_runner.core.metalflood import engine_fv as ef
from nd_breach_runner.core.metalflood import engine_nit as en
from nd_breach_runner.core.metalflood.cases import read_asc
from nd_breach_runner.core.metalflood.culvert_cases import _asc
from nd_breach_runner.tests.registry import test


def _quiet(*_a, **_k):
    pass


def _lines(path, coords_list, width, depth):
    feats = [{"type": "Feature", "properties": {"name": "ditch{}".format(k + 1), "width": width,
                                                "depth": depth},
              "geometry": {"type": "LineString", "coordinates": [list(c) for c in coords]}}
             for k, coords in enumerate(coords_list)]
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f)


def _deck(d, z, dx, sim, extra=(), h0=None, bci=None, bdy=None, lines=None, width=4.0,
          depth=0.6, mode="invert"):
    _asc(os.path.join(d, "dem.asc"), z, dx)
    par = ["DEMfile dem.asc", "sim_time {:g}".format(sim), "saveint {:g}".format(sim),
           "massint 60", "fpfric 0.05", "dirroot res", "resroot run"]
    if h0 is not None:
        _asc(os.path.join(d, "start.asc"), h0, dx)
        par.append("startfile start.asc")
    if bci is not None:
        with open(os.path.join(d, "run.bci"), "w") as f:
            f.write(bci)
        with open(os.path.join(d, "run.bdy"), "w") as f:
            f.write(bdy)
        par += ["bcifile run.bci", "bdyfile run.bdy"]
    if lines is not None:
        _lines(os.path.join(d, "ch.geojson"), lines, width, depth)
        par += ["channelfile ch.geojson", "channel_dem " + mode]
    par += list(extra)
    path = os.path.join(d, "run.par")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(par) + "\n")
    return path


def _res(par, name):
    d = os.path.join(os.path.dirname(par), "res")
    if name == "wd":
        return read_asc(sorted(glob.glob(os.path.join(d, "run-*.wd")))[-1])
    return read_asc(os.path.join(d, "run." + name))


@test
def boann_channel_stage_curve_and_inverse():
    w, d = 0.4, 0.6
    h = np.array([0.0, 0.1, 0.24, 0.3, 1.0])
    s = chn.stage(h, np.full(5, w), np.full(5, d))
    assert np.allclose(s, [0.0, 0.25, 0.6, 0.66, 1.36]), s
    assert np.allclose(chn.mean_depth(s, np.full(5, w), np.full(5, d)), h)
    # a plain cell (w 0) is its own depth
    assert np.allclose(chn.stage(h, np.zeros(5), np.zeros(5)), h)
    # the compound face carries w of a full face in the channel, all of it far over the bank
    assert abs(chn.conveyance_ratio(0.5, w, d) - w) < 1e-12
    assert chn.conveyance_ratio(100.0, w, d) > 0.98


@test
def boann_channel_place_straight_diagonal_and_wide():
    nx, ny, dx = 20, 6, 10.0
    ytop = ny * dx
    # along row 2 (y 30..40 from the top: rows count down from ytop 60), off the east edge
    ch = chn.place([chn.Line("d", [(0.0, 25.0), (205.0, 25.0)], 4.0, 0.6)], nx, ny, dx, 0.0,
                   ytop)
    assert np.allclose(ch.w[3], 0.4) and np.count_nonzero(ch.w) == nx, ch.w
    assert np.allclose(ch.d[3], 0.6)
    assert np.allclose(ch.wx[3, 1:], 0.4) and ch.wx[3, 0] == 0.0, ch.wx[3]   # E edge, not W
    assert np.count_nonzero(ch.wx) == nx and np.count_nonzero(ch.wy) == 0
    # a diagonal: a 4-connected staircase; every walked face joins two channel cells
    ch = chn.place([chn.Line("g", [(1.0, 59.0), (59.0, 1.0)], 2.0, 0.5)], nx, ny, dx, 0.0, ytop)
    cells = list(zip(*np.nonzero(ch.w)))
    assert (0, 0) in cells and (5, 5) in cells
    nf = np.count_nonzero(ch.wx) + np.count_nonzero(ch.wy)
    assert nf == len(cells) - 1, (nf, len(cells))
    assert ch.w.max() <= chn.W_MAX
    # as wide as the cell: left out with a note
    ch = chn.place([chn.Line("w", [(0.0, 25.0), (200.0, 25.0)], 10.0, 0.6)], nx, ny, dx, 0.0,
                   ytop)
    assert ch.cells == 0 and any("resolves" in n for n in ch.notes)
    # inverts from a mean DEM: z - d (1 - w)
    ch = chn.place([chn.Line("d", [(0.0, 25.0), (205.0, 25.0)], 4.0, 0.6)], nx, ny, dx, 0.0,
                   ytop)
    z = np.zeros((ny, nx))
    zi = chn.inverts(z, ch)
    assert np.allclose(zi[3], -0.36) and np.allclose(np.delete(zi, 3, axis=0), 0.0)


@test
def boann_channel_off_the_grid_runs_as_no_file():
    """A channel file whose line misses the grid changes nothing (Params.chan stays 0)."""
    out = []
    for lines in (None, [[(5000.0, 5000.0), (6000.0, 5000.0)]]):
        d = tempfile.mkdtemp(prefix="chn0_")
        try:
            ny, nx, dx = 8, 16, 10.0
            z = np.tile(0.01 * np.arange(nx)[::-1], (ny, 1))
            h0 = np.zeros((ny, nx))
            h0[:, :4] = 0.5
            par = _deck(d, z, dx, 300.0, h0=h0, lines=lines)
            e9.run_par(par, backend="cpu", log=_quiet)
            out.append((_res(par, "wd"), _res(par, "max"), _res(par, "maxVc")))
        finally:
            shutil.rmtree(d, ignore_errors=True)
    for a, b in zip(out[0], out[1]):
        assert np.array_equal(a, b)


def _lake(level, backend):
    """A closed flat box, a channel along row 3 (bed 0.6 below the bank), water at `level` above
    the bank (negative: in the channel)."""
    d = tempfile.mkdtemp(prefix="chnl_")
    try:
        ny, nx, dx = 7, 12, 10.0
        z = np.zeros((ny, nx))
        z[3] = -0.6                                    # an invert DEM
        s = np.where(np.arange(ny)[:, None] == 3, level + 0.6, max(level, 0.0)) * np.ones(nx)
        par = _deck(d, z, dx, 600.0, h0=s, lines=[[(0.0, 35.0), (120.0, 35.0)]], width=3.0)
        st = e9.run_par(par, backend=backend, log=_quiet)
        return _res(par, "wd"), _res(par, "maxVc"), s, st
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_channel_still_water_stays_still_and_keeps_its_volume():
    for backend, tol in (("cpu", 1e-9), ("cpu32", 1e-4)):
        for level in (-0.2, 0.3):
            wd, vmax, s, st = _lake(level, backend)
            assert np.nanmax(np.abs(wd - s)) < max(tol, 1e-3 if backend == "cpu32" else tol), \
                (backend, level, np.nanmax(np.abs(wd - s)))
            assert np.nanmax(vmax) < (1e-6 if backend == "cpu" else 1e-3), (backend, level)
            assert abs(st["mass_error_m3"]) < (1e-6 if backend == "cpu" else 1e-2), st


def _ditch(mode, w_m=4.0, q=0.5, nx=120, slope=0.001, sim=14400.0):
    """A 10 m grid, a ditch along the middle of 3 rows, banks 2 m above the invert (no overbank),
    q m3/s into the ditch's west cell, FREE east edge: the steady stage half way down."""
    d = tempfile.mkdtemp(prefix="chnq_")
    try:
        ny, dx = 3, 10.0
        x = (np.arange(nx) + 0.5) * dx
        bank = 10.0 + slope * (nx * dx - x)
        D = 2.0
        wf = w_m / dx
        z = np.tile(bank, (ny, 1))
        if mode == "invert":
            z[1] = bank - D
        else:                                          # the mean ground of the cell
            z[1] = bank - wf * D
        bci = "P 5.0 15.0 QVAR inflow\nE 0.0 30.0 FREE\n"
        bdy = "steady\ninflow\n2 seconds\n{0:.6f} 0\n{0:.6f} {1:d}\n".format(q / dx, int(sim) + 1)
        par = _deck(d, z, dx, sim, bci=bci, bdy=bdy, lines=[[(0.0, 15.0), (nx * dx + 5.0, 15.0)]],
                    width=w_m, depth=D, mode=mode)
        e9.run_par(par, backend="cpu", log=_quiet)
        wd = _res(par, "wd")
        return float(wd[1, nx // 2]), float(np.nanmax(wd[[0, 2]]))
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_channel_ditch_carries_its_own_width():
    """Manning normal depth of a 4 m ditch (wide-channel form, as the face): h = (Q n / (W
    S^0.5))^0.6. A 10 m wide burned-in cell would run at (W / dx)^0.6 = 0.58 of it."""
    q, n, s, w = 0.5, 0.05, 0.001, 4.0
    h_n = (q * n / (w * s ** 0.5)) ** 0.6
    h_inv, bank_inv = _ditch("invert")
    h_mean, _ = _ditch("mean")
    assert abs(h_inv / h_n - 1.0) < 0.03, (h_inv, h_n)
    assert abs(h_mean - h_inv) < 1e-6, (h_mean, h_inv)
    assert bank_inv < 1e-9                             # no water over the 2 m banks


@test
def boann_channel_other_engines_refuse_the_file():
    d = tempfile.mkdtemp(prefix="chnr_")
    try:
        z = np.zeros((4, 8))
        h0 = np.full((4, 8), 0.1)
        par = _deck(d, z, 10.0, 60.0, h0=h0, lines=[[(0.0, 15.0), (80.0, 15.0)]])
        for name, run in (("FV1", lambda p: ef.run_par(p, backend="cpu", log=_quiet)),
                          ("NIT", lambda p: en.run_par(p, backend="cpu", log=_quiet))):
            try:
                run(par)
                raise AssertionError("{} ran a channel deck".format(name))
            except Exception as e:                     # noqa: BLE001 (each engine's own error)
                assert "channelfile" in str(e), (name, str(e))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _bl_geojson(path, coords, crest_z):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"name": "wall", "crest_z": crest_z},
             "geometry": {"type": "LineString", "coordinates": [list(c) for c in coords]}}]}, f)


@test
def boann_channel_breakline_crest_faces_drop_their_channel_section():
    """drop_faces takes breakline.load's (axis, f) crest keys (it crashed on them with
    TypeError: int() argument ... not 'tuple'); a packed key 2 f + axis works too."""
    nx, ny, dx = 20, 6, 10.0
    ytop = ny * dx
    lines = [chn.Line("ew", [(0.0, 25.0), (205.0, 25.0)], 4.0, 0.6),     # along row 3
             chn.Line("ns", [(25.0, 0.0), (25.0, 60.0)], 4.0, 0.6)]     # along column 2
    ch = chn.place(lines, nx, ny, dx, 0.0, ytop)
    # an x face the E-W ditch runs through, and a y face the N-S ditch runs through
    fx, fy = 3 * (nx + 1) + 6, 3 * nx + 2
    assert ch.wx[3, 6] > 0.0 and ch.wy[3, 2] > 0.0
    wx0, wy0 = ch.wx.copy(), ch.wy.copy()
    # the keys breakline.place builds
    assert chn.drop_faces(ch, {(0, fx): 1.0, (1, fy): 1.0}) == 2
    assert ch.wx[3, 6] == 0.0 and ch.wy[3, 2] == 0.0
    assert np.count_nonzero(ch.wx) == np.count_nonzero(wx0) - 1
    assert np.count_nonzero(ch.wy) == np.count_nonzero(wy0) - 1
    # already dropped: nothing more to drop; packed integer keys
    assert chn.drop_faces(ch, {(0, fx): 1.0}) == 0
    ch.wx[:], ch.wy[:] = wx0, wy0
    assert chn.drop_faces(ch, {2 * fx: 1.0, 2 * fy + 1: 1.0}) == 2
    assert np.array_equal(ch.wx, np.where(np.arange(nx + 1) == 6, 0.0, 1.0)[None, :] * wx0)
    assert ch.wy[3, 2] == 0.0
    assert chn.drop_faces(ch, {}) == 0


@test
def boann_channel_runs_with_breaklines():
    """A channelfile deck with a breaklinefile whose crest crosses the ditch (an x crest face on
    a channel face) runs; the crossing face keeps the crest rule, and the wall holds the water
    on its west side."""
    d = tempfile.mkdtemp(prefix="chnb_")
    try:
        ny, nx, dx = 6, 20, 10.0
        z = np.zeros((ny, nx))
        z[3] = -0.6                                    # an invert DEM
        h0 = np.zeros((ny, nx))
        h0[3, :10] = 0.4                               # 0.4 m of stage in the ditch, west half
        par = _deck(d, z, dx, 600.0, h0=h0, lines=[[(0.0, 25.0), (205.0, 25.0)]], width=4.0)
        _bl_geojson(os.path.join(d, "bl.geojson"), [(100.0, -1.0), (100.0, 61.0)], 1.5)
        with open(par, "a", encoding="utf-8") as f:
            f.write("breaklinefile bl.geojson\n")
        crest = bl.place(bl.read_lines(os.path.join(d, "bl.geojson")), bc9.Grid(nx, ny, dx), z)
        assert any(ax == 0 and f == 3 * (nx + 1) + 10 for ax, f in crest), sorted(crest)
        msgs = []
        e9.run_par(par, backend="cpu", log=lambda m: msgs.append(str(m)))
        assert any("channel face(s) are breakline crest faces" in m for m in msgs), msgs
        wd = _res(par, "wd")
        assert np.nanmax(wd[3, 11:]) < 1e-6, wd[3]      # nothing crosses the 1.5 m wall
        assert wd[3, 5] > 0.1, wd[3]
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import TESTS
    for fn in TESTS:
        if fn.__module__ == "__main__" or fn.__module__.endswith("test_boann_channel"):
            fn()
            print("ok", fn.__name__)
