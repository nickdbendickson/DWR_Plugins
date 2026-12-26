"""0.84.0: step 7 reuses a stored flood only when it was made from what the dam has now. It read back any raster it
found, so a corrected hydrograph, a moved breach point, new terrain or another grid kept the old flood, and step 8
classed that.

Tool 7 through the QGIS mock with a stand-in solver that counts its runs: what makes a dam run again, what does
not (a finished dam of an interrupted run, another engine, more workers), a flood with no record of its inputs
(made before 0.84.0, or stopped while it was written), the baseline, and a rerun that fails.

    python3 DamSafety_Screening/tests/test_stored_flood_inputs.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import numpy as np  # noqa: E402
from qgis.core import (QgsGeometry, QgsPointXY, QgsProcessingContext, QgsProcessingFeedback,  # noqa: E402
                       make_layer)
from osgeo import gdal  # noqa: E402
import _gpkg  # noqa: E402
from nd_dam_screening.algorithms import run_breach_sim as rbs  # noqa: E402
from nd_dam_screening.core import manifest as mf, workflow as wf  # noqa: E402

base = tempfile.mkdtemp(prefix="stored_")
demdir, sims = os.path.join(base, "dem"), os.path.join(base, "sims")
os.makedirs(demdir)
CELL, NY, NX, X0, YT = 20.0, 120, 60, 400000.0, 1800000.0
IDS = ["DWR-1", "DWR-2", "DWR-3"]
ran, fail = [], set()
real_simulate = rbs.rn.simulate


def simulate(case, load_dem, load_man, o, **kw):
    """The flood is as deep as the hydrograph's peak / 100, so a stored one can be told from a new one."""
    ran.append(case["dam_id"])
    if case["dam_id"] in fail:
        return {"dam_id": case["dam_id"], "status": "FAILED", "notes": ["no"]}
    a = np.zeros((10, 10))
    a[4:6, 2:8] = float(np.max(case["q"])) / 100.0
    r = {"dam_id": case["dam_id"], "status": "ok", "notes": [], "cascade": [], "gt": (X0, CELL, 0, YT, 0, -CELL),
         "depth": a, "vel": a * 0.5, "dv": a * a * 0.5, "arrive_h": np.where(a > 0, 1.0, -9999.0), "sim_s": 3600.0,
         "run_s": 1.0, "radius_m": 1500.0, "attempts": 1, "edge_flag": False, "cell_m": CELL}
    if o["baseline"]:
        r.update(base_run=True, baseline_cfs=float(o["baseline_cfs"]), base_depth=a * 0.1, base_vel=a * 0.1,
                 incr_depth=a * 0.9)
    return r


def clip(dam, slope=0.003):
    yy, xx = np.mgrid[0:NY, 0:NX]
    z = 300.0 - slope * yy * CELL + 0.0009 * np.abs((xx - NX / 2) * CELL) ** 1.5
    ds = gdal.GetDriverByName("GTiff").Create(os.path.join(demdir, "dam_{}.tif".format(dam)), NX, NY, 1, 6)
    ds.SetGeoTransform((X0, CELL, 0, YT, 0, -CELL))
    ds.GetRasterBand(1).WriteArray(z)
    ds.FlushCache()


def hydrograph(dam, peak):
    p = os.path.join(base, dam + ".csv")
    with open(p, "w") as fh:
        fh.write("t_s,q_m3s\n0,0\n600,{}\n1800,30\n3600,0\n".format(peak))
    return p


moved = {}                                           # dam -> metres its breach point is moved
HERE_XY = (X0 + (NX / 2 + 0.5) * CELL, YT - 60.5 * CELL)


def point(d=0.0):
    return QgsGeometry.fromPointXY(QgsPointXY(HERE_XY[0] + d, HERE_XY[1]))


def run(**params):
    """({dam: row}, warnings, [dams the solver ran])."""
    del ran[:]
    ctx, fb, alg = QgsProcessingContext(), QgsProcessingFeedback(), rbs.RunBreachSim()
    dams = make_layer([("dam_id", "string"), ("td_csv", "string"), ("td_hb_m", "double"), ("td_bb_m", "double")],
                      [(point(), dict(dam_id=d, td_csv=os.path.join(base, d + ".csv"), td_hb_m=4.0, td_bb_m=20.0))
                       for d in IDS], "point", "dams")
    bpts = make_layer([("dam_id", "string"), ("flow_az", "double")],
                      [(point(moved.get(d, 0.0)), dict(dam_id=d, flow_az=180.0)) for d in IDS], "point", "bpts")
    par = dict(DAMS=ctx.add(dams), BPTS=ctx.add(bpts), DEMDIR=demdir, TSRC=0, ENGINE=2, CELL=20.0, SIMH=1.0,
               SIMMAX=1.0, CORR=False, WORKERS=1, OUTDIR=sims)
    par.update({k: ctx.add(v) if hasattr(v, "getFeatures") else v for k, v in params.items()})
    r = alg.run_mock(par, ctx, fb)
    src = ctx.layers[r["OUT"]]
    names = src.fields().names()
    fb.all = fb.warnings + fb.log
    return {f["dam_id"]: {k: f[k] for k in names} for f in src.getFeatures()}, fb, sorted(ran)


def said(fb, *words):
    return [m for m in fb.all if all(w in m for w in words)]


try:
    rbs.rn.simulate = simulate
    for d in IDS:
        clip(d)
        hydrograph(d, 80)
    t, fb, did = run()
    assert did == IDS and {r["sim_status"] for r in t.values()} == {"ok"}

    # 1. the same again: nothing is run
    t, fb, did = run()
    assert did == [] and {r["sim_status"] for r in t.values()} == {"cached"} and not fb.warnings, (did, fb.warnings)

    # 2. a larger breach at one dam: that dam only
    hydrograph("DWR-1", 800)
    t, fb, did = run()
    assert did == ["DWR-1"], ("the flood of the old hydrograph was reused", did, t["DWR-1"]["max_depth_m"])
    assert t["DWR-1"]["sim_status"] == "ok" and t["DWR-1"]["max_depth_m"] == 8.0, t["DWR-1"]
    assert t["DWR-2"]["sim_status"] == "cached" and abs(t["DWR-2"]["max_depth_m"] - 0.8) < 1e-6
    assert said(fb, "DWR-1", "breach"), fb.log
    assert run()[2] == []

    # 3. a moved breach point, other terrain; the same terrain written again is the same
    moved["DWR-2"] = 60.0
    assert run()[2] == ["DWR-2"] and run()[2] == []
    clip("DWR-3", slope=0.004)
    t, fb, did = run()
    assert did == ["DWR-3"] and said(fb, "DWR-3", "terrain"), did
    clip("DWR-3", slope=0.004)
    os.utime(os.path.join(demdir, "dam_DWR-3.tif"), (1e9, 1e9))
    assert run()[2] == []

    # 4. what the whole run is set to: roughness, grid, time, stream cuts, buildings
    keep = {}
    for change in ({"NDEF": 0.07}, {"NMULT": 1.25}, {"CELL": 10.0}, {"SIMH": 2.0}, {"SIMMAX": 3.0}, {"CORR": True}):
        keep.update(change)
        assert run(**keep)[2] == IDS, change
    assert run(**keep)[2] == []
    streams = make_layer([("id", "int")], [(QgsGeometry.fromPolylineXY(
        [QgsPointXY(HERE_XY[0], HERE_XY[1] + 500), QgsPointXY(HERE_XY[0], HERE_XY[1] - 900)]), dict(id=1))], "line", "st")
    assert run(STREAMS=streams, **keep)[2] == IDS and run(STREAMS=streams, **keep)[2] == []
    assert run(**keep)[2] == IDS

    # 5. what does not change the flood asked for: how it is run. Another engine is still said, not run (0.80.0)
    for same in ({"WORKERS": 2}, {"TMO": 10.0}, {"BUILDING_N": 0.3}, {"SKIPTRI": False}):
        assert run(**dict(keep, **same))[2] == [], same
    t, fb, did = run(**dict(keep, ENGINE=3))
    assert did == [] and said(fb, "3 dam(s) kept their stored flood") and "builtin" in t["DWR-1"]["sim_engine"], did

    # 6. a flood with no record of its inputs (before 0.84.0): it cannot be shown to match, so it is run, and said
    def side(d):
        return os.path.join(sims, d + "_td_sim.json")

    with open(side("DWR-1"), encoding="utf-8") as fh:
        meta = json.load(fh)
    old = {k: v for k, v in meta.items() if k != "inputs"}
    with open(side("DWR-1"), "w", encoding="utf-8") as fh:
        json.dump(old, fh)
    os.remove(side("DWR-2"))                                          # or stopped before the record was written
    t, fb, did = run(**keep)
    assert did == ["DWR-1", "DWR-2"], did
    warned = [m for m in fb.warnings if "no record" in m]
    assert len(warned) == 1 and warned[0].startswith("2 dam(s)") and "DWR-1" in warned[0] and "0.84.0" in warned[0], fb.warnings
    t, fb, did = run(**keep)
    assert did == [] and not fb.warnings, (did, fb.warnings)

    # 7. the no-breach baseline: another flow is another run; without it the breach flood is still good
    assert run(BASELINE=True, BASELINE_CFS=100.0, **keep)[2] == IDS
    assert run(BASELINE=True, BASELINE_CFS=100.0, **keep)[2] == []
    assert run(BASELINE=True, BASELINE_CFS=200.0, **keep)[2] == IDS
    assert run(**keep)[2] == []
    hydrograph("DWR-1", 400)
    t, fb, did = run(**keep)
    assert did == ["DWR-1"] and t["DWR-1"]["base_run"] == "no"
    t, fb, did = run(**keep)                                          # the old breach's increment is not picked up
    assert did == [] and t["DWR-1"]["base_run"] == "no" and t["DWR-2"]["base_run"] == "yes", t["DWR-1"]["base_run"]

    # 8. a rerun that fails: failed, not the old flood, this time and the next
    hydrograph("DWR-1", 900)
    fail.add("DWR-1")
    for _ in range(2):
        t, fb, did = run(**keep)
        assert did == ["DWR-1"] and t["DWR-1"]["sim_status"] == "FAILED" and not t["DWR-1"]["depth_tif"], t["DWR-1"]
    fail.clear()
    t, fb, did = run(**keep)
    assert did == ["DWR-1"] and abs(t["DWR-1"]["max_depth_m"] - 9.0) < 1e-6

    # 9. the window: a layer of an earlier release with reused floods is out of date, one that ran every dam is not
    work = os.path.join(base, "work")
    os.makedirs(work)
    out = wf.path(work, "7", "OUT")

    def step7(status, release, inputs=None):
        for p in (out, mf.manifest_path_for(out)):
            if os.path.exists(p):
                os.remove(p)
        _gpkg.write(out, {"sims": ("POINT", [("dam_id", "TEXT"), ("sim_status", "TEXT")],
                                   [(("Point", (0, 0)), {"dam_id": "DWR-1", "sim_status": status})])})
        if release:
            with open(mf.manifest_path_for(out), "w", encoding="utf-8") as fh:
                json.dump({"tool": "Screening " + release, "inputs": []}, fh)
        d = wf.path(work, "7", "OUTDIR")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "DWR-1_td_sim.json"), "w", encoding="utf-8") as fh:
            json.dump({"inputs": inputs} if inputs else {}, fh)
        return next((r[2], r[3]) for r in wf.statuses(work, {}) if r[0] == "7")

    state, why = step7("cached", "0.83.0")
    assert state == "stale" and "0.84.0" in why and "1 dam(s)" in why, (state, why)
    assert step7("cached", None)[0] == "stale"
    for made in (("ok", "0.83.0"), ("cached", "0.84.0"), ("cached", None, {"terrain": "x"})):
        assert step7(*made)[0] == "done", (made, step7(*made))
    # one flood without a record is enough, wherever it is in the folder
    for other in ("AAA_td_sim.json", "ZZZ_td_sim.json"):
        step7("cached", None, {"terrain": "x"})
        p = os.path.join(wf.path(work, "7", "OUTDIR"), other)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("{}")
        assert next(r[2] for r in wf.statuses(work, {}) if r[0] == "7") == "stale", other
        os.remove(p)
    print("OK (a stored flood is reused only when its inputs are the same)")
finally:
    rbs.rn.simulate = real_simulate
    shutil.rmtree(base, ignore_errors=True)
