"""3.112.0: a Boann ACC run the fast-flow check flags is run again with Boann FV1 (opt-in).

ACC (local inertial) leaves out momentum advection, so in a steep, winding reach it holds too
little water and the flood arrives early downstream (Runner 3.106.0 warns). At Soukup Dam the
whole-domain 24 h run with Boann FV1 on 4 m cells matched FV1 on 2 m cells within 0.01 h over the
first 5 mi and ran 0.1-0.7 h early on the plain, where the ACC family was 4-7 h early at 9-10 mi,
in 61 min against 914. With RunSettings.steep_fv1 on (CLI model.steep_fv1, NDBREACH_STEEP_FV1),
run_dam repeats a flagged Boann ACC / sub-grid local-inertial run with Boann FV1 on 4 m cells,
starting on the first run's domain and clock, and that run is the record."""
import json
import os
import tempfile

from nd_breach_runner.tests.registry import test
from nd_breach_runner.core import lisflood as lf
from nd_breach_runner.core import workflow as wf


class _Res:
    def __init__(self, folder, st, area, flagged):
        self.folder = folder
        self.summary = {"flooded_acres_over_arrival_depth": area}
        self.warnings = []
        md = os.path.join(folder, wf.MODEL_FOLDER)
        os.makedirs(md, exist_ok=True)
        self.report_json = os.path.join(md, "run_report.json")
        self.report_md = os.path.join(md, "run_report.md")
        rep = {"summary": dict(self.summary), "warnings": [],
               "settings": {"cell_size_m": st.cell_size_m}}
        if flagged is not None:
            rep["acc_fast_flow"] = {"share": 0.62, "cells": 400, "median_froude": 0.93,
                                    "flagged": flagged}
        with open(self.report_json, "w") as f:
            json.dump(rep, f)
        self.final_si = None
        self.plan = {"inflow_xy": (11.0, 7.0), "path": [(0.0, 0.0), (10.0, 0.0)],
                     "direction": (1.0, 0.0), "bounds": (-2.0, -6.0, 1002.0, 1006.0),
                     "sim_time": 7200.0}


def _fake_runs(flagged, fail_fv1=False):
    calls = []

    def once(dam, dam_xy, st, terrain_src, writer, out_folder, inflow_xy=None, progress=None,
             log=None, cancel=None):
        fv1 = lf.is_gpu_fv(st.lisflood_exe)
        calls.append({"exe": st.lisflood_exe, "cell": st.cell_size_m, "seed": st.seed_plan,
                      "resume": st.resume, "dam_xy": dam_xy, "inflow": inflow_xy,
                      "st": st, "folder": out_folder})
        if fv1 and fail_fv1:
            raise RuntimeError("no GPU memory")
        # the fast-flow check runs for the ACC family only (workflow, 3.106.0)
        return _Res(out_folder, st, 520.0 if fv1 else 410.0, None if fv1 else flagged)
    return once, calls


def _run(st, once, out=None, inflow=None):
    out = out or tempfile.mkdtemp()
    real = wf._run_dam_once
    wf._run_dam_once = once
    try:
        return wf.run_dam(None, (3.0, 4.0), st, None, None, out, inflow), out
    finally:
        wf._run_dam_once = real


@test
def v31120_is_off_by_default_and_out_of_the_run_key():
    st = wf.RunSettings()
    assert st.steep_fv1 is False and st.steep_fv1_cell_m == 4.0 == lf.STEEP_FV1_CELL_M
    assert st.seed_plan is None
    for k in ("steep_fv1", "steep_fv1_cell_m", "seed_plan"):
        assert k not in st.as_dict(), k                 # a default run's report is unchanged
    on = wf.RunSettings(steep_fv1=True, steep_fv1_cell_m=5.0)
    assert on.as_dict()["steep_fv1"] is True and on.as_dict()["steep_fv1_cell_m"] == 5.0
    assert wf.key_settings(on) == wf.key_settings(st)   # the switch never changes one run
    import nd_breach_runner.scripts.ndbreach_cli as cli
    assert cli.MODEL_KEYS["steep_fv1"] == ("steep_fv1", ("bool",))
    assert cli.MODEL_KEYS["steep_fv1_cell_m"][0] == "steep_fv1_cell_m"
    old = os.environ.get("NDBREACH_STEEP_FV1")
    try:
        os.environ["NDBREACH_STEEP_FV1"] = "on"
        assert wf.RunSettings().steep_fv1 is True
        os.environ["NDBREACH_STEEP_FV1"] = "off"
        assert wf.RunSettings().steep_fv1 is False
    finally:
        if old is None:
            os.environ.pop("NDBREACH_STEEP_FV1", None)
        else:
            os.environ["NDBREACH_STEEP_FV1"] = old


@test
def v31120_only_boann_acc_engines_are_sent_to_fv1():
    assert lf.steep_fv1_engine(lf.GPU_EXE) == lf.GPU_FV_EXE
    assert lf.steep_fv1_engine(lf.GPU_SUBLI_EXE) == lf.GPU_FV_EXE
    for exe in (lf.BUILTIN_EXE, lf.GPU_FV_EXE, lf.GPU_FV2_EXE, lf.GPU_DG2_EXE, lf.GPU_SGC_EXE,
                lf.GPU_SUBFV_EXE, "/usr/local/bin/lisflood", "", None):
        assert lf.steep_fv1_engine(exe) is None, exe
    ok = wf.RunSettings(steep_fv1=True, lisflood_exe=lf.GPU_SUBLI_EXE)
    assert wf.steep_fv1_wanted(ok)
    assert not wf.steep_fv1_wanted(wf.RunSettings(lisflood_exe=lf.GPU_SUBLI_EXE))      # off
    for kw in ({"fixed_plan": {"x": 1}}, {"seed_plan": {"bounds": (0, 0, 1, 1), "sim_time": 1}},
               {"lisflood_sgc": True}, {"lisflood_solver": lf.SOLVER_FV2},
               {"lisflood_exe": lf.BUILTIN_EXE}):
        st = wf.RunSettings(**dict({"steep_fv1": True, "lisflood_exe": lf.GPU_EXE}, **kw))
        assert not wf.steep_fv1_wanted(st), kw
    msg = lf.fast_flow_warning({"share": 0.6, "cells": 100, "median_froude": 0.9,
                                "flagged": True})
    assert "FV1 (gpu-fv) on a 4 m cell" in msg and "steep_fv1" in msg, msg


@test
def v31120_flagged_run_is_repeated_with_fv1_at_4_m_for_the_record():
    once, calls = _fake_runs(True)
    st = wf.RunSettings(steep_fv1=True, cell_size_m=2.0, lisflood_exe=lf.GPU_SUBLI_EXE)
    st.user_cfl, st.user_theta, st.user_subgrid_r = 0.5, 0.8, 2
    st.user_source_cfl, st.lisflood_rate, st.resume = True, 123.0, False
    res, out = _run(st, once, inflow=(9.0, 9.0))
    assert [lf.is_gpu_fv(c["exe"]) for c in calls] == [False, True]
    a, f = calls
    assert f["cell"] == 4.0 and f["folder"] == out and f["resume"] is False
    assert f["dam_xy"] == a["dam_xy"] == (3.0, 4.0) and f["inflow"] == a["inflow"] == (9.0, 9.0)
    # it starts on the first run's domain and clock, and is free to grow them (no fixed plan)
    assert f["seed"] == {"bounds": (-2.0, -6.0, 1002.0, 1006.0), "sim_time": 7200.0}
    s2 = f["st"]
    assert s2.fixed_plan is None and s2.steep_fv1 is False and s2.grid_refine is False
    assert (s2.user_cfl, s2.user_theta, s2.user_subgrid_r) == (None, None, None)   # ACC knobs
    assert s2.user_source_cfl is False and s2.lisflood_rate is None
    assert s2.as_dict()["seed_plan"]["sim_time"] == 7200.0
    assert wf.key_settings(s2) != wf.key_settings(st)        # its own checkpoint
    # the caller's settings are untouched
    assert st.lisflood_exe == lf.GPU_SUBLI_EXE and st.cell_size_m == 2.0 and st.user_cfl == 0.5
    assert st.seed_plan is None and st.steep_fv1 is True
    rep = json.load(open(res.report_json))
    e = rep["steep_fv1"]
    assert e["first_cell_m"] == 2.0 and e["record_cell_m"] == 4.0
    assert e["first_engine"] == "Boann sub-grid local inertial"
    assert e["record_engine"] == "Boann FV1"
    assert e["trigger"]["share"] == 0.62 and e["first_report"] == "acc_2m_run_report.json"
    assert e["first_flooded_acres_over_arrival_depth"] == 410.0
    assert e["record_flooded_acres_over_arrival_depth"] == 520.0
    first = json.load(open(os.path.join(out, wf.MODEL_FOLDER, "acc_2m_run_report.json")))
    assert first["acc_fast_flow"]["flagged"] is True         # the first run's report is kept
    w = [x for x in rep["warnings"] if "FV1 used automatically" in x]
    assert len(w) == 1 and "62 %" in w[0] and "4 m cells" in w[0] and "520 ac" in w[0], w
    assert w[0] in res.warnings and "FV1" in rep["summary"]["steep_fv1"]
    assert os.path.isfile(os.path.join(out, wf.MODEL_FOLDER, wf.STEEP_FV1_MARKER))


@test
def v31120_a_coarser_run_keeps_its_own_cell():
    once, calls = _fake_runs(True)
    st = wf.RunSettings(steep_fv1=True, cell_size_m=10.0, lisflood_exe=lf.GPU_EXE,
                        grid_refine=False)
    res, _out = _run(st, once)
    assert [c["cell"] for c in calls] == [10.0, 10.0] and lf.is_gpu_fv(calls[1]["exe"])
    e = json.load(open(res.report_json))["steep_fv1"]
    assert e["record_cell_m"] == 10.0 and e["first_engine"] == "Boann ACC"
    once, calls = _fake_runs(True)
    st = wf.RunSettings(steep_fv1=True, steep_fv1_cell_m=6.0, cell_size_m=2.0,
                        lisflood_exe=lf.GPU_EXE)
    _run(st, once)
    assert [c["cell"] for c in calls] == [2.0, 6.0]


@test
def v31120_unflagged_off_and_other_engines_run_once():
    for kw, flagged in (({"steep_fv1": True, "lisflood_exe": lf.GPU_EXE}, False),
                        ({"steep_fv1": True, "lisflood_exe": lf.GPU_EXE}, None),
                        ({"steep_fv1": False, "lisflood_exe": lf.GPU_EXE}, True),
                        ({"steep_fv1": True, "lisflood_exe": lf.BUILTIN_EXE}, True),
                        ({"steep_fv1": True, "lisflood_exe": lf.GPU_SGC_EXE}, True),
                        ({"steep_fv1": True, "lisflood_exe": lf.GPU_EXE,
                          "fixed_plan": {"x": 1}}, True)):
        once, calls = _fake_runs(flagged)
        res, out = _run(wf.RunSettings(cell_size_m=2.0, **kw), once)
        assert len(calls) == 1, (kw, flagged)
        assert "steep_fv1" not in json.load(open(res.report_json)), kw
        assert not os.path.exists(os.path.join(out, wf.MODEL_FOLDER, wf.STEEP_FV1_MARKER))


@test
def v31120_a_failed_fv1_run_leaves_the_first_run_as_the_record():
    once, calls = _fake_runs(True, fail_fv1=True)
    st = wf.RunSettings(steep_fv1=True, cell_size_m=2.0, lisflood_exe=lf.GPU_EXE)
    res, out = _run(st, once)
    assert len(calls) == 2
    rep = json.load(open(res.report_json))
    assert rep["steep_fv1"]["error"] == "RuntimeError: no GPU memory"
    assert rep["acc_fast_flow"]["flagged"] is True and "steep_fv1" not in rep["summary"]
    w = [x for x in rep["warnings"] if "stands as the record" in x]
    assert len(w) == 1 and "no GPU memory" in w[0] and "4 m cells" in w[0], rep["warnings"]
    assert not os.path.exists(os.path.join(out, wf.MODEL_FOLDER, wf.STEEP_FV1_MARKER))

    def cancelled(*a, **k):
        if lf.is_gpu_fv(a[2].lisflood_exe):
            raise lf.Cancelled("cancelled")
        return once(*a, **k)
    try:
        _run(wf.RunSettings(steep_fv1=True, cell_size_m=2.0, lisflood_exe=lf.GPU_EXE),
             cancelled)
        raise AssertionError("a cancel must stop the run")
    except lf.Cancelled:
        pass


@test
def v31120_a_resumed_run_goes_on_with_the_fv1_run():
    once, calls = _fake_runs(True)
    st = wf.RunSettings(steep_fv1=True, cell_size_m=2.0, lisflood_exe=lf.GPU_EXE)
    _res, out = _run(st, once)
    assert len(calls) == 2
    # resume: the FV1 run alone, from its checkpoint, with the same record entry
    once, calls = _fake_runs(True)
    st = wf.RunSettings(steep_fv1=True, cell_size_m=2.0, lisflood_exe=lf.GPU_EXE, resume=True)
    res, _ = _run(st, once, out=out)
    assert len(calls) == 1 and lf.is_gpu_fv(calls[0]["exe"]) and calls[0]["resume"] is True
    assert calls[0]["cell"] == 4.0 and calls[0]["seed"]["sim_time"] == 7200.0
    rep = json.load(open(res.report_json))
    assert rep["steep_fv1"]["first_cell_m"] == 2.0
    assert sum("FV1 used automatically" in x for x in rep["warnings"]) == 1
    # other settings (a different run), or no resume: the ACC run first, as usual
    for kw in ({"resume": True, "manning_n": 0.07}, {"resume": False}):
        once, calls = _fake_runs(True)
        st = wf.RunSettings(steep_fv1=True, cell_size_m=2.0, lisflood_exe=lf.GPU_EXE, **kw)
        _run(st, once, out=out)
        assert [lf.is_gpu_fv(c["exe"]) for c in calls] == [False, True], kw


@test
def v31120_the_multi_run_tools_keep_their_own_engine():
    import inspect
    from nd_breach_runner.core import nested, probabilistic, selftest, sensitivity
    for mod in (nested, probabilistic, sensitivity, selftest):
        assert "steep_fv1" in inspect.getsource(mod), mod.__name__


