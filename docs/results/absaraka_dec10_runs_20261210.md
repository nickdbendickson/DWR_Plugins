# Absaraka (ND00199) Dec 9–10 runs: Boann #710 and acc8fix, HEC-RAS A/D diagnostic series, ext1m terrain (added 2026-12-11)

Linked from [`docs/RESULTS_LOG.md`](../RESULTS_LOG.md). All times CST. Every number below is tagged:

- **[V]** verified by Docs & QA on 2026-12-11 straight from files on the shared box (rasters, logs, reports, manifests, configs), read-only.
- **[R]** relayed or second-hand: copied from a results note on the box (named) or from Grok Bot's relay, not re-derived from the underlying output files. The PC run outputs are not on the box.
- **[P]** pending.

## What this page covers

Four run sets, finished on the shared box or on Nick's PC between Dec 9 and Dec 10, plus a ready slot for the 79 h HEC-RAS 7.0.2 wider-domain run that is still computing:

1. **Boann acc710**: Boann ACC on the ext1m domain, 78.7 h, Runner 3.157.0 (PR #710). Box, CPU. Finished 2026-12-10 3:38 PM CST.
2. **Boann acc8fix** (the same run on Runner 3.156.0, before #710). Box, CPU. Finished 2026-12-10 6:01 AM CST. This is the control for #710.
3. **HEC-RAS 7.0.2 diagnostic series A1–A4 / D1–D4** (built on the box 12-09, run on the PC). Only the inputs and build scripts are on the box.
4. **Boann ext1m**: the 1 m lidar (averaged to 10 m) extended-domain terrain and the PC run kit. The box folder holds the terrain and kit only; the three PC runs (acc, acc_bl, fvq_bl) are on the PC.

## Run metadata

| | Boann acc710 [V] | Boann acc8fix [V] | HEC-RAS A/D series | Boann ext1m kit |
|---|---|---|---|---|
| Source path | `/workspace/absaraka_boann_acc710_20261210/` | `/workspace/absaraka_boann_acc8fix_20261209/` | `/workspace/absaraka_hecras_series_20261209/` (PC: `C:\New folder\absaraka_hecras_series\`) | `/workspace/absaraka_boann_ext1m_20261209/` |
| Code | DWR_Plugins `6ef97614` "Runner 3.157.0 (#710)"; Boann 14.5.0, engine line "Boann ACC (local inertial) 14.3.0" | DWR_Plugins `7cba91ea` "Boann 14.5.0 + Runner 3.156.0: breaklines on DG2 (#707)"; same engine line | HEC-RAS 7.0.2 on the PC; geometry built on the box by `build/edit_series.py` | Kit for the PC runs (Runner/Boann version of the PC runs not recorded on the box) |
| What PR #710 changes | Crossing check and culvert cuts (Runner 3.157.0): the "still blocked" test uses the local bed, linked culverts are not counted as blocked, cut corridors are at least 1.45 cells wide. The reporting change moves the blocked count, the cut-width change can move a few cells. | – | – | – |
| Solver set-up | Boann ACC, CFL default, Manning n 0.05, 10 m cells, piping breach (Froehlich 2008), 256 breaklines (277,505 crest points from the 1 m lidar), 136 culverts in the LISFLOOD log, links on (`NDBREACH_BOANN_CULVERT_LINKS=1`) | Same config; only the output folder differs (`cfg_acc710.json` vs `cfg_acc8fix.json` diff = 1 line) | 8 plans: D1–D4 12 h, A1–A4 48 h, 3 s step, 113,816 cells (A1, D1–D3) or 113,809 (D4, A2–A4), 125 ft | 1 m lidar mosaic averaged to 10 m, 4.3 % of pixels (636,800) filled from the 10 m DEM |
| Culverts | `culverts_sized_8fix.geojson` (QGIS Dev 8-fix) | Same file | D2/D4: 7 NBI bridges reverted to the old guess box; D3: 3 invert caps; A2: notch weir profiles; A4: road-centreline crest rule | – |
| Domain / mesh | 20.7 × 17.42 mi, 9,340,124 cells at 10 m, E 612,530–645,840, N 5,186,590–5,214,630 (UTM 14N) | Same | One 2D area "Downstream", ~26,672 ac, normal-depth boundary on the east side | DEM E 606,000–652,000, N 5,183,000–5,215,000 (4,600 × 3,200 cells) |
| Sim clock | 52.46 h, then extended once to 78.69 h | Same | A-runs 48 h (01JAN2000 00:00 to 03JAN2000 00:00); D-runs 12 h | – |
| Runtime | 504.6 min (07:13:38 AM to 03:38:17 PM CST, 12-10); passes 165.8 + 337.4 min | 424.7 min (10:56:42 PM CST 12-09 to 06:01:24 AM CST 12-10); passes 38.2 + 385.2 min | A3 not on box | – |
| Machine | Box, Linux x86_64, 8 cores, CPU OpenMP build, GDAL 3.13.3 | Same | PC (HEC-RAS 7.0.2) | Box (terrain build), PC (runs) |
| Outflow | 0 % (0 ac-ft) | 0 % (0 ac-ft) | A3 40.2 % [R]; 1 m run 38.7 % (628.6 of 1,625.9 ac-ft) [R, `absaraka_hecras_1m_20261209/RESULTS.md`] | ext1m acc (PC) 150 ac-ft left, 9.3 % [R] |
| Inflow | Routed piping breach, peak 28,671.4 cfs at 0.944 h, 1,612.6 ac-ft (rows 631, ends 1.75 h) | Identical file (md5 `fae85678…` in both) | Same hydrograph (949 points, max 28,671.37 cfs in the 79 h `.u01`; 1 m README) | – |

Timing note: the box shell clock is set to Pacific (`date` shows PST), so file modification times on the box are 2 h earlier than CST. The times above come from the run logs, which are written in CST.

## Verified comparison (all four sets plus baselines)

Wet area is Max Depth at or above the threshold. Casselton = the 1,300 ND 911 addresses in the Casselton box (UTM 14N E 634,400–637,850, N 5,194,300–5,197,600), count at ≥0.1 ft (≥1 ft in parentheses).

| Run | Engine | Domain / clock | Outflow | Wet ≥0.1 ft (ac) | ≥1 ft | ≥2 ft | Casselton ≥0.1 (≥1) | Peak breach flow (cfs) | Runtime (min) | Tag |
|---|---|---|---|---|---|---|---|---|---|---|
| Boann acc710 | Boann ACC, Runner 3.157.0 | 20.7 × 17.42 mi, 78.69 h | 0 % | 4,858 | 2,113 | 991 | 17 (11) | 28,671 (27,541 at the 300 s samples) | 504.6 | [V] |
| Boann acc8fix | Boann ACC, Runner 3.156.0 | same | 0 % | 4,858 | 2,113 | 991 | 17 (11) | 28,671 | 424.7 | [V] |
| HEC 1 m run (12-09, the base of the series) | HEC-RAS 7.0.2 | 26,672 ac, 48 h | 38.7 % | 4,615 (32.8 ft grid) | 1,906 | – | 11 (1) | 28,671 (input) | 104 (unsteady 1:42:37) | [R] RESULTS.md; raster re-check [V] 4,613 / 1,905 ac |
| HEC A3 (D4 geometry, 48 h) | HEC-RAS 7.0.2 | 113,809 cells, 48 h | 40.2 % [R, not found on box] | 4,611 | 1,902 [R, not found on box] | – | 11 (1) | 28,671 (input) | n/a | [R] |
| HEC A2 (D4 + notch weir profiles) | HEC-RAS 7.0.2 | 113,809 cells, 48 h | n/a | 5,016 | – | – | 16 (4) | – | – | [R] |
| Boann ext1m acc (PC) | Boann ACC | ext1m terrain, 78.7 h | 9.3 % (150 ac-ft) | 7,060 | 2,393 | – | 17 (9) | – | 52 | [R] |
| Boann ext1m acc_bl (PC) | Boann ACC + breaklines | ext1m terrain, 96.0 h | 0 % | 5,126 | 2,231 | – | 17 (11) | – | 61 | [R] |
| Boann ext1m fvq_bl (PC) | Boann FV1 quadtree + breaklines | ext1m terrain | n/a | 5,018 | – | – | 17 (11) | – | – | [R] |
| **PENDING – 79 h HEC-RAS 7.0.2 (wider domain, 0 % outflow)** | HEC-RAS 7.0.2, A3 geometry widened east, closed walls | 150,536 cells, 39,848 ac, 79 h | **[P] expect ~0 %** | **[P]** | **[P]** | **[P]** | **[P]** | 28,671 (input, verified in the `.u01`) | **[P]** | [P] |

The three ext1m rows and the A2 and A3 rows come from the table in `/workspace/absaraka_boann_acc8fix_20261209/postprocess/RESULTS_acc8fix.md` (written 12-10). HEC A1, A4 and D1–D4 results are not on the box.

Extra [V] numbers for the two Boann runs (read from `Depth (Max).tif`, 10 m): wet ≥0.01 ft 5,487 ac, ≥0.5 ft 3,194, ≥3 ft 581, ≥5 ft 212, ≥10 ft 0; maximum depth 13.21 ft (acc710) / 13.20 ft (acc8fix); depth P50 / P90 / P99 of wet cells 0.83 / 3.38 / 6.77 ft; Casselton at ≥2 ft: 3 addresses, ≥3 ft: 0, deepest town address 2.74 ft; velocity P95 / P99 3.71 / 5.80 ft/s; maximum 21.69 ft/s at the breach inflow cell (622,495, 5,204,675).

### acc710 against acc8fix (the effect of PR #710)

No flood-level change. Wet acres ≥0.1 / ≥1 / ≥2 ft are 4,858.4 / 2,113.0 / 990.8 (acc710) vs 4,858.3 / 2,112.7 / 990.6 (acc8fix). All 17 (11) Casselton addresses match one for one (no wet/dry flips among the 1,300 town addresses). On the 10 m grid 171 cells differ by more than 0.1 ft (140 wet/dry flips; `RESULTS_acc710.md` gives 165 and 151 on its both-wet basis). The change is in the check: still-blocked crossings fall from 8 (worst 1.33 m) to 1 (worst 0.91 m, guess 148TH AVE SE), and both runs have the same 9 culverts with no Boann link (cut into the DEM). **Treat acc710 as the baseline for the Boann side and acc8fix as a code-regression pair that agreed.** Runtime is not a code signal: pass 1 took 165.8 min vs 38.2 min on a shared 8-core box.

## Boann vs HEC-RAS 1 m (12-09) on one 10 m grid [V]

Common-grid overlay at ≥0.1 ft (HEC `out/hec1m_depth10m_ft.tif`, 32.8 ft grid, reprojected nearest-cell to the Boann UTM grid):

| Class | Acres |
|---|---|
| Both wet | 3,105 |
| HEC-only | 1,508 |
| Boann-only | 1,753 |
| Net (Boann − HEC) | +245 (HEC 4,613 on this grid, Boann 4,858) |

Where both are wet, Boann is deeper by a mean 0.15 ft (median 0.13, P10 −0.40, P90 +0.71). The two models have almost the same footprint area but only 67 % of the HEC wet area is also wet in Boann (and 64 % of the Boann wet area is also wet in HEC). The picture is in `figs/gap_hec1m_vs_boann710.png` (red HEC-only, green Boann-only, blue both). HEC-only wet cells are mostly whole section-line blocks in the middle of the domain (about E 631.5–633.3 km, N 5,199.1–5,200.5 km) and thin ditch lines to the south. Boann-only wet cells are a band of blocks east and north-east of Casselton (about E 634.3–639.1 km, N 5,197.2–5,198.0 km).

## PENDING – 79 h HEC-RAS 7.0.2 (wider domain, 0 % outflow)

**Set-up (from the build files on the box: `/workspace/absaraka_hecras_78h_20261211/out1/`, built 2026-12-11).** Geometry is A3 (D2 + D4): every A3 computation point is kept (the D4 merged corner cell and all structure cells unchanged). The 2D perimeter is widened east over the lowland by a box E ≈ 640.9–649.0 km, N ≈ 5,190.3–5,198.9 km (EPSG:2266 box 2,806,000–2,832,000 × 450,500–478,000 ft), 36,727 new 125 ft points grid-aligned with A3, 150,536 cells in all, 39,848 ac (A3 26,672 ac). The downstream normal-depth boundary is dropped: closed walls, so outflow should be zero. Plan "ND00199 A3 D4 widened no outflow 79h": 01JAN2000 00:00 to 04JAN2000 07:00 = 79 h, 3 s step, 5 min output, 20 iterations. Same 28,671 cfs hydrograph as every other run. Mesh gate OK (no cell over 8 sides, no split cells). Run on the PC (`C:\workspaces\absaraka\ND00199_78h`; the relay names the machine DESKTOP-D5DBCJC, which is not the PC name on record for Nick, DESKTOP-1HFP7IE). Progress as relayed 9:55 PM CST 12-11: about 11.5 h of 79 h done. I could not verify progress or the machine from the box.

**Fill these cells when the run finishes** (use the same method as the series: `series_metrics.py` in `absaraka_hecras_series_20261209/pc/` gives most of them; ≥2 ft and the Boann overlay need a separate raster step):

| Field | Source | Value |
|---|---|---|
| Final sim time (h), solution, compute time | `summary_Solution`, `t_end_h`, `Computation Time Total` | [P] |
| Volume error (ac-ft, %) | `vol_error_acft`, `vol_error_pct` | [P] |
| Boundary outflow (ac-ft, % of inflow) | `boundary_out_acft`, `boundary_out_pct_of_in` | [P] (closed walls: must be ~0; anything else is a leak or a failed BC removal) |
| Wet ≥0.1 / ≥1 ft (ac), 32.8 ft grid | `wet_ac_ge01`, `wet_ac_ge1` | [P] / [P] |
| Wet ≥2 ft (ac) | from `*_depth_max_ft.tif` | [P] |
| Casselton ≥0.1 (≥1) of 1,300 | `casselton_ge01`, `casselton_ge1` | [P] ([P]) |
| Max WSEL error (ft, cell, h), max-iteration lines >0.5 ft | `max_wsel_err_*`, `maxiter_lines_gt05` | [P] |
| First arrival at the Casselton east strip (h after breach start) | time series at the 17 wet addresses' cells; Boann acc710 [V]: 24.8 earliest, 26.1 median, 28.3 latest | [P] |
| Peak breach flow | input hydrograph, 28,671 cfs (check `Breach Inflow` BC output) | [P] |
| East-most wet cell (UTM E) and depth on the new east wall | from the depth tif | [P] |
| Wet acres by region: inside old A3 perimeter / in the widened strip | clip the depth tif to `old_perimeter.wkt` | [P] / [P] |

**Delta rows (fill after the table above):**

| Comparison | Wet ≥0.1 ft | ≥1 ft | Casselton ≥0.1 (≥1) | Outflow |
|---|---|---|---|---|
| 79 h HEC − Boann acc710 | [P] ac ([P] %) | [P] | [P] | [P] |
| 79 h HEC − HEC A3 (48 h, open boundary) | [P] | [P] | [P] | 40.2 % → [P] |
| 79 h HEC − HEC 1 m (12-09) | [P] | [P] | [P] | 38.7 % → [P] |

Comparison rules for this slot are in `MAP_QA_REVIEW.md` (section "Caveats for the 79 h comparison"): same-method address counts only, read counts ±3 as noise, and report acres by region.

## Casselton address detail, acc710 [V]

The 17 wet addresses (≥0.1 ft) all lie in a strip about 0.3 km × 0.6 km on the east side of town (E 636,754–637,053, N 5,195,715–5,196,287). Depths (ft, sorted): 0.2, 0.3, 0.7, 0.8, 0.8, 0.9, 1.1, 1.1, 1.1, 1.2, 1.3, 1.5, 1.7, 1.8, 2.2, 2.4, 2.7. Eleven are ≥1 ft. Per-address depths for both runs are in `data/casselton_address_depths_acc710_acc8fix.csv` (all 1,794 points; 6 points outside the raster, none in the town box). The Casselton box has 471 ac wet of 2,813 ac (17 %).

## Verification notes: differences from what was relayed

1. **Boann #710 numbers: all confirmed.** 4,858 / 2,113 / 991 ac (990.8), Casselton 17 (11), 28,671 cfs, 0 % outflow, 78.7 h.
2. **HEC A3:** 48 h and 113,809 cells are confirmed from the plan and `build_info.json`. 4,611 ac and 11 (1) are only in `RESULTS_acc8fix.md` (second-hand). **1,902 ac and 40.2 % outflow are not in any file on the box** (no A-series HDFs or `metrics` files were copied back). They are plausible next to the 1 m run (4,615 / 1,906 ac, 38.7 %), so they stay [R] until the PC `SERIES_SUMMARY.txt` and `metrics\*.txt` are copied to the box.
3. **Label mismatch:** `RESULTS_acc8fix.md` calls the 4,611 / 11 (1) row "HEC A3 new crest rule". `SERIES_NOTES.md` says the crest rule is **A4**, and A3 is the plain D4 geometry. This page uses the SERIES_NOTES definition; whoever wrote that row should confirm which plan the 4,611 came from.
4. **ext1m is not a finished run on the box.** The box folder has the terrain build (`dem1m_avg10.tif`, 4.3 % hole fill from the 10 m DEM, all of it in the strip E 650–652 km, outside both the Boann and HEC domains), the kit and the PC scripts. The three ext1m results are PC runs recorded in a table, not re-derivable here.
5. **Report wording:** "Domain … after 2 run(s) of Boann" in the run reports counts passes; the table in the same report shows one domain run plus one clock extension.
6. **Version strings:** the manifest shows Boann 14.5.0 (package) and engine line 14.3.0 (engine file). Both are the same in acc710 and acc8fix.
7. **Stale file:** `pass_1_checkpoint.txt` ("These rasters are this pass, not a finished flood") is left in both final output folders. The rasters are the final pass: 4,858 ac matches the pass-2 report, pass 1 was 4,606 ac.
