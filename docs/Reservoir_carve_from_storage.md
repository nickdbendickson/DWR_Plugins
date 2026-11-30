# Reservoir bottom carved from the storage curve (Runner 3.10.20, opt-in)

## Problem

LiDAR does not see below a water surface. Where the pool was full when the DEM was flown, the
DEM reservoir is a flat sheet a few feet below the top of dam, and the terrain holds a small
fraction of the dam's storage. DWR-3161 (Sanish Bay WPA Dam 1, H 28.1 ft, top of dam
1844.44 ft): the ground below the top of dam upstream covers 30.2 ac against 203.7 ac on the
storage curve, and the reservoir floor is never below 1840.4 ft. The 3.10.17 HEC-RAS site
checks stop the breach model on that (`storage_site_check`).

## Option

`RESERVOIR_CARVE` (Runner tool parameter, advanced; settings file key `RESERVOIR_CARVE`; CLI
`model.reservoir_carve`; `RunSettings.reservoir_carve`; environment `NDBREACH_RESERVOIR_CARVE`):

| value  | what happens |
|--------|--------------|
| `off`  | default. Nothing changes; the run and its report are as before. |
| `auto` | carve only when the DEM shows the flat-water problem: a flat water surface in the footprint **and** the DEM's volume or area at the top of dam under half the storage curve's, or the floor less than half the dam height below the top of dam (the site checks' note thresholds `STORAGE_NOTE_*`). |
| `on`   | carve whenever the DEM holds less than the storage curve at the top of dam. |

## Target curve

The plugin's own storage law, the one the breach hydrograph and the HEC-RAS site checks use
(`breach.Reservoir` through `hecras_model.storage_curve`): `V(y) = Vt (y/Ht)^m` above the
bottom `top of dam - H`, `m = SA*Ht/Vt` (1..6; 2 without a surface area), area `dV/dy`.

## Footprint

On a grid read through the run's terrain (work CRS, metres; cell about 2 m, at most ~6 M cells):

1. Upstream of the dam: the side opposite the downstream direction
   (`terrain.downstream_direction`, the same rule #84 uses for the inflow; the run's
   downstream vector when the run already has it), by more than half a cell.
2. Within `R = clamp(3 sqrt(curve area at the top), 600 m, 5 km)` of the dam point.
3. Ground at or below the top of dam; the DWR dam line (when the run has it) is a wall.
4. A lake or waterbody polygon, when one is given, clips it. The run hook does not pass one
   today (the suite pack's `hydro/NHD_waterbodies.gpkg`, restored 2026-10-24, is not read
   here), so the DEM alone sets the footprint.
5. 4-connected to the lowest such cell next to the dam.

## Carve

* Flat water: the footprint cells within 0.5 ft of its low (1st percentile) elevation; when they are at
  least a quarter of the footprint they are the carve region and their median is the water
  surface `z_w`. Without flat water the carve region is the whole footprint.
* Shoreline: the carve region's edge cells against dry ground are left unchanged, so the pool
  edge stays the LiDAR water line. The dam side is not shoreline (deepest water is at the dam).
* Bowl: `z' = min(z, max(floor, face, z - s (z_w - floor) t^p))`, `t` = distance from the shoreline over the
  largest distance (0 on the shoreline). The floor is the storage curve's bottom (or the
  breach bottom when that is higher): never below it. The upstream face of the dam
  (`us_slope_h`, 3H:1V default, from the crest half width) is kept: no cell goes below it.
* `s = 1` and `p` by bisection so the volume at the top of dam is the curve's (within 2 %);
  when even `p = 8` holds too much, `p = 2` and `s` by bisection. When `p = 0.3` cannot hold
  it (the footprint is too small for the storage), that bowl is kept and the shortfall is a warning.
* Only lowered, only inside the carve region; the source DEM is never written.

## Outputs

* `_breach_model/<dam>_dem_carved.tif` (carved DEM over the carve window) and
  `<dam>_carve_depth.tif` (metres lowered, work CRS), `<dam>_carve_depth.png` (preview).
* The engines read the carved terrain: `CarvedTerrain` wraps the run's terrain source, so
  `model_dem()` (LISFLOOD-FP, ANUGA, the near-dam refine) subtract the depth raster area-averaged onto their grid
  (volume kept at any cell size). The HEC-RAS builder (`hecras_model.build_model`) lowers its
  `Terrain/<dam> Terrain.tif` by the same depth raster, so the site checks see the carve.
* `run_report.json` `reservoir_carve`: mode, applied / why, method, footprint and water areas,
  water surface, floor, `p` and `s`, max carve depth, carved volume, target vs DEM vs carved
  volume and area at the top of dam, the water surface and 25/50/75 % of the height, files.
* Report warning: "Reservoir bottom carved from the storage curve; the lidar showed a water
  surface ..." (plus the shortfall when the footprint is too small).

## Not in scope

Downstream flat water (also DWR-3161: the toe ground is the same water sheet) is a separate
problem: nothing downstream is carved. The HEC-RAS breach-bottom-vs-toe and relief checks
still apply after the carve.

## Valley bed (Runner 3.113.0, opt-in)

`RESERVOIR_BED` (tool parameter, advanced; CLI `model.reservoir_bed`; `RunSettings.reservoir_bed`;
environment `NDBREACH_RESERVOIR_BED`) = `bowl` (default: everything above) | `valley`. Valley
with the carve Off turns the carve On. `RESERVOIR_WATER` (CLI `model.reservoir_water`,
`NDBREACH_RESERVOIR_WATER`) names the LiDAR water, ASPRS class 9: Finder's `water_count.vrt`
(a cell is water where the count is above 0) or a polygon file. Without it, the DEM's flat water
sheet is the shoreline (a 3DEP hydro-flattened DEM draws that sheet from the class-9
breaklines).

`core/reservoir_bed.py`:

1. **Thalweg.** The water cells next to the dam are the seeds. The entry is the far water cell
   (at least 60 % of the way along the lake from the dam) beside the lowest dry ground: where
   the inflow channel comes in. The thalweg is the least-cost path through the water from the
   entry to the dam with cost `1 / (distance to shore / dx + 1)`, so it keeps to the middle.
2. **Thalweg profile.** The upstream channel's bed and slope are fitted to the lowest ground in
   rings 30-400 m from the entry (more than two cells from the water), slope clamped to
   0.0001-0.05. The profile is a monotone cubic from the dam invert (the curve's bottom, or the
   breach bottom when higher) to the entry bed, both ends at the channel's slope
   (Fritsch-Carlson limit 3).
3. **Sections.** Each water cell: `r = Ds / (Ds + Dt)` (distance to the shore over the shore +
   thalweg distance; the dam is not shore), and `p(r)` a monotone cubic with `p(0) = 0` at the
   bank's slope above the water (gradient of the dry rim nearest the cell, clamped 0.5) and
   `p(1) = 1`, flat across the thalweg.
4. **Scale.** `z' = min(z, max(floor, face, z - k (z - z_thalweg) p(r)^q))`, with `z` the ground
   (or water surface) the LiDAR saw at the cell. `q = 1` and `k`
   (0-4) by bisection so the volume at the top of dam is the curve's; when `k = 4` is short, `q`
   (0.15-1, fuller sections) by bisection; when that is still short, the shortfall warning.

5. **Whole pool.** When the bed under the water alone cannot hold the storage (a small water
   sheet in a big pool), the bed is fitted over the whole pool footprint instead and kept if it
   is closer; `valley_pool_note` says so.

Water masks: `RESERVOIR_WATER` may list several masks separated by `;;`; they are tried in
order (the first that gives a usable sheet wins). For valley a flat sheet covering at least 5 %
of the footprint counts (the bowl keeps its 25 % rule).

**Target** (`plan_carve(..., target=...)`, used by DamIT for U.S. dams; DWR runs leave it unset
and scale to the dam's storage at the top of dam): a storage `acft` either at the top of dam
(`at = "top"`) or below the LiDAR water surface (`at = "water"`), with its `source`, an optional
user stage-storage `curve` reported beside the fit, and the NID normal / maximum storage, surface
area and height for the red flags.

**Red flags** (`reservoir_carve.red_flags`, run warnings `Reservoir bed: CHECK: ...`, shown under
the table): the storage needs water deeper than the dam height (the bed cannot reach it within
the dam height); the water area is more than 30 % off the given surface area (compared at the
water surface when the area is at the normal pool, else at the top of dam); the normal storage
is above the maximum. The 30 % is a first guess, not tuned.

Report: `reservoir_carve.bed_method`, `shoreline_from`, `valley` (entry, upstream slope,
thalweg length and ends, whether it falls all the way to the dam, k, q, the thalweg as x/y),
and for any applied carve `stage_storage`: the fitted curve beside the storage curve and the
DEM as flown at ten levels from the floor to the top of dam plus the water surface. run_report.md
shows it as the "Reservoir bed" table under the health banner, and the health card's
"reservoir storage" check warns (and flags for a submittal) when the bed misses the curve at
the top of dam by more than 2 %.

Sources: Liu et al. (2020), Water Resources Research (valley continuation, 48 channel-type
reservoirs); Bastidas Pacheco and Rivas (2023), J. Hydrologic Engineering 28(12) (conditioned
cubic spline).
