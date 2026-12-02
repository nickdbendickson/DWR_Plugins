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
open(os.path.join(work, "7_simulations.gpkg"), "w").write("x")
open(os.path.join(work, "7_simulations", "D1_td_depth.tif"), "w").write("d")
os.makedirs(os.path.join(work, "Dams", "D1"))
open(os.path.join(work, "Dams", "D1", "dam.json"), "w").write("{}")
gone = wf.clear_step_outputs(work, "7")
assert not os.path.exists(os.path.join(work, "7_simulations.gpkg"))
assert not os.path.exists(os.path.join(work, "7_simulations", "D1_td_depth.tif"))
assert os.path.isfile(os.path.join(work, "Dams", "D1", "dam.json"))
assert any(p.endswith("7_simulations.gpkg") for p in gone)
try:
    wf.clear_step_outputs(work, "nope")
    raise SystemExit("unknown step was accepted")
except ValueError:
    pass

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
