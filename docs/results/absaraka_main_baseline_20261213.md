# Absaraka (ND00199) post-merge main Boann baseline, 2026-12-13: Run 1 (clean main), Run 2 (DEM-extended east edge) and Run 3 (40 mi domain, 96 h) vs the PR #724 wide candidate, Boann #710 and the 79 h HEC-RAS 7.0.2 run

Prepared by Docs & QA on 2026-12-13 (CST) for review. Detail and verification: Docs & QA staging folder `/workspace/docs_qa/absaraka_main_baseline_qa/` on the shared box (`run1_verification.md`, `run2_verification.md`, `run3_verification.md`, `QA_NOTES_run1.md`, `QA_NOTES_run2.md`, `QA_NOTES_run3.md`). Linked from `docs/RESULTS_LOG.md`. Follows [`absaraka_pr724_wide_20261212.md`](absaraka_pr724_wide_20261212.md) (PR #729) and [`absaraka_dec10_runs_20261210.md`](absaraka_dec10_runs_20261210.md) (#710 baseline and the 79 h HEC-RAS run).

All times CST. The PC (DESKTOP-D5DBCJC) clock is Pacific: `Get-TimeZone` returned "Pacific Standard Time" at 12:36 PM Pacific = 2:36 PM CST, and the run folder's file times (12:26 PM) match the driver log's exit line. Checked again at 3:32 PM Pacific = 5:32 PM CST: still Pacific Standard Time. PC timestamps below are converted (+2 h). The box clock also reads PST, so box file times are 2 h earlier than CST.

Tags: **[V]** verified by Docs & QA from the run's rasters, `run.mass`, `lisflood.log`, `results/run.culvert`, manifest, report, state files and driver log (copied read-only from the PC), or from GitHub. **[R]** relayed or carried over from an earlier verified page. **[P]** pending.

## What this page covers

- **Run 1**: Boann ACC on the clean post-merge `main`, same inputs and config as the PR #724 wide candidate (only the output folder name differs). Done.
- **Run 2**: same code, DEM extended east from E 652,000 to E 660,000, max_extent_mi 27. Ran 2:34:10 PM–5:18:02 PM CST. Reviewed below.
- **Run 3**: same code, a 39.87 × 24.49 mi first domain on a new DEM and a 96 h clock. Ran 8:03:38 PM–9:04:54 PM CST. Reviewed in the Run 3 sections below.

## Run 1 metadata

| | Run 1 [V unless tagged] |
|---|---|
| Source path (read-only, PC) | `C:\workspaces\absaraka\ND00199_boann_main_20261213\runs_main\ND00199`; box copy `/workspace/docs_qa/absaraka_main_baseline_qa/pc_outputs/run1/` (zip SHA-256 `5040e326…e8da`, checked after transfer) |
| Code | DWR_Plugins `main` `54d1a8e547e2ed84b4fd60b1ea2638661767f98d` "Runner 3.164.0: Boann 30 m by-hand job can fail … (#732)", committed 2026-12-13 1:59 AM CST. Recorded in the manifest (`software.git.commit`, branch `main`) and in `repo_commit.txt`. `main` at run start (12:48 PM CST) was still `54d1a8e5`; the next commit on `main`, `02f5ae74` (#736, Runner 3.165.0), landed at 12:46 PM CST but is not in this run. |
| Includes | PR #724 (squash `679b6c38`, 2026-12-12 6:28 PM CST), including the culvert-inlet fix `607e362a`: `culvert.py` and `boann_breaklines.py` blobs at `54d1a8e5` are identical to `607e362a`. PR #723 (`1d8d52b3`, 7:52 PM CST). PR #728 (`67c05e48`, 12:43 AM CST; commit subject says Runner 3.163.0, PR title says 3.161.0). Docs PRs #729 and #733. |
| Versions | Runner 3.164.0, Boann 14.11.3, engine "Boann ACC (local inertial) 14.6.0", core 1.21.0, GDAL 3.13.3, Python 3.12.16, Windows 11, 16 cores, float64 C++ CPU build |
| Compared with PR #724 wide | That run used PR branch commit `690494e5`, Runner 3.160.0, Boann 14.11.1, engine 14.6.0. So Run 1 vs the candidate spans the `607e362a` inlet fix plus Runner 3.160.0 → 3.164.0 (including #723, #728, #732). Config files differ only in `output.folder`; `run.par`, model terrain and DEM edits are byte-identical. |
| Solver set-up | Boann ACC, Manning n 0.05, 10 m cells, piping breach (Froehlich 2008), 256 breaklines (277,505 crest points), 145 culvert links, `NDBREACH_BOANN_CULVERT_LINKS=1`, max_iterations 3, max_extent_mi 26, qa_maps off |
| Domain / clock | Pass 1: 20.7 × 17.42 mi, E 612,530–645,840, 52.46 h, 52.9 min; east edge 0.95 ft, 22.74 % out. Pass 2: 23.7 × 17.42 mi, 10,694,456 cells (2,804 × 3,814), E 612,530–650,668, 78.69 h |
| Runtime | 98.3 min (`elapsed_min`; manifest wall 5,897.8 s). Driver 10:48:06 AM–12:26:29 PM Pacific = **12:48:06 PM–2:26:29 PM CST**, exit 0. Passes 52.9 + 43.9 min. |
| Inflow | Same routed piping breach: peak 28,671.4 cfs at 0.944 h, 1,612.59 ac-ft |
| Runner health | **FAIL**: extent cut off (maximum extent 26 mi; 21 % of the breach volume left the model); edge depth WARN (2.19 ft on the east edge, tolerance 1 ft); mass balance pass; engine pass |

## Run 1 comparison [V]

Boann window = E < 645,840. Wet = max depth at or above the threshold. Casselton = the 1,300 ND 911 addresses in the Casselton box, ≥0.1 ft (≥1 ft).

| Metric | Boann #710 | PR #724 wide (candidate) | **Run 1 (main `54d1a8e5`)** | HEC-RAS 79 h |
|---|---|---|---|---|
| Wet ≥0.1 / ≥1 / ≥2 ft, Boann window (ac) | 4,858.4 / 2,113.0 / 990.8 | 4,041.3 / 1,980.2 / 1,067.4 | **4,037.7 / 1,977.3 / 1,066.6** | 4,767.5 / 1,997.9 / 1,019.5 |
| Wet ≥0.1 / ≥1 / ≥2 ft, whole grid (ac) | 4,858.4 / 2,113.0 / 990.8 | 4,185.0 / 2,094.9 / 1,154.1 | **4,181.2 / 2,091.9 / 1,153.1** | 5,039.2 / 2,181.3 / 1,153.3 |
| Flooded area, any depth > 0 (ac) | – | 4,668.0 | **4,663.6** | – |
| Wet ≥0.1 ft east of E 645,840 (ac) | 0 | 143.7 | **143.5** | 271.8 |
| IoU with HEC, Boann window (≥0.1 / ≥0.5 / ≥1 / ≥2 ft) | 0.492 / 0.541 / 0.575 / 0.681 | 0.638 / 0.692 / 0.736 / 0.829 | **0.638 / 0.692 / 0.736 / 0.829** | – |
| IoU with HEC, whole grid (≥0.1 / ≥1 ft) | 0.472 / 0.537 | 0.627 / 0.716 | **0.627 / 0.716** | – |
| IoU Run 1 vs PR #724 wide, ≥0.1 ft | – | – | **0.9988** | – |
| Casselton 911 ≥0.1 (≥1 ft) | 17 (11) | 0 (0) | **0 (0)** | 6 (2) |
| Nearest wet cell to the six HEC-hit addresses | – | 0.92–1.13 km | **0.92–1.13 km (same)** | – |
| Casselton box wet ≥0.1 / ≥1 ft (ac) | 471.0 / 184.8 | 73.7 / 45.9 | **73.3 / 45.8** | 125.8 / 60.9 |
| Depth P50 / P99 / max (ft), Boann window | 0.83 / 6.77 / 13.21 | 0.97 / 6.88 / 12.50 | **0.97 / 6.88 / 12.50** | 0.79 / 6.57 / 12.04 |
| Depth vs HEC on shared wet cells (bias, RMSE, r) | +0.115, 0.436, 0.967 | +0.099, 0.382, 0.974 | **+0.098, 0.381, 0.974** | – |
| Velocity P50 / P95 / P99 (ft/s) | 0.52 / 3.71 / 5.80 | 0.73 / 3.97 / 5.97 | **0.73 / 3.97 / 5.97** | 0.61 / 3.23 / 4.81 |
| Max velocity (ft/s) | 21.69 at breach inflow cell | 21.69 at (622,495, 5,204,675) | **21.69, same cell (artifact)** | 13.59 |
| Max velocity >1 km from dam (ft/s) | 14.97 | 14.94 at (624,165, 5,205,045), 148TH AVE SE culvert inlet | **14.94, same cell (artifact)** | 8.65 |
| First wet beyond 10 / 15 / 20 km (h) | 6.28 / 13.73 / 37.66 | 6.26 / 9.85 / 15.51 | **6.26 / 9.87 / 15.51** | 5.04 / 7.17 / 10.74 |
| Cumulative wet ac (Boann window) by 12 / 24 / 48 h | 2,900 / 3,614 / 4,428 | 2,916 / 3,480 / 3,971 | **2,915 / 3,477 / 3,968** | 3,465 / 4,548 / 4,752 |
| Breach volume out of domain | 0 % | 20.84 % (336.1 ac-ft), east | **20.80 % (335.4 ac-ft), east; 92 cfs still leaving at 78.67 h** | 0 % (closed walls) |
| Mass closure | – | 1,276.4 + 336.1 = 1,612.5 | **1,277.15 + 335.44 = 1,612.59 of 1,612.59 injected** | [R] |
| East edge max depth (ft) | 0 | 2.19 (3 cells, N 5,198,195–5,198,215) | **2.19 (same 3 cells; N, S, W dry)** | closed wall |
| Blocked crossings (Runner check) | 1 | 0 | **0 (4 linked barriers)** | – |
| 35TH ST SE NBI 9123230 peak Q (m³/s) | – | 11.385 | **11.345** | – |
| 35TH ST SE inlet pool / outlet WSE (ft) | 940.58 / dry | 939.32 / 938.88 | **939.32 / 938.87** | 938.78 / – |
| 148TH AVE SE: guess-79 / NBI 9116181 peak Q (m³/s) | – | 4.926 / 14.909 | **4.303 / 14.913** | – |
| NBI 9117181 30TH ST SE peak Q (m³/s) | – | 16.26 | **12.85** | – |
| Culvert links / flowing / summed peak Q (m³/s) | 136 / 30 / 84.1 | 145 / 38 / 125.5 | **145 / 38 / 121.2** | – |
| Runtime | 504.6 min (box) | 96.2 min (PC) | **98.3 min (PC, 16 cores)** | 3 h 33 m 53 s [R] |

## Run 1 vs the PR #724 wide candidate: what changed [V]

- Depth: IoU 0.9988 at ≥0.1 ft. 46 cells differ by more than 0.05 ft (1.1 ac), largest 0.22 ft at (625,845, 5,203,065). 179 cells (4.4 ac, median 0.10 ft) wet in the candidate are dry in Run 1; 23 cells (0.6 ac) the reverse. Most of the lost cells are shallow late fringes, e.g. a 0.1–0.2 ft patch at E 634,975–635,015, N 5,195,705–5,195,725 that the candidate wetted at 37.7–68.2 h.
- Arrival on shared wet cells: median +0.001 h, but 502 cells (12.4 ac, median depth 0.14 ft) differ by more than 0.5 h, 479 of them later in Run 1. These are shallow fringes near the 0.1 ft arrival threshold; the channel-front stations (E bins, 10/15/20 km) are unchanged within 0.1 h.
- Culverts: 30 of 145 links changed peak Q or level by more than 0.001. Only three changed by more than 0.1 m³/s: NBI 9117181 (30TH ST SE) 16.26 → 12.85 (−21 %), guess 148TH AVE SE-79 4.926 → 4.303 (−13 %), guess 152ND AVE SE-114 2.154 → 1.975. 35TH ST SE changed by −0.04 m³/s.
- Mass: outflow 336.14 → 335.44 ac-ft; first boundary outflow 48.25 → 48.33 h.
- Unchanged: terrain, DEM edits (23 cells), `.par`, breaklines, blocked-crossing count (0), east-edge cells and depths, Casselton counts.

The `607e362a` fix ("Read culvert levels from the inlet when the outward layer is above the soffit") is the likely cause of the 30TH ST SE change, but Run 1 vs the candidate also spans Runner 3.160.0 → 3.164.0, so the attribution is not isolated.

## Run 2: DEM-extended east-edge run [V]

| | Run 2 |
|---|---|
| Source path (read-only, PC) | `C:\workspaces\absaraka\ND00199_boann_east_ext_20261213\runs_east_ext\ND00199`; box copy `pc_outputs/run2/` (zip SHA-256 `e8fc9821…dd26`, matched; DEM and model terrain inspected on the laptop) |
| Code / versions | `main` `54d1a8e547e2ed84b4fd60b1ea2638661767f98d` (manifest, branch `main`), using the Run 1 repo clone. Runner 3.164.0, Boann 14.11.3, engine Boann ACC 14.6.0. Same code as Run 1. |
| DEM | `dem1m_avg10_east660.tif`: E 606,000–**660,000** (Run 1 DEM ended at E 652,000), N 5,183,000–5,215,000, 5,400 × 3,200, 0 nodata, SHA-256 `20fe223d…09d4d`. Built by `build_east_dem.py`: USGS 3DEP 1 m `x65` tiles averaged to 10 m for E 650,000–660,000; columns E 652,000–660,000 appended. West part identical to the Run 1 DEM; seam step at E 652,000 mean −0.006 m. Model terrain 4,297 × 2,804, no nodata. |
| Settings changed vs Run 1 | `dem.path`; `max_extent_mi` 26 → 27; `max_iterations` 3 → 4; `output.folder`. `run.par`, `run.bci`, `run.culvert`, breach hydrograph identical; DEM edits the same 23 cells. |
| Passes | 1: 20.7 × 17.42 mi, E to 645,840, 52.46 h, 48.8 min, E edge 0.95 ft, 22.74 % out. 2: 23.7 × 17.42 mi, E to 650,668, 78.69 h, 53.9 min, E edge 2.19 ft, 20.80 %. 3: **26.7 × 17.42 mi**, E 612,530–655,496, 12,048,788 cells, 78.69 h, 59.1 min, E edge 1.16 ft, **13.05 %** |
| Runtime | 163.8 min. Driver 12:34:10 PM–3:18:02 PM Pacific = **2:34:10 PM–5:18:02 PM CST**, exit 0 |
| Runner health | **FAIL**: extent cut off (maximum extent 27 mi; 13 % of the breach volume left the model); edge depth WARN (1.16 ft, tolerance 1 ft); mass balance pass; engine pass. TRUNCATED warning. |
| East edge at end | 1 wet cell (E 655,495, N 5,199,515), 1.16 ft, 4.03 ft/s, first wet 60.3 h; **118 cfs still leaving at 78.67 h** (Run 1: 92 cfs). N, S, W dry. |
| Volume out of domain | 13.05 % (210.4 ac-ft). Mass: 1,402.17 in domain + 210.4 out = 1,612.57 of 1,612.59 injected (rounding); worst volume error 0 % |
| Flooded area | 4,714.3 ac any depth > 0; 4,231.3 / 2,134.9 / 1,189.4 ac ≥ 0.1 / 1 / 2 ft |
| Peak breach | 28,671 cfs |

## Comparison table, Runs 1 and 2 and references [V]

| Metric | Boann #710 | PR #724 wide | Run 1 | **Run 2** | HEC-RAS 79 h |
|---|---|---|---|---|---|
| Wet ≥0.1 / ≥1 / ≥2 ft, Boann window (ac) | 4,858.4 / 2,113.0 / 990.8 | 4,041.3 / 1,980.2 / 1,067.4 | 4,037.7 / 1,977.3 / 1,066.6 | **4,037.7 / 1,977.3 / 1,066.6** | 4,767.5 / 1,997.9 / 1,019.5 |
| Wet ≥0.1 / ≥1 / ≥2 ft, own whole grid (ac) | 4,858.4 / 2,113.0 / 990.8 | 4,185.0 / 2,094.9 / 1,154.1 | 4,181.2 / 2,091.9 / 1,153.1 | **4,231.3 / 2,134.9 / 1,189.4** | 5,039.2 / 2,181.3 / 1,153.3 |
| Flooded area, any depth > 0 (ac) | – | 4,668.0 | 4,663.6 | **4,714.3** | – |
| Wet ≥0.1 ft east of E 645,840 (ac) | 0 | 143.7 | 143.5 | **193.6** | 271.8 |
| IoU with HEC, Boann window (≥0.1 / ≥1 / ≥2 ft) | 0.492 / 0.575 / 0.681 | 0.638 / 0.736 / 0.829 | 0.638 / 0.736 / 0.829 | **0.638 / 0.736 / 0.829** | – |
| IoU with HEC, Run 1 grid (≥0.1 / ≥1 ft) | 0.472 / 0.537 | 0.627 / 0.716 | 0.627 / 0.716 | **0.626 / 0.716** | – |
| Casselton 911 ≥0.1 (≥1 ft) | 17 (11) | 0 (0) | 0 (0) | **0 (0)** | 6 (2) |
| Casselton box wet ≥0.1 / ≥1 ft (ac) | 471.0 / 184.8 | 73.7 / 45.9 | 73.3 / 45.8 | **73.3 / 45.8** | 125.8 / 60.9 |
| First wet beyond 10 / 15 / 20 km (h) | 6.28 / 13.73 / 37.66 | 6.26 / 9.85 / 15.51 | 6.26 / 9.87 / 15.51 | **6.26 / 9.87 / 15.51** | 5.04 / 7.17 / 10.74 |
| First wet beyond 25 / 30 km (h) | – / – | 21.73 / – | 21.75 / – | **21.75 / 50.13** | 16.66 / – |
| Breach volume out of domain | 0 % | 20.84 % (336.1 ac-ft) | 20.80 % (335.4 ac-ft) | **13.05 % (210.4 ac-ft)** | 0 % (closed walls) |
| Mass closure (ac-ft) | – | 1,276.4 + 336.1 = 1,612.5 | 1,277.15 + 335.44 = 1,612.59 | **1,402.17 + 210.4 ≈ 1,612.59** | [R] |
| East edge max depth (ft) | 0 | 2.19 | 2.19 | **1.16** | closed wall |
| Runner health | – | FAIL (26 mi) | FAIL (26 mi) | **FAIL (27 mi)** | – |
| Blocked crossings | 1 | 0 | 0 | **0** | – |
| Culvert links / flowing / summed peak Q (m³/s) | 136 / 30 / 84.1 | 145 / 38 / 125.5 | 145 / 38 / 121.2 | **145 / 38 / 121.2** | – |
| Runtime (PC unless noted) | 504.6 min (box) | 96.2 min | 98.3 min | **163.8 min** | 3 h 33 m 53 s [R] |

### Run 2 minus Run 1 [V]

- Boann window E < 645,840: **0 cells differ** in depth, arrival, velocity or WSE; IoU 1.000. Casselton, first-wet stations and all 145 culvert links identical.
- Inside the Run 1 grid, changes are confined to E 648,195–650,665 (458 cells). West of about E 649,750 they are ~0.01 ft; from E 649,750 to 650,665 depths rise by 0.9–1.8 ft on average (max 4.1 ft). Old edge WSE 892.35 → 894.28 ft (+1.9 ft backwater).
- East of E 650,670: 48.2 ac ≥ 0.1 ft (median 3.13 ft, max 6.68 ft), arrival 48.3–65.2 h. HEC has no water east of E 648,955 (closed wall near E 649,015; grid ends E 652,000), so there is no HEC reference for this strip.
- The east channel keeps falling to the edge (median WSE ~894 ft at E 650,500 to ~888 ft at E 655,000): still flowing out, not ponded.

### Outflow trend and the next run [V for the pass numbers; extrapolation is an estimate]

Pass 2 → pass 3 (same 78.69 h clock, +4.83 km): outflow 20.80 % → 13.05 %. The drop comes from later arrival at the edge (48.3 → 60.3 h); the end discharge rose (92 → 118 cfs). The front moves east about 436 m/h (E 649,000–655,500) and would reach about E 664,000 by 78.69 h. One more +3 mi step (E ≈ 660,324) would likely still leak about 5–7 % and would pass the DEM end (E 660,000). Suggested next run (at the time): DEM to at least **E 667,000**, `max_extent_mi` **34**, `max_iterations` ≥ 6, same code and inputs. **Run 3 superseded this:** the flood does not keep going east; it turns north near E 660,000 (see below), so the extra east DEM was not needed.

## Run 3: 40 mi first domain, 96 h clock [V]

| | Run 3 |
|---|---|
| Source path (read-only, PC) | `C:\workspaces\absaraka\ND00199_boann_east_ext35_20261213\runs_east_ext40\ND00199`; box copy `pc_outputs/run3/` (zip SHA-256 `39946ca9…f28d`, matched). DEM, model terrain and `run.maxtm` read in place on the laptop with GDAL (read-only). |
| Code / versions | `main` `54d1a8e547e2ed84b4fd60b1ea2638661767f98d` (manifest, branch `main`), using the Run 1 repo clone. Runner 3.164.0, Boann 14.11.3, engine Boann ACC 14.6.0; engine file hash identical to Run 2. **Same code as Runs 1 and 2.** |
| DEM | `dem1m_avg10_east40mi_full.tif`: E 606,000–680,000, N 5,174,000–5,226,000, 7,400 × 5,200, 0 nodata, SHA-256 `044f058e…c1cb8`. **Cell-for-cell identical to Run 2's DEM over E 606,000–660,000 / N 5,183,000–5,215,000.** New 1 m 3DEP data fill the north, south and E 670,000–680,000 strips; USGS 3DEP 1/3 arc-second fills only where 1 m data are missing (E ≥ 672,025, in the margins). **No fallback cell lies inside the model grid.** |
| Settings changed vs Run 2 | `dem.path`; `initial_length_mi` 16 → 48, `half_width_mi` 6.1 → 8.0, `max_extent_mi` 27 → 40, `max_iterations` 4 → 3; `sim_time_hr` 52.46 → **96.0** (`sim_max_hr` 96.0); breakline VRT; output folder. Hydrograph, DEM edits (same 23 cells), 145 culvert links identical. So not "same inputs": the domain, DEM extent and clock differ. |
| Domain / clock | One pass: **39.87 × 24.49 mi**, E 609,470–673,630, N 5,180,310–5,219,720, 25,285,456 cells (6,416 × 3,941), 96.0 h |
| Runtime | 61.2 min (`elapsed_min`; pass 59.1 min). Driver 6:03:38 PM–7:04:54 PM Pacific = **8:03:38 PM–9:04:54 PM CST**, exit 0 |
| Runner health | **FAIL**: extent cut off (**duration cap**, 0 % of the breach volume left the model); spreading WARN; edge depth, mass balance and engine pass |
| Edges, volume | N / S / E / W max depth 0.00 ft; boundary outflow 0 %; 1,612.59 ac-ft in the domain = injected; worst volume error 0 % |
| Flooded area | 4,861.8 ac any depth; **4,377.3 / 2,266.2 / 1,289.1 ac ≥ 0.1 / 1 / 2 ft** |
| Peak breach | 28,671 cfs; max depth 12.5 ft; max velocity 23.1 ft/s at the breach cell |

## Comparison table, Runs 1 to 3 and references [V]

Boann window = E < 645,840.

| Metric | Boann #710 | PR #724 wide | Run 1 | Run 2 | **Run 3** | HEC-RAS 79 h |
|---|---|---|---|---|---|---|
| Wet ≥0.1 / ≥1 / ≥2 ft, Boann window (ac) | 4,858.4 / 2,113.0 / 990.8 | 4,041.3 / 1,980.2 / 1,067.4 | 4,037.7 / 1,977.3 / 1,066.6 | 4,037.7 / 1,977.3 / 1,066.6 | **4,042.4 / 1,984.6 / 1,067.2** | 4,767.5 / 1,997.9 / 1,019.5 |
| Wet ≥0.1 / ≥1 / ≥2 ft, own whole grid (ac) | 4,858.4 / 2,113.0 / 990.8 | 4,185.0 / 2,094.9 / 1,154.1 | 4,181.2 / 2,091.9 / 1,153.1 | 4,231.3 / 2,134.9 / 1,189.4 | **4,377.3 / 2,266.2 / 1,289.1** | 5,039.2 / 2,181.3 / 1,153.3 |
| Flooded area, any depth > 0 (ac) | – | 4,668.0 | 4,663.6 | 4,714.3 | **4,861.8** | – |
| Wet ≥0.1 ft east of E 645,840 (ac) | 0 | 143.7 | 143.5 | 193.6 | **334.9** (139.9 east of E 655,500) | 271.8 |
| IoU with HEC, Boann window (≥0.1 / ≥0.5 / ≥1 / ≥2 ft) | 0.492 / 0.541 / 0.575 / 0.681 | 0.638 / 0.692 / 0.736 / 0.829 | 0.638 / 0.692 / 0.736 / 0.829 | 0.638 / 0.692 / 0.736 / 0.829 | **0.638 / 0.692 / 0.734 / 0.829** | – |
| IoU with HEC grid (E < 652,000; ≥0.1 / ≥1 ft) | – | – | 0.627 / 0.716 | 0.625 / 0.713 | **0.625 / 0.711** | – |
| Casselton 911 ≥0.1 (≥1 ft) | 17 (11) | 0 (0) | 0 (0) | 0 (0) | **0 (0)** | 6 (2) |
| Casselton box wet ≥0.1 / ≥1 ft (ac) | 471.0 / 184.8 | 73.7 / 45.9 | 73.3 / 45.8 | 73.3 / 45.8 | **74.1 / 45.8** | 125.8 / 60.9 |
| First wet beyond 10 / 15 / 20 / 25 km (h) | 6.28 / 13.73 / 37.66 / – | 6.26 / 9.85 / 15.51 / 21.73 | 6.26 / 9.87 / 15.51 / 21.75 | 6.26 / 9.87 / 15.51 / 21.75 | **6.26 / 9.87 / 15.51 / 21.75** | 5.04 / 7.17 / 10.74 / 16.66 |
| First wet beyond 30 / 35 km (h) | – | – | – | 50.13 / – | **50.13 / 64.04** | – |
| Depth P50 / P99 / max (ft), Boann window | 0.83 / 6.77 / 13.21 | 0.97 / 6.88 / 12.50 | 0.97 / 6.88 / 12.50 | 0.97 / 6.88 / 12.50 | **0.97 / 6.88 / 12.50** | 0.79 / 6.57 / 12.04 |
| Breach volume out of domain | 0 % | 20.84 % (336.1 ac-ft) | 20.80 % (335.4 ac-ft) | 13.05 % (210.4 ac-ft) | **0 % (0 ac-ft)** | 0 % (closed walls) |
| Edge max depth N / S / E / W (ft) | 0 | E 2.19 | E 2.19 | E 1.16 | **0.00 on all four** | closed wall |
| Mass closure (ac-ft) | – | 1,276.4 + 336.1 | 1,277.15 + 335.44 | 1,402.17 + 210.4 | **1,612.59 + 0 of 1,612.59** | [R] |
| Max velocity (ft/s) | 21.69 | 21.69 | 21.69 | 21.69 | **23.10** (breach cell, Fr 1.65) | 13.59 |
| NBI 9117181 30TH ST SE peak Q (m³/s) | – | 16.26 | 12.85 | 12.85 | **12.852** | – |
| Culvert links / flowing / summed peak Q (m³/s) | 136 / 30 / 84.1 | 145 / 38 / 125.5 | 145 / 38 / 121.2 | 145 / 38 / 121.2 | **145 / 39 / 121.19** | – |
| Domain, clock | – | 23.7 × 17.42 mi, 78.69 h | 23.7 × 17.42 mi, 78.69 h | 26.7 × 17.42 mi, 78.69 h | **39.87 × 24.49 mi, 96 h (cap)** | 79 h |
| Runtime | 504.6 min (box) | 96.2 min | 98.3 min | 163.8 min | **61.2 min** | 3 h 33 m 53 s [R] |
| Runner health | – | FAIL (26 mi) | FAIL (26 mi) | FAIL (27 mi) | **FAIL (duration cap)** | – |

### Run 3 vs Run 2 and Run 1 [V]

- **The runs start to differ at the dam (E 622,365), not at an edge.** Breach cell depth 6.03 → 6.13 ft, max velocity 21.69 → 23.10 ft/s; the solver took 244,865 steps against 203,393 for Run 2 (domain and clock differ; terrain is identical). 90.5 % of cells west of E 648,000 are bit-identical; 98.6 % differ by 0.05 ft or less (max 0.32 ft). Run 3 vs Run 2 IoU in the Boann window: 0.9987 at ≥0.1 ft, 0.9962 at ≥1 ft.
- West of E 648,000 the answer is unchanged in engineering terms: window wet area +4.7 ac at ≥0.1 ft (190 fringe cells first wet after 78.69 h; with arrival ≤ 78.69 h the window area is 4,037.7 ac, Run 2's), +7.4 ac at ≥1 ft (a pond at E 631–636 km that is 0.04 ft deeper because it is still filling at 96 h). Casselton 0 (0). 30TH ST SE culvert peak unchanged (12.852 vs 12.850 m³/s).
- **Run 2's open east edge was drawing the flood down over about 2.5 km:** Run 3 is deeper than Run 2 by 0.04 ft at E 653,500, 0.27 ft at 654,500 and about 1.0 ft over E 655,000–655,500 (up to 5 ft at the edge cells); first change over 0.05 ft at E 653,695. Run 1 was low over its last ~1.2 km (E 649,470–650,665, up to 2.1 ft).

### The 96 h cap: not a closed answer [V]

- 36.32 ac (0.8 % of the wet area) first wet in the last 10 % of the clock, steady at about 4 ac/h (7.3–8.4 ac per 2 h) from 80 h to 96 h; 8.06 ac in the last 2 h.
- **The front turns north, not east.** Past E 655,500 the flood meets a meandering channel near E 658–660 km and runs north. At 96 h the tip is at **N 5,207,925 (E 660,475), depth 0.15 ft, 11.8 km short of the domain's north edge** and 12.9 km short of the east edge. Average speed about 310 m/h from 80 to 94 h (220–490 m/h per 4 h window), no slowing; the north edge would be reached about 134 h after the breach if that continued. 139.9 ac ≥ 0.1 ft lie east of E 655,500 (median depth 2.8 ft).
- 258 ac (6 %) of the wet area, mostly interior ponds at E 632–636 km, reached its maximum depth in the last 6 minutes: depths there are still rising (about +0.04 ft since 78.69 h).
- **HEC 79 h comparison needs no Boann 79 h snapshot.** The ≥0.1 ft footprint at 79 h is the cells with arrival ≤ 79 h: IoU with HEC 0.638, unchanged. For deeper thresholds the time-of-maximum raster (`run.maxtm`) bounds the 79 h IoU within 0.015 of the final values (0.678–0.692 at ≥0.5 ft, 0.734–0.739 at ≥1 ft, 0.829–0.831 at ≥2 ft). Beyond E 652,000 HEC has no grid.

### DEM seam near E 672,000 [V]

The 1/3 arc-second fallback starts at E 672,025, but only in the DEM's north and south margins and east of the grid; **0 fallback cells are inside the model grid** (E ≤ 673,630), so the model terrain is entirely 1 m-derived. The joins inside or beside the grid (E 670,000, N 5,215,000, S 5,183,000, all 1 m) show no step (mean |step| 0.05–0.08 m, same as the interior). The flood tip is 9.2 km from the E 670,000 join and 11.3 km from the fallback boundary. The vertical datum of the new strips was not re-checked.

### Anything physically wrong [V]

- Breach cell: 23.1 ft/s in 6.13 ft of water, Froude 1.65, 6.5 % above Runs 1 and 2. A point-source artefact; velocity P99 over the grid is 5.91 ft/s.
- East reach: a draining channel (WSE 899 ft at E 647 km down to 868 ft at the tip, no reverse slope), not a pond.
- Carried, not new: Casselton 0 vs HEC 6; Boann channel timing 3–7 h behind HEC; Boann window 4,042 ac vs HEC 4,768 ac at ≥0.1 ft; inflow point 159 m from the dam point; no dam line; NGVD29 assumed; DEM crest 3.9 ft under the top of dam. The per-pass `flooded_acres_any` (4,890.2 ac) differs from the report and raster (4,861.8 ac): cosmetic.

## Figures

Docs & QA figures are on the box in `/workspace/docs_qa/absaraka_main_baseline_qa/figs/` (not in the repo, as for the earlier results pages): `fig1_run1_vs_hec_overview.png`, `fig2_casselton_wide_run1_hec.png`, `fig3_run1_minus_wide_and_east.png`, `fig4_run2_vs_hec_overview.png`, `fig5_run2_minus_run1_and_east.png`, `fig6_east_profile_and_outflow_by_pass.png`, `fig7_run3_vs_hec_overview.png`, `fig8_run3_minus_run2_and_east_profile.png`.

## Status recommendation

> Update 2026-12-14: the suggested next run below (same inputs, 168 h) was not the run that was made. Run 4 changed the breach point and four other inputs as well; see [absaraka_run4_20261214.md](absaraka_run4_20261214.md). The hold recommendation stands.

**Hold: Runs 1, 2 and 3 are verified candidates, not the baseline. Run 3 is the best of them and the one to promote after one more run.** Run 3 answers the domain question: nothing leaves a 39.87 × 24.49 mi domain, the edges are dry, mass closes, and the Boann window agrees with Runs 1 and 2 within 0.4 % (4,042.4 / 1,984.6 / 1,067.2 ac), with IoU 0.638 / 0.734 / 0.829 against HEC, Casselton still 0 (0) against HEC's 6. It does not answer the duration question: it ends on the 96 h cap with the flood still moving north at about 310 m/h (tip 11.8 km from the north edge) and the Runner marks it FAIL. The whole-grid acreage (4,377 ac) and the interior pond depths are minimums, and a baseline should not carry a FAIL flag.

Suggested next run (Nick's decision; not yet passed to Grok Bot): same code `54d1a8e5` and inputs, same DEM and domain, `sim_time_hr` and `sim_max_hr` 168 h, `max_extent_mi` 40, `max_iterations` 3 (about 105 min at Run 3's rate). Pass criteria: extent not FAIL, no spreading WARN, edges ≤ 1 ft, outflow under 5 %, Boann window within 1 % of Runs 1 to 3. If Nick accepts an open clock, Run 3 can stand in for the Boann window comparison as it is. See `QA_NOTES_run1.md`, `QA_NOTES_run2.md` and `QA_NOTES_run3.md` on the box.
