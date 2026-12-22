"""3.150.0: boannmesh, the 2D-area mesh checked as HEC-RAS will build it from the FINAL
computation points (after the structure breaklines move them), its quality figures, the cells as
GeoJSON, and the same check on a HEC-RAS .g01 file from the command line. Also the README's
Voronoi / perimeter pre-check rows, which said "not run (no scipy)" on Absaraka hec_3137_g14
although both checks had run."""
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import boannmesh as bm
from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.tests.registry import Skip, need_osgeo, test

RING = np.array([[440.0, 450.0], [460.0, 450.0], [450.0, 440.0], [450.0, 460.0]])
PER = np.array([[0.0, 0.0], [1000.0, 0.0], [1000.0, 800.0], [0.0, 800.0]])


def _need():
    need_osgeo()
    try:
        from scipy.spatial import Voronoi  # noqa: F401
    except ImportError:
        raise Skip("no scipy in this Python")


def _grid(step=100.0):
    xs, ys = np.meshgrid(np.arange(step / 2, 1000.0, step), np.arange(step / 2, 800.0, step))
    return np.c_[xs.ravel(), ys.ravel()]


def _g01(path, pts, per=PER, cell=100.0, name="Downstream"):
    L = ["Geom Title=t", "Storage Area={},500,400".format(name.ljust(16)),
         "Storage Area Surface Line= {} ".format(len(per))]
    L += [s.ljust(48) for s in hm.lines_xy(per, 1)]
    L += ["Storage Area Is2D=-1",
          "Storage Area Point Generation Data=,,{0:g},{0:g}".format(cell),
          "Storage Area 2D Points= {} ".format(len(pts))]
    L += hm.lines_xy(pts, 2)
    L += ["Storage Area Mannings=0.05", ""]
    with open(path, "w") as f:
        f.write("\r\n".join(L))


@test
def boannmesh_square_grid_passes_with_even_cells():
    _need()
    g = bm.gate(_grid(), PER, 100.0, clip=hm.perimeter_clip(PER))
    assert g["ok"] and not g["why"], g["why"]
    q = g["quality"]
    assert q["cells"] == 80 and q["small_cells"] == 0 and q["size_jumps"] == 0, q
    assert abs(q["smallest_cell_fraction"] - 1.0) < 1e-6 and q["max_neighbour_ratio"] == 1.0
    assert q["points_outside"] == 0 and q["min_point_to_perimeter"] == 50.0
    assert q["flagged_cells"] == 0
    assert g["check"]["max_sides"] == 4


@test
def boannmesh_flags_size_jumps_small_cells_and_fails_points_outside():
    _need()
    pts = np.vstack([_grid(), RING])          # a tiny cell ringed by four points
    g = bm.gate(pts, PER, 100.0, clip=hm.perimeter_clip(PER))
    q = g["quality"]
    assert g["ok"], g["why"]
    assert q["small_cells"] >= 1 and q["size_jumps"] >= 1 and q["max_neighbour_ratio"] > 4
    assert any(w["why"].startswith("size jump") for w in q["worst"]), q["worst"]
    out = np.vstack([_grid(), [[1050.0, 400.0]]])
    g2 = bm.gate(out, PER, 100.0, clip=hm.perimeter_clip(PER))
    assert not g2["ok"] and any("outside the perimeter" in w for w in g2["why"]), g2["why"]


@test
def boannmesh_geojson_flagged_and_all():
    _need()
    pts = np.vstack([_grid(), RING])
    g = bm.gate(pts, PER, 100.0, clip=hm.perimeter_clip(PER))
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "c.geojson")
        n = bm.write_geojson(p, pts, g, crs="EPSG:2266", mode="flagged", cell=100.0)
        doc = json.load(open(p))
        assert doc["crs"]["properties"]["name"] == "EPSG:2266"
        assert 0 < n == len(doc["features"]) < len(pts)
        assert any(f["properties"]["flags"] for f in doc["features"])
        n_all = bm.write_geojson(p, pts, g, mode="all", cell=100.0)
        assert n_all == len(pts)
        f0 = json.load(open(p))["features"][0]["properties"]
        assert f0["cell"] == 1 and f0["sides"] == 4 and f0["area_frac"] == 1.0
    finally:
        shutil.rmtree(d)
    assert bm.cells_mode({}) == "flagged" and bm.cells_mode({bm.CELLS_ENV: "all"}) == "all"
    assert bm.cells_mode({bm.CELLS_ENV: "0"}) == "off"


@test
def boannmesh_reads_a_g01_and_checks_it_from_the_command_line():
    _need()
    d = tempfile.mkdtemp()
    try:
        g01 = os.path.join(d, "m.g01")
        _g01(g01, _grid())
        a = bm.read_g01(g01)
        assert len(a) == 1 and a[0]["name"] == "Downstream" and a[0]["cell"] == 100.0
        assert np.allclose(a[0]["points"], _grid()) and np.allclose(a[0]["perimeter"], PER)
        rep, gj = os.path.join(d, "r.json"), os.path.join(d, "c.geojson")
        assert bm.main(["check", g01, "--json", rep, "--geojson", gj, "--all"]) == 0
        r = json.load(open(rep))
        assert r[0]["ok"] and r[0]["quality"]["cells"] == 80
        assert len(json.load(open(gj))["features"]) == 80
        bad = os.path.join(d, "bad.g01")
        _g01(bad, np.vstack([_grid(), [[1050.0, 400.0]]]))
        assert bm.main(["check", bad]) == 1
        assert bm.main(["check", os.path.join(d, "missing.g01")]) == 2
    finally:
        shutil.rmtree(d)


@test
def boannmesh_runs_on_the_final_points_of_a_build_and_fills_the_readme():
    """End to end on test_hecras_p0's synthetic run with a culvert (structure breaklines move
    points after the Voronoi pre-check): the README's pre-check rows show the counts (not "not
    run (no scipy)"), the boannmesh row is filled and GIS/mesh_cells.geojson is written."""
    from nd_breach_runner.tests import test_hecras_p0 as P
    if P._skip():
        return
    d = tempfile.mkdtemp()
    try:
        P._run(d)
        an = os.path.join(d, "anuga_run")
        bmod = os.path.join(an, "_breach_model")
        os.makedirs(bmod)
        yc = P.Y0 - 1500.0
        used = [{"kind": "culvert", "line": [[P.X0, yc + 15.0], [P.X0, yc - 15.0]],
                 "width_m": 1.2, "height_m": 0.9, "shape": "box", "barrels": 1,
                 "invert_up_m": None, "invert_dn_m": None, "manning": 0.013, "losses": 1.0,
                 "name": "NDDOT 1"}]
        with open(os.path.join(bmod, "run_report.json"), "w") as f:
            json.dump({"structures_used": used, "work_crs": "EPSG:26914"}, f)
        out = os.path.join(d, "model")
        r = hm.build_model(d, out_folder=out, options={"structures_from": an})
        mc = r["info"]["mesh_check"]
        assert mc["boannmesh"]["ok"] and mc["voronoi_precheck"]["cells"] == len(r["model"].points)
        rd = open(os.path.join(out, "README_HECRAS.md")).read()
        assert "not run (no scipy)" not in rd, [ln for ln in rd.splitlines() if "scipy" in ln]
        row = [ln for ln in rd.splitlines() if ln.startswith("| Mesh quality (boannmesh")]
        assert row and "not run" not in row[0], row
        assert any(n.startswith("boannmesh (final points") for n in r["notes"]), r["notes"]
        assert os.path.exists(os.path.join(out, "GIS", bm.CELLS_FILE))
    finally:
        shutil.rmtree(d)


@test
def boannmesh_fails_a_sharp_perimeter_corner_and_only_warns_on_perimeter_slivers():
    """PC for_cloud sets (12-08): HEC-RAS 7.0.2 overflowed on an 11.3 deg perimeter spike, and
    meshed a set with grid points on perimeter corners (slivers / corners on a cell edge)."""
    _need()
    spike = np.array([[0.0, 0.0], [1000.0, 0.0], [1000.0, 380.0], [1300.0, 400.0],
                      [1000.0, 420.0], [1000.0, 800.0], [0.0, 800.0]])
    g = bm.gate(_grid(), spike, 100.0, clip=bm.perimeter_clip(spike), sharp_fail=True)
    assert not g["ok"] and g["sharp_corners"][0][0] == 3, g["sharp_corners"]
    assert any("perimeter corner 4 at (1300.0, 400.0)" in w for w in g["why"]), g["why"]
    # an existing geometry: a risk, not a fail (HEC-RAS meshed some sets with such corners)
    g1 = bm.gate(_grid(), spike, 100.0, clip=bm.perimeter_clip(spike))
    assert g1["ok"] and g1["risk"] and not g1["why"], g1
    assert bm.sharp_corners(PER) == []
    # a grid point exactly on a perimeter corner: warnings, not a fail
    notch = np.array([[0.0, 0.0], [1000.0, 0.0], [1000.0, 800.0], [450.0, 800.0],
                      [450.0, 750.0], [350.0, 750.0], [350.0, 800.0], [0.0, 800.0]])
    pts = _grid()
    pts = pts[~((pts[:, 1] > 740.0) & (np.abs(pts[:, 0] - 400.0) < 60.0))]
    pts = np.vstack([pts, [[450.0, 750.0]]])
    g2 = bm.gate(pts, notch, 100.0, clip=bm.perimeter_clip(notch))
    assert g2["ok"], g2["why"]
    assert g2["check"]["perimeter_corners_near_edge"] == 0 or g2["warn"], g2


@test
def boannmesh_band_cells_are_not_small_and_it_needs_only_numpy_scipy_osgeo():
    """A band of half-size cells is not 'small' (PC banded set: 151,375 band cells flagged
    against the nominal cell); the module imports nothing that needs DamSafety Core."""
    _need()
    fine = np.c_[np.arange(25.0, 1000.0, 50.0), np.full(20, 425.0)]
    fine = np.vstack([fine, np.c_[np.arange(25.0, 1000.0, 50.0), np.full(20, 375.0)]])
    pts = _grid()
    pts = pts[np.abs(pts[:, 1] - 400.0) > 60.0]
    pts = np.vstack([pts, fine])
    q = bm.gate(pts, PER, 100.0, clip=bm.perimeter_clip(PER))["quality"]
    assert q["small_cells"] == 0, q
    src = open(bm.__file__).read()
    assert "hecras_model" not in "".join(ln for ln in src.splitlines()
                                         if ln.lstrip().startswith(("from ", "import ")))


def _banded():
    """100 ft cells, with two rows of 25 ft cells on each side of y = 400 (a road band)."""
    pts = _grid()
    pts = pts[np.abs(pts[:, 1] - 400.0) > 60.0]
    xs = np.arange(12.5, 1000.0, 25.0)
    band = [np.c_[xs, np.full(len(xs), y)] for y in (362.5, 387.5, 412.5, 437.5)]
    return np.vstack([pts] + band)


@test
def boannmesh_culvert_ends_in_small_cells_are_flagged():
    """3.155.0: a culvert end in a cell under half a full cell is a warning and a flag."""
    _need()
    pts = _banded()
    ends = [("C1", (500.0, 390.0)), ("C1", (500.0, 250.0))]
    g = bm.gate(pts, PER, 100.0, clip=bm.perimeter_clip(PER), culvert_ends=ends)
    ce = g["culvert_ends"]
    assert ce["ends"] == 2 and ce["small"] == 1 and ce["names"] == ["C1"], ce
    assert any("culvert end" in w for w in g["warn"]), g["warn"]
    assert g["ok"]


@test
def hecras_barrel_ends_move_out_of_band_cells_to_full_cells():
    """3.155.0: a barrel GIS end in a 25 ft band cell moves outward along its barrel to the
    lowest ground in a full-size (100 ft) cell; an end already in a full cell stays."""
    _need()
    pts = _banded()

    def ground(xy):
        xy = np.asarray(xy, float).reshape(-1, 2)
        return 1000.0 - 0.01 * np.abs(xy[:, 1] - 400.0) + 0.5 * (np.abs(xy[:, 1] - 230.0) < 15)

    conns = [{"name": "C1", "culvert": {"gis": [((500.0, 420.0), (500.0, 380.0))]}},
             {"name": "C2", "culvert": {"gis": [((300.0, 650.0), (300.0, 150.0))]}}]
    rep = hm.anchor_barrel_ends(pts, PER, conns, ground, 100.0, 5.0)
    assert rep["ends"] == 4 and rep["small"] == 2 and rep["moved"] == 2, rep
    (u, d), = conns[0]["culvert"]["gis"]
    assert u[0] == 500.0 and d[0] == 500.0
    assert u[1] > 450.0 and d[1] < 350.0, (u, d)          # out of the band, each its own side
    for e in (u, d):
        g = bm.gate(pts, PER, 100.0, clip=bm.perimeter_clip(PER), culvert_ends=[("C1", e)])
        assert g["culvert_ends"]["small"] == 0, (e, g["culvert_ends"])
    assert conns[1]["culvert"]["gis"] == [((300.0, 650.0), (300.0, 150.0))]
    assert all(m["to_frac"] >= hm.BARREL_FULL_FRAC for m in rep["moves"]), rep["moves"]
    assert all(m["how"] == "along" for m in rep["moves"]), rep["moves"]
    assert hm.barrel_anchor({}) and not hm.barrel_anchor({hm.BARREL_ANCHOR_ENV: "0"})


@test
def hecras_barrel_end_with_no_full_cell_on_its_line_moves_to_the_nearest_full_cell():
    """3.172.0: a barrel that runs along the band (no full cell on its own line within reach)
    falls back to the nearest full-size cell outward, off the barrel line."""
    _need()
    pts = _banded()

    def ground(xy):
        return np.full(np.asarray(xy, float).reshape(-1, 2).shape[0], 1000.0)

    # a barrel lying along the band row y = 412.5 (every cell on the line is a 25 ft band cell),
    # with its connection (road) line along the band at y = 400. Both ends sit just north of
    # the road, so the nearest full cells on their own side are north; full cells sit south too,
    # across the road, and must not be chosen.
    conns = [{"name": "B1", "line": [(250.0, 400.0), (550.0, 400.0)],
              "culvert": {"gis": [((500.0, 412.5), (300.0, 412.5))]}}]
    rep = hm.anchor_barrel_ends(pts, PER, conns, ground, 100.0, 5.0)
    assert rep["small"] == 2 and rep["moved"] == 2 and rep["left"] == [], rep
    assert all(m["how"] == "nearest" and m["to_frac"] >= hm.BARREL_FULL_FRAC
               for m in rep["moves"]), rep["moves"]
    for m in rep["moves"]:
        assert float(m["to"][1]) > 437.5, m                           # same side (north) of road
    for (u, d), in [conns[0]["culvert"]["gis"]]:
        for e in (u, d):
            g = bm.gate(pts, PER, 100.0, clip=bm.perimeter_clip(PER), culvert_ends=[("B1", e)])
            assert g["culvert_ends"]["small"] == 0, (e, g["culvert_ends"])


@test
def boannmesh_generate_keeps_the_first_backup_across_repeated_runs():
    """3.176.0: `boannmesh generate` rewrites the .g01 in place after a .g01.bak. A second run must
    KEEP the first .g01.bak (the pristine original) rather than overwrite it with an
    already-rewritten .g01 - otherwise the hand-made original computation points could not be
    restored. --no-backup writes no .g01.bak at all."""
    _need()
    d = tempfile.mkdtemp()
    try:
        g01 = os.path.join(d, "m.g01")
        _g01(g01, _grid())
        original = open(g01, "rb").read()
        bak = g01 + ".bak"
        # run 1: the pristine .g01 is copied to .g01.bak, then the .g01 is rewritten in place
        assert bm.main(["generate", g01]) == 0
        assert os.path.exists(bak), "first run wrote no .g01.bak"
        assert open(bak, "rb").read() == original, "first .g01.bak is not the pristine original"
        rewritten = open(g01, "rb").read()
        assert rewritten != original, "generate did not rewrite the .g01"
        # run 2: the .g01 on disk is now the rewritten one; the .g01.bak MUST stay the original,
        # not be clobbered with the rewritten file (the regression this guards against)
        assert bm.main(["generate", g01]) == 0
        assert open(bak, "rb").read() == original, \
            "second run overwrote .g01.bak with a rewritten file - the original points are lost"
        # --no-backup: a fresh export writes no .g01.bak
        g01n = os.path.join(d, "n.g01")
        _g01(g01n, _grid())
        assert bm.main(["generate", g01n, "--no-backup"]) == 0
        assert not os.path.exists(g01n + ".bak"), "--no-backup still wrote a .g01.bak"
    finally:
        shutil.rmtree(d)


def _two_area_g01(path):
    """Two 2D areas in one .g01: 'Downstream' then 'Upstream' (shifted 2000 ft east)."""
    a = os.path.join(os.path.dirname(path), "_a.tmp")
    b = os.path.join(os.path.dirname(path), "_b.tmp")
    _g01(a, _grid())
    _g01(b, _grid() + [2000.0, 0.0], per=PER + [2000.0, 0.0], name="Upstream")
    ta = open(a, newline="").read().split("\r\n")
    tb = open(b, newline="").read().split("\r\n")[1:]   # drop the second Geom Title
    with open(path, "w", newline="") as f:
        f.write("\r\n".join(ta[:-1] + tb))
    os.remove(a)
    os.remove(b)


@test
def boannmesh_generate_gate_failure_leaves_the_g01_untouched_and_exits_nonzero():
    """Review of #763: the gate runs on the new points BEFORE anything is written. A failing
    area (here the second of two) leaves the .g01 byte-for-byte as it was, writes no .g01.bak
    and exits 1; the passing first area is not rewritten either."""
    _need()
    from nd_breach_runner.core import boannmesh_cvt as cvt
    d = tempfile.mkdtemp()
    real_q = cvt.quality
    try:
        g01 = os.path.join(d, "m.g01")
        _two_area_g01(g01)
        assert [a["name"] for a in bm.read_g01(g01)] == ["Downstream", "Upstream"]
        before = open(g01, "rb").read()

        def gate_fails_upstream(points, perimeter, cell, **k):
            g = real_q(points, perimeter, cell, **k)
            if float(np.min(np.asarray(perimeter)[:, 0])) >= 1999.0:
                g = dict(g, ok=False, why=["forced failure"])
            return g
        cvt.quality = gate_fails_upstream
        assert bm.main(["generate", g01]) == 1
        assert open(g01, "rb").read() == before, "a failed generate changed the .g01"
        assert not os.path.exists(g01 + ".bak"), "a failed generate wrote a .g01.bak"
        cvt.quality = real_q
        # both pass -> both areas rewritten in one go, exit 0
        assert bm.main(["generate", g01]) == 0
        after = bm.read_g01(g01)
        assert len(after) == 2 and open(g01, "rb").read() != before
        # a bad --count stops before any write
        now = open(g01, "rb").read()
        assert bm.main(["generate", g01, "--count", "-1", "--no-backup"]) == 2
        assert open(g01, "rb").read() == now
    finally:
        cvt.quality = real_q
        shutil.rmtree(d)


@test
def boannmesh_generate_refuses_a_folder_with_several_g01_files():
    _need()
    d = tempfile.mkdtemp()
    try:
        for n in ("b.g01", "a.g01"):
            _g01(os.path.join(d, n), _grid())
        before = {n: open(os.path.join(d, n), "rb").read() for n in ("a.g01", "b.g01")}
        assert bm.main(["generate", d]) == 2
        for n, raw in before.items():
            assert open(os.path.join(d, n), "rb").read() == raw, n + " was changed"
        # naming the file is fine
        assert bm.main(["generate", os.path.join(d, "a.g01"), "--no-backup"]) == 0
        assert open(os.path.join(d, "b.g01"), "rb").read() == before["b.g01"]
    finally:
        shutil.rmtree(d)


@test
def boannmesh_generate_refuses_culverts_and_a_preprocessed_hdf():
    _need()
    from nd_breach_runner.core import boannmesh_cvt as cvt
    d = tempfile.mkdtemp()
    try:
        g01 = os.path.join(d, "m.g01")
        _g01(g01, _grid())
        base = open(g01, newline="").read()
        # a culvert connection -> refused without --allow-culverts
        conn = ("Connection=Culvert 1       ,500,400\r\nConnection Line=2\r\n" +
                "".join(cvt._xy_lines([(500.0, 300.0), (500.0, 500.0)])) +
                "\r\nConnection Culv=-1\r\n")
        with open(g01, "w", newline="") as f:
            f.write(base + conn)
        before = open(g01, "rb").read()
        assert bm.main(["generate", g01, "--no-backup"]) == 2
        assert open(g01, "rb").read() == before
        bl = cvt.read_g01_breaklines(g01, connections=True)
        assert [b["name"] for b in bl] == ["Culvert 1"] and bl[0]["culvert"]
        # a preprocessed .g01.hdf -> refused without --drop-hdf; moved aside with it
        _g01(g01, _grid())
        open(g01 + ".hdf", "wb").write(b"old mesh")
        before = open(g01, "rb").read()
        assert bm.main(["generate", g01, "--no-backup"]) == 2
        assert open(g01, "rb").read() == before
        assert bm.main(["generate", g01, "--no-backup", "--drop-hdf"]) == 0
        assert not os.path.exists(g01 + ".hdf") and os.path.exists(g01 + ".hdf.stale")
    finally:
        shutil.rmtree(d)


@test
def boannmesh_generate_rewrites_an_area_with_a_latin1_name():
    _need()
    d = tempfile.mkdtemp()
    try:
        g01 = os.path.join(d, "m.g01")
        _g01(g01, _grid(), name="Caf\xe9")
        raw = open(g01, newline="").read()
        with open(g01, "wb") as f:                           # write the name as one Latin-1 byte
            f.write(raw.encode("latin-1"))
        assert [a["name"] for a in bm.read_g01(g01)] == ["Caf\xe9"]
        assert bm.main(["generate", g01, "--no-backup"]) == 0
        assert b"Storage Area=Caf\xe9" in open(g01, "rb").read()
    finally:
        shutil.rmtree(d)



def _corner_ring(deg, length=300.0):
    """The 1000 x 800 ft rectangle with one outward corner of deg degrees at the middle of its
    right side (vertex 4)."""
    import math
    t = math.radians(deg)
    return np.array([[0.0, 0.0], [1000.0, 0.0],
                     [1000.0, 400.0 - length * math.sin(t / 2)],
                     [1000.0 + length * math.cos(t / 2), 400.0],
                     [1000.0, 400.0 + length * math.sin(t / 2)],
                     [1000.0, 800.0], [0.0, 800.0]])


@test
def boannmesh_warns_on_perimeter_corners_between_20_and_40_degrees():
    """3.182.0: HEC-RAS 7.0.2 stopped the Absaraka ND00199 export with "2 face errors detected on
    the perimeter of the mesh" on 33.8 and 39.0 deg corners, which the 20 deg check let through.
    gate() warns about 20-40 deg corners (the chamfer threshold hecras_perim.MIN_ANGLE_DEG) and
    never fails on them; under 20 deg still fails with sharp_fail."""
    _need()
    from nd_breach_runner.core import hecras_perim as hp
    assert hp.MIN_ANGLE_DEG == 40.0

    def face_warns(g):
        return [w for w in g["warn"] if "face errors detected on the perimeter" in w]

    r35 = _corner_ring(35.0)
    for sf in (False, True):
        g = bm.gate(_grid(), r35, 100.0, clip=bm.perimeter_clip(r35), sharp_fail=sf)
        w = face_warns(g)
        assert g["ok"] and not g["why"] and len(w) == 1, (sf, g["ok"], g["why"], g["warn"])
        assert "perimeter corner 4 at (1286.1, 400.0) is 35 deg" in w[0], w
        assert "perim_chamfer on" in w[0], w
        assert not g["risk"], g["risk"]

    r50 = _corner_ring(50.0)
    for sf in (False, True):
        g = bm.gate(_grid(), r50, 100.0, clip=bm.perimeter_clip(r50), sharp_fail=sf)
        assert g["ok"] and not face_warns(g), (sf, g["why"], g["warn"])

    r15 = _corner_ring(15.0)
    g = bm.gate(_grid(), r15, 100.0, clip=bm.perimeter_clip(r15), sharp_fail=True)
    assert not g["ok"] and any("is 15 deg (under 20" in w for w in g["why"]), g["why"]
    assert not face_warns(g), g["warn"]          # under 20 deg: the existing sharp-corner line
    g1 = bm.gate(_grid(), r15, 100.0, clip=bm.perimeter_clip(r15))
    assert g1["ok"] and g1["risk"] and not face_warns(g1), g1


def _notch_ring(deg, depth=300.0):
    """The 1000 x 800 ft rectangle with a V notch of deg degrees cut INTO its top edge, tip at
    (500, 800 - depth) (vertex 4). sharp_corners reads the tip as deg, the same as the outward
    corner of _corner_ring(deg); its interior angle is 360 - deg, so the chamfer leaves it."""
    import math
    w = depth * math.tan(math.radians(deg) / 2.0)
    return np.array([[0.0, 0.0], [1000.0, 0.0], [1000.0, 800.0],
                     [500.0 + w, 800.0], [500.0, 800.0 - depth], [500.0 - w, 800.0],
                     [0.0, 800.0]])


@test
def boannmesh_tells_a_notch_the_chamfer_cannot_fix_it():
    """3.182.0 review fix: sharp_corners measures the unsigned angle between the two edges, so a
    30 deg notch cut into the outline reads the same as a 30 deg spike sticking out of it. The
    chamfer goes by the interior angle and never blunts a reflex vertex (hecras_perim
    test_perim_chamfer_leaves_a_sharp_reflex_notch_alone), so the 20-40 deg warning must not
    send the engineer to perim_chamfer for a notch."""
    _need()
    from nd_breach_runner.core import hecras_perim as hp
    from nd_breach_runner.core import hecras_breaklines as hbl

    def face_warns(g):
        return [w for w in g["warn"] if "face errors detected on the perimeter" in w]

    def _pts(ring):
        """_grid() without the points the notch puts outside the ring (gate counts those in
        why, which would mask what this test is about)."""
        p = _grid()
        return p[hbl.inside(p[:, 0], p[:, 1], ring)]

    rn = _notch_ring(30.0)
    # the tip reads 30 deg to sharp_corners but is reflex to the chamfer's own measure
    assert [t[:1] + t[3:] for t in bm.sharp_corners(rn, 40.0)] == [(4, 30.0)], \
        bm.sharp_corners(rn, 40.0)
    assert abs(hp.interior_angles(rn)[4] - 330.0) < 0.1, hp.interior_angles(rn)
    kept, info = hp.chamfer_ring(rn, min_deg=40.0, setback=40.0)
    assert not info["chamfered"] and np.array_equal(kept, rn), info

    for sf in (False, True):
        g = bm.gate(_pts(rn), rn, 100.0, clip=bm.perimeter_clip(rn), sharp_fail=sf)
        w = face_warns(g)
        assert g["ok"] and not g["why"] and len(w) == 1, (sf, g["ok"], g["why"], g["warn"])
        assert "is a 30 deg notch into the outline" in w[0], w
        assert "the outline itself needs editing" in w[0], w
        assert "perim_chamfer on" not in w[0], w     # the switch cannot move this corner

    # the outward corner of the same angle still gets the chamfer as its remedy
    rc = _corner_ring(30.0)
    g = bm.gate(_pts(rc), rc, 100.0, clip=bm.perimeter_clip(rc))
    w = face_warns(g)
    assert len(w) == 1 and "perim_chamfer on" in w[0], w
    assert "notch into the outline" not in w[0], w


@test
def boannmesh_reports_a_corner_on_the_20_deg_boundary_in_one_list_only():
    """3.185.0: sharp_corners decides membership on the raw angle but reports it rounded to one
    decimal, so filtering the 20-40 band on the reported angle put a corner of 19.97 deg in both
    lists at once: the under-20 line (raw 19.97 < 20) and the band (rounded 20.0 >= 20). One
    corner read as a failure and as a 20-40 warning in the same report, which also contradicted
    3.182.0's "corners under 20 degrees keep their old behaviour". The same rounding made the
    under-20 line itself read "is 20 deg (under 20: ...)", so every angle gate() prints is now
    the raw one and only the threshold tests use a fixed number."""
    _need()

    def face_warns(g):
        return [w for w in g["warn"] if "face errors detected on the perimeter" in w]

    r = _corner_ring(19.97)
    # the straddle this test is about: raw under 20 (so sharp_corners' own 20 deg call takes
    # it) while the angle it reports rounds to exactly 20.0
    under = bm.sharp_corners(r)
    assert [t[0] for t in under] == [3], under
    assert under[0][3] == 20.0, under
    assert [t[0] for t in bm.sharp_corners(r, 40.0)] == [3], bm.sharp_corners(r, 40.0)

    # risk (or why, with sharp_fail) names it once, at its real angle; not the band as well
    g = bm.gate(_grid(), r, 100.0, clip=bm.perimeter_clip(r))
    corner_risks = [w for w in g["risk"] if "perimeter corner" in w]
    assert len(corner_risks) == 1, g["risk"]
    assert "is 19.97 deg (under 20" in corner_risks[0], corner_risks   # not "is 20 deg (under 20"
    assert not face_warns(g), g["warn"]

    gf = bm.gate(_grid(), r, 100.0, clip=bm.perimeter_clip(r), sharp_fail=True)
    assert not gf["ok"] and any("is 19.97 deg (under 20" in w for w in gf["why"]), gf["why"]
    assert not face_warns(gf), gf["warn"]

    # a corner clear of the boundary is still banded, so this did not just empty the band
    r35 = _corner_ring(35.0)
    g35 = bm.gate(_grid(), r35, 100.0, clip=bm.perimeter_clip(r35))
    assert len(face_warns(g35)) == 1, g35["warn"]
    assert "is 35 deg (20-40 deg:" in face_warns(g35)[0], g35["warn"]   # a round angle is bare


@test
def boannmesh_names_a_remedy_the_configured_chamfer_can_carry_out():
    """3.185.0: the chamfer's threshold is configurable (perim_chamfer_deg /
    NDBREACH_HECRAS_PERIM_CHAMFER_DEG, 1-90 deg) and a set-back of 0 blunts nothing, but the
    3.182.0 warning read hecras_perim.MIN_ANGLE_DEG for both the band and the remedy. With the
    threshold at 25 it told the engineer "perim_chamfer on blunts it" about a 35 deg corner that
    chamfer_ring(min_deg=25) provably leaves. The band itself must NOT narrow with the setting:
    how sharp a corner HEC-RAS 7.0.2 reports a face error on (33.8 and 39.0 deg on Absaraka) is
    a property of HEC-RAS, and narrowing it would silence exactly those corners."""
    _need()
    from nd_breach_runner.core import hecras_perim as hp

    def face_warns(g):
        return [w for w in g["warn"] if "face errors detected on the perimeter" in w]

    r = _corner_ring(35.0)
    clip = bm.perimeter_clip(r)

    # the chamfer really does leave this corner once its threshold is below 35
    low = hp.settings_for_export({}, environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "on",
                                              "NDBREACH_HECRAS_PERIM_CHAMFER_DEG": "25"})[0]
    assert low["deg"] == 25.0 and low["setback_ft"] > 0.0, low
    kept, info = hp.chamfer_ring(r, min_deg=low["deg"], setback=low["setback_ft"])
    assert not info["chamfered"] and np.array_equal(kept, r), info
    at40, info40 = hp.chamfer_ring(r, min_deg=40.0, setback=low["setback_ft"])
    assert info40["chamfered"] and not np.array_equal(at40, r), info40

    # default (no chamfer passed): exactly as 3.182.0 worded it
    w = face_warns(bm.gate(_grid(), r, 100.0, clip=clip))
    assert len(w) == 1 and "perim_chamfer on" in w[0], w

    # threshold below the corner: still warned, but pointed at the outline
    w = face_warns(bm.gate(_grid(), r, 100.0, clip=clip, chamfer=low))
    assert len(w) == 1, w
    assert "is 35 deg (20-40 deg:" in w[0], w        # the band did not narrow to 20-25
    assert "set to blunt corners under 25 deg" in w[0], w
    assert "the outline itself needs editing" in w[0], w
    assert "perim_chamfer on" not in w[0], w

    # a set-back of 0 means the chamfer moves nothing, whatever the threshold says
    none_ft = hp.settings_for_export({}, environ={"NDBREACH_HECRAS_PERIM_CHAMFER_FT": "0"})[0]
    assert none_ft["setback_ft"] == 0.0 and none_ft["mode"] is False, none_ft
    w = face_warns(bm.gate(_grid(), r, 100.0, clip=clip, chamfer=none_ft))
    assert len(w) == 1 and "set to move nothing (perim_chamfer_ft 0)" in w[0], w
    assert "perim_chamfer on" not in w[0], w

    # the configured default (40 deg, non-zero set-back) keeps the original wording
    plain = hp.settings_for_export({}, environ={"NDBREACH_HECRAS_PERIM_CHAMFER": "on"})[0]
    assert plain["deg"] == 40.0, plain
    w = face_warns(bm.gate(_grid(), r, 100.0, clip=clip, chamfer=plain))
    assert len(w) == 1 and "perim_chamfer on" in w[0], w

    # The remedy's threshold test must read the RAW angle, as chamfer_ring's own does
    # ("if ang >= min_deg: continue"), not the one sharp_corners reports rounded to a decimal.
    # The first cut of this fix compared the rounded value, so every corner whose raw angle
    # rounds up to the threshold was told the chamfer leaves it while the chamfer blunts it.
    for raw_deg, cfg in ((39.97, plain), (39.99, plain), (24.97, low), (24.9, low)):
        rr = _corner_ring(raw_deg)
        blunted = hp.chamfer_ring(rr, min_deg=cfg["deg"], setback=cfg["setback_ft"])[1]
        assert blunted["chamfered"], (raw_deg, cfg["deg"], blunted)
        ww = face_warns(bm.gate(_grid(), rr, 100.0, clip=bm.perimeter_clip(rr), chamfer=cfg))
        assert len(ww) == 1, (raw_deg, ww)
        assert "so it leaves this one" not in ww[0], (raw_deg, cfg["deg"], ww[0])
        assert "perim_chamfer on" in ww[0], (raw_deg, ww[0])
        # and the angle printed is the real one, not the value rounded towards the threshold
        assert "is {:g} deg ".format(raw_deg) in ww[0], (raw_deg, ww[0])

    # and a corner genuinely above the configured threshold still says so
    above = _corner_ring(25.03)
    assert not hp.chamfer_ring(above, min_deg=low["deg"],
                               setback=low["setback_ft"])[1]["chamfered"]
    ww = face_warns(bm.gate(_grid(), above, 100.0, clip=bm.perimeter_clip(above), chamfer=low))
    assert len(ww) == 1 and "so it leaves this one" in ww[0], ww


@test
def boannmesh_check_reads_the_chamfer_settings_of_its_own_process():
    """3.185.0: `boannmesh check` prints gate()'s warnings verbatim, so the perimeter-corner
    remedy has to read the chamfer settings this process can see. check_area() called gate()
    with no chamfer, so with NDBREACH_HECRAS_PERIM_CHAMFER_DEG set the CLI named the
    hecras_perim defaults and told the engineer to turn on a chamfer that would leave the
    corner exactly where it is."""
    _need()

    r = _corner_ring(35.0)
    area = {"perimeter": r, "points": _grid(), "cell": 100.0}

    def remedy(environ):
        keep = {k: os.environ.get(k) for k in environ}
        os.environ.update(environ)
        try:
            g, _ = bm.check_area(area)
        finally:
            for k, v in keep.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        w = [x for x in g["warn"] if "face errors detected on the perimeter" in x]
        assert len(w) == 1, (environ, g["warn"])
        return w[0]

    # the default environment keeps 3.182.0's wording
    assert "perim_chamfer on" in remedy({}), remedy({})

    # a threshold below the corner: the CLI must not promise the chamfer will blunt it
    low = remedy({"NDBREACH_HECRAS_PERIM_CHAMFER": "on",
                  "NDBREACH_HECRAS_PERIM_CHAMFER_DEG": "25"})
    assert "set to blunt corners under 25 deg" in low, low
    assert "perim_chamfer on" not in low, low

    # and a set-back of 0, which blunts nothing whatever the threshold says
    none_ft = remedy({"NDBREACH_HECRAS_PERIM_CHAMFER_FT": "0"})
    assert "set to move nothing (perim_chamfer_ft 0)" in none_ft, none_ft


@test
def test_sharp_corners_keeps_short_closing_edge_for_gate_alignment():
    # gate() classifies corner k with interior_angles[k] indexed off sharp_corners' k, so the two
    # must strip the closing repeat identically. Both use exact np.array_equal (3.184.0): an OPEN
    # ring whose ends are one short edge apart at UTM-northing scale (np.allclose would merge them)
    # keeps every vertex, so sharp_corners' index still addresses interior_angles' array 1:1.
    from nd_breach_runner.core import hecras_perim as hp
    r = np.array([[5200000.0, 300000.0], [5200000.0, 300600.0], [5200600.0, 300600.0],
                  [5200600.0, 300000.0], [5200030.0, 300000.0]])
    assert np.allclose(r[0], r[-1]) and not np.array_equal(r[0], r[-1]), "sanity for the regression"
    inner = hp.interior_angles(r)
    assert len(inner) == len(r), "interior_angles dropped a real vertex"
    sc = bm.sharp_corners(r, 200.0)          # 200 deg -> every vertex (edge angle < 180) qualifies
    assert len(sc) == len(r), (len(sc), len(r))
    for k, x, y, _ in sc:                    # each k addresses the same vertex in r and in inner
        assert (x, y) == (float(r[k][0]), float(r[k][1])), (k, x, y)
        assert k < len(inner)
