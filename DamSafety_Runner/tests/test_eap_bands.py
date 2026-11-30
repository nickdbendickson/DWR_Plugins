"""3.110.0: EAP uncertainty bands from a probabilistic study (core/eap_bands.py) and the
probabilistic statistics behind them. Fast tests: numpy only (no model run). The model test runs
a small probabilistic study with the built-in engine and the FV1 check on Boann's CPU build."""
import csv
import json
import os
import shutil
import tempfile
import warnings

import numpy as np

from nd_breach_runner.tests.registry import test, model_test


def _em():
    from nd_breach_runner.core import eap_bands as em
    return em


def _pm():
    from nd_breach_runner.core import probabilistic as pm
    return pm


def _stack(n=20, shape=(6, 7), seed=4):
    rng = np.random.default_rng(seed)
    d = rng.gamma(2.0, 0.6, (n,) + shape).astype(np.float32)
    d[rng.random(d.shape) < 0.3] = np.nan
    v = np.where(np.isfinite(d), rng.random(d.shape) * 3, np.nan).astype(np.float32)
    a = np.where(np.isfinite(d) & (d >= 0.3048), rng.random(d.shape) * 5, np.nan).astype(
        np.float32)
    return d, v, a


@test
def eap_band_statistics_match_numpy_and_keep_the_old_keys():
    pm = _pm()
    d, v, a = _stack()
    n = d.shape[0]
    assert "velocity_q" not in pm.block_stats(d, v, a, [0.3048])     # only when asked
    assert "arrival_q" not in pm.blockwise_stats(list(d), list(v), list(a), d.shape[1:],
                                                 [0.3048])
    r = pm.block_stats(d, v, a, [0.3048], band_q=True)
    k = np.isfinite(a).sum(axis=0)
    gate = k >= 0.1 * n
    for q in (10.0, 50.0, 90.0):
        assert np.allclose(r["velocity_q"][q], np.percentile(np.nan_to_num(v), q, axis=0),
                           rtol=1e-5, atol=1e-6), q
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            ref = np.where(gate, np.nanpercentile(a, q, axis=0), np.nan)
        assert np.allclose(r["arrival_q"][q], ref, rtol=1e-5, atol=1e-6, equal_nan=True), q
    # the old products are the same arrays
    assert r["velocity"] is r["velocity_q"][90.0]
    assert r["arrival"] is r["arrival_q"][10.0]
    # early <= median <= late wherever all three exist
    ok = np.isfinite(r["arrival_q"][10.0])
    assert np.all(r["arrival_q"][10.0][ok] <= r["arrival_q"][50.0][ok] + 1e-6)
    assert np.all(r["arrival_q"][50.0][ok] <= r["arrival_q"][90.0][ok] + 1e-6)
    # blockwise == one block
    b = pm.blockwise_stats(list(d), list(v), list(a), d.shape[1:], [0.3048], block_rows=2,
                           band_q=True)
    # the main products are shared with the bands, not copied (memory on a large domain)
    assert b["velocity_q"][90.0] is b["velocity"] and b["arrival_q"][10.0] is b["arrival"]
    for q in (10.0, 50.0, 90.0):
        assert np.allclose(b["velocity_q"][q], r["velocity_q"][q], equal_nan=True)
        assert np.allclose(b["arrival_q"][q], r["arrival_q"][q], equal_nan=True)


@test
def eap_arrival_basis_names_the_schemes_that_confirm_arrivals():
    em = _em()
    from nd_breach_runner.core import lisflood as lf

    class S:
        lisflood_solver = lf.SOLVER_ACC
        lisflood_sgc = False
        cell_size_m = 2.0
        user_subgrid_r = None

    def basis(exe, solver=lf.SOLVER_ACC):
        s = S()
        s.lisflood_exe, s.lisflood_solver = exe, solver
        return em.arrival_basis(s)
    assert basis(lf.GPU_FV_EXE)["confirmed"] and basis(lf.GPU_FV_EXE)["scheme"] == "Boann FV1"
    assert basis(lf.GPU_DG2_EXE)["confirmed"] and basis(lf.GPU_FV2_EXE)["confirmed"]
    for exe in (lf.GPU_EXE, lf.GPU_SUBLI_EXE, lf.GPU_SGC_EXE, lf.GPU_SUBFV_EXE, lf.BUILTIN_EXE,
                "/opt/lisflood"):
        b = basis(exe)
        assert not b["confirmed"] and "FV1" in b["note"], (exe, b)
    # sub-grid FV is shock-capturing, on coarse cells: not called ACC-family
    assert "coarse" in basis(lf.GPU_SUBFV_EXE)["note"]
    assert "ACC-family" not in basis(lf.GPU_SUBFV_EXE)["note"]
    assert basis("/opt/lisflood", lf.SOLVER_FV2)["confirmed"]
    assert basis("/opt/lisflood", lf.SOLVER_MWDG2)["confirmed"]
    # the FV1 check's cell: the coarse model cell for the sub-grid engines
    s = S()
    s.lisflood_exe = lf.GPU_SUBLI_EXE
    assert em.fv1_cell_m(s) == 8.0 and em.fv1_cell_m(s, 4.0) == 4.0
    s.user_subgrid_r = 2
    assert em.fv1_cell_m(s) == 4.0
    s.lisflood_exe = lf.GPU_EXE
    assert em.fv1_cell_m(s) == 2.0
    st = em.fv1_settings(s, 4.0)
    assert st.lisflood_exe == lf.GPU_FV_EXE and st.cell_size_m == 4.0
    assert em.arrival_basis(st)["confirmed"]


@test
def eap_fv1_comparison_and_nearest_resampling():
    em = _em()
    from nd_breach_runner.core.grid import Grid
    p50 = np.full((10, 10), 2.0)
    ext = np.ones((10, 10), bool)
    c = em.compare_fv1(p50, ext, p50 + 0.1)
    assert c["confirmed"] and c["within_share"] == 1.0 and c["median_fv1_minus_p50_hr"] > 0
    c = em.compare_fv1(p50, ext, p50 + 1.5)           # ACC 1.5 h early everywhere
    assert not c["confirmed"] and abs(c["median_fv1_minus_p50_hr"] - 1.5) < 1e-9
    assert "LATE" not in em.fv1_text(c) and "early" in em.fv1_text(c)
    c = em.compare_fv1(p50, ext, p50 - 1.5)
    assert not c["confirmed"] and "LATE" in em.fv1_text(c)
    # P50 cells the FV1 run never reaches count against it (a slower or cut-off FV1 flood
    # must not confirm the study): FV1 reaches 3 of 10 rows, all on time -> 30 %, not confirmed
    part = np.where(np.arange(10)[:, None] < 3, p50, np.nan)
    c = em.compare_fv1(p50, ext, part)
    assert not c["confirmed"] and c["within_share"] == 0.3 and c["p50_only_cells"] == 70
    assert c["fv1_reach_share"] == 0.3 and "never reaches 70" in em.fv1_text(c)
    nine = np.where(np.arange(10)[:, None] < 9, p50, np.nan)
    assert em.compare_fv1(p50, ext, nine)["confirmed"]          # 90 % >= 80 %
    small = np.zeros((10, 10), bool)
    small[0, :5] = True
    assert em.compare_fv1(p50, small, p50) is None
    # tolerance grows with the time: 15 % of 10 h = 1.5 h
    assert em.compare_fv1(p50 * 5, ext, p50 * 5 + 1.4)["confirmed"]
    # nearest resampling of a 2x coarser grid onto the fine one
    coarse = Grid(np.arange(4.0).reshape(2, 2), 0.0, 40.0, 20.0)
    fine = Grid(np.zeros((4, 5)), 0.0, 40.0, 10.0)
    r = em.resample_nearest(coarse, coarse.data, fine)
    assert r.shape == (4, 5)
    assert r[0, 0] == 0 and r[0, 1] == 0 and r[0, 2] == 1 and r[3, 3] == 3
    assert np.isnan(r[0, 4])                           # outside the coarse grid


class _Out:
    def __init__(self, folder):
        self.folder = folder
        self.rasters = {}
        self.completed = 20
        self.seed = 1


def _settings(rec=None, exe=None):
    from nd_breach_runner.core import workflow, lisflood as lf
    st = workflow.RunSettings(cell_size_m=10.0, lisflood_exe=exe or lf.GPU_EXE)
    st.receptors = rec
    st.arrival_contours_hr = (1.0, 2.0)
    return st


def _dam():
    from nd_breach_runner.core import breach as br
    return br.DamData(dam_id="T1", dam_height_ft=25.0, storage_top_acft=500.0,
                      top_of_dam_ft=1850.0, surface_area_top_ac=60.0)


@test
def eap_bands_write_three_bands_with_class_receptors_and_fv1_verdict():
    em, pm = _em(), _pm()
    from nd_breach_runner.core.grid import Grid
    from nd_breach_runner.core import impacts
    from nd_breach_runner.tests.synthetic import npy_writer
    # a valley: depth falls off across the rows and grows with the run index
    n, ny, nx = 20, 12, 30
    base = np.clip(2.0 - np.abs(np.arange(ny) - 6)[:, None] * 0.35, 0, None) * \
        np.ones((1, nx))
    d = np.stack([base * (0.5 + i / n) for i in range(n)]).astype(np.float32)
    d[d < 0.01] = np.nan
    v = np.where(np.isfinite(d), 1.5, np.nan).astype(np.float32)
    a = np.where(np.isfinite(d) & (d >= 0.3048),
                 (np.arange(nx)[None, None, :] * 0.1) * (1.5 - np.arange(n)[:, None, None] / n),
                 np.nan).astype(np.float32)
    stats = pm.blockwise_stats(list(d), list(v), list(a), (ny, nx), [0.3048], band_q=True)
    grid = Grid(np.zeros((ny, nx)), 0.0, 120.0, 10.0)
    rec = impacts.Receptors()
    rec.add_points([[55.0, 55.0], [155.0, 55.0], [255.0, 5.0]], ids=["a", "b", "c"])
    tmp = tempfile.mkdtemp()
    try:
        calls = []

        def classify(folder):
            calls.append(os.path.basename(folder))
            dep = np.load(os.path.join(folder, "Depth (Max).npy"))
            return "High" if np.nanmax(dep) > 4.0 else "Significant"

        out = _Out(tmp)
        rows = em.write_bands(out, _settings(rec), _dam(), grid, npy_writer, stats, classify,
                              {"arrival": stats["arrival_q"][50.0] + 2.0, "cell_m": 10.0})
        assert [r["band"] for r in rows] == ["P10", "P50", "P90"] and calls == [
            "P10", "P50", "P90"]
        ext = [r["extent_ac"] for r in rows]
        assert ext[0] <= ext[1] <= ext[2] and ext[2] > 0, ext
        assert rows[0]["max_depth_ft"] < rows[2]["max_depth_ft"]
        assert rows[2]["hazard_class"] == "High" and rows[0]["hazard_class"] == "Significant"
        # P90 pairs the deepest water with the earliest arrival
        for k in ("depth", "arrival"):
            arr = {b: np.load(os.path.join(tmp, em.FOLDER, b, workflow_name(k)))
                   for b in ("P10", "P50", "P90")}
            if k == "depth":
                assert np.nansum(arr["P90"]) > np.nansum(arr["P10"])
            else:
                both = np.isfinite(arr["P90"]) & np.isfinite(arr["P10"])
                assert both.any() and np.all(arr["P90"][both] <= arr["P10"][both] + 1e-6)
        assert rows[2]["structures_flooded"] >= rows[0]["structures_flooded"]
        assert rows[2]["first_structure_arrival_hr"] != ""
        # FV1 2 h later than the P50 band everywhere -> not confirmed, the study is early
        assert all(r["arrival_fv1_confirmed"] == "no (FV1 check differs)" for r in rows)
        assert out.eap_fv1["median_fv1_minus_p50_hr"] > 1.9
        assert os.path.exists(os.path.join(tmp, em.FOLDER, em.FV1_DIFF_NAME))
        # files: csv, band.json, polygons
        got = list(csv.DictReader(open(out.eap_bands_csv)))
        assert [g["band"] for g in got] == ["P10", "P50", "P90"]
        meta = json.load(open(os.path.join(tmp, em.FOLDER, "P90", em.BAND_JSON)))
        assert meta["depth_percentile"] == 90.0 and meta["arrival_percentile"] == 10.0
        assert meta["arrival_basis"]["confirmed"] is False
        ext_gj = json.load(open(out.eap_vectors["extents"]))
        assert [f["properties"]["band"] for f in ext_gj["features"]] == ["P10", "P50", "P90"]
        assert "arrival_zones" in out.eap_vectors
        md = "\n".join(em.report_md(out, _settings(rec)))
        assert "EAP uncertainty bands" in md and "CHANGES THE HAZARD CLASS" in md
        assert "EARLIER than FV1" in md
        # the same FV1 arrival as P50 -> confirmed
        out2 = _Out(tempfile.mkdtemp(dir=tmp))
        rows2 = em.write_bands(out2, _settings(rec), _dam(), grid, npy_writer, stats, None,
                               {"arrival": stats["arrival_q"][50.0], "cell_m": 10.0})
        assert all(r["arrival_fv1_confirmed"] == "yes (FV1 check)" for r in rows2)
        assert rows2[0]["hazard_class"].startswith("not classified")
        # an FV1 study needs no check; an ACC study without one says so
        from nd_breach_runner.core import lisflood as lf
        out3 = _Out(tempfile.mkdtemp(dir=tmp))
        rows3 = em.write_bands(out3, _settings(rec, lf.GPU_FV_EXE), _dam(), grid, npy_writer,
                               stats)
        assert rows3[0]["arrival_fv1_confirmed"] == "yes (study engine)"
        out4 = _Out(tempfile.mkdtemp(dir=tmp))
        rows4 = em.write_bands(out4, _settings(rec), _dam(), grid, npy_writer, stats)
        assert rows4[0]["arrival_fv1_confirmed"] == "no (ACC-family, not checked)"
        assert "NOT FV1-confirmed" in "\n".join(em.report_md(out4, _settings(rec)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@test
def eap_bands_leave_out_velocity_when_no_run_wrote_one_and_clear_stale_outputs():
    em, pm = _em(), _pm()
    from nd_breach_runner.core.grid import Grid
    from nd_breach_runner.tests.synthetic import npy_writer
    n, ny, nx = 6, 8, 20
    d = np.full((n, ny, nx), 1.0, np.float32)
    v = np.full((n, ny, nx), np.nan, np.float32)            # a build with no .maxVc
    a = np.tile(np.arange(nx, dtype=np.float32) * 0.1, (n, ny, 1))
    stats = pm.blockwise_stats(list(d), list(v), list(a), (ny, nx), [0.3048], band_q=True)
    grid = Grid(np.zeros((ny, nx)), 0.0, 80.0, 10.0)
    tmp = tempfile.mkdtemp()
    try:
        seen = []

        def classify(folder):
            seen.append(sorted(os.listdir(folder)))
            return "Low"
        out = _Out(tmp)
        em.write_bands(out, _settings(), _dam(), grid, npy_writer, stats, classify,
                       no_velocity=True)
        for b in ("P10", "P50", "P90"):
            names = os.listdir(os.path.join(tmp, em.FOLDER, b))
            assert not any(x.startswith("Velocity") for x in names), names
            assert any(x.startswith("Depth") for x in names), names
        # with velocity, the raster is there
        out2 = _Out(tempfile.mkdtemp(dir=tmp))
        em.write_bands(out2, _settings(), _dam(), grid, npy_writer, stats)
        assert any(x.startswith("Velocity") for x in os.listdir(
            os.path.join(out2.folder, em.FOLDER, "P50")))
        # an FV1 run that reached too little to compare: the report says so, not "rerun"
        out3 = _Out(tempfile.mkdtemp(dir=tmp))
        few = np.full((ny, nx), np.nan, np.float32)
        few[0, :3] = 0.1
        em.write_bands(out3, _settings(), _dam(), grid, npy_writer, stats,
                       fv1={"arrival": few, "cell_m": 10.0})
        md = "\n".join(em.report_md(out3, _settings()))
        assert out3.eap_fv1_confirmed == "no (FV1 check: too few cells to compare)"
        assert "too few cells" in md and "Rerun with the FV1 check on" not in md
        # an FV1 run cut off by the clock is called out
        out4 = _Out(tempfile.mkdtemp(dir=tmp))
        em.write_bands(out4, _settings(), _dam(), grid, npy_writer, stats,
                       fv1={"arrival": stats["arrival_q"][50.0], "cell_m": 10.0,
                            "clock_too_short": True})
        assert "still spreading" in "\n".join(em.report_md(out4, _settings()))
        # clear_outputs removes the table, GeoPackage and band folders
        open(os.path.join(tmp, em.GPKG_NAME), "w").write("x")
        assert os.path.exists(os.path.join(tmp, em.CSV_NAME))
        em.clear_outputs(tmp)
        assert not os.path.exists(os.path.join(tmp, em.CSV_NAME))
        assert not os.path.exists(os.path.join(tmp, em.GPKG_NAME))
        assert not os.path.exists(os.path.join(tmp, em.FOLDER))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def workflow_name(kind):
    from nd_breach_runner.core import workflow
    return os.path.splitext(workflow.FINAL_NAMES[kind])[0] + ".npy"


@model_test
def eap_bands_from_a_builtin_study_with_the_fv1_check():
    """A 3-run study on the synthetic valley with the built-in engine (ACC family), then the
    FV1 check on Boann's CPU build: bands, verdict and resume of the check."""
    from nd_breach_runner.core import workflow, impacts, lisflood as lf
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    em, pm = _em(), _pm()
    d = tempfile.mkdtemp()
    rec = impacts.Receptors()
    rec.add_points([[800.0, 0.0], [1400.0, 0.0]], ids=["a", "b"])
    st = workflow.RunSettings(cell_size_m=40.0, initial_length_mi=1.0, half_width_mi=0.4,
                              max_iterations=1, lisflood_exe=lf.BUILTIN_EXE, threads=2,
                              sim_time_hr=1.5, receptors=rec, products=False)
    logs = []
    try:
        r = pm.run_probabilistic(_dam(), (0.0, 0.0), st, SyntheticTerrain(), npy_writer,
                                 os.path.join(d, "T1"), n=3, seed=7, log=logs.append,
                                 fv1_check=True)
        assert r.completed == 3, r.warnings
        assert [b["band"] for b in r.eap_bands] == ["P10", "P50", "P90"]
        assert r.eap_basis["confirmed"] is False
        assert r.eap_fv1 is not None and not r.eap_fv1_error, (r.eap_fv1_error, r.warnings)
        assert r.eap_fv1_confirmed in ("yes (FV1 check)", "no (FV1 check differs)")
        man = json.load(open(r.manifest))
        assert man["eap_bands"]["arrival_fv1_confirmed"] == r.eap_fv1_confirmed
        assert "EAP uncertainty bands" in open(r.report_md, encoding="utf-8").read()
        logs2 = []
        pm.run_probabilistic(_dam(), (0.0, 0.0), st, SyntheticTerrain(), npy_writer,
                             os.path.join(d, "T1"), n=3, seed=7, log=logs2.append,
                             fv1_check=True)
        assert any("reusing the finished FV1 run" in m for m in logs2), logs2
        r3 = pm.run_probabilistic(_dam(), (0.0, 0.0), st, SyntheticTerrain(), npy_writer,
                                  os.path.join(d, "T1"), n=3, seed=7, eap_bands=False)
        assert not os.path.exists(os.path.join(r3.folder, em.CSV_NAME))
        assert not os.path.exists(os.path.join(r3.folder, em.FOLDER))
        assert json.load(open(r3.manifest))["eap_bands"] is None
    finally:
        shutil.rmtree(d, ignore_errors=True)
