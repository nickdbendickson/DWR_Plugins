# -*- coding: utf-8 -*-
"""Hazard 2.28.0 (issue #563): the automatic pack search finds a format-2 pack folder
(ND_Dam_Suite_Pack, manifest.json) only when it finds exactly one, and only when no format-1
pack (nd_offline_pack.sqlite / .zip) is found first. Two or more format-2 packs: none is used
and a warning names them, so nobody is switched between packs without noticing.

Tiny synthetic packs in a temp folder (test_pack_format2's builders); nothing else is read.
    python3 DamSafety_Hazard/tests/test_pack_discover_format2.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import QgsApplication  # noqa: E402
_app = QgsApplication.instance() or QgsApplication([], True)
_app.initQgis()

from DamSafety_Hazard import download as DL               # noqa: E402
import test_pack_format2 as T2                            # noqa: E402

FAILS = []


def expect(cond, what):
    print("{} {}".format("ok  " if cond else "FAIL", what))
    if not cond:
        FAILS.append(what)


def main():
    tmp = tempfile.mkdtemp(prefix="pack_discover_")
    saved = {k: os.environ.get(k) for k in ("ND_DAM_SUITE", "NDSUITE_HOME", "NDSUITE_SETTINGS")}
    warned = []
    real_log = DL.log_message
    DL.log_message = lambda msg, *a, **k: warned.append(msg)
    try:
        for k in saved:
            os.environ.pop(k, None)
        a = os.path.join(tmp, "suite_a")
        b = os.path.join(tmp, "suite_b")
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        T2.build_v2(os.path.join(a, "ND_Dam_Suite_Pack"))
        T2.build_v2(os.path.join(b, "offline", "ND_Dam_Suite_Pack"))

        expect(DL.discover_format2_pack([empty], data_folder="") == "",
               "no format-2 pack -> nothing")
        one = DL.discover_format2_pack([a], data_folder="")
        expect(one == os.path.join(a, "ND_Dam_Suite_Pack"), "one format-2 pack -> that folder")
        expect(DL.discover_format2_pack([], data_folder=os.path.join(a, "ND_Dam_Suite_Pack"))
               == os.path.join(a, "ND_Dam_Suite_Pack"),
               "the suite data folder that IS the pack -> that folder")
        expect(DL.discover_format2_pack([a], data_folder=a) == one,
               "the same pack found twice (root and data folder) counts once")
        n = len(warned)
        expect(DL.discover_format2_pack([a, b], data_folder="") == "",
               "two format-2 packs -> none is chosen")
        expect(len(warned) == n + 1 and "2 format-2 offline packs" in warned[-1],
               "two format-2 packs -> one warning naming them")
        DL.discover_format2_pack([a, b], data_folder="")
        expect(len(warned) == n + 1, "the warning is given once")

        # discover_pack: a format-1 pack wins; else the one format-2 pack
        os.environ["ND_DAM_SUITE"] = a
        saved_df = DL.discover_format2_pack.__defaults__
        DL.discover_format2_pack.__defaults__ = ((), "")      # no suite data folder here
        try:
            expect(DL.discover_pack() == one, "discover_pack: only a format-2 pack -> it is used")
            v1 = T2.build_v1(os.path.join(a, "offline"))
            expect(DL.discover_pack() == v1, "discover_pack: a format-1 pack is still found first")
        finally:
            DL.discover_format2_pack.__defaults__ = saved_df
    finally:
        DL.log_message = real_log
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n{} failure(s)".format(len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
