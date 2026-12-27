# DamSafety Hazard Lite 0.1.2

A small QGIS plugin: breach depth and velocity rasters in, hmax / vmax at every 911-addressed
structure, overtopped road and inundated railroad out, plus the ND hazard class from
ND Dam Safety Standards REG_05.2026 Section 5.2. One Processing tool, no custom window.

**Size:** 4 Python files, about 690 lines (`core.py` 520, `plugin.py` 100, `tm11.py` 72), against
about 80,600 lines in DamSafety_Hazard. Only GDAL / OGR and numpy, so `core.run()` also runs outside QGIS.

## Inputs (all from the ND Dam Suite offline pack by default)

| Input | Pack layer | How it is used |
|---|---|---|
| Max depth, max velocity | breach run rasters | ft and ft/s (tick the box for m and m/s) |
| 911 address points | `NDGISHUB_address_points` | each point is a habitable site; `LOT` points are skipped |
| FEMA occupancy | `USA_Structures.PRIM_OCC` / `OCC_CLS` | a point on a FEMA "Agriculture" outline is dropped as an out-building (5.2.1.1), unless the 911 point or occupancy marks a dwelling. On by default; a switch keeps them |
| Structure outlines | `USA_Structures` (FEMA) | the outline holding the point, else the nearest within 30 ft; every cell the outline touches is sampled; no outline = 20 ft circle, flagged |
| Roads | `ND_roads_NG911` | sampled every half cell; each wet run (>= 0.1 ft) is one spot at its deepest point |
| Traffic | `NDDOT_traffic_counts` | the nearest station that sits on the same named road, within 1 mile |
| Railroads | `NARN_rail_lines` | abandoned / removed / trail lines skipped |
| Crown (0.1.1) | `WSE (Max).tif`, 1 m DEM | a wet road / rail stretch counts only where the max WSE is above the centreline crown of the 1 m DEM (bridge / notch cuts masked); no WSE or DEM: the depth raster, noted |
| Bridges (0.5.0, optional) | `NBI_bridges`, `OSM_crossings` | a wet stretch on a bridge counts only where the max WSE is above the deck or approach crown; see *Bridges* below |
| Trains/day | `FRA_grade_crossings` | highest day + night + switching count of the same railroad within 3 miles |

## Rules (REG_05.2026 Section 5.2, as the ND Dam Hazard plugin codes them)

- **High**: a habitable structure in the high danger zone of Fig. 5.1 (houses) or Fig. 5.2
  (mobile homes, from FEMA "Manufactured Home" or a 911 Place_Type that means one: "MOBILE HOME",
  "TRAILER", "MANUFACTURED HOME", "MHP" ..., the spellings DamSafety Hazard uses) [5.2.1.1]. A habitable structure in the
  judgment zone is **ND MEDIUM by rule** (0.1.2, PierreD 2026-11-03, as DamSafety Hazard does); only
  structures above the high line drive High. The old "count the judgment zone as High" setting is
  kept as an option, off by default. An overtopped Interstate or road with AADT > 2,000
  [5.2.1.2]. An inundated passenger line (NARN PASSNGR A, B or C; T, tourist, is not), or a
  freight line with 10 or more trains/day [5.2.1.3].
- **Medium**: a habitable structure in the judgment zone, by rule [5.2.1.1]; a habitable structure inundated to any degree (>= 0.1 ft) [5.2.2]; an overtopped US or State
  highway, or a road with AADT 500 to 2,000 [5.2.1.2]; any other inundated railroad [5.2.1.3].
- **Low**: none of these. An overtopped public road with no NDDOT count is Low pending a real
  count and is flagged to verify (0.2.5, as the Runner and Hazard); an AADT of 0 is no count.

Road names are read by the same rules as the Runner and DamSafety Hazard (0.3.0): 'US 2', 'ND 23',
'State Hwy 22', 'Highway 23' and the NG9-1-1 shields USHY / STHY are US / State highways;
'County Highway 12', 'Co Hwy 12', 'Township Highway 3' and a street such as 'Highway Ave' are
local roads; 'I-94', 'Interstate 29', 'BUS Interstate 94' are interstates, 'Interstate Ave' is not.
The test (`tests/test_core.py`) checks these texts against the Runner's own functions.

A structure's zone comes from its peak depth with the peak velocity over its wet cells (depth >= 0.1 ft),
even when they come from different cells (TM 11 practice, PierreD 2026-11-01). It is never less severe than
any one wet cell's own depth and velocity on the chart; dry cells (< 0.1 ft) are not read. The table
reports hmax and vmax over the outline, and the peak depth and peak wet velocity the zone is read at
(gov_depth_ft, gov_vel_fps).
Velocity unknown: when no wet cell of a structure has a velocity value (all NaN / nodata), the zone
is read on the peak depth alone, `gov_vel_fps` and `vmax_fps` are blank, `velocity_unknown` is 1 in
`structures.csv` / the gpkg, and the summary's Verify list counts these structures. A dry cell's
velocity is never used.
The chart table is a verbatim copy of `damsuite/tm11_curves.py` (signed off by the dam safety engineer, 2026-10-12).

## Bridges (0.5.0)

Water flowing under a bridge does not flood the road or railroad above it. Lite finds bridges in
`NBI_bridges.gpkg` and `OSM_crossings.gpkg`, beside the road or rail layer, in a `roads` folder there,
or in the `roads` folder one level up. A line matches a mapped bridge of the same kind (road or rail)
only when it passes within 50 ft of the bridge point. On a railroad, Lite also finds unmapped openings
in the 1 m DEM: at least 1.5 m below the ground within 40 m on both sides, with a steep side. An
unmapped dip in a road is still read as the road. Culverts and fords are not treated as bridges.

The deck is estimated from the approaches. If the water does not rise above it, `line_crown_check.csv`
reports `under bridge, dry deck` and the stretch is not counted. With no WSE or 1 m DEM, a mapped
bridge gets the same decision and a note to verify it; check those rows. Unlike full Hazard, Lite does
not read bridge tags from the road or rail layer itself.

## Outputs (output folder)

- `hazard_summary.md`: the class, the reasons with section numbers, the items to verify, and tables.
- `hazard_lite.gpkg`: `structures` (outlines), `road_spots`, `rail_spots` (points at the deepest spot), loaded into the project.
- `structures.csv`, `roads.csv`, `railroads.csv` (0.1.1: depth basis, crown, WSE, freeboard), `line_crown_check.csv` (every wet stretch, counted or not, and why).

## Left out on purpose (compared with DamSafety_Hazard)

NSI and the habitability rules, lives in jeopardy (TM 11 Table 1), the sole-access road network,
lifeline facilities, the bridges and culverts inventory (Lite still checks dry bridge decks, above), dams in series, future development, EAP products, map book,
PDF report, the spreadsheet plots, downloads, history, review tabs. The summary lists the 5.2 / 5.3 items
it does not screen so the engineer reviews them.

## Absaraka Dam check (run of 2026-10-19, 20 m cells)

Ran in 3.5 s in QGIS 3.34.4 through `qgis_process`.

| | Hazard Lite | DamSafety / ND Hazard 2.32.0 |
|---|---|---|
| ND class | High | High |
| Judgment-zone structures | 10 | 5 |
| Inundated habitable structures | 165 | 104 |
| High roads (AADT > 2,000) | 5: Governors Dr, Langer Ave S | 5: the same |
| Medium roads | 16 | 16 |
| High rail stretches (BNSF KO) | 11 | 12 |

Lite finds more structures because every 911 point counts (no NSI rules) and because a 20 m cell
that only touches an outline is sampled. Example: 101 3rd Ave N reads 3.44 ft here and 2.27 ft in the full plugin.
FEMA "Agriculture" out-buildings are excluded by default (5.2.1.1); on Absaraka the flood reaches a town, so none were dropped.

## Window

Plugins menu > DamSafety Hazard Lite > DamSafety Hazard Lite… opens a one-window form built from the
shared `DamSafety_Core/ui` widgets (info banner, stage pills, CheckPanel, bold Classify beside Check inputs,
▸ Log fold, ⚙ gear), so it matches the other DamSafety windows (docs/gui-grammar.md, checked by
tools/gui_lint.py). The Processing tool stays, so the same run also works headless.

## Install

Copy the `DamSafety_HazardLite` folder into the QGIS plugins folder (or Plugins > Install from ZIP), enable it,
then Processing Toolbox > DamSafety Hazard Lite > Classify dam hazard. The pack folder defaults to the suite's
`ndsuite/pack_path` setting.
