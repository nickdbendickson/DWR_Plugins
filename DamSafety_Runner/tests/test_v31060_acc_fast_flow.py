"""3.106.0: an ACC-family run whose main flow path runs at a high Froude number is flagged.

ACC (local inertial) leaves out momentum advection. At Soukup Dam (2 m lidar ravine) it held 17 %
less water in the ravine than FV1, DG2 and FV2, which agree to about 1 %, and arrived 1-4 h early on
the plain. lisflood.fast_flow_check looks at the 2 % of wet cells with the largest peak unit
discharge and flags the run when more than a quarter of them peak at Froude 0.8 or more."""
import shutil
import tempfile

import numpy as np

from nd_breach_runner.tests.registry import test
from nd_breach_runner.core import lisflood as lf


def _valley(froude, ny=200, nx=400, channel=12):
    """A wide shallow floodplain with a deep channel down the middle running at `froude`."""
    h = np.full((ny, nx), 0.4)
    v = np.full((ny, nx), 0.3)
    c0 = ny // 2 - channel // 2
    h[c0:c0 + channel, :] = 2.0
    v[c0:c0 + channel, :] = froude * np.sqrt(9.81 * 2.0)
    return h, v


@test
def v31060_fast_channel_is_flagged():
    h, v = _valley(1.0)
    ff = lf.fast_flow_check(h, v)
    assert ff is not None and ff["flagged"], ff
    assert ff["share"] == 1.0 and abs(ff["median_froude"] - 1.0) < 0.01, ff
    msg = lf.fast_flow_warning(ff)
    assert "FV1" in msg and "arrive" in msg and "100 %" in msg, msg
    # over 10 m ACC piles water up instead (Boann 18.0.0), and the depth class is not close
    assert "reaches under 10 m deep it holds too little" in msg and "not where it is deeper" in msg, msg


@test
def v31060_calm_channel_is_not_flagged():
    h, v = _valley(0.5)
    ff = lf.fast_flow_check(h, v)
    assert ff is not None and not ff["flagged"] and ff["share"] == 0.0, ff


@test
def v31060_threshold_is_a_share_of_the_main_flow_path():
    h, v = _valley(0.5, channel=4)                         # the channel is exactly the top 2 %
    top = np.argwhere(h == 2.0)
    fast = top[: int(0.4 * len(top))]                      # 40 % of the channel runs fast
    v[fast[:, 0], fast[:, 1]] = 0.9 * np.sqrt(9.81 * 2.0)
    ff = lf.fast_flow_check(h, v)
    assert ff["flagged"] and 0.3 < ff["share"] < 0.5, ff
    v[fast[:, 0], fast[:, 1]] = 0.5 * np.sqrt(9.81 * 2.0)
    fast = top[: int(0.1 * len(top))]                      # 10 %: not flagged
    v[fast[:, 0], fast[:, 1]] = 0.9 * np.sqrt(9.81 * 2.0)
    assert not lf.fast_flow_check(h, v)["flagged"]


@test
def v31060_too_little_water_or_nodata_is_not_judged():
    h = np.zeros((50, 50))
    h[:5, :5] = 2.0
    v = np.full_like(h, 5.0)
    assert lf.fast_flow_check(h, v) is None
    h, v = _valley(1.0)
    h[:, :200] = np.nan                                    # NoData is ignored, not counted
    v[:, 300:] = np.nan
    ff = lf.fast_flow_check(h, v)
    assert ff is not None and ff["flagged"] and ff["cells"] >= lf.FAST_FLOW_MIN_CELLS, ff


@test
def v31060_workflow_flags_acc_family_runs_only():
    """The check is wired after the final LISFLOOD/Boann pass, for the ACC solver and not for a
    shock-capturing engine (FV1, FV2, DG2, sub-grid FV) or ANUGA."""
    import inspect
    from nd_breach_runner.core import workflow
    src = inspect.getsource(workflow)
    i = src.index("lfmod.fast_flow_check(")
    guard = src[src.rfind("if (not no_velocity", 0, i):i]
    assert "final_env is lf_env" in guard and "SOLVER_ACC" in guard and "is_gpu_shock" in guard, guard
    assert 'report["acc_fast_flow"]' in src[i:i + 600]


def _deep_lines(exe, depth_m, study=None, **kw):
    """The deep water lines in the warnings and the log of a whole run_dam (or study) whose flood is
    stubbed."""
    from nd_breach_runner.core import breach as br, workflow as wf
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer

    def read(wd, dem, st, hydrograph, name="run"):
        X, Y = np.meshgrid(dem.x_centers(), dem.y_centers())
        d = np.where((X > 0) & (X < 1000) & (np.abs(Y) < 300), 0.5, np.nan)
        d[(X > 400) & (X < 500) & (np.abs(Y) < 50)] = depth_m
        wet = np.isfinite(d)
        return lf.Envelopes(*(dem.like(a, np.nan) for a in (
            d, np.where(wet, 1.2, np.nan), np.where(wet, 0.5, np.nan), np.where(wet, dem.data + d, np.nan))),
            {"max_volume_error_pct": 0.0, "peak_inflow_cfs": 1000.0}, [], {})

    dam = br.DamData(dam_id="DEEP", dam_height_ft=25.0, storage_top_acft=5.0, top_of_dam_ft=1850.0,
                     surface_area_top_ac=2.0, crest_width_ft=12, us_slope_h=3, ds_slope_h=3)
    st = wf.RunSettings(breach_method=br.METHOD_TR60, cell_size_m=20.0, initial_length_mi=1.0,
                        half_width_mi=0.3, max_iterations=1, lisflood_exe=exe, threads=1)
    log, folder = [], tempfile.mkdtemp(prefix="deepacc_")
    old = lf.run, lf.read_results
    lf.run, lf.read_results = (lambda *a, **k: 60.0), read
    try:
        res = (study or wf.run_dam)(dam, (0.0, 0.0), st, SyntheticTerrain(), npy_writer, folder,
                                    log=log.append, **kw)
    finally:
        lf.run, lf.read_results = old
        shutil.rmtree(folder, ignore_errors=True)
    return [w for w in res.warnings if "Deep water check" in w], [m for m in log if "Deep water check" in m]


@test
def v31060_boann_acc_over_10_m_deep_is_told_to_check_with_fv1():
    """Boann 18.0.0 dropped ACC's 10 m limit, so its false front piles grow; Boann's own warning
    never reaches the Runner."""
    for exe in (lf.GPU_EXE, lf.GPU_ACCQ_EXE, lf.GPU_SUBLI_EXE):
        w, log = _deep_lines(exe, 12.0)
        assert len(w) == 1 and log == w and "39 ft (12.0 m)" in w[0] and "Boann FV1" in w[0], (exe, w, log)
    for exe, deep in ((lf.GPU_EXE, 9.0), (lf.GPU_FV_EXE, 12.0), (lf.BUILTIN_EXE, 12.0)):
        assert _deep_lines(exe, deep) == ([], []), (exe, deep)


@test
def v31060_studies_repeat_the_base_runs_deep_water_line():
    from nd_breach_runner.core import probabilistic as pm, sensitivity as sens
    for study, kw in ((sens.run_sensitivity, {"cell_check": False}), (pm.run_probabilistic, {"n": 5})):
        w, _ = _deep_lines(lf.GPU_EXE, 12.0, study, **kw)
        assert len(w) == 1 and w[0].startswith("base run: Deep water check"), (study, w)
