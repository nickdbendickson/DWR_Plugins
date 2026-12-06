"""Runner 3.133.0: culverts as Boann culvert links (Boann 10.6.0 'culvertfile') instead of open
cuts on Boann's ACC engine. Bridges and notches are still cut; a culvert the link cannot be
placed for is cut instead; the deck's culvert file is in the deck's local coordinates; and on a
road fill across a valley the link holds back the pool that an open cut lets through."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import conditioning as cond
from nd_breach_runner.core import lisflood as lfmod
from nd_breach_runner.core import structures as structmod
from nd_breach_runner.core.breach import Hydrograph
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core.metalflood import culvert as cv
from nd_breach_runner.tests.registry import test

X0, Y0 = 512000.0, 5200000.0        # a UTM-like corner: the deck must shift into local coords
DX = 4.0
FILL_TOP = 10.0 - 0.004 * 300.0 + 3.0


def _valley():
    """600 x 200 m valley falling 0.4 % east, a 3 m road fill 12 m wide at its crest at
    x = 300 m (2:1 side slopes), on a grid whose lower-left corner is (X0, Y0)."""
    nx, ny = int(600 / DX), int(200 / DX)
    xc = (np.arange(nx) + 0.5) * DX
    yc = 200.0 - (np.arange(ny) + 0.5) * DX
    X, Y = np.meshgrid(xc, yc)
    z = 10.0 - 0.004 * X + 1.0 * np.minimum(np.abs(Y - 100.0) / 100.0, 1.0)
    dist = np.abs(X - 300.0)
    fill = np.clip(FILL_TOP - np.maximum(dist - 6.0, 0.0) * 0.5, None, FILL_TOP)
    z = np.maximum(z, np.where(dist <= 6.0 + 6.0 + 2.0, fill, -np.inf))
    return Grid(z, X0, Y0 + 200.0, DX)


def _culvert(name="c1", x_up=286.0, x_dn=314.0, inverts=True):
    thal = 10.0 - 0.004 * 300.0
    return structmod.Structure(
        kind=structmod.KIND_CULVERT, line=np.array([[X0 + x_up, Y0 + 100.0],
                                                    [X0 + x_dn, Y0 + 100.0]]),
        width_m=1.2, height_m=0.9, barrels=1, shape="box",
        invert_up_m=(thal + 0.004 * 14.0) if inverts else None,
        invert_dn_m=(thal - 0.004 * 14.0) if inverts else None, name=name)


@test
def runner_boann_links_leave_culverts_uncut():
    """MODEL_BOANN_LINKS cuts bridges and notches but not culverts; 'lisflood' cuts all."""
    br = structmod.Structure(kind=structmod.KIND_BRIDGE, line=np.array([[0.0, 0.0], [10.0, 0.0]]),
                             width_m=8.0, name="b1")
    cvs = _culvert()
    assert len(structmod.structure_edits([br, cvs], DX, "lisflood")) == 2
    names = [n.name for n in structmod.structure_edits([br, cvs], DX, structmod.MODEL_BOANN_LINKS)]
    assert names == ["b1"], names


@test
def runner_boann_links_place_or_fall_back():
    """A culvert across the fill becomes a link; one whose ends are a cell apart is lengthened
    to three cells; one off the grid falls back to a cut with a note."""
    dem = _valley()
    short = _culvert("short", 298.0, 302.0, inverts=False)
    off = _culvert("off", 900.0, 930.0)
    specs, fb, notes = structmod.boann_culverts([_culvert(), short, off], dem)
    assert [s["name"] for s in specs] == ["c1", "short"], specs
    assert [nm for _s, nm in fb] == ["off"] and len(notes) == 1, (fb, notes)
    sp = specs[1]
    assert abs((sp["dn"][0] - sp["up"][0]) - 3 * DX) < 1e-9, sp
    assert sp["length"] == 4.0 and sp["invert_source"] == ["model_dem", "model_dem"], sp
    assert sp["inv_up"] < FILL_TOP - 1.0, sp            # the channel beside the end, not the fill


@test
def runner_boann_links_names_are_unique():
    """Repeated layer names (one road crossed many times) get '-<n>' so every link, cut and
    engine column can be told apart; a unique name is kept as it is."""
    dem = _valley()
    a, b, c = _culvert("road"), _culvert("road", 280.0, 320.0), _culvert("solo", 284.0, 316.0)
    specs, fb, _n = structmod.boann_culverts([a, b, c], dem)
    assert not fb and [s["name"] for s in specs] == ["road-1", "road-2", "solo"], specs


@test
def runner_boann_links_deck_in_local_coords():
    """write_inputs writes <name>.culvert in the deck's local coordinates and names it in the
    .par, for Boann's ACC engine only; the engine's reader takes it back exactly."""
    dem = _valley()
    specs, fb, _n = structmod.boann_culverts([_culvert()], dem)
    assert not fb
    hy = Hydrograph(np.array([0.0, 3600.0]), np.array([5.0, 5.0]), "t")
    d = tempfile.mkdtemp(prefix="links_")
    try:
        for exe, want in ((lfmod.GPU_EXE, True), (lfmod.BUILTIN_EXE, False)):
            sub = os.path.join(d, str(want))
            st = lfmod.LisfloodSettings(exe, culverts=specs, sim_time_s=600.0)
            par = lfmod.write_inputs(sub, dem, (X0 + 2.0, Y0 + 100.0), hy, st)
            has = any(ln.startswith("culvertfile") for ln in open(par, encoding="utf-8"))
            assert has == want, (exe, has)
        c = cv.read_culverts(os.path.join(d, "True", "run.culvert"))[0]
        assert abs(c.up[0] - 286.0) < 1e-3 and abs(c.up[1] - 100.0) < 1e-3, c.up
        assert abs(c.dn[0] - 314.0) < 1e-3, c.dn
        assert abs(c.inv_up - specs[0]["inv_up"]) < 1e-4 and c.span == 1.2 and c.rise == 0.9
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _pool(dem, specs, folder):
    """Boann ACC (CPU) for 40 min, 6 m3/s into the valley's west end: the peak level 14 m
    upstream of the fill, and the run's culvert flow series (or None)."""
    hy = Hydrograph(np.array([0.0, 2400.0]), np.array([6.0, 6.0]), "t")
    st = lfmod.LisfloodSettings(lfmod.GPU_EXE, culverts=specs, sim_time_s=2400.0,
                                massint_s=60.0, initial_tstep_s=1.0)
    par = lfmod.write_inputs(folder, dem, (X0 + 2.0, Y0 + 100.0), hy, st)
    from nd_breach_runner.core.metalflood import engine_acc9 as e9
    e9.run_par(par, backend="cpu", log=lambda *a, **k: None)
    h = np.loadtxt(os.path.join(folder, "results", "run.max"), skiprows=6)
    r, c = dem.rc(X0 + 286.0, Y0 + 100.0)
    cfile = os.path.join(folder, "results", "run.culvert")
    q = np.loadtxt(cfile, skiprows=1, ndmin=2) if os.path.exists(cfile) else None
    return float(h[r, c] + dem.data[r, c]), q


@test
def runner_boann_link_holds_the_pool_a_cut_drains():
    """Same valley, same 6 m3/s for 40 min: with the culvert as a link the box carries flow (over
    1 m3/s by the end, HDS-5 limited) and the pool upstream of the fill stands about 0.4 m above
    the level the open cut lets it reach (9.68 vs 9.29 m when written)."""
    dem = _valley()
    cvs = _culvert()
    d = tempfile.mkdtemp(prefix="links_")
    try:
        specs, _fb, _n = structmod.boann_culverts([cvs], dem)
        link_wse, q = _pool(dem, specs, os.path.join(d, "link"))
        cut_dem, _, _ = cond.Edits(
            notches=structmod.structure_edits([cvs], DX, "lisflood")).apply(dem)
        cut_wse, _q = _pool(cut_dem, [], os.path.join(d, "cut"))
        assert q is not None and np.nanmax(q[:, 1]) > 1.0, q
        assert link_wse > cut_wse + 0.25, (link_wse, cut_wse)
    finally:
        shutil.rmtree(d, ignore_errors=True)
