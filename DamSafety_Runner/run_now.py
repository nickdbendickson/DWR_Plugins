"""3.168.0: run 'Run breach model for one dam' in the background, straight from the wizard.

The wizard used to end by opening the tool's own dialog with about 150 parameters, where the
user had to find Run again. Now its last button is "Run now": the run goes to the QGIS task
manager (the bar at the bottom of the QGIS window shows it), the results are added to the map
when it ends, and a message offers the results panel and Classify. "Open the full tool"
stays on the review page for the options the wizard does not ask.
"""
import os
import traceback

from . import popup_logic as pl
from . import wizard_logic as wl

TITLE = "DamSafety Runner"
_RUNNING = []          # the task, its context and feedback: Qt must not delete them early


def _log(msg):
    try:
        from qgis.core import QgsMessageLog
        QgsMessageLog.logMessage(str(msg), TITLE)
    except Exception:                                            # noqa - no QGIS (tests)
        pass


def dam_folder_of(params):
    """<Dams folder>/<Dam ID> of the tool's parameters ('' when either is missing)."""
    return pl.dam_folder(params.get("DAMS_FOLDER") or "", params.get("DAM_ID") or "")


def _plugin(names):
    try:
        from qgis.utils import plugins
    except Exception:                                            # noqa
        return None
    for name in names:
        plug = plugins.get(name)
        if plug is not None:
            return plug
    return None


def open_results_panel(folder):
    """The Runner's results panel next to the map, on the dam folder."""
    plug = _plugin(("DamSafety_Runner", "nd_breach_runner"))
    show = getattr(plug, "show_results_dock", None)
    if callable(show):
        show(folder)
        return True
    return False


def open_classify(folder):
    """DamSafety Hazard's Classify window, pointed at the dam folder (as Dam suite home does).
    Returns False when Hazard is not enabled."""
    plug = _plugin(("DamSafety_Hazard", "ND_Dam_Hazard_Helper"))
    if plug is None or not hasattr(plug, "run_plugin"):
        return False
    dlg = plug.run_plugin()
    dlg = dlg or getattr(plug, "dialog", None)
    try:
        from DamSafety_Core.ui.suite_home import point_window_at
        point_window_at(dlg, "ndhazard", os.path.dirname(folder), {"folder": folder})
    except Exception as e:                                       # noqa - Core older
        _log("Classify window not pointed at {}: {}".format(folder, e))
    return True


def _done_message(iface, folder, ok, error=""):
    bar = iface.messageBar() if iface is not None else None
    if bar is None:
        return
    try:
        from qgis.core import Qgis
        from qgis.PyQt.QtWidgets import QPushButton
    except Exception:                                            # noqa
        return
    if not ok:
        bar.pushMessage(TITLE, "The run stopped: {} The Log Messages panel (DamSafety Runner) "
                        "has the details; open the full tool to change a value."
                        .format(error or "see the log."), level=Qgis.Critical, duration=0)
        return
    item = bar.createMessage(TITLE, "The run finished. Its results are on the map ({}).".format(
        os.path.basename(folder) or folder))
    for label, fn in (("Results panel", open_results_panel), ("Classify…", open_classify)):
        btn = QPushButton(label)
        btn.clicked.connect(lambda _c=False, f=fn: f(folder))
        item.layout().addWidget(btn)
    bar.pushWidget(item, Qgis.Success, 0)


def start(params, iface=None):
    """Run ndbreach:rundam with `params` as a QGIS task. Returns the task, or None when it
    could not start (a message says why)."""
    from qgis.core import (Qgis, QgsApplication, QgsProcessingAlgRunnerTask,
                           QgsProcessingContext, QgsProcessingFeedback, QgsProject)
    alg = QgsApplication.processingRegistry().createAlgorithmById(wl.ALGORITHM_ID)
    if alg is None:
        raise RuntimeError("the tool {} is not registered (is DamSafety Runner enabled?)"
                           .format(wl.ALGORITHM_ID))
    context = QgsProcessingContext()
    context.setProject(QgsProject.instance())
    feedback = QgsProcessingFeedback()
    folder = dam_folder_of(params)
    task = QgsProcessingAlgRunnerTask(alg, dict(params), context, feedback)
    keep = (task, alg, context, feedback)

    def executed(ok, results):
        try:
            if ok:
                try:              # loads the outputs and runs the styling post-processors
                    from processing.gui.Postprocessing import handleAlgorithmResults
                    handleAlgorithmResults(alg, context, feedback, params)
                except Exception as e:                           # noqa
                    _log("Results not loaded: {}\n{}".format(e, traceback.format_exc()))
            why = ""
            if not ok:
                try:
                    lines = feedback.textLog().strip().splitlines()
                    why = lines[-1] if lines else ""
                except Exception:                                # noqa - QGIS before 3.14
                    why = ""
            _done_message(iface, folder, ok, why)
            dlg = getattr(_plugin(("DamSafety_Runner", "nd_breach_runner")), "dialog", None)
            if dlg is not None and hasattr(dlg, "refresh"):
                try:          # the Runner window's chips show the finished run
                    dlg.refresh()
                except Exception:                                # noqa - window closed
                    pass
        finally:
            if keep in _RUNNING:
                _RUNNING.remove(keep)

    task.executed.connect(executed)
    _RUNNING.append(keep)
    QgsApplication.taskManager().addTask(task)
    _log(">>> Run now: {} for {}".format(wl.ALGORITHM_ID, folder or params.get("DAM_ID")))
    if iface is not None:
        iface.messageBar().pushMessage(
            TITLE, "Running dam {} in the background (bottom of the QGIS window shows the "
            "progress; the Log Messages panel, DamSafety Runner, shows each step).".format(
                params.get("DAM_ID", "")), level=Qgis.Info, duration=10)
    return task
