"""0.70.0: tool 4's structure key is the Runner's sid_key, including a Finder id.

No QGIS. Run from the repo root:
    python3 DamSafety_Screening/tests/test_breach_line_key.py
"""
import importlib.util
import os


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    # Screening 0.80.0: core/breach_dir.py is the shim onto the vendored damsuite-core module,
    # which puts that module in sys.modules under this name
    return sys.modules[name]


def main():
    bd = load("breach_dir_key", os.path.join(ROOT, "DamSafety_Screening", "core", "breach_dir.py"))
    dl = load("dwr_lines_key", os.path.join(ROOT, "DamSafety_Runner", "core", "dwr_lines.py"))
    cases = (2645, "2645", "02645", 2645.0, "DWR-2645", "dwr_02645", "DWR 2645",
             "", None, "A12", "FIND-3BCA9743", "find-3bca9743", "POND-0000ABCD",
             "XING-FFFFFFFF", "WATER-12345678", "FIND-3BCA974", "Interstate Ave")
    for v in cases:
        assert bd.structure_key(v) == dl.sid_key(v), (v, bd.structure_key(v), dl.sid_key(v))
    fields = bd.id_fields_present(["name", "structure_id", "find_id"], "structure_id")
    assert fields[0] == "structure_id" and "find_id" in fields, fields
    assert bd.line_structure_keys(["", "find-3bca9743"]) == ["FIND-3BCA9743"]
    assert bd.line_structure_keys(["DWR-2645", "FIND-AAAAAAAA", "not-an-id"]) == [
        "2645", "FIND-AAAAAAAA"]
    assert bd.id_fields_present(["NAME", "FIND_ID"], "structure_id") == ["FIND_ID"]
    assert bd.structure_key("FIND-3BCA9743") == "FIND-3BCA9743"
    assert bd.structure_key("DWR-2645") == "2645"
    print("ok", len(cases), "keys")


if __name__ == "__main__":
    main()
