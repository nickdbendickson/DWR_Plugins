"""3.166.0: the Bugbot findings on the Absaraka HEC-RAS export (DWR #723, Runner 3.160.0-3.162.0).

* domain_extent: a box that only touches the 2D area (a shared corner or edge, or a sliver
  thinner than a cell) left the union in two pieces; the mesh keeps only the ring with the dam,
  so the box was dropped without a word. widen_domain now raises unless the box overlaps the piece
  of the area with the dam by more than a cell and ends up in one polygon with it (an area that is
  several pieces already is fine: the mesh keeps the dam's piece);
* corner merge: the protected-point mask (breaklines, dam row, bands' first rows) is handed to it
  (it was not: it could delete breakline points), carried through the structure breaklines;
* corner merge: every cell near the merge is held to the 8-face limit (not the merged cell
  alone); a neighbourhood Qhull cannot be built on leaves the corner instead of stopping
  the export; the corner merge runs before the structure alignment check, which reads the final
  points;
* bridge openings: the bed under the crossing is sampled on a grid of at most 3 ft with the
  culvert line on it, whatever the terrain cell.

Synthetic geometry only (no HEC-RAS, no solver)."""
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import hecras_bridges as hbr
from nd_breach_runner.core import hecras_corners as hco
from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.tests.registry import need_osgeo, test
from nd_breach_runner.tests.test_hecras_a3_fixes import (LINES, PER, _corner_points,
                                                         _corner_raster)


# ------------------------------------------------------------------------- widen_domain

def _square():
    return hm._polygon([(0.0, 0.0), (1000.0, 0.0), (1000.0, 1000.0), (0.0, 1000.0)])


@test
def v3166_widen_domain_refuses_a_box_that_only_touches_the_area():
    need_osgeo()
    srs = hm.srs_from("EPSG:2266")
    dom = _square()
    # a shared edge, a shared corner, a sliver thinner than a cell: the union would be (or
    # barely be) a multipolygon and the mesh would drop the box
    for box in ((1000.0, 0.0, 2000.0, 1000.0), (1000.0, 1000.0, 2000.0, 2000.0),
                (1000.0 - 10.0, 0.0, 2000.0, 1000.0), (-500.0, 1000.0, 500.0, 1500.0)):
        try:
            hm.widen_domain(dom, box + (None,), srs, 250.0)
        except hm.HecRasModelError as e:
            assert "touches" in str(e) and "overlap" in str(e), str(e)
        else:
            raise AssertionError("a box that only touches the 2D area must be refused: {}"
                                 .format(box))
    # the corner-sharing union really is two pieces without the check (what Bugbot found)
    corner = hm._polygon([(1000.0, 1000.0), (2000.0, 1000.0), (2000.0, 2000.0),
                          (1000.0, 2000.0)])
    assert dom.Intersects(corner) and dom.Union(corner).GetGeometryName() == "MULTIPOLYGON"


@test
def v3166_widen_domain_takes_a_box_that_overlaps_by_more_than_a_cell():
    need_osgeo()
    srs = hm.srs_from("EPSG:2266")
    dom = _square()
    # overlapping by two cells (500 ft of a 250 ft cell): one polygon, the box honoured
    new, info = hm.widen_domain(dom, (500.0, 250.0, 3000.0, 750.0, None), srs, 250.0)
    assert new.GetGeometryName() == "POLYGON", new.GetGeometryName()
    assert abs(info["area_before"] - 1e6) < 1 and abs(info["area_after"] - 2.0e6) < 1, info
    env = new.GetEnvelope()
    assert env[1] >= 3000.0 - 1e-6, env                 # reaches the box's far side
    # a box inside the area changes nothing and is not an error
    new, info = hm.widen_domain(dom, (100.0, 100.0, 900.0, 900.0, None), srs, 250.0)
    assert abs(info["area_after"] - info["area_before"]) < 1, info
    # a far box is still "does not touch"
    try:
        hm.widen_domain(dom, (5000.0, 5000.0, 6000.0, 6000.0, None), srs, 250.0)
    except hm.HecRasModelError as e:
        assert "does not touch" in str(e)
    else:
        raise AssertionError("a box away from the 2D area must be refused")


# ----------------------------------------------------------------------- corner merge

def _block(pts):
    """The seven points of the corner block the merge removes (test_hecras_a3_fixes)."""
    want = {(75.0, 25.0), (25.0, 75.0), (75.0, 75.0), (125.0, 25.0), (25.0, 125.0),
            (125.0, 75.0), (75.0, 125.0)}
    return np.array([tuple(p) in want for p in pts])


@test
def v3166_widen_domain_takes_a_box_on_the_dam_piece_of_a_multipolygon_area():
    need_osgeo()
    from osgeo import ogr
    srs = hm.srs_from("EPSG:2266")
    far = hm._polygon([(5000.0, 0.0), (6000.0, 0.0), (6000.0, 1000.0), (5000.0, 1000.0)])
    dom = ogr.Geometry(ogr.wkbMultiPolygon)
    dom.AddGeometry(_square())
    dom.AddGeometry(far)
    dam = (500.0, 500.0)
    # joins the piece with the dam: accepted although the area stays two pieces
    new, info = hm.widen_domain(dom, (500.0, 250.0, 3000.0, 750.0, None), srs, 250.0, dam_xy=dam)
    assert new.GetGeometryCount() == 2 and abs(info["area_after"] - info["area_before"] - 1.0e6) < 1
    # without the dam it is the largest piece (the first when equal): the same answer
    hm.widen_domain(dom, (500.0, 250.0, 3000.0, 750.0, None), srs, 250.0)
    # joins only the piece away from the dam: the mesh would drop it, so it is refused
    try:
        hm.widen_domain(dom, (4000.0, 250.0, 5500.0, 750.0, None), srs, 250.0, dam_xy=dam)
    except hm.HecRasModelError as e:
        assert "dam" in str(e)
    else:
        raise AssertionError("a box that joins only the piece without the dam must be refused")
    # a box bridging both pieces joins them: one polygon with the dam, accepted
    new, _ = hm.widen_domain(dom, (500.0, 250.0, 5500.0, 750.0, None), srs, 250.0, dam_xy=dam)
    assert new.GetGeometryName() == "POLYGON", new.GetGeometryName()


@test
def v3166_widen_domain_checks_the_union_after_simplifying_it():
    need_osgeo()
    srs = hm.srs_from("EPSG:2266")
    dom = _square()
    # a join thicker than a cell survives the simplifying the build does, and is still one polygon
    new, _ = hm.widen_domain(dom, (500.0, 250.0, 3000.0, 750.0, None), srs, 250.0,
                             simplify=250.0 / 4.0)
    assert new.GetGeometryName() == "POLYGON"
    # a neck that the simplifying removes is caught after it, not passed on silently
    from osgeo import ogr
    orig = ogr.Geometry.Simplify
    ogr.Geometry.Simplify = lambda self, tol: _split_in_two(self)
    try:
        try:
            hm.widen_domain(dom, (500.0, 250.0, 3000.0, 750.0, None), srs, 250.0, simplify=1.0)
        except hm.HecRasModelError as e:
            assert "one connected area" in str(e), str(e)
        else:
            raise AssertionError("a union the simplifying splits must be refused")
    finally:
        ogr.Geometry.Simplify = orig


@test
def v3166_widen_domain_simplify_moving_an_edge_is_not_a_split():
    need_osgeo()
    srs = hm.srs_from("EPSG:2265")
    # the area's top edge climbs 131 ft over 2,000; the box crosses it at a shallow angle, so
    # Simplify(25) drops that corner and moves the box's edge in by up to 25 ft: still one polygon
    dom = hm._polygon([(0.0, 0.0), (2000.0, 0.0), (2000.0, 1131.2), (0.0, 1000.0)])
    box = (358.76, 1033.69, 2003.55, 1359.12, None)
    plain, _ = hm.widen_domain(dom, box, srs, 100.0, dam_xy=(100.0, 100.0))
    new, info = hm.widen_domain(dom, box, srs, 100.0, dam_xy=(100.0, 100.0), simplify=25.0)
    assert new.GetGeometryName() == "POLYGON" and plain.GetGeometryName() == "POLYGON"
    assert abs(new.GetArea() - plain.GetArea()) < 0.01 * plain.GetArea(), info
    # the same over a sweep of slopes and boxes: never refused, never more than one piece
    rs = np.random.RandomState(2)
    kept = 0
    for _ in range(150):
        sl = rs.uniform(0.01, 0.12)
        d = hm._polygon([(0.0, 0.0), (2000.0, 0.0), (2000.0, 1000.0 + sl * 2000.0),
                         (0.0, 1000.0)])
        bx0, by0 = rs.uniform(300.0, 1200.0), rs.uniform(1000.0, 1000.0 + sl * 1200.0)
        b = (bx0, by0, bx0 + rs.uniform(1500.0, 3000.0), by0 + rs.uniform(300.0, 500.0), None)
        try:
            n, _ = hm.widen_domain(d, b, srs, 100.0, dam_xy=(100.0, 100.0), simplify=25.0)
        except hm.HecRasModelError as e:
            assert "only touches" in str(e), (b, str(e))      # too thin an overlap: fair
            continue
        kept += 1
        assert n.GetGeometryCount() == 1, b
    assert kept > 100, kept


@test
def v3166_widen_domain_takes_a_box_given_in_another_crs_after_simplifying():
    need_osgeo()
    srs = hm.srs_from("EPSG:2265")
    c = hm.transformer(hm.srs_from("EPSG:4326"), srs)(
        np.array([[-100.5, 47.5], [-100.3, 47.5], [-100.3, 47.7], [-100.5, 47.7]]))
    x0, y0 = c.min(axis=0)
    x1, y1 = c.max(axis=0)
    xm = 0.5 * (x0 + x1)
    dom = hm._polygon([(x0 - 3000.0, y0 - 3000.0), (xm, y0 - 3000.0), (xm, y1 + 3000.0),
                       (x0 - 3000.0, y1 + 3000.0)])
    for simp in (None, 125.0, 500.0):
        new, info = hm.widen_domain(dom, (-100.5, 47.5, -100.3, 47.7, "EPSG:4326"), srs, 500.0,
                                    dam_xy=(x0, y0), simplify=simp)
        assert new.GetGeometryName() == "POLYGON" and info["crs"] == "EPSG:4326", simp
        assert new.Intersects(hm._point(x1 - 1000.0, y1 - 1000.0)), simp


def _split_in_two(g):
    from osgeo import ogr
    out = ogr.Geometry(ogr.wkbMultiPolygon)
    out.AddGeometry(_square())
    out.AddGeometry(hm._polygon([(2000.0, 0.0), (3000.0, 0.0), (3000.0, 1000.0),
                                 (2000.0, 1000.0)]))
    return out


@test
def v3166_corner_merge_never_removes_a_protected_point():
    units = hm.Units(False)
    pts = _corner_points()
    blk = _block(pts)
    assert blk.sum() == 7
    # nothing protected: the block goes (the 3.162.0 result)
    out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units)
    assert info["points_removed"] == 7, info
    # the whole block protected (a breakline through it): the corner is left as it is
    out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units, protected=blk)
    assert np.array_equal(out, pts) and not info["merged"] and info["left"], info
    # one block point protected: it stays, however the rest goes
    one = np.zeros(len(pts), bool)
    k = int(np.flatnonzero((pts[:, 0] == 75.0) & (pts[:, 1] == 75.0))[0])
    one[k] = True
    out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units, protected=one)
    assert (75.0, 75.0) in {tuple(p) for p in out}, info
    gone = {tuple(p) for p in pts} - {tuple(p) for p in out}
    assert gone <= {tuple(p) for p in pts[blk]} - {(75.0, 75.0)}, gone


@test
def v3166_carry_protected_follows_points_through_a_rebuilt_array():
    old = np.array([[0.0, 0.0], [10.0, 0.0], [20.0, 0.0], [30.0, 0.0]])
    prot = np.array([True, False, True, False])
    # the structure breaklines drop one point, move one, add two
    new = np.array([[0.0, 0.0], [10.0, 0.0], [20.0, 0.0], [31.0, 0.0], [5.0, 5.0], [20.0, 7.0]])
    m = hco.carry_protected(old, prot, new)
    assert m.tolist() == [True, False, True, False, False, False], m
    assert hco.carry_protected(old, None, new).sum() == 0
    assert hco.carry_protected(old, prot, np.zeros((0, 2))).shape == (0,)


@test
def v3166_build_hands_the_corner_merge_the_protected_points():
    """The build's call of hecras_corners.run carries a mask as long as the points, with the
    protected points of the dam row and breach cells in it (it was called without one)."""
    from nd_breach_runner.tests import test_hecras_p0 as p0
    from nd_breach_runner.tests import test_hecras_line_bands as lb
    if p0._skip() or not lb._has_scipy():
        print("  (skipped: no GDAL / scipy)")
        return
    seen = []
    real = hco.run

    def spy(points, *a, **k):
        seen.append((np.asarray(points, float), k.get("protected")))
        return real(points, *a, **k)
    d = tempfile.mkdtemp()
    hco.run = spy
    try:
        lb._road_case(d)
        hm.build_model(d, out_folder=os.path.join(d, "m"))
    finally:
        hco.run = real
        shutil.rmtree(d)
    assert len(seen) == 1, seen
    pts, prot = seen[0]
    assert prot is not None and len(prot) == len(pts), (None if prot is None else len(prot),
                                                        len(pts))
    assert np.asarray(prot).dtype == bool and np.asarray(prot).any()
    assert not np.asarray(prot).all()


def _grid(n=11, h=50.0):
    g = np.arange(n) * h
    X, Y = np.meshgrid(g, g)
    return np.column_stack([X.ravel(), Y.ravel()])


@test
def v3166_local_faces_counts_every_cell_and_survives_collinear_points():
    g = _grid()
    got = hco.local_faces(g, [250.0, 250.0], 120.0, 150.0)
    assert got is not None
    idx, faces = got
    centre = int(np.flatnonzero((g[:, 0] == 250.0) & (g[:, 1] == 250.0))[0])
    assert centre in idx and int(faces[list(idx).index(centre)]) in (4, 8), faces
    # collinear points: the frame points give Qhull a 2D diagram (it used to abort the export)
    line = np.column_stack([np.arange(30) * 10.0, np.zeros(30)])
    got = hco.local_faces(line, [100.0, 0.0], 80.0, 100.0)
    assert got is not None and int(got[1].min()) >= 3, got
    # too few points
    assert hco.local_faces(g[:3], [0.0, 0.0], 100.0, 100.0) is None


@test
def v3166_local_faces_closes_the_cells_on_the_edge_of_the_point_set():
    g = _grid()
    # every cell of the set, hull included: none is left at 0 faces ("open" = not limited)
    idx, faces = hco.local_faces(g, g.mean(axis=0), 1.0e6, 10.0)
    assert len(idx) == len(g) and int(faces.min()) >= 3, faces
    # a cell on the hull of a neighbourhood that is not the whole mesh is counted too
    corner = np.flatnonzero((g[:, 0] == g[:, 0].min()) & (g[:, 1] == g[:, 1].min()))[0]
    idx, faces = hco.local_faces(g, g[corner], 1.0, 120.0)
    assert list(idx) == [corner] and int(faces[0]) >= 3, faces


def _jittered_corner_points():
    """The test grid with each point moved up to 15 ft (RandomState(10): fixed). The merged
    cell has 8 faces, the one at about (120, -13) goes from 8 to 9 when the block goes."""
    rs = np.random.RandomState(10)
    rs.choice([10.0, 15.0, 20.0])
    base = _corner_points()
    return np.round(base + rs.uniform(-15.0, 15.0, base.shape), 1)


@test
def v3166_corner_merge_is_left_when_a_neighbour_cell_would_pass_eight_faces():
    """The merged cell was the only one counted (8 faces: passed); a neighbour that takes over
    one of the removed points' sides goes to 9 and HEC-RAS refuses it."""
    from nd_breach_runner.core import hecras_breaklines as hbl
    units = hm.Units(False)
    pts = _jittered_corner_points()
    out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units)
    assert info["flagged"] and not info["merged"] and np.array_equal(out, pts), info
    why = info["left"][0]["why"]
    assert "9 faces" in why and "allows 8" in why and "cell at" in why, why
    # with the limit at 9 the same merge goes ahead: it was the face count that stopped it
    real = hbl.MAX_FACES
    hbl.MAX_FACES = 9
    try:
        out9, info9 = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units)
    finally:
        hbl.MAX_FACES = real
    assert info9["merged"] and info9["merged"][0]["faces_after"] == 8, info9
    assert len(out9) < len(pts)


@test
def v3166_corner_merge_leaves_the_corner_when_the_neighbourhood_is_degenerate():
    """Duplicate points (a doubled row) must not raise out of the build: the corner stays."""
    units = hm.Units(False)
    pts = _corner_points()
    real = hco.local_faces
    hco.local_faces = lambda *a, **k: None          # what a QhullError neighbourhood returns
    try:
        out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units)
    finally:
        hco.local_faces = real
    assert np.array_equal(out, pts) and not info["merged"], info
    assert "could not be counted" in info["left"][0]["why"], info["left"]


@test
def v3166_corner_merge_survives_qhull_errors_from_scipy():
    """The real thing: Qhull raising QhullError inside the merge leaves the corner and the
    export goes on."""
    import scipy.spatial as sps
    units = hm.Units(False)
    pts = _corner_points()
    real = sps.Voronoi

    def boom(*a, **k):
        raise hco._qhull_error()("QH6154 Qhull precision error: initial simplex is flat")
    sps.Voronoi = boom
    try:
        out, info = hco.run(pts, PER, LINES, 50.0, _corner_raster(), units)
    finally:
        sps.Voronoi = real
    assert np.array_equal(out, pts) and not info["merged"] and info["left"], info


# ------------------------------------------------------------------------ bridge bed

def _channel_ground(xy):
    """1000 ft ground with a 6 ft wide channel (985 ft) along the culvert line x = 0."""
    xy = np.asarray(xy, float).reshape(-1, 2)
    return np.where(np.abs(xy[:, 0]) <= 3.0, 985.0, 1000.0)


@test
def v3166_bridge_bed_is_read_under_the_culvert_line_whatever_the_terrain_cell():
    units = hm.Units(False)
    st = np.arange(0.0, 201.0, 5.0)
    el = np.full(st.shape, 1006.0)
    A, B = np.array([-100.0, 0.0]), np.array([100.0, 0.0])
    line = np.array([[0.0, 60.0], [0.0, -60.0]])
    out = {}
    for step in (1.0, 2.0, 10.0, 40.0, 100.0):          # a 40 or 100 ft terrain cell
        new, info = hbr.cut(st, el, A, B, 100.0, (0.0, 1.0), line, _channel_ground, 40.0,
                            units, step)
        out[step] = (info["bed"], float(new.min()))
    for step, (bed, floor) in out.items():
        assert bed == 985.0, (step, out)                # the channel, never the bank at 1000
        assert abs(floor - 985.0) < 1e-6, (step, out)   # the weir held at the bed, not the bank


@test
def v3166_bridge_bed_grid_has_the_centre_line_and_stays_small():
    units = hm.Units(True)                              # metres: the 3 ft cap is 0.914 m
    st = np.arange(0.0, 201.0, 5.0)
    el = np.full(st.shape, 1006.0)
    A, B = np.array([-100.0, 0.0]), np.array([100.0, 0.0])
    line = np.array([[0.0, 60.0], [0.0, -60.0]])
    calls = []

    def ground(xy):
        calls.append(len(np.asarray(xy).reshape(-1, 2)))
        return _channel_ground(xy)
    new, info = hbr.cut(st, el, A, B, 100.0, (0.0, 1.0), line, ground, 40.0, units, 500.0)
    assert info["bed"] == 985.0, info
    assert max(calls) < 20000, calls                    # no runaway grid
