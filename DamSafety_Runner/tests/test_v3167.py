"""3.167.0: a model domain edge that is all NoData is written as a closed wall, not a FREE line.

The Edenville-Sanford 30 m run (Boann FV1, 48 h) stopped after 203 min at the Sanford stage with
"run.bci line 8: the W edge line covers no valid edge cell": the Sanford domain had grown past the
corridor DEM on the west, so its whole west column was NoData, and Boann refuses a boundary line
that covers no valid cell (bc9.load_boundaries). No water can cross an all-NoData edge, so
lisflood.write_inputs leaves it out of the .bci (a wall, like a closed edge) and the workflow
says so. A partly NoData edge keeps its line (Boann covers its valid cells)."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import lisflood as lf
from nd_breach_runner.core.breach import Hydrograph
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core.metalflood import bc9
from nd_breach_runner.tests.registry import test


def _tmp():
    return tempfile.mkdtemp(prefix="ndbr_v3167_")


def _hyd():
    return Hydrograph(np.array([0.0, 600.0, 1200.0]), np.array([10.0, 10.0, 0.0]), "t")


def _dem(nodata_cells=()):
    z = np.full((20, 24), 100.0)
    for sl in nodata_cells:
        z[sl] = np.nan
    return Grid(z, 1000.0, 5000.0, 30.0)


def _write(d, dem, **kw):
    st = lf.LisfloodSettings("exe", solver=lf.SOLVER_FV1, **kw)
    lf.write_inputs(d, dem, (1360.0, 4700.0), _hyd(), st)
    with open(os.path.join(d, "run.bci"), encoding="utf-8") as f:
        return st, f.read().splitlines()


def _edges(lines):
    return sorted(ln.split()[0] for ln in lines if ln.endswith("FREE"))


def _boann_loads(d, lines):
    """What Boann does with the deck: read the .dem.asc it was given and load the .bci on it."""
    dem = Grid.read_asc(os.path.join(d, "run.dem.asc"))
    g = bc9.Grid(dem.nx, dem.ny, dem.dx, 0.0, 0.0, dem.valid())
    return bc9.load_boundaries(os.path.join(d, "run.bci"), os.path.join(d, "run.bdy"), g)


@test
def v3167_an_all_nodata_west_edge_is_a_wall_and_boann_loads_the_deck():
    d = _tmp()
    try:
        dem = _dem([(slice(None), 0)])                       # the whole west column is NoData
        assert lf.nodata_edge_letters(dem) == ("W",)
        # the old deck: a FREE line on that edge, which Boann refuses
        free_w = os.path.join(d, "old.bci")
        with open(free_w, "w", encoding="utf-8") as f:
            f.write("W 0.000 600.000 FREE\n")
        g = bc9.Grid(dem.nx, dem.ny, dem.dx, 0.0, 0.0, dem.valid())
        try:
            bc9.load_boundaries(free_w, None, g)
            raise AssertionError("Boann must refuse a FREE line on an all-NoData edge")
        except bc9.DeckError as e:
            assert "W edge line covers no valid edge cell" in str(e), str(e)
        st, lines = _write(d, dem)
        assert _edges(lines) == ["E", "N", "S"], lines
        assert any(ln.startswith("P ") for ln in lines), "the breach source stays"
        assert st.nodata_edges == ("W",)
        b = _boann_loads(d, lines)
        assert b is not None
        msg = lf.nodata_edges_message(st)
        assert "W edge" in msg and "closed wall" in msg and "NoData" in msg, msg
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def v3167_every_all_nodata_edge_is_left_out_and_a_partly_nodata_edge_keeps_its_line():
    d = _tmp()
    try:
        # N all NoData and S 10 % NoData (the Sanford shape): N is a wall, S keeps its line
        dem = _dem([(0, slice(None)), (-1, slice(0, 3))])
        assert lf.nodata_edge_letters(dem) == ("N",)
        st, lines = _write(os.path.join(d, "a"), dem)
        assert _edges(lines) == ["E", "S", "W"], lines
        _boann_loads(os.path.join(d, "a"), lines)
        # N and E all NoData, and a closed S: only W is left
        dem = _dem([(0, slice(None)), (slice(None), -1)])
        assert lf.nodata_edge_letters(dem) == ("N", "E")
        st, lines = _write(os.path.join(d, "b"), dem, closed_edges=("S",))
        assert _edges(lines) == ["W"], lines
        assert "N/E edges" in lf.nodata_edges_message(st)
        _boann_loads(os.path.join(d, "b"), lines)
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def v3167_a_domain_with_valid_edges_is_written_as_before():
    d = _tmp()
    try:
        dem = _dem()
        assert lf.nodata_edge_letters(dem) == ()
        st, lines = _write(d, dem)
        assert _edges(lines) == ["E", "N", "S", "W"], lines
        assert st.nodata_edges == () and lf.nodata_edges_message(st) is None
        assert lf.nodata_edges_message(object()) is None
        _boann_loads(d, lines)
    finally:
        shutil.rmtree(d, ignore_errors=True)
