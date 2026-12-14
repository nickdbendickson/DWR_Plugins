#!/usr/bin/env python3
"""Run one slice of the Runner's own test suite (CI sharding), without touching the suite.

`python3 -m nd_breach_runner.tests.run_tests` runs every registered test one after another and
is by far the longest step of every CI job (35-45 minutes of the 60+). The tests are independent
of each other, so CI cuts that into slices that run as parallel jobs:

    python3 tools/ci_runner_shard.py --shard 2/4            # the 2nd of 4 slices (the fast tests)
    python3 tools/ci_runner_shard.py --models --shard 1/1   # as run_tests.py --models
    python3 tools/ci_runner_shard.py --models-smoke         # the gmsh tests + a few cheap model tests
    python3 tools/ci_runner_shard.py --verify 4             # slices 1..4 are disjoint and complete

It imports run_tests.py, lets it register every test (the same import path as the unsplit run),
keeps the tests assigned to the slice, and then calls run_tests.main() unchanged: same output,
same Skip handling, same non-zero exit on a failure.

The split balances run time: tests are taken slowest first and each goes to the slice with the
least load so far. The load of a test is its entry in ci_runner_shard_weights.json (seconds, the
tests of 1 s or more, measured on 2026-12-14) or a small default, so a test not listed there
still lands somewhere, and the split only gets uneven, never incomplete, as the suite grows.
Re-measure when a slice drifts far from the others (the file is plain data; nothing else reads
it). The registry order is deterministic (run_tests.py's own tests first, then tests/test_*.py by
module name), so every slice of a run computes the same split. `--verify` is a fast-checks gate:
it fails if the slices overlap or do not add up to the whole registry, so a test can never fall
between two slices.
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The pull request model lane (ci.yml `model-tests`) runs two things: the fast tests that need
# gmsh (python-gmsh is only installed in that lane's conda environment, so nowhere else do they
# run; they are the tests whose name or module mentions gmsh), and these real-model tests, which
# are cheap (LISFLOOD-FP only: no ANUGA, no multi-minute run). The nightly workflow
# (model-tests.yml) runs every model test. Names must exist: a rename in the suite fails this
# script instead of silently shrinking the smoke run.
MODEL_SMOKE = (
    "lisflood_check",
    "stock_lisflood_is_refused",
    "wrong_dem_units_are_caught",
    "short_breach_reaches_lisflood",
    "workflow_lisflood_extends_domain",
)


def is_gmsh_test(fn):
    return "gmsh" in fn.__name__ or "gmsh" in fn.__module__


def parse_slice(text):
    try:
        i, n = (int(x) for x in text.split("/"))
    except ValueError:
        raise argparse.ArgumentTypeError("expected I/N, e.g. 2/4")
    if not 1 <= i <= n:
        raise argparse.ArgumentTypeError("I must be between 1 and N")
    return i, n


DEFAULT_WEIGHT = 0.05   # seconds: what a test not in the weights file is assumed to take


def _weights():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ci_runner_shard_weights.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}


def _key(fn):
    return fn.__module__.rsplit(".", 1)[-1] + "." + fn.__name__


def pick(tests, i, n):
    """Slice i of n (1-based): longest-processing-time-first over the tests' weights."""
    weights = _weights()
    order = sorted(range(len(tests)),
                   key=lambda pos: (-weights.get(_key(tests[pos]), DEFAULT_WEIGHT), pos))
    load = [0.0] * n
    mine = []
    for pos in order:
        k = min(range(n), key=lambda s: (load[s], s))
        load[k] += weights.get(_key(tests[pos]), DEFAULT_WEIGHT)
        if k == i - 1:
            mine.append(pos)
    return [tests[pos] for pos in sorted(mine)]


def load():
    sys.path.insert(0, ROOT)
    from nd_breach_runner.tests import run_tests as rt
    from nd_breach_runner.tests.registry import TESTS, MODEL_TESTS
    # the same environment main() sets before it imports the extra modules
    os.environ.setdefault("NDBREACH_BASEMAP_OFFLINE", "1")
    os.environ.setdefault("NDBREACH_BASEMAP_CACHE", "off")
    rt._load_extra_test_modules()
    return rt, TESTS, MODEL_TESTS


def verify(n):
    _, tests, models = load()
    for label, registry in (("tests", tests), ("model tests", models)):
        names = [f"{fn.__module__}.{fn.__name__}" for fn in registry]
        if len(set(names)) != len(names):
            dup = sorted({x for x in names if names.count(x) > 1})
            print(f"FAIL: duplicate {label}: {dup[:5]}")
            return 1
        seen = []
        for i in range(1, n + 1):
            seen += [f"{fn.__module__}.{fn.__name__}" for fn in pick(registry, i, n)]
        if sorted(seen) != sorted(names):
            print(f"FAIL: the {n} slices of the {label} do not add up to the registry")
            return 1
        sizes = [len(pick(registry, i, n)) for i in range(1, n + 1)]
        print(f"ok: {len(registry)} {label} in {n} slices {sizes}")
    smoke_missing = [s for s in MODEL_SMOKE if s not in {fn.__name__ for fn in models}]
    if smoke_missing:
        print("FAIL: MODEL_SMOKE names no model test: " + ", ".join(smoke_missing))
        return 1
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", type=parse_slice, default=(1, 1), metavar="I/N")
    ap.add_argument("--models", action="store_true", help="also run the real-model tests")
    ap.add_argument("--models-smoke", action="store_true",
                    help="run only the gmsh tests of the fast suite and the cheap real-model tests")
    ap.add_argument("--verify", type=int, metavar="N", help="check N slices cover the registry")
    args = ap.parse_args(argv)
    if args.verify:
        return verify(args.verify)

    rt, tests, models = load()
    all_modules = {fn.__module__ for fn in tests + models}
    original_silent = rt.silent_test_modules
    rt.silent_test_modules = lambda on_disk, registered, prefix="nd_breach_runner.tests.": \
        original_silent(on_disk, all_modules, prefix)

    i, n = args.shard
    if args.models_smoke:
        missing = [s for s in MODEL_SMOKE if s not in {fn.__name__ for fn in models}]
        if missing:
            print("FATAL: MODEL_SMOKE names no model test: " + ", ".join(missing))
            return 1
        models[:] = [fn for fn in models if fn.__name__ in MODEL_SMOKE]
        tests[:] = [fn for fn in tests if is_gmsh_test(fn)]
        sys.argv = [sys.argv[0], "--models"]
    else:
        tests[:] = pick(tests, i, n)
        models[:] = pick(models, i, n)
        sys.argv = [sys.argv[0]] + (["--models"] if args.models else [])
    print(f"ci_runner_shard: slice {i}/{n}: {len(tests)} fast tests"
          + (f", {len(models)} model tests" if args.models or args.models_smoke else ""))
    return rt.main()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
