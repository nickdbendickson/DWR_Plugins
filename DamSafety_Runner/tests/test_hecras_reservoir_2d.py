"""3.116.0 (PierreD 2026-12-01, Soukup DWR-2653 on HEC-RAS 6.6): the HEC-RAS export holds the
reservoir inside the 2D area (its bed carved to the storage curve where the DEM holds less, an
IC point at the starting pool, the dam a 2D-to-2D connection on the crest), the breach starts
at 0:00 after the 2D warm-up, the 2D area below the dam is split along the dam line only (the
crest line extended across the whole model cut off a valley that bends back), the solver
takes HEC's default 20 iterations, and the storage table never repeats a row (Absaraka: two
0.00 acre-ft rows and HEC-RAS refused the storage area).

Synthetic data only (test_hecras_p0's valley); runs in the Runner suite (run_tests.py)."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import breach as br
from nd_breach_runner.core import hecras_breaklines as hbl
from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.core import hecras_solver as hs
from nd_breach_runner.core.units import ACFT
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests import test_hecras_p0 as p0


def _lines(path, *prefixes):
    with open(path, encoding="ascii", newline="") as f:
        t = f.read()
    assert "\r\n" in t
    return [ln for ln in t.replace("\r", "").split("\n") if ln.startswith(prefixes)]


@test
def hecras_res2d_storage_table_never_repeats_a_row():
    # a small pool: the bottom rows' volumes round to 0.00 acre-ft in the .g01's 8-character
    # fields; each written row must be above the one before (HEC-RAS refuses the table)
    dam = br.DamData(dam_id="T", dam_height_ft=40.0, storage_top_acft=3.0,
                     top_of_dam_ft=1500.0, surface_area_top_ac=0.5)
    ev, res = hm.storage_curve(dam, hm.Units(False))
    e = [a for a, _ in ev]
    v = [b for _, b in ev]
    assert all(b > a for a, b in zip(e, e[1:])), e
    assert all(b > a for a, b in zip(v, v[1:])), v
    assert v[0] == 0.0 and abs(e[0] - 1460.0) < 0.01, ev[:3]
    assert any(abs(a - 1500.0) < 0.01 for a in e), "the top of dam row is in the table"
    # what is written is what the list holds
    assert [float(hm.f8(x)) for x in v] == v and [float(hm.f8(x)) for x in e] == e
    # the old table had the repeat (the bug)
    raw = [float(hm.f8(round(float(res.volume(z * 0.3048)) / ACFT, 3)))
           for z in np.linspace(1460.0, 1470.0, 40)]
    assert raw.count(0.0) > 1
    # a big dam keeps every row
    big = br.DamData(dam_id="T", dam_height_ft=40.0, storage_top_acft=30000.0,
                     top_of_dam_ft=1500.0, surface_area_top_ac=1500.0)
    ev2, _ = hm.storage_curve(big, hm.Units(False))
    assert len(ev2) >= 35, len(ev2)


@test
def hecras_res2d_solver_defaults_to_hec_20_iterations():
    s = hs.settings({}, environ={})
    assert s["max_iter"] == 20 and hs.DEFAULTS["max_iter"] == 20
    assert s["ic_time_hr"] == 0.5 and s["ic_ramp_frac"] == 0.5
    assert hm.BREACH_WARMUP_HR == 0.0


def _model_2d():
    m = hm.Model()
    m.name, m.title = "T", "T breach"
    m.perimeter = [(0.0, 0.0), (1000.0, 0.0), (1000.0, 2000.0), (0.0, 2000.0)]
    m.points = np.array([[100.0, 100.0], [900.0, 1900.0]])
    m.reservoir = [(100.0, 1200.0), (900.0, 1200.0), (900.0, 1900.0), (100.0, 1900.0)]
    m.elev_volume = [(1000.0, 0.0), (1010.0, 100.0)]
    m.conn_line = [(0.0, 1000.0), (1000.0, 1000.0)]
    m.weir = [(0.0, 1010.0), (1000.0, 1010.0)]
    m.bc_line = [(0.0, 10.0), (0.0, 20.0)]
    m.initial_wse = 1010.0
    m.reservoir_mode = "2d"
    m.ic_points = [(hm.IC_POINT_NAME, 500.0, 1500.0)]
    return m


@test
def hecras_res2d_writers_ic_point_and_2d_to_2d_dam():
    m = _model_2d()
    g = hm.geometry_text(m).split("\r\n")
    assert [ln for ln in g if ln.startswith("Storage Area=")] == \
        ["Storage Area=" + hm.name16(hm.AREA_NAME) + ",500,1000"]
    assert "Connection Up SA=" + hm.name16(hm.AREA_NAME) in g
    assert "Connection Dn SA=" + hm.name16(hm.AREA_NAME) in g
    assert "Conn OverFlow Method 2D=True" in g
    # Soukup run3 (HEC-RAS 6.6 read these): after the BC lines, then a blank line
    k = g.index("IC Point Name=Reservoir pool")
    assert g[k + 1] == "IC Point Position=500,1500" and g[k + 2] == ""
    assert g[k - 1].startswith("BC Line Text Position=")
    assert not [ln for ln in g if ln.startswith("Storage Area Vol Elev")]
    u = hm.unsteady_text(m).split("\r\n")
    assert u[3] == "IC Point Elev=Reservoir pool,1010", u[:5]
    assert not [ln for ln in u if ln.startswith(("Initial Storage Elev", "Lateral Inflow"))]
    assert [ln for ln in u if ln.startswith("Boundary Location=")] == [
        "Boundary Location=" + ",".join([" " * 16, " " * 16, " " * 8, " " * 8, " " * 16,
                                          hm.name16(hm.AREA_NAME), " " * 16,
                                          hm.name32(hm.BC_NAME)])]
    m.inflow = ("1HOUR", [0.0, 1.0])
    try:
        hm.unsteady_text(m)
    except hm.HecRasModelError as e:
        assert "storage_area" in str(e)
    else:
        raise AssertionError("an inflow needs the storage area")
    # the storage area model is as before
    m.inflow, m.reservoir_mode, m.ic_points = None, "storage_area", []
    g = hm.geometry_text(m).split("\r\n")
    assert "Connection Up SA=" + hm.name16(hm.SA_NAME) in g
    assert not [ln for ln in g if ln.startswith("IC Point")]
    assert hm.unsteady_text(m).split("\r\n")[3].startswith("Initial Storage Elev=Reservoir")


@test
def hecras_piping_breach_takes_the_weir_equation_at_the_dam():
    # HEC-RAS 6.6 reports pipe flow but moves no water when the dam takes the 2D equations
    def line(m):
        got = [ln for ln in hm.geometry_text(m).split("\r\n")
               if ln.startswith("Conn OverFlow Method 2D=")]
        assert len(got) == 1, got
        return got[0].split("=")[1]
    keep = os.environ.pop(hm.DAM_OVERFLOW_2D_ENV, None)
    try:
        m = _model_2d()
        m.breach = {"piping": True}
        assert line(m) == "False"
        m.breach = {"piping": False}
        assert line(m) == "True"
        os.environ[hm.DAM_OVERFLOW_2D_ENV] = "0"
        assert line(m) == "False"
        os.environ[hm.DAM_OVERFLOW_2D_ENV] = "1"
        m.breach = {"piping": True}
        assert line(m) == "True"
    finally:
        os.environ.pop(hm.DAM_OVERFLOW_2D_ENV, None)
        if keep is not None:
            os.environ[hm.DAM_OVERFLOW_2D_ENV] = keep


@test
def hecras_res2d_connection_cells_on_either_side():
    # a line inside a mesh: the cells left of it and right of it
    xs = np.arange(5.0, 100.0, 10.0)
    pts = np.array([(x, y) for x in xs for y in (45.0, 55.0, 35.0, 65.0)])
    per = np.array([(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)])
    line = [(0.0, 50.0), (100.0, 50.0)]
    left = hbl.connection_cells(pts, per, line, 1.0, face_side=1)
    right = hbl.connection_cells(pts, per, line, 1.0, face_side=-1)
    assert len(left) == len(right) == 10
    assert all(pts[c][1] == 55.0 for c, _, _ in left), [pts[c] for c, _, _ in left]
    assert all(pts[c][1] == 45.0 for c, _, _ in right)
    assert abs(left[0][1]) < 1e-9 and abs(left[-1][2] - 100.0) < 1e-9


@test
def hecras_res2d_split_keeps_a_valley_that_bends_back():
    if p0._skip():
        return
    from osgeo import ogr  # noqa: F401
    rect = lambda x0, y0, x1, y1: hm._polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    # the valley runs south from the dam (y = 0), bends east and comes back north past the
    # dam's line (x 900-1100), the old cut (the dam line extended across the model) took it
    dom = rect(-100, -1000, 100, 300).Union(rect(-100, -1000, 1100, -800)).Union(
        rect(900, -1000, 1100, 500))
    ring, how = hm.split_below_dam(dom, np.array([(-100.0, 0.0), (100.0, 0.0)]),
                                   np.array([0.0, -50.0]), np.array([0.0, 50.0]),
                                   np.array([0.0, 1.0]), 10.0, 500.0)
    poly = hm._polygon([tuple(q) for q in ring])
    assert poly.Contains(hm._point(1000.0, 200.0)) and poly.Contains(hm._point(1000.0, -900.0))
    assert not poly.Contains(hm._point(0.0, 200.0))
    assert how == "split along the dam line"
    # the valley reaches round to the reservoir side: the ground upstream of the line goes too
    dom2 = dom.Union(rect(-100, 300, 1100, 500))
    ring, how = hm.split_below_dam(dom2, np.array([(-100.0, 0.0), (100.0, 0.0)]),
                                   np.array([0.0, -50.0]), np.array([0.0, 50.0]),
                                   np.array([0.0, 1.0]), 10.0, 600.0)
    poly = hm._polygon([tuple(q) for q in ring])
    assert not poly.Contains(hm._point(0.0, 50.0)) and poly.Contains(hm._point(1000.0, 200.0))
    assert "taken off too" in how, how


def _build(folder, **opts):
    return hm.build_model(folder, out_folder=os.path.join(folder, "model"), options=opts)


@test
def hecras_res2d_build_holds_the_reservoir_in_the_2d_area():
    if p0._skip():
        return
    d = tempfile.mkdtemp()
    try:
        p0._run(d)
        r = _build(d)
        m, info, paths = r["model"], r["info"], r["paths"]
        assert m.reservoir_mode == "2d" and info["reservoir"]["used"] == "2d", info["reservoir"]
        g = _lines(paths["g01"], "Storage Area=", "Connection Up SA=", "Connection Dn SA=",
                   "IC Point")
        assert g[0].startswith("Storage Area=" + hm.name16(hm.AREA_NAME)) and \
            not [ln for ln in g if ln.startswith("Storage Area=" + hm.name16(hm.SA_NAME))], g
        assert "Connection Up SA=" + hm.name16(hm.AREA_NAME) in g
        assert "IC Point Name=Reservoir pool" in g
        u = _lines(paths["u01"], "IC Point Elev=", "Initial Storage Elev=", "Lateral Inflow")
        assert u == ["IC Point Elev=Reservoir pool,{}".format(hm.num(m.initial_wse, 3))], u
        # the breach at 0:00 after the 0.5 h warm-up HEC-RAS runs before t = 0
        assert _lines(paths["p01"], "Breach Start=") == \
            ["Breach Start=False,,01JAN2000,0000,False,,,0"]
        assert _lines(paths["p01"], "UNET D2 TotalICTime=") == ["UNET D2 TotalICTime=0.5"] * 2
        assert _lines(paths["p01"], "UNET D2 Max Iterations=") == \
            ["UNET D2 Max Iterations= 20 "] * 2
        assert info["breach_start"]["start_hr"] == 0.0
        for k in ("g01", "u01", "p01"):
            assert p0.unknown_keywords(paths[k]) == set(), (k, p0.unknown_keywords(paths[k]))
        # the dam line and the IC point inside the 2D area; the pool's ground under the IC
        per = np.asarray(m.perimeter)
        cl = np.asarray(m.conn_line)
        assert hbl.inside(cl[:, 0], cl[:, 1], per).all()
        ic = np.array([[m.ic_points[0][1], m.ic_points[0][2]]])
        assert hbl.inside(ic[:, 0], ic[:, 1], per).all()
        assert info["reservoir"]["ic_point"]["ground"] < m.initial_wse
        assert float(hbl.poly_dist(ic[:, 0], ic[:, 1], cl)[0]) >= hm.RES2D_IC_DAM_CELLS * m.cell
        # the reservoir is upstream of the dam: north of it in the synthetic valley
        assert ic[0, 1] > max(cl[:, 1])
        assert info["reservoir"]["area"] > info["reservoir"]["area_below_dam"]
        # a pair of points across the dam line (cells on both sides of the connection)
        pts = np.asarray(m.points)
        dd = hbl.poly_dist(pts[:, 0], pts[:, 1], cl)
        near = pts[dd < m.conn_cellsize[0]]
        a, b = cl[0], cl[-1]
        side = np.sign((b[0] - a[0]) * (near[:, 1] - a[1]) - (b[1] - a[1]) * (near[:, 0] - a[0]))
        assert (side > 0).sum() >= 10 and (side < 0).sum() >= 10, (side > 0).sum()
        # the breach cells on both sides reach the invert
        bc = info["site"]["breach_cells"]
        assert bc["ok"] and len(bc["sides"]) == 2 and all(s["ok"] for s in bc["sides"]), bc
        assert info["site"]["breach_cut"]["upstream_length"] > 0
        # no outflow line on the reservoir
        for q in [m.bc_line] + [o_["line"] for o_ in m.outflow_lines]:
            q = np.asarray(q)
            assert (q[:, 1] < min(cl[:, 1])).all(), q
        # the synthetic valley holds far more than the 600 acre-ft curve: a warning, no carve
        assert info["reservoir"]["pool_volume_acft"] > 600.0 * 1.25
        assert any(n.startswith("WARNING: CHECK THE RESERVOIR") for n in r["notes"])
        assert not info["reservoir"]["carve"]["applied"]
        txt = open(paths["readme"], encoding="utf-8").read()
        assert "with the reservoir inside the 2D flow area" in txt
        assert "| Breach start | at 0 h (set time) | sunny day: the breach starts at 0:00, " \
            "after a 0.5 h 2D warm-up" in txt, txt
        assert "| Reservoir | in the 2D area:" in txt
        # the old layout on request: a storage area, no warm-up (it would drain the pool past
        # the dam before t = 0), the breach at 0:00 too
        r2 = _build(d, reservoir="storage_area")
        m2, p2 = r2["model"], r2["paths"]
        assert m2.reservoir_mode == "storage_area" and not m2.ic_points
        assert "Connection Up SA=" + hm.name16(hm.SA_NAME) in _lines(p2["g01"],
                                                                     "Connection Up SA=")
        assert _lines(p2["u01"], "Initial Storage Elev=")
        assert _lines(p2["p01"], "UNET D2 TotalICTime=") == ["UNET D2 TotalICTime="] * 2
        assert _lines(p2["p01"], "Breach Start=") == \
            ["Breach Start=False,,01JAN2000,0000,False,,,0"]
        assert any("2D warm-up off" in n for n in r2["notes"])
        # ... unless the warm-up is asked for
        r3 = _build(d, reservoir="storage_area", solver={"ic_time_hr": 0.25})
        assert _lines(r3["paths"]["p01"], "UNET D2 TotalICTime=") == \
            ["UNET D2 TotalICTime=0.25"] * 2
        for bad in ({"reservoir": "lake"},):
            try:
                _build(d, **bad)
            except hm.HecRasModelError:
                pass
            else:
                raise AssertionError(bad)
    finally:
        shutil.rmtree(d)


@test
def hecras_res2d_bed_carved_to_the_curve_where_the_dem_holds_less():
    if p0._skip():
        return
    d = tempfile.mkdtemp()
    try:
        # the synthetic valley holds about 5,900 acre-ft below the top of dam within the
        # carve's footprint: a 9,000 acre-ft dam needs its bed lowered
        p0._run(d, dam=p0._dam(storage_top_acft=9000.0))
        r = _build(d)
        info = r["info"]
        c = info["reservoir"]["carve"]
        assert c["applied"], c
        assert c["after"]["volume_top_acft"] > c["before"]["volume_top_acft"]
        assert c["terrain_cells_lowered"] > 0
        assert os.path.exists(os.path.join(d, "model", "GIS", "Reservoir carve depth.tif"))
        assert any(n.startswith("Reservoir bed carved to the storage curve") for n in r["notes"])
        # off on request: the terrain holds less
        r0 = _build(d, reservoir_carve_hec="off")
        assert not r0["info"]["reservoir"]["carve"]["applied"]
        assert r0["info"]["reservoir"]["pool_volume_acft"] < \
            info["reservoir"]["pool_volume_acft"]
    finally:
        shutil.rmtree(d)


# --- 3.120.0 (Soukup run4 on 3.116.0, 2026-12-01: HEC-RAS's initial fill of the pool ran round
# a 220 ft dam connection through the spillway saddle and put 10,446 acre-ft in the valley below
# the dam at 0:00; a lake arm bending round past the dam point was left out; the 2D area was cut
# to 1,900 of run3's 12,600 acres) -------------------------------------------------------------

def _run_ground(d, extra, **kw):
    """test_hecras_p0's synthetic run with its ground changed by extra(X, Y, z)."""
    old = p0._ground

    def ground(X, Y, hill=True):
        return extra(X, Y, old(X, Y, hill=hill))
    p0._ground = ground
    try:
        return p0._run(d, **kw)
    finally:
        p0._ground = old


def _to_model(info, pts):
    from osgeo import osr
    a, b = osr.SpatialReference(), osr.SpatialReference()
    a.ImportFromEPSG(26914)
    b.ImportFromWkt(info["model_wkt"])
    for s_ in (a, b):
        s_.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    t = osr.CoordinateTransformation(a, b)
    return np.array([t.TransformPoint(float(x), float(y))[:2] for x, y in pts])


def _spill_and_arm(X, Y, z):
    """A spillway channel at 308 m (the top of dam is 310 m) round the east abutment: in from
    the pool at y = Y0 + 100, down past the dam's line at x = X0 + 700..740, back to the valley
    at y = Y0 - 300; and a lake arm at 304 m off the pool to the west that bends round south
    past the dam's line at x = X0 - 900 (walled off from the valley by high ground)."""
    X0, Y0 = p0.X0, p0.Y0
    spill = ((((np.abs(Y - (Y0 + 100)) <= 20) | (np.abs(Y - (Y0 - 300)) <= 20)) &
              (X >= X0 + 300) & (X <= X0 + 740)) |
             ((X >= X0 + 700) & (X <= X0 + 740) & (Y <= Y0 + 120) & (Y >= Y0 - 320)))
    arm = (((np.abs(Y - (Y0 + 150)) <= 30) & (X <= X0 - 300) & (X >= X0 - 930)) |
           ((np.abs(X - (X0 - 900)) <= 30) & (Y <= Y0 + 180) & (Y >= Y0 - 200)))
    z = np.where(spill, np.minimum(z, 308.0), z)
    return np.where(arm, np.minimum(z, 304.0), z)


@test
def hecras_res2d_dam_line_sealed_past_a_spillway_channel_lake_arm_kept():
    if p0._skip():
        return
    d = tempfile.mkdtemp()
    try:
        _run_ground(d, _spill_and_arm)
        r = _build(d)
        m, info = r["model"], r["info"]
        res = info["reservoir"]
        assert m.reservoir_mode == "2d" and res["used"] == "2d", res
        seal = res["seal"]
        assert seal["level_is"] == "the top of dam" and seal["high_ground"] == [True, True]
        assert seal["tries"] >= 2, seal          # the first stop leaked round the abutment
        # the connection runs on past the spillway channel to the east, not past the lake arm
        # to the west
        cl = np.asarray(m.conn_line)
        ch = _to_model(info, [(p0.X0 + 740.0, p0.Y0), (p0.X0 - 870.0, p0.Y0)])
        assert cl[:, 0].max() > ch[0, 0] and cl[:, 0].min() > ch[1, 0], (cl[[0, -1]], ch)
        assert seal["connection"] > seal["dam_line"] + 2 * 400.0 / 0.3048, seal
        # the dam's weir is at or above the top of dam everywhere but the breach (no spillway
        # notch given), so the pool starts held behind it
        assert min(z for _, z in m.weir) >= m.initial_wse - 0.01, m.weir
        # the lake arm (south of the dam's line) is in the reservoir outline and the 2D area
        arm = _to_model(info, [(p0.X0 - 900.0, p0.Y0 - 150.0)])
        assert hbl.inside(arm[:, 0], arm[:, 1], np.asarray(m.reservoir)).all()
        assert hbl.inside(arm[:, 0], arm[:, 1], np.asarray(m.perimeter)).all()
        # the 2D area is not cut at the dam: the valley below it and the pool are one area,
        # the dam line inside it
        per = np.asarray(m.perimeter)
        assert hbl.inside(cl[:, 0], cl[:, 1], per).all()
        below = _to_model(info, [(p0.X0, p0.Y0 - 3000.0)])
        assert hbl.inside(below[:, 0], below[:, 1], per).all()
        assert any(n.startswith("Dam connection (reservoir in the 2D area): run on")
                   for n in r["notes"]), r["notes"]
        assert not any("CHECK THE DAM CONNECTION" in n for n in r["notes"])
    finally:
        shutil.rmtree(d)


@test
def hecras_res2d_pool_round_the_dam_falls_back_to_the_storage_area():
    if p0._skip():
        return
    d = tempfile.mkdtemp()
    try:
        # low ground (305 m, the top of dam is 310 m) east of the dam from the pool to the
        # valley: no high ground for the dam line to reach, so the pool would fill the valley
        X0, Y0 = p0.X0, p0.Y0
        _run_ground(d, lambda X, Y, z: np.where(
            (X >= X0 + 260) & (X <= X0 + 2500) & (np.abs(Y - Y0) <= 400), np.minimum(z, 305.0),
            z))
        r = _build(d)
        m, res = r["model"], r["info"]["reservoir"]
        assert m.reservoir_mode == "storage_area" and not m.ic_points, res
        assert res["asked"] == "2d" and res["used"] == "storage_area", res
        assert "reaches the valley below the dam round the dam connection" in res["why"], res
        assert any(n.startswith("WARNING: Reservoir: a storage area (SA/2D dam connection), "
                                "because the reservoir could not be held in the 2D area")
                   for n in r["notes"]), r["notes"]
        g = _lines(r["paths"]["g01"], "Connection Up SA=")
        assert g == ["Connection Up SA=" + hm.name16(hm.SA_NAME)], g
        assert not os.path.exists(os.path.join(d, "model", "GIS", "Reservoir carve depth.tif"))
    finally:
        shutil.rmtree(d)


@test
def hecras_res2d_seal_helpers():
    # the ground along each end: high from 100, a dip at 200..240, high again
    z = np.full((10, 150), 300.0)
    xs = (np.arange(150) + 0.5) * 10.0
    for j, x in enumerate(xs):
        if 600 <= x <= 1000 or x >= 1040 or x <= 400:
            z[:, j] = 312.0
    line = np.array([(500.0, 50.0), (560.0, 50.0)])
    ends = hm.seal_stops(line, z, 0.0, 100.0, 10.0, 310.0, 30.0, 700.0, np.array([1.0, 0.0]))
    (t0, s0), (t1, s1) = ends
    assert np.allclose(t0, [-1.0, 0.0]) and np.allclose(t1, [1.0, 0.0])
    # west: high ground from x 400 (100 past the start), held 30
    assert s0 and abs(s0[0] - 130.0) <= 10.0, s0
    # east: high from 600 (40 past the end), then past the dip at 1000..1040
    assert len(s1) == 2 and abs(s1[0] - 70.0) <= 10.0 and abs(s1[1] - 510.0) <= 10.0, s1
    # a line whose ends are on the high ground already (given back as built) stops there
    on = hm.seal_stops(np.array([(620.0, 50.0), (900.0, 50.0)]), z, 0.0, 100.0, 10.0, 310.0,
                       30.0, 700.0, np.array([1.0, 0.0]))
    assert on[0][1][0] == 0.0 and on[1][1][0] == 0.0, on
    assert abs(on[0][1][1] - 250.0) <= 10.0 and abs(on[1][1][1] - 170.0) <= 10.0, on
    ext = hm.extend_line(line, t0, s0[0], t1, s1[1])
    assert len(ext) == 4 and abs(ext[0, 0] - (500.0 - s0[0])) < 1e-9
    assert abs(ext[-1, 0] - (560.0 + s1[1])) < 1e-9
    w = hm.wall_mask(z.shape, 0.0, 100.0, 10.0, ext, 7.5)
    assert w[5, 60] and w[5, 40] and not w[0, 60] and not w[5, 30]
    # the pool fill stops at the wall
    zc = np.full((20, 20), 300.0)
    region = np.ones_like(zc, bool)
    seed = np.zeros_like(zc, bool)
    seed[2, 10] = True
    wall = np.array([(-10.0, 100.0), (210.0, 100.0)])          # across the whole grid
    f = hm.pool_fill(zc, 0.0, 200.0, 10.0, 305.0, wall, region, seed)
    assert f[0:9].all() and not f[11:].any()
    f2 = hm.pool_fill(zc, 0.0, 200.0, 10.0, 305.0, wall[:, :] * [0.5, 1.0], region, seed)
    assert f2[15].any()                                         # round a short wall
    assert hm.pool_fill(zc, 0.0, 200.0, 10.0, 299.0, wall, region, seed) is None
