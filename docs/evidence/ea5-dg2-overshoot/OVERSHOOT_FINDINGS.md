# Locating the DG2 domain-max overshoot on ea5 — the exact 7.67 m cell

> ## ✅ DEFINITIVE (2026-12-16) — against the LITERAL pub80 grids (supersedes the reproduction below)
>
> I obtained the real published grids: **LISFLOOD-FP 8.0 simulation results, Zenodo record
> 4661888** (`ea5.zip`, md5 `0bff35333478a06425656e0fb4e01aab`, matches Zenodo's checksum).
> It ships per-solver `.max` rasters (`maximum water depth over the entire simulation`) for
> ea5 at 10 m: `dg2-cpu`, `dg2-gpu`, `fv1-cpu`, `acc-cpu`, `accsgm-cpu` — on the **identical
> grid** as the danu deck (1378×1224, xll 231335, yll 829885, cs 10). So the comparison is
> now cell-for-cell against the actual pub80 data, not a reproduction.
>
> ### 1. The exact 7.67 m cell is located
> **pub80-dg2-cpu domain-max = 7.667 m at ESRI row 1083, col 305 (x 234390, y 831290)** — on
> the SW valley wall, DEM 178.28 m, 3×3 relief 3.0 m (toe of a steep bank), ~1.5 km off-gauge.
>
> **But that 7.667 m cell is a single-cell spike no other run reproduces:**
>
> | grid | depth at r1083 c305 |
> |---|---|
> | **pub80-dg2-cpu** | **7.667** |
> | pub80-dg2-gpu | 5.182 |
> | pub80-fv1-cpu | 5.164 |
> | danu-dg2-off | 5.134 |
> | danu-dg2-on | 5.228 |
>
> pub80's **own GPU run reads 5.18 m there** — essentially the FV1 value. The 7.667 m is a
> CPU-double, single-timestep transient specific to that one run and that one cell.
>
> ### 2. danu reproduces pub80 cell-for-cell where they share a peak cell
> Each build's *global* max lands on a different wet/dry-front cell, but at a shared cell the
> values agree to ~0.02 m. At **r1101 c277** (where danu and pub80-gpu both peak):
>
> | grid | depth at r1101 c277 | domain-max | peak cell |
> |---|---|---|---|
> | danu-dg2-off | 6.971 | 6.971 | r1101 c277 |
> | pub80-dg2-cpu | 6.956 | 7.667 | r1083 c305 |
> | danu-dg2-on | 7.255 | 7.255 | r1101 c277 |
> | pub80-dg2-gpu | 7.275 | 7.275 | r1101 c277 |
> | pub80/ danu fv1 | 5.594 | 6.124 | r699 c652 |
>
> **By matched configuration** (published DG2 = DG2-NL, limiter **off**, §5; danu-on =
> `limitslopes`, limiter **on** — a *different* config): among the three limiter-off runs at
> r1101 c277 the two CPU codes agree to 0.015 m — **pub80-cpu 6.956 ≈ danu-off 6.971** — while
> the GPU run reads **7.275 (+0.30 m)**, a CPU-vs-GPU gap consistent with floating-point
> reduction order (gpu−cpu field RMSE 0.026 m, differing only at front cells). danu-**on**
> (7.255) lands near pub80-gpu, but that is coincidence *across* the limiter boundary, not a
> like-for-like match. The overshoot *family* is reproduced here; precision/path is the
> **leading** explanation for the value and for *which* front cell wins the global max — not a
> cleanly isolated single cause, since solver build and limiter also vary (danu-off vs
> pub80-cpu agree in bulk but diverge at fronts, RMSE 0.39 m — DG2 front behaviour is itself
> build-sensitive).
>
> **⚠️→✅ Caveat on danu-on (bug found here, now fixed in danu).** The limiter-on path
> carried a **confirmed bug** in the danu fork — the y-direction positivity stencil
> (`source/swe/dg2/slope_limiter.cpp`, `stencil_minH_y`) read the x-slope DOF `H1x` where it
> should read `H1y` (its sibling `stencil_minH_x` correctly uses `H1x` for the x-direction; the
> locals are even named `*_H1x` inside the `_y` function — a copy-paste tell). The CUDA and
> OpenCL kernels were already correct; only the **CPU-double DG2 `limitslopes` path** was
> affected. **This bug is now fixed in danu**: the stencil was corrected and **merged in danu
> PR #34**; a follow-up, **danu PR #35**, adds a transpose-symmetry CI regression guard and
> audits the sibling `_y` limiter calls (open at time of writing). The **7.255 m** danu-on
> figure in the tables above was produced by the **pre-fix (buggy)** limiter and should be read
> as a pre-fix number.
>
> **What the fix changes on this deck (measured).** Running the ea5 limiter-on deck twice from
> identical inputs — once with the pre-fix (buggy) binary, once with the fixed binary — and
> comparing at a **matched** simulation time (t = 900 s, OpenMP, same thread count), the fix's
> effect on the field is **front-localized and small**: domain-max **3.955 m** (fixed) vs
> **3.928 m** (buggy), **+2.7 cm**, at the same cell (r1168 c134); over **9,608** mutually-wet
> cells the mean difference is ≈ 0 with **RMSE 2.6 mm**, and the single largest change is
> **0.14 m** at one wet/dry-front cell (r1109 c265) — exactly where the limiter engages. The
> buggy and fixed **timestep trajectories are near-identical** through t = 900 s (both
> collapsing to ~3×10⁻³ s under the stiff dam-break flow), so the bug does **not** destabilize
> the integration — an earlier hypothesis to that effect is **retracted**: the dt collapse is
> the ea5 flow, not the stencil. The surge-cell peak (7.255 m at r1101 c277) was **not**
> re-derived under the fix — that cell is still dry at t = 900 s (the front arrives later) and
> the stiff-flow dt collapse makes a multi-thousand-second limiter-on run impractical in the
> time budget, so the fixed-binary value at surge time is left as future work.
>
> **This moves no load-bearing number here.** The fix touches **only** the limiter-on (DG2-LL)
> path; danu-on appears in **none** of the load-bearing comparisons, which are all
> limiter-**off** (danu-off ≡ pub80, FV1 ≡ pub80). danu-on is shown only to illustrate that
> *which* front cell wins the global max is config-dependent — a point the fix does not change
> (the limiter still engages at the same fronts, now with the correct y-axis stencil).
>
> ### 3. danu's build is validated against the published reference
> **danu-fv1 ≡ pub80-fv1-cpu**: over 90,647 mutually-wet cells, mean diff **+0.0003 m**, RMSE
> **0.0006 m**, identical domain-max 6.124 m at the identical cell (r699 c652). The danu build,
> deck and method match stock LISFLOOD-FP 8.0 to sub-millimetre on FV1. (pub80-dg2-gpu vs
> pub80-dg2-cpu: mean +0.001, RMSE 0.026 — the two published DG2 runs are themselves the same
> field except at a handful of front cells.)
>
> ### 4. Mechanism — corrected
> The `.max` statistic is the running maximum of the **cell-mean** depth `H`
> (danu `swe/stats.cpp:164`: `maxH = FMAX(maxH, Arrptr->H[...])`; pub80 is the same code
> lineage). It is **not** a within-cell reconstruction peak, so the earlier "max-of-linear-
> piece reporting artifact" framing is wrong. What actually happens: at a wet/dry front on a
> steep bank, **unlimited DG2 (the published "DG2-NL" config) briefly computes a cell-mean
> depth +1.3 to +2.5 m above FV1 in a single cell as the fast dam-break front passes**, then
> the cell settles. danu's own 300 s-save series shows r1101 c277 sitting at ~5.5 m in every
> snapshot while its `.max` is 7.255 — i.e. the spike is a sub-save-interval transient. It is a
> real second-order surge the first-order FV1 smears out, concentrated in one cell, off-gauge.
> **Which** cell spikes highest, and to what value, is precision/rounding-path dependent; this
> is the **leading** explanation for the 7.67 (cpu) / 7.28 (gpu) / 6.97 (danu-off) spread
> (which also spans different solver builds and different winning cells, so precision is not
> fully isolated from those).
>
> **Confirmed against pub80's own fine saves** (`ea5-first-hour.zip`, 60 s cadence): at the
> 7.667 m cell r1083 c305, pub80-dg2-cpu's *snapshots* peak at just **5.12 m** and recede —
> essentially identical to danu's **5.13 m** there. So pub80 and danu agree on the sustained
> depth; the 7.667 m appears only in the running-`.max`, i.e. as a transient **between** 60 s
> snapshots — its exact onset and duration are below the save cadence, so "single-timestep" is
> an inference, not measured. What the 60 s saves *do* establish is that the physical surge at
> this cell is a **first-hour event**: it reaches the wall at t≈240–360 s and the sustained
> ridge has receded by t≈780 s, well inside danu's 2.5 h window. So danu's non-spike at
> r1083 c305 is build-specific, **not** a run-length artifact — the surge is covered by danu's
> window; a later or longer-run peak at this cell is not supported by the first-hour saves and
> would be a separate claim.
>
> ### 5. Published context (confirmed from the literature)
> No paper reports a *domain-max depth number* for Test 5 at all — Ayog et al. 2021 (J. Hydrol.),
> the EA benchmark (Néelz & Pender 2013) and the Fellowship page evaluate ea5 only at the 7
> gauge points, as free-surface elevation + velocity ("negligible differences" among solvers).
> 7.67 m exists only as a statistic computed from the Zenodo `.max` raster. Published DG2 flood
> runs use **DG2-NL (slope limiter OFF)**; Ayog et al. reserve the limiter (DG2-LL) for
> strong-shock cases. So pub80-dg2-cpu = limiter-off, matching danu-dg2-off (6.971).
>
> ### Verdict on "chase the exact 7.67 m"
> 7.67 m is now **exactly located and explained**: pub80-dg2-cpu, cell r1083 c305, a single
> CPU-double transient overshoot at a steep wet/dry front. It is **not a reproducible target**
> for any other build — pub80's own GPU run misses it by 2.5 m at that cell, and danu overshoots
> at a *different* front cell (r1101 c277) to 6.97/7.26, exactly matching pub80 there. The
> robust, physically-meaningful comparison (gauge peaks, field statistics, FV1 equivalence) all
> check out; the domain-max cell is a precision-specific numerical hot-spot, not a flood depth
> to be reproduced.
>
> **Figure:** `zenodo_overshoot.png` — SW-wall crop of pub80-dg2-cpu | pub80-dg2-gpu |
> danu-dg2-off (shared 0–8 m scale). Magenta ring = r1083 c305 (pub80-cpu's 7.667 m, a red cell
> present only in the left panel); white ring = r1101 c277 (pub80-gpu / danu peak).
> Grids under `pub80_zenodo/extract/ea5/ea5-10m/`; comparison `pub_compare.py`; cell probe
> `cell_probe.py`.
>
> ---
>
> *(The reproduction below was done before the literal grids were in hand. It stands as an
> independent corroboration — same mechanism, same off-gauge steep-wall location — but the
> numbers and mechanism in the DEFINITIVE section above supersede it, in particular the
> "reconstruction/reporting artifact" wording, which §4 corrects.)*

---

# Earlier: reproduction + exact cells (corroboration)

**Task:** locate the exact cells responsible for the pub80-dg2 domain-max spike (7.67 m)
against the DG2 grid. The literal pub80-dg2 grid is not in any held material (the
bundle README lists it under "still needed from you"), so I **reproduced** it by running
the danu DG2 solver (LISFLOOD-FP 8.3 fork, limiter off = overshoot-prone, the pub80-dg2-cpu
setting) on the real ea5 deck and diffing its peak field against an FV1 reference on the
same deck.

## Result in one line
DG2 (limiter off) and FV1 agree to **+0.009 m mean / 0.073 m RMSE across 70,413 wet cells**,
yet DG2's **domain-max is +0.85 m higher** (6.971 vs 6.124 m) — produced by **15 cells in a
single ~0.1-ha patch on a steep, off-gauge valley wall.** This reproduces the character and
mechanism of the pub80-dg2 7.67 m anomaly.

## The exact overshoot cells
"Overshoot cell" = a cell whose DG2 peak depth exceeds the **global FV1 maximum (6.124 m)** —
i.e. deeper than FV1 reaches *anywhere* in the domain.

- **Count: 15 cells**, in **5 tight clusters**, all within a 400 m stretch centred on
  **x≈234110, y≈831110** (British National Grid; ESRI row 1101, col 277), elevation ≈178.5 m.
- **Dominant cluster: 9 cells, peak 6.971 m** at x234110 y831110, where FV1 reaches only
  5.59 m → **+1.38 m local spike**.
- **Every overshoot cell is 1.44–1.76 km from the nearest validation gauge.** The artifact is
  nowhere near a gauge, which is why gauge peak comparisons (where bo-dg2 ties or leads all
  solvers) never see it.
- The cells sit at **steep relief** (3×3 DEM range 2.0–5.3 m over 10 m cells = 20–53 % slope).

Full per-cell table: `overshoot_cells.csv` (row, col, x, y, DG2, FV1, diff, neighbour-DG2,
3×3 relief, DEM z, distance-to-gauge).

## The mechanism (reproduction-era description — see §4 above for the correction)
The overshoot cell sits at the **toe of a steep valley wall**: flat valley floor (~178.5 m) to
the west, terrain rising sharply 179→185→199→217 m over a few cells to the east. FV1's cell-mean
field is flat across the pool; DG2 (limiter off) computes a transient single-cell surge against
the steep bank that exceeds any first-order value. The cell-mean fields are otherwise identical
to FV1 to a few cm. (§4 above corrects the earlier "within-cell reconstruction plane" wording:
the reported value is the cell-mean `H`, and the spike is a brief front transient.)

## Maps
- `ea5_overshoot_domain.png` — whole valley: FV1 wet extent over hillshade, DG2−FV1 diff (hot),
  15 overshoot cells (cyan), 7 gauges (green). The overshoot is the tiny cyan cluster at the SW end.
- `ea5_overshoot_zoom.png` — 4× crop: cyan overshoot cells line the wet-dry boundary at the bank.

## Method notes / provenance
- danu LISFLOOD-FP 8.3 fork, CPU double (`_NUMERIC_MODE=1`), OpenMP, built from source.
- ea5 deck: 1378×1224 @ 10 m, dam-break inflow pulse; `fpfric 0.04`, `elevoff`.
- FV1 reference: full 30 h run (field max 6.124 m) and a window-matched 2.5 h run for the diff.
- danu patched (output-only) to flush the running-max field each mass interval; verified
  physics-neutral (patched FV1 reproduces the original field to the centimetre).
