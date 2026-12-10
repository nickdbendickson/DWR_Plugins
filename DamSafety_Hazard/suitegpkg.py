# -*- coding: utf-8 -*-
"""EPSG:5070 projection and GeoPackage helpers — re-export of Core's suitegpkg.

Audit F29: Hazard used to ship a drifted copy of DamSafety_Core/damsuite/suitegpkg.py.
Call sites keep `from . import suitegpkg`; edit the Core module only.
"""
from DamSafety_Core.damsuite.suitegpkg import *  # noqa: F401,F403
from DamSafety_Core.damsuite.suitegpkg import _read_wkb  # noqa: F401  (suite_algorithms)
