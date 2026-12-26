"""Core 1.30.2: Load... in the settings grid (DamSafety_Core/ui/suite_settings.py) must not write any file.

It called on_change (each window's autosave, which writes to the path in the window's file box) before on_file
(which moves the box), so loading file B wrote B's values over file A, the one that was open. It also kept A's
values as the base of the next save, so an edit in B back to A's old value was dropped.

Runs with a real QGIS or, without one, with PyQt5 and the Screening tests' qgis stand-in.

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Core/tests/test_settings_grid_load.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["HOME"] = tempfile.mkdtemp(prefix="gl_home_")      # never the engineer's QSettings

try:
    from qgis.core import QgsApplication
    _app = QgsApplication.instance() or QgsApplication([], True)
    _app.initQgis()
except ImportError:
    sys.path.insert(0, os.path.join(ROOT, "DamSafety_Screening", "tests"))
    import _realqt
    _app = _realqt.load()
    if _app is None:
        print("SKIP: no QGIS and no PyQt5")
        sys.exit(0)

from DamSafety_Core.damsuite import settings as DS  # noqa: E402
from DamSafety_Core.ui import suite_settings as SS  # noqa: E402

N = ("ndhazard", "classify", "N")
OTHER = ("ndbreach", "rundam", "GRID")


class Window(object):
    """What the Hazard, Runner and Screening windows do with the grid: a file box; on_change saves to the path in
    the box; on_file moves the box."""

    def __init__(self, path):
        self.box = path
        self.events = []
        catalog = [DS.Setting(N[0], N[1], N[2], "A number", "number", 1.0, group="Main")]
        self.grid = SS.SettingsGrid(N[0], catalog, DS.Settings(), on_change=self.on_change, on_file=self.on_file)

    def on_change(self, _settings):
        self.events.append("change")
        self.grid.settings.path = self.box
        self.grid.settings.save(self.box, catalog=self.grid.catalog)

    def on_file(self, path):
        self.events.append("file")
        self.box = path


def _write(path, n, other):
    s = DS.Settings()
    s.set(*N, value=n)
    s.set(*OTHER, value=other)
    s.save(path, replace=True)
    with open(path, "rb") as fh:
        return fh.read()


def _bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def test_load_writes_no_file():
    d = tempfile.mkdtemp(prefix="gl_")
    for ext in ("csv", "xlsx"):
        a, b = os.path.join(d, "a." + ext), os.path.join(d, "b." + ext)
        a0, b0 = _write(a, 5, 10), _write(b, 99, 20)
        w = Window(a)
        assert w.grid.load(a, quiet=True)
        assert w.grid.load(b, quiet=True)                     # the grid's own Load... button
        assert _bytes(a) == a0, ("the file that was open was rewritten", DS.Settings.load(a).values)
        assert _bytes(b) == b0, "the loaded file was rewritten"
        assert w.box == b and w.events == ["file", "file"], w.events
        assert float(w.grid.settings.values[N]) == 99


def test_first_edit_after_a_load_goes_to_the_loaded_file():
    d = tempfile.mkdtemp(prefix="gl_")
    a, b = os.path.join(d, "a.csv"), os.path.join(d, "b.csv")
    a0 = _write(a, 5, 10)
    _write(b, 99, 20)
    w = Window(a)
    w.grid.load(a, quiet=True)
    w.grid.load(b, quiet=True)
    assert w.grid.set_value(N, "5") == ""                     # the value file A had: still an edit in B
    got = DS.Settings.load(b).values
    assert float(got[N]) == 5 and float(got[OTHER]) == 20, got
    assert _bytes(a) == a0
    # a row another window changed in B since the load is kept
    s = DS.Settings.load(b)
    s.set(*OTHER, value=33)
    s.save(b)
    assert w.grid.set_value(N, "6") == ""
    got = DS.Settings.load(b).values
    assert float(got[N]) == 6 and float(got[OTHER]) == 33, got


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
    print("{} passed".format(n))
    sys.stdout.flush()
    os._exit(0)
