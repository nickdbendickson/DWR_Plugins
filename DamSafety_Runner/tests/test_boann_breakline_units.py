"""Boann breaklines under the DEM unit contract (Boann 11.7.0, breakline.load's unit checks):

breakline heights (vertex z, crest_z, the breaklinedem) are metres on the DEM's datum and the
coordinates are in the DEM's CRS. A crest face that reads as feet stops: as metres it stands more
than 100 m above the ground under it, and the same heights in feet would put it between 50 m below
and 300 m above that ground. Each line's own faces are tested, so a high fill, one vertex in feet
or a breaklinedem only partly in feet stops too; `breakline_heights metres` keeps a wall that
reads as feet, and a crest far higher (9999) runs. A breakline file none of whose lines meets the
grid stops, and so does a breaklinedem whose extent misses it (another CRS); a line inside the
grid that gives no face, and a breaklinedem clipped to a strip, run. A breaklinedem more than
15 m from the model DEM over nine tenths of their overlap warns (another datum), past 350 m it
stops (another unit); one clipped to a dam's footprint does not warn. A line whose crest lies
more than 15 m below the ground warns. Through cli.run a feet breakline stops with the message."""
import json
import os
import shutil
import tempfile
import warnings

import numpy as np

from nd_breach_runner.core.metalflood import bc9
from nd_breach_runner.core.metalflood import breakline as bl
from nd_breach_runner.core.metalflood import cases
from nd_breach_runner.core.metalflood import cli
from nd_breach_runner.core.metalflood import deckio
from nd_breach_runner.core.metalflood.culvert_cases import _asc
from nd_breach_runner.tests.registry import test

FT = 0.3048
NX, NY, DX = 40, 40, 10.0
XLL, YLL = 500000.0, 5200000.0           # UTM zone 14N metres, as cases.valley_deck
X_LINE = XLL + 200.0                     # a north-south line on the column line 20


def _terrain():
    yy, xx = np.mgrid[0:NY, 0:NX].astype(float)
    return 300.0 + 0.02 * xx * DX + 0.01 * yy * DX


def _grid():
    return bc9.Grid(NX, NY, DX, XLL, YLL, np.ones((NY, NX), bool))


def _geojson(path, feats):
    """feats: [(coords, props)]; coords [[x, y] or [x, y, z], ...]."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": dict(props, name="line{}".format(k + 1)),
             "geometry": {"type": "LineString", "coordinates": cs}}
            for k, (cs, props) in enumerate(feats)]}, f)


def _line(x=X_LINE, y0=YLL + 20.0, y1=YLL + NY * DX - 20.0, z=None):
    cs = [[x, y0], [x, y1]]
    if z is not None:
        cs = [c + [v] for c, v in zip(cs, z)]
    return cs


def _load(d, feats, par=None):
    path = os.path.join(d, "bl.geojson")
    _geojson(path, feats)
    return bl.load(path, _grid(), _terrain(), par or {}, d)


def _quiet(fn):
    """fn()'s result and the breakline warnings it gave."""
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        out = fn()
    return out, [str(x.message) for x in w if "breakline" in str(x.message)]


FDX = 2.0
FNY, FNX = int(NY * DX / FDX), int(NX * DX / FDX)
C_LINE = int(200.0 / FDX)                # the breaklinedem column of the line X_LINE


def _fine():
    """The model terrain on 2 m cells with a 4 m wide, 2 m high fill under the line."""
    yy, xx = np.mgrid[0:FNY, 0:FNX].astype(float)
    a = 300.0 + 0.02 * xx * FDX + 0.01 * yy * FDX
    a[:, C_LINE - 1:C_LINE + 1] += 2.0
    return a


def _with_dem(d, a, feats=None, par=None, xll=XLL):
    _asc(os.path.join(d, "lidar.asc"), a, FDX, xll, YLL)
    return _load(d, feats or [(_line(), {})], dict(par or {}, breaklinedem="lidar.asc"))


def _stops(fn, words):
    try:
        fn()
    except bl.BreaklineError as e:
        for w in words:
            assert w in str(e), (w, str(e))
        return str(e)
    raise AssertionError("expected a BreaklineError with {}".format(words))


def _ground_on_line():
    z = _terrain()
    return float(np.median(np.maximum(z[:, 19], z[:, 20])))


@test
def boann_breakline_crest_in_feet_stops_and_in_metres_runs():
    d = tempfile.mkdtemp(prefix="boann_bl_units_")
    try:
        g = _ground_on_line()
        crest = _load(d, [(_line(), {"crest_z": g + 2.0})])
        assert len(crest) > 30, len(crest)                       # metres: a crest on every face
        _stops(lambda: _load(d, [(_line(), {"crest_z": (g + 2.0) / FT})]),
               ["line1", "crest_z", "read as feet", "0.3048"])
        zf = [(g + 2.0) / FT, (g + 2.5) / FT]
        _stops(lambda: _load(d, [(_line(z=zf), {})]), ["line1", "vertex z", "read as feet"])
        # a synthetic crest about 3.28 times a ground near 1 m is no unit error (rise 2.3 m)
        low = bc9.Grid(NX, NY, DX, XLL, YLL, np.ones((NY, NX), bool))
        path = os.path.join(d, "low.geojson")
        _geojson(path, [(_line(), {"crest_z": 3.3})])
        crest = bl.load(path, low, np.ones((NY, NX)), {}, d)
        assert len(crest) > 30, len(crest)
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_breakline_file_off_the_grid_stops():
    d = tempfile.mkdtemp(prefix="boann_bl_offgrid_")
    try:
        g = _ground_on_line()
        # the same line in ND North State Plane feet: nowhere near the UTM grid
        sp = [[1900000.0, 500000.0], [1900000.0, 501200.0]]
        msg = _stops(lambda: _load(d, [(sp, {"crest_z": g + 2.0})]),
                     ["no line in the breakline file", "reaches the model grid", "Reproject"])
        assert "x 1900000 to 1900000" in msg and "x 500000 to 500400" in msg, msg
        # one line off the grid beside one on it runs (a roads file may cover more than one model)
        crest = _load(d, [(sp, {"crest_z": g + 2.0}), (_line(), {"crest_z": g + 2.0})])
        assert len(crest) > 30, len(crest)
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_breaklinedem_in_feet_off_the_grid_or_on_another_datum():
    d = tempfile.mkdtemp(prefix="boann_bl_dem_")
    try:
        fdx = 2.0
        fy, fx = int(NY * DX / fdx), int(NX * DX / fdx)
        yy, xx = np.mgrid[0:fy, 0:fx].astype(float)
        fine = 300.0 + 0.02 * xx * fdx + 0.01 * yy * fdx     # the model terrain, 2 m cells
        fine[:, int(200.0 / fdx) - 1:int(200.0 / fdx) + 1] += 2.0   # a 4 m wide, 2 m high fill
        feats = [(_line(), {})]

        def with_dem(a, xll=XLL, warn=False):
            _asc(os.path.join(d, "lidar.asc"), a, fdx, XLL if xll is None else xll, YLL)
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                crest = _load(d, feats, {"breaklinedem": "lidar.asc"})
            got = [str(x.message) for x in w if "breaklinedem" in str(x.message)]
            assert bool(got) == warn, got
            return crest
        assert len(with_dem(fine)) > 30                         # metres: crests on the fill
        _stops(lambda: with_dem(fine / FT), ["lidar.asc", "read as feet", "--type=Float32"])
        _stops(lambda: with_dem(fine, xll=1900000.0), ["lidar.asc", "covers none of the model "
                                                       "grid", "Reproject"])
        # 25 m low (ellipsoidal heights in North Dakota): warns; its crests fall below the ground
        assert len(with_dem(fine - 25.0, warn=True)) == 0
        assert len(with_dem(fine + 25.0, warn=True)) > 30       # 25 m high: warns, walls
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_breakline_feet_on_a_high_fill_or_one_vertex_stops():
    d = tempfile.mkdtemp(prefix="boann_bl_high_")
    try:
        g = _ground_on_line()
        # a crest in feet 18 to 250 m above the ground (a dam cut out of the DEM, or proposed)
        for h in (18.0, 25.0, 40.0, 250.0):
            _stops(lambda: _load(d, [(_line(), {"crest_z": (g + h) / FT})]),
                   ["line1", "crest_z", "read as feet", "0.3048"])
        # one vertex from a survey in feet, the others in metres: the faces near it stop
        cs = [[X_LINE, YLL + 20.0, (g + 2.0) / FT], [X_LINE, YLL + 200.0, g + 2.0],
              [X_LINE, YLL + 380.0, g + 2.0]]
        msg = _stops(lambda: _load(d, [(cs, {})]), ["line1", "vertex z", "read as feet"])
        assert "4 of its 36 crest faces" in msg, msg
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_breakline_heights_metres_keeps_a_wall_that_reads_as_feet():
    d = tempfile.mkdtemp(prefix="boann_bl_wall_")
    try:
        wall = [(_line(), {"crest_z": 1000.0})]                 # 694 m above ground near 306 m
        _stops(lambda: _load(d, wall), ["read as feet", "breakline_heights metres", "9999"])
        assert len(_load(d, wall, {"breakline_heights": "metres"})) == 36
        assert len(_load(d, [(_line(), {"crest_z": 9999.0})])) == 36    # far higher: a wall
        for v in ("feet", True):
            _stops(lambda: _load(d, wall, {"breakline_heights": v}), ["takes only metres"])
        # it keeps a breaklinedem's crests too, and changes nothing for metre heights
        hi = _fine()
        hi[:, C_LINE - 1:C_LINE + 1] = 1000.0
        _stops(lambda: _with_dem(d, hi), ["the breaklinedem lidar.asc", "read as feet"])
        assert len(_with_dem(d, hi, par={"breakline_heights": "metres"})) == 36
        g = _ground_on_line()
        assert _load(d, [(_line(), {"crest_z": g + 2.0})], {"breakline_heights": "m"}) == \
            _load(d, [(_line(), {"crest_z": g + 2.0})])
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_breaklinedem_partly_in_feet_stops_under_the_line():
    d = tempfile.mkdtemp(prefix="boann_bl_mosaic_")
    try:
        # a band of tiles in feet (a fifth of the grid) under the line: the medians are metres
        m = _fine()
        m[:, C_LINE - 20:C_LINE + 20] /= FT
        msg = _stops(lambda: _with_dem(d, m), ["line1", "the breaklinedem lidar.asc",
                                               "read as feet", "partly in feet"])
        assert "36 of its 36 crest faces" in msg, msg
        # an east-west line across the seam of a grid half in feet: half its faces
        m = _fine()
        m[:, C_LINE:] /= FT
        ew = [([[XLL + 20.0, YLL + 200.0], [XLL + 380.0, YLL + 200.0]], {})]
        msg = _stops(lambda: _with_dem(d, m, ew), ["line1", "read as feet"])
        assert "18 of its 36 crest faces" in msg, msg
        # the same line on the metre half runs
        ok = [([[XLL + 20.0, YLL + 200.0], [XLL + 180.0, YLL + 200.0]], {})]
        _with_dem(d, m, ok)
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_breaklinedem_clipped_to_a_strip_or_a_dam_footprint_runs_quietly():
    d = tempfile.mkdtemp(prefix="boann_bl_clip_")
    old = bl.SAMPLE_CAP
    try:
        full = _with_dem(d, _fine())
        # lidar clipped to a 16 m strip along the line, NoData elsewhere: the same crests
        s = np.full((FNY, FNX), -9999.0)
        s[:, C_LINE - 4:C_LINE + 4] = _fine()[:, C_LINE - 4:C_LINE + 4]
        assert _quiet(lambda: _with_dem(d, s)) == (full, [])
        bl.SAMPLE_CAP = 50                  # a lattice that misses the strip: every valid cell
        assert _quiet(lambda: _with_dem(d, s)) == (full, [])
        bl.SAMPLE_CAP = old
        # a 45 m earth dam (10 m crest, 2.5:1 sides) the model DEM leaves out, its lidar clipped
        # to the footprint on the same datum: its median is the dam, its toes meet the ground
        yy, xx = np.mgrid[0:FNY, 0:FNX].astype(float)
        off = np.abs((xx + 0.5) * FDX - 200.0)
        h = np.clip(45.0 - np.maximum(off - 5.0, 0.0) / 2.5, 0.0, None)
        dam = np.where(h > 0.0, 300.0 + 0.02 * xx * FDX + 0.01 * yy * FDX + h, -9999.0)
        crest, said = _quiet(lambda: _with_dem(d, dam))
        assert len(crest) == 36 and said == [], (len(crest), said)
    finally:
        bl.SAMPLE_CAP = old
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_breaklinedem_far_off_stops_and_a_low_crest_warns():
    d = tempfile.mkdtemp(prefix="boann_bl_far_")
    try:
        # ellipsoidal heights (27 m low) in feet: read as feet
        _stops(lambda: _with_dem(d, (_fine() - 27.0) / FT), ["lidar.asc", "read as feet"])
        # centimetres: 30 km above the model DEM, no datum
        _stops(lambda: _with_dem(d, _fine() * 100.0), ["lidar.asc", "no vertical datum",
                                                         "centimetres"])
        # a crest_z on ellipsoidal heights in metres lies 27 m below the ground: no face, warns
        g = _ground_on_line()
        crest, said = _quiet(lambda: _load(d, [(_line(), {"crest_z": g - 27.0})]))
        assert crest == {} and len(said) == 1 and "line1 (27" in said[0], said
        # a crest just under the ground (a line along a cut) gives no face and no warning
        assert _quiet(lambda: _load(d, [(_line(), {"crest_z": g - 3.0})])) == ({}, [])
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_breakline_inside_the_grid_without_a_face_runs():
    d = tempfile.mkdtemp(prefix="boann_bl_inside_")
    try:
        g = _ground_on_line()
        # a 2 m weir inside a cell, and a levee along the west border: no face, no CRS stop
        weir = [([[XLL + 202.0, YLL + 202.0], [XLL + 204.0, YLL + 202.0]], {"crest_z": g + 2.0})]
        assert _quiet(lambda: _load(d, weir)) == ({}, [])
        edge = [([[XLL, YLL + 20.0], [XLL, YLL + 380.0]], {"crest_z": g + 2.0})]
        assert _quiet(lambda: _load(d, edge)) == ({}, [])
        # a line that only crosses the grid's corner between two vertices outside it meets it
        corner = [([[XLL - 50.0, YLL + 60.0], [XLL + 60.0, YLL - 50.0]], {"crest_z": g + 2.0})]
        _load(d, corner)
        miss = [([[XLL - 50.0, YLL + 30.0], [XLL + 30.0, YLL - 50.0]], {"crest_z": g + 2.0})]
        _stops(lambda: _load(d, miss), ["reaches the model grid"])    # passes outside it
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def boann_breakline_in_feet_stops_a_run_and_the_feet_messages_name_breaklines():
    d = tempfile.mkdtemp(prefix="boann_bl_cli_")
    try:
        par = cases.valley_deck(os.path.join(d, "v"), ny=30, nx=45, dx=20.0, sim_s=60.0,
                                extra=("z_units metres", "xy_units metres",
                                       "breaklinefile bl.geojson"))
        x = 500000.0 + 20.0 * 20
        _geojson(os.path.join(d, "v", "bl.geojson"),
                 [([[x, 5200000.0 + 40.0], [x, 5200000.0 + 560.0]], {"crest_z": 1010.0})])
        try:
            cli.run(par, solver="acc", backend="cpu", quiet=True)
            raise AssertionError("a breakline in feet should stop the run")
        except (cli.CliError, deckio.EngineError) as e:     # `boann run` prints either
            assert "read as feet" in str(e) and "0.3048" in str(e), str(e)
        for axis, words in (("z_units", "breaklinedem and breakline heights"),
                            ("xy_units", "breakline file and a breaklinedem")):
            try:
                deckio.resolve_units({axis: "US survey feet"})
                raise AssertionError("feet should be refused")
            except deckio.EngineError as e:
                assert words in str(e), (axis, str(e))
    finally:
        shutil.rmtree(d, ignore_errors=True)
