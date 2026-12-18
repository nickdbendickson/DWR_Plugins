"""Style A (Crest build pack, 2026-11-02): the folder scan as a per-layer status list with what
each missing layer is for, the Start here… step strip, and failures that are shown, not
swallowed. Real Qt, offscreen, in the QGIS python:
    QT_QPA_PLATFORM=offscreen python -m pytest DamSafety_Setup/tests/test_style_a.py
"""
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QGIS_CUSTOM_CONFIG_PATH", tempfile.mkdtemp(prefix="setup_style_a_cfg_"))

qgis_core = pytest.importorskip("qgis.core")
_app = qgis_core.QgsApplication.instance() or qgis_core.QgsApplication([], True)

from DamSafety_Setup import plugin as P  # noqa: E402


def test_scan_list_found_and_missing_with_notes():
    text = P.scan_marks_html({"dwr": "a.gpkg", "roads": "r.gpkg"})
    assert "✓ DWR dams</span> — found" in text
    assert "✓ Roads</span> — found" in text
    for label, note in (("Dam lines", "optional — locates crests precisely"),
                        ("NSI structures", "optional — improves receptor mapping"),
                        ("Rail", "optional — rail-crossing impacts")):
        assert "✕ {}</span> — {}".format(label, note) in text
    assert P.SCAN_ENOUGH in text and P.GREEN in text and P.RED in text
    assert "ICPSR" in text


def test_scan_list_without_dwr_says_required_and_no_green_line():
    text = P.scan_marks_html({})
    assert "✕ DWR dams</span> — required — the dam list comes from here" in text
    assert P.SCAN_ENOUGH not in text
    assert text.count("✕") == len(P.SCAN_LAYERS)


def test_steps_match_the_runner_wizard():
    runner = pytest.importorskip("DamSafety_Runner.wizard")
    assert P.WIZARD_STEPS == runner.WIZARD_STEPS
    for n in range(len(P.WIZARD_STEPS)):
        for done in (True, False):
            assert P.steps_html(n, done) == runner.steps_html(n, done)
    assert P.WIZARD_STEPS[0] == "Data folder" and P.WIZARD_STEPS[-1] == "Run"


def test_folder_page_shows_the_step_strip():
    w = P.SetupWizard(runner=object())
    try:
        page = w.page(P.FOLDER_PAGE)
        text = page.steps.text()
        assert text == P.steps_html(0, False) and page.steps.wordWrap()
        assert "\u25b6 Data folder" in text
        assert all("\u25cb " + s in text for s in P.WIZARD_STEPS[1:])
    finally:
        w.deleteLater()


def test_dams_folder_failure_is_shown(monkeypatch):
    seen = []
    monkeypatch.setattr(P, "_msg", lambda text, level="Warning": seen.append(text))
    from DamSafety_Setup.damsuite import layout as LY

    def boom(path):
        raise OSError("read-only")
    monkeypatch.setattr(LY, "ensure_dams_folder", boom)
    assert P.ensure_dams_folder("/x/Dams") == []
    assert seen and "read-only" in seen[0] and "Suite setup / status" in seen[0]


def test_broken_runner_wizard_is_shown(monkeypatch):
    import importlib
    import qgis.utils
    seen = []
    monkeypatch.setattr(P, "_msg", lambda text, level="Warning": seen.append(text))
    monkeypatch.setattr(qgis.utils, "plugins", {"DamSafety_Runner": object()})
    real = importlib.import_module

    def fake(name, *a, **k):
        if name == "DamSafety_Runner.wizard":
            raise ImportError("broken install")
        return real(name, *a, **k)
    monkeypatch.setattr(importlib, "import_module", fake)
    assert P.runner_wizard_module() is None
    assert seen and "broken install" in seen[0] and "Reinstall" in seen[0]


class _Page(object):
    def __init__(self, open_):
        self._dams_open = open_


def test_dam_list_omits_keywords_an_older_data_plugin_rejects():
    def current(out, only=None, isolate_cancel=False, sample=None):
        return isolate_cancel, sample

    def data_1_12_0(out, only=None, sample=None):
        return sample

    def older(out, only=None):
        return only

    def accepts_any(out, **kwargs):
        return kwargs

    assert P.dam_list_build_kwargs(current) == {"isolate_cancel": True, "sample": False}
    assert P.dam_list_build_kwargs(data_1_12_0) == {"sample": False}
    assert P.dam_list_build_kwargs(older) == {}
    assert P.dam_list_build_kwargs(accepts_any)["isolate_cancel"] is True
    from DamSafety_Data import pack_build as PB
    assert P.dam_list_build_kwargs(PB.build)["isolate_cancel"] is True


def test_dam_list_result_applies_only_while_start_here_is_open():
    assert P.dams_result_applies(None) is False
    closed = _Page(False)
    assert P.dams_result_applies(closed, deleted=lambda page: False) is False
    assert P.dams_result_applies(_Page(True), deleted=lambda page: False) is True
    assert P.dams_result_applies(_Page(True), deleted=lambda page: True) is False
