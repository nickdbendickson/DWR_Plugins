# ND Dam Breach Runner

A QGIS plugin (3.28 LTR and later, macOS/Windows/Linux) that runs dam breach floods
with **LISFLOOD-FP** and, optionally, **ANUGA**, following the North Dakota Dam Safety
Standards Policy (REG_05.2026). It writes the rasters the ND hazard classification plugin
reads:

## New in 3.204.0: optional user culverts, off by default (#847)

From Runner 3.204.0 you can supply your own culverts and combine them with the NBI / NDDOT
inventory. Choose a point or line layer with a size for each culvert in the advanced
**User culverts** input (`USER_CULVERTS`) of **Run breach model for one dam**, or set
`layers.user_culverts` in the command-line configuration to a GeoJSON, CSV or GeoPackage file.
It is **empty / off by default**. A placed user culvert within 75 m (`CULVERT_MATCH_M`) of an
inventory culvert replaces it, but a user culvert that close to a `STRUCTURES` line is skipped.
Details: [user culverts](../docs/USER_GUIDE.md#user-culverts-runner-32040-847).

## New in 3.197.0 and 3.198.0: wizard checks, model area and inventory culverts

- **3.198.0:** the dam wizard's **Terrain** page checks the DEM's elevation unit. If the raster
  records none (for example a LiDAR VRT), the wizard shows a message and does not go on until
  you choose the unit (Meters or Feet).
- **3.198.0:** the wizard's **Flood engine and cell size** page asks for the first domain's
  downstream length (default 4 mi), its half-width on each side of the flow path (default 1 mi)
  and the simulation duration (default automatic).
- **Crest burn** (`CREST_BURN`), which keeps road and rail embankments, is **on by default** in
  the wizard, the Runner window, the Processing tools and the command line. On the command line,
  `model.crest_burn` in the JSON configuration is on when `true`, left out or `null`; set it to
  `false` to turn it off. 3.198.0 gives all of these one shared default. Bridges stay open: those
  in `STRUCTURES`, the culvert inventory's (NBI / NDDOT) and the SARP / USGS points typed bridge.
  The command line reads no inventory: there only the bridges in `layers.structures` stay open.
- **3.198.0:** **Cancel** stops promptly while a Boann run prepares breaklines and writes its
  input files.
- **3.197.0:** inventory culverts inside the model area and within 30 m of a road or railway are
  also included when they are off the traced flow path. Inventory bridges are not added this way.

Details: [wizard setup and crest burn](../docs/USER_GUIDE.md#setting-up-a-run-in-the-dam-wizard-and-crest-burn-runner-31980-835) and
[inventory culverts off the flow path](../docs/USER_GUIDE.md#inventory-culverts-off-the-traced-flow-path-runner-31970-831).

## New in 3.191.0: top of dam, culverts and breaklines from the offline pack

- The dam wizard fills the top of dam (`TOP_FT`) from the DWR crest, or from the maximum-pool
  elevation when the record has no crest. If you keep that value, the wizard passes the
  inventory's vertical datum, and the run converts NGVD 29 to NAVD88 with VERTCON.
- `RAISE_CREST` (advanced) is **off by default**: the model cells along the dam line are not
  raised to the top of dam unless you turn it on. It is separate from `CREST_BURN` (road and rail
  embankments), which is **on by default**.
- Inventory-matched culverts are used by default (`CULVERT_BURN_MATCHED` on). Unmatched culvert
  guesses are only listed in `culvert_candidates.csv` (`CULVERT_BURN_GUESSES` off).
- A blank `CULVERT_INVENTORY` loads the offline pack's NBI and any NDDOT inventories.
- The QGIS run tools load the pack's NG911 roads, county roads and NARN railroads as Boann
  breaklines when the run has none, whether or not receptor roads or rail are given.

Details: [docs/USER_GUIDE.md](../docs/USER_GUIDE.md#top-of-dam-culverts-and-breaklines-from-the-offline-pack-runner-31910-822).

## Breach volume and the HEC-RAS breach (3.16.2, 3.16.4)

- **Sunny-day breach:** the breach equations use **Vw = the dam's maximum storage** (DWR
  MAX_STORAGE, or the storage you give), not the storage at the starting pool. The
  elevation-volume curve still sets the routed reservoir; when the pool starts below the crest
  (PMF maximum level lower than the top of dam) the report notes both volumes.
- **PMF / flood-inflow breach (3.16.4):** as the ND Dam Safety Standards state it, Vw is the
  storage at the pool when the breach starts (the elevation-volume curve). Report hydrograph
  `vw_source` says which one a run used.
- The HEC-RAS plan always uses Froehlich (2008) piping for the bottom width, side slopes and
  formation time, even over the run's MLM or Froehlich (1995) values, with the run's Vw.
  HEC-RAS option `breach_f2008 = 'fill_missing'` (opt-in, and the default with
  `hec_breach_mode = 'match_plugin'`) only fills what the run lacks.

## New in 3.8.0 (ND dam suite release set: ND Dam Hazard 2.16.0, ND Dam Breach Screening 0.15.0)

The near-dam FV1 refine is on by default, at 10 m, when a structure, road or railroad
is within 1 mile of the breach. The class-stop rule is on by default: the domain stops
growing once more distance cannot change the class. ACC remains the floodplain solver.
ANUGA is unchanged and still off unless the tier asks for it.

## New in 3.7.0 (ND dam suite release set: ND Dam Hazard 2.15.0, ND Dam Breach Screening 0.14.0)

A **proposed dam** drawn in Screening (tool 19) is modelled like an existing one. When
`dam.json` carries `proposed_embankment`, the embankment is inserted on whatever DEM the
run reads — the source file is not modified — so the reservoir is in the grid and the
top-of-dam check looks for the design crest rather than the highest hillside within 30 m.
An empty crest length is taken from `dam_length_ft`, which gives the PMF weir a length.
Reports carry "proposed — embankment inserted from the drawn line". Re-inserting on a clip
that already has the crest changes nothing. Nothing here has been run in a real QGIS.

| File in `<Dams folder>/<Dam ID>/` | Units |
|---|---|
| `Depth (Max).tif` | ft |
| `Velocity (Max).tif` | ft/s |
| `Arrival Time.tif` | hours after breach initiation, at the arrival depth (default 0.1 ft since 3.10.53, the ND hazard 'any depth', so every wet structure has an arrival time; 1 ft before - re-run older results to fill the shallow ones) |
| `WSE (Max).tif` | ft (DEM datum) |
| `D x V (Max).tif` | ft2/s. Boann only, and only when "Write peak depth x velocity" (`WRITE_PEAK_DV`, `model.write_peak_dv`) is on. Each cell is the largest depth times speed at one moment, not peak depth times peak speed. |
| `Baseline Depth (Max).tif` etc. | flood scenario: the same flood without the breach |
| `Incremental Depth (Max).tif`, `Incremental WSE Rise (Max).tif` | flood scenario: with minus without (ND 6.4) |
| `Flood Polygons (Max Depth).geojson`, `Flood Extent.geojson`, `Arrival Zones.geojson`, `Breach Products.gpkg` | vectors (the GeoPackage needs GDAL's OGR, which QGIS has) |
| `EAP Inundation Map (preview).svg` | a preview only: depth classes, arrival lines, dam, flooded structures. The EAP map (ND section 15) is ND Dam Hazard's map book; see "New in 3.2.0" |

Everything runs offline on local files: a statewide DEM (or a VRT mosaic of LiDAR tiles),
optional roughness, structure and road layers, and a dam point layer.

*ND hazard classification (Section 5.2)* gives a screening class (Low / Medium / High) from
what the flood reaches; *Hand the results to the hazard classification* still calls the ND
Dam Hazard plugin for you (see below). The official classification is ND DWR's.

## Batch chain: a list of dams through the whole suite (3.10.67)

In the Runner window, Dam tab: 'Batch chain: dams through the whole suite…' (Processing:
`ndbreach:chainbatch`). For each dam of the
list, in turn:

1. the Screening steps for that dam only (`nddam:runchain`; can be turned off),
2. the Runner (`ndbreach:batch` for that dam),
3. the HEC-RAS 2D package (`ndbreach:hecrasexport`): culverts from the Runner's inventory, or the
   culverts and bridges of an ANUGA run that already exists for the dam (ANUGA is never launched),
4. the HEC-RAS 2D run - **Run** (where an engine is available), **Wait for a manual run** (open the
   package in RasMapper, make the terrain, compute; the chain waits up to N minutes for the plan's
   results `.p##.hdf`, else the dam is 'waiting' and a resume picks it up; see `_chain/CHAIN_HECRAS_TODO.txt`)
   or **Skip** (the Runner's rasters go straight to Hazard),
5. the Hazard import of the plan results (`ndhazard:hecrasplan`),
6. the Hazard classification (`ndhazard:classify`, ND 5.2 + ACER TM 11),

then the next dam. A dam that fails is a 'failed' row (stage and reason) and the list goes on.

Dams: a point layer (its selected dams by default) with an ID field, typed IDs, or a CSV of IDs.
Settings: one suite settings file with a section per stage (`ndscreen|window`, `ndbreach|batch`,
`ndbreach|hecrasexport`, `ndhazard|hecrasplan`, `ndhazard|classify`) and the chain's own rows
(`ndbreach|chainbatch`). An overrides CSV changes single dams: a `dam_id` column, then only the
columns that differ, named `plugin.tool.KEY` (e.g. `ndbreach.batch.BREACH_METHOD`) or a chain key
(e.g. `HEC_MODE` = run / wait / skip). 'Check' runs the preflight before anything runs.

Outputs: one folder per dam with `_chain/chain_state.json` (the resume record) and
`_chain/chain_settings_used.json` (values used, overrides applied, software versions, input
checksums); `Chain_Batch_Summary.csv` (written after every dam) and `chain_manifest.json` in the
output folder.

**Reopening a dam in Hazard.** Each classified dam's Hazard state is saved as
`<dam folder>/Hazard_<ID>.qgz` (needs DamSafety Hazard 2.18.59). Project > Open… that file, open
the Hazard window (it fills itself from the project: scenario table, folders, options), use
'Add scenario' or 'Add from a folder…' to add HEC-RAS or DSS-WISE runs, and press Classify.

### HEC-RAS on Windows (3.10.68, NOT TESTED ON WINDOWS YET)

With HEC-RAS 6.6 installed on Windows (`Ras.exe` in `C:\Program Files (x86)\HEC\HEC-RAS\6.6`, or the folder in `NDBREACH_HECRAS_WINDOWS_DIR`), **Run** launches the plan itself: first headless (`Ras.exe -c`, then `RasUnsteady.exe`), then the HEC-RAS Controller COM object (`RAS66.HECRASController`, needs pywin32) as a fallback (`NDBREACH_HECRAS_WIN_METHODS=headless,com` to change the order or drop one). Both need the **terrain**: the package's Terrain folder has to hold the .hdf. If it does not, the dam goes to 'waiting': open the package in RAS Mapper, make the terrain, then run the chain again (it takes the finished `.p##.hdf`). Any launcher error falls back to the same wait. It has only been tested against mocks.

## ANUGA checkpoints and partial results (3.10.38: on for long runs)

A long ANUGA run used to keep its maxima only in memory and write `anuga_result.npz` at
the end, so a run that stopped lost everything. Checkpoints and partial results never change
the hydraulics (bit-identical depth, velocity, arrival and WSE with and without them on a
real-ANUGA test domain).

**The default rule (`anuga_model.resolve_checkpoints`).** A run is *long* when it simulates
**at least 12 h**, or its mesh is expected to have **at least 50,000 triangles** (gmsh: the
mesh's own count; ANUGA's mesher: 1.5 × each region's area over its largest triangle area,
close to what ANUGA 4.0.1 makes). A long run checkpoints every **30 wall-clock minutes**
(a run that finishes sooner writes none), keeps the newest **2**, and writes
`anuga_partial.npz` every **10 minutes** and after each checkpoint. A short run is exactly as
before 3.10.35 (same job file, no extra files). `NDBREACH_ANUGA_CHECKPOINT_MIN=0` (or `off`)
switches it off for every run; a number > 0 turns it on for every run at that cadence.
The thresholds are `AUTO_CHECKPOINT_HOURS`, `AUTO_CHECKPOINT_TRIANGLES`,
`AUTO_CHECKPOINT_MIN` and `AUTO_PARTIAL_MIN` in `core/anuga_model.py`.

| Setting (`RunSettings`) | Environment variable | Default | What it does |
|---|---|---|---|
| `anuga_checkpoint_min` | `NDBREACH_ANUGA_CHECKPOINT_MIN` | automatic (30 for a long run, none for a short one) | ANUGA checkpoint (`domain.set_checkpointing(checkpoint_time=...)`) every that many **wall-clock** minutes; 0 = off |
| `anuga_checkpoint_steps` | `NDBREACH_ANUGA_CHECKPOINT_STEPS` | 0 (off) | or every that many yield steps (300 s of model time each), when the minutes are 0 |
| `anuga_checkpoint_keep` | `NDBREACH_ANUGA_CHECKPOINT_KEEP` | 2 | newest checkpoints kept; older ones are deleted |
| `anuga_partial_min` | `NDBREACH_ANUGA_PARTIAL_MIN` | 10 when checkpoints are on, else none | write `anuga_partial.npz` every that many wall-clock minutes (it is also written after every checkpoint); 0 = only after checkpoints |
| `anuga_resume` | `NDBREACH_ANUGA_RESUME` (`1`) | off | continue the same ANUGA job from its newest complete checkpoint |

**First-step inflow cap (3.10.94).** On a dry domain ANUGA has no CFL limit, so its first
internal step used to be the whole yield step (300 s). The breach inlet adds
0.5·(Q(t)+Q(t+dt))·dt per step, so that one step over the rising limb over-injected water
(DWR-3034: 9,994 m³ booked for the first 300 s against the hydrograph's 5,929 m³, a G5
volume ratio of 1.0461). While the hydrograph flows, ANUGA's largest step
(`domain.evolve_max_timestep`) is now the hydrograph's sampling interval (its median
spacing, at most 1/100 of its duration and the yield step, never below 0.5 s; 2.14 s on
DWR-3034). The old limit comes back at the first yield step after the hydrograph ends, so
the recession tail is not slowed; once water is on the mesh the CFL step is usually smaller
anyway. `NDBREACH_ANUGA_INFLOW_MAX_DT` = seconds overrides the cap, `0` / `off` restores the
old behaviour. The run report's volume balance records it (`inflow_step_cap`).

Each variable can also be given without `NDBREACH_` (`ANUGA_CHECKPOINT_MIN`, ...), as with
`ANUGA_MESHER`. The run's own **Resume** (`resume`) also resumes ANUGA when checkpoints are on.

- **Where:** `<model folder>/anuga/anuga_checkpoints/<job fingerprint>/anuga_breach_<t>.pickle`
  (ANUGA's own pickles of the whole domain; the envelope operator with the max depth, velocity,
  WSE and arrival times is part of it) and `checkpoint.json`, which lists only checkpoints that
  were written completely. A checkpoint is about 1 KB per triangle. After the run finishes they
  are deleted, and so is the partial file.
- **Partial results:** `<model folder>/anuga/anuga_partial.npz` has `depth`, `velocity`,
  `arrival_hr` and `wse` on the output grid (the same layout as `anuga_result.npz`; NaN = dry or
  outside), the triangle maxima, and `info` (JSON: model time `t_s`, `percent`, `reason`
  checkpoint / periodic / stopped, `fingerprint`, `written_utc`). It is written to a `.tmp`
  file and renamed, so it is never half a file. SIGTERM and **Cancel** (SIGTERM first when
  checkpoints are on, SIGKILL after 60 s) write it once more; SIGKILL cannot.
- **Resume:** only a job with the same fingerprint (the sha256 of the job file without the
  checkpoint settings, the thread count and gmsh's timings) resumes; anything else (another
  mesh, DEM, hydrograph, run length, the mesh widened on the second pass) starts over and says
  so. A checkpoint that does not load (killed while it was written) is skipped for the one
  before it. A resumed run gives the same envelope as an uninterrupted one (bit-identical on
  the test domain with ANUGA 4.0.1).
- **Report:** `run_report.json["anuga_checkpoint"]` (and each `anuga_runs[].stats.checkpoint`):
  cadence, checkpoints saved, partial flushes, `resumed_from_t_s` or why it did not resume;
  one line in `run_report.md`, with the rule that turned them on (`rule`: mode auto / set,
  simulated hours, expected triangles). When the domain cannot be pickled, or the disk has
  no room for `keep + 1` checkpoints plus 256 MB (checked before the run, from a trial pickle,
  and at every yield step), the run goes on without (further) checkpoints and the reason is
  recorded there (`checkpoint_error`, `checkpoint_mb` = the size of one checkpoint).

### ANUGA threads (3.10.47)

ANUGA 4 runs its OpenMP kernels on **one** thread unless it is told otherwise, so the threads
setting's 0 ("0 = all cores", which LISFLOOD-FP's OpenMP does by itself) left ANUGA on one
core. From 3.10.47 the Runner gives ANUGA a real count (`core/anuga_model.resolve_threads`):

| Threads setting (provider setting `NDBREACH_THREADS`, tool parameter THREADS) | ANUGA uses |
|---|---|
| > 0 | that many, at most the CPUs (3.10.56: a larger count is clamped, with a note) |
| 0 and `NDBREACH_ANUGA_THREADS` a whole number > 0 | `NDBREACH_ANUGA_THREADS`, at most the CPUs |
| 0 | min(CPUs - 2, 4), at least 1 (the box is shared; 4 threads are about 2x) |

3.10.56: a threads value or `NDBREACH_ANUGA_THREADS` that is not a finite whole number (`inf`,
`nan`, `2.7`, text) is ignored, and the automatic count is used; the `ANUGA threads` line and
`run_report.json["anuga_threads"]["rule"]` say what was ignored and why. ("CPUs" = the CPUs this
process may use, its affinity mask where the OS has one.) `ndbreach_cli.py --threads` follows
the same rules for ANUGA; only LISFLOOD-FP takes 0 as "all cores".

The count goes into the job file, the worker's `OMP_NUM_THREADS` and ANUGA's
`set_omp_num_threads` (also after a checkpoint resumes). `runner.log` has an
`ANUGA threads: N (rule)` line, `anuga.log` has `ANUGA OpenMP threads: N`, and
`run_report.json["anuga_threads"]` (`requested`, `used`, `rule`, `anuga_reported`) and
`run_report.md` record it. The results do not depend on it (1 and 4 threads give
bit-identical depth, velocity, arrival and WSE; `tests/test_anuga_threads.py`), and the
checkpoint fingerprint ignores it, so a run can resume with another count. A build without
OpenMP (or an ANUGA without `set_omp_num_threads`) runs on one thread and says so in the
report; `anuga_benchmark_omp --threads 1,4` (in the ANUGA environment) shows whether a
Windows / macOS install really scales. gmsh keeps the threads setting as given.
From 3.10.50 `anuga_reported` is the count the OpenMP runtime itself reports
(`core/omp_probe.py`, ctypes `omp_get_max_threads`; `run_report.json` also has
`omp_runtime`, the library's name); `anuga.get_omp_num_threads()` only echoes the count it
was given. When the runtime runs another count, or none can be read, the report's note says
so. To check Windows and macOS, run the manual GitHub Actions workflow
`anuga-omp-scaling` (Actions tab > anuga-omp-scaling > Run workflow): ANUGA from conda-forge
at 1, 2 and 4 threads (`tools/anuga_omp_bench.py`), with times and a checksum. On Windows
the Runner finds `envs\*anuga*\python.exe` under `%USERPROFILE%\miniforge3`,
`%LOCALAPPDATA%\miniforge3` and the other usual conda folders (3.10.50).
- Stop / resume by hand: stop the worker with SIGTERM (`kill <pid>`), then run the same dam
  again with `NDBREACH_ANUGA_RESUME=1` and the same settings. The preparation (LISFLOOD-FP
  pass, mesh input, fine bed) is redone; only the ANUGA time stepping continues.

## QA maps on aerial imagery (3.11.0)
`qa_inflow_map.png` and `qa_depth_map.png` are drawn over an aerial photo: ND DWR NAIP 2025
(WMS), then Esri World Imagery, then USGS imagery - the first that answers. Esri street / town
labels sit above the flood (online imagery only); each map has a scale bar (m and ft), a
true-north arrow and a credit line (imagery, flight dates, CRS, plugin version).

- `QA_BASEMAP` (Processing, advanced) / `qa_basemap` (run JSON, CLI): `auto` (default; imagery,
  hillshade when offline), `imagery` (warns when it falls back) or `hillshade`.
  `QA_BASEMAP_LABELS` / `qa_basemap_labels`: labels on (default) or off. A run JSON without
  them runs as `auto`.
- Offline (`ND_DAM_OFFLINE`, `NDBREACH_BASEMAP_OFFLINE`, `ND_DAM_HAZARD_OFFLINE_ONLY`, or
  `ND_DAM_SUITE` set): no request; the offline pack's imagery, else the DEM hillshade as
  before. 30 s network budget per map; a map never fails the run.
- Tile cache: the user cache folder, `DamSafety/basemap_cache` (`NDBREACH_BASEMAP_CACHE` =
  another folder or `off`; entries 90 days; `NDBREACH_BASEMAP_CACHE_MB`, default 200), never
  in a run or input folder. `NDBREACH_BASEMAP_ORDER` / `NDBREACH_BASEMAP_SOURCES` (JSON) change
  the sources.
- Proxy: QGIS's proxy (`damsuite.netproxy`) when set, else the system proxy; certificates from
  the system store plus `certifi`; checking is never turned off. Not yet tried behind a proxy
  on Windows or macOS.
- The basemap settings are not part of the ensemble cache key (pictures only).

## ANUGA gmsh mesh: road and rail crests held at the 1 m DEM (3.10.91)
With the gmsh mesher, ANUGA's bed is sampled at the mesh vertices / centroids, so a road
embankment narrower than a triangle could read metres low (DWR-2801, Hwy 18 crest: 938.8 ft
in the Oct 24 mesh against about 941.5 ft on the 1 m LiDAR, below the pond's 939.8 ft) and
water flowed through it. Now, by default:

- every road and rail centreline (`st.road_lines` / `st.rail_lines`) inside the mesh and within
  `NDBREACH_ANUGA_CREST_PAD_M` (default 152.4 m = 500 ft) of the LISFLOOD-FP wet area is a crest
  line: embedded in the mesh, so no triangle straddles it (`run_report.json`
  `anuga_mesh.crest`: lines, km);
- each mesh node on a crest line is held at the 1 m crest: the highest reading of the run's
  fine DEM (else the model DEM), read every `NDBREACH_ANUGA_CREST_CELL_M` (1 m) along the line,
  within the mesh's smallest edge plus `NDBREACH_ANUGA_CREST_HALF_WIDTH_M` (3 m) of the node.
  The ANUGA worker only raises a vertex to it (never lowers one) and logs "crest hold";
- not held: nodes in a bridge / notch cut corridor (`structures.json`, as the ND hazard tool's
  road profile) and within 50 m of the inlet / breach line, so openings stay open.

`NDBREACH_ANUGA_CREST=off` (also `no` / `false` / `0`) turns it off; it is separate from the
off-by-default line bands (`NDBREACH_ANUGA_BAND`). The Runner's built-in mesher is unchanged.
A crest sag narrower than about one crest edge (about 20 m) is not resolved. The HEC-RAS export
is unchanged: its road / rail bands put cell faces on the centrelines and HEC-RAS's subgrid
face tables come from the terrain, so the crest is held there already.
Read-only check: `python tools/check_dwr2801_anuga_crest.py BREACH_MODEL_FOLDER DEM_1M --out DIR`
(mesh only, no solve).

## HEC-RAS 2D compute: no wall-clock limit by default for a single run; 12 h unattended (3.10.48; audit R6, 3.16.7)
With **Models = LISFLOOD-FP then HEC-RAS 2D**, the Linux RasUnsteady compute of a single run (*Run breach model for one dam*, the CLI `run`) runs until it finishes unless you set a limit. An unattended run - *Run breach models for many dams*, the CLI `batch`, the *Batch chain* (its Runner stage and its Windows HEC-RAS launcher) - gets a 12 h limit per compute and per preprocess step when the variable gives none (audit R6, 3.16.7: one dam that never finished held a queue for ever); `none` removes it, a positive number replaces it.

- `NDBREACH_HECRAS_TIMEOUT_S` unset, empty or `0` (also `none` / `off`): **no limit anywhere** in a single run, neither on the compute nor on the Wine preprocess steps (terrain.exe, mesh.exe, drv.exe, Ras.exe -c; they had a 1,800 s cap each); in an unattended run unset / empty / `0` means the 12 h default and only `none` / `off` / `no` / `unlimited` means no limit. 3.10.17-3.10.47 stopped the compute at max(2 h, 3 x the estimated run time), capped at 48 h, even with the variable unset, which killed long (72 h simulated, large-mesh) runs.
- A positive number of seconds: the compute AND each Wine preprocess step stop after that many seconds of wall-clock time (a paused VM counts), with SIGTERM to the process group, `NDBREACH_HECRAS_KILL_GRACE_S` (default 60 s), then SIGKILL, exactly as before.
- Anything else (text, a negative number) is ignored, with a note in the log, and there is no limit.
- Without a limit, a Wine dialog that waits for a click (HEC's Terms and Conditions prompt) stalls `Ras.exe -c` until someone deals with it. Set `NDBREACH_HECRAS_TCU_HOOK`, or a positive `NDBREACH_HECRAS_TIMEOUT_S`, for unattended batches on a new Wine prefix.
- The limit in force is logged ("HEC-RAS preprocess: wall-clock limit per step none [...]" and "HEC-RAS compute: ... wall-clock limit none [no limit: NDBREACH_HECRAS_TIMEOUT_S unset]", with the run-time estimate), and recorded in `run_report.json["hecras_time_limit"]` (`limit_s`, `limit`, `how`, `estimate_s`, `applies_to`), `_hecras/hecras_stage.json` and the run report's "HEC-RAS wall-clock limit" row.
- The gmsh-points timeout of "Refine HEC-RAS mesh with Gmsh points" (`core/hecras_seeds.py`, 600 s) is a separate setting and is unchanged.

## HEC-RAS package: culverts and bridges from the ANUGA run, terrain CRS guard (3.10.59; numbered 3.10.56 on its branch)
- **Structures from another run.** *Export to HEC-RAS* has a "Culverts and bridges from another run" folder (`structures_from` in `build_model`): point it at the ANUGA run's dam folder, and each culvert and bridge inside the HEC-RAS 2D area becomes a connection across the road (road weir from the terrain; a culvert group for a culvert, with ANUGA's inverts from `anuga/anuga_job.npz`; an open gap in the weir for a bridge). The road lines are built into the 2D points so cell faces lie on them, and any weir or invert lower than the cells it joins is raised to that ground + 0.05 ft (listed in README_HECRAS.md). Each connection is written as HEC-RAS's weir / gates / culverts type (`Conn Routing Type= 1`, also with culverts: type 3 made HEC-RAS 6.6 stop with "has an error with the connection. Check that the To: is set correctly"), and the build stops with a plain list when HEC-RAS would refuse a connection (name, line outside the 2D area, a barrel with both ends in one cell or not across the line, a weir or invert below its cells). 3.10.65: both ends of every connection line stay at least 2 cells inside the perimeter (an end one cell from it also stopped HEC-RAS with the "To:" message), and the build stops if one does not. A culvert whose outlet invert is 0.5 ft or more above its inlet is kept as the run had it, with an "adverse culvert" note in README_HECRAS.md to check the inverts in the field. `add_to_package(..., exclude=[names])` leaves named structures out. `core/hecras_structures.add_to_package(package, run, out)` does the same for an already built package. Limits: no bridge deck, low chord, piers or pressure flow; HEC-RAS's FHWA culvert is not ANUGA's Boyd culvert; structures outside the 2D area are listed, not added.
- **Terrain CRS guard.** After the terrain GeoTIFF is written (or copied by `add_to_package`) and before the package is zipped, it is reopened and must carry an EPSG code whose code, linear unit (name and size) and CRS match `GIS/Projection.prj`, and GDAL must be able to reach the PROJ database (proj.db). Otherwise the package stops with a plain reason and nothing half-built is left. This catches a terrain rewritten with `PROJ_DATA` unset, which turned EPSG:2266 (ft) into an unnamed metre CRS and made HEC-RAS's terrain step fail with "Translating source or target SRS failed". To fix it: set `PROJ_DATA` to the folder holding `proj.db` (QGIS's `share/proj`) and build again. Code: `core/hecras_terrain_crs.py`.

## HEC-RAS package with the terrain already built: opt-in, off by default (3.186.0)
A HEC-RAS package ships the DEM as a GeoTIFF, and HEC-RAS needs its own terrain made from it (steps 4-5 of WINDOWS_README.txt) before the first Compute; without it the Compute stops with "Geometry Writer Failed". On a Windows PC that has HEC-RAS the export can make the terrain itself:

- `NDBREACH_HECRAS_PREBUILD_TERRAIN=1`: runs HEC-RAS's `RasProcess.exe CreateTerrain`, adds `Terrain/Terrain.hdf` to the package and registers it in the `.rasmap`. WINDOWS_README.txt and README_HECRAS.md then say the terrain steps are done, and PACKAGE_MANIFEST.json has `"terrain_prebuilt": true`; all three name the HEC-RAS version that made it (`"terrain_built_with"`).
- `NDBREACH_RASPROCESS`: the full path of `RasProcess.exe`, when HEC-RAS is not in its usual folder or another version should make the terrain. Unset, the newest version found is used (7.0.2, 6.6, 6.5, 6.4.1, 6.3.1); set to something that is not a file, the pre-build is skipped.
- `NDBREACH_HECRAS_VC2010_DIR`: a folder with the Visual C++ 2010 runtime DLLs, only for a PC where that runtime is not installed.
- The terrain counts as made only when `Terrain.hdf` has terrain in it, which is read with h5py or GDAL's HDF5 driver. RasProcess does not get the GDAL, PROJ and Python settings of QGIS: with those it can write a `Terrain.hdf` of about 1.8 KB with nothing in it.
- If any part fails, the build log says why (with what RasProcess printed, unless it ran out of time) and the package is the usual one: the DEM alone, with the manual steps. (If a finished terrain file cannot be deleted again, the log names it.)
- A first Compute on such a package was checked in HEC-RAS 7.0.2. WINDOWS_README.txt says to open the package in the version that made its terrain. A terrain made by 7.0.2 has not been tried in 6.6: to open the package in 6.6, point `NDBREACH_RASPROCESS` at the 6.6 `RasProcess.exe`.

## HEC-RAS 2D Advanced Convergence: opt-in, off by default (3.159.0)
HEC-RAS 6.6 and later can stop a 2D outer iteration that has stalled, instead of repeating it up to *Max Iterations* times ("iteration limit reached" messages in the compute log). It is an optional check box in HEC-RAS (Computation Options and Tolerances, 2D Flow Options) and is off in HEC's own plans. The export leaves it off. To write it:

- `NDBREACH_HECRAS_ADV_CONV=1` (or `"solver": {"adv_conv": true}` in the build options; the option wins over the variable): writes `UNET D2 Advanced Convergence`, `UNET D2 WS Max Tol`, `UNET D2 WS RMS Tol` and `UNET D2 WS Stall Tol` into both 2D blocks of the plan, right after `UNET D2 Max Iterations`. Without it none of the four lines is written and the plan is byte-identical to 3.158.0.
- `NDBREACH_HECRAS_ADV_WS_MAX_TOL` (default 0.15, 0.01-1.0), `NDBREACH_HECRAS_ADV_WS_RMS_TOL` (default 0.002, 0.0001-0.5; must stay below the max tolerance) and `NDBREACH_HECRAS_ADV_STALL_TOL` (default 1 %, 0.01-100): HEC-RAS's own defaults, in the project's length unit like the other tolerances.
- `NDBREACH_HECRAS_RAS_TARGET` (default 6.6): the HEC-RAS version the package is for. Advanced Convergence needs 6.6 or later: with a lower target the build stops with a plain message instead of writing keys that HEC-RAS would not read.
- README_HECRAS.md gets an "Advanced Convergence" row only when it is on.
- It does not repair a mesh problem: a cell that hits the iteration limit over and over (a perched culvert-outlet cell, a sliver cell) is a geometry fault to fix in the mesh. Compare a run with and without it before you use it for breach studies: it can end an iteration earlier with a looser water-surface error.
- The on-value written for the check box (`ADV_CONV_ON` in `core/hecras_model.py`) is `-1`, matching a plan HEC-RAS 6.6+ saved with Advanced Convergence ticked (`ND00199.p01`). Tolerances are written unpadded.

## HEC-RAS export: bridge openings, corner cells and a wider closed domain (3.162.0)
The fixes made by hand for the Absaraka HEC-RAS comparison (A3 and the 78 h run, December 2026) are part of the export. Each is a build option of `build_model` (the option wins over the environment variable).

- **Bridge openings** (`bridge_openings`, `NDBREACH_HECRAS_BRIDGE_OPENINGS`, default on). A guessed culvert (`guess:` in its name, or a guess the run sized) within `bridge_match_m` (`NDBREACH_HECRAS_BRIDGE_MATCH_M`, default 75 m) of an inventory bridge keeps its guessed box; the bridge opening W = spans x min(max span, structure length / spans) (NBI items 45, 48, 49; an NDDOT bridge's `LENGTH_ENG`) is cut into the road weir, centred on the lowest ground beside the road near the crossing, down to the ground 20-45 ft outside the deck and never below the channel bed. Bridges come from `bridge_inventory` (`NDBREACH_HECRAS_BRIDGE_INVENTORY`: GeoPackage, GeoJSON or shapefile paths separated by `;;`) or, without it, from `run_report.json` `inventory_bridges` (written by runs from 3.162.0). Without either, nothing changes. A bridge that is already a run bridge structure is left alone. The cuts are in `info["structures"]["bridge_openings"]` and in the build notes.
- **Corner cells** (`corner_cells`: `merge` (default), `check` or `off`, `NDBREACH_HECRAS_CORNER_CELLS`; `corner_pit_ft`, `NDBREACH_HECRAS_CORNER_PIT_FT`, default 1 ft). Where two banded lines (roads, embankments) meet, the cell inside the corner is checked: when its 10th-percentile ground is more than `corner_pit_ft` above its minimum (a pit cell that holds the iteration), its corner block is removed so the cell merges with it, if that makes the pit shallower and no cell near it goes over 8 faces (a corner whose neighbourhood cannot be checked is left as it is). Points near a structure connection, the dam or breach lines or the perimeter, and protected points (dam row, breach cells, breakline points), never go. `check` only reports (`info["corner_cells"]`).
- **A wider domain** (`domain_extent`, `NDBREACH_HECRAS_DOMAIN_EXTENT`: `xmin,ymin,xmax,ymax`; `domain_extent_crs`, `NDBREACH_HECRAS_DOMAIN_EXTENT_CRS`, default the model CRS, for example `EPSG:2266`). The 2D area (the buffered flood outline) is united with the box at the same cell size; a box that does not overlap the part of the 2D area with the dam by more than a cell (a shared corner or edge counts as not touching), or that does not end up in one polygon with it, or is thinner than half a cell, is refused. Off when unset.
- **A closed perimeter** (`"solver": {"outflow": "none"}`, `NDBREACH_HECRAS_OUTFLOW=none`). No downstream normal-depth line is written: the water stays in the 2D area (the 78 h build). Use it with a domain wide enough to hold the flood. For a longer run, `sim_hours` already extends the hydrograph with zero flow.

Example for a comparison run (feet, ND South):

    NDBREACH_HECRAS_DOMAIN_EXTENT=2806000,450500,2832000,478000
    NDBREACH_HECRAS_DOMAIN_EXTENT_CRS=EPSG:2266
    NDBREACH_HECRAS_OUTFLOW=none

## DEM resampling onto the model grid

The DEM is warped onto the model grid with the **DEM resampling** setting: the advanced
`DEM_RESAMPLE` parameter of the run tools (the Settings grid shows it), or `"resample"` in the
CLI's `dem` section. The default is **average**: fine terrain such as 5 m LiDAR is
area-averaged onto a 40 m grid, the way the regression baselines were made. `bilinear` samples
the terrain instead, and on the baselines it gave flooded areas 3-40% too large.

The order is: the setting you choose, then the `NDBREACH_DEM_RESAMPLE` environment variable
(for headless runs), then the default (average). Names are GDAL's: average, bilinear, near,
cubic, cubicspline, lanczos, mode, min, max, med, q1, q3. A name GDAL does not know is an error.
`run_manifest.json` records the method used and where it came from:
`extra.dem_resample = {"method": "average", "source": "default"}` (or "parameter" / "environment").

## What is in it

Algorithms are under *Processing Toolbox > ND Dam Breach Runner* and the *ND Dam Breach
Runner* menu.

**Breach modelling**
- *Guided setup for one dam (wizard)*: five pages (dam, terrain, scenario, models with a live
  run-time estimate, review) that open the tool below with everything filled in.
- *Run breach model for one dam* and *...for a layer of dams (batch)*.
- *Nested fine grid near the dam*: a fine grid for the first stretch, the coarse grid
  downstream, results merged on the coarse grid.
- *Sensitivity of the breach model*: low/high breach width, formation time and roughness,
  and the other parameter methods, on one shared domain, with low/median/high depth
  envelope rasters and a "does the spread change the answer" flag. The dam folder's own flood
  results are not changed.
- *Probabilistic (Monte Carlo) run*: Latin-hypercube draws of width, time, Manning's n and
  method; percentile and probability-of-flooding rasters; resumable; optionally each run's
  rasters for ND Dam Hazard's class probability; EAP uncertainty bands (P10 / P50 / P90
  depth, extent, arrival and class, with an FV1 check of the arrival times).
- *Cascade failure of dams in a chain*.
- *Estimate the run time*, *Breach hydrograph only*.
- *Rainfall to PMF inflow hydrograph*: your storm depth and distribution, SCS curve number or
  constant losses, SCS/Clark unit hydrograph, base flow; writes the inflow CSV.

**Data preparation**: *Build a statewide LiDAR mosaic (VRT)*, *Fill no-data gaps in a
DEM*, *Manning's n from NLCD*, *Preview the DEM conditioning*.

**Results and submittal**: *Life safety and damage estimate* (with, without and incremental),
*ND hazard classification (Section 5.2, ACER TM 11 charts)*,
*Animation of the flood* (GIF, MP4, time-enabled layers), *Submittal report (Word)*,
*Flood polygons and EAP map from rasters*, *Hand the results to the hazard classification*.

**Exchange with HEC-RAS**: *Compare with a reference model*, *Export to HEC-RAS*
(hydrograph as a `.u##` block plus the breach table), *Import HEC-RAS results* (2D plan HDF
to rasters).

**Trust**: *Verify a run manifest*, *Verification against analytical solutions* (Ritter, Stoker,
Manning normal depth, mass balance, radial symmetry), *Validation record (Word)*, *Check the
model installation*, *Self-test in this QGIS*.

**Without QGIS**: `scripts/ndbreach_cli.py` (`run`, `batch`, `hydrograph`, `estimate`, `check`,
`selftest`, `template`, `hecras-qa`) runs the same workflow from a JSON configuration.
`scripts/install_macos.sh` checks for and installs the pieces on a Mac.

## How a run works

1. **Breach hydrograph (ND 5.1.1).**
   - Starting water surface: top of dam, or the PMF maximum reservoir level if lower. That
     is the preset. **3.19.0:** 'Sunny day: the pool when the breach starts' (`START_POOL`)
     also offers the **normal pool** (`NORMAL_POOL_FT`) or **an elevation you state**
     (`START_WSE_FT`). The pool is held as its depth below the top of dam, so give the top of
     dam on the same datum. Such a run uses the storage at that pool as Vw, says in the report
     that it is not the ND 5.1.1 case, and should not be used alone for a classification
     under the ND standards.
   - Methods, all routed through the reservoir with the broad-crested trapezoidal weir
     equation and a power-law storage curve fitted to storage and surface area:
     Froehlich (2008) piping or overtopping (default: piping); Froehlich (2008) piping
     with a **pipe (orifice) phase** first; Froehlich (1995); MacDonald &
     Langridge-Monopolis (1984); Von Thun & Gillette (1990); **Xu & Zhang (2009)** piping
     or overtopping (average breach width, top width and side slope, with the dam type and
     erodibility as advanced options — homogeneous / zoned fill and medium erodibility by
     default; the routed formation time is Froehlich (2008), as HEC advises, not Xu &
     Zhang's own failure time). *NRCS TR-60* gives a peak, drawn as a triangle or a
     curvilinear hydrograph of the same volume and peak. Or give your own CSV.
   - Every sunny-day run reports a peak-flow regression **range** as a check, naming each
     equation: Froehlich (1995), MacDonald & Langridge-Monopolis (1984), Xu & Zhang (2009)
     and, when the embankment geometry is given, NRCS TR-60, plus the Azmi (2026)
     data-fusion peak. The USBR (1982) envelope (Q = 19.1 Hw^1.85) is shown beside the range
     as a conservative upper-bound ceiling, not mixed into it. A note always compares the
     routed peak against both ends of the range and the envelope, and states the Xu & Zhang
     (2009) dam-type and erodibility basis used; the regressions scatter widely (roughly a
     factor of two to three), so review the breach width and formation time.
2. **Flood scenario (optional).** Give the PMF inflow hydrograph (CSV: time hr, discharge
   cfs), the spillway rating (elevation ft, discharge cfs) and the normal pool level. The
   inflow is routed through the reservoir, over the spillway and, if the pool overtops the
   crest, over the crest. The dam fails at the highest pool level, at a set time or at a
   pool elevation. Both floods are then modelled (with the breach; without it) and the
   incremental depth and WSE rise are written, with the acres and receptors where the
   breach adds 1, 2 and 3 ft. Arrival times count from breach initiation. If the trigger is
   never reached, the report says the dam does not fail.
   - **Auxiliary spillway (3.19.0).** `AUX_CREST_FT` and `AUX_LENGTH_FT` (and `AUX_C`, 2.6
     to start with) add an auxiliary (emergency) spillway as a weir, Q = C L H^1.5, to the
     spillway rating in every routing. It is a weir formula, not a rating of the built
     channel.
   - **Flood with NO breach (3.19.0).** The third scenario routes the same inflow through
     the spillway rating, the auxiliary spillway, the outlets and, where the pool tops it,
     over the crest, and models that outflow downstream. The dam stands, also when it
     overtops. The summary says `breach_occurs: false` and `no_breach_scenario: true`, so ND
     Dam Hazard's model check does not read the rasters as a failure flood. The outflow
     enters the model at the toe of the dam, not at the spillway outlet, so the flood path
     close to the dam is approximate. Arrival times count from the start of the inflow.
     There is no baseline or incremental result, the HEC-RAS 2D stage is refused, and the
     sensitivity and probabilistic tools (which vary the breach) refuse this scenario.
3. **Where the water goes in.** The lowest DEM cell just below the dam (or your point).
4. **First domain.** A steepest-descent trace from there, buffered 1 mi on each side by default.
   The dam wizard and the QGIS run tool start at 4 mi long; the wizard has asked for both sizes
   since 3.198.0. A command-line configuration without sizes estimates them from the breach
   volume ([user guide](../docs/USER_GUIDE.md#the-first-domain-growth-in-proportion-to-the-outflow-and-the-breach-site-runner-31690)).
5. **LISFLOOD-FP**, inertial solver, 10 m cells by default. **How far downstream
   (ND 5.1.1(f)):** if the flood leaves an edge deeper than the tolerance (default 1 ft),
   that edge moves out (default 3 mi) and the model runs again. With structure, road or rail
   layers, an edge is left alone when none of them lies within 5 mi of the flood's path
   beyond it, and the report says so for you to confirm. Optionally (3.2.0) an edge is also
   left alone where the class stops changing (see "New in 3.2.0"). Results are read every
   run; each finished run is checkpointed.
6. **ANUGA (optional)**: a mesh over the LISFLOOD-FP extent, refined near the dam, along
   embankment lines you give it and around culverts. ANUGA's results become the final
   rasters; the report compares the two models and a difference raster is written.
7. **Outputs**: rasters, vectors, the EAP map, `_breach_model/` with the hydrograph CSV and
   plot, the run report (`.md`, `.json`, `.html`), gauge hydrographs, a QA layer with the
   dam, inflow point and flow path, and both models' rasters.

## Things in the flow path

All optional layers, read only within about 45 mi of the dam:

- **Structures, roads, rail** (points/lines, e.g. NSI and a road layer): decide how far
  downstream to model, and the report and `receptors_flooded.csv` list what is flooded, with
  depth, velocity and arrival, and how many have depth x velocity above 7 ft²/s.
- **Culverts, bridges, notches** (lines, upstream end first; fields for kind, span, rise,
  barrels, shape, inverts are matched by name or chosen). Bare-earth LiDAR leaves road
  embankments as walls. LISFLOOD-FP's solver has no culvert or weir links, so every
  structure is an **open cut** through the embankment (no roof, no inlet control: a
  culvert passes more than the real one). ANUGA uses its Boyd culvert operators (inlet and
  outlet control). The report says which each structure got. Inverts given in the layer
  (an inventory's inlet / outlet elevations) are checked against the LiDAR bed first (3.6.0,
  `S_INVERT_TOL_FT`); without them the DEM at each end is the invert. ND Dam Hazard's
  "Culvert and bridge lines for ND Dam Breach Runner" writes this layer from the NBI,
  OpenStreetMap and NDDOT's bridge inventory and centerline pipes.
  3.10.90: before the inverts are read, each inventory bridge is checked against the road or
  rail centreline it carries (the run's road / rail layers, pieces whose ends touch merged;
  the command-line runner uses `layers.receptor_roads` / `receptor_rail`; a rail bridge -
  NBI item 42A, NDDOT "service on", runner_culverts' placement or rail in the facility
  carried - only against rail lines; a street named after the railway, 'RAILROAD AVE' or
  'Soo Street', is not rail, and a name with both a road and a railway, 'CO RD 12 / BNSF RY',
  leaves it to the embankment Hazard placed it on). Its cut stays where the inventory put it unless the
  evidence says that place is solid embankment: no opening in the DEM there, no channel line,
  no channel in the ground beside the road (low ground that runs along the road - a ditch, a
  borrow area, a pond at the toe - is not one, and such a cut moves to a clearly better
  crossing: an opening at least 3 m and twice as deep, at least half the span wide, its bed as
  low; low ground across the road at the cut always keeps it, since a deck in the LiDAR hides
  the opening's depth and `CHANNEL_LINES` is often only the clipped main stem, so a channel
  line elsewhere and none at the cut is no evidence), the road not dipping there (its low point, a sag
  or a wide opening; on a road sagging into a coulee a cut on the approach grade is not the
  low point and does not count), DEM data there and a road line that does not end near it. Only then
  does it move, to the NEAREST crossing along the road within `NDBREACH_BRIDGE_SNAP_M`
  metres (environment variable; default 300; 0, off, no or false = off): a DEM opening whose
  bare-earth bed is at least 1 m below the ground beside the road at the cut, or a channel
  line crossing (with channel lines, an opening counts only with one: else it is a grade
  separation; nor where another road or rail passes under). A crossing another structure
  already cuts is not taken, and each crossing goes to the nearest bridge. A moved cut keeps
  its length across the road and its inverts are cleared (the cut goes to the lowest ground
  near its new ends). Every move is a run warning; the bridges kept without an opening or a
  channel seen at the cut are named in one; every bridge is in `run_report.json`
  `bridge_snap` (with the radius) and in a table in `run_report.md`. A moved bridge keeps
  where it came from, so a sub-run of the same run (sensitivity, cascade, nested, refine)
  reports the same move rather than 'kept' at the new place, and is not moved again.
- **Channels to burn** (lines): cut into the DEM, with the bed forced to fall downstream so
  a LiDAR pit does not dam the channel.
- **Ponds and reservoirs** (polygons): lowered to their bed (mean depth below the LiDAR
  water surface) and started full, so a downstream pond does not absorb the flood
  and the depth reported is the water the flood adds. This is also the tailwater for cascades.
- **Gauges** (points): discharge hydrograph past each point (CSV and plot).
- **Mesh lines** for ANUGA: levees, road embankments, channel banks.

The source DEM is never changed; edits are applied to whatever grid the models read.

## New in 3.6.0 (ND dam suite release set: ND Dam Hazard 2.14.0, ND Dam Breach Screening 0.13.1)

Culvert inventories carry inlet / outlet elevations whose datum is not the LiDAR's (NDDOT's centerline
pipes, written to the structures layer by ND Dam Hazard 2.14's culvert tool as `invert_up` /
`invert_dn`). The models only ever LOWER ground to an invert, so a wrong elevation trenches the stream
(too low) or leaves the embankment uncut (too high). Before any model runs, each structure's given
inverts are now compared with the LiDAR bed - the lowest ground within the structure's corridor width of
each end of its line:

- both ends within **`Structures: inventory inlet / outlet elevations are used when within this of the
  LiDAR bed`** (`S_INVERT_TOL_FT`, starting value 3 ft - YOUR value) -> used as given, slope and any
  perch kept;
- both ends off by about the same amount (within 1 ft of each other) -> taken as a datum shift and moved
  by the mean offset (slope kept);
- otherwise -> the LiDAR bed at both ends, the inventory values kept for the report.

A culvert whose rise does not fit under the road crown in the LiDAR is noted (size or elevations wrong).
The run log and the report (`structure_inverts`, and each structure's line) say what happened to every
structure. Layers without inverts behave exactly as before (DEM inverts). Nothing here was run in a real
QGIS; the check is tested on synthetic terrain.

3.10.96: the LiDAR bed at an end is the channel beyond it (the lowest 1 m ground up to 30 m out along
the line) when that reads at least 0.5 ft below the ground at the end, which can sit on the
embankment's toe slope (DWR-3034's inventory inverts looked like a -3.4 ft datum shift). A culvert
layer's `losses` (or `loss_coef` / `k_loss`, 0-10) field sets the ANUGA entrance + exit loss per
culvert. `NDBREACH_CULVERT_BED_FLOOR=enquiry|channel` (default off) raises an ANUGA culvert invert
that sits below the bed at its enquiry point (or the LiDAR channel bed); the run records each
end's beds and what each culvert operator moved (`operator_volumes.csv`).

## New in 3.5.0 (ND dam suite release set: ND Dam Hazard 2.13.0, ND Dam Breach Screening 0.13.0)

Nothing here was run in a real QGIS (the simulated QGIS in three flavours); the model results are
unchanged.

- **Settings tab in the popup**: the suite settings file (`damsuite_settings.xlsx` / `.csv`, shared with
  ND Dam Hazard and ND Dam Breach Screening) as a grid - a tab per popup tab, the Runner's tool
  parameters with `Value / Unit / Starting value`, Find, `show only YOUR values`, `show only changed`,
  Reset / Load / Save. The Processing tools open with the file's values (every one can still be changed
  in the dialog); edits are saved to the file at once. No extra Python package: the workbook is written
  and read by the suite's own small .xlsx code (CSV works everywhere).
- `Plugins > ND Dam Suite`: one menu for the three plugins (each window, Dam suite home, Suite settings),
  next to this plugin's own menu.
- Units: the Runner was already in feet / acres / acre-feet / cfs; the grid cell size and the ANUGA mesh
  sizes stay in metres (grid properties) with the feet in their labels, as before.

## New in 3.4.4

From the real-QGIS run on macOS (QGIS 3.28.6 LTR, Python 3.9, GDAL 3.3): that QGIS's Python has
no `contourpy`, which the ANUGA tier used to trace the flood-domain outline for its mesh. A
built-in tracer (numpy + scipy) is used when contourpy is missing; it gives a simple polygon
within about one cell of contourpy's outline. The self-test check is now "Flood-domain outline
(contourpy or built-in)" and passes with either. Nothing else changed.

## New in 3.4.3

From the second real-QGIS run (QGIS 3.44.14 LTR, GDAL 3.13, Windows 11): the self-test's
"GDAL: warp, resample, re-project on write" check failed because its test CRS was not shifted
(`+proj=utm` ignores `+x_0` in PROJ); it is now a transverse Mercator definition. A fix to the
self-test only - the Runner's own warping was not at fault.

## New in 3.4.2 (ND dam suite release set: ND Dam Hazard 2.12.2, ND Dam Breach Screening 0.11.2)

From the first real-QGIS run (smoke kit, QGIS 3.44.14 LTR on Windows 11): the shared styles
declared their geometry type as a word, which QGIS reads as "point", so the flood-extent
(polygon) and flow-arrow (line) styles were refused; they are numeric now and all 15 styles
load. No other change in this plugin.

## New in 3.4.1 (ND dam suite release set: ND Dam Hazard 2.12.1, ND Dam Breach Screening 0.11.1)

Stability release; nothing here was run in a real QGIS or with a real LISFLOOD-FP / ANUGA.
Results for valid inputs are unchanged.

- No more process-wide `gdal.UseExceptions()`: it changed GDAL for QGIS and the other plugins
  (ND Dam Hazard expects the default). GDAL calls go through `damsuite.gdalsafe`, which raises
  the same RuntimeError, with GDAL's message and the file name, in both modes.
- The breach equations (Froehlich 2008 / 1995, Von Thun & Gillette, MacDonald &
  Langridge-Monopolis, TR-60, the curvilinear shape) stop with a plain message for a zero,
  negative, missing or non-finite input; they used to return NaN / complex numbers or divide
  by zero.
- `initProcessing` registers the provider once. QGIS / qgis_process and initGui both call it; a
  second call used to replace the registered provider object, so unloading the plugin left the
  first one registered (a crash risk on plugin reload).
- ANUGA result archives (.npz) and solver logs are closed at once (Windows kept them locked
  until garbage collection); hazard sampling treats a NaN coordinate and an empty footprint as
  "no sample" (the copy in ND Dam Breach Screening is the same file).

## New in 3.4.0 (ND dam suite release set: ND Dam Hazard 2.12.0, ND Dam Breach Screening 0.11.0)
None of this has been run in a real QGIS or against a real LISFLOOD-FP: the model runs in the
tests go through the stubbed LISFLOOD-FP call on the synthetic valley (tests/test_v340.py). The
model, the rasters, the manifest and the classification of a run with every new option OFF are
unchanged.

- **Cell-size convergence check** (sensitivity tool, `SENS_CELL`, on by default): the base case
  runs again at half the cell size on the same domain (or at the next coarser factor that fits
  the cell budget `SENS_MAX_CELLS`, and says so); the report gets the fit index F between the two
  depth rasters, depths and velocities at the receptors, and `class_stable_grid: yes/no` from the
  Runner's own ND 5.2 preview. Grid resolution is often the larger error; a class that changes
  with the grid is a dam to look at.
- **Near-dam refine** (`REFINE_NEAR`, off by default, with `REFINE_DIST_MI` = 1 mi and
  `REFINE_CELL` = half the model cell, the engineer's screening values): LISFLOOD-FP's ACC (local
  inertial) velocities are not reliable in the fast, often supercritical flow just below a breach.
  When a structure, road or rail receptor lies within the flagged distance of the breach point and
  the final rasters come from the ACC run, the first stretch is run again on a fine grid with the
  FV1 (shock-capturing) solver and merged into the final rasters the way the nested tool does; the
  run log, the run report and the manifest say what was replaced and why. Also: the floodplain
  solver keyword (`acceleration` / `fv1`) is now written to the .par file and recorded in the
  settings.
- **Reservoir bottom carved from the storage curve** (`RESERVOIR_CARVE`, Off by default; Auto /
  On; advanced; v3.10.20, `docs/Reservoir_carve_from_storage.md`): for LiDAR that shows a water
  surface instead of the reservoir bottom. The cells under the water sheet upstream of the dam
  are lowered into a bowl so the DEM's volume at the top of dam matches the storage curve (within
  2 %), never below the curve bottom, the shoreline unchanged, nothing downstream. The source DEM
  is never written: the carved copy is `_breach_model/<dam>_dem_carved.tif` (plus the depth
  raster and a PNG), the engines and the HEC-RAS terrain read it, and `run_report.json`
  `reservoir_carve` records the footprint and the target vs carved curves. When the footprint
  cannot hold the storage (the DEM reservoir is far smaller than the curve says), the report
  says so: the dam data are then the thing to check.
- **Run report metrics** (v3.10.27, issue #91, `docs/Run_report_metrics.md`; reporting only):
  the summary also gives the flooded area at or above 0.1, 1 and 2 ft, the P95 / P99 velocity
  over cells at least 0.1 ft deep, the depth and position of the maximum-velocity cell, and the
  max / P95 velocity at flooded structures and overtopped roads. An optional water-body mask
  (`WATER_MASK`, advanced; or `NDBREACH_WATERBODY_MASK`; else the dam's / the suite's
  `hydro/3DHP_waterbodies.gpkg` or `NHD_waterbodies.gpkg` when present) leaves existing lakes
  and ponds out of the `*_masked` figures, shown next to the unmasked ones; the model, the
  rasters and the flood polygons are unchanged.
- **Buildings as obstructions** (`BUILDINGS`, off by default): polygon footprints in the structures
  layer (points are ignored and say so) are raised by `BUILDING_RAISE_FT` (default 10 ft, YOUR
  value) or get Manning's n `BUILDING_N` (default 0.15, YOUR value) before the run; the
  conditioning report and the manifest record it; the conditioning preview tool shows it and writes
  the Manning grid. Neither treatment is right everywhere - bare terrain stays the default.
- **Feet audit:** every depth-like parameter says feet and that its starting value is the
  engineer's; cell sizes stay metres with the feet equivalent in the label (3 m = 9.8 ft ...).
- **Dam suite home** (Plugins > ND Dam Breach Runner > Dam suite home...): one window, the same in
  all three plugins, listing every dam of a Dams folder with its dam.json state and next action and
  opening the plugin that does it (damsuite.suite_home).
- Suite: damsuite 1.2.0 (the Screening tools 7 / 8 write `_screening_model/run_manifest.json` in
  this plugin's manifest format and the chain check finds it; "refresh" next action from an
  inventory change recorded by Screening tool 13).

## New in 3.3.1: the REG_05.2026 curve table
- The chart file shipped with the plugin (`core/acer_tm11_charts.json`) now holds the zone polygons
  of ND REG_05.2026 Figures 5.1 (houses on foundations) and 5.2 (mobile homes) from the table the
  engineer digitized from those figures (stated accuracy +/-0.06 ft; `damsuite/tm11_curves.py`,
  the same table ND Dam Hazard 2.11.0 uses). A screenshot trace of the two figures agrees with the
  table within 0.05 ft (house high line), 0.09 ft (house low line) and 0.02 ft (mobile homes) for
  95 % of its points.
- The file's status stays "not digitized" until it records the person who digitized the curves
  and a DIFFERENT person who checked them (`digitized_by` / `checked_by`, status "digitized";
  ND Dam Hazard > Chart sign-off writes it that way). Until then the chart method still refuses
  and now says that the polygons are there and only the two names are missing.
- Suite version check: ND Dam Hazard below 2.11.0 is reported (it uses older quartic curves, up to
  0.18 ft from the table).
- Not run in a real QGIS.

## New in 3.3.0: a popup window (Plugins > ND Dam Breach Runner > Open the Runner window...)
The plugin had a wizard and about thirty separate menu entries. It now also has one window, like the
ND Dam Hazard window, for working on one dam:
- **Dams folder and dam ID** at the top (the folder is `<Dams folder>/<Dam ID>`, the Runner's own
  layout; a list offers the dams that already have a folder) and the **DEM**: a raster layer of the
  project or a file. Which of LISFLOOD-FP and ANUGA were found is shown under them.
- **Dam tab:** what is in the dam's folder (final rasters, baseline and incremental rasters, run
  manifest and report, products, probabilistic / sensitivity / nested runs, the Runner's own ND 5.2
  preview, the hand-off to the classification, animation, HEC-RAS files), the dam.json line and its
  next action, and a suggestion of the tool the dam probably needs next. Buttons: the guided wizard,
  Run breach model, Run for a layer of dams, Estimate the run time.
- **Model, Data, Results and Checks tabs:** every other tool of the plugin (nested, sensitivity,
  probabilistic, cascade, hydrograph only, rainfall to PMF; LiDAR mosaic, gap fill, NLCD Manning n,
  conditioning preview; products, consequences, the ND 5.2 preview, the hand-off, animation, the Word
  submittal report, benchmark, HEC-RAS export / import, validation record; manifest check,
  verification, installation check, self-test) plus buttons to ND Dam Hazard and ND Dam Breach
  Screening, the model paths (Processing options) and this README.
- Each button opens the tool's own Processing dialog with the dam's folder (DAM_FOLDER / DAMS_FOLDER /
  DAM_ID, the DEM) filled in, so every value can be seen and changed before the run; the window runs
  nothing itself. The wizard, the menu entries, the Processing tools, qgis_process and the
  command-line script are unchanged. The choices are saved with the QGIS project.
- None of this has been run in a real QGIS: tests/test_popup.py drives the window through test doubles
  of Qt (tests/qt_fakes). How it looks and lays out, and `processing.execAlgorithmDialog` with filled-in
  values, have not been seen in QGIS.
- Version 3.3.0 changes nothing in the model, the rasters, the manifest or the classification.

## New in 3.2.0

Part of the ND dam suite release set (ND Dam Hazard 2.10.0, ND Dam Breach Runner 3.2.0, ND
Dam Breach Screening 0.9.0). **None of this has been run in a real QGIS, and no model test ran
here: LISFLOOD-FP and ANUGA are not installed where it was written.** The new code is covered
by unit tests on synthetic grids and by runs of the workflow with the LISFLOOD-FP call stubbed
(`tests/test_v320.py`). Try each piece on one dam before relying on it.

- **dam.json, the shared dam record.** *Run breach model for one dam*, the batch tool and the
  wizard read `<Dams folder>/<Dam ID>/dam.json` (written by any of the three plugins). A dam
  height, storage, surface area, top of dam elevation, dam point, name or NID ID left empty is
  taken from it, and the log says so: "Dam height (ft) from dam.json (set by ndhazard 2.10.0
  on 2026-09-30T14:05:00): 25". A top of dam recorded on a local datum is not used as an
  elevation. After the run the values it used are written back (tool `ndbreach`, version
  3.2.0) with a `modelled` status (final rasters, run manifest, flood extent). **Another
  tool's value is never overwritten**: when the run used a different value, dam.json keeps
  the other tool's, and the run report lists both under "Check these" and in a "dam.json"
  section. The top of dam datum is recorded as `DEM` when the run took the top from the DEM
  (or from the tool's parameter, which is in the DEM's datum). The ND 5.2 classification tool
  adds a `classified` status marked `{"preview": true, "tool": "nd_hazard.py"}` to an existing
  dam.json: a preview, never the classification (that is ND Dam Hazard's). The height,
  storage and dam point parameters are now optional for this reason; a run without them and
  without a dam.json that has them stops with a message. Sensitivity cases and Monte Carlo
  runs do not write dam.json.
- **EAP uncertainty bands** (*Probabilistic (Monte Carlo) run*, on by default, 3.110.0). Three
  EAP-ready flood maps from the spread over the runs: **P10** (10th percentile depth and
  velocity, 90th percentile arrival), **P50** and **P90** (90th percentile depth with the 10th
  percentile, early, arrival: the conservative band for an EAP). Each is a cell-by-cell
  percentile, not one physical run. `Probabilistic/EAP_Bands/<band>/` holds `Depth (Max).tif`,
  `Velocity (Max).tif`, `Arrival Time.tif` (ND Dam Hazard classifies the folder) and
  `band.json`; `Probabilistic/EAP_Uncertainty_Bands.csv` gives per band the extent, acres over
  1 and 3 ft, structures, road and rail, the first and median arrival at a flooded structure
  and the hazard class (with *Classify*); `EAP_Uncertainty_Bands.gpkg` (and GeoJSON in
  `EAP_Bands/`) holds the band extents and arrival zones. **Arrival FV1-confirmed**: yes when
  the study ran Boann FV1, FV2 or DG2 (or LISFLOOD-FP FV2 / MWDG2). ACC-family schemes leave
  out momentum advection and arrive early on steep, winding reaches (Soukup Dam), so for an
  ACC-family study the *FV1 check* (on by default) adds one Boann FV1 run of the central
  breach at the study's model cell and compares its arrival with the P50 band cell by cell
  (confirmed when 80 % of the cells agree within 0.25 h or 15 %); `Arrival FV1 check (hr).tif`
  and `Arrival FV1 minus P50 (hr).tif` show where they differ.
- **Per-run rasters for the class probability** (*Probabilistic (Monte Carlo) run*, option
  *Write each run's rasters for the class probability*, off by default). Every finished run
  also gets `Probabilistic/Runs/run_NNN/` with `Depth (Max).tif` (ft), `Velocity (Max).tif`
  (ft/s) and `Arrival Time.tif` (hours after breach initiation), written from the run's
  arrays in the dam's grid and CRS like the percentile rasters, and `run.json` (the sample,
  its weight - equal, 1 / the number of finished runs -, the run key, units, and a reference
  to the base run's `Baseline ...` rasters in `Probabilistic/Base` when the scenario has a
  baseline; they are not copied). `Probabilistic/Runs/index.json` lists the runs. **ND Dam Hazard's
  class probability tool classifies these folders.** The log estimates the disk space (three
  float32 rasters per run before compression). An interrupted study continues: rasters that
  exist for the same run are not written again; a run that failed or is no longer in the study
  loses its run.json and rasters. The per-run model folders moved from `runs` to `Runs` (the
  same folder on Windows and macOS).
- **Stop extending the domain when the class stops changing** (advanced, *Class-stop rule*,
  off by default). An edge the flood leaves deeper than the edge tolerance is accepted when
  (a) along the flow path near it the breach flood's depth - or, with a no-breach baseline
  (flood scenario, ambient flow), its rise over the baseline - stays below the threshold:
  ND Dam Hazard's termination point (a station below the threshold confirmed by the next
  stations) lies inside the domain, every station from it to the edge is below, and so is
  the deepest water leaving through that edge; and (b) no structure, road or rail from the
  layers given lies within the receptor swath beyond the edge. The starting values are ND Dam
  Hazard's termination-point defaults: 2 ft (depth or rise), 3 confirming stations, a station
  every 0.5 mi, the deepest wet cell within 150 ft - screening values the engineer chooses,
  not requirements of REG_05.2026, FEMA P-333 or TM 11. Only the edge the flow path from the
  breach leaves through is judged. With a baseline the no-breach flood is run on the current
  domain to get the rise (reused as the final baseline when the domain stops there). Each
  decision is in the run report ("edge accepted: rise over the baseline below 2 ft for 5
  stations from station 3.5 mi ...", with the station table) for the engineer to confirm.
  With receptor layers, the receptor stop rule already stops an edge with nothing ahead, so
  (b) keeps every edge it would not have stopped; without receptor layers nothing beyond the
  edge is checked and the report says so.
- **One EAP map.** ND Dam Hazard's map book (`outputs/EAP/EAP_Map_Book.pdf`, on aerial
  imagery) is the EAP map. The run tools have an *EAP map* setting: *Automatic* (default:
  this tool's SVG preview only when ND Dam Hazard is not installed), *Leave to ND Dam
  Hazard's map book (recommended)* or *Also draw this tool's SVG preview*. The preview is now
  called `EAP Inundation Map (preview).svg`. The Word submittal report reads either name
  (older folders keep `EAP Inundation Map.svg`) and, when the map book PDF is in the dam
  folder's `outputs/EAP`, lists it as the EAP map instead of the preview.
- **Version checks.** At start-up (after QGIS has loaded its plugins) the plugin checks the
  versions of ND Dam Hazard and ND Dam Breach Screening against what it needs and shows
  problems in the message bar and the log (*ND Dam Breach Runner*). Before handing results to
  ND Dam Hazard it stops when that plugin is older than 2.9.1 (the version that refuses a
  breach raster as its own baseline); 2.10.0 is recommended. Without the other plugins
  installed nothing is reported and everything else works as before.

## New in 3.1.1

- **Hand-off to the ND hazard plugin passes the dam folder only** (see "Hand-off to the ND
  hazard plugin" below). Before, the breach depth could be handed over as the no-breach
  baseline, and a High dam classified Low. Use ND Dam Hazard 2.9.1 or later.

## New in 3.0

- **Ambient flow and tailwater.** *Ambient stream flow* is added at the breach inflow through
  the whole event and gives a sunny-day baseline (ambient only) for incremental results, so
  the increment is the breach on top of the flow the stream already carries. The hydrograph
  starts after a spin-up so the channel is at steady flow when the event begins. *Tailwater*
  polygons are river or lake reaches standing at a stage; every cell inside a polygon that is
  lower than the stage starts wet, so draw the polygons around the water only (low ground
  behind a levee inside the polygon would be filled too). Depths include the ambient water; it is not subtracted.
- **Failure geometry.** *Partial breach* raises the breach bottom (a share of the dam height);
  *crest line and position* starts the breach anywhere along the crest, not only at the dam point.
- **Outlet works and gates.** *Outlet works* (pipes or openings with invert, size, coefficient
  and a gate schedule) and a *spillway gate* schedule change the routed pool. Weir flow below
  the crown, orifice flow above, no conduit friction or tailwater: replace with a rating curve
  when the dam has one. LISFLOOD-FP has no weir links, so structures in the flood path stay
  open cuts.
- **Run manifest.** Every run writes `_breach_model/run_manifest.json`: software versions (Runner,
  Core, Boann, QGIS, Python, GDAL, PROJ, the OS, the git commit of a checkout), the flood engine
  (name, path, version, SHA-256), every input with SHA-256 (for a `.vrt`, every tile it lists;
  a file over 2 GB is hashed from three pieces and keeps its size and date), the settings and
  the effective ones that decided the flood (engine, cell, Manning n, CFL used, pool, breach),
  the SHA-256 of the result rasters, the HEC-RAS 2D stage, and how the run ended (start, end,
  wall time, ok / failed / cancelled; a failed run writes one too). *Verify a run manifest*
  lists what changed since. It shows the files are the ones the run used; it is not a
  signature.
- **Nested grid.** One-way: the fine run's discharge through a section across the flow starts
  the coarse run. The coarse model does not affect the fine one. LISFLOOD-FP only.
- **Probabilistic.** The default distributions are adjustable placeholders, not published
  values. Set them to what you can defend.
- **Rainfall-to-PMF.** The storm depth is yours (no PMP is generated). The SCS Type II table
  is transcribed and must be checked against the source before use.
- **Consequences.** The built-in depth-damage curves and fatality rates are generic
  placeholders; give your own curves as CSV. No criterion of ND section 6.4 is checked.
- **Animation.** Shows the LISFLOOD-FP snapshots (saved at intervals), not every time step.
- **Submittal report.** A Word file from what the dam folder holds, with a reviewer checklist
  pre-filled from it. It is a draft for the engineer, not a certification.

## Installing

### 1. The plugin

Use the suite installer (on a Mac, `tools/mac/install_dwr_suite_mac.sh`) or *Install from ZIP*
with `DamSafety_Runner_<version>.zip` from the GitHub Release
(https://github.com/nickdbendickson/DWR_Plugins/releases). Both install and enable the plugin.
The Plugin Manager browse list does not show it unless *Show also experimental plugins* is ticked:
every DamSafety plugin is experimental, and the Runner will not appear without that tick. The
repository README has the install order of the whole suite. The feed, if you still add it, is
`https://nickdbendickson.github.io/DWR_Plugins/plugins.xml`.

### 2. LISFLOOD-FP (required)

The plugin needs a LISFLOOD-FP 8.x build with a small patch that adds the
`inittm_depth` keyword (arrival time at a depth threshold) and removes the Linux-only NUMA
requirement so it builds on macOS (and, since 3.16.11, builds with MinGW-w64 for Windows).

**Bundled (3.16.11).** The Runner zip of a GitHub Release carries that build of LISFLOOD-FP 8.3
for Linux x64, Windows x64 and macOS Apple Silicon under `bin/<platform>/`
(`core/lisflood.bundled_exe`); the Runner finds it on its own when no other LISFLOOD-FP is
installed or set, so on those computers nothing below is needed. The GPL corresponding source is
the release asset `lisflood-8.3-ndbreach-source.zip`. A zip built from a checkout has no `bin/`.

1. Download the LISFLOOD-FP source from the official release (University of Bristol;
   v8.2 is on Zenodo).
2. Install the Xcode command line tools (`xcode-select --install`) and Homebrew.
3. Run:

   ```bash
   cd DamSafety_Runner/scripts
   ./build_lisflood_macos.sh ~/Downloads/LISFLOOD-FP-8.3/source ~/lisflood-fp
   ```

   This installs `cmake` and `libomp` with Homebrew, applies the patch with
   `patch_lisflood.py` (safe to run twice), builds without NetCDF and copies the
   executable to `~/lisflood-fp/lisflood`.

On Linux, `scripts/build_lisflood_linux.sh <source> <install folder>` (cmake, g++, python3;
`LISFLOOD_STATIC=1` for a binary that runs on other distributions), or the *Build LISFLOOD-FP…*
button of DamSafety Setup's Suite status dock. On Windows, cross-compile on Linux with
`scripts/build_lisflood_windows_cross.sh` (MinGW-w64), or apply `scripts/patch_lisflood.py` and
build with CMake and Visual Studio.

### 3. ANUGA (only for the ANUGA tier)

ANUGA runs in its own conda environment, not inside QGIS.

```bash
./scripts/create_anuga_env.sh anuga
```

### 4. Find them

The plugin looks for both in the usual places (`~/lisflood-fp*/build/lisflood`,
`~/miniforge3/envs/anuga/bin/python`, and so on) and fills the provider settings on first
load. *Check the model installation* (the Runner window's Tools tab, or Processing Toolbox >
DamSafety Runner) reports what it found,
runs LISFLOOD-FP on a tiny channel, confirms the patch is active and imports ANUGA. Set the
paths by hand in *Processing > Options > Providers > DamSafety Runner* (or DamSafety Setup's
*Suite setup / status…*, whose value wins) if it finds nothing.

## Using it

**One dam:** *Run breach model for one dam*. Give the Dam ID, click the dam crest, enter the
height, storage and (ideally) the top of dam elevation and surface area, pick the DEM and a
*Dams folder*. Pick *Flood* as the scenario for the PMF case.

**Many dams:** *Run breach models for a layer of dams (batch)*. Leave the field choices empty
and the fields are matched by name (NIDID, DAM_HEIGHT, MAX_STORAGE, SURFACE_AREA, ...); the
log lists the matches, so check them. **3.20.0:** set *Dams run at the same time* (`WORKERS`)
above 1 to run that many dams side by side, each in its own `qgis_process` worker with an
equal share of the cores; the rows are the same as one dam after another. The layers must be
files, and when workers cannot be used the log says why and the dams run one after another.
Worker logs are kept in `<Dams folder>/_batch_workers/`. Without QGIS:
`ndbreach_cli.py batch DAMS.csv CONFIG.json --workers N`. `Batch_Breach_Runs.csv` is written after
each dam and keeps the rows of earlier batches: a dam run again replaces its row, whatever the
outcome, and a finished dam that is skipped is listed with the numbers of its own run report. A dam
whose flood run (or HEC-RAS stage, where the models include it) failed or was stopped is not skipped:
it is run again. One that failed before its flood run started (a missing height, for example) keeps
its earlier finished results and is skipped; turn the skip option off to run it again. Give every dam
an ID: one without is known by its row number, so its old row and folder are wrong once rows are
added or moved.
When the file is open in another program the batch says so and goes on; close it and run the
batch again to bring it up to date. For the flood scenario put each dam's inputs in
`<Dams folder>/<Dam ID>/inputs/`:

| File | What |
|---|---|
| `pmf_inflow.csv` | PMF inflow hydrograph (time hr, discharge cfs) |
| `spillway_rating.csv` | spillway rating (elevation ft, discharge cfs), optional |
| `baseline_outflow.csv` | your no-breach outflow (own-hydrograph method only) |
| `breach_hydrograph.csv` | your breach hydrograph (own-hydrograph method only) |

*Per dam* scenario runs the flood case where `pmf_inflow.csv` exists and the sunny-day case
elsewhere. Finished dams are skipped on a re-run; tick *Resume* to continue a dam that was
interrupted (LISFLOOD-FP runs already finished for identical settings are reused). Cancel
stops the model within a second or so. From 3.198.0 it also stops promptly while a Boann run
prepares breaklines and writes its input files, before the first time step.

**Before a long run:** *Estimate the run time* times a small test flood on this computer.
**Uncertainty:** *Sensitivity of the breach model*. **Chains of dams:** *Cascade failure*.

### Statewide LiDAR

*Build a statewide LiDAR mosaic* makes a VRT of a folder of tiles (no copying). Tiles in another
CRS are left out and listed. *Fill no-data gaps* fixes holes in the flood path (give an extent;
it reads the area into memory). Roughness: *Manning's n from NLCD*, or give the NLCD raster
straight to the run tools. The values are typical floodplain values from the usual references
(cultivated crops 0.04, grassland 0.035, developed medium 0.10, forest 0.10, and so on); they
are starting points, so calibrate where you can, and override any class with JSON such as
`{"82": 0.05}`.

### Cascade failure

Dams are ordered upstream first. The upstream dam's run measures the flood's discharge just
upstream of the next dam. If the wave overtops the next dam (or you choose "always"), that dam
is modelled failing: with its pool data (`F_POOL` normal pool field, and `pmf_inflow.csv` /
`spillway_rating.csv` in its `inputs` folder) the wave is added to its own inflow and routed
through its reservoir; without them it breaches as a sunny-day case when the wave arrives.
The combined rasters take the deepest and fastest water and the earliest arrival over all
the runs (conservative: downstream of a failed dam its own run already carries the upstream water).

### Sensitivity

Runs the base case and low/high variations (breach width x0.7 and x1.4, formation time x0.5
and x2, Manning's n x0.75 and x1.3; change them in the parameters) and, optionally, the other
parameter methods, all LISFLOOD-FP on the base run's domain. Writes
`Sensitivity/Sensitivity Depth (Low|Median|High).tif`, the fastest water, the earliest arrival,
a table per case and a report. The base run's rasters and report are in `Sensitivity/Base` (the
Monte Carlo tool's in `Probabilistic/Base`): the results in the dam folder itself, which the
hazard classification reads, stay those of the last *Run breach model* run. With receptors it says when some cases flood a structure and
others none; with the classification plugin it says when the hazard class changes.

### Benchmark against HEC-RAS

Give the dam folder and the reference model's depth (and optionally velocity, arrival, WSE)
rasters. You get fit index F (above 0.8 is a close match), hit rate, false-alarm ratio, depth
bias/RMSE/90th percentile, depth-class agreement, an agreement raster and a difference raster.

### Hazard classification (ND 5.2, ACER TM 11)

*ND hazard classification (Section 5.2)* (`ndbreach:ndhazardclass`) reads `Depth (Max).tif` and
`Velocity (Max).tif` from the dam folder and your structure, road, railroad, lifeline and
downstream-dam layers, and applies REG_05.2026 Sections 5.2 and 5.3 as `core/nd_hazard.py`
does (the same module, byte for byte, as the ND dam screening plugin):

- **Habitable structures** (5.2.1.1: dwellings, trailers and mobile homes, regularly occupied
  commercial / industrial / agricultural buildings, overnight recreation). Every structure is
  habitable unless its occupancy names an uninhabited building (barn, shed, garage, silo,
  grain bin, well pad ...; the list is editable), so an unfamiliar or blank class counts as
  habitable (5.3). A velocity that is missing at a structure is counted potentially lethal and
  listed as a data gap. Potentially lethal
  -> High: with a 2D model by the ACER TM 11 depth-velocity charts (ND Fig. 5.1 houses, Fig. 5.2
  mobile homes), with a 1D model when deeper than 2 ft. A habitable structure in the chart's
  **judgment zone is Medium by rule** (PierreD, 10/30/2026; the advanced option JUDGMENT_HIGH keeps
  the old rule, judgment zone -> High under 5.3). A point within the digitizing tolerance of a
  higher zone or beyond the chart's axes takes the higher class (5.3). Inundated at any depth -> at least
  Medium (economic loss, 5.2.2; the policy leaves low vs medium to the Engineer, the tool says
  Medium and notes it). Uninhabited buildings only -> Low.
- **Roads** (5.2.1.2), overtopped at any depth: AADT > 2,000 or interstate -> High, US / State
  highway (5.2.1.2(b), whatever its AADT) or 500-2,000 -> Medium, private or < 500 (local, county
  and private roads only) -> Low, sole access to an occupied location -> Medium.
  **Railroads** (5.2.1.3): Medium; 10 or more trains a day or an active passenger line -> High.
  **Lifeline facilities** (5.2.2) inundated -> Medium (their access roads are not traced).
  **Downstream dams** (5.3 cascading): a dam whose point the flood reaches passes on its class
  (NID H / S / L codes are read); the dam itself is left out when it is in the layer.
- **Traffic counts**: a road with no AADT of its own takes one from the traffic GeoPackages
  (AADT_LAYERS, else HPMS, NDDOT counts and county roads next to the roads file, plus ROADS_MORE) by
  the Screening's join (`road_aadt.Join` in DamSafety Core), so both plugins take the same count: the
  line the road runs along where it is overtopped, or a count station there; of two lines equally
  near, the newer year, then the higher count; a lower count never wins over one in a higher AADT
  band on the same road. The log and the report list every count taken, with its year and source, and the
  lower count on the same road that it replaced (the higher one can be years older).
- **"Any depth"** is the wet depth, 0.1 ft by default and at least 0.01 ft (a dry cell reads 0).
- **Private roads** are only those an explicit field marks private; ownership or access codes
  are not read as private. Interstates are recognised from "Interstate", "I-94", "I 94", "I94"
  or TIGER route type "I". US / State highways (Runner 3.10.53) from "US 2", "U.S. Highway 85",
  "ND 23", "ND-1804", "State Hwy 22", "Highway 23" / "Hwy 2" (not "County Highway 12"), TIGER
  route types "U" / "S", ND NG9-1-1 SHIELD "USHY" / "STHY" (the Runner reads NG9-1-1 FULL_NAME as the
  name and SHIELD as the class field), OSM / Geofabrik trunk, or primary from an OSM highway / fclass
  field, in the class field or the name. FRA passenger codes default to A, B, C (T tourist is not counted).
- **Data gaps**: a road without AADT or a railroad without a train count is classified by the
  assumption you choose (Medium by default) and listed as a data gap; when every governing
  finding is borderline or assumed, the log says the higher class was assigned.
- No allowance is made for evacuation or warning (5.3).

Sampling: a point takes its raster cell; a polygon the deepest cell whose centre is inside it
(the centroid's cell for a footprint smaller than a cell), with the **maximum velocity over
the footprint's wet cells**, even from another cell (TM 11 practice, PierreD 2026-11-01: peak depth
with peak velocity; the velocity at the deepest cell is in the GeoJSON for information); a
multipoint takes its deepest point with the maximum velocity over its wet points;
a line is sampled every half cell and takes its deepest sample. Depth and velocity maxima may
not occur at the same time, so the chart point is an upper bound.

**Road overtopping depth** (3.10.90, advanced `Road overtopping depth`): by default a road's
depth is the water surface (`WSE (Max).tif`) minus the road surface along its centreline
every 1 m, not the deepest depth cell (a cell holds its averaged ground, or the trench the
Runner cut for a structure). The road surface is the run's fine DEM
(`run_report.json` `settings.input_files.DEM`, in the unit the run recorded: `dem_z_to_m`,
else `dem_elevation_units`, else the raster's own band unit; never assumed metres), or the
advanced `Road surface DEM` in its own unit (`Road surface DEM elevation units`: Detect reads
the band unit or vertical CRS) and checked against the run's own ground (its DEM, else the
model ground WSE - depth; a median offset over 1 m, or an unknown unit, sends every road to
the depth raster with a Check). Culverts are not masked: over a buried culvert the fine DEM is
the road. In a bridge or notch cut (`_breach_model/structures.json`, moved into the rasters'
CRS from the run's `work_crs`), and in a bare-earth opening that lines up with one, the road
is read on a **deck stand-in**: the lower approach's surface (with a sag's grade carried in),
never the trench or the bare earth under a removed deck. Other openings are read as they are.
Wet points with no road surface or water surface take the depth raster there; a road whose
DEM cannot be read keeps the depth raster. Every road read lower than the depth raster (no
longer overtopped, or shallower) or read from it gets a Check and a row in the report's
Inputs and `road_depth` (`dropped`, `lowered`, `raster_roads`). 'Model depth raster' keeps
the depth raster for every road, as before 3.10.90. Fields are matched by name
when not chosen (NSI `OCCTYPE`, USA Structures `OCC_CLS` / `PRIM_OCC`, `AADT`, TIGER `RTTYP`,
FRA `PASSNGR` with codes A, B, C by default, NID `NIDID` / `HAZARD`); the log lists the fields
used.

**The charts must be digitized and checked before the chart method runs.**
`core/acer_tm11_charts.json` ships with status "not digitized" and no zones, so the chart
method stops with a message; until the figures are digitized (zone polygons in velocity ft/s,
depth ft, with who digitized and who checked them - both names are required), use the
conservative method (every inundated habitable structure counted as potentially lethal, which
over-classifies), or give a digitized chart file. The 1D 2 ft rule is offered only for results
from a 1D model; this plugin's results are 2D, and the tool warns if it is chosen. Re-running
a dam removes its old classification files, so the report never shows a stale class. The tool writes
`Hazard Classification (ND 5.2).md` / `.json`, `Hazard Classification Findings.csv` /
`.geojson` and, with the chart method, `ND Fig 5.1 Houses.svg` and `ND Fig 5.2 Mobile Homes.svg`
into the dam folder; the Word submittal report includes the class, the governing findings,
the data gaps and the two charts. **This is a screening classification for the engineer; the
official classification is made by the ND Department of Water Resources.**

### Hand-off to the ND hazard plugin

The older *Hand the results to the hazard classification* tool (`ndbreach:classify`) is still
there for the separate `ndhazard` plugin: it calls `ndhazard:classify` (one dam) or
`ndhazard:batch` (a dams folder).

**Since 3.1.1 it passes the dam folder only** when the classifier takes one (the ND Dam
Hazard plugin's `DAM_FOLDER`): the optional raster parameters are left empty and that plugin
finds `Depth (Max).tif`, `Velocity (Max).tif`, `Arrival Time.tif` and the `Baseline ...`
rasters itself (its README, "HANDING RESULTS TO THIS PLUGIN"). Up to 3.1.0 the rasters were
filled by matching words, and "No-breach baseline: max depth" and "max depth x velocity" both
got the breach depth: the breach became its own baseline and the classifier charged nothing
to the dam (a High dam came out Low in a test). Now a baseline parameter only ever gets a
`Baseline ...` raster, and a depth x velocity, incremental or difference parameter is never
filled by keyword. The ND class (`ND_CLASS`) is read before the TM 11 class. Use ND Dam
Hazard 2.9.1 or later: it also refuses a baseline that is the breach raster.

For a classifier without a folder parameter the parameters are read at run time and filled by
name from the dam folder; if any cannot be filled the error names them, and you give them in
the mapping JSON, for example
`{"DEPTH_RASTER": "{depth}", "OUTPUT": "{out}/result.csv"}` (placeholders `{depth}`
`{velocity}` `{arrival}` `{wse}` `{folder}` `{parent}` `{dam_id}` `{out}`). For a batch the
breach summary and the classification CSV are merged into `Batch_Breach_Runs_Classified.csv`.
The same hook classifies each sensitivity case.

### Inputs worth getting right

- **Top of dam elevation**, in the DEM's vertical datum, or in the datum given by
  `ELEV_DATUM`. From 3.191.0 the dam wizard fills it from the DWR inventory (above).
  Without it the plugin takes the
  highest DEM point within 30 m of the dam point and says so in the report.
- **Surface area at the top of dam.** Without it the storage curve assumes volume grows
  with depth squared.
- **DEM elevation units.** 'Detect from the raster' (the default) uses the unit the DEM
  records: its band unit (m, ft, US survey foot), a compound CRS's vertical unit, or Screening's
  Download DEM record of a USGS 3DEP download. A DEM with none (a plain GeoTIFF, a VRT of tiles,
  an ASCII grid, an ND DWR LiDAR download made before Screening 0.17.50) or with a scale / offset
  on its band stops the run, which asks for Meters or Feet; the run never guesses from the CRS or
  the values. Every Download DEM output is metres; raw ND DWR ASCII_Grids_ft are feet. Set it
  explicitly for State Plane (US survey feet) LiDAR. How it was decided is in the run log and
  the report ("metres (detected: raster unit 'm')"). An explicit Feet or Meters that the DEM's
  record contradicts is decided by the DEM's median: when it is North Dakota ground (200-1100 m)
  only in the chosen unit the run goes on, with a warning in the run report to correct the
  record (`gdal_edit -units ft <dem>`); only in the recorded unit it stops (the record is right);
  when the values cannot tell, it stops and names 'Feet / US survey feet / Meters (the raster's
  unit tag is wrong)', the last three choices of the list, which run in that unit with the
  warning (the CLI: `dem.z_units` `feet_tag_wrong` ...). A band with a scale or offset, a warped
  VRT whose GDAL vertical shift converted the values, and an old Download DEM file no unit reads
  right stop whatever the choice, naming the fix (QGIS Translate with `-unscale`, Warp with
  `-novshift`, a new download). The unit is applied once: the DEM is warped to the
  model grid as stored (no GDAL vertical shift). A DEM you warped yourself from a compound CRS
  with a feet vertical to one without (gdalwarp or QGIS Warp without `-novshift`) holds metres
  but keeps the band unit 'US survey foot': re-tag it (`gdal_edit -units m`) or warp it again
  with `-novshift` (below about 656 m the ground check stops it, and Meters then runs it with
  the warning). The culvert pre-check, the CLI and the wizard's DEM estimate resolve the unit
  the same way as a run. From 3.198.0 the wizard's **Terrain** page also runs this check and does
  not go on until a missing unit is chosen or the reported file problem is fixed
  ([wizard setup](../docs/USER_GUIDE.md#setting-up-a-run-in-the-dam-wizard-and-crest-burn-runner-31980-835)). The tools that must read a raster without a 'DEM elevation units' to
  stop on - Import HEC-RAS results and `hecras-reexport` (their 'Terrain elevation units' /
  `--terrain-z`), the animation hillshade, the HEC-RAS export of a run report older than 3.10.16
  - read the recorded unit, else (the HEC-RAS tools) the Runner's own record of its HEC-RAS
  terrain, else the CRS's linear unit as before 3.10.88, and say so in a warning. Run outputs
  are written in the horizontal part of a compound DEM CRS, so a later warp without
  `-novshift` does not rescale them.
- **Cell size.** 10 m is a sensible default. 20-30 m is much faster for screening.

## Limits to keep in mind

- **Nested grids** are one-way and the fine and coarse results differ at the seam (the coarse
  model gets the fine run's discharge spread over the flow-carrying width of a straight section),
  so expect a step in depth and velocity there; check it on the merged rasters. The interface
  hydrograph is cut off if the fine run ends before the flow has receded; the run says so.
  Only the plain rundam report, manifest and rasters are written for the merged result.
- **Ambient flow** shifts the breach in the model timeline by the spin-up; the CSV and report
  give the breach hydrograph unshifted, and `model_inflow_hydrograph.csv` is what the model saw.

- **Culverts in LISFLOOD-FP are open cuts** (see above); ANUGA models them properly.
- **The pipe phase and all breach parameters are documented assumptions**, not measured
  behaviour; the pipe phase has flow jump at roof collapse. Override the width, formation time
  or side slope when you have better values, and use the sensitivity tool to see how much it
  matters.
- **The flood scenario routes the pool with level-pool routing and a weir crest**, with a
  spillway rating you supply. Outlet works and gates use textbook weir/orifice equations
  (see above); other pool operations are not modelled unless they are in the rating.
- **Incremental results** are with-breach minus without-breach depth (and WSE) on the same
  domain. The file names ("Baseline ...", "Incremental ...") are this tool's own; check what
  the classification plugin expects.
- **The receptor stop rule** looks along the flood's steepest-descent path for receptors
  within a swath (at least 400 m, more for a wide flood). A flood spreading across a plain can
  reach farther than that swath; the report lists each decision so it can be reviewed.
- **Cascades** combine runs conservatively (see above), and the wave gauge only exists if
  the flood reaches the next dam inside the domain.
- **Classification hand-off from a long run.** "Hand the results to the ND hazard
  classification" runs on QGIS's main thread (it calls another plugin). The batch and
  sensitivity tools call that plugin from their background task when you ask for
  classification; if QGIS misbehaves there, run the classification tool afterwards instead.
- **Untested against the real thing:** the GDAL-side tools (VRT, gap fill, NLCD roughness,
  benchmark reading), the call into the `ndhazard` plugin, the wizard's Qt pages, the
  macOS installer script and the HEC-RAS HDF import (its dataset layout is assumed from the
  HEC-RAS 6 format) were written from the APIs and documentation and not run against the real
  software here. Run *Self-test in this QGIS* first, then try each on a small area.
- **The breach inflow point** is found from the DEM; give it explicitly if the dam is dry or
  the pool is low. The run warns when the flow path does not lead away from the dam.
- **DEM gaps.** LISFLOOD-FP treats no-data as very high ground; the run warns when the flood
  reaches them. Fill them first.
- **Units check.** When the top of dam is given, the run stops if the DEM crest differs from it
  by more than 60% of the dam height (at least 8 ft).
- **The DEM is the channel.** Burn channels and lower ponds for the reaches where LiDAR is
  the water surface.
- **The run-time estimate** is good to about a factor of two.
- **LISFLOOD-FP near the dam.** The inertial solver is not meant for supercritical flow;
  velocities within a few cells of the breach are the least reliable part. That is where
  ANUGA matters most.
- **Review by ND DWR.** Confirm that LISFLOOD-FP / ANUGA results are accepted for your
  submittal before relying on them for classification or EAP maps. This tool's EAP map is a
  preview; the EAP map is ND Dam Hazard's map book on aerial imagery.

## Tests

Without QGIS, but with the QGIS Python (it needs numpy and scipy, which the system `python3` may lack):

```bash
python3 -m nd_breach_runner.tests.run_tests
NDBREACH_LISFLOOD=~/lisflood-fp/lisflood NDBREACH_ANUGA_PYTHON=~/miniforge3/envs/anuga/bin/python \
  python3 -m nd_breach_runner.tests.run_tests --models
```

The model tests run both models on synthetic valleys (reservoir, prairie valley, road
embankment with a culvert, a second dam) and check mass balance, domain extension, the
flood scenario with incremental results, structures, ponds, gauges, the receptor stop rule,
sensitivity, cascade, resume and cancel, LISFLOOD-FP / ANUGA agreement, ambient flow, tailwater,
outlets and gates, partial breach, nested grids, Monte Carlo, animation and the run manifest. The QGIS
algorithms are exercised against a stand-in for `qgis.core`. Not testable without QGIS
and GDAL (the *Self-test* tool covers these inside your QGIS): the GDAL-side tools (VRT, gap filling, NLCD, benchmark and product reading, GeoTIFF
writing) and the real ND hazard plugin's interface; try those once on real data.

## References

- North Dakota Dam Safety Standards Policy REG_05.2026, ND Department of Water Resources.
- Froehlich, D.C. (2008). Embankment dam breach parameters and their uncertainties.
  *J. Hydraulic Engineering* 134(12).
- Froehlich, D.C. (1995). Peak outflow from breached embankment dam. *J. Water Resources
  Planning and Management* 121(1).
- MacDonald, T.C. & Langridge-Monopolis, J. (1984). Breaching characteristics of dam
  failures. *J. Hydraulic Engineering* 110(5). Best-fit peak Q = 1.154 (Vw Hw)^0.412.
- Von Thun, J.L. & Gillette, D.R. (1990). *Guidance on Breach Parameters.* Unpublished
  internal memorandum, U.S. Bureau of Reclamation, Denver, CO.
- Xu, Y. & Zhang, L.M. (2009). Breaching parameters for earth and rockfill dams.
  *J. Geotechnical and Geoenvironmental Engineering* 135(12), 1957-1970 (coefficients as
  tabulated in the HEC-RAS Hydraulic Reference Manual, "Estimating Breach Parameters").
- U.S. Bureau of Reclamation (1982). *Guidelines for Defining Inundation Areas Downstream
  from Bureau of Reclamation Dams.* Envelope relation Q = 19.1 Hw^1.85, an upper bound over
  the case data reported as a conservative ceiling, not a best fit.
- Froehlich, D.C. (2016). Peak outflow from breached embankment dams. Used (with the run's
  average breach width) as a component of the Azmi (2026) data-fusion peak.
- Zhong et al. (2020). Peak-outflow regression for earth and rockfill dam breaches. Used as
  a component of the Azmi (2026) data-fusion peak.
- Azmi (2026). Updated data-fusion estimate of peak breach outflow. *Natural Hazards*
  122:499, Table 5: Qp = 0.3048 Froehlich (2016) + 0.4804 Xu & Zhang (2009) + 0.1674 Zhong
  (2020).
- USDA NRCS Technical Release 60, *Earth Dams and Reservoirs*.
- Bates, P.D., Horritt, M.S., Fewtrell, T.J. (2010). A simple inertial formulation of the
  shallow water equations for efficient two-dimensional flood inundation modelling.
  *J. Hydrology* 387.
- Roberts, S. et al. ANUGA: open-source hydrodynamic modelling, Geoscience Australia /
  Australian National University.


### Keep ANUGA fine-resolution maxima (optional)

`ANUGA_KEEP_FINE_MAXIMA` / `Settings.anuga_keep_fine_maxima` defaults to **false**.
The Settings grid and Processing dialog expose it alongside the ANUGA mesh options.
After a successful run, `anuga/anuga_fine_maxima.npz` contains model-CRS `vertices`
(float64 Nx2), `triangles` (int64 Tx3), `max_depth_m`, `max_velocity_mps`,
`max_wse_m` (one value per triangle; dry WSE = NaN), and JSON `metadata` with CRS,
units and grid transform. These are the every-internal-step envelope, not SWW time
series and not interpolated coarse output. `anuga_max_depth_fine.tif` and
`anuga_max_velocity_fine.tif` are tiled float32 GeoTIFFs (metres, metres/second;
-9999 nodata outside mesh), sampled at cell centres at the fine elevation grid's
cell size and extent. If no fine elevation was used, they use the model grid.
GeoTIFFs are exported by the QGIS host (including Finish ANUGA after reattach);
the worker preserves the NPZ without needing GDAL in the ANUGA environment.

`ANUGA_KEEP_FINE_SUPPORT` / `Settings.anuga_keep_fine_support` also defaults to
**false** and only takes effect with maxima retention. It keeps the existing fine
elevation, checkpoints and partial NPZ; it does not turn checkpointing on.
Normal success cleanup and no SWW remain unchanged when retention is disabled.

Before saving, reserve uncompressed mesh + three float64 maxima + two float32
rasters, optionally the support-file sizes, plus 25% and 16 MiB overhead. Skip
retention with a warning if free disk minus that estimate is below **18 GiB**
(or free space cannot be read). The host rechecks before raster export and each
256x256 tile. Raster failures warn and retain the native NPZ and coarse results;
no hydraulic model is rerun. Retention decisions/warnings appear in the run report.
These options do not retroactively recover maxima from completed coarse-only runs.
