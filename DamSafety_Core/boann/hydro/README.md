# Boann — GPU flood engine (Metal)

**Boann** (the Irish river goddess) is the suite's own flood engine: two solvers as GPU compute
kernels for the Apple GPU, on one shared Metal/CPU machinery. It is not LISFLOOD-FP — reports, the
run manifest and the classification record name it and say so.

The two solvers mirror LISFLOOD-FP's own pair:

1. **ACC** (`engine.py`, `kernels.metal`) — LISFLOOD-FP's local-inertial ("acceleration") solver.
   LISFLOOD-FP runs on a GPU only through NVIDIA CUDA, so on a Mac it runs on the CPU; this runs
   the same scheme on the Mac's own GPU.
2. **Shock-capturing FV** (`engine_fv.py`, `kernels_fv.metal`, Runner 3.23.0) — a well-balanced,
   positivity-preserving **HLLC finite-volume** solver of the full 2-D shallow-water equations.
   It resolves hydraulic jumps and dam-break fronts the ACC scheme diffuses, at the cost of a
   shorter time step (CFL on `|u| + √(gh)`, not `√(gh)` alone).

It reads the LISFLOOD-FP input deck the Runner already writes (`.par`, `.dem.asc`, `.bci`,
`.bdy`, optional `.n.asc`, `.start`, `.gauge`) and writes the result files the Runner already
reads (`.max`, `.maxVc`, `.maxDV`, `.inittm`, `.maxtm`, `.mxe`, `.mass`, `.discharge`, `-NNNN.wd`; and, only when a breach file is set, `.bed` and `.pool`), so it
plugs into the Runner as an engine of its own.

**Choosing it (Runner 3.22.0, Screening 0.21.0):** the Runner's run tools have "Flood engine"
(LISFLOOD-FP, GPU engine, or — Runner 3.23.0 — GPU engine, shock-capturing), and the words `gpu`
(ACC) and `shock` / `gpu-fv` (the FV scheme) work wherever a LISFLOOD-FP executable is asked for
(also CLI `model.lisflood_exe`). Screening tool 7 has engine "GPU engine". On a Mac with a
Metal GPU it runs there; elsewhere on the CPU build of the same kernels (needs a C++ compiler).
`DAMSAFETY_MF_BACKEND=metal|cpu` forces one. Screening holds a copy of this folder's engine files
(`DamSafety_Screening/core/metalflood`, checked byte for byte by its tests).

Both are GPU engines, not LISFLOOD-FP: reports, the run manifest and the classification record
name them and say so. Confirm a final hazard classification with a LISFLOOD-FP run.

## Files

| File | What it is |
|---|---|
| `kernels.metal` | The ACC scheme, as six Metal compute kernels (one thread per cell or face). |
| `kernels_fv.metal` | The shock-capturing HLLC finite-volume scheme, as four Metal kernels. |
| `mf_shim.h`, `cpu_kernels.cpp`, `cpu_kernels_fv.cpp` | The CPU build: the same `*.metal` kernels compiled as C++ (one core). |
| `backends.py` | `MetalBackend` / `CpuBackend`, parameterised by a `Spec` (`FLOOD_SPEC` or `FV_SPEC`): one Metal/`ctypes` and one C++ build path, shared by both schemes. |
| `engine.py` | ACC driver: reads the deck, runs batches of steps, writes the results. `run_par()` is the same call as `builtin_lisflood.run_par()`. |
| `engine_fv.py` | FV driver: the same deck and result files, the HLLC scheme. `run_par()` is the same call. |
| `cases.py` | Synthetic valley decks for the tests and the speed test. |
| `bench.py` | The speed test (GPU, CPU build, LISFLOOD-FP if found), with `--profile`. |
| `cli.py`, `boann.py`, `version.py` | The standalone command line, its launcher, and Boann's own version number. |
| `kernels_acc9.metal`, `cpu_kernels_acc9.cpp`, `cpu_kernels_acc9_f32.cpp`, `acc9_backend.py`, `engine_acc9.py` | The Boann 9 local-inertial engine (`--solver acc9`), written clean-room from the Boann 9.0 spec: see the section below. |
| `bc9.py` | The Boann 9 boundary loader (edges, points, series, gauges, breach notch), written fresh from the same spec. |

Nothing to install on a Mac: Metal compiles the kernel source at run time, and the framework is
called with `ctypes` (no PyObjC, no Xcode). It needs a Mac with a Metal GPU (Apple silicon; no
float atomics are used, so the paravirtual GPU of a macOS virtual machine works too). The CPU build needs a C++ compiler (`c++`, `clang++` or
`g++`); it is compiled once into `~/Library/Caches/DamSafety/metalflood` (macOS) or
`~/.cache/DamSafety/metalflood`.

## Run it

**As a program of its own (Runner 3.62.0, Boann 1.0.0)** - no QGIS, only Python 3 and numpy:

```
python3 boann.py run DECK.par [--solver acc|fv|fv2|dg2|subfv|nit] [--backend auto|metal|cpu]
                              [--no-limiter] [--progress] [--quiet] [--stats-json stats.json]
                              [--profile]
python3 boann.py check        # the device a run would use here
python3 boann.py solvers      # the solvers and the Runner engine words that pick each
python3 boann.py version      # Boann's version (version.py) and each solver's
```

`boann.py` loads this folder as a package named `boann`; nothing here imports from outside it
(`cli.py`, `tests/test_boann_cli.py`). The sub-grid-channel solver (`sgc`) was retired in Boann
8.8.0; `--solver sgc` now stops with a pointer to the sub-grid local-inertial solver. Boann's version is recorded in the Runner's `run_manifest.json`
as `software.boann`.

From inside a plugin (and the older ACC-only form):

```
<python with numpy> -m nd_breach_runner.core.metalflood run.par [-backend metal|cpu] [-v]
<python with numpy> -m nd_breach_runner.core.metalflood.engine_fv run.par [-backend metal|cpu] [-v]
<python with numpy> -m nd_breach_runner.core.metalflood.bench [--size small|medium|large]
```

(`nd_breach_runner` is the repository's test alias for `DamSafety_Runner`; inside QGIS it is
`DamSafety_Runner.core.metalflood`.)

## Standalone products (Boann 9.2.0)

`boann.py run` writes these beside the engine's result grids (`outputs.py`, numpy and the standard
library only). The engine's own files do not change.

| File | What it holds |
|---|---|
| `<resroot>_peak_depth.tif`, `_peak_speed.tif`, `_peak_depth_x_velocity.tif`, `_arrival_time.tif`, `_time_of_peak.tif`, `_peak_wse.tif` (and `_final_bed.tif`, `_coarse_*.tif` when the run writes those grids) | Tiled, deflate-compressed float32 GeoTIFF with the coordinate system, nodata -9999 and units; BigTIFF past 4 GB. |
| `<resroot>_mass.csv` | The mass log with headers, running inflow / outflow / rain totals and the cumulative volume error in per cent. |
| `<resroot>_extent.geojson` | Polygons of the peak depth by class (`extent_depths`, default 0.001 0.3 0.6 1 2 3 m). |
| `<resroot>_arrival.geojson` | Polygons of arrival-time bands (`arrival_bands`, default 0.25 0.5 1 2 4 8 12 24 48 h). |
| `<resroot>_results.nc` | Only when asked for (`nc`): the peak grids in one CF-1.8 NetCDF (classic, 64-bit offsets). |
| `<resroot>_run.json` | Always: Boann and solver versions, device, command, the case's settings, every input file with its SHA-256, every output with its SHA-256, the CRS, the mass balance, the smallest time step and when, and warnings (volume error over 1 %, clipped water over 0.1 %, no coordinate system). |

Case keys: `crs` (`EPSG:26914`, `26914`, WKT, or a path to a .prj; without it a `.prj` beside the
DEM is used), `outputs` (`tif`, `csv`, `geojson`, `nc`, `all` or `none`; default
`tif csv geojson`), `extent_depths`, `arrival_bands`. `--outputs` on the command line overrides
`outputs`. The GeoJSON polygons are traced cell by cell (cells that touch only at a corner are
separate polygons; every ring is simple) in the case's own coordinates, named in the file's `crs`
member. The NetCDF names its CRS with WKT, built in for WGS 84 / NAD83 geographic and their UTM
zones, or taken from the `crs` key's WKT or .prj.

## Time-sampled products (Boann 9.3.0)

While `boann run` writes products, the acc9, FV1 / FV2 / DG2 and NIT engines hand their state to
`tracker.py` at the first batch end at or after every `sampleint` seconds (default 60). Sampling
never shortens a step or a batch, so the engine's own files are byte for byte the same; the times
below are good to the larger of `sampleint` and one batch (at most 64 steps), and run.json gives
the largest gap. The old ACC engine (`--solver acc` until 9.0) and sub-grid FV do not sample.

| File | What it holds |
|---|---|
| `<resroot>_arrival_<d>m.tif`, `_duration_<d>m.tif`, `_recession_<d>m.tif` | For each depth d of `arrival_depths` (default 0.001 0.3 0.6 m): first time at or over d, time spent at or over d (trapezoid between samples), and the time it fell back under d for the last time (NODATA while still over at the end); hours. |
| `<resroot>_results.nc` | With `nc`: depth, water surface, east and north velocity every `ncint` s (default `saveint`, else about 96 frames), plus the peak grids; CF-1.8. |
| `<resroot>_points.csv` | `pointfile` (`name, x, y` per line): depth, water surface, u, v and speed at each point's cell. |
| `<resroot>_flowlines.csv` | `flowlines` (GeoJSON LineStrings with a `name`, or text lines `name x1 y1 x2 y2 ...`): discharge across each line, positive from its left to its right as drawn. The line is snapped to cell edges and sums the engine's own face fluxes, so it books the water the engine moves (on the test valley it matches the engine's section gauge within 0.2 %). NIT's lines follow its coarse cells. |

Velocity is the cell's discharge over its depth (none under 1 cm); NIT's is the coarse cell's,
spread over its fine cells, while depths are the fine grid's.

## Restart files and ensembles (Boann 9.4.0)

`restartint <s>` in the case makes acc9, FV1 / FV2 / DG2 and NIT write `<resroot>.restart.npz`
every that many simulated seconds (written whole, then renamed, so a crash never leaves half a
file). `boann run CASE --restart results/run.restart.npz` (or `restartfile` in the case) picks the
run up there: the result files, the logs and the time-sampled products are byte for byte those of
an uninterrupted run. The file records Boann's version, the solver, the grid and the SHA-256 of
the case file, and is refused for anything else. Runs with a breach file do not write one.

`boann ensemble CASE --vary nscale=0.8,1,1.2 --vary qscale=0.75,1,1.25 --solver fv` runs every
combination (or the rows of `--members members.csv`), each member in `<out>/<name>/` with its own
case file. `nscale` multiplies every Manning n (fpfric and the manningfile grid), `qscale` every
QVAR inflow series; any other key replaces that case key. Then, with every member weighted the
same:

| File | What it holds |
|---|---|
| `ensemble_prob_<d>m.tif` | Share of members whose peak depth reaches d, for each `--depths` (default 0.001 0.3 0.6 m). |
| `ensemble_peak_depth_p10 / p50 / p90 / max.tif` | Percentiles and envelope of peak depth (dry = 0). |
| `ensemble_arrival_p10 / p50 / p90.tif` | Percentiles of arrival time in hours; a member that never wets the cell counts as never (NODATA). |
| `ensemble.json` | The members, their settings, wall time, mass error and wet area, and every map with its SHA-256. |

## Where the time goes (Runner 3.80.0, Boann 5.2.0)

`--profile` on `boann.py run` and on the speed test (or `DAMSAFETY_MF_PROFILE=1` for a run from
the plugin) reports where a run's time went. It changes no result: every result file is byte
for byte the same with it on (`tests/test_boann_profile.py`, on the CPU build and on the GPU).

```
python3 boann.py run DECK.par --profile --stats-json stats.json
python3 -m nd_breach_runner.core.metalflood.bench --size medium --case diagonal --profile
```

| Number | What it is | What it decides |
|---|---|---|
| Python encoding, s and us a step | Wall time building and committing each batch's command buffer. The GPU is idle for it. | Whether to overlap encoding with GPU work, or encode less (fewer dispatches a step). |
| GPU's own time, us a step | `GPUEndTime - GPUStartTime` of each batch's command buffer. | The base every GPU-side change is measured against. |
| GPU time by kernel | The first 2 steps of each batch go one kernel per command buffer (Apple GPUs sample counters at pass boundaries only). Each buffer costs the GPU a fixed time whatever it holds (on the CI Mac, more than a whole batched step), so read the **net** columns: the time above the cheapest one-thread kernel's. | Which kernels a fusion would be worth. |
| The window's share of the grid | The wet bounding box plus its margin, over the grid. | |
| Wet share of the window | Cells holding water, of the cells the kernels run. | How much any dry skip could save at best. |
| Tiles 16 / 32 / 64 | Cells in the tiles that hold water or touch a tile that does. | What a dry-tile skip on the GPU would still run, by tile size. |
| Row ranges | Cells in each row's column range under the CPU dry-cell skip's rule (an estimate from the water alone: 14.6% against the 13.5% the real skip ran on the speed test's small diagonal valley). | What the CPU dry-cell skip would still run, for the solvers that do not have it. |
| Dry-cell skip ran (CPU build, ACC) | The cell updates the kernels really ran, over the window's. | What the skip of Runner 3.76.0 saves on this deck. |

The host's times are kept on every run (`stats["profile"]`, mode `basic`); the GPU's times and the
wet shares only with the profile on (mode `full`), since they cost a little: the split steps add
command buffers, and the wet look reads the window (it is skipped while it would cost more than
2% of the run). The speed test's `--case diagonal` (a corner-to-corner valley: the window is
mostly dry ground) and `--case compact` (a breach on a closed plain: the window is mostly water)
are the two ends.

`DAMSAFETY_MF_TG=WxH` sets the Metal threadgroup size of every kernel in place of the default
(the execution width by up to 8 rows), for A/B speed tests. The kernels use no threadgroup
memory, so the grids do not change; the outflow and clipped totals are summed per SIMD group
before rounding, so the `.mass` file's totals can move by a rounding unit.

## The GPU's dry-tile skip (Runner 3.90.0, Boann 5.5.0)

The ACC engine on the Apple GPU leaves out the dry ground of its wet window, as the CPU build's
dry-cell skip (Runner 3.76.0) does on the CPU. Before every `SKIP_CHUNK` = 8 steps three small
kernels redraw the window's 16 x 16 tiles: `k_tclear` clears them, `k_tseed` marks each tile that
holds water, a face still carrying flow (`qxo` / `qyo` / `vxf` / `vyf` not 0) or a source, and
`k_tgrow` turns on every marked tile and its 8 neighbours. The grid kernels then return at once
in a tile that is off (a face is in the tile of the cell east or south of it). The first redraw
of a batch reads every cell. After that, still in the same batch, `k_tseed` does not re-read a
cell in a tile that was off (water cannot have reached it); thread (0, 0) still marks every
source. `k_tclear` still runs.

Why the answer is the same bit for bit: water moves at most one cell a step, so in a chunk it
reaches at most `SKIP_CHUNK + 1` = 9 cells from where it was. A tile that is off is at least 17
cells from anything marked, so its cells stay dry and its faces carry exactly 0, which is what
the whole window computes there. The outflow (`k_limit`) and clip (`k_cont`) sums are added per
SIMD group before rounding; the left-out cells stay in their groups with 0, so the groups add the
same numbers in the same order. Rain wets every cell, so a deck with rain runs the whole window.

`DAMSAFETY_MF_TILES=0` turns it off (the time changes, nothing else). The profile reports the
cell updates the skip ran (from each batch's last tiles: an estimate). On Lake Delhi at 30 m
(M2 Pro, Nick's profile 2026-11-24) the 16-cell tiles keep 19.9% of the window, and the five grid
kernels are about 97% of the GPU's time a step, so the GPU step should take about half as long.

`DAMSAFETY_MF_CPU_TILES=1` runs the same tile kernels on the CPU build in place of its own skip,
so the cloud can check the rule without a GPU. `tests/test_boann_gpu_tiles.py`: the CPU build
with the tiles against the whole window, every result file (the `.mass` log too) byte for byte, on
the diagonal valley of the CPU skip's test (open edges, a NoData hole, a far pond, a draining
film) and a 300 x 450 valley (the tiles ran under 60% of the window's cell updates); rain turns
the tiles off; on a Mac (the Metal CI job) the GPU with the skip on against off byte for byte,
and the GPU against the CPU build.

## The scheme, and how it follows LISFLOOD-FP 8.3

Per step: `dt = min(initial_tstep, cfl dx / sqrt(g h_max))`; every face
`q = (θ q + (1-θ)/2 (q_up + q_down) - g h_f dt dS) / (1 + g dt n² |q_vec| / h_f^(7/3))` with
`h_f = max(η) - max(z)` (no flow at 1 mm or less, `h_f` capped at 10 m); FREE edges as
LISFLOOD-FP's with no slope given; continuity; then the running maxima. This is the published
local-inertial (ACC) scheme - Bates, Horritt & Fewtrell (2010), *J. Hydrol.* 387:33-45, with the
theta-weighted flux of de Almeida et al. (2012), *Water Resour. Res.* 48:W05528 - here read directly
from LISFLOOD-FP 8.3's source (`fp_acc.cpp`, `iterateq.cpp`, `boundary.cpp`, `util.cpp`) so the
kernels reproduce 8.3's exact behaviour. Where the numpy built-in engine
(`core/builtin_lisflood.py`) differs:

- **2-D friction** (`|q_vec|` from the face's discharge and the mean of the four crossing faces),
  LISFLOOD-FP's default since version 8; `1Dfriction` in the `.par` turns it off.
- **`theta` and `cfl`** from the `.par` (the Runner's damped rerun writes `theta 0.7`, `cfl 0.5`),
  with LISFLOOD-FP's fallback to the semi-implicit value where the centred one flows uphill.
- **Velocity** as LISFLOOD-FP records it for `.maxVc`: each face's new discharge over the flow
  depth it was computed with, the cell's value from its largest x and y face speeds.
- **Maxima and arrival** only for water deeper than 1 mm and from the first step on (a
  start-depth pond's initial depth is not a maximum).
- **Inflow** taken at the start of each step, the last value held after the series ends.
- Steps are never cut to land on an output time; outputs are written when the time passes them.

Kept from the built-in engine: the donor-cell limiter (a cell never sends more water than it
holds, so no water is created by clipping negative depths; LISFLOOD-FP clips instead), and
FREE applies to a whole edge (the Runner always writes whole edges).

**Water-level (stage) boundary** (Boann 6.8.0, ACC / FV1 / FV2 / DG2). The `.bci` lines
`W <y1> <y2> HFIX <level>` and `W <y1> <y2> HVAR <series>` (likewise `N`, `S`, `E`, with x for
`N` / `S`) hold the edge cells they cover at a water-surface elevation in the DEM's datum; an HVAR
series is a `.bdy` series of levels (`value time`, not multiplied by the cell size). The cells a
line covers are LISFLOOD-FP 8.3's (its boundary index from the coordinate range, the end
exclusive), and the last line covering a cell wins; a FREE line still frees its whole edge and
also takes its cells back from an earlier water-level line. ACC drives the edge face with
LISFLOOD-FP's acceleration boundary (`boundary.cpp`: `hflow = max(h, level - z)`, the surface step
over `dx`, 1-D Manning). FV1 / FV2 / DG2 (Boann 8.5.0, restated from the Boann 9 spec's edge
table, Toro 2001) put a ghost cell outside the face: depth `max(0, level - z)` over the edge
cell's bed, normal velocity from the outgoing Riemann invariant (`u_g = u + 2(sqrt(g h) -
sqrt(g h_g))` in the outward direction; supercritical outflow copies the cell; a dry ghost or a
dry edge cell is at rest), and the same HLLC flux as an interior face lets water in or out. Water in through the edge is booked as inflow (`Qin`, injected volume),
water out as edge outflow, so the mass balance closes. A point water level (`P x y HFIX`) is
refused, and the sub-grid engines (sub-grid FV, sub-grid local inertial) refuse a deck with a
water level rather than run the edge as a wall. EA 2D benchmark Test 1 (a water level on the west
edge filling a disconnected pond) runs with it. No buffer was added: the faces ride in
`s_cell` / `s_series` after the point sources and each step's levels in `src` past its cells, so a
deck without a water level allocates and runs exactly as before.

Arithmetic is float32 (Apple GPUs have no float64). Bed elevations are stored relative to the
lowest cell and the water-surface slope is formed as `(z_r - z_l) + (h_r - h_l)`, so depths keep
about 1e-5 m of resolution; volumes are summed in float64 on the host.

The kernels run only on the wet part of the grid plus a margin wider than one batch of steps
(the front moves at most one cell a step); the host looks in after each batch (up to 64 steps)
for output times, the wet box and progress. A window as big as the grid gives the same numbers
bit for bit (test).

## The inflow-aware time step (`sourcecfl`, Runner 3.104.0, Boann 6.13.0)

Opt-in, for ACC and the sub-grid local-inertial engine: `sourcecfl` in the `.par` (the Runner's
CLI `model.source_cfl`, written only for those two Boann engines). LISFLOOD-FP 8.3's step,
`cfl dx / sqrt(g h_max)`, looks only at the deepest water. A large point source pushes water out of
its cell faster than that, and at fine cells a breach inflow overshoots its cells and checkerboards
the valley downstream while the mass balance stays closed (so the Runner's mass check cannot see
it). With `sourcecfl` the step is also held, at every source cell, to

    dt <= cfl dx / (q / h_s + sqrt(g h_s)),   q = Q / dx,   h_s = max(depth, (q^2 / g)^(1/3))

(`mf_src_dt` in `kernels.metal`, in the one-thread `k_begin`. NIT ignores the word: it always
counts the step's inflow as available water). It
cuts the step only while a source pours in faster than the deepest water's wave speed and moves
only the source cells and their near field. Off, nothing changes.

Lake Delhi 2010 at 10 m (Runner deck, n 0.05, 4.59 M cells, 9 breach cells, a 5 h window around
the 140,900 cfs peak; CPU build, 2026-11-28; reference CFL 0.5, which CFL 0.35 matches):

| Run | Steps | Deepest | Checkerboard cells (#504 rule) | Depth gap p99 |
|---|---|---|---|---|
| CFL 0.7 (LISFLOOD-FP default) | 37,125 | 38.31 m | 2,312 | 15.5 m |
| CFL 0.5 | 34,112 | 13.55 m | 0 | 0 |
| CFL 0.7 + `sourcecfl` | 28,567 | 13.55 m | 0 | 0.001 m |

Before the breach (26,000 cfs through the same cells) CFL 0.7 put 14.9 m in the breach cells
against 6.2 m converged; with `sourcecfl`, 6.2 m in 21,482 steps. Adaptive theta (Sridharan et al.
2020), a Froude cap and a step from `|u| + sqrt(g h)` were tried on the same window and did not
match the converged flood. On a shallow plain fed by one large source cell the bound can take
about twice the steps of plain CFL 0.7 (`tests/test_boann_source_cfl.py`: 500 m3/s into one 10 m
cell; the source cell 2.2 m against 1.93 m converged and 5.0 m plain, every other cell to the mm).

## The advection term (`advection`, Runner 3.115.0, Boann 8.1.0)

Opt-in, for ACC only: `advection` in the `.par` (the Runner's CLI `model.acc_advection`, written
only for Boann ACC). LISFLOOD-FP's local-inertial scheme leaves the advection (convective
acceleration) terms out of the momentum equation. That is safe on a slow floodplain, but in a
steep winding ravine ACC then runs about twice as fast as FV1 and holds a quarter to a third less
water: it follows the local surface slope round each bend instead of carrying momentum into the
outside bank. With `advection` each face update also carries last step's discharge with the flow,
first-order upwind, with the face's own share implicit:

    q_new = (q + cx q_xup + cy q_yup - g h_f dt dS) / (1 + cx + cy + friction)
    cx = |u| dt / dx,   cy = |v| dt / dx,   u = q / h_f,   v = (mean of the 4 crossing faces) / h_f

`q_xup` is the next face upstream along the flow axis and `q_yup` the next parallel face upstream
across it (`mf_adv_x` / `mf_adv_y` in `kernels.metal`). Without the push this is a weighted mean of
the face's and the upstream discharges, so it cannot create momentum or run away at any step. Each
face carries a weight from two linear ramps, by depth (1 at 1.5 cm, 0 at 0.5 cm) and by bed step
against its flow depth (1 at a quarter, 0 at three quarters; at a drop the face depth is the depth
over the lip, not the jet's); a term carries the weights of both its faces, and edge and NoData
faces have none. Ramps rather than on / off switches: with switches a face hovering at a
threshold flipped the whole term on float round-off, so a 1e-6 change of inflow, or the OpenCL
build on PoCL, moved single cells by about 3 cm; with the ramps that sensitivity is plain ACC's,
and an Intel Arc 140T matches the CPU build to microns. The time step stays LISFLOOD-FP's. Off, nothing changes (every result file
byte-identical).

Synthetic ravines of the round 4 outside review (6 km ravine, 40 m channel cut 3 m into a 500 m
floor, then a 6 km plain; 4 m cells, 6 h, the Soukup breach hydrograph, n 0.05; CPU build,
2026-12-01). Peak water volume in the ravine against FV1:

| Deck | ACC | ACC + `advection` |
|---|---|---|
| Bends (about 50 m radius) and 2 m drops | 0.75 | 0.90 |
| Bends, smooth slope | 0.75 | 0.90 |
| Straight, 2 m drops | 0.95 | 0.97 |

On the bends-and-drops deck the term also brings the front and the depths back toward FV1: wetted
area 577 ac (ACC 402, FV1 548), median peak depth 0.89 ft (0.63, 1.10), arrival at mile 3 1.42 h
(1.31, 1.51) and at mile 7 3.84 h (3.53, 3.92), peak speed at mile 2 11.6 ft/s (16.1, 8.3), for 5 %
more steps than ACC (FV1 takes twice as many). On the straight deck with drops it removes ACC's
overspill below the drops (wetted area 70 ac against ACC 175 and FV1 62; no cells over 5 m deep,
ACC had 7,794; cells over 8 m/s 264, ACC 8,104). Mass error at 6 h under 15 m3. The ramps
give the same volumes and arrival times as the first version's switches on all three decks.

Rejected on the same decks: an explicit conservative flux form, `d(q u)/dx + d(q v)/dy` (matched
FV1's volume, 1.03, but built 15 m depths and 100+ m/s spikes on the ravine floor), and a step held
to `max(|V| + sqrt(g h))` (about 3x the steps). The sub-grid local-inertial engine has no
advection term.

## The Boann 9 local-inertial engine (`acc9`, Boann 8.7.0)

A preview of the ACC engine Boann 9.0 ships, beside `acc`, written clean-room from the signed
Boann 9.0 clean-engine spec, Segais's clean-room core and the papers it cites (Bates, Horritt &
Fewtrell 2010; de Almeida, Bates, Freer & Souvignet 2012). Its authors did not open the 8.x ACC
kernels or the other model's source; it was compared with Boann 8.4 by running both on the same
decks. `python3 boann.py run DECK.par --solver acc9 [--backend cpu|metal|opencl]`.

- **One kernel source, three builds.** `kernels_acc9.metal` runs on Metal and OpenCL in float32,
  and is compiled as C++ in float64 (`cpu_kernels_acc9.cpp`), which is the reference and the CPU
  engine, and in float32 (`cpu_kernels_acc9_f32.cpp`) to check the GPU arithmetic without a GPU.
  On the CPU every total is summed per row, then in row order, so a run is the same bit for bit on
  any number of cores. On a GPU the totals use fixed-point atomics.
- **Step** (spec order): dt from the last state, alpha dx / max(sqrt(g h) + |u|), cut to land
  on the next knot, snapshot, bed update or sim_time; every series at mid-step; every face from the
  old state ([A12] weighting, semi-implicit Manning friction, no flow up the surface gradient,
  FREE / HFIX / HVAR edges); the positivity limiter with the step's point inflow and rain counted
  as the cell's water; continuity; point inflows in deck order; rain; the clamp at 0 (reported);
  point levels; maxima and arrival.
- **Deck keywords** as the Runner writes them. A deck without `theta` runs theta 1 (the Runner
  writes the line only for theta < 1); cfl defaults to 0.7 and is capped there. `advection` and
  `sourcecfl` are not part of this engine (noted in the log).
- **Window.** Each batch runs on the box of wet cells (plus sources and level edges) grown by the
  batch's step count; it only grows. Rain runs the whole grid.
- **Dry-tile skip** (every backend). The grid is cut into 8 x 8 tiles; `k_obs` stamps a tile
  when one of its cells is wet, and a step runs only the tiles whose 3 x 3 block was wet in the
  step's starting state or the one before it (`k_tiles`). A face carries water only when the cell
  on its higher side is wet, so a skipped tile's faces are the 0 a full step would write: the
  result is the same bit for bit with the skip off (`DAMSAFETY_ACC9_SKIP=0`; tested). Tiles with
  a point source or a level edge always run; rain runs every tile. The CPU build leaves skipped
  tiles out of the loop entirely, hands rows to cores a few at a time, and stores a row total
  only where it is not 0. The friction power h^(-7/3) is a division-free Newton inverse cube
  root. DWR-2801 30 m 24 h on 4 cloud cores: 81 s before, 30 s now (Boann 8.4 `acc` 27 s; acc9
  takes 17 % more steps because its time step counts the flow speed).
- **Six GPU launches a step** (`k_head`, `k_tiles`, `k_faces`, `k_scale`, `k_update`, `k_obs`).
  On an Intel Arc under Windows a launch costs more than the work in it (about 50 us), so the
  step's single-thread end and start share `k_head`, and everything a cell does after the limiter
  (face scaling, continuity, its point inflows, rain, clamp, point levels) is `k_update`; point
  volumes go through `sdh` and are summed in deck order, so the results are the same bits as the
  eleven-launch version. A batch is sized to the next event or mass row, so few steps are
  launched past its end.
- **Checked** (`DamSafety_Runner/tests/test_boann_acc9.py`, and black-box DWR-2801 30 m 24 h
  against Boann 8.4: max depth P99 1 mm, P99 3 mm beyond 300 m of the breach, breach inflow cells
  the same at cfl 0.5 and 0.7).

## Checks (cloud, CPU build of the kernels, 2026-11-18)

| Case | vs LISFLOOD-FP 8.3 (same deck) | Built-in numpy engine, same deck |
|---|---|---|
| Test valley, 3 h | depth MAE 4 mm, CSI 1.00 at 0.1 m, max velocity 6.03 vs 6.02 m/s, arrival MAE 0.001 h | depth MAE 78 mm, CSI 0.95, max velocity 87 m/s (spike) |
| Same, `theta 0.7`, `cfl 0.5` | depth MAE 9 mm, CSI 1.00 | depth MAE 266 mm, CSI 0.83 (ignores theta and cfl) |
| DWR-2801, 30 m, 24 h | CSI 1.000, depth MAE 0.001 ft, P99 velocity equal, arrival MAE 0.001 h | CSI 0.92, MAE 0.080 ft, max velocity 247 ft/s |
| Lake Delhi 2010, whole Runner, 30 m, 48 h | 8 USGS high-water marks: mean +2.06 ft, largest +3.69 ft, as LISFLOOD-FP; max depths within 0.003 ft | |

The breach inflow cell matches LISFLOOD-FP by default (2801 at peak: 3.32 m, the same to the mm).
LISFLOOD-FP's DryCheck caps a cell's outflow at the water it held at the start of the step and adds
the point source after, so the breach cell empties and refills every step: its depth is Q dt / dx^2,
which with the CFL step is (cfl Q / (dx sqrt(g)))^(2/3) and changes with cfl (3.32 m at 0.7, 2.65 m
at 0.5). This engine follows that order unless `physicalinflow` is set in the `.par`: then k_scale
counts the step's inflow as available water (the `inflow_lf_order` Param gates the `src[i] * dt`
term in `avail`), the cell settles where outflow balances inflow (2.09 m here) the same at any cfl -
a mass-conserving order that differs from LISFLOOD-FP at the breach cell and its next cells by up to
0.2 m, under 4 mm beyond about 300 m.

## NIT, the sub-grid local-inertial scheme (`--solver nit`, Boann 8.6.0)

The local-inertial scheme run on **coarse cells that keep the DEM's detail**, after Nithila Devi
and Kuiry (2024, *Water Resources Research* 60, e2023WR035334), written clean-room from the Boann
9.0 clean-engine spec and Segais's NIT. It replaced the 3.79-8.4 sub-grid local inertial in 8.6.0:
`--solver subli` and the Runner's `gpu-subli` now run NIT (the CLI prints a deprecation note).
The deck's DEM is the fine grid; `subgrid <r>` (1 to 16, default 4) makes each solver cell r x r
DEM cells.

- **Volume tables.** A cell's volume is `a_f sum max(eta - s_k, 0)` over its sorted fine beds; the
  level is the exact inverse (no fit), so a lake at rest stays at rest bit for bit in float64.
- **Faces.** Each of a face's r sub-edges has a sill, the higher of the two pixels across it. The
  face level is the higher cell level, lowered on a slope by half the upstream cell's mean-bed fall
  (`facerule slope`, default; `facerule subedge` = no drop). Conveyance is the sum over the
  sub-edges, `K = sum d^(5/3) w / dx`, with the semi-implicit Manning friction.
- **Hidden barriers** (on; `nitcrests 0` turns it off): a road or levee crest a sub-cell path
  climbs over between two coarse cells is raised into the face sills when it stands 0.15 m or more
  above the lowest path (`nitcrestheight`).
- **Channel sinuosity** (off; `nitsinuosity 1`): n x sinuosity^1.5 in channel cells. Off by default
  because on Lake Delhi it raised the surveyed marks by 0.45 ft (the fine pixels already hold the
  meander).
- **Time step** `alpha dx / max(sqrt(g h) + |u|)`, alpha = min(cfl, 0.7), also held by each wet
  face's storage; the step's inflow counts as available water, so a breach cell's depth does not
  depend on cfl. Not for in-terrain breaches (`breachfile` is refused).
- One kernel source (`kernels_nit.metal`) runs float32 on the Apple GPU and float64 on the CPU
  (`cpu_kernels_nit.cpp`; `cpu_kernels_nit_f32.cpp` is the float32 CPU build the tests compare).
  Reductions run row by row, so the CPU build equals one core bit for bit at any thread count.

| File | What it is |
|---|---|
| `nit_tables.py` | Volume tables, face sills and crests from the fine DEM. |
| `nit_ref.py` | The float64 reference step (the kernels equal it to 1e-10 m). |
| `kernels_nit.metal`, `cpu_kernels_nit.cpp`, `cpu_kernels_nit_f32.cpp` | The kernels. |
| `nit_backend.py` | Params, buffer layout, dispatch plan; Metal float32, CPU float64. |
| `nit_terrain.py`, `cpu_nit_flow.cpp` | Hidden-barrier scan and channel sinuosity. |
| `engine_nit.py` | The driver: reads an ordinary deck, writes the usual result files at the DEM cell. |

**Outputs** are the usual files at the deck's own cell: depth and level per fine pixel from the
coarse cell's highest level; arrival per fine pixel (the first time the coarse level stands
`inittm_depth` over that pixel); velocity and time of peak of the coarse cell. `nitcoarse` also
writes the coarse `.coarse.max` / `.coarse.inittm`.

**Checks (cloud, CPU build, 2026-12-04).** Lake Delhi 2010, 30 m deck, r = 4, n 0.06, 48 h,
observed breach; model minus surveyed at the 8 marks below the dam (feet):

| Run | Mean | Mean size | Largest |
|---|---|---|---|
| old SGC | +1.20 | | |
| old sub-grid local inertial (8.4) | +1.60 | 1.60 | +3.29 |
| NIT (8.6.0 defaults) | +1.39 | 1.43 | +3.20 |
| NIT with sinuosity on | +1.84 | 1.93 | +3.82 |
| NIT, crests and sinuosity off, `subedge` | +1.18 | 1.26 | +2.89 |

At n 0.05 (the CI gate's case) NIT scores +0.56 mean, 0.86 mean size (old: +0.76, 0.94).

DWR-2801 (Absaraka) 30 m deck, 12 h, against Boann FV1 on the same 30 m deck (CSI at 0.1 ft /
1 ft, median arrival difference): plain ACC 0.742 / 0.865, +21 min; old sub-grid local inertial
r = 4 0.657 / 0.731, -52 min; NIT r = 4 0.611 / 0.718, +7 min; NIT `subedge` 0.689 / 0.776,
-69 min. NIT wets less than FV1 at 30 m (1,904 vs 2,472 ha) where the old engine wet more
(2,653). FV1 at 30 m over-wets this plain about twice against FV1 at 10 m (Segais, 2026-12-04),
so the 10 m reference is the one to judge by; it has not been run for NIT yet.

The
spec gates are tests in `DamSafety_Runner/tests/test_boann_nit.py`: lake at rest with every edge
kind, closed-box mass, FREE / HFIX / HVAR / inflow / rain balance, breach cell depth at cfl 0.5 vs
0.7, Manning normal depth at r = 1, kernel = reference, 1 vs 4 cores bit for bit, float32 within
1 cm of float64, and the Metal GPU against the CPU build (macOS CI).

## Not done (phase 2 and later)

- Speed: one command buffer per batch, six dispatches per step encoded from Python; an
  indirect command buffer or kernel fusion would cut the host cost on small grids.
- The CPU build runs on several cores with OpenMP where the compiler has it (on a Mac, the
  performance cores only by default, Runner 3.89.0; `DAMSAFETY_MF_THREADS=N` picks N, 0 = every
  core). The thread count never changes a result. It exists to run the kernels where there is no
  Apple GPU, not to replace LISFLOOD-FP.
- Shock-capturing finite-volume scheme for steep dam-break fronts.

## The shock-capturing FV scheme

The full 2-D shallow-water equations in conserved form (`h`, `hu`, `hv`), first order in space,
forward Euler in time:

- **Audusse et al. (2004) hydrostatic reconstruction** at each face
  (`h*_L = max(0, η_L − z_face)`, `h*_R = max(0, η_R − z_face)`, `z_face = max(z_L, z_R)`): this is
  what keeps a lake at rest and keeps depths non-negative across a wet/dry front.
- **HLLC** approximate Riemann flux (Toro) with Einfeldt-style wave speeds; the tangential
  momentum rides the contact (HLL would smear the shear).
- The **Audusse bed source** `½ g (h² − h*²)` added per face so still water stays still.
- **Surface reconstruction for thin films on slopes (FV1, Boann 8.9.0)**, Xia, Liang, Ming & Hou
  (2017, *Water Resources Research* 53:3730), as in their HiPIMS / SynxFlow GPU code. Where a thin
  film runs down a slope whose bed step per cell is taller than the film, plain Audusse makes every
  face a small dam break onto a dry bed and loses the slope force, so sheet flow sits at a depth set
  by the depth alone (Delestre et al. 2012): rain on a 2 % plane came out 28 % too shallow, on a
  30 % slope 66 % too deep. SRM splits each bed step into the part the two cells' minmod bed slopes
  explain and the unresolved jump; only the smooth part may raise a face depth, and only toward the
  lower water surface, so a pond below a wet crest or a sharp embankment still sees Audusse's wall
  and no water climbs a step. The bed term per side is `½ g (h* + h)(z_face − δz − z)`, which is
  Audusse's term exactly when nothing is raised, so a lake at rest is untouched bit for bit. Now:
  2 % plane +0.4 to +3 %, 30 % slope +1.6 % (output rounding 0.5 mm). Deep flow on a resolved
  slope moves by O(bed step) toward the exact answer (a 1-D normal-depth check: Audusse +2.5 %,
  SRM 0.0 %). At a shoreline (one side much shallower) the smooth-slope clip fades with the depth
  ratio across the face, so still water at a sloping edge does not start a false current. The face
  kernel stores both sides' normal momentum flux plus bed term (`fxhu`/`fxs` on x faces,
  `fyhv`/`fys` on y faces); FV2, DG2 and sub-grid FV keep plain Audusse. **Boann 8.10.0:** the
  raise fades out in still deep water, where it let two cells hold a surface step of up to the
  resolved bed rise with no restoring force (a still 1.5 m pond over 4-9 cm bed pits drifted
  1.1 cm in 3 h in float32). It is kept in full while the shallower side is within 3 face bed
  steps of depth or either side moves at Froude >= 0.1, and is gone from 6 steps and Froude
  0.05 (`mf_froude`); thin films and deep sheet flow keep the 8.9.0 answer.
- **Implicit Manning friction (Boann 8.9.0)**, also in FV2, DG2 and sub-grid FV: the friction
  factor solves `cf² − cf = a` with `a = g n² dt |u*| / h^(4/3)`, i.e. `cf = (1 + √(1 + 4a))/2`.
  The old semi-implicit `cf = 1 + a` took the speed from the friction-free predictor, so it
  over-damped whenever friction was strong (thin films on slopes, long steps). Unconditionally
  stable as before. A velocity desingularisation floor far finer than the 1 mm output "dry" keeps
  a dam-break film's momentum at the front.
- **FV2 friction inside each RK2 stage (Boann 8.11.0)**: `U* = F(U^n + dt L(U^n))`,
  `U^{n+1} = ½ U^n + ½ F(U* + dt L(U*))`. With friction only on the blended step, the frictionless
  predictor drove a thin sheet on a slope 10–20× past its steady speed and the corrector's fluxes
  broke the CFL limit: an inflow-fed sheet of 1–50 mm sat 50–85 % too shallow and never settled.
  Now within 0.1 % of Manning normal depth on 2 % and 30 % planes (1, 5 and 10 m cells).
- `dt = min(initial_tstep, cfl · dx / max_cell(|u|+c, |v|+c))`, `cfl` capped at 0.45 (the 2-D
  explicit stability limit), computed on the GPU every step. FREE edges are transmissive; closed
  edges are reflective walls.

Same float32 care as the ACC scheme (bed relative to the lowest cell; host volumes in float64),
same wet-window batching, same fixed-point atomic reductions.

**Validation (CPU build of the kernels, 2026-11-18):**

| Case | Result |
|---|---|
| Lake at rest, 20×20 bumpy bed, closed, 200 s | surface drift 7×10⁻⁷ m, spurious velocity 2×10⁻⁶ m/s (float32 round-off): well balanced |
| Ritter dry-bed dam break, 801 cells, 8 s | matches a textbook float64 HLLC bit-close; depth at the dam 0.458 m (Ritter 4h₀/9 = 0.444); front a few cells behind the exact h=0 front, as any first-order scheme |
| Closed valley with inflow | mass error under 10⁻³ of the volume injected |

## Not done (phase 2 and later)

- Speed: one command buffer per batch, dispatches per step encoded from Python; an indirect
  command buffer or kernel fusion would cut the host cost on small grids.
- The CPU build runs on several cores with OpenMP where the compiler has it (on a Mac, the
  performance cores only by default, Runner 3.89.0; `DAMSAFETY_MF_THREADS=N` picks N, 0 = every
  core). The thread count never changes a result. It exists to run the kernels where there is no
  Apple GPU, not to replace LISFLOOD-FP.
- FV: second-order (MUSCL) reconstruction and an SSP-RK2 step; a head-to-head of the FV scheme
  against LISFLOOD-FP's own FV1 solver on a steep ND dam-break.
