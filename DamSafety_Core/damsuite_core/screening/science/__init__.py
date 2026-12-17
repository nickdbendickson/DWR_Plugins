"""Screening science that imports no QGIS.

Byte-identical copies of DamSafety_Screening/core: grid helpers, breach
direction and hydrograph, storage, reservoir, domain, hydro-conditioning,
triage, the estimate step, the LISFLOOD-FP deck writers (solver_io), the
built-in shallow-water engine (fv_engine), plain failure notes (errors), the
inventory, dugout and proposed-dam modules, and the DEM download helpers
(dem_zunit, nd_counties with nd_counties.geojson and nd_outline_5070.json,
proj_offline, terrain, solve_gate, warp_opts, lidar_tnm). structure_flags,
gdalsafe, layout and midcrest are the same kind of copy from elsewhere in the
plugins; SOURCE.json `paths` names those files. screening/dem_download.py
calls its helpers as siblings; the pinned bytes are not edited to do that.

Do not edit them here: change the plugin's copy, then run
tools/sync_screening_science.py so the two stay one copy. The test
tests/test_sci_source.py fails if a file and SOURCE.json disagree.
"""
