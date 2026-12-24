#!/usr/bin/env python3
"""tools/boann_export.py replaces the standalone repository's tests/ with tools/boann_repo/tests,
so a test kept only in the standalone repository is deleted by the next export. This checks what
the kit must hold and what an export writes, with no QGIS and no compiler:

  * an export carries every kit test file, byte for byte, and nothing else under tests/;
  * the kit's tests/common.py has the helpers the ported modules import (Skip, need_cpu_build,
    need_osgeo, kernel_source), and every `from common import X` in the kit resolves;
  * the kit's tests never import the host (nd_breach_runner, damsuite, DamSafety_*): they run in the
    standalone repository, and they are not collected by any DamSafety_Runner run (the Runner keeps
    its own test_boann_*.py originals; run_tests.py there only walks DamSafety_Runner/tests).

    python3 tools/test_boann_export.py
"""
import ast
import filecmp
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import boann_export  # noqa: E402

KIT_TESTS = os.path.join(boann_export.KIT, "tests")
HOST_RE = re.compile(r"^(nd_breach_runner|damsuite|DamSafety\w*)(\.|$)")
REQUIRED_HELPERS = ("Skip", "need_cpu_build", "need_osgeo", "kernel_source")


def _py_files(folder):
    return sorted(n for n in os.listdir(folder) if n.endswith(".py"))


def _tree(path):
    with open(path, encoding="utf-8") as f:
        return ast.parse(f.read(), path)


def test_export_writes_the_kit_tests_exactly():
    with tempfile.TemporaryDirectory() as out:
        boann_export.export(out, force=True)
        got = os.path.join(out, "tests")
        have = sorted(os.listdir(got))
        want = sorted(n for n in os.listdir(KIT_TESTS) if n != "__pycache__")
        assert have == want, (set(have) ^ set(want))
        for name in want:
            assert filecmp.cmp(os.path.join(got, name), os.path.join(KIT_TESTS, name),
                               shallow=False), name


def test_kit_has_the_ported_boann_tests():
    names = _py_files(KIT_TESTS)
    for must in ("common.py", "run_tests.py", "test_grid.py", "test_package.py",
                 "test_boann_metal_features.py", "test_culvert_breakline_seal.py",
                 "test_boann_losses_more.py", "test_boann_return_flow.py"):
        assert must in names, must
    assert len([n for n in names if n.startswith("test_")]) >= 50, len(names)


def test_common_has_the_helpers_every_module_imports():
    body = _tree(os.path.join(KIT_TESTS, "common.py")).body
    defined = {n.name for n in body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    defined |= {t.id for n in body if isinstance(n, ast.Assign)   # and its constants (KERNEL_DIR)
                for t in n.targets if isinstance(t, ast.Name)}
    for h in REQUIRED_HELPERS:
        assert h in defined, "tests/common.py lacks " + h
    for name in _py_files(KIT_TESTS):
        for node in ast.walk(_tree(os.path.join(KIT_TESTS, name))):
            if isinstance(node, ast.ImportFrom) and node.module == "common":
                for a in node.names:
                    assert a.name in defined or a.name == "*", (name, a.name)


def test_kit_tests_do_not_import_the_host():
    for name in _py_files(KIT_TESTS):
        for node in ast.walk(_tree(os.path.join(KIT_TESTS, name))):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                mods = [node.module]
            for m in mods:
                assert not HOST_RE.match(m), "{} imports the host module {}".format(name, m)


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for n, f in tests:
        f()
        print("ok    " + n)
    print("{} passed".format(len(tests)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
