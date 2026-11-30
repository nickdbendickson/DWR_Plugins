"""3.106.0: an ACC-family run whose main flow path runs at a high Froude number is flagged.

ACC (local inertial) leaves out momentum advection. At Soukup Dam (2 m lidar ravine) it held 17 %
less water in the ravine than FV1, DG2 and FV2, which agree to about 1 %, and arrived 1-4 h early on
the plain. lisflood.fast_flow_check looks at the 2 % of wet cells with the largest peak unit
discharge and flags the run when more than a quarter of them peak at Froude 0.8 or more."""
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
