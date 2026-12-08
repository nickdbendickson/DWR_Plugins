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
