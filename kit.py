"""Boann 9 acc9 GPU check: DWR-2801 30 m, 24 h, on this computer's GPU and CPU.

Runs, all on the same deck (deck/):
  acc9 on the GPU (Metal on a Mac, OpenCL elsewhere), acc9 on the CPU (float64, the reference),
  acc9 on the CPU in float32 (the GPU's arithmetic), and Boann 8.x acc on the GPU (speed reference).
Writes RESULTS.txt here: wall time and steps of each run, and how far the GPU's max depth,
velocity and arrival are from the CPU's. Writes only inside this folder.

python kit.py REPO GPU      (REPO = a DWR_Plugins checkout of branch claude/boann9-acc-clean,
                             GPU = metal or opencl)
"""
import json
import os
import shutil
import subprocess
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
repo, gpu = sys.argv[1], sys.argv[2]
boann = os.path.join(repo, "DamSafety_Core", "boann")
sys.path.insert(0, boann)
from hydro import engine_acc9 as e9  # noqa: E402

work = os.path.join(HERE, "runs")
os.makedirs(work, exist_ok=True)
for f in ("dem.asc", "run.bci", "run.bdy"):
    shutil.copy(os.path.join(HERE, "deck", f), work)
with open(os.path.join(HERE, "deck", "deck.par")) as f:
    par = f.read()
out = []


def say(s):
    print(s, flush=True)
    out.append(s)


def deck(name):
    p = os.path.join(work, name + ".par")
    with open(p, "w") as f:
        f.write(par.replace("resroot run", "resroot " + name))
    return p


def grid(name, ext):
    a = np.loadtxt(os.path.join(work, "res", name + ext), skiprows=6)
    return np.where(a == -9999, np.nan, a)


runs = {}
say("Boann 9 acc9 GPU kit, DWR-2801 30 m 24 h, {}".format(time.strftime("%Y-%m-%d %H:%M")))
for name, be in (("acc9_" + gpu, gpu), ("acc9_cpu", "cpu"), ("acc9_cpu32", "cpu32")):
    say("running {} ...".format(name))
    t = time.time()
    try:
        s = e9.run_par(deck(name), backend=be)
        runs[name] = s
        say("  {}: {} steps, {:.1f} s, device {}, mass error {:.3g} m3".format(
            name, s.get("steps"), time.time() - t, s.get("device", "?"),
            s.get("mass_error_m3", float("nan"))))
    except Exception as e:  # report and go on
        say("  {} FAILED: {}: {}".format(name, type(e).__name__, e))

say("running Boann 8.x acc on {} (speed reference) ...".format(gpu))
t = time.time()
js = os.path.join(work, "acc_old.json")
r = subprocess.run([sys.executable, os.path.join(boann, "hydro", "boann.py"), "run",
                    deck("acc_old"), "--solver", "acc", "--backend", gpu, "-q",
                    "--stats-json", js], capture_output=True, text=True)
if r.returncode == 0 and os.path.isfile(js):
    s = json.load(open(js))
    say("  acc_old: {} steps, {:.1f} s".format(s.get("steps"), time.time() - t))
else:
    say("  acc_old FAILED: " + (r.stderr or r.stdout)[-400:])

g = "acc9_" + gpu
for ref in ("acc9_cpu", "acc9_cpu32"):
    if g not in runs or ref not in runs:
        continue
    say("{} vs {}:".format(g, ref))
    for ext, unit in ((".max", "m"), (".maxVc", "m/s"), (".inittm", "h"), (".mxe", "m")):
        a, b = grid(g, ext), grid(ref, ext)
        both = np.isfinite(a) & np.isfinite(b)
        d = np.abs(a - b)[both]
        say("  {:7s} max diff {:.4f} {}, P99 {:.4f}, cells wet in one only {}".format(
            ext, d.max() if d.size else 0.0, unit, np.percentile(d, 99) if d.size else 0.0,
            int((np.isfinite(a) != np.isfinite(b)).sum())))
    a, b = grid(g, ".max"), grid(ref, ".max")
    wa, wb = a > 0.1, b > 0.1
    # the two breach inflow cells (run.bci points x 1755, y 13635 / 13665 on a 30 m grid)
    say("  CSI at 0.1 m {:.4f}; breach inflow cells max depth (GPU / CPU) {:.3f}/{:.3f} and "
        "{:.3f}/{:.3f} m".format((wa & wb).sum() / max((wa | wb).sum(), 1),
                                 a[58, 58], b[58, 58], a[57, 58], b[57, 58]))
with open(os.path.join(HERE, "RESULTS.txt"), "w") as f:
    f.write("\n".join(out) + "\n")
print("\nWrote " + os.path.join(HERE, "RESULTS.txt"))
