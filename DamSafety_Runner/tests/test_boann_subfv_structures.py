"""Boann sub-grid FV (engine_subfv.py, Boann 14.11.0): weirs / roads / gates / pumps, culverts,
bridges and breaklines on the coarse grid.

A face structure or bridge rules the coarse face it lies on with FV1's laws on the coarse cells'
levels, summed over the face's sub-edges; a culvert or pump draws from and adds to the coarse cells'
volumes (mass exact); a breakline raises the coarse face's sub-edge sills to its crest. At r = 1 each
runs as FV1 does on the same deck. Decks with none of these files run bit for bit as before."""
import glob
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core.metalflood import culvert_cases as cc
from nd_breach_runner.core.metalflood import engine_fv as ef
from nd_breach_runner.core.metalflood import engine_subfv as es
from nd_breach_runner.core.metalflood import structure as stc
from nd_breach_runner.core.metalflood import subfv_backend as sb
from nd_breach_runner.core.metalflood.cases import read_asc
from nd_breach_runner.core.metalflood.culvert_cases import _asc
from nd_breach_runner.tests import test_boann_breakline as tbl
from nd_breach_runner.tests import test_boann_structure as tst
from nd_breach_runner.tests.registry import test

G = 9.81


def _quiet(*_a, **_k):
    pass


def _sfv(par):
    return es.run_par(par, backend="cpu", log=_quiet)


def _fv1(par):
    return ef.run_par(par, backend="cpu", log=_quiet)


def _last(d):
    return read_asc(sorted(glob.glob(os.path.join(d, "res", "run-*.wd")))[-1])


def _closed(d):
    with open(os.path.join(d, "run.bci"), "w") as f:
        f.write("\n")


def _sides(d):
    h = _last(d)
    xc = np.arange(h.shape[1]) + 0.5
    return h[:, xc < 19.0].mean(), h[:, xc > 21.0].mean()


@test
def boann_subfv_culvert_levels_the_box_mass_exact():
    """The U2 box (1 m water one side, a culvert through the wall): at r = 1, 2 and 4 the culvert
    levels it to 1 m each side within 1 cm, the volume kept to float32 rounding and nothing
    clipped; with equal water both sides it carries nothing and the volume does not change."""
    for r in (1, 2, 4):
        d = tempfile.mkdtemp(prefix="sfu_")
        try:
            par = cc.u2_box(d, dx=1.0, sim=2400.0, extra=["subgrid {}".format(r)])
            s = _sfv(par)
            vol = s["final_volume_m3"]
            assert abs(s["mass_error_m3"]) < 1e-6 * vol, (r, s["mass_error_m3"])
            assert s["clipped_m3"] == 0.0, (r, s["clipped_m3"])
            west, east = _sides(d)
            assert abs(west - 1.0) < 0.01 and abs(east - 1.0) < 0.01, (r, west, east)
            assert s["culverts"][0]["peak_q_m3s"] > 1.0, (r, s["culverts"])
        finally:
            shutil.rmtree(d, ignore_errors=True)
    d = tempfile.mkdtemp(prefix="sfu_")
    try:
        par = cc.u2_box(d, dx=1.0, sim=600.0, level=1.0, east=1.0, extra=["subgrid 2"])
        s = _sfv(par)
        a = np.loadtxt(os.path.join(d, "res", "run.culvert"), skiprows=1, ndmin=2)
        assert np.abs(a[:, 1]).max() == 0.0, a[:, 1]
        assert s["mass_error_m3"] == 0.0, s["mass_error_m3"]
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    from nd_breach_runner.tests.registry import TESTS
    for fn in TESTS:
        if fn.__module__ == "__main__" or fn.__module__.endswith("test_boann_subfv_structures"):
            print(fn.__name__)
            fn()
