"""Boann culverts on width-aware channels (DamSafety_Core/boann/hydro/engine_acc9.py +
a9_culverts in kernels_acc9.metal; Boann 14.15.0):

a culvert's patches are placed on the channel-invert bed (a mean-ground DEM alone would put the
ditch cell above the soffit); the patch reads the channel stage (z + stage, wet on the stage),
so a culvert from a narrow ditch into a plain trench levels the two at the volume's own common
level (not where invert + volume / dx^2 meets the trench), float64 and float32, with the
equalisation cap on the patches' plan area; a steady flow from the ditch holds the HDS-5
headwater for the flow and tailwater the run reaches; a breakline + culvert + channel deck runs
end to end with exact mass; a deck whose channel lines miss the grid runs bit for bit as the
same culvert deck without a channel file; bridges and structures with channels still stop."""
import glob
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import culvert as cv
from nd_breach_runner.core.metalflood import engine_acc9 as e9
from nd_breach_runner.core.metalflood.cases import read_asc
from nd_breach_runner.core.metalflood.culvert_cases import _asc
from nd_breach_runner.tests.registry import test

NY, NX, DX = 5, 24, 10.0
ROW = 2                       # the ditch (west) and the trench (east) run along row 2
W_M, D_M = 4.0, 0.6           # ditch width and bank depth (m): plan share w 0.4
WALL = 11                     # the road fill / wall column
INV = -D_M                    # ditch invert and trench bed (m)
RISE = 0.3                    # culvert soffit -0.3: below the invert only (mean DEM -0.24)


def _quiet(*_a, **_k):
    pass


def _ditch_lines(path, x1=WALL * DX, y=None):
    y = (NY - ROW - 0.5) * DX if y is None else y
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"name": "ditch", "width": W_M, "depth": D_M},
             "geometry": {"type": "LineString", "coordinates": [[0.0, y], [x1, y]]}}]}, f)


def _deck(d, sim, h0_stage=0.5, wall="dem", inflow=None, lines_y=None, extra=(),
          channels=True):
    """West: bank 0 with a 4 x 0.6 m ditch along row 2 (a mean-ground DEM: -w D = -0.24 there),
    cols 0-10. Column 11: a 3 m fill (wall 'dem') or bank 0 under a 3 m breakline ('breakline').
    East: a plain trench, bed -0.6, along row 2, cols 12-23 (bank 0 elsewhere). One box
    culvert 1.0 x 0.3 m, inverts -0.6, from cell (2, 10) to cell (2, 12). h0_stage: the ditch's
    start stage (startfile on a channel cell is the stage); inflow: m3/s into the ditch's west
    cell and a FREE east edge on row 2."""
    os.makedirs(d, exist_ok=True)
    z = np.zeros((NY, NX))
    w = W_M / DX
    z[ROW, :WALL] = -w * D_M if channels else INV
    if wall == "dem":
        z[:, WALL] = 3.0
    z[ROW, WALL + 1:] = INV
    h0 = np.zeros((NY, NX))
    if inflow is None:
        h0[ROW, :WALL] = h0_stage if channels else w * h0_stage
    _asc(os.path.join(d, "dem.asc"), z, DX)
    _asc(os.path.join(d, "start.asc"), h0, DX)
    yc = (NY - ROW - 0.5) * DX
    with open(os.path.join(d, "run.culvert"), "w", encoding="utf-8") as f:
        f.write("c1 {:g} {:g} {:g} {:g} shape=box span=1.0 rise={:g} inv_up={:g} inv_dn={:g} "
                "length=20 n=0.013\n".format((WALL - 0.5) * DX, yc, (WALL + 1.5) * DX, yc, RISE,
                                             INV, INV))
    par = ["DEMfile dem.asc", "startfile start.asc", "culvertfile run.culvert",
           "sim_time {:g}".format(sim), "saveint {:g}".format(sim), "massint 10",
           "initial_tstep 1", "fpfric 0.03", "dirroot res", "resroot run"]
    if channels:
        _ditch_lines(os.path.join(d, "ch.geojson"), y=lines_y)
        par += ["channelfile ch.geojson", "channel_dem mean"]
    if wall == "breakline":
        with open(os.path.join(d, "bl.geojson"), "w", encoding="utf-8") as f:
            json.dump({"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {"name": "road", "crest_z": 3.0},
                 "geometry": {"type": "LineString", "coordinates": [
                     [(WALL + 0.5) * DX, -1.0], [(WALL + 0.5) * DX, NY * DX + 1.0]]}}]}, f)
        par.append("breaklinefile bl.geojson")
    if inflow is not None:
        with open(os.path.join(d, "run.bci"), "w") as f:
            f.write("P 5.0 {0:g} QVAR inflow\nE {0:g} {0:g} FREE\n".format(yc))
        with open(os.path.join(d, "run.bdy"), "w") as f:
            f.write("steady\ninflow\n2 seconds\n{0:.6f} 0\n{0:.6f} {1:d}\n".format(
                inflow / DX, int(sim) + 1))
        par += ["bcifile run.bci", "bdyfile run.bdy"]
    par += list(extra)
    path = os.path.join(d, "run.par")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(par) + "\n")
    return path


def _wd(par):
    return read_asc(sorted(glob.glob(os.path.join(os.path.dirname(par), "res",
                                                  "run-*.wd")))[-1])


def _culv(par):
    return np.loadtxt(os.path.join(os.path.dirname(par), "res", "run.culvert"), skiprows=1,
                      ndmin=2)


def _level(par, backend="cpu", extra=()):
    d = tempfile.mkdtemp(prefix="chcv_")
    try:
        p = _deck(d, 3600.0, extra=extra)
        msgs = []
        st = e9.run_par(p, backend=backend, log=lambda m: msgs.append(str(m)))
        return st, _wd(p), _culv(p), msgs
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _common_stage():
    """The ditch (11 cells, plan 0.4 dx^2, stage 0.5) and the trench (12 plain cells) at one
    level: 11 * 0.4 * 0.5 dx^2 = (11 * 0.4 + 12) dx^2 s."""
    w = W_M / DX
    return (WALL * w * 0.5) / (WALL * w + (NX - WALL - 1))


@test
def boann_channel_culvert_patch_sits_on_the_channel_invert():
    """The ditch cell's mean ground (-0.24) is above the soffit (-0.3); its invert (-0.6) is
    below it: the culvert is placed on the channel bed (before 14.15.0 a channelfile with a
    culvertfile stopped, and the mean DEM alone has no cell below the soffit)."""
    d = tempfile.mkdtemp(prefix="chcv_")
    try:
        p = _deck(d, 60.0)
        dk = e9.Deck(p)
        assert len(dk.culverts) == 1 and dk.channels is not None
        lk = dk.culverts[0]
        z = read_asc(os.path.join(d, "dem.asc"))
        g = e9.bc9.Grid(NX, NY, DX)
        try:
            cv.load(os.path.join(d, "run.culvert"), g, z, {})
            raise AssertionError("the mean-ground DEM placed the culvert")
        except cv.CulvertError:
            pass
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_channel_culvert_levels_ditch_and_trench_on_the_stage():
    """Ditch -> trench through the culvert, a closed deck: both end at the common level the
    volume gives (stage 0.134 m above the -0.6 bed), not where invert + h (h the volume / dx^2)
    meets the trench (the plain-depth patch level would stop the flow with the trench at 0.4 of
    the ditch's stage: 0.096 against 0.239 m). Mass exact (float64), within float32 rounding on
    the float32 build; nothing clipped, no NaN; the culvert ends still."""
    s_eq = _common_stage()
    for backend, mtol, ltol in (("cpu", 1e-9, 0.005), ("cpu32", 1e-4, 0.006)):
        for extra in ((), ("culvert_eqcap 1",)):
            st, wd, a, msgs = _level(None, backend, extra)
            assert any("channels:" in m for m in msgs), msgs
            assert abs(st["mass_error_m3"]) <= mtol * st["initial_volume_m3"], (backend, st)
            assert np.all(np.isfinite(wd)), backend
            west, east = wd[ROW, :WALL], wd[ROW, WALL + 1:]
            assert abs(west.mean() - s_eq) < ltol and abs(east.mean() - s_eq) < ltol, \
                (backend, extra, west.mean(), east.mean(), s_eq)
            assert np.nanmax(np.delete(wd, ROW, axis=0)) < 1e-6, backend   # banks stay dry
            # the link settles to the low-head limit cycle every culvert link keeps (a few mm of
            # head, as on a plain grid): bounded, not growing, centred on the common level
            qpk = np.abs(a[:, 1]).max()
            late, mid = a[a[:, 0] > 2400.0], a[(a[:, 0] > 1200.0) & (a[:, 0] <= 2400.0)]
            assert np.abs(late[:, 1]).max() < 0.1 * qpk, (backend, extra, qpk, late[-5:])
            assert np.abs(late[:, 1]).max() <= 1.25 * np.abs(mid[:, 1]).max() + 1e-6,                 (backend, extra)
            assert np.abs(late[:, 2] - late[:, 3]).max() < 0.015, (backend, extra)
            for k in (2, 3):
                assert abs(late[:, k].mean() - (INV + s_eq)) < ltol, (backend, extra, k,
                                                                       late[:, k].mean())
            assert st.get("clipped_m3", 0.0) <= 1e-6 * st["initial_volume_m3"], st
            assert wd.min() >= 0.0, backend


@test
def boann_channel_culvert_steady_flow_holds_the_hds5_headwater():
    """0.15 m3/s into the ditch, through the culvert into the trench, out over the FREE east
    edge: at steady state the culvert carries the inflow and the ditch's stage beside the inlet
    (the .wd stage + invert, not the level the kernel read) is within 3 cm of the HDS-5
    headwater for that flow and the trench's tailwater; float32 within 1 cm of float64."""
    q_in = 0.15
    ups = []
    for backend in ("cpu", "cpu32"):
        d = tempfile.mkdtemp(prefix="chcv_")
        try:
            p = _deck(d, 5400.0, inflow=q_in)
            st = e9.run_par(p, backend=backend, log=_quiet)
            mtol = 1e-9 if backend == "cpu" else 1e-5
            assert abs(st["mass_error_m3"]) <= mtol * st["inflow_m3"], (backend, st)
            a = _culv(p)
            a = a[a[:, 0] > 4200.0]
            q = a[:, 1].mean()
            assert abs(q - q_in) < 0.01 * q_in, (backend, q)
            wd = _wd(p)
            up = INV + float(wd[ROW, WALL - 1])
            tw = float(wd[ROW, WALL + 1])
            c = cv.read_culverts(os.path.join(d, "run.culvert"))[0]
            hw = c.headwater(q, tw, False)[0] + INV
            assert abs(up - hw) < 0.03, (backend, up, hw, tw)
            assert wd[ROW, WALL - 1] < D_M, wd[ROW]              # in the ditch, below the bank
            ups.append(up)
        finally:
            shutil.rmtree(d, ignore_errors=True)
    assert abs(ups[0] - ups[1]) < 0.01, ups


@test
def boann_channel_culvert_breakline_deck_runs_end_to_end():
    """The road as a 3 m breakline across the ditch (bank 0 under it) with the culvert beneath:
    the crest face keeps its rule (no channel section), the culvert alone passes water, the
    deck ends at the common level with exact mass and no NaN."""
    d = tempfile.mkdtemp(prefix="chcv_")
    try:
        p = _deck(d, 3600.0, wall="breakline")
        msgs = []
        st = e9.run_par(p, backend="cpu", log=lambda m: msgs.append(str(m)))
        assert abs(st["mass_error_m3"]) <= 1e-9 * st["initial_volume_m3"], st
        wd = _wd(p)
        assert np.all(np.isfinite(wd))
        # the line ends at x 109 (inside col 10): the wall column is bank 0 under the crest
        assert np.nanmax(wd[:, WALL]) < 1e-6, wd[:, WALL]
        s_eq = _common_stage()
        assert abs(wd[ROW, :WALL].mean() - s_eq) < 0.005, (wd[ROW], s_eq)
        assert abs(wd[ROW, WALL + 1:].mean() - s_eq) < 0.005, (wd[ROW], s_eq)
        assert st.get("culverts"), st
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_channel_culvert_lines_off_the_grid_run_as_no_file():
    """A culvert deck (the ditch burned in as a plain trench) with a channel file whose line
    misses the grid writes the same bytes as the same deck without a channel file: Params.chan
    stays 0 and a9_culverts runs its 14.14.0 arithmetic."""
    outs = []
    for with_file in (False, True):
        d = tempfile.mkdtemp(prefix="chcv_")
        try:
            p = _deck(d, 1200.0, channels=False)
            if with_file:
                _ditch_lines(os.path.join(d, "ch.geojson"), y=5000.0)
                with open(p, "a", encoding="utf-8") as f:
                    f.write("channelfile ch.geojson\n")
            e9.run_par(p, backend="cpu", log=_quiet)
            res = os.path.join(d, "res")
            outs.append([open(os.path.join(res, "run" + ext), "rb").read()
                         for ext in (".max", ".maxVc", ".mass", ".culvert")] +
                        [open(f, "rb").read() for f in sorted(glob.glob(
                            os.path.join(res, "run-*.wd")))])
        finally:
            shutil.rmtree(d, ignore_errors=True)
    assert outs[0] == outs[1]


@test
def boann_channel_culvert_bridges_and_structures_still_stop():
    d = tempfile.mkdtemp(prefix="chcv_")
    try:
        p = _deck(d, 60.0)
        with open(os.path.join(d, "s.geojson"), "w", encoding="utf-8") as f:
            json.dump({"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {"name": "w1", "type": "weir", "crest_z": 0.5},
                 "geometry": {"type": "LineString", "coordinates": [
                     [175.0, 0.0], [175.0, 50.0]]}}]}, f)
        with open(p, "a", encoding="utf-8") as f:
            f.write("structurefile s.geojson\n")
        try:
            e9.run_par(p, backend="cpu", log=_quiet)
            raise AssertionError("a channel deck with a structure file ran")
        except e9.EngineError as e:
            assert "channelfile" in str(e) and "structurefile" in str(e), str(e)
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import TESTS
    for fn in TESTS:
        if fn.__module__ == "__main__" or fn.__module__.endswith("test_boann_channel_culvert"):
            fn()
            print("ok", fn.__name__)
