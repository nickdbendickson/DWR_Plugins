# ea5 DG2 domain-max overshoot — evidence

Locating and explaining the **7.67 m DG2 domain-max** on the UK Environment Agency Test 5
("Valley flooding following a dam failure", `ea5`), verified against the **literal published
LISFLOOD-FP 8.0 grids**. Full write-up: [`OVERSHOOT_FINDINGS.md`](OVERSHOOT_FINDINGS.md).

## Bottom line
- **7.67 m is located exactly:** pub80 **dg2-cpu**, ESRI **row 1083, col 305** (BNG x 234390,
  y 831290) — a single cell on the SW valley wall, DEM 178.3 m, ~1.5 km off the nearest gauge.
- **It is a single-cell, CPU-double, sub-snapshot transient**, not a flood depth and not a
  reproducible target. At that exact cell every other run reads ~5.1 m: pub80-dg2-**gpu** 5.18,
  danu-dg2-off 5.13, pub80-fv1 5.16. pub80's *own* 60 s saves peak at **5.12 m** there — the
  7.67 m lives only in the running-`.max` as a spike between snapshots.
- **danu is validated against stock LISFLOOD-FP 8.0:** danu-fv1 ≡ pub80-fv1-cpu to
  **RMSE 0.0006 m** (identical domain-max 6.124 m at the same cell). danu-DG2 matches pub80
  cell-for-cell where they share a peak (r1101 c277): danu-off **6.971** ≈ pub80-cpu **6.956**;
  danu-on **7.255** ≈ pub80-gpu **7.275**. Each build's *global* max just lands on a different
  front cell. (danu-on used the DG2 slope limiter, which carried a y-axis stencil bug — found
  during this work and since **fixed in danu PR #34**; the 7.255 m is a **pre-fix** figure and
  is **not** a load-bearing comparison. See the caveat in [`OVERSHOOT_FINDINGS.md`](OVERSHOOT_FINDINGS.md):
  the fix is limiter-on only and moves none of the limiter-off numbers above; its measured
  effect on this deck is front-localized — ≤0.14 m at one front cell, RMSE 2.6 mm.)
- **Mechanism:** `.max` is the running maximum of the **cell-mean** depth `H`
  (danu `swe/stats.cpp:164`), not a within-cell reconstruction peak. Unlimited DG2 ("DG2-NL",
  the published config) briefly computes a cell-mean surge +1.3–2.5 m above FV1 at a wet/dry
  front on a steep bank as the dam-break front passes; which cell wins the global max is
  precision/rounding-path dependent — the **leading** explanation for the 7.67 (cpu) / 7.28
  (gpu) / 6.97 (danu) spread, which also spans different solver builds (precision is the main
  driver, not a cleanly isolated sole cause).

## Contents
```
README.md                     this file
OVERSHOOT_FINDINGS.md         full findings (definitive section first)
pub_compare_output.txt        saved numeric comparison (all 7 grids)
figures/
  zenodo_overshoot.png        3-panel SW-wall crop: pub80-cpu | pub80-gpu | danu-off
  zenodo_valley_context.png   whole 13.8x12.2 km valley: 7.67 m cell + gauges + inflow
  ea5_overshoot_domain.png    earlier reproduction, whole domain
  ea5_overshoot_zoom.png      earlier reproduction, 4x crop
data/
  overshoot_cells.csv         per-cell overshoot table (reproduction)
  pub80_SOURCE.txt            Zenodo provenance + re-download command
scripts/
  pub_compare.py   cell_probe.py   zenodo_map.py   valley_map.py
  scan_max.py      find_spikes.py  mkmap.py
```

## Grids are not committed (by design)
The ESRI-ASCII `.max` grids (~10 MB each) are **not** stored here — the repo `.gitignore`
excludes `*.asc`/`*.zip` and they are fully reproducible:
- **pub80 (published):** LISFLOOD-FP 8.0 results, Zenodo **4661888** (DOI 10.5281/zenodo.4661888),
  `ea5.zip` md5 `0bff35333478a06425656e0fb4e01aab`. See [`data/pub80_SOURCE.txt`](data/pub80_SOURCE.txt).
- **danu:** LISFLOOD-FP 8.3 **proprietary fork** (kept internal — the danu rasters and source
  are **not** publicly redistributable, so they are not obtainable from a public link). ea5
  deck `tests/data/UoS/T06` (`fpfric 0.04`, `initial_tstep 0.7`, `elevoff`), CPU double
  (`_NUMERIC_MODE=1`), OpenMP, built from source. Runs: **fv1** = HLLC; **dg2off** = DG2 slope
  limiter **off**; **dg2on** = DG2 with `limitslopes`. Durations: FV1 full **30 h** (for the
  field max) plus a window-matched **2.5 h** run; DG2 runs **2.5 h**. The binary carried an
  **output-only** patch that flushes the running-max field each mass-interval save (verified
  physics-neutral: patched FV1 reproduces the stock field to the centimetre).

Because the danu side is not publicly retrievable, full end-to-end reproduction is **internal
only**. A self-contained archive **with** all grids (`ea5_dg2_overshoot_bundle_20261216.tar.gz`,
sha256 `f6da5346604652624926c5ccc8d71cd3be463459ffa34c8aa354ebd9285890e6`) was produced
alongside this evidence; it is an **internal / ticket artifact, not a public download** —
request it on the ticket if the raw grids are needed offline. The **pub80** half is fully
public and independently checkable (Zenodo, md5 above).

## Reproduce the key comparison
After placing the grids under `data/pub80/` (download per `pub80_SOURCE.txt`) and `data/danu/`
(from the internal bundle above — see the proprietary-fork note):
```
python3 -I scripts/pub_compare.py \
  pub_dg2cpu=data/pub80/dg2-cpu.ea5.max  pub_dg2gpu=data/pub80/dg2-gpu.ea5.max \
  pub_fv1cpu=data/pub80/fv1-cpu.ea5.max  pub_acccpu=data/pub80/acc-cpu.ea5.max \
  danu_dg2off=data/danu/dg2off.ea5.max   danu_dg2on=data/danu/dg2on.ea5.max \
  danu_fv1=data/danu/fv1.ea5.max
```
Expected output is captured in `pub_compare_output.txt`. All scripts use only numpy (+ PIL for
`valley_map.py`), read grids as path arguments, and run under `python3 -I`.
