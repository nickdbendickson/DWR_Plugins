"""0.66.0 (installer test 2026-11-30): what a re-run of step 7 keeps, and what a stop does.

  1. A dam that comes back 'cached' keeps what its first run knew: write_sim_meta / read_sim_meta round trip
     (numpy values, the buildings dict, a cascade with no arrival time; the tool's own notes left out), and
     previous_sim_rows reads an earlier 7_simulations.gpkg (rasters made before 0.66.0).
  2. A Cancel while the terrain refill waits on 3DEP ends the dam as 'cancelled' with no depth (it used to be
     'ok' with the flood held up at the hole, then 'cached' for good); a refill that fails on its own still
     ends 'ok' with the hole note, as before.

    python3 DamSafety_Screening/tests/test_066_step7_rerun.py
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
import _gpkg  # noqa: E402

try:
    from nd_dam_screening.algorithms import run_breach_sim as rbs  # noqa: E402
except Exception as e:  # noqa: BLE001 - _common needs GDAL
    rbs = None
    print("SKIP part 1 (tool 7 needs GDAL here): {}".format(e))
from nd_dam_screening.core import runner as rn, terrain, gridutil as gu  # noqa: E402

base = tempfile.mkdtemp(prefix="s7rerun_")
try:
    # ---- 1. the carry
    if rbs is not None:
        side = rbs._sim_meta_path(base, "DWR-1", "td")
        assert side.endswith("DWR-1_td_sim.json")
        r = {"edge_flag": np.bool_(True), "sim_s": np.float64(64800.0), "run_s": 12.5, "radius_m": np.float32(6437.5),
             "attempts": np.int64(4), "dv_kind": "peak", "reservoir_in_grid": False,
             "buildings": {"mode": "none", "cells": 0, "note": ""}, "corridor_hw_m": None,
             "cascade": [{"dam_id": "DWR-2", "depth_over_crest_m": np.float64(0.59), "arrival_h": None,
                          "breached": True}],
             "notes": ["flood reaches the terrain edge at the maximum clip - result truncated",
                       "US rasters (ft, ft/s) in /x", "polygon write failed: no"]}
        rbs.write_sim_meta(side, r)
        meta = rbs.read_sim_meta(side)
        json.dumps(meta)                                                   # plain JSON types only
        assert meta["edge_flag"] is True and meta["attempts"] == 4 and abs(meta["radius_m"] - 6437.5) < 1e-6, meta
        assert meta["cascade"][0]["arrival_h"] is None and meta["cascade"][0]["breached"] is True
        assert meta["notes"] == ["flood reaches the terrain edge at the maximum clip - result truncated"], meta
        assert "corridor_hw_m" not in meta
        assert rbs.read_sim_meta(os.path.join(base, "none.json")) == {}
        with open(side, "w") as fh:
            fh.write("{not json")
        assert rbs.read_sim_meta(side) == {}

        gp = os.path.join(base, "7_simulations.gpkg")
        cols = [("dam_id", "TEXT"), ("scenario", "TEXT"), ("sim_status", "TEXT"), ("edge_flag", "TEXT"),
                ("sim_h", "REAL"), ("sim_run_s", "REAL"), ("radius_m", "REAL"), ("attempts", "INTEGER"),
                ("dv_kind", "TEXT"), ("res_in_grid", "TEXT"), ("buildings", "TEXT"), ("n_cascade", "INTEGER"),
                ("cascade", "TEXT"), ("sim_notes", "TEXT")]
        rows = [
            {"dam_id": "DWR-1", "scenario": "td", "sim_status": "ok", "edge_flag": "YES", "sim_h": 18.0,
             "sim_run_s": 12.5, "radius_m": 6437.5, "attempts": 4, "dv_kind": "peak", "res_in_grid": "no",
             "buildings": "none", "n_cascade": 1, "cascade": "DWR-2 overtopped 0.59 m at 1.22 h (breached)",
             "sim_notes": "flood reaches the terrain edge at the maximum clip - result truncated; US rasters (ft, ft/s) in /x"},
            {"dam_id": "DWR-2", "scenario": "td", "sim_status": "FAILED", "sim_notes": "3DEP request failed: x"},
            {"dam_id": "DWR-3", "scenario": "sd", "sim_status": "ok", "edge_flag": "no"},
        ]
        _gpkg.write(gp, {"sims": ("Point", cols, [(("Point", (float(i), 0.0)), r_) for i, r_ in enumerate(rows)])})
        for dest in (gp, gp + "|layername=sims"):
            prev = rbs.previous_sim_rows(dest, "td")
            assert set(prev) == {"DWR-1"}, prev                           # failed and other-scenario rows left out
            p1 = prev["DWR-1"]
            assert p1["edge_flag"] is True and p1["sim_s"] == 18.0 * 3600 and p1["radius_m"] == 6437.5, p1
            assert p1["cascade_text"].startswith("DWR-2 overtopped") and p1["n_cascade"] == 1, p1
            assert p1["notes"] == ["flood reaches the terrain edge at the maximum clip - result truncated"], p1
            assert p1["reservoir_in_grid"] is False and p1["buildings_text"] == "none"
        assert set(rbs.previous_sim_rows(gp, "sd")) == {"DWR-3"}
        assert "sim_engine" not in p1                                   # a layer without the engine: not recorded
        for dest in ("", None, "memory:", "TEMPORARY_OUTPUT", "ogr:dbname='x.gpkg' table=\"t\"",
                     os.path.join(base, "missing.gpkg")):
            assert rbs.previous_sim_rows(dest, "td") == {}, dest
        # a carried row kept as a sidecar keeps its cascade text and buildings text too
        rbs.write_sim_meta(side, p1)
        again = rbs.read_sim_meta(side)
        assert again["cascade_text"] == p1["cascade_text"] and again["n_cascade"] == 1 and again["buildings_text"] == "none"

    # ---- 2. a stop during the terrain refill
    try:
        import scipy.ndimage  # noqa: F401 - the refill test uses it
    except Exception as e:  # noqa: BLE001
        print("SKIP part 2 (scipy): {}".format(e))
    else:
        from nd_dam_screening.core import breach_hydro as bh
        cellb = 5.0
        NY, NX = 1600, 500
        X0, YTOP = 500000.0, 2000000.0
        yy, xx = np.mgrid[0:NY, 0:NX]
        xm = (xx - NX / 2) * cellb
        Z = 400.0 - 0.0025 * yy * cellb + 0.0006 * np.abs(xm) ** 1.55
        zc = Z[200, NX // 2] + 8.0
        Zd = Z.copy()
        Zd[198:203, :] = np.maximum(Zd[198:203, :], zc)
        pool1 = zc - 2.0
        Zd = np.where((yy < 198) & (Zd < pool1), pool1, Zd)
        Zd[330:360, :] = gu.NODATA                                         # a no-data band downstream

        def load_dem(center, half, cell):
            k = int(round(cell / cellb))
            c = int((center[0] - X0) / cellb); r_ = int((YTOP - center[1]) / cellb)
            h = int(half / cellb)
            r0, r1, c0, c1 = r_ - h, r_ + h, c - h, c + h
            out = np.full((r1 - r0, c1 - c0), gu.NODATA)
            rr0, rr1, cc0, cc1 = max(r0, 0), min(r1, NY), max(c0, 0), min(c1, NX)
            out[rr0 - r0:rr1 - r0, cc0 - c0:cc1 - c0] = Zd[rr0:rr1, cc0:cc1]
            ny, nx = out.shape[0] // k * k, out.shape[1] // k * k
            b = out[:ny, :nx].reshape(ny // k, k, nx // k, k)
            m = np.where((b <= gu.NODATA + 1).any(axis=(1, 3)), gu.NODATA, b.mean(axis=(1, 3)))
            return m, (X0 + c0 * cellb, cell, 0.0, YTOP - r0 * cellb, 0.0, -cell)

        def xy(r_, c):
            return X0 + (c + 0.5) * cellb, YTOP - (r_ + 0.5) * cellb

        res_cells = (yy < 198) & (Z < zc)
        elev = np.linspace(Z[200, NX // 2], zc, 25)
        vols = [float(((e - Z) * res_cells).clip(min=0).sum() * cellb * cellb) for e in elev]
        td = bh.analyze_dam(elev, vols, pool=pool1, crest=zc, base=float(Z[200, NX // 2]),
                            bed_elev=float(Z[200, NX // 2]))["td"]
        case = {"dam_id": "DWR-1", "breach_xy": xy(200, NX // 2), "flow_az": 180.0,
                "t": td["t"], "q": td["q"], "hb_m": td["hb_m"], "bb_m": td["bb_m"], "bavg_m": td["bavg_m"],
                "vw_m3": td["vw_m3"], "tf_s": td["tf_s"], "start_elev": zc,
                "invert": float(Z[200, NX // 2]), "dam_line_xy": None, "pool_elev": pool1, "others": []}

        def run(stop):
            state = {"now": False, "asked": 0}

            def terrain_fetch(c, radius):
                state["asked"] += 1
                state["now"] = stop                      # Cancel pressed while the refill waits on 3DEP
                raise (terrain.Cancelled("3DEP download cancelled") if stop
                       else IOError("3DEP request failed: HTTP Error 502: Bad Gateway"))

            opts = dict(engine="builtin", cell=20.0, radius_m=900.0, radius_max_m=900.0, corridor=False,
                        corridor_hw_m=150.0, timeout_s=600, cascade="flag", terrain_fetch=terrain_fetch)
            return rn.simulate(case, load_dem, opts=opts, cancel=lambda: state["now"]), state

        r, st = run(stop=True)
        assert st["asked"] == 1, st
        assert r["status"] == "cancelled" and r.get("depth") is None, (r["status"], r["notes"])
        r, st = run(stop=False)
        assert st["asked"] == 1 and r["status"] == "ok" and r.get("depth") is not None, (r["status"], r["notes"])
        assert any("held up by a hole" in n for n in r["notes"]), r["notes"]
    print("OK")
finally:
    shutil.rmtree(base, ignore_errors=True)
