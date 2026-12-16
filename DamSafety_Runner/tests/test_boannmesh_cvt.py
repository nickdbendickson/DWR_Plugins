"""Unit tests for core/boannmesh_cvt (the CVT computation-point layout, Runner 3.175.0).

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
    perim = cvt.perimeter_points(per, sf)
    bl, _ = cvt.breakline_points([line], sf, per)
    fixed = cvt._thin(np.vstack([perim, bl]), sf, 0.5)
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
