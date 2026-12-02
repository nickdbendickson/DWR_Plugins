"""3.123.0: run_manifest.json completed (PierreD, 2026-12-01). No model runs: LISFLOOD-FP and HEC-RAS
are stubbed, and nothing here starts a program.

* Every input .vrt records the files it lists (tiles, nested .vrt followed); verify_manifest
  catches a changed tile. A tile past the hash budget records size and date only.
* The software block names the Runner, Core, PROJ, the OS, the flood engine (name, path,
  version) and the git commit of a checkout.
* "effective" holds the settings that decided the flood (engine, cell, Manning n, the CFL used,
  pool, breach); "run" the start, end, wall time and status - also for a failed or cancelled run.
* The HEC-RAS 2D stage records itself and re-hashes the rasters it replaced.
* None of it can fail a run."""
import json
import os
import shutil
import tempfile
import time

from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_v320 import _dam, _settings, fake_models


def _tmp():
    return tempfile.mkdtemp(prefix="ndbr_v3118_")


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)
    return path


def _vrt(path, sources):
    body = "".join('<ComplexSource><SourceFilename relativeToVRT="{}">{}</SourceFilename>'
                   '</ComplexSource>'.format(1 if rel else 0, name) for name, rel in sources)
    return _write(path, '<VRTDataset rasterXSize="2" rasterYSize="2"><VRTRasterBand band="1">'
                        '{}</VRTRasterBand></VRTDataset>'.format(body))


@test
def test_v3118_vrt_tiles_are_listed_hashed_and_verified():
    from nd_breach_runner.core import provenance as pv
    d = _tmp()
    try:
        t1 = _write(os.path.join(d, "tiles", "a&b.tif"), b"tile-1" * 50)
        t2 = _write(os.path.join(d, "abs", "t2.tif"), b"tile-2" * 50)
        t3 = _write(os.path.join(d, "tiles", "t3.tif"), b"tile-3" * 50)
        inner = _vrt(os.path.join(d, "tiles", "inner.vrt"), [("t3.tif", True)])
        vrt = _vrt(os.path.join(d, "dem.vrt"),
                   [("tiles/a&amp;b.tif", True), (t2, False), ("tiles/inner.vrt", True),
                    ("tiles/a&amp;b.tif", True), ("/vsicurl/https://x/y.tif", False)])
        src = pv.vrt_sources(vrt)
        assert [os.path.normcase(p) for p in src[:4]] == [os.path.normcase(p) for p in
                                                          (t1, t2, inner, t3)], src
        assert src[4].startswith("/vsicurl/") and len(src) == 5          # no repeats
        rec = pv.input_record(vrt)
        assert rec["tile_count"] == 5 and rec["sha256"]
        assert rec["tiles"][0]["sha256"] == pv.file_digest(t1)["sha256"]
        assert rec["tiles"][4]["missing"]
        # a non-.vrt input has no tiles block
        assert "tiles" not in pv.input_record(t1)
        m = pv.build_manifest("t", {}, {}, None, None, None, {"DEM": vrt}, {})
        path = pv.write_manifest(os.path.join(d, pv.MANIFEST_NAME), m)
        r = pv.verify_manifest(path)
        assert r["ok"] and r["checked"] == 5, r                          # 4 tiles + the .vrt
        _write(t3, b"tile-3 edited" * 50)                                # a tile of the nested vrt
        r = pv.verify_manifest(path)
        assert not r["ok"] and any("tile of input 'DEM' changed" in p for p in r["problems"]), r
        os.remove(t2)
        assert any("tile of input 'DEM' is missing" in p
                   for p in pv.verify_manifest(path)["problems"])
    finally:
        shutil.rmtree(d, True)


@test
def test_v3118_tiles_past_the_budget_keep_size_and_date():
    from nd_breach_runner.core import provenance as pv
    d = _tmp()
    try:
        a = _write(os.path.join(d, "a.tif"), b"a" * 1000)
        b = _write(os.path.join(d, "b.tif"), b"b" * 1000)
        vrt = _vrt(os.path.join(d, "dem.vrt"), [("a.tif", True), ("b.tif", True)])
        rec = pv.input_record(vrt, budget=[1500])
        assert rec["tiles"][0].get("sha256") and "hash_skipped" not in rec["tiles"][0]
        t = rec["tiles"][1]
        assert t["hash_skipped"] and t["size"] == 1000 and t["mtime"] and "sha256" not in t
        m = pv.build_manifest("t", {}, {}, None, None, None, {}, {})
        m["inputs"] = {"DEM": rec}
        m["manifest_sha256"] = pv.digest_of(m)
        path = pv.write_manifest(os.path.join(d, pv.MANIFEST_NAME), m)
        assert pv.verify_manifest(path)["ok"]
        _write(b, b"b" * 1001)
        assert any("size or date" in p for p in pv.verify_manifest(path)["problems"])
        # files over FULL_HASH_LIMIT (2 GB) still record size and mtime beside the sampled hash
        big = pv.file_digest(a, full_limit=10)
        assert big["sampled"] and big["size"] == 1000 and big["mtime"]
    finally:
        shutil.rmtree(d, True)


@test
def test_v3118_software_block_names_versions_engine_and_commit():
    from nd_breach_runner.core import provenance as pv
    from nd_breach_runner.core import workflow as wf
    from nd_breach_runner.core import lisflood as lf
    v = pv.software_versions()
    assert v["runner"] == wf.VERSION != "unknown"
    assert v.get("core"), v                         # DamSafety Core beside damsuite
    assert set(v["os"]) == {"system", "release", "version", "machine"}
    v = pv.software_versions(lf.GPU_EXE)
    assert v["engine"]["name"] == "Boann" and v["boann"]["version"]
    assert v["engine"]["version"].endswith(v["boann"].get("engine_version") or v["boann"]["version"])
    assert pv.software_versions(lf.BUILTIN_EXE)["engine"]["version"] == "Runner " + wf.VERSION
    d = _tmp()
    try:
        # a checkout: loose ref, packed ref, detached HEAD and a worktree's .git file
        g = os.path.join(d, "repo", ".git")
        _write(os.path.join(g, "HEAD"), "ref: refs/heads/main\n")
        _write(os.path.join(g, "refs", "heads", "main"), "a" * 40 + "\n")
        sub = os.path.join(d, "repo", "DamSafety_Runner", "core")
        os.makedirs(sub)
        assert pv.git_info(sub) == {"commit": "a" * 40, "branch": "main"}
        os.remove(os.path.join(g, "refs", "heads", "main"))
        _write(os.path.join(g, "packed-refs"), "# pack-refs\n{} refs/heads/main\n".format("b" * 40))
        assert pv.git_info(sub)["commit"] == "b" * 40
        _write(os.path.join(g, "HEAD"), "c" * 40 + "\n")
        assert pv.git_info(sub) == {"commit": "c" * 40, "branch": None}
        wt = os.path.join(d, "wt")
        _write(os.path.join(wt, ".git"), "gitdir: ../repo/.git\n")
        assert pv.git_info(wt)["commit"] == "c" * 40
        assert pv.git_info(os.path.join(d, "nowhere")) is None or True   # never raises
    finally:
        shutil.rmtree(d, True)


@test
def test_v3118_exe_version_only_asks_lisflood_and_never_raises():
    from nd_breach_runner.core import provenance as pv
    d = _tmp()
    try:
        calls = []

        class P:
            stdout = b"LISFLOOD-FP version 8.2 (nd-breach patched)\n\nbuilt 2026\nmore\n"

        def runner(argv, **kw):
            calls.append((argv, kw.get("timeout")))
            return P()
        exe = _write(os.path.join(d, "lisflood"), b"#!stub")
        assert pv.exe_version(exe, runner=runner) == \
            "LISFLOOD-FP version 8.2 (nd-breach patched) | built 2026 | more"
        assert calls == [([exe, "-version"], pv.EXE_VERSION_TIMEOUT_S)]
        pv.exe_version(exe, runner=runner)                       # cached per file
        assert len(calls) == 1
        other = _write(os.path.join(d, "python3"), b"#!stub")
        assert pv.exe_version(other, runner=runner) is None and len(calls) == 1
        assert pv.exe_version(os.path.join(d, "lisflood_missing"), runner=runner) is None

        def boom(argv, **kw):
            raise OSError("not a program")
        exe2 = _write(os.path.join(d, "lisflood2"), b"#!stub")
        assert pv.exe_version(exe2, runner=boom) is None
    finally:
        shutil.rmtree(d, True)


@test
def test_v3118_failure_manifest_keeps_the_previous_and_verify_says_so():
    from nd_breach_runner.core import provenance as pv
    d = _tmp()
    try:
        path = os.path.join(d, pv.MANIFEST_NAME)
        pv.write_manifest(path, pv.build_manifest("old", {}, {}, None, None, None, {}, {}))
        t0 = time.time() - 12.0
        run = pv.run_block("2026-12-01T10:00:00", t0, pv.RUN_FAILED, error="ModelError: boom")
        assert run["wall_time_s"] >= 12.0 and run["finished"]
        assert pv.write_failure_manifest(path, "new", {"cell_size_m": 10}, {"dam_id": "X"},
                                         (1.0, 2.0), {}, "", "", run) == path
        assert json.load(open(os.path.join(d, pv.PREVIOUS_NAME)))["tool"] == "old"
        m = json.load(open(path))
        assert m["run"]["status"] == "failed" and m["outputs"] == {}
        assert m["manifest_version"] == pv.MANIFEST_VERSION == 2
        r = pv.verify_manifest(path)
        assert not r["ok"] and "did not finish (failed: ModelError: boom)" in r["problems"][0]
        assert pv.stamp_run(path, pv.run_block("x", time.time(), pv.RUN_OK))
        assert pv.verify_manifest(path)["ok"]
        # never raises on a bad path
        assert pv.stamp_run(os.path.join(d, "nope.json"), run) is False
        assert pv.update_manifest(os.path.join(d, "nope.json"), lambda m: None) is False
    finally:
        shutil.rmtree(d, True)


@test
def test_v3118_a_run_records_effective_settings_versions_and_how_it_ended():
    from nd_breach_runner.core import provenance as pv
    from nd_breach_runner.core import workflow as wf
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    d = _tmp()
    try:
        dem = _write(os.path.join(d, "dem.tif"), b"dem" * 100)
        tile = _write(os.path.join(d, "t", "tile.tif"), b"tile" * 100)
        vrt = _vrt(os.path.join(d, "mosaic.vrt"), [("t/tile.tif", True)])
        out = os.path.join(d, "T1")
        st = _settings(max_iterations=1, products=False, manning_n=0.045,
                       input_files={"DEM": dem, "Mosaic": vrt})
        with fake_models():
            res = wf.run_dam(_dam(), (0.0, 0.0), st, SyntheticTerrain(), npy_writer, out)
        m = json.load(open(res.manifest))
        assert m["manifest_version"] == 2
        assert m["run"]["status"] == "ok" and m["run"]["wall_time_s"] >= 0.0
        assert m["run"]["started"] and m["run"]["finished"] and m["run"]["error"] is None
        e = m["effective"]
        assert e["cell_size_m"] == 50.0 and e["manning_n"] == 0.045
        assert e["acc_cfl"] == 0.6 and e["acc_cfl_default"] is True     # LISFLOOD-FP ACC default
        assert e["engine"] == "LISFLOOD-FP" and e["passes"] == 1
        assert e["start_pool"]["rule"] == "top of dam" and e["breach"]["method"]
        assert m["software"]["runner"] == wf.VERSION and m["software"]["engine"]["path"]
        assert m["inputs"]["Mosaic"]["tiles"][0]["sha256"] == pv.file_digest(tile)["sha256"]
        assert pv.verify_manifest(res.manifest)["ok"]

        # a user CFL is recorded as given
        st = _settings(max_iterations=1, products=False, user_cfl=0.5)
        with fake_models():
            res = wf.run_dam(_dam(), (0.0, 0.0), st, SyntheticTerrain(), npy_writer,
                             os.path.join(d, "T2"))
        e = json.load(open(res.manifest))["effective"]
        assert e["acc_cfl"] == 0.5 and e["acc_cfl_default"] is False
    finally:
        shutil.rmtree(d, True)


@test
def test_v3118_a_failed_or_cancelled_run_still_writes_its_manifest():
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.core import provenance as pv
    from nd_breach_runner.core import workflow as wf
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    d = _tmp()
    try:
        out = os.path.join(d, "T1")
        with fake_models():
            ok = wf.run_dam(_dam(), (0.0, 0.0), _settings(max_iterations=1, products=False),
                            SyntheticTerrain(), npy_writer, out)
        mpath = ok.manifest
        for exc, status in ((lf.ModelError("engine blew up"), "failed"),
                            (lf.Cancelled("stopped"), "cancelled")):
            old_run = lf.run

            def bad_run(*a, **k):
                raise exc
            with fake_models():
                lf.run = bad_run
                try:
                    wf.run_dam(_dam(), (0.0, 0.0), _settings(max_iterations=1, products=False),
                               SyntheticTerrain(), npy_writer, out)
                    raise AssertionError("the run should have failed")
                except type(exc):
                    pass
                finally:
                    lf.run = old_run
            m = json.load(open(mpath))
            assert m["run"]["status"] == status, m["run"]
            assert str(exc) in m["run"]["error"]
            assert m["outputs"] == {} and m["effective"]["engine"] == "LISFLOOD-FP"
            assert os.path.isfile(os.path.join(os.path.dirname(mpath), pv.PREVIOUS_NAME))
        prev = json.load(open(os.path.join(os.path.dirname(mpath), pv.PREVIOUS_NAME)))
        assert prev["run"]["status"] == "failed"                 # the run before the cancel

        # a manifest that cannot be written never fails the run
        old = pv.build_manifest

        def broken(*a, **k):
            raise RuntimeError("disk full")
        pv.build_manifest = broken
        try:
            with fake_models():
                res = wf.run_dam(_dam(), (0.0, 0.0), _settings(max_iterations=1, products=False),
                                 SyntheticTerrain(), npy_writer, os.path.join(d, "T3"))
        finally:
            pv.build_manifest = old
        assert res.final and any("run manifest" in w for w in res.warnings)
    finally:
        shutil.rmtree(d, True)


@test
def test_v3118_hecras_stage_is_recorded_and_its_rasters_rehashed():
    from nd_breach_runner.core import provenance as pv
    from nd_breach_runner.core import workflow as wf
    d = _tmp()
    try:
        depth = _write(os.path.join(d, "Depth (Max).tif"), b"lisflood depth")
        mp = os.path.join(d, pv.MANIFEST_NAME)
        pv.write_manifest(mp, pv.build_manifest("t", {}, {}, None, None, None, {},
                                                {"depth": depth}))
        hdf = _write(os.path.join(d, "ras", "m.p01.hdf"), b"hdf")
        ras = _write(os.path.join(d, "ras", "Ras.exe"), b"MZ")

        class FakeEngine:
            class HecRasEngineError(Exception):
                pass

            @staticmethod
            def detect():
                return {"ras_exe": ras, "wine": "/usr/bin/wine"}

            @staticmethod
            def run_stage(folder, final, writer, st, log, **kw):
                _write(depth, b"hec-ras depth")             # same name, new content
                return {"final": {"depth": depth}, "hdf": hdf, "project": os.path.dirname(hdf),
                        "report": {}, "warnings": []}

        class Res:
            manifest = mp
            final = {"depth": depth}
            warnings = []
            summary = {}
        old = wf.adopt_final_engine
        wf.adopt_final_engine = lambda *a, **k: {"final_model": "HEC-RAS 2D"}
        try:
            wf.run_hecras_stage(d, Res(), None, None, (0.0, 0.0), None, engine=FakeEngine)
        finally:
            wf.adopt_final_engine = old
        m = json.load(open(mp))
        s = m["stages"]["hecras_2d"]
        assert s["status"] == "ok" and s["hdf"]["sha256"] and s["ras_exe"]["sha256"]
        assert m["outputs"]["depth"]["from"] == "HEC-RAS 2D stage"
        assert pv.verify_manifest(mp)["ok"]

        class Failing(FakeEngine):
            @staticmethod
            def run_stage(*a, **k):
                raise FakeEngine.HecRasEngineError("RasUnsteady exited 1")
        try:
            wf.run_hecras_stage(d, Res(), None, None, (0.0, 0.0), None, engine=Failing)
            raise AssertionError("the stage should have failed")
        except wf.HecRasStageError:
            pass
        s = json.load(open(mp))["stages"]["hecras_2d"]
        assert s["status"] == "failed" and "RasUnsteady exited 1" in s["error"]
    finally:
        shutil.rmtree(d, True)


@test
def test_v3118_hecras_package_names_the_run_manifest():
    from nd_breach_runner.core import hecras_package as hp
    from nd_breach_runner.core import provenance as pv
    d = _tmp()
    try:
        assert hp._run_manifest_sha(d) is None
        m = pv.build_manifest("t", {}, {}, None, None, None, {}, {})
        os.makedirs(os.path.join(d, "_breach_model"))
        pv.write_manifest(os.path.join(d, "_breach_model", pv.MANIFEST_NAME), m)
        assert hp._run_manifest_sha(d) == m["manifest_sha256"]
    finally:
        shutil.rmtree(d, True)
