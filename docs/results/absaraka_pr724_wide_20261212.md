# Absaraka (ND00199) PR #724 wider-domain Boann run (78.69 h, 23.7 × 17.42 mi) vs Boann #710 and the 79 h HEC-RAS 7.0.2 run (added 2026-12-12)

Linked from [`docs/RESULTS_LOG.md`](../RESULTS_LOG.md). Follows [`absaraka_dec10_runs_20261210.md`](absaraka_dec10_runs_20261210.md), which holds the #710 baseline, the HEC A/D series and the 79 h HEC-RAS 7.0.2 run. All times CST. Every number is tagged:

- **[V]** verified by Docs & QA on 2026-12-12 straight from the run's rasters, `run.mass`, `lisflood.log`, manifest, report and state files on the shared box (read-only), or from the GitHub PR page.
- **[R]** relayed or carried over from an earlier verified page; not re-derived today.
- **[P]** pending.

## What this page covers

One Boann ACC run of PR #724 ("Open breakline crests through fallback culvert cuts", Boann 14.11.1, Runner 3.160.0) on the Absaraka dam-break case, run with the domain allowed to grow east. It stopped at 23.7 × 17.42 mi after two domain runs. It is compared with Boann #710 (`acc710`, same case, same 10 m terrain) and with the 79 h closed-wall HEC-RAS 7.0.2 run.

**Status: PR #724 is open and unmerged [V] (head `82c74b75`, updated 2026-12-12 5:02 PM CST). This run is a candidate re-baseline, not a baseline. The run is also flagged FAIL by the Runner itself (extent cut off at the east edge, see Status).**

## Run metadata

| | PR #724 wide [V unless tagged] |
|---|---|
| Source path (read-only) | `/workspace/absaraka_boann_pr724_wide_20261212/` (PC outputs copied to `pc_outputs/`; PC path `C:\Workspaces\absaraka\ND00199_boann_pr724_wide\`) |
| Code | DWR_Plugins PR #724 commit `690494e5` "Open the crest between a cut road and a channel already below the invert" (12:00:14 PM CST, third of four commits). The manifest records no git SHA; the match rests on the `engine.py` file time (10:00:14 on the PC clock, which is the commit time in Pacific) and the DIAG note. The PR head is now `82c74b75` (a merge of main into the branch), which this run did **not** test. |
| Versions | Runner 3.160.0, Boann 14.11.1, engine "Boann ACC (local inertial) 14.6.0", GDAL 3.13.3, Python 3.12.16, Windows 11, 16 cores, float64 C++ CPU build. Host name is not recorded in the manifest (the DIAG says DESKTOP-D5DBCJC [R]). |
| Compared with #710 | #710 ran Runner 3.157.0, Boann 14.5.0, engine 14.3.0 (box, 8 cores). **The two runs differ by six Boann releases and three Runner releases, not just PR #724.** There is no same-main control run. |
| Solver set-up | Boann ACC, Manning n 0.05, 10 m cells, piping breach (Froehlich 2008), 256 breaklines (277,505 crest points; the crest sum `z_sum` equals #710's), 145 culverts in the LISFLOOD log (#710: 136), links on; 147 structures read (21 inventory, 126 guessed, unsurveyed) |
| Terrain | `dem1m_avg10.tif`. Model terrain matches #710's on all but 35 of 9.34 million cells and matches the HEC DEM on all but 23 cells (max 7.5 m at DEM-edit cells). DEM covers the whole domain (coverage 1.0). |
| Domain / clock | Run 1: 20.7 × 17.42 mi, 9,340,124 cells, E 612,530–645,840, 52.46 h, 50.2 min; east edge 0.95 ft, 22.85 % (368.5 ac-ft) out. Run 2: 23.7 × 17.42 mi, 10,694,456 cells (2,804 × 3,814), E 612,530–650,668 (raster to 650,670), N 5,186,590–5,214,630, 78.69 h (283,284 s), 44.6 min |
| Runtime | 96.2 min in total, 2:10:55 PM to 3:47:05 PM CST on 2026-12-12 (PC clock 12:10:55 and 13:47:06, Pacific; the PC clock is Pacific by the `engine.py` file time above and the DIAG note). #710 took 504.6 min on the 8-core box, so the runtimes are not comparable. |
| Inflow | Same routed piping breach: peak 28,671.4 cfs at 0.944 h, 1,612.59 ac-ft injected [V `run_report.md`, `state.json`] |
| Runner health | **FAIL**: extent cut off (maximum extent 26 mi; 21 % of the breach volume left the model); edge depth WARN (2.19 ft on the east edge, tolerance 1 ft); mass balance pass; engine pass |

Why it says TRUNCATED at 23.7 mi with a 26 mi cap: the Runner tests the *next* domain. After run 2 the east edge was over tolerance, so the next step (+3.0 mi) would reach E 655,496. That is 42,966 m = 26.7 mi wide, over the 26 mi cap, so the loop stopped. The DEM ends at E 652,000, 3.5 km short of that next edge, so a further step would also need more terrain.

## Verified comparison

Boann window = E < 645,840 (the #710 domain). Wet area is Max Depth at or above the threshold. Casselton = the 1,300 ND 911 addresses in the Casselton box (E 634,400–637,850, N 5,194,300–5,197,600), at ≥0.1 ft (≥1 ft in parentheses).

| Metric | Boann #710 | PR #724 wide | HEC-RAS 79 h (7.0.2) |
|---|---|---|---|
| Wet ≥0.1 / ≥1 / ≥2 ft, Boann window (ac) | 4,858.4 / 2,113.0 / 990.8 | **4,041.3 / 1,980.2 / 1,067.4** | 4,767.5 / 1,997.9 / 1,019.5 |
| Wet ≥0.1 / ≥1 / ≥2 ft, whole wide grid (ac) | 4,858.4 / 2,113.0 / 990.8 | **4,185.0 / 2,094.9 / 1,154.1** | 5,039.2 / 2,181.3 / 1,153.3 |
| Wet ≥0.1 ft east of E 645,840 (ac) | 0 (outside domain) | 143.7 | 271.8 |
| IoU with HEC, Boann window (≥0.1 / ≥0.5 / ≥1 / ≥2 ft) | 0.492 / 0.541 / 0.575 / 0.681 | **0.638 / 0.692 / 0.736 / 0.829** | – |
| IoU with HEC, whole wide grid (≥0.1 / ≥1 ft) | 0.472 / 0.537 | 0.627 / 0.716 | – |
| Shared / own-only / HEC-only, ≥0.1 ft, Boann window (ac) | 3,175.6 / 1,682.8 / 1,591.9 | 3,430.6 / 610.7 / 1,336.8 | – |
| Casselton 911 ≥0.1 (≥1 ft) | 17 (11) | **0 (0)** | 6 (2) |
| Addresses shared with HEC | 6 of 6 | **0 of 6** (nearest wet cell 0.92–1.13 km) | – |
| Casselton box wet ≥0.1 / ≥1 ft (ac) | 471.0 / 184.8 | 73.7 / 45.9 | 125.8 / 60.9 |
| Depth on wet cells, P50 / P99 / max (ft), Boann window | 0.83 / 6.77 / 13.21 | 0.97 / 6.88 / 12.50 | 0.79 / 6.57 / 12.04 |
| Depth agreement with HEC on shared wet cells (bias, RMSE, r) | +0.115, 0.436, 0.967 (128,511 cells) | +0.099, 0.382, 0.974 (138,833 cells) | – |
| Velocity P50 / P95 / P99 (ft/s), Boann window | 0.52 / 3.71 / 5.80 | 0.73 / 3.97 / 5.97 | 0.61 / 3.23 / 4.81 |
| Velocity >1 km from dam, P99 / max (ft/s) | 5.42 / 14.97 | 5.66 / 14.94 | 4.21 / 8.65 |
| Arrival P50 / P95 / P99 (h), Boann window | 8.17 / 52.89 / 67.88 | 6.04 / 38.86 / 53.15 | 6.44 / 23.45 / 32.42 |
| First wet beyond 10 / 15 / 20 km from dam (h) | 6.28 / 13.73 / 37.66 | 6.26 / 9.85 / 15.51 | 5.04 / 7.17 / 10.74 |
| Casselton arrival, first / median (h) | 24.79 / 26.13 (17 addresses) | none | 30.56 / 32.07 (6 addresses) |
| Cumulative wet ac (Boann window) first wet by 12 / 24 / 48 h | 2,900 / 3,614 / 4,428 | 2,916 / 3,480 / 3,971 | 3,465 / 4,548 / 4,752 |
| Breach volume out of the domain | 0 % | **20.84 % (336.1 ac-ft), east edge, still 91 cfs at the end** | 0 % (closed walls); +0.74 % volume error [R] |
| Mass closure | in-domain 1,612.6 ac-ft | 1,276.4 in + 336.1 out = 1,612.5 of 1,612.59 injected | [R] |
| Max-velocity cell | 21.69 ft/s at the breach inflow cell | 21.69 ft/s at (622,495, 5,204,675), 6.03 ft deep | 13.59 ft/s |
| Runtime | 504.6 min (box, 8 cores) | 96.2 min (PC, 16 cores) | 3 h 33 m 53 s (PC) [R] |

Counts above [V]; #710 and HEC columns re-derived from `lisflood_*.tif` and the `hec79h_*_fullgrid.tif` rasters on the same 10 m grid, and they reproduce the earlier page (IoU 0.492 vs 0.493, P50/P95/P99 arrival, Casselton ids).

PR #724 at 52.46 h (the run-1 domain, `/workspace/absaraka_boann_pr724_20261212/`) for reference [V]: 3,993.6 / 1,932.9 / 1,057.4 ac, Casselton 0 (0), IoU with HEC 0.639 in the same window, edge 0.95 ft, 22.85 % out. **The wider domain and longer clock did not change the IoU or the Casselton count.** Upstream of E 640,000 the two runs' arrival times agree to 0.001 h. The wide run added 143.7 ac east of E 645,840, 47.7 ac of late shallow wetting in the Boann window (median arrival 59.4 h) and deepened 213 ac (>0.05 ft) between E 632,105 and 635,475.

## What PR #724 changed in the numbers, and why (mechanism checks) [V]

- **35TH ST SE (NBI 9123230, 3 barrels, 3.4 × 0.9 m) now conveys flow.** Pool at the inlet 940.58 → 939.32 ft (HEC 938.78 ft); the outlet cell was dry in #710 and is now wet from 9.68 h (6.29 ft, WSE 938.88 ft at the outlet point; HEC 5.43 ft from 7.18 h). Wet cells south of the road: 0 → 818 (HEC 425). The culvert peaks at 11.4 m³/s.
- **The 939.2 ft north-east sill, which spilled 1.2 ft into Casselton at 13.0 h in #710, stays dry** (as in HEC). That spill filled the Casselton basin, so the Casselton box fell from 471.0 to 73.7 ac and the address count from 17 to 0.
- **The rail gap (635,511, 5,195,660) now wets** (2.03 ft at 10.81 h; HEC 0.96 ft at 8.34 h; dry in #710).
- **The 148TH AVE SE crossing is now linked.** The Runner's blocked-crossing count fell from 1 (worst 0.91 m) to 0, and the deepest cell in #710 (13.21 ft at 624,165, 5,204,685, 4.0 ft water-surface step) is 4.63 ft in the new run. The deepest cell beyond 1 km is now 12.50 ft at (624,065, 5,204,575), the same cell as HEC's maximum (12.04 ft).
- **More culverts, more flow through culverts.** 145 culvert links against 136, with 38 passing flow against 30 (sum of peak flows 125.5 against 84.1 m³/s). Nine links are new, seven of them flowing: NBI 9117181 (30TH ST SE) 16.3 m³/s, NBI 9123230 (35TH ST SE) 11.4, 148TH AVE SE-79 4.9, 31ST ST SE-99 3.6, rail-144 2.2, 152ND AVE SE-114 2.2, UNNAMED 1.7. 37 % of the summed peak flow goes through unsurveyed 1.2 × 0.9 m guessed boxes.
- DEM edits fell from 58 to 23 cells.

## East edge and mass balance [V]

- Mass closes: the injected volume equals the in-domain volume plus the volume that left (1,276.4 + 336.1 = 1,612.5 ac-ft). Worst volume error 0.0 %.
- Only the east edge is wet. N, S and W edges are dry. East edge (E 650,665): 3 wet cells at N 5,198,195–5,198,215, depths 0.12 / 2.19 / 1.15 ft, first wet 48.26 h, last first-wet 53.30 h. Boundary outflow starts at 48.25 h: 38.0 ac-ft by 52.46 h, 138.8 by 60 h, 278.4 by 72 h, 336.1 by 78.69 h; 2.58 m³/s (91 cfs) still leaving at the end.
- The leak is the NE-trending channel past the SE ditch: first wet at E 648,500 at 42.7 h, E 649,000 at 44.6 h, E 650,000 at 47.4 h.
- HEC's closed wall at about E 649,015 crosses this same channel. HEC ponds up to 7.9 ft against it (E 647,000–649,000: 213.6 ac, P50 1.9 ft); the wide run carries the water through (78.5 ac, max 3.7 ft). Neither is a like-for-like east side. The wide run's east-side area and depth are minimums; HEC's are inflated by the wall.
- Late wetting is small: 4.5 ac (0.1 %) first wet in the last 10 % of the clock, so the clock is long enough. The 78.64 h latest arrival is a lower bound.

## Comparison with HEC: what moved and what did not [V]

- **Overall overlap improved.** IoU rose from 0.492 to 0.638 (≥0.1 ft), 0.575 to 0.736 (≥1 ft) and 0.681 to 0.829 (≥2 ft). The gain is from PR #724 itself, not from the wider domain.
- **Total area is now below HEC instead of equal.** In the Boann window the wide run is 15 % under HEC at ≥0.1 ft (4,041 vs 4,768 ac) but within 1 % at ≥1 ft and 5 % over at ≥2 ft. HEC-only water is 1,337 ac, of which 871 ac is shallower than 0.5 ft in HEC and 153 ac is deeper than 1 ft, mostly mid-domain embankment blocks (E 630,000–636,000, N 5,197,500–5,200,000: HEC-only 718 ac, wide-only 156 ac) that HEC fills early.
- **Casselton did not converge on HEC.** The gap flipped sign: 17 vs 6 became 0 vs 6, and the two sets share no address. The six HEC hits (ids 215, 515, 630, 1165, 1471, 1679; 0.24–1.36 ft, first wet 30.6–34.5 h) sit against the north-south embankment at E about 637.05 km; the wide run has no water within 0.9 km of them. The only wet cells in the east part of the box are 445 cells along the southern ditch (N 5,194,585–5,194,795).
- **Timing is still slower than HEC** along the whole channel, by 3 to 7 h (first wet in E 636–638 km: 11.8 vs 8.6 h; E 644–646 km: 20.9 vs 15.8 h; E 648–650 km: 32.0 vs 25.3 h). At 24 h the wide run has 3,480 ac wet against HEC's 4,548.
- **Depth agreement on shared wet cells improved a little** (RMSE 0.436 → 0.382 ft, r 0.967 → 0.974, Boann about 0.10 ft deeper). Against #710 on shared cells the depth differences are small (mean −0.007 ft, RMSE 0.164 ft, r 0.995; 148,239 cells), so away from the changed crossings the model behaves as before.

## Notes and flags

1. **Attribution.** Only the mechanism checks above link the changes to PR #724. #710 → wide also spans Boann 14.5.0 → 14.11.1 and Runner 3.157.0 → 3.160.0. A same-main control run at Runner 3.160.0 without the #724 commits would settle it. None exists. [V]
2. **Not submittal-ready.** Runner health FAIL (extent), 21 % of the volume left through the east edge, and Casselton is at 0 addresses where HEC has 6, which is the unconservative direction for a hazard call. Confirm a final classification with LISFLOOD-FP, as the Runner says. [V]
3. **PR head moved.** The run used `690494e5`; the PR head is `82c74b75`. Re-run or confirm the merge of main did not change flood code before this becomes a baseline. [V]
4. Carried over from earlier runs, unchanged: inflow point 159 m from the dam point, DEM crest 1,068.2 ft vs top of dam 1,072.2 ft, datum assumed NGVD29 → NAVD88 (+1.09 ft). `qa_maps` was off and the final folder still holds `pass_1_checkpoint.txt` and `pass_2_checkpoint.txt` ("not a finished flood"). [V]
5. Maps and numbers: the Docs & QA figures are in `/workspace/docs_qa/absaraka_pr724_qa/figs/` (not in the repo). The source folder's `map_wide_vs_hec_overview.png` has its legend colours swapped (orange is labelled "wide only" but is HEC-only water). Do not use it; use `fig1_wide_vs_hec_overview_corrected.png`. [V]
6. Full engineering review: `/workspace/docs_qa/absaraka_pr724_qa/QA_NOTES.md`. Source diagnostic: `DIAG_pr724_wide.md` in the run folder (read-only).
