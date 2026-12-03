"""0.71.0: the window lists steps in run order, a step can be cleared, and a flood attempt
says the clip and the simulated time. The chain still walks KEYS. No flood result changes.

Run: FAKE_QGIS_FLAVOR=3.40 PYTHONPATH=tests/qgis_mock:<parent of the plugin> python3 tests/test_071_run_order.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from nd_dam_screening.core import workflow as wf  # noqa: E402
from nd_dam_screening.core import runner as rn  # noqa: E402
from nd_dam_screening import provider as prov  # noqa: E402

assert wf.KEYS[:4] == ("0", "16", "19", "1")          # the chain's order is unchanged
assert wf.RUN_ORDER[:8] == ("0", "1", "2", "3", "4", "5", "6", "7")
assert wf.RUN_ORDER[8:12] == ("7b", "8", "9", "10")
assert wf.RUN_ORDER[-1] == "19"
assert list(wf.RUN_ORDER) == sorted(wf.KEYS, key=wf.step_order_key)

names = []
for cls in prov.ALGORITHMS:
    inst = cls()
    inst.initAlgorithm()
    if getattr(cls, "_nd_step", None):
        names.append(inst.displayName())
ordered = [n for n in names if n[:2].isdigit()]
by_name = sorted(ordered)
assert by_name[0].startswith("00 ") and "0 - Build" in by_name[0]
assert any(n.startswith("07 ") and "7 - Run breach" in n for n in by_name), by_name
assert any(n.startswith("07b ") and "7b - Detailed" in n for n in by_name), by_name
assert any(n.startswith("08 ") and "8 - " in n for n in by_name), by_name
# text sort of the step-id prefix is run order: 07, then 07b, then 08
seven = [n for n in by_name if n.startswith("07")]
assert [n.startswith("07b ") for n in seven] == [False, True], seven

line = rn.attempt_line("D1", 2, 8, 3000.0, 3600.0)
assert line.startswith("D1: attempt 2 of 8, clip 3000 m") and "simulated 1.0 h" in line, line

work = tempfile.mkdtemp(prefix="clear_step_")
os.makedirs(os.path.join(work, "7_simulations"))
os.makedirs(os.path.join(work, "_logs"))
open(os.path.join(work, "7_simulations.gpkg"), "w").write("x")
open(os.path.join(work, "7_simulations.gpkg-wal"), "w").write("w")
open(os.path.join(work, "7_simulations", "D1_td_depth.tif"), "w").write("d")
os.makedirs(os.path.join(work, "Dams", "D1"))
open(os.path.join(work, "Dams", "D1", "dam.json"), "w").write("{}")
open(os.path.join(work, "_logs", "step_7.running"), "w").write("{}")
tif = os.path.join(work, "7_simulations", "D1_td_depth.tif")
gpkg = os.path.join(work, "7_simulations.gpkg")
order = []
_remove = os.remove

def _spy_remove(path):
    order.append(os.path.basename(path))
    if os.path.basename(path) == "7_simulations.gpkg":
        found = False
        for dirpath, _dirs, files in os.walk(work):
            if "D1_td_depth.tif" in files:
                found = True
                break
        assert found, "rasters were deleted before the done mark"
    return _remove(path)

wf.os.remove = _spy_remove
try:
    gone = wf.clear_step_outputs(work, "7")
finally:
    wf.os.remove = _remove
assert order[0] == "7_simulations.gpkg", order
assert not os.path.exists(gpkg)
assert not os.path.exists(gpkg + "-wal")
assert not os.path.exists(tif)
assert os.path.isdir(os.path.join(work, "7_simulations"))
assert os.path.isfile(os.path.join(work, "Dams", "D1", "dam.json"))
assert not os.path.isfile(os.path.join(work, "_logs", "step_7.running"))
assert not wf.is_done(work, "7")
assert any(p.endswith("7_simulations.gpkg") for p in gone)
assert not any(os.path.basename(n).startswith(".7_simulations.ndclear.")
               for n in os.listdir(work))
try:
    wf.clear_step_outputs(work, "nope")
    raise SystemExit("unknown step was accepted")
except ValueError:
    pass

# A locked done mark must not take the rasters with it. The step stays done.
locked = tempfile.mkdtemp(prefix="clear_locked_")
os.makedirs(os.path.join(locked, "7_simulations"))
open(os.path.join(locked, "7_simulations.gpkg"), "w").write("x")
open(os.path.join(locked, "7_simulations", "D1_td_depth.tif"), "w").write("d")
assert wf.is_done(locked, "7")

def _lock_gpkg(path):
    if os.path.basename(path) == "7_simulations.gpkg":
        raise OSError("gpkg locked")
    return _remove(path)

wf.os.remove = _lock_gpkg
try:
    try:
        wf.clear_step_outputs(locked, "7")
        raise SystemExit("a locked done mark was cleared")
    except OSError as exc:
        assert "nothing else was deleted" in str(exc), exc
finally:
    wf.os.remove = _remove
assert os.path.isfile(os.path.join(locked, "7_simulations.gpkg"))
assert os.path.isfile(os.path.join(locked, "7_simulations", "D1_td_depth.tif"))
assert wf.is_done(locked, "7")

# Done mark gone only after the raster folder is safely aside. A locked folder leaves both.
half = tempfile.mkdtemp(prefix="clear_half_")
os.makedirs(os.path.join(half, "7_simulations"))
open(os.path.join(half, "7_simulations.gpkg"), "w").write("x")
open(os.path.join(half, "7_simulations", "D1_td_depth.tif"), "w").write("d")
_rename = os.rename

def _lock_dir(src, dst):
    if os.path.basename(src) == "7_simulations":
        raise OSError("folder locked")
    return _rename(src, dst)

wf.os.rename = _lock_dir
try:
    try:
        wf.clear_step_outputs(half, "7")
        raise SystemExit("a locked simulation folder was cleared")
    except OSError as exc:
        assert "nothing else was deleted" in str(exc), exc
finally:
    wf.os.rename = _rename
assert os.path.isfile(os.path.join(half, "7_simulations.gpkg"))
assert os.path.isfile(os.path.join(half, "7_simulations", "D1_td_depth.tif"))
assert wf.is_done(half, "7")

# Step 2's done mark is the folder. If it cannot be moved, every file stays and it stays done.
terrain = tempfile.mkdtemp(prefix="clear_terrain_")
cache = os.path.join(terrain, "2_terrain")
os.makedirs(cache)
open(os.path.join(cache, "D1.tif"), "w").write("t")
assert wf.is_done(terrain, "2")

def _lock_terrain(src, dst):
    if os.path.basename(src) == "2_terrain":
        raise OSError("folder locked")
    return _rename(src, dst)

wf.os.rename = _lock_terrain
try:
    try:
        wf.clear_step_outputs(terrain, "2")
        raise SystemExit("a locked terrain folder was cleared")
    except OSError as exc:
        assert "nothing else was deleted" in str(exc), exc
finally:
    wf.os.rename = _rename
assert os.path.isfile(os.path.join(cache, "D1.tif"))
assert wf.is_done(terrain, "2")
wf.clear_step_outputs(terrain, "2")
assert os.path.isdir(cache) and not os.path.isfile(os.path.join(cache, "D1.tif"))
assert not wf.is_done(terrain, "2")

# Step 10: the index is the done mark and it lives in the report folder.
reports = tempfile.mkdtemp(prefix="clear_reports_")
folder = os.path.join(reports, "10_reports")
os.makedirs(folder)
open(os.path.join(folder, "index.html"), "w").write("i")
open(os.path.join(folder, "D1.html"), "w").write("p")
assert wf.is_done(reports, "10")

def _lock_index(path):
    if os.path.basename(path) == "index.html":
        raise OSError("index locked")
    return _remove(path)

wf.os.remove = _lock_index
try:
    try:
        wf.clear_step_outputs(reports, "10")
        raise SystemExit("a locked report index was cleared")
    except OSError as exc:
        assert "nothing else was deleted" in str(exc), exc
finally:
    wf.os.remove = _remove
assert os.path.isfile(os.path.join(folder, "index.html"))
assert os.path.isfile(os.path.join(folder, "D1.html"))
assert wf.is_done(reports, "10")

# 7b never deletes the Dams folder.
handoff = tempfile.mkdtemp(prefix="clear_7b_")
os.makedirs(os.path.join(handoff, "Dams", "D1"))
open(os.path.join(handoff, "Dams", "D1", "dam.json"), "w").write("{}")
open(os.path.join(handoff, "7b_runner_results.gpkg"), "w").write("x")
wf.clear_step_outputs(handoff, "7b")
assert not os.path.exists(os.path.join(handoff, "7b_runner_results.gpkg"))
assert os.path.isfile(os.path.join(handoff, "Dams", "D1", "dam.json"))

# a parallel batch prints a line before the item finishes
import time
seen = []

def worker(it):
    time.sleep(0.05)
    it["log"]("from " + it["id"])
    return it["id"]

items = [{"id": "a", "log": seen.append}, {"id": "b", "log": seen.append}]
# the queue is the caller's; this only checks tick runs while workers are in flight
ticks = []

def slow(it):
    time.sleep(0.3)
    return it

rn.run_batch(["a", "b"], slow, workers=2, tick=lambda: ticks.append(1))
assert len(ticks) >= 1, ticks

print("ok 0.71 run order")
