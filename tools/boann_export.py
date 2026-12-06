#!/usr/bin/env python3
"""Assemble the standalone Boann repository tree from this repository:
DamSafety_Core/boann -> OUT/boann, and tools/boann_repo/* (launcher, tests, CI, pyproject,
README) -> OUT. Refuses a non-empty OUT unless --force (then replaces what it writes).

    python3 tools/boann_export.py /tmp/boann_repo [--force]

DamSafety_Core/boann in this repository is the copy people edit (Nick, 2026-12-06); the private
boann repository is a re-export. At each release: export from the released commit into a clone
of the boann repo (--force), run its tests (python3 tests/run_tests.py), and commit as
"Boann <BOANN_VERSION>". DamIT keeps vendoring DamSafety_Core/boann by commit (its BOANN.lock).
"""
import argparse
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "DamSafety_Core", "boann")
KIT = os.path.join(ROOT, "tools", "boann_repo")
IGNORE = shutil.ignore_patterns("__pycache__", "prebuilt", "*.pyc", "*.so", "*.dylib", "*.dll")


def export(out, force=False):
    if os.path.isdir(out) and os.listdir(out) and not force:
        raise SystemExit("{} is not empty (use --force)".format(out))
    os.makedirs(out, exist_ok=True)
    dst = os.path.join(out, "boann")
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(PKG, dst, ignore=IGNORE)
    for name in os.listdir(KIT):
        if name == "__pycache__":
            continue
        src, to = os.path.join(KIT, name), os.path.join(out, name)
        if os.path.isdir(src):
            if os.path.isdir(to):
                shutil.rmtree(to)
            shutil.copytree(src, to, ignore=IGNORE)
        else:
            shutil.copy2(src, to)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    print("wrote " + export(os.path.abspath(a.out), a.force))
    return 0


if __name__ == "__main__":
    sys.exit(main())
