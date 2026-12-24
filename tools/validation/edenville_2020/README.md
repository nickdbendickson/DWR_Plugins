# Edenville -> Sanford 2020: the Runner's cascade against a real failure

On 19 May 2020 the Edenville Dam (Wixom Lake, Tittabawassee River) failed by static liquefaction
of its downstream slope; the surge overtopped and breached the Sanford Dam ~18 km downstream, and
the combined flood ran down the Tittabawassee through Midland. It was gauged at USGS 04156000
(Tittabawassee at Midland), which peaked at 35.14 ft gage height = 614.61 ft NAVD88, a
rating-computed 51,800 cfs. There are no surveyed high-water marks downstream of the two dams, so
that one gauge peak is the field observation.

This folder drives the Runner's own cascade engine (`core/cascade.py`) headless, at 30 m on USGS
3DEP terrain:

- `cascade_case.py` builds the corridor, runs the cascade (LISFLOOD-FP by default) and scores it
  against a peer-reviewed 2-D reconstruction (Bista, Bhandari & Talchabhadel, J. Hydrologic
  Engineering, 2026) and the Midland gauge. The workflow
  [`.github/workflows/edenville-2020.yml`](../../../.github/workflows/edenville-2020.yml) is a
  study, not a gate.
- `midland_reach.py` isolates roughness at the gauge from the observed 51,800 cfs (the same test
  as the ND streamgages, on this one Michigan gauge).
- `boann_gate.py` is Boann's gate: FV1 and DG2 on the cascade, scored against
  `boann_baseline.json`.

It is a dam-break reconstruction, not a storm reconstruction: it carries the two reservoir
releases but not the concurrent rainfall-runoff that was also in the river, so the Midland peak
is a lower bound on the real flow.

## Boann's gate

```
<QGIS python> cascade_case.py build --out BUILT --buffer 7000
<QGIS python> boann_gate.py make BUILT ROOT
DAMSAFETY_MF_BACKEND=cpu <QGIS python> boann_gate.py run ROOT/boann_fv1_90
DAMSAFETY_MF_BACKEND=cpu <QGIS python> boann_gate.py run ROOT/boann_dg2_90
<QGIS python> cascade_case.py score ROOT
<QGIS python> boann_gate.py check ROOT
```

`DAMSAFETY_MF_BACKEND=cpu` keeps the runs on the CPU build, which the gate is recorded on; without
it a Mac's GPU or an Intel Arc on Windows is used. (In PowerShell:
`$env:DAMSAFETY_MF_BACKEND = "cpu"` first.)

`--buffer 7000` is required for Boann: at the default 3500 m the Edenville model's north edge is
all NoData (the corridor reaches the edge of the terrain tile), and Boann refuses a .bci edge
line that covers no valid edge cell. LISFLOOD-FP does not, so the study job keeps the default.

The pull-request legs (`RUNS`) are FV1 and DG2 on 90 m cells with a 24 h clock (the peak passes
Midland well inside a day). FV1 and DG2 at 30 m over 48 h (`--full`) are the by-hand leg
(`.github/workflows/boann-validation.yml`'s `full-30m` job, from the Actions tab only). A by-hand
run with no baseline yet fails the gate (`check --full`), unless `--allow-missing-baseline` asks
for a marked `SKIP` that is not gated; the `full-30m` job passes it for Edenville, whose DG2 30 m
baseline is not recorded yet (FV1 at 30 m is gated), and raises a warning. A run that did not finish fails either way.

## Results (11 December 2026)

Re-recorded 2026-12-15 after Runner 3.169.0's proportional edge growth (#750) moved Midland
(Actions run 49471010619). Same cascade: sunny-day Edenville breach at normal pool, Sanford
failing when the wave overtops it, Manning's n 0.06, CPU build with OpenMP, 2 threads a run on
ubuntu-latest (parallel). Growth is left on; edges can run past the 7 km-buffer DEM into closed
NoData walls.

| Quantity | FV1, 90 m, 24 h | DG2, 90 m, 24 h | Reference |
|---|---|---|---|
| Edenville breach peak | 221,122 cfs | 221,122 cfs | Bista et al. 2026: 152,665 cfs |
| Wave reaching Sanford | 46,406 cfs | 47,262 cfs | Bista et al. 2026: ~99,232 cfs |
| Sanford | fails (overtops at 9.02 h) | fails (overtops at 8.92 h) | failed |
| Peak stage at Midland | 610.85 ft (−3.76) | 610.50 ft (−4.11) | 614.61 ft NAVD88 |
| Peak flow at Midland | 9,314 cfs | 9,775 cfs | 51,800 cfs (rating) |
| Wall time on this VM | 12 min | 41 min | |

What it says:

- **Both engines overtop and breach Sanford**, and the Midland stage is 3.8 to 4.1 ft below the
  gauge: the right side of a lower-bound case (no storm runoff, a 24 h clock shorter than
  Sanford's 186 h breach hydrograph, and flood leaving through closed NoData edges after
  proportional growth).
- **DG2 is 0.35 ft lower than FV1 at Midland** and about 5 percent higher in peak flow there. The
  Edenville breach is the same (level-pool routing, not the flood engine); the wave at Sanford and
  the Midland stage are the flood engine.
- **The 90 m cell and the 24 h clock are the gate, not a reconstruction.** They keep the
  pull-request job under two hours. FV1 and DG2 at 30 m over 48 h are the by-hand leg. FV1 has a baseline (first recorded
  2026-12-17: Midland 610.88 ft, -3.73; 13,290 cfs; Edenville peak 221,122 cfs; Sanford fails;
  one OpenCL GPU run, 8.2 min); DG2 has none yet (the gate skips it by an explicit flag, with a warning).
- **The Runner flags every one of these runs as a checkerboard** (FV1 Edenville 1.47 percent of
  the deep cells, Sanford 0.60; DG2 Edenville 1.07, Sanford 0.40) and asks for a smaller CFL. It
  does not re-run FV1 or DG2 on its own, as it does ACC. The numbers above are from the first run.
- DG2's own log line (`lisflood.log`) calls itself "Boann, shock-capturing": `engine_dg2.py` runs
  through `engine_fv.run_par` and keeps its summary text. The run is DG2; the label is cosmetic.

## Tests

`python3 -W error tools/validation/edenville_2020/test_case.py` (the published geometry, the
Runner's breach and flood code, the scoring) and
`python3 -W error tools/validation/edenville_2020/test_boann_gate.py` (the gate's rules on made-up
results). Both need numpy only.

## Sources

- Independent Forensic Team Report, Investigation of Failures of Edenville and Sanford Dams,
  Midland, Michigan, 2021.
- Bista, S., Bhandari, R., and Talchabhadel, R., 2026, Two-dimensional reconstruction of the 2020
  Edenville–Sanford cascade dam failure: Journal of Hydrologic Engineering,
  DOI 10.1061/JHYEFF.HEENG-6767 (4,323 m³/s = ~152,700 cfs at the Edenville breach, ~35 %
  attenuated over the 18 km to Sanford).
- USGS 04156000, Tittabawassee River at Midland, MI: water-year 2020 annual peak
  (35.14 ft gage height = 614.61 ft NAVD88, 51,800 cfs).
- Terrain: USGS 3D Elevation Program.
