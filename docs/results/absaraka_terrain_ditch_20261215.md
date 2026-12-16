# Absaraka (ND00199) terrain tests (control and notch burn) and synthetic ditch tests, 2026-12-15

Prepared by Docs & QA on 2026-12-15 (CST) for review. Follows [absaraka_run4_20261214.md](absaraka_run4_20261214.md) (Boann Run 4 and the HEC-RAS 7.0.2 168 h verification, PR #749, merge commit `ccabb443`). Linked from `docs/RESULTS_LOG.md`.

**Review only. Nothing here changes the baseline.** The Run 4 baseline is unchanged and still on hold.

All times CST. The box clock reads Pacific (CST = box + 2 h); source timestamps below are already converted unless marked.

Tags: **[S]** quoted from the source file named, and cross-checked by Docs & QA against the compare JSON where one exists (the control and burn `compare_hec168_run4.json` files carry the same Boann numbers as the tables). Docs & QA did **not** re-run any model and did **not** recompute rasters. **[P]** pending. "Not reported" means the source does not give the value.

Sources (read-only, on the shared box, not in the repo):
- Corrected notch burn (30 h): Grok Bot's `/workspace/absaraka_subgrid_test_20261212/test3_notch_chain/results_laptop/analysis_notch30h.json`, `build_chain.py`, `chain_cells.csv`, `diag.py`, `deck/`, and the run logs in `results_laptop/`.
- Terrain: Flood Sim's `/workspace/absaraka_subgrid_test_20261212/RESULTS_terrain_tests.md` (sections A to E); `/workspace/absaraka_hec168_compare/out_hec168_control/` and `out_hec168_burn/` (`TABLE_*.md`, `compare_hec168_run4.json`, `SUPP_agreed_lag_notch.json`).
- Ditch: SWE's `/workspace/swe_boann_front_20261214/ditch_test/laptop_runs/README.txt` (run results), `ditch_test/build_cases.py` (deck design) and `/workspace/swe_boann_front_20261214/REPORT.md` (why the test was proposed).

## Summary

- **Terrain tests (Flood Sim).** The control run (same 10 m terrain as Run 4, smaller window) and the notch-burn run (235 cells lowered) both finished 168 h and **match Run 4 to within 0.003 IoU and 0.01 h in every lag ring**. Neither beats Run 4. The control shows the Run 4 miss is **not** caused by the smaller domain. The burn changed nothing, because it left a **0.04 ft** barrier (4-connected sill 947.03 ft against a pond peak of 946.99 ft), so no water ever reached a burned cell. The outputs of the two runs are byte-identical in the max-depth, max-velocity, arrival-time and mass files (max absolute difference of max depth 0.0).
- **Ditch tests (SWE).** Five Boann ACC runs on a synthetic 6 km plane with a 4 m wide, 0.6 m deep ditch, at 1, 2, 4 and 10 m cells, plus a 10 m deck that keeps the ditch minimum. Averaging the ditch to 10 m slows the ditch front by **1.7 to 1.8 times** against 1 m. This is a synthetic test with no HEC reference, so it cannot be scored against Run 4. It supports the "narrow channels are lost at 10 m" explanation for the far-field lag but does not prove it for Absaraka.
- **Does any test beat Run 4? No.** The terrain tests equal Run 4; the ditch tests are not comparable to it.
- **Corrected notch burn (30 h screen, Grok Bot):** 17 more cells lowered to 946.70 ft, giving a 31-cell 4-connected path from pond S to pond N. **The chain and the notch stayed dry for all 30 h**, and north chain A still wets at 13.3 h (HEC 8.4 h). The reason is that pond S slopes: its peak is 946.99 ft at the west end, but only 946.60 to 946.68 ft where the chain leaves the pond, below the chain bed. See "Corrected notch burn".
- **5 m terrain test:** not run. The staged run was killed at 3:22:42 PM CST Dec 14 and the rerun was skipped. See "Not run".

## Background: why these tests were run

The HEC-RAS 168 h verification (PR #749) showed Run 4 is the closest Boann run, but the flood front arrives late and the lag grows with distance. Flood Sim's sill table (`RESULTS_terrain_tests.md` A2) found three terrain problems when the 1 m LiDAR is averaged to Boann's 10 m grid:

1. **Narrow cuts fill in.** Ditch and valley segments are 0.7 to 2.5 ft higher in the 10 m grid.
2. **Narrow berms and roads leak.** They are 0.7 to 2.8 ft lower in the 10 m grid.
3. **The notch** (E 632,885 / N 5,197,838), the low spot between the south and north ponds, is **+0.90 ft** higher in the 10 m grid (947.77 ft) than the 1 m sill (946.87 ft). Boann's pond level there is 946.99 ft (pond S end peak, sections D and E) or 947.07 to 947.17 ft (nearby Run 4 maximum, sill table A2), so the 10 m notch sits just above the water. HEC wets the notch at 9.1 to 9.8 h with a maximum water surface of 947.58 ft.

SWE's front analysis (`REPORT.md`) separately suggested the 10 m averaged DEM and Boann's face bed rule lose channel conveyance beyond about 15 km, and proposed a synthetic ditch test.

Both test sets ask: how much of the lag is terrain resolution, and can a targeted fix close it?

## Test set 1: terrain (Flood Sim)

### What each run changed

| Run | What it changed | Why |
|---|---|---|
| **Test 1, "corrected inputs"** | Nothing new: this is the existing Run 4 (fixed40b), main `54d1a8e5`, Boann 14.11.3, ACC 14.6.0, 10 m, 24.6 M cells, 116.7 min [S] | Reference |
| **Test 2 control** (`deck_control`) | Same terrain as Run 4, but on a smaller window: E 620,000 to 646,000, N 5,189,500 to 5,207,500, 10 m, 4.68 M cells, 168 h, 2 threads | Check whether the smaller domain alone changes the result, so the burn can be compared fairly |
| **Test 2 burn** (`deck`) | Same window and settings, with **235 cells lowered** (237 planned, 2 had no net change). Maximum drop 6.52 ft, mean 1.09 ft, spanning E 632,835 to 636,975 / N 5,195,625 to 5,197,855. 15 of the cells are the notch cells. The route through the notch was lowered from 948.09 ft to a burned sill of 946.87 ft (cells 946.73 to 946.87) | Cut the ditch and notch routes to the 1 m sill heights without touching berms (a plain min or max resample would fix one problem and break the other) |
| **Test 3, 5 m terrain** | Not run (see "Not run") | Test finer terrain on the same window |

Both finished: control 9:28:48 AM to 5:00:38 PM CST Dec 14 (solver loop 26,697.5 s, 7 h 25 min, never paused); burn started 9:37:15 AM CST Dec 14 and finished 7:55:10 AM CST Dec 15 (solver wall 80,250.9 s, which includes about 7 h 16 min stopped from 9:44 AM to 5:00 PM CST while the control ran, plus a stall on Dec 14 from 5:40 to 6:38 PM CST while another process took the CPU) [S].

Both runs: Boann 14.11.3 / ACC 14.6.0, commit `54d1a8e547e2` (detached checkout of the main commit used for Run 4; Flood Sim did not re-verify the branch name), 419,696 steps (Run 4: 419,702), no NaNs, injected 1,612.59 ac-ft, outflow 587.66 ac-ft through the window edges plus 1,024.91 ac-ft stored = 1,612.57 ac-ft (0.001 % from injected). Max depth 12.95 ft, max velocity 26.2 ft/s. The east window edge carries 2.26 ft of max depth (open edge, water leaves); the N, S and W edges are 0.00 ft. `run_health` is not available because these are raw `boann.hydro` runs, not Runner runs [S].

### Results against HEC-RAS 7.0.2 168 h

All three columns use **the same window and the same 1,436,010 pixels (35,484.6 ac)** inside the HEC perimeter (E 622,130 to 646,000, N 5,189,500 to 5,207,500). **These are not the full-domain Run 4 numbers** from the Run 4 page (south of N 5,217,700: IoU 0.657 / 0.757 / 0.804, area at ≥1 ft 2,438 ac Boann against 2,450 ac HEC). Do not mix the two sets. [S]

| Metric | Burn (235 cells) | Control (no burn) | Run 4, same window | HEC 168 h |
|---|---|---|---|---|
| IoU at ≥0.1 ft | 0.627 | 0.627 | **0.628** | n/a |
| IoU at ≥1 ft | 0.724 | 0.724 | **0.726** | n/a |
| IoU at ≥2 ft | 0.812 | 0.815 | **0.818** | n/a |
| Wet area ≥0.1 ft, Boann (ac) | 3,902.4 | 3,902.4 | 3,907.7 | 4,682.4 / 4,682.1 / 4,681.3 (burn / control / Run 4 columns) |
| Wet area ≥1 ft, Boann (ac) | 1,936.6 | 1,936.6 | 1,939.1 | 1,966.9 / 1,965.8 / 1,965.6 |
| Wet area ≥2 ft, Boann (ac) | 1,082.2 | 1,082.2 | 1,085.0 | 1,049.6 / 1,046.1 / 1,046.2 |
| 911 points wet ≥0.1 ft, in the Casselton box | 0 | 0 | 0 | 6 |
| The 6 Casselton addresses (215, 515, 1471, 630, 1165, 1679) | all dry | all dry | all dry | wet, 0.23 to 1.35 ft, first wet 30.5 to 34.5 h |
| Casselton box wet area ≥0.1 ft (ac) | 76.8 | 76.8 | 76.8 | 124.7 / 124.6 / 124.5 |
| Address depression wet area ≥0.1 ft (ac) | 0.0 | 0.0 | 0.0 | 7.5 / 7.4 / 7.4 |
| Ditch head wet area ≥0.1 ft (ac) | 0.0 | 0.0 | 0.0 | 0.7 |
| Saddle (E 633,115 / N 5,197,835) wet area ≥0.1 ft (ac) | 0.0 | 0.0 | 0.0 | 2.0 |
| North chain first wet, A: Boann vs HEC (lag) | 13.3 vs 8.4 h (+4.9) | same | same | |
| North chain first wet, B | 30.0 vs 9.4 h (+20.7) | same | same | |
| North chain first wet, C | 38.7 vs 13.9 h (+24.8) | same | same | |
| Notch (E 632,885 / N 5,197,838, r 40 m): Boann wet cells | **0** | **0** | **0** | 3 cells wet |
| Boann pond S end peak water surface (ft) | 946.99 | 946.99 | 946.99 | HEC at the notch 947.58 (burn column 9.1 h; control and Run 4 columns 9.8 h) |
| Near-dam block (E 622,520 to 623,520, N 5,204,700 to 5,205,700), ≥0.1 ft (ac) | 19.5 | 19.5 | 19.5 | 39.4 / 39.4 / 39.5 (IoU 0.41) |
| Near-dam block ≥1 ft (ac) | not reported for burn | 5.0 | 5.0 | 3.2 |

### Notch elevation, as the sources give it

| Quantity (ft, NAVD88) | Control / Run 4 | Burn |
|---|---|---|
| Route maximum through the notch in the 10 m DEM (E 632,885 / N 5,197,815) | 948.09 | **946.87** (cells 946.73 to 946.87) |
| 4-connected sill from the pond S wet cells to the pond N end | 947.81 | **947.03** |
| Boann pond S end peak water surface | 946.99 | 946.99 |
| **Margin of the 4-connected sill over the pond peak** | +0.82 | **+0.04 ft (1.2 cm)** |
| 1 m LiDAR sill | 946.87 | 946.87 |
| HEC peak water surface at the notch | 947.58 | 947.58 |

The limiting cells are the unburned south leg of the route between pond S and the burned part: E 632,935 / N 5,197,765 = 947.03, E 632,945 / N 5,197,745 = 947.03, E 632,955 / N 5,197,705 = 947.03 and N 5,197,715 = 947.02 ft. The burn script only touched cells within 120 m of the notch sill (N ≥ 5,197,775) [S].

### Arrival lag, agreed measure

Median of per-cell Boann-minus-HEC first-wet time (≥0.1 ft) over cells wet in both, in 1 km rings from the breach point (E 622,415, N 5,204,585), with n (cells wet in both) and the share of HEC-wet cells that Boann never wets. Rings start at 8 km because the window ends at 20 to 24 km. **Burn, control and Run 4 agree to 0.01 h in every ring**, so one column is shown; Run 4 n differs from the control by 1 to 12 cells per ring [S].

| Ring (km) | Median lag (h) | n both-wet (burn / control) | HEC-wet cells Boann never wets |
|---|---|---|---|
| 8 to 9 | +0.60 | 9,967 | 17.0 % |
| 9 to 10 | +1.03 | 8,090 | 43.8 % |
| 10 to 11 | +3.03 | 8,843 | 44.2 % |
| 11 to 12 | +5.58 | 10,122 | 43.0 % |
| 12 to 13 | +11.99 | 8,921 | 49.7 % |
| 13 to 14 | +24.17 (Run 4 +24.18) | 10,125 | 41.4 % |
| 14 to 15 | +2.69 | 2,618 | 70.4 % |
| 15 to 16 | +2.93 | 455 | 66.2 % |
| 16 to 17 | +3.15 | 408 | 81.9 % (burn 82.0 %) |
| 17 to 18 | +3.46 | 382 | 65.0 % |
| 18 to 19 | +3.69 | 296 | 0.0 % |
| 19 to 20 | +4.25 | 308 | 0.0 % |
| 10 to 14 pooled | +6.21 (Run 4 +6.22) | 38,011 | 44.6 % |
| 8 to 20 pooled | +2.77 | 60,535 | 44.5 % |

Footnote, front lag (earliest single wet cell per ring, a minimum and not a median), rings 8 to 9 up to 19 to 20 km: 0.59 / 1.05 / 1.22 / 1.29 / 1.53 / 1.93 / 2.35 / 2.72 / 3.14 / 3.27 / 3.58 / 4.25 h, identical in all three runs.

The ring medians fall at 14 to 15 km and beyond because those rings contain few cells wet in both models (n 296 to 2,618) while most HEC-wet cells there are never wet in Boann (65 to 82 %), so the median describes only the cells Boann does reach. Read the lag together with the "never wets" column.

### PASS / FAIL (Flood Sim's own criteria)

| Check | Burn | Control | Run 4 |
|---|---|---|---|
| Notch overtops (notch cells wet) | FAIL | FAIL | FAIL |
| Address depression wet (acres > 0) | FAIL | FAIL | FAIL |
| B and C first wet within +5 h of HEC | FAIL | FAIL | FAIL |

### QA read, terrain tests

- **No terrain test beats Run 4.** Control and burn are within 0.003 IoU of Run 4 and within 0.01 h in every ring. Run 4 is marginally higher (0.628 / 0.726 / 0.818 against 0.627 / 0.724 / 0.815 for the control), which is the effect of the smaller window and not a model difference worth acting on.
- **The control answers its question.** The Run 4 miss is not caused by the domain size: wet area differs by 5.3 ac (3,907.7 against 3,902.4 ac at ≥0.1 ft) and the lag does not differ.
- **The burn result is genuine, not a wrong-deck run.** Flood Sim checked that the burn deck read the burned DEM (SHA-256 `1909e571b409…`, written before the run started; control DEM `7e90cc6fa63d…`), that `run.par` is identical, and that the result folders are separate real directories. Max-depth, max-velocity, arrival-time and mass files are byte-identical. None of the 235 burned cells were wet in the control (max depth 0.0 ft), and the same step count (419,696) follows [S].
- **The burn is a design shortfall, not a physics result.** A 0.04 ft gap in a 4-connected chain (Boann moves water only across the four neighbouring cell faces) is enough to stop all flow. It tells us nothing yet about whether a correct notch cut makes Boann overtop.
- **Physically odd, flag for review:**
  1. **Boann's south pond peaks about 0.6 ft below HEC's notch water surface** (946.99 ft against 947.58 ft). Even a correct burn is not guaranteed to overtop at Boann's pond level; Flood Sim says so too. The pond storing less than HEC is itself unexplained.
  2. **Two notch heights for the 10 m DEM:** 947.77 ft (sill table A2, hop at E 632,885 / N 5,197,838, "10 m model") and 948.09 ft (route maximum at E 632,885 / N 5,197,815, section E). They are different points and definitions, not a conflict, but the two numbers should not be quoted interchangeably.
  3. **The HEC columns differ slightly between control and burn** (HEC area 4,682.4 against 4,682.1 ac, IoU at ≥2 ft 0.812 against 0.815, HEC notch first wet 9.1 against 9.8 h). Flood Sim's explanation: the compare script converts HEC water surface to depth using the 10 m DEM it is given, and the burn DEM is 235 cells lower. I confirmed in the JSON that the Boann acres and every lag value are identical and only HEC-side and ratio values move. So the burn's lower 2 ft IoU (0.812) is a reference artifact, not a worse Boann result.
  4. **Near-dam block unchanged at 19.5 ac against HEC 39.4 ac.** None of these tests touches the breach location, so this Run 4 gap (moved inflow) remains.
  5. **Casselton stays 0 against 6** in all three runs; the nearest Boann water is about 1 km away in Run 4. The address depression stays dry in Boann (0.0 against 7.4 ac for HEC).
  6. **Two Boann pond levels are quoted at the notch:** 946.99 ft (pond S end peak, used in the burn diagnosis) and 947.07 to 947.17 ft (Run 4 maximum water surface near the notch, sill table A2). They are different locations or cells and are not reconciled in the source. The 0.04 ft margin above uses 946.99 ft.
  7. The Run 4 comparison for this window was re-evaluated by Flood Sim. The tables here are Flood Sim's numbers, not recomputed by Docs & QA.

## Test set 2: synthetic ditch tests (SWE)

### What the tests changed

A synthetic plane, 6,000 m long (flow direction) by 400 m wide, bed slope 0.0002 along the flow, flat across. A rectangular ditch 4 m wide and 0.6 m deep (y = 201.5 to 205.5 m, deliberately not aligned with the 2, 4 or 10 m blocks). Manning's n = 0.05 everywhere. Inflow 20 m³/s for 6 h as a uniform line source across the west edge (unit discharge 0.05 m²/s at every resolution), then the same 6 h of simulation. The 1 m DEM is averaged to coarser cells, or in case c the 1 m minimum is kept in the blocks the ditch touches [S: `build_cases.py`]. Same Boann ACC scheme as Run 4 (Boann 14.11.3, ACC 14.6.0), run on the laptop DESKTOP-D5DBCJC, CPU, float64, 8 threads, code copied from main `0a623ddf` [S: README].

| Case | Cell | Terrain | Why |
|---|---|---|---|
| a_1m | 1 m | True 1 m ditch | Reference: no resolution loss |
| e_2m_avg | 2 m | 1 m averaged to 2 m | Convergence |
| d_4m_avg | 4 m | 1 m averaged to 4 m | Convergence; same width as the ditch |
| b_10m_avg | 10 m | 1 m averaged to 10 m | What Run 4 does to a channel |
| c_10m_ditchmin | 10 m | 10 m average, but the blocks the ditch touches take the 1 m minimum | Tests a channel-preserving resample (a candidate fix) |

The case labels follow the README (the run set is called GB-56 there).

### Results

Front arrival time (hours) at the stated distance along the ditch, in the 10 m band y = 200 to 210 m holding the ditch (minimum over the band rows) [S: README]. Ratio is against the 1 m run.

| Case | x = 1,000 m | x = 2,000 m | x = 3,000 m | x = 4,000 m | x = 5,000 m |
|---|---|---|---|---|---|
| a, 1 m | 0.509 | 1.301 | 2.240 | 3.271 | 4.366 |
| e, 2 m | 0.560 (1.10×) | 1.451 (1.12×) | 2.516 (1.12×) | 3.692 (1.13×) | 4.949 (1.13×) |
| d, 4 m | 0.653 (1.28×) | 1.685 (1.30×) | 2.904 (1.30×) | 4.239 (1.30×) | 5.655 (1.30×) |
| **b, 10 m average** | **0.906 (1.78×)** | **2.295 (1.76×)** | **3.882 (1.73×)** | **5.580 (1.71×)** | **dry at 6 h** |
| c, 10 m ditch-min | 0.515 (1.01×) | 1.266 (0.97×) | 2.166 (0.97×) | 3.161 (0.97×) | 4.221 (0.97×) |

(The ratios are my arithmetic on the README's arrival times.)

| Case | Ditch front at 6 h (m) | Off-ditch front at 6 h (m) | Wet area (km²) | Max depth (m) | Ditch-band flow at x = 3,000 m, 6 h (m³/s) | Steps | Solver wall |
|---|---|---|---|---|---|---|---|
| a, 1 m | 6,000 (end of plane) | 3,519 | 1.428 | 0.942 | 1.308 | 101,995 | 2,650.6 s |
| e, 2 m | 5,802 | 3,528 | 1.432 | 0.943 | 1.219 | 50,975 | 347.1 s |
| d, 4 m | 5,240 | 3,536 | 1.433 | 0.793 | 1.243 | 23,238 | 44.9 s |
| b, 10 m avg | 4,250 | 3,550 | 1.433 | 0.584 | 1.091 | 7,884 | 3.4 s |
| c, 10 m ditch-min | 6,000 (end of plane) | 3,510 | 1.446 | 0.929 | 2.682 | 10,067 | 9.0 s |

Volume error is about 3e-10 m³ for b and c (the README does not report it for a, d and e). Solver walls for b and c are from the earlier pass; c total wall 15 s (about 6 s kernel compile), b 5 s. The first d and e pass was overlapped by about 20 s by a duplicate driver that SWE killed; d and e were rerun cleanly and gave identical results (same step counts) [S].

### QA read, ditch tests

- **Resolution matters, and the loss is systematic.** The ditch front gets later as the cell gets coarser: 1.1× at 2 m, 1.3× at 4 m and **1.7 to 1.8× at 10 m**. The 4 m case is already 30 % slow, with a ditch the same width as the cell. SWE's proposal said a 10 m to 1 m ratio of about 1.3 to 1.5 would confirm the conveyance explanation; the observed 1.7 to 1.8 is above that.
- **Not directly comparable to Absaraka.** The real far-field ratio is about 1.3 (SWE's REPORT.md). Here the ditch is perfectly continuous for the whole length, with no sills, berms, culverts or cross-slope, so a coarser grid hurts more than it would on real ground. The test shows the mechanism exists in Boann; it does not give the Absaraka size of the effect.
- **Away from the ditch, resolution barely matters.** The off-ditch front is 3,510 to 3,550 m in all five cases (about 1 %), and the wet area is within 1.3 %. The lag is a channel effect.
- **Case c reproduces the 1 m front timing** (within 0.15 h, slightly early, ratios 0.97 to 1.01) **but over-conveys.** Its ditch band carries 2.05× the 1 m flow (2.682 against 1.308 m³/s) and its wet area is the largest (1.446 km², +1.3 % on the 1 m run). My reading (not from the source): a 10 m block that takes the ditch minimum makes a 10 m wide, 0.6 m deep ditch, 2.5× the real 4 m width, so it over-conveys by roughly that factor. Its front timing looks right partly because of that cancelling error. A channel-preserving resample therefore needs the real ditch width, or an effective-conveyance correction, not a plain minimum. Max depth (0.929 against 0.942 m) matches only because the ditch is full-depth.
- **Censored values.** Cases a and c both reach the end of the plane (6,000 m) by 6 h, so their "ditch front at 6 h" is a lower bound and the true ditch-front ratios are unknown. Case b's x = 5,000 m arrival is "dry", not a number.
- **Max depth falls with coarser cells** (0.942, 0.943, 0.793, 0.584 m for 1, 2, 4, 10 m averages), as expected when a 0.6 m deep, 4 m wide ditch is smeared into the cell. Averaged ditch flow at x = 3,000 m falls to 0.83× at 10 m (1.091 against 1.308). Both are in the direction SWE's conveyance argument predicts.
- **Data quality.** `laptop_runs/metrics_all.json` is truncated on the box (137 bytes, ends mid-field), so every ditch number above is from `README.txt`, which SWE wrote by hand. The REPORT's proposed test described a point inflow, while `build_cases.py` builds a uniform line inflow; the line deck is what ran. The solver was Boann on the laptop, not on the Run 4 runner or the Run 4 DEM, and no HEC-RAS run exists for the plane.
- **Does any ditch case beat Run 4?** Not applicable: it is a different, synthetic problem with no IoU, address or HEC comparison.

## Corrected notch burn (30 h screen) — results

**Status: run finished. The corrected chain stayed dry for all 30 h, so the notch still does not pass water in Boann.** Run by Grok Bot on the laptop (DESKTOP-D5DBCJC). Review only; no decision has been made on a 168 h run or on another burn.

### What was run

The run followed Flood Sim's plan above (E4). `build_chain.py` started from the Test 2 burn DEM and lowered **17 more cells** on the route from pond S to pond N, each to **946.70 ft** (946.699 ft as written). The largest cut was **0.37 ft** (the south leg cell at E 632,925 / N 5,197,705, 947.07 ft before). The result is a **31-cell, 4-connected path** of cells at or below 946.70 ft from the pond S water to the pond N end (17 lowered cells plus 14 cells that were already lower). No cell was raised, and only these 17 cells differ from the Test 2 burn DEM. The downstream ditch burns from Test 2 are kept [S, `build_chain.py`, `chain_cells.csv`; Docs & QA re-counted the path from the deck].

| Setting | Value |
|---|---|
| Model | Boann 14.11.3 / ACC 14.6.0, staged from `54d1a8e` (`stage/repo_54d1a8e_core.zip`), CPU, 12 threads |
| Grid and window | 10 m, 1,800 × 2,600 cells, E 620,000 to 646,000 / N 5,189,500 to 5,207,500 (same window as the terrain tests) |
| Duration | 30 h (`sim_time 108000`), hourly snapshots |
| Run time (laptop) | 10:50:10 to 11:34:54 AM CST Dec 15; 87,959 steps, solver 1,388 s |
| Volume error | 1.31e-10 m³ |

### Result

| Check (≥0.1 ft wet) | Corrected burn, 30 h | HEC 168 h reference |
|---|---|---|
| 17 lowered chain cells wet | **0** (max depth 0.0 ft in every cell) | 16 of 17 |
| Notch, r 40 m (E 632,885 / N 5,197,838) | **0 of 48 cells, dry at every hourly snapshot** | 10 cells, first wet 9.1 h, max water surface 947.58 ft |
| Pond N end, r 30 m | **0 cells** | 8 cells, first wet 9.0 h |
| Saddle, r 40 m (E 633,115 / N 5,197,835) | **0 cells** | 36 cells, first wet 8.8 h |
| Pond S end, r 30 m | 32 cells, first wet 8.2 h, max water surface **946.99 ft** at 11 h; dry again from 28 h | 12 cells, first wet 8.0 h |
| North chain A, first wet | **13.3 h** (1,791 cells wet by 30 h) | 8.4 h |
| North chain B / C, wet by 30 h | **0 / 0 cells (still dry at 30 h)** | first wet 9.4 h / 13.9 h |
| Six Casselton addresses | **all dry** (0.0 ft) | 0.23 to 1.35 ft, first wet 30.5 to 34.5 h |
| Address depression | **0 cells** | 302 cells, first wet 24.1 h |

North chain A wets at the same time as in Run 4, the control and the Test 2 burn (13.3 h), so the corrected burn did not change the north chain either. Total wet area at ≥0.1 ft is 3,508.1 ac at 30 h; this is a 30 h figure and is not comparable with the 168 h areas above [S, `results_laptop/analysis_notch30h.json`].

### Why the chain stayed dry

The chain was cut low enough against the **pond S peak of 946.99 ft** (0.29 ft of margin below it), but not against the water that actually reaches the chain. Pond S does not have a flat water surface: at peak it falls from west to east.

- At the **west end** of pond S the peak is **946.99 ft** (E 632,825 / N 5,197,655).
- Where the chain leaves the pond (E 632,925, around N 5,197,695), the peak water surface is only **946.60 to 946.68 ft**, below the 946.70 ft chain bed. The last wet cell on the path, just south of the first lowered cell, peaks at 946.64 ft, and the first lowered cell is dry.
- So water never rose above the chain bed at the point where the chain starts, and nothing entered the lowered cells.

This matches the existing QA flag that **Boann's pond S peaks about 0.6 ft below HEC's notch water surface** (946.99 ft against 947.58 ft). The peak is also local: the water that would have to cross the notch is lower still. **A notch burn sized on the 946.99 ft pond S peak therefore cannot be expected to overtop in Boann**, however well it is connected. Docs & QA checked the west-to-east slope from the 30 h maximum-depth raster and the deck (read-only) [S, Grok Bot `diag.py` output].

### What is not in this result

- No 168 h run and no decision on another burn yet.
- The agreed ring-median lag at 8 to 20 km and whole-run IoU were not computed for this 30 h run, and a 30 h run cannot be compared with the 168 h HEC reference on those measures. The ditch-head wet area is not reported.
- The cause of Boann's lower pond S level against HEC is still unexplained.

## Not run

- **Test 3, 5 m terrain** (same window, 18.7 M cells): the run was stopped (SIGSTOP) at 9:44 AM CST Dec 14 and exited with "Killed" (SIGKILL) at 3:22:42 PM CST, with no output. The kernel log shows a host memory squeeze (balloon out of pages) in the 30 s before, and shows no kernel out-of-memory entry for that process. Who sent the SIGKILL is not determined. It was **not rerun** (the rerun was skipped), so there are no 5 m terrain results [S, Flood Sim D4].
- No HEC-RAS or other Boann run was started for this page.

## Status

- **Baseline unchanged and still on hold.** Run 4 (fixed40b) remains the closest Boann run to the HEC 168 h reference; none of these tests moves it.
- **What the tests tell us:** (1) the domain size is not the cause of the lag; (2) a full 4-connected chain cut to 946.70 ft still stayed dry, because the pond S water surface at the chain junction is only 946.60 to 946.68 ft; a notch burn sized on the 946.99 ft pond S peak will not overtop, so the pond level difference against HEC has to be understood first; (3) in a clean synthetic channel, 10 m averaging alone slows the ditch front by about 1.7 to 1.8 times, and a plain-minimum channel fix over-conveys.
- **Next:** no 168 h run and no decision on another burn yet. A further burn only makes sense once the Boann pond S level against HEC is understood. The far-field test SWE called decisive (5 m terrain over 25 to 45 km) is not run.
