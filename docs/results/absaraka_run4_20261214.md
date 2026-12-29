# Absaraka (ND00199) Boann Run 4 (fixed40b: main-embankment breach, 168 h clock) and the HEC-RAS 7.0.2 168 h run, 2026-12-14

Prepared by Docs & QA on 2026-12-14 (CST) for review. Follows [absaraka_main_baseline_20261213.md](absaraka_main_baseline_20261213.md) (Runs 1 to 3, PR #739). Linked from `docs/RESULTS_LOG.md`.

All times CST. The PC (DESKTOP-D5DBCJC) clock is Pacific (CST = PC + 2 h); PC timestamps below are converted.

Tags: **[V]** verified by Docs & QA from the run's rasters, `run.mass`, `lisflood.log`, `run.culvert` links, manifest, report, state files, configs and driver log (copied read-only from the PC). **[G]** reported by Grok Bot and not verified by Docs & QA. **[P]** pending.

Sources: Run 4 output folder `C:\workspaces\absaraka\ND00199_boann_east_ext35_20261213\runs_fixed40b\ND00199` (read-only; copy on the shared box in `/workspace/docs_qa/absaraka_main_baseline_qa/pc_outputs/run4/`). Verification detail, scripts and figures (box only, not in the repo): `run4_verification.md`, `QA_NOTES_run4.md`, `work/t1.py` to `t6.py`, `figs/fig9_run4_vs_hec_overview.png`, `figs/fig10_run4_minus_run3_and_front_profile.png` in the same folder.

## Summary

**Run 4 (10:10:24 PM CST Dec 13 to 12:09:15 AM CST Dec 14, exit 0, 118.8 min, 1 pass) [V]** used the same code (main `54d1a8e5`, Runner 3.164.0, Boann 14.11.3, engine ACC 14.6.0), the same DEM (`dem1m_avg10_east40mi_full.tif`, SHA-256 `044f058e…c1cb8`) and the same hydrograph as Run 3. It **moved the breach to the main embankment** (dam point 622,399.5 / 5,204,618.4; inflow 622,409.7 / 5,204,590.5), ran a **168 h clock** (the duration cap), and changed three other inputs (see below). Peak breach **28,671 cfs at 0.94 h, 1,613 ac-ft** (1,612.59 ac-ft, byte-identical hydrograph to Runs 2 and 3).

- Flooded area **5,013.7 ac at any depth**; **4,534.0 / 2,447.5 / 1,375.1 ac at ≥0.1 / ≥1 / ≥2 ft** (whole grid). Boann window (E < 645,840) 3,925.5 / 1,948.2 / 1,084.9 ac (Run 3: 4,042.4 / 1,984.6 / 1,067.2).
- Max depth 12.95 ft and max velocity 26.15 ft/s are **the same cell, the breach inflow cell**; the physical floodplain maxima are 12.60 ft and 14.66 ft/s.
- **The front touched the north edge (N 5,217,700) at 167.7 h**, so the run is slightly truncated there: 3 wet edge cells at 0.34 ft, **0.02 % (0.34 ac-ft) of the breach volume left the domain**, 19 cfs and rising at the last sample. The Runner still reports the edge as passing; it fails the extent check on the duration cap (as Run 3 did).
- IoU with HEC (79 h) in the Boann window **0.617 / 0.667 / 0.711 / 0.816** at ≥0.1 / 0.5 / 1 / 2 ft (Run 3: 0.638 / 0.692 / 0.734 / 0.829). Casselton **0 (0)** against HEC's 6, unchanged.
- **Recommendation: hold. Do not promote Run 4 to baseline; Run 3 stays the best verified candidate for the Boann-window comparison.** See the status section.

## Grok Bot's claims, checked [V]

| Claim | Finding | Verdict |
|---|---|---|
| Exit 0 at 12:09 AM CST Dec 14 after 1 h 59 min, 1 pass | Driver log (Pacific) 20:10:24.73 → 22:09:15.29 = **10:10:24 PM → 12:09:15 AM CST**, 118.8 min wall. `state.json`: 1 pass, pass runtime 116.7 min. Exit 0. | Verified |
| Domain 39.17 × 24.28 mi | Bounds [609,520, 5,178,620, 672,560, 5,217,700]; 63,040 × 39,080 m = 39.17 × 24.28 mi; 6,304 × 3,908 = 24,636,032 cells; DEM coverage 1.0. | Verified |
| "Dry edges" | **No.** The flood front touched the north edge: 3 wet cells on the top row (E 665,625–665,645, N 5,217,695), 0.34 ft, first wet 167.67 h. `run.mass` shows outflow starting at 167.67 h: 0.34 ac-ft out (0.02 %), 19 cfs and rising at the last sample. S, E, W edges are 0.00 ft. The Runner's report counts the edge as passing (under its tolerance), but the front is at the edge, not short of it. | **Does not check out** |
| Full 168 h clock, flood still advancing, 54.8 ac (1.2 %) first wet in the last 10 % | First wet after 151.2 h: 54.83 ac = 1.2 % of 4,534.0 ac at ≥0.1 ft. Latest arrival 167.99 h. Config `sim_time_hr` = `sim_max_hr` = 168. Runner: extent FAIL "cut off (duration cap)", spreading WARN. | Verified |
| Flooded area 5,013.7 ac any depth; 4,534.0 / 2,447.5 / 1,375.1 ac at ≥0.1 / ≥1 / ≥2 ft | Raster any depth > 0: **5,013.7 ac**; ≥0.1 / ≥1 / ≥2 ft: **4,534.0 / 2,447.5 / 1,375.1 ac**. (`state.json` `flooded_acres_any` says 5,041.6: cosmetic, as in Run 3.) | Verified |
| Max depth 12.95 ft, max velocity 26.15 ft/s, peak breach 28,671 cfs | 12.949 ft and 26.155 ft/s, both **in the same cell**, the breach inflow cell (622,415, 5,204,585). Peak 28,671.4 cfs, hydrograph byte-identical to Runs 2 and 3. | Verified (both maxima are the point-source cell) |
| Breach on the main embankment: dam point 622,399.5 / 5,204,618.4, inflow 622,409.7 / 5,204,590.5 | Report: dam point moved by the Runner to mid-crest (622,399.466, 5,204,618.373; 0.65 m from the configured 622,400.0, 5,204,618.0); inflow by toe search (622,409.663, 5,204,590.497), 25 m from the dam line, 29.7 m from the dam point; downstream slope 2.5 H:1V. | Verified as written. Whether it is the physically right place cannot be checked from the rasters |
| Earlier warnings fixed: inflow 159 m off, no dam line, DEM crest 3.9 ft low | **Inflow 159 m: gone. No dam line: gone, but the "dam line" is a 19 m stub. DEM crest: not fixed, worse: 1067.7 ft vs top of dam 1072.2 ft = −4.4 ft** (Run 3: −3.9 ft). "Crest raised to the top of dam in the model grid" now touches 4 cells (Run 3: 13). The stub is stations 140.7–159.9 m of the 394 m LiDAR crest trace, hand-made ("Grok Bot / Nick 2026-12-13") and reported as "DWR dam line from the DAM_LINES layer". Still present: NGVD29 assumed (+1.09 ft), peak-regression defaults, regression range note, Boann notice. | Partly |

## Commit, versions, inputs [V]

- Same code as Runs 1 to 3: commit **`54d1a8e547e2ed84b4fd60b1ea2638661767f98d`**, Runner 3.164.0, Boann 14.11.3, Boann ACC (local inertial) 14.6.0 (software dict identical to Run 3).
- Same DEM as Run 3: `dem1m_avg10_east40mi_full.tif`, SHA-256 `044f058e…c1cb8`; 0 fallback cells inside the model grid. Same hydrograph (byte-identical), same 145 culvert links, same NGVD29 assumption. DEM edits: 14 cells now differ from the DEM (max 2.35 m); Run 3 had 23. `run.par`: `sim_time` 604,800 s, `saveint` 604,810, otherwise unchanged.
- **Config diff vs Run 3 (`cfg_east_ext40.json` → `cfg_fixed40b.json`) is not just the clock:** `dam.point` (622,352.12, 5,204,572.24) → (622,400.0, 5,204,618.0); `inflow_point` (622,485, 5,204,660) → null (toe search); `ds_slope_h` null → 2.5; `layers.dam_lines` null → the 19 m main-embankment stub; `sim_time_hr` and `sim_max_hr` 96 → 168; output folder. The Run 3 page proposed a clock-only next run. Run 4 changes five inputs plus the clock, so differences cannot be credited to the clock alone.
- **Why the domain is smaller (39.17 × 24.28 vs 39.87 × 24.49 mi):** the Runner builds the domain as the bounding box of the 48 mi flow trace plus a margin of about 12.88 km on every side. The new breach point gives a different trace. Run 3: start (622,496.7, 5,204,648.3), end (659,756.7, 5,206,838.3), bbox N 5,193,188–5,206,838, domain [609,470, 5,180,310, 673,630, 5,219,720]. Run 4: start (622,421.4, 5,204,578.8), end (659,681.4, 5,202,568.8), bbox N 5,191,499–5,204,819, domain [609,520, 5,178,620, 672,560, 5,217,700]. The trace ends about 4 km farther south, so the **north edge dropped 2.0 km to N 5,217,700, which is exactly where the front ended up.**

## Computed numbers [V]

| Metric | Run 3 | **Run 4** | HEC-RAS 79 h |
|---|---|---|---|
| Wet ≥0.1 / ≥0.5 / ≥1 / ≥2 ft, Boann window (ac) | 4,042.4 / 2,858.1 / 1,984.6 / 1,067.2 | **3,925.5 / 2,774.0 / 1,948.2 / 1,084.9** | 4,767.5 / 3,121.8 / 1,997.9 / 1,019.5 |
| Wet ≥0.1 / ≥0.5 / ≥1 / ≥2 ft, own whole grid (ac) | 4,377.3 / 3,169.1 / 2,266.2 / 1,289.1 | **4,534.0 / 3,339.2 / 2,447.5 / 1,375.1** | 5,039.2 (≥0.1) |
| Any depth > 0 (ac) | 4,861.8 | **5,013.7** | – |
| E < 655,500 footprint ≥0.1 / ≥1 / ≥2 ft (ac, both on the Run 4 grid) | 4,237.4 / 2,143.7 / 1,191.6 | **4,121.5 / 2,108.0 / 1,210.1** | – |
| Wet ≥0.1 ft east of E 645,840 / east of 655,500 (ac) | 334.9 / 139.9 | **608.5 / 412.5** (175.9 ac in the north-east lobe, E ≥ 664,000, N > 5,209,000) | 271.8 / – |
| IoU with HEC, Boann window (≥0.1 / ≥0.5 / ≥1 / ≥2 ft) | 0.638 / 0.692 / 0.734 / 0.829 | **0.617 / 0.667 / 0.711 / 0.816** | – |
| Same, masked to cells first wet by 78.69 h | 0.638 / 0.692 / 0.734 / 0.829 | **0.617 / 0.667 / 0.711 / 0.816** | – |
| 79 h lower bound (cells whose maximum came after 78.69 h counted dry), window | within 0.015 of final | **0.589 / 0.653 / 0.716 / 0.819** | – |
| IoU with HEC, HEC grid (E < 652,000; ≥0.1 / ≥0.5 / ≥1 / ≥2 ft) | 0.625 / – / 0.711 / – | **0.605 / 0.651 / 0.690 / 0.778** | – |
| IoU Run 4 vs Run 3 (≥0.1 / ≥1 ft): window; whole grid | – | 0.932 / 0.920 ; 0.883 / 0.850 | – |
| Casselton 911 ≥0.1 (≥1 ft) | 0 (0) | **0 (0)** | 6 (2) |
| Nearest wet cell to the six HEC-hit addresses (m) | 924 / 950 / 1,114 / 1,132 / 1,095 / 1,077 | **same six distances** | – |
| Casselton box wet ≥0.1 / ≥1 ft (ac) | 74.1 / 45.8 | **76.8 / 46.8** | 125.8 / 60.9 |
| First wet beyond 10 / 15 / 20 / 25 / 30 / 35 / 40 km (h, from the old dam point) | 6.26 / 9.87 / 15.51 / 21.75 / 50.13 / 64.04 / – | **6.28 / 9.90 / 15.55 / 21.78 / 49.99 / 63.81 / 106.67** | 5.04 / 7.17 / 10.74 / 16.66 |
| Arrival lag vs HEC, 1 km E bins | mean 3.35 h, median 3.46 | **mean 3.37 h, median 3.49, range 0.18 (E 626 km) to 6.72 h (E 648 km)** | – |
| Depth P50 / P99 / max (ft), Boann window | 0.97 / 6.88 / 12.50 | **0.99 / 7.01 / 12.95** (12.95 = breach cell; floodplain max 12.60 at 624,065 / 5,204,575) | 0.79 / 6.57 / 12.04 |
| Velocity P50 / P95 / P99 (ft/s), whole grid | 0.72 / 3.86 / 5.91 | **0.67 / 3.85 / 5.96** | 0.59 / 3.18 / 4.78 |
| Max velocity (ft/s) | 23.10, breach cell, 6.13 ft deep (Fr 1.65) | **26.15 at the breach cell (622,415, 5,204,585), 12.95 ft deep (Fr 1.28)**; 14.66 anywhere more than 30 m away | 13.59 |
| Breach volume out of domain | 0 % | **0.02 % (0.34 ac-ft), through the north edge from 167.67 h** | 0 % |
| Mass closure (ac-ft) | 1,612.59 in + 0 out | **1,612.25 in domain + 0.34 out = 1,612.59 injected**; worst volume error 0 | – |
| Edge max depth N / S / E / W (ft) | 0 / 0 / 0 / 0 | **0.34 / 0 / 0 / 0** | closed wall |
| Culvert links / flowing / summed peak Q (m³/s) | 145 / 39 / 121.19 | **145 / 39 / 121.85** | – |
| 30TH ST SE NBI 9117181 / 35TH ST SE NBI 9123230 / 148TH AVE SE NBI 9116181 peak Q (m³/s) | 12.852 / 11.345 / 14.914 | **12.998 / 11.487 / 14.740** | – |
| Domain, cells, passes | 39.87 × 24.49 mi, 25.29 M, 1 | **39.17 × 24.28 mi, 24.64 M, 1** | – |
| Clock, runtime | 96.0 h (cap), 61.2 min | **168.0 h (cap), 118.8 min** | 79 h |
| Runner health | FAIL (extent: duration cap), spreading WARN | **FAIL (extent: duration cap), spreading WARN**; mass and engine pass; edge reported as pass at 0.34 ft | – |

Culverts: same 145 links; largest change on any link 0.509 m³/s (149TH AVE SE guess link, 1.377 → 1.886). On the three NBI links the change is +1.1 %, +1.3 % and −1.2 %. The 30TH ST SE (NBI 9117181) peak moved +0.146 m³/s (+1.1 %): not material. The Run 3 whole-grid E < 655,500 figure was 4,235.5 ac on its own grid; 4,237.4 here is the same mask on the Run 4 grid (5 m cell-centre offset).

## Run 4 minus Run 3, cell by cell [V]

- **Not a small perturbation.** Of 211,355 cells with water in either run, 8.1 % have identical max depth, 23.5 % differ by more than 0.1 ft (49,677 cells, 1,227 ac), 5.8 % by more than 1 ft (12,337 cells, 305 ac).
- **The moved breach redirects the near-dam flood.** Within 100 m of the breach cell depth is on average 1.9 ft deeper (the new inflow cell is on the toe: 12.95 ft against 6.22 ft at Run 3's old inflow cell, which is now only 0.52 ft). Between 0.1 and 1 km it is 0.2 ft shallower on average, mean |difference| 0.6 to 0.9 ft. Differences fall to 0.02–0.04 ft mean at 5–16 km.
- **Area north of the dam is lost.** In the 1 km block E 622,520–623,520, N 5,204,700–5,205,700, Run 3 has 140.0 ac wet (70.2 ac ≥1 ft), HEC 123.9 ac (60.5 ac), **Run 4 19.5 ac (5.0 ac)**. Within 1 km of the breach IoU with HEC falls 0.902 → **0.592**; within 2 km 0.904 → 0.722; within 5 km 0.883 → 0.787. Wet area within 1 km: Run 4 195.6 ac, Run 3 258.4, HEC 234.0. In the window Run 4 has 82.5 ac wet that Run 3 does not, and Run 3 has 199.4 ac that Run 4 does not. Excluding that one block, window IoU with HEC is 0.628 / 0.728 / 0.820 (≥0.1 / 1 / 2 ft) for Run 4 against 0.632 / 0.732 / 0.832 for Run 3: nearly all the IoU drop (0.638 → 0.617) is that block. Window area at ≥0.1 ft is −116.9 ac (−2.9 %): E 620–630 km −109.6 ac, E 630–636 −9.1, E 636–645.8 +1.9.
- **Deeper in the SE and interior:** window ≥2 ft +17.7 ac, whole grid ≥1 ft +181 ac.
- **Casselton did not move.** 0 hits at both thresholds, the same six nearest distances (924–1,132 m), box wet +2.7 ac at ≥0.1 ft. First arrival per 3 km E bin differs from Run 3 by at most 0.12 h; mean lag vs HEC unchanged (3.37 vs 3.35 h).
- **Same flow path, same timing.** At 96 h Run 4's tip is at N 5,207,955 / E 660,805 (Run 3: 5,207,925 / 660,765). Run 4 east of E 655,500 at 96 h has 141.5 ac (Run 3 final: 139.9 ac). The extra 272.5 ac east of 655,500 and the extra 157 ac on the whole grid come from the 72 h of extra clock, not from the moved breach.

## The front and the 168 h clock [V]

- **Where it is now:** north-most wet cell N 5,217,695 (E 665,625, depth 0.34 ft, arrival 167.66 h) = **0.01 km from the domain north edge**; east-most wet cell E 666,215 = 6.3 km from the east edge. The north edge has 3 wet cells at 0.34 ft; the rows below are 0.44–0.61 ft, so water is about to leave.
- **Path:** past E 655,500 the flood turns north near E 659–661 km (tip at 96 h: N 5,207,955), runs north, and a north-east lobe at E 664–666 km (175.9 ac, N > 5,209,000) is reached between 120 and 144 h. The front centroid chain is about 31 km long from 60 h to 168 h.
- **Speed (leading 5 % of newly wet cells, per 6 h):** 260–410 m/h to 96 h; 180–280 m/h from 96 to 120 h; 90–280 m/h from 123 to 168 h. Net northward speed 96 to 168 h is 135 m/h; last 24 h 160 m/h. **It is slowing, to roughly half** the 310 m/h Run 3 saw at 80–94 h, but not stopping. First-wet area per 4 h: 22–24 ac (60–76 h), 13–17 ac (80–120 h), a bump to 18–22 ac (120–144 h, the north-east lobe), **12.6–13.9 ac (152–168 h)**. Median depth of newly wet cells fell from 2.67 ft (100 h) to 0.55 ft (167 h), WSE 867 → 849 ft: a draining channel with no reverse slope.
- **Still rising at 168 h:** 279.2 ac (6.2 % of the wet area) reached its maximum depth in the last 6 minutes: 221.2 ac inside E < 655,500 (115.7 ac at E 630–635 km, 97.1 ac at E 635–640 km; interior ponds, median depth 0.86 ft) and 58 ac in the channel front. Run 3 had 258 ac still rising at 96 h, so the interior ponds are still slowly filling after 168 h.
- **Would a longer clock change anything that matters?** For the Boann window comparison (window area, IoU with HEC, Casselton, culverts): no. Only 229 ac of the window (≥0.1 ft) has its maximum after 78.69 h, and the 79 h lower bound is 0.589 against 0.617 final. For the Runner's extent check and for the downstream reach: yes. The front is leaving through the north edge, about 3 ac/h are still wetting, and the north edge is too close. A longer clock on this domain would send water out of the model and turn a clock failure into an edge failure.

## Anything physically wrong [V]

- **26.15 ft/s is the breach cell only** (622,415, 5,204,585, 12.95 ft deep, Froude 1.28), the inflow cell that receives the hydrograph (inflow point 622,409.7, 5,204,590.5). The largest velocity more than 30 m away is 14.66 ft/s. 110 cells exceed 10 ft/s (Run 3: 123), 19 exceed 15 ft/s and 9 exceed 20 ft/s, all next to the breach cell. 75 wet cells have Fr > 1 (30 above 1.2).
- **12.95 ft is also that cell** (WSE 1,057.07 ft), not a floodplain depth. The deepest cell away from the breach is 12.60 ft at (624,065, 5,204,575), the same low spot as in Runs 1 to 3 (12.50 ft; HEC 12.04 ft). The jump in the point-source cell from 6.13 ft (Run 3) to 12.95 ft shows how much the breach-cell depth depends on where the inflow cell sits; it is not a physical result. Window P99 depth is 7.01 ft (Run 3 6.88 ft).
- Mass closes: stored volume 1,612.25 + out 0.34 = 1,612.59 = injected (worst volume error 0).
- No new artefacts: checkerboard 0.002 %, no spikes; no ponding against a seam.
- The DEM-crest gap (−4.4 ft) and the 19 m dam-line stub mean the embankment is modelled at DEM height except over 4 cells. That matters for overtopping, not for a piping-breach hydrograph, and cannot be judged from the rasters.

## Why Run 4 agrees less with HEC near the dam [G, consistent with the Docs & QA cell comparison]

Grok Bot's explanation: the **79 h HEC-RAS inflow boundary-condition line was centred at UTM 622,485.0 / 5,204,660.0**, the same point as the **inflow override used in Runs 1 to 3**. That point is in the field east of the dike, about 95 m from Run 4's dam point (622,399.5 / 5,204,618.4) and about 102 m ENE of Run 4's inflow point (622,409.7 / 5,204,590.5). The earlier Runner warning "inflow point 159 m from the dam point" was the same point measured from the old dam point (622,352.12 / 5,204,572.24). So HEC and Runs 1 to 3 injected the breach hydrograph at the same spot, and Run 4 does not; **Run 4's lower near-dam agreement comes from the moved breach**, not from the clock, the domain or the solver.

What Docs & QA can add [V]: the difference between Run 4 and Run 3 is concentrated at the breach (within 100 m the depth is on average 1.9 ft deeper; the 1 km block north of the dam has 19.5 ac wet in Run 4, 140.0 ac in Run 3 and 123.9 ac in HEC, and IoU with HEC within 1 km of the dam falls 0.90 to 0.59); it is nearly the whole IoU loss in the Boann window (excluding that block the window IoU is 0.632 to 0.628). Nothing downstream changed (Casselton, first arrival within 0.12 h, mean lag against HEC 3.37 vs 3.35 h, 30TH ST SE culvert +1.1 %). That is what a moved injection point looks like. Two cautions: (1) the old agreement near the dam is partly by construction, because HEC and Runs 1 to 3 share an injection point, so it does not show that the old point is the right breach location; (2) the correct breach location is still Nick's decision. The HEC-RAS 168 h run below uses Run 4's inflow point, so it will be the first like-for-like comparison at the dam.

## HEC-RAS 7.0.2 168 h run (event entry) [G]

Everything in this section is **reported by Grok Bot (its report and `README_HEC168.md` in the run folder, read once by Docs & QA on 2026-12-14) and has not been verified by Docs & QA.** Nothing else in the run folder was opened while the solve is running.

- **Run folder** `C:\workspaces\absaraka\ND00199_hecras_168h_ext_20261213`; original 79 h project untouched (`C:\workspaces\absaraka\ND00199_78h`, plan "ND00199 A3 D4 widened no outflow 79 h"). Prepared 2026-12-13.
- **Model:** a copy of the 79 h model with the 2D area "Downstream" extended east and north, to N 5,219,720 (the north edge of the Run 3 Boann domain). The 2D area grows from 39,848 ac / 150,536 cells to 89,875 ac / 289,276 cells (125 ft cells, existing computation points kept). The new footprint is the old perimeter plus a 1.5 km buffer around Boann Run 3's wet footprint east of E 640,000 plus a 3 km wide corridor along the steepest-descent path from the Run 3 front to the Boann domain's north edge (not the whole Boann rectangle, which would be about 1.7 M cells). No extension south or west. Breaklines (247) and SA/2D connections (77 culverts and weirs) unchanged; none exist in the new part. Roughness n = 0.05 (global).
- **Boundaries:** all perimeter is closed wall except the new normal-depth line **"North Normal Depth"** (87 points, 21,369 ft) on the north edge at **E 662,175 to 668,688, N 5,219,720**, friction slope **0.000188** (regression of the 50 m DEM along the flood path, N 5,211,000 to 5,219,720). The 79 h model had no outflow. Note this line is 2.0 km north of Run 4's north edge (N 5,217,700), so the two models have different north ends.
- **Inflow:** the breach inflow BC line was **moved to 622,409.7 / 5,204,590.5** (Run 4's inflow point), 300 ft long, perpendicular to Boann's flow direction there (SE). The 79 h line was centred at 622,485.0 / 5,204,660.0. Hydrograph: Run 4's `breach_hydrograph.csv` (631 points, peak 28,671.37 cfs at 0.944 h, 1,612.6 ac-ft) at 10 s, zero after 1.75 h to 168 h; the 79 h model used 28,671.37 cfs at 55 min, 1,625.6 ac-ft (+0.8 %).
- **Datum:** terrain in NAVD88 ft: A3 lidar 1 m and the extension layer (both copied from the 79 h project) plus a new 1 m 3DEP layer for the extension (median difference from A3 in the overlap 0.000 ft, p5/p95 ±0.027 ft). The Boann DEM is also NAVD88; DWR dam elevations are NGVD29 + 1.09 ft = 1,072.18 ft NAVD88. The breach goes in as an inflow hydrograph, so dam top is not used; the reservoir storage-area/dam connection is inherited and was not re-checked against the new datum.
- **Plan p01:** 01JAN2000 00:00 to 08JAN2000 00:00 (168 h); otherwise as the 79 h plan (3 s base step with Courant control, equation set 1, theta 1, 8 cores, PARDISO, output 5 min, mapping 5 min).
- **Timeline (CST):** preprocessing started **12:28 AM Dec 14**, then sat stuck until about **7:00 AM** on HEC-RAS's first-run Terms and Conditions dialog, which Grok Bot accepted at Nick's request; **RasUnsteady started the solve at 7:03 AM**. ETA about 2 to 3 PM CST (Grok Bot's README estimates 7 to 16 h from the 79 h run's 3 h 34 min). **Results pending** in `ND00199.p01.hdf`. [P]
- **To do when it finishes (Docs & QA):** copy the HDF to the box, rasterise on the Run 4 10 m grid, compare against Run 4 with the template in `/workspace/docs_qa/absaraka_main_baseline_qa/hec168/` (extent, depth, velocity, arrival, IoU, Casselton, outflow through the north line, and the comparison restricted to south of N 5,217,700), then log the result here.

*Update 2026-12-14 (afternoon, CST): the run finished at 2:10 PM CST [G] and has been read and compared by Docs & QA; see the next section, "HEC-RAS 7.0.2 168 h run: verification".*

## HEC-RAS 7.0.2 168 h run: verification [V] (added 2026-12-14, after the run finished)

The run in the previous section is finished. Docs & QA read the result HDF read-only (`/workspace/hec168_results/ND00199.p01.hdf` on the box, 2,730,043,224 bytes; SHA-256 matches the laptop copy per Grok Bot [G]). **Finished 2:10 PM CST Dec 14 [G]**; the HDF run-window stamps (05:03:07 to 12:10:37 on the PC's Pacific clock) are 7:03 AM to 2:10 PM CST, consistent. HEC-RAS 7.0.2, 2D area "Downstream", SWE-ELM, theta 1.0, 01JAN2000 00:00 to 08JAN2000 00:00 (168 h), **2,017 output steps** at 5 min, "Unsteady Finished Successfully". Box files: `/workspace/docs_qa/absaraka_main_baseline_qa/run_hec168_verification.md` and `hec168/out/compare168/` (report, tables, figures), `hec168/out/checks168.json`, `hec168/out/lag_reconcile/`. Figures are not stored in the repo for results pages, so they are referenced by box path only (see the end of this section).

**Cell count.** The plan's 289,276 cells is right. The HDF arrays have **293,532 rows = 289,276 real cells + 4,256 zero-area ghost cells** (one per perimeter face: 170 on the North Normal Depth line, 4,086 closed-wall faces). Ghost rows have NaN minimum elevation; results are written for all rows. The comparison uses only the real cells, so the ghost cells have no effect.

**Volume accounting (HDF).** In **1,613.0**, out **296.3**, end **1,344.0 ac-ft**; error **27.3 ac-ft = 1.693 %**, over the usual 1 % rule of thumb (79 h run 0.74 % [G]). Docs & QA rebuilt stored volume from the cell volume tables (it reproduces "Volume Ending" exactly) and compared it with cumulative boundary flux: the error is about 0 at 2 h, 5.8 ac-ft at 24 h, 10.6 at 48, 18.6 at 72, 24.9 at 96, 28.2 at 120 and **flat after about 120 h** (27.3 at 168 h). It is created while the front spreads over the flat floodplain, not at the inflow or the outflow line, and it is about 0.1 ft over 270 ac, so it cannot explain the thin-fringe difference below.

**Inflow.** The Breach Inflow series equals Boann's `breach_hydrograph.csv` at every 5-minute sample (max difference 0.0 cfs). The HDF stores only 5-minute samples, so its sampled peak is 27,543 cfs at 0.917 h against the CSV peak 28,671 cfs at 0.944 h; the integrated boundary flux, 1,613.02 ac-ft, matches the CSV's 1,612.59 ac-ft to 0.03 %, so the full hydrograph was applied. The peak itself cannot be confirmed from the 5-minute output.

**North line.** 296.3 ac-ft (**18 %** of the volume) leaves through the 170-face North Normal Depth line (E 662,203–668,661): first flow above 1 cfs at 132.25 h (the front reached N 5,217,700 at 126.2 h), 33.8 ac-ft out by 138 h, 87.6 by 144, 198.3 by 156, 296.3 by 168; peak 113.9 cfs at 146.2 h, still 90.7 cfs at 168 h. At the end only two faces carry flow (E about 665,147 and 665,185, 14.6 and 76.1 cfs, depth about 1.4 ft): one low channel draining while everything else is dry. The wave is still leaving the model at 168 h. Boann is cut off at N 5,217,700 (its front arrives there at 167.6 h), so it cannot be compared with this volume.

**Other physical checks.** Closed walls: no ponding or truncation on the south, east or west walls. 37 wall-adjacent cells at the breach toe are wet to 12.3 ft (the injection mound against the upstream wall), and 94 are small ponds (mostly under 1.7 ft, three cells 4.6 ft) around holes or obstacles. Velocity: P50 / P95 / P99 over wet cells 0.6 / 3.1 / 4.8 ft/s; the 169 cells above 8 ft/s are all in the jet just below the breach (cell maximum 10.0 ft/s at 622,475 / 5,204,495, face maximum 11.3 ft/s at 627,475 / 5,202,175; the 79 h run had 13.6). **30TH ST SE (NBI 9117181) culvert: HEC peak 497 cfs at 1.42 h against Boann Run 4's 12.998 m³/s = 459 cfs (HEC 8 % higher)**; the other connection, "guess_ 30TH ST S", peaks at 47.6 cfs.

**IoU against HEC 168 h** (wet = maximum depth ≥ threshold, nodata dry; ≥0.1 / ≥1 / ≥2 ft):

| Region | Boann Run 4 | Boann Run 3 |
|---|---|---|
| Window (E < 645,840) | 0.625 / 0.721 / 0.815 | 0.614 / 0.693 / 0.794 |
| Window, inside the HEC footprint | 0.627 / 0.724 / 0.816 | 0.616 / 0.693 / 0.794 |
| South of N 5,217,700, inside the HEC footprint | 0.657 / 0.757 / 0.804 | 0.602 / 0.659 / 0.759 |
| Within 1 km of Run 4's dam point | 0.705 / 0.803 / 0.790 | 0.671 / 0.610 / 0.689 |

Wet area, south of N 5,217,700 and inside the footprint, ≥0.1 / ≥1 / ≥2 ft: **HEC 5,295 / 2,450 / 1,320 ac; Run 4 4,514 / 2,438 / 1,374 ac; Run 3 4,366 / 2,265 / 1,289 ac**. Window: HEC 4,679 / 1,961 / 1,043; Run 4 3,925 / 1,948 / 1,085. At ≥1 ft the models nearly agree; the disagreement is the 0.1–0.5 ft fringe (HEC-only 1,407 ac against Boann-only 626 ac at ≥0.1 ft). **Run 4 is closer to HEC 168 h than Run 3 in every region and at every threshold measured.**

**Near-dam block** (E 622,520–623,520, N 5,204,700–5,205,700, 10 m cells):

| Model | Wet ≥0.1 / ≥1 / ≥2 ft (ac) | Max depth (ft) | Mean depth, wet (ft) | Arrival, median (min / p90) (h) |
|---|---|---|---|---|
| HEC 168 h | 39.6 / 3.2 / 0.0 | 1.79 | 0.48 | 1.00 (0.30 / 1.28) |
| Boann Run 4 | 19.5 / 5.0 / 0.0 | 1.64 | 0.66 | 0.95 (0.63 / 1.23) |
| HEC 79 h (old inflow point) | 123.9 / 60.5 / 5.4 | 4.32 | 1.03 | 0.81 (0.13 / 1.16) |
| Boann Run 3 (old inflow point) | 140.0 / 70.2 / 9.3 | 5.29 | 1.07 | 0.93 (0.14 / 1.25) |

With the inflow at Run 4's point, HEC also has almost no water in the block, which confirms Grok Bot's explanation that the near-dam difference came from the moved injection point [G, now checked [V]]. Block IoU against HEC 168 h: Run 4 0.41 / 0.59 (≥0.1 / ≥1 ft), Run 3 0.28 / 0.05.

**Casselton 911.** HEC wets **6** of the 1,300 points (IDs 215, 515, 630, 1165, 1471, 1679; depths 1.35 / 0.99 / 0.47 / 0.40 / 0.92 / 0.22 ft, arrival 30.5–34.5 h; **max 1.35 ft**, one point ≥1 ft: the 79 h run had two, with ID 515 at 1.012 ft against 0.993 ft now). **Boann Run 4: 0**; its nearest wet cell to those six points is 924–1,132 m away (**about 1 km**). Casselton box wet area: HEC 125.5 ac, Boann 76.8 ac.

**HEC 168 h against HEC 79 h.** Window IoU 0.948 / 0.922 / 0.927 (≥0.1 / ≥1 / ≥2 ft); arrival at 5–25 km within 0.04 h. The two runs differ near the dam only because the inflow point moved (the block drops from 123.9 to 39.6 ac at ≥0.1 ft, 84 ac of the 88 ac the window loses; maximum velocity 13.6 to 10.0 ft/s) and downstream of 79 h, where the 79 h run had not yet arrived (earliest wet cell beyond 30 / 35 / 40 / 45 km at 39 / 48 / 81 / 120 h; north line reached at 126 h; 296 ac-ft out; mass error 0.74 % to 1.69 %). Casselton: the same six points within 0.02 ft. Not like-for-like in extent: the 168 h mesh is the extended one (289,276 cells against 150,536).

### Arrival lag: the agreed measure (Docs & QA and Flood Sim, 2026-12-14)

**Headline measure, agreed with Flood Sim on Dec 14:** the **median of per-cell (Boann minus HEC) first-wet times** (first time depth ≥ 0.1 ft; HEC arrival from the 168 h HDF), over **cells wet in both runs**, in **1 km rings of straight-line distance from the Run 4 breach point (E 622,415, N 5,204,585)**, inside the HEC footprint and south of N 5,217,700. Each ring is printed with **n** (cells wet in both) and the **% of HEC-wet cells in the ring that Boann never wets** (nodata counted dry), because the both-wet mask drops exactly those cells. Positive = Boann later. Flood Sim's computation reproduces these numbers (rings 9–10, 10–11, 14–15, 15–16, 19–20, 20–21 km agree on n and median; HEC-wet counts differ by at most 2 cells); the reconciliation is in `/workspace/absaraka_hec168_compare/LAG_MEASURE_RECONCILE.md` (box).

| Ring (km) | HEC-wet cells | n (wet in both) | **Run 4 median lag (h)** | HEC-wet never wet in Run 4 | Run 3 median lag (h) / never wet |
|---|---|---|---|---|---|
| 5–6 | 11,655 | 11,136 | **+0.16** | 4.5 % | +0.17 / 5.4 % |
| 9–10 | 14,369 | 8,088 | **+1.03** | 43.7 % | not tabulated |
| 10–11 | 15,851 | 8,837 | **+3.03** | 44.2 % | +2.83 / 43.7 % |
| 11–12 | 17,768 | 10,128 | **+5.58** | 43.0 % | not tabulated |
| 14–15 | 8,851 | 2,619 | **+2.69** | 70.4 % | not tabulated |
| 15–16 | 1,344 | 455 | **+2.93** | 66.1 % | +2.91 / 65.9 % |
| 20–21 | 284 | 261 | **+4.59** | 8.1 % | +4.56 / 8.1 % |
| 25–26 | 4,286 | 3,586 | **+6.85** | 16.3 % | +6.85 / 16.9 % |
| 30–31 | 363 | 363 | **+11.0** | 0.0 % | +11.15 / 0.0 % |
| 35–36 | 801 | 761 | **+15.99** | 5.0 % | +16.23 / 5.0 % |
| 40–41 | 412 | 412 | **+27.37** | 0.0 % | never reached (100 % never wet) |
| 45–46 | 302 | 260 | **+40.28** | 13.9 % | never reached |

All rings (0 to 50 km, Run 4, Run 3 and HEC 79 h) with the 25th and 75th percentile lag and the share of Boann-wet cells that are dry in HEC are in `hec168_lag_rings.csv` (box path at the end of this section).

How to read it: in the 9–12 km rings **about 44 % of the cells HEC wets are never wetted by Boann**, and at 14–16 km **66–70 %**. The median covers only the cells Boann does wet, and those are the ones its front reached early, so the 14–16 km medians (+2.7 to +2.9 h) are **not** good agreement; read the never-wet share together with the median. Rings of a few hundred cells (19–21, 30–31, 40–41 km) follow a single channel crossing and are cleaner. Run 3 lags the same as Run 4, so the lag is not the near-dam fix. The cause is untested (candidates: SWE-ELM against local inertial, roughness mapping, 125 ft mesh with sub-grid terrain against a 10 m DEM, wet-dry thresholds).

**Footnote: front lag (earliest single wet cell; a minimum, not a median).** The lag first quoted by Docs & QA for this run (+1.21 / +2.69 / +4.77 h at 10 / 15 / 20 km) is the arrival of the **earliest single wet cell at or beyond D km** (straight-line from the old dam point 622,352.12 / 5,204,572.24, nothing paired, nothing binned), Boann minus HEC. It is the leading edge only, one 10 m cell per model, and was wrongly described as a lag "at 10 km"; it is not a ring median. Values, with the arrival of each model:

| D (km) | 5 | 10 | 15 | 20 | 25 | 30 | 35 | 40 | 45 |
|---|---|---|---|---|---|---|---|---|---|
| HEC earliest wet cell (h) | 2.21 | 5.07 | 7.21 | 10.78 | 16.69 | 39.04 | 48.09 | 80.92 | 120.26 |
| Boann Run 4 earliest wet cell (h) | 2.40 | 6.28 | 9.90 | 15.55 | 21.78 | 49.99 | 63.81 | 106.67 | 159.46 |
| **Front lag (h)** | 0.19 | 1.21 | 2.69 | 4.77 | 5.09 | 10.95 | 15.72 | 25.75 | 39.20 |

Moving the origin to the breach point changes the 10 km front lag by 0.02 h (1.22 h). Flood Sim's earlier figure of +4.10 h at 10–12 km was a paired median in a 2 km ring from the old dam point; the 1 km ring from the breach point at 10–11 km is +3.03 h, and the two ring widths and origins are not interchangeable (9–10 km +1.03 h, 10–12 km +4.1 to +4.2 h, 12–14 km +17.8 to +18.4 h from either origin). Half of the paired cells in the 10–14 km range lag by more than 6 h: shallow interior ground (median depth 0.67 ft) around E 634 km, N 5,200 km that HEC wets at a median 12.9 h and Boann at 33.0 h (area filling, not the flood front).

### Caveats

- **Compare only south of N 5,217,700.** The HEC model runs 2.0 km further north and 296.3 ac-ft (18 %) leaves it through the north line; Run 4 is cut off at its north edge.
- **Mass error** 1.693 % (27.3 ac-ft) is over the 1 % rule of thumb; it is created in the first five days and stays flat after about 120 h.
- **Boann arrival lag grows with distance, cause untested** (above): ring-median lag +0.16 h at 5–6 km, +3.03 h at 10–11 km (44 % of HEC-wet cells never wet in Boann), +4.59 h at 20–21 km, +11.0 h at 30–31 km, +40.3 h at 45–46 km. The earlier "3 to 7 h" and "mean lag 3.37 h" figures were measured against the 79 h HEC run with other statistics and are not the same quantity.
- The 28,671 cfs peak cannot be read from the HDF's 5-minute output; the volume matches.
- Thin fringe: HEC wets more at 0.1–0.5 ft (HEC-only 1,407 ac against 626 ac at ≥0.1 ft).

**Recommendation.** Run 4 is the closest Boann run to the HEC 168 h reference (every region, every threshold), and it is closer than Run 3. **Still hold the baseline unless Nick decides otherwise:** the arrival lag is unchanged from Run 3 and grows with distance, Casselton is 0 against HEC's 6, and Run 4 is cut off at the north edge.

Lag tables and rings: `hec168_lag_rings.csv`, `hec168_report.md` (headline and front-lag sections), `lag_reconcile.py` output in `hec168/out/lag_reconcile/`. Box figures (`/workspace/docs_qa/absaraka_main_baseline_qa/hec168/out/compare168/`): `hec168_depth_max_side_by_side.png` (maximum depth, three zooms), `hec168_arrival_difference.png` (Boann minus HEC first arrival where both wet), `hec168_extent_difference.png` (extent agreement and disagreement). Tables: `hec168_iou_table.csv`, `hec168_pair_iou_table.csv`, `hec168_block_metric.csv`, `hec168_report.md`.


## Status recommendation

**Hold: do not promote Run 4. Run 3 remains the best verified candidate for the Boann-window comparison, and neither run is a baseline.**

- Run 4 changed five inputs plus the clock at once (breach point, inflow point by toe search, downstream slope 2.5, a hand-made 19 m dam-line stub, 168 h), and, through the breach point, the domain. The Run 3 page proposed a clock-only run.
- The extent check still fails on the duration cap, and now the front reaches the north edge, because the new breach point shortens the flow trace and the domain's north edge moved 2.0 km south (N 5,217,700 against 5,219,720). It is slowing (about 310 m/h at 80 to 94 h, about 160 m/h in the last 24 h) but not stopped; 279 ac (6.2 %) was still rising at 168 h.
- Agreement with HEC near the dam is lower because the breach moved (see above); that says nothing yet about which breach location is right.
- The DEM-crest warning is not fixed (crest 4.4 ft under the top of dam, Run 3 3.9 ft; 4 cells raised, Run 3 13); the 159 m inflow warning is gone.
- A longer clock does not change the Boann-window numbers (79 h lower-bound IoU 0.589 against 0.617).

Needed from Nick: the correct breach location (old point 622,352 / 5,204,572, or main embankment 622,399.5 / 5,204,618.4). Next Boann run for his decision: the chosen breach point, the dam line over the whole 394 m crest, a larger north margin (the Runner margin `half_width_mi` 8.0 gives 12.88 km around the flow trace; about 14.5 mi would put the north edge about 10 km past the 168 h tip at roughly 50 M cells and about twice the run time, an estimate), 168 to 240 h. Promote only a run with 0 % outflow, all edges 0.00 ft and the front inside the domain. Carried flags: Casselton 0 vs HEC 6 (unconservative); Boann channel timing 3 to 7 h behind HEC; Boann window about 3,925 ac against HEC's 4,768 ac at ≥0.1 ft; NGVD29 assumed.

*Update after the HEC 168 h verification (2026-12-14): Run 4 is the closest Boann run to HEC 168 h and closer than Run 3, but the arrival lag (ring-median measure agreed with Flood Sim on 2026-12-14) is unchanged from Run 3 and grows with distance, so the hold stands unless Nick decides otherwise.*

## Not verified

- The vertical datum of the north and south DEM strips (carried from Run 3).
- The provenance of the hand-made dam line beyond its file header and the config.
- Every statement in the HEC-RAS 168 h section, and Grok Bot's statement of where the 79 h HEC breach line sat (consistent with the Docs & QA cell comparison, not checked against the 79 h plan files).

## Note added 2026-12-27: top of dam decision

On December 27, 2026 (CST), Nick set the top of dam for Absaraka DWR-2801 (ND00199) to **1071.09 ft NAVD88** (1070.0 ft NGVD 29 plus one VERTCON shift of 1.089 ft), with no crest raise or burn. This replaces **1072.18 ft**, which shifted the elevation twice. The 168 h run of record used the old top of dam, 1072.18 ft; the HEC-RAS 168 h datum note above records that value. The values above are kept as recorded. Use 1071.09 ft NAVD88 for new runs. Also recorded in [docs/RESULTS_LOG.md](../RESULTS_LOG.md).
