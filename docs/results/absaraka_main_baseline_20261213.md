# Absaraka (ND00199) post-merge main Boann baseline, 2026-12-13: Run 1 (clean main) and Run 2 (DEM-extended east edge) vs the PR #724 wide candidate, Boann #710 and the 79 h HEC-RAS 7.0.2 run

Prepared by Docs & QA on 2026-12-13 (CST) for review. Detail and verification: Docs & QA staging folder `/workspace/docs_qa/absaraka_main_baseline_qa/` on the shared box (`run1_verification.md`, `run2_verification.md`, `QA_NOTES_run1.md`, `QA_NOTES_run2.md`). Linked from `docs/RESULTS_LOG.md`. Follows [`absaraka_pr724_wide_20261212.md`](absaraka_pr724_wide_20261212.md) (PR #729) and [`absaraka_dec10_runs_20261210.md`](absaraka_dec10_runs_20261210.md) (#710 baseline and the 79 h HEC-RAS run).

All times CST. The PC (DESKTOP-D5DBCJC) clock is Pacific: `Get-TimeZone` returned "Pacific Standard Time" at 12:36 PM Pacific = 2:36 PM CST, and the run folder's file times (12:26 PM) match the driver log's exit line. Checked again at 3:32 PM Pacific = 5:32 PM CST: still Pacific Standard Time. PC timestamps below are converted (+2 h). The box clock also reads PST, so box file times are 2 h earlier than CST.

Tags: **[V]** verified by Docs & QA from the run's rasters, `run.mass`, `lisflood.log`, `results/run.culvert`, manifest, report, state files and driver log (copied read-only from the PC), or from GitHub. **[R]** relayed or carried over from an earlier verified page. **[P]** pending.

## What this page covers

- **Run 1**: Boann ACC on the clean post-merge `main`, same inputs and config as the PR #724 wide candidate (only the output folder name differs). Done.
- **Run 2**: same code, DEM extended east from E 652,000 to E 660,000, max_extent_mi 27. Ran 2:34:10 PM–5:18:02 PM CST. Reviewed below.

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

Pass 2 → pass 3 (same 78.69 h clock, +4.83 km): outflow 20.80 % → 13.05 %. The drop comes from later arrival at the edge (48.3 → 60.3 h); the end discharge rose (92 → 118 cfs). The front moves east about 436 m/h (E 649,000–655,500) and would reach about E 664,000 by 78.69 h. One more +3 mi step (E ≈ 660,324) would likely still leak about 5–7 % and would pass the DEM end (E 660,000). Suggested next run: DEM to at least **E 667,000**, `max_extent_mi` **34**, `max_iterations` ≥ 6, same code and inputs.

## Figures

Docs & QA figures are on the box in `/workspace/docs_qa/absaraka_main_baseline_qa/figs/` (not in the repo, as for the earlier results pages): `fig1_run1_vs_hec_overview.png`, `fig2_casselton_wide_run1_hec.png`, `fig3_run1_minus_wide_and_east.png`, `fig4_run2_vs_hec_overview.png`, `fig5_run2_minus_run1_and_east.png`, `fig6_east_profile_and_outflow_by_pass.png`.

## Status recommendation

**Hold: Runs 1 and 2 are verified candidates, not the baseline.** Run 1 reproduces the PR #724 wide candidate on clean post-merge `main`. Run 2 shows the Boann comparison window does not depend on the east edge (0 cells changed west of E 645,840). But both runs fail the Runner's extent check: Run 2 still loses 13.05 % of the breach volume through an east edge 1.16 ft deep, with 118 cfs still leaving at the end, so east-side results are minimums and the depths in the last ~0.9 km of the old domain are drawn down. Casselton is still 0 addresses against HEC's 6. Promote only after a run that passes the extent check (outflow under 5 %, east edge ≤ 1 ft) and keeps the Boann window unchanged, or if Nick decides an open east edge is acceptable for the window comparison. See `QA_NOTES_run1.md` and `QA_NOTES_run2.md` on the box.
