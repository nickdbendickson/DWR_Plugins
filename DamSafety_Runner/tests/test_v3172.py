"""3.173.0: HEC-RAS's own run checks on the run health card.

A HEC-RAS tier run's health card graded the LISFLOOD-FP screening pass (its volume error and its
edge depth); nothing read HEC-RAS's volume accounting or the water standing against the 2D
area's closed walls. hecras_engine.run_quality reads both from the plan HDF, run_stage keeps
them in hecras_stage.json 'quality', adopt_final_engine copies them into run_report.json
'hecras_quality' and run_health grades them.

Synthetic plan HDFs (tests/test_hecras's 6 x 6 mesh) written with h5py; the run health checks
are pure Python."""
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import hecras_engine as he, run_health, workflow
from nd_breach_runner.tests import test_hecras as th
from nd_breach_runner.tests.registry import Skip, need_osgeo, test

HERE = os.path.dirname(os.path.abspath(__file__))

# Absaraka ND00199, HEC-RAS 7.0.2 168 h (docs/results/absaraka_run4_20261214.md)
ABSARAKA = {"Error": 27.3, "Error Percent": 1.693, "Total Boundary Flux of Water In": 1613.0,
            "Total Boundary Flux of Water Out": 296.3, "Volume Starting": 0.0,
            "Volume Ending": 1344.0, "Vol Accounting in": np.bytes_(b"Acre Feet")}


def _need_h5py():
    if not th._has_h5py():
        raise Skip("h5py is not installed")


def _plan(groups=None, cell_count=None, ws_error=None):
    """A plan HDF of the 6 x 6 mesh, with group attributes `groups` {path: {attr: value}}, an
    optional Geometry/2D Flow Areas/Attributes table and Maximum Water Surface Error."""
    import h5py
    layout, root = th._mesh_layout()
    if ws_error is not None:
        layout[th.SUMM.format("Perimeter 1") + "Maximum Water Surface Error"] = (
            np.vstack([ws_error, np.zeros(th.N * th.N)]), {})
    d = tempfile.mkdtemp()
    p = os.path.join(d, "t.p01.hdf")
    th._write_h5(p, layout, root)
    with h5py.File(p, "a") as f:
        for path, at in (groups or {}).items():
            g = f.require_group(path)
            for k, v in at.items():
                g.attrs[k] = v
        if cell_count is not None:
            dt = np.dtype([("Name", "S16"), ("Cell Count", "<i4")])
            f.create_dataset("Geometry/2D Flow Areas/Attributes",
                             data=np.array([(b"Perimeter 1", cell_count)], dtype=dt))
    return p, d


@test
def v3172_volume_accounting_reads_hecras_own_numbers():
    _need_h5py()
    import h5py
    p, d = _plan({he.VOLUME_GROUP: ABSARAKA})
    try:
        with h5py.File(p, "r") as f:
            v = he.volume_accounting(f)
        assert v["error_pct"] == 1.693 and v["error"] == 27.3, v
        assert v["inflow"] == 1613.0 and v["outflow"] == 296.3 and v["end"] == 1344.0, v
        assert v["units"] == "Acre Feet" and v["source"] == he.VOLUME_GROUP, v
        assert abs(v["outflow_pct"] - 18.37) < 0.01, v
    finally:
        shutil.rmtree(d)
    # HEC-RAS 5.x keeps it on the summary group, the unit inside the 'Vol Accounting' text
    p, d = _plan({he.LEGACY_GROUP: {"Vol Accounting Error": 2.7,
                                    "Vol Accounting Error Percentage": -0.17,
                                    "Vol Accounting": np.bytes_(b"Volume Accounting in Acre Feet")}})
    try:
        with h5py.File(p, "r") as f:
            v = he.volume_accounting(f)
        assert v["error_pct"] == -0.17 and v["units"] == "Acre Feet", v
        assert v["source"] == he.LEGACY_GROUP and v["outflow_pct"] is None, v
    finally:
        shutil.rmtree(d)
    p, d = _plan()
    try:
        with h5py.File(p, "r") as f:
            assert he.volume_accounting(f) is None
    finally:
        shutil.rmtree(d)


@test
def v3172_wall_depth_is_the_deepest_perimeter_cell_away_from_the_bc_lines():
    """The mesh's perimeter faces (to a ghost cell, to no cell) are on cell 0 (column 0, 5 ft
    deep) and cell 5 (column 5, dry). A BC line by cell 0 leaves only the dry wall."""
    _need_h5py()
    p, d = _plan(cell_count=th.N * th.N)
    try:
        q = he.run_quality(p)
        w = q["walls"]
        assert w["wall_cells"] == 2 and w["max_ft"] == 5.0 and w["wet_cells"] == 1, q
        assert w["xy"] == [1005.0, 2005.0], w
        assert q["volume"] is None and any("no volume accounting" in n for n in q["notes"]), q
        q = he.run_quality(p, lines=[[(995.0, 1995.0), (995.0, 2015.0)]], near=15.0)
        w = q["walls"]
        assert w["wall_cells"] == 1 and w["max_ft"] == 0.0 and w["wet_cells"] == 0, w
        assert w["xy"] == [1055.0, 2005.0], w
    finally:
        shutil.rmtree(d)


@test
def v3172_ghost_cells_past_the_cell_count_are_not_wall_cells():
    """With 'Cell Count' 35, cell 35 is a ghost cell: the faces (0, 36) and (5, -1) still mark
    cells 0 and 5, and its faces to cells 34 and 29 mark those two as wall cells too."""
    _need_h5py()
    p, d = _plan(cell_count=th.N * th.N - 1)
    try:
        w = he.run_quality(p)["walls"]
        assert w["wall_cells"] == 4, w
    finally:
        shutil.rmtree(d)


@test
def v3172_run_quality_reads_the_cell_water_surface_error_and_never_raises():
    _need_h5py()
    err = np.zeros(th.N * th.N)
    err[7] = -2.27
    p, d = _plan({he.VOLUME_GROUP: ABSARAKA}, ws_error=err)
    try:
        q = he.run_quality(p)
        assert q["max_ws_error_ft"] == 2.27 and q["volume"]["error_pct"] == 1.693, q
        lines = he.quality_log_lines(q)
        assert lines[0].startswith("HEC-RAS volume accounting: error 1.69% (27.3 Acre Feet)")
        assert "18.4% of the inflow left through the outflow lines" in lines[0], lines
        assert any("closed walls: deepest water 5.00 ft" in x for x in lines), lines
    finally:
        shutil.rmtree(d)
    q = he.run_quality(os.path.join(tempfile.gettempdir(), "no_such_plan.p01.hdf"))
    assert q["volume"] is None and q["walls"] is None and q["notes"], q


@test
def v3172_quality_lines_are_every_line_water_may_cross():
    class M:
        bc_line = [(0.0, 0.0), (10.0, 0.0)]
        conn_line = [(5.0, 5.0), (6.0, 6.0)]
        outflow_lines = [{"name": "Outflow 1", "line": [(20.0, 0.0), (30.0, 0.0)]}]
    got = he.quality_lines(M(), {"line": [[1.0, 2.0], [3.0, 4.0]]})
    assert got == [[(0.0, 0.0), (10.0, 0.0)], [(5.0, 5.0), (6.0, 6.0)],
                   [(20.0, 0.0), (30.0, 0.0)], [(1.0, 2.0), (3.0, 4.0)]], got
    M.bc_line = []                                     # outflow 'none': a closed perimeter
    assert len(he.quality_lines(M())) == 2


def _rep(hq=None, lf_err=0.2, lf_edge=0.3):
    rep = {"lisflood_runs": [{"stats": {"max_volume_error_pct": lf_err},
                              "edge_max_depth_ft": {"E": lf_edge}}],
           "settings": {"edge_tolerance_ft": 1.0}}
    if hq is not None:
        rep["hecras_quality"] = hq
    return rep


def _check(h, name):
    return next(c for c in h["checks"] if c["name"] == name)


@test
def v3172_health_grades_a_hecras_run_on_hecras_numbers():
    hq = {"volume": {"error_pct": 1.693, "outflow_pct": 18.37},
          "walls": {"max_ft": 2.5, "wall_cells": 40, "wet_cells": 3}}
    h = run_health.assess(_rep(hq))
    mb = _check(h, "mass balance")
    assert mb["status"] == "fail", mb
    assert mb["text"] == ("HEC-RAS volume accounting error 1.69%; 18.4% of the inflow left "
                          "through the outflow lines; screening pass 0.2%"), mb
    ed = _check(h, "edge depth")
    assert ed["status"] == "warn" and "HEC-RAS closed walls 2.50 ft" in ed["text"], ed
    assert h["max_edge_depth_ft"] == 2.5 and {"mass balance", "edge depth"} <= set(h["flags"])
    # a negative error is graded on its size
    h = run_health.assess(_rep({"volume": {"error_pct": -0.7}}))
    assert _check(h, "mass balance")["status"] == "warn"
    h = run_health.assess(_rep({"volume": {"error_pct": 0.17},
                                "walls": {"max_ft": 0.0}}))
    assert _check(h, "mass balance")["status"] == "pass"
    assert _check(h, "edge depth")["status"] == "pass"


@test
def v3172_health_without_a_hecras_stage_is_unchanged():
    h = run_health.assess(_rep())
    assert _check(h, "mass balance")["text"] == "worst volume error 0.2%", h
    assert _check(h, "edge depth")["text"] == "flood model 0.30 ft on the model edge", h
    # a HEC-RAS stage whose volume accounting could not be read says so
    h = run_health.assess(_rep({"volume": None, "walls": None, "notes": ["x"]}))
    assert _check(h, "mass balance")["text"] == ("worst volume error 0.2%; HEC-RAS volume "
                                                 "accounting not read"), h


@test
def v3172_run_stage_keeps_the_quality_in_hecras_stage_json():
    src = open(he.__file__, encoding="utf-8").read().split("def run_stage", 1)[1]
    src = src.split("\ndef ", 1)[0]
    i = src.index("final = write_results(")
    j = src.index("quality = run_quality(", i)
    k = src.index('"quality": quality', j)
    assert i < j < k and "quality_lines(r[\"model\"], r.get(\"inflow_bc\"))" in src


@test
def v3172_adopt_final_engine_copies_the_quality_and_the_card_grades_it():
    need_osgeo()
    from nd_breach_runner.tests import test_hecras_tier as tt
    d = tempfile.mkdtemp()
    try:
        m = tt._tier2_folder(d)
        os.makedirs(os.path.join(d, "_hecras"))
        hq = {"volume": {"error_pct": 1.693, "outflow_pct": 18.37, "units": "Acre Feet"},
              "walls": {"max_ft": 0.4, "wall_cells": 12, "wet_cells": 2}, "notes": []}
        with open(os.path.join(d, "_hecras", "hecras_stage.json"), "w", encoding="utf-8") as f:
            json.dump({"engine": "hecras", "quality": hq}, f)
        workflow.adopt_final_engine(d, "HEC-RAS 2D")
        with open(os.path.join(m, "run_report.json"), encoding="utf-8") as f:
            r = json.load(f)
        assert r["hecras_quality"] == hq, r.get("hecras_quality")
        mb = _check(r["health"], "mass balance")
        assert mb["status"] == "fail" and mb["text"].startswith("HEC-RAS volume accounting"), mb
        md = open(os.path.join(m, "run_report.md"), encoding="utf-8").read()
        assert "HEC-RAS volume accounting error 1.69%" in md, md[:2000]
    finally:
        shutil.rmtree(d)
