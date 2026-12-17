"""Unit tests for core/boannmesh_cvt (the CVT computation-point layout, Runner 3.176.0).

These run without HEC-RAS and without the terrain / flow rasters: they drive the size field with
plain constants and zones (README section 3e). The geometry tests that build the Voronoi cells
need GDAL (osgeo), through boannmesh; they skip cleanly where it is missing (need_osgeo).

    python3 -m nd_breach_runner.tests.run_tests
"""
import numpy as np

from nd_breach_runner.core import boannmesh_cvt as cvt
from nd_breach_runner.tests.registry import need_osgeo, test


def _square(side):
    return np.array([[0.0, 0.0], [side, 0.0], [side, side], [0.0, side]])


def _zone_refine(xc, h_left, h_right):
    def refine(X, Y):
        return np.where(X < xc, h_left, h_right).astype(float)
    return refine


def _interior_sides(points, per):
    """faces (sides) of each fully-interior clipped cell, as HEC-RAS would build them."""
    from nd_breach_runner.core import boannmesh as bm
    cl = bm.cells(points, per)
    sides, interior, ring = cl["sides"], cl["interior"], cl["ring"]
    meshed = np.array([r is not None for r in ring])
    return sides, interior, meshed, cl


# 1. Square, uniform rho: the interior is mostly hexagons, no cell over 8 faces.
@test
def test_cvt_square_uniform_hexagons():
    need_osgeo()
    per = _square(1200.0)
    g = cvt.generate(per, h_base=50.0, iters=60)
    pts = g["points"]
    sides, interior, meshed, _ = _interior_sides(pts, per)
    mean_faces = float(sides[interior].mean())
    assert 5.8 <= mean_faces <= 6.2, "mean interior faces {:.3f} not in 5.8-6.2".format(mean_faces)
    assert int(sides[meshed].max()) <= 8, "a cell has more than 8 faces"


# 2. Two-zone rho: cell sizes follow the size field, and neighbours stay within ratio.
@test
def test_cvt_two_zone_follows_size_field():
    need_osgeo()
    from nd_breach_runner.core import boannmesh as bm
    per = _square(1600.0)
    hL, hR, xc = 40.0, 56.0, 800.0
    g = cvt.generate(per, h_base=hR, refine=_zone_refine(xc, hL, hR), g=1.15, iters=60)
    pts, sf = g["points"], g["sizefield"]
    sides, interior, meshed, cl = _interior_sides(pts, per)
    area = cl["area"]
    # each interior cell's size sqrt(area) within 15 % of the local target h (median over cells)
    sz = np.sqrt(area[interior])
    hloc = sf.h(pts[interior])
    rel = np.abs(sz - hloc) / hloc
    assert float(np.median(rel)) < 0.15, "median cell-size error {:.3f} >= 15 %".format(
        float(np.median(rel)))
    # neighbour area ratio between two interior cells = the grading limit at work (g = 1.15 ->
    # area ratio ~1.32). A sample-based CVT leaves a small tail of outliers near the zone seam, so
    # check the bulk (p90) against the grade and keep the tail (p99) bounded. (Perimeter-clipped
    # cells make their own boundary slivers, which the grading does not govern, so they are left
    # out.) The build is deterministic, so these percentiles are stable run to run.
    fc = bm.faces(pts, per, cl)
    both = interior[fc["i"]] & interior[fc["j"]]
    ai, aj = cl["area"][fc["i"]][both], cl["area"][fc["j"]][both]
    ratio = np.maximum(ai, aj) / np.minimum(ai, aj)
    p90, p99 = np.percentile(ratio, [90, 99])
    assert p90 <= 1.35, "p90 interior neighbour ratio {:.3f} > 1.35".format(p90)
    assert p99 <= 1.75, "p99 interior neighbour ratio {:.3f} > 1.75".format(p99)


# 3. A straight breakline: each mirrored pair's shared Voronoi face lies on the line.
@test
def test_cvt_breakline_face_on_line():
    from scipy.spatial import Voronoi
    per = _square(1000.0)
    h = 50.0
    sf = cvt.SizeField.build(per, h, step=h)
    y0 = 500.0
    line = [(150.0, y0), (850.0, y0)]
    pairs, _ = cvt.breakline_points([line], sf, per)
    assert len(pairs) >= 8 and len(pairs) % 2 == 0
    # a far frame so the interior ridges between the pairs are well defined
    frame = np.array([[-5000, -5000], [6000, -5000], [6000, 6000], [-5000, 6000]], float)
    allp = np.vstack([pairs, frame])
    vor = Voronoi(allp)
    npair = len(pairs) // 2
    checked = 0
    for s in range(1, npair - 1):                       # skip the two end stations
        ia, ib = 2 * s, 2 * s + 1
        for rp, rv in zip(vor.ridge_points, vor.ridge_vertices):
            if set(rp) == {ia, ib} and -1 not in rv:
                v = vor.vertices[rv]
                assert np.all(np.abs(v[:, 1] - y0) <= 0.01 * h), \
                    "breakline face off the line by more than 1 % of h"
                checked += 1
                break
    assert checked >= npair - 3, "did not find a shared face for most pairs"


# 4. Fixed points (perimeter + breakline) are written unchanged — Lloyd never moves them.
@test
def test_cvt_fixed_points_unchanged():
    per = _square(1000.0)
    line = [(200.0, 500.0), (800.0, 500.0)]
    g = cvt.generate(per, h_base=60.0, lines=[line], iters=40)
    pts, nf, sf = g["points"], g["n_fixed"], g["sizefield"]
    fixed, _ = cvt.fixed_points(per, [line], sf)
    assert nf == len(fixed)
    assert np.array_equal(pts[:nf], fixed), "a fixed point moved"
    assert g["fixed_mask"][:nf].all() and not g["fixed_mask"][nf:].any()


# 5. Same inputs and seed -> byte-identical points (deterministic build).
@test
def test_cvt_deterministic():
    per = _square(1400.0)
    line = [(300.0, 700.0), (1100.0, 700.0)]
    a = cvt.generate(per, h_base=55.0, lines=[line], seed=20261215, iters=40)["points"]
    b = cvt.generate(per, h_base=55.0, lines=[line], seed=20261215, iters=40)["points"]
    assert a.shape == b.shape and np.array_equal(a, b), "build is not deterministic"


# 6. Cell count lands within 5 % of the target.
@test
def test_cvt_target_count():
    per = _square(2000.0)
    target = 1500
    g = cvt.generate(per, h_base=50.0, target_count=target, iters=50)
    n = len(g["points"])
    assert abs(n / target - 1.0) <= 0.05, "cell count {} not within 5 % of {}".format(n, target)


# 7. NDBREACH_HECRAS_MESH unset (or 'hec') -> the current path, so the export is byte-identical.
#    The default export path never reaches CVT; the full byte-for-byte check is covered by the
#    existing export tests, which run with the variable unset.
@test
def test_cvt_env_gate_default_is_hec():
    assert cvt.env_mode({}) == "hec"
    assert cvt.env_mode({"NDBREACH_HECRAS_MESH": "hec"}) == "hec"
    assert cvt.env_mode({"NDBREACH_HECRAS_MESH": "grid"}) == "hec"
    assert cvt.env_mode({"NDBREACH_HECRAS_MESH": "CVT"}) == "cvt"
    assert not cvt.enabled({})
    assert not cvt.enabled({"NDBREACH_HECRAS_MESH": "hec"})
    assert cvt.enabled({"NDBREACH_HECRAS_MESH": "cvt"})


# --- review fixes (PR #763 adversarial review) ------------------------------------------------
def _face_on_line(points, line, h, skip_ends=2.0, tol=0.02):
    """Fraction of stations along `line` (away from its ends) where the two nearest generators
    sit on opposite sides of the line at equal distance, i.e. the line lies on a Voronoi face."""
    from scipy.spatial import cKDTree
    a, b = np.asarray(line[0], float), np.asarray(line[-1], float)
    L = float(np.hypot(*(b - a)))
    t = (b - a) / L
    nv = np.array([-t[1], t[0]])
    tree = cKDTree(points)
    good = tot = 0
    for s in np.arange(skip_ends * h, L - skip_ends * h, 0.25 * h):
        p = a + t * s
        d, k = tree.query(p, 8)
        side = (points[k] - p) @ nv
        tot += 1
        up, dn = d[side > 1e-9 * h], d[side < -1e-9 * h]
        # the nearest generator on each side, and nothing nearer sitting on the line itself
        if len(up) and len(dn) and abs(up.min() - dn.min()) <= tol * h and \
                d[np.abs(side) <= 1e-9 * h].min(initial=np.inf) > min(up.min(), dn.min()):
            good += 1
    return good / max(tot, 1)


@test
def test_cvt_parallel_breaklines_keep_their_pairs_and_faces():
    """Two breaklines h/2 apart are not a junction: both keep pairs and a face on each line."""
    per = _square(1000.0)
    h = 50.0
    sf = cvt.SizeField.build(per, h, step=h)
    A = [(200.0, 500.0), (800.0, 500.0)]
    B = [(200.0, 525.0), (800.0, 525.0)]
    fixed, junc = cvt.fixed_points(per, [A, B], sf)
    assert len(junc) == 0, "parallel lines were collapsed to {} junction point(s)".format(len(junc))
    U, groups, jk = cvt._breakline_groups([A, B], sf, per)
    pairs = [g for g in groups if len(g) == 2]
    assert len(pairs) >= 2 * 10, "pairs dropped along the overlap ({} left)".format(len(pairs))
    for ln in (A, B):
        f = _face_on_line(fixed, ln, h)
        assert f >= 0.95, "line {} lies on a Voronoi face at only {:.0%} of stations".format(ln, f)


@test
def test_cvt_lines_one_cell_apart_keep_their_pairs():
    """The reviewer's case: a crest and a parallel structure within one cell keep their pairs."""
    per = _square(1000.0)
    h = 50.0
    sf = cvt.SizeField.build(per, h, step=h)
    A = [(200.0, 500.0), (800.0, 500.0)]
    B = [(200.0, 540.0), (800.0, 540.0)]
    fixed, junc = cvt.fixed_points(per, [A, B], sf)
    assert len(junc) == 0
    for ln in (A, B):
        assert _face_on_line(fixed, ln, h) >= 0.95


@test
def test_cvt_breakline_ending_on_perimeter_keeps_whole_pairs():
    """Pairs are thinned as a unit: no pair loses one side to the perimeter row, and the pairs
    reach the perimeter end of the line."""
    per = _square(1000.0)
    h = 50.0
    sf = cvt.SizeField.build(per, h, step=h)
    line = [(400.0, 500.0), (1000.0, 500.0)]
    U, groups, _ = cvt._breakline_groups([line], sf, per)
    fixed, _ = cvt.fixed_points(per, [line], sf)
    key = {tuple(np.round(p, 9)) for p in fixed}
    near_end = 0
    for g in groups:
        inn = [tuple(np.round(U[k], 9)) in key for k in g]
        assert all(inn) or not any(inn), "a breakline pair was split (one side thinned away)"
        if all(inn) and len(g) == 2 and U[g[0]][0] > 1000.0 - 2.0 * h:
            near_end += 1
    assert near_end >= 1, "no pair kept within 2 h of the perimeter end"
    assert _face_on_line(fixed, [(450.0, 500.0), (1000.0 - 0.5 * h, 500.0)], h, skip_ends=0.5) \
        >= 0.9


@test
def test_cvt_real_crossing_becomes_one_flagged_point_on_it():
    per = _square(1000.0)
    h = 50.0
    sf = cvt.SizeField.build(per, h, step=h)
    A = [(200.0, 300.0), (800.0, 700.0)]
    B = [(200.0, 700.0), (800.0, 300.0)]
    fixed, junc = cvt.fixed_points(per, [A, B], sf)
    assert len(junc) == 1, "expected one junction, got {}".format(len(junc))
    assert np.allclose(junc[0], [500.0, 500.0], atol=1e-6), "junction not on the crossing"
    assert any(np.allclose(p, junc[0]) for p in fixed), "junction point not in the fixed set"
    g = cvt.generate(per, h_base=h, lines=[A, B], iters=10)
    k = [i for i, p in enumerate(g["points"]) if np.allclose(p, junc[0])]
    assert k and g["fixed_mask"][k[0]], "junction is not flagged fixed"
    # a T: one line ends on the other -> one junction where it ends
    T = [(500.0, 200.0), (500.0, 500.0)]
    C = [(200.0, 500.0), (800.0, 500.0)]
    _, jt = cvt.fixed_points(per, [C, T], sf)
    assert len(jt) == 1 and np.allclose(jt[0], [500.0, 500.0], atol=1e-6)


@test
def test_cvt_count_rejects_bad_target_and_scales_refine():
    per = _square(2000.0)
    for bad in (-1, 0, float("nan")):
        try:
            cvt.generate(per, h_base=50.0, target_count=bad, iters=5)
        except ValueError:
            pass
        else:
            raise AssertionError("target_count={!r} was accepted".format(bad))
    target = 1500
    try:
        g = cvt.generate(per, h_base=50.0, refine=_zone_refine(1000.0, 30.0, 50.0),
                         target_count=target, iters=40)
    except cvt.CvtCountError:
        return                                  # failing is allowed; shipping a miss is not
    n = len(g["points"])
    assert abs(n / target - 1.0) <= cvt.COUNT_TOL, "count {} outside 5 % of {}".format(n, target)
    # refine scaled with the field: the fine zone is still finer than the coarse one
    sf = g["sizefield"]
    assert float(sf.h([[300.0, 1000.0]])[0]) < float(sf.h([[1700.0, 1000.0]])[0])


@test
def test_cvt_grade_limit_holds_for_grade_near_one():
    step, g = 1.0, 1.01
    H = np.full((3, 3000), 100.0)
    H[:, 0] = 1.0
    out = cvt._grade_limit(H, step, g)
    d = np.diff(out[1])
    assert np.all(d <= (g - 1.0) * step + 1e-9), "grade exceeded: max step {:.4f}".format(d.max())


@test
def test_cvt_h_max_is_only_a_ceiling():
    """h_max never raises a node: with no refine and no target count, the largest h is h_base."""
    per = _square(1000.0)
    sf = cvt.SizeField.build(per, 50.0, h_max=100.0)
    assert abs(float(sf.H.max()) - 50.0) < 1e-9


@test
def test_cvt_rewrite_keeps_crlf_and_latin1_bytes():
    """rewrite_g01_points round-trips every byte outside the points block: CRLF line ends stay
    CRLF and a Latin-1 name stays the same byte."""
    import os
    import tempfile
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "m.g01")
        body = ("Geom Title=Caf\xe9 \x85 dam\r\nStorage Area=Downstream      ,500,400\r\n"
                "Storage Area 2D Points= 2 \r\n" + cvt._xy_lines([(1.0, 2.0), (3.0, 4.0)])[0] +
                "\r\nStorage Area Mannings=0.05\r\n")
        with open(p, "wb") as f:
            f.write(body.encode("latin-1"))
        cvt.rewrite_g01_points(p, "Downstream", [(5.0, 6.0), (7.0, 8.0), (9.0, 10.0)])
        raw = open(p, "rb").read()
        assert raw.startswith("Geom Title=Caf\xe9 \x85 dam\r\n".encode("latin-1")), raw[:40]
        assert b"\n" not in raw.replace(b"\r\n", b""), "a bare LF line end was written"
        assert raw.endswith(b"Storage Area Mannings=0.05\r\n")
        assert b"Storage Area 2D Points= 3 " in raw
    finally:
        import shutil
        shutil.rmtree(d)


@test
def test_cvt_open_ring_keeps_a_near_vertex_at_projected_coordinates():
    per = np.array([[620000.0, 5200000.0], [621000.0, 5200000.0], [621000.0, 5201000.0],
                    [620000.0, 5200040.0]])
    assert len(cvt._open_ring(per)) == 4, "a real vertex 40 units away was taken as the closure"
    assert len(cvt._open_ring(np.vstack([per, per[:1]]))) == 4


@test
def test_cvt_lines_for_area_keeps_only_this_areas_lines():
    per = _square(1000.0)
    inside_ = [(100.0, 500.0), (900.0, 500.0)]
    crossing = [(-200.0, 300.0), (1200.0, 300.0)]
    other = [(2100.0, 500.0), (2900.0, 500.0)]
    kept = cvt.lines_for_area([inside_, crossing, other], per)
    assert kept == [inside_, crossing], kept


@test
def test_cvt_close_parallel_lines_offset_stations_and_short_line_beside():
    """Bugbot on 4b4c059: (a) only facing inner points are merged, so with the two lines'
    stations offset the faces still sit on both lines; (b) lines closer than 0.2 h are one line
    (the first keeps its pairs, nothing is dropped as a conflict); (c) a shorter line ending
    beside a parallel one is not a junction."""
    per = _square(1000.0)
    h = 50.0
    sf = cvt.SizeField.build(per, h, step=h)
    A = [(200.0, 500.0), (800.0, 500.0)]
    B = [(212.0, 512.5), (812.0, 512.5)]                      # 0.25 h away, stations shifted
    fixed, junc = cvt.fixed_points(per, [A, B], sf)
    assert len(junc) == 0, junc
    for ln, seg in ((A, [(250.0, 500.0), (750.0, 500.0)]), (B, [(262.0, 512.5), (762.0, 512.5)])):
        f = _face_on_line(fixed, seg, h, skip_ends=0.5, tol=0.1)
        assert f >= 0.9, "{}: face on the line at {:.0%} of stations".format(ln, f)
    C = [(200.0, 505.0), (800.0, 505.0)]                      # 0.1 h away: the same line
    fixed2, junc2 = cvt.fixed_points(per, [A, C], sf)
    assert len(junc2) == 0
    nA = len(cvt.fixed_points(per, [A], sf)[0])
    assert len(fixed2) == nA, "a near-duplicate line changed the point set ({} vs {})".format(
        len(fixed2), nA)
    D = [(300.0, 511.0), (600.0, 511.0)]                      # short, beside A, 0.22 h away
    _, junc3 = cvt.fixed_points(per, [A, D], sf)
    assert len(junc3) == 0, "a parallel end was taken as a junction: {}".format(junc3)


@test
def test_cvt_lines_for_area_keeps_a_line_drawn_on_the_perimeter():
    per = _square(1000.0)
    on_edge = [(200.0, 0.0), (800.0, 0.0)]                   # a dam connection on the bottom edge
    assert cvt.lines_for_area([on_edge], per) == [on_edge]
    near = [(200.0, -20.0), (800.0, -20.0)]
    assert cvt.lines_for_area([near], per) == []
    assert cvt.lines_for_area([near], per, tol=25.0) == [near]


@test
def test_cvt_close_nonparallel_lines_keep_mirrored_pairs_inside():
    """Bugbot on b116b43: a pair only slides ALONG its own line (so it stays mirrored about it),
    inner points that would need a sideways move are not merged, and no slide leaves the
    perimeter."""
    per = _square(1000.0)
    h = 50.0
    sf = cvt.SizeField.build(per, h, step=h)
    A = [(200.0, 500.0), (800.0, 500.0)]
    B = [(206.0, 512.0), (806.0, 532.0)]                      # converging at ~1.9 deg, 12-32 apart
    # every kept pair is mirrored about one of the two lines (midpoint on it, axis across it)
    U, groups, _ = cvt._breakline_groups([A, B], sf, per)
    for g in groups:
        if len(g) != 2:
            continue
        p, q = U[g[0]], U[g[1]]
        ok = False
        for ln in (A, B):
            a, b = np.asarray(ln[0], float), np.asarray(ln[-1], float)
            t = (b - a) / np.hypot(*(b - a))
            nv = np.array([-t[1], t[0]])
            m = 0.5 * (p + q)
            if abs(float((m - a) @ nv)) <= 0.02 * h and abs(float((p - q) @ t)) <= 0.02 * h:
                ok = True
        assert ok, "pair {} {} is not mirrored about either line".format(p, q)
    fixed, _ = cvt.fixed_points(per, [A, B], sf)
    assert cvt._inside(fixed, per).all()
    for ln in (A, B):
        f = _face_on_line(fixed, ln, h, skip_ends=1.0, tol=0.1)
        assert f >= 0.85, "{}: face on the line at {:.0%} of stations".format(ln, f)
    # lines running into the perimeter edge: no fixed point outside
    C = [(200.0, 980.0), (1000.0, 980.0)]
    D = [(206.0, 990.0), (1000.0, 992.0)]
    fixed2, _ = cvt.fixed_points(per, [C, D], sf)
    assert cvt._inside(fixed2, per).all(), "a slid pair left the perimeter"


@test
def test_cvt_refused_shared_point_slides_apart_and_keeps_the_station():
    """Bugbot on 153ec2c: when two close inner points may not share (the lines are not parallel),
    the later pair slides along its own line until the thinning keeps it, instead of losing that
    station."""
    per = _square(1000.0)
    h = 50.0
    sf = cvt.SizeField.build(per, h, step=h)
    A = [(200.0, 500.0), (800.0, 500.0)]
    B = [(212.0, 515.0), (812.0, 525.0)]
    U, groups, _ = cvt._breakline_groups([A, B], sf, per)
    _, kept = cvt._thin_groups(U, groups, np.ones(len(U), bool), sf)
    pairs = [g for g in groups if len(g) == 2]
    lost = sum(1 for g in pairs if not all(kept[k] for k in g))
    assert lost <= 1, "{} of {} pairs thinned away".format(lost, len(pairs))
    fixed, _ = cvt.fixed_points(per, [A, B], sf)
    for ln in (A, B):
        f = _face_on_line(fixed, ln, h, skip_ends=1.0, tol=0.1)
        assert f >= 0.85, "{}: face on the line at {:.0%} of stations".format(ln, f)


class _RampSize:
    """A size field that grows with x: h = h0 + g x."""

    def __init__(self, h0, g):
        self.h0, self.g = h0, g

    def h(self, pts):
        return self.h0 + self.g * np.asarray(pts, float).reshape(-1, 2)[:, 0]


@test
def test_cvt_slide_apart_rereads_h_tries_both_ways_and_stays_on_the_line():
    """Bugbot on 5521345: the slide re-reads h at the moved point (a graded field), tries the
    other direction when the shorter one leaves the perimeter, and never runs past the line end
    or onto the next station of the same line."""
    t = np.array([1.0, 0.0])
    owner = np.array([0, 0, 1, 1])
    # graded: h grows 20% per 100 ft, so the separation must be judged at the moved point
    sf = _RampSize(50.0, 0.2)
    P = np.array([[100.0, 10.0], [100.0, -10.0], [102.0, 11.0], [102.0, 31.0]])
    assert cvt._slide_apart(P, 2, 0, t, 0.3, sf, line=[(0.0, 21.0), (400.0, 21.0)], owner=owner)
    dist = float(np.hypot(*(P[2] - P[0])))
    assert dist >= 0.3 * float(sf.h(P[2:3])[0]), "still inside the thinning radius after the slide"
    # the shorter (+x) way leaves the perimeter, the other way stays inside
    per = [(0.0, -50.0), (104.0, -50.0), (104.0, 80.0), (0.0, 80.0)]
    sf0 = _RampSize(50.0, 0.0)
    P = np.array([[100.0, 10.0], [100.0, -10.0], [101.0, 11.0], [101.0, 31.0]])
    assert cvt._slide_apart(P, 2, 0, t, 0.3, sf0, per=per,
                            line=[(0.0, 21.0), (103.0, 21.0)], owner=owner)
    assert P[2][0] < 100.0 and cvt._inside(P[2:4], cvt._open_ring(per)).all()
    # both ways blocked: the line ends 2 ft beyond the pair, and its next station is 15 ft back
    P = np.array([[100.0, 10.0], [100.0, -10.0], [101.0, 11.0], [101.0, 31.0],
                  [86.0, 11.0], [86.0, 31.0]])
    owner3 = np.array([0, 0, 1, 1, 1, 1])
    before = P.copy()
    assert not cvt._slide_apart(P, 2, 0, t, 0.3, sf0, line=[(0.0, 21.0), (103.0, 21.0)],
                                owner=owner3)
    assert np.array_equal(P, before), "a refused slide must leave the points where they were"


@test
def test_cvt_slide_apart_judges_the_next_station_by_its_own_size():
    """Bugbot on 6f79ef9: the next station of the same line is checked with ITS h too (a coarser
    neighbour on a graded field would otherwise be thinned away after the slide)."""
    t = np.array([1.0, 0.0])
    # h = 10 at the slid pair (x~100) but 60 at the next station (x=112): 0.3 x 10 = 3 ft is
    # clear either way, 0.3 x 60 = 18 ft is not, so both slides must be refused
    class _Step:
        def h(self, pts):
            x = np.asarray(pts, float).reshape(-1, 2)[:, 0]
            return np.where(x > 110.0, 60.0, 10.0)
    P = np.array([[100.0, 10.0], [100.0, -10.0], [101.0, 11.0], [101.0, 31.0],
                  [112.0, 11.0], [112.0, 31.0]])
    owner = np.array([0, 0, 1, 1, 1, 1])
    before = P.copy()
    assert not cvt._slide_apart(P, 2, 0, t, 0.3, _Step(), line=[(90.0, 21.0), (130.0, 21.0)],
                                owner=owner)
    assert np.array_equal(P, before)


@test
def test_cvt_slide_apart_judges_an_earlier_station_by_the_moved_pair():
    """Bugbot on 203e444: an EARLIER coarse station is judged by the moved pair's own (finer) h,
    as the thinning does, so it does not block a slide the thinning would keep."""
    t = np.array([1.0, 0.0])

    class _Step:
        def h(self, pts):
            x = np.asarray(pts, float).reshape(-1, 2)[:, 0]
            return np.where(x < 92.0, 60.0, 10.0)
    # pair order: the station at x=90 (points 2, 3) comes before the slid pair (points 4, 5)
    P = np.array([[100.0, 10.0], [100.0, -10.0], [90.0, 11.0], [90.0, 31.0],
                  [101.0, 11.0], [101.0, 31.0]])
    owner = np.array([0, 0, 1, 1, 1, 1])
    assert cvt._slide_apart(P, 4, 0, t, 0.3, _Step(), line=[(80.0, 21.0), (130.0, 21.0)],
                            owner=owner)
    assert float(np.hypot(*(P[4] - P[0]))) >= 0.3 * 10.0
