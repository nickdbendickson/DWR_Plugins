"""3.192.0 (Nick, Absaraka DWR-2801 2026-12-27): the plugins set the dam up without hand fixes.

1. The default breach site ("main") is the main embankment's mid-crest, not the length midpoint
   of a DWR line that runs on along a wing dike.
2. The DWR dam line is moved onto the crest ridge of the DEM (core/crest_snap.py).
3. A blank top of dam on the Runner tool takes the DWR inventory crest (then VERTCON), as the
   wizard does (dwr_lines.inventory_crest), not the highest DEM point near the dam point.
"""
import math
import os
import sqlite3
import tempfile
import types

import numpy as np

from nd_breach_runner.core import crest_snap, dwr_lines, workflow
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.synthetic import SyntheticTerrain
from nd_breach_runner.tests.test_v3169 import (ABS_LINE, ABS_PROPOSED_BREACH, ABS_TOE, _abs_dem,
                                                _near)

HERE = os.path.dirname(os.path.abspath(__file__))


def _shifted(line, d):
    """The line moved d metres to its left (a DWR line drawn on the upstream face)."""
    out = []
    for i, (x, y) in enumerate(line):
        a = line[max(0, i - 1)]
        b = line[min(len(line) - 1, i + 1)]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        nx, ny = -(b[1] - a[1]) / L, (b[0] - a[0]) / L
        out.append((x + d * nx, y + d * ny))
    return out


def _dist_to(line, xy):
    best = 1e18
    for a, b in zip(line[:-1], line[1:]):
        vx, vy = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((xy[0] - a[0]) * vx + (xy[1] - a[1]) * vy) / (vx * vx + vy * vy)))
        best = min(best, math.hypot(a[0] + t * vx - xy[0], a[1] + t * vy - xy[1]))
    return best


# ------------------------------------------------------------------ 1. the default site
@test
def absaraka_default_breach_site_is_the_main_embankment():
    st = workflow.RunSettings()
    assert st.breach_site == "main"
    terr = SyntheticTerrain(_abs_dem)
    dam = types.SimpleNamespace(crest_line_xy=list(ABS_LINE), _point_original=None)
    xy0, rec0 = workflow.place_midcrest(dam, st, (400.0, 600.0), terr.read, 1.0)
    assert rec0["moved"] and xy0[1] > 650.0, (xy0, rec0)          # first the length midpoint
    report, warnings, logs = {"dam_point": {}}, [], []
    xy, ts = workflow._toe_breach_site(dam, st, xy0, ABS_TOE, terr, 10.0, report, warnings,
                                       logs.append)
    assert ts is not None and _near(xy, ABS_PROPOSED_BREACH, 3.0), (xy, ts)
    assert ts["z_ft"] > rec0["z_ft"] and not _near(xy, xy0, 50.0), (ts, rec0)


@test
def absaraka_run_moves_the_default_site_after_the_inflow():
    """The run's own gate on the setting: "main" and "toe" both move the point, "midcrest"
    does not (the source, as the gate sits deep in _run_dam_once)."""
    import inspect
    src = inspect.getsource(workflow._run_dam_once)
    assert 'in ("toe", "main")' in src, "the run does not move a 'main' breach site"
    assert "snap_dam_line(" in src, "the run does not snap the dam line"


# ------------------------------------------------------------------ 2. the ridge snap
@test
def dam_line_ridge_snap_moves_an_upstream_face_line_onto_the_crest():
    zfn = lambda x, y: float(_abs_dem(x, y))
    drawn = _shifted(ABS_LINE, 4.5)
    before = sorted(_dist_to(ABS_LINE, p) for p in drawn)
    assert before[len(before) // 2] > 4.0
    new, rec = crest_snap.snap_to_ridge(drawn, zfn)
    assert new is not None and rec["found"] > 0.8 * rec["stations"], rec
    after = sorted(_dist_to(ABS_LINE, p) for p in new)
    assert after[len(after) // 2] < 1.0, after[len(after) // 2]
    assert 3.5 < rec["median_shift_m"] < 5.5 and rec["max_shift_m"] <= 10.0, rec
    assert crest_snap.summary_line(rec).startswith("Dam line snapped to the crest ridge")


@test
def dam_line_ridge_snap_needs_a_ridge_within_reach():
    flat = lambda x, y: 100.0 + 0.01 * x            # rising ground, no ridge
    new, rec = crest_snap.snap_to_ridge([(0.0, 0.0), (0.0, 50.0)], flat)
    assert new is None and rec["found"] == 0, rec
    assert crest_snap.summary_line(rec).startswith("Dam line not snapped")
    nodata = lambda x, y: float("nan")
    assert crest_snap.snap_to_ridge([(0.0, 0.0), (0.0, 50.0)], nodata)[0] is None
    assert crest_snap.snap_to_ridge([(0.0, 0.0)], flat)[0] is None


@test
def snap_dam_line_in_the_workflow_keeps_the_drawn_line_and_reports():
    terr = SyntheticTerrain(_abs_dem)
    drawn = _shifted(ABS_LINE, 5.0)
    dam = types.SimpleNamespace(crest_line_xy=list(drawn))
    st = workflow.RunSettings()
    assert st.dam_line_ridge_snap_m == 10.0
    report, warnings, logs = {"dam_line": {"used": True}}, [], []
    rec = workflow.snap_dam_line(dam, st, terr.read, 1.0, report, warnings, logs.append)
    assert rec is not None and dam._crest_line_drawn == drawn, rec
    assert report["dam_line"]["ridge_snap"]["median_shift_m"] > 3.0, report
    mid = sorted(_dist_to(ABS_LINE, p) for p in dam.crest_line_xy)
    assert mid[len(mid) // 2] < 1.0
    assert logs and logs[0].startswith("Dam line snapped"), logs
    # once only, and 0 turns it off
    assert workflow.snap_dam_line(dam, st, terr.read, 1.0, report, warnings, logs.append) is None
    d2 = types.SimpleNamespace(crest_line_xy=list(drawn))
    assert workflow.snap_dam_line(d2, workflow.RunSettings(dam_line_ridge_snap_m=0.0), terr.read,
                                  1.0, {}, [], logs.append) is None
    assert d2.crest_line_xy == drawn


# ------------------------------------------------------------------ 3. the inventory crest
def _dams_gpkg(path, rows):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE gpkg_contents (table_name TEXT, data_type TEXT, identifier TEXT)")
    con.execute("CREATE TABLE gpkg_geometry_columns (table_name TEXT, column_name TEXT, "
                "geometry_type_name TEXT, srs_id INTEGER)")
    con.execute("INSERT INTO gpkg_contents VALUES ('DWR_dams', 'features', 'DWR_dams')")
    con.execute("INSERT INTO gpkg_geometry_columns VALUES ('DWR_dams', 'geom', 'POINT', 4326)")
    con.execute("CREATE TABLE DWR_dams (fid INTEGER PRIMARY KEY, geom BLOB, structure_id TEXT, "
                "national_id TEXT, max_pool_elev REAL, crest_elev REAL, vertical_datum TEXT)")
    for r in rows:
        con.execute("INSERT INTO DWR_dams (structure_id, national_id, max_pool_elev, crest_elev, "
                    "vertical_datum) VALUES (?, ?, ?, ?, ?)", r)
    con.commit()
    con.close()


@test
def inventory_crest_reads_the_dwr_record_like_the_wizard():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "DWR_dams.gpkg")
    _dams_gpkg(p, [("2801", "ND00199", 1070.0, 0.0, "NGVD 29"),
                   ("3000", "ND00300", 1500.0, 1502.5, "NAVD88"),
                   ("4000", "", 0.0, None, "")])
    ids = dwr_lines.structure_ids("DWR-2801")
    got = dwr_lines.inventory_crest(ids, p)
    assert got["crest_ft"] == 1070.0 and got["field"] == "max_pool_elev", got
    assert got["vertical_datum"] == "NGVD 29" and got["structure_id"] == "2801", got
    got = dwr_lines.inventory_crest(["3000"], p)                 # a crest field wins
    assert got["crest_ft"] == 1502.5 and got["field"] == "crest_elev", got
    assert dwr_lines.inventory_crest(["4000"], p) is None        # 0 is "not recorded"
    assert dwr_lines.inventory_crest(["9999"], p) is None
    assert dwr_lines.inventory_crest(["2801"], os.path.join(d, "missing.gpkg")) is None
    # the NID finds the structure, as structure_ids does for the lines
    nid = dwr_lines.nid_lookup_for(p)
    ids = dwr_lines.structure_ids("ND00199", nid_lookup=nid)
    assert dwr_lines.inventory_crest(ids, p)["crest_ft"] == 1070.0


@test
def inventory_crest_then_vertcon_gives_1071_09_navd88_at_absaraka():
    """The value the Runner tool now fills (1070.0 NGVD 29) becomes 1071.09 NAVD88 at the dam."""
    from nd_breach_runner.core import vdatum_run as vdrun
    from nd_breach_runner.core import breach as br
    dam = br.DamData(dam_id="DWR-2801", dam_height_ft=27.5, storage_top_acft=1615.5,
                     top_of_dam_ft=1070.0, surface_area_top_ac=154.5)
    st = workflow.RunSettings()
    st.elev_datum_stated = "NGVD 29"
    vdrun.apply(dam, st, -97.39113, 46.98337, top_is_dem=False)
    assert abs(dam.top_of_dam_ft - 1071.09) < 0.02, dam.top_of_dam_ft


@test
def runner_tool_fills_a_blank_top_from_the_inventory():
    """algorithms.dam_from_params uses _inventory_top when TOP_FT is blank (the wizard's value),
    so processAlgorithm's DEM fill (the highest point within 30 m) no longer runs for it."""
    src = open(os.path.join(HERE, os.pardir, "algorithms.py"), encoding="utf-8").read()
    i = src.index("def dam_from_params")
    body = src[i:src.index("def flag_gate", i)]
    assert 'vals.get("TOP_FT") is None' in body and "self._inventory_top(" in body, body[:400]
    assert '"inventory"' in body
    assert "dwr_lines.inventory_crest(" in src[src.index("def _inventory_top"):]
