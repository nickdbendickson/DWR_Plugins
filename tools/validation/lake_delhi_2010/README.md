# Lake Delhi Dam, 24 July 2010: the Runner against a real failure

Lake Delhi Dam (Maquoketa River, Iowa, NID IA01297) failed on 24 July 2010 during a record
flood. The failure is well recorded: the Iowa DNR and an Independent Panel of Engineers
published the dam, the gates, the timeline and the breach, and the USGS surveyed high-water
marks at the bridges below the dam. This folder turns those into a Runner case and compares the
Runner's flood with the surveyed marks.

It is a check of the Runner on a dam it was not built around: a concrete-core embankment
6 times the storage of the sample dam, failing in a flood, with a narrow valley below.

## Run it

```
<QGIS python> tools/validation/lake_delhi_2010/build_case.py
<QGIS python> DamSafety_Runner/scripts/ndbreach_cli.py run ~/DamSafety/Validation/Lake_Delhi_2010/blind.json
<QGIS python> DamSafety_Runner/scripts/ndbreach_cli.py run ~/DamSafety/Validation/Lake_Delhi_2010/as_observed.json
<QGIS python> tools/validation/lake_delhi_2010/score.py ~/DamSafety/Validation/Lake_Delhi_2010
```

`build_case.py` downloads 21 MB of USGS 3DEP terrain (10 m, the dam to Monticello) and writes
the inflow, the gate rating and the two configurations; it prints the three commands that
follow with their full paths. `score.py` writes `Lake_Delhi_2010_Score.md`, `.csv` and `.json`
into the case folder.

The workflow **Validation (real dam failures)** (`.github/workflows/validation.yml`) does the
same with LISFLOOD-FP built from the official source: by hand from the Actions tab, and on a
pull request that changes this folder. It also runs the observed breach once more with Manning's n 0.04. The
scores are in the job's summary and in its `lake-delhi-2010-score` artifact. It is a report,
not a gate.

Without LISFLOOD-FP, add `--lisflood DamSafety_Runner/core/builtin_lisflood.py` to the two
`run` lines and `--cell 40` to `build_case.py`. The built-in engine is the screening stand-in:
at 30 m this valley takes it about 9 hours, at 40 m about 25 minutes a run, and at 60 m its
flow at the bridges swings between nothing and several times the flood (see Results).
`build_case.py --manning-n` sets one Manning's n for the valley (default: the suite's 0.06).
`--nlcd-year 2011` takes the n from NLCD land cover instead (downloaded from MRLC, turned into n
by the Runner's own table in `DamSafety_Runner/core/nd_data.py`), and `--formation-hr 7` makes
the as_observed breach form in 7 hours, which brings its peak outflow down to the panel's
69,000 cfs. The workflow's roughness job (by hand with `engine` set to `roughness`, or on a pull
request whose title holds `[roughness]`) runs the observed breach with NLCD n, n 0.05, n 0.035
and the 7-hour breach side by side.

**ANUGA on the gmsh mesh, with road breaklines and the crest burn.** `build_case.py --anuga`
makes the two runs the Runner's `lisflood+anuga` tier and fetches the road and rail centrelines
of the terrain box from Census TIGERweb (`inputs/roads.geojson`; private drives left out; there is
no railroad in the box). With `NDBREACH_ANUGA_MESHER=gmsh` the Runner meshes ANUGA's domain with
gmsh and keeps as breaklines the pieces of those roads that stand on a fill near the flood. The
same lines drive the crest burn: each 30 m cell a road crosses is raised to the road's highest
1 m elevation (USGS 3DEP 1 m, downloaded along the roads into the suite data folder, so set
`NDSUITE_DATA`). `--lines` alone gives the crest burn to the LISFLOOD-FP runs. The
workflow's second job does this for the observed breach (by hand with `engine` set to `anuga`
or `both`, or on a pull request whose title holds `[anuga]`). It needs gmsh's Python module in
the ANUGA environment (`python-gmsh` from conda-forge). It takes far longer than GitHub's
6-hour job: on the first try (2026-11-14, 2 ANUGA threads) LISFLOOD-FP took 55 min, then ANUGA
reached 16.1 h of the 48 h flood in 4 h 24 min, before the breach (24.5 h). So the workflow runs
it in up to eight legs (`.github/workflows/lake-delhi-anuga-leg.yml`, 4 threads, a checkpoint
every 15 min): each stops the Runner before the job limit and keeps the case folder as an
artifact, and the next runs the same configuration with `--resume`, which reuses the finished
LISFLOOD-FP run and the gmsh mesh and goes on from ANUGA's newest checkpoint. ANUGA's
checkpoint-signing key goes along (`NDBREACH_CKPT_KEY_FILE`): without it a fresh runner
refuses the checkpoints as not its own. With 4 threads the first leg reached 26.9 h, past
the breach. The first ANUGA pass's flood reaches the mesh edge, so the Runner runs ANUGA a
second time on a mesh twice as wide; before Runner 3.20.6 every resumed leg computed the
first pass again from the start, so the second pass never finished (run 43602043685).

| Run | The breach |
|---|---|
| `blind` | The Runner works it out from the dam's height and storage (Froehlich 2008, overtopping), as it would for a dam that has not failed. |
| `as_observed` | 235 ft wide, formed in 2.17 hours: what was reported. This run tests the flood model alone. |

Both start the breach at 12:30 p.m. on 24 July, when it was seen to speed up.

## What is compared

| | Surveyed or reported | Source |
|---|---|---|
| Breach width | 235 ft at its largest | McDaniel and others |
| Time to form | 12:30 p.m. (speeds up) to 2:40 p.m. (200 ft wide) | McDaniel and others, table 1 |
| Peak outflow | 69,000 cfs, the panel's estimate (not measured) | McDaniel and others |
| Peak pool | 905.55 ft, high-water mark at the dam | USGS OFR 2011-1301, table 8 |
| Tailwater at the dam | 889.17 ft | the same |
| County Road D47, Hopkinton, 9.4 mi below | 846.36 / 846.51 ft (down / up side of the bridge) | the same |
| State Highway 38, Monticello, 18.6 mi | 811.66 / 813.07 ft | the same |
| Main Street, Monticello, 20.1 mi | 807.62 / 808.79 ft | the same |
| U.S. Highway 151, 21.0 mi | 805.97 / 806.46 ft | the same |

All of it is in `observed.json`, with the full citations. The model is read 100 m up and down
the river from each bridge: the median highest water surface of the flooded cells within 60 m.
The run also records the flow past each bridge, so the score shows when the peak passed and
that the run did not end before it.

## What had to be assumed

Each of these is a stated value in `observed.json` or `build_case.py`, not something hidden in
the model.

- **The flow into the lake.** It was not gauged. The Manchester gauge is 11.7 river miles up
  and has 275 of the dam's 347 square miles above it. Flow at the dam is taken as the gauge's
  flow times **1.10**. The plain drainage-area ratio (1.26) puts water over the dam at
  3:20 a.m. with the pool 2.3 ft over the top by breach time; it was seen over the road at
  9:40 a.m. and the surveyed peak pool is 0.75 ft over the top. 1.10 gives 9:24 a.m. and
  0.9 ft. This is the one fitted number, and it is fitted to the lake, by reservoir routing
  alone, not to the marks below the dam. `--inflow-factor` changes it.
- **The gates.** Gates 1 and 2 fully open (the published 32,000 cfs for three open gates at
  the top of dam, a third each, scaled with head to the 1.5), Gate 3 stuck at 4.25 ft (an
  orifice, coefficient 0.70). Nothing is said about Gate 2 in the paper; it is taken as open.
  The gates are taken as worked to hold the normal pool until the flood was more than they
  could pass. The powerhouse (500 cfs) is left out.
- **The storage curve.** The Runner's curve is a power law through the storage at the top of
  dam. The surface area at the top (969 acres) is the one that makes it also pass through the
  published storage at normal pool (3,790 ac-ft at 896 ft).
- **The datum.** The reports are in NGVD 29, the terrain in NAVD 88. The shift here is small
  (within about 0.2 ft) and is taken as 0.0; `observed.json` has the place for NOAA's value.
- **The terrain.** USGS 3DEP 10 m, bare earth. The river bed below the water surface of the
  day the LiDAR was flown is not in it, and bridges are not modelled.

## Results (13 November 2026)

From the validation job (`.github/workflows/validation.yml`): LISFLOOD-FP 8.3 built from the
official source, 30 m cells, 48 hours, inflow factor 1.10. A run takes about 12 minutes on a
GitHub runner. "As observed" is given the surveyed breach (235 ft, 2.17 hours); "blind" lets
the Runner work the breach out from the dam alone, as it would for a dam that has not failed.

**The breach.**

| | Reported | As observed | Blind |
|---|---|---|---|
| Breach width, ft | 235 | 235 (given) | 243 |
| Time to form, hours | 2.17 | 2.17 (given) | 1.56 |
| Pool when the breach starts, ft | 905.55 | 905.69 | 905.69 |
| Peak outflow, cfs | 69,000 (the panel's estimate, not measured) | 140,855 | 169,257 |

**The flood, model minus surveyed, in feet.**

| Mark | Miles below | As observed, n 0.06 | Blind, n 0.06 | As observed, n 0.04 |
|---|---|---|---|---|
| Below the dam (tailwater) | 0.0 | +14.31 | +16.45 | +7.91 |
| Hopkinton, up side | 9.4 | +3.57 | +3.50 | +1.35 |
| Hopkinton, down side | 9.4 | +3.69 | +3.63 | +1.47 |
| Highway 38, up side | 18.6 | +2.10 | +2.06 | +0.85 |
| Highway 38, down side | 18.6 | +1.82 | +1.79 | +0.73 |
| Main Street, up side | 20.1 | +0.66 | +0.61 | -0.99 |
| Main Street, down side | 20.1 | +1.46 | +1.41 | -0.44 |
| U.S. 151, up side | 21.0 | +1.64 | +1.58 | -0.30 |
| U.S. 151, down side | 21.0 | +1.64 | +1.59 | -0.26 |
| **The eight bridge marks: mean, largest** | | **+2.07, +3.69** | **+2.02, +3.63** | **+0.30, +1.47** |

**ANUGA on the gmsh mesh, with road breaklines and the crest burn** (as observed, n 0.06,
run 43785088347 on 2026-11-16 and 17: LISFLOOD-FP, then ANUGA twice, the second time on a mesh
twice as wide because the first flood reached the mesh edge; 228,162 triangles, 10 m bed, 3,706
road crest nodes held; six legs of about 5.5 hours):

| Mark | Miles below | ANUGA | LISFLOOD-FP (same run settings) |
|---|---|---|---|
| Below the dam (tailwater) | 0.0 | +15.84 | +14.31 |
| Hopkinton, up side | 9.4 | +4.80 | +3.57 |
| Hopkinton, down side | 9.4 | +4.88 | +3.69 |
| Highway 38, up side | 18.6 | +2.33 | +2.10 |
| Highway 38, down side | 18.6 | +1.07 | +1.82 |
| Main Street, up side | 20.1 | +1.26 | +0.66 |
| Main Street, down side | 20.1 | +1.52 | +1.46 |
| U.S. 151, up side | 21.0 | +1.49 | +1.64 |
| U.S. 151, down side | 21.0 | +1.27 | +1.64 |
| **The eight bridge marks: mean, largest** | | **+2.33, +4.88** | **+2.07, +3.69** |

ANUGA's peak flow past Hopkinton is 55,748 cfs at 28.2 h (LISFLOOD-FP 53,989 at 28.3 h). The
finer engine, mesh and road crests do not remove the high bias: it stays with the roughness (n
0.04 gives +0.30 with LISFLOOD-FP). ANUGA is about 1.2 ft higher than LISFLOOD-FP at Hopkinton,
where the D47 embankment is a held crest line; why is not yet looked at.

What it says:

- **The blind breach is close to the real one**: 243 ft against 235 ft, formed in 1.6 hours
  against 2.2.
- **With the suite's default roughness (Manning's n 0.06) the flood is about 2 ft high at the
  bridges**, every mark on the high side. That is conservative, and it is not small: the
  largest is 3.7 ft.
- **With n 0.04 the same run is within 1.5 ft at every bridge, mean +0.3 ft.** One flood on one
  river does not set a default, and this is an Iowa river, not a North Dakota one. It does
  say how much of the 2 ft is the roughness: nearly all of it.
- **The peak outflow is about twice the panel's estimate, and the water just below the dam is
  8 to 16 ft too high.** The breach routing is a level pool emptying through a weir with no
  tailwater. The surveyed tailwater was 889 ft, 27 ft above the breach floor, and the lake is
  nine miles long and narrow, so neither assumption fits this dam well. How much each accounts
  for is not separated here. The panel's 69,000 cfs is itself an estimate.
- **Nine miles down, the breach's peak no longer matters.** The two breaches differ by
  28,000 cfs at the dam and by 0.07 ft at the bridges. What sets the level there is the volume
  of the flood and the roughness of the valley.

Three things the runs showed about the Runner, apart from the numbers:

- **LISFLOOD-FP flow sections near the east or south edge of the model read zero** (three of
  the four bridges here). Fixed in Runner 3.20.4, with a test; water levels were not affected.
  With the fix all four read, and the levels above did not move by 0.01 ft:

  | Flow past, as observed | Peak, cfs (n 0.06) | Hours after noon on 23 July | Peak, cfs (n 0.04) |
  |---|---|---|---|
  | The dam (breach and gates) | 140,855 | | 140,855 |
  | Hopkinton, 9.4 mi | 53,989 | 28.3 | 65,806 |
  | Highway 38, 18.6 mi | 41,580 | 32.3 | 50,173 |
  | Main Street, 20.1 mi | 39,366 | 33.8 | 47,442 |
  | U.S. 151, 21.0 mi | 39,182 | 34.4 | 47,158 |

  (The breach was seen to speed up at 12:30 p.m. on 24 July, hour 24.5.)
  The peak falls to under 40 percent of the breach's within nine miles: the valley stores
  it. That is why the breach's peak matters so little at the bridges.
- **The built-in engine (the stand-in for when LISFLOOD-FP is not installed) is not steady on
  this valley.** At 60 m, and at 40 m with flow sections, its flow at the bridges swung between
  zero and over 100,000 cfs and the levels came out up to 48 ft high, with no warning and a
  volume balance that looked fine. Not fixed here. Use LISFLOOD-FP for this case.
- **Not done:** no change to the breach routing (a tailwater limit changes the numbers of
  every dam, which is a decision and not part of a test), no change to the default roughness,
  and NOAA's exact datum shift is not applied (`observed.json` has the place for it).

## Tests

`python3 -W error tools/validation/lake_delhi_2010/test_case.py` (17 tests, numpy only, no
internet): the published numbers hang together, the inputs are made from them as written
above, the Runner's own reservoir routing puts water over the dam and the pool at the breach
where they were observed, and the scoring reads a flood the way it says. It runs in CI's fast
checks, so a renamed Runner setting or a changed routing shows there.

## Sources

- Eash, D.A., 2012, Floods of July 23-26, 2010, in the Little Maquoketa River and Maquoketa
  River Basins, northeast Iowa: U.S. Geological Survey Open-File Report 2011-1301.
  https://pubs.usgs.gov/of/2011/1301/
- McDaniel, L., Garton, J., Fiedler, W., King, W., and Schwanz, N., Lake Delhi Dam Breach -
  Two Perspectives. https://damfailures.org/sites/default/files/wp-pdf/McDaniel_LakeDelhi.pdf
- U.S. Geological Survey National Water Information System, streamgage 05416900 Maquoketa
  River at Manchester, IA (`manchester_05416900_iv.csv`).
- Terrain: USGS 3D Elevation Program. Bridge points: U.S. Census Bureau TIGER roads crossing
  the USGS 3D Hydrography Program river line.

## Boann's gate

`boann_gate.py make CASE` writes `boann_acc.json`, `boann_subfv.json`, `boann_subli.json` and
`boann_dg2_60.json` beside `as_observed.json` (the observed breach with Boann ACC, with Boann
sub-grid FV and Boann sub-grid local inertial, each at its default r = 4, so 120 m cells that
keep their 30 m sub-cells, and with Boann DG2 on 60 m cells; the Boann sub-grid channels run went
with that engine, retired in Boann 8.8.0). Run each one on the CPU build, which the gate is recorded
on; without the variable a Mac's GPU or an Intel Arc on Windows is used (in PowerShell set it first:
`$env:DAMSAFETY_MF_BACKEND = "cpu"`):

```
DAMSAFETY_MF_BACKEND=cpu <QGIS python> DamSafety_Runner/scripts/ndbreach_cli.py run CASE/boann_acc.json
DAMSAFETY_MF_BACKEND=cpu <QGIS python> DamSafety_Runner/scripts/ndbreach_cli.py run CASE/boann_subfv.json
DAMSAFETY_MF_BACKEND=cpu <QGIS python> DamSafety_Runner/scripts/ndbreach_cli.py run CASE/boann_subli.json
DAMSAFETY_MF_BACKEND=cpu <QGIS python> DamSafety_Runner/scripts/ndbreach_cli.py run CASE/boann_dg2_60.json
```

After `score.py CASE --runs boann_acc,boann_subfv,boann_subli,boann_dg2_60`,
`boann_gate.py check CASE` compares each run with `boann_baseline.json` and exits 1 when it got
worse by more than the band.
`.github/workflows/boann-validation.yml` does all of it on every pull request that touches Boann.

`boann_gate.py make CASE --full` writes `boann_fv1.json` and `boann_dg2.json` instead: FV1 and DG2
at the case's 30 m. DG2 at 30 m takes hours on one core, so these are the by-hand leg (the
workflow's `full-30m` job, from the Actions tab only), scored with `--runs boann_fv1,boann_dg2`
and checked with `check CASE --full`. Both by-hand runs have a baseline; a new by-hand run
without one fails the check until it is recorded (or is listed as a marked `SKIP`, not gated, with
`--allow-missing-baseline`). The job's shell stops on any solver exit code and on `pipefail`.

### DG2 (11 December 2026)

Boann 14.7.0 (DWR_Plugins main ca200b1c), the observed breach, Manning's n 0.06, 48 hours, on a
4-core cloud VM, CPU build with OpenMP, 4 threads a run. The 60 m runs and FV1 at 30 m shared the
VM with other jobs (the minutes are long); DG2 at 30 m ran later with the machine quieter
(99.7 min).

| Mark | Miles below | DG2, 60 m | FV1, 60 m | FV1, 30 m | DG2, 30 m |
|---|---|---|---|---|---|
| Below the dam (tailwater) | 0.0 | +16.46 | +19.44 | +15.94 | +14.38 |
| Hopkinton, up side | 9.4 | +6.65 | +7.51 | +4.37 | +3.34 |
| Hopkinton, down side | 9.4 | +6.76 | +7.63 | +4.44 | +3.41 |
| Highway 38, up side | 18.6 | +1.98 | +2.52 | +2.21 | +1.78 |
| Highway 38, down side | 18.6 | +2.46 | +3.19 | +0.71 | +0.41 |
| Main Street, up side | 20.1 | +3.92 | +5.07 | +0.94 | +0.28 |
| Main Street, down side | 20.1 | +5.00 | +6.13 | +1.48 | +0.69 |
| U.S. 151, up side | 21.0 | +5.51 | +6.60 | +1.44 | +0.74 |
| U.S. 151, down side | 21.0 | +5.71 | +6.86 | +1.43 | +0.55 |
| **The eight bridge marks: mean, largest** | | **+4.75, +6.76** | **+5.69, +7.63** | **+2.13, +4.44** | **+1.40, +3.41** |
| Peak flow past Hopkinton, cfs (hour) | | 46,846 (28.0) | 42,752 (28.2) | 49,234 (28.2) | 53,650 (28.2) |
| Peak flow past U.S. 151, cfs (hour) | | 33,155 (35.7) | 30,401 (37.6) | 35,681 (35.5) | 39,290 (34.7) |
| Steps; run time | | 93,675; 136 min | 68,351; 11 min | 136,384; 137 min | 188,449; 100 min |

For comparison at 30 m: Boann ACC +1.24 ft mean, 2.67 ft largest (`boann_baseline.json`), and
LISFLOOD-FP +2.07 ft, 3.69 ft (Results above). The breach is the same in every run (140,855 cfs).

What it says:

- **On the same cells DG2 is closer to the survey than FV1**, at both 60 m and 30 m: 0.94 ft /
  0.87 ft lower on the mean and the largest at 60 m, and 0.73 ft / 1.03 ft lower at 30 m. At 30 m
  DG2 sits between ACC (+1.24 / 2.67) and FV1 (+2.13 / 4.44). Its flood also keeps more of its peak
  down the valley (39,290 cfs at U.S. 151 against FV1's 35,681) and arrives a little sooner.
- **The cell size, not the scheme, is most of the high bias at 60 m.** FV1 goes from +5.69 ft at
  60 m to +2.13 ft at 30 m; DG2 from +4.75 to +1.40. At 60 m the Maquoketa's channel is one or two
  cells wide, so the valley carries less and stands higher. DG2 at 60 m is the pull-request
  regression gate for DG2; the 30 m numbers are the ones to read against the survey and against
  ACC / LISFLOOD-FP.
- **Volume holds:** DG2's volume error is 122 m3 of 1.11e8 m3 put in at 60 m and 62 m3 at 30 m
  (FV1 at 30 m: -6 m3). As in every run of this case, 62 to 74 percent of the breach volume leaves
  through the model's downstream edge by 48 h (one domain, the case's setting), so the flow
  sections read the peak, not the volume.
- **The Runner flags every one of these runs as a checkerboard** (DG2 at 60 m 1.15 percent of the
  deep cells, FV1 at 60 m 1.28, FV1 at 30 m 0.72, DG2 at 30 m 0.61) and asks for a smaller CFL. It
  does not re-run the FV1 or DG2 engines on its own, as it does ACC. The numbers above are from the
  first run.
- DG2's own log line (`lisflood.log`) calls itself "Boann, shock-capturing": `engine_dg2.py` runs
  through `engine_fv.run_par` and keeps its summary text. The run is DG2 (its own kernels, its own
  step count); the label is cosmetic and is left for the engine's owners.
