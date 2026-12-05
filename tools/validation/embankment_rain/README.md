# Embankment rain test (I-94 fill, Casselton ND)

Checks, in 2-D on real ground, that a Boann solver does not push ponded water over a road
embankment the pond never reaches. It is the 2-D follow-up to the 1-D "pond below a wet crest"
bench of Boann 8.9.0 (FV1 surface reconstruction): a 2-D grid adds a graded crest, two
carriageways with a median, real roughness and no culverts in the DEM.

**Site.** A 2 x 2 km box on I-94 between the Casselton and County 11 interchanges (EPSG:26914,
X 638000-640000, Y 5192050-5194050), from the ND QL2 1 m lidar (`lidar.dwr.nd.gov`, six DEM
tiles, ~52 MB), averaged to 5 m or 2 m. The fill grades down eastward to a sag at about X 639640.
All four box edges are closed, so the box is fed only by rain.

**Sides and spill.** `build_deck.py` splits the box with a priority-flood watershed seeded from
the north and south edges: each cell belongs to the side it drains to, and the spill elevation
(the test's "lowest crest") is where the two sides first meet, the lowest pass over both
carriageways. `side.asc` holds the split (1 pond side, 2 dry side, +2 on crest cells, those next
to the other side).

| Case | Pond start | Rain | Length | Expect |
|---|---|---|---|---|
| A | spill - 0.3 m | none | 6 h | nothing moves |
| B | spill - 0.3 m | 25 mm/h for 1 h | 6 h | pond stays below the crest |
| C | spill - 0.1 m | 50 mm/h for 2 h | 4 h | pond overtops (control) |

The pond fills every pond-side cell connected to the north edge through ground below the start
level. Manning n 0.05.

```
python3 build_deck.py --out d5B --case B --dx 5            # downloads the tiles to ~/.cache/boann_emb
python3 run_case.py d5B --label fv1_89 --solver fv1         # this tree's Boann
python3 run_case.py d5B --label fv1_88 --solver fv1 --hydro OLD/DamSafety_Core/boann/hydro
python3 run_case.py d5B --label acc --solver acc
python3 score.py d5B fv1_88 fv1_89 acc --ref fv1_88 --acc acc --json d5B/score.json
```

`run_case.py` writes depth snapshots with 7 decimals (Boann's default 3 decimals is 1 mm, too
coarse for a crossing of a few litres). Use QGIS's Python or any Python with GDAL and numpy for
`build_deck.py`; the others need numpy only.

**Scored** (`score.py`), per snapshot: `south_gain` (water on the dry side beyond its own rain:
what crossed southward), `north_loss` (water missing from the pond side beyond its own rain),
`crest_rain` (rain on the crest cells, the scale of what a crest film may carry over), the pond
surface (median over the starting pond) against the spill, and the volume error from the closed
box. Per run: steps, wall time, `maxVc` over the pond, the fastest cell where the maximum depth
stays under 1 cm, and the 3 cm wet-extent CSI against the reference.

**Pass bands.** A: `south_gain` < 0.01 m3, pond `maxVc` < 1 mm/s. B: `south_gain` no more than
the reference's plus 1 % of `crest_rain`. C: more water reaches the dry side than all the rain on the crest
cells (`south_gain` > `crest_rain` + 1 m3) within one snapshot interval of the pond reaching the spill, and the total is within 10 %
of ACC's. All: volume error under 0.1 % of the rain (A: of the pond), no `maxVc` over 5 m/s
where the maximum depth stays under 1 cm.

`test_embankment_rain.py` checks the builder and scorer offline on a synthetic two-carriageway
fill.
