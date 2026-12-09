"""3.149.0: culvert connections that do not make HEC-RAS cycle its time step (Absaraka
hec_3137_g14 on HEC-RAS 7.0.2, 12-08: the water in the band cells beside four culvert
connections went over and back under a 1,500-2,000 ft weir crest every step). The flow over the
road takes the 2D equations, the connection line ends where the embankment ends, a guessed
culvert with no road over it is left out, and inverts that were not surveyed sit on the beds of
their cells with no adverse barrel."""
import datetime
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.core import hecras_structures as hs
from nd_breach_runner.core import structures as sm
from nd_breach_runner.tests.registry import need_osgeo, test

EPSG = 2266
X0, Y0 = 2700000.0, 480000.0
HALF = 3000.0
CELL = 100.0
PIX = 16.0
FLOOR, ROAD, CHANNEL = 1000.0, 1006.0, 996.0
EMB_HALF = 500.0                  # the road stands on an embankment only for |x - X0| < this


def _terrain(path, dip=None):
    """Flat ground at FLOOR; a road along y = Y0 (crest 30 ft wide at ROAD, 3:1 sides) on an
    embankment only within EMB_HALF of the channel (beyond it the road is at grade); a channel
    along x = X0 that stops at the road. `dip`: the road cut down to this level across the
    channel (a DEM that already runs the water through the road)."""
    need_osgeo()
    from osgeo import gdal, osr
    gdal.UseExceptions()
    n = int(2 * (HALF + 400) / PIX)
    xs = X0 - HALF - 400 + (np.arange(n) + 0.5) * PIX
    ys = Y0 + HALF + 400 - (np.arange(n) + 0.5) * PIX
    X, Y = np.meshgrid(xs, ys)
    z = np.full(X.shape, FLOOR)
    dy = np.abs(Y - Y0)
    road = np.clip(ROAD - np.maximum(dy - 15.0, 0.0) / 3.0, FLOOR, ROAD)
    road = np.where(np.abs(X - X0) < EMB_HALF, road, np.minimum(road, FLOOR + 0.3))
    z = np.maximum(z, road)
    ch = (np.abs(X - X0) <= 20.0) & (dy > 45.0)
    z[ch] = CHANNEL
    if dip is not None:
        z[(np.abs(X - X0) <= 20.0)] = dip
    ds = gdal.GetDriverByName("GTiff").Create(path, n, n, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((X0 - HALF - 400, PIX, 0, Y0 + HALF + 400, 0, -PIX))
    s = osr.SpatialReference()
    s.ImportFromEPSG(EPSG)
    ds.SetProjection(s.ExportToWkt())
    ds.GetRasterBand(1).WriteArray(z.astype(np.float32))
    ds.GetRasterBand(1).SetNoDataValue(-9999)
    ds = None
    return path


def _perimeter():
    return np.array([[X0 - HALF, Y0 - HALF], [X0 + HALF, Y0 - HALF], [X0 + HALF, Y0 + HALF],
                     [X0 - HALF, Y0 + HALF]])


def _culvert(guess=False, inverts=(997.0, 996.5)):
    ft = hm.FT
    s = sm.Structure("culvert", np.array([[X0, Y0 + 60.0], [X0, Y0 - 60.0]]), width_m=1.2192,
                     height_m=1.2192, shape="box",
                     invert_up_m=None if inverts[0] is None else inverts[0] * ft,
                     invert_dn_m=None if inverts[1] is None else inverts[1] * ft,
                     name="guess_ test" if guess else "test culvert")
    if guess:
        s.source, s.surveyed = "guess", False
    return s


def _connect(tmp, structs, dip=None, env=None):
    tif = _terrain(os.path.join(tmp, "t.tif"), dip)
    old = {k: os.environ.get(k) for k in (env or {})}
    os.environ.update(env or {})
    try:
        return hs.connections(structs, lambda a: np.asarray(a, float).reshape(-1, 2),
                              _perimeter(), CELL, tif, hm.srs_from("EPSG:{}".format(EPSG)),
                              hm.Units(False)), tif
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _length(c):
    a, b = np.asarray(c["line"], float)
    return float(np.hypot(*(b - a)))


@test
def hecras_culvert_overflow_takes_the_2d_equations_by_default():
    tmp = tempfile.mkdtemp()
    try:
        s, _ = _connect(tmp, [_culvert()])
        c = s["exported"][0]
        assert c["overflow_2d"] is True, c
        blk = "\n".join(hm.structure_block(c, datetime.datetime(2026, 12, 8)))
        assert "Conn OverFlow Method 2D=True" in blk, blk
        s, _ = _connect(tmp, [_culvert()], env={hm.STRUCT_OVERFLOW_2D_ENV: "0"})
        blk = "\n".join(hm.structure_block(s["exported"][0], datetime.datetime(2026, 12, 8)))
        assert "Conn OverFlow Method 2D=False" in blk, blk
        readme = "\n".join(hm.structures_readme(type("M", (), {"units": hm.Units(False)})(),
                                                dict(s, source="test")))
        assert "weir equation" in readme and hm.STRUCT_OVERFLOW_2D_ENV in readme
    finally:
        shutil.rmtree(tmp)


@test
def hecras_culvert_connection_ends_where_the_embankment_ends():
    tmp = tempfile.mkdtemp()
    try:
        s, _ = _connect(tmp, [_culvert()])
        c = s["exported"][0]
        L = _length(c)
        # the embankment is EMB_HALF each side: the line ends near it, not 1,000 ft out
        assert 2 * EMB_HALF - 2 * CELL <= L <= 2 * EMB_HALF + 2 * PIX + 1.0, L
        assert any("connection line ended" in n for n in c["notes"]), c["notes"]
        s, _ = _connect(tmp, [_culvert()], env={hm.STRUCT_CLIP_ENV: "0"})
        assert _length(s["exported"][0]) > 1900.0, _length(s["exported"][0])
    finally:
        shutil.rmtree(tmp)


@test
def hecras_guessed_culvert_with_no_road_over_it_is_left_out():
    tmp = tempfile.mkdtemp()
    try:
        # the DEM runs the channel through the road at 996: a 4 ft barrel's top is above it
        s, _ = _connect(tmp, [_culvert(guess=True, inverts=(None, None))], dip=CHANNEL)
        assert not s["exported"] and s["skipped"], s
        assert "guessed culvert" in s["skipped"][0]["why"], s["skipped"]
        # a surveyed culvert there stays (with the old note), and the switch keeps the guess
        s, _ = _connect(tmp, [_culvert(inverts=(None, None))], dip=CHANNEL)
        assert len(s["exported"]) == 1, s
        s, _ = _connect(tmp, [_culvert(guess=True, inverts=(None, None))], dip=CHANNEL,
                        env={hm.DROP_GUESS_NO_FILL_ENV: "0"})
        assert len(s["exported"]) == 1, s
        # with the road there the guess stays
        s, _ = _connect(tmp, [_culvert(guess=True, inverts=(None, None))])
        assert len(s["exported"]) == 1 and s["exported"][0]["guess"], s
        readme = "\n".join(hm.structures_readme(type("M", (), {"units": hm.Units(False)})(),
                                                dict(s, source="test")))
        assert "needs field data" in readme and s["exported"][0]["name"] in readme, readme
    finally:
        shutil.rmtree(tmp)


def _check(up, dn, cmin_up, cmin_dn):
    return {"c": {"faces_rows": [], "barrels": [
        {"station": 10.0, "up_cell": 1, "dn_cell": 2, "cell_min_up": cmin_up,
         "cell_min_dn": cmin_dn}]}}


def _conn(up, dn, seat):
    return [{"name": "c", "weir": [(0.0, 1006.0), (20.0, 1006.0)],
             "culvert": {"inv_up": up, "inv_dn": dn, "seat": seat}}]


@test
def hecras_unsurveyed_inverts_sit_on_their_cells_with_no_adverse_barrel():
    u = hm.Units(False)
    m = hs.FIT_MARGIN_FT
    # perched 2 ft above both beds (as 33RD ST S): lowered to the beds
    conns = _conn(1000.0, 999.4, [True, True])
    ch = hs.fit_to_cells(conns, _check(0, 0, 998.0, 997.5), u, seat=True)
    cv = conns[0]["culvert"]
    assert abs(cv["inv_up"] - (998.0 + m)) < 0.011 and abs(cv["inv_dn"] - (997.5 + m)) < 0.011, cv
    assert len(ch) == 2 and all("bed" in x["why"] for x in ch), ch
    # climbing 3.9 ft (as 31ST ST 3) onto a higher outlet cell: outlet seated, inlet raised to
    # it (no adverse barrel; HEC-RAS refuses an invert below its cell)
    conns = _conn(996.89, 1000.76, [True, True])
    hs.fit_to_cells(conns, _check(0, 0, 996.5, 997.0), u, seat=True)
    cv = conns[0]["culvert"]
    assert abs(cv["inv_dn"] - (997.0 + m)) < 0.011, cv
    assert cv["inv_up"] >= cv["inv_dn"] - 1e-9, cv
    # surveyed inverts are kept; the switch off keeps them all
    conns = _conn(1000.0, 999.4, [False, False])
    assert hs.fit_to_cells(conns, _check(0, 0, 998.0, 997.5), u, seat=True) == []
    conns = _conn(1000.0, 999.4, [True, True])
    assert hs.fit_to_cells(conns, _check(0, 0, 998.0, 997.5), u, seat=False) == []
    assert hs.change_text({"connection": "c", "what": "inv_up", "was": 1.0, "now": 2.0,
                           "cell": None, "cell_min": None, "why": "raised"}, u)


@test
def hecras_culvert_connection_switches_read_the_environment():
    assert hm.struct_overflow_2d({}) is True and hm.struct_overflow_2d(
        {hm.STRUCT_OVERFLOW_2D_ENV: "0"}) is False
    assert hm.drop_guess_no_fill({}) is True and hm.seat_inverts({hm.SEAT_INVERTS_ENV: "off"}) \
        is False
    assert hm.struct_clip_ft({}) == hm.STRUCT_CLIP_FT
    assert hm.struct_clip_ft({hm.STRUCT_CLIP_ENV: "0"}) == 0.0
    for bad in ({hm.STRUCT_CLIP_ENV: "x"}, {hm.STRUCT_CLIP_ENV: "-1"},
                {hm.SEAT_INVERTS_ENV: "maybe"}):
        try:
            hm.struct_clip_ft(bad) if hm.STRUCT_CLIP_ENV in bad else hm.seat_inverts(bad)
        except hm.HecRasModelError:
            continue
        raise AssertionError(bad)
    assert hm.is_guess(_culvert(guess=True)) and not hm.is_guess(_culvert())


@test
def hecras_culvert_barrels_get_their_own_lines_to_the_channel():
    """3.149.0: 'Conn Culvert Barrel=' lines (Barrel GIS Data, as HEC-RAS 6.6 saves them), each
    end at the lowest ground beyond the barrel's half length; the cell checks use those ends."""
    tmp = tempfile.mkdtemp()
    try:
        s, _ = _connect(tmp, [_culvert()])
        c = s["exported"][0]
        cv = c["culvert"]
        assert cv["gis"] and len(cv["gis"]) == cv["barrels"], cv
        assert hm.barrel_ends(c) == [(tuple(u), tuple(d)) for u, d in cv["gis"]]
        blk = "\n".join(hm.structure_block(c, datetime.datetime(2026, 12, 8)))
        assert "Conn Culvert Barrel=1,Barrel #1,2" in blk, blk
        i = blk.index("Conn Culvert Barrel=1")
        assert i < blk.index("Conn Culv Bottom n="), blk
        assert "Depth Blocked" not in blk, blk                     # off unless asked for
        # the ends reach the channel (CHANNEL, below the floor) beyond the road toe
        ground_z = []
        from osgeo import gdal
        ds = gdal.Open(os.path.join(tmp, "t.tif"))
        gt, z = ds.GetGeoTransform(), ds.ReadAsArray()
        ds = None          # close it: Windows cannot replace an open t.tif in the next _connect
        for u, d in cv["gis"]:
            for x, y in (u, d):
                ground_z.append(z[int((y - gt[3]) / gt[5]), int((x - gt[0]) / gt[1])])
        assert max(ground_z) <= CHANNEL + 0.01, ground_z
        u, d = cv["gis"][0]
        assert (u[1] - Y0) * (d[1] - Y0) < 0, cv["gis"]          # one end each side of the road
        # the switch leaves HEC-RAS's default barrels
        s, _ = _connect(tmp, [_culvert()], env={hm.BARREL_GIS_ENV: "0"})
        c = s["exported"][0]
        assert not c["culvert"].get("gis")
        assert "Conn Culvert Barrel" not in "\n".join(hm.structure_block(
            c, datetime.datetime(2026, 12, 8)))
    finally:
        shutil.rmtree(tmp)


@test
def hecras_culvert_depth_blocked_is_an_option_only():
    tmp = tempfile.mkdtemp()
    try:
        s, _ = _connect(tmp, [_culvert()], env={hm.DEPTH_BLOCKED_ENV: "1.0"})
        c = s["exported"][0]
        assert abs(c["culvert"]["depth_blocked"] - 1.0) < 1e-9, c["culvert"]
        blk = "\n".join(hm.structure_block(c, datetime.datetime(2026, 12, 8)))
        assert "Conn Culv Depth Blocked=1" in blk, blk
        assert blk.index("Conn Culv Bottom n=") < blk.index("Conn Culv Depth Blocked="), blk
        # capped below the rise (4 ft box)
        s, _ = _connect(tmp, [_culvert()], env={hm.DEPTH_BLOCKED_ENV: "10"})
        cv = s["exported"][0]["culvert"]
        assert abs(cv["depth_blocked"] - hm.BLOCKED_MAX_FRAC * cv["rise"]) < 0.01, cv
        assert hm.depth_blocked_ft({}) == 0.0
        for bad in ("x", "-1"):
            try:
                hm.depth_blocked_ft({hm.DEPTH_BLOCKED_ENV: bad})
            except hm.HecRasModelError:
                continue
            raise AssertionError(bad)
    finally:
        shutil.rmtree(tmp)
