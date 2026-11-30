"""The run health card (core/run_health.py, Runner 3.46.0): one pass / warn / fail line from what
the run report already records. Made-up report dicts; no model run."""
from nd_breach_runner.core import run_health as rh
from nd_breach_runner.tests.registry import test


def _rep(**kw):
    r = {"flood_engine": "LISFLOOD-FP (inertial solver)", "flood_engine_short": "LISFLOOD-FP",
         "warnings": [], "lisflood_runs": [{"dem_coverage": 1.0, "spread": {"still_spreading": False},
                                           "stats": {"max_volume_error_pct": 0.01,
                                                     "velocity_written": True}}]}
    r.update(kw)
    return r


def _st(h, name):
    return next((c["status"] for c in h["checks"] if c["name"] == name), None)


@test
def run_health_clean_run_passes():
    h = rh.assess(_rep())
    assert h["status"] == "pass", h
    assert _st(h, "extent") == "pass" and _st(h, "mass balance") == "pass"
    assert rh.card_line(h).startswith("**Run health: PASS**")


@test
def run_health_flags_extent_mass_and_engine():
    h = rh.assess(_rep(cut_off={"reason": "domain-run limit"}, boundary_outflow_pct=80.0))
    assert h["status"] == "fail" and _st(h, "extent") == "fail"
    assert "80%" in rh.card_line(h) and rh.card_line(h).index("extent FAIL") < rh.card_line(h).index("engine")
    h = rh.assess(_rep(extent_is_minimum=True, boundary_outflow_pct=12.0))
    assert h["status"] == "warn" and _st(h, "extent") == "warn"
    runs = [{"stats": {"max_volume_error_pct": 1.6}, "spread": {"still_spreading": True},
             "dem_coverage": 0.9}]
    h = rh.assess(_rep(lisflood_runs=runs))
    assert _st(h, "mass balance") == "fail" and _st(h, "spreading") == "warn"
    assert _st(h, "terrain") == "warn" and h["status"] == "fail"
    h = rh.assess(_rep(flood_engine="Built-in engine (local inertial, numpy; NOT LISFLOOD-FP)"))
    assert _st(h, "engine") == "warn" and h["status"] == "warn"
    h = rh.assess(_rep(warnings=["The simulation duration (48.0 h) is shorter than the breach "
                                 "hydrograph (49.1 h); the rest is not run."]))
    assert _st(h, "duration") == "warn"


@test
def run_health_skips_what_the_report_lacks():
    h = rh.assess({})
    assert h["status"] == "pass" and h["checks"] == [] and rh.card_line(h) == ""
    assert h["flags"] == [] and h["volume_ratio"] is None and h["max_edge_depth_ft"] is None
    assert rh.banner_lines(h) == []
    # a pre-3.111.0 health dict (no flags) still gives its flags
    assert rh.flags_of({"status": "fail", "checks": [
        {"name": "extent", "status": "fail", "text": "cut off"},
        {"name": "engine", "status": "warn", "text": "built-in"}]}) == ["extent"]


def _anuga(ratio=None, edge_ft=0.2, **stats):
    st = dict(stats, max_edge_depth_ft=edge_ft)
    if ratio is not None:
        st["volume_balance"] = {"ratio": ratio, "supplied_m3": 1.0, "in_domain_m3": ratio}
    return [{"buffer_m": 500.0, "stats": st}]


@test
def run_health_v31110_anuga_volume_balance():
    """3.111.0: ANUGA's in-domain / supplied ratio is a health check: fail over 1.02 (DWR-3034's
    1.51x, an edge leak's 4.15x), warn over 1.005, and a fail is a submittal flag."""
    h = rh.assess(_rep(anuga_runs=_anuga(1.001)))
    assert _st(h, "volume balance") == "pass" and h["flags"] == [] and h["status"] == "pass"
    h = rh.assess(_rep(anuga_runs=_anuga(1.01)))
    assert _st(h, "volume balance") == "warn" and h["flags"] == ["volume balance"]
    for r in (1.51, 4.15):
        h = rh.assess(_rep(anuga_runs=_anuga(r)))
        assert _st(h, "volume balance") == "fail" and h["status"] == "fail", h
        assert h["volume_ratio"] == r and "volume balance FAIL" in rh.card_line(h)
        b = rh.banner_lines(h)
        assert b[0].startswith("> **WARNING - NOT RELIABLE FOR A SUBMITTAL")
        assert any("volume balance FAIL: ANUGA ends with {:.3f}x".format(r) in x for x in b), b
    # no volume_balance block: the ratio comes from the raw stats
    h = rh.assess(_rep(anuga_runs=_anuga(None, volume_in_domain_m3=1030.0,
                                         initial_volume_m3=0.0, injected_m3=1000.0)))
    assert abs(h["volume_ratio"] - 1.03) < 1e-9 and _st(h, "volume balance") == "fail"


@test
def run_health_v31110_edge_depth():
    """3.111.0: the deepest water on the model edge (last flood model pass, ANUGA) against the
    edge tolerance (settings edge_tolerance_ft, 1 ft by default) is a warn-level submittal flag."""
    runs = [{"dem_coverage": 1.0, "stats": {"max_volume_error_pct": 0.01},
             "edge_max_depth_ft": {"N": 0.1, "S": 0.4, "E": 0.0, "W": 0.2}}]
    h = rh.assess(_rep(lisflood_runs=runs))
    assert _st(h, "edge depth") == "pass" and h["max_edge_depth_ft"] == 0.4 and h["flags"] == []
    runs[0]["edge_max_depth_ft"]["S"] = 2.5
    h = rh.assess(_rep(lisflood_runs=runs))
    assert _st(h, "edge depth") == "warn" and h["flags"] == ["edge depth"] and h["status"] == "warn"
    b = rh.banner_lines(h)
    assert b[0].startswith("> **CHECK BEFORE ANY SUBMITTAL.**") and "flood model 2.50 ft" in b[-1]
    h = rh.assess(_rep(lisflood_runs=runs, settings={"edge_tolerance_ft": 3.0}))
    assert _st(h, "edge depth") == "pass"
    runs[0]["edge_max_depth_ft"]["S"] = 0.4
    h = rh.assess(_rep(lisflood_runs=runs, anuga_runs=_anuga(1.0, edge_ft=1.7)))
    assert _st(h, "edge depth") == "warn" and "ANUGA 1.70 ft" in rh.card_line(h)
    assert h["max_edge_depth_ft"] == 1.7


@test
def run_health_v31110_report_banner_and_manifest_flag():
    """3.111.0: run_report.md carries the banner under the health card, and the manifest's extra
    block carries run_health (status, flags, volume ratio, edge depth)."""
    from nd_breach_runner.core import workflow
    rep = _rep(anuga_runs=_anuga(1.51), settings={})
    rep["health"] = rh.assess(rep)
    extra = workflow._manifest_extra(rep, {"final_model": "ANUGA"}, [])
    assert extra["run_health"] == {"status": "fail", "flags": ["volume balance"],
                                   "volume_ratio": 1.51, "max_edge_depth_ft": 0.2}
    clean = _rep(settings={})
    clean["health"] = rh.assess(clean)
    assert workflow._manifest_extra(clean, {"final_model": "LISFLOOD-FP"}, [])["run_health"][
        "flags"] == []
    import inspect
    src = inspect.getsource(workflow.render_report)
    assert src.index("run_health.card_line(") < src.index("run_health.banner_lines(") < \
        src.index('"## Result"')
