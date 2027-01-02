# DamSafety plugins: user guide

Start with **Your first dam** and **Which flood engine to pick**: together they cover an everyday run from an empty QGIS to a hazard class. The sections after them are reference, one topic each, most named after the change that added it (PR number and plugin version in the heading). The labels in quotes are the exact text in the code. For every change, see CHANGELOG.md.

The opening sections were rewritten on 2026-12-08 (Runner 3.150.0, Boann 13.5.0). Reference sections keep the version they were written for; where an older section and the opening sections disagree, the opening sections are current.

Brought up to date on 2026-12-12 for the versions on main that day: Runner 3.160.0, Boann 14.11.1 (in Core 1.21.0), Screening 0.79.0, Hazard 2.28.0, Hazard Lite 0.3.0, Setup 1.3.4 and Data 1.11.5. That pass changed *Culverts and bridges with Boann*, the rain row of *Which flood engine to pick*, the cell bands under *HEC-RAS: bands of small cells* (the defaults moved in Runner 3.137.0) and *Coordinate systems and units of the files*. It added six sections before *Offline runs use the Oct 29 offline pack*: *Breaklines for Boann*, *A storm on the model grid, with losses*, *HEC-RAS export: what changed since Runner 3.137.0*, *Breach equations and the weir coefficient*, *Culvert crossings and the "still blocked" check* and *Boann 14: what else changed*. Every name and default in them was read from the code on main; nothing was tried in a running QGIS (see the last section).

Brought up to date again on 2026-12-14 for Runner 3.167.0 and Boann 14.11.3 (Boann's version string is in DamSafety Core). These sections describe `main`. The latest published release, v2026.12.15, ships Runner 3.170.0, Core 1.24.0, Setup 1.6.0 and Boann 14.11.3, so an install from the plugin repository has the changes through Runner 3.170.0. `main` is ahead of that release by the Windows settings-lock retry (Runner 3.171.0) and the HEC-RAS run-driver fix. That pass covers every user-visible change from Runner 3.161.0 through 3.167.0 (3.164.0 changed only a by-hand validation job in CI, so it has no section here). It added, before *Offline runs use the Oct 29 offline pack*: *A fallback culvert cut and the road breakline*, *Why a domain edge was flagged*, *A domain edge with no terrain is a closed wall* and *LISFLOOD-FP FV2 and MWDG2 need a CUDA build*. It extended *HEC-RAS export: what changed since Runner 3.137.0* through 3.166.0 and added *HEC-RAS: a wider domain has to overlap the flood*. Names and defaults were read from the code on main at 105f5091. Nothing was tried in a running QGIS.

On 2026-12-14 the *Your first dam* path (*Start here…* with the offline pack, the dam wizard, a Boann run of DWR-2801 Absaraka, then *Classify…*) was walked in a running QGIS 3.34 on Linux, and Runner 3.168.0 changed what that walk found hard: steps 2 to 6 below are written for it.

## The windows

The pictures in this guide are made by `tools/guide_shots.py` from the real windows, on Linux, with the sample dam. Your windows have the same fields in the same places; the frame, fonts and buttons take your system's look.

**Dam suite home** (*Plugins → Dam safety → Dam suite home…*). Every dam folder of the Dams folder, how far each one is, and the next step the suite suggests. A new user starts here, with **Try the sample dam…**.

![Dam suite home with the sample dam in the Dams folder](img/guide/suite_home_sample.png)

**DamSafety Screening.** One county at a time: every intact dam screened and ranked High, Medium or Low.

![DamSafety Screening as it first opens](img/guide/screening_main.png)

**DamSafety Runner.** One dam: the breach flood modelled on the terrain. The strip at the top (Dam, Terrain, Model run, Products) shows what the dam folder has so far.

![The breach Runner as it first opens](img/guide/runner_empty.png)

The *Engines* line shows what this computer has. The pictures were made on a machine with neither LISFLOOD-FP nor ANUGA, so both are crossed out there.

**DamSafety Hazard.** The classification: the flood rasters of a dam folder against the structures, roads and lifelines below the dam.

![DamSafety Hazard on the sample dam's folder](img/guide/hazard_main.png)

## Your first dam

The everyday path for one dam. Menu items are under *Plugins → Dam safety*.

1. **Install.** DamSafety Core first, then Setup, Data, Runner and Hazard (README, *Installing*). Screening, PMP, Hazard Lite and Finder are optional. Boann, the default flood engine, comes with DamSafety Core: a release needs nothing else, and a checkout compiles Boann's CPU library on its first run (README, *First run*, step 3). LISFLOOD-FP, ANUGA and HEC-RAS are optional.
2. **Suite data folder.** *Start here…* (Setup) asks for the folder with the suite's layers: the offline pack, or a folder of your own layer files. The DWR dams layer is required; the others add detail (structures, roads, rail, lifelines). To build or refresh the pack, use DamSafety Data's *Build offline pack…*. To try the suite first, open *Dam suite home…* and click **Try the sample dam…**.
3. **Pick the dam.** *Run a dam…* opens the dam wizard: the dam (from the DWR list, or a point you give), the terrain (the wizard downloads or reuses a DEM) and the scenario (sunny day at the DWR max pool, or PMF). The **Terrain** page checks the DEM's elevation unit; if the raster records none, choose the unit there ([wizard setup](#setting-up-a-run-in-the-dam-wizard-and-crest-burn-runner-31980-835)). From Runner 3.191.0 the wizard fills the top of dam from the DWR inventory and converts it to NAVD88 (*Top of dam, culverts and breaklines from the offline pack*, below). The DWR dam line comes from the pack by itself (Runner 3.168.0; the dam's own line is matched by its DWR number, else the nearest within 500 m): the inflow side and the breach width come from it. No pack yet? *Start here…* offers **Try the sample dam…** and **Build an offline pack…**.
4. **Everyday run.** Keep the starting values: *Flood engine* = "Boann, fast" (ACC) on 4 m cells, Manning's n 0.05, inventory-matched culverts on and unmatched culvert guesses listed only (Runner 3.191.0; before that, unmatched guesses were cut by default). The wizard's **Flood engine and cell size** page starts with a first domain 4 mi long and 1 mi wide on each side of the flow path, an automatic duration, and crest burn on (Runner 3.198.0; [wizard setup](#setting-up-a-run-in-the-dam-wizard-and-crest-burn-runner-31980-835)). On a Mac with Apple silicon, and on a Windows PC with an Intel Arc, this runs on the GPU; elsewhere on every CPU core. The wizard's last page has **Run now**: the run goes to the background (the bar at the bottom of QGIS), the results are added to the map, styled, when it ends, and a message offers *Results panel* and *Classify…*. Tick *Open the full tool instead* for the options the wizard does not ask (structures, roads, DEM conditioning). The sample dam's quick first try stops at 6 h on purpose: its report says **QUICK TRY**, not FAIL, for the flood still spreading at the end.
5. **Check the run before the numbers.** Open `qa_inflow_map.png` in the dam folder: the inflow must sit below the dam, on the downstream side. A first warning that reads **"CHECK THE DAM POINT"** or **"CHECK THE INFLOW SIDE"** means fix the dam point or the dam line and run again (*Runner settings*, below). Then check the run report: the volume balance, and the depth along the domain edges (`edge_max_depth_ft`). When the domain grows, the run log and `run_report.md` name the rule that flagged the edge: deeper than the depth tolerance, over the outflow rule, or both (*Why a domain edge was flagged*). A flood still leaving at the edge needs a bigger domain. An edge that has run past the terrain is written as a closed wall and named in the log (*A domain edge with no terrain is a closed wall*).
6. **Classify.** *Classify…* (Hazard; or *Classify this run…* in the Runner window, which fills in the dam folder) reads the dam folder's `Depth (Max).tif`, `Velocity (Max).tif` and `Arrival Time.tif` against the structures, roads and lifelines and gives the REG_05.2026 Section 5.2 class with the ACER TM 11 charts. Open `Hazard_<dam id>.qgz` to look at each counted structure. From Hazard 2.31.0 and Hazard Lite 0.5.0, water under a bridge counts as flooding the road or railroad only when it rises above the deck or approach crown (*How-to: check roads and railroads at bridges*, below).
7. **Final run for a result you sign.** For an EAP map or a contested class, tick **"Final run (EAP): Boann FV1 on 4 m cells"** and run again, then classify the final run. FV1 is the engine every outside check of Boann measured; ACC is for screening and everyday runs. Use 2 m cells where the computer can hold them.
8. **Submit, review, record.** On the Hazard window's Classify tab, **"Make submittal package…"** gathers the last run's report, method record, result tables, EAP products and (optionally) the input data into one dated folder or zip with a SHA-256 manifest and a cover-letter template; nothing is recalculated. The reviewer runs **"Review a submittal package (checklist)"** (Processing, DamSafety Hazard) on that folder or zip: it checks every file against the manifest, checks the model chain and can reproduce the classification, and writes a checklist to fill in. **"Mark the classification reviewed"** then records the decision (Accepted, Accepted with comments, Returned), the reviewer and the package hash in the dam's `dam.json` and `QA/Review_Log.csv`. **"Dam portfolio dashboard (folder of dams)"** (or *Portfolio dashboard…* on the Hazard window) lists every dam of a Dams folder with its class, last run, open review items and suite status (screened, modelled, classified, reviewed).

A county or a list of dams goes through DamSafety Screening (*Screen a county…*) first: it ranks every dam High, Medium or Low on 10 m cells and hands the ones that need a full run to the Runner. Screening output is for prioritization only.

## Culverts and bridges with Boann

What each flood engine does with the culverts and bridges the Runner finds (the STRUCTURES layer, inventory-matched culverts and guessed road crossings). The middle column is the Runner's default; the right one is what `NDBREACH_BOANN_CULVERT_LINKS=all` adds (Runner 3.153.0; DG2 from 3.156.0, FV2 and sub-grid FV from 3.160.0):

| Engine | Culverts, default | Culverts, `NDBREACH_BOANN_CULVERT_LINKS=all` | Bridges |
|---|---|---|---|
| Boann, fast (ACC), and fast on a quadtree | **Culvert links**: water moves through the barrel by the FHWA HDS-5 inlet- and outlet-control equations; the road fill stays in the DEM and overtopping is the 2-D flow's | the same | Opening cut into the DEM |
| Boann, shock-capturing (FV1), and shock-capturing on a quadtree | Cut into the DEM, or left out (*Culvert guesses* options) | Culvert links | Opening cut into the DEM |
| Boann DG2, FV2 and sub-grid FV | Cut into the DEM, or left out | Culvert links | Opening cut into the DEM |
| Boann, sub-grid local inertial (NIT) | Cut into the DEM, or left out | Cut into the DEM, or left out (the Runner never hands NIT links) | Opening cut into the DEM |
| LISFLOOD-FP | Cut into the DEM, or left out | the same | Opening cut into the DEM |
| ANUGA | ANUGA culvert operators | the same | ANUGA bridge operators, or a cut |

`NDBREACH_BOANN_CULVERT_LINKS=0` makes a Boann ACC run cut its culverts instead of linking them; unset or `1` keeps the links on ACC. Only the word `all` turns them on for the other engines in the table. The *Culvert guesses* settings (cut matched or unmatched guesses, the matching distance, crossing points) apply to every engine; see *Culvert matching* below.

Boann itself (its command line and case files, in DamSafety Core) goes further than the Runner does. It models culverts (`culvertfile`) on ACC, NIT and FV1, DG2 (Boann 14.4.0), FV2 (14.10.0), sub-grid FV (14.11.0) and the quadtree engines; bridges (`bridgefile`: pressure, orifice and deck overtopping from the upstream energy level, checked against HEC-RAS within about 1 cm in pressure flow) on the same list; and weirs, roads, gates and pumps (`structurefile`) on ACC, NIT, FV1 (14.3.0), DG2 (14.9.0), FV2 (14.10.0) and sub-grid FV (14.11.0). It also models culvert blockage (reduced area or energy loss). The Runner does not hand bridges or `structurefile` to Boann: in a Runner run every engine cuts bridges, and Runner 3.160.0 still does not write weirs, roads, gates or pumps. Road and rail crests do reach Boann through breaklines (see *Breaklines for Boann*).

## Standard work-folder layout (#18)
The Screening window, run_chain, the 7b hand-off and Setup's Dams-folder picker all create the same empty folders:

```
<work>/2_terrain 3_stage_storage 5_hydrographs 6_triage_envelopes 7_simulations
       9_sensitivity 10_reports 11_benchmark _downloads _logs Dams/ README.txt _layout.json
```
- Tool outputs go into fixed files, for example `1_dams.gpkg`, `3_dams_storage.gpkg`, `7b_runner_results.gpkg` and `8_hazard.gpkg`.
- Tool 7b writes dam folders into `<work>/Dams`.
- Creating the layout never deletes, moves or overwrites anything. It creates nothing inside `Dams/`, because every folder there is read as a dam.
- It refuses to run inside ND_Dam_Suite_Pack, a Hazard reproduction folder, a single dam's folder, a drive root or the home folder.
- An empty step folder doesn't count as a finished step.

## Runner settings
- **DEM resampling onto the model grid** (`DEM_RESAMPLE`): "Automatic" uses the `NDBREACH_DEM_RESAMPLE` environment variable, or **average** if that isn't set. An explicit setting wins over the environment variable. The method used is written to `run_manifest.json`.
- **QA maps** (`QA_MAPS`, "QA maps written into the dam folder"): "Off", "Inflow map only", or "Inflow map and depth map" (the default). On the command line, use `qa_maps: off | inflow | inflow+depth`. Check `qa_inflow_map.png` after every run to see where the inflow point landed relative to the dam.
- **Inflow point (#14):** the lowest qualifying cell within the usual radius. The QA inflow map shows the point, the search radius and the inflow elevation against the top of dam.
- **Inflow side check (#84, Runner 3.10.18+):** the inflow point is always picked on the downstream side of the dam. Check `inflow_point.side_check` in `run_report.json`. If the trace from the inflow runs back over the dam point, or the inflow is behind the dam or on the upstream side of the crest, the first warning reads **"CHECK THE DAM POINT"**. Fix the dam point or give the dam line before trusting the run.
- **Downstream side of a dam line (Runner 3.20.12+):** with a dam line (DAM_LINES, dam.json or CREST_LINE), the side whose hydro-flattened water lies 0-0.75 x the dam height below the top of dam against the line is the reservoir, and the inflow goes on the other side. With no such water, the side comes from the pool and the ground as before. If the inflow still lands on flat water touching the line on its own side (within 1.5 x the dam height below the top), the Runner tries the other side. If it moves the inflow there, a warning says so. If it can't tell, or the water and the pool disagree (a dry reservoir with a pond below the dam: the run keeps the pool's side), the first warning reads **"CHECK THE INFLOW SIDE"**. The same warning comes first when the flat water decides the side against the older pool or ground rule: the run uses the water's side and the warning names both readings, so look at `qa_inflow_map.png` to confirm. See `inflow_point.side_how` and `inflow_point.water_check` in `run_report.json`.
- **Road-fill warning (#84):** if a road from the receptor road layer is within 30 m of the dam point and no DWR dam line (`DAM_LINES`) was given, the Runner warns that the embankment in the DEM may be the road's fill (`dam_point_checks` in `run_report.json`).
- **Peak depth x velocity (Boann, off unless asked):** Boann writes `<root>.maxDV`, the largest depth times speed in each cell at one moment (m2/s). The depth is the total water depth, not the depth above the arrival depth, and the value is not shifted by the breach-initiation time. With **Write peak depth x velocity raster** on (`WRITE_PEAK_DV`, or `model.write_peak_dv` on the command line) a Boann run also writes `D x V (Max).tif` in ft2/s next to the other final rasters. It is off by default, so a run that does not ask for it writes no such file, and turning it on does not change the flood. Other engines do not write `.maxDV`; asking for the raster then writes nothing and the log says so. A resume of a run from before the file existed does the same. A near-dam refine does not write it. The classification still uses peak depth times peak speed.

## Which flood engine to pick (Runner 3.150.0, Boann 13.5.0; rain row and capabilities checked again for Runner 3.160.0, Boann 14.11.1; LISFLOOD-FP row for Runner 3.165.0)

The Runner's **Flood engine** list (`FLOOD_ENGINE`; `model.lisflood_exe` on the command line) offers LISFLOOD-FP and Boann's solvers. They answer different questions. This is the order we use, from the benchmark and field-dam checks to date (Lake Delhi 2010, Absaraka, Soukup, the EA 2D tests, Toce, Thacker; HEC-RAS, LISFLOOD-FP 8.3, TRITON and BASEMENT cross-checks).

| Job | Engine | Cell | Why |
|---|---|---|---|
| **EAP map, a contested or final class** | Boann, shock-capturing (FV1) | 2 m; 4 m in a steep winding valley | Full shallow-water equations: fronts, hydraulic jumps and steep reaches are right. The reference for every other choice (Soukup: 4 m matches the 2 m run in a fifteenth of the time). |
| **Everyday dam-break screen** | Boann, sub-grid local inertial (NIT) | 8-30 m coarse cells over a 2 m DEM | Keeps the fine terrain inside each coarse cell; close to a plain 2 m run at a fraction of the time. Like ACC, it can read several times too deep where the water is over 10 m deep in a steep valley. |
| **Quick look, flat valleys** | Boann, fast (ACC) | 4-10 m | Fastest. Local inertial: it leaves out part of the momentum, so it arrives early in steep narrow ravines and overshoots on very fast flow; water over 10 m deep in a steep valley, or from a sudden failure, can read several times too deep. Screening only; confirm with FV1 before a class rests on it. |
| **Sharpest fronts, research** | Advanced: discontinuous Galerkin (DG2) | 2-4 m | Best front timing in the lab benchmarks (Toce peak depths within 1-3 cm at all 9 gauges). Slower than FV1. |
| **Rain on the grid (storm, PMP on the basin)** | Boann, fast (ACC) to screen; FV1 to confirm | as above | ACC, NIT, FV1, FV2 (Boann 14.10.0) and DG2 (14.8.0) take rain; sub-grid FV refuses it. Rainfall losses run on all of those and on the two quadtree engines, but ponded-water soak-in (run-on) not on the quadtree. Every one of them keeps rain that falls on a deep reservoir or lake (FV1, FV2, DG2 and quadtree FV1 from Boann 16.0.0). See *A storm on the model grid, with losses*. |
| **Matching an existing LISFLOOD-FP model** | LISFLOOD-FP | as that model | Same program and deck. Needs the patched `lisflood` executable. FV2 and MWDG2 in that solver list need a CUDA build (Runner 3.165.0); see *LISFLOOD-FP FV2 and MWDG2 need a CUDA build*. |
| **Large domains with small detail** | Advanced: Boann on a quadtree (fast or shock-capturing) | fine cells only where the ground needs them | Fine cells along channels, roads and the breach, coarse cells on flat ground. The breach can sit inside the terrain on the quadtree (Boann 13.6.0). |
| **Not for production** | Advanced: FV2 (MUSCL), sub-grid finite volume | | Research solvers. Sub-grid FV can over-pond narrow channels. |

**Starting values.** The Runner starts at "Boann, fast" on 4 m cells; the **Final run (EAP)** switch runs FV1 on 4 m cells (or the model cell when that is finer). Screening runs Boann fast on 10 m cells. The same three presets are `boann init --preset everyday|final|screen` on Boann's own command line.

**Retired:** *Boann, sub-grid channels* (SGC) was retired in Boann 8.8.0. It keeps its place in the list so saved models do not shift, but choosing it stops with a pointer to sub-grid local inertial.

**Recommended (auto)** picks an engine for the computer the run is on, not for the job. Choose from the table when the class matters.

**Which computer part runs it.** Every Boann solver runs on any CPU. On a Mac with Apple silicon the Metal GPU is used and is the fastest everywhere. On an Intel Mac with an AMD Radeon, the CPU is faster for ACC and NIT, and the Radeon GPU is faster for FV1, FV2 and DG2 (a 24 h Soukup run at 4 m: ACC 108 min on the CPU against 261 on the GPU; FV1 360 against 258). On Windows with an Intel Arc, ACC, FV1, FV2, DG2 and sub-grid FV run on the Arc by themselves (from Boann 14.19.0); NIT and the quadtree solvers run on the CPU, as do all solvers on a PC without an Arc. If the Arc cannot start or cannot hold the grid, the run goes to the CPU and the log says so. Any other OpenCL GPU has to be asked for (`DAMSAFETY_MF_BACKEND=opencl`, or `--backend opencl` on the Boann command line).

**To choose the device**, set the environment variable `DAMSAFETY_MF_BACKEND` before starting QGIS. `cpu` runs every solver on the CPU. ACC then computes in double precision (float64); on a GPU it computes in single precision (float32). FV1, FV2, DG2 and sub-grid FV are float32 on both, so the Final run (EAP) keeps its precision, unless you choose another (next paragraph). `cpu32` is for ACC and quadtree ACC only: it repeats a float32 run of theirs without a GPU; the other solvers take it as `cpu`. The run report's **Boann ran on** row says which device was used. GPU and CPU peak depths agreed within 2 mm on the ordinary ACC breach decks tried and within 8 mm on FV2 and DG2. A sudden dam break on ACC differed by up to 2 cm, and a real 14 h ACC run by up to 0.1 m in a few cells (95 % of its cells within 1 mm). An ACC run that rings at a wet-dry front can differ by more than 0.1 m in a few cells, so repeat such a run with FV1.

**To choose the precision** (Runner 3.189.0), use **Boann precision** among the run tool's advanced parameters, `model.boann_precision` in a command-line config, or the environment variable `DAMSAFETY_MF_PRECISION` (`single` or `double`), which Screening follows too. The run's own setting wins over the variable. Leave it on **Automatic** for ordinary work: it is what each solver always ran in (double for ACC, quadtree ACC and NIT on the CPU, single for everything else).
- **Single** (float32) is right for most flood maps.
- **Double** (float64) is for a small inflow into deep water, for a volume balance that must close, and for checking whether a result depends on rounding: run the case both ways and compare.
- **Cost of double.** About nothing on the CPU. On an Intel Arc, on a 1.1 million cell case: ACC took 1.25 times as long, FV1 1.7, FV2 3.6 and DG2 3.7. It also takes about twice the memory.
- An Apple GPU has no double, so a double run goes to the CPU there; with `DAMSAFETY_MF_BACKEND=metal` it stops with a message.
- The run report's **Boann ran on** row names the precision used. A run in another precision starts over instead of resuming, and Screening's step 7 says when a stored flood was made in the other one.
- **Estimate the run time for one dam** and `ndbreach estimate` time their test flood in the precision you chose (Runner 3.189.2). Before, the estimate for a double run could be too low. The wizard does not ask for a precision, so its estimate is for Automatic or `DAMSAFETY_MF_PRECISION`.

**Manning's n.** Use the default (0.05) or a land-cover grid. Do not raise n to slow a front that looks too fast: on Toce a higher n moved the wrong things. Use FV1 instead.

## Grid size (CELL) on flat plains (Runner 3.14.7)
**What it does.** Before a run the Runner looks at a coarse DEM window about 4 km across centred on the dam (`SAMPLE_HALF_M` = 2000 m). The ground counts as a **flat section-road plain** (`flat_section_plain`) when both hold:
- relief (95th minus 5th percentile elevation) is **25 m or less**, and
- mean slope is **1% or less**.

**What you see.**
- The default cell stays **10 m** (it already was).
- On a flat plain, a cell **coarser than 10 m** gets a **WARNING before the run starts**: coarse cells average road embankments and ditches away and over-predict the flooded area.
- **5 m** is offered in the Advanced tab hint and the CELL tooltip as the finer, slower choice.
- The check **never changes your cell**. It only warns. The result is written to `run_report.json["terrain_grid"]`.

**Why.** On DWR-2801 (Absaraka), the flooded area against DSS-WISE (≥0.5 ft) scored CSI 0.36 / 0.43 / 0.57 at 20 / 10 / 5 m. Absaraka measures 21.2 m relief and 0.94% slope, so a 20 or 30 m cell now warns.

**Limits.** No section-road check yet: relief and slope only. Absaraka's slope sits close to the 1% limit.

## Arrival depth: 0.1 ft by default (#131; Runner 3.10.53, Hazard 2.18.52)
**What it is.** The arrival depth is how deep the water has to get at a spot before the Runner says the flood has "arrived" there. The arrival time in `Arrival Time.tif` is the first time the depth goes above it, in hours after the breach starts. Since Runner 3.10.53 the default is **0.1 ft**. Before, it was **1 ft**.

**Why it changed.** At 1 ft, any place where the flood stayed shallower than 1 ft got no arrival time at all. Most of the flooded houses in the DWR-2801 sample (9 of 10, 0.07-0.65 ft deep) had a blank arrival time. ND Dam Safety Standards 5.4(c) asks for an arrival time at each critical feature, and Section 5.2.2 counts a house flooded "to any degree". 0.1 ft is the same "any depth" the hazard tools already use, so now every flooded house gets an arrival time.

**What the arrival depth controls in the Runner.** It is more than the arrival map. The same number is used for:
- **Arrival times:** `Arrival Time.tif` and the arrival lines and zones (`Arrival Zones.geojson`, the EAP preview), and `latest_arrival_hr` in `run_report.json`.
- **"Flooded" in the run summary:** `flooded_acres_over_arrival_depth`, `receptors_flooded` (structures, road and rail flooded), the velocity at flooded structures, roads and rail, the per-pass flood extent, and `Flood Extent.geojson`.
- **The in-run LISFLOOD-FP vs ANUGA comparison** in `run_report.json` (`comparison`: areas and the fit index F) is counted at this depth.
- **The run's clock.** When the run length is automatic, the Runner runs LISFLOOD-FP again 1.5 times longer only while the flood is still spreading by area (Runner 3.20.9). "Still spreading" means the ground first flooded (to the arrival depth) in the last 10% of the run is at least 1% of the flooded area and at least 0.25 ac, or at least 25 ac whatever its share; from the second pass on, the flooded area must also have grown by at least 1% (or 25 ac) since the previous pass. Pond and lake cells wet at the start are not counted. The clock is extended at most 4 times (1.5^4 = 5.1 times the first clock); a run that is still spreading then warns and keeps the last clock. Before 3.20.9 one late cell was enough and there was no limit, so a thin sheet creeping over flat ground could stretch the clock run after run (DWR-4031: 9 runs, latest arrival 93.7 h).
- **Latest arrival when the clock was cut.** When the last pass ended still spreading, or at the clock-extension limit, the wall-clock budget or a fixed run length, `latest_arrival_hr` is a lower bound: `run_report.json` then has `latest_arrival_lower_bound: true` and `latest_arrival_note`, and the report says so.
- It is part of the run key, so a 0.1 ft run never resumes an older 1 ft checkpoint.

**What it does not change.** Depth, velocity and water surface are worked out the same way. The 1 ft edge tolerance (`EDGE_TOL_FT`), which decides when the model area grows, is unchanged. The fixed-depth areas `flooded_acres_ge_0_1ft`, `flooded_acres_ge_1ft` and `flooded_acres_ge_2ft` don't depend on it. Neither do the ND hazard class or the ACER TM 11 class: Hazard and the Runner's ND hazard tool decide "flooded" with their own 0.1 ft "any depth", not with the arrival depth.

**Where to set it.**
- *Run breach model for one dam* (also *Run breach models for a layer of dams (batch)* and *Cascade failure of dams in a chain*): **"Arrival depth (ft): arrival time is when the depth first exceeds this; also the depth counted as flooded in the run summary …"** (`ARRIVAL_FT`).
- *Import HEC-RAS 2D results as rasters*: "Arrival depth (ft; …)" (`ARRIVAL_FT`), default 0.1.
- *Flood polygons and EAP map from a dam's rasters*: "Flood extent and arrival zones: depth at least (ft; …)" (`ARRIVAL_FT`), default 0.1.
- Command line (`ndbreach_cli.py`): `arrival_depth_ft` in the run configuration. The template now has 0.1.
- The value a run used is in `run_report.json` under `settings` → `arrival_depth_ft`. Check it before you compare two runs.
- To get the old behaviour, set it to 1. Hazard's own HEC-RAS import ("Arrival depth (ft)") and the Screening tools already used 0.1 ft and are unchanged.

**What Hazard does with it (Hazard 2.18.52).** Hazard doesn't set an arrival depth for Runner results. It reads the arrival raster the Runner wrote. It uses the arrival time for:
- `First_Arrival_hr` in the structures, roads and rail tables, the notification list and the map book;
- the EAP arrival bands and contours;
- the loss-of-life estimate (Graham), where a blank arrival time counts as "no warning";
- the evacuation timing, where a deep-enough road with no arrival time counts as closed from the start.

When a flooded structure still has no arrival time, its Notes now say why: the arrival raster has no value at its wet cells, and the Runner's default was 1 ft before Runner 3.10.53, so re-run an older result.

**Comparing with older runs.** Every Runner result made before Runner 3.10.53 (main before 732f597) used 1 ft, unless someone set it. After a re-run at 0.1 ft, expect:
- arrival times at places that had none (water 0.1-1 ft deep), and earlier arrival times everywhere else, because the water reaches 0.1 ft before it reaches 1 ft;
- a later `latest_arrival_hr`, and a different median arrival;
- a bigger `flooded_acres_over_arrival_depth` (it now equals the ≥0.1 ft area), more `receptors_flooded`, and different velocities at receptors;
- in Hazard, filled-in `First_Arrival_hr` values, different loss-of-life estimates (shallow houses that had "no warning" now get a warning time; deep houses get less warning) and earlier road closures in the evacuation timing.

Compare like with like. Use the fixed-depth areas (`flooded_acres_ge_0_1ft`, `_ge_1ft`, `_ge_2ft`), max depth and the hazard class across the change. Don't compare arrival times, `flooded_acres_over_arrival_depth`, receptor counts or the in-run fit index between a 1 ft run and a 0.1 ft run. Re-classifying an old result with the new Hazard doesn't fill in its arrival times: you need a Runner re-run for that. RESULTS_LOG.md lists which logged baselines came before the change.

## Settings saves (#12)
Several windows can share one settings file safely. A window that opens without changing anything doesn't rewrite the file. If a save reports that the file can't be read, fix or restore it from `<name>.bak` (or use "Save as" to replace it on purpose) instead of deleting it. A leftover `<name>.lock` from a crashed QGIS clears itself after 30 s.

## Which water body tool 3 takes as the reservoir
Tool 3 takes the mapped water body nearest the dam point, with two exceptions. One that covers no terrain cell (narrower than a cell) is passed over. So is a pond at the foot of the dam, when a higher water body lies behind the dam: the pond's level is less than a quarter of the dam height above the lowest ground near the dam, water half the dam height deep would run off the terrain from it, that water covers all the low ground near the dam, and water from the higher one is held behind the dam, near it. Each time the log and `stor_notes` say "passed over ..."; for a pond at the foot of the dam they also give both pool levels.

When tool 3 cannot tell (a low or dry reservoir, no known dam height, no other water body), it keeps the nearest one and, where that is in doubt, warns "check the reservoir". Look at that dam on the map. When no water body covers a terrain cell, the inventory curve is used, with low confidence; a dam with no inventory storage or no height is reported as failed. When the nearest one has only no-data under it, the dam is reported as failed: mend its terrain and run tool 3 again.

## Shallow-basin storage guard (#13)
If tool 3 warns that a basin is shallow (bed-to-crest depth under 0.5 × dam height), the mapped water body isn't the reservoir, and the inventory curve (storage ∝ depth²) is used instead. For such a dam tool 7b sends the DWR inventory's maximum-pool area (`inv_maxa_m2`, DWR `max_pool_area`) as the Runner's AREA_AC when the inventory has one (Screening 0.17.46; also when no curve folder is given, 0.17.49), else it withholds AREA_AC. The hand-off notes (`rn_inputs`, `rn_area_src`) record which area was sent, or why none was. (Screening 0.19.3, audit M24: tool 7b measures the curve's freeboard **plus** tool 3's estimated below-pool depth against 0.5 × dam height, so a wet dam with a small freeboard but a deep basin now sends the stage-storage curve area — and its lower routed peak — instead of falling back to storage ∝ depth². A curve kept only by that below-pool depth still defers to the DWR-recorded maximum-pool area, and a curve area implying a storage-area exponent above the Runner's cap of 6 is not sent.)

## How-to: force undetermined dams through tool 7b
In tool 7b, the "Dams to send" (`WHICH`) parameter has these options:
0. "High and Medium from tool 8 (hz_class), dams with no class ... and dams whose class rests on matched traffic counts (hz_aadt_review)" (the default; unknown-like classes are included as no class; a dam tool 8 rates Low only because a road without AADT took a matched traffic count is sent too, Screening 0.58.0)
1. "High only (hz_class)"
2. "Borderline (hz_border = yes), class changed vs the existing class (hz_vs_existing) or class resting on matched traffic counts (hz_aadt_review)"
3. **"All dams"**: sends every dam and doesn't need tool-8 fields.
4. **"Selected features only"**: select the dams on the map first. This needs the dams to be a map layer, not a file path, and fails if nothing is selected.
5. "High, Medium, Low and unknown (all classified dams)": skips any other text, such as "Excluded".

To push dams with an "Undetermined" or "Unknown" class through, either use option 0 or 5, which treat those values as no class, or select them and use "Selected features only". If the dams layer has no `hz_class` field, options 0, 1, 2 and 5 stop with "Choose 'All dams' or 'Selected features only'."

## How-to: point the Runner at a screener run's dams
Tool 7b writes one folder per dam into `<screening work folder>/Dams`. In the Runner, set **"Dams folder"** (`DAMS_FOLDER`, "Dams folder (each dam gets a folder named after its ID)") to that same `Dams` folder. Use the folder itself, not the work folder above it and not a single dam's folder. The suite home window ("Dams folder:") lists each dam's state from `dam.json`.

## How-to: offline pack (Hazard)
On the Hazard window's data tab, the offline section has a **"Pack:"** field. Use "Browse..." to pick a pack, or "Clear" to remove it; the "Status:" line describes the pack. Build a format-1 pack once on a computer that's online, either with "Build offline pack..." or by running `build_nd_pack.py`, or use a format-2 pack folder built by the nd Data Updater (see the next section). The setting belongs to the computer, not the project, and is stored in QGIS3.ini under `[ND_Dam_Hazard_Helper] offline_pack`. Never write into ND_Dam_Suite_Pack or into the pack folders.

## Offline pack formats and the pack check (Hazard 2.18.60, Runner 3.10.77, Screening 0.17.45, damsuite 1.17.5; #171)
Packs are optional: every plugin downloads what it needs when there is no pack. A pack only lets a run work without the internet, or faster.

**The two formats**
- **Format 1** is one SQLite database: `nd_offline_pack.sqlite`, a `.zip` of it, or the folder it was unpacked into. The DWR builder (`build_nd_pack.py`, "Build offline pack...") makes it. Example: `DamSafety_Pack_20261014` (21 layers).
- **Format 2** is a folder with one GeoPackage per layer, plus `manifest.json` and `LAYERS.txt`. Its `manifest.json` says `"format": "nd-dam-hazard-offline-pack"` with `"layout": "gpkg"` or `"format_version": 2`. The nd Data Updater makes it. Examples: `nd_Pack_20261014` (34 layers) and `ND_Dam_Suite_Pack` (32 layers).

**Which plugin reads which**

| Plugin | Format 1 | Format 2 |
|---|---|---|
| DWR Hazard 2.18.60 and later | Yes (Offline pack box) | **Yes (Offline pack box), new in 2.18.60.** A format-2 folder also still works as the "Data folder". |
| DWR Hazard 2.18.59 and earlier | Yes | Not as a pack. Use the folder as the "Data folder" instead. |
| DWR Screening 0.17.45 | Yes (found in the suite folder on the Inputs tab) | Yes (the suite folder on the Inputs tab) |
| DWR Runner 3.10.77 | Not checked | Searches the suite pack folder for the water-body mask; only the water-body layers are checked |

Hazard reads a format-2 pack under the same layer names as a format-1 pack, so classifications don't change because of the format. For `NHD_flowlines` and `NHD_waterbodies`, a newer pack's `3DHP_*` layers are used too. The structure data still differs between the plugin sets: DWR Screening counts NSI points, while the nd plugins use USA_Structures footprints.

**How-to: point Hazard at a folder pack (format 2)**
1. Open the Hazard window's data tab and go to the offline section ("7. Offline data pack").
2. Click "Browse..." next to **"Pack:"** and pick the pack's `manifest.json` (the file filter now lists it). Hazard puts the pack *folder* in the box. You can also type or paste the folder path and press Enter.
3. Read the "Status:" line. A healthy pack shows no `CHECK:` text, and nothing appears in the QGIS message bar.
4. Tick "Offline only" if this computer has no internet.

Shortcut: when you choose a suite data folder that holds a format-2 pack (for example ND_Dam_Suite_Pack) and the Offline pack box is **empty**, Hazard fills the box with that folder too. If a different pack is already in the box, Hazard keeps it and only logs "Suite data folder ... kept as the Data folder; the offline pack stays ...".

With the Offline pack box empty, Hazard's automatic pack search uses a format-1 pack (`nd_offline_pack.sqlite` or `.zip`) first. With none, it uses a format-2 pack folder such as `ND_Dam_Suite_Pack` only when it finds exactly **one** (in the suite folder or the suite data folder). When it finds two or more it uses none and the log names them: point the box at the one you want.

Because the evaluation signature now includes a format-2 pack's `manifest.json`, an updated pack counts as a new evaluation.

**The pack check: what it does**
Every time a pack is used, the shared `damsuite/packcheck.py` compares the pack with its `manifest.json`. It only reads (each GeoPackage is opened read-only). For each layer it checks that:
- the file is there and the GeoPackage opens with the expected table;
- the feature count matches (full check only);
- the field names and types match;
- the geometry type matches;
- the CRS matches. `manifest.json` has no CRS key, so vector layers are expected in EPSG:4326, which is what `LAYERS.txt` promises.

A format-1 pack gets a lighter check: each usable data set has its table and, in the full check, the right number of rows, and `manifest.json` lists nothing the `.sqlite` lacks. Format 1 has no per-layer fields, geometry type or CRS to compare. A zipped pack is checked once it's unpacked.

When and where you see it:
- **Hazard, when you choose a pack:** a quick check (no feature counts). Problems go to the QGIS log and the message bar ("Offline data pack"), and `CHECK:` is added to the "Status:" line.
- **Hazard, at run time:** a full check, written to the run log (and so to the report's run log) on `>>>` lines.
- **Hazard, Check inputs:** for a format-2 folder, the offline pack row turns into a WARNING when the check finds a problem (the same `CHECK:` text as the Status line).
- **Screening, Preflight:** a new row, **"Offline pack vs manifest.json"**, OK or WARN. A warning lists up to six problems, then "(+N more)".
- **Runner:** when no water-body file is used and the suite pack's `manifest.json` lists a water-body layer that is missing or unreadable, the run log says so in a "Water-body mask: offline pack ..." line instead of leaving the mask out silently.
- The suite's per-dam data step (`damsuite` `damdata`) also writes the check lines into its log.

On the real packs on this box, every pack checked OK: ND_Dam_Suite_Pack (format 2, 32 layers, `NHD_waterbodies` present), nd_Pack_20261014 (format 2, 34 layers) and DamSafety_Pack_20261014 (format 1, 21 layers).

**Reading the messages**
The first line is a summary, for example:
- `Offline pack check (nd_Pack_20261014, format 2, 34 layer(s), built ...): OK - every layer matches manifest.json` means nothing to do.
- `..., quick check: no counts)` means the quick check ran (feature counts are left for the run).
- `...: REQUIRED layer(s) missing: NSI_structures; missing: X; not as in manifest.json: Y` lists the problem layers by kind.

Each problem then gets one line, `ERROR: <layer>: ...`, `WARNING: <layer>: ...` or `note: <layer>: ...`.

| Message (after the layer name) | What it means | What to do |
|---|---|---|
| `file hydro/X.gpkg not found` or `manifest.json gives no file` | The manifest lists the layer, but its file is gone. This is how the missing `NHD_waterbodies.gpkg` showed up in October 2026. | Rebuild or update the pack with the tool that made it (the nd Data Updater for format 2, "Build offline pack..." for format 1), or choose another pack. Without "Offline only", the plugins download that layer instead. Don't copy files into ND_Dam_Suite_Pack yourself; ask first. |
| `...: <table error>` (the file opens but the table is missing) or `cannot be read: ...` | The file is damaged, partly copied or still being written. | Wait for any copy or sync to finish, then repeat. If it persists, rebuild that layer or the pack. |
| `N feature(s) in the file, M in manifest.json` (or `listed`) | The layer was cut short or replaced after the manifest was written. | Usually a partial copy or an interrupted update. Rebuild or update the pack. |
| Field list differences | The columns are not the ones the manifest names, for example from an older or newer builder. | Rebuild the pack with the current builder. Results may lack the attribute until then. |
| `geometry A in the file, B in manifest.json` or `not a raster` / `not a vector layer` | The wrong kind of layer is under that name. | Rebuild or replace the layer. |
| `CRS A in the file, B expected` | The layer is not in EPSG:4326 (or the CRS the manifest gives). | Rebuild the layer. Don't reproject it inside the pack folder. |
| `required, and not in the pack` / `manifest.json does not list it` / `not usable (status ...)` (ERROR) | A layer Hazard can't classify without is missing: one of the three structure layers **`NSI_structures`**, **`USA_Structures`** and **`NDGISHUB_address_points`** (Hazard 2.28.0). | See "Required layers" below. |
| `note: ... status '...' (not in the pack, downloaded instead)`, `partial in manifest.json`, `left out of the pack: ...` | The builder could not finish that layer, or left it out on purpose. | Nothing to do: the plugins download it. Offline only, that layer is unavailable or partial. |
| `note: ... is not in manifest.json (not used)` | An extra GeoPackage sits in the folder. | Nothing to do; it's ignored. |
| `note: a zipped format-... pack: ... checked once it is unpacked` | A `.zip` was chosen. | Nothing to do. |

The Screening preflight row says the same thing: "The layers named are missing or not what the manifest says: rebuild or update the offline pack, or pick those layers under Override inputs on the Run tab." (Screening 0.20.4; before it said "on the Inputs tab".)

**Required layers**
- Since Hazard 2.28.0 the three structure layers are required: `NSI_structures` (the structure inventory), `USA_Structures` (the FEMA building outlines) and `NDGISHUB_address_points` (the ND GIS Hub address points). The pack builder writes all three. Every other layer is optional: when it is missing it is downloaded, or with Offline only it is left out. (Before 2.28.0 only `NSI_structures` was required.)
- **"Offline only" ticked:** the run stops with a clear error, for example "The classification (offline only) needs layer(s) missing from the offline data pack <path>: USA_Structures (...). Rebuild or repair the pack (Update offline pack), or choose another pack." The message bar shows it as critical when you choose the pack.
- **Online:** the run continues, logs ">>> WARNING: required layer(s) USA_Structures missing from the offline data pack - downloaded from the service instead", and downloads it. *(Pending decision: whether a missing required layer should also stop an online run.)*

## Spillway adequacy tool (#23, #27)
"Spillway adequacy (pass the Inflow Design Flood?)" is in the Runner's Processing tools. It needs:
- `INFLOWS`: a folder of hydrograph CSVs, such as an nd_pmp output folder or its `hydrographs/` folder. Columns are read by header name (`time_hr`, `flow_cfs`), and plain 2-column files also work.
- `HAZARD`: the hazard class.
- `TOP_FT`: the post-settlement top of dam, not counting the roadway.
- `SPILLWAY_CSV`: the spillway rating (elevation in ft, discharge in cfs).

Optional inputs:
- `CREST_LENGTH`.
- `START_FT`: the starting pool. If empty, it's the crest of the spillway rating.
- `STAGE_STORAGE_CSV`, or a power law built from `STORAGE_TOP`, `AREA_TOP` and `HEIGHT_FT`.
- `WIND_FT`.
- Advanced: `FREEBOARD_FT`, `OUTLETS` and `SPILLWAY_GATE`.
- `BISECT`: finds the largest multiple of each inflow that still passes, up to 2×.

How it works:
- Each storm is routed with **no breach**.
- A storm passes when the peak pool stays at or below the top of dam minus the residual freeboard. That freeboard is max(1 ft, wind) for high and medium hazard, 3 ft for low hazard, or the override if you set one.
- Outputs are `adequacy.csv`, `adequacy.md` (the verdict, the governing storm, and notes on the Table 6.1 IDF, §6.4 IDA and the 24-hr 500-yr storm) and `governing_pool.png`.
- The tool doesn't use the Runner's breach "failed" flag. Note that the main Runner's default peak-pool trigger assumes the dam breaches.

## Tool 7b: engine and culverts (#22, #38; Screening 0.17.22+)
- **"Runner models"** (`ENGINE`):
  - "LISFLOOD-FP only (Runner default; culverts / bridges not modelled)" (the default)
  - "LISFLOOD-FP for the extent, then ANUGA (final results from ANUGA; = the Runner's 'force ANUGA')"
- `FORCE_ANUGA`: since #38 it is hidden and folded into the engine choice. An old `FORCE_ANUGA = True` (from saved settings, models or history) selects "LISFLOOD-FP then ANUGA".
- **"Runner: near-dam refine with the FV1 solver"** (`REFINE_NEAR`, default off).
- **"Culverts and bridges for the Runner (lines, upstream end first; used by ANUGA)"** (`CULVERTS`, optional): pick the layer in the window's Inputs. Optional field parameters (`C_KIND` ... `C_NAME`) name its kind, width, height, barrels, shape and name fields. If a field is left empty, the Runner matches its own synonyms.
- In Screening, these are on its tab of the suite settings window (Plugins > Dam safety > Suite settings…) as runner_tier, runner_force_anuga and runner_refine, and they're saved in the settings file.

## Culvert matching (#30, merged 10:34Z)
Labels below are from main (checked at 18ae1f5). These are advanced Runner parameters:
Defaults below are for Runner 3.191.0 and later.
- **`CULVERT_INVENTORY`:** "Culvert guesses: inventory GeoPackages that size them, separated by ;; (NDDOT bridge inventory, NDDOT Center Line Pipes, NTAD NBI; NBI item 43B = 19 is a culvert)". To use Center Line Pipes, download the FileGDB and convert it first (`ogr2ogr -f GPKG clp.gpkg centerlinepipes.gdb`). Left blank, the QGIS run tools load the offline pack's `NBI_bridges` and any NDDOT centerline pipe and bridge inventories in the pack (Runner 3.191.0). Before 3.191.0 a blank field loaded none of these.
- **`USER_CULVERTS`** (Runner 3.204.0, #847; default **empty / off**): an optional point or line layer of culverts you supply, merged with the inventory. A placed user culvert within `CULVERT_MATCH_M` of an inventory culvert replaces it (user wins); a user culvert within that distance of a `STRUCTURES` line is skipped. Size is required. Command line: `layers.user_culverts`. See [user culverts](#user-culverts-runner-32040-847) for the fields and steps.
- **`CULVERT_MATCH_M`** (default **75 m**; CLI `model.culvert_match_m` from Runner 3.208.0): a guessed road-crossing culvert takes the size of the nearest inventory culvert within this distance:
  - span → width, rise → height, plus barrels and shape (an arch becomes a box)
  - a user culvert (`USER_CULVERTS`) wins over inventory; NDDOT wins over NBI
  - bridges never size a guess
  - a guess this close to a STRUCTURES line is dropped
- **`CULVERT_BURN_MATCHED`** (default **on** from Runner 3.191.0; off before): "Culvert inventory: cut matched NBI / NDDOT into the DEM". Uses the inventory-matched culverts at the inventory size: Boann ACC models them as culvert links by default, and most other engines cut them into the DEM (*Culverts and bridges with Boann*).
- **`CULVERT_BURN_GUESSES`** (default **off** from Runner 3.191.0; on from Runner 3.14.0 until then): "Culvert guesses: cut the unmatched ones into the DEM as guessed, unverified 1.2 x 0.9 m boxes (off = list them only)". When off, the unmatched crossings are only listed in `culvert_candidates.csv`. When on, same cut as a matched guess (along the channel, at least 2 model cells, LiDAR inverts); `source` "guess", `surveyed` false, the name starts with `guess:`, the `note` column of `culvert_candidates.csv` and `culvert_guesses_cut` in `run_report.json` say they were cut. Settings key `culvert_burn_guesses`. The burn uses inverts read from the LiDAR DEM (`invert_up_m`/`invert_dn_m` in the report).
- **Inventory culverts off the flow path:** from Runner 3.197.0 the run also places inventory culverts that are inside the model area and near a road or railroad, even if the traced flow path does not cross them there ([details](#inventory-culverts-off-the-traced-flow-path-runner-31970-831)).
- **Output:** the run report gains a `culvert_matches` table (name, source, match_m, size, barrels, shape, burned, inverts). `culvert_candidates.csv` gains `barrels` and `match_m`.

## ANUGA culvert inverts and enquiry points (Runner 3.10.71)
- **Inverts on the ground ANUGA uses.** With the fine terrain bed (`ANUGA_ELEVATION` fine, the default when the terrain is finer than the model grid), a culvert end with no invert of its own gets the **lowest fine ground within max(apron, 5 m)** of the end. Before 3.10.71 it was read from the 30 m model DEM, which blurs the road embankment into the cells at the ends (DWR-2801: a median 0.69 m, up to 2.3 m, above the ground), so the culvert passed little until the water was that deep.
- No fine ground near an end (no data there): the model DEM value is kept, with a note.
- **Inverts you give are kept** (structure layer fields or the inventory, after the LiDAR check). Only one more than **0.3 m above** that lowest ground is lowered to ground + 0.3 m, with a **WARNING** that names both values. Check the inventory elevation when you see it.
- With the model-grid bed (`ANUGA_ELEVATION` model_grid) the inverts are as before.
- **Enquiry points.** ANUGA reads the head for each culvert end at an enquiry point. It is now one triangle edge (9.9 m with the default 25 m² culvert-end triangles) past the end's inlet area, instead of at its edge, where it fell inside a triangle the culvert drains or fills. Where the triangles at an end are bigger than that (for example a road line crossing the culvert's refined area), it goes 0.5 m past the furthest of them, with a note. It stays at the edge (with a note) when the point would leave the mesh, or with an ANUGA build whose culvert operator has no `enquiry_gap`.
- **Where to see it:** `run_report.json["anuga_culvert_inverts"]` (per culvert: inverts, source per end `given` / `given_capped` / `fine_grid` / `model_dem`, the fine ground, the old model-DEM value, the search radius, the enquiry gap and whether each enquiry point is still in an inlet triangle), the summary line `anuga_culverts` and the manifest (`extra.anuga_culverts`). HEC-RAS packages built from the ANUGA run take the same inverts.

## Culvert pre-check (Runner 3.10.72)
Before a dam's run, see which culvert inverts the run will change, read-only and in seconds (no model):

    python DamSafety_Runner/scripts/ndbreach_cli.py culvert-precheck --dam-folder DAMDIR --out OUTDIR
    python DamSafety_Runner/scripts/ndbreach_cli.py culvert-precheck --structures S.gpkg \
        --fine-dem DEM.vrt [--coverage NATIVE_1M.vrt FILL.vrt] [--dem-z meters] --dam ID --out OUTDIR

- Use a Python that has GDAL, e.g. QGIS's own.
- A dam folder gives the inputs through `rundam.json` (DEM, DEM_Z, STRUCTURES, CELL), else through `structures*.gpkg` and `*composite*.vrt`.
- **HIGH**: the given invert is more than 0.3 m above the lowest fine ground within max(apron, 5 m). The run lowers it to ground + 0.3 m.
- **FALLBACK**: there is no fine-grid data near that end, so the run uses the 30 m model DEM.
- **SKIPPED**: the Runner leaves the culvert out of ANUGA.
- The given inverts are checked first against the LiDAR (`reconcile_inverts`), as in a run. Use `--no-reconcile` to skip that step.
- `on_top_source` says whether an end lies on a composite VRT's first source (native 1 m) or on its fill.
- The output is `culvert_precheck_<dam>.md`, `.csv` and `.json`. With several dams there is also `culvert_precheck_index.json`.
- The suggested invert is the lowest fine ground. It is not surveyed.

## Culvert prep: a corrected copy of the structures layer (Runner 3.12.3)
Automates the manual DWR-2801 culvert fixes: the pre-check's HIGH ends get the lowest native fine ground as their invert, in a **copy** of the structures layer, with a change log. Bigger changes are **flagged**, not applied. The run itself does not change: point the run's structures layer at the copy to use it.

- **Processing:** DamSafety Runner > Tools > *Culvert prep: corrected copy of the structures layer (review list)*. **CLI:**

      python DamSafety_Runner/scripts/ndbreach_cli.py culvert-prep --structures S.gpkg --fine-dem DEM.vrt \
          --output S_prep.gpkg --dam ID [--dem-z meters] [--limit-ft 1] [--accept culvert_prep_ID.csv]

- **No structures layer yet:** leave *Structures* empty and give the inventories (NBI, NDDOT bridges / pipes, streams, roads, rail; empty layers come from the offline pack). ND Dam Hazard's *Culvert and bridge lines for ND Dam Breach Runner* (`ndhazard:runnerculverts`) builds `<output>_built.gpkg` first. Hazard must be installed for this.
- **The input is never written.** The tool refuses an output equal to the input or an existing output (unless *Replace an earlier output* is ticked; the input is still never replaced), writes the copy to a temporary file and renames it, and checks the input's sha256 afterwards.
- **Proposed invert:** the lowest fine-DEM ground within max(apron, 5 m) of the end. This is the pre-check's rule (HIGH = given invert more than 0.3 m above that ground), rounded to 0.01 ft. It is LiDAR-derived, NOT surveyed.
- **Applied** only when all of these hold: the change is at most the limit (**1 ft** to start; *Flag invert changes larger than*); the end is on native ground (the composite DEM's top source, 1 m cells or finer); and the line is single-part.
- **Flagged** (unchanged in the copy and listed): larger changes, ends on a fill source or a coarser DEM, and multi-part lines.
- **Listed for review only:** FALLBACK ends (no fine ground; the run uses the model DEM there) and non-HIGH ends on non-native ground.
- **Line straightening** (e.g. 09-122-22.1) is off by default. With *Propose straightening …* > 0 (e.g. 1.02), a line longer than that many times its end-point chord gets a proposal to become the 2-vertex chord. It is always flagged and is applied only when accepted.
- **Each changed feature** gets a note appended to `notes`: "PREP <date> (DamSafety Runner <version> culvert prep): invert_up a -> b ft = lowest fine-DEM ground within N m of the end (source, cell); …; LiDAR-derived, NOT surveyed". The copy's `runner_culverts_info` table gets a `culvert_prep` row (JSON: the input and its sha256, the limit, the counts).
- **Change log** beside the copy (or `--log-dir`): `culvert_prep_<dam>.md`, `.csv` and `.json`. Each records the sha256 of the input and of the copy, the settings and one row per item (`item_id` such as `281:invert_dn` or `253:geometry`, status, old / proposed ft, ground, source, cell, reason). A post-check of the copy is in the JSON.
- **Accepting flagged items:** put `yes` in the CSV's `accept` column (or list item ids, one per line, in a text file). Then run again **from the same input** with that file as *Accept list*. Accepted items are applied with "engineer-accepted" in the note. An accepted proposal that has since moved by more than 0.005 ft (different DEM or input) is `accept_stale` and is not applied. Untick *Apply the small changes …* (`--accepted-only`) to apply only accepted items. Ids that are not proposed now are reported.
- The run's own culvert handling is unchanged: the 0.3 m cap, the opt-in bed floor (#210) and the inventory-vs-LiDAR channel-bed check (#218) still apply to the copy.

## Cross-platform (#32)
- The plugins now read and write text as UTF-8 on every OS, so files with names, °, or – move cleanly between Windows and Linux.
- CSVs no longer get blank rows on Windows.
- ANUGA conda env auto-detect now works on Windows (`<env>\python.exe`).
- Known gap: the vendored `damsuite/` copies weren't changed.

## Flagged structures (#93; Runner 3.10.23, Hazard 2.18.38, Screening 0.17.26)
Some records in the dam inventory aren't dams to breach. The plugins carry a short, version-controlled list of them in `damsuite/structure_flags.py`; see `docs/Flagged_structures.md` for the evidence. The first entry is **DWR-3161 / ND00597 (Sanish Bay WPA Dam 1)**: the ND-23 road fill over backwater from Lake Sakakawea (Sanish Bay), hazard **Low (DWR record)**, breach analysis not applicable. Lookups accept `DWR-3161`, `3161`, `ND00597` and `NID-ND00597`.
- **Screening:** tool 1 adds `struct_cls` and `flag_note`. Tools 5, 6, 7 and 12 skip the breach (`flagged`), 7b never sends the dam to the Runner, and tool 8 sets `hz_class` = Low with `hz_conf` = `flagged`. Screening has no override.
- **Runner:** single-dam, sensitivity, nested and probabilistic breach runs stop with the reason. Batch runs skip the dam with Status `flagged` and add two columns at the end of `Batch_Breach_Runs.csv`: `Structure_Flag` and `Hazard_Of_Record`.
- **Hazard:** classifying the dam stops with the reason, written to the run log.
- **Dam suite home:** shows class Low, next action "none" and the flag text. An older class (such as the 10-18 re-baseline's High) is labelled as not used.
- **To run it anyway, for information only:** tick the advanced **"Run a flagged structure anyway"** (`ALLOW_FLAGGED_STRUCTURE`), use `ndbreach_cli.py run --allow-flagged-structure`, or set the environment variable **`ALLOW_FLAGGED_STRUCTURE=1`**. The log and run report then start with "FLAGGED STRUCTURE (run allowed …)", and the hazard of record stays Low.
- Nothing writes the list. To add or change an entry, open a PR.

## HEC-RAS TIER 2 inflow (#76)
- `NDBREACH_HECRAS_INFLOW_MODE` = `auto` (default), `hydrograph` or `breach`. `auto` uses the inflow hydrograph when there's a usable inflow point (the run's, or one walked downstream), and otherwise builds a breach model at the dam. The site checks still stop a breach model that doesn't fit the site; `ALLOW_BAD_SITE=1` overrides them.
- An inflow point on the wrong side of the dam isn't used. `auto` stops with a "likely dam-point / downstream-side problem" error instead of switching to a breach model.
- The report, polygons and EAP preview come from the HEC-RAS rasters. The LISFLOOD-FP figures are kept in a "Screening pass (LISFLOOD-FP)" section.
- **The run health card grades the HEC-RAS run (Runner 3.173.0).** Mass balance is HEC-RAS's own volume accounting error from the plan HDF (fail over 1 %, warn over 0.5 %), with the share of the inflow that left through the outflow lines and the screening pass's figure beside it. Edge depth adds "HEC-RAS closed walls": the deepest water in a cell on the 2D area's perimeter more than two cells from a boundary-condition or connection line, against the edge tolerance (1 ft by default). Deep water there means the flood is held by the edge of the 2D area: widen it. The figures, and the largest cell water-surface error, are in the log ("HEC-RAS volume accounting: ..."), in `_hecras/hecras_stage.json` `quality` and in `run_report.json` `hecras_quality`. Before 3.173.0 the card graded the screening pass only; a HEC-RAS run over 1 % (Absaraka's 168 h run had 1.69 %) now reads FAIL.
- **HEC-RAS QA of a finished plan (Runner 3.214.0).** After a HEC-RAS run, and on any existing `.p##.hdf` via `ndbreach_cli.py hecras-qa PLAN.p01.hdf [--out DIR]`, the Runner writes `_hecras/hecras_qa.json`, `.md` and a GeoJSON of flagged cells and structures. It is **read-only** (the original model is never written). The checks: neighbour cell-size jumps (4x, priority near BC and breaklines); culvert inverts against the cells on HEC-RAS's own barrel tables (not the nearest computation point); compute-message invert-below-cell, weir-raised and iteration-cap warnings; steep channel faces only when they sit on a channel breakline and a high WSE error or iteration cap; max cell WSE error (warn above 0.1 ft, fail above 1 ft); storage left at the end (warn above 20 % of inflow, or if outflow is still rising). `--propose-fixes` copies the `.g01` and applies accepted guessed/terrain invert reseats only (surveyed inverts stay flagged; fill the change-log `accept` column and pass `--accept`). Mesh changes are proposed in the report, not applied.

## Run-report metrics and the water-body mask (#92, Runner 3.10.27)
Reporting only: the model, the rasters and the flood polygons don't change. Field list: [Run_report_metrics.md](Run_report_metrics.md).
- `run_report.json` summary adds flooded area at ≥0.1, ≥1 and ≥2 ft (`flooded_acres_ge_0_1ft`, `flooded_acres_ge_1ft`, `flooded_acres_ge_2ft`), `velocity_p95_fps` / `velocity_p99_fps` over wet cells, and the depth and location of the max-velocity cell (`max_velocity_depth_ft`, `max_velocity_xy`), plus velocity at flooded structures and overtopped roads and rail. New batch-CSV columns go at the end.
- **Quote P99 or receptor velocity, not the max.** At DWR-3161 the 19.4 ft/s max sat in one cell 0.15 ft deep.
- **Water-body mask (on by itself when the suite pack has a waterbody file).** Advanced parameter "Water-body mask for the run report only (polygons of existing lakes and ponds; …)" (`WATER_MASK`), or the `NDBREACH_WATERBODY_MASK` environment variable. If both are empty, the Runner looks for the dam folder's `waterbodies` layer, then `hydro/3DHP_waterbodies.gpkg`, any `hydro/3DHP_*waterbod*.gpkg`, then `hydro/NHD_waterbodies.gpkg` in the suite pack or suite data folder. `off` turns it off. ND_Dam_Suite_Pack holds `hydro/NHD_waterbodies.gpkg` (USGS NHD, 369,435 polygons, 2023-12-27; restored 2026-10-24), so on this box a run that finds the pack uses it by itself. For the 3DHP polygons instead, point `WATER_MASK` at `/home/box/DamSafety/Data/3DHP/3DHP_ND_waterbodies.gpkg` (USGS 3DHP, NHD-sourced, 2023), or at a polygon you draw; set `off` to report unmasked figures only.
- The mask adds `*_masked` figures next to the unmasked ones and writes `Water Body Mask.geojson`. Near Lake Sakakawea, check the masked area first: the whole lake is one polygon.

## HEC-RAS timeouts on the wall clock (#96, Runner 3.10.26)
- VM pauses now count against `NDBREACH_HECRAS_TIMEOUT_S`. (Since 3.10.48 there is no compute limit unless it is set; see below.)
- On a timeout, look for `[ndbreach] TIMEOUT` in `linux_run/run.log`, `linux_run/timeout.json`, and `hecras_timeout` in `run_report.json`. These are written before RasUnsteady is stopped.
- Partial results are kept as `<name>.p01.partial.hdf` and are never used as results.
- `NDBREACH_HECRAS_KILL_GRACE_S` (default 60 s) sets the wait between SIGTERM and SIGKILL.

## HEC-RAS: no time limit for a single run unless you set one; 12 h for unattended batches (#137, Runner 3.10.48; audit R6, Runner 3.16.7)
**What changed.** Before Runner 3.10.48 the Runner stopped a HEC-RAS 2D run after a set wall-clock time even when you hadn't asked for a limit. It stopped the compute (RasUnsteady) at 3 times its own estimate, at least 2 h and at most 48 h, and each Wine preprocess step (terrain.exe, mesh.exe, drv.exe, Ras.exe -c) after 1,800 s. Long runs were killed before they finished. Since 3.10.48 a run has no limit unless you set one. Runner 3.16.7 (audit R6) adds one exception: an **unattended** run - *Run breach models for many dams* (the batch tool), the ndbreach CLI `batch` command and the *Batch chain* (its Runner stage and its Windows HEC-RAS launcher) - gets a **12 h wall-clock limit per RasUnsteady compute and per preprocess step** when `NDBREACH_HECRAS_TIMEOUT_S` gives none, so one dam that never finishes (a Wine dialog, a diverged solver) cannot hold the queue for ever. The longest calibrated compute (DWR-3161, 68,949 cells, 32 h simulated) takes about 3 h. A single interactive run (*Run breach model for one dam*, the CLI `run` command) keeps "no limit unless set".

| `NDBREACH_HECRAS_TIMEOUT_S` | A single run | An unattended run (batch tool, CLI batch, chain) |
|---|---|---|
| Not set, empty or `0` | **No time limit anywhere.** The compute and every preprocess step run until they finish. | **12 h per compute and per preprocess step** (43,200 s), stopped the same way as an explicit limit. |
| `none` / `off` / `no` / `unlimited` | No time limit. | No time limit (the words remove the 12 h default too). |
| A positive number of seconds | That limit applies to the compute **and** to each preprocess step separately. When it's reached, the Runner sends SIGTERM, waits `NDBREACH_HECRAS_KILL_GRACE_S` (default 60 s), then sends SIGKILL. Partial results are kept as `<name>.p01.partial.hdf` and are never used. | The same number, in place of the 12 h default. |
| Anything else (text, a negative number, `inf`, `nan`) | Ignored, with a note in the log; no limit. | Ignored, with a note in the log; the 12 h default applies. |

The run-time estimate is still worked out and written to the log, but it never stops anything by itself. The limit is measured on the wall clock, so time while the computer is paused counts.

**Caution: a Wine dialog can wait forever in a single run.** HEC-RAS's Ras.exe shows HEC's Terms and Conditions (TCU) dialog, and Wine doesn't remember that it was accepted. The Runner never clicks it for you. In a single run with no limit set, nothing stops a run that sits on that dialog. The only guard is your own TCU hook: point `NDBREACH_HECRAS_TCU_HOOK` at a script that accepts the dialog (for example with xdotool) if you have accepted HEC's terms. In an unattended run the 12 h default stops a stuck step (and the next dam starts); set a positive `NDBREACH_HECRAS_TIMEOUT_S` if your longest run needs more than 12 h, or `none` to wait without limit as before.

**Fixed (Runner 3.10.57).** With no limit set, if Ras.exe -c exited without writing its output, the error message itself failed (a Python `TypeError` formatting `None` as a number) and the real HEC-RAS error was hidden. Since 3.10.57 the message reads "with no time limit" and carries HEC-RAS's own Compute Messages (the real cause, ERROR lines first); a `TypeError` right after "Ras.exe -c" only happens on an older Runner, where the plan's Compute Messages hold the real cause.

**Where to see the limit a run used.**
- The Runner log: "HEC-RAS preprocess: wall-clock limit per step none [NDBREACH_HECRAS_TIMEOUT_S unset (no limit)]" and "HEC-RAS compute: … wall-clock limit none […]"; in an unattended run "wall-clock limit per step 43200 s (12.0 h) [unattended batch default: NDBREACH_HECRAS_TIMEOUT_S unset; unattended default 43200 s (12.0 h) - set NDBREACH_HECRAS_TIMEOUT_S to change it, 'none' for no limit]". The batch tool and the chain also say so when the HEC-RAS stage starts.
- `run_report.json` → `hecras_time_limit` (`limit_s`, `limit`, `how`, `estimate_s`, and `applies_to`: "the RasUnsteady compute and each Wine preprocess step"). It's also in `_hecras/hecras_stage.json`.
- `run_report.md`: the "HEC-RAS wall-clock limit" row.

Results don't change: the limit only decides whether a run is allowed to finish. The gmsh mesh-points timeout (600 s, #127) is separate and unchanged.

## ANUGA threads (#132, Runner 3.10.47)
**What it does.** ANUGA can split its work across several processor cores (threads). Before Runner 3.10.47, leaving the threads setting at 0 meant ANUGA ran on **one** core, so long ANUGA runs (for example the refined 72 h and 20x20 Absaraka runs) were slower than they had to be. LISFLOOD-FP was not affected; it already used all cores. From 3.10.47 the Runner picks a real thread count for ANUGA:

| Threads setting | ANUGA uses |
|---|---|
| A number above 0 | That number, exactly (no upper limit; it also applies to LISFLOOD-FP) |
| 0 (the default) and the `NDBREACH_ANUGA_THREADS` environment variable is a number above 0 | `NDBREACH_ANUGA_THREADS` |
| 0 and no usable `NDBREACH_ANUGA_THREADS` | The number of CPUs minus 2, but at most 4 and at least 1. On the 8-CPU box that is 4; on a 2-, 3- or 1-CPU machine it is 1; on a 5-CPU machine it is 3. |

"CPUs" means the cores QGIS is allowed to use. The automatic choice stops at 4 on purpose, so a model run leaves room for other work on a shared computer.

**Where the setting is.**
- The **"Threads (0 = the provider setting, then automatic: …)"** parameter (`THREADS`) in the Advanced section of *Run breach model for one dam* and the other run tools. The self-test and verification tools have the same parameter.
- If that is 0, the Runner uses the computer-wide Processing setting **"Threads for the models (0 = automatic: LISFLOOD-FP uses all cores; ANUGA uses NDBREACH_ANUGA_THREADS, else CPUs - 2, at most 4)"**. It's under Settings > Options > Processing > Providers > DamSafety Runner, and is stored as `NDBREACH_THREADS`.
- On the command line (`ndbreach_cli.py`): `--threads N`, or `threads:` in the run configuration. The `--threads` help still says "0 = all", which is now true for LISFLOOD-FP only.
- The Runner window and dam wizard have no threads field of their own; they use the tool parameter and the Processing setting above.

**How to give ANUGA a different count without changing the setting.** Leave the threads setting at 0 and set `NDBREACH_ANUGA_THREADS` before you start QGIS or the command-line run. For example, use `export NDBREACH_ANUGA_THREADS=6` on Linux or macOS, or `set NDBREACH_ANUGA_THREADS=6` in the Windows command prompt that launches QGIS. This changes ANUGA only; LISFLOOD-FP still uses all cores.
- A value of 0, a negative number or text (such as `lots`) is ignored. The automatic count is used instead, and the report says the value was ignored.
- A decimal is cut down to a whole number: `2.7` gives 2.
- Unlike the checkpoint variables, there is no short form: `ANUGA_THREADS` without `NDBREACH_` is not read.
- `OMP_NUM_THREADS` no longer controls ANUGA, because the Runner always sets it for the ANUGA process. Use `NDBREACH_ANUGA_THREADS` instead.

**Where to see what a run used.**
- **The run log** (the tool's Log tab in QGIS, or `logs/runner.log` in Grok Bot's queue runs) has the line `ANUGA threads: 4 (automatic: min(8 CPUs - 2, 4)).` and, at the end, `ANUGA finished in … (N triangles, 4 thread(s))`.
- **`_breach_model/anuga/anuga.log`** has `ANUGA OpenMP threads: 4 (asked for 4)`. This is the count ANUGA itself reports.
- **`_breach_model/run_report.json`** has an `anuga_threads` entry:
  - `requested`: the threads setting the run was given (0 = automatic);
  - `used`: the count the Runner gave ANUGA;
  - `rule`: why, such as `automatic: min(8 CPUs - 2, 4)`, `NDBREACH_ANUGA_THREADS=6` or `set (2)`;
  - `anuga_reported`: the count ANUGA reported back;
  - `note`: only when something went wrong. For example, an ANUGA build without multi-thread support runs on one thread, and the run still finishes.
- **`run_report.md`** has an "ANUGA threads" row in the run table.
- A run that reused an earlier ANUGA result has no new `anuga_threads` entry.

**Tip: the thread count doesn't change the results.** On real ANUGA, 1 and 4 threads gave the same depth, velocity, arrival time and water surface, to the last digit. This was tested on 589- and 87,749-triangle domains. A run stopped at 1 thread and resumed from its checkpoint at 4 threads also matched. Only the time changes: 4 threads were about 2.6x faster on the 87,749-triangle test (62 s to 24 s), and about 2x on a 262,000-triangle benchmark. So you can compare a new run with an older single-thread run without allowing for the thread count. Any difference comes from other changes in the code or settings, not from the threads. Compare wall-clock times only between runs with the same `used` count. Windows and macOS installs were not tested; check `anuga_reported` there, or run `anuga_benchmark_omp --threads 1,4` in the ANUGA environment.

## ANUGA gmsh far-field sizing (Runner 3.10.69)
**What it does.** With `ANUGA_MESHER=gmsh` the Runner builds the ANUGA mesh with gmsh: small triangles along the roads, embankments and the flood channel, growing to large ones (20,000 m²) away from them. Three optional settings let the far field be coarser, so ANUGA has fewer triangles to compute. **With none of them set, the mesh is exactly what it was before 3.10.69** (a test pins the mesh input and every gmsh size field to main's), so earlier runs, and reruns that reuse an earlier run's mesh settings, are unchanged.

| Environment variable (or `anuga_gmsh` key) | Default (unset) | What it changes |
|---|---|---|
| `NDBREACH_ANUGA_GMSH_GRADE_DIST_M` (`grade_dist_m`) | unset = 1,500 m from lines, 2,500 m from the channel, 600 m from culvert ends | The distance over which triangles grow from the line size to the far-field size. Setting it to D uses D from lines, 2 × D from the channel and 0.6 × D from culvert ends (500 → 500 / 1,000 / 300 m). A shorter distance = fewer triangles. |
| `NDBREACH_ANUGA_GMSH_LINE_MIN_AREA_M2` (`line_min_area_m2`) | unset = 100 m² | The smallest intended triangle along roads and embankments (200 m² is the suggested coarser value). The quality gate scales with it (0.45 × the value). Culvert ends keep their own size when `culvert_area_m2` is set. |
| `NDBREACH_ANUGA_GMSH_MAX_AREA_M2` (`max_area_m2`) | 20,000 m² | The far-field triangle size (the setting existed; the variable is new). |
| `NDBREACH_ANUGA_GMSH_REFINE_FOOTPRINT` (`refine_footprint`) | off | `wet`: refine only inside the area LISFLOOD-FP flooded (plus a pad), so roads and embankments far from the water don't get small triangles. Culvert ends are always refined. `off` turns it off. |
| `NDBREACH_ANUGA_GMSH_REFINE_PAD_M` (`refine_footprint_pad_m`) | 200 m | The pad around the wet area for `wet`. |

**How to set them.** Set the variables before you start QGIS or the command-line run (for example `export NDBREACH_ANUGA_GMSH_GRADE_DIST_M=500` and `export NDBREACH_ANUGA_GMSH_LINE_MIN_AREA_M2=200`), or put the keys in a run's `anuga_gmsh` settings. A variable that is set wins over the same key. An empty variable counts as unset.

**Bad values.** A value that isn't a positive number (such as `500m`, `0` or `-5`), a footprint other than `wet` / `off`, or a distance so short that the channel's distance is no longer above its 250 m inner distance (`grade_dist_m` of 125 m or less) stops the gmsh mesh with a message naming the setting and the variable, before gmsh runs. These settings are only read by the gmsh mesher; the default ANUGA mesher ignores them.

**Where to see what a run used.** The run log has a `gmsh sizing: lines 200 m2, far field 20000 m2, grading 500 / 1000 / 300 m (lines / channel / points)` line (and the wet-footprint size when it is on). The ANUGA mesh note adds `Sizing: …`. `run_report.json` → `anuga_mesh` → `sizing` (and `gmsh.sizing`) holds the values used, the footprint's area and how many km of lines were left outside it. The settings themselves are under `anuga_gmsh`. None of this appears when no option is set.

**Estimates, not yet checked for accuracy.** On the benchmark meshes, grading 500 m alone was estimated at about 1.45× faster; lines 200 m² alone at 31 % fewer triangles; and a 1,000 m wet-area buffer + lines 200 m² + grading 500 m at about 2.3× faster (56 % fewer triangles). The flood results still need to be compared with the default mesh (DWR-2851) before these are used for production runs.

## ANUGA time-step diagnostic (Runner 3.10.70)
**What it does.** ANUGA takes many small internal steps between the saved yield steps; the size of each step (dt) is set by the triangle where water crosses fastest relative to the triangle's size. When an ANUGA run is slow, the diagnostic tells you why: how many internal steps each yield step took, how big they were, which triangle set the step and whether a culvert or the breach inlet is next to it. **It is off by default, and it never changes the results**: it only reads ANUGA's numbers (tested bit for bit on real ANUGA, on and off).

**Turning it on (the next run; it can't be attached to an ANUGA run that is already going).**

| Setting | Default | Meaning |
|---|---|---|
| `NDBREACH_ANUGA_DT_DIAG` | unset (off) | `1` turns it on, `0` turns it off (wins over the run setting). |
| `NDBREACH_ANUGA_DT_DIAG_EVERY` | 1 | A row every N yield steps (only when it is on). |
| run setting `anuga_dt_diag` | 0 | The same in a run's settings: 0 = off, N = a row every N yield steps, `on` = 1. |

For example `export NDBREACH_ANUGA_DT_DIAG=1` before starting QGIS, the command-line run or the queue. The run's settings key (the result folder name) doesn't change, and a run stopped and resumed from its checkpoint keeps its file: rows after the checkpoint's time are dropped and the resumed run appends.

**What it writes.** `_breach_model/anuga/timestep_diag.csv`, one row per sample:
- `utc`, `t_s` (model time), `model_s` and `wall_s` since the last row, `model_s_per_wall_s`;
- `steps` (internal steps since the last row) and `steps_total` (since this ANUGA process started);
- `dt_mean_s`, `dt_min_s`, `dt_max_s` (over those steps), `dt_last_s` (the last step, cut to land on the yield time) and `dt_cfl_last_s` (the last step's own CFL step);
- the triangle that limited the last step: `tri`, `x`, `y` (model CRS), `lon`, `lat`, `area_m2`, `radius_m`, `depth_m`, `speed_mps`, `wave_speed_mps`, `dt_tri_s`;
- `near_op`, `near_op_type`, `near_op_dist_m`: the breach inlet or culvert nearest the triangle, when it is within max(3 × the triangle's inradius, 50 m).

At the end, `timestep_diag_summary.txt`, the log and `run_report.json` → `anuga_dt_diag` list the triangles that limited the step most often, with their share of the rows, the internal steps and the wall time.

**The wall clock on every progress line (always on).** Each ANUGA progress line now ends with `utc=2026-10-24T09:54:53Z steps=358 dsteps=107 wall_s=0.1 rate=2.89e+03`: the time, the internal steps so far and since the last yield step, the wall seconds since the last yield step and the model seconds per wall second. A long `wall_s` with a normal `dsteps` means the computer paused (a host freeze); a large `dsteps` means ANUGA really took many small steps. The start of the line is unchanged, so the progress bar reads it as before.

## Resuming an ANUGA run from a named checkpoint (Runner 3.12.6)
**Why.** A checkpoint is resumed automatically only by the job that wrote it: its folder under `_breach_model/anuga/anuga_checkpoints/` is named by a key (a hash of the job's inputs - content only, never file times; the checkpoint settings, the thread count, gmsh's timings and the time-step diagnostic are left out). Until 3.12.6 the Runner made a new gmsh mesh on every start, and gmsh with several threads doesn't give the same mesh twice: DWR-2801 r3 was relaunched with resume on and got 344,856 triangles instead of 344,866 from the same mesh input, so the key changed (`c835230a18bc32d2` → `ce932027254a09f4`), no checkpoint matched and ANUGA started again at t = 0.

**What changed.**
- A resumed run (`NDBREACH_ANUGA_RESUME`, the run's own Resume, or a named folder below) re-uses `gmsh_mesh.npz` when it was made from the same mesh input (`gmsh_mesh_in.json`, thread count aside) and the same `gmsh_mesher.py` (`gmsh_mesh_key.json`, written after each mesh). The run log says `Re-used the mesh already made from the same input`, or why a new mesh was made. A run that isn't resuming meshes as before.
- `checkpoint.json` records a digest of each job input (`job_digests`). When a resumed run finds no checkpoint of its own, the log lists the other checkpoint folders, their newest time and which inputs differ.
- A checkpoint can be named explicitly:

| Setting | Default | Meaning |
|---|---|---|
| `NDBREACH_ANUGA_RESUME_FROM` | unset | The checkpoint folder to resume: an absolute path, or a key (folder name) under `anuga_checkpoints`. Turns resume on. |
| `NDBREACH_ANUGA_RESUME_REF_JOB` | unset | For a checkpoint written before 3.12.6 (no `job_digests`): the `anuga_job.npz` that wrote it, so the inputs can be compared. |
| `NDBREACH_ANUGA_RESUME_FORCE` | unset | `1` resumes even when the check finds a difference that would stop it (below). |

**The compatibility check.** Before anything runs, the worker compares this job with the checkpoint's: the simulated time and yield step, and every recorded input. Each difference is logged (`resume_from check: …`) and kept in `run_report.json` → `checkpoint.resume_from_notes`.
- A different mesh, bed, friction or culvert set is allowed: the checkpoint's own domain is what continues, so its results are those of the original run.
- A different simulated time, yield step, hydrograph, DEM or output grid stops the run with a message (`NDBREACH_ANUGA_RESUME_FORCE=1` overrides).
- No loadable checkpoint in the folder, or inputs that can't be compared (an old checkpoint and no reference job), also stops the run. It never quietly starts again at t = 0.
- The named folder is only read. New checkpoints go to the job's own folder (its `checkpoint.json` has `resumed_from`). If the job's own folder already has a checkpoint as new as the named one (a resumed run stopped again), that one is used.

For example, before starting QGIS, the command-line run or the queue:
```
export NDBREACH_ANUGA_RESUME_FROM=c835230a18bc32d2
export NDBREACH_ANUGA_RESUME_REF_JOB=/path/to/the/original/anuga_job.npz   # pre-3.12.6 checkpoint only
```
Unset them after the run, so a later run of another dam doesn't pick them up (it would stop at the check rather than run on the wrong checkpoint).

## Is a slow ANUGA run frozen or really slow? (Runner 3.10.73)
`core/anuga_slowcheck.py` looks at a running (or stopped) ANUGA run **without touching it**: it only reads the log, the checkpoints and `/proc`, and needs nothing but python3.

    python3 DamSafety_Runner/core/anuga_slowcheck.py <run folder> [--pid N] [--state /tmp/<dam>.slowcheck.json] [--json]

The run folder can be the dam's run folder, its `_breach_model/anuga` folder or `anuga.log`. Without `--pid` it finds the `anuga_worker.py` working in that folder. `--window N` (yield steps, default 48) or `--window 30m` sets how much of the log is the baseline; `--sample-s` (default 1 s) measures the worker's CPU right now. `--state FILE` keeps a small snapshot between calls (keep it outside the run folder); a watch routine should pass it every time.

It prints one line, for example `VERDICT=host_freeze confidence=high last_t_s=203100 last_line_age_s=11 freeze_total_s=38070 state_freeze_s=1000 cores_now=3.55 dsteps_trend=1 ...`, and exits with:

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | `normal` | Advancing as expected (`freeze_total_s` still says how long the box was frozen since the worker started). |
| 1 | `finished` | `PROGRESS 100 done`, or `anuga_result.npz` written after this launch. |
| 2 | – | Bad arguments. |
| 3 | `insufficient_data` | No `anuga.log`, or fewer than 2 yield-step lines. |
| 4 | `host_freeze` | The computer was paused: wall time passed without uptime (since the last `--state` call, or a yield with a long `wall_s` and normal `dsteps`, or a stall the freezes since the start can explain, confidence low). The model is not slower. |
| 5 | `timestep_collapse` | ANUGA really works harder: recent `dsteps` >= 2x the window median, or CPU seconds per model second since the last call >= 2x the run's, or (confidence low/medium) a stall longer than any freeze since the start could explain while the worker computes. Turn on the time-step diagnostic to see the triangle (`lim_tri=`, `lim_near_op=`). |
| 6 | `stalled_unknown` | No new line for 3x the expected yield time (at least 120 s) and the worker is not using CPU. |
| 7 | `not_running` | No live worker for the run and it did not finish. |

**How it tells them apart.** A host freeze stops the box's uptime clock and the worker's CPU time but not the wall clock. Wall seconds since the worker started minus its uptime age is the time the box was frozen (`freeze_total_s`); between two calls, wall gap minus uptime gap (`state_freeze_s`). CPU seconds per model second does not change with a freeze, so a rise in it (`cost_trend`) is a real slowdown. Logs from before 3.10.70 (no `dsteps`) are judged from the checkpoint times, the log's time, uptime and CPU, with confidence medium or low.

## HEC-RAS depth: actual terrain is the default again, five depth bases (Runner 3.10.92)
**Default.** From Runner 3.10.92 the HEC-RAS depth raster is each pixel's max WSE (the HEC-RAS cell nearest the pixel's centre) minus the terrain at that centre, from the run's own 1 m DEM when it is finer than the model terrain (`NDBREACH_HECRAS_DEPTH_TERRAIN=auto|dem|model`). This reverses the 3.10.84 cell-minimum default (next section). On sloped cells the depth is shallower than the cell minimum. The wet area and the 0.1 ft arrival use the same depth.

**Choose a basis** with `NDBREACH_HECRAS_DEPTH_BASIS`, `RunSettings.hecras_depth_basis` (wins over the variable), the import tool's **Depth basis**, or `ndbreach_cli.py hecras-reexport DAM_FOLDER --depth-basis BASIS`:

| Basis | Depth of a 30 m pixel |
|---|---|
| `terrain` (default) | max WSE of the nearest cell minus the ground at the pixel centre |
| `cell_min` | max WSE minus the cell's lowest point, the same on every pixel of the cell (3.10.84 default) |
| `terrain_mean` | max WSE minus the mean ground over the whole pixel (3.10.79's sampling) |
| `terrain_max` | at every 1 m point, the nearest cell's WSE minus the 1 m ground; the pixel keeps the deepest point and arrives when any point first reaches 0.1 ft. **Conservative.** |
| `fine` | a 1 m depth like RAS Mapper's: WSE interpolated between wet cell centres (never across a dry cell), minus the 1 m ground; written as `Depth_fine (Max).tif` and `WSE_fine (Max).tif`, and aggregated to 30 m by `max` (default) or `mean` (`NDBREACH_HECRAS_FINE_AGG`). **An approximation of RAS Mapper, not the same.** |

`terrain_max` and `fine` read every 1 m point the flood can reach, in tiles, on one thread. They stop above `NDBREACH_HECRAS_FINE_MAX_MPX` million points (default 1500): the HEC-RAS stage then uses `terrain` with a warning, the re-export stops. `NDBREACH_HECRAS_FINE_RASTER=0` (or `--no-fine-raster`) skips the 1 m rasters. On DWR-2801 `fine` read 117 million points in about 4 minutes and wrote 118 MB + 24 MB of 1 m rasters.

**Datum.** Every basis checks the terrain against the HDF's cell minimum elevations (DWR-2801: NAVD88). A mismatch (median more than 1 ft below, or feet vs metres) stops the re-export and the import tool; the HEC-RAS stage keeps the cell minimum with a warning. `NDBREACH_HECRAS_DATUM_CHECK=warn` keeps the terrain. With `cell_min` a mismatch is only a warning.

**Check which basis a run used.** `depth_basis`, `terrain_sample`, `datum_check` (and `depth_fine` for `terrain_max` / `fine`) in `_hecras/hecras_stage.json` or a re-export's `reexport.json`, and the "HEC-RAS depth basis" row of the run report. The batch chain's Hazard import knows only `terrain` and `cell_min`; it uses `terrain` for the three new bases and logs a warning.

## HEC-RAS depth: the cell minimum was the default (Runner 3.10.84 to 3.10.91, Hazard 2.18.63)
**Runner 3.10.92 made the terrain the default again** (previous section). The rest of this section describes 3.10.84 to 3.10.91.

**What it is.** Since Runner 3.10.84 the HEC-RAS depth raster is again each HEC-RAS cell's highest water surface minus that cell's *lowest* terrain point (`Cells Minimum Elevation`), the same depth on every 30 m pixel inside the cell. This reverses the per-pixel default of 3.10.79 (next section), which stays available as an option. The wet area and the 0.1 ft arrival time use the same depth as the depth raster.

**Why.** It is the conservative choice. The cell-minimum depth is never smaller than the per-pixel depth, and is usually larger on sloped cells, because a ditch or channel in a cell deepens the whole cell. It matters for the hazard class: on DWR-2801 the per-pixel depth took the HIGH homes from 18 to 0. The areas on both bases are in the table in the next section (at ≥ 1 ft: 5,060 ac on the cell minimum, 1,923 ac per pixel, ANUGA 1,960 ac).

**Choose per-pixel depth** (max WSE minus the terrain under each pixel). It needs the terrain the HEC-RAS model used; the cell minimum needs none.
- **Environment variable:** `NDBREACH_HECRAS_DEPTH_BASIS=terrain` (`cell_min` is the default). The Runner's HEC-RAS stage reads it when it runs. An unknown value stops the HEC-RAS stage before the model is built, and the LISFLOOD-FP results are kept.
- **Run option:** `RunSettings.hecras_depth_basis = "terrain"`. It wins over the variable.
- **HEC-RAS import tool** ("Import HEC-RAS 2D results as rasters"): **Depth basis** "Per pixel: max WSE minus the terrain under each grid cell (needs the Terrain)". Its default follows the variable.
- **A finished run, without running HEC-RAS again:** `python3 DamSafety_Runner/scripts/ndbreach_cli.py hecras-reexport DAM_FOLDER --depth-basis terrain` (see "Re-export an old run" in the next section). Without `--depth-basis` it uses the variable, else `cell_min`.

A HEC-RAS stage asked for `terrain` that finds no terrain uses the cell minimum and says so in a note. The re-export and the import tool stop instead.

**Check which basis a run used.** `depth_basis` in `DAM_FOLDER/_hecras/hecras_stage.json` (`cell_min` or `terrain`; also `depth_basis_requested`, and `depth_basis_compare` with the areas on both bases when the terrain was there), `depth_basis` and `areas_by_basis` in a re-export's `reexport.json`, and the "HEC-RAS depth basis" row of `run_report.json` / `.md`.

**Hazard's HEC-RAS plan import** ("Import HEC-RAS plan results (2D, .hdf)", `ndhazard:hecrasplan`, and the HEC-RAS plan tab). With a terrain raster the depth is per pixel. Without one, Hazard looks for the Runner's per-pixel rasters of the plan:
- **The newest re-export decides.** Of the plan's re-exports (`_hecras/reexport_*`), only those made from the plan's *current* results count, and the newest of them decides. If it says `terrain`, its rasters are used. If it says `cell_min`, no older re-export is used.
- **A stale re-export is ignored.** A re-export made before the model was run again (the run writes the same `_hecras/<plan>.hdf` again) is not used. Runner 3.10.84 records the size and time of the plan HDF it read (`results_hdf_stat` in `reexport.json`); for an older re-export the plan HDF must not be newer than its `reexport.json`.
- **Otherwise** the dam folder's rasters are used when `hecras_stage.json` says `terrain` and they are current, else Hazard works out the cell-minimum depth itself and notes "Depth basis: cell minimum ...". The basis used is in the import's `depth_basis.json` (`terrain`, `runner_reexport` or `cell_min`).

**Batch chain** (`ndbreach:chainbatch`). Its Hazard import uses the basis the HEC-RAS stage used. Before 3.10.84 it always gave Hazard the terrain, so the chain classified on per-pixel depth.
- **Which basis.** When the chain ran the Runner's Linux HEC-RAS stage, the `depth_basis` of that stage's `hecras_stage.json`. For a wait / manual or Windows run, `NDBREACH_HECRAS_DEPTH_BASIS` as it is when the import runs.
- **`terrain`:** the chain gives Hazard the terrain (`HEC_TERRAIN`, else the Linux stage's terrain, else the package's Terrain folder). With none found, the dam stops.
- **`cell_min`:** no terrain is given, and Hazard decides as above: the newest current re-export of the plan decides, then a current terrain stage's rasters, else the cell minimum.
- **The log** names the basis and how to get per-pixel depth for that run. When the Linux stage was asked for `terrain` but found no terrain (`depth_basis_requested` `terrain`, `depth_basis` `cell_min` in `hecras_stage.json`), it says so and names the re-export with `--terrain`.
- **Resume.** A resumed chain imports and classifies each dam once more after updating to 3.10.84 (its earlier import used the terrain), and again whenever `NDBREACH_HECRAS_DEPTH_BASIS` or the dam's `HEC_TERRAIN` changes. It does not run the Runner's HEC-RAS stage again. So for a Linux stage, set the variable before that stage runs, or re-export the plan with `--depth-basis terrain`. A re-export is used only when the import runs again: a resumed chain keeps the import as already done (its resume check does not look at `_hecras/reexport_*`). To have it run again, change `NDBREACH_HECRAS_DEPTH_BASIS` or the dam's `HEC_TERRAIN`. Unticking *Skip stages already done* (*Keep the stages already done* in the chain window) runs every stage of the dam again, the HEC-RAS stage too, and that new run replaces the results the re-export was made from, so the re-export is no longer used.

## HEC-RAS per-pixel depth (Runner 3.10.79 to 3.10.83 default) and re-exporting a finished run (#173)
**Runner 3.10.84 made the cell minimum the default again** (previous section). This section explains why 3.10.79 moved to per-pixel depth, which is now an option, and how to re-export a finished run on either basis.

**Who needs this.** Anyone who wants per-pixel depth for a HEC-RAS run, or who has HEC-RAS results exported by 3.10.79 to 3.10.83 (per pixel). This covers the depth, the flooded area, the structure counts and the hazard class that Hazard worked out from those rasters. ANUGA and LISFLOOD-FP results aren't affected.

**Why 3.10.79 moved to per-pixel depth.** HEC-RAS works on large cells (150 ft on DWR-2801), and each cell has one water surface. The Runner turns those cells into 30 m pixels for the depth raster. Before 3.10.79 it took each pixel's depth as the cell's highest water surface minus the *lowest* ground point anywhere in that cell (the cell minimum). So if a cell had a ditch, a stream channel or a culvert outlet in it, every pixel in the cell got the ditch's depth, even where the ground was a few feet higher. The wet area and the 0.1 ft arrival time used the same depth. Compared with per-pixel depth:
- **Depths were higher** across most cells that hold a low spot.
- **The flooded area was larger**, because pixels on higher ground counted as wet or at 1 ft or more.
- **Structures, roads and rail came out deeper**, so they could land in a worse danger zone or count as flooded.

3.10.79 treated this as an error in how the Runner read the results (the HEC-RAS model itself is the same on both bases). Runner 3.10.84 went back to the cell minimum as the conservative default; see "HEC-RAS depth: the cell minimum was the default (Runner 3.10.84 to 3.10.91, Hazard 2.18.63)" above. Runner 3.10.92 made per-pixel terrain the default again.

**DWR-2801, on the area both models cover (51,387 ac):**

| | Cell minimum (before 3.10.79; 3.10.84 default) | Per pixel (3.10.79 to 3.10.83 default) | ANUGA |
|---|---|---|---|
| Area at ≥ 1 ft | 5,060 ac | 1,923 ac | 1,960 ac |
| Area at ≥ 0.1 ft | 17,420 ac | 8,843 ac | 6,718 ac |
| Wet area | 18,727 ac | 10,657 ac | 8,290 ac |

The 2 lethal and 16 judgment structures that made HEC-RAS's ACER TM 11 class High came from the cell-minimum depth. When the depths were worked out from the terrain, all 25 of HEC-RAS's zone 1 and 2 structures came out below 3 ft. The two models still don't agree on everything: HEC-RAS arrives earlier at Casselton and loses more volume. Those differences are real and the depth basis doesn't change them.

**What the per-pixel basis does** (the 3.10.79 to 3.10.83 default; an option from 3.10.84). Each pixel gets the highest water surface of the HEC-RAS cell it falls in, minus the ground under that pixel. The ground is the terrain the HEC-RAS model used, averaged onto the 30 m grid. Depth never goes below 0. The wet area, the water surface, velocity and time-of-max rasters, and the 0.1 ft arrival time all use this depth. Arrival is worked out pixel by pixel: it's the first time the cell's water surface over time, minus that pixel's ground, reaches 0.1 ft, interpolated between output times. A pixel that reaches 0.1 ft only between two output times gets the cell's time of the maximum instead. If a pixel inside the model has no terrain, the cell-minimum depth is used there, and a note gives the number of pixels.

**Check which method a run used.** Open `DAM_FOLDER/_hecras/hecras_stage.json` and look at `depth_basis`:
- `"terrain"`: per-pixel depth (the 3.10.79 to 3.10.83 default; from 3.10.84 only when asked for).
- `"cell_min"`: the cell minimum. From 3.10.84 this is the default. In 3.10.79 to 3.10.83 it means the Runner couldn't find the model's terrain GeoTIFF, and the run also logs a warning that starts "HEC-RAS depth is from each cell's minimum elevation". For per-pixel depth, re-export it with `--depth-basis terrain` (and `--terrain` if the re-export can't find the terrain).
- **No `depth_basis` key:** the run was made before 3.10.79, and its depth is the cell minimum, the 3.10.84 default. Re-export it only for per-pixel depth.

To check from a terminal: `python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('depth_basis', 'missing: before 3.10.79'))" "DAM_FOLDER/_hecras/hecras_stage.json"`

**Re-export an old run (no model run).** The re-export reads the finished plan HDF (`.p01.hdf`) and the terrain again. HEC-RAS doesn't run again.
- **Command line:** `python3 DamSafety_Runner/scripts/ndbreach_cli.py hecras-reexport DAM_FOLDER --depth-basis terrain` for per-pixel depth.
- **Python:** `hecras_engine.reexport_hecras_results(run_dir, depth_basis="terrain")`
- **What it writes.** It writes `Depth (Max).tif`, `Velocity (Max).tif`, `Arrival Time.tif`, `WSE (Max).tif` and `reexport.json` to a new folder, `DAM_FOLDER/_hecras/reexport_<UTC time>`. `reexport.json` records the inputs, `depth_basis`, any pixels without terrain (`no_terrain_cells`) and the areas on each basis it could make (`areas_by_basis`; `areas_new` is the basis written). From 3.10.84 it also records the size and time of the plan HDF it read (`results_hdf_stat`). The command also prints the areas.
- **It doesn't touch your existing results.** The rasters in the dam folder stay as they were. It stops if the output folder already holds any of these files, unless you add `--overwrite`.
- **Options.** It finds its inputs in `hecras_stage.json` and the HEC-RAS project, and the options override them:
  - `--out DIR`: the output folder.
  - `--hdf`: the plan HDF.
  - `--terrain`: the terrain GeoTIFF. The default is `<project>/Terrain/*.tif`, not HEC-RAS's processed `Terrain.*.tif` copies.
  - `--grid`: the raster whose grid to write on. The default is the dam folder's `Depth (Max).tif`.
  - `--terrain-z`: the terrain's elevation unit, `feet`, `us_feet` or `meters`. The default is read from the raster.
  - `--t0-hr`: the plan hour that arrival counts from.
  - `--arrival-depth-ft`: the arrival depth. The default is 0.1 ft.
  - `--depth-basis`: `cell_min` or `terrain` (3.10.84). The default is `NDBREACH_HECRAS_DEPTH_BASIS`, else `cell_min`.
- **After re-exporting**, run Hazard again on the new rasters. Point its depth, velocity and arrival inputs at the files in the `reexport_<UTC time>` folder, or run Hazard's HEC-RAS plan import without a terrain: from Hazard 2.18.63 the newest current re-export of the plan decides (previous section). From 3.10.84 to 3.10.91 the cell minimum was the default, so a classification made from pre-3.10.79 rasters is on the default basis.

**HEC-RAS import tool.** The Runner's HEC-RAS import tool has an optional **Terrain** input ("Terrain the HEC-RAS model used"). From 3.10.84 it also has a **Depth basis** (cell minimum by default); per pixel needs the Terrain.

**Also fixed.** Arrival times for points with long time series used to fail with an error (a name clash in `_first_reach`). This happened when a series had more output times than one read block.

**Not changed here.**
- **The installed nd Runner 3.21.0** has the same depth line (`nd_breach_runner/core/hecras.py`). Its source is on the archived `archive/nd-plugins` branch, so fixing it would need a separate PR.
- **Hazard's own HEC-RAS import** (`DamSafety_Hazard/rasimport.py`) wasn't part of #173. Since Hazard 2.18.61 its arrival time uses the same depth as its depth raster, and since 2.18.63 the newest current Runner re-export of the plan decides when no terrain raster is given (previous section).

## HEC-RAS: bands of small cells along roads, rail, structures and breaklines (Runner 3.10.76)
**What it does.** The HEC-RAS 2D area gets rows of small cells, with cell faces on the line, each side of every road, railway, culvert / bridge connection line and extra breakline: by default 2 rows of 50 ft cells each side (3 rows of 20 ft before Runner 3.137.0), then the cells grow by at most 1.5x per row (never more than 2:1) to the normal cell size. Each banded road / rail / breakline is written to the `.g` as a BreakLine (`Band road 1`, `Band rail 1`, ...) with CellSize Min = the band cell and Near Repeats = the rows, so HEC-RAS keeps them if you regenerate the mesh. Structures keep their Connection line (and the 3.10.75 face check).

- **Where.** Only in the area the Runner run flooded plus 500 ft (`NDBREACH_BAND_EXTENT=all` for the whole 2D area). Pieces stop short of the perimeter, the dam line and the breach cut, whose own rows are unchanged. Where lines cross, the structure keeps its rows over the road, the road over rail and breaklines; two lines closer than the band share one set of rows.
- **Settings** (run options or environment variables; a run option wins):

| Option | Variable | Default | |
|---|---|---|---|
| `line_bands` | `NDBREACH_BAND` | `on` | `off` = the 3.10.75 geometry |
| `band_cell_ft` | `NDBREACH_BAND_CELL_FT` | 50 (20 before 3.137.0) | the band cell (ft) |
| `band_rows` | `NDBREACH_BAND_ROWS` | 2 (3 before 3.137.0) | rows each side (0 = off) |
| `band_grading` | `NDBREACH_BAND_GRADING` | 1.5 | growth per row after the band (above 1, at most 2) |
| `band_classes` | `NDBREACH_BAND_CLASSES` | `road,rail,structure,breakline` | also `channel` (the flow path, in place of the channel breaklines) |
| `band_extent` | `NDBREACH_BAND_EXTENT` | `wet` | or `all` |
| `band_wet_pad_ft` | `NDBREACH_BAND_WET_PAD_FT` | 500 | the pad around the wet area |
| `band_lines` | `NDBREACH_BAND_LINES` | none | line files (shp, gpkg, ...) of more breaklines, `;;` between files |

- **The 2 rows x 50 ft band is the default from Runner 3.137.0** (a band about 290 ft each side in all, cells 50 ft along the line). `NDBREACH_BAND_CELL_FT=20` with `NDBREACH_BAND_ROWS=3` brings back the earlier 3 rows x 20 ft band.
- **Cost.** More cells and smaller cells. These figures were measured when 3 rows x 20 ft was the default: on DWR-2801 (421,317 cells) 3 x 20 ft (wet area, roads + rail + structures) adds about 52 % (643k cells) and 2 x 50 ft, now the default, about 12 %. On Absaraka (65,478 cells) +121 % and +28 %. Over the whole 2D area (`all`) DWR-2801 would be 2.0M cells with 3 x 20 ft. The 20 ft cells are no smaller than the breach cells (about 20 ft), so the smallest cell does not change; a run takes longer about in proportion to the cells.
- **ANUGA (gmsh meshes only, off by default).** `NDBREACH_ANUGA_BAND=on` asks gmsh for 6.1 m triangles within 18.3 m of the road / rail embankment lines, breaklines and culverts (`NDBREACH_ANUGA_BAND_CELL_M`, `NDBREACH_ANUGA_BAND_DIST_M`). On DWR-2801 that is about +184k triangles (+58 %) and a ~3x smaller smallest triangle, so ANUGA's time step falls to about 2/3 and the run takes about 2.4x as long. 15.2 m / 30.5 m (the 2 x 50 ft equivalent) costs almost nothing.
- A HEC-RAS package built before 3.10.76 has no bands: rebuild it to get them.

## HEC-RAS: stack limit, OpenMP thread stacks, structure lines on cell faces, connection names (Runner 3.10.75)
- **Stack limit.** On Linux the Runner starts RasUnsteady with the stack limit raised (unlimited, or the hard limit if your system does not allow unlimited); a large 2D area (DWR-2801, 421k cells) crashed under the default 8 MB with exit 174. The compute log line `HEC-RAS compute: stack limit for RasUnsteady ...` says what was set. If it says the hard limit and RasUnsteady still exits 174, raise the hard limit (`ulimit -Hs`, `/etc/security/limits.conf`) for the account that runs it.
- **OpenMP thread stacks.** RasUnsteady's Intel OpenMP worker threads have their own stacks (4 MB by default), which `ulimit -s` does not change; DWR-2801 crashed there (exit 174 at PROGRESS 0.50) with the main stack unlimited. The Runner sets `KMP_STACKSIZE=1g` and `OMP_STACKSIZE=1g` for RasUnsteady (Linux, under Wine and on Windows). A value you set in the environment yourself is kept; `NDBREACH_HECRAS_OMP_STACKSIZE` (e.g. `2g`) changes the default, `off` sets neither. The compute log line `HEC-RAS compute: OpenMP thread stacks for RasUnsteady ...` and `run_report.json` (`hecras_time_limit.omp_stacksize`) show what was used. Each OpenMP thread can reserve that much address space (it is reserved, not used, until needed).
- **Structure lines on cell faces.** Each culvert / bridge / weir connection line now gets cell faces along all of its length, also when it is shorter than the cell; the cells near short lines are a little smaller (on DWR-2801 well under 1 % more cells). The build checks how much of each line lies on the faces HEC-RAS will make: under 90 % is a warning in the log and `STRUCTURES_README.md` ("Connection lines on cell faces"); a line with none (under 1 %) stops the build with the list of lines, since HEC-RAS stops on it later ("The SA 2D Connection at ... has an error with the connection"). Set the HEC-RAS option `structure_align_check` to `warn` to write the package anyway. Two connection lines close together can still flag each other; move or drop one.
- **Connection names.** HEC-RAS refuses some characters in a connection name (`/` in `OSM way/254643464`, `,`, `=` ...) and keeps 16 characters. They become `_`, names are cut to 16 characters and made unique (`OSM way_254643 2`), and `STRUCTURES_README.md` lists each renamed connection with its original name ("Renamed for HEC-RAS").
- A HEC-RAS package built before 3.10.75 keeps its old geometry: rebuild it to get the new faces and names.

## HEC-RAS: depth from the terrain, re-export of a finished run (Runner 3.10.79)
- **From 3.10.84 per-pixel depth is an option, not the default** ("HEC-RAS depth: the cell minimum was the default" above); from 3.10.92 it is the default again.
- **Depth.** In 3.10.79 to 3.10.83 the HEC-RAS depth raster was each 30 m grid cell's water surface minus the ground under that grid cell: the nearest HEC-RAS cell's max WSE (flat over the cell) minus the run's terrain averaged onto the grid, never below 0. Before 3.10.79 it was the WSE minus the cell's lowest point, so a 150 ft cell holding a ditch was the ditch's depth everywhere. The wet area, WSE, velocity and arrival time (first 0.1 ft) follow this depth. On DWR-2801 the >=1 ft area fell from 5,060 to 1,923 ac (ANUGA 1,960).
- **Re-export an old run.** `python3 DamSafety_Runner/scripts/ndbreach_cli.py hecras-reexport DAM_FOLDER` reads the finished `.p01.hdf` and the terrain and writes `Depth (Max).tif`, `WSE (Max).tif`, `Velocity (Max).tif`, `Arrival Time.tif` and `reexport.json` (old and new areas) to `DAM_FOLDER/_hecras/reexport_<time>`, without rerunning HEC-RAS. `--out DIR` picks the folder; existing outputs are never replaced unless you add `--overwrite`. `--hdf`, `--terrain`, `--grid`, `--t0-hr` and `--arrival-depth-ft` override what it finds; from 3.10.84 add `--depth-basis terrain` for per-pixel depth. From Python: `hecras_engine.reexport_hecras_results(run_dir)`.
- The HEC-RAS import tool has an optional **Terrain** input; from 3.10.84 its **Depth basis** is the cell minimum by default, and per pixel needs the Terrain.

## Hazard zone colours match the ND Dam Safety Standards (#126, Hazard 2.18.46, Runner 3.10.51, Screening 0.17.34)
**What changed.** Every ACER TM 11 danger-zone graphic now uses the colours of the ND Dam Safety Standards, Policy REG_05.2026 (effective 04/01/2026), Figure 5.1 (houses, p. 21) and Figure 5.2 (mobile homes, p. 22): [the policy document](https://www.dwr.nd.gov/reclink/4dcgi/GetPolicyDocument/16). The standard names no colours, so they were sampled from the published figures.

| Zone (legend label) | Colour now | Map styles before #126 | Review charts before #126 |
|---|---|---|---|
| HIGH DANGER ZONE | #EF9897 (light red) | #F44336 | #f4b6b0 |
| JUDGMENT ZONE | #F9F4A3 (pale yellow) | #FFEB3B (legend said "JUDGEMENT ZONE") | peach #fbe7b5 |
| LOW DANGER ZONE | #C4E0AD (light green) | #4CAF50 | nearly white #e8f3e8 |

The old map styles were drawn at 75 % opacity, and the Hazard chart sign-off overlay left the low zone white (unfilled); it's now filled.

- **Where you see them:** the zone rasters (`Hazard_Foundations.tif`, `Hazard_MobileHomes.tif`, `Hazard_Vehicles.tif`, style `acer_zones.qml`), the zone points (`acer_zone_points.qml`), the Hazard chart sign-off overlay, and the Runner / Screening review charts and their legends. The QML styles are the same in Hazard, Runner and Screening.
- **What didn't change:** the depth-velocity breakpoints, the classes and the stored field values (`HIGH` / `JUDGMENT` / `LOW`). The dam hazard-class colours (High / Medium / Low) aren't ACER zones and are unchanged.
- `tools/ci_checks.py` ("zone colours (REG_05.2026)") checks every copy of the colours, so a style that drifts from the standard fails the checks.

**Tip: let the basemap show through the zone layers.** The zone styles are now fully opaque (opacity 100 %; it was 75 %, which lightened the colours away from the figures). Over aerial imagery that hides the buildings and roads under a zone. To see them:
- **Zone rasters:** *Layer Properties > Transparency > Global opacity*, or the opacity slider in the *Layer Styling* panel. About 60-70 % keeps the zones readable and shows the imagery.
- **Zone points and other vector layers:** *Layer Properties > Symbology > Layer Rendering > Opacity*.
- This only changes how the layer is drawn in your project, not the files or the class.
- Lower opacity lightens the colours, so they no longer match Figure 5.1 / 5.2 exactly. For a figure that a reviewer will compare with the standard, set the zone layer back to 100 % (or right-click the layer, *Styles > Default*, to reload the plugin style).

## ANUGA: the first dry-domain step is capped while the hydrograph flows (#208, Runner 3.10.94)
**Why.** On a dry domain ANUGA has no CFL limit, so its first internal step could be the whole 300 s yield step. The breach inflow was booked for that whole step at once, and the domain gained more water than the hydrograph gave it (DWR-3034's G5 volume check: +4.61 %, traced to that first step).

- **The cap.** While the hydrograph still flows, ANUGA's step is held to min(the median hydrograph interval, the run duration / 100, the yield step), never below 0.5 s. The old limit comes back at the first yield after the hydrograph ends, so the rest of the run is not slowed.
- **Override.** `NDBREACH_ANUGA_INFLOW_MAX_DT` = a number of seconds uses that cap instead; `0` or `off` gives the old behaviour.
- **Where to see it.** The run log has `PROGRESS 0 inflow step cap: … s until t=…s`, and the volume balance records `inflow_step_cap`. The test `DamSafety_Runner/tests/test_anuga_inflow_step_cap.py` shows a volume ratio of 1.0000 with the cap and 1.2000 without it.
- **Older runs.** ANUGA runs made before 3.10.94 (main fafc569) can carry this first-step gain. Re-check G5 on a rerun rather than on the old result.

## Culvert inverts against the LiDAR channel bed, culvert losses, opt-in bed floor (#210, Runner 3.10.96)
**The channel bed.** When the Runner checks a culvert's inventory inverts against the LiDAR (`reconcile_inverts`), each end's bed is now also read on a 1 m grid along the culvert line, up to 30 m out past the end (`structures.channel_bed`). That channel bed is used instead of the disc at the end (`structures.end_bed`) when it reads at least 0.15 m (about 0.5 ft) lower; otherwise, or if the 1 m read fails, the disc is used as before. On DWR-3034 the 3 m disc read the toe slope, not the channel.

**Runner 3.11.1 (#218): the channel bed on a sloping channel.** In 3.10.96 - 3.11.0 the channel bed was the lowest ground up to 30 m out, which on a sloping channel read the downstream bed low by up to slope x 30 m (2 % -> about 2 ft) and rejected correct inventory inverts. From 3.11.1 the channel's slope is fitted over the 30 m (`structures.thalweg_profile`, `channel_slope`, Theil-Sen), each thalweg point is carried back to the end along it, and the bed is the 10th percentile over the first 10 m. The ANUGA culvert bed notes give feet as well as metres.

- **Tolerance.** Inventory inlet / outlet elevations are kept when they are within `S_INVERT_TOL_FT` (default 3 ft, an advanced Processing setting: "Structures: inventory inlet / outlet elevations are used when within this of the LiDAR bed at each end (ft; YOUR value)…") of the LiDAR bed at each end.
- **What the check does** (now against the channel bed): both ends within the tolerance - the inventory inverts are used as given; both ends off by about the same amount (within 1 ft of each other) - taken as a datum shift, both moved by the mean offset onto the LiDAR (slope kept); otherwise - the LiDAR bed at both ends (the inventory values kept for the report). The structure's note says which.
- **Culvert losses.** A structures layer field named `losses`, `loss_coef` or `k_loss` (any case) sets the ANUGA culvert loss coefficient. Allowed range 0-10; an empty value keeps the default 1.0; a value outside the range is ignored, with a note.
- **Bed floor (opt-in, off by default).** `NDBREACH_CULVERT_BED_FLOOR` = `off` (default; unset, empty, `0`, `no`, `false` and `none` also mean off), `enquiry` (raise an invert that is below the bed the operator reads its head on to that bed) or `channel` (raise it to the LiDAR channel bed at that end, or the enquiry bed where there is none). Any other value stops the run with an error. There is no window or Processing setting for it. With it off the job and culvert specs are the same as before. Whether it should be on by default is still PierreD's call (DWR-3034 REVIEW §9.9 Q2).
- **Where to see it.** The run log names an invert that is well below its enquiry bed (it sees water on a dry end) and any end raised by the floor. `operator_volumes.csv` next to the ANUGA results (and `operator_volumes` in the stats) records what each culvert / bridge operator removed and added at each yield; per-end records are under `culvert_enquiry` … `ends`.

## Offline-only runs say why Microsoft footprints are missing (#211, Hazard 2.18.68)
Message only; nothing is fetched or classified differently. In offline-only mode (`ND_DAM_HAZARD_OFFLINE_ONLY` or the offline-only setting) Hazard makes no internet requests, and the offline data pack never carries Microsoft building footprints. The run log and the building-geometry note (DATA SOURCES / judgment) now say: "offline-only mode is on (no internet requests) and the offline data pack never carries Microsoft footprints - turn offline-only off for this run (ND_DAM_HAZARD_OFFLINE_ONLY=false) to download them". Before, the note said the download had failed.

## Crossing depth in the 1 m channel (#212, Hazard 2.18.69)
Every wet bridge, culvert and low-water crossing of a Runner result also gets the depth in the channel on the run's 1 m DEM: WSE (Max) minus the lowest 1 m ground within 50 ft (`CROSSING_RADIUS_FT`) of the crossing. It uses the same `WSE (Max).tif` and `run_report.json` DEM as the 2.18.65 crown check.

- **New fields** in `Bridges_Culverts_Crossings`, after `Source`: `Channel_Depth_1m_ft`, `Channel_Bed_ft` and `Channel_Basis` ("WSE (Max) - lowest 1 m ground within 50 ft", or "no 1 m channel depth: …" with the reason: a HEC-RAS plan, your own rasters, an older run, the crown check off, or a geographic CRS).
- **Unchanged:** `Max_Depth_ft` is still the 30 m 'Depth (Max)' cell, and it still decides Flooded and Charged. DWR-3034's ford read 3.24 ft on its 30 m cell and about 9.4 ft over the 1 m channel bed.
- Whether the 1 m channel depth should decide fords is a policy question for PierreD; until then, read it as information.

## Aerial imagery under the report, map book and QA maps (#213, Hazard 2.19.0, Runner 3.11.0)
**Sources, in order.** ND DWR NAIP 2025 (WMS, requested in the map's CRS), then Esri World Imagery, then USGS imagery. The first that answers is used; a timeout, an HTML / XML page or a blank picture moves on to the next. Hazard skips NAIP where the map lies outside the NAIP 2025 flight-date seamlines. Esri street and town labels are drawn above the flood, only over online imagery. A credit line under each map gives the source, the resolution, the flight date(s), the labels, the CRS and the plugin version.

**Hazard (report and EAP map book).**
- On by default. In the **Classify** tab, section **Mobile homes, sampling speed, sensitivity, EAP extras — all optional**: **Aerial imagery under the maps of the PDF report and EAP map book** (`report_imagery`, on), **Street and town labels over the maps** (`basemap_labels`, on) and **Imagery source:** (`basemap_source`: *Automatic (NAIP 2025, then Esri, then USGS)*, or *Only* one source). The flood's opacity over imagery is `basemap_opacity_flood` (0.65), in the settings file / profile only.
- Labels (Hazard 2.19.1, #218): the labels are drawn only when one label tile answers within 3 s (`basemap.label_checks`, cached), so an unreachable label service no longer makes each map export wait about 2 minutes; the credit and DATA SOURCES name labels only when they are on the maps, and a failed label service is listed under "not used". A service check that ran to its timeout says it timed out.
- The data-source file accepts `AERIAL_SOURCES`, `AERIAL_SOURCE_ORDER` and `AERIAL_LABEL_URLS`; an older `AERIAL_IMAGERY_URL` is still read.
- DATA SOURCES in the summary gets a "Map base:" line.
- Fast runs and ensemble members keep imagery off.
- Offline means the offline-only setting is on, an offline data pack is set or found, or `ND_DAM_SUITE` is set, or `ND_DAM_OFFLINE` is 1 / true / yes / on (from Hazard 2.19.1; before, any value, even `0` or `false`, meant offline). No request is made. The map uses the pack's own imagery (`<pack>/imagery/*.tif`, `*.tiff` or `*.mbtiles` covering the map), else a hillshade of the plan DEM, else no base map, with a note. So a machine with an offline pack never fetches web imagery for its reports (the PR asked PierreD to confirm this rule).
- The Review tab's "Aerial imagery when zooming" is unchanged (one USGS address).

**Runner (QA maps).**
- `qa_inflow_map.png` and `qa_depth_map.png` are drawn over the same sources, with labels, a scale bar (m and ft), a true-north arrow and the credit line.
- **QA base map** (Processing, advanced: `QA_BASEMAP`; run JSON / CLI `qa_basemap`): *Auto (aerial imagery; hillshade when offline)* (default), *Aerial imagery* or *Hillshade only*. **Street and town labels on the QA maps (Esri reference)** (`QA_BASEMAP_LABELS` / `qa_basemap_labels`, on). A run JSON without these keys runs as Auto. *Aerial imagery* warns when it has to fall back; Auto is silent.
- Offline (`ND_DAM_OFFLINE`, `NDBREACH_BASEMAP_OFFLINE` or `ND_DAM_HAZARD_OFFLINE_ONLY` true, or `ND_DAM_SUITE` set): the pack's imagery, else the DEM hillshade as before. The credit says which. Each map has a 30 s network budget, and a map never fails a run.
- Tiles are cached in your user cache folder (`%LOCALAPPDATA%`, `~/Library/Caches` or `$XDG_CACHE_HOME`, then `DamSafety/basemap_cache`), never in a run or input folder. Entries last 90 days and the cache is capped at 200 MB. `NDBREACH_BASEMAP_CACHE` sets another folder or `off`; `NDBREACH_BASEMAP_CACHE_MB` changes the cap. `NDBREACH_BASEMAP_ORDER` and `NDBREACH_BASEMAP_SOURCES` (JSON) change the sources.
- The basemap settings are not part of the result: changing them does not invalidate an ensemble's cached members.

**Network.** Hazard goes through QGIS's network settings (proxy, authentication, certificates). The Runner uses the QGIS proxy when one is set, else the system proxy, with the system certificate store plus `certifi`. Neither turns certificate checking off: a proxy that inspects SSL with a private certificate authority has to be trusted by the operating system or QGIS.

## Where the breach inflow goes in: the dam toe (Runner 3.13.0+, on main 1e3e2f7)

The Runner now puts the breach inflow at the dam's toe, at the lowest ground just downstream of the dam. Here's how it finds that point:

1. It reads the DEM on a 1 m grid (or at the DEM's own cell size, if that is coarser) along the full length of the dam line.
2. It searches a strip downstream of the dam line. The strip starts **5 m** out from the dam line and ends at **H x (downstream slope + 1)**, where H is the dam height in metres and the downstream slope is H:1V.
3. The downstream slope comes from, in this order: the run's own toe-slope setting (`inflow_toe_ds_slope_h`); the dam's DS_SLOPE (single dam) or F_DS (batch / CLI); the dam's DWR record (`downstream_slope` in DWR_dams); otherwise **3:1**, with a warning in the log. Only the toe search uses the DWR value. The breach model and the HEC-RAS embankment still use DS_SLOPE / F_DS.
4. The outer end of the strip is never closer than **15 m** and never farther than **150 m** from the dam line. The 5 m start is fixed; the 15-150 m limits apply to the outer end only.
5. The inflow is the lowest cell in that strip.

Two special cases:

- **Dam height not known:** the strip is 5-30 m, with a warning.
- **The lowest cell is still on the dam's face:** if the strip's lowest ground isn't at least 75 % of the dam height below the top of dam, the strip widens outward 10 m at a time (up to 60 m more, never past 150 m) until it reaches the toe. DWR-2801 needed this.

The run log shows the strip it used and how it worked it out. For example, DWR-4031 (20.7 ft = 6.31 m high, DWR slope 2:1) used a 5-18.9 m strip and its inflow was about 18 m downstream of the dam. DWR-2801 (27.5 ft, DWR 2.5:1) uses 5-29.3 m.

You can still choose an inflow point yourself (INFLOW_POINT); that overrides the search.

## Batch dams use their DWR dam line (Runner 3.20.13)

PierreD, 2026-11-17: "dam point should be at the center of the embankment in most all cases". His 41 placed points on the batch of 44 lie on DWR's dam line (a median 1.8 m off it), and all 44 dams have one in the pack (the guard below refuses two: DWR-2659 and DWR-4031). So the batch tools now use it.

**What it does:** the batch tool (*Run breach models for a layer of dams*), `ndbreach_cli.py batch` and the chain (which runs the batch tool for each dam, so PierreD's kit gets it with no change) take each dam's DWR dam line and use it as the dam line, exactly as DAM_LINES in *Model one dam*: the dam point goes to the line's centre (its length midpoint, then the highest ground across it, as before), the top of dam is read there, the crest is raised along the line only when `RAISE_CREST` is on (off by default from Runner 3.191.0; on before) and the breach inflow goes in at the toe band (3.20.12's side rules). The dam point check is then skipped ("dam line given").

**Where the line comes from:** the batch tool's *DWR dam lines* layer (DAM_LINES; the CLI's `layers.dam_lines`) when you give one, else your own DWR dam lines file in the suite data folder's `dwr/`, else the offline pack's `DWR_dam_lines` (found through the pack's `manifest.json`, whatever its file is called), else the pack named by `ND_DAM_HAZARD_OFFLINE_PACK`.

**How the dam's line is found:** by its DWR structure id: the *DWR structure id field* (advanced; CLI `batch.structure_id_field`), else a `structure_id` field, else the digits of a `DWR-2645` dam ID, else dam.json's `dwr_structure_id`, else the dam's NID (`NIDID`, `national_id`, ...) looked up in the DWR dams. An id like `DWR-2645` in the lines' id field matches too (on the dam side and the line side alike), and when a layer has more than one id field, `structure_id` comes first (then `structure_`, `structureid`, `struct_id`, `dwr_structure_id`, `dwr_struct`, `dwr_structure`, `dwr_id`). A DAM_LINES layer without a structure id field gives the nearest line. Pieces of one line that meet are joined; of two separate lines of one dam, the one nearest the point is used.

**When it is not used:**

- A crest line (CREST_LINE) is given: it wins. In a batch it is now matched by the dam's structure id too (before, the nearest line within 500 m), and a line matched by id is held to the same guard as the DWR line below: one that fails it is not used, the run warns `Crest line (CREST_LINE) of structure N not used: ...`, and the DWR line (if any) places the dam instead; the warning says which (`The DWR dam line is used instead (...)` or `The dam point is used as given (the dam point check may still move it)`). A neighbour's nearer line is never used in its place, and when the CREST_LINE layer has structure ids but no line for this dam, only a line without a structure id (a blank id, 0, or a name or NID in the id field) can be taken: another structure's line never is (the dam's DWR line or the dam point check then places it). The dam's own refused crest line is not counted as a neighbour's line by the dam point check.
- The line passes more than 500 m from the inventory point, its centre is more than 1000 m away, or it is degenerate (shorter than 10 m): the run warns `DWR dam line from the pack, structure N, not used: ...` and the point is used as given (the dam point check may still move it). DWR points are often far off: DWR-2899's correct line has its centre 569 m from the point but passes 426 m from it; DWR-2659's line is 7.2 km away and is refused. DWR-4031's 55 m line passes 506 m from its point and is refused too (6 m over the limit): check that dam's point by hand. This two-part rule (nearest point 500 m, centre 1000 m) replaces the centre-within-500 m rule first proposed, which would have refused DWR-2899's correct line.
- *Use each dam's DWR dam line* (USE_DWR_LINES) is off, the dam's `Use_DWR_Line` field is 0, the CLI's `batch.use_dwr_lines` is false, or `NDBREACH_DWR_LINES=off`.
- No pack, no `dwr/` file and no layer: as before 3.20.13. A lines file that cannot be read (a zero-byte or interrupted copy, a `.zip`, a `.shp` in the CLI without GDAL) is passed over for the next source; a batch never fails because of it. A lines file in a CRS that is not an EPSG code (an ArcGIS export in `ESRI:102039`, a custom CRS) is read in that CRS; one whose CRS cannot be read at all is reported once (`no DWR dam lines: ... is in a coordinate system that cannot be read`) and the dams run on their points. A `#`, `%` or `?` in the folder's name, or a Windows share path, is fine.

**Where to look:** the batch summary's `Dam_Line` column (`DWR line (the pack, structure 2645), 461 m, centre 266 m from the point`, `not used (...): ...`, `off (...)`, `no DWR line for structure N`), the `Dam line` row of `run_report.md`, and `dam_line` in `run_report.json`.

**Which centre:** before coding, three centres were compared with PierreD's 41 marked dams (median / 80th percentile distance to his mark): the length midpoint 28 / 73 m, the point over the deepest section 27 / 80 m, and the middle of the longest straight part 24 / 109 m. The other two improve the median but worsen the 80th percentile, and their gain comes from the 'move' marks (the screen's own suggested points); on the 16 points PierreD placed himself the length midpoint is best (23 / 71 m). So the length midpoint is kept. As 3.20.12 ran them the points were 146 m and 269 m away. Most of what is left is along the line: on 10 of the 12 dams still over 50 m PierreD's point is on the line (0.5-11 m off it) but 61-176 m from the middle of a 290-1035 m line. On three of them (DWR-2658, 10554, 2832) the embankment the dam point check finds was 3-17 m from his point; using it to pick the point along a long DWR line is a candidate for a later change.

**Inflow side check on a bent line:** the check that the flow trace runs away from the dam line now takes the line's direction at the part nearest the inflow, not the straight line between its ends. Many DWR lines are arched (DWR-3034's bows 61 m), and with the chord the check said `CHECK THE DAM POINT` for an inflow that was right. When a dam line is given, that warning now says to check the line rather than to give one.

**Finished dams:** the chain (and so the kit's `run-dams.sh`) runs the Runner stage of a dam finished by an earlier Runner once more on a resume, so it picks up its DWR line without `--redo` (the stage's fingerprint now has the placement rule, the DWR line switch and the dam point check override). When that rerun puts the dam point, the dam line and the breach inflow point where the recorded run had them (`dam_xy`, `crest_line_xy` and `inflow_point` `xy` in `run_report.json`, within 1 cm) and the chain's HEC-RAS stage is *Wait* or *Run* on Windows, the later stages (HEC-RAS build and run, hazard import, classification) are kept: a HEC-RAS model is not rebuilt, and a dam waiting for (or done with) a manual HEC-RAS run keeps its plan. With HEC-RAS *Skip* the classification runs again (it reads the Runner's rasters, which the rerun wrote again), and with *Run* on Linux the HEC-RAS run and hazard import run again (the Runner runs HEC-RAS itself). When the dam moved, the later stages run again as for any change to the Runner's result: the HEC-RAS model is rebuilt, a *Wait* dam waits for a new manual plan run of it and *Run* on Windows runs HEC-RAS again. With `NDBREACH_DWR_LINES=off` (or the batch row `USE_DWR_LINES` false in the chain's settings file; the row itself is not part of the fingerprint) the fingerprint is the earlier Runner's, so nothing reruns, unless a dam point check override is set (`NDBREACH_DAM_POINT_CHECK` or `DAM_POINT_CHECK`): the Runner then reruns once, and again whenever the override changes, with the later stages kept as above. With the DWR lines off and no override, a finished dam is not rerun for the dam point check's new Move default (dams that run do use it): set `NDBREACH_DAM_POINT_CHECK=move`, or use `--redo`, to rerun them with it. The batch tool's SKIP_DONE and the CLI's `batch.skip_done` still skip a dam whose folder holds a finished run: turn them off to rerun those dams with their line.

## Dam point check: the point is checked on the DEM (Runner 3.20.11)

Inventory dam points are sometimes not on the dam: on the pond, on a knoll beside it, or on the upstream face. With no dam line the Runner used to take the top of dam and the breach inflow from around that point. From 3.20.11 it first checks the point on the run's own DEM.

**When it runs:** only when the dam has no dam line (DAM_LINES), crest line (CREST_LINE), breach position, breach inflow point (INFLOW_POINT) or top of dam, the DEM is LiDAR (5 m or finer, cell size known) and the dam height is known. A top of dam the tool read from the DEM itself does not count as given.

**What it looks for:** hydro-flattened water (or a closed basin) within 400 m, and the embankment between it and the lower ground. The DEM is read at 2 m with average resampling, whatever resample method the run uses.

**What it does:**

- **The point is on the embankment, or nothing points to a problem:** the point is used as given.
- **The point is clearly off the dam, every check on the embankment passes, and the setting is *Move clear cases*:** the embankment is used as the dam line, exactly as if you had given it. The dam point moves to mid-crest, the top of dam is read there, and the inflow goes in at the toe on the side the embankment falls away from its pond. The first warning says `DAM POINT MOVED` and how far. With *Warn only* the point is kept and the REVIEW warning says the embankment would be used with *Move clear cases*.
  - "Clearly off" means the point is on the pond's water more than 30 m from the embankment, or it is more than 30 m from the embankment and the top read there is off by more than max(3 ft, a quarter of the dam height), or the inflow would land on the pond side of the embankment, or no inflow could be placed.
  - The checks are: flat water and a confirmed embankment whose low side is open ground (not another dam's dry reservoir), the right height (0.8-1.25 x the dam height), within 400 m, a clean crest line, not a ring, one pond at that level (tailwater does not count), the pond area, at most 3 x the inventory crest length, the normal pool, not another dam's embankment (another inventory point on the line, or nearer it and of its height), the point not on another ridge, not on the downstream side unless on the low ground there, the pond not between the point and the embankment, and an inflow 0.5-1.3 x the dam height below the crest.
- **The point is on the embankment but 10 m or more from the centre of the line found (3.20.13):** with *Move clear cases* it moves along the embankment to the line's centre (mid-crest), under the same checks; the first warning says `DAM POINT MOVED` and the batch column `moved N m (to the embankment's centre)`. If a check fails the point stays, with a note in the report only. With *Warn only* the report notes that *Move* would put it there.
- **Anything less:** the point is used as given. When it looks wrong, a `REVIEW: Dam point check` warning says why and where the embankment it found is. A point 50 m or more from a clean embankment of the dam's height gets that warning too.

**Where to look:**

- **The inflow QA map** shows the DWR point, the line found and the arrow between them.
- **The report** has a "Dam location" line in `run_report.md` and the docx, and a `dam_point_check` block in `run_report.json`.
- **The batch summary** has a `Dam_Point_Check` column (`moved 121 m`, `kept`, `review`, `off`, `skipped: ...`).
- **The found line** is in the dam folder as `inputs/dam_line_found.geojson`. If it is right, add it to your DAM_LINES (or use it as CREST_LINE): later runs then use it as given and do not depend on the check.

**Turning it off or down:**

- In **Model one dam** or the **batch tool**, set *Check the dam point on the DEM* (Advanced) to *Off* (as before 3.20.11), *Warn only* (check and warn, never move) or *Move clear cases* (the default since 3.20.13).
- In the **Runner window**, use Advanced > *Dam point check*.
- In the **CLI**, set `model.dam_point_check: off`, `warn` or `move` (the default since 3.20.13).
- **Anywhere**, the environment variable `NDBREACH_DAM_POINT_CHECK=off` (or `warn`, `move`) wins over the setting.

**Limits:**

- Water that is not hydro-flattened, a pond smaller than about a quarter acre, two flat levels (a seam between LiDAR projects), a ring dike or a lagoon, and a dam next to another dam's pond all go to review, never to a move.
- Batches and cascades pass the other dams nearby (with their height when the batch has a height field), so a point is not moved onto a neighbour's embankment. A single dam has no neighbours passed; the report then says the neighbour check was not made.
- The check adds about 3 s per dam it runs on.
- Validated on 2026-11-17 on the batch-44 dams and on 81 other DWR dams (2 m 3DEP). With *Move clear cases*, one hold-out dam (DWR-2713) moved 30 m past the end of its dam line onto a side dike of the same pond (2 wrong moves of 43, both DWR-2713); that is why 3.20.11 shipped *Warn only*. From 3.20.13 *Move clear cases* is the default again (PierreD, 2026-11-17: "dam point should be at the center of the embankment in most all cases"), and a batch dam with a DWR dam line uses that line instead (next section), so the check runs only on dams without one. Not yet checked on the 1 m statewide DEM.

## A house in the judgment zone makes the dam MEDIUM (Hazard 2.22.0, Runner 3.13.0, Screening 0.18.0; #241)

PierreD's rule (10/30/2026): any house in the ACER judgment zone is labeled **medium hazard**, in every plugin set and in Crest.

- A habitable structure between the ACER judgment line and the high-danger line makes the dam **ND MEDIUM**.
- A house above the high-danger line still makes the dam **HIGH**.
- The old behaviour (count judgment-zone houses as probable loss of life, which gives HIGH) is still there as an option. It is **off by default**:
  - Hazard Classify tab: "ND: count ACER judgment-zone houses as probable loss of life (HIGH) - old option".
  - Processing: `ND_JUDGMENT_HIGH` (default False).
  - Setting / dam state: `nd_judgment_as_probable` (default False).
- The TM 11 setting `JUDGMENT` / `judgment_as_probable` ("judgment-zone persons count in lives in jeopardy") is separate. It only affects the ACER TM 11 class and still defaults to on.
- A Runner chain classification doesn't pass `ND_JUDGMENT_HIGH`, so it always uses the default (MEDIUM).

Example: DWR-4031 (Washek), 10 m toe run. House 16775's centroid is below the judgment line, but its northwest corner cell is in the judgment zone. The class of record is MEDIUM (PierreD, Oct 30, 6:11 PM CDT: "Would be medium hazard and judgement call for engineer").


## NoData receptors on coarse grids (Hazard 2.24.9, Screening 0.19.7, Runner 3.17.13, Hazard Lite 0.2.1)

When a structure, road or rail receptor sits on a NoData cell next to water, the path depends on the depth-grid cell size (the larger side, converted to metres; `NODATA_NEIGHBOURHOOD_MIN_CELL_M = 20` m, strictly greater than):

- **Coarser than 20 m:** the peak depth and peak velocity come from wet cells in the 3×3 neighbourhood (and the footprint, if there is one). The two peaks may come from different cells. Sampling is recorded as `neighbourhood` and the receptor is flagged `nodata_neighbourhood` for review.
- **20 m or finer:** the NoData cell is still scored dry (`sampling=centre_nodata_dry`) and flagged for review (`nodata_dry_review`). The dry receptor is listed so it can be checked.
- A finite 0 is always dry, even when a neighbour is wet.

The path, the 20 m threshold and the cell size are written to the existing Sampling / Notes fields (no new CSV columns). The same rule is used in Hazard, the Screening/Runner `nd_hazard` sampler, Runner receptor summaries, and Hazard Lite.

## Scenario choices: starting pool, auxiliary spillway, flood with no breach (Runner 3.19.0)

Nothing changes unless you choose it: a sunny-day run starts at the top of dam with a piping
breach (ND 5.1.1). Those two presets come from the shared defaults file (*Plugins → Dam safety →
Shared defaults…*, DamSafety Core 1.2.0): change "Sunny-day breach: starting pool" there to
Normal pool and every run tool, the batch and the wizard open with Normal pool chosen. A single
run can still be changed either way in its dialog; the run report and dam.json say which pool
was used.

| You want | Set |
|---|---|
| Sunny day from the normal pool | Scenario = Sunny day; 'Sunny day: the pool when the breach starts' = Normal pool; Normal pool elevation; Top of dam elevation |
| Sunny day from another elevation | the same, with 'An elevation I state' and 'Sunny day: starting pool elevation' |
| An overtopping breach | Breach = an overtopping method. With no inflow the pool cannot be above the crest, so for a real overtopping failure use the flood scenario |
| PMF with a breach | Scenario = Flood; inflow CSV; spillway rating and/or normal pool; when the dam fails (highest pool, a time, a pool elevation) |
| PMF with no breach | Scenario = Flood, NO breach; the same inflow and spillway inputs |
| An auxiliary spillway in either flood scenario | Auxiliary spillway crest elevation and crest length (weir coefficient 2.6 unless you state one) |

- The stated pool is kept as its depth below the top of dam, so both elevations must be on
  the same datum and the top of dam must be given (a DEM-estimated crest is refused).
- A sunny-day run from a lower pool uses the storage at that pool in the breach equations and
  says in the report that it is not the ND 5.1.1 case.
- The no-breach flood is the routed outflow, put into the model at the toe of the dam. Its
  summary says the dam does not fail, so the Hazard model check warns before classifying
  from it. Compare it with the breach run for the incremental effect; the Flood scenario
  already does that comparison in one run.
- Batch: 'Sunny day: the pool when the breach starts' offers the top of dam or the normal
  pool field; a dam with no normal pool or no top of dam fails with a message instead of
  running from the top of dam.

## Running several dams at the same time (Runner 3.20.0)

One dam gains little from more model threads, so the way to shorten a long batch is to run dams side by side.

**In QGIS.** Open *Run breach models for a layer of dams (batch)* and set **Dams run at the same time** above 1. Each dam then runs in its own background worker, and the cores are shared equally between the workers. Four cores and two workers gives each dam two threads. Set **Threads** yourself if you want a fixed count for each dam. The results are the same as running one dam after another, and `Batch_Breach_Runs.csv` lists the dams in the layer's order, after the rows kept from earlier batches.

**The batch table.** `Batch_Breach_Runs.csv` is written after each dam. It keeps the rows of earlier batches in the same dams folder. A dam that runs again replaces its row, also when the new run fails. A dam skipped as already run has Status `skipped` and the numbers of its own run report (Minutes stays empty). A second row of the layer with the same dam ID is then listed without numbers. A dam whose flood run failed or was stopped is not skipped: it is run again. So is one whose HEC-RAS stage failed, where the models include HEC-RAS. A dam that failed before its flood run started (a missing height, for example) keeps its earlier finished results and is skipped; turn the skip option off to run it again. Give every dam an ID: one without is known by its row number, so its old row and folder are wrong once rows are added or moved. If the table is open in Excel, the log says it was not updated and the batch goes on. Close it and run the batch again with the skip option on to bring the table up to date.

**Without QGIS.** `ndbreach_cli.py batch DAMS.csv CONFIG.json --workers 3`.

**How many.** Start with half the number of cores. Each worker holds its own grid in memory, so use fewer if the computer starts to swap.

**What you need for the QGIS workers.**

- The dams layer, the DEM and every other layer must be files. A temporary layer has to be saved first.
- `qgis_process` must be found. It ships with QGIS; set the environment variable `NDBREACH_QGIS_PROCESS` to its full path if the log says it was not found.
- The workers open the same QGIS profile as your session, so they see the same plugins and settings. A suite setting that only the open project overrides is not seen by a worker, so the batch then runs one dam after another.

When workers cannot be used the log says why in one line and the batch runs one dam after another, exactly as before. The output **How the dams were run** (`MODE`) records which it was.

**Where to look when a dam fails.** Its row says so, as before. When the worker itself stopped (a crash, the time limit), the row's message names the worker's log in `<Dams folder>/_batch_workers/`. **Workers: stop a dam's worker after this many minutes** sets a time limit for each dam; the default is no limit.

The batch chain (Screening to Runner to HEC-RAS to Hazard) still takes one dam at a time.

## Try the sample dam (Core 1.3.0, Data 1.11.0, Runner 3.20.1)

The quickest way to see the suite work is to run it on the dam it ships with.

1. Open *Plugins → Dam safety → Dam suite home…* and click **Try the sample dam…**. The empty Runner window points there too.
2. If no Dams folder is chosen yet, the window offers the default one.
3. The sample is copied from the offline pack. If the pack has none, the window asks first and then downloads the terrain from the USGS (up to about 29 MB; often about half that, because the service compresses it; a minute or two). Clicking the button again cancels the download, and the next try goes on from the parts it already has.
4. The window asks whether you want a **quick first try: 30 m cell, first 6 hours**. Say yes the first time. The breach Runner then opens with the Dams folder, the dam and its terrain filled in, and a message lists the four settings it changed.
5. Run the breach model, then classify it in DamSafety Hazard, as for any dam.

**The dam.** Swan Buffalo Detention Dam 12 near Absaraka in Cass County (DWR-2801, NID ND00199): 27.5 ft high, 1,615.5 ac-ft, top of dam 1,069.117 ft. It sits on a flat plain, which is the hard case for a breach model: the flood spreads over many square miles and keeps creeping for a day or more, so the model area and the simulated time both grow as the run goes.

**What the quick first try sets**, in the Runner window (open *Advanced* to see them):

![The breach Runner on the sample dam, Advanced open, with the quick first try's four values](img/guide/runner_sample_quick_try.png)


| Setting | Quick first try | The window starts with | Why |
|---|---|---|---|
| Grid size (m) | 30 | 10 | Nine times fewer cells. |
| Simulated time (h) | 6 | 12 | The breach peaks in the first hour. |
| Longest simulated time (h) | 6 | 96 | Without this the clock is lengthened while the flood still moves, and on this plain it moves for days. |
| Finer grid automatically when the flood over-spreads | off | on | Without this a 30 m run that over-spreads is run again at 10 m. |

The cell alone does not make the run quick. Measured on a 4-core Linux machine with the built-in engine, through the Runner's command line: **53 seconds** with the four values (two model areas, the first 6 hours). With only the cell changed, two trials: held to three model areas, the 30 m run took about 7 minutes and then started the 10 m run of 1.8 million cells; left to grow to six areas and a 123-hour clock, it was stopped unfinished after 90 minutes. A slower computer takes longer, a real LISFLOOD-FP less. Not measured: a run started from the window on a Mac or on Windows.

The quick run's report says *the flood is still advancing after 6 h, the duration cap*, and that a 30 m cell is coarse for a flat plain. Both are true and expected: the map shows the first 6 hours on a coarse grid. It is for learning the tools.

**Set them back.** The four values are for a quick look at the sample only. The Runner window remembers them, so set them back before you model a dam for real. The message that opens with the Runner lists each one with the value the window held before. The grid-size section above gives the reasons for 10 m.

**What is written.** `<Dams folder>/DWR-2801/` gets `dam.json`, the terrain `DWR-2801_10m_5070.tif` (EPSG:5070, elevations in metres, from the USGS 3D Elevation Program), `sample.json` and `README.txt`. If the folder already holds a dam record or that terrain file, yours is kept. Nothing is written into the offline pack.

**In the offline pack.** A full *Build offline pack…* (DamSafety Data 1.11.0) writes the sample to `ND_Dam_Suite_Pack/sample_dam/DWR-2801/` as its last step. To add it to a pack built earlier, run `python3 -m DamSafety_Data.pack_build --out <folder> --sample-only`. A pack that *Build offline pack…* did not make is never written into; the button downloads the terrain instead.

**Without a pack** the Runner has no DWR dam line for the sample, so it places the breach inflow at the lowest ground near the dam point and says so in its log. With the pack it uses the dam line.

A run of the sample is for learning the tools. It is not a hazard determination for this dam.

## SI units in the result tables (Core 1.4.0, Runner 3.20.2, Hazard 2.25.1)

The suite computes and stores in US customary units. *DamSafety Setup → Suite setup / status → Units shown in windows* switches what you **see** to SI: the windows, the run report, the Hazard report and (from these versions) the result tables and three more Runner reports.

**Tables.** With SI chosen, each tool leaves a copy of its result tables in a folder named `SI_units` beside them:

```
DWR-2801/_breach_model/receptors_flooded.csv            US units, as always
DWR-2801/_breach_model/SI_units/receptors_flooded.csv   the same table with SI columns added
```

In the copy an SI column sits right after each US column:

| `id` | `depth_ft` | `depth_m` | `vel_fps` | `vel_mps` |
|---|---|---|---|---|
| a | 2.0 | 0.6096 | 10 | 3.048 |

The column names follow one rule: `_ft` becomes `_m`, `_fps` `_mps`, `_cfs` `_cms`, `_acft` `_m3`, `_ac` or `_acres` `_ha`, `_mi` `_km`, `_ft2` `_m2`, `_mph` `_kmh`. Elevations stay on the same datum. The tool's log names the folder.

Things to know:

- **Open the copy to read, give the original to a tool.** The tables outside `SI_units` keep US units and their names because the Runner, Hazard and the review tools read them. Nothing reads a copy back, so editing one changes nothing.
- The copies are rewritten each time the tool runs. A copy whose table is gone is removed.
- A column gets an SI partner only when its name says its unit and it holds a number. A text column, or one already in metres, is left as it is.
- Under US customary units no `SI_units` folder is written.
- The command line (`ndbreach_cli.py`) writes no copies; run the tool in QGIS for them.

**Reports.** `Nested_Report.md`, `Cascade_Report.md` and `Probabilistic_Report.md` / `.html` are now in SI when SI is chosen, like `run_report.md`. Each says so in a "Units: SI" line at the top. The sensitivity, benchmark and verification HTML reports are not converted yet. `Hazard_Classification_Summary.txt` stays US because other tools read it.

## Coordinate systems and units of the files (Runner 3.146.0, Boann 12.5.0)

The suite computes in metres and SI units and writes its results in US customary units.

| File | Coordinate system | Units |
|---|---|---|
| Runner result rasters (`Depth (Max).tif`, `WSE (Max).tif`, `Velocity (Max).tif`, `D x V (Max).tif`, `Arrival Time.tif`, the `Baseline` and `Incremental` rasters) | the model's: the DEM's when that is a projected system in metres, else the NAD83 UTM zone of the dam | ft, ft, ft/s, ft2/s, hours |
| Download DEM terrain, Screening and Hazard layers, Finder | EPSG:5070 (NAD83 Conus Albers) | terrain in metres; tables in feet, acre-feet, cfs |
| HEC-RAS package | ND State Plane North or South, international feet (EPSG:2265 / 2266) | feet |
| Boann's own GeoTIFFs (`boann run`) | the case's `crs` | m, m/s, m2/s, hours |

**The unit is in the file.** From Runner 3.146.0 each result raster carries its unit (`ft`, `ft/s`, `ft2/s` or `h`) as the band's unit type. QGIS shows it in the layer's properties and `gdalinfo` prints `Unit Type: ft`. A raster from an earlier run has no unit in the file; its unit is the same and is given by its name. Boann's GeoTIFFs of the same flood are in metres and say `m`, so read the unit before comparing a Runner raster with a Boann one.

**Distances in EPSG:5070.** EPSG:5070 is an equal-area system for the whole lower 48 states: areas measured in it are true, but distances are not. In North Dakota a length measured in it is off by about 0.8 % at 48 N and 1.3 % at the northern border (a north-south length reads short and an east-west one long by that much), which is 40 to 70 ft in a mile. This is small beside the other uncertainties of a screening result, and flooded areas are not affected. For a distance that matters (a reach length for an arrival time in an EAP, a crest length), measure in the UTM zone instead (EPSG:26914 for most of the state, 26913 west of 102 W), where the error is at most 0.14 %. The Runner's own model grid is not in EPSG:5070 unless the DEM is; a 2D run on a Download DEM terrain does use it, and its cell is that much off in each direction.

**Boann stops on a grid in feet or degrees.** `boann run` reads a case's cell size and heights as metres. From Boann 12.5.0 it stops with a message when the case's coordinate system is in feet or in degrees, instead of running and giving a wrong flood. The Runner always hands Boann a metre grid, so this matters only for cases you build yourself.

**Boann also stops on a DEM declared in feet (Boann 14.1.0).** A Boann case can declare its DEM's units with `z_units` and `xy_units` (in a TOML case: `[domain] z_units` and `xy_units`). Boann solves in metres and does not convert, and an ESRI ASCII grid has no unit field, so a grid in feet read as metres inflates every elevation and depth about 3.28 times and can flip the hazard class. A feet declaration now stops `boann run` before any solver work, and the stop message says how to convert the heights once. The check comes after the coordinate-system check. Boann 14.6.1 closed twelve more `.prj` and WKT shapes that used to reach the solver in feet or degrees (unusual `Units` spellings, a foot axis followed by a metre unit, a bound system whose target is in metres, a `.prj` saved as UTF-16 without a byte-order mark, and others), and its message no longer tells you to shrink heights that are already in metres. A `.prj` or WKT in metres still runs. Again this concerns cases you build yourself; the Runner's grids are in metres.

## Files from somewhere else: checkpoints, zips and downloads (Runner 3.20.3, Core 1.5.0, Screening 0.20.1, Hazard 2.25.2)

Three kinds of file can reach the suite from outside your computer: an ANUGA checkpoint in a dam folder someone gave you, a zip (a LiDAR tile, an updater data set, a submittal or DSS-WISE package), and the NSI structures the updater downloads. Each is now checked before it is used. Nothing here changes a result.

**Resuming an ANUGA run.** A checkpoint is a saved copy of the whole model, and opening one can run code that was put in the file. So the Runner only resumes checkpoints its own runs wrote for you, on this computer:

- Each checkpoint has a small `.sig` file beside it. Leave it there; a checkpoint without it will not resume.
- A dam folder you copied from a colleague, a shared drive or a download will not resume. The run stops and says why. The checkpoints are kept. Either turn resume off to start that run over, or, **if you know the checkpoint is your own** (made before Runner 3.20.3, or on your other computer), set `NDBREACH_ANUGA_RESUME_TRUST=1` for that one run. The log says it was loaded unverified.
- The signing key is one small file in your own settings folder (`%APPDATA%\DamSafety` on Windows, `~/Library/Application Support/DamSafety` on a Mac, `~/.config/DamSafety` on Linux), named `anuga_checkpoint.key`. It is made the first time a checkpoint is saved. To resume your own runs on a second computer without the override, copy that file there, or point `NDBREACH_CKPT_KEY_FILE` at a copy both computers can read. Do not put it in a dam folder or share it.
- Never set `NDBREACH_ANUGA_RESUME_TRUST=1` for a folder you did not make.

**Zips.** Before a zip is unpacked the suite reads its list of contents and refuses it, writing nothing, when an entry would land outside the folder, when it holds a link, when it would unpack to more than the limit below or more than the free disk space, or when it is compressed far harder than real data ever is.

| Zip | Limit unpacked |
|---|---|
| One LiDAR tile (Screening) | 8 GB (and 4 GB downloaded) |
| One data set of the Data Updater | 64 GB |
| A submittal package (Hazard Reproduce), a DSS-WISE package, an offline pack | 64 GB |

The message names the size and the limit. If a real archive is larger, set `NDSUITE_ZIP_MAX_GB` to a number of GB above it and run again. A DSS-WISE package may hold zips inside zips three deep; a deeper one is left as a file.

**NSI structures.** USACE publishes no checksum for the NSI, so the updater checks what it received: each structure must be a point inside North Dakota, and the new inventory may not be much smaller than the one you have. If the answer is cut short or wrong, the update of that data set fails with the reason and **the inventory you have stays in use**. Two messages you may see:

- *"... structures are not points inside North Dakota; the response was not used"*: try the update again later.
- *"... % fewer than the ... of the inventory in use"* or *"counties with structures ... came back empty"*: the same. If USACE really did remove that many structures, set `NDSUITE_NSI_ALLOW_DROP=1` and update again.

`nsi/nsi_summary.json` lists how many structures were installed, how many bad records were left out, and the SHA-256 of each answer from the API.

## The hazard creep watch every year, by itself (Hazard 2.25.3)

A classification is only as current as the houses and roads it counted. The hazard creep watch re-classifies every dam of a folder with its own flood rasters and fresh data, and lists the dams that changed. Until now it ran when someone remembered to start it.

**Schedule it.** Processing Toolbox → DamSafety Hazard → *Schedule the hazard creep watch*. Give it the folder that holds the dam folders and press Run. The default is once a year, on 15 January at 06:00. *How often* also offers every 3 months and every month; *Month*, *Day* and *Hour* move it.

- The schedule belongs to this computer and this user. It is a launchd agent on macOS, a systemd timer on Linux and a task in the Task Scheduler on Windows.
- The computer has to be on. macOS runs a missed watch when it wakes from sleep, but skips it if it was switched off. Linux makes it up at the next start. On Windows, tick *Run task as soon as possible after a scheduled start is missed* in the Task Scheduler if you want that.
- Run the tool from the QGIS profile that has the suite. The scheduled run opens that same profile.
- *Dams classified at the same time* is 2 by default. A statewide folder takes hours; give it more on a machine with the cores.
- To change the schedule, run the tool again. To stop it, choose *Remove the schedule*. One schedule per folder.
- *Only write the script and show the command* registers nothing. Use it when an administrator has to register the job.

**What you get after each run**, in the folder of dams:

| File | What it is |
|---|---|
| `Hazard_Creep_Changed_Dams_<date>.html` | **The page to read.** Only the dams whose class changed, that have newly flooded structures, roads or lifelines, or that need a look. Then the dams that could not be checked. Made to print on one page. |
| `Hazard_Creep_Changed_Dams.csv` | The same rows, from the latest run. |
| `Hazard_Creep_Watch_<date>.html`, `Hazard_Creep_Watch.csv` | Every dam, changed or not (as before). |
| `_creep_watch/creep_watch_log.txt` | What every scheduled run printed, with its date and how it ended. Look here when no page arrived. |

A watch started by hand from the Hazard window writes the same page and opens it.

The page is a list of dams to look at. It does not change any dam's classification.

On Linux without systemd the tool writes the script and gives you the line to add with `crontab -e`. Not checked here: no schedule was registered on a real Mac, Linux desktop or Windows machine.

## A class that rests on velocity (Hazard 2.25.0)

A structure's hazard zone is read from its peak depth and its **peak** velocity. Depth is steady from one solver or grid to the next. Peak velocity is not: it can come from one fast cell at a building corner, and it differs between solvers and cell sizes. So a class can rest on a number that is the least certain one in the model.

Hazard now checks this for every run and tells you when it matters. It does **not** change the class.

**For each structure** it also works out:

- the 95th-percentile velocity of the structure's wet cells, and the zone with that velocity;
- the zone on depth alone (velocity taken as zero).

A structure that is in the high-danger or the judgment zone only because of velocity gets a line in its Notes, for example:

> zone rests on velocity: JUDGMENT at the peak velocity (12.0 ft/s), LOW at the 95th-percentile velocity of its cells (1.0 ft/s); LOW on depth alone - peak velocity varies between solvers and grids; verify

The `Habitable_Structures` layer has two new fields for this: `Vel_P95_fps` (the 95th-percentile velocity) and `Zone_On_Velocity` (`Yes` for a flagged structure). Filter on `"Zone_On_Velocity" = 'Yes'` to see them on the map.

**For the dam** it computes the ND and TM 11 classes again on each of the two bases, with roads and rail as run:

| What you see | What it means |
|---|---|
| Judgment item **The class rests on velocity: ND ... / TM 11 ... as run; with ...: ...** and a `WARNING` in the log | The ND or the TM 11 class would be lower with the 95th-percentile velocity, or on depth alone. The item names the structures. |
| A line "N structure(s) are in a more severe zone only because of velocity ...; the ND and TM 11 classes are the same ..." | Some structures hinge on velocity, but the class holds either way. |
| Nothing | No counted structure's zone depends on velocity. |

**What to do when the class rests on velocity.** Look at the named structures in `Structure_Sample_Points` and `Structure_Sampled_Cells`. Is the peak one cell, or the flow across the whole footprint? Then check the velocity there another way: a second solver, a finer cell, or a Runner sensitivity run. Keep the class as run unless that check supports a lower one.

Notes:

- In North Dakota a house that is flooded at all makes the dam Medium, so the ND class rarely moves on this check. The TM 11 class counts lives in jeopardy by zone, so it is the one that usually does.
- The check is skipped for 1-D runs, which have no velocity field, and where the velocity is unknown at every wet cell.
- The Runner's run summary gives the 95th and 99th-percentile velocity of the whole flood beside the maximum (`Velocity_P95_fps`, `Velocity_P99_fps`) for the same reason: the single highest cell is the least repeatable number.

## Hazard window: imports, Check inputs, creep watch and self-test no longer freeze QGIS (Hazard 2.23.15)

Every long job of the Hazard window now runs in the background, the way Classify has since v2.6:

- **Import HEC-RAS plan results** > Import, **Import DSS-WISE Lite results** > Import, **Check inputs** (with the download-service probes), **Creep watch…** and the gear menu's **Run self-test**.
- While one works, QGIS stays usable (pan the canvas, open other panels); the window's own buttons and the options the job will apply at the end are greyed out until it finishes, and the progress bar's **Cancel** stops it at its next step. A cancelled import leaves the Setup boxes and the project as they were.
- The result step (Setup boxes filled, layers added, the check panel, the self-test report box) comes when the job finishes. If you open another project while an import runs, the files are still written to the outputs folder but are not added to the new project; the log says so.
- Check inputs with no network reports the services as not reachable after the usual network timeout, without freezing QGIS meanwhile.
- The self-test's print-layout / PDF and Processing-provider checks run at the end on the main thread (a short pause while the bar sits at 99 %), the rest in the background.

## Breaklines for Boann: road, rail and levee crests (Runner 3.153.0 to 3.161.0, Boann 11.1.0 to 14.11.2)

**What it is.** A road, rail, levee or dam crest thinner than a model cell is averaged away in a 10 m grid, so water crosses a fill that in life holds it back. A *breakline* gives each cell edge it runs along a crest elevation: water crosses that edge only above the crest, and the cells keep their own ground. Before Runner 3.191.0 it was off unless you gave it lines, and without lines no result moved. From 3.191.0 the QGIS run tools load the offline pack's roads and railroads as breaklines by themselves (below).

**In the QGIS run tools (Runner 3.191.0).** When the run has no breaklines yet, the tool reads the offline pack's `ND_roads_NG911`, `ND_county_roads` and `NARN_rail_lines` and uses the lines within 0.75 times the maximum extent of the dam as Boann breaklines. This happens whether or not you give receptor roads (`RECEPTOR_ROADS`) or receptor rail (`RECEPTOR_RAIL`): those layers stay inputs for the consequences and are not themselves turned into Boann breaklines. The run log lists each pack file and how many lines it gave ("Pack breaklines ..."). A pack file that cannot be opened is skipped with a note; with no pack, no breaklines are added.

**On the command line.** The run tools have no field for choosing breaklines. In the command-line model file (see `ndbreach_cli.py --help`):
- `layers.breaklines`: the road, rail or levee lines, in any coordinate system the other layers take.
- `model.breakline_dem`: the raster the crest is read from. A finer terrain, such as 1 m lidar, is better; empty means the run's own DEM.
- `model.breakline_dem_z`: that raster's height unit (`auto`, `meters`, `feet` or `us_feet`); `auto` reads it from the file.
- `model.breakline_width_m`: the width across the line searched for the crest, 8 m by default. The Runner takes the highest ground across that width, at right angles to the line, every raster cell along the line (at least every 0.5 m), and writes it as the line's crest.

**Which engines.** Boann fast (ACC), shock-capturing (FV1), DG2, FV2 (from Boann 14.10.0, Runner 3.160.0), sub-grid FV (from Boann 14.11.0, Runner 3.160.0) and the two quadtree engines. NIT, LISFLOOD-FP, ANUGA and HEC-RAS run without them, with a warning. Boann caps the flow over a crest at critical (broad-crested) flow.

**What you see.** The run report has a section **Breaklines (Boann)** with how many lines the final pass held; the run log and `boann_breaklines.json` keep Boann's warnings. A pass writes only the lines that meet its own grid (the first pass is small), and the log says how many were left out. Two warnings to read: a crest more than 15 m below the ground under the line (another datum, or ellipsoidal heights) and one more than 350 m above it. If the heights read as feet the run stops, and the message names `model.breakline_dem_z` (or the DEM's own height unit) first.

**A cut under the crest (Runner 3.161.0).** Where the Runner cuts a culvert barrel into the DEM, the breakline crest on a face the cut opened is lowered to the cut bed, so the notch passes water. See *A fallback culvert cut and the road breakline*.

**Cancel (Runner 3.198.0).** **Cancel** stops promptly while a Boann run reads the breakline crests and writes them into the model's input files, before the first flood time step.

**Checking it.** The Runner's tests check that a 2 m fill averaged into a 10 m cell still holds a breach flood once the line is on (Boann fast and the quadtree). Compare a run with and without the lines before you trust either; `docs/RESULTS_LOG.md` records such comparisons.

## A storm on the model grid, with losses (Runner 3.147.0, 3.152.0, 3.160.0)

**What it does.** The Runner's flood is a breach hydrograph at the dam. This optionally adds rain on every cell of the model during the same run, as in a PMF scenario where a storm falls downstream while the dam fails, with the ground soaking up part of it. Off unless you name a rain file; without one nothing is written and no result moves.

**Run tool settings (all under Advanced, empty by default).**
- **"Storm on the model grid: CSV of hour, mm/h (or a .rain file; Boann engines only)"** (`STORM_RAIN`; command line `model.storm_rain`).
- **"Storm losses (the ground soaks up part of the rain)"** (`STORM_LOSSES`; `model.storm_losses`): *None (all of it runs off)*, *SCS curve number* or *Green-Ampt (soil texture)*.
- **"Storm losses: curve number (SCS)"** (`STORM_CN`, 75 by default) and **"Green-Ampt soil texture (Rawls et al. 1983)"** (`STORM_TEXTURE`).
- **"Storm losses: from the pack's USDA soils layers"** (`STORM_SOILS`, off; Runner 3.210.0; command line `"soils": true` in `model.storm_losses`). See *Losses from the soils layers* below.
- **"Storm losses (Green-Ampt): ponded water soaks in too"** (`STORM_RUNON`, off).
- **"Storm losses: share of the soaked-in water that comes back (return flow, 0 = none)"** (`STORM_RETURN`, 0) and **"Storm losses: return flow time constant (hours)"** (`STORM_RETURN_HOURS`, 12).

**Which engines.** Rain runs only on Boann engines; LISFLOOD-FP, ANUGA and HEC-RAS stop with a message rather than drop the storm. Losses run on Boann ACC, FV1, FV2, DG2, NIT and the quadtree FV1 and ACC (3.152.0); ponded-water soak-in (`STORM_RUNON`) is refused on the quadtree. Sub-grid FV refuses rain. Rain on a deep reservoir or lake is kept by every one of them (FV1, FV2, DG2 and quadtree FV1 from Boann 16.0.0; before that they could lose or gain it, so run such a storm again). On NIT the Runner also sets Boann's `nitfloor 1` (NIT's depth floor for thin rain sheets). FV2 and DG2 losses need Runner 3.160.0 with Boann 14.10.0 / 14.8.0 or later.

**Losses from the soils layers (Runner 3.210.0).** Without this option one curve number or texture holds for the whole model. With it every cell has its own.
- **What it needs.** An offline pack with the soils layers. Run Build offline pack again with DamSafety Data 1.13.0 or newer; it keeps the layers you have. Without them the run stops at its start and says so.
- **Curve number.** Read from the cell's land cover (NLCD 2021) and hydrologic soil group with the TR-55 table that `boann losses table` prints. The table is our choice of TR-55 cover types for the NLCD classes, for average moisture and good cover, so check it against the site. Soils in a dual group (A/D, B/D, C/D) count as D, the undrained condition.
- **Green-Ampt.** Read from the surface texture (Rawls et al. 1983). Nothing soaks in on open water. Roofs and pavement are not known to it, so use the curve number in a town. The HEC-RAS 2D manual's Table 2-5 lists about twice these conductivities for most textures, four times for loam and the same for silt loam, so expect less loss here than with that table.
- **The single value** still counts: it fills cells that have no soils value. The log gives the curve number's range and mean, or the main textures, and the share of cells filled.
- **Your own layers.** On the command line `soils` can be a table: `{"hsg": raster, "landcover": raster}` or `{"texture": raster, "landcover": raster}`, with the codes of the pack's layers (groups 1 to 4 are A to D and 5 to 7 are A/D, B/D, C/D; textures 1 to 11 run from sand to clay; 0 is none).

**Reading the result.** Boann's run statistics give the gross rain (`rain_gross_m3`), the volume the ground took (`loss_m3`) and the rain that reached the grid (`rain_m3`, also the `.mass` rain column); the new output `<resroot>.infil` is the lost depth in metres. The Boann README (*Rainfall losses*) gives the curve-number and Green-Ampt method references.

## HEC-RAS export: what changed since Runner 3.137.0

These changes moved the HEC-RAS export (the model the Runner writes for HEC-RAS 6.6, the default target, or later). They change HEC-RAS results and compute time; none of them touches Boann, LISFLOOD-FP or ANUGA runs. Compare a re-export with an earlier one before treating a difference as physics. Unless a row says "off" or "opt-in", it is on by default.

| Runner | What changed | Setting and default |
|---|---|---|
| 3.137.0 | The adaptive step may double up to 24 s once the Courant number allows (it used to stay at 0.375-3 s). Hydrograph output every 5 min (was 1 min). Road, rail and breakline bands are 2 rows x 50 ft (see the bands section above). | `dt_max_s` / `NDBREACH_HECRAS_DT_MAX_S`, 24; `max_doubling` 3 |
| 3.137.1 | A Windows run whose `Ras.exe -c` and `RasUnsteady.exe` fallback both stop keeps its computed hours as `<name>.p##.partial.hdf` (named in the error) instead of deleting them. | none |
| 3.142.0 | No computation point within 1.25 x a culvert's total opening of its barrels, so the cells a culvert discharges into are not smaller than its opening. The build report gains `culvert_room`. | `NDBREACH_HECRAS_CULVERT_CLEAR`, 1.25; 0 = off |
| 3.148.0 | HEC TD-39 items: the adaptive step never halves below 1 s (`dt_min_s`); reservoir-to-2D iterations 10 (was 3); README rows for Fread's level-pool error and the boundary's distance from flooded receptors. New settings: a second model where HEC-RAS computes the breach (opt-in), base flow given as a share of the peak (for example `'1%'`), and leaving out structures the flood never reaches (opt-in). | `NDBREACH_HECRAS_BREACH_CHECK` (opt-in); `NDBREACH_HECRAS_DROP_DRY_STRUCTURES` (opt-in) |
| 3.149.0 | Culvert connections that do not cycle the time step: flow over a structure's road uses the 2D equations; the connection line ends where the road stands less than 1 ft above the ground; a guessed culvert is left out when the road in the terrain is lower than its barrel top; terrain or guessed inverts sit on their cell beds with no adverse barrel; each barrel gets its own GIS line ending in the channel. Opt-in: Depth Blocked (sediment) in ft. | `NDBREACH_HECRAS_STRUCT_OVERFLOW_2D`, `..._STRUCT_CLIP_FT` (1), `..._DROP_GUESS_NO_FILL`, `..._SEAT_INVERTS`, `..._BARREL_GIS` (0 turns each off); `..._CULVERT_DEPTH_BLOCKED` (off) |
| 3.150.0 | **boannmesh**: HEC-RAS's mesh limits are checked again on the final points, after the structure breaklines have moved them (over 8 sides, face points over 8 cells, perimeter cuts, points outside, perimeter corners under 20 degrees), and the build stops if one fails. The README lists tiny cells, size jumps over 4x across a face and short faces; they are mapped in `GIS/mesh_cells.geojson`. | `NDBREACH_HECRAS_MESH_CELLS`: `flagged` (default), `all` or `0` |
| 3.155.0 | A barrel's GIS end in a cell under half the nominal area moves outward along the barrel to the lowest ground in a full-size cell. | `NDBREACH_HECRAS_BARREL_ANCHOR`, 0 = off |
| 3.158.0 | **Culvert notches.** Where a surveyed barrel invert is more than 0.5 ft below the lowest ground of its end cell, the export cuts a graded ditch into the HEC terrain (a level apron at the invert, then the barrels' total span wide, 2:1 sides, at most 3 cells out to a ditch or a ramp to ground, never above the barrel crown on the road side) instead of raising the culvert. Cuts are listed in `GIS/culvert_notches.geojson`. Guessed culverts are not notched. | `NDBREACH_HECRAS_CULVERT_NOTCH`, 0 = off; `..._CULVERT_NOTCH_GUESS=1` also notches guessed culverts |
| 3.159.0 | **Advanced Convergence**, off by default: writes HEC-RAS 6.6+'s four plan keys so an outer iteration whose water-surface error has stopped falling ends instead of running to the limit. | `NDBREACH_HECRAS_ADV_CONV=1`; tolerances `..._ADV_WS_MAX_TOL` 0.15, `..._ADV_WS_RMS_TOL` 0.002, `..._ADV_STALL_TOL` 1 %; `NDBREACH_HECRAS_RAS_TARGET` 6.6 (Advanced Convergence is refused below 6.6) |
| 3.162.0 | **Bridge openings, corner cells, and a wider closed domain** (the Absaraka comparison). A guessed culvert within 75 m of an inventory bridge keeps its guessed size, and an opening is cut into the road weir. Where two banded lines meet at a pit more than 1 ft deep, the corner cell is merged when that makes the pit shallower and the cell stays within HEC-RAS's 8 faces. Opt-in: a box (`domain_extent`) is united with the 2D area, and outflow mode `none` writes closed walls (no downstream boundary). | `bridge_openings` / `NDBREACH_HECRAS_BRIDGE_OPENINGS` on; `corner_cells` / `NDBREACH_HECRAS_CORNER_CELLS` `merge`; `domain_extent` / `NDBREACH_HECRAS_DOMAIN_EXTENT` and `NDBREACH_HECRAS_OUTFLOW=none` are opt-in. Plain-words account: *HEC-RAS: a wider domain has to overlap the flood* |
| 3.166.0 | **The wider-domain box has to overlap the flood.** A `domain_extent` that only shares a corner, an edge or a sliver with the piece of the 2D area that holds the dam stops the build (the mesh used to keep only the dam's piece and still report the larger area). The corner merge leaves a corner when taking it would delete a protected point or give a neighbour more than 8 faces. A bridge opening's channel bed is read on a grid of at most 3 ft. | the same settings; the overlap stop has no switch |
| 3.170.0 | **A wider-domain box under half a cell wide stops the build.** A `domain_extent` narrower than about half a cell (twice the quarter-cell the 2D area outline is simplified by) used to skip the check that it joins the piece with the dam, so a long thin strip could lose its far end in the simplify while the build note still counted the area. It now stops with a message. A box half a cell or wider is unchanged. | the same settings; the thin-box stop has no switch |
| 3.201.0 | **A piping breach uses the weir equation at the dam.** With the 2D equations HEC-RAS 6.6 reported the pipe flow but moved no water until the pipe collapsed, so the peak was too high. An overtopping breach keeps the 2D equations. | `NDBREACH_HECRAS_DAM_OVERFLOW_2D`, 1 = 2D equations, 0 = weir equation, blank = by the breach |

Advanced Convergence does not fix a mesh or culvert-outlet problem (the Absaraka case is a perched culvert-outlet cell): fix the geometry, and compare a run with it off before using it for a breach study. A HEC-RAS package built before the version in a row does not have that change: rebuild it.

## Breach equations and the weir coefficient (HEC TD-39; Runner 3.148.0, Screening 0.79.0)

HEC's *Using HEC-RAS for Dam Break Studies* (TD-39, 2014) moved some breach rules. The default breach (Froehlich 2008) and the default breach weir are unchanged, so an everyday run does not move. What changed:
- **MacDonald and Langridge-Monopolis:** side slopes 0.5H:1V, and a bottom width from the State of Washington relation using the assumed embankment. Results move for that method.
- **Von Thun and Gillette:** side slopes 1H:1V. The new advanced switch **"Von Thun & Gillette: cohesive soils"** (`VTG_COHESIVE`, off) makes them 0.5H:1V. Results move for that method.
- **"Breach weir coefficient (3.148.0)"** (`BREACH_WEIR_C`, Advanced): *Fread broad-crested 3.1 (sides 2.45) - the standing default*; *HEC TD-39: 2.6 widening phase / 3.2 still cutting down, by the breach phase at the peak*; *2.6 (TD-39 broad-crested, large storage)*; or *3.2 (TD-39 sharp-crested, small storage or clay)*. The changelog also lists 2.6 and 3.2 sensitivity cases.
- **End-of-formation check:** a breach that forms too small and fast, or too big and slow, is flagged (an added check in 3.148.0).
- **Near-dam roughness** (command line, `manning.near_dam_factor`, 1 = off, up to 3): multiplies Manning's n within `manning.near_dam_full_ft` of the dam (1,000 ft by default) and brings it back to normal by `manning.near_dam_end_ft` (5,280 ft). TD-39 suggests a factor of 2. Off unless set.
- **Screening 0.79.0** uses the same MLM and Von Thun & Gillette equations, so only those two sensitivity cases move there.

## Culvert crossings and the "still blocked" check (Runner 3.138.0, 3.157.0, 3.161.0)

**Crossing points (3.138.0).** The switch **"Culvert guesses: use the pack's SARP / USGS stream crossings"** (`CULVERT_PACK_CROSSINGS`, on) uses three layers of the offline pack, `ABI_small_barriers_surveyed`, `ABI_road_crossings_unsurveyed` and `USGS_stream_crossings`. A point within 75 m of a road-crossing guess tags it with its type; a point on the flow path with no road crossing there becomes a guess of its own; a crossing typed bridge, ford or no crossing is not cut as a culvert unless an inventory culvert sized it, and a bridge is left open by the crest burn. The points never give a size: sizes still come from the NDDOT, Center Line Pipes and NBI inventories. A SARP point counts as field-surveyed only on an explicit yes. Each model folder gets `culverts.geojson`, Boann's shared culvert file, and `culvert_candidates.csv` gains `crossing_*` columns. Advanced switches (`CULVERT_XING_TAG`, `CULVERT_XING_ADD`, `CULVERT_XING_MINOR_TAG`, `CULVERT_XING_MINOR_ADD`, `CULVERT_XING_MODEL`, `CULVERT_CUT`) turn each part on or off; the defaults keep the behaviour above.

**The check (3.157.0).** The Runner lists crossings that are still blocked after the cuts. It now measures each crossing against the local bed (the lowest trace ground within 3 x 60 m each side) rather than the lowest ground of the whole 30 m planning trace, and takes the lower of the trace crest and the lowest 4-connected pass through the embankment on the model grid. A Boann ACC run with culvert links is checked on the DEM Boann gets, and a crossing at a linked culvert is listed as `linked`, not blocked. Each barrier names its structure. The cut corridor beside a structure line is at least 1.45 cells wide, so the cut cells connect through faces at any angle. A culvert in the STRUCTURES layer named `guess:` is labelled guess / not surveyed, which changes `structures_used` and the run key. Model DEMs at culvert cuts move with this version. On Absaraka (ND00199) the same all-cut DEM went from 8 blocked crossings to 1, and Boann's own DEM showed 0 blocked and 5 linked.

**Fallback cuts (3.161.0).** The check also walks each fallback culvert, not only the steepest-descent planning trace, so a wall off that trace is reported; a crest that still stands above a cut is a warning. See *A fallback culvert cut and the road breakline*.

## Boann 14: what else changed (Core 1.21.0)

Boann's own command line and case files (DamSafety Core) gained a lot between 13.5 and 14.11. The Runner uses only part of it (see the sections above); this is what matters when you work with Boann directly.
- **Open (FREE) edges, Boann 14.0.0: results move.** A grid edge left open now passes normal-depth flow on FV1, FV2, DG2, sub-grid FV and the quadtree FV1. Before, FV1 and its relatives could back water up against a free edge (on a test channel with a normal depth of 1.42 m, FV1 held 2.6 m at 2 m cells). ACC, NIT and the quadtree ACC were not affected. A run whose flood never reaches the model edge is unchanged (the Soukup 6 h Runner run is bit for bit the same). Re-baseline any run of those engines whose flood leaves the grid before comparing it with an older one.
- **New solver inputs on existing engines (all off unless asked, so no result moves):** weirs, roads, gates and pumps (`structurefile`) on ACC, NIT, FV1, DG2, FV2 and sub-grid FV (see *Culverts and bridges with Boann*); breaklines on DG2, FV2 and sub-grid FV; rain on DG2 (14.8.0) and FV2 (14.10.0), with rainfall losses on both; `icefile` (static ice cover with a composite Manning n), `ndepth` or `nclassfile` with `ndepthfile` (Manning n recomputed from depth every step on ACC, FV1 and DG2) and `visc wu` (Wu eddy viscosity on DG2), all from 14.6.0.
- **NIT, opt-in (14.2.0).** `nitdownscale` (bare = `bilinear`; `costgrow`, `nearest`) writes `<resroot>.ds.max` and `.ds.mxe`, the peak surface of the wet coarse cells interpolated onto the fine DEM; `boann downscale` does the same for any coarse result on any fine DEM. `nitsubn 1` lets each face sub-edge convey at its own Manning n. Both stay off by default: the first gains little beside the choice of coarse cell, and the second can over-convey on a meandering channel.
- **Parallel FV1 culverts, 14.7.0:** the culvert planning runs in parallel with no change to a result.
- **Standalone kit, 14.11.1:** the CPU build picks its compiler by compiling and linking a tiny program (`$CXX`, then `g++`, `clang++`, `c++`), so a `c++` on the path that is a clang without the C++ standard headers no longer makes `boann check` report ready while every CPU solver fails.
- **Culvert seating, 14.11.2 and 14.11.3.** The on-axis strip is still tried first, so a culvert it already places is unchanged. When that strip is road fill above the barrel top, Boann 14.11.2 looks off the barrel axis, within the same 3 cells, for the nearest cell whose bed is below the soffit (the channel beside the fill). Boann 14.11.3 reads the level from the cells on the barrel axis one cell past the end; when that whole layer is above the soffit, the levels come from the inlet cell. A side pit in that window is not the gauge, so the road is cut when the on-axis layer says it should be. A culvert with no cell below the soffit in that reach still raises the same error, and the Runner cuts it into the DEM. A culvert whose outward layer already had a cell below the soffit is unchanged by 14.11.3. The Runner half of the Absaraka fix is in *A fallback culvert cut and the road breakline*.

## Boann 17.1.4 to 18.0.0: what moves and what to run again

DamSafety Core went from Boann 17.1.4 to 18.0.0. What it means for a run:
- **Boann ACC (the default) and quadtree ACC, water over 10 m deep: run again.** ACC used to move such water as if it were 10 m deep. The old flood was too deep near the dam, and late and too shallow further down.
- **Steep valleys and sudden failures: check with Boann FV1.** Where the valley falls about 1 in 100 or more, or a dam or pool lets go at once, ACC and NIT can read a fast front several times too deep, and ACC is now further off there than before. A 30 m dam on a made-up 2 % valley gave 87 ft 4 km down on ACC (57 ft before) and 39 ft on FV1. The Runner's report and log, and the notes of Screening step 7, now say so when the water is over 10 m deep; a sensitivity or probabilistic report repeats it from its base run.
- **Screening step 7** still reuses a stored flood. Its warning counts the stored floods over 10 m deep that an older Boann made. Their `sim_notes` say both "water over 10 m deep" and "made with Boann" and the old version: run those again from this step.
- **LISFLOOD-FP and the built-in engine still have the 10 m limit,** so Boann ACC no longer agrees with them in deeper water.
- **Culverts can appear or move.** A road that meets the same channel more than once gets a culvert guess at each crossing, named `(crossing 2)` and so on, and an inventory culvert goes to the nearest one. Look at `culvert_candidates.csv`. With `CULVERT_BURN_GUESSES` on and a `CHANNEL_LINES` line that wanders from one side of a road to the other, every change of side more than about 12 m from the road is a guess: check the list before you use the flood.
- **Sub-grid FV (research engine): run again at r 3 to 8 if a narrow channel runs along the line between two coarse cells.** The old flood there was too deep (about 0.1 m at r 4, up to 0.8 m at r 6 to 8) and several times too fast at r 6 to 8. Elsewhere it barely moves. Runs at r 6 to 8 can take longer.
- **Other floods from the Runner, and Screening floods under 10 m deep, do not move.** Bridges do not change either: the Runner cuts them into the DEM.
- **Floods on the CPU run faster**, most of all on Windows.
- **A `.rain` or `.melt` file with more rows than its count stops the run** and names the line. CSV storms are not affected.
- **A dam started under an older Boann starts over** instead of resuming.

## Boann 17.0.11 to 17.1.4: what moves and what to run again

DamSafety Core went from Boann 17.0.11 to 17.1.4. What it means for a run:
- **No flood moves.** ACC, FV1, FV2, DG2, NIT, sub-grid FV and Screening floods are as they were. CPU builds of those engines run faster, and sub-grid FV uses less memory.
- **New, off unless asked: automatic crests** (`autocrest` on Boann's command line, `[sources] autocrest` in a TOML case). A road or bank narrower than a cell is read from a finer DEM onto each face. The Runner and Screening do not write the word. NIT, quadtree ACC and quadtree FV1 stop if a deck names it.
- **A dam started under Boann 17.0.11 starts over** instead of resuming, and Screening step 7 warns when it reuses a flood made by it.

## Boann 17.0.10 to 17.0.11: what moves and what to run again

DamSafety Core went from Boann 17.0.10 to 17.0.11. What it means for a run:
- **No flood moves.** ACC, FV1, FV2, DG2, NIT, sub-grid FV and Screening floods are as they were.
- **A dam started under Boann 17.0.10 starts over** instead of resuming, and Screening step 7 warns when it reuses a flood made by it.

## Boann 17.0.6 to 17.0.10: what moves and what to run again

DamSafety Core went from Boann 17.0.6 to 17.0.10, which stops false peak speeds. What it means for a run:
- **ACC (the default), quadtree ACC and NIT: run again if the velocity looks too high, or if the hazard class rests on velocity.** Where water thinned quickly, a cell could show tens to hundreds of ft/s that were never there. Peak velocity and depth x velocity come down in such cells, and a class that rested on them can drop.
- **Depths, extents and arrival times do not move.** FV1, FV2, DG2 and sub-grid FV floods do not change, and FV1, FV2 and DG2 run faster.
- **On steep ground ACC velocities still read above FV1's.** Use FV1 where the velocity itself matters.
- **A dam started under an older Boann starts over** instead of resuming, and Screening step 7 warns when it reuses a flood made by one.

## Boann 17.0.5 to 17.0.6: what moves and what to run again

DamSafety Core went from Boann 17.0.5 to 17.0.6. What it means for a run:
- **No flood moves.** ACC, FV1, FV2, DG2, NIT and Screening floods are as they were.
- **On Boann's own command line**, a run whose maps failed now ends with that error even when `--stats-json` could not be written either.
- **A dam started under Boann 17.0.5 starts over** instead of resuming, and Screening step 7 warns when it reuses a flood made by it.

## Boann 17.0.4 to 17.0.5: what moves and what to run again

DamSafety Core went from Boann 17.0.4 to 17.0.5, which repairs faults. What it means for a run:
- **FV1, DG2, quadtree FV1 and sub-grid FV: run again if depths near the edge where the water leaves the model matter.** On a steep valley a false spike could stand within a few cells of that edge. Away from the edge the flood moves little or not at all.
- **ACC (the default), quadtree ACC, NIT and FV2 floods, and Screening floods, do not move.**
- **A dam started under Boann 17.0.4 starts over** instead of resuming, and Screening step 7 warns when it reuses a flood made by it.

## Boann 16.2.0 to 17.0.4: what moves and what to run again

DamSafety Core went from Boann 16.2.0 to 17.0.4, which repairs faults. What it means for a run:
- **Breach inside the terrain with a breakline across the notch: run again, on any engine.** The line (a road, a rail, a levee) kept its crest in the notch and held the water back, so the flood was too small or did not leave the reservoir. If a second line still stands in front of the notch, the warnings now name it.
- **Culverts close together: run again if two or more culvert links draw from the same model cells** (ACC, and FV1 with links on). Together they could take more water than was there.
- **Quadtree FV1 with breach inside the terrain on an AMD or NVIDIA card: run again.** The breach never opened.
- **NIT: run again if the grid is not a whole number of coarse cells, or has no-data cells.**
- **A road breakline that leaves the grid** no longer has a gap of one cell at the edge. The flood moves only if water reached that gap.
- **Other ACC, FV1, FV2 and DG2 floods from the Runner, and Screening floods, do not move.**
- **Decks written by hand: run again if they hold a water level (HFIX, HVAR)** against dry ground on ACC or NIT, or against fast outflow on the other engines, or a side that is FREE on some cells only. The list is in `docs/CHANGELOG.md`.
- **A dam started under Boann 16.2.0 starts over** instead of resuming, and Screening step 7 warns when it reuses a flood made by it.

## Boann 16.1.4 to 16.2.0: what moves and what to run again

DamSafety Core went from Boann 16.1.4 to 16.2.0. What it means for a run:
- **ACC and FV1 floods from the Runner and Screening do not move.** There is no need to run them again.
- **FV2: run again if the flood leaves the grid fast, down a steep slope, or if the breach is within a few cells of the grid's edge.** In the first case the last cells before the edge could be several times too deep. In the second the share of the water that leaves by the near edge changes, and with it the flood downstream: in a test with the inflow two cells from an open edge, peak depths moved by about 2 cm along the whole valley and by up to 0.26 m beside the inflow.
- **NIT with a storm: run again if the watershed or terrain has no-data cells, or the grid is not a whole number of coarse cells.** Too much rain fell on the coarse cells along that border, so those floods were too large.
- **Decks written by hand** can also move at a water-level edge (HFIX, HVAR) on FV1, FV2 and DG2, and with a `reservoirfile` pool that runs empty. The list is in `docs/CHANGELOG.md`.
- **A dam started under Boann 16.1.4 starts over** instead of resuming, and Screening step 7 warns when it reuses a flood made by it.
- **New: the solver `fv2h`**, a faster FV2, from Boann's command line only.

## Boann 15.0.1 to 16.1.0: what moves and what to run again

DamSafety Core went from Boann 15.0.1 to 16.1.0. What it means for a run:
- **Default precision does not change.** ACC, quadtree ACC and NIT stay double on the CPU and single on a GPU. FV1, FV2, DG2, quadtree FV1 and sub-grid FV stay single. Optional double precision is `--precision double` on Boann's command line, the deck word `precision`, or `DAMSAFETY_MF_PRECISION=double`. An Apple GPU has no double: asking Metal for it stops, and `auto` takes the CPU build.
- **FV1, FV2, DG2 and quadtree FV1 keep rain on deep water (16.0.0).** Up to 15.0.1 a reservoir tens of metres deep could take a storm and not rise, and a breach waiting on a water level might not fire. Run again any of those solvers with rain on a deep reservoir or lake. Rain without deep water moves peak depths by up to about 1 mm.
- **An inflow that starts at once on dry ground (16.0.2).** FV1, quadtree FV1 and sub-grid FV now shorten that first step, as FV2 and DG2 did from 15.0.1. The source cell no longer stands too high. A breach hydrograph that starts gently barely moves.
- **Screening ACC on the CPU does not move** from this update. Step 7 still warns when it reuses a flood made by another Boann version.
- **A dam started under Boann 15.0.1 starts over** instead of resuming, so one dam does not mix two versions.
- **Without rain, a small inflow into deep water is still rounded away** on the finite-volume solvers. Use ACC there, or ask for double precision.
- **Measured on 31 Runner and Screening test runs, 15.0.1 against 16.1.0, all on the CPU at Automatic.** Every flood covers exactly the same cells. ACC, quadtree ACC and NIT are identical. In a storm without deep water, FV1, FV2, DG2 and quadtree FV1 peak depths move by at most 1 mm. Where an inflow starts on dry ground, FV1, quadtree FV1 and sub-grid FV peak depths move by at most 6 mm, except in one inflow cell of an FV1 run on 5 m cells: its false peak falls from 0.45 to 0.20 m, and peak speeds there by up to 0.5 m/s. None of these runs has rain on a reservoir, which moves more.
- **A culvert whose numbers cannot be stops the run.** A length, Manning's n, entrance loss or wall that is not a finite number, or is negative, is refused with the file, the line and the word.
- **New: single or double precision for every solver** (16.1.0). See *To choose the precision* under *Which flood engine to pick*. No result moves unless you choose one.

## Boann 14.16 to 15.0.1: what moves and what to run again

DamSafety Core went from Boann 14.15.1 to 15.0.1 in one step. What it means for a run:
- **ACC, quadtree ACC and NIT results move, nearly all of them by millimetres.** These solvers could set deep water ringing, and the peak depths then read metres too high. Boann 15.0.0 cures that, at the cost of about a tenth more steps on most runs. The Runner used to catch many ringing runs and repeat them at CFL 0.5; most now pass the first time, so that warning disappears from their reports.
- **Run again: ACC, quadtree ACC and NIT runs from before 15.0.0 with very deep water at or near the breach**, whatever device they ran on. The same goes for Screening floods made with Boann ACC on fine cells: on a test valley the old depths were metres too high at 8 and 10 m cells, and right at 12 to 30 m. Screening keeps the floods it already has: when step 7 reuses a flood, the log and the `sim_notes` column say if an older Boann made it, or that its engine or version was not recorded (true of every flood from before this update, so treat those as old), and nothing is run again by itself. Also run again any ACC, quadtree ACC or NIT run with rain on a deep reservoir or lake that ran on a GPU (a Mac by default): the single-precision build could lose or make a large share of that rain without a warning.
- **A maximum velocity can drop while depth and extent stay the same.** An ACC run with an ambient or other steady inflow from time 0 reported a false peak speed (and depth x speed) at the inflow cells, from the first 10 s step. In one test the reported maximum went from 38.9 to 13.8 ft/s.
- **Use FV1 for a sudden dam break** with the pool on the grid (a dam that goes all at once, not a breach hydrograph). On the test case ACC peak depths moved by up to 0.3 m and the flooded area grew about 2.5 %. ACC still reads too deep and too wide there: about 15 % more wet cells than FV1.
- **FV1, FV2, DG2 and sub-grid FV barely move.** Volumes and peaks move by up to about 1 % where rain or an inflow steps suddenly. FV2 and DG2 also move where an inflow starts on dry or shallow ground: a sudden one made water in its first step, which showed as a volume error (15.0.1). On a GPU, FV1, FV2 and DG2 lost water from a flood only a few cells wide, which also showed as a volume error (14.16.4); run such a run again.
- **Windows PCs with an Intel Arc now use it.** See *Which computer part runs it* under *Which flood engine to pick* for the solvers, the precision and how to go back to the CPU.
- **A misspelt word stops the run.** A word in a Boann case file (or in `words` under `model.storm_losses`) that is a letter or two from one Boann reads, or that lacks its value, now stops the run and names the word it looks like. Before, it was ignored without a message. Boann's own command line lists any other word it does not know in a warning. The Runner does not: such a word in `model.storm_losses` is ignored without a message, so check the spelling.
- **A dam started under an older Boann, or on another device, starts over** instead of resuming, so one dam does not mix two versions or devices.

## A fallback culvert cut and the road breakline (Runner 3.161.0, Boann 14.11.2)

**Where you meet it.** A Boann run with road or rail breaklines, at a culvert Boann could not place as a link, so the Runner cut the barrel into the DEM. On Absaraka (ND00199) that was the 3-barrel 3.4 x 0.9 m culvert at 35TH ST SE (NBI 9123230). The link was refused ("no valid cell with bed below the soffit within 3 cells"). The cut was in the 10 m DEM, and the breakline crest stayed at the uncut road (941.6-942.1 ft). Boann keeps a face whose crest stands above both cut cells. On sub-grid FV that crest is also written onto every sub-edge sill, so the notch passed no water: the pool held at 940.6 ft, just under the crest, and spilled northeast into Casselton.

**What 3.161.0 does.** Crest samples are lowered to the final notch bed on a face the notch opened, and only more than a quarter cell inside that face, so the next road face keeps its crest. A neighbour already at or below the cut counts as open (the channel beside the road is often below the invert, so the notch never changes it). A neighbour that still stands above the cut keeps the road crest. Notches are applied in order, so a later notch that takes its invert from ground an earlier notch already lowered opens at that deeper bed. On an opened face the crest is the cut bed, so the face is dropped and, on sub-grid FV, the sub-edge sills stay at the cut bed. A line that crosses no opened face is written unchanged, including a run whose culverts all placed as links.

**Boann 14.11.2, in the same fix.** The Boann side (an off-axis search for the cell below the soffit, and in 14.11.3 the level layer) is described in *Boann 14: what else changed*. Needs DamSafety Core with Boann 14.11.2 or later. A culvert with no cell below the soffit in that reach is still cut into the DEM.

**What moves.** Results move where a fallback cut meets a breakline, and where a culvert the wider search now places used to be cut. The blocked-crossing check walks each fallback culvert, so a wall off the steepest-descent trace is reported (*Culvert crossings and the "still blocked" check*).

## Why a domain edge was flagged (Runner 3.163.0)

**Where you meet it.** The run log, the warnings when the domain hits a cap, `run_report.md` (section **Downstream extent (ND 5.1.1(f))**, the **Over** column and the lines under the pass table) and the Word submittal report. The two settings are on the run tool:

- **"Extend the domain while the flood leaves an edge deeper than (ft; starting value 1 is the engineer's, a screening value you choose)"** (`EDGE_TOL_FT`, 1.0 ft). An edge whose deepest water is over this grows by the **"Extension step (mi)"** (`STEP_MI`, Advanced, 3).
- **"Also extend the edges the water leaves through (under the edge tolerance too) once this % of the breach volume has left the model (0 = off; starting value 5 is the engineer's, a screening value you choose)"** (`OUTFLOW_EXTEND_PCT`, Advanced, 5; 0 turns the outflow rule off). Once that share of the breach volume has left, an edge that is wet past the arrival depth and carries at least 10% of the water leaving the model grows too, however shallow it is.

**What the words used to say.** Before 3.163.0 an edge grown for the outflow rule was still logged and reported as "deeper than 1.0 ft". On Absaraka (ND00199) pass 1 the east edge was 0.95 ft deep with 22.85% of the breach volume leaving, and the extending line still said the edge was deeper than 1.0 ft. The flood itself did not move; only the sentence did.

**What you read now.** The log line is `Flood leaves through ...; extending.` The phrase names the rule:

- depth only: `E deeper than 1.0 ft`
- outflow only, depth under the tolerance: `E over the 5% outflow rule (22.85% of the breach volume left the model; max depth 0.95 ft, not over 1.0 ft)`
- both on the same edge: the depth clause and the outflow clause, and "deeper than 1.0 ft" only for an edge that is actually over the tolerance

The pass table's **Over** cell labels each edge `(depth)`, `(outflow)`, or `(depth and outflow)`. The same sentence is in the cap warnings (the domain-run limit, the largest-domain cap **"Largest domain side (mi)"**, and the wall-clock budget). A pass record from before this release keeps the bare edge letters (`E`, with no word in brackets): it has `edges_over_outflow` and not `edges_over_both`, and the older field listed only the shallow edges, so a deep edge that also met the outflow share cannot be told from a depth-only edge.

## A domain edge with no terrain is a closed wall (Runner 3.167.0)

**Where you meet it.** The run log and the run warnings, on a domain that has grown past the DEM. The Edenville-Sanford 30 m / 48 h Boann FV1 run (run by hand on a Windows PC) stopped after 203 min at the Sanford stage with `run.bci line 8: the W edge line covers no valid edge cell`. The Sanford domain had grown past the corridor DEM on the west, so the whole west column was NoData. Boann refuses a boundary line that covers no valid cell. LISFLOOD-FP ignores such a line. No water can cross an all-NoData edge.

**What 3.167.0 does.** That edge is left out of the `.bci`, the same way a closed edge is, and the run goes on. The log and the warnings say, for a west edge: `The W edge of the model domain has no terrain (all NoData: the domain runs past the DEM), so it is written as a closed wall instead of a free boundary. Water cannot leave there; extend the DEM if the flood should.` An edge that is only partly NoData keeps its open line (Boann covers the valid cells). A run whose four edges all had valid cells is unchanged. The 90 m legs, which gate every pull request, never hit this. Extend the DEM when the flood should be allowed to leave that side.

## LISFLOOD-FP FV2 and MWDG2 need a CUDA build (Runner 3.165.0)

**Where you meet it.** The run tool's advanced **"LISFLOOD-FP solver (Default = the NDBREACH_LISFLOOD_SOLVER environment variable, else the provider setting, else ACC)"** (`SOLVER`; environment `NDBREACH_LISFLOOD_SOLVER`). The list is *Default*, *ACC (local inertial, default)*, *FV2 (second-order finite volume, slope limiter)* and *MWDG2 (adaptive multiwavelet DG2, slope limiter)*. ACC stays the default. This is LISFLOOD-FP's FV2, not Boann's FV2 (*Which flood engine to pick*).

**Why a CPU build is refused.** In LISFLOOD-FP 8.3 the `fv2`, `mwdg2`, `hwfv1` and `acc_nugrid` solvers exist only in the CUDA code. A build without CUDA, which is every build `scripts/build_lisflood_*.sh` makes, used to read the keyword, print no warning, and run the legacy solver with time steps of 1e-4 to 1e-5 s: hours for a run FV2 finishes in minutes, and the legacy solver's answer. Found on a Windows PC (a 1 s test: `fv2`, `mwdg2` and no solver keyword wrote the same mass file). The old check passed because the output files existed.

**What you see from 3.165.0.** The run stops at the start, before any model step, and does not fall back to another solver. The message says the executable has no CUDA and names the choices that do run: ACC on that CPU build, or a Boann engine (Boann FV2 or DG2, on any CPU or GPU). `hwfv1` and `acc_nugrid` were never offered; asking for one by name now says they are CUDA-only. A build the Runner cannot recognise as LISFLOOD-FP 8.x, or a CUDA build, keeps the older check (the Runner still writes no `cuda` keyword, so a CUDA build has not been run through it). A run that was already on ACC is unchanged.

## HEC-RAS: a wider domain has to overlap the flood (Runner 3.162.0, 3.166.0)

**Where you meet it.** The HEC-RAS export, when you ask for a 2D area larger than the buffered flood outline, or when the mesh has banded roads and inventory bridges. The version table is in *HEC-RAS export: what changed since Runner 3.137.0*. Nothing here changes a Boann, LISFLOOD-FP or ANUGA run. A package built before 3.162.0 does not have these; rebuild it.

**Bridge openings (3.162.0, on).** A guessed culvert within 75 m of an inventory bridge (`bridge_match_m`; bridges already modelled as a run bridge structure are left out) keeps its guessed box. The opening width is spans times the smaller of the NBI max span and the structure length divided by the spans (the structure length alone for an NDDOT bridge), cut into the road weir: centred on the lowest ground beside the road within max(60 ft, that width) of the crossing, down to the mean of the lowest lidar 20-45 ft outside the deck on both sides, and never below the channel bed. Bridges come from `bridge_inventory` (`NDBREACH_HECRAS_BRIDGE_INVENTORY`, files separated by `;;`) or from the run's own culvert inventory (`run_report.json` `inventory_bridges`, written by runs from 3.162.0). `bridge_openings` / `NDBREACH_HECRAS_BRIDGE_OPENINGS=off` turns it off. Exports of runs with `guess:` culverts on NBI bridges move.

**Corner cells (3.162.0, on).** Where two banded lines meet (an L or a T, at least 30 degrees off straight) and the cell inside the corner is a pit (its 10th-percentile ground more than `corner_pit_ft`, 1 ft, above its minimum), the corner block is removed when that makes the pit shallower and the cell stays within HEC-RAS's 8 faces. `corner_cells` / `NDBREACH_HECRAS_CORNER_CELLS` is `merge` (default), `check` (report only) or `off`. On the Absaraka D2 mesh this removes the same 7 points D4 removed by hand. Meshes with banded roads meeting at a pit move.

**A wider, closed domain (3.162.0, opt-in).** `domain_extent` (`NDBREACH_HECRAS_DOMAIN_EXTENT`, `xmin,ymin,xmax,ymax`; `domain_extent_crs` / `NDBREACH_HECRAS_DOMAIN_EXTENT_CRS`, default the model CRS) unites the 2D area with a box. Outflow mode `none` (`NDBREACH_HECRAS_OUTFLOW=none`) writes no boundary line and no downstream boundary: closed walls, as in the Absaraka 78 h build. While both are unset, the domain is the one from before 3.162.0.

**The overlap rule (3.166.0).** The mesh keeps only the piece of the 2D area that holds the dam. Before 3.166.0 a box that only shared a corner or an edge with that piece, or overlapped it by a sliver, was accepted: the union was then two pieces, the mesh kept the piece with the dam, and the build note still reported the larger area, so the box was dropped with no message. The build now stops, and the message names the overlap. The box has to overlap the dam's piece by more than one cell and end up in one polygon with it. A flood outline that is already several pieces is fine when the box joins the dam's piece: the mesh keeps that piece, as before. A box inside the area is still fine. The check runs after the build simplifies the union (tolerance a quarter of a cell), which can cut a thin neck; the box is held to the part of it further in than that simplify distance, because the simplify can move an edge that far where the area's edge meets the box's at a shallow angle. Three messages you can get:

- `domain_extent does not touch the 2D area (the buffered flood outline); give a box that overlaps it`
- `domain_extent only touches the part of the 2D area with the dam (the two overlap by ... square model units; more than one cell, ..., is needed)...`
- `domain_extent and the part of the 2D area with the dam do not make one connected area; the mesh would keep only that part and drop the box...`
- `domain_extent is too thin to keep: its narrow side is under ... model units (twice the ... the mesh outline is simplified by, half a cell)...Give a box at least a cell wide.`

**Corner merge and the bridge bed (3.166.0).** The merge is given the protected points (breakline points, the dam row and the breach) and carries them through the structure breaklines, so it leaves a corner whose merge would delete one of them. It also checks the 8-face limit on the cells that take over the removed points' sides, not only on the merged cell, and leaves the corner when a neighbour would go over 8 faces it did not already have. A neighbourhood the mesh count cannot be built on (collinear or duplicate points) leaves the corner as it is and the build note says why; the export continues. The merge runs before the structure alignment check, so that check reads the final points. A bridge opening's channel bed is sampled on a grid of at most 3 ft that always includes the culvert line. On terrain coarser than about 30 ft the old grid had one off-centre sample, so the weir was held at the bank; the bed can only get lower.

Results move only for an export whose `domain_extent` only touched the area (it stops), a corner whose merge would have broken the face limit or removed a protected point (it is left), and a bridge opening on terrain coarser than 3 ft.

## The first domain, growth in proportion to the outflow, and the breach site (Runner 3.169.0)

**Where you meet it.** The command line (`ndbreach_cli.py run` and `batch`, with a run configuration). The QGIS run tool, the wizard and the Processing tools always send the domain sizes they show, so they run as before. Results move only for a configuration that leaves `model.initial_length_mi` / `model.half_width_mi` out, for a domain that grows with more than a small share of the breach volume leaving, and for a run that sets `model.breach_site` or `dam.breach_point`.

**The first domain is estimated from the breach volume.** Leave `initial_length_mi` and/or `half_width_mi` out of the `model` block (or set them to null) and the Runner sizes the first domain itself: the volume is spread over a nominal mean depth (`model.first_domain_depth_ft`, 0.4 ft), which gives a flooded area, a reach, a trace length (1.8 x the reach) and a half-width (0.17 x the trace length). The domain is never smaller than the dialog's 4 mi / 1 mi, and never larger than 1.25 x (length) and 0.3 x (half-width) of `max_extent_mi`. A number you write, including 4, is used as written, and the two are estimated one at a time. On Absaraka (ND00199, 1,613 ac-ft) the estimate is 45.2 mi / 7.7 mi. The log and `run_report.json` (`first_domain`) show the working. An estimated domain is also carried on past the end of the flow trace (0.25 x the trace length, in the trace's last heading) and gets a wider buffer on the side the flow runs away from, because the flood front can pass the trace's end; `first_domain.carried_on` has the numbers. A length you give keeps the box round the trace as before.

**`max_extent_mi` caps the first domain too.** Before 3.169.0 it was checked only when a domain grew. A first domain over the cap is cut to a window of the cap's size that holds the dam, the inflow point and as much of the trace as fits; the run warns and `run_report.json` gets `first_domain_cut_to_max_extent`. The last growth pass now runs on the cap instead of stopping short of it.

**An edge the flood leaves through moves out in proportion to the volume that left.** Each pass moves a flagged edge by its distance from the dam x ((1 - f) ^ -2 - 1), f being the share of the breach volume that left through that edge, but at least `expand_step_mi` and at most `model.expand_max_step_factor` (5) x it. On Absaraka run 2, pass 1, 22.7 % left through an edge 14.6 mi out and the flood went 9.3 mi further; this rule gives 9.8 mi where the fixed 3 mi step gave 3. `model.proportional_growth` false keeps the fixed step and the old stop at the cap. The distances in the log (`Edges move out: ...`) and in `run_report.json` (`growth_mi`) are the distances the edges actually moved, after the cap. The new settings stay out of the checkpoint key while they are at their defaults, so a checkpoint from before 3.169.0 still resumes. This applies to every run that goes through the domain-growth loop, not only the command line.

**Where the breach goes on the dam line (`model.breach_site`).**

- `main` (default since Runner 3.192.0): the mid-crest of the main embankment, the maximum section's crest as `toe` finds it. Without a dam line it is `midcrest`.
- `midcrest` (the default before 3.192.0): the dam line's length midpoint, moved to the highest ground across the line.
- `toe`: the crest opposite the breach inflow at the downstream toe (the line station nearest the inflow, then the highest point across it), the tallest section. The inflow does not move.
- `highest`: the highest crest on the line (the highest point across the line every 1 m, as a 5 m running median, so one DEM spike is not taken for the top).

On the Absaraka line the length midpoint sits on the 4 to 8 ft north dike (1070.17 ft); `main` and `toe` give the 27 ft main embankment (1070.83 ft) and `highest` the south abutment (1071.54 ft). `dam.breach_point` `[x, y]` starts the breach exactly there and nothing moves it; it wins over every site. The report's settings list `breach_site` only when it is not `midcrest`.

**The dam line goes onto the crest ridge (Runner 3.192.0, `model.dam_line_ridge_snap_m`, default 10 m).** A DWR or DAM_LINES line is drawn near the crest, not on it (Absaraka: a median 4.5 m up the upstream face). Before the line is used, every 2 m along it the DEM is read across it within 10 m and the line moves to the highest ground; a station with no ridge within reach keeps its neighbours' move. The log and `run_report.json` (`dam_line.ridge_snap`) give the median and largest move. `0` uses the line as drawn.

**The command line reads the dam line layer and the inflow point.** `ndbreach_cli.py run` now reads `layers.dam_lines` (the line matched by `dam.dam_id` becomes the dam line and the point moves to its centre; `batch.use_dwr_lines` false turns it off). `batch` used to ignore `dam.inflow_point`; a batch of one dam now passes it, and `dam.breach_point`, to the run. A table of several dams drops both, because one point cannot serve them all, and the run says so.

**Not covered.** The estimate is a rule of thumb from the dams' earlier run reports (a mean depth of 0.15 to 1.3 ft); a dam whose flood is much deeper or shallower than that will still grow its domain by passes. No QGIS window is involved in this section.

## Top of dam, culverts and breaklines from the offline pack (Runner 3.191.0, #822)

**Top of dam.** When you pick a dam from the DWR list in *Run a dam…*, the wizard fills **Top of dam elevation** (`TOP_FT`) from the DWR record. It uses the first positive value of `crest_elev`, `top_of_dam`, `crest` and `elev_crest`; if the record has none of these, it uses the maximum-pool elevation (`max_pool_elev` or `max_pool_e`). The wizard shows the inventory value as recorded. The run converts it to NAVD88, the datum of the DEM.

- If `TOP_FT` is still the DWR value (within 0.02 ft), the wizard passes the record's vertical datum (`vertical_datum`) as `ELEV_DATUM`. NGVD 29 is converted with VERTCON at the dam point. NAVD88, DEM and LiDAR values are used as they are.
- If you change `TOP_FT` to a different value, the wizard does not pass the inventory datum. Check the datum of the value you entered: the run's datum setting applies to all the dam's elevations.
- If the inventory gives no datum or an unknown one, the wizard passes none, so a saved datum setting stays. With nothing saved, the run treats an unstated datum as NGVD 29 and warns.
- Elevations between 0 and 500 ft are still treated as a local datum and tied to the DEM.
- If the record has no crest or maximum-pool elevation, the field stays empty and the top comes from the DEM as before.

Example: Absaraka DWR-2801 (ND00199) is recorded as 1070.0 ft NGVD 29. One VERTCON shift of 1.089 ft gives **1071.09 ft NAVD88**. Enter 1071.09 by hand only with the datum set to NAVD88, or it will be shifted again.

**Raising the dam crest.** The advanced setting **"Raise dam crest cells to the top of dam in the model grid"** (`RAISE_CREST`) is **off by default**. The dam line is still used to place the mid-crest and the inflow at the toe, and the log says "crest raise is off (RAISE_CREST)". Turn it on only if you want the model cells along the dam line raised to the top of dam. This is separate from `CREST_BURN`, which keeps road and rail embankments and is still on by default.

**Culverts.** Crossings matched to an inventory culvert are now used by default (`CULVERT_BURN_MATCHED` on). Crossings with no inventory match are listed in `culvert_candidates.csv` and are not added to the model (`CULVERT_BURN_GUESSES` off). Turn `CULVERT_BURN_GUESSES` on to add them as unverified 1.2 × 0.9 m boxes. Both culvert settings can be saved in the Settings window (Dam tab); if you saved your own values before upgrading, check that they are still what you want.

From Runner 3.197.0, inventory culverts inside the model area are also used when they are off the traced flow path ([details](#inventory-culverts-off-the-traced-flow-path-runner-31970-831)).

**Where the culverts come from.** Leave `CULVERT_INVENTORY` blank to use the active offline pack: `NBI_bridges`, plus NDDOT centerline pipes and the NDDOT bridge inventory when the pack has them. If you name your own inventory files, the run uses those instead. The pack's SARP / USGS crossing points are a separate switch (`CULVERT_PACK_CROSSINGS`). The log marks pack files "(offline pack)".

**Breaklines.** The QGIS run tools now load the pack's NG911 roads, county roads and NARN railroads as Boann breaklines (*Breaklines for Boann*). The command line still takes its breaklines from `layers.breaklines`.

These changes can move a flood. Run a dam again before comparing it with a result from an earlier Runner, and note which defaults each run used.

## Setting up a run in the dam wizard, and crest burn (Runner 3.198.0, #835)

**Where you meet it.** The dam wizard, opened from Setup's *Start here…* or from *Plugins → Dam safety → Run a dam…*.

**Terrain page: elevation units.** The page checks the chosen DEM with the same check a run uses. With **DEM elevation units** set to **Detect from the raster**, it confirms when the raster records a unit. Some rasters record none, for example a VRT mosaic of LiDAR tiles. The page then shows a message under **DEM elevation units**, and the wizard does not go to the next page until you choose the unit the elevations are really in: **Meters**, **Feet** or **US survey feet**. Check the terrain's metadata; this is the unit of the heights, not of the map coordinates. Previously such a DEM got through the wizard and stopped only when the run started.

Choosing a unit does not fix every file. If the DEM has a scale or offset on its values, a vertical shift from a warped VRT, or another problem named on the page, the wizard still stops and the message names the problem. If the page says **"Elevation units could not be checked on this page."**, it could not check the file there; the run checks the file again.

**Flood engine and cell size page (the Models page).** This page now asks for the first model area and the simulated time:

| Field | Default | Meaning |
|---|---|---|
| **"First domain: downstream length"** | 4 mi | How far downstream the first model area reaches (0.25 to 200 mi). |
| **"First domain: half-width"** | 1 mi | The distance on each side of the flow path (0.1 to 100 mi). The default is 1 mi on each side, about 2 mi in all. |
| **"Simulation duration (0 = automatic)"** | automatic (0) | Hours of flood to simulate, up to 336 h. Leave it at 0 to let the Runner estimate the time. |

The wizard passes these values to the run tool as shown. A command-line configuration that leaves out the first-domain sizes still estimates them from the breach volume (*The first domain, growth in proportion to the outflow, and the breach site*, above). The **Review** page lists these values and the crest burn setting.

**Crest burn: on by default.** Crest burn raises each model cell that a road or railway crosses to the highest 1 m ground inside that cell, so embankments that the cell average would flatten still hold water back. It never lowers a cell, and it leaves the traced main channel, bridges and raises of more than 5 m alone. It is on by default in the wizard (the same page, **"Crest burn: keep road and rail embankments"**), in the Runner window and in the Processing tools (`CREST_BURN`, advanced). Clear the check box to turn it off; a setting you saved as off in the Runner window stays off.

The bridges left alone are those in the `STRUCTURES` layer, the SARP / USGS crossing points typed bridge, and the bridge records of the culvert inventory (`CULVERT_INVENTORY`, or the offline pack's NBI and NDDOT bridges). **The command line reads no inventory and no SARP / USGS points**: there only the bridges in `layers.structures` stay open, besides the traced main channel. An NBI bridge over a road, railway or path only (item 42B = 1 to 4) is not counted, so the bank under an overpass is still raised. Around an inventory bridge the road stays as the DEM has it for half the structure length (or half of spans times span) plus 1.5 model cells; a record with no width gets the 1.5 cells only. The distance is measured from the inventory's point, so a point far from the real opening does not protect it. Give that bridge in `STRUCTURES` at its real place instead: a structure named for its inventory number (`NBI 0009117200 ...`, as Hazard's culvert and bridge lines are) replaces the inventory's point, and the other inventory's record of that bridge within 20 m. Where an old bridge is now a culvert, give the culvert in `USER_CULVERTS`: the inventory bridge at it is then not left open (see [user culverts](#user-culverts-runner-32040-847)). The same bridges also keep a Boann breakline open where a culvert is modelled beside them. A dam with such bridges whose saved flood was made before the inventory's bridges were left open starts over when it is resumed.

On the command line, crest burn is `model.crest_burn` in the JSON configuration for `ndbreach_cli.py run` and `batch`. It is on if you write `true`, leave it out, or write `null`. Write `false` to turn it off. An existing study configuration that says `"crest_burn": false` still runs with it off. From 3.198.0 the wizard, window, Processing tools and command line share one default; that default was already on before 3.198.0.

Crest burn is separate from `RAISE_CREST`, which raises the model cells along the **dam** line to the top of dam and is **off by default**.

**Cancel during breakline preparation.** Press **Cancel** after the log says **"Run 1 with Boann"** and before the first time step: the run now stops promptly while it prepares road and railway breaklines and writes the model input files. Before 3.198.0, a large LiDAR dataset could keep it running for a minute or more before it stopped.

## User culverts (Runner 3.204.0, #847)

Use this option to add culverts that you have surveyed or entered by hand, or to replace inventory sizes with your own. Your culverts are combined with the NBI / NDDOT inventory. The Absaraka (DWR-2801) flood of record used 145 culverts entered by hand; those culverts are not loaded automatically.

**Default: off.** There is no separate switch. Choosing a layer or naming a file turns the option on. Leave the input empty to keep the setup as it was before 3.204.0.

### Where to enter the culverts

- **QGIS Processing:** in **Run breach model for one dam**, open the advanced parameters and choose one point or line layer for **User culverts (optional; points or lines; empty = off)** (`USER_CULVERTS`). The same input is in **Run breach models for a layer of dams (batch)** and **Sensitivity of the breach model for one dam**. The batch tool uses the same layer for every dam and reads the culverts near each one.
- **Dam wizard:** the wizard pages do not ask for user culverts. Finish the wizard to open the **Run breach model for one dam** dialog, and choose the layer there before running.
- **Command line:** put the path to one file in `layers.user_culverts` of the JSON configuration for `DamSafety_Runner/scripts/ndbreach_cli.py` (`run`, or `batch` for several dams). A relative path starts from the folder that holds the configuration file. Set it to `null` or leave it out to turn it off.

      "layers": {
        "user_culverts": "my_culverts.csv",
        "vector_crs": "EPSG:4326"
      }

  The file can be GeoJSON (`.geojson`, `.json`), CSV or GeoPackage (`.gpkg`). The command line reads **every** spatial layer in a GeoPackage, so use a GeoPackage that contains only the culverts you want. If the named file is missing or cannot be read, the command line stops.

### Points, lines and coordinates

Use one feature for each culvert.

- **Line:** the Runner uses the line as the barrel. Draw it from the **upstream end to the downstream end**. Use a line when you know the invert elevations.
- **Point:** the Runner moves the point to the nearest road, railway or breakline if one is within **30 m** (about 98 ft), and starts with a 12 m barrel across it. If there is no such line that close, it still places a barrel at your point, running east to west. Draw a line instead if the culvert is away from mapped roads or crosses in another direction.

A CSV file needs a header row. Give each point's location as `x`, `y`, or as `lon`, `lat` (`longitude`, `latitude` and `easting`, `northing` also work). For a barrel line, add `x1`, `y1`, `x2`, `y2` (or `lon1`, `lat1`, `lon2`, `lat2`), upstream end first.

    name,lon,lat,span_ft,rise_ft,shape,barrels
    County road crossing,-97.2500,46.9500,6,4,box,2
    Township pipe,-97.2450,46.9520,3,,pipe,1

On the command line, coordinates in a CSV or GeoJSON file are taken to be in the DEM's coordinate system, unless a GeoJSON file declares its own or you set `layers.vector_crs`. If your file is in the DEM's coordinate system, leave `vector_crs` as `null`. For longitude and latitude with a projected DEM, set `"vector_crs": "EPSG:4326"` (needs GDAL); naming the CSV columns `lon` and `lat` is not enough, and the run stops if the coordinates look like degrees and no coordinate system is given. `vector_crs` also applies to the other GeoJSON layers in the configuration. A GeoPackage uses the coordinate system stored in the file; if that cannot be used, the Runner warns and treats the coordinates as being in the DEM's coordinate system.

### Fields

Field names can be upper or lower case. Only a location and a **size** are required. All values are in feet unless the field name ends in `_m` (metres) or `_in` (inches). The Boann shared culvert GeoJSON (`span_ft`, `rise_ft`, `invert_up_ft`, `invert_dn_ft`) works as it is.

| What | Field names | Notes |
|---|---|---|
| Size (**required**) | `span_ft`, `width_ft`, `S_WIDTH`, `width`, `span`, `diameter`, `dia`; or `span_m`, `width_m`; or `diameter_in`, `dia_in` | Width of one barrel, or the diameter of a pipe. Must be greater than zero. |
| Rise | `rise_ft`, `height_ft`, `S_HEIGHT`, `height`, `rise`; or `rise_m`, `height_m` | Height of a box. If empty, the Runner uses the span. A pipe's rise is always its span. |
| Shape | `shape`, `culvert_shape`, `S_SHAPE` | `box` or `pipe`. `round`, `circular` and `cmp` are read as a pipe; an arch is modelled as a box. If empty, a culvert sized only by a diameter field is a pipe, and any other culvert is a box. |
| Number of barrels | `barrels`, `n_barrels`, `num_barrels`, `cells`, `S_BARRELS` | Default 1. |
| Upstream invert | `invert_up_ft`, `invert_up`, `inv_up`, `upstream_invert`, `invert_us`, `S_INV_UP`; or `invert_up_m` | Used only for a line. The first end of the line is the upstream end. |
| Downstream invert | `invert_dn_ft`, `invert_dn`, `inv_dn`, `downstream_invert`, `invert_ds`, `S_INV_DN`; or `invert_dn_m` | Used only for a line. The last end of the line is the downstream end. |
| Name | `name`, `id`, `structure_id`, `label`, `S_NAME` | Used to identify the culvert in the log and output. |
| Kind | `kind`, `type`, `structure_type`, `S_KIND`, `structtype` | Leave empty or use `culvert`. Bridges, notches, breaches and openings entered as `open` or `opening` are skipped; put bridges and notches in `STRUCTURES`. An `open bottom` culvert is kept. |

`capacity_cfs` is a flow, not a barrel size. A row with only a capacity, or with no usable size or location, is left out and the rest of the layer is still read. If one size field is empty, zero or text, the Runner tries another size field.

Enter inverts in the same vertical datum as the DEM. The Runner converts the units only. If you give only one invert on a line, the other end is read from the LiDAR. **Inverts given for a point are not used**; both ends of the barrel generated for a point come from the LiDAR.

### How user culverts combine with the inventory

The Runner first places each of your culverts, then measures distances from that placed location. The matching distance is `CULVERT_MATCH_M`, **75 m** (about 246 ft) by default. On the command line it is `model.culvert_match_m`, from Runner 3.208.0.

1. A user culvert outside the model area is skipped.
2. **`STRUCTURES` wins over your culvert.** If the placed culvert is within the matching distance of a line in `STRUCTURES` (`layers.structures` on the command line), your culvert is skipped because that opening is already modelled.
3. A user culvert skipped in either of those steps does not remove any inventory culvert and does not size any other crossing.
4. **Your culvert wins over the inventory**, both NDDOT and NBI. Every inventory culvert within the matching distance of a placed user culvert is removed, including more than one if several are that close. Other crossing candidates that close (inventory crossings and guessed road crossings) are also removed. Farther away, the inventory is kept and NDDOT still wins over NBI.
5. **An inventory bridge at your culvert** is taken as replaced by it: crest burn and the Boann breaklines no longer keep the road open there, so the water goes through your culvert. This reaches half the bridge's length plus 30 m from the point you gave (before it is moved onto the road), and needs `CULVERT_BURN_MATCHED` on. It also holds when step 2 skips your culvert. A `STRUCTURES` bridge and a SARP / USGS point typed bridge stay open.
6. A user culvert with no inventory culvert nearby is added as a new culvert. It does not need an inventory, and it can be away from the traced flow path.

Your culverts are not removed as duplicates of each other. If two of your features describe the same crossing, delete one of them before running. To use several barrels at one crossing, use one feature and set `barrels`.

### Check the result

Keep `CULVERT_BURN_MATCHED` ("Culvert inventory: cut matched NBI / NDDOT into the DEM") on; it is on by default. If it is off, your culverts are listed but not modelled, and the run warns you. You do not need to turn on `CULVERT_BURN_GUESSES`.

The setup log lists the rows that were left out and why, how many user culverts were placed or skipped, and which inventory culverts were removed. `run_report.json` records the counts in `user_culverts` (`loaded`, `placed`, `inventory_dropped`). Placed user culverts are listed in `culvert_candidates.csv` with the note "user-supplied culvert" and a name starting with `user`.

From Runner 3.208.0 the **Preview the DEM conditioning around a dam** tool places and cuts these culverts the same way a run does. Before 3.208.0 it showed the `USER_CULVERTS` input but left the culverts out of its preview.

Adding or changing user culverts can change the flood. Compare the flood extent, depths and hazard classification with a run without them, and note which layer each run used. The checkpoint records your culverts' locations, sizes, barrel counts, shapes and inverts, so a change to these is a different run.

## Inventory culverts off the traced flow path (Runner 3.197.0, #831)

From Runner 3.197.0, the run places inventory culverts (NBI culverts, NDDOT inventories and Center Line Pipes) that lie inside the model area and within **30 m** (about 98 ft) of a road or railway line. The line can be a Boann breakline or a receptor road or railway. The Runner puts the culvert across that line and sizes it from the inventory record, the same as any other inventory-matched culvert. This finds culverts under roads that the flood reaches away from the single traced flow path.

Previously an inventory culvert was used only to size a crossing where the traced flow path (or a `CHANNEL_LINES` line) met a road, or near that path at a SARP / USGS crossing point. Other inventory culverts could be left out, and the road then blocked the water at those crossings.

- An inventory bridge is not added this way: bare-earth LiDAR already has the opening under a bridge.
- A record without a span, or more than 30 m from any of these lines, is not added this way. The log says how many records were not near a line.
- If an existing crossing is already within the matching distance (`CULVERT_MATCH_M`, default 75 m), no new crossing is added there; the existing one is matched to the inventory as before.
- Unmatched culvert guesses are still only listed unless you turn on `CULVERT_BURN_GUESSES`. The added inventory culverts are modeled when `CULVERT_BURN_MATCHED` is on (the default).

This is on by default (`culvert_inventory_all` in the Runner's run settings). The run log says how many were placed, and `run_report.json` records the number in `culvert_inventory_off_path.added`. At Absaraka DWR-2801 (6 m, Boann FV1, 34 h), the modeled NBI culverts went from 2 to 14 and the wet area from 2,827.5 to 2,837.4 ac. Run a dam again before comparing its results with an earlier Runner if its flood reaches such a crossing.

## How-to: check roads and railroads at bridges (Hazard 2.31.0, Hazard Lite 0.5.0; #821)

Bare-earth LiDAR often leaves out a bridge deck, so the ground under a road or railroad reads as the channel bottom. Earlier versions could count the water in that channel as flooding the road or track. Both plugins now compare the water with the deck.

1. Run *Classify…* in Hazard, or classify in Hazard Lite, with the flood's `WSE (Max).tif` and the 1 m DEM available.
2. Open `QA/Line_Crown_Check` in the Hazard output, or `line_crown_check.csv` in the Hazard Lite output.
3. Look for **`under bridge, dry deck`**. The water there is in the channel and does not rise above the deck or the approach crown, so that stretch does not count toward the road or railroad class.
4. Check any row whose note says there was no WSE or 1 m DEM. A mapped bridge is also marked `under bridge, dry deck` in that case, and the plugin asks you to verify that the deck is dry. Supply the missing rasters and classify again, or check the bridge yourself.

**How a bridge is found.**

- **Hazard:** the road or rail feature itself is tagged as a bridge (for example OSM `bridge=yes`, including NARN rail segments marked as bridges), or the line passes a mapped bridge in the crossing data (OSM crossings, NBI). A road or rail feature that is itself tagged needs no separate mapped bridge. Its deck is then found from the opening in the 1 m DEM. If the DEM shows no opening on that feature (for example a short bridge segment that ends at the abutments), the ground may be the channel bottom: where the stretch also reaches ground with no water level, it is not counted and its note asks you to verify the deck.
- **Hazard Lite:** the optional `NBI_bridges.gpkg` and `OSM_crossings.gpkg`, found beside the road or rail layer, in a `roads` folder there, or in the `roads` folder one level up. Lite does not read a bridge tag from the road or rail feature itself. If those files are missing, Lite still checks railroad openings in the terrain.
- **Both, railroads only:** an opening in the 1 m DEM where the bare earth drops well below the track on both sides is treated as a bridge even if no map names it. Lite requires the drop to be at least 1.5 m within 40 m on both sides, with a steep side. An unmapped dip in a road is still read as the road.

**The 50 ft rule.** A road or railroad is matched to a mapped bridge only if the line passes within **50 ft** (on the ground) of the bridge point, and the bridge carries the same kind of line (road or rail). This keeps a parallel road or track from taking a neighbouring bridge. Once the line matches, wet samples up to 200 ft from the bridge point, or half the structure length plus 30 ft if that is more, are treated as on the bridge.

**What counts.** The deck is estimated from the approaches. The stretch counts only when the maximum water surface is **above** the deck or approach crown. Culverts and fords in the crossing data are not treated as bridges: over a culvert the DEM is the road.

**Missing water levels (Hazard).** The dry ground at the edge of the flood has no water level, and it counts as dry. Where a value is missing inside the flood, the stretch still counts if the water is above the deck anywhere else on it. Otherwise it is not counted, and its note asks you to verify the deck. A gap counts as missing values when the water starts again within 200 ft along the line, or when the line ends in the gap within about one cell of the water; any other gap is read as dry ground. On a railroad opening that no map names, such a stretch is counted with the grid depth instead.

On Absaraka DWR-2801, 0.52 ft of water under the BNSF KO bridge had made the dam ND High; the approaches are about 12.4 ft above that water. With this rule that stretch is under the bridge with a dry deck. Re-classify existing flood results to apply the new rule; the flood itself does not need to be run again. A class can go down.

## Offline runs use the Oct 29 offline pack

Offline runs now use `offline_packs_20261029_full`. The older `offline_packs_20261021` pack no longer exists, so point any saved "Pack:" setting or script at the Oct 29 pack.

## Not verified in this guide

- The Boann 17.1.4 to 18.0.0 update (*Boann 17.1.4 to 18.0.0: what moves and what to run again*) was written from Boann's version notes at commit 5279dab8 and from old-against-new runs of made-up valleys on the CPU, through the Runner's command line and Screening's step 7 code. No real dam was run old against new, nothing was run on a graphics card, and no QGIS window was opened for it.
- The Boann 17.0.11 to 17.1.4 update (*Boann 17.0.11 to 17.1.4: what moves and what to run again*) was written from Boann's source at commit 70a336e5 and its version notes. No flood was run old against new, and no QGIS window was opened for it.
- The Boann 17.0.10 to 17.0.11 update (*Boann 17.0.10 to 17.0.11: what moves and what to run again*) was written from Boann's source at commit 1ecc594c and its FREE-edge reference test. No flood was run old against new, and no QGIS window was opened for it.
- The Boann 17.0.6 to 17.0.10 update (*Boann 17.0.6 to 17.0.10: what moves and what to run again*) was written from Boann's source at commit b7be8d1e, its tests and old-against-new runs of small test valleys on the CPU. No real dam was run old against new, and no QGIS window was opened for it.
- The Boann 17.0.5 to 17.0.6 update (*Boann 17.0.5 to 17.0.6: what moves and what to run again*) was written from Boann's source at commit 52fb19f9 and its CLI test. No flood was run old against new, and no QGIS window was opened for it.
- The Boann 17.0.4 to 17.0.5 update (*Boann 17.0.4 to 17.0.5: what moves and what to run again*) was written from Boann's source at commit 47dba376, its tests and old-against-new runs of a small test valley on the CPU, with a few on an Intel Arc. No real dam was run old against new, no Mac was used, and no QGIS window was opened for it.
- The Boann 16.2.0 to 17.0.4 update (*Boann 16.2.0 to 17.0.4: what moves and what to run again*) was written from `DamSafety_Core/boann/hydro/version.py` at commit 1fd4e8b6, Boann's tests and old-against-new runs of small test valleys on the CPU. No real dam was run old against new, no GPU was used, and no QGIS window was opened for it.
- The Boann 16.1.4 to 16.2.0 update (*Boann 16.1.4 to 16.2.0: what moves and what to run again*) was written from `DamSafety_Core/boann/hydro/version.py` at commit aa5485d7, Boann's tests and old-against-new runs of Boann's two test valleys on the CPU: ACC, quadtree ACC, NIT, FV1, quadtree FV1 and DG2 gave the same files, and FV2 moved only where the inflow was two cells from an open edge. No Runner or Screening deck was run old against new, and no QGIS window was opened for it.
- The precision setting (*To choose the precision*), the rain wording and the measured figures in *Boann 15.0.1 to 16.1.0: what moves and what to run again* were written from the source and from old-against-new runs of Runner and Screening decks on one Windows PC. The Arc times are from that PC while it was in use. No QGIS window was opened for it.
- The Boann 15.0.1 to 16.1.0 update (*Boann 15.0.1 to 16.1.0: what moves and what to run again*) was written from `DamSafety_Core/boann/hydro/version.py` and the Boann README at commit 7f270585. No QGIS window was opened and no heavy hydraulic gate was run for it.
- The Boann 14.16 to 15.0.1 update (the device and rain wording and *Boann 14.16 to 15.0.1: what moves and what to run again*) was written from `DamSafety_Core/boann/hydro/version.py`, the Boann README and old-against-new runs of Runner and Screening decks on one Windows PC with an Intel Arc. No QGIS window was opened for it.
- The Runner 3.169.0 section (*The first domain, growth in proportion to the outflow, and the breach site*) was written from `docs/CHANGELOG.md`, `DamSafety_Runner/core/domain_sizing.py`, `core/workflow.py`, `scripts/ndbreach_cli.py` and `DamSafety_Core/damsuite/midcrest.py` on the PR branch, and from `tests/test_v3169.py`. The Absaraka figures are the PR's. No QGIS window was opened and no model was run for the guide.
- The 2026-12-14 update (Runner 3.161.0 through 3.167.0, Boann 14.11.2 and 14.11.3) was written from `docs/CHANGELOG.md`, the merged pull requests (#724, #728, #723, #736, #737, #738) and the source on main at 105f5091 (`DamSafety_Runner/algorithms.py`, `core/workflow.py`, `core/lisflood.py`, `core/hecras_model.py`, `core/hecras_corners.py`, `core/hecras_bridges.py`, `core/hecras_solver.py`, `DamSafety_Core/boann/hydro/version.py`). No QGIS window was opened, no model was run, and no HEC-RAS export was rebuilt. Menu labels, environment variables, defaults and the log sentences are the ones in that source.
- The 2026-12-12 update (Runner 3.160.0, Boann 14.11.1, Screening 0.79.0) was written from `docs/CHANGELOG.md`, each plugin's `metadata.txt` and the source on main at 9fb359d (`DamSafety_Runner/algorithms.py`, `core/lisflood.py`, `core/structures.py`, `core/boann_breaklines.py`, `core/storm_grid.py`, `core/hecras_*.py`, `scripts/ndbreach_cli.py`, the Boann README). No QGIS window was opened, no model was run, and no HEC-RAS export was rebuilt for it. The Runner's menu labels are quoted from the code; the environment variables and defaults are the ones in the code.
- These descriptions come from PR text and source code. None of the window steps were checked in a running QGIS.
- The exact list of fixes in #27 and the details of #11 and #16 are summarized from PR titles and commit headlines only.
- No window steps for #22, #30, #32, #76, #84, #92, #93 or #96 were tried in QGIS. The #93 labels were checked in main's source at d217ec2, and the #92 `WATER_MASK` label and lookup order and the #96 names at b0c2ad5.
- The #131 (arrival depth) and #137 (HEC-RAS time limit) names, labels, defaults and rules were checked in main's source at 732f597. No window was opened in QGIS, and no model was run.
- The #132 (ANUGA threads) names, labels and rules were checked in main's source at caaf850 and against the PR's real-ANUGA check (`/workspace/anuga_threads_pr/real_check.log`). The Processing Options path was not opened in QGIS.
- The #126 zone colours, labels and opacity were checked in main's source at 034e9d7 (`DamSafety_Hazard/helpers.py`, `styles/acer_zones.qml`, `styles/acer_zone_points.qml`). The QGIS menu paths in the transparency tip are the standard QGIS 3.34 ones; they weren't opened in a running QGIS for this guide.
- The #171 offline-pack sections (formats, folder pack, pack check messages) were checked against the PR's diff at 6b24a2b (`damsuite/packcheck.py`, `DamSafety_Hazard/offline_pack.py`, `data_tab.py`, `datafolder_tab.py`, `download.py`, `pipeline.py`, `checks.py`, `DamSafety_Screening/core/preflight.py`, `DamSafety_Runner/core/report_metrics.py`). The real-pack results are SWE's. No window was opened in QGIS. Items marked *pending decision* wait on PierreD.
- The #208, #210, #211, #212 and #213 sections were checked in main's source at 7feee1f (Runner 3.11.0, Hazard 2.19.0) and in the PR diffs and texts. No QGIS window was opened and no model was run. The DWR-3034 figures come from its review (`reviews/DWR-3034/REVIEW.md`).
- The current versions are Hazard 2.19.1 / Runner 3.11.1 (#218, main b8e4bc1: label check, `ND_DAM_OFFLINE` rule, hillshade z factor, culvert channel bed on a slope, ANUGA volume note wording, metadata.txt fixes so `qgis_process` loads the Hazard provider). The 2.19.1 / 3.11.1 notes above were checked in main's source at b8e4bc1 (`DamSafety_Hazard/basemap.py`, `DamSafety_Runner/core/structures.py`) and #218's changelog; not tried in QGIS.
- #213: by the PR, spec test 8 (Windows OSGeo4W 3.34 / macOS 3.40 behind a proxy) was not run, tests 4 and 5 used a synthetic Casselton fixture (not the DWR-2801, 3034 or 2865 results), and test 6 (the look against the review maps) was by eye only. The sample PNGs the PR names were never committed. CI has no matplotlib, so the Runner PNG checks skip there. That fast runs and ensemble members keep imagery off was checked in the Hazard code (`FAST_RUN_OFF`, `ensemble.py`); for the Runner only the ensemble cache key was checked. Hazard's "an offline pack means no web imagery" rule and the #210 bed floor default (off) are waiting for PierreD, and so is whether the #212 1 m channel depth should decide fords.
- Small oddity: Hazard's `report_imagery` default is True in `pipeline.DEFAULTS`, but two reads in `pipeline.py` fall back to False when the key is missing from the settings. Saved settings normally carry it; not tried in QGIS.
- The installed copy of the plugins may lag behind main.
- The Hazard 2.23.15 background-job section was checked in the source and the stub-QGIS tests only; no import, check or watch was run in a real QGIS for this guide (the PR lists the manual checks).
