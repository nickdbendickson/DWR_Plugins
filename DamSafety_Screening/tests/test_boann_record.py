"""Step 7 records what made a flood, and says so when it reuses one from another engine, Boann version or device.

  1. core/runner's take_boann_devices: the device of the engine's own run line, the last one when the GPU gave
     up and the CPU ran, per thread (a batch runs its dams in threads); Boann's stats when run_gpu returns them.
  2. cached_flood_note, cached_floods_warning, with_earlier_row and the engine previous_sim_rows trusts.
  3. Tool 7 end to end through the QGIS mock, Boann on its CPU build (skipped when it cannot run here): the
     fields, sim_notes, <dam>_<scen>_sim.json and the run manifest's facts; a cached dam shows its stored engine;
     one warning; nothing is run again by itself; deleting the depth raster runs that dam again.

    python3 DamSafety_Screening/tests/test_boann_record.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import numpy as np  # noqa: E402
import _gpkg  # noqa: E402
from qgis.core import (QgsGeometry, QgsPointXY, QgsProcessingContext, QgsProcessingFeedback,  # noqa: E402
                       make_layer)
from osgeo import gdal  # noqa: E402
from nd_dam_screening.algorithms import run_breach_sim as rbs  # noqa: E402
from nd_dam_screening.core import runner as rn, manifest as mn, metalflood as mf  # noqa: E402

ARC = "Intel(R) Arc(TM) 140T GPU (16GB) (OpenCL, Intel(R) OpenCL Graphics, 128 compute units, 17.9 GB)"
CPU = "CPU (16 cores, float64 C++ build of the ACC kernels)"
CPU32 = "CPU (one core, C++ build of the Metal kernels)"
RUN_LINE = "Boann ACC (local inertial) 14.7.0 on {}: 60 x 40 cells of 20 m, sim 3600 s, cfl 0.7, theta 0.8, 2-D friction"

base = tempfile.mkdtemp(prefix="boannrec_")
old_word = os.environ.pop("DAMSAFETY_MF_BACKEND", None)
old_prec = os.environ.pop("DAMSAFETY_MF_PRECISION", None)
real_run_par = mf.run_par
try:
    # ---------------------------------------------------------------- 1. the device of a run, per thread
    assert rn.run_gpu.__wrapped__.__module__ == rn.__name__          # the vendored one, wrapped once
    assert not hasattr(rn.run_gpu.__wrapped__, "__wrapped__")

    def folder(name):
        d = os.path.join(base, name)
        os.makedirs(d, exist_ok=True)
        return d

    def fake(lines):
        def run_par(par, cancel=None, log=None, backend="auto"):
            for ln in lines(par) if callable(lines) else lines:
                log(ln)
        return run_par

    mf.run_par = fake(["OpenCL GPU: Intel(R) Arc(TM) 140T GPU", RUN_LINE.format(ARC),
                       "Intel Arc not used (out of memory); the CPU build runs instead.", RUN_LINE.format(CPU),
                       "finished: 10 steps in 1.0 s; volume error 0 m3 (clamped 0 m3)"])
    rn.take_boann_devices()
    rn.run_gpu("run.par", folder("a"), 60)
    rn.run_gpu("run.par", folder("a"), 60)
    assert rn.take_boann_devices() == [CPU] and rn.take_boann_devices() == []
    mf.run_par = fake(["no run line"])
    rn.run_gpu("run.par", folder("b"), 60)
    assert rn.take_boann_devices() == []                              # not recorded, not guessed

    def broken(*a, **k):
        raise mf.EngineError("no")
    mf.run_par = broken
    try:
        rn.run_gpu("run.par", folder("c"), 60)
        raise AssertionError("no error")
    except RuntimeError as e:
        assert "Boann: no" in str(e)
    assert rn.take_boann_devices() == []

    # many dams at once, in step: every run has ended before any thread asks, and each gets its own run's device
    N = 8
    mf.run_par = fake(lambda par: [RUN_LINE.format("GPU of " + os.path.basename(os.path.dirname(par)))])
    got, step = {}, threading.Barrier(N)

    def dam(rec):
        rn.take_boann_devices()
        rn.run_gpu("run.par", folder(rec["dam_id"]), 60)
        step.wait(timeout=60)
        got[rec["dam_id"]] = rn.take_boann_devices()
        return {"dam_id": rec["dam_id"], "status": "ok", "notes": []}

    res = rn.run_batch([{"dam_id": "t%d" % i} for i in range(N)], dam, workers=N)
    assert all(r["status"] == "ok" for r in res), res
    assert got == {"t%d" % i: ["GPU of t%d" % i] for i in range(N)}, got
    # the day run_gpu returns Boann's stats, they are used and passed on
    inner = rn.run_gpu.__globals__["_run_gpu"]
    rn.run_gpu.__globals__["_run_gpu"] = lambda par, cwd, *a, **k: {"device": ARC}
    try:
        assert rn.run_gpu("run.par", folder("d"), 60) == {"device": ARC} and rn.take_boann_devices() == [ARC]
    finally:
        rn.run_gpu.__globals__["_run_gpu"] = inner
    mf.run_par = real_run_par

    # ---------------------------------------------------------------- 2. what a cached dam's note says
    assert [rbs.device_kind(d) for d in (ARC, CPU, CPU32, "Apple M2 Pro")] == [
        "OpenCL GPU", "CPU", "CPU (float32)", "Apple GPU"]
    for word, text, want in ((None, "Apple GPU (Apple M2 Pro)", "Apple GPU"),
                             (None, "Intel(R) Arc(TM) 140T GPU through OpenCL (acc, ...)", "OpenCL GPU"),
                             (None, "CPU build of the GPU kernels, compiled here (no Metal GPU: x)", "CPU"),
                             ("cpu", "Apple GPU (Apple M2 Pro)", "CPU"), ("cpu32", "x", "CPU (float32)")):
        os.environ.pop("DAMSAFETY_MF_BACKEND", None)
        if word:
            os.environ["DAMSAFETY_MF_BACKEND"] = word
        assert rbs.present_device_kind(text) == want, (word, text)
    os.environ.pop("DAMSAFETY_MF_BACKEND", None)

    # Boann 16.1.0: the precision asked for is part of what a run now would use
    arc_txt, mac_txt = "Intel(R) Arc(TM) 140T GPU through OpenCL (acc, ...)", "Apple GPU (Apple M2 Pro)"
    assert rbs.device_kind(ARC.replace(" GB)", " GB), double precision")) == "OpenCL GPU (float64)"
    for word, prec, text, want in ((None, "double", arc_txt, "OpenCL GPU (float64)"),
                                   (None, "single", arc_txt, "OpenCL GPU"),
                                   (None, "double", mac_txt, "CPU"), (None, "single", mac_txt, "Apple GPU"),
                                   ("cpu", "single", arc_txt, "CPU (float32)"), ("cpu", "double", arc_txt, "CPU"),
                                   (None, "single", "CPU build", "CPU (float32)")):
        os.environ.pop("DAMSAFETY_MF_BACKEND", None)
        if word:
            os.environ["DAMSAFETY_MF_BACKEND"] = word
        os.environ["DAMSAFETY_MF_PRECISION"] = prec
        assert rbs.present_device_kind(text) == want, (word, prec, text)
    for word, prec in (("cpu", "quad"), ("cpu32", "double")):
        os.environ["DAMSAFETY_MF_BACKEND"], os.environ["DAMSAFETY_MF_PRECISION"] = word, prec
        try:
            rbs.present_device_kind(arc_txt)
            raise AssertionError((word, prec))
        except ValueError as e:
            assert prec in str(e), e
    os.environ.pop("DAMSAFETY_MF_BACKEND", None)
    os.environ.pop("DAMSAFETY_MF_PRECISION", None)

    def note(engine="gpu", version="16.1.0", kind="OpenCL GPU", **made):
        n = rbs.cached_flood_note(made, engine, version, kind)
        assert "; " not in n and (not n or n.startswith(rbs.CACHED_NOTE)), n     # sim_notes is split on "; "
        return n

    same = dict(sim_engine="gpu", boann_version="16.1.0", boann_device=ARC)
    assert note(**same) == "" and note("builtin", None, None, sim_engine="builtin") == ""
    assert note(kind="CPU", **dict(same, boann_device=CPU.replace("16", "8"))) == ""     # another core count
    assert "engine not recorded" in note()
    assert "engine lisflood-acc, this run is set to gpu" in note(sim_engine="lisflood-acc")
    assert "Boann 14.15.1, this is Boann 16.1.0" in note(**dict(same, boann_version="14.15.1"))
    n = note(sim_engine="gpu")
    assert "Boann version not recorded" in n and "device not recorded" in n
    assert "a run now would use CPU" in note(kind="CPU", **same)
    assert "a run now would use" in note(**dict(same, boann_device=ARC + rbs.DEVICE_SEP + CPU))
    old = [rbs.maybe_old_acc(r) for r in (same, {}, {"sim_engine": "gpu"}, dict(same, boann_version="14.15.1"),
                                          {"sim_engine": "builtin"}, dict(same, boann_version="15.0.0"))]
    assert old == [False, True, True, True, False, False], old
    w = rbs.cached_floods_warning(["D%d" % i for i in range(20)], 3, "/out", "td")
    assert w.startswith("20 dam(s) kept") and "D11 ..." in w and "D12" not in w and "3 of them" in w
    assert "metres too high" in w and "<dam_id>_td_depth.tif in /out" in w and "Run again from this step" in w
    assert "metres too high" not in rbs.cached_floods_warning(["D1"], 0, "/out", "td")

    # water over 10 m deep: ACC's false front piles (any version), and the 10 m limit ACC had before 18.0.0
    d12, d9 = {"depth": np.array([[0.0, 12.0]])}, {"depth": np.array([[0.0, 9.0]])}
    n = rbs.deep_acc_note(dict(same, **d12))
    assert n.startswith(rbs.DEEP_NOTE) and n.startswith(rbs._TOOL_NOTES) and "FV1" in n and "; " not in n, n
    assert rbs.deep_acc_note(dict(same, **d9)) == rbs.deep_acc_note(dict(d12, sim_engine="builtin")) == ""
    lim = [rbs.maybe_limited_acc(dict(same, boann_version=v, **d)) for v, d in (
        ("17.1.4", d12), ("15.0.0", d12), ("18.0.0", d12), ("17.1.4", d9), ("14.15.1", d12), (None, d12))]
    assert lim == [True, True, False, False, False, False], lim           # the last two: maybe_old_acc's
    w = rbs.cached_floods_warning(["D1", "D2"], 0, "/out", "td", 2)
    assert "2 of them are from Boann ACC before 18.0.0" in w and "too shallow and late" in w, w
    assert "18.0.0" not in rbs.cached_floods_warning(["D1"], 1, "/out", "td")

    # the earlier layer: an 'ok' row names the engine that made its raster, a 'cached' row may not
    gp = os.path.join(base, "7_simulations.gpkg")
    cols = [(c, "TEXT") for c in ("dam_id", "scenario", "sim_status", "sim_engine", "depth_tif", "sim_notes")]
    tif = os.path.join(base, "7_simulations", "D1_td_depth.tif")
    data = [{"dam_id": "D1", "scenario": "td", "sim_status": "ok", "sim_engine": "lisflood-acc", "depth_tif": tif,
             "sim_notes": "kept; {} 16.1.0 (ACC) on {}; {} (engine not recorded)".format(
                 rbs.BOANN_NOTE, CPU, rbs.CACHED_NOTE)},
            {"dam_id": "D2", "scenario": "td", "sim_status": "cached", "sim_engine": "gpu", "depth_tif": tif}]
    _gpkg.write(gp, {"sims": ("Point", cols, [(("Point", (float(i), 0.0)), r) for i, r in enumerate(data)])})
    prev = rbs.previous_sim_rows(gp, "td")
    assert prev["D1"]["sim_engine"] == "lisflood-acc" and prev["D1"]["notes"] == ["kept"], prev
    assert "sim_engine" not in prev["D2"], prev
    row = prev["D1"]
    assert rbs.with_earlier_row({}, row, tif) == {"sim_engine": "lisflood-acc", "notes": ["kept"]}
    assert rbs.with_earlier_row({}, row, tif + "x") == {"notes": ["kept"]}                # another output folder
    assert rbs.with_earlier_row({"sim_s": 1.0}, row, tif) == {"sim_s": 1.0, "sim_engine": "lisflood-acc"}
    assert rbs.with_earlier_row(same, row, tif) == same and rbs.with_earlier_row({}, None, tif) == {}

    # ---------------------------------------------------------------- 3. tool 7
    ok, why = mf.available()
    if not ok:
        print("SKIP part 3 (Boann): " + why)
    else:
        os.environ["DAMSAFETY_MF_BACKEND"] = "cpu"
        cell, NY, NX, X0, YT = 20.0, 120, 60, 400000.0, 1800000.0
        yy, xx = np.mgrid[0:NY, 0:NX]
        Z = 300.0 - 0.003 * yy * cell + 0.0009 * np.abs((xx - NX / 2) * cell) ** 1.5
        demdir, sims = folder("dem"), os.path.join(base, "sims")
        csv = os.path.join(base, "h.csv")
        with open(csv, "w") as f:
            f.write("t_s,q_m3s\n0,0\n600,80\n1800,30\n3600,0\n")
        ids = ["DWR-1", "DWR-2", "DWR-3"]
        for d in ids:
            ds = gdal.GetDriverByName("GTiff").Create(os.path.join(demdir, "dam_{}.tif".format(d)), NX, NY, 1, 6)
            ds.SetGeoTransform((X0, cell, 0, YT, 0, -cell)); ds.GetRasterBand(1).WriteArray(Z); ds.FlushCache()
        here = QgsGeometry.fromPointXY(QgsPointXY(X0 + (NX / 2 + 0.5) * cell, YT - 60.5 * cell))
        ctx = QgsProcessingContext()
        dams = make_layer([("dam_id", "string"), ("td_csv", "string"), ("td_hb_m", "double"), ("td_bb_m", "double")],
                          [(here, dict(dam_id=d, td_csv=csv, td_hb_m=4.0, td_bb_m=20.0)) for d in ids], "point", "dams")
        bpts = make_layer([("dam_id", "string"), ("flow_az", "double")],
                          [(here, dict(dam_id=d, flow_az=180.0)) for d in ids], "point", "bpts")
        D, B = ctx.add(dams), ctx.add(bpts)

        def run(engine=4, workers=3):
            alg, fb = rbs.RunBreachSim(), QgsProcessingFeedback()
            r = alg.run_mock(dict(DAMS=D, BPTS=B, DEMDIR=demdir, TSRC=0, ENGINE=engine, CELL=20.0, SIMH=1.0, SIMMAX=1.0,
                                  CORR=False, WORKERS=workers, OUTDIR=sims), ctx, fb)
            src = ctx.layers[r["OUT"]]
            names = src.fields().names()
            return ({f["dam_id"]: {k: f[k] for k in names} for f in src.getFeatures()}, fb.warnings,
                    alg.manifest_extra)

        side = lambda d: os.path.join(sims, d + "_td_sim.json")

        def edit(d, **new):
            with open(side(d), encoding="utf-8") as f:
                meta = json.load(f)
            meta = {k: v for k, v in dict(meta, **new).items() if v is not None}
            with open(side(d), "w", encoding="utf-8") as f:
                json.dump(meta, f)

        t, warned, extra = run()
        for d in ids:
            assert t[d]["sim_status"] == "ok" and t[d]["sim_engine"] == "gpu", t[d]
            assert "{} {} (ACC) on CPU (".format(rbs.BOANN_NOTE, mf.BOANN_VERSION) in t[d]["sim_notes"], t[d]["sim_notes"]
            meta = rbs.read_sim_meta(side(d))
            assert meta["sim_engine"] == "gpu" and meta["boann_version"] == mf.BOANN_VERSION, meta
            assert rbs.device_kind(meta["boann_device"]) == "CPU", meta
            assert extra["floods"][d] == dict(sim_status="ok", sim_engine="gpu", boann_version=mf.BOANN_VERSION,
                                              boann_device=meta["boann_device"]), extra
        assert extra["boann_version"] == mf.BOANN_VERSION
        assert not any("stored flood" in m for m in warned), warned
        assert not hasattr(rbs, "boann_version") and "boann_version" not in t["DWR-1"]        # no new layer column

        # step 8's manifest for a dam says what made the rasters it classified
        mp = mn.dam_manifest(folder("Dams"), "DWR-1", {"depth": t["DWR-1"]["depth_tif"]}, {"hz_class": "Low"}, {})
        with open(mp, encoding="utf-8") as f:
            assert json.load(f)["extra"]["flood"] == mn.flood_record(t["DWR-1"]["depth_tif"]) == {
                k: v for k, v in extra["floods"]["DWR-1"].items() if k != "sim_status"}
        assert mn.flood_record(os.path.join(base, "none_depth.tif")) == mn.flood_record(None) == {}

        # the same engine, version and device again: cached, no warning
        t, warned, _ = run()
        assert {r["sim_status"] for r in t.values()} == {"cached"} and not any("stored flood" in m for m in warned)
        assert not any(rbs.CACHED_NOTE in r["sim_notes"] for r in t.values())

        # DWR-1 from an older Boann, DWR-2 with nothing recorded, DWR-3 as now: one warning, two dams, two notes
        edit("DWR-1", boann_version="14.15.1")
        edit("DWR-2", sim_engine=None, boann_version=None, boann_device=None)
        before = {d: os.stat(t[d]["depth_tif"]).st_mtime_ns for d in ids}
        for _ in range(2):                                                # a second re-run says the same, once
            t, warned, extra = run()
            assert {r["sim_status"] for r in t.values()} == {"cached"}
            warned = [m for m in warned if "stored flood" in m]
            assert len(warned) == 1 and warned[0].startswith("2 dam(s)") and "2 of them" in warned[0], warned
            assert "DWR-1" in warned[0] and "DWR-2" in warned[0] and "DWR-3" not in warned[0], warned
            assert t["DWR-1"]["sim_notes"].count("made with Boann 14.15.1") == 1, t["DWR-1"]["sim_notes"]
            assert "{} 14.15.1 (ACC)".format(rbs.BOANN_NOTE) in t["DWR-1"]["sim_notes"]
            assert "engine not recorded" in t["DWR-2"]["sim_notes"] and not t["DWR-2"]["sim_engine"], t["DWR-2"]
            assert rbs.CACHED_NOTE not in t["DWR-3"]["sim_notes"] and extra["floods"]["DWR-2"]["sim_engine"] is None
        assert before == {d: os.stat(t[d]["depth_tif"]).st_mtime_ns for d in ids}                 # nothing was run

        # DWR-3's stored flood made 12 m deep, by 17.1.4: its note and the warning say so, once, on each re-run
        assert not any(rbs.DEEP_NOTE in r["sim_notes"] for r in t.values()), t
        now = rbs.read_sim_meta(side("DWR-3"))["boann_version"]
        edit("DWR-3", boann_version="17.1.4")
        shallow, gt = rbs.cm.read_tif(t["DWR-3"]["depth_tif"])
        pile = shallow.copy(); pile[np.unravel_index(shallow.argmax(), shallow.shape)] = 12.0
        rbs.cm.write_tif(t["DWR-3"]["depth_tif"], pile, gt)
        for _ in range(2):
            t, warned, _x = run()
            assert t["DWR-3"]["sim_status"] == "cached" and t["DWR-3"]["sim_notes"].count(rbs.DEEP_NOTE) == 1, t["DWR-3"]
            assert sum("1 of them are from Boann ACC before 18.0.0" in m for m in warned) == 1, warned
        edit("DWR-3", boann_version=now)
        rbs.cm.write_tif(t["DWR-3"]["depth_tif"], shallow, gt)

        # the built-in engine chosen now: the stored engine is shown, not the present one
        t, warned, extra = run(engine=2)
        assert t["DWR-3"]["sim_engine"] == "gpu" and "this run is set to builtin" in t["DWR-3"]["sim_notes"], t["DWR-3"]
        assert extra["boann_version"] is None and extra["floods"]["DWR-3"]["boann_version"] == mf.BOANN_VERSION
        assert len([m for m in warned if m.startswith("3 dam(s)")]) == 1, warned

        # what the warning tells the user to do runs those dams, and only those, again
        for d in ("DWR-1", "DWR-2"):
            os.remove(t[d]["depth_tif"])
        t, warned, _ = run(workers=1)
        assert [t[d]["sim_status"] for d in ids] == ["ok", "ok", "cached"], t
        assert not any("stored flood" in m for m in warned), warned
        assert rbs.read_sim_meta(side("DWR-1"))["boann_version"] == mf.BOANN_VERSION
        print("tool 7: {} dams on {}".format(len(ids), rbs.read_sim_meta(side("DWR-1"))["boann_device"]))
    print("OK")
finally:
    mf.run_par = real_run_par
    os.environ.pop("DAMSAFETY_MF_BACKEND", None)
    if old_word is not None:
        os.environ["DAMSAFETY_MF_BACKEND"] = old_word
    if old_prec is not None:
        os.environ["DAMSAFETY_MF_PRECISION"] = old_prec
    shutil.rmtree(base, ignore_errors=True)
