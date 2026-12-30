# Changelog

## 2026-12-30 (license of the engine core)

- **The shared engine core is proprietary.** The files in `scripts/core-manifest.json` are no longer under the PolyForm
  Noncommercial License: `ENGINE_CORE_LICENSE.txt` holds their terms (all rights reserved), the same as DamIT Desk's. The
  rest of the app stays PolyForm. Copies published before this keep the terms they came with. No engine file changes.

## 2026-12-25 (engine 2026.12.25, from damit: bends in the routed flood, empty receptor lists)

- **The routed flood follows a valley round its bends.** Distance down the traced channel is measured along the channel, so
  the flood no longer nearly vanishes where a valley turns sharply. ND00199 on its 30 m test terrain: channel 11.1 to
  14.6 km, 5,893 to 6,289 ac flooded, outflow 19,789 to 18,607 cfs. A straight valley stays within 0.2 ft and 0.05 hr.
- **An empty receptor list is no longer a clean Low.** It is held at "Review (no structures or roads listed)", also for an
  imported run. A hold that says more ("911 points not looked up") keeps its own label (`screen-holds.ts`). A list with
  structures but no road keeps its class, and below High the reasons say roads and railroads were not checked.
- **Saved terrain layers ask to be rebuilt.** The accuracy envelope has not been re-scored (`docs/accuracy-envelope.md`).

## 2026-12-25 (Low with nothing said, and dams mixed up)

The shared engine files are unchanged and no flood, breach or desk depth moves. Some screens move from Low to Review,
and a dam whose later flood reaches more 911 homes is screened on them too.

- **An imported run of record keeps the desk's Review holds.** `analysisOfRecord` ranked the receptors on the run from
  Low up and lost every hold `analyze()` applies (911 points not looked up, elevations missing, crest off the DEM,
  crest not tied, direction unknown, 911 pads). `src/lib/crest/screen-holds.ts` works them out from the record; its
  test runs it beside `analyze()`, so a hold added to the engine without its twin shows up. A class the run reached is
  in the label ("Review (crest does not match the DEM; High on the imported run)"). The triage reads the same holds:
  a held screen is uncertain, never clearly trivial. Test: `screen-holds.test.ts`.
- **911 homes are sampled where they are.** Homes made from 911 address points keep `lon` / `lat`; one saved without
  takes them from the lookup saved with the dam. A saved sample more than 10 m from its home is not used and the home
  reads unresolved ("re-import the run"). Test: `nd911-receptors.test.ts`.
- **Homes a later flood reaches are added, or counted.** The Flood step adds them and looks the points up again when
  the flood outgrows the saved box. `nd911Removed` on the record keeps what you took out. Until they are added the
  label says "Review (3 homes not screened)" on the Screen, Report, `dam.json` and triage; a High stays High with the
  count. A record saved before this has no such list, so it asks: add them, or leave them out. What you leave out one
  at a time is kept meanwhile (`nd911RemovedPartial`). With a run of record,
  its own flood is what counts, checked once its rasters are loaded (`nd911RunKey`). Test: `nd911-gap.test.ts`.
- **A dam added by hand is handed off under its own id.** The "NEW" in the NID box was the folder name, `DAM_ID` and
  `only_ids` for every such dam. `handoff_id()` (`crest-desktop/crest/handoff.py`) and `dam.json` use the record's id
  until an NID ID is entered. A `dams/NEW` folder from before is not used or changed, and the log names the dam in it.
  Tests: `tests/test_handoff.py`, `desk-file.test.ts`.
- **"Apply to this record" with another dam** clears the first dam's imported run (also one still loaded), LISFLOOD-FP
  point and cell size, starting pool, Manning's n and crest check, and says so first. Test: `nd-dams.test.ts`.
- **Restore samples adds, never removes.** Test: `store.test.ts`.
- **A dam with an empty receptor list is no longer triaged "Clearly trivial".** Crest does not look up roads or railroads, so
  with no structure on the list nothing was screened: the triage reads "Uncertain: run it" and says so, also under an
  imported run. A dam with receptors that stay dry can still be trivial. Expect many more rural dams under Uncertain in
  the batch screen. A batch row whose 911 lookup failed gives that reason first. Tests: `triage.test.ts`, `batch.test.ts`.

## 2026-11-23 (local DEM named in labels)

- **A local DEM chosen in the desk is named on the Flood panel, legend, map credit and inspector (was always "3DEP").**
  Layers built on a local DEM are stamped with its label (`stampTerrain`); 3DEP is unchanged. Ported from damit-desk
  (Absaraka desk test 2026-11-21). Test: `src/lib/crest/outline.test.ts`.


## 2026-11-22 (desk TR-60 is not handed off as NRCS TR-60)

- **The desk's "TR-60 width" is now "Height-multiple width (2H piping, 3H overtopping; screening)", and the flood-model
  hand-off refuses it.** The Runner's TR-60 is the NRCS 1,100·Br^1.35 peak, a different breach (Absaraka audit). A shared
  NRCS TR-60 default starts new records on Froehlich (2008) with a note. Desk results are unchanged.

## 2026-11-21 (default Manning's n 0.05)

- **Default floodplain Manning's n is 0.05 (was 0.06). This changes results for records without their own n.**
  Crest follows the suite: DamSafety_Core/defaults.json (Runner 3.27.0) and DamIT Core 0.3.3 (damit#160) moved
  the shared `manning_n` to 0.05, and DamIT Desk followed in damit-desk #8. `SUITE_VALUES.manning_n` (the copy of
  the shared defaults file) and the built-in floodplain n (`DEFAULT_ROUGHNESS.nFloodplain`, `routing.ts`) are now
  0.05. A record that sets its own n (Breach step, Advanced) is unchanged. A record left on the default gets a
  slower, deeper routed flood and needs its terrain layer built again. The LISFLOOD export writes `fpfric 0.0500`.
  The channel n stays 0.035. damit's `damit_crest` copy moved in the same pair (damit #165), so the engine files
  match line for line and `engine-sync-allow.json` is unchanged.

## 2026-11-21 (install test fixes)

- **Settings > Save writes the shared defaults file on Linux.** With the Qt window (Linux), pywebview's link to the
  app (`window.pywebview.api`) arrives a moment after the page opens. `settings-store.ts` decided once, at page
  open, that there was no app and kept every Save in the browser only. It now listens for `pywebviewready` and
  switches to the file when the link arrives, so Save writes `defaults.json` and the panel says where. Test:
  `src/lib/crest/settings-store.test.ts`.
- **Time limit reached is said plainly.** When `CREST_SCREENING_TIMEOUT_S` stops the screening, the log gets a
  "TIME LIMIT REACHED" line naming the limit, the step that was running and the steps whose outputs are kept, the
  job carries `timedOut` and that `warning`, and the Report step shows it in an amber box. No partial flood or class
  is shown: the screening engines are stopped from outside and leave none (see the PR for what keeping partial
  depths would take). Tests: `tests/test_handoff.py`, `scripts/desktop-bundle.test.mjs`.
- **Check QGIS names the launcher's profile.** It said "default profile (QGIS_CUSTOM_CONFIG_PATH not set)" when the
  suite's `qgis-process-*.sh` / `.cmd` launcher sets it. It now reads the launcher (read only, never run), then
  Crest's environment, and says where the value came from. Same fix as damit-desk #5. Test:
  `tests/test_check_handoff.py`.
- **Suite data folder from the QGIS "Start here" setting.** Between `NDSUITE_DATA` and `~/.ndsuite/config.json`,
  Crest now reads `ndsuite/data_folder` from the QGIS profile its qgis_process uses (the suite's own order). The log
  says which source was used, and the "not set" message lists all three and the exact `ND_Dam_Suite_Pack` name.
  Test: `tests/test_suite_folder_lookup.py`.
- **No GTK traceback on Linux.** When GTK's Python bindings are missing and Qt's are installed, Crest sets
  `PYWEBVIEW_GUI=qt` (unless you set it), so pywebview no longer prints "GTK cannot be loaded … No module named
  'gi'" before opening with Qt. Test: `tests/test_linux_backend.py`.
- **Install docs:** README and INSTALL.txt use a virtual environment for pip (Linux refuses a system-wide pip),
  say to clone the repository (there is no zip), explain how the data folder is found, and correct the Settings >
  Save line.

## 2026-11-21

- **The screening's local DEM folder holds the chosen DEM only.** The 2026-11-20 change passed the DEM's own folder
  as `local_dem`, and DamSafety_Screening's tool 2 mosaics every raster under that folder (`list_local_tiles`), so
  model results (hmax, vmax, arrival) or a second DEM sitting next to the DEM were mixed into the terrain; for
  `<work>/dem.tif` that folder was the whole work folder. `layers.stage_dem_folder()` now fills
  `<work>/screen_dem` with the chosen DEM alone (a symlink, else a hard link, else a copy on Windows without the
  symlink right; a VRT with relative tile paths is written out with absolute ones) plus its own sidecars, and
  `local_dem` points there. The DEM's folder is only read. The offline pack's `<suite>/dem` folder still goes in as
  it is (by the suite's convention it holds the DEM only). Same staging as DamIT Crest (damit #163). Tests:
  `tests/test_screen_dem_folder.py` (a decoy raster next to the DEM, relative VRT tiles, the work folder's
  `dem.tif`, the pack folder, copy fallback), `tests/test_handoff.py`.

## 2026-11-20

- **Screening uses the dam's own DEM for every clip.** `crest-desktop/crest/qgis_run.py` `_settings_arg()` only wrote
  the ND offline pack's DEM or `<work>/dem.tif` into `crest_settings.json`, so a DEM typed in the Report step's DEM
  field, chosen with "Choose DEM", or set in `CREST_DEM` never reached the screening, and its larger clips downloaded
  USGS 3DEP afresh. The screening now gets the same DEM as the flood model (`dem_path`: the DEM field, `CREST_DEM`,
  the chosen DEM, `<work>/dem.tif` / `dem.vrt`, then the pack's DEM) as its local DEM folder (`terrain_source` 1,
  `local_dem`, `larger_clips` 2), and the log names it. Same fix as DamIT Crest (damit #146). Tests:
  `tests/test_handoff.py` (GateTests).

## 2026-11-18

- **Security: the browser fallback no longer puts the API token on the browser's command line.** When no pywebview
  window starts, the OS starts the browser with the address as an argument, which other local users can list for as
  long as that browser runs. The fallback now opens `/launch?code=<one-time code>`; the server swaps a valid code,
  once and within 120 s, for a 303 redirect to `index.html#crest-token=<token>` (the token is only in the HTTP
  response on the loopback connection). A used, expired or wrong code gets a plain refusal and no token; a second use
  prints a warning in the terminal. If no browser starts, the one-time link is printed. Residual risk: a local user
  who reads the code and uses it before the browser does gets the token; the browser then shows "already used" and a
  restart makes a new token. The pywebview window is unchanged. Tests: `tests/test_local_api.py`.
- **Docs: the printed address.** README (Desktop app) and `crest-desktop/INSTALL.txt` say the printed address carries
  no token (the desk loads, its `/api/` calls are refused), and how the window and the browser fallback get it.
- **Security: the desktop API token is no longer handed out over HTTP.** `GET /api/token` (added 2026-11-17) answered
  any loopback client that sent no `Origin` header, so another process or another OS account on a shared machine
  could still fetch the token and drive the local API as the Crest user (security audit 2026-11-18, F1). The endpoint
  is gone. The desk window now opens at `index.html#crest-token=<token>`: a URL fragment is never sent to the server,
  the page moves it into `sessionStorage` and strips it from the address. The printed address has no token, so opening
  it in another browser shows the desk with its `/api/` buttons refused. Tests: `tests/test_local_api.py`,
  `src/lib/crest/crest-token.test.ts`.
- **Accuracy (from the Edenville test; #116, paired with damit #120). The routed flood's numbers change.** Six changes,
  Crest still a screening tool: (1) *Larger starting terrain*: `OUTLINE_MAX_PX` is a cell budget (3000² cells), not a
  side cap; the first corridor is shortened rather than coarsened (it keeps 10 m cells), 3DEP is read in 2000 px tiles
  (two at a time) pasted into one grid, reach growth fetches only the new bands (one retry), a box past the budget is
  cropped back to the traced river before it coarsens, and growth stops at 12 rounds or 60 km. (2) *Edge-aware
  containment*: a trace that runs off the terrain while at least half the release is still travelling is not
  "contained", so the reach keeps growing. (3) *Lakes as level pools* (`pools.ts`, `routing.ts`): a flat, wide run of
  section beds is routed by storage-indication with a broad-crested weir over the outlet section, clamped at the lake
  surface; the note says when the rise would top the outlet's embankment (Crest does not breach it; use the Runner's
  cascade). (4) *3DHP lake flowlines* (`flowlines.ts`): USGS 3DHP waterbody-connector lines are burned 5 cm into flat
  water cells for the trace only, so it crosses a lake where the river runs; off in the offline / local-DEM paths and
  with `batch-dams --no-flowlines`; a failed read is a note. The CSP adds `hydro.nationalmap.gov`. (5) *Taller
  recuts*: sections that cannot carry the breach peak inside their lower bank are recut taller. (6) *Scoring harness*
  `scripts/score-batch.mjs` (scores Crest against a folder of Runner runs, `--sweep`, `--wet-ft`; writes
  `scores.jsonl`, `scores.csv`, `SUMMARY.md`). As reported in #116: Edenville to Sanford attenuation about 32 % (was
  about 19 %), Sanford Lake found as an ~842 ac level pool; mean CSI on the four ND baselines 0.49 -> 0.48 at 0.1 ft
  and 0.37 -> 0.40 at 1 ft; DWR-2801 now finishes contained. `TRACE_VERSION` stays 8 and
  `docs/accuracy-envelope.md` was not re-scored in this change (see the docs audit of 2026-11-18).
- **Security scans: two false positives cleared (#115, CI only).** The picomatch ReDoS advisory (`osv-scanner.toml`)
  and the `build-info.json` hashes (`.gitleaks.toml`) no longer block the Security-scans job. No app change.
- **Check QGIS hand-off.** A new button on the Report step's "Plugins already in QGIS" panel checks the link to the
  DamSafety plugins without running a dam: it says which `qgis_process` the desk found, which QGIS profile it reads
  (with the dam-suite launcher, the link in `~/dam-suite/qgis-process/damsafety`), and whether each tool the buttons call
  is registered there (`nddam:preflight`, `nddam:runchain`, `ndbreach:rundam`, via `qgis_process help`). It writes
  nothing. Server: `POST /api/check`, a job like the others (`crest/qgis_run.run_check`). Asked for after the
  2026-11-18 install test, where the hand-off could not be tested from the desk.
- **The desk prints its address when it starts.** `python run.py` (and the dam-suite launcher `open-nd-crest.sh`) now
  prints `Crest desktop: http://127.0.0.1:47231/index.html` (or the random port it took when 47231 was busy) as soon as
  the server is up, flushed so it shows even when the output is a pipe. Before, the address only appeared when there was
  no webview, and could stay in the output buffer. Found in the 2026-11-18 install test.

## 2026-11-17

- **Desktop CSP: no more Uncaught EvalError at startup.** pywebview binds `window.pywebview.api` with `new Function` and wraps return values in `eval(...)`, which the desktop Content-Security-Policy (`script-src 'self'`, no `unsafe-eval`) refused. The desk now rewrites that binder to a closure and runs evaluate_js without eval (`crest/webview_csp.py`) so the policy is not weakened. Crest.html and the web app are unchanged. Tests: `tests/test_webview_csp.py`.
- **The drawn dam line is sent to ndbreach:rundam as DAM_LINES.** The Report flood button used to skip it because the line is still longitude and latitude, so the Runner fell back to the lowest ground within 150 m and skipped the toe band (5 m out to H×(slope+1), 3:1 when the slope is unknown, 150 m cap, with the side check). The line is now passed as `dam_line.geojson`; the Runner reprojects it to the DEM. A dam with no drawn line is unchanged. Tests: `tests/test_handoff.py`.
- **Screening settings from the pack also set larger clips to the local DEM.** `crest_settings.json` already pointed terrain at the pack mosaic, but `larger_clips` was left at the screening default (a fresh 3DEP download). It is now 2 (local DEM folder) whenever a pack or local DEM is used.
- **The Runner now takes the crest from the drawn line.** With DAM_LINES, ndbreach:rundam places the crest at the middle of the drawn dam line when that is within 500 m of the dam point, not at the dam point.
- **Security hardening.** Map tooltips now escape HTML, so a dam or receptor name from an opened file can no longer
  run script (XSS) on the Results or Dashboard map. The desktop app's per-launch API token is handed to the page from
  a `GET /api/token` fetch (guarded by the same Host/Origin checks) instead of a `<meta>` tag, so a saved copy of the
  page can never carry the token; the `X-Crest-Token` header auth is otherwise unchanged. Added a `LICENSE` (PolyForm
  Noncommercial 1.0.0, matching how the DamIT repo licenses the Crest app) and a `SECURITY.md`.
- **Removed the one-file `Crest.html` build.** The desktop app and the web app are unchanged; only the single-file
  `npm run build:crest-html` output and its build plumbing are gone. No engineering numbers change.

## 2026-11-13

- **Starting pool and roughness can be changed; Settings reads the suite's shared defaults.** The breach still
  starts at the top of dam with a piping failure, but the Breach step now has an Advanced section: start the breach
  at the normal pool or at an entered elevation (the head and the storage in the breach equations follow the pool; a
  pool that cannot be used falls back to the top of dam with a W-V1 flag), and set Manning's n for the channel and
  the floodplain of the routed flood (it was fixed at 0.035 / 0.06 with no way to pass another). A header Settings
  panel holds the shared defaults file the QGIS plugins read (`dam-defaults` format: starting pool, failure mode,
  breach equation, Manning's n): the desktop app reads and writes `~/DamSafety/defaults.json`, the web desk keeps the
  values in the browser and opens / saves the file, and `batch:dams` takes `--defaults`. New records, picker records
  and batch rows start from them; existing records keep their values and say where they differ. `dam.json` (Report
  step and the desktop dam folder) gains `assumptions` (used / differs / shared values, as a Runner run writes),
  `starting_pool_ft`, `starting_pool_rule` and the two n values. Default records are unchanged to the last digit and
  their saved terrain layers stay valid: the layer fingerprint only moves when a record leaves the defaults, so
  `ENGINE_VERSION` is not bumped. The desk file reads the three new record fields. The engine-sync workflow now
  compares a PR with damit's branch of the same name when it exists.
- **Engine sync check across crest and DamIT.** The old `check-engine-parity.mjs` hashed `engine.ts` and
  `warnings.ts` against a pin kept in the same repo, so it never compared crest with `damit_crest` (the two repos'
  pins already differed), was not run by CI, and did not cover `spread.ts`, `outline.ts` or `routing.ts`.
  `scripts/check-engine-sync.mjs` reads both copies and compares them line for line; the only allowed differences are
  the four line pairs in `scripts/engine-sync-allow.json` (the VERTCON grid import, the disclaimer wording, two comment
  lines), each with its reason. An allow entry whose line has gone fails the check, so the list cannot rot. The
  `Engine sync` workflow runs it on every push / PR and daily (so a damit-side change shows up), checking damit out
  sparsely. The same script and allow list go into damit. Tests: `scripts/check-engine-sync.test.mjs`.
- **Content-Security-Policy and Subresource Integrity.** Crest had neither (the open item from the security passes;
  an earlier test even asserted there was no policy, so the PLSS lookup could not be blocked by one).
  `src/lib/crest/csp.ts` now builds one policy for all three shells: scripts from the app only, `object-src 'none'`,
  no framing, and `connect-src` / `img-src` limited to the services the desk names (USGS tiles, OpenStreetMap, 3DEP,
  ND 911, BLM PLSS, and a `VITE_CREST_TILE_URL` server when set). The web app sends it as a header with a per-request
  nonce (`src/server.ts`; the router puts the nonce on the framework's inline hydration script), the desktop server
  sends it from `web/security-headers.json` on every response, and `Crest.html` carries it in a `<meta>` tag with the
  SHA-256 of its one inline script. No `unsafe-inline` / `unsafe-eval` for scripts. The desktop `index.html` carries
  `sha384` integrity hashes for its script, preloads and stylesheet; `.gitattributes` keeps line endings in
  `Crest.html` and the bundle from being converted (that would break the hashes). `CREST_NO_CSP=1` drops the desktop
  policy if a webview needs it. `vercel.json` adds `nosniff` / `X-Frame-Options` / `Referrer-Policy` to static files.
- **The two Google Fonts are gone.** The web shell linked IBM Plex Sans and Source Serif 4, and no style rule used
  either. The link is removed, so the web app loads nothing from a third-party origin.
- **Browser click-through test.** `npm run test:e2e` (`e2e/`, Playwright + Chromium) opens `Crest.html` from disk, the
  desktop bundle behind its Python server and the built web app, and walks the eight steps on the first sample dam:
  record, breach, build the terrain layer (worker), 911 lookup, results, dashboard, screen, report, download
  `dam.json`. Every public service is stubbed from the committed fixtures, so it needs no network. It fails on an
  uncaught error, a console error, a request to a host it does not know, or anything the policy blocks, and checks an
  injected inline script is refused. CI runs it (new `e2e` job), and the desktop Python tests now also run on
  Windows and macOS runners.
- **Desk backup and restore.** The records lived only in browser storage: a cleared browser, another computer or a
  full quota lost them, and a `dam.json` could not be read back. Under the dam list, **Save desk to file** writes every
  dam whole (inputs, receptors, geometry, saved lookups, terrain layer) to `crest-desk-<date>.json`, and **Open desk
  file or dam.json** reads it back: *Add to this desk* never overwrites (an identical dam is left alone, a changed one
  is added as "(from file)"), *Replace this desk* swaps the desk for the file. The Report step's `dam.json` now also
  carries the whole record under `crest_record` (the Runner and Screening ignore unknown keys), so it reopens exactly;
  an older or desktop-folder `dam.json` reopens from its inputs with a note about what it did not hold. A file is
  rebuilt field by field through a reader typed on every `DamRecord` key, so a new field cannot be left out of a
  backup. The over-quota banner now points at Save desk to file. `src/lib/crest/desk-file.ts`,
  `src/components/crest/DeskFiles.tsx`; tests `desk-file.test.ts`.
- **"Restore samples" and the batch table's extra columns show again on a wide screen.** A stray `.hidden { display:
  none }` in `styles.css` sat outside Tailwind's layers, so it beat `lg:block`, `sm:table-cell` and `md:table-cell`:
  the sidebar's Restore samples button and two batch-table columns were hidden at every width. The rule is removed
  (Tailwind's own `hidden` does the job).
- **The browser batch runs again, and a large one can be left running.** Two things:
  - *Fix.* Every browser batch died on its first finished row with "Illegal invocation": `BatchRowBuffer` kept
    `setTimeout` / `clearTimeout` as properties of an object and called them as its methods, which a browser refuses
    (Node does not, so the tests passed). Each lane produced one row and the run stopped with no message. The timers
    are now called bare; `batch-store.test.ts` stands in for the browser's check.
  - *Resumable at any size* (`src/lib/crest/batch-job.ts`). Above 300 structures the screen used to send you to the
    command line. Now the selection being run is saved, so after Stop, a closed tab or a crash the screen reopens on
    it with "N finished, M to go" and one Resume; rows are also written when the tab is hidden or closed, and closing
    mid-run asks first. Six terrain / network failures in a row pause the batch instead of failing everything left;
    it retries by itself after 1, 2, 5, 10, 15, 30 min or when the connection returns (*Stop retrying* ends that),
    and those failed structures are retried, never kept. The screen is kept awake while it runs. Only the 300 most
    recent records are held in memory; any other finished row's record is rebuilt on **Open in desk**, which also
    makes Open in desk work after a reload. Tests: `batch-job.test.ts`.
- **Batch click-through test.** `npm run test:e2e` now also walks the batch screen on `Crest.html`, the desktop bundle
  and the web app (`e2e/batch-walk.mjs`): pick nine structures, Run, Stop after two, reload the page, Resume with the
  terrain service gone (the batch pauses after six structures in a row cannot reach it and says when it tries again),
  the connection coming back with the service still down (it tries at once, then waits 2 min), Stop retrying, Resume
  to the end, Download CSV, Open in desk for a row from before the reload, and Clear results. It checks that the two
  finished rows survive the reload, that no finished structure is run again, that the CSV has one done line per
  structure, and that the page reports no error other than the dropped connection the test caused. The network stub
  (`e2e/fake-network.mjs`) can now hold or drop terrain requests and hand any structure the ND00199 fixture terrain.
  Test-only: no change to the app or the bundles.
- **Finer terrain cells tested, not adopted.** Two tests of whether 3DEP's 1 m lidar would help the desk, written up
  in `docs/accuracy-envelope.md` ("Finer terrain cells"). The flood layer built at 5 m scores worse than at 10 m
  against the Runner baselines on all three dams tried (CSI at 1 ft 0.765 to 0.554 on DWR-3034, 0.350 to 0.258 on
  DWR-2865; DWR-4031's drainage trace stops after 0.3 km and the layer misses the reference). The crest read at 1 m
  is 0.9 ft higher at the median than at 10 m (65 dams) and no closer to DWR's top of dam. The desk's terrain is
  unchanged. For repeating the tests: `score-routed.mjs --cell <m> [--max-px N]` (`reach.ts` takes a `cellM`
  option; nothing in the desk passes it) and `scripts/crest-read-cells.mjs`.

## 2026-11-08

- **README starts with how to run Crest.** The first user instruction sat at line 192, after the scripts table and
  the deploy-migration notes. A **Start here** section now opens the README: the three ways to run the same desk
  (`Crest.html`, the desktop app, the web app), the eight steps in a sentence each, and what needs the network: the
  basemap tiles whenever a map shows; the terrain layer, the 911 points and the PLSS sections one request each on a
  button, saved with the dam; Google Fonts on the web app only. The false "Tiles are the desk's only network use"
  (`__root.tsx` loads two Google Fonts; `outline.ts`, `nd911.ts`, `plss.ts` and the dashboard hillshade all fetch) is
  corrected there, in the Basemap and Desktop sections, in `vite.desktop.config.ts` and in the desktop smoke test's
  wording. The scripts table moved under **For developers**.
- **Warning codes.** Only the two NID height checks had codes (W-H1, W-H2); every other review flag was free text,
  rendered with the text as its React key (two equal texts collided) and impossible to name in a report or a bug.
  `src/lib/crest/warnings.ts` is the catalogue: `Warning = { code, severity: info | warn | stop, text }` with W-D1
  (datum), W-V1 (volume / input band), W-R1 (reach incomplete), W-E1 (extent probe failed), W-P1 (pad terrain
  failed), W-S1 (layer stale) beside W-H1 / W-H2. The engine's datum and flood checks, `volumeCheck`, the NID height
  checks and `outlineState`'s stale message now carry codes; `Analysis.datum.flags` / `flood.flags` sit beside the
  unchanged `warnings` string lists, and `warningText()` / `datumFlags()` / `floodFlags()` adapt either way, so every
  consumer and test that expects strings still gets exactly the text it had. No threshold or wording moved. The
  Record aside, the Flood flags, the guided-setup and dashboard pills and the paper report show the code before the
  text with stable keys; the README lists the codes. Tests: `warnings.test.ts`.
- **Record step validates what is typed.** The number fields took anything and the engine clamped silently to a
  warning shown only on the Record aside. Height (4–200 ft), storage (1–500,000 ac-ft) and length (40–20,000 ft) now
  carry `min` / `max` from the one `INPUT_RANGE` the engine clamps with, every number field has `inputMode="decimal"`
  (the numeric keypad on a phone), and the field's own out-of-range text (the same W-V1 sentence) shows under the box
  in amber with `aria-invalid`. Latitude and longitude carry their ranges, and the two swapped (a North Dakota
  longitude in the latitude box) is caught under both fields and on the guided Record card (`guided.ts
  locationProblem`, shared by `recordProblems`).
- **Results: the "Terrain outline" map mode works.** It was permanently disabled with a note about a branch merged a
  week ago. It now shows the layer saved with the dam (the routed flood or the bathtub outline, read with
  `outlineState` the way the guided setup does, labelled accordingly), fits the map to it, and is disabled with the
  layer's own reason ("not built yet", "inputs changed, build it again", offline) only when there is nothing current
  to show; if the layer goes stale while showing, the map falls back to the desk strip.
- **Batch table: sort, filter, sticky header, copy id, no 760 px floor.** The results table is its own component
  (`BatchTable.tsx`, on `@tanstack/react-table`): every column sorts (triage, screen and status in worklist order,
  numbers with blanks last; a third click restores the worklist order), one box filters on triage, county, id, name
  or status, the header stays while the body scrolls, each row's id has a one-click copy, and the county, screen and
  released columns fold away below the sm / md widths (the CSV has them all) so the table fits a phone. The default
  order is still `sortRows`. The run loop in `BatchScreen.tsx` is untouched.
- **Batch "Open in desk" no longer adds a record on every click.** It selects the record already on the desk for
  that structure when there is one (an earlier open, or a record from the NID / DWR pickers, matched on the structure
  id in `nid` / `nidId` or the batch record id) and only adds one when none exists; a dismissable note on the desk
  says which it did and that the terrain layer is rebuilt on the Flood step in one click.
- **Batch time estimate learns from the run.** It was the fixed 8 s / 25 s prior halved. `batch.ts runningEstimate`
  keeps that prior until three rows of the run are timed, then uses the mean of `row.seconds` per size class (a class
  with no timed row borrows the overall mean scaled by the prior ratio) over what is still to run, two at a time,
  updating as rows finish; the summary line says the measured per-structure times once it has them.
- **Accessibility basics.** The screen-level badge was colour alone: it now carries a glyph-and-letter mark (▲ H,
  ■ M, ● L, ? R) and an `aria-label` with the level's meaning. The batch load error has `role="alert"`. The map
  legend's layer toggles (flood strip, terrain outline, PLSS, 911) are real buttons with `aria-pressed`, in tab order,
  with a visible focus ring over the tiles.
- **Dead app-builder scaffolding removed.** `src/lib/{auth,app-data,multiplayer,og}`, `src/lib/db.ts`, the preview
  bridge and path-prefix rewrite, `server/`, `migrations/`, `scripts/{migrate,migration-plan,preview*,brand-check,
  sign-out-plan,check-auth-invariant,grok-*,browser-*,write-atomic,with-app-env,app-env-plugin}.mjs` and their tests,
  `.grok/`, `public/__grok` and `public/og.jpg`: all imported only by `src/routes/__root.tsx` (AuthProvider, the
  preview bridge) or by nothing, with `VITE_AUTH_ENABLED=false` and `deploy.database=false`. `__root.tsx` now renders
  the desk alone; `vite.config.ts` is TanStack Start + Nitro (Vercel preset) with no plugins of its own; `npm run
  build` is `vite build` and `vercel.json` runs it (no migration step; `build:deploy`, `db:migrate`, `check:auth`,
  `preview:*` are gone). Dependencies dropped after a repo-wide import grep: `@electric-sql/pglite`, `pg`,
  `@types/pg`, `kysely`, `better-auth`, `jose`, `@tanstack/react-query`, `react-hook-form`, `@hookform/resolvers`,
  `zod`, `playwright`, every `@radix-ui/*`, `cmdk`, `vaul`, `sonner`, `react-day-picker`, `date-fns`, `recharts`,
  `react-resizable-panels`, `class-variance-authority`, `tailwind-merge`, `clsx`, `tw-animate-css`. The
  `package-lock.json` was pruned to the packages the remaining tree reaches (kept entries byte-identical, flags
  recomputed); `npm install` after pulling confirms it. `build-deps.test.mjs` now also fails if a removed dependency
  comes back or a listed one is imported by nothing. The SSR shell stays: TanStack Start is not a one-line swap for
  a static SPA (the route tree, `Scripts` / `HeadContent` and the Nitro preset are wired through it).
- **The inundation layer builds in a Web Worker, and can be cancelled.** On a 10 m terrain (ND00199's box is 1,090 ×
  996 cells) the build ran about 4.7 s on the main thread with 2 s stretches that never yielded (the volume spread, the
  polygoniser), so the page froze and a click on Cancel had nowhere to go. The trace, routing, spread, settle and
  polygonisation now run in a dedicated worker (`src/lib/crest/inundation.worker.ts`, inlined into `Crest.html` the
  way the results worker is), the status lines still arrive, and **Cancel** on the Terrain inundation panel stops the
  build. Where a worker cannot start the build runs in-thread as before, now yielding inside the spread and the
  polygoniser too. The layer itself is unchanged: the depth grid and the GeoJSON hash the same as before.
- **Batch screen: a worker pool, and rows kept in IndexedDB.** The batch builds each structure's layer on a pool of
  inundation workers sized to the machine (one per spare core, at most 4; the "at N at a time" estimate follows it),
  so the tab stays live through a county. Result rows go to IndexedDB in one transaction every 10 rows or 2 s instead
  of rewriting one localStorage string per row (a statewide run would have hit the ~5 MB quota); rows an older Crest
  left in localStorage are moved across. The finished records kept for **Open in desk** no longer hold their terrain
  layer (2–5 MB each; it is rebuilt on the desk in one click), and the running worklist is kept in order by inserting
  each arriving row rather than re-sorting.
- **Maps draw the terrain layers on canvas, simplified to the zoom.** A 10 m routed layer (six MultiPolygons, ~80,000
  vertices) was drawn as SVG paths and rebuilt on every render that re-derived it. The Flood-step and dashboard maps
  now draw a copy simplified to about half a pixel at the current zoom level on a Canvas renderer, re-simplify only
  when the zoom level changes, and redraw only when the layer's content changes (`src/lib/crest/geo-simplify.ts`;
  exports, areas and the 911 / PLSS lookups keep the exact rings).
- **Faster passes in the engine, same numbers.** The spread sorts its cell index once (a typed-array merge sort) instead
  of boxing and sorting every stretch's cells; the pool settling visits only the wet span of each row and stops early
  once nothing moves more than 1e-4 ft in a sweep (`SETTLE_TOL_FRACTION`; it reports the sweeps it ran); the band
  polygoniser traces every band's edges in one pass over the grid instead of six; the 3DEP response is read with one
  typed-array copy instead of a DataView call per cell. The 30 m and 10 m ND00199 builds are bit-identical to before.
- **`Crest.html` no longer parses the structure tables on open.** The three data bundles (2.2 MB of JSON, 1.64 MB of
  it the batch's structure list) were flattened into the single file's one script and parsed on every open. They are
  now packed gzip + base64 (about 450 KB; the file is about 1.7 MB smaller) and inflated with `DecompressionStream`
  the first time the picker or the Batch view asks (with fflate's gunzip where a browser lacks that API); the web and
  desktop builds keep them and `geotiff` as their own lazy chunks (`vite.desktop.config.ts`). Rebuild the desktop
  bundle and `Crest.html`.
- **The desk says when it is no longer being saved.** A localStorage overflow — a big record, or the auto-fetched
  `nd911` address cache (the 911 panel fetches on mount, thousands of points over a town) — was only `console.warn`'d,
  so from then on every edit (a hazard-class override, receptors, elevations) lived in memory only and was lost on
  reload with no sign. `deskStorage.setItem` now records the failure on a `useSaveStatus` store and the desk shows a
  banner, so a desk that is no longer being saved says so. No computed value changes. (audit H16, failure channel;
  moving the `nd911` / `plss` caches out of localStorage into IndexedDB so the overflow cannot happen is a separate,
  flagged follow-up.)
- **A stale tab no longer clobbers a newer tab's saved desk.** Two tabs each hold their own records, and zustand
  persist writes the whole desk on every edit, so a tab holding an old snapshot overwrote a newer tab's save and the
  next load's orphan GC then deleted the dam and its IndexedDB layer the other tab had added. Each save now bumps a
  monotonic counter (`crest-desk-seq`); a tab that sees a newer counter from another tab stops saving — so it never
  overwrites the newer desk — and the desk asks the engineer to reload. No rehydrate, no new deletion path, and the
  GC is unchanged (a bare storage-event rehydrate destroys every saved layer, and merge-on-write breaks `restore()` —
  both verified). No computed value changes. (audit H17)

## 2026-11-07

- **A flood faster than the ACER TM 11 chart's velocity axis is high danger, as in the suite.** `acer.ts zone()` read a
  velocity past the chart's last column (house 25 ft/s, mobile home 16 ft/s) AT that column, so a shallow fast flood
  screened judgment zone / Medium, and its header claimed the suite had no velocity-past-axis rule. The suite's
  `tm11_curves.zone()` returns HIGH past either axis ("the figure does not say a faster or deeper flood is safer"),
  and the Helper and the Runner screen with it. `zone()` now does the same. Direction: Medium → High for a wet house
  shallower than 0.73 ft at more than 25 ft/s and a mobile home shallower than 1.86 ft at more than 16 ft/s; imported
  LISFLOOD / HEC-RAS runs ranked on the desk now agree with the Helper and the Runner. `acer.test.ts` locked the wrong
  result (`zone("house", 0.5, 30)` as "judgment") and is inverted. (Grok audit 2026-11-07, 3.3)
- **Every export says which Crest wrote it.** A new build version `crest_version` = `<package.json version>+<short git
  SHA>` (`version.ts`, injected by both Vite configs from `scripts/crest-version.mjs`; `+local` without git) is stamped
  on the flood strip and terrain GeoJSON (collection and features) and KML, in `dam.json` (which carried no version at
  all), as a comment row in the batch CSV and in the Report footer. `ENGINE_VERSION` stays the engine's own method
  version, bumped to 2026.11.07 with a comment that it must move whenever `analyze()` changes its numbers; it had
  stayed at 2026.10.30 through every numerics change while the terrain layer's `TRACE_VERSION` went 2 → 8. The
  version is the committed version + the SHA of HEAD, never a timestamp, so the committed bundles stay reproducible.
  package.json gains `"version": "0.1.0"`. Exports snapshots regenerated.
- **Failures that were silent now say what did not happen.** (a) The terrain outline's extent probe swallowed every
  error and the triage read "no extent check (built before it, or the probe could not be built)": the layer now carries
  `stats.extentError` and the triage says "the routed-spread probe failed (<reason>)". (b) A 3DEP 502 or timeout
  during the 911 pad lookup marked the pads "estimated" with the note "no terrain at the point", on the desk and in the
  batch: the note and the screen's Review text now say "terrain request failed (<reason>), look the pads up again",
  and the Flood step's 911 panel offers that retry; "no terrain at the point" is kept for a NoData hole in a grid that
  came back. (c) A failed 911 lookup in the batch left `structures_inside` null but let the screen and triage run on
  zero receptors; the row's note now reads "911 lookup failed (<reason>); structures unknown", `structures_flooded` is
  null too, and the triage is forced to at least "Uncertain" with that reason (never "Clearly trivial"). (d) An
  IndexedDB error while saving a dam's inundation layer resolved silently while the desk said "saved with this dam":
  `saveOutline` now resolves false, warns, and the desk's terrain panel says "layer not saved (storage error: …)".
- **The batch command line resumes from a `batch.jsonl` cut short by a kill.** A row appended as the process was killed
  left a partial last line that `JSON.parse` threw on, so the next start crashed and the run could not resume. Rows are
  now written as one fsynced line each, a cut-short last line is dropped with a warning (that structure runs again),
  and a corrupt line anywhere else stops the run and names the line number. The CLI keeps every row in the file across
  resumes while the desk's Resume keeps only the current selection; that difference is now documented in the code and
  the README, not changed. New `scripts/batch-dams.test.mjs`.
- **The desk notices a stale dam inventory.** The bundles record when they were pulled (2026-10-29 NID, 2026-10-30 DWR,
  2026-11-05 structures) but nothing compared that to today. `data-provenance.ts bundleAge(now)`: past 180 days the
  picker footer and About the dam data show an amber "Inventory is N months old; `npm run data:nd-dams` refreshes it"
  line, the Report footer and the batch CSV's comment rows carry each bundle's pull date and age.
- **Accuracy envelope brought up to the 2026-11-05 re-score and guarded.** `docs/accuracy-envelope.md` still showed the
  2026-11-04 (34524e0) scores (2801 0.255 / 0.192) while the 11-05 settle (8bc4d20, PR #75) had re-scored them (2801
  0.331 / 0.233, 2865 0.344 / 0.350, 3034 0.840 / 0.765, 4031 0.429 / 0.136, this changelog below); the trust map and the
  LISFLOOD table now carry those, citing the entry and the commit (the per-cell recall / precision / bias detail is
  marked as the 34524e0 measurement until re-measured). `triage.ts`'s module comment quoted older numbers still and is
  fixed. The page now says "Scored on trace-version 8" and `outline.test.ts` fails with "re-score the envelope" when
  `TRACE_VERSION` moves past that line.
- **CSV cells can no longer open as spreadsheet formulas.** The six CSV writers (batch, PLSS, 911, Runner worklist,
  triage, paper report) each had their own quoting and none neutralised a cell starting with `=`, `+`, `-` or `@`,
  which Excel, LibreOffice and Sheets run as a formula; the 911 address fields and DWR text are third-party. One
  `csv.ts csvCell` now prefixes such text with an apostrophe (a formatted number such as `-97.325185` is left alone)
  and all six use it.
- **A judgment-zone home is Medium by rule on an imported run, not High.** `rankSample` and
  `analysisOfRecord` defaulted `judgmentAsProbable` to `true`, so an imported run with the flag
  unset classed a habitable structure in the ACER judgment zone as High (probable loss of life),
  while `acer.ts`, `engine.ts`, `types.ts` and the desk control all default `false` (Medium by
  rule, PierreD 2026-10-30). Both now default `false`; this lowers such a structure from High to
  Medium on imported runs with the flag unset. Homes above the high line are unaffected. (audit H22)
- **Batch resume retries dams whose previous attempt failed.** The resume skip-set was built from
  every id in `batch.jsonl` regardless of status, so a dam whose last run failed (3DEP/911 briefly
  down) was treated as done and never screened. The skip-set now excludes `failed` rows; the jsonl
  stays append-only and the CSV dedupes by id, last row winning. Same fix in `scripts/batch-dams.mjs`
  and `BatchScreen.tsx`. (audit H04)
- **Desk panels no longer write one dam's data onto another.** `pickAuto`, `readGround`, the 911
  auto-lookup, the pad lookup, the manual 911 lookup and the PLSS lookup each fired a long 3DEP/911
  read and then wrote the result onto whichever dam was active when it resolved; switching dams
  mid-read corrupted the other dam's geometry, DEM crest, 911 cache, pads or PLSS. Each write is now
  guarded by the active dam id captured before the await, mirroring the inundation-build guard. (audit H25, H26)

## 2026-11-05

- **Auto-derived records aim the schematic strip down the traced channel (two-pass), not the first downhill.** A
  record from the Batch screen or *New record from DWR* has no drawn dam line, so the line was laid across the
  downhill: the lowest ground within 500 m of the inventory point. On DWR-2662 / ND00049 (Swan Buffalo Detention
  Dam 8) that is 46° (the first ~1 km of Buffalo Creek), but the creek bends east and the straight strip ran off to
  the north-east (strip CSI 0.00 against the Runner's LISFLOOD-FP run). The batch now traces the drainage with that
  first line (`traceChannel`), then re-lays the synthesized line across the chord to the trace 4 km down the channel
  (`aimAlongChannel` / `channelAim` in `batch.ts`; kept when the trace is under 1 km or turns under 5°). DWR-2662:
  bearing 46° -> 84°, strip CSI 0.00 -> 0.10 (0.01 -> 0.13 at 1 ft), routed spread 0.29 -> 0.35 (0.26 -> 0.27), on
  the local 1 m mosaic, piping. A drawn dam line is never changed. The strip is still straight: it does not follow
  bends past the chord. One more terrain request per auto-derived structure. Tests: `batch.test.ts` (channelAim;
  a DWR-2662-like valley that leaves north and bends east).
- **New records default to piping** (PierreD, 2026-11-05), the failure the Runner and the ND screening use; overtopping
  stays one click away on the Breach step. `blankDam()` and every record built from it (NID, DWR, batch).
- **Building a big inundation layer no longer fails with "The quota has been exceeded."** The desk saved its whole
  state, each dam's built layer included, to localStorage on every edit. A routed terrain flood is a large GeoJSON
  (ND00199 / DWR-2801: 5.2 MB), past Safari's ~5 MB per-site limit, so the save threw a QuotaExceededError out of the
  desk's `update()` and the guided setup showed it on the Terrain layer step. The layers now live in IndexedDB, one
  record per dam (`src/lib/crest/outline-store.ts`), and localStorage keeps only the light records (4.5 KB for the
  sample desk, from 5.2 MB). A layer saved by an older Crest is moved across on load. Saving to localStorage can no
  longer throw into the desk: a full store only logs a warning. Tests: `store.test.ts` (a 200 KB quota stand-in).
- **The routed flood draws as one sheet instead of a fan of wedges.** Each spread stretch is about one routing step
  long while its ground reaches up to 3 km sideways, so on a plain or round a bend its ground is a long thin wedge and
  each slice stood at its own level on its own wedge: next to a wet wedge lay a dry one on lower ground, dry only
  because it belonged to another stretch. The pools now settle (`spread.ts settlePools`, 100 sweeps): across every
  edge of the spread's ground, water moves from the higher surface to the lower, never more than the giver holds above
  the wet threshold, so water is only moved, never added. The reach loop's demand signal is the pour's, unchanged, and
  only the round kept is settled. CSI vs the LISFLOOD baseline (0.1 ft / 1 ft): 2801 0.255/0.192 → 0.331/0.233,
  2865 0.327/0.303 → 0.344/0.350, 3034 0.765/0.714 → 0.840/0.765, 4031 0.362/0.165 → 0.429/0.136 (4031 at 1 ft is
  8 ac of reference). TRACE_VERSION 8. `score-routed.mjs --settle N` (0 = as poured).
- **The terrain layer has an outline.** A dark line around the flood (PierreD picked option 3 of the mock-up): the wet
  cells closed by 30 m (gaps under about 60 m bridged), islands and holes under 5 ac left out, edges smoothed
  (`outline.ts extentOf`). The depth bands stay the exact wet cells and lose their own thin edges. It is drawn on the
  guided-setup, Flood and Results maps, and goes out in the terrain GeoJSON as one more feature (`kind:
  "flood_extent"`). A layer built before this keeps its old look until it is built again.
- **Batch screen: many structures at once, including every DWR dam and the DWR dugouts.** A new **Batch** view picks
  structures one by one, by county, by HUC8 watershed or statewide, from the NID main dams (948), the DWR Dams layer
  (8,955 more, all statuses but Removed / Not Built) and the DWR Dugouts layer (1,766), and runs each through the
  desk's own breach, inundation layer, 911 lookup and triage with an auto-derived record (crest from DWR NAVD 88 or
  3DEP at the point, direction from the 3DEP downhill). Results sort as a Runner worklist with a CSV and Open in desk.
  `npm run batch:dams` does the same from the command line, resumable, and reads a local DEM mosaic with `--dem`.
  New bundle `nd_structures.json` (`npm run data:nd-structures`).
- **DWR Unknown Structures in the batch and the DWR fill.** From PierreD's DWR export (not on the map service). Most
  (3,611 of 3,770) are already DWR Dams records under a new number, or NID dams: their UNK- number is now an alias that
  finds that record (UNK-2400 is DWR-16431). The other 144 are listed as "DWR unknown structure", status Unknown
  (on by default).
- **Local DEM, DWR fill, map location and breach point on the desk.** The desktop app can use a local DEM file (e.g.
  the statewide 1 m VRT) for all terrain instead of 3DEP, chosen in a file dialog and remembered. The Record step can
  make a new record from any DWR dam or dugout, and a new dam's latitude and longitude can be set by clicking the map.
  The Flood step picks the breach point automatically (lowest downstream toe along the dam line) or by a click on the
  map, and the reservoir point by a click.

## 2026-11-04

- **The web app renders on the server without crashing, and hydrates without tearing the page down.** Crest is a
  TanStack Start (SSR) app. Two things broke a production (`vite preview`) load. The Leaflet maps touch `window` at
  module load, and they were `lazy()` inside `Suspense` with no client guard, so a map in the first render threw
  `ReferenceError: window is not defined` on the server. And the guided-setup step card read `navigator.onLine`
  straight during render, so the server (no `navigator`, treated as online) and a first client render that happened to
  be offline produced different step text and React threw a #418 hydration mismatch, regenerating the whole tree on
  every load. Maps now render inside a `ClientOnly` boundary (`useSyncExternalStore`, so the server and the first
  client pass agree on the fallback), and online status comes from the shared SSR-safe `useOnline` hook (starts
  `true`, updates after mount) instead of an inline `navigator.onLine` read. Verified against the production preview:
  no server `window` error, no #418. The static desktop bundle was already clean.
- **The Results step no longer overflows a phone screen.** Its top `<section>` was a grid with an unconstrained
  (`auto`) column, so its cards sized to their content (573 px) and ran off a 390 px viewport. The column is now
  `minmax(0,1fr)` and the map cell `min-w-0`, so the content wraps to fit; the wide layout is unchanged.
- **crest-desktop fits an 800 px screen.** The pywebview window's `min_size` was `(900, 600)`, wider than an 800 px
  display; it is now `(760, 560)`.

- **Desktop "Run the flood model" without a DEM point works again: Crest sends the Runner's option numbers, not
  their text.** With Point X / Y blank the desk runs `ndbreach:rundam` through `qgis_process`, passing METHOD and TIER
  as the option text. QGIS 3.34's `qgis_process` rejects that text ("Incorrect parameter value for METHOD", then
  TIER), so the button failed on both plugin sets (ND Runner 3.27.5, DamSafety Runner 3.14.5). Crest now reads the
  option list from `qgis_process help ndbreach:rundam` once per run and sends the matching index, so a reordered
  plugin still gets the right option; if help cannot be read it sends the text as before. The `ndbreach_cli.py` path
  (Point X / Y filled in) was not affected. Test: `crest-desktop/tests/test_handoff.py`
  (`test_model_sends_enum_indexes_read_from_help`).

- **The routing reads the terrain: a Muskingum-Cunge-Todini wave in defined valleys, a frozen Muskingum-Cunge wave on
  flat plains and tiny pools.** The frozen-coefficient Muskingum-Cunge translates a wave down a flat, wide reach about
  right but attenuates it too little in a cut valley, where the real wave slows and flattens as it fills the overbank.
  The variable-parameter Muskingum-Cunge-Todini scheme (Todini 2007) recomputes the celerity and width each step at the
  local flow and captures that attenuation, but it over-damps a shallow overbank on a plain, where the celerity
  collapses and the wave bogs. The router now chooses per reach, not per dam: a reach steeper than 0.0015 whose section
  carries the peak within its banks routes with MCT, the rest stay on frozen MC. One dam can be confined upstream and a
  plain downstream and gets both. The MCT coefficients are the Courant/cell-Reynolds form, which sum to one every step,
  so the scheme conserves mass (no manufactured volume, unlike naive variable-parameter MC). Four-dam re-score against
  LISFLOOD-FP (CSI at 0.1 ft / 1 ft): DWR-2801 0.255 / 0.191 → 0.255 / 0.192 (flat plain, held on MC), DWR-2865 0.318 /
  0.282 → 0.327 / 0.303 (incised), DWR-3034 0.694 / 0.653 → 0.765 / 0.714 (confined), DWR-4031 0.369 / 0.159 → 0.362 /
  0.165 (tiny pool, held on MC). The confinement trigger is insensitive from 0.0005 to 0.002 on all four dams. Saved
  routed layers ask to be built again.
- **The spread pours each stretch on the ground beside it, not on a stripe due north or south of it.** Each stretch of
  the routed channel pours its water on the cells nearest it. "Nearest" was counted in grid steps (a 4-neighbour
  search), and by that count a point off a slanting channel is equally near a long run of it: whole grid columns went
  to one channel cell, so on the flat DWR-2801 plain the flood came out as a comb of north-south stripes up to 3 km off
  the channel, deep where a stripe crossed a low and dry between. Nearest is now the straight-line distance. Four-dam
  re-score against LISFLOOD-FP (CSI at 0.1 ft / 1 ft): DWR-2801 0.227 → 0.255 / 0.175 → 0.191, DWR-2865 0.295 → 0.318 /
  0.311 → 0.282, DWR-3034 0.701 → 0.694 / 0.633 → 0.653, DWR-4031 0.354 → 0.369 / 0.101 → 0.159. Saved routed layers ask
  to be built again.
- **Water that tops a saddle fills the low behind it lowest ground first.** Every cell behind a saddle shares its spill
  height; the pour laid the overflow over them in raster order (north row first) and solved its level with cells above
  it counted at negative depth. It now fills the low from its lowest cell and holds the slice exactly.
- **Per-dam triage: "Clearly trivial: screen only", "Uncertain: run it" or "Needs a Runner run".** Crest is the suite's
  fast first-pass screener, never the layer of record, so each dam now gets an explicit call and a terrain confidence
  instead of only a footprint. Needs a Runner run: a large flood (the flood-size gate), a routed layer that is
  incomplete downstream, or anything flooded in Crest's screen. Clearly trivial: nothing flooded, on a complete footprint
  with high confidence. Everything else is uncertain. The confidence comes from a new extent check saved with the layer
  (`stats.extent`): how far the flood's edge moves with a foot of depth error (Crest's depth bias against the 2-D models
  is about a foot), measured on Crest's routed spread and the DEM it was built on. High at 60 m or less (confined valley
  or closed basin), Medium above it (open terrain: the footprint is a minimum), Low when the footprint is incomplete or
  unchecked; the words match the published accuracy envelope. A terrain-outline dam gets the check from a routed-spread
  probe on the same terrain (the outline stays the layer). On the four-dam baseline: DWR-3034 26 m (High; uncertain only
  because it ends at a road-fill basin a culvert could drain), DWR-2801 127 m (Needs a Runner run, Low: large and
  incomplete), DWR-4031 149 m and DWR-2865 158 m (Uncertain, Medium). The threshold is fit on four dams and is
  provisional. The Flood step shows the call with its reasons, the Dashboard carries it as a flag, and
  `scripts/triage-dams.mjs` triages a list of dam records into a CSV, Runner jobs first. Saved layers built before this
  show "build it again for a confidence".
- **Published accuracy envelope (`docs/accuracy-envelope.md`).** A trust map of where a Crest footprint can screen and
  where it needs a Runner run, scored on all four baselines at 0.1 ft and 1 ft (1 ft is the headline: the 2-D
  references agree with each other there). Confined valley / basin (DWR-3034) high, CSI 0.71 at 1 ft; incised valley
  (2865) medium, 0.30; tiny pool (4031) extent only, 0.17 at 1 ft; flat multi-channel plain (2801) low, 0.19, run the
  Runner. An *incomplete downstream* alert on the routed layer means the dam needs a Runner run. The 0.35 CSI floor is
  retired: LISFLOOD-FP, ANUGA and DSS-WISE agree with each other on 2801 only at 0.34–0.49 at 0.1 ft. 2801 against
  five references (LISFLOOD-FP 20/10/5 m, ANUGA, DSS-WISE): CSI 0.19–0.25 at 1 ft (median 0.21). Scored on 34524e0.

## 2026-11-03

- **The routed flood grows its terrain downstream on demand (issue #62).** The terrain box was sized from the schematic
  stations before any water was routed, and the drainage trace stopped at the schematic's last station or the box's
  edge; on DWR-2801 59 % of the Runner's flood lay outside the terrain entirely. The desk now grows the box and the
  trace downstream only while the routed wave still reaches the end of the traced channel wet, with water above a floor
  (5 % of the release or 10 ac-ft, the lesser) still travelling, and not stopped in a closed basin: at most four rounds,
  each a quarter of the channel (1–4 km) along the channel's own end direction, on the same cell lattice. A contained
  flood gets the single build it always got, cell for cell (DWR-4031, 0.354 unchanged). When the loop stops with water
  still at the edge the layer says so (an "incomplete downstream" alert with the ac-ft stranded) and a Runner run is the
  layer of record there. Four-dam re-score against LISFLOOD-FP at 0.1 ft: DWR-2801 CSI 0.157 → 0.227 (recall 17 → 31 %,
  +13.5 km, flagged incomplete), DWR-2865 0.299 → 0.295, DWR-3034 0.701 (ends in a basin, not grown), DWR-4031 0.354.
  Saved routed layers ask to be built again.
- **An exhausted spread stretch is held at the cap, not stacked.** A stretch whose pool had risen over every reachable
  cell took the whole rest of its slice as depth: 277 ft of water on the 27.5 ft DWR-2801 and a +3.5 ft depth bias
  against both LISFLOOD-FP and DSS-WISE. The pool is now held at the routed stage + 1 ft (or the level that just reaches
  the last cell), never above 2× the dam height; the surplus is withheld and reported. 2801's deepest cell falls from
  277.6 to 23.4 ft and its depth bias against the Runner from +3.6 to +1.0 ft; no dam's footprint changes.
- **Scoring at a chosen wet depth.** `validate-crest.mjs` and `score-routed.mjs` take `--wet-ft` (default 0.1 ft) and
  the report says which threshold it used. At 0.1 ft the 2-D models disagree with each other on a flat plain by
  thousands of acres of thin sheet (LISFLOOD-FP vs ANUGA on DWR-2801: CSI 0.46); at 1 ft they agree (0.58), so a 1 ft
  score says how a layer does where the water matters.
- **The routed flood is now the volume spread.** For large dams (the flood-size gate's routed side) the desk now pours
  the water each stretch of the routed channel holds at its own peak onto the ground beside it, instead of carrying the
  Manning stage across the floodplain. A closed basin on the channel (for example behind a road fill with no culvert in
  the terrain) has to fill before the flood passes, and ends the flood if it can hold it all. Against the four-dam
  LISFLOOD-FP baseline it beats the terrain outline on every dam (CSI 0.16/0.30/0.70/0.35 vs 0.10/0.23/0.58/0.23) and
  lays down 2–6× the released water, where the old stage fill laid down 31–779×. A saved routed layer built with the
  old stage fill asks to be built again. Small dams still get the terrain outline.
- **A Runner run is the layer of record.** When a dam has an imported ND Breach Runner (LISFLOOD-FP) run, that run is the
  inundation layer of record whatever the flood-size gate picks; the terrain layer stays only as a comparison. A run that
  passes the import checks becomes the source of record on its own (choosing the desk estimate on Results is remembered
  and stops that). The PLSS and 911 lists, the Dashboard depth layer and the Results map follow the run once its rasters
  are loaded. Reason: on large floods the terrain layers can badly under-predict (the outline covered about 0.10× of the
  Runner's flooded area on DWR-2801).
- **Runner worklist.** Results lists the large dams (released volume at or above the gate) whose layer of record is still a
  terrain layer, largest release first, with a CSV download. Those dams get a critical flag on the Dashboard and a warning
  on the Flood step's terrain panel until a run is imported.
- **Guided setup (Style C).** A new first step, "Guided setup": a rail of setup steps (Dam record, Breach, Terrain
  layer, Review results) beside a live map of the current record and flood layer. Each step card shows its state
  (done, active, broken) and a broken step says why on its own card, never in a modal. The terrain build shows its
  progress on the rail, and the map redraws as soon as the layer is saved. At most three flag pills sit bottom-left on
  the map, then "+N more". Every field stays editable (nothing is locked); the forms are the same as the classic steps.
- **Dashboard (Style B).** A map-first results dashboard after Results: independent depth, arrival, structures and
  hillshade layers, a labelled hydrograph peak, a 10-row sortable structure table with class badges, a status bar with
  severity pills (a critical volume flag needs acknowledging), and a compare-with-Runner overlay.

## 2026-11-02

- **Paper report (Style 3).** The Report step's printable sheet: header block, KPI table, notice box, Figure 1
  hydrograph with its peak labelled, signature lines, and the disclaimer on every printed sheet.
