"""Grok audit 3.1 (Runner 3.16.8, signed off by PierreD 2026-11-07; the ND Runner's 3.26.5 rule,
test_v3265 ported): the water leaving the model also extends the domain, not only an edge's
depth.

The domain grew only while an edge was deeper than the edge tolerance (1 ft). At Absaraka
(DWR-2801) a sheet under 1 ft carried 36-40% of the breach volume out of the south and east
edges with the domain never growing there. Now, once outflow_extend_pct (5% by default,
OUTFLOW_WARN_PCT) of the breach volume has left, every edge that carries a real share of it
(terrain.edge_flux_shares >= OUTFLOW_EDGE_SHARE) and is wet past the arrival depth moves out
too. RESULTS-CHANGING: flood extents get longer where a shallow sheet leaves the model.
LISFLOOD-FP is stubbed as in test_v320 (fake_models); the boundary outflow the stub reports
stands for the .mass Qout integral lisflood.read_results now records."""
import contextlib
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_v320 import _dam, _settings


@contextlib.contextmanager
def _sheet(depth_m, outflow_pct, paint=None):
    """A flood band |y| < 300 m east of the dam, `depth_m` deep, reaching the east edge of every
    domain, with `outflow_pct` of the breach volume reported as left through the edges.
    `paint(dem)` replaces that band when a test needs more than one edge."""
    from nd_breach_runner.core import lisflood as lf

    def fake_run(wd, par, st, progress=None, cancel=None, log=None, name="run"):
        return 60.0

    def fake_read(wd, dem, st, hydrograph, name="run"):
        if paint is not None:
            d = paint(dem)
        else:
            X, Y = np.meshgrid(dem.x_centers(), dem.y_centers())
            d = np.where((X > 0) & (np.abs(Y) < 300), depth_m, np.nan)
        vel = np.where(np.isfinite(d), 1.0, np.nan)
        arr = np.where(np.isfinite(d), 0.5, np.nan)
        wse = np.where(np.isfinite(d), dem.data + depth_m, np.nan)
        stats = {"max_volume_error_pct": 0.1, "peak_inflow_cfs": 1000.0,
                 "boundary_outflow_pct": outflow_pct, "boundary_outflow_acft": 5.0 * outflow_pct}
        return lf.Envelopes(dem.like(d, np.nan), dem.like(vel, np.nan), dem.like(arr, np.nan),
                            dem.like(wse, np.nan), stats, [], {})
    old = (lf.run, lf.read_results)
    lf.run, lf.read_results = fake_run, fake_read
    try:
        yield
    finally:
        lf.run, lf.read_results = old


def _run(folder, depth_m, outflow_pct, logs=None, paint=None, **k):
    from nd_breach_runner.core import workflow as wf
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    with _sheet(depth_m, outflow_pct, paint=paint):
        r = wf.run_dam(_dam(), (0.0, 0.0), _settings(max_iterations=2, **k), SyntheticTerrain(),
                       npy_writer, folder, log=None if logs is None else logs.append)
    with open(r.report_json, encoding="utf-8") as f:
        return r, json.load(f)


@test
def grok31_edge_flux_shares_weigh_the_edges_by_depth_to_the_five_thirds():
    from nd_breach_runner.core import terrain
    d = np.full((5, 8), np.nan)
    d[1:-1, -1] = 0.1                    # east edge: 3 cells, 0.1 m (not the corners)
    d[-1, 2:4] = 0.4                     # south edge: 2 cells, 0.4 m
    s = terrain.edge_flux_shares(d)
    e, south = 3 * 0.1 ** (5 / 3.0), 2 * 0.4 ** (5 / 3.0)
    assert abs(s["E"] - e / (e + south)) < 1e-9 and abs(s["S"] - south / (e + south)) < 1e-9
    assert s["N"] == 0.0 and s["W"] == 0.0 and abs(sum(s.values()) - 1.0) < 1e-9
    assert terrain.edge_flux_shares(np.full((3, 3), np.nan)) == {"N": 0.0, "S": 0.0,
                                                                 "W": 0.0, "E": 0.0}
    valid = np.ones((5, 8), bool)
    valid[:, -1] = False                 # cells off the DEM carry nothing
    assert terrain.edge_flux_shares(d, valid)["E"] == 0.0


@test
def grok31_boundary_outflow_is_the_qout_integral_of_the_mass_file():
    """lisflood.read_results' accounting: the cumulative boundary outflow (Qout, m3/s over
    time) against the injected volume, from the .mass series columns."""
    from nd_breach_runner.core import lisflood as lf
    import inspect
    src = inspect.getsource(lf.read_results)
    assert 'stats["boundary_outflow_acft"]' in src and 'stats["boundary_outflow_pct"]' in src
    assert "qo_ser" in src and "trapezoid" in src
    # the series reader hands the outflow column back in m3/s, as the integral needs
    rows = np.array([[0.0, 0.0, 10.0, 0.0], [3600.0, 1000.0, 10.0, 2.0], [7200.0, 1500.0, 0.0, 4.0]])
    t, v, qi, qo = lf._series_cols(rows)
    assert list(qo) == [0.0, 2.0, 4.0] and list(t) == [0.0, 3600.0, 7200.0]
    trap = getattr(np, "trapezoid", None) or np.trapz
    assert abs(float(trap(qo, t)) - (3600.0 + 3.0 * 3600.0)) < 1e-6      # 14,400 m3 left


@test
def grok31_a_shallow_sheet_that_carries_the_water_out_extends_the_domain():
    from nd_breach_runner.core import workflow as wf
    assert wf.RunSettings().outflow_extend_pct == wf.OUTFLOW_WARN_PCT == 5.0
    assert wf.OUTFLOW_EDGE_SHARE == 0.10
    assert wf.RunSettings().edge_tolerance_ft == 1.0          # the depth rule itself is unchanged
    tmp = tempfile.mkdtemp(prefix="ndbr_grok31_")
    try:
        # 0.5 ft deep (under the 1 ft tolerance), 30% of the volume leaving: east moves out
        _r, rep = _run(os.path.join(tmp, "A"), 0.5 * 0.3048, 30.0)
        runs = rep["lisflood_runs"]
        assert len(runs) == 2, runs
        assert runs[0]["edges_over_outflow"] == ["E"] and runs[0]["edges_over_tolerance"] == ["E"]
        assert runs[0]["edges_over_both"] == []
        assert runs[1]["size_mi"][0] > runs[0]["size_mi"][0]
        assert rep["settings"]["outflow_extend_pct"] == 5.0
        assert rep["boundary_outflow_pct"] == 30.0 and rep["boundary_outflow_acft"] == 150.0
        assert rep["cut_off"]["reason"] == "domain-run limit", rep["cut_off"]
        assert any("left the model through its edges when the run stopped (domain-run limit)"
                   in w for w in rep["warnings"]), rep["warnings"]
        md = open(_r.report_md, encoding="utf-8").read()
        assert "Once 5.0% of the breach volume has left the model, an edge the water" in md
        assert "Grok audit 3.1 rule" in md
        assert "| Breach volume that left the model | 30% (150 ac-ft) |" in md, md

        # the rule off: the depth rule alone, as before - one run, the water still leaves
        _r, rep = _run(os.path.join(tmp, "B"), 0.5 * 0.3048, 30.0, outflow_extend_pct=0.0)
        runs = rep["lisflood_runs"]
        assert len(runs) == 1 and runs[0]["edges_over_tolerance"] == [], runs
        assert runs[0]["edges_over_outflow"] == [] and runs[0]["edges_over_both"] == []
        assert any("30% of the breach volume" in w for w in rep["warnings"]), rep["warnings"]
        assert "an edge the water leaves" not in open(_r.report_md, encoding="utf-8").read()

        # under the threshold (2% left) the shallow edge is left alone, no warning
        _r, rep = _run(os.path.join(tmp, "C"), 0.5 * 0.3048, 2.0)
        assert len(rep["lisflood_runs"]) == 1
        assert rep["lisflood_runs"][0]["edges_over_outflow"] == []
        assert not any("left the model" in w for w in rep["warnings"]), rep["warnings"]

        # water under the arrival depth (0.1 ft) is not a flood edge, whatever the outflow
        _r, rep = _run(os.path.join(tmp, "D"), 0.05 * 0.3048, 30.0)
        assert len(rep["lisflood_runs"]) == 1
        assert rep["lisflood_runs"][0]["edges_over_outflow"] == []

        # an edge already over the depth rule is not listed twice
        _r, rep = _run(os.path.join(tmp, "E"), 2.0 * 0.3048, 30.0)
        runs = rep["lisflood_runs"]
        assert runs[0]["edges_over_tolerance"] == ["E"] and runs[0]["edges_over_outflow"] == []
        assert runs[0]["edges_over_both"] == ["E"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@test
def grok31_the_setting_is_exposed_like_the_edge_tolerance():
    """The Processing parameter (advanced, the ND default) and the CLI key."""
    import importlib
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "algorithms.py"), encoding="utf-8").read()
    assert 'self._num("OUTFLOW_EXTEND_PCT"' in src and 'outflow_extend_pct=g("OUTFLOW_EXTEND_PCT")' in src
    cli = importlib.import_module("nd_breach_runner.scripts.ndbreach_cli")
    from nd_breach_runner.core import workflow as wf
    assert cli.MODEL_KEYS["outflow_extend_pct"] == ("outflow_extend_pct", ("num", 0.0, 100.0))
    assert cli.TEMPLATE["model"]["outflow_extend_pct"] == wf.OUTFLOW_WARN_PCT


def _extending(logs):
    return [m for m in logs if m.endswith("; extending.")]


def _stopped(warnings):
    return [w for w in warnings if w.startswith("Stopped after")]


@test
def edge_extension_reason_names_depth_outflow_or_both():
    """The phrase used by the log and the report. A shallow edge is not called deeper than the
    tolerance. Absaraka ND00199 pass 1 was the east edge at 0.95 ft with 22.85% outflow."""
    from nd_breach_runner.core import workflow as wf
    shallow = wf.edge_extension_reason([], ["E"], 1.0, 22.85, 5.0, {"E": 0.95})
    assert shallow == ("E over the 5% outflow rule (22.85% of the breach volume left the model; "
                       "max depth 0.95 ft, not over 1.0 ft)"), shallow
    assert "deeper than" not in shallow
    # a near-integer percentage is not rounded to a whole number
    near = wf.edge_extension_reason([], ["E"], 1.0, 22.96, 5.04, {"E": 0.95})
    assert near == ("E over the 5.04% outflow rule (22.96% of the breach volume left the model; "
                    "max depth 0.95 ft, not over 1.0 ft)"), near

    deep = wf.edge_extension_reason(["E"], [], 1.0, 2.0, 5.0, {"E": 2.0})
    assert deep == "E deeper than 1.0 ft", deep
    assert "outflow rule" not in deep

    both = wf.edge_extension_reason(["E"], ["E"], 1.0, 30.0, 5.0, {"E": 2.0})
    assert both == ("E deeper than 1.0 ft and over the 5% outflow rule "
                    "(30% of the breach volume left the model)"), both
    assert "not over" not in both

    mixed = wf.edge_extension_reason(["N"], ["E"], 1.0, 30.0, 5.0, {"N": 1.2, "E": 0.90})
    assert mixed == ("N deeper than 1.0 ft; E over the 5% outflow rule "
                     "(30% of the breach volume left the model; max depth 0.90 ft, not over "
                     "1.0 ft)"), mixed
    assert "E deeper than" not in mixed
    # equal to the tolerance is not 'deeper than' and not 'under'
    tied = wf.edge_extension_reason([], ["W"], 1.0, 30.0, 5.0, {"W": 1.0})
    assert tied.startswith("W over the 5% outflow rule") and "max depth 1.00 ft, not over 1.0 ft" \
        in tied and "deeper than" not in tied, tied
    assert wf.edge_extension_reason(["N", "S"], [], 1.0) == "N, S deeper than 1.0 ft"
    assert wf.edge_over_labels({"edges_over_outflow": ["E"], "edges_over_both": []},
                               ["E"]) == "E (outflow)"
    assert wf.edge_over_labels({"edges_over_outflow": [], "edges_over_both": ["E"]},
                               ["E"]) == "E (depth and outflow)"
    assert wf.edge_over_labels({"edges_over_outflow": [], "edges_over_both": []},
                               ["N"]) == "N (depth)"
    assert wf.edge_over_labels({}, ["E"]) == "E"          # a record from before the labels
    # edges_over_outflow predates edges_over_both and listed only the shallow edges, so a
    # rebuilt report of an older run keeps the bare letters
    assert wf.edge_over_labels(
        {"edges_over_outflow": ["E"], "edges_over_tolerance": ["N", "E"]},
        ["N", "E"]) == "N, E"
    assert wf.edge_over_labels({"edges_over_outflow": []}, []) == "none"


def _paint_north_deep_east_shallow(dem):
    """North edge one cell over 1 ft; the east edge (not its corners) a sheet under 1 ft."""
    d = np.full(dem.data.shape, np.nan)
    d[1:-1, -1] = 0.9 * 0.3048
    d[0, min(2, dem.data.shape[1] - 2)] = 1.2 * 0.3048
    return d


def _docx_text(folder):
    from nd_breach_runner.core import report_docx as R
    path = os.path.join(folder, "submittal.docx")
    R.build_submittal(folder, "T1", path)
    return R.inspect_docx(path)["text"]


@test
def outflow_extend_log_and_report_name_the_rule_that_flagged_the_edge():
    """An edge under 1.0 ft that trips outflow_extend_pct, an edge over 1.0 ft, and both.
    The log, the domain-run warning, run_report.md and the Word report use the same phrase."""
    from nd_breach_runner.core import workflow as wf
    tmp = tempfile.mkdtemp(prefix="ndbr_edge_why_")
    try:
        # under 1.0 ft, 30% leaving: the outflow rule, not the depth tolerance
        logs = []
        _r, rep = _run(os.path.join(tmp, "shallow"), 0.5 * 0.3048, 30.0, logs=logs)
        phrase = wf.edge_extension_reason([], ["E"], 1.0, 30.0, 5.0, {"E": 0.50})
        assert _extending(logs) == ["Flood leaves through {}; extending.".format(phrase)], logs
        assert "Flood leaves through {}; that edge moves out too.".format(phrase) in logs
        stopped = _stopped(rep["warnings"])
        assert stopped == ["Stopped after 2 domain runs with the flood leaving through {}. "
                           "A clock extension is not counted as a run. The duration cap did "
                           "not stop this run.".format(phrase)], stopped
        assert not any("deeper than" in m for m in logs + rep["warnings"]), logs + rep["warnings"]
        md = open(_r.report_md, encoding="utf-8").read()
        assert "E (outflow)" in md and "E deeper than" not in md, md
        assert "- Pass 1: the flood leaves through {}.".format(phrase) in md
        doc = _docx_text(_r.folder)
        # the rule description still says an edge deeper than the tolerance moves out; the
        # sentence about THIS edge does not
        assert phrase in doc and "E (outflow)" in doc and "E deeper than" not in doc, doc

        # over 1.0 ft, outflow under the 5% rule: the depth tolerance only
        logs = []
        _r, rep = _run(os.path.join(tmp, "deep"), 2.0 * 0.3048, 2.0, logs=logs)
        phrase = "E deeper than 1.0 ft"
        assert _extending(logs) == ["Flood leaves through {}; extending.".format(phrase)], logs
        assert not any("outflow rule" in m for m in logs + rep["warnings"]), logs + rep["warnings"]
        assert rep["lisflood_runs"][0]["edges_over_both"] == []
        md = open(_r.report_md, encoding="utf-8").read()
        assert "E (depth)" in md and "- Pass 1: the flood leaves through {}.".format(phrase) in md
        doc = _docx_text(_r.folder)
        assert phrase in doc and "E (depth)" in doc and "outflow rule (" not in doc, doc

        # the same edge over 1.0 ft and over the outflow rule: say both, and not 'not over'
        logs = []
        _r, rep = _run(os.path.join(tmp, "both"), 2.0 * 0.3048, 30.0, logs=logs)
        phrase = wf.edge_extension_reason(["E"], ["E"], 1.0, 30.0, 5.0, {"E": 2.0})
        assert rep["lisflood_runs"][0]["edges_over_both"] == ["E"]
        assert rep["lisflood_runs"][0]["edges_over_outflow"] == []
        assert _extending(logs) == ["Flood leaves through {}; extending.".format(phrase)], logs
        assert "not over" not in phrase and "deeper than 1.0 ft" in phrase
        assert not any(m.endswith("moves out too.") for m in logs), logs
        md = open(_r.report_md, encoding="utf-8").read()
        assert "E (depth and outflow)" in md
        assert "- Pass 1: the flood leaves through {}.".format(phrase) in md
        doc = _docx_text(_r.folder)
        assert phrase in doc and "E (depth and outflow)" in doc, doc

        # one edge over 1.0 ft and another under it that the outflow rule flags
        logs = []
        _r, rep = _run(os.path.join(tmp, "mixed"), 0.0, 30.0, logs=logs,
                       paint=_paint_north_deep_east_shallow)
        it = rep["lisflood_runs"][0]
        assert "E" in it["edges_over_outflow"] and "N" in it["edges_over_tolerance"], it
        assert "E" not in it["edges_over_both"] and "N" not in it["edges_over_outflow"], it
        why = it["edge_extend_reason"]
        assert why == wf.edge_extension_reason(
            [e for e in it["edges_over_tolerance"] if e not in it["edges_over_outflow"]],
            list(it["edges_over_outflow"]) + list(it["edges_over_both"]),
            1.0, 30.0, 5.0, it["edge_max_depth_ft"]), why
        assert "E deeper than" not in why and "not over 1.0 ft" in why and \
            "N deeper than 1.0 ft" in why, why
        assert _extending(logs) == ["Flood leaves through {}; extending.".format(why)], logs
        md = open(_r.report_md, encoding="utf-8").read()
        assert "E (outflow)" in md and "N (depth)" in md and "E deeper than" not in md, md
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
