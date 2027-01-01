# DamSafety Data (QGIS 3.28+ plugin)

Keeps an offline copy of North Dakota structure and building-footprint data on this computer
and downloads a new copy only when a source actually changes; builds and maintains the suite's
offline pack (`ND_Dam_Suite_Pack`); downloads NAIP imagery around dams. Part of the DamSafety
suite (install order Setup, Data, Runner, Hazard; the repository README has the three install
routes). The update engine and the source list are the shared `damsuite/updatecore.py` and
`damsuite/updatesources.py` (`core.py` / `sources.py` here are shims), the same code as the ND
Data Updater of the nd_hazard fork.

## Install

1. In QGIS: **Plugins > Manage and Install Plugins…**, either from the DamSafety plugin
   repository (`https://nickdbendickson.github.io/DWR_Plugins/plugins.xml`, added under
   *Settings*) or **Install from ZIP** with `DamSafety_Data_<version>.zip` from the GitHub
   Release.
2. The plugin appears under **Plugins > Dam safety > Data** and as a toolbar button
   (*Check for updates now*). Its map services are added to the QGIS Browser as
   `DamSafety: …` connections once (WMS/WMTS, XYZ, ArcGIS REST: USGS 3DEP / 3DHP, NLCD, ND GIS
   Hub, DWR MapService, NID, NTAD, FEMA NFHL, SARP, NAIP and the ones you add).

## Use (Plugins > Dam safety > Data)

- **Check for updates now** (also the toolbar button): checks every dataset that is turned on.
  The first run downloads everything; later runs download only what changed. Progress shows in
  the task bar at the bottom of the QGIS window and can be cancelled there.
- **Add North Dakota layers to the project**: adds the downloaded layers to a
  "North Dakota data" group.
- **Open data folder**: opens the folder in the file manager.
- **Settings and status…**: data folder, automatic checks (off until you turn them on; then
  about 20 s after QGIS starts and hourly, never more often than *Check at most every*, default
  24 h), which datasets to keep, the NSI version, and when each dataset was last updated and
  checked. The window fits an 800x600 screen (its body scrolls).
- **Build offline pack…** and **Download imagery for these dams…**: below.

Where the data is stored (first that applies):

1. The folder you choose in **Settings and status…**.
2. `<suite data folder>/structures/` when the dam suite's data folder is set
   (`ndsuite/data_folder`, DamSafety Setup). A folder inside the offline pack (`ND_Dam_Suite_Pack`)
   or one that can't be written is skipped, with a message.
3. `~/Documents/ND Structure Data`.

If `~/Documents/ND Structure Data` already holds downloads and the suite's `structures/` folder
is empty, Data keeps using the old folder and shows a one-line notice. To share the data with the
suite, close QGIS and move that folder's contents into `structures/`. Nothing is moved
automatically.

## Datasets

| Dataset | Default | Folder | How changes are detected |
|---|---|---|---|
| National Structure Inventory (all 53 counties, NSI 2026 and 2022 merged, from the NSI API) | on | `nsi/` | Re-downloaded every 30 days (adjustable); replaced only if the structures changed |
| Microsoft building footprints (`NorthDakota.geojson`) | on | `microsoft_footprints/` | Server ETag / Last-Modified. Microsoft no longer updates this legacy release |
| OpenStreetMap from Geofabrik (GeoPackage; only the buildings layer is added to the project) | on | `osm/` | Geofabrik's published MD5 when there is one, else ETag / Last-Modified |
| OpenStreetMap pack layers (the five `OSM_*` layers of the offline pack: lifelines, culverts and fords, campgrounds, mobile-home parks, towns, built from Geofabrik's `.osm.pbf`, about 200 MB) | on | `osm_layers/` | Geofabrik's MD5 of the extract |
| ND 911 Site/Structure Address Points (NENA, ND GIS Hub; layer name `address_points`) | on | `address_points/` | The service's last-edit date and feature count |
| Offline pack (keep up to date): looks after the pack *Build offline pack…* made (both formats), builds missing layers, refreshes layers older than 30 days (adjustable); never fetches over a layer built from your own DWR / HIFLD files | on | the Build offline pack folder | The pack's manifest |
| USA Structures (FEMA/ORNL) | off | `usa_structures/` | Needs a download link pasted into Settings. ETag / Last-Modified |
| Overture Maps Buildings (needs `pip install overturemaps`; layer name `overture_buildings`) | off | `overture_buildings/` | Re-downloaded every 30 days (Overture publishes about monthly) |
| nsi-generator source code (`USACE-NSI/nsi-generator`, pinned commit) | off | `nsi_generator_code/` | The commit's zip (sha256 logged) |

The NSI counties are merged into one GeoPackage, `nsi/nsi_nd.gpkg`, using the
GDAL bundled with QGIS.

### NSI versions

The NSI API serves each release at its own address (`/nsiapi/nsi2026/...`,
`/nsiapi/nsi2022/...`); its unversioned address follows whatever USACE makes
the default, which became NSI 2026 in 2026. The plugin always asks for a named
version. **Settings > NSI version** chooses:

- **2026 and 2022 merged** (default). NSI point ids are not carried between
  versions, so structures are matched by location:
  - Every 2026 point is kept with its 2026 data.
  - A 2022 point with a 2026 point within the match distance (default 30 m) is
    the same structure, and the 2026 data wins. It is folded into the 2026
    point that matches best (nearest, preferring the same occupancy category:
    a 2022 house prefers the 2026 house over a slightly closer barn).
  - A 2022 point with no 2026 point nearby is kept with its 2022 data. Some are
    demolished or misplaced; keeping them is the conservative choice.
- **2026 only** or **2022 only**.

Extra fields on every point:

| Field | Meaning |
|---|---|
| `nsi_version` | `2026`, or `2022` for a structure only NSI 2022 has |
| `nsi22_fd_id`, `nsi22_occtype`, `nsi22_bldgtype` | The best-matching 2022 point (for a 2022-only point, its own values) |
| `nsi22_match_m` | Distance to that 2022 point, metres |
| `nsi22_count` | How many 2022 points were folded into this point (2022 often had several unit points on one apartment building) |
| `nsi22_mobile` | 1 if any folded 2022 point was a mobile home (occtype RES2 or bldgtype H). NSI 2026 dropped many of these. |

The one renamed field, 2022 `ground_elv_meters`, is written as the 2026
`grnd_elv_m`. `nsi/nsi_summary.json` lists point counts per county and in total.
Changing the version or the match distance rebuilds the NSI copy at the next check.

## Build offline pack… (1.5.0)

Data menu > **Build offline pack…** downloads every layer of the suite's offline pack and
writes it twice from the same download, into a folder you pick:

| Folder | Format | What reads it |
|---|---|---|
| `ND_Dam_Suite_Pack/` | 2: one GeoPackage per layer (structures, roads, railroads, lifelines, hydro, dwr, hifld, barriers, boundaries, landcover, soils), `manifest.json`, `LAYERS.txt` | Setup, Hazard, Runner, Screening |
| `nd_offline_pack/nd_offline_pack.sqlite` + `manifest.json` | 1: every vector layer in one file (no raster; the manifest's `rasters_not_included` says so) | older plugin versions |
| `ND_Dam_Suite_Pack_build/` | the work file and downloads | resume only; delete after the build if you like |

- **Sample dam (1.11.0).** A build of all layers also writes `ND_Dam_Suite_Pack/sample_dam/DWR-2801/`
  (a dam record and 10 m terrain, about 14 MB), which the Dam suite home's *Try the sample dam…*
  copies to the Dams folder. If it cannot be downloaded the build still finishes and says so.
  `python3 -m DamSafety_Data.pack_build --out <folder> --sample-only` adds it to a pack built
  earlier; `--no-sample` leaves it out.
- **All pack layers** (default) or tick the ones you want. Area: all of North Dakota, a small
  test box, or your own box.
- Optional local files: a DWR folder (needed for `DWR_unknown_structures`, which the DWR
  MapService does not publish), a HIFLD folder, an NLCD GeoTIFF.
- Run it again to finish a stopped build: finished layers are kept ("Download everything
  again" fetches all). Each manifest entry has the source URL, date, count and sha256.
- It refuses a folder that is a pack, holds a pack it did not build, or holds the pack the
  plugins read now: an existing pack is never written into.
- **Sources (PR #221, #223):**
  - **HIFLD** (fire / EMS stations, local EOCs, local law enforcement, wastewater plants): the
    Data Rescue Project's copies (portal.datarescueproject.org) kept on DataLumos / ICPSR.
    DataLumos needs a free ICPSR login and its Terms of Use, so the builder does not download
    them: download each layer (GeoJSON or shapefile zip) from its DataLumos project page
    (fire 239161, EOC 239489, law enforcement 239493, wastewater 239262 - "ICIS Wastewater
    Treatment Plants"; 240789 is a later copy of the same layer; 239290 / 239287 are only its
    SIC / NAICS code tables and are ignored) into one folder and pick it as the HIFLD folder.
    Features outside North Dakota are dropped. Without a file the layer is left out (the
    manifest's `left_out` names the page). There is no mirror fallback. Since 1.5.1 the
    manifest credits a file by what is known about it: the reference pack's four files
    (recognised by sha256) get the source its manifest records (fire / EOC / law: the HIFLD
    national shapefile from hsdl.org; wastewater: DataLumos, with a `provenance_check` note that
    the reference manifest's project 239290 is the SIC-code table, the points being 239262);
    any other file is credited as "supplied for the build" with its sha256 and
    `source_origin: not recorded`. File dates are the file's own (GeoPackage last change), not
    the day it was copied.
  - **HPMS and NDDOT, side by side.** `HPMS_ND_<year>` (FHWA HPMS, newest year that answers) and
    `NDDOT_traffic_counts` are both in the pack so their AADT can be compared; both manifests
    and LAYERS.txt say so (`note`).
  - **ND DEQ** (`nddeq/`): `NDDEQ_landfills` (permitted landfills, Division of Waste
    Management), `NDDEQ_source_water_protection_community` and
    `NDDEQ_source_water_protection_noncommunity` (drinking-water source protection areas of
    public water systems), from the ND GIS Hub (`All_Locations/MapServer` 12, 16, 17). DEQ does
    not publish wastewater / NDPDES facilities, water treatment plants or intakes as GIS layers;
    wastewater plants come from the HIFLD (EPA ICIS) layer above.
  - **3DHP replaces NHD**, keeping the names `NHD_flowlines` / `NHD_waterbodies` (the Hazard /
    Runner culvert tools and Setup look for those names). The USGS 3DHP map service
    (`3DHP_all/MapServer` 50 flowlines, 60 waterbodies) is read and `gnis_name`, `gnis_id`,
    `ftype`, `fcode` are added; the 3DHP fields stay. Since 1.5.1 it is read area by area
    (0.25 degree tiles; a tile that times out is split); only the areas 3DHP cannot serve are
    filled from the NHD service. Every feature has `hydro_src` = `3DHP` or `NHD`, and the
    manifest gives `hydro_source` (`3DHP`, `NHD` or `3DHP+NHD`), `count_3dhp` / `count_nhd`,
    the areas filled or not read (`areas`) and `fallback_reason`.
  - **SARP National Aquatic Barrier Inventory** (`barriers/`): `ABI_dams` and
    `ABI_small_barriers_surveyed` from the public API (`tool.aquaticbarriers.org/api/v1/public/
    <dams|barriers>/state?id=ND`); `ABI_road_crossings_unsurveyed` from the national
    road-crossings download (about 600 MB, cached for a week), ND rows with
    Surveyed = "not likely". Each has a `network` field (on-network / off-network) and a
    `barrier_status` flag: `present`, `removed`, `excluded` or `removed+excluded` (from the
    inventory's `removed` / `excluded` fields, which stay; removed and excluded barriers are
    kept, not dropped; the manifests count each value). Terms: credit
    NACC, SARP and NFHP; the manifests hold the citation, terms and data version.
- Each manifest entry also has the source file's sha256 and, in the work folder,
  `provenance.json` keeps them for resumed builds.
- NLCD 2021 comes from the MRLC WCS; when that is down, from the Esri Annual NLCD image
  service (year 2021, same class codes); the manifest names the source used.
- USDA soils (1.13.0): `soils/SSURGO_hydrologic_group.gpkg` (1 to 4 = A to D; 5 to 7 = A/D, B/D,
  C/D; 0 = none) and `soils/SSURGO_soil_texture.gpkg` (1 sand, 2 loamy sand, 3 sandy loam, 4 loam,
  5 silt loam, 6 sandy clay loam, 7 clay loam, 8 silty clay loam, 9 sandy clay, 10 silty clay,
  11 clay; 0 = none), 30 m on the land cover's grid. Map units: gNATSGO (SSURGO, with STATSGO2 in
  its gaps) from the SoilWeb service; attributes: USDA Soil Data Access. One value per map unit:
  its dominant-condition group, and the uppermost mineral horizon of its largest major soil. Used
  by the Runner's storm losses (`STORM_SOILS`).
- Command line: `python3 -m DamSafety_Data.pack_build --out <folder> [--bbox w,s,e,n]
  [--only NAME,...] [--hifld-folder DIR] [--list] [--verify]`.

## Download imagery for these dams… (1.5.0)

Data menu > **Download imagery for these dams…** fetches NAIP aerial imagery around each dam
of a dams layer (all of it, the selected dams, or a list of dam ids) and writes one file per
dam into `<output folder>/imagery/`:

- `<dam_id>_naip_<year>.tif`: Cloud Optimized GeoTIFF, JPEG (YCbCr, quality 85) with internal
  overviews, natural colour (NAIP bands 1-3), in the dam's NAD83 / UTM zone (EPSG 26913 or
  26914). The dam id comes from `dam_id`, `nidid`, `structure_id`, … or the field you pick.
- `manifest.json`: per dam the exportImage URL and request, the NAIP year and image names,
  resolution, box, CRS, size and sha256.
- Source: the USGS National Map NAIP Imagery ImageServer
  (`imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer`; USDA FPAC NAIP,
  0.6 m in North Dakota). Only the newest NAIP year on the dam's box is used.
- Buffer: a radius, 2.5 km by default (a 5 km square). Resolution: 0.6 m (native), 1 m or
  2 m. The box is fetched in pieces of at most 2000 × 2000 px (the server allows 4000).
- The window shows the size before downloading. Measured at Bismarck (NAIP 2023, 0.6 m,
  2.5 km): about 60 MB downloaded and 24 MB on disk per dam, about 5 minutes per dam.
- Run again to resume: a dam whose file matches the manifest (same sha256 and settings) is
  kept, and pieces already downloaded are reused. The output folder may not be (inside) a
  pack, and nothing goes into the sqlite.
- Command line: `python3 -m DamSafety_Data.imagery --dams <file> --out <folder> [--ids A,B]
  [--id-field F] [--radius 2500] [--res 0.6|1|2] [--transfer jpeg|lossless] [--estimate]`.

## When it checks

- About 20 seconds after QGIS starts, then hourly while QGIS is open, but never
  more often than **Check at most every** (default 24 hours).
- Automatic checks stay quiet unless something was downloaded or went wrong.
- Nothing runs while QGIS is closed.

## Offline behaviour

The plugin always works from the local copies. If there is no connection, the
check reports "offline" and nothing is changed. Updates are downloaded to a
hidden `.staging` folder, verified (checksum, complete size, valid zip), and only
then swapped into place, so an interrupted download never damages the data you
have. Layers already in your project are reloaded after an update.

`structures_manifest.json` in the data folder (`manifest.json` before 1.4.0, read
once and left in place) records the version, last update and last
check for each dataset. It has its own name so it never replaces the suite's
`manifest.json` in the suite data folder.

## Notes

- Network access uses QGIS's own settings (**Settings > Options > Network**),
  including any proxy.
- A full first download is roughly 0.5-1 GB.
- The nsi-generator code expects USA Structures as per-county shapefiles; FEMA
  publishes a statewide geodatabase, so convert it before feeding it to that tool.
- Tests: `DamSafety_Data/tests/` (pytest; most need GDAL or QGIS, see docs/CI.md).
