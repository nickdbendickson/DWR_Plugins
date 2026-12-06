#!/usr/bin/env python3
"""Boann's speed test (DamSafety_Core/boann/hydro/bench.py) on a computer that has no C++ compiler
but does have Boann's prebuilt CPU libraries under DamSafety_Core/boann/hydro/prebuilt/<platform>/
(a Windows computer with a release zip, or .github/workflows/boann-windows-speed.yml).

bench.py runs the CPU build only when it finds a compiler, even where a prebuilt library would be
used; here the CPU build runs whenever that folder exists. Same arguments as bench.py, plus the
suite's own: --lisflood PATH (else NDBREACH_LISFLOOD, else one found in a QGIS profile) and
--threads N, passed to bench.py as --ref-exe / --ref-threads (Boann itself names no other model).

    python tools/boann_bench_prebuilt.py --size medium --lisflood lisflood.exe"""
import glob
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from DamSafety_Core.boann.hydro import backends as be   # noqa: E402
from DamSafety_Core.boann.hydro import bench            # noqa: E402

if os.path.isdir(os.path.join(be.PREBUILT_DIR, be.platform_tag())):
    _find = be.find_compiler
    be.find_compiler = lambda: _find() or "prebuilt"


def _find_lisflood():
    pats = [os.path.expanduser("~/Library/Application Support/QGIS/QGIS3/profiles/*/python/"
                               "plugins/*/bin/macos-arm64/lisflood"),
            os.path.expanduser("~/.local/share/QGIS/QGIS3/profiles/*/python/plugins/*/bin/"
                               "linux-x64/lisflood")]
    for p in pats:
        for f in sorted(glob.glob(p)):
            if os.access(f, os.X_OK):
                return f
    return None


def translate(argv):
    """bench.py arguments from this tool's: --lisflood / --threads become --ref-exe /
    --ref-threads; with no --lisflood, NDBREACH_LISFLOOD or a QGIS profile's LISFLOOD-FP."""
    out, lf, i = [], None, 0
    while i < len(argv):
        a = argv[i]
        if a in ("--lisflood", "--threads") and i + 1 < len(argv):
            if a == "--lisflood":
                lf = argv[i + 1]
            else:
                out += ["--ref-threads", argv[i + 1]]
            i += 2
            continue
        out.append(a)
        i += 1
    lf = lf or os.environ.get("NDBREACH_LISFLOOD") or _find_lisflood()
    if lf and "--ref-exe" not in out:
        out += ["--ref-exe", lf]
    return out


if __name__ == "__main__":
    bench.main(translate(sys.argv[1:]))
