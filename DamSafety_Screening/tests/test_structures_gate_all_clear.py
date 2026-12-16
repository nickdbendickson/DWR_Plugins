"""Tool 7 structures gate: buildings mode with every dam a triage clear (Screening 0.79.1).

With a structure layer, and every dam skipped as a triage clear, no dam is left to test. The
gate used to fail the whole run as an "extent mismatch". It now passes, because there is no
study extent. Run from the repo root:
    python3 DamSafety_Screening/tests/test_structures_gate_all_clear.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
from nd_dam_screening.algorithms import run_breach_sim as rbs  # noqa: E402


class _Crs(object):
    def isValid(self):
        return True


class _Layer(object):
    """A structure layer with a valid CRS and one feature."""

    def __init__(self, n=1):
        self.n = n

    def sourceCrs(self):
        return _Crs()

    def getFeatures(self, request=None):
        return iter([object()] * self.n)

    def featureCount(self):
        return self.n


def main():
    gate = rbs._structures_gate(_Layer(), [{"dam_id": "DWR-9", "skip": "triage"}], 1500.0)
    assert gate["status"] == "ok", gate
    print("ok  all dams triage clear: structures gate passes")
    print("OK")


if __name__ == "__main__":
    main()
