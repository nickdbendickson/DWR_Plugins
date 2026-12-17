"""Byte copies of DamSafety_Core/damsuite files the pinned science imports.

The science files do ``from ..damsuite import <name>``. From
``damsuite_core.screening.science`` that is this package:

* gdalsafe       science/lidar_tnm.py
* tm11_curves    science/nd_hazard.py (the digitized ACER TM 11 table)
* nodata_sample  science/nd_hazard.py (the 20 m NoData-receptor rule)
* suitegpkg      science/aadt_join.py (pure sqlite3 GeoPackage reader)

Each file is the Core copy at DWR_Plugins
7e7a1cc0d270059fed43919092762d06028b4fb9, unedited. tools/sync_screening_science.py
writes them and records their hashes under "damsuite" in science/SOURCE.json.
"""
