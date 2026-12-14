"""3.168.0: the wizard's "Run now" (run_now.py), headless.

QGIS' task manager, the processing registry, the message bar and the plugin objects are
replaced by small fakes for the length of each test (and put back), so what is checked is this
module's own logic: the tool is created by its id and run as a task with the wizard's
parameters; when it ends the outputs go through Processing's post-processing (the suite styles),
a message offers the Results panel and Classify, the Runner window's chips refresh and the task
is let go; a stopped run says why; with no Hazard plugin Classify says so (returns False)."""
import contextlib
import sys
import types

from nd_breach_runner import run_now as rn
from nd_breach_runner import wizard_logic as wl
from nd_breach_runner.tests.registry import test


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, fn):
        self.slots.append(fn)

    def emit(self, *a):
        for fn in list(self.slots):
            fn(*a)


class _Task:
    def __init__(self, alg, params, context, feedback):
        self.alg, self.params, self.context, self.feedback = alg, params, context, feedback
        self.executed = _Signal()


class _TaskManager:
    def __init__(self):
        self.tasks = []

    def addTask(self, t):
        self.tasks.append(t)


class _Registry:
    def __init__(self, alg):
        self.alg, self.asked = alg, []

    def createAlgorithmById(self, aid):
        self.asked.append(aid)
        return self.alg


class _Feedback:
    def __init__(self):
        self.log = "first line\nlast line: the DEM is empty"

    def textLog(self):
        return self.log


class _Project:
    @staticmethod
    def instance():
        return "the project"


class _Context:
    def __init__(self):
        self.project = None

    def setProject(self, p):
        self.project = p


class _Layout:
    def __init__(self):
        self.widgets = []

    def addWidget(self, w):
        self.widgets.append(w)


class _Item:
    def __init__(self, title, text):
        self.title, self.text, self._layout = title, text, _Layout()

    def layout(self):
        return self._layout


class _Button:
    def __init__(self, label):
        self.label = label
        self.clicked = _Signal()


class _Bar:
    def __init__(self):
        self.messages, self.widgets = [], []

    def pushMessage(self, title, text, level=None, duration=0):
        self.messages.append((title, text, level, duration))

    def createMessage(self, title, text):
        return _Item(title, text)

    def pushWidget(self, item, level, duration):
        self.widgets.append((item, level, duration))


class _Iface:
    def __init__(self):
        self.bar = _Bar()

    def messageBar(self):
        return self.bar


class _Dialog:
    def __init__(self):
        self.refreshed = 0

    def refresh(self):
        self.refreshed += 1


class _Runner:
    def __init__(self):
        self.dialog = _Dialog()
        self.docks = []

    def show_results_dock(self, folder):
        self.docks.append(folder)


class _Hazard:
    def __init__(self):
        self.opened = 0
        self.dialog = object()

    def run_plugin(self):
        self.opened += 1
        return self.dialog


@contextlib.contextmanager
def _fake_gui(alg=object(), plugins=None, handle_raises=False):
    """Put the fakes in place of what run_now imports from QGIS; yields their state."""
    core = sys.modules.get("qgis.core")
    if core is None:
        import qgis.core as core                        # noqa: F401
        core = sys.modules["qgis.core"]
    st = types.SimpleNamespace(tm=_TaskManager(), registry=_Registry(alg), handled=[],
                               plugins=dict(plugins or {}))
    app = types.SimpleNamespace(processingRegistry=lambda: st.registry,
                                taskManager=lambda: st.tm)
    qgis_ns = {"QgsApplication": app, "QgsProcessingAlgRunnerTask": _Task,
               "QgsProcessingContext": _Context, "QgsProcessingFeedback": _Feedback,
               "QgsProject": _Project,
               "Qgis": types.SimpleNamespace(Info="info", Success="success", Critical="critical")}
    old = {k: core.__dict__.get(k, KeyError) for k in qgis_ns}
    widgets = sys.modules.get("qgis.PyQt.QtWidgets")
    old_btn = widgets.__dict__.get("QPushButton", KeyError) if widgets is not None else KeyError

    def handle(alg_, context, feedback, params):
        if handle_raises:
            raise RuntimeError("a layer could not be loaded")
        st.handled.append((alg_, context, feedback, params))
    saved = {n: sys.modules.get(n) for n in ("qgis.utils", "processing", "processing.gui",
                                             "processing.gui.Postprocessing")}
    try:
        for k, v in qgis_ns.items():
            setattr(core, k, v)
        if widgets is not None:
            widgets.QPushButton = _Button
        sys.modules["qgis.utils"] = types.SimpleNamespace(plugins=st.plugins)
        post = types.ModuleType("processing.gui.Postprocessing")
        post.handleAlgorithmResults = handle
        sys.modules["processing"] = types.ModuleType("processing")
        sys.modules["processing.gui"] = types.ModuleType("processing.gui")
        sys.modules["processing.gui.Postprocessing"] = post
        yield st
    finally:
        for k, v in old.items():
            if v is KeyError:
                core.__dict__.pop(k, None)
            else:
                setattr(core, k, v)
        if widgets is not None:
            if old_btn is KeyError:
                widgets.__dict__.pop("QPushButton", None)
            else:
                widgets.QPushButton = old_btn
        for n, m in saved.items():
            if m is None:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = m
        del rn._RUNNING[:]


PARAMS = {"DAM_ID": "DWR-2801", "DAMS_FOLDER": "/dams", "CELL": 30.0}


@test
def run_now_folder_of_the_dam():
    assert rn.dam_folder_of(PARAMS).replace("\\", "/").endswith("/dams/DWR-2801"), \
        rn.dam_folder_of(PARAMS)
    assert rn.dam_folder_of({"DAM_ID": "x"}) == "" and rn.dam_folder_of({}) == ""


@test
def run_now_starts_the_tool_as_a_task_and_loads_the_results_when_it_ends():
    runner, hazard = _Runner(), _Hazard()
    with _fake_gui(alg="the alg", plugins={"DamSafety_Runner": runner,
                                           "DamSafety_Hazard": hazard}) as st:
        iface = _Iface()
        task = rn.start(PARAMS, iface)
        assert st.registry.asked == [wl.ALGORITHM_ID] and st.tm.tasks == [task]
        assert task.alg == "the alg" and task.params == PARAMS and task.params is not PARAMS
        assert task.context.project == "the project"
        assert len(rn._RUNNING) == 1                                # kept alive while it runs
        assert iface.bar.messages and "Running dam DWR-2801 in the background" in \
            iface.bar.messages[0][1]
        task.executed.emit(True, {})
        assert [h[0] for h in st.handled] == ["the alg"] and st.handled[0][3] == PARAMS
        assert st.handled[0][1] is task.context and st.handled[0][2] is task.feedback
        item, level, _d = iface.bar.widgets[0]
        assert level == "success" and "The run finished" in item.text and "DWR-2801" in item.text
        labels = [b.label for b in item.layout().widgets]
        assert labels == ["Results panel", "Classify…"], labels
        assert runner.dialog.refreshed == 1                         # the chips show the run
        assert rn._RUNNING == []                                    # let go
        folder = rn.dam_folder_of(PARAMS)
        item.layout().widgets[0].clicked.emit()                     # Results panel
        assert runner.docks == [folder]
        item.layout().widgets[1].clicked.emit()                     # Classify…
        assert hazard.opened == 1


@test
def run_now_a_stopped_run_says_why_and_loads_nothing():
    runner = _Runner()
    with _fake_gui(alg="the alg", plugins={"DamSafety_Runner": runner}) as st:
        iface = _Iface()
        task = rn.start(PARAMS, iface)
        task.executed.emit(False, {})
        assert st.handled == []
        msg = iface.bar.messages[-1]
        assert msg[2] == "critical" and "The run stopped: last line: the DEM is empty" in msg[1], msg
        assert iface.bar.widgets == [] and runner.dialog.refreshed == 1 and rn._RUNNING == []


@test
def run_now_a_results_loading_error_does_not_lose_the_message():
    with _fake_gui(alg="the alg", handle_raises=True) as st:
        iface = _Iface()
        task = rn.start(PARAMS, iface)
        task.executed.emit(True, {})                                # no exception escapes
        assert st.handled == [] and len(iface.bar.widgets) == 1 and rn._RUNNING == []


@test
def run_now_with_no_tool_registered_says_so():
    with _fake_gui(alg=None):
        try:
            rn.start(PARAMS, _Iface())
            raise AssertionError("expected an error")
        except RuntimeError as e:
            assert wl.ALGORITHM_ID in str(e) and "DamSafety Runner" in str(e), e
        assert rn._RUNNING == []


@test
def run_now_classify_and_results_panel_say_when_the_plugin_is_missing():
    with _fake_gui(plugins={}):
        assert rn.open_classify("/dams/DWR-2801") is False
        assert rn.open_results_panel("/dams/DWR-2801") is False
    hazard = _Hazard()
    with _fake_gui(plugins={"ND_Dam_Hazard_Helper": hazard}):          # the old plugin name
        assert rn.open_classify("/dams/DWR-2801") is True and hazard.opened == 1
