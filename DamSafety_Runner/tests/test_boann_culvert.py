"""Boann culverts (DamSafety_Core/boann/hydro/culvert.py + the culvert link in kernels_acc9.metal):
the HDS-5 rating table against the direct solve, the culvert file reader, a closed box split by a
wall that a culvert must level with no loss and that stays still at rest, a deck with an empty
culvert file running exactly as one with none, and the flat-channel test (a fill with one box
culvert, 3 m3/s) holding the upstream pool at the HDS-5 headwater, on the float64 and float32
CPU builds."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import culvert as cv
from nd_breach_runner.core.metalflood import culvert_cases as cc
from nd_breach_runner.core.metalflood import engine_acc9 as e9
from nd_breach_runner.tests.registry import test


def _quiet(*_a, **_k):
    pass


def _run(par, backend="cpu"):
    return e9.run_par(par, backend=backend, log=_quiet)


def _res(par, ext):
    return os.path.join(os.path.dirname(par), "res", "run" + ext)


def _box():
    return cv.Culvert("c1", 0.0, 5.0, 12.0, 5.0, "box", 3.5, 1.0, 0.5, 0.5, length=10.0,
                      n=0.012, ke=0.5)


@test
def boann_culvert_hds5_hand_check():
    """3 m3/s through a 3.5 x 1 m box, 10 m long, tailwater 0.9 m over the invert: outlet
    control, headwater 0.97 m over the invert (1.47 m on the test channel's datum + 0.5)."""
    hw, inlet = _box().headwater(3.0, 0.9, False)
    assert not inlet, "expected outlet control"
    assert abs(hw - 0.972) < 0.002, hw


@test
def boann_culvert_table_matches_direct_solve():
    """The rating table the kernel reads, against the direct HDS-5 solve, over the table: the
    head it implies is within 2 mm of the head the direct solve needs for that flow."""
    c = _box()
    hwmax, dhmax = 3.0, 3.0
    tab = c.rating_table(hwmax, dhmax, False)
    rng = np.random.default_rng(5)
    worst = 0.0
    for _ in range(60):
        hw = 0.05 + rng.random() * (hwmax - 0.1)
        dh = 0.01 + rng.random() * min(hw, dhmax - 0.05)
        q = cv.table_lookup(tab, hw, dh, hwmax, dhmax)
        if q <= 1e-6:
            continue
        hw_need, _ = c.headwater(q, max(hw - dh, 0.0), False)
        worst = max(worst, abs(hw_need - hw))
    assert worst < 0.002, worst


@test
def boann_culvert_reader_refuses_bad_lines():
    d = tempfile.mkdtemp(prefix="culv_")
    try:
        bad = ["c1 0 0 10 0 shape=box span=2 rise=1 inv_up=0\n",           # no inv_dn
               "c1 0 0 10 x shape=box span=2 rise=1 inv_up=0 inv_dn=0\n",  # coordinate
               "c1 0 0 10 0 shape=arch span=2 rise=1 inv_up=0 inv_dn=0\n",  # shape
               "c1 0 0 10 0 shape=box span=2 rise=1 inv_up=0 inv_dn=0 colour=red\n"]
        for k, line in enumerate(bad):
            p = os.path.join(d, "c{}.culvert".format(k))
            with open(p, "w", encoding="utf-8") as f:
                f.write(line)
            try:
                cv.read_culverts(p)
            except cv.CulvertError:
                continue
            raise AssertionError("accepted: " + line)
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_culvert_box_at_rest_stays_still():
    """Equal water both sides of the wall: no flow, nothing moves, float64 and float32."""
    for backend in ("cpu", "cpu32"):
        d = tempfile.mkdtemp(prefix="culv_")
        try:
            par = cc.u2_box(d, dx=1.0, sim=600.0, level=1.0, east=1.0)
            s = _run(par, backend)
            assert s["final_volume_m3"] == s["initial_volume_m3"], (backend, s)
            a = np.loadtxt(_res(par, ".culvert"), skiprows=1, ndmin=2)
            assert np.abs(a[:, 1]).max() == 0.0, (backend, a[:, 1])
            assert np.nanmax(np.loadtxt(_res(par, ".maxVc"), skiprows=6)) == 0.0, backend
        finally:
            shutil.rmtree(d, ignore_errors=True)


@test
def boann_culvert_box_levels_both_sides_without_loss():
    """2 m of water west of the wall, dry east: the culvert levels the two sides (1 m each) and
    the volume is unchanged to the last bit the mass check keeps."""
    d = tempfile.mkdtemp(prefix="culv_")
    try:
        par = cc.u2_box(d, dx=1.0, sim=2400.0, extra=["theta 0.7"])
        s = _run(par)
        assert abs(s["mass_error_m3"]) <= 1e-9 * s["initial_volume_m3"], s
        h = np.loadtxt(os.path.join(d, "res", "run-0001.wd"), skiprows=6)
        xc = np.arange(h.shape[1]) + 0.5
        west, east = h[:, xc < 19.0].mean(), h[:, xc > 21.0].mean()
        assert abs(west - 1.0) < 0.01 and abs(east - 1.0) < 0.01, (west, east)
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_culvert_empty_file_changes_nothing():
    """A deck with an empty culvert file runs bit for bit as the same deck with none."""
    d = tempfile.mkdtemp(prefix="culv_")
    try:
        outs = []
        for k, with_file in enumerate((False, True)):
            sub = os.path.join(d, str(k))
            par = cc.u2_box(sub, dx=1.0, sim=300.0)
            lines = [ln for ln in open(par, encoding="utf-8") if not ln.startswith("culvertfile")]
            if with_file:
                open(os.path.join(sub, "empty.culvert"), "w").close()
                lines.append("culvertfile empty.culvert\n")
            with open(par, "w", encoding="utf-8") as f:
                f.writelines(lines)
            _run(par)
            outs.append([open(_res(par, ext), "rb").read() for ext in (".max", ".maxVc", ".mass")])
        assert outs[0] == outs[1]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _g1(d, backend, coupling="patch", dx=1.0):
    par = cc.g1_channel(d, dx, sim=1800.0, massint=2.0,
                        extra=["theta 0.7", "culvert_coupling " + coupling])
    _run(par, backend)
    a = np.loadtxt(_res(par, ".culvert"), skiprows=1)
    a = a[a[:, 0] > 1100.0]                  # steady: the last 700 s, every 2 s
    q, up, dn = a[:, 1].mean(), a[:, 2].mean(), a[:, 3].mean()
    hw = _box().headwater(q, dn - 0.5, False)[0] + 0.5
    return q, up, dn, hw


@test
def boann_culvert_channel_holds_hds5_headwater():
    """The flat channel (3 m3/s through one box culvert under a fill, tailwater held at 1.9 m),
    1 m cells: the steady upstream pool (the culvert's level cells, one rise out from the fill,
    averaged over the last 700 s) is within 3 cm of the HDS-5 headwater for the flow and
    tailwater the run reaches, on the float64 and float32 builds; the float32 pool is within
    5 mm of the float64 one."""
    pools = []
    for backend in ("cpu", "cpu32"):
        d = tempfile.mkdtemp(prefix="culv_")
        try:
            q, up, dn, hw = _g1(d, backend)
            assert abs(q - 3.0) < 0.05, (backend, q)
            assert abs(up - hw) < 0.03, (backend, up, hw)
            pools.append(up)
        finally:
            shutil.rmtree(d, ignore_errors=True)
    assert abs(pools[0] - pools[1]) < 0.005, pools
