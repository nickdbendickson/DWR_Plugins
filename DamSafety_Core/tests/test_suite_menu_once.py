"""Core 1.24.0: Plugins > Dam safety shows "Dam suite home..." and "Suite settings..." once,
not once per suite plugin (Hazard, Runner, Screening each added its own copy).

QGIS makes a plugin submenu with the main window as its Qt parent (QgisApp::getPluginMenu:
new QMenu(name, this); pluginMenu()->addMenu(menu)), so pluginMenu().findChildren(QMenu)
found nothing and every plugin thought the entry was missing. This test builds the menus the
same way with real Qt (no QGIS app needed) and skips where PyQt is not importable.

    python3 -m pytest -q DamSafety_Core/tests/test_suite_menu_once.py
"""
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("qgis.PyQt.QtWidgets")
try:                                      # Qt6 (QGIS 4): QAction lives in QtGui
    from qgis.PyQt.QtGui import QAction
except ImportError:                       # Qt5 (QGIS 3.x): QtWidgets
    from qgis.PyQt.QtWidgets import QAction

from DamSafety_Core.ui import suite_home as SH                    # noqa: E402
from DamSafety_Core.ui import suite_settings_window as SW         # noqa: E402

LABELS = ("Dam suite home", "Suite settings")


class FakeIface(object):
    """addPluginToMenu / removePluginMenu as QGIS does them (QgisApp::getPluginMenu)."""

    def __init__(self):
        self.win = QtWidgets.QMainWindow()
        self.plugins = QtWidgets.QMenu("Plugins", self.win)
        self.sub = {}

    def mainWindow(self):
        return self.win

    def pluginMenu(self):
        return self.plugins

    def addPluginToMenu(self, name, action):
        menu = self.sub.get(name)
        if menu is None:
            menu = QtWidgets.QMenu(name, self.win)          # parent: the main window, not Plugins
            self.plugins.addMenu(menu)
            self.sub[name] = menu
        menu.addAction(action)

    def removePluginMenu(self, name, action):
        menu = self.sub.get(name)
        if menu is not None:
            menu.removeAction(action)

    def addToolBarIcon(self, action):
        pass

    def removeToolBarIcon(self, action):
        pass


class FakePlugin(object):
    def __init__(self):
        self.suite_actions = []

    def run_home(self, *_a):
        pass


def _count(iface):
    texts = [a.text().replace("…", "") for a in iface.sub["Dam safety"].actions()]
    return {label: texts.count(label) for label in LABELS}


@pytest.fixture
def app():
    a = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    reg = SH._shared()
    reg.suite_plugins = []
    yield a
    reg.suite_plugins = []


def _load(iface):
    p = FakePlugin()
    SH.add_home_action(p, iface)
    SW.add_settings_action(p, iface)
    return p


def test_three_plugins_add_the_shared_entries_once(app):
    iface = FakeIface()
    for _ in range(3):                                   # Hazard, Runner, Screening
        _load(iface)
    assert _count(iface) == {label: 1 for label in LABELS}


def test_the_entries_stay_when_the_plugin_that_added_them_unloads(app):
    iface = FakeIface()
    first, second, third = _load(iface), _load(iface), _load(iface)
    assert first.suite_actions and not second.suite_actions
    SH.remove_suite_actions(iface, first.suite_actions)
    first.suite_actions = []
    assert _count(iface) == {label: 1 for label in LABELS}
    assert second.suite_actions                          # the next plugin holds them now
    SH.remove_suite_actions(iface, second.suite_actions)
    second.suite_actions = []
    assert _count(iface) == {label: 1 for label in LABELS}
    SH.remove_suite_actions(iface, third.suite_actions)  # the last one: the entries go
    third.suite_actions = []
    assert _count(iface) == {label: 0 for label in LABELS}


def test_a_copy_of_the_actions_list_still_hands_the_entries_over(app):
    iface = FakeIface()
    first, second = _load(iface), _load(iface)
    SH.remove_suite_actions(iface, list(first.suite_actions))     # a copy, not the list itself
    first.suite_actions = []
    assert _count(iface) == {label: 1 for label in LABELS}
    assert second.suite_actions and len(SH._shared().suite_plugins) == 1


def test_a_plugin_alone_still_gets_both_entries(app):
    iface = FakeIface()
    _load(iface)
    assert _count(iface) == {label: 1 for label in LABELS}


def test_the_menu_is_put_in_work_order(app):
    """order_suite_menu used the same lookup, so it never reordered the menu in QGIS."""
    iface = FakeIface()
    about = QAction("About DamSafety Core…", iface.win)
    about.setObjectName("DamSafetyCoreAboutAction")
    iface.addPluginToMenu("Dam safety", about)                # Core loads first
    _load(iface)
    start = QAction("Start here…", iface.win)
    start.setObjectName("DamSafetySetupStartAction")
    iface.addPluginToMenu("Dam safety", start)
    SH.order_suite_menu(iface)
    names = [a.objectName() for a in iface.sub["Dam safety"].actions()]
    assert names == ["DamSafetySetupStartAction", "NDSuiteHome", "NDSuiteSettings",
                     "DamSafetyCoreAboutAction"]
