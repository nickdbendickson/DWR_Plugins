#!/usr/bin/env python3
"""Run one Boann solver on an embankment-rain deck, into DECK/<label>/.

The deck's case.par is copied with dirroot set to <label>/results, so several solvers and Boann
versions can share one deck. Depth snapshots are written with 7 decimals (Boann's default is 3,
1 mm, too coarse for a crossing volume of a few litres over a 2 x 2 km box).

usage: run_case.py DECK --label fv1_89 --solver fv1 [--hydro PATH/TO/boann/hydro] [--backend cpu]
"""
import argparse
import importlib
import importlib.util
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_HYDRO = os.path.normpath(os.path.join(HERE, "..", "..", "..", "DamSafety_Core", "boann",
                                              "hydro"))


def load_boann(hydro):
    spec = importlib.util.spec_from_file_location("boann", os.path.join(hydro, "__init__.py"),
                                                  submodule_search_locations=[hydro])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["boann"] = mod
    spec.loader.exec_module(mod)
    dio = importlib.import_module("boann.deckio")
    dio._write_asc.__defaults__ = ("%.7f",)
    return importlib.import_module("boann.cli"), importlib.import_module("boann.version")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("deck")
    p.add_argument("--label", required=True)
    p.add_argument("--solver", required=True)
    p.add_argument("--hydro", default=DEFAULT_HYDRO)
    p.add_argument("--backend", default="cpu")
    a = p.parse_args(argv)
    deck = os.path.abspath(a.deck)
    with open(os.path.join(deck, "case.par")) as f:
        src = f.read().splitlines()
    lines = [ln for ln in src if not ln.lower().startswith("dirroot")]
    lines.append("dirroot {}/results".format(a.label))
    par = os.path.join(deck, "{}.par".format(a.label))
    with open(par, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.makedirs(os.path.join(deck, a.label), exist_ok=True)
    cli, ver = load_boann(os.path.abspath(a.hydro))
    stats = os.path.join(deck, a.label, "stats.json")
    t0 = time.time()
    os.chdir(deck)
    rc = cli.main(["boann", "run", os.path.basename(par), "--solver", a.solver, "--backend",
                   a.backend, "--stats-json", stats, "-q"])
    info = dict(label=a.label, solver=a.solver, boann=ver.BOANN_VERSION, backend=a.backend,
                wall_s=round(time.time() - t0, 1), rc=rc,
                threads=os.environ.get("DAMSAFETY_MF_THREADS") or os.environ.get("OMP_NUM_THREADS"))
    with open(os.path.join(deck, a.label, "run.json"), "w") as f:
        json.dump(info, f, indent=1)
    print(json.dumps(info))
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
