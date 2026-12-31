# Results log

Absaraka = DWR-2801. Unless noted, these runs used the old trusted baseline settings with NDBREACH_DEM_RESAMPLE=average. Source: `/workspace/dwr_test/pr12_15_progress.md` on the shared box.

The Soukup deck kit (`make_decks.py`, `section_check.py`) now lives in `tools/soukup_kit/`; its strip deck draws the 200 m channel with 20 % banks at every dx (the old 8 m deck was 208 m wide, +2.4 % conveyance).

## Absaraka ND00199: road 26 culvert-gap fix verified against HEC (test6); PR #776 bridges 21 culvert crossings, QA finds 8 suspect and the full 14 h run (test7) is a regression; #776 since closed, superseded by #787; baseline unchanged (added 2026-12-17, status updated 2026-12-22)

Review only. Logged by Docs & QA on 2026-12-17 (CST) from Grok Bot's and SWE's files on the shared box (nothing re-run). Detail: `/workspace/docs_qa/pr776_culvert_qa_20261217/REPORT.md` and `crossings_qa.csv` on the shared box.

- **test6, road 26 hand patch (Grok Bot, laptop, 14 h):** the first attempt with HEC culvert inverts was rejected at setup, because on the 10 m DEM the ditch cells sit 2.7 to 4.7 ft above HEC's inverts. With the original NBI_9122221 inverts and road 26 closed to the HEC weir crest (no DEM change), the gap carries 0 flow from 7 to 14 h. The upstream pool reaches about 950.4 to 950.5 ft (HEC 950.2 to 950.3), and the west body peaks at 950.51 ft (HEC 950.34). The NE of the ridge, the notch and pond N get wet, within 0.1 ft of HEC. Culvert peak Q is 14.0 m3/s against 16.8 in HEC.
- **PR #776** (`bridge_culvert_cuts`, Runner 3.174.0; closed unmerged on 2026-12-19) carries road and rail breakline crests across bare-earth cuts at culvert links. On Absaraka it bridges 21 culvert crossings on 21 lines and changes 73 faces, none lowered.
- **21-crossing QA (Docs & QA, 1 m LiDAR, NAIP, NBI):** 13 crossings look like genuine culvert cuts (road 4, 7, 26, 44, 93, 94, 140, 202, 203; rail 245, 247, 254, 255). 8 are suspect: road 9, 68, 80, 112 and 183 are shallow broad sags (0.7 to 1.1 ft deep), and road 43, 152 and 179 have a nearby NBI structure coded as a bridge (type 01/02), not a culvert. None is confirmed as "should not bridge".
- **test7, PR #776 on all 21 crossings (Grok Bot, laptop, 14 h, finished 12:45 PM CST): regression.** The road 26 gap stays closed, but water is held upstream. At 11 h, 2.97 m3/s crosses 34th St SE (test6 18.69, HEC 18.53), and the culvert peak Q is 3.83 m3/s. The west body has 17 wet cells (test6 110). The NE of the ridge, the notch, pond N and pond S stay dry. 20,819 cells wet in test6 are dry in test7. The largest stored surplus is around road 152 (about +155,000 m3 at 12 to 14 h), and road 179 and road 7 also pond upstream.
- **Status:** baseline unchanged. PR #776 was not recommended for merge and was closed unmerged on 2026-12-19. PR #787 (Runner 3.180.0, merged the same day) supersedes its crown search and raises `CUT_SLOPE_MIN` from 0.05 to 0.10. The 21-crossing QA and test7 above ran the #776 code; neither has been re-run on 3.180.0 or later, so they do not show how the current Runner behaves on Absaraka. Review comment: https://github.com/nickdbendickson/DWR_Plugins/pull/776#issuecomment-7817279865

## Boann 14.0.0 FREE-edge change: which logged runs it touches (audit added 2026-12-12)

Boann 14.0.0 (PR #696, `d86e6cee`, merged 9:27 PM CST on 2026-12-08) changed how an open (`FREE`) grid edge passes water on the shock-capturing solvers: FV1, FV2, DG2, quadtree FV1 (`fvq`) and sub-grid FV. Before it, the cells on a FREE edge that water was leaving could back up or run nearly dry. ACC, NIT and quadtree ACC (`accq`) are not changed, and neither are closed edges, water-level (HFIX / QFIX) edges, or runs whose water never reaches a FREE edge. In the PR's Soukup check the old and new rules agreed within 1 cm from 40 m inside the edge, so the change is mostly at the edge itself and in the outflow through it.

Checked every entry in this log and every file in `docs/results/`:

- **Soukup real-lidar window, dam to about 3 mi (Boann 8.0.0, before 14.0.0): water left through a FREE edge, so the FV-family runs there are affected at the edge.** The PC runs of 2026-11-30 (FV1, FV2, DG2, sub-grid FV r4, ACC) and the round 4 Test 2 runs (FV1, ACC) used this window. On the round 4 deck the east edge is `FREE`, and the FV1 run sent 1,233,054 of 1,374,191 m³ injected (90 %) out of the domain, with up to 0.43 m on that edge. If one of these FV1, FV2, DG2 or sub-grid FV runs is rerun on Boann 14.0.0 or later, expect different depths in the edge cells and a different outflow at the 3 mi end; the arrivals and ravine volumes further upstream should barely move. The ACC runs are not affected.
- **Soukup whole domain, 24 h (B24, F, A, D, E; Boann 8.0.0): not checked.** B24 (FV1, 2 m) is named as the reference for Soukup EAP timing. Those PC outputs are not on the box, so whether water reached a FREE edge is unknown. Check the edge depths and boundary outflow before comparing B24 or F with a run on Boann 14.0.0 or later.
- **Not affected:** the Soukup strip, rectangle, ravine and 45° valley decks (rounds 3 and 4, Dec 3 FV2 bed v2 and mile-14 runs) have closed edges; the outputs on the box show 0 outflow, and the log describes mile 14 as the pond against the closed end wall. The Absaraka G7 `fv1_bl` and `fvq_bl` runs (Boann 13.7.0) kept the flood off every edge (0.00 ft on the edge, 0 % outflow, front 120 m short of the east edge). The Absaraka G7 `acc`, `acc_bl`, ext1m ACC, #710, acc8fix and PR #724 wide runs are ACC. The PR #724 wide, #710 and acc8fix runs are also on Boann 14.5.0 or later. Segais HYB had 0 outflow. The LISFLOOD-FP, ANUGA and HEC-RAS runs and the Hazard re-baselines do not use Boann's FREE-edge rule.

## Absaraka ND00199: Hazard classification, 1 m LiDAR bridge-deck check and Boann Run 4 vs LISFLOOD-FP 8.3 reviewed; proposed drop from ND High to ND Medium not yet established; baseline unchanged and still on hold (added 2026-12-16)

Review only. QA by Docs & QA on 2026-12-16 (CST) of the finished outputs in `/workspace/absaraka_hazard_lisflood_20261215/` (nothing re-run). Detail, tables and number checks: [`docs/results/absaraka_hazard_lisflood_20261216.md`](results/absaraka_hazard_lisflood_20261216.md).

- **Screening result:** Hazard 2.28.0 on Boann Run 4 (fixed40b, 168 h) gives **ND High, ACER TM 11 Significant (LIJ 1.6)**, the same offline (`dam_run3`) and online with Microsoft footprints (`dam_run4_online`). Drivers: 8 High road stretches and 10 High rail stretches. Habitable structures in high / judgment zones: 0.
- **Bridge-deck check:** all 8 High road stretches are bridges with the deck stripped from the 3DEP 1 m DEM, so the reported depth is channel water under the bridge. Approach / deck level minus peak WSE: 7.2 to 19.1 ft on re-drawn crown profiles (report 7.0 to 18.7 ft). Rail bridges: BNSF KO fid 99 about 11 ft, fid 124 about 5 to 6 ft, BNSF Hillsboro fid 128 about 24 ft, BNSF KO fid 193 bridge about 11.6 ft. Deck levels are inferred from approaches; low chords were not checked.
- **BNSF KO fid 193 near the dam (6 pieces):** water ponded against the embankment, WSE 1029.87 ft; track crown falls from 1031.3 to 1030.2 ft along the pieces, so the minimum margin is **about 0.3 to 0.4 ft**. Too small to call dry given LiDAR accuracy, the 168 h cap and Boann pond levels about 0.6 ft below HEC elsewhere.
- **Structure 3427 (Microsoft only, unverified):** 5.87 ft, 5.0 ft/s, DV 29.3 ft²/s, High danger zone (velocity-driven), in the channel at the toe of 151st Ave SE (ground 964.8 to 968.7 ft, road crown about 973 to 975 ft). Unlikely to be habitable but not confirmed; if habitable it would make the dam ND High.
- **Proposed ND Medium is plausible but not established:** fid 193, structure 3427, the unchecked Medium roads (CR 17 N, 40th Ave N, CR 81, all at Sheyenne River bridges), BNSF Prosper trains/day and 4 roads without AADT remain open. Hazard's own crown check did not run (1 m DEM not on the box).
- **Boann Run 4 vs LISFLOOD-FP 8.3 (168 h, no culverts or breaklines):** IoU 0.469 / 0.446 / 0.479 at ≥0.1 / 1 / 2 ft; 0.689 within 10 km of the dam, 0.288 beyond. Paired depth bias −0.02 ft, MAE 0.52 ft; velocity bias +0.18 ft/s. LF stops near E 643,800 (Boann reaches E 666,215) and leaves most downstream High stretches dry. Consistent with the missing culverts and breaklines, but not separable from solver differences; not a confirmation.
- **Number checks:** `receptor_table.csv` arrivals (used by REPORT.md) differ from `compare_lf_boann.json` receptor arrivals because of halo vs vertex sampling (Governors Dr LF 67.60 vs 82.63 h); receptor depths are halo maxima, not Hazard stretch depths (Governors Dr 4.59 vs 1.61 ft).
- **Status: baseline unchanged and still on hold.** Nick decides whether ND Medium is accepted.

## Absaraka ND00199: terrain tests (control, notch burn), synthetic ditch tests and corrected notch burn (30 h) logged; no test beats Run 4, baseline unchanged and still on hold (added 2026-12-15)

Review only. Logged by Docs & QA on 2026-12-15 (CST) from Flood Sim's, SWE's and Grok Bot's files on the shared box (nothing re-run). Detail, tables and QA flags: [`docs/results/absaraka_terrain_ditch_20261215.md`](results/absaraka_terrain_ditch_20261215.md). Follows the Run 4 and HEC-RAS 168 h entries below (PR #749, merge commit `ccabb443`).

- **Terrain tests (Boann 14.11.3 / ACC 14.6.0, main `54d1a8e5`, 10 m, window E 620,000–646,000 × N 5,189,500–5,207,500, 168 h):** the control (no burn) and the notch burn (235 cells lowered, up to 6.52 ft) both **match Run 4 on the same window**. Against HEC 168 h, IoU at ≥0.1 / ≥1 / ≥2 ft: burn 0.627 / 0.724 / 0.812, control 0.627 / 0.724 / 0.815, Run 4 **0.628 / 0.726 / 0.818**. Boann wet area at ≥0.1 ft 3,902.4 ac (burn, control) against 3,907.7 (Run 4) and HEC about 4,682. Ring-median lag, 1 km rings from E 622,415 / N 5,204,585: identical to within 0.01 h (+3.03 h at 10–11 km, 44.2 % of HEC-wet cells never wet; +2.93 h at 15–16 km, 66.2 %; 8–20 km pooled +2.77 h). Casselton 911 points 0 against HEC 6; the north chain B and C are first wet at 30.0 and 38.7 h against HEC 9.4 and 13.9 h. These are window numbers and are not comparable with the full-domain Run 4 figures below (0.657 / 0.757 / 0.804).
- **The burn missed the notch by 0.04 ft:** the burned 4-connected sill from pond S to pond N is 947.03 ft against a pond S peak of 946.99 ft (control 947.81 ft). The unburned south leg (947.02–947.03 ft) stopped all flow, so no water entered a burned cell and the outputs are byte-identical to the control. HEC's notch peak is 947.58 ft; Boann has 0 notch cells wet (HEC 3).
- **The control shows the Run 4 miss is not a domain-size effect** (within 0.003 IoU and 0.01 h).
- **Ditch tests (SWE, synthetic 6 km plane, 4 m wide × 0.6 m deep ditch, n 0.05, 20 m³/s for 6 h, run on the laptop):** ditch-front arrival at x = 3,000 m is 2.240 h at 1 m, 2.516 h at 2 m, 2.904 h at 4 m, **3.882 h at 10 m average (1.73×)** and 2.166 h for a 10 m deck that keeps the ditch minimum (0.97×, but 2.05× the 1 m ditch flow, so it over-conveys). No HEC reference and not an Absaraka run, so it supports but does not prove the "10 m averaging loses narrow channels" explanation.
- **QA flags:** two Boann pond levels at the notch (946.99 and 947.07–947.17 ft) are not reconciled; the HEC columns differ slightly between control and burn because the compare script uses each run's DEM (a reference artifact); `metrics_all.json` for the ditch runs is truncated on the box (numbers taken from SWE's README); the 5 m terrain test was killed at 3:22 PM CST Dec 14 and not rerun.
- **Corrected notch burn (30 h screen, Grok Bot, laptop, Boann 14.11.3 / `54d1a8e`, volume error 1.31e-10 m³):** 17 more cells on the route from pond S to pond N lowered to 946.70 ft (max cut 0.37 ft), giving a 31-cell 4-connected path. **The lowered chain and the notch stayed dry for all 30 h** (0 of 17 chain cells, 0 notch cells; HEC wets 16 chain cells). North chain A first wet at 13.3 h (HEC 8.4 h), unchanged from Run 4; B and C still dry at 30 h; the six Casselton addresses and the address depression dry. **Cause:** pond S has a sloping water surface, 946.99 ft at its west end but only 946.60 to 946.68 ft where the chain leaves the pond, below the 946.70 ft chain bed. This confirms the QA flag that Boann's pond S peaks about 0.6 ft below HEC's notch water surface (947.58 ft). No 168 h run and no decision on another burn yet.
- **Status: baseline unchanged and still on hold.** Run 4 stays the closest Boann run; none of these tests changes any baseline number.

## Absaraka ND00199: HEC-RAS 7.0.2 168 h run verified against Boann Run 4 and Run 3; Run 4 closest, baseline still held (added 2026-12-14)

Verification by Docs & QA, 2026-12-14 (afternoon CST), of the HEC-RAS run described in the entry below. HDF read-only on the box (`/workspace/hec168_results/ND00199.p01.hdf`); the run finished 2:10 PM CST Dec 14 [G]. Detail, tables and caveats: [`docs/results/absaraka_run4_20261214.md`](results/absaraka_run4_20261214.md) (section "HEC-RAS 7.0.2 168 h run: verification"); box notes `/workspace/docs_qa/absaraka_main_baseline_qa/run_hec168_verification.md`, figures in `hec168/out/compare168/`.

- **Run:** HEC-RAS 7.0.2, 168 h, 2,017 output steps; 289,276 real cells + 4,256 zero-area ghost cells = 293,532 array rows (the plan's 289,276 is right; no effect on the comparison).
- **Volume:** in 1,613.0 / out 296.3 / end 1,344.0 ac-ft, error **27.3 ac-ft = 1.693 %**, over the 1 % rule of thumb (79 h: 0.74 %); created in days 1–5, flat after about 120 h. 18 % of the volume leaves through the north line (first flow 132.25 h, 90.7 cfs still leaving at 168 h), so **compare only south of N 5,217,700**. Inflow equals Boann's hydrograph at every 5-minute sample (flux 1,613.02 against 1,612.59 ac-ft).
- **Agreement with Boann south of N 5,217,700, inside the HEC footprint (IoU at ≥0.1 / ≥1 / ≥2 ft):** Run 4 **0.657 / 0.757 / 0.804**, Run 3 0.602 / 0.659 / 0.759. Window: Run 4 0.625 / 0.721 / 0.815, Run 3 0.614 / 0.693 / 0.794. Wet area ≥0.1 / ≥1 / ≥2 ft: HEC 5,295 / 2,450 / 1,320 ac, Run 4 4,514 / 2,438 / 1,374, Run 3 4,366 / 2,265 / 1,289.
- **Near-dam block** (E 622,520–623,520, N 5,204,700–5,205,700), wet ≥0.1 / ≥1 ft: HEC 168 h 39.6 / 3.2 ac, Run 4 19.5 / 5.0, HEC 79 h 123.9 / 60.5, Run 3 140.0 / 70.2. The near-dam gap was the moved inflow point.
- **Casselton:** HEC 6 hits (max 1.35 ft, arrival 30.5–34.5 h), Boann Run 4 0, nearest wet cell about 1 km. **30TH ST SE culvert:** HEC 497 cfs, Boann 459 cfs (12.998 m³/s).
- **Arrival lag (measure agreed with Flood Sim, 2026-12-14):** median of per-cell Boann-minus-HEC first-wet time over cells wet in both runs, in 1 km rings from the breach point (E 622,415, N 5,204,585), with n and the % of HEC-wet cells Boann never wets. Run 4: **+0.16 h at 5–6 km; +3.03 h at 10–11 km (n 8,837; 44.2 % never wet); +2.93 h at 15–16 km (66.1 %); +4.59 h at 20–21 km; +11.0 h at 30–31 km; +40.3 h at 45–46 km**. Run 3 is the same, so the lag is not the near-dam fix. Footnote, **front lag** (earliest single wet cell at or beyond D km from the old dam point, a minimum and not a median): +1.21 / +2.69 / +4.77 h at 10 / 15 / 20 km. Cause untested.
- **HEC 168 h against 79 h:** window IoU 0.95 / 0.92 / 0.93; the same downstream, different near the dam (inflow moved) and beyond 79 h (front, north outflow, mass error 0.74 → 1.69 %).
- **Status:** Run 4 is the closest Boann run to the HEC 168 h reference and closer than Run 3 in every region measured. **Baseline still held** unless Nick decides otherwise: lag grows with distance, Casselton 0 against 6, Run 4 cut off at the north edge.

## Absaraka ND00199: Boann Run 4 (fixed40b, main-embankment breach, 168 h) and the HEC-RAS 7.0.2 168 h run; Run 4 held, not a baseline (added 2026-12-14)

Source: PC run on DESKTOP-D5DBCJC, `C:\workspaces\absaraka\ND00199_boann_east_ext35_20261213\runs_fixed40b\ND00199` (read-only); box copies in `/workspace/docs_qa/absaraka_main_baseline_qa/pc_outputs/run4/`. Detail, claims table and comparison table: [`docs/results/absaraka_run4_20261214.md`](results/absaraka_run4_20261214.md). Verification and engineering review: Docs & QA, 2026-12-14 (`run4_verification.md`, `QA_NOTES_run4.md`, figures `fig9` and `fig10` on the box, not in the repo). Follows the Runs 1 to 3 entry below (PR #739).

**Run 4 (10:10 PM CST Dec 13 to 12:09 AM CST Dec 14, exit 0, 118.8 min, 1 pass)** [V] used the same code (main 54d1a8e5, Runner 3.164.0, Boann 14.11.3), DEM (`dem1m_avg10_east40mi_full.tif`, SHA-256 044f058e…c1cb8) and hydrograph as Run 3, but **changed five inputs and the clock**: the breach is on the **main embankment** (dam point 622,399.5 / 5,204,618.4, configured 622,400.0 / 5,204,618.0 and moved 0.65 m by the Runner; inflow 622,409.7 / 5,204,590.5 by toe search, replacing the 159 m-off inflow point), downstream slope 2.5 H:1V, a hand-made 19 m dam-line stub, and a **168 h clock** (the duration cap, up from 96 h). The new breach point gives a different 48 mi flow trace, so the domain moved with it: **39.17 × 24.28 mi** (E 609,520–672,560, N 5,178,620–5,217,700, 24.6 M cells), with the north edge 2.0 km south of Run 3's (N 5,219,720).

Result: peak breach **28,671 cfs at 0.94 h, 1,613 ac-ft** (1,612.59). Flooded area **5,013.7 ac at any depth**; **4,534.0 / 2,447.5 / 1,375.1 ac** at ≥0.1 / ≥1 / ≥2 ft (Run 3: 4,377.3 / 2,266.2 / 1,289.1). Boann window (E < 645,840) **3,925.5 / 1,948.2 / 1,084.9 ac** (Run 3 4,042.4 / 1,984.6 / 1,067.2). IoU with the 79 h HEC run, window, **0.617 / 0.667 / 0.711 / 0.816** at ≥0.1 / 0.5 / 1 / 2 ft (Run 3 0.638 / 0.692 / 0.734 / 0.829); the same when masked to cells first wet by 78.69 h. Casselton **0 (0)** against HEC's 6, same six nearest-wet distances as Run 3 (924–1,132 m). 30TH ST SE (NBI 9117181) culvert 12.998 m³/s (Run 3 12.852, +1.1 %); 145 links, 39 flowing, summed peak 121.85 m³/s. Mean arrival lag against HEC 3.37 h (Run 3 3.35 h). Max depth 12.95 ft and max velocity 26.15 ft/s are the same cell, the breach inflow cell (622,415 / 5,204,585, Froude 1.28); elsewhere the largest velocity is 14.66 ft/s and the deepest floodplain cell is 12.60 ft at (624,065 / 5,204,575), as in Runs 1 to 3.

**Truncated at the north edge.** The run hit the 168 h cap with 54.8 ac (1.2 %) first wet in the last 10 % of the clock, and **the front touched the north edge (N 5,217,700) at 167.7 h**: 3 wet cells at 0.34 ft, **0.34 ac-ft (0.02 %) left the domain**, 19 cfs and rising at the last sample (mass closes: 1,612.25 in the domain + 0.34 out = 1,612.59). The Runner reports the edge as passing and fails the extent check on the duration cap only, so "dry edges" is not an accurate description. The front is slowing (about 310 m/h at 80–94 h, about 160 m/h over the last 24 h; 13 ac per 4 h newly wet at the end) but not stopped; 279 ac (6.2 %) was still rising, and 412.5 ac is wet east of E 655,500 (141.5 ac by 96 h, the rest from the extra clock). A longer clock does not change the window numbers (79 h lower-bound IoU 0.589).

**Warnings the changes were meant to remove:** inflow 159 m off: gone. No dam line: replaced by a 19 m stub of the 394 m LiDAR crest trace (reported as a DWR dam line). **DEM crest below top of dam: not fixed, −4.4 ft** (Run 3 −3.9 ft; 4 cells raised against 13). NGVD29 assumed (+1.09 ft) and the peak-regression defaults remain.

**Why Run 4 agrees less with HEC near the dam (Grok Bot's explanation [G], consistent with the Docs & QA cell comparison [V]):** the 79 h HEC inflow BC line was centred at UTM 622,485.0 / 5,204,660.0, the same point as the Runs 1 to 3 inflow override, in the field east of the dike, about 95 m from Run 4's dam point. Run 4 moved the breach, so Run 4's lower near-dam agreement comes from the moved breach. Cell comparison: the 1 km block north of the dam (E 622,520–623,520, N 5,204,700–5,205,700) is 19.5 ac wet in Run 4, 140.0 ac in Run 3, 123.9 ac in HEC; IoU with HEC within 1 km of the dam 0.90 → 0.59; excluding that block the window IoU is 0.632 → 0.628; nothing downstream changed. The old near-dam agreement is partly by construction (shared injection point) and does not show that the old point is the right breach location.

**HEC-RAS 7.0.2 168 h run (event, [G] reported by Grok Bot, not verified by Docs & QA; results pending):** run folder `C:\workspaces\absaraka\ND00199_hecras_168h_ext_20261213`. A copy of the 79 h model with the 2D area extended east and north to N 5,219,720 (150,536 → 289,276 cells at 125 ft, not the whole Boann rectangle); normal-depth outflow line "North Normal Depth" (87 points, 21,369 ft) at E 662,175–668,688, slope 0.000188, all other walls closed (the 79 h model had no outflow); breach inflow BC moved to Run 4's inflow point 622,409.7 / 5,204,590.5 (300 ft line) with Run 4's hydrograph (peak 28,671.37 cfs at 0.944 h, 1,612.6 ac-ft; the 79 h model 1,625.6 ac-ft); NGVD29 → NAVD88 datum (terrain NAVD88 ft); plan p01 168 h. Preprocessing started 12:28 AM CST Dec 14 and sat stuck until about 7:00 AM CST on HEC-RAS's first-run Terms and Conditions dialog, which Grok Bot accepted at Nick's request; RasUnsteady started the solve at 7:03 AM CST; ETA about 2–3 PM CST; results pending in `ND00199.p01.hdf`. The HEC north line is 2.0 km north of Run 4's north edge, so the Run 4 vs HEC 168 h comparison will be restricted to south of N 5,217,700. Comparison templates: `/workspace/docs_qa/absaraka_main_baseline_qa/hec168/` (box).

**Status: hold. Do not promote Run 4; Run 3 remains the best verified candidate for the Boann-window comparison, and neither is a baseline.** Run 4 changes five inputs at once, agrees less with HEC at the dam because the breach moved, still fails the extent check on the duration cap, and has water leaving through the north edge because the smaller domain puts that edge where the flood ends. Needed from Nick: the correct breach point. Next Boann run for his decision: the chosen breach point, the dam line over the whole crest, a much larger north margin (about 14.5 mi on the Runner's `half_width_mi` would put the north edge about 10 km past the 168 h tip, roughly 50 M cells and about twice the run time, an estimate), 168 to 240 h; promote only with 0 % outflow, edges 0.00 ft and the front inside the domain. Carried flags: Casselton 0 vs HEC 6 (unconservative); Boann channel timing 3–7 h behind HEC; Boann window about 3,925 ac against HEC's 4,768 ac.

## Absaraka ND00199: post-merge main Boann runs, Run 1 (clean main, 23.7 × 17.42 mi), Run 2 (DEM extended east to E 660,000, 26.7 × 17.42 mi) and Run 3 (39.87 × 24.49 mi, 96 h); verified candidates, not a baseline (added 2026-12-13)

Source: PC runs on DESKTOP-D5DBCJC, `C:\workspaces\absaraka\ND00199_boann_main_20261213\runs_main\ND00199` (Run 1), `C:\workspaces\absaraka\ND00199_boann_east_ext_20261213\runs_east_ext\ND00199` (Run 2) and `C:\workspaces\absaraka\ND00199_boann_east_ext35_20261213\runs_east_ext40\ND00199` (Run 3), all read-only; box copies in `/workspace/docs_qa/absaraka_main_baseline_qa/pc_outputs/`. Detail, run metadata and comparison table: [`docs/results/absaraka_main_baseline_20261213.md`](results/absaraka_main_baseline_20261213.md). Verification and engineering review: Docs & QA, 2026-12-13 (`/workspace/docs_qa/absaraka_main_baseline_qa/run1_verification.md`, `run2_verification.md`, `run3_verification.md`, `QA_NOTES_run1.md`, `QA_NOTES_run2.md`, `QA_NOTES_run3.md`; figures `figs/fig1`–`fig8`, not in the repo).

**All three runs used clean post-merge `main` `54d1a8e5`** (Runner 3.164.0, Boann 14.11.3, engine ACC 14.6.0), which includes #724 with the culvert-inlet fix `607e362a`, #723 and #728. Run 1 (12:48–2:26 PM CST, exit 0, 98.3 min, 2 passes) is the PR #724 wide candidate re-run on released code: Boann window wet ≥0.1 / ≥1 / ≥2 ft **4,037.7 / 1,977.3 / 1,066.6 ac**, IoU with HEC 0.638 / 0.736 / 0.829, Casselton **0 (0)**, IoU with the candidate 0.9988; 30TH ST SE NBI 9117181 culvert peak 16.26 → 12.85 m³/s. Still FAIL on extent: 20.80 % (335.4 ac-ft) left through the east edge at E 650,668 (2.19 ft).

**Run 2 (2:34–5:18 PM CST, exit 0, 163.8 min, 3 passes)** used a DEM extended east from E 652,000 to **E 660,000** (USGS 3DEP 1 m tiles averaged to 10 m; old DEM unchanged west of E 652,000), `max_extent_mi` 27 and `max_iterations` 4; nothing else changed. Final domain 26.7 × 17.42 mi, east edge E 655,496. East-edge outflow by pass: 22.74 % (0.95 ft), 20.80 % (2.19 ft), **13.05 % (210.4 ac-ft, 1.16 ft)**; 118 cfs still leaving at 78.67 h (Run 1 92 cfs). Boann window **unchanged from Run 1** (0 cells differ; 4,037.7 / 1,977.3 / 1,066.6 ac; IoU 0.638 / 0.736 / 0.829; Casselton 0 (0)); all 145 culvert links identical. Whole grid 4,231.3 / 2,134.9 / 1,189.4 ac. Changes inside the Run 1 grid only in E 648,195–650,665, where depths rise up to 4.1 ft near the old edge (old-edge WSE +1.9 ft). East of E 650,670: 48.2 ac ≥0.1 ft; HEC has no water east of E 648,955, so no HEC reference there. Mass closes (1,402.17 + 210.4 ≈ 1,612.59 ac-ft).

**Run 3 (8:03–9:04 PM CST, exit 0, 61.2 min, 1 pass)** used a new DEM (cell-for-cell the Run 2 DEM over E 606,000–660,000 / N 5,183,000–5,215,000; new 1 m 3DEP strips north, south and to E 680,000; no 1/3 arc-second cell inside the model grid), a **39.87 × 24.49 mi first domain** (E 609,470–673,630, N 5,180,310–5,219,720, 25.3 M cells) and a **96 h clock** (the duration cap); the hydrograph, DEM edits and 145 culvert links are identical. **0 % of the breach volume left the model; all four edges 0.00 ft; mass closes (1,612.59 ac-ft in the domain).** Boann window wet ≥0.1 / ≥1 / ≥2 ft **4,042.4 / 1,984.6 / 1,067.2 ac** (Runs 1 and 2: 4,037.7 / 1,977.3 / 1,066.6; the extra 4.7 ac first wet after 78.69 h), IoU with HEC 0.638 / 0.692 / 0.734 / 0.829, Casselton **0 (0)**, 30TH ST SE NBI 9117181 culvert 12.852 m³/s (unchanged). Whole grid 4,377.3 / 2,266.2 / 1,289.1 ac (4,861.8 ac any depth); 139.9 ac ≥0.1 ft east of E 655,500. The runs differ from the breach cell outward (breach-cell depth 6.03 → 6.13 ft, max velocity 21.69 → 23.10 ft/s; 244,865 vs 203,393 solver steps), with 90.5 % of cells west of E 648,000 bit-identical and 98.6 % within 0.05 ft; Run 2's open edge had drawn the flood down over about 2.5 km (Run 3 deeper from E ~653,000, ~1 ft in the last 500 m). **Still FAIL:** the run hit the 96 h cap with 36.3 ac first wet in the last 10 % of the clock (steady ~4 ac/h); the front turns north near E 660,000 and at 96 h is at N 5,207,925, 11.8 km from the north edge, moving about 310 m/h; 258 ac of interior ponds were still rising. A Boann 79 h snapshot is not needed for the HEC comparison (IoU within 0.015 at every threshold). The model terrain contains no 1/3 arc-second cell; the flood tip is 9.2 km from the nearest DEM join.

**Status: verified candidates, not a baseline. Recommendation: hold; Run 3 is the best candidate and the one to promote after one more run.** All three fail the Runner's extent check (Run 3 on the duration cap, not an edge). The Boann window is insensitive to the domain and clock (Runs 1 to 3 within 0.4 %), so any of them can stand in for the window comparison if Nick accepts an open clock or edge. Next run for Nick's decision: same code and inputs, same DEM and domain, `sim_time_hr` and `sim_max_hr` 168, `max_extent_mi` 40, `max_iterations` 3. This replaces the earlier Run 2 suggestion (DEM to E 667,000, `max_extent_mi` 34): the flood turns north, not east. Carried flags: Casselton 0 vs HEC 6 (unconservative); Boann channel timing 3–7 h behind HEC.

## Absaraka ND00199: PR #724 wider-domain Boann run (78.69 h, 23.7 × 17.42 mi) vs #710 and the 79 h HEC-RAS 7.0.2 run; candidate re-baseline, run health FAIL (added 2026-12-12)

Source: `/workspace/absaraka_boann_pr724_wide_20261212/` (read-only; PC run of Runner 3.160.0, Boann 14.11.1, PR #724 commit `690494e5`, 2:10:55 to 3:47:05 PM CST on 2026-12-12, 96.2 min). Detail, run metadata and mechanism checks: [`docs/results/absaraka_pr724_wide_20261212.md`](results/absaraka_pr724_wide_20261212.md). Engineering review: Docs & QA, 2026-12-12 (`/workspace/docs_qa/absaraka_pr724_qa/QA_NOTES.md`).

**PR #724 (open, unmerged) opens the breakline crest through fallback culvert cuts, and it moves the numbers where a cut meets a breakline.** The 35TH ST SE culvert (NBI 9123230) now conveys flow (inlet pool 940.58 → 939.32 ft, outlet wet from 9.68 h; HEC 938.78 ft), the 939.2 ft north-east sill stays dry as in HEC, and the 148TH AVE SE crossing is linked (blocked crossings 1 → 0; deepest cell 13.21 → 4.63 ft). Result in the Boann window (E < 645,840), against #710: wet ≥0.1 / ≥1 / ≥2 ft **4,041 / 1,980 / 1,067 ac** (#710 4,858 / 2,113 / 991; HEC 4,768 / 1,998 / 1,020); **Casselton 0 (0)** (#710 17 (11); HEC 6 (2)); IoU with HEC at ≥0.1 ft **0.638** (#710 0.492); depth RMSE with HEC on shared wet cells 0.38 ft (0.44). Over the whole wide grid: 4,185 / 2,095 / 1,154 ac (HEC 5,039 / 2,181 / 1,153). The gain in IoU is from the PR, not the wider domain: the 52.46 h PR #724 run (Casselton 0 (0), IoU 0.639) gives the same.

**Status: not a baseline.** The Runner flags it FAIL: the east edge is still open, 20.84 % (336.1 ac-ft) of the breach volume left through it (2.19 ft on the edge, 91 cfs still leaving at 78.69 h), and the next step is blocked by the 26 mi cap and by the DEM, which ends at E 652,000, 3.5 km short of it. Mass closes (1,276.4 in + 336.1 out = 1,612.5 of 1,612.59 ac-ft). Casselton went from 6 addresses over HEC to 6 under it with no address in common (nearest wet cell 0.9 km), and Boann is still 3 to 7 h later than HEC along the channel (20 km: 15.5 vs 10.7 h). #710 → this run also spans six Boann releases (14.5.0 → 14.11.1), so only the mechanism checks tie the changes to #724; the PR head (`82c74b75`) is not the commit that was run.

## Absaraka ND00199: Boann #710 and acc8fix baselines, HEC-RAS A/D series, ext1m terrain, and the 79 h HEC-RAS 7.0.2 wider-domain closed-wall run (added 2026-12-11, 79 h run filled in 2026-12-12)

Sources: `/workspace/absaraka_boann_acc710_20261210/` (Runner 3.157.0, #710), `/workspace/absaraka_boann_acc8fix_20261209/` (Runner 3.156.0), `/workspace/absaraka_hecras_series_20261209/`, `/workspace/absaraka_boann_ext1m_20261209/`, all read-only. Detail, run metadata and the 79 h run results (post-processing in `/workspace/absaraka_hecras_78h_20261211/postprocess/`): [`docs/results/absaraka_dec10_runs_20261210.md`](results/absaraka_dec10_runs_20261210.md). Engineering map QA review: Docs & QA, 2026-12-12 (`/workspace/docs_qa/absaraka_dec10_qa/MAP_QA_REVIEW.md`; comparison maps in `/workspace/docs_qa/absaraka_dec10_qa/figs/`).

**Boann acc710 (new baseline for the ext1m domain, 78.7 h, 0 % outflow).** Wet ≥0.1 / ≥1 / ≥2 ft = 4,858 / 2,113 / 991 ac; Casselton 17 (11) of 1,300; breach peak 28,671 cfs, 1,612.6 ac-ft; 504.6 min on the box CPU (finished 2026-12-10 3:38 PM CST). **acc8fix (same config, Runner 3.156.0) gives the same flood** (4,858 / 2,113 / 991 ac, Casselton 17 (11), 424.7 min). PR #710 moved only the crossing check: still-blocked crossings fell from 8 (worst 1.33 m) to 1 (worst 0.91 m, guess 148TH AVE SE); no address changed state and 171 of 9.34 million cells differ by more than 0.1 ft.

**HEC-RAS 7.0.2 A/D series (built on the box 12-09, run on the PC).** Geometry and plans are confirmed on the box; results are not. A3 (D4: 7 NBI bridge reverts + corner-cell merge, 48 h; the "A3 new crest rule" label in `RESULTS_acc8fix.md` was a typo, A4 is the crest-rule plan) is 4,611 ac, 11 (1), second-hand; its 1,902 ac and 40.2 % outflow are unverified and cannot be checked now: the PC folder `C:\New folder\absaraka_hecras_series` (`SERIES_SUMMARY.txt`, `metrics\*`) was lost in the Dec 10 Windows reset, so the pre-reset A-series metrics are unrecoverable. HEC runs with an open normal-depth boundary lose 38.7 % (1 m run) to 40.2 % (A3) of the breach volume; the Boann runs lose none. **ext1m:** terrain and kit only on the box; the PC acc / acc_bl / fvq_bl rows (7,060 / 5,126 / 5,018 ac, Casselton 17 (9) / 17 (11) / 17 (11)) are from `postprocess/RESULTS_acc8fix.md`, second-hand.

**79 h HEC-RAS 7.0.2, wider domain, closed walls (new, verified from the GeoTIFFs; 150,536 cells, 39,848 ac, 79 h, run 7:19–10:52 PM CST 2026-12-11 on DESKTOP-D5DBCJC, 3 h 33 m 53 s).** Finished cleanly: outflow 0 % (inflow 1,625.9 ac-ft, volume error +11.98 ac-ft = 0.74 %, max WSEL error 0.0018 ft). On Boann's 10 m grid, in the Boann window, wet ≥0.1 / ≥1 / ≥2 ft = 4,767.5 / 1,997.9 / 1,019.5 ac vs Boann #710 4,858.4 / 2,113.0 / 990.8 (full HEC grid 5,039 / 2,181 / 1,153 ac; 271.8 ac of it east of the Boann window). Casselton 6 (2) of 1,300 vs Boann 17 (11); all 6 HEC addresses are wet in Boann and are 1.3 ft shallower and 5.3–8.3 h later in HEC. The totals agree but the footprints do not: IoU 0.49 (0.68 at ≥2 ft), shared 3,176 ac, HEC-only 1,592, Boann-only 1,672. Depth where both are wet: HEC 0.12 ft shallower on average (RMSE 0.44 ft, correlation 0.97). HEC fronts travel the main channel much faster at 10–20 km (first wet at 20 km: 10.7 h vs 37.7 h in Boann), but the 6 Casselton addresses are reached later. **The closed walls mostly moved the lost water rather than adding flood in the Boann window:** about 710 ac-ft (upper bound, about 44 % of the inflow) sits in a flat pool of about 902.2 ft against the east wall at E ≈ 648.9 km, up to 7.9 ft deep, so the "no outflow" HEC run is not a free-flowing one on that side. Acre counts depend on the method (8,618 ac as raw 125 ft cells, 5,039 ac DEM-based depth, 4,767 ac in the window; A3 4,611 ac used the 32.8 ft terrain), so do not subtract them across methods without saying so. Two small post-processing errors are listed on the results page (the "wall hit at ~21 h" is the window edge, and `metrics_hec79h_hdf.json` shows 0 perimeter cells while `perimeter_check_hec79h.json` has 2,508).

**Status: acc710 is a baseline; the 79 h HEC run is now the closed-wall HEC reference, but it is not a like-for-like match to Boann at the footprint level.** Flags for the engineer: the flood front is 0.95 km from the east domain edge at 78.7 h in Boann (21.9 ac still arriving) and Boann has 11 Casselton addresses wet that HEC keeps dry behind the north-south embankment pool (about 1.3 ft lower stage in HEC); the deepest Boann cell (13.2 ft) sits behind the one still-blocked crossing with a 4 ft water-surface step across it; and no run folder has QA map PNGs (`qa_maps` was off).

## Absaraka ND00199: Grok Bot HEC-RAS 6.6 v3 runs stopped; superseded by the 12-08 HEC-RAS 7.0.2 banded model and the Boann G7 runs (added 2026-12-08)

Sources: `/workspace/absaraka_grokbot_hecras_20261206/logs/v3_slow_investigation/FINDINGS.md` (read-only investigation, 3:10–3:40 PM CST on Dec 7) and the lock `/workspace/heavy_model_absaraka_bca_v3_20261206.lock`. The replacement and the do-not-use note are from `/workspace/absaraka_boann_g7_20261208/absaraka_boann_g7_grokbot/BRIEF.md`. The G7 results page is [`docs/results/absaraka_g7_20261208.md`](results/absaraka_g7_20261208.md); it was filled in on 12-09 with the official PC G7 numbers (relayed by Grok Bot 12-09): `fvq_bl` 27 (10) and `fv1_bl` 27 (10) pass against the 12-08 HEC-RAS 2D overflow reference of 30, `acc_bl` 25 (10) and `acc` 18 (9) fail, and `accq_bl` has no result. The pass/fail result depends on the reference: the 12-09 HEC-RAS notch run gives 18 (6). Times below are CST.

**Status: SUPERSEDED, not a baseline.** Nick's 12-08 brief replaced these HEC-RAS 6.6 runs with his own HEC-RAS 7.0.2 banded model and with the Boann G7 runs. The brief says: "This replaces the HEC-RAS runs (stop those; don't restart them)."

**B (road bands, v3 geometry, 361,432 cell points, all 60 culverts) was stopped with SIGTERM at Nick's request on Dec 7 at 3:09 PM CST, at sim 06:53:33 (about sim hour 6.9 of 48).** Nick at 3:08 PM CST: "stop and investigate reason why its slow". The driver log records SIGTERM at 3:09:04 PM CST; the lock records `stopped_by=SIGTERM` and `finished=2026-12-07 03:09:24 PM CST`, status RELEASED. B had started at 11:09:10 PM CST on Dec 6. **C (120,156 cell points) and A (as-built, 65,457 cell points) never ran.** The v3 driver log has only the B start and the SIGTERM, and the lock's `current_run` is `B_road_bands`.

**The main cause of the slowness was that the VM was suspended whenever no agent was active.** FINDINGS: the guest ran only 0.28 h of the 3.05 h from 07:09 to 10:12 AM CST (9 %) and 0.57 h of the 4.94 h from 10:12 AM to 3:09 PM CST (11.5 %). In the 10:12 AM–3:09 PM window, about 88 % of the wall time was lost to suspension. Over the whole v3 B span (Dec 6 11:09 PM to Dec 7 3:09 PM, 16.0 wall-h), the share table puts box suspension at **about 80–88 % of wall time**. While the VM was actually running, B advanced **1.99 sim-h per running hour** between 10:12 AM (sim 05:45:33) and 3:09 PM (sim 06:53:33); the same window's wall-clock pace was 0.23. Later in the run the running-time pace was **about 2.0 at sim 5.75–6.9 h**.

**The second cause, inside the time the VM was running, was the iteration cap at the cells beside the culvert connection lines.** Every 3 s step listed at least one cell at 20–25 iterations. Those cells sit 40–55 ft from a culvert connection line, or are 20 ft road-band cells just beside them. FINDINGS estimates this at about 65–80 % of the compute time that remained. **It was not only cell 105214.** The capping-cell table lists many cells across the run, including 361431, 50461, 202002, 105214 and 105406 (sim 01:26–01:38), 198745/198746, 203525/203526, the 180001–180006 band, 132824 (on nearly every step from sim 06:03 to 06:32) and 115328 (on every step from sim 06:41 to 06:53). Cell 105214's WSE in that table is **1031.7–1031.95 ft**.

**DO NOT USE the 12-01 161-address figure, and do not use Run A.** The 12-08 brief says not to compare against the old “HEC-RAS 12-01 161 addresses” figure or Run A: that model's dam connection made about 22,900 ac-ft of false water, so its numbers are not usable.

**The 12-08 HEC-RAS 7.0.2 figures (from BRIEF.md).** The banded model, 2D overflow, wets 30 of Casselton's 1,300 ND 911 addresses (6 at 1 ft or more) and about 8,117 acres. The weir variant gives 51 (10).

## Boann Dec 3: ACC advection kept as merged 8.1.0; FV2 bed v2 (8.3.8); mile-14 2 m reference; Segais HYB bit-identical (added 2026-12-03)

Sources: `/workspace/acc_adv_deep_20261202/REPORT_final.md` and `docs/ACC_advection_final_20261202.docx` (the sibling `.md` is byte-identical to the report; the docx tables carry the same numbers). `/workspace/fv2_bed_deep_20261202/FINDINGS.md`. `/workspace/fv2_mile14_ref_20261203/analysis/mile14_table.txt`. `/workspace/boann838_checks_20261203/logs` (8.3.8 checks at `1e24be1f`). `/workspace/fv2_v2_lag_study_20261203/FINDINGS_aligned.md` and `analysis/aligned8_table.txt`; rectangle-deck verdict from `analysis/rect_table.txt` and the run logs beside it (`logs/queue_rect.log`, `runs/*/done.txt`); clip check from `analysis/clipchk_table.txt`. FV2 v2 Metal check from `/workspace/fv2_metal_kit_20261203/results_mac_20261204/` (`report.txt`, `compare.json`, `preflight.txt`, `platform.txt`, `repo_tests.log`, `exit.rc`). `/workspace/segais_hyb_cmp_20261203/full_t8/stats.json`, `COMPARISON.txt` and `compare.py` (Segais compared to `/workspace/hyb_omp_speed_20261203`). GitHub: DWR_Plugins **#569** (`f157d0c2`), **#598** (`1e24be1f`), and tests-only **#601** (`9714d55a`, merged as `82b615b`). Times below are CST (UTC−6); box and kit logs are UTC. Arrival is the earliest 0.1 ft.

**ACC advection is settled: keep merged Boann 8.1.0 (`f157d0c2`, #569, merged 1:09 PM CST on 2026-12-01). Drop the m2 depth gate.** Nick's ruling, 12:30 PM CST on Dec 2. The last ACC check ended at 12:34:28 PM CST that day. Merged 8.1.0 is a different scheme from the round-4 draft (m0): a semi-implicit `u dq/dx + v dq/dy` term on neighbour discharges, with a depth ramp × bed-step ramp, and a bare `advection` key (no Froude cap). The draft was an explicit velocity-form term, and that is what produced the miles 6–7 overshoot. The merged bed-step ramp already zeros the staircase bank faces that m2 would gate, which is why 8.1.0 does not overshoot. Without the `advection` key, merged main is byte-identical to 8.0.0 ACC (`cmp` of all 20 result files on 8 m `ravine_bd`). m2 on main (`diff/m2_on_main_f157d0c2_EXPERIMENT.diff`) is not recommended: it makes every number slightly worse.

| ravine_bd 4 m, 6 h, CFL 0.6 | peak ravine vol m³ | vol / FV1 | V at 3.0 h | V at 3.5 h | vol err m³ | steps |
|---|---|---|---|---|---|---|
| FV1 | 1,039,337 | 1.000 | 444,858 | 216,588 | -1.21 | 82,143 |
| ACC 8.0.0 | 774,313 | 0.745 | 262,026 | 164,292 | +4.37 | 40,943 |
| draft m0 (advection 1) | 1,023,085 | 0.984 | 619,410 | 377,650 | -1.51 | 46,653 |
| main 8.1.0 + advection | 940,390 | 0.905 | 366,008 | 192,446 | +6.83 | 43,089 (427 s) |
| main + m2 | 935,215 | 0.900 | 344,927 | 191,536 | +7.97 | 42,943 (414 s) |

Arrival minus FV1 on `ravine_bd` 4 m, miles 1–7 (h; FV1 0.76 / 1.16 / 1.51 / 1.91 / 2.62 / 3.28 / 3.92): main −0.02 / −0.05 / −0.10 / −0.15 / −0.17 / −0.11 / −0.08. Draft m0 was late at miles 6–7 (+0.10 / +0.16). On the 8 m screening deck, main's peak ratio is 0.921 and miles 6 / 7 are −0.06 / −0.04 h. Merged 8.1.0 with `advection` is stable at CFL 0.65 on the 4 m 45° valley (plain ACC spikes there: 6.28 / 11.99 ft and 11.24 / 20.42 ft/s at miles 4–5). The CFL 0.6 default stays. A lake at rest stays as still as plain ACC (no shoreline moved; 0.1–0.3 mm of surface noise is float32 round-off already in 8.0.0).

**FV2 bed v2 (Audusse 2004 hydrostatic reconstruction) is merged as Boann 8.3.8 in #598.** Merge commit `1e24be1f` (two parents, `78220141` and `b6b6f791`; this is a merge commit, not a squash), merged at 9:06 AM CST on 2026-12-03. The patch is `fv2_bed_v2.diff` only (per-stage friction, `fv2_fric_stage.diff`, is excluded). It reconstructs the edge depth as well as the surface, sets `z+ = eta+ − h+`, and writes the cell bed term as `g hbar s_eta`, so a lake at rest is exact in float32 (1 h volume error −1.07e−4 m³, flat over 10 h; v1 had been −3.35e−3 m³ and drifted). On the investigation's same-grid FV1, the pristine lag at mile 14 fell from +0.489 h to +0.126 h at 20 m and from +0.184 h to +0.039 h at 8 m. OpenCL/PoCL matched the CPU build on the lake (bit-identical depths) and the 20 m strip in that investigation. DG2 is unchanged (it does not mix a 2nd-order eta with a 1st-order bed).

**The `metalflood_fv2_has_no_velocity_spikes` depth-agreement bound was loosened from 10 cm to 20 cm.** On the repo's bump-rich 20 m `valley_deck`, v2 sits about 15 cm shallower than FV1 (mean signed −14.8 cm, mean abs 15.7 cm). That gap was about 7 cm with the first-order face bed; the 20 cm bound keeps a few cm of headroom, as 10 cm did for the old 7 cm gap. The velocity-spike checks themselves are unchanged. This loosening is in the #598 test comment in `DamSafety_Runner/tests/test_metalflood.py`; FINDINGS.md does not mention it.

**8.3.8 repo checks** (`/workspace/boann838_checks_20261203/logs`, commit `1e24be1f`, conda qgis334, 10:04 to 10:31 AM CST on Dec 3). Metal was skipped on this Linux box. A later Mac kit run on Dec 4 passed (see the Metal check below).
- Full `python -m nd_breach_runner.tests.run_tests`: 1,971 tests, 2 failed, 28 skipped. Both failures are stale tests that also fail on 8.3.7 (`78220141`): `boann_cli_solver_words_and_sgc_guard` still asks for the removed `hyb` solver, and `boann_fast_is_the_default_and_the_index_order_is_unchanged`. Tests-only commit `9714d55a` fixes them on later main (commit message: tests only; no code, version, or flood-result changes). It was merged in **#601** as `82b615b` at 12:33 PM CST on Dec 3. That commit updates four stale tests, including these two; the other two are model-test clock guards and were not run in this suite.
- Tile bit-for-bit (`test_boann_fv_tiles`): 4 passed, 1 skipped (Metal). `boann_fv_tiles_give_the_same_answer_bit_for_bit_on_the_cpu_build` passed. The skipped Metal tests later passed on the Mac kit (see the Metal check below).
- OpenCL match (`test_boann_opencl`): 9 of 9 passed, including `boann_opencl_solvers_match_cpu_build`. FV2 against CPU had a worst-case max of 0.001 m (maxVc also 0.001; inittm 0.0003).
- A 9:52 AM CST first attempt ran without `conda activate` and failed with PROJ errors. That was environmental and was superseded by the 10:04 conda run.

**Mile-14 fine reference, and why the 8 m decks can't judge v2 at the 0.05 h level.** The 24 km FV1 2 m run arrives at 6.169 h at mile 14 (`/workspace/fv2_mile14_ref_20261203/analysis/mile14_table.txt`). The original 8 m v2 result of +0.049 h versus that reference is **not a clean verdict**: channel rasterization moves mile 14 by about 0.10 h. On an aligned 8 m deck (R1/R2, 10:32–10:40 AM CST; `/workspace/fv2_v2_lag_study_20261203/FINDINGS_aligned.md` and `analysis/aligned8_table.txt`), v2 is 6.114 h (−0.055) and FV1 is 6.078 h (−0.091), versus 6.217 (+0.049) and 6.178 (+0.009) on the original 8 m deck. The two 8 m decks bracket the 2 m / 4 m reference (those finer decks carry the 20% bank wedge; no 8 m grid can, because a 20% bank rises 0.8–1.6 m in one 8 m cell). Geometry uncertainty is about ±0.05 h, as large as the effect being tested.

Comparing v2 with FV1 on the same deck cancels the geometry: v2 minus FV1 at mile 14 is +0.040 h on the original 8 m deck and +0.036 h on the aligned one (4 m +0.016; 20 m +0.126). Subtracting the rounded absolutes 6.217 − 6.178 would give +0.039 h; the +0.040 h is from the unrounded minus-reference row. The leftover difference shrinks with dx, and most of it is FV1 being early. The rectangle-deck verdict on geometry-identical 200 m sections is below.

| run at mile 14 | arrival (h) | minus FV1 2 m 24 km (h) |
|---|---|---|
| FV1 2 m 24 km (reference) | 6.169 | 0 |
| FV1 4 m 24 km | 6.164 | −0.005 |
| v2 4 m | 6.180 | +0.012 |
| v2 8 m original | 6.217 | +0.049 |
| FV1 8 m original | 6.178 | +0.009 |
| v2 8 m aligned | 6.114 | −0.055 |
| FV1 8 m aligned | 6.078 | −0.091 |
| pristine FV2 8 m (original deck) | 6.362 | +0.193 |
| v2 20 m | 6.100 | −0.069 |
| pristine FV2 20 m | 6.463 | +0.294 |

Round 3 / round 4: FV1 at 8 m, mile 14, on the original deck was 6.178 h, with pristine FV2 +0.184 h versus that same-grid FV1 (6.362 − 6.178). Those two absolute times are unchanged.

**Rectangle-deck verdict** (`/workspace/fv2_v2_lag_study_20261203/analysis/rect_table.txt`; exact-rectangle `strip_rect` decks). All seven runs exited 0. The queue finished at 2:30 PM CST on Dec 3: the last run, `r20_v2`, ended at 2:30:52 PM CST, and the table was written at 2:30:56 PM CST. Times in the table and in each run's `done.txt` are already CST.

At mile 14, `r8_v2` arrives at 6.110300 h versus the `r2_fv1` reference 6.106800 h, a difference of +0.003500 h, within the +0.03 h rule. **Verdict: FV2 v2 at 8 m is cleared.** (R3, CFL 0.25, is not indicated.) v2 is within 0.01 h of that 2 m FV1 reference at 20, 8 and 4 m (−0.006900 / +0.003500 / +0.007200 h). FV1 is early on the coarse grids: −0.133000 h at 20 m, −0.032600 h at 8 m, −0.008200 h at 4 m.

| run at mile 14 (rectangle decks) | arrival (h) | minus r2_fv1 (h) |
|---|---|---|
| r2_fv1 (2 m FV1, reference) | 6.106800 | 0 |
| r4_fv1 | 6.098600 | −0.008200 |
| r4_v2 | 6.114000 | +0.007200 |
| r8_fv1 | 6.074200 | −0.032600 |
| r8_v2 | 6.110300 | +0.003500 |
| r20_fv1 | 5.973800 | −0.133000 |
| r20_v2 | 6.099900 | −0.006900 |

**Clip check** (`/workspace/fv2_v2_lag_study_20261203/analysis/clipchk_table.txt`; five 600 s runs on copies of the rectangle decks, all exited 0, queue finished at 2:57:27 PM CST on Dec 3). On the 4 m deck, v2 with `initial_tstep 10` clipped 5.07 m³ at the inflow head (C1); with `initial_tstep 2` it clipped 0.00 m³ (C2). 2 m v2 clipped 1.03 m³ (C3b); 8 m v2 clipped 0.00 m³ (C3a); FV1 at 4 m, same `initial_tstep 10`, clipped 0.00 m³ (C1-FV1). The 5.07 m³ clip matches the first mass interval of the 7 h `r4_v2` run (t=302.820 s, Verror +5.0741 m³, clipped_m3=5.07), so it accounts for most — not all — of that run's 5.7082 m³ volume error. The proposed fix is open **#604** (not merged, and it has no version bump yet).

**Metal check** (`/workspace/fv2_metal_kit_20261203/results_mac_20261204/`; `report.txt` timestamp 11:54:59 AM CST on Dec 4). Verdict: PASS. Apple M2 Pro, macOS 26.7.1. The kit bundled the repo at `1e24be1f` (BOANN_VERSION 8.3.8); `kernels_fv2.metal` sha256 `5fb2f72e` matches the manifest; preflight OK; exit 0. Repo tests: 17 tests, 17 ok, 0 failed/missing, 0 skipped. On the 8 m rectangle strip deck (`strip_rect_dx8`, 7 h), Metal versus the Mac CPU build (tolerances = the repo's FV2 GPU-vs-CPU test): `run.max` max |d| 0.001000 m (limit 0.01) PASS; `run.maxVc` 0.001000 m/s (limit 0.1) PASS; `run.inittm` 0.000300 h (limit 0.01) PASS; steps 26443 vs 26443 (diff 0, limit 132) PASS. Arrival at miles 1–14 is identical across Metal, the Mac CPU build, and the box reference `r8_v2` (mile 14 = 6.110300 h). Metal volume error −0.2216 m³, which is 1.61e−07 of the 1,374,125.9 m³ injected. Wall time 8.7 s on Metal vs 182.7 s on the Mac CPU build (21.0×).

**Segais HYB on Absaraka ND00199, full case.** Segais at `d5bd95b` (`/workspace/segais_hyb_cmp_20261203/repo` HEAD; 70,902 steps, 959 s; `full_t8/stats.json` wall 958.989 s; the run finished at 8:59 AM CST on Dec 3). Compared with Boann HYB 8.4.0 at `8a5a2de5` in `/workspace/swe_hyb_compile_20261202/repo` (local branch `swe/hyb-compiled`; that commit is not on GitHub `nickdbendickson/DWR_Plugins` as of this check), 8-thread OpenMP run in `/workspace/hyb_omp_speed_20261203/full_t8` (70,902 steps, 548.1 s, `boann_version` 8.4.0).

`stats.json` itself records only the Segais counts (steps, wall, mass, CFL, volumes). Bit-identity is from `compare.py` writing `COMPARISON.txt`: `numpy.array_equal` on `run.max` and `run.maxVc` (max |d| = 0, cells_differ = 0) for both the 12 h and the full 69.53 h cases. Steps, mean / min / last dt, max depth 3.692000 m, max velocity 4.823000 m/s, wet cells 42,970 (9,556.31 ac at 0.0305 m), mass error 9.31e-09 m³, and volume in 1,989,107.018 m³ also match exactly. Volume out is 0.0 on both. Wall time does not match on the full case (Segais 959.0 s vs Boann 548.1 s); the 12 h case is close (77.7 vs 78.7 s).

**QA notes (engineering):**
- **Merged 8.1.0 does not close the storage gap the way the round-4 draft did.** Peak ravine volume is 0.905 of FV1 (draft 0.984; plain ACC 0.745). It still arrives early on the plain (0.08–0.17 h on `ravine_bd` 4 m; up to 1.8 h early at 12–15 mi on the iMac Soukup lidar, peak envelope 0.99). The draft's post-peak hold (935k vs 796k m³ at 2.5 h; late +0.10 / +0.16 h at miles 6–7) is a draft-only defect.
- **ACC ravine speed bias remains.** Miles 1–3 on `ravine_bd` 4 m: main 8.7 / 11.6 / 11.4 ft/s vs FV1 7.3 / 8.3 / 9.1; plain ACC 13.1 / 16.1 / 19.5. On Soukup, plain ACC is as fast as ACC + advection (12.7 vs 12.6 ft/s at 3.5 mi, against FV1 9.0). The report treats this as a property of the local-inertial family, not of the advection term or m2.
- **The positive volume error after inflow ends is float32 rounding in `k_cont`**, confirmed by an instrumented build whose residuals match the volume error to 0.02 m³. At 8 m, ACC CFL 0.3 is +20.909 m³ vs +1.637 at CFL 0.6 (12× the error at 2× the steps). Advection does not remove it (main +1.030 m³). About 1e-6 of the 1.37e6 m³ flood.
- **FV2 depth-bound loosening (flag):** `metalflood_fv2_has_no_velocity_spikes` now allows a 20 cm mean |h_FV2 − h_FV1| (was 10 cm) because v2 is 15.7 cm shallower in the mean-abs sense (−14.8 cm signed) on the 20 m valley deck. The spike checks (max speed ≤ 1.25× FV1, and the count of cells > 5 m/s) were not relaxed. FV1 is the deep one on that bump-rich deck (it loses bed force over each bump). Per the #598 description, v2 maxVc is 6.24 vs FV1 7.83 m/s, still slower than a spiked scheme.
- **8.3.8 checks:** the two `run_tests` failures are stale tests that also fail on 8.3.7, not a regression from #598. They are fixed on later main by tests-only `9714d55a` (#601). Tile bit-for-bit on the CPU build and OpenCL solvers-match-CPU both passed. A later Metal run on the Mac kit (Dec 4) passed against the Mac CPU build (overall PASS; see the Metal check).
- **An 8 m strip deck can't judge v2 at the 0.05 h level.** Rasterizing the 20% bank moves mile 14 by about 0.10 h (v2 6.217 to 6.114; FV1 6.178 to 6.078), so the original +0.049 h versus the 2 m reference is not a clean numerical verdict. Same-deck v2 minus FV1 is geometry-insensitive (+0.040 / +0.036 h at 8 m) and shrinks with dx. FINDINGS_aligned had estimated v2's own error at about +0.005 to +0.016 h at 8 m and +0.006 h at 4 m. The rectangle-deck measurement is +0.003500 h at 8 m and +0.007200 h at 4 m versus `r2_fv1`, so v2 is cleared. The 4 m residual is slightly larger than the 8 m residual; both are within 0.01 h.
- **Original 8 m FV1 is oddly deep at mile 14:** peak depth 4.295 ft versus v2 2.175 ft on the same deck (same-deck difference −2.119 ft) and versus 2.247 ft on the 2 m reference. On the aligned 8 m deck the same-deck depth difference is only −0.023 ft. Likely the closed downstream boundary on the original deck; not interpreted as a v2 kernel defect.
- **v2 at 4 m volume error is larger than the other runs, on both 4 m decks.** On the 24 km sloped-bank strip it was 5.263 m³; on the rectangle deck `r4_v2` it is 5.7082 m³ (the other six rectangle runs are all |err| < 0.40 m³). The clip check shows 5.07 m³ of that 5.7082 m³ is the inflow-head depth clip in the first minutes at `initial_tstep 10` (first 7 h mass interval Verror +5.0741 m³, clipped_m3=5.07); `initial_tstep 2` clips 0. Relative to 1.374e6 m³ injected the remainder is still small, and it was not used in the arrival verdict. The proposed fix is open #604 (not merged, no version yet).
- **Segais HYB is bit-identical in the grids and the step counts, not in wall time.** The full case is 1.75× slower than Boann (959 vs 548 s) at the same 70,902 steps; the 12 h case is not. Segais's Metal path has not been compiled or run (kernel README). `8a5a2de5` is a local Boann 8.4.0 commit and is not on GitHub at this check; HYB was later removed from Boann on main (`7822014`).

## Soukup Boann round 4: ACC under-stores on bends; advection fix tested; FV2 lag; CFL 0.6 margin (added 2026-12-01)

Source: `/workspace/soukup_round4_20261129/grok-round4.md` (Grok Bot; the kit finished `### exit 0` at 12:57 AM CST on 2026-12-01). Supplement zip: `/workspace/soukup_round4_20261129/results_for_claude_round4.zip`. Kit: Boann 8.0.0, DWR_Plugins `4a020cdd` (the CFL 0.6 branch later merged as **#552**, `01113cb`). PierreD approved three changes to the planned runs: DG2 only on `ravine_bd` (`ravine_b` DG2 was stopped at 2.5 h); `ravine_bd` FV2 was stopped at about 3.3 h (Nov 30, 8 AM CST); real-deck FV2 was skipped. `BIG=1` was not set. Times below are CST (UTC−6); box and kit logs are UTC. Arrival is the earliest 0.1 ft.

This is the CPU-kit follow-up to the 2026-11-30 PC entry above it and to Soukup round 3 (#554, merged as `0a5296f` at 10:31 PM CST on 2026-11-29). The ACC default of CFL 0.6 is already **#552** (default set in `74d3243`, Boann 8.0.0 / Core 1.16.0 / Runner 3.105.0). The advection term tested here is open **#569** (Boann 8.1.0 / Runner 3.115.0, head `d82cda74`) and is **not merged**. **#570** (Boann 8.0.1 / Runner 3.114.0, CFL 0.6 follow-ups: resume key, workbook warning, help text) does not change these test numbers.

**Test 1 (synthetic 4 m ravine, 6 h): the bends cause the under-store; the drops don't.** Peak ravine volume / FV1 is 0.745 on `ravine_bd` (bends and drops) and 0.746 on `ravine_b` (bends only), but 0.949 on straight `ravine_d` (drops only). DG2 sides with FV1 (0.918). ACC at CFL 0.3 changes storage by 0.07%, so the deficit comes from the scheme, not the time step. Peak outflow is 0.0 m³/s on every run (no water leaves the 12 km deck in 6 h).

| deck | run | ravine wet ac | median peak ft | peak ravine vol m³ (at h) | vol / FV1 | steps | volume error m³ |
|---|---|---|---|---|---|---|---|
| ravine_bd | ACC | 402 | 0.63 | 774,313 (1.5) | 0.745 | 40,943 | 4.37 |
| ravine_bd | ACC CFL 0.3 | 402 | 0.63 | 773,758 (1.5) | 0.744 | 81,891 | 35.37 |
| ravine_bd | DG2 | 537 | 0.97 | 954,186 (2.0) | 0.918 | 112,754 | -1.80 |
| ravine_bd | FV1 | 548 | 1.10 | 1,039,337 (2.0) | 1 | 82,143 | -1.21 |
| ravine_b | ACC | 370 | 0.56 | 740,472 (1.5) | 0.746 | 40,433 | 4.23 |
| ravine_b | FV1 | 514 | 1.07 | 992,984 (2.0) | 1 | 73,694 | -0.38 |
| ravine_d | ACC | 175 | 2.17 | 507,824 (1.5) | 0.949 | 39,928 | 5.04 |
| ravine_d | FV1 | 62 | 7.78 | 535,290 (1.5) | 1 | 67,456 | -1.08 |

Arrival minus FV1 on `ravine_bd`, miles 1–7 (h): ACC −0.04 / −0.11 / −0.21 / −0.33 / −0.41 / −0.41 / −0.40 (absolute ACC 0.72 / 1.05 / 1.31 / 1.58 / 2.21 / 2.87 / 3.53; raw mi 3 / 7 = 1.3060 / 3.5257 h). DG2 is 0.01–0.13 h ahead of FV1. On `ravine_d`, ACC matches FV1 within 0.04 h. `ravine_bd` FV2 and `ravine_b` DG2 were only partial (no per-mile arrival); no DG2 on `ravine_d`.

**Test 2 (real lidar, 2 m, dam toe to 3.5 mi, 6 h): the same mechanism, a smaller peak deficit.** ACC, ACC CFL 0.3 and FV1 finished; FV2 was skipped and DG2 was not run. Peak ravine volume / FV1 is 0.929 at the 1.5 h snapshot (658,199 / 708,339 m³), then 0.84 at 2 h (532,138 / 634,330) and 0.74–0.79 at 2.5–3 h, because ACC drains faster. Wet area 0.83 (228 / 276 ac) and peak outflow 1.22 (232.8 / 191.6 m³/s) match the PC pattern (0.82 and 1.18). Median peak depth does not: ACC is deeper here (2.07 vs 1.77 ft, ratio 1.17), while the PC had ACC shallower (1.80 vs 2.17 ft). Arrival leads FV1 by 0.01 h at 0.25 mi, growing to 0.14 h at 3.5 mi (PC at 2.5–3 mi: 1.71 vs 1.84 h, 0.13 h). The wet-area deficit opens at the toe (band ratio 0.69 at 0.25 mi, 0.69 again at 2.5 mi, 0.80–0.93 elsewhere). CFL 0.3 is 0.9996 of ACC's storage, with the same wet area, arrivals within 0.001 h, and identical outflow, at twice the steps.

**Fix (tested on `ravine_bd` only): a limited convective-acceleration term, off by default, brings ACC onto FV1.** Conclusion: ACC under-stores because it leaves out advection, not because FV1 over-stores. Open **#569**, not merged.

| ravine_bd (4 m, 6 h, CFL 0.6) | ACC | ACC + advection 1 | ACC + froudemax 1 | DG2 | FV1 |
|---|---|---|---|---|---|
| ravine wet ac | 402 | 593 | 404 | 537 | 548 |
| median peak ft | 0.63 | 1.12 | 0.64 | 0.97 | 1.10 |
| peak ravine vol m³ | 774,313 | 1,023,085 | 780,138 | 954,186 | 1,039,337 |
| vol / FV1 | 0.745 | 0.984 | 0.751 | 0.918 | 1 |
| steps | 40,943 | 46,653 (+13.9%) | 40,914 | 112,754 | 82,143 |
| volume error m³ (`stats.json`) | +4.37 | -1.51 | +4.38 | -1.80 | -1.21 |

Arrival with the fix is within 0.05 h of FV1 through mile 5, then late (+0.10 / +0.17 h at miles 6 / 7). It holds more than FV1 after the peak (935,000 vs 796,000 m³ at 2.5 h) and is 2.2 ft deeper at mile 3. Stable at CFL 0.6 for the full 6 h. The Froude cap does nothing. Metal and OpenCL were not compiled (SWE A1). Only `ravine_bd` was tested.

**Test 3 (8 m strip, 12 h): the FV2 leftover lag is in the reconstruction, and no variant closes it.** FV2 at mile 14 is still 6.362 h (+0.184 h vs FV1 6.178 h), unchanged from the #550 fix into Boann 8.0.0.

| variant | steps | volume error m³ | arrival − FV1 at mi 10 / 11 / 12 / 13 / 14 (h) | within 0.1 h at mi 11–14? |
|---|---|---|---|---|
| FV1 (absolute) | 57,758 | +4.48 | 4.119 / 4.603 / 5.108 / 5.633 / 6.178 | — |
| FV2 (8.0.0) | 56,413 | +1.75 | +0.090 / +0.109 / +0.131 / +0.156 / +0.184 | no |
| hvel4, hvel3 | 56,413 | +3.53, +3.41 | same as FV2 to 3 decimals | no |
| vanleer | 56,440 | +4.63 | +0.091 / +0.110 / +0.132 / +0.157 / +0.185 | no |
| mc | 56,450 | +4.82 | +0.092 / +0.111 / +0.133 / +0.157 / +0.186 | no |
| first (every slope 0) | 58,070 | -22.60 | −0.039 / −0.047 / −0.055 / −0.064 / −0.075 | yes (0.075 h *ahead* at mi 14) |

`first` is slightly fast, not slow, so the RK2 stepping and once-per-step friction are not the lag. A dry-neighbour limiter fix (fv2_wd) does not close it (light 20 m test: arrival changes by at most 0.001 h) and adds 58 m³ of clipping. The lag scales with dx (+0.489 h at 20 m vs +0.184 h at 8 m at mile 14). Revised cause (unverified): first-order face bed under a reconstructed eta (`kernels_fv2.metal` :538–541). Not recommended to merge fv2_wetdry.

**Test 4 (ACC CFL sweep): 0.6 is stable on both decks that were run; the margin above 0.6 is less than 0.05 on the 45° valley.** On the 2 m strip, 0.65 is also clean and only 0.7 spikes at the slope break (13.92 ft, 24.10 ft/s at mile 5). On the 4 m 45° valley, 0.65 already spikes at miles 4–5 (6.28 / 11.99 ft, 11.24 / 20.42 ft/s). That repeats round 3. `valley_45_dx2` was not run.

| deck | CFL 0.5 | 0.6 | 0.65 | 0.7 |
|---|---|---|---|---|
| `strip_00_dx2` (2 m, 4 h) | stable (matches 0.6) | stable (41,014 steps vs FV1 69,454) | stable | spike at mi 5 |
| `valley_45_dx4` (4 m, 4 h; stations 1–5) | stable | stable (19,330 steps vs FV1 30,775) | spike at mi 4–5 | spike at mi 2–4 |

**QA notes (engineering), including Test 1 flags still relevant:**
- **`ravine_d` ACC is odd, not under-storing:** 2.82 times FV1's wet area at 0.28 of its median depth, with 25.5 ft / 36.3 ft/s at mile 3 against FV1's 7.8 ft / 11.6 ft/s in the channel (unverified local spikes at the drops; no CFL 0.3 run on that deck). Arrivals still match within 0.04 h.
- **Volume error at CFL 0.3 is a bias, not random round-off.** On the 4 m decks it ends at +35.37 m³ vs +4.37 at CFL 0.6 (2.6e-5 of 1.374 million m³ injected; does not touch storage or arrival) and is positive in every interval after the inflow ends (30 of 30, at both 2 m and 4 m). On the 2 m real deck the same sign pattern appears, but the size is only +0.54 m³ (4e-7 of injected), because that deck drains through a FREE edge. Suggested cause (untested): float32 `h += dt * net flux / dx²`. CFL 0.3 does not change storage, but on `ravine_bd` mile-3 peak speed is 21.3 ft/s vs 19.5 at CFL 0.6.
- **ACC peak speed is not like-for-like with FV1** (ACC `maxVc` is face q/hf; FV1 is cell speed). Even at stable CFL 0.5, ACC speeds at miles 3–5 are 12–31% above FV1 on the Test 4 decks, with depths within 0.1 ft.
- **Median peak depth on the 2 m real deck is the opposite of the PC:** ACC deeper (1.17) here, shallower on the PC (1.80 vs 2.17 ft). Unverified: narrower ACC footprint dropping shallow fringe cells.
- **The 2 m real-deck peak deficit (0.93) is smaller than the 4 m synthetic bends (0.75).** This is a different deck, not a grid-refinement of the same deck. No 2 m synthetic ravine was run.
- **`first` does not land exactly on FV1** (0.075 h ahead at mile 14) and has the worst mass error (−22.6 m³, 1.6e-5 of injected; unexplained). The fv2_wd light test adds 58 m³ of clipping.
- **Advection-fix overshoot** after the peak (late by 0.10 / 0.17 h at miles 6 / 7; 2.2 ft too deep at mile 3). Only `ravine_bd` was tested; Metal and OpenCL were not compiled.
- **Packing bug (Q1):** the kit zip's `stations_boann.csv` was last written at 8:00 AM CST on Nov 30 (Test 1 only), because `analyze_boann.py` crashes on the real deck (`KeyError: 'angle'`) and `pack()` hides the error. Test 3–4 station tables were rebuilt for the supplement zip. The kit's `store_boann.md` "final Verror" is the last 5-min interval, not the run total.
- Missing runs: no full `ravine_bd` FV2, no full `ravine_b` DG2, no `ravine_d` DG2, no real-deck FV2 or DG2, no `valley_45_dx2`.

**Boann 14.0.0 note (2026-12-12):** Test 2's real-lidar deck has a FREE east edge, and its FV1 run drained about 90 % of the inflow through it. FV1 there is before Boann 14.0.0, so a rerun on 14.0.0 or later can differ at the edge and in the outflow; ACC is not affected. See 'Boann 14.0.0 FREE-edge change' near the top.

## Soukup: ACC under-stores the steep ravine; FV1 at 4 m against FV1 at 2 m (added 2026-11-30)

Source: PierreD's PC (DESKTOP-1HFP7IE, Intel Arc 140T), `C:\New folder\soukup\runs\compare_F.txt` and `soukup\ravine_test\analysis_all.txt` / `analysis_coarse.txt`. Soukup Dam DWR-2653, USGS 3DEP 1 m lidar, Boann 8.0.0. Basis of Runner 3.106.0 (fast-flow warning) and 3.112.0 (`steep_fv1`).

**Cause of the early ACC arrivals: no momentum advection in the steep, winding ravine.** Real-lidar window from the dam to about 3 mi, 2 m cells, 6 h, real breach inflow:

| Solver (2 m) | Acres wet over 0.1 ft | Water in ravine at 2 h (m³) | Arrival, mi 2.5–3 (h) |
|---|---|---|---|
| DG2 | 471 | 978,000 | 1.84 |
| FV2 | 468 | 970,000 | 1.83 |
| FV1 | 470 | 980,000 | 1.83 |
| ACC (CFL 0.6) | 387 | 813,000 | 1.71 |

Same window, coarser or cheaper runs: FV1 at 4 m 469 ac / 981,000 m³ / 1.82 h in 141 s; FV2 at 4 m 480 ac / 975,000 m³ in 450 s; sub-grid FV r4 440 ac / 943,000 m³ / 1.76 h in 73 s; ACC at 2 m in 379 s; ACC at 4 m 396 ac / 825,000 m³ in 54 s (the same deficit, so not a grid effect). Grok round 4 test 1 (synthetic ravine, 4 m): ACC / FV1 peak ravine volume 0.75 with bends and drops, 0.75 with bends only, 0.95 with drops only; ACC at CFL 0.3 changes it by 0.07%.

**Whole domain, 24 h: run F (FV1, true 4 m) against B24 (FV1, true 2 m).** Median arrival (h) by mile band, cells wet in every run. A = sub-grid local inertial r4 on 2 m, D = r2, E = plain ACC at 2 m (CFL 0.5 rerun).

| Miles | B24 | F | F − B24 | A | D | E |
|---|---|---|---|---|---|---|
| 2–3 | 1.84 | 1.83 | −0.01 | 1.63 | 1.66 | 1.68 |
| 4–5 | 2.72 | 2.71 | −0.01 | 2.32 | 2.38 | 2.43 |
| 5–6 | 4.39 | 4.29 | −0.10 | 3.26 | 3.53 | 3.68 |
| 6–7 | 7.09 | 6.61 | −0.48 | 4.41 | 5.46 | 5.99 |
| 7–8 | 9.96 | 9.28 | −0.68 | 5.66 | 7.40 | 8.22 |
| 8–9 | 12.23 | 11.84 | −0.39 | 7.40 | 9.09 | 9.99 |
| 9–10 | 17.55 | 17.22 | −0.33 | 10.63 | 12.40 | 13.59 |

Area wetter than 0.1 ft, whole domain: B24 2,037 ac, F 2,116 ac (+4%), A 1,893, D 1,931, E 1,936. F's flood run took 61 min (87 with the maps) against 914 min for B24, which ran on an earlier build; volume error 12 m³ of 1.37 million m³.

**QA notes (engineering):**
- B24 is the reference for Soukup EAP timing. F is 2–7% early on the 5–10 mi plain, on the safe side for warning time; A, D and E are 23–39% early at 9–10 mi.
- One site. FV1 at 4 m against 2 m is not checked on another dam, and cells coarser than 4 m were not run.
- The fast-flow check (Runner 3.106.0) is calibrated on this site and synthetic ravines only. How often it fires on ordinary dams is unknown, which is why `steep_fv1` (3.112.0) is off by default.

**Boann 14.0.0 note (2026-12-12):** the real-lidar window runs (FV1, FV2, DG2, sub-grid FV r4) are before Boann 14.0.0 and drain through the downstream end of the window, so a rerun on 14.0.0 or later can differ at that edge and in the outflow there. The whole-domain runs B24 and F are not checked for edge contact. The strip decks have a closed end wall. See 'Boann 14.0.0 FREE-edge change' near the top.

## Soukup Boann round 3: FV2/DG2 friction fix, ACC CFL 0.6, sub-grid arrival (added 2026-11-29)

Source: `/workspace/soukup_round3_20261129/grok-round3.md` (Grok Bot, 2026-11-29; kit times in CST). Compared real Boann on CPU, main `7b95425` (Boann 6.13.0, #549) vs the fix branch later released as Boann 7.0.0 in **#550** (merged 9:29 AM MST as `91051773`). Arrival is the earliest 0.1 ft in the cross-section. The CPU build reproduced the Mac M2 Pro baseline to 3 decimals on the 8 m strip (mile 5: FV1 / FV2-main 2.039 / 2.237 h; mile 10: 4.119 / 4.776 h).

**DG2 friction fix: within 0.1 h of FV1 at every mile.** Largest gap +0.065 h at mile 14; ≤ +0.025 h through mile 10. Main was +0.080 to +1.044 h (the report's prose rounded this to +0.08 to +1.04 h). Peak speed is within 0.8–3.1% of FV1 except mile 5 (+11% in the prose; table 5.25 vs 4.72 ft/s, ratio 1.112). Peak depth is within 0.03 ft through mile 13.

**FV2 friction fix: within 0.1 h of FV1 only through mile 10.** It removes 86–93% of the lag. Miles 11–14 stay outside the 0.1 h band: **+0.109 / +0.131 / +0.156 / +0.184 h** (the report's and the round-4 brief's "0.11 to 0.18 h" is this range, rounded). At mile 14, FV1 6.178 h, FV2 fix 6.362 h. The leftover lag grows about 0.02–0.03 h per mile on the 0.25% plain. Plain speeds match FV1 within 1%, so this is not leftover double friction. DG2, which uses the same once-per-step friction, does not show it. Cause not identified (unverified); more likely FV2's front treatment (reconstruction/limiter at the 0.1 ft front) than the friction. This is the lead for Soukup round 4 Test 3.

8 m strip, 12 h, arrival (h) vs FV1 (`work/runs/stations_boann.csv`):

| mile | FV1 | DG2 fix | DG2 fix − FV1 | FV2 fix | FV2 fix − FV1 | within 0.1 h? |
|---|---|---|---|---|---|---|
| 1 | 0.823 | 0.845 | +0.022 | 0.868 | +0.044 | both |
| 2 | 1.219 | 1.225 | +0.007 | 1.247 | +0.028 | both |
| 3 | 1.524 | 1.527 | +0.003 | 1.548 | +0.024 | both |
| 4 | 1.790 | 1.790 | +0.001 | 1.812 | +0.023 | both |
| 5 | 2.039 | 2.038 | −0.000 | 2.065 | +0.027 | both |
| 6 | 2.389 | 2.394 | +0.005 | 2.426 | +0.037 | both |
| 7 | 2.787 | 2.796 | +0.009 | 2.835 | +0.048 | both |
| 8 | 3.210 | 3.223 | +0.013 | 3.269 | +0.060 | both |
| 9 | 3.655 | 3.674 | +0.018 | 3.729 | +0.074 | both |
| 10 | 4.119 | 4.144 | +0.025 | 4.209 | +0.090 | both |
| 11 | 4.603 | 4.636 | +0.033 | 4.712 | +0.109 | DG2 only |
| 12 | 5.108 | 5.150 | +0.042 | 5.239 | +0.131 | DG2 only |
| 13 | 5.633 | 5.686 | +0.053 | 5.789 | +0.156 | DG2 only |
| 14 | 6.178 | 6.243 | +0.065 | 6.362 | +0.184 | DG2 only |

**CFL 0.6 is the ACC default as of #552** (merged as `01113cb`; the default is set in commit `74d3243`, Boann 8.0.0 / Core 1.16.0 / Runner 3.105.0). Round 3 found that the previous default, CFL 0.7, on the 45° 8 m valley is a grid-scale instability of the explicit step, not a physical bore (checkerboard 0.08–0.16 m; peak depths 11.28 / 14.82 / 13.14 ft and speeds 19.87 / 21.11 / 21.66 ft/s at miles 2–4, against FV1 2.97 / 2.96 / 2.94 ft and 5.92 / 5.90 / 5.88 ft/s). CFL 0.6 was stable and matched CFL 0.5 to 0.01 ft at miles 1–6 for +1.5% steps (7,783 vs 7,665). CFL 0.65 still spiked at mile 4 (7.33 ft, 11.92 ft/s; the prose rounded the speed to 11.9 ft/s). The same instability showed mildly at 0° and on the strip at CFL 0.7. Theta 0.7 alone at CFL 0.7 made it worse (6.85–7.26 ft at miles 1–4). The round 3 report recommended this default.

**Sub-grid arrival fix: confirmed correct.** On the 2 m strip, r 4, 8 h: the lowest pixel matches main exactly (all 81,195 coarse cells whose lowest pixel has an arrival in both runs are bit-identical). Higher pixels arrive later, never earlier (count 0 earlier). The hydraulics are unchanged: identical steps (16,649), cell_steps, mass error (0.904 m³), and a byte-identical `run.max`. The 904 pixels stamped only in main are correct behaviour: they peaked at 0.0010–0.0300 m (median 0.014 m), above the 1 mm wet threshold but below the 0.1 ft (0.0305 m) arrival depth; the fix leaves them NODATA. Code review of `kernels_subli.metal` 609–626, `engine_subli.py` 321–335 and 459–460 agreed. Round 3 also noted that `engine_subfv.py:283` still had the old per-cell stamp; #550's follow-up applied the same per-pixel fix there.

**QA notes (engineering):**
- The FV2 leftover lag on the plain (miles 11–14) is physically odd if friction was the only defect: speeds already match FV1 within 1%, and DG2 with the same friction change does not lag. Cause still open.
- DG2 fix peak speed at mile 5 (the slope break) is +11% while depth matches FV1 exactly (3.98 ft). Other miles are 0.8–3.1%.
- Mile 14 is the pond against the closed end wall (peak time = end of run). Depth there measures how much water has arrived by 12 h, not a front property: FV1 4.29 ft, DG2 fix 3.71 ft, FV2 fix 3.30 ft, FV2 main 2.17 ft. That is consistent with the remaining arrival lag, not a separate depth bug.
- ACC at CFL 0.7 (and CFL 0.65 at 45°) produced unphysical checkerboard deepening; the 0.6 default addresses it on these decks. Round 4 Test 4 is the independent check.
- Mass error is unchanged in practice: FV2 1.202 → 1.750 m³, DG2 8.177 → 9.525 m³ (the prose rounded these to 1.20 / 1.75 and 8.18 / 9.53), against 1.374 million m³ injected (≤ 7e-6). No clipping (`clipped_m3` 0).
- In the kit, a kernel comment already said "Boann 7.0.0" while `version.py` still read 6.13.0 (a known follow-up; released as 7.0.0 in #550).

## DWR dam lines in batch runs, dam point check Move by default: Runner 3.20.13 (added 2026-11-17)
From Runner 3.20.13 the batch tool, `ndbreach_cli.py batch` and the chain use each dam's DWR dam line (DAM_LINES, else the offline pack's `DWR_dam_lines`, matched by structure id) as its dam line, with the dam point at the line's centre (`dam_line` in `run_report.json`, `Dam_Line` in the batch summary), and the dam point check's default is Move (it also moves a point on the embankment but off its centre to the centre). A batch dam with a DWR line now runs as with DAM_LINES: its top of dam, crest raise, inflow, breach and flood can differ from an earlier batch run. On the batch of 44 (41 placed marks; 2 m 3DEP tiles) the modelled point is a median 28 m from PierreD's mark (80th percentile 73 m, max 168 m; as 3.20.12 ran them 146 m / 269 m / 584 m). The chain reruns the Runner stage of a dam finished by an earlier Runner once on a resume (its fingerprint has the placement rule). To compare with a result in this log, set USE_DWR_LINES off (or `NDBREACH_DWR_LINES=off`) and DAM_POINT_CHECK to Warn only, and rerun finished dams (`--redo`; SKIP_DONE off in the batch tool).

## Inflow side of a dam line: Runner 3.20.12 (added 2026-11-17)
From Runner 3.20.12, a dam with a dam line (DAM_LINES, dam.json or CREST_LINE) takes its downstream side from the reservoir's flat water first (`inflow_point.side_how` = `reservoir_water` in `run_report.json`). Before, the toe-band inflow could land on the reservoir of a dam with a full hydro-flattened pond. A result in this log for such a dam, run with a dam line before 3.20.12, may have its breach inflow on the reservoir: check `qa_inflow_map.png`. In the 2026-11-17 validation (124 DWR dams with their own DWR line, 2 m 3DEP, 10 m cell) this affected 17 dams: DWR-2624, 2641, 2791, 2662, 2798, 2914, 2760, 2847, 2713, 2809, 2621, 2824, 7449, 2979, 2983, 2635 and 7541. Four dams whose side was already right (DWR-2974, 2976, 4441, 10554) have their inflow further down the low below the dam, because the pool test's cells there no longer keep the toe band out. No other dam's inflow moved. Dams with no dam line are unchanged unless the dam point check moves them (Move mode). Where the reservoir's flat water and the pool or ground disagree (a dry reservoir with a pond below the dam), the run keeps the old side and warns CHECK THE INFLOW SIDE. When the flat water overrides the older pool or ground rule, the run keeps the water's side but also warns CHECK THE INFLOW SIDE, naming both readings; in the validation this is the 17 dams above.

## Dam point check: Runner 3.20.11 can move the dam point (added 2026-11-16)
From Runner 3.20.11 a dam with no dam line, crest line, breach inflow point or top of dam is checked on the DEM first. By default (Warn only) the point is kept and a REVIEW warning may be added. With DAM_POINT_CHECK = Move clear cases, when the point is clearly off the dam and every gate passes, the run uses the embankment found on the DEM as the dam line and the dam point moves to its mid-crest (`dam_point_check.outcome` = `moved` in `run_report.json`, `Dam_Point_Check` in the batch summary). The top of dam, the inflow, the breach and the flood of such a dam can differ from an earlier run. A dam with a dam line, crest line or top of dam is unchanged. To compare with a result in this log, run with DAM_POINT_CHECK = Off (or `NDBREACH_DAM_POINT_CHECK=off`), and turn skip-done off so a dam that finished before is run again.

Validation on 2026-11-17 (mode Move, 3DEP 2 m tiles, 10 m model cell):
- **Batch-44:** 13 moved, 18 review, 13 kept, 0 skipped. Every moved point is within 3.6 m of the dam's DWR line (DWR-3034 1.5 m; DWR-2865, whose DWR point is on the water 38 m off the line, 1.4 m). None of the 6 dams the screen kept moved; DWR-3161 (road fill over backwater) is a note only. 12 of the screen's 35 "move" dams moved.
- **Hold-out** (81 Intact DWR dams outside the batch, 27 per height band; 242 cases: A = the DWR point, Bi = on the pond 60-150 m out, Bii = 40-80 m past a line end, Biii = 60-120 m downstream; neighbours = DWR points within 3 km with heights): 43 moves, 41 within 7.1 m of the dam's own DWR line and none onto a neighbour's line; 2 (DWR-2713 Bi and Biii) 30 m past the end of its line, onto a side dike of the same pond. Correct moves by band (<15 / 15-30 / >30 ft): A 0/0/2, Bi 2/6/9, Bii 2/6/5, Biii 1/4/4. Correctly placed points with a REVIEW warning: 14 of 64 (was 17 before the review changes). Without neighbours: the same.
- Hence the default **Warn only** in 3.20.11 and 3.20.12 (Move again from 3.20.13, see above). Not yet run on the 1 m statewide DEM.

## Arrival depth: 1 ft before #131, 0.1 ft after (added 2026-10-21)
#131 (merged as 732f597; Runner 3.10.53, Hazard 2.18.52) changed the Runner's default arrival depth (`ARRIVAL_FT`, `settings.arrival_depth_ft` in `run_report.json`) from 1 ft to 0.1 ft. See USER_GUIDE.md, "Arrival depth". Since then:
- `Arrival Time.tif` starts the clock at 0.1 ft;
- `flooded_acres_over_arrival_depth`, `receptors_flooded`, the receptor velocities and the in-run LISFLOOD-FP vs ANUGA `comparison` are counted at 0.1 ft;
- with an automatic run length, LISFLOOD-FP is lengthened more often (the "still moving" test uses the latest arrival). Since Runner 3.20.9 the test is area-based (late-flooded area at least 1% of the flooded area and 0.25 ac, or 25 ac; at most 4 extensions), so the clock is lengthened less often than in 3.20.0-3.20.8.

**Before (1 ft): every result in this log, and every result in the open docs PRs.** Checked `settings.arrival_depth_ft` = 1.0 in the run reports of:
- the 10-15 runs;
- `rebaseline_20261018` (DWR-2801, DWR-3161);
- `hecras_tier2_20261018` (all 10 runs, including `tier2_ccc5d38`);
- `anuga_structures_20261015`;
- `anuga_gmsh_20x20_48h_20261018`;
- `anuga_gmsh_refined_72h_20261019`.

The #131 scan found all 218 saved `run_report.json` files (70 dam ids) at 1.0 (`/workspace/hazard_highway_pr/arrival_runs_affected.txt`). Also at 1 ft:
- The Hazard re-baselines on 2.18.44 / 2.18.45 (open PR #129). They re-classified those same 1 ft rasters.
- The whole 2026-10-21 run queue (open PR #141). Its runs used main caaf850, or the HEC-RAS engine from 8d5493f, both before #131: `anuga_nddot_culverts_20261021`, `rebaseline_20261021`, HEC-RAS v2d / v2d_gmsh / v2e / v2e_gmsh_r / v2e_gmsh_r_nf, and the still-running `anuga_gmsh_refined_72h_20261021_caaf850` (d0) and `..._ko0607closed` (d).
- So d0 and d are comparable with each other, and with the 10-19 refined run, on arrival as well.

**After (0.1 ft): none yet.** The first 0.1 ft results will be Runner re-runs on main 732f597 or later. Label them with the arrival depth when they are logged.

**Do the logged arrival numbers change?** No. Nothing above is rewritten: each figure is a record of a 1 ft run. A re-run at 0.1 ft would change them, so don't compare these figures directly with a 0.1 ft run:
- **Arrival times** (the 10-18 re-baseline's min / median / max, the HEC-RAS table's median, the 20x20 run's first / median, the Casselton "18-28 h"). At 0.1 ft, arrival comes earlier wherever the water gets deeper than 1 ft, and places 0.1-1 ft deep get a time for the first time. The latest and median arrival usually go later. The east pond's "1 ft first arrives after 35 h" is a 1 ft measure by definition, so compute it at 1 ft from the depth time series, not from a 0.1 ft arrival raster.
- **The "≥1 ft" areas of the 10-18 re-baseline (1,802.1 / 703.0 ac) and the 20x20 run (2,416 ac).** These are `flooded_acres_over_arrival_depth` at 1 ft; those run reports have no `flooded_acres_ge_1ft`. In a 0.1 ft run, that field is the ≥0.1 ft area. Take ≥1 ft from `flooded_acres_ge_1ft` instead.
- **Runner `receptors_flooded`** (for example the 20x20 run's 21 structures / 8.2 km road / 0.1 km rail) and velocities at receptors. These count more at 0.1 ft.
- **The in-run fit index** in `run_report.json` `comparison`. It's now counted at 0.1 ft. The "F 0.70 at ≥1 ft" headline was computed at 1 ft, so recompute F at 1 ft to compare.
- **Hazard `First_Arrival_hr`, the loss-of-life (Graham) estimate and the evacuation timing.** They read the Runner's arrival raster, so they change only after a Runner re-run. Re-classifying an old result with Hazard 2.18.52 changes only the Note on a blank arrival time.

**What stays comparable:**
- peak flow;
- any-depth area (`flooded_acres`) and the fixed `flooded_acres_ge_0_1ft` / `_ge_1ft` / `_ge_2ft` areas;
- max depth, P99 and max velocity;
- the ND class and the TM 11 class (neither uses the arrival depth).

One caveat: a run with an automatic length may now simulate longer than its 1 ft twin, which can widen the extent. Check `lisflood_runs` and the passes' `sim_time_hr` before putting an area or class change down to the hydraulics.

## Early runs (10-14 to 10-15)
| Date (UTC) | Dam / route | Code | Peak (cfs) | Flooded area (ac) | Max depth (ft) | Class | Notes |
|---|---|---|---|---|---|---|---|
| baseline | Absaraka DWR-2801 | before #14 | 25,801 | 5,067.0 | 13.06 | High | Trusted baseline. Storage 1,992,690 m³, exponent 1.9. The #22 default-settings run reproduced it exactly (identical raster). |
| baseline | DWR-3161 | before and after #14 | 34,272 | 4,876.5 | 13.16 | High | Unchanged by #14. |
| 10-15 ~05:30 | Absaraka, scripted (runnerhandoff) | installed main after #14 | 25,801 | 6,939.5 | 9.38 | High | Exponent 1.9. Inflow (-106263.8, 2666571.5). Source: `runs/final_main` (summ_v2.py final_main). |
| 10-14 | Absaraka, wizard (rundam) | before #14 (m11) | — | 8,191.6 | — | — | Source: `runs/m11` (abs_gui) |
| 10-15 03:3x | Absaraka, wizard (rundam) | #14 @ 9fbbaa0 | — | 6,587.6 | 8.84 | — | Source: `runs/r3pr14` (abs_gui) |
| 10-15 | Absaraka + structures (LISFLOOD, bridge notches) | #20 | — | 5,067.8 | — | — | 23 structures read, no ValueError |

## Cause of the #14 change
The inflow point moved from (-106364, 2666612) at 320.46 m to (-106264, 2666572) at 318.33 m. That is about 108 m away and 2.1 m lower: the lowest qualifying cell instead of the nearest one. Source: run_report and manifest in `runs/m11` and `runs/pr14`. The flooded area went up and the depth went down, because the flood now starts further down the valley. The peak, storage exponent and class are unchanged.

## Culvert burn-in (PR #30, CULVERT_BURN_MATCHED), 10-15 ~06:3x

**Run on the PR #30 branch before it merged (merged into main 10:34Z as 6ffd632).** Inventory: NDDOT bridge inventory, NTAD NBI, and NDDOT Center Line Pipes. Match distance 75 m. Source: `runs/r6pr30` and `runs/r7pr30` (run1 = burn off, run2/run3_on = burn on).

| Dam | Burn | Peak (cfs) | Flooded area (ac) | Max depth (ft) | Class (in this run) |
|---|---|---|---|---|---|
| Absaraka DWR-2801 | off | 25,800.5 | 6,939.5 | 9.38 | High |
| Absaraka DWR-2801 | on | 25,800.5 | 6,939.1 | 10.13 (+0.75) | High |
| DWR-3161 | off | 34,271.7 | 4,876.5 | 13.16 | High |
| DWR-3161 | on | 34,271.7 | 4,870.9 | 11.74 (-1.42) | High |

**Cause at DWR-3161:** one matched guess was burned in, `NDDOT CLP 205:49.5229`, 24.8 m from the guess (road 943 crossing channel 1). It's a double 3.048 m (120 in) pipe with LiDAR inverts of 561.03 m upstream and 560.98 m downstream. **The pipe is on route 205, which is ND-23 (confirmed).** In the NDDOT Center Line Pipes record (ROUTE_ID 205, ROUTE_MEASURE 49.5229), `HIGHWAY` = 23, `HWY_DIR` = E, `PIPE_DESC` = DOUBLE and `DIAMETER_E` = 120. HIGHWAY 23 is also one of the overtopped roads in the hazard summary (AADT 8,501).

**Hazard class source:** `outputs/Hazard_Classification_Summary.csv` in each dam folder is **the authoritative source for hazard class**, under the row "ND classification (screening)". For DWR-3161 it reads High in both runs: 3 overtopped roads with AADT > 2,000 [5.2.1.2], namely 39TH ST NW (AADT 10,113) twice and HIGHWAY 23 (AADT 8,501).

The field `hazard_class` in `Hazard Classification (ND 5.2).json` in the dam folder (the Runner's own structures-only check, also printed as "Hazard class: MEDIUM" in the run log) is **not authoritative**. It reads Medium for DWR-3161, and an earlier draft of this log mistakenly used it.

## Re-baseline 2026-10-18 (TIER 0, main 8b0601c, culvert burn on)

**This used a non-default setting.** Main's default is `CULVERT_BURN_MATCHED` = off. The re-baseline turned it on explicitly with:
- `CULVERT_INVENTORY` = nddot_bridge_inventory.gpkg;;ntad_nbi.gpkg;;research/nddot_centerline_pipes.gpkg
- `CULVERT_MATCH_M` 75
- TIER 0 (LISFLOOD-FP), 40 m cells

> **Hazard figures superseded (2026-10-20):** the hazard numbers from this re-baseline came from a Hazard 2.18.34 batch (NaN lengths and areas). See "Hazard re-baseline on 2.18.44 (2026-10-20)" below. The flood figures stand.

Peaks are unchanged (25,800.5 / 34,271.7 cfs). Source: `/home/box/DamSafety/Dams/rebaseline_20261018/` (`progress.md`, `status`, `extra.json`, `compare_*_vs_prev.json`, `<dam>/dams/<dam>/_breach_model/run_report.json`). The class comes from `outputs/Hazard_Classification_Summary.csv`.

| Dam | Culverts burned | Area any / ≥0.1 ft / ≥1 ft (ac) | Max depth (ft) | Max velocity (ft/s) | Arrival min / median / max (h) | Class |
|---|---|---|---|---|---|---|
| Absaraka DWR-2801 | 2 (NDDOT 09-117-18.1, 09-118-21.1) | 6,939.1 / 5,758.5 / 1,802.1 | 10.13 | 12.71 | 0.15 / 2.66 / 28.21 | High |
| DWR-3161 | 1 (NDDOT CLP 205:49.5229, ND-23) | 4,841.7 / 4,493.0 / 703.0 | 11.29 | 19.36 | 0.19 / 1.56 / 21.95 | High (not used: flagged, Low of record, #93) |

**Reference runs in `compare_*_vs_prev.json`:** both are 10-18 TIER 0 runs with **burn off**, so the comparison isolates the burn.
- DWR-2801 against `Absaraka_compare/hecras_tier2_20261018/tier0`: 6,939.5 ac, 9.38 ft, 15.55 ft/s. Fit index 0.998 at ≥0.1 ft and 0.999 at any depth (QA map). Depth bias -0.00 ft.
- DWR-3161 against `.../dwr3161_tier0`: 4,841.7 ac, 11.40 ft, 19.36 ft/s. Fit index 0.999.

**QA notes:**
- **DWR-2801 max depth (10.13 ft) is at the burned culvert NDDOT 09-118-21.1**, at about (-101220, 2662420), about 45 m from the culvert line and 6.5 km downstream. That cell had 5.29 ft with burn off. Burn off, the maximum (9.38 ft) is at the inflow point.
  - The +0.75 ft "rise" is depth over ground that was lowered by the culvert cut. It isn't a deeper flood at the dam.
  - Over the shared area, the depth difference is ~0 ft (bias -0.00, p90 0.003 ft).
- **Max velocities are single shallow cells, not representative.**
  - DWR-2801: both 12.71 ft/s (burn on) and 15.55 ft/s (burn off) are at the same cell, (-103860, 2666020), in 0.34 ft of water. That is right at the burned culvert NDDOT 09-117-18.1 (-103744, 2665971) and 2.5 km from the inflow. The culvert opening reduced the overtopping jet there. The 99th-percentile velocity is 4.68 vs 4.75 ft/s.
  - DWR-3161: 19.36 ft/s is at (-493980, 2796180), in 0.15 ft of water, 5.5 km from the inflow. The 99th percentile is 4.48 ft/s.
  - Report the p99 velocity, or the velocity at receptors, rather than the maximum.
- **DWR-3161 vs the 10-15 burn-on run: no valid comparison (corrected 10-19).**
  - ~~In `runs/r7pr30`, the inflow was at (-490029, 2792468), 18.1 ft below the crest.~~ **Invalid.** The 10-15 code (Runner 3.10.12/3.10.14) moved the crest 397 m onto a hill. That inflow point's ground is 1916.3 ft, 72 ft **above** the 1844.44 ft top of dam, so "18.1 ft below the crest" was measured from the hill (root cause in #84). The 10-15 DWR-3161 figures (4,870.9 ac, 11.74 ft, the -1.42 ft burn effect) aren't a baseline for anything.
  - On 8b0601c, the dam point is taken as the crest. The inflow was at (-489749, 2792668), only 4.0 ft below the top of dam and 40 m **south** of the dam point, on the pool side, while the downstream trace runs north.
  - HEC-RAS TIER 2 rejected this inflow point too (`hecras_tier2_20261018/status` at 05:07Z).
  - Fixed by #84 and superseded by #93; see "DWR-3161: inflow fix (#84) and flagged structure (#93)" below. The 10-18 DWR-3161 row above (High) is kept as a record of the run, but it isn't used.
- **DWR-3161 extent:** 4,139 of 4,842 ac (85%) is under 1 ft deep, as a uniform sheet over a featureless flat NW of the dam. That is probably the Sanish Bay / Lake Sakakawea water surface in the LiDAR (not checked against NHD). (10-19: #93 confirms the lake is on the downstream, north side.) The "any depth" area is likely overstated. Use ≥1 ft (703 ac), or mask the mapped water body.
- **DWR-2801 extent:** about 1,180 ac is wet at under 0.1 ft, with scattered isolated patches in the SE lowland (potholes). The east edge reached 0.73 ft, which is under the edge tolerance (`edges_over_tolerance` = []).

## HEC-RAS TIER 2 vs TIER 0 and ANUGA: Absaraka DWR-2801 (10-18)

Source: `Absaraka_compare/hecras_tier2_20261018/` (`progress.md`, `compare_tier2_8b0601c.json`). TIER 2 ran on 8b0601c (burn off), and `tier2_8b0601c` is identical to `tier2_manual`.

> **Hazard figures superseded (2026-10-20):** the Class column came from Hazard 2.18.12–2.18.34 batch runs. For current hazard numbers, see "Hazard re-baseline on 2.18.44 (2026-10-20)" below.

| Run | Area any / ≥0.1 / ≥1 ft (ac) | Max depth (ft) | Max velocity (ft/s) | Median arrival (h) | Class |
|---|---|---|---|---|---|
| HEC-RAS TIER 2 (8b0601c) | 8,177.0 / 7,594.2 / 3,023.4 | 12.22 | 6.09 | 3.48 | High |
| LISFLOOD TIER 0, burn off (10-18) | 6,939.5 / 5,760.5 / 1,802.9 | 9.38 | 15.55 | 2.66 | High |
| ~~ANUGA, first run (`anuga_structures_20261015`, 10-15 code)~~ **UNRELIABLE, do not cite** (1.51x volume gain through transmissive edges, see below) | ~~5,905.2~~ | ~~13.28~~ | ~~13.38~~ | — | ~~High~~ |

- HEC-RAS is **+38.5% area vs ANUGA** (fails the area check; *this ANUGA figure is from the unreliable run below, so the ANUGA comparison is void; compare with the 10-19 refined run instead*), +17.8% vs TIER 0 at any depth, and +31.8% at ≥0.1 ft. Against TIER 0: F = 0.714, hit rate 0.966, false-alarm ratio 0.267.
- **The water surface agrees but depth doesn't.** The WSE bias is -0.10 ft (p90 0.53 ft), while the depth bias is +0.61 ft (ratio 1.54). The difference is mostly in the ground surface each model subtracts. HEC-RAS uses the 1 m subgrid terrain, and its results were then mapped onto the 40 m LISFLOOD grid by `manual_results.py`. That counts fine-terrain lows as wet and deepens depths. **Check:** recompute HEC-RAS depth as WSE minus the same 40 m average-resampled DEM before comparing areas.
- **UNRELIABLE / do not cite: `anuga_structures_20261015` (flagged 2026-10-21).** SWE's edge audit (`/workspace/qa_fixes_20261021/anuga_edge_audit.md`) found that the final pass (pass 2, 1,000 m buffer, 158,168 triangles) ends with **3,010,872 m³ in the domain for 1,989,256 m³ injected, a 1.51x volume gain**, with **up to 8.58 ft of water at the mesh edge**. Before PR #143 (Runner 3.10.55), every outer ANUGA edge was `Transmissive_boundary`, which lets water *in* wherever the water beside the edge moves inward; this run made about 1,021,600 m³ (828 ac-ft) of water that way. So its extent, depths and velocities are not a lower bound, they are wrong near the edge, and every product made from them (its Hazard sheets on 2.18.12, 2.18.44 and 2.18.45, and the #133/#134 re-score case `DWR-2801_anuga_structures`) is unreliable too. (Checked against `dams/DWR-2801/_breach_model/run_report.json` `anuga_runs[1].stats`: `volume_in_domain_m3` 3,010,872, `injected_m3` 1,989,256, `max_edge_depth_ft` 8.58.) **Replacement:** a rerun of this case on #143 (outflow-only edges), then a Hazard re-score after #133/#134 merge. If the structures case isn't rerun (SWE's audit recommends retiring it, because it is 10-15 code with guessed culverts), the 10-19 refined 72 h run is the Absaraka ANUGA reference.
- **ANUGA (first run) is truncated, and gained water at the edge.** Its pass 2 hit the mesh edge with 8.58 ft of water ("extent limited by LISFLOOD domain"). This was earlier read as making 5,905 ac a lower bound; the audit above shows the edge also let water in, so it is not a usable bound either (the 20x20 gmsh run below replaces it). It also ran on 10-15 code with 7 guessed culverts and the NBI bridges as structures.
- **Other differences to check:**
  - Simulation length: HEC-RAS latest arrival is 39.5 h vs 28.4 h, so a longer run spreads further.
  - Roughness (Manning's n in the .p01/.u01 vs LISFLOOD).
  - Mesh: 65,739 cells, with Min Courant manually set to 0.45.
  - Accuracy: HEC-RAS max cell WSE error is 2.27 ft and the volume error is 0.17%.
  - Both runs used the same inflow point and hydrograph (25,801 cfs).
  - Compare areas at the same depth threshold. ≥1 ft gives 3,023 vs 1,803 ac (+68%), so the gap isn't just shallow fringe.

## DWR-3161: inflow fix (#84) and flagged structure (#93), 10-18 to 10-19

**#84 (merged 10-18 12:11Z, Runner 3.10.18): the inflow point now stays on the downstream side.** Placement only, checked on the real DEM; no model was run.
- The new inflow is (-489849.0, 2792927.7), **242 m north** of the dam point, with ground at **1,839.45 ft**, 5.0 ft below the 1,844.44 ft top of dam. The trace runs north and never comes back within 282 m of the dam.
- The dam point was never wrong. DWR's dam line and the NID point sit on the south shoulder of the ND-23 (39TH ST NW) fill, so the dam and the highway share one embankment.
- The Runner now writes `inflow_point.side_check` into `run_report.json`. A trace that runs back over the dam point, an inflow behind the dam, or an inflow on the upstream side of the crest gives a **"CHECK THE DAM POINT"** warning at the top of the warnings. A road within 30 m of the dam point gives a road-fill warning (`dam_point_checks`) unless the DWR dam line (`DAM_LINES`) was given.
- #76 (merged 10-18 12:09Z) is the HEC-RAS side of the same problem: HEC-RAS won't quietly use or walk an inflow point that is on the wrong side. With #84's point, HEC-RAS's `auto` mode falls back to a breach model, and the 3.10.17 site checks then stop that model at DWR-3161 (4 problems).

**#93 (merged 10-19 05:23Z, main d217ec2; Runner 3.10.23, Hazard 2.18.38, Screening 0.17.26): DWR-3161 is flagged as a road fill over backwater, hazard Low.**
- The record check (`docs/Flagged_structures.md`, `docs/evidence/DWR-3161/`) found that the "dam" is the 1995 ND-23 highway fill with a twin 10 x 9 ft box culvert (NBI 0023048401, 29 m from the dam point). The pool is the creek valley south of the road. Lake Sakakawea (Sanish Bay) is the downstream side, to the north. Emptying the full 2,861 ac-ft into the lake would raise it by about 0.01 ft.
- The hazard of record is **Low (DWR record)**. The High from the 10-18 re-baseline is a model artifact and isn't used. Breach analysis is "not applicable".
- The Runner refuses breach runs of DWR-3161 unless **`ALLOW_FLAGGED_STRUCTURE=1`** (or the "Run a flagged structure anyway" checkbox, or `--allow-flagged-structure` on the CLI). Batch runs skip it with Status `flagged`. See USER_GUIDE.md.
- **DWR-3161 is on hold** until DWR answers the record questions in #93 (datum, road crest, normal pool, max pool, stoplogs, and whether a breach analysis is wanted at all).

## ANUGA gmsh 20x20 mi / 48 h: Absaraka DWR-2801 (10-18 run, QA 10-19)

Source: `Absaraka_compare/anuga_gmsh_20x20_48h_20261018/` (`compare_stats.json`, `dams/DWR-2801/_breach_model/run_report.json`, `outputs/Hazard_Classification_Summary.csv`). QA: `Absaraka_compare/qa_review_anuga_20261019/QA_FINDINGS.md` (read-only review, Docs & QA). Code: Runner 3.10.14 with the gmsh mesher (#71), 40 m DEM, 7 guessed culverts plus the NBI bridges as structures.

| Run | Area any / ≥0.1 / ≥1 ft (ac) | Max depth (ft) | P99 / max velocity (ft/s) | Arrival first / median (h) | Triangles | Class |
|---|---|---|---|---|---|---|
| ANUGA gmsh 20x20 / 48 h | 15,188 / 11,944 / 2,416 | 11.26 | 3.42 / 9.78 | 0.10 / 3.56 | 214,240 | High |

- **Class High** (`Hazard_Classification_Summary.csv`): 22 inundated BNSF KO rail stretches at **22 trains/day** (≥10/day, ND 5.2.1.3; FRA crossings 980805Y, 071108D, 071105H). The stretches 2.5 km below the dam are wet in all three models (ANUGA 1.7-3.6 ft, re-baseline 0.5-4.3 ft, HEC-RAS 1.4-4.9 ft). Also 11 overtopped roads with AADT > 2,000 in Casselton. (`QA_FINDINGS.md` says 15 trains/day; that is wrong, the summary CSV is authoritative.)
  - **Train-count provenance** (FRA Highway-Rail Crossing Inventory, Form 71, checked 2026-10-20; current records: [FRA crossing inventory (current, data.transportation.gov)](https://data.transportation.gov/resource/m2f8-22s6.json?$where=crossingid%3D%27071105H%27)):

    | Crossing | Location | Day / night trains | Count year | Reported | Notes |
    |---|---|---|---|---|---|
    | [071105H](https://safetydata.fra.dot.gov/OfficeofSafety/PublicSite/Crossing/Crossing.aspx?phasetype=C&rpttype=I&txtcrossingnum=071105H) | 6th Ave, MP 27.782 | 11 / 11 = 22 | 2023 | BNSF 12/18/2024 | Current record revised 05/13/2025 by FRA (Quiet Zone Update, counts carried over). Earlier 15/15 (count year 2019, 2019 report); 26/26 (2004-2019). |
    | [071108D](https://safetydata.fra.dot.gov/OfficeofSafety/PublicSite/Crossing/Crossing.aspx?phasetype=C&rpttype=I&txtcrossingnum=071108D) | 3rd Ave, MP 28.003 | 11 / 11 = 22 | 2023 | BNSF 12/18/2024 | Current record 05/13/2025 FRA quiet zone update. Earlier 15/15. |
    | [980805Y](https://safetydata.fra.dot.gov/OfficeofSafety/PublicSite/Crossing/Crossing.aspx?phasetype=C&rpttype=I&txtcrossingnum=980805Y) | 2nd St N, MP 28.257 | 0 / 0 | 2023 | BNSF 01/16/2025 (revised) | Less than one movement/day (1 train/week). |
    | [102944Y](https://safetydata.fra.dot.gov/OfficeofSafety/PublicSite/Crossing/Crossing.aspx?phasetype=C&rpttype=I&txtcrossingnum=102944Y), [102946M](https://safetydata.fra.dot.gov/OfficeofSafety/PublicSite/Crossing/Crossing.aspx?phasetype=C&rpttype=I&txtcrossingnum=102946M), [102947U](https://safetydata.fra.dot.gov/OfficeofSafety/PublicSite/Crossing/Crossing.aspx?phasetype=C&rpttype=I&txtcrossingnum=102947U) | other KO | 8 / 7 = 15 | 2023 | BNSF 01/14/2025 | |
    | [071099G](https://safetydata.fra.dot.gov/OfficeofSafety/PublicSite/Crossing/Crossing.aspx?phasetype=C&rpttype=I&txtcrossingnum=071099G) | other KO | 11 / 11 = 22 | 2023 | BNSF 12/18/2024 | |
    | [103787L](https://safetydata.fra.dot.gov/OfficeofSafety/PublicSite/Crossing/Crossing.aspx?phasetype=C&rpttype=I&txtcrossingnum=103787L) | other KO | 15 / 15 = 30 | 2023 | BNSF 01/14/2025 | |
    | [071100Y](https://safetydata.fra.dot.gov/OfficeofSafety/PublicSite/Crossing/Crossing.aspx?phasetype=C&rpttype=I&txtcrossingnum=071100Y) | other KO | blank (FRA current); 0 / 0 (pack) | | State report 07/27/2022 | Counts blank in FRA's current record. |

    The pack copy (NTAD Railroad Grade Crossings layer, downloaded 2026-10-14) has no revision-date or count-year field. All flooded KO stretches remain ≥ 10 trains/day, so High (ND 5.2.1.3) is unchanged.
- **Max depth 11.26 ft is a one-cell DEM trench in Casselton**, 16 km downstream. Near the dam, the max is **9.8 ft**. The same-run LISFLOOD has 11.36 ft at the same spot.
- **Use ≥0.1 ft for reporting.** The "any depth" figure counts a 1 mm film: 3,244 ac of it is under 0.1 ft.
- **Edge and time:** not edge-capped (0.42 ft at the mesh edge). It is **time-capped at 48 h**: 102 ac of the ≥1 ft area arrives after 40 h, and the front is still moving east.
- **Mass balance:** 1,612.7 ac-ft in, 1,606.6 ac-ft in the domain at 48 h; the 0.38% difference left through the open boundary.
- **Transmissive-edge audit (2026-10-21): not affected.** The final pass ends at 0.996x the injected volume with 0.42 ft at the edge (`anuga_edge_audit.md`). Its superseded pass 1 (0.84x, 2.33 ft at the edge) was never used. The 10-19 refined 72 h run is not affected either (1.0001x, 0.00 ft at the edge).

**Agreement: the headline is F 0.70 at ≥1 ft against the in-run LISFLOOD** (same 20x20 domain, 48 h, DEM and inflow; mean depth bias -0.003 ft).
- The **0.63** (LISFLOOD re-baseline) and **0.45** (HEC-RAS TIER 2) figures are artifacts of the comparison. Those rasters cover only 10 x 9 mi and sit half a cell (20 m) off ANUGA's grid, so 21% of ANUGA's ≥1 ft area could never match. Inside their grid, F is 0.73 and 0.60 (0.84 and 0.83 at ≥0.1 ft). Don't quote 0.63 or 0.45 as model disagreement.

**Flags:**
- **East pond, unconfirmed.** 107 ac at ≥1 ft, 3.17 ft max (the connected ≥1 ft component around the pond, `qa2.json`; WSE 912.8-913.2 ft), around EPSG:5070 (-84,739, 2,656,831), 23.7 km ESE of the dam. It's breach water held behind the BNSF KO grade (crest 910.4-915.3 ft), where no rail culvert is modelled and the triangles are coarse (median 4,323 m²). 1 ft first arrives after 35 h. The same-run LISFLOOD is dry there. The refined run's compare script uses a different measure, everything ≥1 ft within 1.5 km of the pond centre (`east_pond_1500m`), which gives **137.7 ac / 3.4 ft** for this 48 h run because it picks up neighbouring ponded patches. Compare like with like.
- **Casselton consequences are shallow and late.** 162 habitable structures inundated (Hazard summary, ND 5.2.2; *superseded: 152 on Hazard 2.18.44, see the 2026-10-20 re-baseline*) and 11 roads with AADT > 2,000, but the median structure depth is 0.23 ft (50 structures at ≥1 ft) and the water arrives after about 18-28 h. Same-run LISFLOOD corroborates the extent (446 ac ≥0.1 ft there). Don't mix the 162 with `run_report.json` `receptors_flooded` (21 structures, 8.2 km of road, 0.1 km of rail): that is the Runner's own receptor count at the arrival depth, from a different structure layer and threshold.

**Refined rerun in progress:** `Absaraka_compare/anuga_gmsh_refined_72h_20261019/`, started 10-19 05:18Z by Grok Bot; 59 % at 10-20 03:24Z (sim t = 153,600 s of 259,200 s).
- Code: main a71e9e7 (Runner 3.10.21) with in-process shims (`run_anuga.py`). It does **not** include #102/#104 (Runner 3.10.30/3.10.31 ANUGA mesh and bed changes); the 10 m ground comes from the run's own `ANUGA_ELEV_CELL_M=10` shim.
- Mesh: gmsh, **621,334 triangles** (48 h run: 214,240), smallest **44.98 m² (~45 m²)**, min angle 30.64°, gate 40 m² (`GMSH_MIN_AREA_TOL=0.40`). Corridor target 230 m² (≤500 m²) along the Casselton-to-pond corridor and the BNSF grade; embankment lines inside the corridor only.
- **ANUGA_ELEV_CELL_M=10:** ANUGA ground from the LiDAR at 10 m, not the 40 m model DEM. LISFLOOD, the output grids and the culvert inverts stay at 40 m.
- **72 h** (was 48 h). Box 8 km wider east (-112,800..-72,600 × 2,648,300..2,680,500), 2,000 m buffer.
- **10 BNSF KO openings: KO-01, KO-02, KO-03, KO-05, KO-06, KO-07, KO-08, KO-09, KO-10, KO-11** (no KO-04: NHD crossing only, no second source). Culverts KO-01/02/05/06/07/10 have assumed sizes (KO-06's existence is unconfirmed; KO-07's location is confirmed by OSM). KO-03/08/09/11 are bridge DEM cuts; KO-08 (Maple River) uses the Cass Co FIS low chord 907.3 ft with no pressure flow. KO-10 and KO-11 are outside the ANUGA seed ring.
- This run changes duration, box, mesh, structures and ground resolution at once, so a change at the pond or Casselton can't be credited to the rail openings alone. The KO-06/07 closed sensitivity (`..._ko0607closed`, prepared, not run) isolates those two culverts.
- Review: `qa_review_anuga_20261019/REFINED_RUN_CHECKLIST.md`; results go into `REFINED_RUN_RESULTS_TEMPLATE.md` in the same folder. Until it's reviewed, report the 48 h run against the in-run LISFLOOD (F 0.70).

## Hazard re-baseline on 2.18.44 (2026-10-20)

**What was run.** Grok Bot ran `ndhazard:batch` (DamSafety Hazard **2.18.44**, DWR_Plugins main **0a8344b**; `DOWNLOADS=true REPORT=false EAP=false WORKERS=1`, no solver) on **copies** of 65 saved results: 23 Absaraka DWR-2801 results (Absaraka_compare and rebaseline_20261018) and the 42 NickReview dams. Result: **65 classified, 0 failed** (`progress.log`, 20:34Z–21:43Z). **DWR-3161 was skipped** everywhere (flagged, #93), as was one HEC-RAS preview source folder that isn't a dam result. The originals weren't modified. No model was rerun: same depth, velocity and arrival rasters.

Sources: `/workspace/hazard_rebaseline_20261020/` (`SUMMARY.md`, `changes.json`, `progress.log`, `jobs.json`) and the explanation note `/workspace/hazard_diff_2801_20261020/NOTE.md` (with `structure_changes.csv`). Full per-result table: [results/hazard_rebaseline_20261020.csv](results/hazard_rebaseline_20261020.csv). The class comes from each copy's `outputs/Hazard_Classification_Summary.txt` / `.csv`.

**Why.** PR #94 (Hazard 2.18.39) changed hazard results, and it exposed a bug in the older numbers:
- **Every saved DamSafety Hazard *batch* result from 2.18.0 to 2.18.34 has NaN outline areas and 10 ft road and rail stretches.** Each stretch's length came out NaN, and `max(10, NaN)` gave the 10 ft sampling floor. So the motorist part of lives in jeopardy (LIJ) was about 0, and no NSI or 911 point could snap onto a building outline (NaN ≥ 400 ft² is False). From 2.18.39, lengths and areas are real. The fix is attributed to H5 (`transformguard`, f862645) by elimination; the NaN couldn't be reproduced outside a batch run.
- **M3:** a building that only NSI calls a home is now *Unverified* (0 persons) when the parcel's 911 address point is on another building. This can lower the class.
- **H4:** `collapse_dwellings` was removed, so buildings that share an address keep their persons. Population at risk and cut-off counts can go up.
- **Old batch numbers (2.18.0–2.18.34, plus the 2.18.37 in-run hazard of the refined 72 h run) are not comparable with 2.18.39 or later.** Compare only like with like.

**DWR-2801 (rebaseline_20261018 copy; same rasters, SHA-256 0ad6429d / 96400315 / 7fe484a9): ND High / TM 11 Significant, unchanged.** These are the same numbers as the 2.18.39 re-run in NOTE.md.

| Metric | 10-18 (2.18.34) | 10-20 (2.18.44) | Cause (NOTE.md) |
|---|---|---|---|
| Lives in jeopardy | 0.0 | 0.6 | Stretch lengths (H5). Before, all 75 overtopped roads and 4 rail stretches were 10 ft; now they have real lengths up to 5,357 ft. Motorists: High 0.56, mostly 148th Ave SE (AADT 174, 5,357 ft): 0.25. Structure part 0 in both. Rescaling the 10-18 motorists by the measured lengths gives exactly 0.562 / 0.016. |
| Habitable structures inundated | 5 (12 persons) | 3 (6 persons) | M3: #258/#262 (15362 33rd St SE) and #585 (14840 30th St SE) are now Unverified. H4: at 14751 30th St SE the persons move from #471 (Unverified) to the 911 building #577. Residential damage $137k → $2.5k. |
| Dry habitable structures cut off | 8 (22 persons) | 11 (30 persons) | H4: #226, #230, #260, #266 and #602 keep their persons (+14). M3 (#720) and H5 areas + M3 (#754): −6. |

- **The downloads made no difference at DWR-2801.** NSI, address points and NG911 roads have the same features (only OBJECTIDs and order differ), and the FEMA outlines are the same reused file. An inventory-only check with the new code gives the same result from the 10-18 and 10-20 downloads. That check was done for DWR-2801 only; the other dams used fresh downloads too (`DOWNLOADS=true`) and weren't checked.
- The class still rests on the BNSF KO rail stretches (≥10 trains/day, ND 5.2.1.3).

**Summary of all 65 results.**
- 59 results had a stored summary to compare with: 44 on Hazard 2.18.0, 3 on 2.18.11, 2 on 2.18.12, 5 on 2.18.34, 1 on 2.18.37 (the refined 72 h in-run hazard) and 4 on nd_hazard 2.30.1.
- The other 6 had no stored summary, so they have new numbers only.
- Of the 59:
  - **8 changed class** (table below).
  - LIJ changed in 42 (up in 34).
  - Habitable structures inundated changed in 20 (down in 18).
  - Dry structures cut off changed in 33 (down in 27).
  - 14 are unchanged on every metric.

| Set | Results | Class changes | Notes |
|---|---|---|---|
| Absaraka_compare (DWR-2801) | 22 (6 new-only) | 2 (TM 11) | ND High in every result that has a stored summary. The 3 `screen/7_simulations` copies (new-only) are ND Low / TM 11 Significant. |
| rebaseline_20261018 (DWR-2801) | 1 | 0 | See the DWR-2801 table above. |
| NickReview | 42 | 6 (2 ND, 5 TM 11; DWR-8278 both) | |

**Class changes (ND or TM 11).** The driver column comes from each copy's `outputs/QA/Changes_Since_Last_Run.csv` and `outputs/Classification/Habitable_Structures.csv`, compared with the original. "Consistent with M3" means the outputs show the pattern M3 produces: an NSI-only home becomes Unverified with 0 persons, while the address's 911 point is on another building. The outputs don't name the rule for each structure, though; only DWR-2801 was traced to the code (NOTE.md).

| Result | ND | TM 11 (LIJ) | Driver shown in the outputs |
|---|---|---|---|
| NickReview DWR-4560 | **High → Low** | Significant → Significant (3.0 → 0.0) | The only counted structure, #258 (8007 157th Ave SW, NSI AGR1 + RES1, Judgment zone, 3 persons), is now Unverified with 0 persons. The address's 911 point is on #211, which is dry. Consistent with M3. Inundated 1 → 0. |
| NickReview DWR-8278 | **High → Low** | **High → Significant** (6.0 → 0.0) | Judgment #191 (9250 56th Ave SW, 911 + NSI) is now an NSI-only Unverified point (#201). High-zone NSI-only #192 (RES1) moved onto outline #68 and is Unverified. Outline snapping needs the real areas (H5), so this is H5 + M3 by pattern. **To review:** the per-structure cause isn't confirmed in code. |
| NickReview DWR-10633 | High | **High → Significant** (6.0 → 3.7) | High-zone #391 and Judgment #383 (13205 12th St SE, NSI-only RES1) are now Unverified with 0 persons. The 911 point is on #430 (Low zone). Consistent with M3. Judgment #361 (3 persons) remains. Motorists 0 → 0.6 (lengths). ND High still rests on BNSF KO rail (16 stretches). |
| NickReview DWR-2635 | High | **Significant → High** (3.1 → 7.3) | Motorists 0.0 → 4.3 (High 0.5, Judgment 3.8). The old run had all 167 road stretches at 10 ft, the new one has real lengths (H5). The structure part is unchanged (Judgment #2154, 3 persons). |
| NickReview DWR-2666 | High | **High → Significant** (6.0 → 3.2) | Judgment #472 (12979 95th St NE, NSI-only) is now Unverified with 0 persons. The 911 point is on #294 (dry). Consistent with M3. Judgment #729 (3 persons) remains. Motorists +0.2. |
| NickReview DWR-2809 | High | **High → Significant** (9.0 → 3.5) | Judgment #731 and #748 (5487 County Road 12B, NSI-only) and #1122 (NSI point) are now Unverified with 0 persons. High-zone #778 (3 persons) remains. Motorists +0.5. Likely M3, but whether a 911 point sits on another building there wasn't checked: **to review**. |
| Absaraka_compare/gui_ds (2801) | High | **Low → Significant** (0.0 → 0.2) | Motorists only: the 12 High / Judgment road stretches had no AADT in the old run (10-13, 2.18.0 GUI). They now get ND_county_roads AADT (10–337) from the 2026-10-14 offline pack. This is a data-input difference, not the length bug (the old run already had real lengths). The structure part is 0 in both. |
| Absaraka_compare/hecras_tier2_20261018/tier2_ccc5d38 (DWR-2801) | High | **Significant → High** (0.0 → 7.5) | Two structures now count in the High zone. #476 (14853 30th St SE) was an outline-only Unverified house in the Judgment zone (old area NaN); it now has the NSI RES2 point snapped on (H5 areas) and is a mobile home in the High zone at 5.9 ft. #733 is an NSI-only RES1 point, Yes, 3 persons, 8.2 ft, with no counterpart in the old inventory. Motorists 1.4. **To review:** #733's appearance, and whether H4 or M3 should have touched it. |

Other notes:
- **`anuga_structures_20261015`: UNRELIABLE / do not cite (flagged 2026-10-21).** Its 2.18.44 result (ND High / TM 11 Significant, LIJ 0.9, 3 inundated, 9 cut off) re-classifies an ANUGA run that gained 1.51x volume through the transmissive mesh edges (up to 8.58 ft at the edge; see the HEC-RAS TIER 2 section and `/workspace/qa_fixes_20261021/anuga_edge_audit.md`). The TM 11 Significant here is no more trustworthy than the 2.18.45 High. Replace it with a rerun on #143, re-scored after #133/#134. `anuga_structures_20x20_48h_20261015` is not affected: its pass 2 was stopped and its dam-folder rasters and Hazard sheet are LISFLOOD-only.
- **The other 4 HEC-RAS tier2 copies keep their class.** `tier2_8b0601c` and `tier2_manual`: High / High, LIJ 9.0 → 7.5. `tier0`: High / Significant, LIJ 0.0 → 0.6, with the same numbers as rebaseline_20261018. `tier2`: new-only.
- **The ANUGA 48 h run now has 152 inundated, not 162** (`anuga_gmsh_20x20_48h_20261018`, was 2.18.12). LIJ 0.0 → 0.6 and cut-off 765 → 695. Still High (22 BNSF KO stretches at 22 trains/day, 11 roads with AADT > 2,000).
- **The refined 72 h run's corrected hazard is High / Significant** (`anuga_gmsh_refined_72h_20261019`, the in-run 2.18.37 was provisional). LIJ 0.0 → 1.2, inundated 40 → 34, cut-off 815 → 800 (persons 2,881 → 3,831). The summary flags it "incomplete: flood cut off (duration cap)". The run itself is reviewed separately with `REFINED_RUN_CHECKLIST.md`.
- **The nd_hazard 2.30.1 results** (`nd`, `gui_nd`, `nd_vrt`, `nd_vrt_contaminated`) were made by the old helper plugin. The comparison is across plugins. The class and LIJ are unchanged; `nd` cut-off went 445 → 448.
- **Three results changed structure counts without any class or LIJ change.** `SUMMARY.md`'s "Changed" column only flags class and LIJ, so it shows them as "-": NickReview DWR-2827 (cut-off 6 → 1), DWR-2899 (inundated 3 → 0, cut-off 2 → 1) and Absaraka `nd` (cut-off 445 → 448).

**Caveat: main has moved on.** Main is now Hazard **2.18.45** (#113, merged 20:45Z, after this batch started at 20:34Z). Its **H1** change goes back to the conservative default: a 911 address point with no building outline nearby and no NSI record counts as habitable again. These 2.18.44 numbers don't include H1, so H1-type points (for example, 911-only points listed as "ND site address with no building outline or NSI structure - unverified") may count again on 2.18.45. Before the numbers are adopted, decide whether to repeat the batch on 2.18.45. *Done: see "Hazard re-baseline on 2.18.45 (2026-10-20/21)" below.*

**Output folders** (copies next to the originals, suffix `_hazard_2.18.44_20261020`):
- `/home/box/DamSafety/Dams/Absaraka_compare/<run>_hazard_2.18.44_20261020/` for anuga_gmsh_refined_72h_20261019, anuga_gmsh_20x20_48h_20261018, anuga_structures_20261015, anuga_structures_20x20_48h_20261015, ds, gui_ds, gui_nd, hecras_tier2_20261018 (tier0, tier2, tier2_8b0601c, tier2_ccc5d38, tier2_manual), nd, nd_vrt, nd_vrt_contaminated, rerun_20261014, rerun_pr11_20261014 and rerun_quiet_20261015_0446
- `/home/box/DamSafety/Dams/rebaseline_20261018_hazard_2.18.44_20261020/`
- `/home/box/DamSafety/Dams/NickReview_hazard_2.18.44_20261020/`

The exact folder for each result is in the CSV (`new_output_folder`).

**QA (Docs & QA, read-only).** I re-parsed all 65 old and new `Hazard_Classification_Summary.txt` files with an independent script, and they match every class, LIJ, inundated and cut-off figure in `SUMMARY.md`. All 65 new summaries are DamSafety Hazard v2.18.44, written between 20:35Z and 21:43Z. I read DWR-2801 (rebaseline_20261018), DWR-4560, DWR-10633 and DWR-2635 in full. The 8 class-change entries of `changes.json` also match the outputs.

## Hazard re-baseline on 2.18.45 (2026-10-20/21)

**What was run.** Grok Bot repeated the same 65-result batch on DamSafety Hazard **2.18.45** (DWR_Plugins main **5b4ed05**, which adds #113), with the same settings as the 2.18.44 batch (`ndhazard:batch`, `DOWNLOADS=true REPORT=false EAP=false WORKERS=1`, no solver). It ran from a scratch QGIS profile (`/workspace/qgis_profiles/hazard_2_18_45`) on fresh **copies** of the original results, 23:31Z Oct 20 to 00:37Z Oct 21. **65 classified, 0 failed; DWR-3161 skipped.** The originals and the `_hazard_2.18.44_20261020` copies weren't modified, and no model was rerun. The rasters are the same.

Sources: `/workspace/hazard_rebaseline_2.18.45_20261020/` (`SUMMARY.md`, `changes.json`, `progress.log`, `jobs.json`). QA: `/workspace/rebaseline_2.18.45_qa_20261020/` (`NOTE.md`, `h1_restored_points.csv`, `Absaraka_anuga_structures_H1_QA_map.png`). Per-result table (2.18.44 vs 2.18.45, with QA notes): [results/hazard_rebaseline_2.18.45_20261020.csv](results/hazard_rebaseline_2.18.45_20261020.csv). Output folders: the `_hazard_2.18.45_20261020` siblings of the 2.18.44 folders listed above. The exact folder for each result is in the CSV (`output_folder_2_18_45`).

**What changed, and why: #113 / H1 only.** H1 makes a 911 address point count as habitable again (3 persons) when it has no building outline within the snap distance and no NSI record. This was the default before 2.18.39; in 2.18.44 such points were *Unverified* (0 persons). Nothing else changed between the two batches.
- **Every one of the 351 extra inundated structures across the 65 results is an H1-restored 911 point.** That is 106 distinct points, and the count matches exactly in every result.
- The 160 extra cut-off structures come from the same points.
- No ND class changed.

| Result | ND | TM 11 (LIJ) 2.18.44 → 2.18.45 | Inundated | QA verdict |
|---|---|---|---|---|
| Absaraka_compare/anuga_structures_20261015 (DWR-2801) | High = | **Significant → High** (0.9 → 6.9) | 2 → 5 | **UNRELIABLE / do not cite either class (flagged 2026-10-21).** The model run itself gained 1.51x volume through its transmissive mesh edges (up to 8.58 ft at the edge, `anuga_edge_audit.md`), and the High rests on two 911 points in that edge-ponded water. Replace with a rerun on #143, re-scored after #133/#134. Earlier QA, still valid for the points: **not plausible as High.** #721 (3550 153rd Ave SE, 8.17 ft, High zone) is open cropland on NAIP. #727 (3520 153rd Ave SE, 5.56 ft, Judgment zone, counted under 5.3(f)) is a field edge, and its 911 NOTES say "added April 2024, WBI Energy is building a natural gas transmission line station". #709 (3485 152nd Ave SE, 0.31 ft, Low zone) is a tower pad. All three are 985–1,160 ft from any FEMA outline and more than 1,000 ft from any NSI point. #721 and #727 also sit in 5–9 ft of water ponded against the SE mesh edge: this 10-15 run's pass 2 hit the mesh edge at 8.58 ft (`progress.md`), and the audit shows that edge let water in (transmissive, not closed). |
| Absaraka hecras_tier2 tier2_8b0601c / tier2_ccc5d38 / tier2_manual | High = | High = (7.5 → 10.5) | 15 → 18 | **Double count: QA LIJ 7.5.** The +3 is 911 point #761 (3210 150th Ave SE, 7.19 ft, High zone). It sits on the farmstead's large shop building, which has no FEMA outline. The same address is already counted through NSI RES1-1SWB 103945889 (#733, 8.17 ft, High zone), 105 ft away, just beyond the snap distance. FEMA outline #273 also carries "3210 150TH AVENUE SOUTHEAST". This also explains the #733 "to review" note in the 2.18.44 section. |
| NickReview DWR-2645 (Pheasant Lake Dam) | High = | High = (9.1 → 15.1) | 16 → 23 | **Plausible but unverified.** The +6 is 26 E Lake Dr (4.53 ft) and 138 E Lake Dr (3.94 ft), both in the Judgment zone. They are lakeshore cabin and camper lots with no FEMA outline, so seasonal occupancy is possible. Of the other 5 added points, 4 are Low-zone E Lake Dr lots, and "0 83RD AVE SE" (address number 0, in trees by the river) isn't a dwelling. |
| NickReview DWR-4441 | High = | High = (46.4 → 49.4) | 62 → 72 | **The +3 is not a dwelling: QA LIJ 46.4.** 1255 Southport Loop (3.48 ft, Judgment zone) is a parcel-centroid point (`Placement=Parcel`) on the Southport marina docks. |
| Absaraka anuga_gmsh_refined_72h_20261019 | High = | Significant = (1.2) | **34 → 62** | **Upper bound, no class effect.** 26 of the 28 added points are platted lots of a new north-Casselton subdivision (4th Ave N, 5th Ave N, 8th St N) that has no FEMA or NSI records. On NAIP, about 7 have a house built or under construction; the others are vacant lots, which is arguably 5.3(b) imminent development. The other two are 3467 155th Ave SE (911 NOTES: a temporary address for a communications hut) and 502 Martins Ave. All are Low zone at 0.11–1.10 ft. |
| NickReview DWR-2635 | High = | High = (7.3) | 15 → 30 | **Mostly non-residential, no class effect.** The added points are Casselton commercial addresses (Industrial Blvd, Governors Dr suites A/B/C), plus a Dollar General, a Dairy Queen and a "new farm building" (all three named in the 911 NOTES). All are Low zone. |

**Sample check of the H1-restored points.** There are 106 distinct wet points, listed in `h1_restored_points.csv`.
- None is within 100 ft of a FEMA outline, and 70 are 300 ft or more from one.
- 6 have 911 NOTES naming a non-residential use: a store, a restaurant, a communications tower, a communications hut, a gas station and a farm building.
- 1 has address number 0, and 2 are parcel centroids.

14 points were checked on NAIP:
- **Not dwellings (8):** cropland, gas-station site, tower pad, communications hut, Dollar General site, communications tower, marina docks and riverside trees.
- **Plausible but unverified (5):** a house with no FEMA outline on 15th Ave N in Casselton, a new-subdivision lot, two lake lots and the 3210 150th Ave SE farmstead (a duplicate).

**H1 conservatively over-counts.** It picks up a few real dwellings that FEMA and NSI miss (new homes and cabins), but it also counts many non-dwelling 911 points as 3 persons each.

**Adopted baseline: both kept (2.18.44 not superseded).** QA found the H1 output physically implausible where it changes a class (anuga_structures), so both batches are kept and flagged:
- **Classes:** 64 of the 65 results have the same ND and TM 11 class on 2.18.44 and 2.18.45. For anuga_structures_20261015, the 2.18.45 High is not plausible, and since 2026-10-21 **neither class is citable**: the run gained 1.51x volume through its transmissive edges (see above). Don't quote it as a reference until it's rerun on #143 and re-scored after #133/#134.
- **LIJ:** 2.18.44 for the HEC-RAS tier2 variants (7.5) and DWR-4441 (46.4). The 2.18.45 values are double or non-dwelling counts. DWR-2645 is 9.1 verified, 15.1 if the lake lots are occupied.
- **Inundated and cut-off counts:** the 2.18.45 values are an upper bound that includes unverified 911-only points. The 2.18.44 values are a lower bound. Report both until the H1 points are reviewed. The current tool output is 2.18.45, so its classes need this note wherever they're quoted.

**DWR-8278 (Wells Dam): ND Low (screening), TM 11 Significant. Corrected 2026-10-21 after the footprint-offset study.** This replaces the earlier "contingent on 9250 56th Ave SW being unoccupied" wording. Details are in the latest section of the Docs & QA hand check, `/workspace/dwr8278_handcheck_20261020/NOTE.md`, with the map `DWR-8278_footprint_offsets_map.png`.
- **The FEMA outlines here are shifted, and it isn't our reprojection.**
  - The FEMA USA Structures outlines at these farmsteads come from Maxar scene `1030010045BF2F00` (2015-06-26). They sit about **14.7 m SW** of the real buildings on NAIP 2023.
  - The other sources line up within a few metres: Microsoft ML footprints 1.2 m, NSI 1.3 m, 911 points 0.4 m, OSM 5.3 m N.
  - Hazard's EPSG:5070 transform agrees with GDAL to within 0.2 m, and the raw FEMA download and its own LAT/LONG show the same shift. So the offset is in the source data.
- **With the outlines corrected, 9250 56th Ave SW is High.** The 2.18.45 run was redone with the scene's outlines moved back by (+8.8, +11.7) m (`run_2.18.45_femashift/`).
  - The single-wide at 9250 56th Ave SW then lies in the **mobile-home High zone (2.66 ft, 4.25 ft/s, 3 persons)**.
  - That gives **ND High / TM 11 Significant (LIJ 3)**.
  - The 9260 farmhouse stays dry, and the 9260 machine shed stays Unverified (M3).
- **The single-wide is gone, so Low fits current conditions.** On Esri Wayback / NAIP it is:
  - present 2017-09-09 and 2021-06-22;
  - **gone** in NAIP 2023-07-06 and in Vantor 2025-10-13.
- **But the run's "dry" result for 9250 is a geometry artifact.** The 911 point snapped onto a FEMA outline that is shifted into a dry cell. Don't cite it as the reason for Low. The 911 address (last updated 2021-08-23) and NSI 104080075 still list the home.
- **What doesn't change:**
  - 2.18.45 (H1) gives the same as 2.18.44: Low / Significant, LIJ 0.
  - The old High's double-counted 9260 machine shed (NSI RES1) is still correctly dropped.
  - The NID lists Low.
- **Open:** confirm with Grant County 911 or the owner whether the 9250 pad is vacant or will be reoccupied. If it's reoccupied, the dam is ND High.

**Footprint offsets near DWR-8278**, measured against NAIP 2023 roof centroids. Table: [results/dwr8278_footprint_offsets_20261021.csv](results/dwr8278_footprint_offsets_20261021.csv); per-building values are in `offsets/offsets_validated.csv`.

| Source | n | Mean shift | Mean dx / dy (m) | Median distance (m) | RMS after removing the mean (m) |
|---|---|---|---|---|---|
| FEMA USA Structures (scene 1030010045BF2F00) | 11 | **14.7 m SW** | -8.8 / -11.7 | 15.0 | 4.8 |
| OSM buildings | 16 | 5.3 m N | 0.0 / +5.3 | 5.6 | 3.6 |
| Microsoft Global ML footprints | 14 | 1.2 m NE | +0.9 / +0.7 | 1.8 | 2.1 |
| NSI 2022 points | 8 | 1.3 m NE | +1.0 / +0.8 | 1.7 | 1.8 |
| ND 911 address points | 3 | 0.4 m | +0.1 / -0.4 | 1.8 | 1.6 |

FEMA outlines from the other Maxar scenes in this study area are within about 2 m.

**Caveat for all Hazard results: FEMA outline offsets can flip results.** Hazard samples depth at the FEMA outline that a 911 or NSI point snaps onto. If a whole source scene is shifted 10–15 m, a structure can be read from the wrong 40 m cell, wet as dry or dry as wet, and the class can change, as at DWR-8278. Other dams haven't been checked for scene offsets. SWE has been asked for a fix with three parts:
- a per-scene offset check of FEMA outlines against NSI (`IMAGE_NAME` groups);
- Microsoft Global ML footprints in the offline pack as the geometry source, keeping the FEMA attributes;
- a review flag when a snap moves a structure into a cell with a different depth or zone.

**Also noted.**
- The 2.18.45 run fetched OSM lifelines live from Overpass (`OSM_lifelines_20261020_*.geojson`; for example, 1 dry substation in anuga_structures), whereas the 2.18.44 run used the pack. No lifeline was inundated in either run, so no number changes.
- DWR-8278 and DWR-4560 stay ND Low / TM 11 Significant, LIJ 0.

**Verification (Docs & QA).** I re-parsed all 65 old and new results independently, from `Hazard_Classification_Summary.csv` and `Classification/Habitable_Structures.csv` rather than the `.txt` that `summarize.py` reads.
- Every class, LIJ, inundated and cut-off figure matches Grok Bot's `SUMMARY.md`, and so do the 33 changed results.
- All 65 new summaries are v2.18.45.
- The inundated counts also equal the count of `Habitable=Yes` structures at 0.1 ft or more in every result.

## Run queue 2026-10-21 (main caaf850, Runner 3.10.47): QA by Docs & QA
Read-only QA; reports in `/workspace/run_queue_qa_20261021/<job>/REPORT.md` on the shared box (tracker `QA_TRACKER.md`). Queue: `/workspace/run_queue_20261021/STATUS.md`.

**TIER 0 re-baseline on caaf850: unchanged.** `/home/box/DamSafety/Dams/rebaseline_20261021/DWR-2801/`, same settings as 10-18 (culvert burn on, 2 NDDOT culverts). Depth, velocity, arrival and WSE rasters are identical cell for cell to the 10-18 re-baseline, so nothing merged from 8b0601c through #132 changed Absaraka's TIER 0 numbers.

| Dam | Code | Area any / ≥0.1 ft / ≥1 ft (ac) | Max depth (ft) | Max velocity (ft/s) | Arrival max (h) | Edges N/S/E/W (ft) | Class |
|---|---|---|---|---|---|---|---|
| Absaraka DWR-2801 | caaf850 (Runner 3.10.47) | 6,939.1 / 5,758.5 / 1,802.1 | 10.13 | 12.71 | 28.21 | 0.0 / 0.0 / 0.73 / 0.0 | High |

**HEC-RAS 6.6 comparison references (36.25 h, from the plan HDFs).** Not baselines; the 2D area is truncated downstream (about 70% of the volume leaves through the normal-depth line) and HEC-RAS routes the breach through its own storage area, so its peak is 72-74% of the plugin's.

| Package | Engine | Cells | Peak dam flow (cfs) | Area ≥0.1 / ≥1 ft (ac) | Max depth (ft) | Volume error |
|---|---|---|---|---|---|---|
| v2d (100 ft grid) | old (`rr_tmp/pkgpath`) | 64,100 | 14,612 | 7,754 / 2,926 | 14.75 | 0.56% |
| v2d_gmsh | old | 65,432 | 14,622 | 8,193 / 2,837 | 14.69 | 0.56% |
| v2e (dam line on the crest, #103) | 8d5493f (#137) | 64,181 | 17,189 | 7,937 / 3,071 | 16.68 | 0.63% |
| v2e_gmsh_r_nf2 (v2e dam line on the refined gmsh mesh, notch cells cut 0.05 ac-ft) | 8d5493f (#137) | 65,490 | 17,183 | 8,427 / 3,006 | 16.66 | 0.65% |

v2e's lower breach invert (2.6 ft below v2d's) raises the peak 18% and the ≥1 ft area 5%. v2d vs v2d_gmsh differ by about 3%. Hazard was not scored for v2d, v2d_gmsh or v2e.

**v2e_gmsh_r_nf2 (added 10-22, chain `abs2801v2egrnf2`, package zip sha256 4a6d936f…176f).** The notch fix worked: no weir-below-cell messages, timestep not pinned (min 1.44 s). Peak dam flow equals v2e's (-0.03%), 74% of the plugin's 23,208 cfs. Depth vs v2d_gmsh (same mesher): p5/p50/p95 -0.05 / +0.02 / +0.30 ft, with the differences at the dam and the first few miles of channel (the v2e breach move); vs v2e, 17% of cells differ by more than 0.5 ft along channel banks (mesh, not physics). 76% of the 2D inflow leaves through the downstream normal-depth line, and the far-NE pond against the perimeter (7.5 ft) is still there, as in v2d_gmsh and v2e. Hazard (2.18.x via Grok Bot's `add_case.sh`, arrival 0.1 ft as the Runner since #131): **ND High / TM 11 Significant, LIJ 0.1**, governed by 3 inundated BNSF KO rail stretches (22, 22 and 15 trains/day). `hazard_run.py` segfaults at exit after writing the row, so `COMPARISON.md` doesn't have it yet. QA: `/workspace/run_queue_qa_20261021/c5_hecras_v2e_gmsh_r_nf2/REPORT.md`.

**Not used:**
- ANUGA with NDDOT culverts on the 10 x 9 mi TIER 1 domain (`Absaraka_compare/anuga_nddot_culverts_20261021`): the 1,000 m widen pass is clipped by the LISFLOOD grid; water ponds 10 ft deep at the SE mesh corner and the domain ends with 4.15 times the injected volume. Needs a rerun on the refined runs' 25 x 20 mi box. SWE's edge audit (`/workspace/qa_fixes_20261021/anuga_edge_audit.md`) traces the gain to the transmissive mesh edges (10.03 ft at the edge in pass 2), fixed by #143, so rerun it on #143 or later. Its Hazard sheet (High) is not citable either.
- HEC-RAS v2e_gmsh_r: HEC-RAS refused to start because the dam connection's spillway notch (1,066.0 ft, stations 100-220) is lower than two connected cells (1,066.25 and 1,066.61 ft). The 8d5493f engine then hid the message behind a TypeError (a None time limit in an error string). Fixed in v2e_gmsh_r_nf2 above (the first notch-fix package, `abs2801v2egrnf`, failed in preprocess because its terrain lost the EPSG:2266 CRS keys).
- HEC-RAS v2e_gmsh_r_cv and _cv2 (culverts and bridges: 7 road culverts, 5 NBI bridges, BNSF KO-01/KO-02): both stopped before computing with "The SA 2D Connection at BNSF KO KO-01 cu has an error with the connection. Check that the \"To:\" is set correctly." No results. One end of KO-01's line is only 114 ft (about one cell) from the 2D perimeter, the closest of all the new connections (the others are at least 466 ft inside); that is the likely cause but not confirmed. QA: `/workspace/run_queue_qa_20261021/c6_c7_hecras_v2e_gmsh_r_cv/REPORT.md`.

## ANUGA thread count in run reports (from main caaf850, Runner 3.10.47, #132)

From main caaf850 (#132, merged 10-21), every ANUGA run's `_breach_model/run_report.json` records the thread count in `anuga_threads`. `run_report.md` has the same information in its "ANUGA threads" row. See USER_GUIDE.md, "ANUGA threads".

**How to read it when comparing baselines:**
- `used` is the number of threads ANUGA ran on, and `rule` says why. `automatic: min(8 CPUs - 2, 4)` is the default on the box, which gives 4 threads. `NDBREACH_ANUGA_THREADS=N` means the environment variable set it, and `set (N)` means the threads setting did.
- `anuga_reported` is what ANUGA itself reported. If it differs from `used`, or there is a `note`, the run fell back to fewer threads, for example on a build without OpenMP. The results are still valid, but the run was slower.
- **No `anuga_threads` entry** means the run is older than caaf850. If its threads setting was 0 (the default), ANUGA ran on **one** thread. #132 found that the 20x20 48 h run (`anuga_gmsh_20x20_48h_20261018`) and the refined 72 h run (`anuga_gmsh_refined_72h_20261019`) both used 1 of 8 cores.

**Reproducibility: the thread count doesn't change results.** The evidence is in `/workspace/anuga_threads_pr/real_check.log` and `DamSafety_Runner/tests/test_anuga_threads.py`:
- On real ANUGA 4.0.1 with 87,749 triangles and 600 s simulated, 1 and 4 threads gave bit-identical depth, velocity, arrival and WSE (max abs difference 0).
- A run killed at 1 thread and resumed from its checkpoint at 4 threads was bit-identical to the uninterrupted 1-thread run.

So a difference between a caaf850 run and an older ANUGA run comes from other changes, not from the threads. Examples are the Runner 3.10.30/3.10.31 mesh and bed changes, M6's top of dam, the culverts, the box and the duration. The same release also rewrote the per-step envelope update, and that was also bit-identical in the tests. Only wall-clock times change: 4 threads were about 2.6x faster in the check above, and about 2x on Grok Bot's 262k-triangle benchmark. Don't compare run times across a change in `used`. Windows and macOS builds were not tested.

**First run with the field:** the 10-21 NDDOT culvert ANUGA run (queue item a, `Absaraka_compare/anuga_nddot_culverts_20261021/`) logged `ANUGA threads: 4 (automatic: min(8 CPUs - 2, 4))` (`/workspace/run_queue_20261021/STATUS.md`). The queue clears `NDBREACH_ANUGA_THREADS` and `OMP_NUM_THREADS` for every job, so the queued runs all use the automatic 4.

## Open items
- **Transmissive-edge volume gain (PR #143, Runner 3.10.55; audit `/workspace/qa_fixes_20261021/anuga_edge_audit.md`).** Two logged ANUGA results made water through their edges and are UNRELIABLE / do not cite: `anuga_structures_20261015` (1.51x, 8.58 ft at the edge; its 2.18.44 TM 11 Significant and 2.18.45 TM 11 High are both void, as is the #133/#134 re-score case `DWR-2801_anuga_structures`) and `anuga_nddot_culverts_20261021` (4.15x, 10.03 ft; already rejected). Not affected: `anuga_gmsh_20x20_48h_20261018` final (0.996x, 0.42 ft) and `anuga_gmsh_refined_72h_20261019` (1.0001x, 0.00 ft). Open: after #143 merges, rerun the structures case (or retire it in favour of the 10-19 refined run, as the audit suggests) and the culvert case on the 25 x 20 mi box, then re-score them on Hazard after #133/#134. For every future ANUGA run, check `volume_in_domain_m3 / injected_m3` (> 1.02 = made water) and `max_edge_depth_ft` before citing it. The stopped d0 (18.52 %) and dropped d have no results; both are to be rerun on #143.
- **Queue 2026-10-21:** rerun the NDDOT-culvert ANUGA case on the 25 x 20 mi box; v2e_gmsh_r is done (v2e_gmsh_r_nf2); fix KO-01 in the culverts-and-bridges package and rerun it on a new chain. Refined base rerun on caaf850 and the KO-06/07-closed variant are still running.
- **Refined ANUGA rerun (Absaraka) running** (see above). Review it with `REFINED_RUN_CHECKLIST.md`, then the KO-06/07 closed variant.
- **DWR-3161 is on hold:** flagged Low (#93), with breach runs refused. It waits for DWR's answers to the record questions in #93. Its 10-18 TIER 0 numbers aren't used.
- **Merged 10-19:** #92 (run-report metrics and the opt-in water-body mask, Runner 3.10.27, closes #91) and #96 (HEC-RAS timeouts on the wall clock, Runner 3.10.26). Main is now Runner 3.10.32 (#94, which changes the default top of dam to the 98th percentile within 30 m, M6), so runs on current main are not directly comparable with the runs above. See CHANGELOG.md.
- HEC-RAS vs ANUGA/TIER 0 area gap: recompute HEC-RAS depth on the 40 m DEM, compare at matching thresholds and sim times, and check Manning's n.
- **The Hazard re-baselines on 2.18.44 and 2.18.45 (2026-10-20/21) supersede the batch hazard numbers above.** All batch hazard results before 2.18.39 are superseded. 2.18.44 is *not* superseded by 2.18.45: both are kept, because H1 counts unverified 911-only points (see the 2.18.45 section). Open: review the H1-restored points (`h1_restored_points.csv`), especially Absaraka anuga_structures (QA value TM 11 Significant) and the DWR-2645 lake lots.
- **DWR-8278:** ND Low (screening) / TM 11 Significant reflects current conditions: the single-wide at 9250 56th Ave SW was removed between 2021 and 2023. Note that the as-run "dry" result for 9250 is a FEMA-offset artifact; with corrected outlines the home is in the mobile-home High zone. Open: confirm with Grant County 911 or the owner whether the pad is vacant or will be reoccupied. If it's reoccupied, the dam is ND High.
- **FEMA outline offsets can flip results.** At DWR-8278, one Maxar scene's outlines are 14.7 m SW of the real buildings. Other dams haven't been checked. SWE has been asked for a fix: a per-scene offset check against NSI, Microsoft footprints as the geometry source, and a flag when a snap changes the depth or zone. Until it lands, treat any class that rests on a snapped FEMA outline near a wet/dry edge as needing an imagery check.
- **From caaf850 (Runner 3.10.47),** ANUGA runs record `anuga_threads` and use 4 threads on the box by default. The results are bit-identical to 1 thread; only the run time changes.
- Re-baseline numbers aren't yet adopted as the trusted baseline. That needs the user's approval. Note that they were run with the non-default culvert burn on.

## Absaraka ND00199 (DWR-2801): GB-71 168 h test10 ACC run marked SUPERSEDED; deck provenance checklist added (added 2026-12-27)

Appended note by Docs & QA, 2026-12-27 (CST), at Nick's request (Dec 18, 2026). Review only: run folders were read, nothing was re-run, and no earlier numbers in this log were changed. The GB-71 run had no entry in this log before this note, so its numbers are recorded here from its report for the first time.

**Status: SUPERSEDED. Do not cite the GB-71 168 h results.**

- **Run:** GB-71, Absaraka ND00199, full 168 h Boann ACC run with the test10 fixes, laptop `C:\workspaces\absaraka\test10_full_168h_20261218`, started 1:37 AM CST and finished 7:31 AM CST Dec 18, 2026. Box copy and report: `/workspace/absaraka_168h_test10_20261218/REPORT.md`. Boann 14.16.0, ACC 14.8.0, CPU, 12 cores, float64. Base deck: Run 4 fixed40b.
- **Why it is superseded:** its `run.breakline` was copied unchanged from Run 4 fixed40b (MD5 83263de7c564b54338db62396e6a8d47, as recorded in the GB-71 report), without test10's 14-point bridge fix on road 26 (34th St SE at NBI_9122221). Docs & QA compared the breaklines on the box: fixed40b's road 26 line and the 14 h test10 deck (`/workspace/absaraka_subgrid_test_20261212/test10_nbi9122221_fix/deck/run.breakline`, MD5 dd3d6bba) differ at exactly 14 vertices. The lowest of them is 940.57 ft in fixed40b and 950.99 ft in test10, a 10.42 ft notch. The 168 h run of record's breakline (`/workspace/Absaraka_DWR-2801_inputs_20261227/upload/run.breakline`, copied from `test10_road26fix_168h_20261218`) carries the raised 14 vertices and otherwise matches fixed40b.
- **Effect, as reported:** the notch halved the NBI_9122221 culvert peak Q, starved the south half of the north lobe, and likely kept 6 Casselton 911 addresses dry.
- **GB-71 numbers, as reported (superseded):** NBI_9122221 peak Q over 168 h 9.65 m3/s (the 14 h test10 peak was 17.48 m3/s). Wet area 4251.9 / 2430.5 / 1386.8 ac at >= 0.1 / 1 / 2 ft (IoU vs HEC 0.645 / 0.764 / 0.805). North lobe 408 ac. Casselton box 96.3 ac, first arrival 8.07 h. The six Casselton 911 addresses wet in HEC stayed dry. Hazard: ND High, TM 11 Significant, lives in jeopardy 1.8. Volume error -5.31e-10 m3.

**Rerun with the fix restored (GB-75):** the corrected 168 h ACC run is in box `/workspace/absaraka_road26fix_168h_20261218/` (report `REPORT.md`; laptop `C:\workspaces\absaraka\test10_road26fix_168h_20261218`), started 12:11 PM CST and finished 6:06 PM CST Dec 18, 2026. Its `run.par` comment reads "Corrected 168h test10 ACC run with road 26 breakline fix (+3.175 m over NBI_9122221), uniform n=0.050". No file on the box labels this run GB-75; it is identified here as the rerun with the road 26 fix restored. Its numbers, as reported:

| item | corrected 168 h (road26fix) | GB-71 168 h (superseded) | HEC-RAS 168 h |
|---|---|---|---|
| NBI_9122221 peak Q m3/s | 17.48 | 9.65 | 20.36 |
| >= 0.1 ft ac (IoU vs HEC) | 4284.7 (0.657) | 4251.9 (0.645) | 5276.0 |
| >= 1 ft ac (IoU) | 2429.6 (0.7675) | 2430.5 (0.764) | 2447.9 |
| >= 2 ft ac (IoU) | 1381.9 (0.807) | 1386.8 (0.805) | 1318.9 |
| north lobe ac, first h | 445.5, 7.22 | 408.4, 7.22 | 885.9, 6.30 |
| Casselton box ac, first h | 90.7, 8.10 | 96.3, 8.07 | 124.5, 7.01 |
| 6 Casselton 911 addresses | all dry | all dry | 0.22-1.35 ft, 29.97-32.13 h |
| Hazard ND / TM 11 / LIJ | High / Significant / 1.82 | High / Significant / 1.82 | - |

The corrected report still shows all 6 Casselton 911 addresses dry, so restoring the fix did not wet them; the "likely kept dry" link above is not borne out by the rerun for those addresses. The north lobe is still about half of HEC's. `/workspace/absaraka_crest107109_compare_20261227/README.md` and `/workspace/Absaraka_DWR-2801_inputs_20261227/upload/README.md` identify this corrected run as the 168 h run of record.


**Prevention:** before launching a run built from a copied deck, fill in the [deck provenance checklist](DECK_PROVENANCE_CHECKLIST.md): diff every copied input against its source deck, record input hashes and origin, confirm each named fix is present before launch, and record the solver, version and key `run.par` settings.

## 2026-12-27 decision: Absaraka DWR-2801 (ND00199) top of dam is 1071.09 ft NAVD88

- **Decision:** on December 27, 2026 (CST), Nick set the top of dam for Absaraka DWR-2801 (ND00199) to **1071.09 ft NAVD88**, with no crest raise or burn. This is the DWR value, 1070.0 ft NGVD 29, plus one VERTCON shift of 1.089 ft.
- **Replaces:** **1072.18 ft**, which applied the datum shift twice.
- **168 h run of record:** the 168 h run of record used the old top of dam, **1072.18 ft**. Its recorded results are kept as run and were not recomputed with 1071.09 ft. Use 1071.09 ft NAVD88 for new runs, and say which top of dam was used when comparing old and new results.
- Earlier entries in this log are unchanged. See also the note added to [absaraka_run4_20261214.md](results/absaraka_run4_20261214.md). Runner 3.191.0 (#822) fills the DWR crest and converts it once.

## Boann changes after 17.0.5: reported velocities, depth-velocity and solver speed (added 2026-12-31)

Appended note by Docs & QA, 2026-12-31 (CST), at Nick's request. Review only: written from the Boann PRs, their code and the version notes in Boann's `boann/hydro/version.py`. No flood model was run for this entry. Status below is as of 1:15 PM CST, 2026-12-31; Boann main was 17.0.9.

> **Hazard-class risk: ND hazard classes depend on vmax (depth-velocity). Dams rated on Boann 17.0.5 results may shift class** when run with the newer Boann. There are **no re-baseline numbers yet**. A recheck of **Absaraka (ND00199, DWR-2801)** is planned. The baseline is unchanged.

| Boann PR | Version | State as of writing | Solvers | Expected effect on results |
|---|---|---|---|---|
| [Boann #83](https://github.com/nickdbendickson/Boann/pull/83) | 17.0.6 | Merged 2026-12-30, 9:28 PM CST (`52fb19f9`) | Command line, any solver | None. Only the error message of a failed run changes. |
| [Boann #84](https://github.com/nickdbendickson/Boann/pull/84) | 17.0.7 | Merged 2026-12-31, 12:17 PM CST (`68feadb4`) | ACC, accq, NIT | Max velocity and depth-velocity can change. Max depth unchanged. |
| [Boann #86](https://github.com/nickdbendickson/Boann/pull/86) | 17.0.8 and 17.0.9 | Merged 2026-12-31, 12:56 PM CST (`92755714`) | FV1, FV2, fv2h, DG2; inlining speeds up every solver on the CPU | Runtime only, with two DG2 exceptions below that can change both max velocity and max depth. |
| [Boann #85](https://github.com/nickdbendickson/Boann/pull/85) | Labelled 17.0.7 on its branch (conflicts with merged #84) | Open | Sub-grid FV reference copy only | None for flood runs. |
| [Boann #88](https://github.com/nickdbendickson/Boann/pull/88) | 17.0.10 (proposed) | Open | NIT only | Max velocity and depth-velocity can change. Max depth unchanged. |

The planned merge order was #85, then #88, then #86. In fact #86 merged first, and #85 and #88 are still open. #85 still sets its version to 17.0.7, which #84 already used, and Boann main is 17.0.9, so #85 needs a new version number before it merges.

- **Boann #84 (17.0.7): no false speeds where water thins quickly.** ACC, the quadtree ACC (`accq`) and NIT (the sub-grid local-inertial solver; the old `subli` name runs it too) carry a discharge from one step to the next. Where the water thins within a few steps, the discharge lags behind, and dividing it by the new, thin depth gave a falsely high speed. The reported speed of each cell face is now held to twice the wave speed `sqrt(g h)`. Where the water surface falls along the flow on both sides of the cell steeply enough to give a faster steady (Manning) flow, that Manning speed is the limit, so fast flow on a steep, smooth slope is still reported. Next to the grid's edge the limit is always twice the wave speed. Where there is no friction, no limit is applied.
  - **Effect:** reported max velocity (`.maxVc`) and depth x velocity (`.maxDV`), the maps made from them, and the velocities at point gauges and in NetCDF frames can change. The limit only lowers a reported speed; it never raises one. The simulated flow and the time step are unchanged, so max depth, flood extent, arrival time and mass balance are unchanged. FV1, FV2, fv2h, DG2 and sub-grid FV are not changed.
  - **Limits stated in the PR:** ACC still reports higher speeds than FV1 on steep ground; the PR recommends FV1 for final speeds there. The PR's author had not rerun the dam where the false speed was first seen.
- **Boann #86 (17.0.8 and 17.0.9): faster FV1, FV2, fv2h and DG2.** In 17.0.8 the CPU build calculates only the tiles near water and builds the kernels directly into its loops; the second part applies to every solver on the CPU. In 17.0.9 the tiles used to skip dry areas are 8 x 8 cells instead of 16 x 16, on the CPU, Metal and OpenCL.
  - **Effect:** with default settings, only runtime changes. The PR reports identical result files in its comparison runs, so neither max velocity nor max depth changes.
  - **Exception, DG2 with `padaptive` (off by default):** this option chooses between full and first-order accuracy tile by tile. With smaller tiles the band kept at full order is narrower, so both max depth and max velocity can change.
  - **Exception, DG2 on PoCL 7.2:** #86 also fixes an older fault in that CPU OpenCL runtime, where DG2 could silently lose water in some cases. Such runs can change in both max depth and max velocity. The PR says Intel's CPU OpenCL runtime, the C++ build and Metal gave the same results before and after.
- **Boann #85 (open): FREE-edge cap in the sub-grid reference.** Only `subfv_hllc_ref.py` changes. It is the double-precision copy of the sub-grid FV solver that DWR_Plugins and damit tests check the real solver against. It now caps the minimum outward speed at an open (`FREE`) edge at the wave speed. The real sub-grid FV solver has had that cap since Boann 17.0.5 ([Boann #82](https://github.com/nickdbendickson/Boann/pull/82)).
  - **Effect:** no flood run uses this reference file, so neither max velocity nor max depth of a flood run changes.
- **Boann #88 (open): NIT speeds in channels narrower than a cell.** This corrects a side effect of #84 in NIT only. #84 set the limit on NIT's peak speeds from the average depth across the whole coarse cell, which is much shallower than a narrow channel inside that cell, so some real speeds were reported too low. The limit now uses the depth of water above the lowest point across the cell face, as NIT's point gauges already did.
  - **Effect:** NIT peak velocity and depth-velocity (`.maxVc`, `.maxDV`) and their maps can rise compared with 17.0.7 through 17.0.9, mainly in narrow channels. NIT point gauges already used the deeper value. Depth, extent, arrival time and the time step are unchanged. ACC and accq are not changed.

**Plugin sync:** DWR_Plugins main still vendors Boann 17.0.5 (#842); damit main also vendors Boann 17.0.5, brought in by [damit #317](https://github.com/nickdbendickson/damit/pull/317). A combined sync that vendors the new Boann into DWR_Plugins and damit is coming and is **not merged**. No single combined sync covering all of these changes was found, and damit has no open Boann sync PR. Two earlier sync PRs are open in DWR_Plugins:

- [#850](https://github.com/nickdbendickson/DWR_Plugins/pull/850) (open) is titled Boann 17.0.8. Its `BOANN.lock` pins Boann commit `0b1056f7`, labelled 17.0.8 there, which holds #84 and an earlier copy of #88. That number now means a different change on Boann main (#86, 17.0.8 and 17.0.9). #850 does not vendor the speed changes of #86 or the reference change of #85. It includes the Boann 17.0.6 commits of #849. It warns that a hazard class resting on a false peak speed can drop.
- [#849](https://github.com/nickdbendickson/DWR_Plugins/pull/849) (open) vendors Boann 17.0.6 only.

**Remaining open Boann work:** [Boann #87](https://github.com/nickdbendickson/Boann/pull/87) (open, Boann 17.1.0, automatic crests from a fine DEM, off by default) is separate from the changes above.

**Status:** baseline unchanged. No new flood results are recorded here; earlier entries in this log are unchanged. Add the comparison numbers after the planned Absaraka recheck, naming the Boann version and solver of each run.
