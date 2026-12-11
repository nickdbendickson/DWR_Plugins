"""3.159.0: opt-in HEC-RAS Advanced Convergence (2D) in the HEC-RAS export.

The setting lives in core/hecras_solver (adv_conv, adv_ws_max_tol, adv_ws_rms_tol,
adv_stall_tol, ras_target: option, then NDBREACH_HECRAS_*, then default); the four plan lines are
written by core/hecras_model.adv_conv_lines() into both 'UNET D2' blocks, after 'UNET D2 Max
Iterations' and before 'UNET D2 Equation'. Off (the default) writes nothing: the plan is
byte-identical to 3.157.0.

Synthetic data only (test_hecras_p0's valley); runs in the Runner suite (run_tests.py)."""
import os
import re
import shutil
import tempfile

from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.core import hecras_solver as hs
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests import test_hecras_p0 as p0

ADV_KEYS = ("UNET D2 Advanced Convergence", "UNET D2 WS Max Tol", "UNET D2 WS RMS Tol",
            "UNET D2 WS Stall Tol")
ON = {"solver": {"adv_conv": True}}


def _raises(fn, *a, **k):
    try:
        fn(*a, **k)
    except hs.SolverSettingError as e:
        return str(e)
    raise AssertionError("no SolverSettingError")


def _plan_lines(path):
    with open(path, encoding="ascii", newline="") as f:
        t = f.read()
    assert "\r\n" in t
    return t.replace("\r", "").split("\n")


def _d2_blocks(lines):
    """The 'UNET D2 Max Iterations' .. 'UNET D2 Equation' stretch of each D2 block."""
    out, i = [], 0
    while i < len(lines):
        if lines[i].startswith("UNET D2 Max Iterations="):
            j = i
            while not lines[j].startswith("UNET D2 Equation="):
                j += 1
            out.append(lines[i:j + 1])
            i = j
        i += 1
    return out


@test
def hecras_adv_conv_settings_default_off_env_option_and_bad_values():
    s = hs.settings({}, environ={})
    assert s["adv_conv"] is False and s["adv_ws_max_tol"] == 0.15
    assert s["adv_ws_rms_tol"] == 0.002 and s["adv_stall_tol"] == 1.0 and s["ras_target"] == "6.6"
    assert {k: s[k] for k in hs.DEFAULTS} == hs.DEFAULTS
    assert hs.ENV["adv_conv"] == "NDBREACH_HECRAS_ADV_CONV"
    assert hs.ENV["ras_target"] == "NDBREACH_HECRAS_RAS_TARGET"
    assert hs.changed(s) == [(k, hs.OLD[k], s[k]) for k in hs.DEFAULTS if hs.OLD[k] != s[k]]
    assert not [k for k, _, _ in hs.changed(s) if k.startswith("adv_") or k == "ras_target"]
    # environment, then the build option over it
    env = {"NDBREACH_HECRAS_ADV_CONV": "on", "NDBREACH_HECRAS_ADV_WS_MAX_TOL": "0.2",
           "NDBREACH_HECRAS_ADV_WS_RMS_TOL": "0.004", "NDBREACH_HECRAS_ADV_STALL_TOL": "2",
           "NDBREACH_HECRAS_RAS_TARGET": "7.0"}
    s = hs.settings({}, environ=env)
    assert (s["adv_conv"], s["adv_ws_max_tol"], s["adv_ws_rms_tol"], s["adv_stall_tol"],
            s["ras_target"]) == (True, 0.2, 0.004, 2.0, "7.0")
    assert {s["_source"][k] for k in ("adv_conv", "adv_ws_max_tol", "ras_target")} == {"env"}
    s = hs.settings({"solver": {"adv_conv": False, "adv_ws_max_tol": 0.3}}, environ=env)
    assert s["adv_conv"] is False and s["adv_ws_max_tol"] == 0.3
    assert s["_source"]["adv_conv"] == "option" and s["_source"]["adv_ws_rms_tol"] == "env"
    # ras_target takes 7.0.2 / 6.6 / a number
    assert hs.settings({"solver": {"ras_target": "7.0.2"}}, environ={})["ras_target"] == "7.0"
    assert hs.settings({"solver": {"ras_target": 6.6}}, environ={})["ras_target"] == "6.6"
    # on at 6.6 and 7.0 is fine
    assert hs.settings({"solver": {"adv_conv": True, "ras_target": "6.6"}}, environ={})["adv_conv"]
    assert hs.settings({"solver": {"adv_conv": True, "ras_target": "7.0"}}, environ={})["adv_conv"]
    # bad values name the variable
    for env_, word in (({"NDBREACH_HECRAS_ADV_CONV": "maybe"}, "ADV_CONV"),
                       ({"NDBREACH_HECRAS_ADV_WS_MAX_TOL": "0"}, "ADV_WS_MAX_TOL"),
                       ({"NDBREACH_HECRAS_ADV_WS_MAX_TOL": "5"}, "ADV_WS_MAX_TOL"),
                       ({"NDBREACH_HECRAS_ADV_WS_MAX_TOL": "x"}, "ADV_WS_MAX_TOL"),
                       ({"NDBREACH_HECRAS_ADV_WS_RMS_TOL": "0"}, "ADV_WS_RMS_TOL"),
                       ({"NDBREACH_HECRAS_ADV_WS_RMS_TOL": "0.9"}, "ADV_WS_RMS_TOL"),
                       ({"NDBREACH_HECRAS_ADV_STALL_TOL": "0"}, "ADV_STALL_TOL"),
                       ({"NDBREACH_HECRAS_ADV_STALL_TOL": "101"}, "ADV_STALL_TOL"),
                       ({"NDBREACH_HECRAS_RAS_TARGET": "six"}, "RAS_TARGET"),
                       ({"NDBREACH_HECRAS_RAS_TARGET": "6"}, "RAS_TARGET"),
                       ({"NDBREACH_HECRAS_RAS_TARGET": "12.0"}, "RAS_TARGET")):
        assert word in _raises(hs.settings, {}, environ=env_), env_
    # RMS must stay under the max tolerance (only checked when the option is on)
    pair = {"NDBREACH_HECRAS_ADV_WS_MAX_TOL": "0.05", "NDBREACH_HECRAS_ADV_WS_RMS_TOL": "0.05"}
    assert hs.settings({}, environ=pair)["adv_conv"] is False
    assert "ADV_WS_RMS_TOL" in _raises(hs.settings, {"solver": {"adv_conv": True}}, environ=pair)


@test
def hecras_adv_conv_refused_below_ras_6_6():
    for tgt in ("6.5", "6.0", "5.0", "4.2"):
        msg = _raises(hs.settings, {"solver": {"adv_conv": True, "ras_target": tgt}}, environ={})
        assert "6.6" in msg and "ADV_CONV" in msg and "RAS_TARGET" in msg, msg
    msg = _raises(hs.settings, {}, environ={"NDBREACH_HECRAS_ADV_CONV": "1",
                                            "NDBREACH_HECRAS_RAS_TARGET": "6.1"})
    assert "6.6" in msg, msg
    # off below 6.6 is fine: nothing is written
    s = hs.settings({"solver": {"adv_conv": False, "ras_target": "6.0"}}, environ={})
    assert s["adv_conv"] is False and s["ras_target"] == "6.0"


class _M:
    """The attributes _d2_block reads."""
    tolerances = dict(hm.TOLERANCES["default"])
    ic_time_hr = 0.5
    ic_ramp_frac = 0.5
    d2_cores = 4


@test
def hecras_adv_conv_d2_block_off_is_unchanged_and_on_inserts_four_lines_in_order():
    m = _M()
    off = hm._d2_block(m, 1)
    assert not [x for x in off if x.startswith(ADV_KEYS)]
    assert hm.adv_conv_lines(m) == []
    m.adv_conv = None
    assert hm._d2_block(m, 1) == off
    m.adv_conv = {"ws_max_tol": 0.15, "ws_rms_tol": 0.002, "stall_tol": 1.0}
    on = hm._d2_block(m, 1)
    k = [i for i, x in enumerate(on) if x.startswith("UNET D2 Max Iterations=")][0]
    assert on[k + 1:k + 5] == ["UNET D2 Advanced Convergence=" + hm.ADV_CONV_ON,
                               "UNET D2 WS Max Tol=0.15", "UNET D2 WS RMS Tol=0.002",
                               "UNET D2 WS Stall Tol=1"]
    assert on[k + 5].startswith("UNET D2 Equation=")
    assert on[:k + 1] == off[:k + 1] and on[k + 5:] == off[k + 1:]      # nothing else moves
    # the one constant that sets the value for 'ticked'
    assert hm.ADV_CONV_ON == "-1"
    assert on[k + 1].count("=") == 1 and hm.ADV_CONV_ON in on[k + 1]


def _build(d, options):
    out = os.path.join(d, "model")
    r = hm.build_model(d, out_folder=out, options=options)
    return r, os.path.join(out, r["model"].name + ".p01")


@test
def hecras_adv_conv_plan_default_is_byte_identical_and_on_writes_both_d2_blocks():
    if p0._skip():
        return
    d = tempfile.mkdtemp()
    try:
        p0._run(d)
        r0, p_off = _build(d, {})
        off = open(p_off, "rb").read()
        assert not any(k.encode() in off for k in ADV_KEYS)
        assert r0["model"].adv_conv is None
        assert "Advanced Convergence" not in open(
            os.path.join(d, "model", "README_HECRAS.md"), encoding="utf-8").read()
        # an explicit off (and a ras_target below 6.6 with it off) is the same bytes
        _, p_off2 = _build(d, {"solver": {"adv_conv": False, "ras_target": "6.0"}})
        assert open(p_off2, "rb").read() == off
        # on: the same plan plus exactly the 4 lines in each of the 2 D2 blocks
        r1, p_on = _build(d, ON)
        assert r1["model"].adv_conv == {"ws_max_tol": 0.15, "ws_rms_tol": 0.002,
                                        "stall_tol": 1.0}
        lines = _plan_lines(p_on)
        blocks = _d2_blocks(lines)
        assert len(blocks) == 2, blocks
        for b in blocks:
            assert [x.split("=")[0] for x in b] == ["UNET D2 Max Iterations"] + list(ADV_KEYS) + \
                ["UNET D2 Equation"], b
            assert b[1] == "UNET D2 Advanced Convergence=" + hm.ADV_CONV_ON
            assert b[2:5] == ["UNET D2 WS Max Tol=0.15", "UNET D2 WS RMS Tol=0.002",
                              "UNET D2 WS Stall Tol=1"]
        stripped = [x for x in lines if not x.startswith(ADV_KEYS)]
        assert "\r\n".join(stripped).encode("ascii") == off, "the plan moved besides the 8 lines"
        # other files do not move
        for ext in (".g01", ".u01", ".prj"):
            a = open(os.path.join(d, "model", r0["model"].name + ext), "rb").read()
            b = open(os.path.join(d, "model", r1["model"].name + ext), "rb").read()
            assert a == b, ext
        # the written keywords are HEC's own (6.6 example projects)
        assert p0.unknown_keywords(p_on) == set(), p0.unknown_keywords(p_on)
        # custom tolerances reach the plan
        _, p_c = _build(d, {"solver": {"adv_conv": True, "adv_ws_max_tol": 0.25,
                                       "adv_ws_rms_tol": 0.004, "adv_stall_tol": 2.5}})
        assert [b[2:5] for b in _d2_blocks(_plan_lines(p_c))] == \
            [["UNET D2 WS Max Tol=0.25", "UNET D2 WS RMS Tol=0.004",
              "UNET D2 WS Stall Tol=2.5"]] * 2
        # the package README names it, with the verified HEC-RAS on-value
        txt = open(os.path.join(d, "model", "README_HECRAS.md"), encoding="utf-8").read()
        assert "Advanced Convergence (3.159.0)" in txt and "matches a plan HEC-RAS saved" in txt
        # the record keeps the settings
        assert r1["info"]["solver"]["settings"]["adv_conv"] is True
    finally:
        shutil.rmtree(d)


@test
def hecras_adv_conv_bad_settings_stop_the_build_before_any_file():
    if p0._skip():
        return
    d = tempfile.mkdtemp()
    try:
        p0._run(d)
        out = os.path.join(d, "model")
        for opt in ({"adv_conv": True, "ras_target": "6.1"},
                    {"adv_conv": True, "adv_ws_rms_tol": 0.3, "adv_ws_max_tol": 0.2},
                    {"adv_stall_tol": 500}):
            try:
                hm.build_model(d, out_folder=out, options={"solver": opt})
            except (hs.SolverSettingError, hm.HecRasModelError) as e:
                assert "NDBREACH_HECRAS_" in str(e), e
                assert not [f for f in (os.listdir(out) if os.path.isdir(out) else [])
                            if f.endswith(".p01")], "a plan was written"
            else:
                raise AssertionError("no error for {}".format(opt))
    finally:
        shutil.rmtree(d)
