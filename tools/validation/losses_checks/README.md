# Losses checks (Boann 11.2.0 / 13.2.0)

`check_losses.py` runs the CPU builds of ACC, FV1 and NIT (r 2) against worked textbook numbers
and against an independent 1-D kinematic-wave code written in the script, and writes
`report.md`. About 3 minutes.

```
python3 tools/validation/losses_checks/check_losses.py --out /tmp/losses_check
```

## Result (2026-12-08, Boann 13.2.0)

| Check | Reference | ACC | FV1 | NIT r2 |
|---|---|---|---|---|
| NEH 630 Ch. 10: P 5 in, CN 80, runoff (in) | 2.89 | 2.893 | 2.893 | 2.893 |
| Chow et al. 1988 Ex. 4.4.1, silty clay, 1 cm/h: ponding time (h) | 0.49 | 0.488 | 0.488 | 0.488 |
| Same, 3 cm/h (h) | 0.052 | 0.050 | 0.051 | 0.050 |
| Plane, CN 85: outflow volume (m3/m) | 1.971 | 1.836 | 1.961 | 0.203 |
| Plane, CN 85: peak flow (m3/s per m) | 0.00092 | 0.00086 | 0.00086 | 0.00012 |
| Plane, paved half + loam half with run-on: outflow volume (m3/m) | 4.966 | 4.924 | 4.986 | 0.397 |
| Same: peak flow (m3/s per m) | 0.00166 | 0.00166 | 0.00166 | 0.00015 |
| Plane, no losses: outflow volume (m3/m) | 7.137 | 7.001 | 7.134 | 0.720 |
| Plane, no losses: peak flow (m3/s per m) | 0.0019 | 0.0019 | 0.0019 | 0.0002 |
| Plane, CN 85, return flow B 0.5, K 1 h: outflow volume (m3/m) | 4.107 | 4.092 | 4.116 | 0.437 |
| Same: peak flow (m3/s per m) | 0.00137 | 0.00133 | 0.00133 | 0.00015 |

Before Boann 13.0.0 (DWR PR 676, friction on the new discharge) ACC's peaks here were 5-10 times
the reference (CN 85: 0.0052; run-on: 0.0098; no losses: 0.019) and its run-on volume 5.493.

The ponding times are read from mass rows every 15 s, so they carry up to 15 s (0.004 h) of
rounding.

**The losses.** The textbook numbers hold on every engine. On the 200 m plane (slope 1 %,
n 0.05, 10 m cells, 36 mm/h for 1 h) FV1 follows the independent 1-D solution within 0.5 % in
volume and 6 % in peak with the curve number, and within 0.4 % in volume and 0.1 % in peak with
run-on onto the loam, and within 0.3 % in volume and 3 % in peak with return flow (the 1-D
code keeps its own linear store per 1 m cell and lets it back every 0.2 s step). The 1-D code shares only the loss formulas with Boann (it routes with its
own kinematic wave on 1 m cells and applies Green-Ampt as min(capacity, rain + standing water)
every 0.2 s), so this checks how the losses couple to the flow: the excess, the run-on and the
operator split at `lossint`.

**What the plane shows about routing (not the losses).** The "no losses" rows show the same
gaps as the loss rows, so they come from how each solver moves a thin sheet:

- ACC (Boann 13.0.0 and later) follows the kinematic reference in peak within 6 % on every
  plane and in volume within 2 % except the curve-number plane (7 % low after 3 h: the excess
  of the last minutes of rain is still on its way). Before 13.0.0 ACC moved a thin sheet in
  pulses about ten times the steady flow (friction on the old discharge).
- NIT (default `facerule slope`) barely moves a sheet on this plane: without losses 90 % of
  the rain is still on the grid after 3 h. With r 1 it moves nothing at 1 % slope (5 % of the
  rain leaves, which is what falls on the last column), 33 % leaves at 0.5 %, 82 % at 0.1 %. With
  `facerule subedge` the water moves, but at 2 % slope the positivity clamp adds 120 m3 to 288 m3
  of rain (`clipped_m3`). Both look like NIT face-rule limits for sheet flow shallower than half
  the bed drop between cells, a separate follow-up from the losses. Boann 13.0.0 (DWR PR 676) fixed the subedge clamp;
  the slope rule's stall waits on the optional depth floor `nitfloor` (the rows above are without it).

The planes are 4 cells across with the east edge free; the gauge is the last cell's west face.
