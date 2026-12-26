# Crest

> **Retired (2026-11-22).** DamIT Desk ([nickdbendickson/damit-desk](https://github.com/nickdbendickson/damit-desk)) is
> the one desk now. Its **North Dakota profile** (*Settings > Dam inventory profile*, `?profile=nd`, or
> `bin/damit-desk --profile nd`) carries this desk's work: the NID with DWR's dam values, the DWR dams, dugouts and
> unknown structures list on the Batch screen, DWR's NAVD 88 crests, and the hand-off to the DamSafety plugins
> (`nddam:*`, `ndbreach:*`, `ndhazard:classify`). The dam-suite installer installs DamIT Desk instead of this folder.
> This folder stays until its removal is agreed; fixes go to damit-desk.

> Crest lives in **nickdbendickson/DWR_Plugins**, folder `dwr_crest/` (it was the `nickdbendickson/crest` repository
> until 2026-11-19; its full history came along). Run every `npm` command below from `dwr_crest/`.

Desk screening of small embankment dams: breach hydrograph, schematic valley flood, receptor ranking
(ACER TM 11), and a datum-aware export. The engine is the pure `analyze()` in `src/lib/crest/engine.ts`.

Crest is a screen, not the layer of record. Where its flood footprint can be trusted and where a Breach Runner run is
needed is in [docs/accuracy-envelope.md](docs/accuracy-envelope.md).

Every export (flood strip and terrain GeoJSON / KML, `dam.json`, the batch CSV, the Report) carries two versions: the
Crest build that wrote it, `crest_version` = `<package.json version>+<short git SHA>` (`src/lib/crest/version.ts`, injected
by both Vite configs from `scripts/crest-version.mjs`; `+local` without git or under the tests), and the engine's method
version `engine_version` (`engine.ts ENGINE_VERSION`, bumped whenever `analyze()` changes its numbers). The terrain layer
adds `trace_version` (`outline.ts TRACE_VERSION`).

## Start here

**Two ways to run the same desk** (one `src/`, one engine; the records you enter autosave in the browser or app):

1. **Desktop app** — `crest-desktop/`, `python run.py` (Python 3.10+, `pip install -r requirements.txt` once), or the
   built `Crest.exe` / `Crest.app`. Same desk in a native window, plus the local-DEM option and the QGIS plugin hand-off.
   See **Desktop app** below.
2. **Web app** — the Vercel deploy of this repo (`npm run dev` on :8080 for a local copy). Same desk; nothing is stored
   on the server.

**The steps**, left to right across the top of the desk:

- **Setup** — the guided rail (Record → Breach → Terrain layer → Review) with a live map; every field stays editable.
- **Record** — the dam: fill it from the NID or DWR, or type it; crest, breach bottom and datum must be entered before
  anything is computed.
- **Breach** — the breach method and the routed hydrograph it gives.
- **Flood** — draw the dam line, breach and reservoir points and a downstream area, build the terrain inundation layer,
  and look up the 911 address points and PLSS sections it touches.
- **Results** — import a LISFLOOD-FP or DSS-WISE run for this dam and compare it with the desk's layers.
- **Dashboard** — the one-screen summary of the flood and its receptors.
- **Screen** — the ND screening level (ACER TM 11 rules), with every reason listed.
- **Report** — the printable sheet, the exports (GeoJSON, KML, CSV, `dam.json`, LISFLOOD package) and the QGIS hand-off
  (desktop app; *Check QGIS hand-off* tests the link without running a dam, see CHANGELOG 2026-11-18).

**What needs the network.** The desk runs offline once opened; these go out:

- **Basemap tiles** (USGS The National Map, OpenStreetMap), whenever a map is on screen. Offline, the maps are blank but
  the layers still draw.
- **The terrain layer** (USGS 3DEP), **911 address points** (ND GIS Hub) and **PLSS sections** (BLM) — one request each,
  only when you press the button, and the answer is saved with the dam so it shows offline from then on. The batch
  screen makes the same 3DEP and 911 requests for every structure it runs. With the terrain layer, the routed flood
  also reads USGS 3DHP lake flowlines (`hydro.nationalmap.gov`) to carry the trace across lakes (#116; not in the
  offline / local-DEM paths, and a failed read is only a note).

Nothing else is loaded: no CDN, no web fonts, no analytics. A Content-Security-Policy enforces that list in both (web and desktop app)
(see **Security** below).

The NID / DWR dam lists and the DWR structure list are bundled and never fetched.

**Warning codes.** Every review flag on the Record, Flood, Screen and Report views carries a code
(`src/lib/crest/warnings.ts`), so a flag can be named in a report or a bug without quoting it. The text beside the code
is unchanged from before the codes existed; no threshold moved.

| Code | Means | Severity |
|---|---|---|
| W-D1 | Datum: an elevation could not be tied to NAVD 88 as stated (no DEM tie, NGVD 29 offset unknown or differing from VERTCON, a Local crest outside 0–300 ft, a streambed replaced by the toe, a DEM crest that disagrees with the tied crest). | warn; **stop** when the crest could not be tied (the screen holds at Review) |
| W-V1 | Volume or input band: height, storage or length outside the desk range (clamped), a missing input replaced by its placeholder, a drawn area not applied, or the terrain layer's laid-down volume outside the 2–6× band of the released volume. | warn (info for a placeholder or an in-band volume line) |
| W-R1 | Reach incomplete: the schematic flood is still wet where it leaves the drawn area, or the routed flood still reaches the terrain's edge with water to carry. | warn |
| W-E1 | Extent probe failed: the saved terrain layer has no extent check, so the triage cannot give a confidence. | info |
| W-P1 | Pad terrain failed: a 911 structure still sits on the channel bed (pad 0) because its ground height could not be read. | **stop** (the screen holds at Review) |
| W-S1 | Layer stale: the saved terrain layer was built from other inputs or an older trace; build it again. | info |
| W-H1 | NID height looks structural, not the breach head (see the NID picker). | warn |
| W-H2 | H disagrees with crest minus breach bottom by more than the tolerance. | warn |

## Saving and moving your work

The desk's dams live in the browser you are using (or the desktop app's own storage), not on a server. Under the dam
list:

- **Save desk to file** writes every dam on the desk to one file, `crest-desk-<date>.json`: inputs, receptors, drawn
  lines and areas, saved 911 / PLSS lookups, the terrain layer and any imported run's summary. This is the backup, and
  the way to move a desk to another computer or between the desktop app and the web app.
- **Open desk file or dam.json** reads that file back. *Add to this desk* never changes a dam already on the desk: a
  dam that is already there and identical is left alone, and one with the same id but different content is added
  beside it as "(from file)". *Replace this desk* makes the desk exactly the file's dams.
- **Restore samples** adds back the sample dams that are missing. It never removes or changes a dam on the desk; the
  original of a sample you have edited is added beside it.
- A **dam.json** from the Report step opens too. One written since 2026-11-13 carries the whole record
  (`crest_record`, without the terrain layer) and comes back as it was. An older one, or the desktop's dam-folder
  `dam.json`, holds the engineering inputs only: it opens as a new record with those inputs and a note that receptors,
  drawn geometry and layers were not in the file.

A file is read as data only: each record is rebuilt field by field, and a value of the wrong type is dropped with a
note (`src/lib/crest/desk-file.ts`).

## Settings: starting pool, roughness and the shared defaults

Crest's presets are the pool at the top of dam, a piping failure, Froehlich (2008) and Manning's n of 0.035 in the
channel and 0.05 on the floodplain (0.06 before 2026-11-21, following the suite's shared default). They can be changed in two places.

**On one record (Breach step, "Advanced: starting pool and roughness").**

- *Starting pool*: top of dam (the default), the record's normal pool, or an elevation you enter (in the same datum
  as the crest; it is tied to NAVD88 the same way). Below the top of dam the head on the breach is lower and the
  breach equations use the storage at that pool, so the peak and the released volume are smaller. A pool that cannot
  be used (no normal pool on the record, above the top of dam, not above the breach bottom) falls back to the top of
  dam and says why. Inflow cases (PMF, flow over the spillway with or without a breach) are the Runner's, not Crest's.
- *Manning's n*, channel and floodplain (0.01 to 0.3). Used by the routed flood on the terrain: travel time, depth and
  spread. Changing either asks for the terrain layer to be built again; the LISFLOOD export's `fpfric` follows the
  floodplain value.

These belong to the record: they are saved with it, in the desk file and in its `dam.json`.

**For every new record (header, Settings).** Settings holds the suite's *shared defaults*, the same `defaults.json`
the QGIS plugins read (DamSafety Core: Plugins > Dam safety > Shared defaults): the sunny-day starting pool, the
failure mode, the breach equation and Manning's n. A new record, a record made from the NID or DWR pickers and every
batch row starts from them. Records you already have are not changed; the Breach step lists where a record differs
from the shared defaults and has a button to put it back on them.

| Where | Your values live in | How to change them |
| --- | --- | --- |
| Desktop app | `~/DamSafety/defaults.json` (or the path in `CREST_DEFAULTS` / `DAMSAFETY_DEFAULTS`) | Settings > Save writes the file; the panel then says "Saved to <file>". Editing it in QGIS or by hand works too; Crest reads it when it opens. If the panel says "Saved in this browser", the window could not reach the app (before 2026-11-21 this happened on Linux, where the app's link to the page arrives a moment after the page opens). |
| Web desk | this browser | Settings > Save. *Open settings file* reads a `defaults.json`; *Save settings file* writes one to hand to the plugins. |
| Batch command line | a file you name | `npm run batch:dams -- --defaults ~/DamSafety/defaults.json ...` |

Your file holds only the keys you changed, so a key you never touched follows the suite's value when the suite is
updated. Unknown keys and out-of-range values are left out and named, never guessed. Crest has three of the suite's
breach equations (Froehlich 2008, MacDonald & Langridge-Monopolis, a TR-60 width); if the shared defaults ask for
another, new records start on Froehlich (2008) and Settings says so. `pmf_breach_volume` is kept in the file for the
Runner and not used by Crest.

Every `dam.json` Crest writes (Report step, and the desktop's dam folder) carries an `assumptions` entry, the same one
a Runner run writes: what the record used, in the shared file's own names, the shared values at the time, and
`differs`, the keys where the two are not the same. `starting_pool_ft` and `starting_pool_rule` give the pool the
breach really started from.

## Drawn area of interest (AOI)

A drawn area limits the schematic flood. The valley is laid from the breach in the downstream direction; the reach
stops where it leaves the area, the wet area is clipped to it, and receptors outside it are unresolved (one that would
rank higher is still named, so a known High is never hidden).

**Downstream direction.**

1. Dam line + reservoir point: the normal to the dam line's **chord** (the straight line from its first to its last
   point), on the side away from the reservoir point. The vertices in between are ignored. For a straight or gently
   curved dam that is the valley axis; for a strongly curved, L- or U-shaped dam the chord can point off-axis or even
   upstream. Draw just the straight stretch through the breach instead. (The real ND00199 embankment is an L whose
   chord normal points WNW while the flood runs SE; the sample uses its straight 131 m breach segment, ~130°.)
2. No dam line: the bearing from the reservoir point to the breach.
3. Neither:
   - breach inside the area: the reach is cut at the area's nearest edge in any direction (the shortest it could be)
     and the wet area is cut by distance only, with a warning;
   - breach outside the area (or on its edge): the area is **not applied**, since it cannot be put upstream or
     downstream; the flood and every receptor are screened in full and a warning says why.

**Breach on the outline.** A breach within 1 m of the outline (on an edge or a corner) counts as inside, so an area
drawn from the dam line downstream is not lost to rounding. The same 1 m tolerance applies on both sides of every
edge along the valley, so the flow line counts as inside when it runs on or less than 1 m beside the outline, and
gaps under 2 m (a slot between two parts or a hole less than 2 m across the valley) are closed; a gap of 2 m or
more ends the reach. Cross-sections use the same test, which adds about 0.01 ac.

**Upstream warning.** If more than half of the area's filled outline (holes ignored) lies upstream of the breach, a
warning asks you to check the drawing.

## Basemap

The map uses key-free tiles: **USGS The National Map Topo** by default (public domain, with contours and streams),
with USGS Imagery + Topo and OpenStreetMap in the layer switcher. Tiles are the one thing the desk fetches without being
asked; the terrain, 911 and PLSS lookups are on buttons and saved with the dam (see **Start here**). To use another XYZ tile server, set `VITE_CREST_TILE_URL` (with `{z}`, `{x}` and `{y}`) and `VITE_CREST_TILE_ATTRIBUTION` at
build time; it becomes the default layer (`src/lib/crest/basemap.ts`). The desktop bundle picks it up
when rebuilt with the variable set, and the Content-Security-Policy of that build allows the configured server's origin.

## Security

The desk runs under a Content-Security-Policy built in one place, `src/lib/crest/csp.ts`:

- **Scripts** run only from the app itself. The web app sends the policy as a header with a fresh nonce per request
  (`src/server.ts`) for the one inline script the framework writes; the desktop app's local server sends it from
  `web/security-headers.json`.
  No `unsafe-inline` or `unsafe-eval` for scripts anywhere.
- **Network** is limited to the services named under **Start here**: USGS basemap tiles and OpenStreetMap, USGS 3DEP,
  USGS 3DHP lake flowlines (`hydro.nationalmap.gov`, from #116), the ND GIS Hub 911 points and the BLM PLSS service
  (plus a tile server set with `VITE_CREST_TILE_URL`). A new
  service has to be added to `csp.ts`; `csp.test.ts` fails when the source names a host the policy does not.
- **Subresource Integrity**: the desktop bundle's `index.html` carries a `sha384` hash for its script, preloads and
  stylesheet. Nothing is loaded from another origin, so there is no third-party file to pin. `.gitattributes` stops
  git converting line endings in the bundle, which would break the hashes on Windows.
- Also sent: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` / `frame-ancestors 'none'`, `Referrer-Policy`,
  `Cross-Origin-Opener-Policy`, `Permissions-Policy`.

If a desktop webview ever needs something the policy blocks, start the app with `CREST_NO_CSP=1` to drop the policy
(the other headers stay) and report what was blocked.

`npm run test:e2e` opens both (the desktop bundle and the web app) in Chromium, walks the eight steps on the first sample dam with every service
stubbed, and fails on anything the policy blocks (`e2e/`; needs `npx playwright install chromium` once, and
`npm run build` for the web app). It then runs a batch of nine structures on each of the two and does to it what a
long batch meets: Stop part way, a reloaded page, Resume, the terrain service dropping (the batch pauses and retries),
Stop retrying, Resume to the end, the CSV, and a row opened on the desk (`e2e/batch-walk.mjs`).

## North Dakota dam picker (NID, with DWR values)

On the Record step, **Fill from the NID** picks a county and then a dam (type a name, other name such as "Absaraka",
or NID ID such as `ND00199` / `199`). After a confirm ("Apply to this record" or "New record from NID"), it fills the
name, NID ID, county, year, location, height, length, storage and drainage area, each tagged "from NID" (or "from
DWR"), "edited (NID: x)" with a revert, or "not in NID: enter a value". **Unlink NID** drops the link and the tags.

- **Dams:** the NID's 948 North Dakota main dams (Federal ID equal to NID ID; associated structures such as
  `ND00145S001` are left out). ND00182 is listed under Clay (as the NID has it), with a note that its point lies in
  Cass Co., ND.
- **Storage V** is the NID Storage, with a chip saying whether it is the NID Max Storage or the Normal Storage (no max
  reported, with a warning). Over 500,000 ac-ft gets a note that the breach equations are out of range.
- **Height H** is the DWR maximum dam height where the dam joins the DWR file (830 dams, "from DWR"), else the NID
  Height (whole feet). Warnings W-H1 and W-H2 flag an NID height that looks structural, and an H that disagrees with
  crest minus breach bottom (tolerance max(1 ft, 5% of it), +0.5 ft for a rounded NID height).
- **Elevations are never filled from the NID** (it has none). The crest, breach bottom and datum stay blank, an amber
  banner asks for them, Next is disabled and the engine returns *Review (elevations missing)* with no flood until they
  are entered: typed from a DEM (NAVD 88; Crest does not sample the DEM, so this does not set the DEM crest and the
  DEM-vs-crest check still applies), typed in the fields, or, where the DWR record is in NGVD 29 or NAVD 88, with
  **Use DWR elevations (checked against the dam file)** after a confirm. The offer is always NAVD 88, straight from the
  bundle: NGVD 29 values were converted once, before the build, by per-point NOAA VERTCON and are labelled "converted
  from NGVD29 (+x.xxx ft, VERTCON)" (ND00199: 1070.0 / 1042.5 ft NGVD 29 -> 1071.09 / 1043.59 ft NAVD 88, +1.089 ft,
  H 27.5 ft); the stated value, datum and shift are kept as provenance and nothing is converted twice. Values the
  conversion QC held (outside 700-3,600 ft under an NGVD 29 / NAVD 88 label: ND01032) are never offered. DWR
  elevations on a local or blank datum are relative only and used just as an H check; `drawdown_e` is treated as
  local and not carried. 91 of the 839 joined dams have a NAVD 88 offer.
- **DWR dugout record (reference only).** Where a DWR Dugouts record has the dam's NID ID (108 dams), a grey box shows
  its depth (ft), height (ft), freeboard (ft), surface area (ac) and storage (ac-ft). It never fills a field and does
  not change the screen.
- **Surface area** is never filled. The NID normal-pool area is shown as a reference and the DWR maximum-pool area has
  a **Use** button.
- **Structures** on a dam filled from the NID are the ND 911 address points inside its flood, looked up and added on the
  Flood step. When a later flood (a terrain layer, a changed input, an imported run) reaches more of them, the Flood
  step adds those too; a home you remove stays out. Until then the Screen, the Report and the triage say how many homes
  are not screened, and the class reads Review (a High stays High, with the count beside it). A record saved before
  2026-12-25 does not know which homes were removed, so Crest asks you to add them or leave them out. With an imported
  run as the source of record the homes are tested against the run's own flood, once its rasters are loaded.
- **NID hazard** is shown in grey as reported to the NID (FEMA class). It is not used by the screen and is not the class
  of record.

**Data and sources.** Both bundles are offline, loaded on demand (no network use by the picker):

| Bundle | Source | Downloaded |
|---|---|---|
| `src/lib/crest/data/nd_dams.json` | U.S. Army Corps of Engineers, National Inventory of Dams, ND state CSV (`nid.sec.usace.army.mil`). No owner names (an NID owner can be a private person): an unnamed dam is labelled by its NID ID only, e.g. "(unnamed) · ND00971" / "Unnamed dam ND00971". | 2026-10-29 |
| `src/lib/crest/data/nd_dams_dwr.json` | North Dakota Department of Water Resources, Dams and Dugouts layers (`mapservice.dwr.nd.gov`). Dams: numeric fields, the stated vertical datum code, NAVD 88 values (NGVD 29 converted with NOAA VERTCON before the build; the stated value and shift kept), held-field names, and the county where it differs. Dugouts: five numeric reference fields for dugouts whose NID ID is a main dam. No owner, name, contact, designer, remark or permit fields. Provisional, provided as is; field meanings are inferred. | 2026-10-30 |

The source URL, download time, SHA-256 of the raw file and the attribution are stored in each bundle and shown in the
picker footer, the Report, the dam.json export and **About the dam data** at the bottom of the desk. Past 180 days the
picker footer and About the dam data show an amber "Inventory is N months old" line naming the refresh command, the
Report's footer and the batch CSV's comment rows carry each bundle's pull date and age (`src/lib/crest/data-provenance.ts`).
Refresh only when asked: `npm run data:nd-dams` (downloads the NID CSV; `--from file.csv` to use a saved one; it fails on a schema change
or if the dam count drops below 800 or more than 20% below the committed bundle, unless `--allow-shrink`), then `npm run data:nd-dams-dwr -- --from data-raw/crest_dwr_navd88_<stamp> --pulled <UTC time>`
(a folder with `Dams_navd88.csv` and `Dugouts_navd88.csv`, converted to NAVD 88 by per-point VERTCON outside the app,
plus `raw/` and `grids/` `SHA256SUMS.txt`; the build checks each NAVD 88 value against stated + shift and refuses a
local value or a second conversion). `data-raw/` is git-ignored. Rebuild the desktop bundle
afterwards.

## Batch screen (many structures at once)

**Batch** (top right) runs many structures through the same path one dam takes on the desk: the breach, the inundation
layer the flood-size gate picks, the 911 address points inside it (with 3DEP pads), the screen and the triage
(`src/lib/crest/batch.ts`). The result is a Runner worklist, *Needs a Runner run* first, then *Uncertain*, then
*Clearly trivial*, with a CSV and **Open in desk** on each row. It is a screen to order work, not a class. The table
sorts on any column (click the heading; a third click puts the worklist order back), filters on triage, county, id or
name, keeps its header while you scroll, and copies a row's id in one click; on a phone the county, screen and released
columns fold away (the CSV has them all). **Open in desk** selects the record already on the desk for that structure
when there is one (an earlier open, or one made from the NID / DWR pickers) instead of adding a copy; a note on the desk
says which it did, and that the terrain layer is rebuilt on the Flood step in one click.

- **Pick by:** structures one by one (name, NID ID, `DWR-`, `DUG-` or `UNK-` number), one or more counties, one or
  more USGS HUC8 watersheds, or statewide. **Include** NID dams, DWR dams, DWR dugouts and DWR unknown structures;
  **Status** filters the DWR records (default: NID, Intact, Dugout, Pending, Under Construction, Unknown; Breached,
  Location inconclusive, Submerged and Inconclusive are listed but off).
- **DWR Unknown Structures** (from PierreD's DWR export, 2026-11-05; that layer is not on the DWR map service): about
  3,600 of the 3,770 sit on exactly the point of a DWR Dams record with the same height and storage under a new DWR
  number (DWR has moved them into the Dams layer; e.g. UNK-2400 is DWR-16431), and six on an NID dam. Those are not
  listed twice: the UNK- number is shown in brackets on that record and finds it. The other 144 are listed as unknown
  structures.
- **The record is auto-derived.** Height and storage come from the inventory (NID dams as the picker fills them; DWR
  `max_dam_he` / `max_pool_v`; dugout `max_height` / `max_storag`). The crest is the DWR NAVD 88 elevation where the
  picker would offer it, else the highest 3DEP cell within 30 m of the inventory point; streambed = crest − H; the
  downstream direction points at the lowest cell within 500 m, and a dam line is synthesized across it; then the
  drainage is traced from the toe and the line is re-laid across the chord to the trace 4 km down the channel, so the
  straight strip points down the valley the water takes (kept when the trace is under 1 km or turns under 5°). New
  records default to piping. The record
  says so (*Batch record (auto-derived …)*) and its crest provenance is "DEM". Check the point, crest and direction
  before relying on a row.
- **Needs data:** a structure with no height, storage or location is listed and skipped. Statewide (default filters)
  that is about 4,400 of 9,700, mostly small DWR dams and dugouts with no height or storage on file.
- **Scale:** about 4–25 s a structure, mostly the 3DEP download, one structure per spare core at a time (at most four;
  the builds run in Web Workers, so the tab stays live). The estimate starts from that prior (8 s a small structure,
  25 s over 500 ac-ft) and, after three rows have run, uses the mean time of this run's rows per size class over what
  is left, updating as rows finish. A county is minutes to under an hour; statewide (~5,300 runnable) is hours.
- **A batch of any size can be left running in the browser.** Rows are written to browser storage (IndexedDB) as they
  finish, and again when the tab is hidden or closed. The selection being run is saved too, so after **Stop**, a
  closed tab or a crash the Batch screen reopens on the same selection with a line saying how many are left, and
  **Resume** carries on from there; closing the tab mid-run asks first. If the terrain service stops answering (six
  structures in a row fail to reach it), the batch **pauses** instead of failing everything left, and tries again by
  itself after 1, 2, 5, 10, 15 and 30 minutes or as soon as the connection is back; the structures that failed that
  way are retried, never kept as results. *Stop retrying* ends the waits. The screen is kept awake while a batch runs
  where the browser allows it. Only the 300 most recent finished records are kept in memory for **Open in desk**; any
  other finished row is rebuilt from the inventories and the terrain when opened (a few seconds), including after a
  reload. Above 300 structures the screen still shows the command line, which runs without a browser and can read a
  local DEM.
- **Command line:** `npm run batch:dams -- --out batch-out --state` runs the same thing in Node, appends each row to
  `batch-out/batch.jsonl` (one fsynced line per structure; start it again to resume, and a last line cut short by a
  kill is dropped with a warning and that structure runs again, while a corrupt line anywhere else stops the run and
  names the line) and writes `batch-out/batch.csv`. `--list` prints the selection and the time estimate. **Resume keeps
  different rows on the two sides, on purpose:** the command line keeps every row in `batch.jsonl` and writes them all
  to the CSV, whatever the current `--county`/`--ids` selection (the file is the record of a long run that may be
  resumed in pieces); the desk's Resume keeps only the rows whose structure is in the selection on screen, so its table
  and CSV always match what is picked. The CSV's first rows are comments: the disclaimer, the Crest build and engine
  versions, and the age of each inventory bundle. With `--dem /path/ND_1m_EPSG26914.vrt` the terrain comes from a local raster through
  `gdalwarp` (on PATH, or QGIS's copy on macOS; `--gdalwarp <path>` to name it) instead of 3DEP: no per-dam download
  (about 1.5 s a small dam instead of 7 s), and the crest is read on a 2 m grid, so it lands on the embankment top.
  The VRT must be in metres (`--dem-feet` for a feet DEM); mosaic gaps are NoData. The 911 address points still come
  from the ND GIS Hub.
- **Local DEM in the desktop app:** under **Terrain** (Batch screen and the Flood step), *Use a local DEM file (.vrt,
  .tif)…* opens a file dialog; pick e.g. `ND_1m_EPSG26914.vrt`. The choice is saved (`crest-settings.json`,
  `dem_path`) and every terrain read on the desk then comes from it through `gdalwarp`, a window around each dam only
  (`GET /api/dem`, `crest-desktop/crest/localdem.py`): the inundation layer, the batch, the breach point and the crest
  read at a new dam. *Back to USGS 3DEP* undoes it. A web page cannot open a file by path, so the web desk stays on 3DEP.

**Dam record helpers.**

- **Fill from DWR dams, dugouts** (Record step, under the NID picker): search any DWR dam or dugout by number, county or
  watershed and make a new record from it, the way the batch screen does (height, storage, area and length from DWR;
  crest from the terrain at the point; dam line, reservoir and breach point from the terrain).
- **Pick the dam's location on the map** (Record step): click the embankment to set latitude and longitude for a new
  dam; *Read the ground here* sets the DEM crest from the highest ground within 30 m of the point.
- **Breach point** (Flood step): *Pick breach point automatically* puts it where the ground at the downstream toe is
  lowest along the dam line (the old channel crossing; a dam line and reservoir point are laid from the terrain when
  missing, `src/lib/crest/breach-point.ts`), or *Click to place breach point* / *reservoir point* and click the map.

**Data.** `src/lib/crest/data/nd_structures.json` holds every DWR Dams record that is not an NID main dam (the NID entry
stands for it) and every DWR Dugouts record, keyed `DWR-<structure>` / `DUG-<structure>`, except status Removed / Not
Built: numbers, county, status, DWR hazard and purpose, and the USGS WBD HUC8 watershed by point-in-polygon. It also
gives each NID dam its HUC8. No owner, name, designer, remark or permit fields (DWR dams are labelled by number). DWR's
own `hu_sub_bas` names are not used: they mix two WBD vintages ("Maple" and "Maple River"). Refresh only when asked:
download Dams and Dugouts from the mapservice.dwr.nd.gov download form (*Full data set*, NAD83 geographic, shapefile),
`ogr2ogr -f CSV Dams.csv Dams.shp` (and Dugouts), put both CSVs and a `SHA256SUMS.txt` for the zips in
`data-raw/dwr_structures_<stamp>/`, then `npm run data:nd-structures -- --from data-raw/dwr_structures_<stamp> --pulled
<UTC>` (it downloads the WBD HUC8 polygons once into that folder). Rebuild the desktop bundle
afterwards.

## Judgment-zone homes (ND rule)

A home in the ACER TM 11 judgment zone screens **ND Medium by rule** (PierreD, 10/30/2026): it is not counted as probable
loss of life and is not flagged High. Homes in the high zone stay High, and TM 11 lives in jeopardy is unchanged. The
old rule is kept as an option, off by default: on the desk, **Judgment zone** -> *Count as probable loss of life (High,
old option)* (`judgmentAsProbable: true` in the dam record) screens such a home High (flagged: judgment zone). A saved
record that chose it keeps it; a record without the setting screens Medium.

## Desktop app (Windows and macOS)

`crest-desktop/` opens the same Crest desk as the web app in a native window (pywebview). It is not a second
engine: it shows the static build of the web desk in `crest-desktop/crest/web/`, which is committed, so you do
not need Node to run it. Everything is bundled (Leaflet, leaflet-draw, icons, styles, no web fonts); the basemap
tiles and the on-request terrain, 911 and PLSS lookups need the network, as on the web (**Start here**). Your work
is saved on the computer (the same autosave as the browser). Export buttons open a Save dialog.

Needs **Python 3.10 or newer** to open the desk (3.14 is fine). Building `Crest.app` still needs 3.10–3.12; PyInstaller fails on 3.13 and newer.

### Windows 10/11
1. Install Python 3.12 from python.org (tick "Add python.exe to PATH") and Git.
2. Make sure the Microsoft Edge WebView2 Runtime is installed. It is built into Windows 11; on Windows 10 get it from Microsoft.
3. In PowerShell:
   ```
   git clone https://github.com/nickdbendickson/DWR_Plugins ; cd DWR_Plugins\dwr_crest\crest-desktop
   py -3.12 -m venv .venv ; .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   python run.py
   ```
4. Optional EXE: `pyinstaller crest.spec` gives `dist\Crest\Crest.exe`.

### macOS
1. Install Python 3.12 (python.org or `brew install python@3.12`) and Git.
2. In Terminal:
   ```
   git clone https://github.com/nickdbendickson/DWR_Plugins && cd DWR_Plugins/dwr_crest/crest-desktop
   python3.12 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   python run.py
   ```
3. Optional app: `sh build_mac.sh` gives `dist/Crest.app`. It is unsigned, so the first time right-click it and choose Open.

The Report step can hand the open dam to the QGIS plugins already installed on this computer. **Get layers** either uses the ND offline pack both plugin sets already share (see **How Crest finds the suite data folder** below) or downloads a 3DEP DEM and NHD streams and waterbodies for the drawn area. **Write the dam folder** writes `<work>/dams/<id>/` (the NID ID, or the record's own `desk-…` id while the NID box still says NEW; `dam.json`, the drawn line, breach point, reservoir point, downstream area, both hydrographs, the LISFLOOD `.par` / `.bci` / `.bdy`, and the flood strip) and does not start a model. **Write folder and run screening** does that write, runs `nddam:preflight` (tool 17), and starts `nddam:runchain` only when that preflight says READY. A FAIL stops there; a new `CrestDams` folder is expected to fail until it has the screening DEM and layers. **Run the flood model** is separate. Pick LISFLOOD-FP, LISFLOOD then ANUGA, LISFLOOD then HEC-RAS 2D, or the built-in screening engine. It needs a DEM (`dem.tif` in the work folder, the DEM field, the pack DEM, or `CREST_DEM`) and runs one dam: `ndbreach:rundam`, or `ndbreach_cli.py run` when both Point X and Point Y are filled in the DEM's coordinates. It does not start `ndbreach:batch`. The drawn line is longitude and latitude GeoJSON; it is sent as `DAM_LINES` and the Runner reprojects it to the DEM so the toe-band inflow can be placed. `line_xy` (the embankment insert in DEM coordinates) is still not set from that file. The flood strip is straight down the valley at the breach (the dam segment nearest the breach, not the end-to-end chord, and not later bends in the stream). The log is on the Report step.

### Linux
Use a virtual environment: recent Ubuntu, Debian and Fedora refuse a plain `pip install` into the system Python
("externally-managed-environment"). In a terminal:
```
git clone https://github.com/nickdbendickson/DWR_Plugins && cd DWR_Plugins/dwr_crest/crest-desktop
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python run.py
```
(`sudo apt install python3-venv` first if `python3 -m venv` says venv is missing.) `requirements.txt` pulls
`pywebview[qt]` (PyQt6 + Qt WebEngine, about 500 MB). Next time: `cd` to the folder, `source .venv/bin/activate`,
`python run.py`.

pywebview tries GTK before Qt on Linux. Older Crest versions let it print a long `[pywebview] GTK cannot be loaded`
traceback ending in `ModuleNotFoundError: No module named 'gi'`. It is harmless: the window then opens with Qt.
Since 2026-11-21 Crest asks for Qt itself when GTK's Python bindings are not installed, so the traceback no longer
appears (set `PYWEBVIEW_GUI` yourself to choose another backend).

### How Crest finds the suite data folder
**Get layers** (ND offline pack), the screening and the flood model use the suite data folder that ND Hazard and the
DWR plugins share. Crest takes the first of these that names an existing folder:
1. `NDSUITE_DATA` set before `python run.py` (the suite launchers set it);
2. the QGIS setting `ndsuite/data_folder` that DamSafety Setup's **Start here** saves. Crest reads it from the
   `default` profile that its qgis_process uses: the `QGIS_CUSTOM_CONFIG_PATH` in the `qgis-process-*.sh` / `.cmd`
   launcher named by `QGIS_PROCESS`, else QGIS's own profile folder (`~/.local/share/QGIS/QGIS3` on Linux,
   `%APPDATA%\QGIS\QGIS3` on Windows, `~/Library/Application Support/QGIS/QGIS3` on macOS). It only reads the file;
3. `"ndsuite/data_folder"` in `~/.ndsuite/config.json`.

That folder is the one that **holds** the pack, not the pack itself. The pack folder inside it must be named exactly
`ND_Dam_Suite_Pack` (or the older `nd_offline_pack`), and a `dem/` folder next to it holds the DEM mosaic. The log
line "ND offline pack folder … (from …)" on the Report step says which of the three was used.

### The printed address and the browser
When it starts, the desk prints its address in the terminal, e.g. `Crest desktop: http://127.0.0.1:47231/index.html`
(a random port when 47231 is busy). That address carries no API token. Opened by hand in a browser it shows the desk
and the in-page engine works, but every call to the local server (**Get layers**, **Write the dam folder**, screening,
**Run the flood model**, the local DEM) is refused (HTTP 403). Use the Crest window: it opens with the token itself.

When no window backend starts (no pywebview, as on the suite installer's `ndqgis` env), Crest opens the system
browser for you with a one-time launch link (`http://127.0.0.1:<port>/launch?code=…`). The server swaps that code,
once and within 2 minutes, for the token, so the token never appears on the browser's command line. If no browser can
be started, the link is printed in the terminal; open it yourself within 2 minutes. A reload of that tab keeps working.
A used or expired link, or the plain address in a new tab, does not: stop Crest (Ctrl+C) and start it again for a
fresh link. If the browser says the link was already used when you never opened it before, another program on the
computer used it first; restart Crest, which also makes a new token.

### For developers
- After changing anything under `src/`, rebuild and commit the desktop bundle:
  `npm run build:desktop`. `npm test` fails while `crest-desktop/crest/web/` is older than the sources.
- The Save dialog opens in the folder of the last export (remembered in `crest-settings.json` in the app's data folder).
- `npm run test:desktop` is a headless smoke test: it serves the bundle the way the app does and checks the
  served engine on DWR-2801 (H 27.50 ft, V 1,615.5 ac-ft, SA 154.5 ac: 28,671 cfs) and that nothing loads from a CDN.

#### Scripts

| Script | What it does |
|---|---|
| `npm run dev` | Vite dev server on :8080 (the TanStack Start web app). |
| `npm run build` | Production build of the web app (`vite build`, Nitro's Vercel preset). This is what Vercel runs (`buildCommand` in `vercel.json`); there is no database and no migration step. |
| `npm test`, `npm run typecheck`, `npm run lint` | Tests (`scripts/**/*.test.mjs` and `src/lib/crest/*.test.ts`), `tsc --noEmit`, ESLint |
| `npm run build:desktop` | Builds the desk into `crest-desktop/crest/web/` for the desktop app (committed; see above). |
| `npm run test:desktop` | Headless smoke test of the desktop app (Python, no GUI). |
| `npm run validate:crest -- --runner <dam folder or zip> --crest <flood.geojson> [--receptors <points.csv>]` | Scores a Crest flood layer (strip or terrain outline export) against a Breach Runner / LISFLOOD-FP run: recall, precision, CSI, area ratio, depth bias, and depth / velocity / arrival at receptors (`src/lib/crest/validation.ts`). Run by hand. |
| `npm run data:nd-dams` | Rebuilds `src/lib/crest/data/nd_dams.json` from the NID (ND dam picker). Run only when asked. |
| `npm run check:engine` | Pins the shared crest engine core files listed in `scripts/core-manifest.json` (hashes). After an intentional engine change: `node scripts/check-engine-core.mjs --write`. CI: `.github/workflows/crest-engine-sync.yml`. |
| `npm run check:engine:source` | Compares this repo's `scripts/core-manifest.json` to damit's canonical manifest (`scripts/core-source.json`). CI: `.github/workflows/crest-engine-source.yml` (also daily). |
| `npm run batch:dams -- --out <dir> (--state \| --county Cass \| --watershed 09020205 \| --ids ND00199,DWR-4031) [--dem <1 m mosaic .vrt>]` | Batch screen from the command line (see **Batch screen** above); resumes from `<dir>/batch.jsonl`. |
| `npm run data:nd-structures -- --from data-raw/dwr_structures_<stamp>` | Rebuilds `src/lib/crest/data/nd_structures.json` (every DWR dam and dugout, with HUC8 watersheds) for the batch screen. Run only when asked. |
| `npm run data:nd-dams-dwr -- --from data-raw/crest_dwr_navd88_<stamp>` | Rebuilds `src/lib/crest/data/nd_dams_dwr.json` from a folder of DWR Dams and Dugouts CSVs already converted to NAVD 88. Run only when asked. |

The web app is a TanStack Start shell (`src/routes/__root.tsx`, one route) around the same `<Desk />` the desktop
entry (`src/desktop/main.tsx`) renders; it has no server state. The app-builder scaffolding the repo started from
(Better Auth, PGLite / Postgres migrations, the preview bridge and PWA install page, Radix / shadcn widgets) was never
used by the desk and was removed on 2026-11-08; `npm install` after pulling that change refreshes `node_modules`.
