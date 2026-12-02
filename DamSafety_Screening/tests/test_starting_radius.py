"""First clip for a larger reservoir, and ND00199 stays at 1,500 m.

Run: FAKE_QGIS_FLAVOR=3.40 PYTHONPATH=tests/qgis_mock:. python3 tests/test_starting_radius.py
from DamSafety_Screening, or with the parent of the plugin on PYTHONPATH as below.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from nd_dam_screening.core.domain import AF_M3, first_clip_radius_m, starting_radius_m  # noqa: E402

# ND00199 / DWR-2801: DWR maximum 1,615.5 ac-ft, 27.5 ft. Sunny-day volume is not larger.
ND = 1615.5 * AF_M3
assert starting_radius_m(ND) == 1500.0
assert starting_radius_m(None) == 1500.0
assert starting_radius_m(0) == 1500.0
assert starting_radius_m(5000.0 * AF_M3) == 1500.0
assert starting_radius_m(5000.0 * AF_M3 + 1.0) == 3000.0
assert starting_radius_m(20000.0 * AF_M3) == 3000.0
assert starting_radius_m(20000.0 * AF_M3 + 1.0) == 6000.0
# the 42,240 ft cap still wins
assert starting_radius_m(50000.0 * AF_M3, rmax_m=2000.0) == 2000.0
# a cached clip is not resized, including one a little under 1,500 m
assert first_clip_radius_m(ND, 12874.0, cached_half_m=1474.0) == 1474.0
assert first_clip_radius_m(ND, 12874.0, cached_half_m=None) == 1500.0
assert first_clip_radius_m(50000.0 * AF_M3, 12874.0, cached_half_m=None) == 6000.0
print("starting radius ok", round(ND, 1), "m3 ->", starting_radius_m(ND), "m")
