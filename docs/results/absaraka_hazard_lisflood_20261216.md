# Absaraka (ND00199): Hazard classification, 1 m LiDAR bridge-deck check and LISFLOOD-FP 8.3 comparison (QA review 2026-12-16)

Review only. Docs & QA, 2026-12-16 (CST). Read-only review of the finished outputs in `/workspace/absaraka_hazard_lisflood_20261215/` on the shared box: `REPORT.md`, `REPORT_online_and_bridges.md`, `receptor_table.csv`, `compare_lf_boann.json`, the online Hazard run `dam_run4_online/`, and the offline run `dam_run3/` (its PDF report has no text layer, so it was read as rendered pages). No flood model or Hazard run was started. GDAL_PAM_ENABLED=NO; no `.aux.xml` files were written; the run folder and the data pack were only read.

Independent checks done for this review: receptor depths and arrivals re-sampled from the Boann and LISFLOOD-FP rasters; road and rail crown profiles re-drawn on the 1 m LiDAR clips along each High stretch; BNSF KO fid 193 checked in cross-section and on a map with the 1029.87 ft WSE contour; structure 3427 checked on the 1 m clip and the depth, velocity and WSE grids; domain totals, IoU by distance and first-arrival distances recomputed.

## 1. Verdict

- **Automatic screening: ND High, ACER TM 11 Significant (lives in jeopardy 1.6).** Same in the offline run (`dam_run3`) and the online run with Microsoft footprints (`dam_run4_online`). The High drivers are 8 road stretches (Interstates or AADT > 2,000) and 10 rail stretches (BNSF KO at 15 trains/day, BNSF Hillsboro passenger). No habitable structure is in the high or judgment danger zone.
- **Proposed ND Medium: plausible, but not yet established.** The bridge-deck finding is sound for the road bridges and the three rail bridges. Two things stop it being final: the BNSF KO fid 193 margin (0.3 to 0.4 ft, inside terrain and model uncertainty) and structure 3427 (unverified, High danger zone). The Medium roads that remain as drivers were not checked on the 1 m LiDAR. Other High-capable judgment items (BNSF Prosper trains/day, 4 roads without AADT) are still open, and Hazard's own crown check did not run (see section 6).
- **Boann vs LISFLOOD-FP:** good agreement near the dam, divergence downstream that fits the missing culvert links and breaklines. LISFLOOD-FP does not confirm the downstream drivers and does not contradict them.

## 2. High road stretches: deck clearance

All 8 High road stretches are at bridges. The 3DEP 1 m bare-earth DEM has the decks removed, so the "depth" Hazard reports is water in the channel under the bridge. The deck level is inferred from the approach roadway on each side. Re-drawn crown profiles (max 1 m elevation within ±6 m across the road) agree with the report:

| High stretch | Crossing | Peak WSE (ft) | Approach / deck level (ft) | Freeboard (ft) | Report freeboard (ft) |
|---|---|---|---|---|---|
| I-94 fid 907 (WB) | Maple River | 901.7 | 913.7–914.3 | 12.0 | 12.0 |
| I-94 fid 9839 (EB) | Maple River | 901.7 | 913.3–914.1 | 11.6 | 11.5 |
| I-94 fid 13327 | Swan Creek | 913.1 | 920.3–921.1 | 7.2 | 7.0 |
| I-94 fid 14711 | Swan Creek | 913.3 | 920.9–921.3 | 7.6 | 7.6 |
| Governors Dr fid 1261 | crossing at E 636227 | 927.1 | 935.3–935.7 | 8.2 | 8.1 |
| I-29 fid 5337 | Sheyenne River | 873.1 | 892.0–892.2 | 18.9 | 18.6 |
| I-29 fid 10141 | Sheyenne River | 872.9 | 892.0–892.1 | 19.1 | 18.7 |
| County Rd 22 fid 8030 | Sheyenne River | 875.7 | 893.3 | 17.6 | 17.5 |

The claim that every High road stretch clears peak WSE by 7.0 to 18.7 ft holds (my range 7.2 to 19.1 ft; the small differences come from which approach point is used).

Caveats:
- **The deck elevation is inferred, not measured.** Because the deck is stripped, the clearance assumes the deck is at or above its approaches. That is normal but should be confirmed from bridge plans or NBI for the tightest case, I-94 at Swan Creek (about 7 ft).
- **Low chord is not checked.** Clearance to the deck keeps the road dry, but if the peak WSE reaches the low chord the bridge is in pressure flow, with debris and uplift loads. NBI vertical clearance or plans would settle this; Swan Creek is the one to check first.
- The 10 m depth grid shows NoData at the stretch centres ("nodata_dry_review"), so Hazard filled from neighbours, which include the channel.
- Units and datum: the 1 m clips are in metres and were converted to ft; WSE (Max) is in ft, and WSE minus depth gives ground elevations consistent with the LiDAR in ft. The Hazard summary warns that the dam elevations' source datum is not stated (NGVD29 assumed, +1.09 ft to NAVD88). That affects dam elevations only, not the deck-minus-WSE differences, which are all on the DEM/LiDAR datum.

## 3. High rail stretches

| Rail stretch | Peak WSE (ft) | Track / grade (ft) | Freeboard (ft) | Finding |
|---|---|---|---|---|
| BNSF KO fid 99 | 900.0 | 911.1 | about 11 | bridge, water in channel under track |
| BNSF KO fid 124 | 934.3 (934.0–934.3 along profile; 935.7 is the peak within the search radius, used by the report) | 940.4 | about 6 on the profile (report: about 5) | bridge, water in channel under track |
| BNSF Hillsboro fid 128 | 871.6 | 895.3 | about 24 | bridge, water in channel under track |
| BNSF KO fid 193, 6 pieces near the dam | 1029.87 | track 1030.2–1031.3 at the pieces | **0.3–1.4** | water ponded against the north-east side of the embankment; track crown above WSE but only just |
| BNSF KO fid 193 bridge (E 624680) | 1014.1 | 1025.7 | about 11.6 | bridge, channel under track |

**BNSF KO fid 193 near the dam is the weak point.** Along the track the crown falls from 1031.3 ft at the north-west piece to 1030.2 ft at the south-east end of the listed pieces (E 624259, N 5201800), against a ponded WSE of 1029.87 ft. So the minimum margin is **about 0.3 to 0.4 ft**, not 0.4 to 1.4 ft as a safe range. Depth on the embankment side reaches 1.85 ft (Hazard) and 4.46 ft in the 1-cell halo. The velocity there is low (0.16–0.41 ft/s), so this is ponded water, not flow over the track. About 40–100 m south-east the track drops below 1029.9 ft, but no water reaches it there in Boann, so it is not overtopped.

Why 0.3–0.4 ft is not enough to call it dry:
- 3DEP LiDAR vertical accuracy is roughly 0.3 ft RMSE, and the 10 m model grid smooths the embankment.
- Run 4 was cut off by the 168 h cap while still spreading, and Boann pond levels have run about 0.6 ft below HEC-RAS elsewhere at Absaraka.
- No freeboard, wind-wave, debris or velocity allowance is applied. For an actively used freight line (15 trains/day) even shallow water or ballast saturation on the track is a concern.
- LISFLOOD-FP gives lower depths on these pieces (0.27–2.35 ft halo) but is not an independent check (no culverts or breaklines).

Needed: the BNSF top-of-rail profile or a survey at fid 193, and a comparison with the HEC-RAS 168 h WSE at the embankment.

## 4. Structure 3427 (Microsoft footprint only)

- Hazard (online): unverified, 837 ft², no address, no 911 point, **5.87 ft deep, peak 5.0 ft/s (95th percentile 4.9 ft/s), DV 29.3 ft²/s, arrival 4.7 h, HIGH danger zone**. The High zone rests on velocity; on depth alone it is in the judgment zone.
- Location: E 629136, N 5199910, on 151ST AVE SE (fid 14258). The road stretch at the same spot has the same 5.87 ft depth and 5.0 ft/s, is classed Low (no AADT found), and is one of the 4 no-AADT judgment roads.
- 1 m LiDAR: ground under the footprint is 964.8–968.7 ft (median 965.4 ft), in the channel at the toe of the road embankment; the 151st Ave SE crown either side is about 973–975 ft, and the peak WSE is about 973.1–973.5 ft. No other structure is within about 590 m (nearest are manufactured homes at 3298 151st Ave SE).
- LISFLOOD-FP at the same cell: 5.96 ft deep, 5.13 ft/s, arrival 4.1 h, so both solvers put deep, fast channel flow there.
- Assessment: the position in the channel bottom, the lack of any address or 911 point, and the Microsoft-only source make it unlikely to be a habitable building. It could be a bridge or culvert artifact, a farm structure or a false footprint. **It is not confirmed either way.** If Nick finds it habitable, it is in the High danger zone and would make the dam ND High by itself (probable loss of life, 5.2.1.1). Check it on aerial imagery or in the field.

## 5. Remaining Medium drivers and open judgment items

- The 3 Medium road stretches, **CR 17 N (fid 4758), 40th Ave N (fid 11535) and CR 81 (fid 11579)**, are each within 6 m of a flooded road bridge over the Sheyenne River in Hazard's Bridges layer. They were **not checked on the 1 m LiDAR** (no clips), so they may be the same channel-under-bridge artifact. This would not raise the class, but it matters for whether Medium road overtopping is real.
- 2 wet habitable (911) houses, both Low zone: 3118 150th Ave SE (1.27 ft, 2.29 ft/s) and 14751 30th St SE (0.84 ft, 1.75 ft/s). Economic loss, Medium.
- 17 dry habitable structures (45 persons) cut off (online), Medium.
- Open judgment items: BNSF Prosper trains/day unknown (2 stretches; High if ≥ 10/day or passenger); 4 roads without AADT (32nd Ave NW, 163rd Ave SE, 153rd Ave SE, 151st Ave SE); 1 borderline structure (5.3(f)); dams in series (Brownlee ND00187, and ND00199 itself); 30 bridges/culverts; unreviewed non-911 wet structures (18 in `dam_run3`, 14 in `dam_run4_online`, of which 3 are flagged habitable); 168 h duration cap with 3 wet cells on the north edge.

## 6. Hazard crown check did not run

`QA/Line_Crown_Check.csv` says the crown check was not done: "the run's 1 m DEM (...dem1m_avg10_east40mi_full.tif) is not on this computer". Every road and rail stretch is "depth raster (no crown check)". The manual 1 m check in `REPORT_online_and_bridges.md` stands in for it, but only for the High stretches.

## 7. Boann Run 4 vs LISFLOOD-FP 8.3 (168 h, no culvert links or breaklines)

Same DEM, inflow, domain and 10 m grid. Wet = depth ≥ 0.1 ft.

| Measure | Boann Run 4 | LISFLOOD-FP 8.3 |
|---|---|---|
| Wet area ≥ 0.1 / 1 / 2 ft (ac) | 4,534 / 2,447 / 1,375 | 5,534 / 2,311 / 1,106 |
| IoU ≥ 0.1 / 1 / 2 ft | 0.469 / 0.446 / 0.479 | |
| IoU ≥ 0.1 ft within / beyond 10 km of the dam | 0.689 / 0.288 | |
| East limit of flooding | E 666,215 | E 643,825 |
| Max depth (ft) | 12.95 | 12.83 |
| Max velocity away from the inflow (ft/s) | 14.66 (more than 30 m from the breach cell, per the [Run 4 report](absaraka_run4_20261214.md)) | 11.82 (first logged as beyond 300 m of the inflow; not re-checked, so the two may not use the same distance) |
| Max velocity (ft/s) | 26.15 | 71.84 (inflow-cell spike) |

- Paired cells wet in both: depth bias (LF − Boann) −0.02 ft, MAE 0.52 ft, r 0.875 (n 130,075). Velocity bias +0.18 ft/s, MAE 0.41 ft/s, r 0.904.
- Arrival: median LF − Boann −0.62 h, p05 −25.2 h, p95 +2.9 h. First arrival beyond 2 / 5 / 10 / 15 / 20 km: Boann 1.05 / 2.42 / 6.30 / 9.97 / 15.59 h; LF 0.99 / 2.30 / 5.42 / 13.36 / 113.08 h. Beyond 25 km Boann 21.85 h, LF never.
- LISFLOOD-FP wets more area at 5–15 km (2,488 ac vs 1,274 ac at 10–15 km) but stops near E 643,800. It leaves dry most High road and rail stretches east of that (I-94 Maple River, I-29, CR 22, BNSF KO east, BNSF Hillsboro). Where it reaches a driver it is much later: Governors Dr 67.6 h vs 12.0 h, I-94 Swan Creek 133–138 h vs 18.9–19.0 h, BNSF KO fid 124 57.7 h vs 10.8 h.

**Judgment:** near the dam the two solvers agree on depth, velocity and arrival, which supports the near-dam hydraulics, including the deep fast flow at structure 3427. Downstream, LISFLOOD-FP ponding between 5 and 15 km and stopping short is what would be expected if water cannot pass road and rail embankments without culvert links, and breaklines would also change where water is held. So the missing structures are a plausible explanation, but this comparison cannot separate them from solver differences. It is not evidence of a Boann error, and not a confirmation of Boann's downstream flooding either. Boann Run 4 itself carries run-health FAIL for extent (168 h cap, 3 wet north-edge cells). A LISFLOOD-FP run with culverts and breaklines, or a check against the HEC-RAS 168 h run at the downstream bridges, would be needed to settle it.

## 8. Numbers quoted in the reports vs the CSV, JSON and summaries

Checked and matching: class, TM 11 and LIJ; High road and rail counts; house depths and velocities; residential damage and cut-off counts for each run; structure 3427 values; domain wet areas, IoU, max depth and velocity; deck and approach elevations.

Mismatches and inconsistencies:

1. **`receptor_table.csv` (and the REPORT.md table) arrival times do not match `compare_lf_boann.json` receptors.** The CSV uses the earliest arrival in the 1-cell halo; the JSON uses the line vertices. Examples: Governors Dr Boann 12.02 h (CSV) vs 12.71 h (JSON), LF 67.60 vs 82.63 h; I-94 fid 14711 LF 133.32 vs 138.39 h; BNSF KO fid 124 LF 57.65 vs 57.78 h; fid 193 pieces Boann 2.36–2.70 vs 2.56–3.26 h. The JSON also leaves LF arrival blank for four fid 193 pieces that have LF depth > 0 and an arrival in the CSV. REPORT.md names `receptor_table.csv` as its source, so the report is consistent with the CSV, but the JSON receptor arrivals should not be quoted.
2. **Receptor depths are halo maxima, not Hazard's stretch depths.** Governors Dr 4.59 ft in the receptor table vs 1.61 ft in Hazard and in the bridge table; I-29 fid 5337 3.11 vs 1.73 ft. REPORT.md explains the halo, but the two reports quote different depths for the same stretch.
3. **REPORT.md says "Governors Dr 67.6 h vs 12.0 h".** 12.0 h is the halo arrival; Hazard's own arrival is 12.71 h.
4. **BNSF KO fid 124 freeboard:** the report says "about 5 ft", using a peak WSE of 935.71 ft from the search radius. The WSE along the profile is 934.0–934.3 ft, which gives about 6 ft. Not material.
5. **Structure counts:** REPORT.md says 18 unreviewed non-911 wet structures (correct for `dam_run3`). The online summary says 14 unreviewed non-911, 16 wet structures (2 yes, 14 unverified) and 4 unverified in the flooded area. The online report does not give these counts; anyone comparing the runs should use the matching summary.
6. **I-29 freeboard** 18.6 / 18.7 ft in the report vs 18.9 / 19.1 ft on my crown profiles: choice of approach point, not an error.
7. Distance-band wet acres and first arrivals in REPORT.md match a radius from the breach point E 622,415 / N 5,204,585 (within 1–2 ac and 0.03 h).

## 9. Decisions for Nick

1. Accept ND Medium, or keep ND High until items 2–5 are closed.
2. BNSF KO fid 193: accept "not overtopped" with a 0.3–0.4 ft margin, or get the top-of-rail survey / BNSF profile and the HEC-RAS WSE there first.
3. Structure 3427: confirm from imagery or a site visit that it is not habitable.
4. BNSF Prosper trains/day, and the 4 roads without AADT (including 151st Ave SE at 3427, 5.87 ft deep).
5. Whether to check the Medium roads CR 17 N, 40th Ave N and CR 81, and Brownlee Dam, on the 1 m LiDAR, and whether to run Hazard's crown check with the 1 m DEM available.
6. Whether the inferred deck levels need bridge plans / NBI low-chord clearance, especially I-94 at Swan Creek (about 7 ft).
7. Whether the LISFLOOD-FP comparison is acceptable without culverts and breaklines.
8. Whether to extend the run past the 168 h cap (3 wet north-edge cells).

## Status

Baseline unchanged and still on hold. This is a Hazard and comparison review, not a re-baseline.
