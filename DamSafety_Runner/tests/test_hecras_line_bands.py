"""3.10.76: bands of 20 ft cells (3 rows each side, faces on the line, graded out at 1.5:1)
along roads, rail, structure connections and breaklines in the HEC-RAS computation points
(core/hecras_bands.py), the 2 x 50 ft option, and the optional (off by default) ANUGA gmsh
band."""
import os
import re
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import hecras_bands as hband
from nd_breach_runner.core import hecras_breaklines as hbl
from nd_breach_runner.core import hecras_structures as hstr
from nd_breach_runner.tests.registry import need_osgeo, test

CELL, S = 150.0, 20.0
PERIM = np.array([(0, 0), (4000, 0), (4000, 3000), (0, 3000), (0, 0)], float)


def _has_scipy():
    try:
        import scipy.spatial  # noqa: F401
        return True
    except ImportError:
        return False


def _domain(s=S):
    """A 150 ft grid; a road (y = 1500), a winding stream crossing it with a culvert at the
    crossing, a short bridge on the road and two parallel lines 80 ft apart."""
    X, Y = np.meshgrid(np.arange(75, 4000, CELL), np.arange(75, 3000, CELL))
    pts = np.column_stack([X.ravel(), Y.ravel()])
    road = np.array([(300, 1500), (3700, 1500)], float)
    yy = np.linspace(300, 2700, 200)
    stream = np.column_stack([2000 + 200 * np.sin(yy / 500.0), yy])
    xc = float(stream[np.argmin(np.abs(stream[:, 1] - 1500)), 0])
    culv = np.array([(xc - 60, 1500), (xc + 60, 1500)])
    bridge = np.array([(3000, 1500), (3150, 1500)])
    par = [np.array([(500, 2500), (1800, 2500)], float),
           np.array([(500, 2580), (1800, 2580)], float)]
    lines = [hstr.extended_line(culv, s), hstr.extended_line(bridge, s), road] + par + [stream]
    ranks = [0, 0, 1, 1, 1, 3]
    return pts, lines, ranks, dict(culvert=culv, bridge=bridge, road=road, stream=stream,
                                   par=par)


def _apply(s=S, rows=3, hard=None):
    pts, lines, ranks, geo = _domain(s)
    lines = hband.clip(lines, PERIM, s)
    out, prot, st = hband.apply(pts, PERIM, lines, s, rows, 1.5, CELL,
                                hard=hard, ranks=ranks)
    return pts, out, prot, st, geo


@test
def hecras_bands_row_offsets_and_settings():
    offs, edge = hband.row_offsets(20.0, 3, 1.5, 150.0)
    assert np.allclose([o[0] for o in offs], [10, 30, 50, 75, 112.5, 168.75, 253.125])
    assert abs(hband.band_edge(20.0, 3, 1.5, 150.0) - 303.75) < 1e-9
    o2, e2 = hband.row_offsets(50.0, 2, 1.5, 150.0)
    assert e2 == 287.5 and edge == 303.75
    assert np.allclose([o[0] for o in o2], [25, 75, 137.5, 231.25])
    c = hband.settings({}, environ={})
    assert c["on"] and c["cell_ft"] == 50.0 and c["rows"] == 2 and c["grading"] == 1.5  # 3.136.0
    assert c["classes"] == ("structure", "road", "rail", "breakline") and c["extent"] == "wet"
    assert c["wet_pad_ft"] == 500.0
    e = hband.settings({}, environ={"NDBREACH_BAND_CELL_FT": "50", "NDBREACH_BAND_ROWS": "2",
                                    "NDBREACH_BAND_CLASSES": "road,channel",
                                    "NDBREACH_BAND_LINES": "a.shp;;b.gpkg"})
    assert e["cell_ft"] == 50.0 and e["rows"] == 2 and e["classes"] == ("road", "channel")
    assert e["lines"] == ["a.shp", "b.gpkg"]
    # options win over the environment; off
    assert not hband.settings({"line_bands": "off"}, environ={"NDBREACH_BAND": "on"})["on"]
    assert not hband.settings({}, environ={"NDBREACH_BAND": "off"})["on"]
    for bad in ({"band_grading": 2.5}, {"band_grading": 1.0}, {"band_classes": "roads"},
                {"band_extent": "dry"}, {"band_cell_ft": 0}, {"band_rows": "x"}):
        try:
            hband.settings(bad, environ={})
        except hband.BandError:
            pass
        else:
            raise AssertionError("accepted {}".format(bad))


@test
def hecras_bands_synthetic_road_stream_culvert_bridge_and_parallel_lines():
    """Faces on every line (structures, road, parallel lines, stream), no point closer than
    half a band cell, neighbour spacing growing no faster than 2:1, and between two lines
    80 ft apart a single set of 20 ft rows."""
    if not _has_scipy():
        print("  (skipped: no scipy)")
        return
    from scipy.spatial import cKDTree, Delaunay
    pts, out, prot, st, geo = _apply()
    assert st["points_added"] > 0 and st["points"] == len(out)
    road_part = np.array([(400, 1500), (1500, 1500)], float)
    for nm, ln in [("culvert", geo["culvert"]), ("bridge", geo["bridge"]), ("road", road_part),
                   ("par1", geo["par"][0]), ("par2", geo["par"][1]),
                   ("stream", geo["stream"][10:60])]:
        f = hbl.share_on_faces(out, ln)
        assert f > 0.95, (nm, f)
    d = cKDTree(out).query(out, k=2)[0][:, 1]
    assert d.min() > 0.45 * S, d.min()
    tri = Delaunay(out)
    e = np.vstack([tri.simplices[:, [0, 1]], tri.simplices[:, [1, 2]], tri.simplices[:, [0, 2]]])
    inner = hbl.ring_dist(out[:, 0], out[:, 1], PERIM) > CELL
    e = e[inner[e[:, 0]] & inner[e[:, 1]]]
    r = np.maximum(d[e[:, 0]] / d[e[:, 1]], d[e[:, 1]] / d[e[:, 0]])
    assert np.percentile(r, 99.5) <= 2.0 + 1e-6, np.percentile(r, 99.5)
    q = out[(np.abs(out[:, 0] - 1110) < 0.5) & (out[:, 1] > 2500) & (out[:, 1] < 2580)]
    assert np.allclose(sorted(q[:, 1] - 2500), [10, 30, 50, 70], atol=0.6), q
    assert len(prot) == len(out) and prot.sum() > 0

    # 3.10.82: only the first rows are protected (an isolated stretch of the road: y = 1510
    # and 1490), the outer and graded rows are not
    far = (out[:, 0] > 600) & (out[:, 0] < 1200)
    for y, want in [(1510, True), (1490, True), (1530, False), (1550, False), (1575, False)]:
        sel = far & (np.abs(out[:, 1] - y) < 0.5)
        assert sel.any() and (prot[sel] == want).all(), (y, want, prot[sel])


def _dense_streets(seed):
    """A town: 9 parallel E-W streets 40-100 ft apart crossed by 12 N-S streets 40-100 ft
    apart (each a little skewed) and a diagonal avenue, on a 150 ft grid."""
    perim = np.array([(0, 0), (3000, 0), (3000, 3000), (0, 3000), (0, 0)], float)
    X, Y = np.meshgrid(np.arange(75, 3000, CELL), np.arange(75, 3000, CELL))
    pts = np.column_stack([X.ravel(), Y.ravel()])
    rng = np.random.default_rng(seed)
    lines, y, x = [], 700.0, 650.0
    for gap in [40, 55, 70, 85, 100, 60, 45, 90, 75]:
        lines.append(np.array([(500, y), (2500, y + rng.uniform(-15, 15))]))
        y += gap
    for gap in [100, 45, 80, 60, 95, 40, 70, 55, 85, 65, 100, 50]:
        lines.append(np.array([(x, 500), (x + rng.uniform(-30, 30), 1700)]))
        x += gap
    lines.append(np.array([(600, 600), (1800, 1600)]))
    return pts, perim, hband.clip(lines, perim, S)


@test
def hecras_bands_dense_crossing_streets_pass_the_8_face_check():
    """#170 (DWR-2801, Absaraka's streets): with every band point protected, overlapping
    bands of streets 40-100 ft apart left cells of more than 8 faces that fix_faces could not
    thin (a protected point among only protected neighbours). Now only the first rows are
    protected, and not where another banded line is within 1.5 rows: 0 cells over 8 faces at
    the default 3 x 20 ft, the faces still on the lines (fix_faces costs each line at most
    5 % of its faces, at a crossing) and an isolated line keeps its protected first rows.
    Seeds 3 and 7 leave 1-3 cells over 8 faces when every first row is protected (the solo
    rule off)."""
    if not _has_scipy():
        print("  (skipped: no scipy)")
        return
    need_osgeo()                      # perimeter_clip clips with osgeo.ogr
    from nd_breach_runner.core.hecras_model import perimeter_clip, point_segment_distance
    for seed in (1, 3, 7):
        pts, perim, lines = _dense_streets(seed)
        out, prot, st = hband.apply(pts, perim, lines, S, 3, 1.5, CELL, ranks=[1] * len(lines))
        fixed, fprot, info = hbl.fix_faces(out, perim, prot, clip=perimeter_clip(perim))
        assert info["left"] == 0, (seed, info["left"])
        assert 0 < prot.sum() < st["band_points"], st
        # the solo rule: no protected point has a second line within 1.4 rows (the rule's
        # 1.5 rows is measured to the lines' samples every s, at most s / 2 off)
        d = np.array([point_segment_distance(out[:, 0], out[:, 1], ln) for ln in lines])
        shared = prot & ((d < 1.4 * S).sum(axis=0) > 1)
        assert not shared.any(), (seed, int(shared.sum()))
        chk = hbl.voronoi_precheck(fixed, perim, hbl.MAX_FACES, perimeter_clip(perim))
        assert len(chk["over"]) == 0, (seed, len(chk["over"]))
        assert len(fixed) > 0.99 * len(out), (len(fixed), len(out))
        for i, ln in enumerate(lines):
            before, after = hbl.share_on_faces(out, ln), hbl.share_on_faces(fixed, ln)
            assert after > before - 0.05, (seed, i, before, after)
            assert after > 0.5, (seed, i, after)
        on = [hbl.share_on_faces(fixed, ln) for ln in lines]
        assert np.mean(on) > 0.85, (seed, np.mean(on))


def _crossing_and_close_parallel():
    """Tiny synthetic case: two streets 30 ft apart (closer than their 3 x 20 ft bands), a
    third 15 ft from the second over half its length, crossed at 90 and 35 degrees by two
    others, on a 150 ft grid of 1,000 ft x 1,000 ft."""
    perim = np.array([(0, 0), (1000, 0), (1000, 1000), (0, 1000), (0, 0)], float)
    X, Y = np.meshgrid(np.arange(75, 1000, CELL), np.arange(75, 1000, CELL))
    pts = np.column_stack([X.ravel(), Y.ravel()])
    lines = [np.array([(100, 450), (900, 450)], float),
             np.array([(100, 480), (900, 482)], float),
             np.array([(300, 497), (700, 497)], float),
             np.array([(500, 100), (500, 900)], float),
             np.array([(200, 150), (800, 570)], float)]
    return pts, perim, hband.clip(lines, perim, S)


def _min_nn(p):
    from scipy.spatial import cKDTree
    return float(cKDTree(p).query(p, k=2)[0][:, 1].min())


@test
def hecras_bands_crossing_and_close_parallel_lines_no_near_duplicates_and_8_faces():
    """3.10.82 (#170, DWR-2801): crossing bands and parallel lines closer than their bands
    give no duplicate or near-duplicate seeds (none closer than MIN_FRAC = 0.7 x 20 ft after
    the bands, 0.5 x after fix_faces), at most 8 faces to a cell and no face under 0.5 ft
    (a degenerate face), at 3 rows x 20 ft (the default before 3.136.0; the densest option,
    kept here as the harder case)."""
    if not _has_scipy():
        print("  (skipped: no scipy)")
        return
    need_osgeo()                      # perimeter_clip clips with osgeo.ogr
    from nd_breach_runner.core.hecras_model import perimeter_clip
    assert hband.MIN_FRAC >= 0.7, hband.MIN_FRAC
    assert hband.DEFAULTS["band_rows"] == 2 and hband.DEFAULTS["band_cell_ft"] == 50.0
    pts, perim, lines = _crossing_and_close_parallel()
    out, prot, st = hband.apply(pts, perim, lines, S, 3, 1.5, CELL, ranks=[1] * len(lines))
    assert st["band_points"] > 0
    new = out[len(out) - st["points_added"]:]
    assert _min_nn(new) >= hband.MIN_FRAC * S - 1e-6, _min_nn(new)
    assert len(np.unique(np.round(out, 3), axis=0)) == len(out)
    fixed, fprot, info = hbl.fix_faces(out, perim, prot, clip=perimeter_clip(perim))
    assert info["left"] == 0, info
    chk = hbl.voronoi_precheck(fixed, perim, hbl.MAX_FACES, perimeter_clip(perim))
    assert len(chk["over"]) == 0 and chk["max_sides"] <= 8, chk["max_sides"]
    assert chk["facepoints_over"] == 0
    assert _min_nn(fixed) >= 0.5 * S, _min_nn(fixed)
    # no degenerate cell: every closed inner cell at least a quarter of a 20 ft cell
    vor = hbl.centred_voronoi(fixed)
    inner = hbl.ring_dist(fixed[:, 0], fixed[:, 1], perim) > CELL
    small = 0
    for i in np.nonzero(inner)[0]:
        reg = vor.regions[vor.point_region[i]]
        if not reg or -1 in reg:
            continue
        v = vor.vertices[reg]
        x, y = v[:, 0], v[:, 1]
        small += 0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) < 0.25 * S * S
    assert small == 0, small


# DWR-2801 dry build (3.10.82 code, 2026-10-25): the 22 points around the 9-face cell of the
# written .g01 (offsets from it, ft); a 0.0006 ft face. The build passed it as 8 faces and the
# .g01 had 9; these 22 points alone give 9 faces with or without centring, so they check that
# the cell is flagged and fixed at state-plane coordinates, not the round-off itself.
_DWR2801_CELL = [[133.463, 130.087], [-19.65, 178.051], [106.699, 277.934], [189.611, -101.006],
                 [45.665, -142.88], [-96.543, -190.495], [91.331, -285.76], [151.509, 44.074],
                 [0.0, 0.0], [-277.88, -167.122], [-285.832, -101.594], [-293.783, -36.067],
                 [-301.735, 29.46], [-285.328, 134.881], [-282.381, 67.935], [-279.434, 0.989],
                 [-276.486, -65.957], [-190.378, -187.794], [-202.071, -91.43],
                 [-213.765, 4.933], [-225.458, 101.297], [-237.152, 197.661]]


@test
def hecras_voronoi_precheck_is_stable_at_state_plane_coordinates():
    """3.10.82 (#170), a stability check: the dense-streets layout at x + 2.76e6, y + 4.8e5 ft
    gives the same cells over 8 faces and the same most sides as at the origin, and the
    DWR-2801 9-face cell is found and fixed at its own coordinates. Both also hold with qhull
    on the raw coordinates; hecras_centred_voronoi_is_the_diagram_at_the_origin tests the
    centring."""
    if not _has_scipy():
        print("  (skipped: no scipy)")
        return
    need_osgeo()                      # perimeter_clip clips with osgeo.ogr
    from nd_breach_runner.core.hecras_model import perimeter_clip
    pts, perim, lines = _dense_streets(2)
    out, prot, _ = hband.apply(pts, perim, lines, S, 3, 1.5, CELL, ranks=[1] * len(lines))
    o = np.array([2761846.4323187, 484247.73932066])
    # (cells of exactly cocircular grid quads may differ by a zero-length face either way;
    # the cells over 8 faces and the most sides may not)
    a = hbl.voronoi_precheck(out, perim, hbl.MAX_FACES, perimeter_clip(perim))
    b = hbl.voronoi_precheck(out + o, perim + o, hbl.MAX_FACES, perimeter_clip(perim + o))
    assert list(a["over"]) == list(b["over"]) and a["max_sides"] == b["max_sides"], (
        list(a["over"]), list(b["over"]))
    c = np.array(_DWR2801_CELL) + o
    per = np.array([(-360, -360), (360, -360), (360, 360), (-360, 360), (-360, -360)]) + o
    chk = hbl.voronoi_precheck(c, per, hbl.MAX_FACES, perimeter_clip(per))
    assert 8 in [int(i) for i in chk["over"]], chk["over"]
    fixed, _, info = hbl.fix_faces(c, per, None, clip=perimeter_clip(per))
    assert info["left"] == 0 and info["check"]["max_sides"] <= 8, info


def _faces(vor, o, perim):
    """{(i, j): the two ends - o} of the Voronoi faces with both ends inside the perimeter."""
    v = vor.vertices - o
    vin = hbl.inside(v[:, 0], v[:, 1], perim)
    return {(min(i, j), max(i, j)): v[rv] for (i, j), rv in
            zip(vor.ridge_points, vor.ridge_vertices) if -1 not in rv and vin[rv].all()}


@test
def hecras_centred_voronoi_is_the_diagram_at_the_origin():
    """3.10.82 (#170): centred_voronoi of a layout at state-plane coordinates is the layout's
    diagram at the origin, shifted back (the same faces between the same points, their ends
    within 1e-6 ft), and voronoi_precheck there finds the cells over 8 faces it finds at the
    origin. The dense-streets layout jittered by 0.001 ft keeps its grid quads
    near-cocircular (about 1,000 faces under 0.001 ft): qhull on the raw state-plane
    coordinates gets about 1,200 of its faces wrong and passes all 4 cells over 8 faces."""
    if not _has_scipy():
        print("  (skipped: no scipy)")
        return
    from scipy.spatial import Voronoi
    need_osgeo()                      # perimeter_clip clips with osgeo.ogr
    from nd_breach_runner.core.hecras_model import perimeter_clip
    pts, perim, lines = _dense_streets(1)
    out, _, _ = hband.apply(pts, perim, lines, S, 3, 1.5, CELL, ranks=[1] * len(lines))
    p = out + np.random.default_rng(0).normal(0.0, 1e-3, out.shape)
    o = np.array([2761846.4323187, 484247.73932066])
    ref, got = _faces(Voronoi(p), 0.0, perim), _faces(hbl.centred_voronoi(p + o), o, perim)
    assert set(got) == set(ref), len(set(got) ^ set(ref))
    d = max(min(np.abs(got[k] - ref[k]).max(), np.abs(got[k][::-1] - ref[k]).max())
            for k in ref)
    assert d < 1e-6, d
    a = hbl.voronoi_precheck(p, perim, hbl.MAX_FACES, perimeter_clip(perim))
    b = hbl.voronoi_precheck(p + o, perim + o, hbl.MAX_FACES, perimeter_clip(perim + o))
    assert len(a["over"]) and list(a["over"]) == list(b["over"]), (list(a["over"]),
                                                                    list(b["over"]))
    assert a["max_sides"] == b["max_sides"], (a["max_sides"], b["max_sides"])


@test
def hecras_bands_two_rows_of_50_ft():
    """The 2 x 50 ft option (NDBREACH_BAND_CELL_FT=50, NDBREACH_BAND_ROWS=2): 25 and 75 ft
    rows off the road, faces on it, and far fewer points than 3 x 20 ft."""
    if not _has_scipy():
        print("  (skipped: no scipy)")
        return
    _, o20, _, s20, _ = _apply()
    _, o50, _, s50, geo = _apply(s=50.0, rows=2)
    assert s50["points_added"] < 0.5 * s20["points_added"], (s50, s20)
    assert hbl.share_on_faces(o50, np.array([(400, 1500), (1500, 1500)], float)) > 0.95
    q = o50[(np.abs(o50[:, 0] - 1025) < 0.5) & (o50[:, 1] > 1500) & (o50[:, 1] < 1600)]
    assert np.allclose(sorted(q[:, 1] - 1500)[:2], [25, 75], atol=0.6), q
    assert s50["width_each_side"] == 287.5


@test
def hecras_bands_keep_the_hard_points_and_g_lines():
    if not _has_scipy():
        print("  (skipped: no scipy)")
        return
    pts, lines, ranks, geo = _domain()
    hard = np.zeros(len(pts), bool)
    near = np.abs(pts[:, 1] - 1575) < 1
    hard[near] = True
    _, out, _, st, _ = _apply(hard=hard)
    for p in pts[hard]:
        assert (np.hypot(*(out - p).T) < 1e-9).any(), p
    g = hband.g_lines([geo["road"]], "road", S, CELL, 3)
    assert len(g) == 1 and g[0]["name"] == "Band road 1"
    assert g[0]["near"] == S and g[0]["far"] == CELL and g[0]["repeats"] == 3
    assert len(g[0]["line"]) >= 2


def _road_case(d):
    from nd_breach_runner.tests import test_hecras_p0 as p0
    import json
    from nd_breach_runner.core import hecras
    p0._run(d, dam_json_len_ft=1500.0)
    rp = os.path.join(d, hecras.MODEL_FOLDER, hecras.RUN_REPORT_JSON)
    with open(rp, encoding="utf-8") as f:
        rep = json.load(f)
    y = p0.Y0 - 2500.0
    rep["settings"]["road_lines"] = [[(p0.X0 - 2500.0, y), (p0.X0 + 2500.0, y)]]
    with open(rp, "w", encoding="utf-8") as f:
        json.dump(rep, f)
    return p0


@test
def hecras_bands_in_build_model_and_the_off_switch():
    """build_model: a road across the wet valley gets 'Band road' BreakLine blocks (50 ft
    near, Near Repeats 2 by default since 3.136.0) with faces on it, only in the wet area + 500 ft by default;
    line_bands='off' gives the grid without bands; a bad grading stops the build."""
    from nd_breach_runner.core import hecras_model as hm
    from nd_breach_runner.tests import test_hecras_seeds as ts
    from nd_breach_runner.tests import test_hecras_p0 as p0
    if p0._skip() or not _has_scipy():
        print("  (skipped: no GDAL / scipy)")
        return
    d = tempfile.mkdtemp()
    try:
        _road_case(d)
        r = hm.build_model(d, out_folder=os.path.join(d, "m"))
        info = r["info"]["line_bands"]
        assert info and info["on"], info
        g = r["paths"]["g01"]
        txt = open(g, encoding="latin-1").read()
        assert p0.unknown_keywords(g) == set(), p0.unknown_keywords(g)
        assert "BreakLine Name=Band road 1" in txt
        assert re.search(r"BreakLine Name=Band road 1\r?\n(.*\r?\n){0,4}BreakLine Near "
                         r"Repeats=2", txt), "Near Repeats"
        pts = ts._g01_points(g)
        assert len(pts) == r["info"]["cells"]
        assert info["points_added"] > 0
        lw = info["classes"]["road"]["length"]
        # wet: 800 m wide + 500 ft each side (~3,625 ft)
        assert 3400 < lw < 4000, lw
        assert any(n.startswith("Line bands: 2 row(s) of 50") for n in r["notes"])
        ra = hm.build_model(d, out_folder=os.path.join(d, "ma"), options={"band_extent": "all"})
        assert ra["info"]["line_bands"]["classes"]["road"]["length"] > lw + 500
        r0 = hm.build_model(d, out_folder=os.path.join(d, "m0"), options={"line_bands": "off"})
        assert r0["info"]["line_bands"] is None
        assert "Band road" not in open(r0["paths"]["g01"], encoding="latin-1").read()
        assert r0["info"]["cells"] == info["points_before"]
        try:
            hm.build_model(d, out_folder=os.path.join(d, "mb"), options={"band_grading": 3})
        except hm.HecRasModelError as e:
            assert "grading" in str(e)
        else:
            raise AssertionError("bad grading accepted")
    finally:
        shutil.rmtree(d)


@test
def anuga_band_is_off_by_default_and_adds_size_lines_when_on():
    from nd_breach_runner.core import anuga_model as am
    from nd_breach_runner.core import gmsh_mesher as gm

    class St:
        threads = 1
        gmsh = None
        fine_area_m2 = 25.0
    st = St()
    outer = [[0, 0], [2000, 0], [2000, 2000], [0, 2000]]
    emb = [np.array([[100, 1000], [1900, 1000]], float)]
    cul = [{"end_points": [[1000, 990], [1000, 1010]]}]
    args = (None, outer, (100.0, 100.0), [[50, 50], [150, 50]], cul, [], st)
    s0 = am.gmsh_spec(*args, channel=[], embankments=emb)
    assert "size_lines" not in s0 and "band" not in s0
    st.gmsh = am.gmsh_env_options(None, environ={"NDBREACH_ANUGA_BAND": "on"})
    assert st.gmsh == {"band": "on"}
    am.check_gmsh_options(st)
    s1 = am.gmsh_spec(*args, channel=[], embankments=emb)
    assert "band" not in s1 and len(s1["size_lines"]) == 2, s1.get("size_lines")
    assert all(sl["size"] == 6.1 and sl["dist_min"] == 18.3 and sl["dist_max"] > 18.3
               for sl in s1["size_lines"])
    assert {k: v for k, v in s1.items() if k != "size_lines"} == s0
    gm.size_lines_of(s1)
    st.gmsh = {"band": "maybe"}
    try:
        am.check_gmsh_options(st)
    except am.ModelError as e:
        assert "band" in str(e)
    else:
        raise AssertionError("bad band accepted")
    st.gmsh = {"band": "on", "band_cell_m": -1}
    try:
        am.check_gmsh_options(st)
    except am.ModelError:
        pass
    else:
        raise AssertionError("bad band_cell_m accepted")
    # the gate follows the size lines: 6.1 m edges ask for (6.1 / 1.3) m equilateral triangles
    g = dict(gm.default_sizes(), min_area_m2=100.0, size_line_min_m=6.1)
    intended, tol, gate = gm.gate_area(g)
    assert abs(intended - np.sqrt(3) / 4 * (6.1 / 1.3) ** 2) < 1e-9 and gate < 7.0
    assert gm.gate_area(dict(gm.default_sizes(), min_area_m2=100.0))[0] == 100.0


@test
def workflow_report_keeps_the_rail_coordinates():
    import inspect
    from nd_breach_runner.core import workflow
    src = inspect.getsource(workflow)
    assert 'report["rail_lines_xy"]' in src
