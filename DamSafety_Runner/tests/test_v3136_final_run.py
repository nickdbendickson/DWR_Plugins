"""3.136.0: the Runner's starting cell is 4 m (Boann ACC everyday), and a "Final run (EAP)"
preset runs Boann FV1 on 4 m cells (a finer cell is kept) from the run tool (FINAL_RUN), the
Runner window (final_run) and the command line (model.final_run). Off, nothing changes."""
import importlib
import sys

from nd_breach_runner.tests.registry import test
from nd_breach_runner.core import lisflood as lf
from nd_breach_runner.core import workflow as wf


@test
def runner_starts_on_4_m_cells():
    assert wf.DEFAULT_CELL_M == 4.0
    pl = importlib.import_module("nd_breach_runner.popup_logic")
    assert pl.DEFAULT_SETTINGS["grid_m"] == 4.0
    assert pl.defaults("rundam", "", "", {})["CELL"] == 4.0
    # a cell the engineer set is kept
    assert pl.defaults("rundam", "", "", {"grid_m": 10.0})["CELL"] == 10.0
    ncli = importlib.import_module("nd_breach_runner.scripts.ndbreach_cli")
    assert ncli.TEMPLATE["model"]["cell_size_m"] == 4.0
    opts = type("O", (), {"lisflood": sys.executable})()
    assert ncli.build_settings(ncli.Config({"model": {}}, ""), opts,
                               need_models=False).cell_size_m == 4.0


@test
def final_run_preset_is_boann_fv1_on_4_m_cells():
    st = wf.apply_final_run(wf.RunSettings(cell_size_m=10.0, lisflood_exe=lf.GPU_EXE))
    assert st.lisflood_exe == lf.GPU_FV_EXE and st.cell_size_m == 4.0
    assert st.planning_cell_m == 30.0 and st.steep_fv1 is False
    assert st.as_dict()["final_run"] is True
    # a finer cell is kept
    st2 = wf.apply_final_run(wf.RunSettings(cell_size_m=2.0))
    assert st2.cell_size_m == 2.0 and st2.lisflood_exe == lf.GPU_FV_EXE
    # off: the report says nothing new
    assert "final_run" not in wf.RunSettings().as_dict()


@test
def final_run_reaches_the_run_from_the_window_and_the_command_line():
    pl = importlib.import_module("nd_breach_runner.popup_logic")
    assert "FINAL_RUN" not in pl.defaults("rundam", "", "", {})
    assert pl.defaults("rundam", "", "", {"final_run": True})["FINAL_RUN"] is True
    ncli = importlib.import_module("nd_breach_runner.scripts.ndbreach_cli")
    assert ncli.MODEL_KEYS["final_run"] == ("final_run", ("bool",))
    opts = type("O", (), {"lisflood": sys.executable})()
    st = ncli.build_settings(ncli.Config({"model": {"final_run": True, "cell_size_m": 10.0}}, ""),
                             opts, need_models=False)
    assert st.lisflood_exe == lf.GPU_FV_EXE and st.cell_size_m == 4.0 and st.final_run is True
    off = ncli.build_settings(ncli.Config({"model": {"final_run": False}}, ""), opts,
                              need_models=False)
    assert off.final_run is False and off.lisflood_exe != lf.GPU_FV_EXE
    assert "final_run" not in wf.key_settings(st)
    assert "final_run" not in off.as_dict()
