# Boann FV1 surface reconstruction: clean-room provenance (Boann 10.0.0)

Written 2026-12-05 by the session that implemented it (the "clean" side of the rewrite).

## Why

Boann 8.9.0's FV1 surface reconstruction (`mf_srm` in `DamSafety_Core/boann/hydro/kernels_fv.metal`)
was transcribed from an outside GPL-3.0 code, not from the paper. That is fine inside the GPL
DWR_Plugins, but not for a standalone Boann under a licence of its own. Nick chose to rebuild it
clean-room first: one session (the "dirty" side, which had seen the old body) wrote a functional
spec and a stub branch with the body replaced by plain Audusse; a fresh session (this one), which
had never seen the old body, wrote the new one from the paper and the spec.

## Sources used

1. **The paper.** Xia, X., Liang, Q., Ming, X. and Hou, J. (2017). "An efficient and stable
   hydrodynamic model with novel source term discretization schemes for overland flow and flood
   simulations." *Water Resources Research* 53:3730-3759, doi:10.1002/2016WR020055. The open
   copy (core.ac.uk), uploaded by Nick. Used: section 3.1 (the "waterfall effect" of hydrostatic
   reconstruction) and section 4.2, eqs. (24)-(34) and Figures 1-4.
2. **The functional spec**, `/mnt/project-files/srm-cleanroom-2026-12-05/SPEC.md`: the black-box
   contract of `mf_srm` (arguments, outputs, L/R orientation, which flux buffers bL / bR feed, the
   cell-update sign), the required behaviour (paper rules 1-4) and the project's own design rules
   5-8 stated in words (still-water fade with its 3 / 6 face-step and Froude 0.05 / 0.1 limits,
   depth-ratio shoreline blend, bitwise Audusse where nothing changes, no slope force on films at
   or below `MF_HVEL`), and the acceptance tests with main's numbers.
3. **The stub branch** `claude/srm-cleanroom-stub` at its tip (569374de): `kernels_fv.metal` with
   the plain-Audusse stub, its callers `k_faces_fv` / `k_cont_fv`, and the README bullet stating
   wanted behaviour only.
4. **Black-box runs** of main (8.10.0 / 8.11.0) on the acceptance decks, results only (depth
   rasters, scores, step counts), never its source.
5. Project test helpers that hold no reconstruction code: `_inflow_plane` / `_plane_check` from
   the FV2 branch's `test_metalflood.py` (FV2 has no surface reconstruction), the plane script
   `film.py`, the DG2 cost kit, the benchmark gate and the embankment rain test scripts.

## Not opened

- The old body or comments of `mf_srm`, in any commit other than the stub tip, and no diff, `git
  show`, `git log -p` or `git blame` that crosses the stub commits on `kernels_fv.metal` or on the
  README's bullet. The merge of main into this branch touched neither file (main had not changed
  `kernels_fv.metal` since the stub's base), and no conflict or diff of either was displayed.
- The branches `claude/fv1-srm-deep-water`, `claude/dg2-thin-film`, `claude/fv1-thin-film-faces`,
  `swe/*`, and DWR PRs #621 / #628 and their diffs.
- `kernels_dg2.metal` on `claude/dg2-thin-film` (DG2's port is not part of this change).
- `/mnt/project-files/boann-thin-film-2026-12-04/` (its bench folder holds Python transcriptions)
  and `/mnt/project-files/full-swe-research-2026-12-04/`.
- Any source, repository or documentation code of the outside GPU codes the old body came from,
  in any version.
- The harden thread's messages about the reconstruction.

## Disclosures

- When this session started, the project's memory system automatically showed it short summaries
  of a few project notes about the thin-film work and the provenance audit. They held no code, no
  formulas beyond the paper's, and no constants beyond those the spec restates; they named the
  project's own rules ("depth-ratio blend w = min(1, h_n / h)", "fade in still deep water",
  "Audusse float form for sub-MF_HVEL films"), which the spec also states. One project note read
  later for version coordination named the outside file the old body came from and said it used a
  minmod limiter; the paper's eq. (27) uses minmod too.
- `version.py` and `docs/CHANGELOG.md` on the stub carry the project's own prose history of 8.9.0
  and 8.10.0 (behaviour, results), which this session read while bumping the version; no code.

## What was written, and how it maps to the paper

`mf_srm` (face) and `mf_srm_bed` (one side's bed term), in face-relative arithmetic: `d = zR - zL`
and depths only, so a 1 mm sheet is not rounded against bed elevations of hundreds of metres.

| Paper | Code |
|---|---|
| (25)-(27) limited bed at the face from each cell, jump `δb` | `jump = d - (mL + mR) / 2`; the caller's `mL`, `mR` are each cell's minmod bed change across one cell, so the face values are `zL + mL/2`, `zR - mR/2` |
| (24) lift the lower surface by `max(0, min(Δz_bed - δb, Δη))` | `raise = max(0, min(|d| - |δb|, η_high - η_low))`, applied to the lower cell only (the paper's asymmetric form) |
| (28)-(30) face bed `max(zL, zR)`, face depths `max(0, η' - z_face)` | `slo = max(0, h_low + raise - |d|)`; the higher side keeps the Audusse depth |
| (32) bed source `½ g (h + h_L)(b - b̄_f)` per edge | `½ g (h + s)(e - Δb)` added to the side's normal momentum flux (`bL` / `bR`), `e` = face bed above the side's bed; the cell update's sign turns the paper's `(b - b̄_f) n` into `(b̄_f - b)` here |
| (33)-(34) local face-bed lowering `Δb`: `max(0, b_f - η)` next to a dry cell, `max(0, min(δb, b_f - η))` next to a wet one | below a bank (`lift = e - h > 0`): the wet branch, blended toward the wall (dry-branch, Audusse) form by `w = min(1, h_other / h)` (spec rule 6); at or above the face bed `Δb = 0` |

Project rules (spec 5-8) on top: the lift is scaled by `max(depth factor, Froude factor)`
(`MF_SRM_D0/D1`, `MF_SRM_F0/F1`); a flat face, equal surfaces, both sides dry, and any side the
reconstruction leaves alone return the Audusse float expressions `½ g (h² - s²)` exactly; a side at
or below `MF_HVEL` takes the Audusse form.

One design choice differs from a literal reading of spec rule 6: the depth-ratio blend acts only
where the side's surface is below the face bed (a bank). Applied everywhere, it also scaled back the
lifted surface's drive in moving deep water wherever neighbouring depths differ, and FV1 sat 7 cm
deeper than 8.10.0 on the bumpy valley deck (failing `metalflood_fv2_has_no_velocity_spikes`'s FV1-FV2
gap bound). Limited to banks, the valley deck is within 0.6 cm of 8.10.0, and the draining-beach
lake keeps less shoreline current than 8.10.0 (1.4e-4 vs 3.3e-4 m/s at 4 h; 0.41 m/s without the
blend).

## DG2 (Boann 12.0.0)

Written 2026-12-07 by the same clean session, on main at Boann 11.0.0, after Nick asked for DG2 to
stop reusing the earlier reconstruction. DG2 had none on main: its faces were plain Audusse.

Sources used: this session's own `mf_srm` on main (`kernels_fv.metal`, written clean-room for
10.0.0), main's `kernels_dg2.metal` (plain Audusse, no reconstruction), main's `kernels_fv2.metal`
(the project's own per-stage friction, Boann 8.11.0; FV2 has no reconstruction), the spec's DG2
section (rules a and b, friction inside each RK2 stage), `plane_table.md` and `film.py` (results
and the test deck only), and black-box runs of main.

Not opened: `kernels_dg2.metal` or any other file on `claude/dg2-thin-film`, its commits or diffs,
and everything listed under "Not opened" above.

Disclosure: the project's memory system again showed this session, unasked, short summaries of
project notes that mention the unmerged DG2 port: that it used the reconstruction with
per-stage friction and the fade, stored extra face terms because Metal's buffer slots were full, and
held its planes only with the default limiter. No code; the spec already states the same rules.

What was written:

- The `mf_srm` block (from `mf_froude` to the end of `mf_srm`) copied byte for byte into
  `kernels_dg2.metal` (each kernel file compiles alone); `metalflood_dg2_surface_reconstruction_is_fv1s_byte_for_byte`
  keeps the two equal.
- `mf_dg2_srm_x` / `mf_dg2_srm_y`: one face's reconstruction from the two cells' modal edge depths
  (`h0 ± √3 · slope`, clipped at 0), their edge velocities, the cell-average beds and each cell's
  minmod bed change across one cell (0 next to the domain edge or NoData), as FV1 feeds averages.
- `k_faces_dg2` gives HLLC the reconstructed face depths `sL`, `sR` and stores the face's four bed
  terms in a new face buffer `fs`. `k_cont_dg2` reads them: the average momentum equation adds
  `bL` / `bR` (rule a), the slope equations add `½ g (h_edge² − s²)` (rule b). A first version
  recomputed the reconstruction in `k_cont_dg2` from the neighbours' state, which other threads of
  the same dispatch were overwriting (caught by the OpenMP-vs-one-core and dry-tile tests).
- Friction: `mf_dg2_fric` (the existing piecewise-planar exact Manning solve, moved into a
  function) applied to each stage's forward-Euler state before the SSP-RK2 blend, with FV2's
  handling of a dry stage state (no momentum) and of an overdrawn stage (retard the blend).

Without the friction change the reconstruction alone left planes 35-90 % too shallow in a two-cell
checkerboard: the frictionless predictor's velocities, not the faces, set the corrector's fluxes.

Shoreline blend made continuous (also FV1). CI's fused-multiply-add proxy test
(`metalflood_dg2_is_insensitive_to_fma_rounding`) moved DG2's valley maxima by 3 mm. Reproduced
with clang: switching off the depth-ratio blend removed it. The 10.0.0 blend stepped where a
surface crosses the face bed (lift = 0: unblended above, `aud + w (wet - aud)` just below, a jump
of `(1 - w)(wet - aud)`). It now eases in, `w = 1 - (1 - min(1, ho / h)) lift / ho` while
`lift < ho`, so the term is continuous; a surface farther below, and any surface against a dry
side (`ho = 0`), keep the full blend, so a lake at rest and the beach and pond checks are
unchanged. The FMA-vs-no-FMA gap on the valley deck fell from 2.2e-4 m (clang) to 9e-6 m (main
11.0.0: 5e-7 m).
