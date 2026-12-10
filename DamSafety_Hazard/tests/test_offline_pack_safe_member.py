"""Hazard/Data format-1 zip unpack must refuse Windows drive-relative escapes (audit F26).

Mirrors DamSafety_Core/tests/test_offline_pack_safety.py against the plugin-local offline_pack
(kept byte-identical with DamSafety_Data/offline_pack.py).

    python3 DamSafety_Hazard/tests/test_offline_pack_safe_member.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from DamSafety_Hazard import offline_pack as op  # noqa: E402


def test_safe_member():
    assert op._safe_member("packroot/sub/file.gpkg")
    assert not op._safe_member("packroot/sub/D:evil.gpkg")
    assert not op._safe_member("../evil")
    assert not op._safe_member("/etc/passwd")
    assert not op._safe_member("a/../../b")
    assert not op._safe_member("C:/windows/system32")


def main():
    test_safe_member()
    print("test_offline_pack_safe_member: all tests passed")


if __name__ == "__main__":
    main()
