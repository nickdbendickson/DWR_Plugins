# Audit — PR #773 "Make the first dam easier to set up in QGIS and Crest"

- **PR:** nickdbendickson/DWR_Plugins#773
- **Head reviewed:** `4426ea87a6aa09e7dd7679aa79a27308e3617465` (base `main`)
- **Scope:** 27 files, +1096 / −60; new 3DEP DEM download path, wizard defaults, pack‑build
  Overpass→Geofabrik fallback, the Setup dam‑list download, `install_dwr_suite.sh`, and the
  Crest (React/TS) datum / map / report changes.
- **Method:** six independent reviewers over logical file‑groups, every finding then
  adversarially verified (trace a real caller/input, try to refute). Severities below are the
  **post‑verification** ratings. CI failures were root‑caused directly from the job logs.

> This is a review of a Cursor background‑agent PR. It records findings; it does not change the
> PR's code.

## Verdict

**Not mergeable as‑is.** CI is red for **four distinct, PR‑introduced reasons** (all three
Cursor agents — Bugbot / Security / Approval — nonetheless reported success; they do not run the
test suite). On top of the CI blockers the change carries **five confirmed logic/correctness
bugs**, two of which silently produce wrong numbers (a wrong‑location DEM download for projected
layers, and a metres‑assuming top‑of‑dam auto‑fill). Much of the PR is well built (see
[What's sound](#whats-sound)); the problems are concentrated in the new DEM‑download path, the
wizard wiring, and the installer.

---

## A. CI blockers — must fix to go green (all PR‑introduced)

| # | Check(s) failing | Root cause | Suggested fix |
|---|---|---|---|
| A1 | `crest-checks`, `crest-desktop-tests` (ubuntu/macos/windows) | **Stale desktop bundle** — 6 Crest sources edited, `crest-desktop/crest/web` not rebuilt. `desktop-bundle.test.mjs` / `test_smoke.BundleTests.test_bundle_is_fresh` assert the bundle matches `src/`. | run `npm run build:desktop` in `dwr_crest/` and commit the rebuilt bundle |
| A2 | `runner-stub-suite`, `plugin-suites*` (Runner 4/4) | **feet‑audit** (`DamSafety_Runner/tests/test_v340.py:705`): new `DownloadDemAlgorithm.CELL` label `"Cell size (m; …)"` has no `ft` equivalent; `DOMAIN_PAD_M` label is a bare `"(m)"`. | give `CELL` a feet equivalent in the label (must contain both `"(m"` and `"ft"`); change the `DOMAIN_PAD_M` parenthetical so it is not a literal `(m)` |
| A3 | `runner-stub-suite`, `plugin-suites*` (Runner 4/4) | **missing GDAL test guards.** `point_box` legitimately needs `osgeo` (WGS84→Albers 5070 transform), so the fix is to guard the *tests*, not drop GDAL. **Broader than CI first showed: two** new tests lack `need_osgeo()` — `crest_from_a_metre_dem_is_feet` (`test_setup_ease.py:29`) **and** `dem_box_is_centred_without_a_bearing` (`test_setup_ease.py:60`). `run_tests.py` counts any non‑`Skip` exception as FAIL. | add `registry.need_osgeo()` at the top of **both** new tests (matching the 21+ others) |
| A4 | `runner-stub-suite`, `plugin-suites*` (Runner 4/4) | **`popup_covers_every_tool_once`** (`DamSafety_Runner/tests/test_popup.py:58`): the new `downloaddem` tool is registered in `ALGORITHMS` but not in the popup‑help map. Reported diff set: `{'wizard:', 'downloaddem'}`. | register `downloaddem` in the popup map; reconcile the `wizard:` vs `WIZARD` key |

**Not this PR's to fix:** `crest-scan` fails on `osv-scanner` → `semver 6.3.1` (GHSA‑rfgr‑cjwv‑66j6,
medium) in `dwr_crest/package-lock.json`. The lockfile is **unchanged** by this PR, so the
finding is **pre‑existing on `main`**.

---

## B. Confirmed logic / correctness bugs (beyond CI)

### B1 — Wrong‑location DEM for projected dam layers · *important · confidence medium*
`DamSafety_Runner/wizard.py:1148` fills `DAM_POINT` with the dam point in the **layer's** CRS, but
the new standalone path (`algorithms_dem.processAlgorithm` → `core/dem_3dep.download_dam` →
`point_box`) unconditionally does `ImportFromEPSG(4326)` (`core/dem_3dep.py:34`) and reads the two
numbers as lon/lat. `self.layer_crs` is forced to EPSG:4326 only for the built‑in suite source;
for a **user‑loaded** dam layer (UTM / State‑Plane / 5070) it is that layer's authid. With
Screening **absent** (the configuration this PR adds support for) a projected layer therefore
feeds easting/northing to a 4326 transform → a garbage 5070 box → a failed 3DEP export, or worse a
DEM downloaded for the **wrong location**. The sibling top‑of‑dam path *does* reproject, so only
the download path drops the CRS.
*Fix:* reproject the point to 4326 before filling `DAM_POINT` (`QgsCoordinateTransform`), or carry
the point CRS into the algorithm.

### B2 — Lost crash‑guard regression in the wizard · *important · confidence high*
The new `eventFilter` was inserted directly beneath the existing
`@_safe(what="the dam list")` decorator, so the decorator now sits on `eventFilter`
(`wizard.py:573‑574`, where it is effectively dead) and **`fill_features` (`wizard.py:597`) is
undecorated.** `fill_features` is wired as a direct Qt slot (`county.currentIndexChanged` and
`show_all.toggled`, `wizard.py:481`/`485`), so an exception while rebuilding the dam list (bad
field name, unreadable feature) now surfaces QGIS's raw Python‑error dialog instead of the
friendly handled message it had before.
*Fix:* move `@_safe` back onto `fill_features`.

### B3 — Top‑of‑dam auto‑fill assumes the DEM is in metres · *important · confidence medium*
`crest_ft_from_dem` computes the "30 m" search radius and distance mask in the DEM's **raw map
units** but treats them as metres: `rad = ceil(radius_m / abs(gt[1]))` (`wizard_logic.py:232`) and
`np.hypot(gx-px, gy-py) <= radius_m` (`wizard_logic.py:252`). The tool's own 5070‑metre download is
fine, but the PR explicitly supports "a layer already loaded in QGIS":
- a **feet** DEM (State‑Plane foot CRS) makes the radius 30 ft (~9 m) — a silently smaller search;
- a **geographic** (degree) DEM makes `rad` ~324k px (clamps to the whole raster) and the
  degree‑space distance is always ≤ 30, so the fill is taken from the max over the **entire
  raster** — potentially a ridge kilometres from the dam.

This feeds a safety‑relevant top‑of‑dam elevation. `_dem_cell_m` (`wizard.py:168`) *does* convert
map units via `QgsUnitTypes`, confirming the omission. (Partial mitigation: `z_units='auto'` with
an untagged band returns `None` and skips the fill; a metre‑tagged band or an explicit `z_units`
on a non‑metre DEM still mis‑fills, and the field is user‑editable.)
*Fix:* convert `gt[1]` and the mask to metres via `QgsUnitTypes`, as `_dem_cell_m` does.

### B4 — Geofabrik extract can be downloaded + built twice · *important · confidence medium*
The PR adds a second Overpass→Geofabrik fallback in `_run_osm` (`DamSafety_Data/pack_build.py:843`)
gated only on `state['geofabrik_tried']`. The pre‑existing probe‑driven fallback in
`_osm_layer_files` (`pack_build.py:747‑767`) attempts the same `_build_osm_geofabrik` but never sets
`geofabrik_tried`. So when both Overpass and Geofabrik are unreachable (or the suite‑data disk is
full), the ~200 MB fetch + multi‑minute layer build is attempted, fails, and is then **re‑attempted
in full** once per build.
*Fix:* set `state['geofabrik_tried']=True` after the `_osm_layer_files` attempt (or have `_run_osm`
also honour `state.get('osm_error')`/`overpass_down`).

### B5 — Installer aborts after the plugins are already linked · *important · confidence high*
`tools/linux/install_dwr_suite.sh:126` runs a bare `sudo apt-get update -qq` under
`set -euo pipefail` with no `|| true` (unlike the `apt-get install` line beside it, 127). A routine
apt‑lock / network / broken‑repo condition returns non‑zero → the script dies **after** symlinking
all six plugins and editing `QGIS3.ini`, skipping the final "Restart QGIS / run the dam‑list
download" guidance (131‑135). A complete install looks like a hard failure.
*Fix:* `sudo apt-get update -qq || true` (or `|| say …`), matching the install line's best‑effort
treatment.

---

## C. Lower‑priority — confirmed nits and pre‑existing issues

### DEM download (`algorithms_dem.py`, `core/dem_3dep.py`, `wizard_logic.py`)
- **NoData never set on the downloaded GeoTIFF** (`core/dem_3dep.py:129`) → `crest_ft_from_dem`'s
  `band.GetNoDataValue()` masking (`wizard_logic.py:242`) is a no‑op; a sentinel within 30 m of an
  edge‑of‑coverage dam could be read as the crest. *(nit; edge case.)*
- **No size/tile cap** on the standalone 3DEP download (`algorithms_dem.py:77`/`104`): `LIDAR_MAX_GB`
  is declared but never read; `RES=1 m` with the default 10‑mile half‑width buffer ≈ 729 tiles /
  ~4 GB with no warning. *(nit.)*
- **`crest_ft_from_dem` swallows every exception and returns `None`** (`wizard_logic.py:259`), so a
  real geotransform/projection error is indistinguishable from "no data". *(nit — log it.)*
- **Path‑safety guard runs after side effects** (`core/dem_3dep.py:107‑123`): the work dir and tiles
  are written before the `commonpath` check; dead for the real sanitized caller, but a future
  unsanitized caller of this public function could write outside `out_dir`. *(nit.)*
- **ArcGIS JSON error bodies reduced to "not a TIFF"** (`core/dem_3dep.py:80`) and the `<stem>_src`
  work dir **never cleaned up** on success or cancel (`core/dem_3dep.py:107`). *(nit.)*

### Pack build (`DamSafety_Data/pack_build.py`)
- **`_overpass_gave_up` naive substring match** (`:865`): e.g. `'502'` matches a parse error's char
  offset `50243`, so a corrupt‑response error can spuriously trigger the ~200 MB Geofabrik fallback.
  *(nit — rare and self‑healing; matching on `err.http_code` would be precise.)*
- **Two concurrent non‑isolated builds stomp the shared `_CANCEL` and share the `osm_layers/` temp
  path** (`:463`/`:526`/`:679‑696`/`:792‑795`) — `isolate_cancel` only exempts the dam‑list build;
  the general parallel‑build hazard the Cursor summary raised is unchanged. *(pre‑existing.)*
- **Cancel during the Geofabrik `OL.build_layers` extract** (`:792`) is not acted on until the
  extract finishes (the tick only reads a flag nothing sets during that phase). *(pre‑existing.)*
- **`isolate_cancel` cannot isolate a build whose layers use packengine's cancel‑checked paths** —
  latent; the current dam‑list caller (DWR‑only) happens to avoid every such path, so it is correct
  today but one layer‑list change from breaking. *(nit / latent.)*

### Setup dam‑list download (`DamSafety_Setup/plugin.py`)
- **No re‑entrancy guard on the download button** (`:492`): two concurrent tasks possible. The
  "spurious *did not finish*" consequence was **refuted** (the build‑lock ordering prevents it), so
  the residual (which valid pack you land on) is benign. *(nit.)*
- **`sip` import lacks the two‑step `import sip` fallback** the other plugins use (`:73`), disabling
  the C++‑deletion half of the guard on some PyQt5 builds. *(nit.)*
- **No pre‑check that DamSafety Data is installed** (`:457`): absence yields a cryptic "did not
  finish" and a stray `dam-list.log`; `open_pack_builder` already shows the actionable message.
  *(nit.)*
- **Pack‑folder name hardcoded** as `"ND_Dam_Suite_Pack"` (`:484`) instead of `PB.PACK2`. *(nit.)*
- **`HIFLD_NOTE` shown unconditionally** (`:136`), even for a pack that already contains HIFLD
  layers. *(nit.)*
- **DWR layer HTTP download is not cancel‑polled** (`pack_build.py:1428`): a cancel is honoured only
  at the next layer/feature boundary. *(pre‑existing; small layers.)*

### Installer (`tools/linux/install_dwr_suite.sh`)
- **Install mode edits `QGIS3.ini` with no running‑QGIS check** (`:93`) — a lost‑update race vs
  QSettings; `--check` warns but install does not. *(nit.)*
- **A plain file at a target path makes `ln -s` hard‑abort** under `set -e` (`:89`). *(nit.)*
- **`--check` always `exit 0`** even when QGIS / g++ / Open Sans are MISSING (`:64`), defeating a
  scripted gate. *(nit.)*
- **Backup dir uses 1‑second timestamp** (`:84`) — a same‑second re‑run could nest a backup
  (contrived; not data loss). *(nit.)*

### Crest (TypeScript / React)
- **Sample‑seed test is vacuously true** (`dwr_crest/src/lib/crest/engine.test.ts:92`):
  `analyze(blankDam())` returns an empty `receptors` array, so `[].every(...)` passes without ever
  exercising `withSampleSeeds` — the behaviour it is meant to guard is untested. *(nit —
  test‑coverage.)*
- **`MapPanelBoundary` added only to the Flood‑step map** (`desk.tsx`); the guided‑setup
  (`HybridSetup.tsx:137`) and Dashboard (`Dashboard.tsx`) maps lazy‑load leaflet with no error
  boundary, so a production chunk‑load failure there still blanks the whole desk. *(pre‑existing —
  the PR fixed one of three identical mounts.)*

---

## What's sound

Verified correct, no action needed:
- **Crest datum change:** `blankDam` is NAVD88 with `NaN` crest/streambed/DEM‑crest; `analyze()`
  hits its `reviewMissingElevations` guard and **does not invent the 1,450 ft offset**. Empty is
  `NaN` (not silently `0`) throughout the report and calculations.
- **ND map fallback** (zoom 6, "no dam location yet" note that clears once a location is set).
- **Sample‑seed label is UI‑only** — the engine never references `sampleSeed`.
- **`leaflet` / `leaflet-draw` are in `dependencies`** (not `devDependencies`) and added to
  `optimizeDeps.include`.
- **PaperReport** correctly splits "max depth in the valley" vs "depth at the deepest structure"
  (not swapped) and selects the acres source consistently with the Dashboard.
- **Dam‑list download design:** in‑process `QgsTask` (no subprocess / shell / env‑injection,
  GUI‑thread‑safe) and its "off the shared cancel flag" isolation is correct for the current caller.
- **Dam‑id → GeoTIFF naming is safely sanitized**; no SSRF / shell‑injection anywhere in the DEM
  path.

---

*Prepared by an automated multi‑reviewer audit with adversarial verification. File:line references
are against head `4426ea87`.*
