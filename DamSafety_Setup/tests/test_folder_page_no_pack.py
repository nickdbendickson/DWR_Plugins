"""Setup 1.5.0: Start here with no offline pack is not a dead end. The Suite data folder page offers
Try the sample dam… (Dam suite home's sample, which needs no pack) and Build an offline pack…
(DamSafety Data's builder); each closes Start here and opens its window, and a window that cannot
open says so instead of leaving the user on a page that cannot continue.

Real Qt, offscreen, in the QGIS python (PyQt5), with a throw-away QGIS settings folder:
    QT_QPA_PLATFORM=offscreen python -m pytest DamSafety_Setup/tests/test_folder_page_no_pack.py
"""
import os
import sys
import tempfile
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_CFG = tempfile.mkdtemp(prefix="setup_nopack_cfg_")
os.environ["QGIS_CUSTOM_CONFIG_PATH"] = _CFG          # never the user's QGIS settings
os.environ.pop("NDSUITE_SETTINGS", None)

qgis_core = pytest.importorskip("qgis.core")
from qgis.PyQt.QtCore import QSettings  # noqa: E402
from qgis.PyQt.QtWidgets import QPushButton  # noqa: E402

for _fmt in (QSettings.Format.NativeFormat, QSettings.Format.IniFormat):
    QSettings.setPath(_fmt, QSettings.Scope.UserScope, _CFG)
QSettings.setDefaultFormat(QSettings.Format.IniFormat)

_app = qgis_core.QgsApplication.instance() or qgis_core.QgsApplication([], True)
if not _app.organizationName():
    _app.setOrganizationName("DamSafetyTests")

from DamSafety_Setup import plugin as P  # noqa: E402
from DamSafety_Setup.damsuite import suite_config as SC  # noqa: E402


@pytest.fixture
def wiz(tmp_path):
    SC.set("dams_folder", str(tmp_path / "Dams"))
    SC.set("data_folder", "")
    w = P.SetupWizard(runner=object())
    w.show()
    _app.processEvents()
    yield w
    w.hide()
    w.deleteLater()
    _app.processEvents()
    for key in ("dams_folder", "data_folder"):
        qgis_core.QgsSettings().remove(SC.PREFIX + key)


def _buttons(page):
    return {b.text(): b for b in page.findChildren(QPushButton)}


def test_no_pack_page_offers_the_sample_and_the_pack_builder(wiz):
    page = wiz.page(P.FOLDER_PAGE)
    btn = _buttons(page)
    assert "Try the sample dam…" in btn and "Build an offline pack…" in btn and "Browse…" in btn
    assert page.no_pack.text() == P.NO_PACK_LINE and "sample" in P.NO_PACK_LINE
    assert page.problem()                       # still no folder: Continue stays off
    assert not wiz.button(P.QWizard.WizardButton.FinishButton).isEnabled()


def test_sample_button_closes_start_here_and_opens_dam_suite_home(wiz, monkeypatch):
    opened, rejected = [], []
    monkeypatch.setattr(wiz, "reject", lambda: rejected.append(1))
    monkeypatch.setattr(P, "open_sample", lambda iface: opened.append(iface) or True)
    _buttons(wiz.page(P.FOLDER_PAGE))["Try the sample dam…"].click()
    assert rejected == [1] and len(opened) == 1


def test_pack_builder_button_closes_start_here_and_opens_the_builder(wiz, monkeypatch):
    opened, rejected = [], []
    monkeypatch.setattr(wiz, "reject", lambda: rejected.append(1))
    monkeypatch.setattr(P, "open_pack_builder", lambda iface: opened.append(iface) or True)
    _buttons(wiz.page(P.FOLDER_PAGE))["Build an offline pack…"].click()
    assert rejected == [1] and len(opened) == 1


def test_an_opener_that_fails_says_so(wiz, monkeypatch):
    said = []
    monkeypatch.setattr(wiz, "reject", lambda: None)
    monkeypatch.setattr(P, "_msg", lambda text, level="Warning": said.append(text))

    def boom(iface):
        raise RuntimeError("no window")
    monkeypatch.setattr(P, "open_sample", boom)
    _buttons(wiz.page(P.FOLDER_PAGE))["Try the sample dam…"].click()
    assert said and "That window could not be opened: no window" in said[0], said


def test_open_sample_runs_the_sample_from_dam_suite_home(monkeypatch):
    calls = []

    class Home:
        def try_sample(self):
            calls.append("sample")

    plug = types.SimpleNamespace(run_home=lambda: calls.append("home") or Home())
    monkeypatch.setattr(P, "_suite_plugin", lambda names, attr: plug if attr == "run_home" else None)
    assert P.open_sample(None) is True and calls == ["home", "sample"]


def test_open_sample_says_so_when_no_plugin_has_the_home(monkeypatch):
    said = []
    monkeypatch.setattr(P, "_suite_plugin", lambda names, attr: None)
    monkeypatch.setattr(P, "_msg", lambda text, level="Warning": said.append(text))
    assert P.open_sample(None) is False and said == [P.NO_RUNNER]


def test_open_pack_builder_opens_data_plugins_builder_or_says_so(monkeypatch):
    calls, said = [], []
    plug = types.SimpleNamespace(build_offline_pack=lambda: calls.append("build"))
    monkeypatch.setattr(P, "_suite_plugin", lambda names, attr: plug)
    assert P.open_pack_builder(None) is True and calls == ["build"]
    monkeypatch.setattr(P, "_suite_plugin", lambda names, attr: None)
    monkeypatch.setattr(P, "_msg", lambda text, level="Warning": said.append(text))
    assert P.open_pack_builder(None) is False and "DamSafety Data" in said[0], said
