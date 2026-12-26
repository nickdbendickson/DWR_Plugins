"""0.84.0: loading a settings file brings its window choices (grid, hours, scenario, baseline) into the window. It
wrote the window's own choices over the file first, on Browse, on the grid's Load... and on opening the window.

    PYTHONPATH=tests/qgis_mock:<parent of the plugin> python3 tests/test_settings_load_window.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

from nd_dam_screening.core import workflow as wf  # noqa: E402
from nd_dam_screening.damsuite import settings as DS  # noqa: E402
from nd_dam_screening.dialog import NDDamScreeningDialog  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="sload_")
KEYS = ("grid_m", "simh", "scenario", "baseline")
A = {"grid_m": 10.0, "simh": 12.0, "scenario": 0, "baseline": False}
B = {"grid_m": 5.0, "simh": 24.0, "scenario": 1, "baseline": True}


def write(name, choices):
    p = os.path.join(ROOT, name)
    s = DS.Settings()
    for k, v in choices.items():
        s.set("ndscreen", "window", k, v)
    s.save(p, replace=True)
    return p


def in_file(p):
    got = wf.window_settings_from(DS.Settings.load(p))
    return {k: got.get(k) for k in KEYS}


def in_window(dlg):
    s = dlg.settings()
    return {k: s[k] for k in KEYS}


DS.set_current_path("", remember=False)
a, b = write("a.csv", A), write("b.csv", B)

# 1. the settings file row (Browse, or a typed path)
dlg = NDDamScreeningDialog()
assert in_window(dlg) != B
dlg.settings_file_edit.setText(b)
dlg._settings_file_edited()
assert in_file(b) == B, ("the file was rewritten with the window's choices", in_file(b))
assert in_window(dlg) == B, ("the window did not take the file's choices", in_window(dlg))
dlg.settings_file_edit.setText(a)
dlg._settings_file_edited()
assert in_window(dlg) == A and in_file(a) == A, (in_window(dlg), in_file(a))
dlg.settings_file_edit.setText(b)
dlg._settings_file_edited()
assert in_window(dlg) == B and in_file(b) == B and in_file(a) == A, (in_window(dlg), in_file(b), in_file(a))

# 2. the grid's own Load... button
dlg.settings_file_edit.setText(a)
dlg._settings_file_edited()
assert dlg.grid.load(b, quiet=True)
assert dlg.settings_file_edit.text() == b and DS.current_path() == b
assert in_file(a) == A, ("the file that was open was rewritten", in_file(a))
assert in_window(dlg) == B and in_file(b) == B, (in_window(dlg), in_file(b))
# and the next edit in the window goes to that file, keeping its other choices
dlg.simh.setValue(18.0)
dlg._changed()
assert in_file(b) == dict(B, simh=18.0) and in_file(a) == A, (in_file(b), in_file(a))

# the same file loaded again after another program changed it: its choices, not the window's
write("b.csv", A)
assert dlg.grid.load(b, quiet=True)
assert in_window(dlg) == A and in_file(b) == A, (in_window(dlg), in_file(b))
dlg._changed()
assert in_file(b) == A, ("the next autosave put the old choices back", in_file(b))
# Save does not read the file's choices back over the window's
dlg.simh.setValue(18.0)
dlg.grid.save(b)
assert in_window(dlg)["simh"] == 18.0, in_window(dlg)
write("b.csv", B)

# 3. the window opened after the file was changed elsewhere
write("b.csv", A)
d2 = NDDamScreeningDialog()
assert d2.settings_file_edit.text() == b
assert in_file(b) == A and in_window(d2) == A, (in_file(b), in_window(d2))
DS.set_current_path("", remember=True)
print("OK (settings file: window choices are read, not overwritten)")
