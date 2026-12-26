# DamSafety Finder

Finds structures that are **not on the lists**: dams (with or without a pool), road fills that
hold water, ponds, dugouts, open water no hydrography layer has, and the road / rail crossings of streams where a culvert or a bridge
must be. Every candidate is checked against the known-structure layers you give and marked
**listed**, **unsure** or **new**.

Screening aid. The LiDAR is not a survey: check every candidate against an aerial image. A "new"
candidate is new to the lists you gave, not necessarily to the Department.

Install: needs DamSafety Core. Processing Toolbox → DamSafety Finder → Find structures.

## The tools

| Tool | Input | Finds |
|---|---|---|
| `ndfind:embankments` Find fills across streams and draws | bare-earth DEM; stream lines (3DHP / NHD flowlines, optional); roads and railroads (optional) | Every fill that blocks a valley a stream line **or a draw traced from the DEM** crosses: **dam** (holds water), **dry embankment** (a dry / detention dam, a levee, an unmapped crossing), **road fill (ponding)** (a road that holds water: the culvert is missing in the DEM, small or blocked), **road fill**, **long fill (road, rail, canal or levee)** (no road / rail in the layers, but the raised fill runs on 600 m or more: a highway, rail grade, canal bank or levee the layers miss), **at the edge of the terrain data** (a fill within 150 m of missing terrain that its pool reaches: kept, not a candidate); a **dike that holds water beside a channel** (a dam built along a stream, not across it); where each pool gets out (**spillways**); **dug pits** anywhere; **raised ridges** (levees, dikes) on request; a **score** with a model from the score tool |
| `ndfind:ponds` Find ponds and dugouts | water-body polygons (3DHP / NHD waterbodies, NWI, your own), DEM; optionally the class-9 water-surface mosaic (`water_elev.vrt`) to set each pool level from the LiDAR water | **embankment pond** (also a dam at the end of a long, narrow reservoir, with low confidence: check those on an aerial image), **dugout** (natural depressions on request; the log says how many were left out and names those beside lower ground) - the pond engine of Screening tool 16 |
| `ndfind:crossings` Find road and rail crossings of streams | roads, railroads, stream lines; the first tool's fills, a DEM (optional) | Every crossing - the places a culvert or a bridge must be - with the fill there and, with a DEM, the drainage area and the round pipe the rational method asks for |
| `ndfind:water` Find open water in aerial imagery | 4-band or colour-infrared imagery: an ND GIS Hub preset (2018 30 cm 4-band; 2017, 2019, 2020 NAIP colour-infrared), your own GeoTIFF / VRT, or any ArcGIS ImageServer address; **or** a classified LiDAR tile / folder (.las/.laz, ASPRS class 9 = water), **or** a prebuilt class-9 water-count raster / VRT (the statewide LiDAR water mosaic); mapped water bodies, buildings / streets (both optional) | Open-water outlines (one year, or the water of most of several years), each marked **mapped** or not (cast shadows and, with a buildings / streets layer, roofs and pavement in town are left out): the pond outlines for the second tool when no layer has them |
| `ndfind:water_mosaic` Build a class-9 water mosaic from LiDAR tiles | a classified LiDAR tile or a folder of them (.las/.laz, ASPRS class 9); the water classes, their EPSG (only if the files carry none) and the cell size | `water_count.vrt` (class-9 points per cell) and `water_elev.vrt` (their mean elevation, the pond water surface), in North Dakota's UTM 14N (EPSG:26914): build once, then give the count VRT to the open-water tool as its **prebuilt class-9 water-count raster** |
| `ndfind:osm` Extract dams, dikes and culverts from OpenStreetMap | an OpenStreetMap file (.osm.pbf, the Geofabrik extract) | `waterway=dam / weir`, `man_made=dyke / embankment`, `tunnel=culvert`, `ford=yes` as points: one more known-structure layer |
| `ndfind:score` Score fills by how much they look like the listed dams | the `embankments` layers of one or more runs | A model learned from the fills already on a dam list (four kinds; reviewers' marks as trusted labels), and every fill scored 0-1 with it (look at the high-scoring new ones first) |
| `ndfind:evidence` Add evidence to fills | an `embankments` layer; imagery years, NWI, quarries, land cover, soils, the LiDAR return-count and class-9 mosaics, a DEM with buildings / roads (all optional) | Water year after year, bare ground, NWI h / x, LiDAR drop-out in the pool, buildings and roads down the flow path, the 12.5 ac-ft permit check; for scored fills `review_order` (score first, a fill on a pond-outlet line four bands lower, then water, then what is below) |
| `ndfind:review_batch` Pick a review batch | scored fills; cards already reviewed (optional); imagery years, NWI, the LiDAR return-count mosaic (optional) | A batch for review: random control, top-ranked, near the cut, each card with its chance of being picked; a share flagged for a blind second look; on each card the water evidence (`water_years`, NWI code, LiDAR drop-out) |

The first three take **Known structures** (any number of point, line or polygon layers: DWR dams, DWR
dugouts, Unknown Structures, NID dams, NBI bridges, NDDOT bridges / centre-line pipes, USGS stream
crossings, SARP / ABI crossings), a match distance (YOUR value; unsure up to twice it) and an
optional extent. A known point anywhere inside a pond's outline makes that pond listed.

DWR dam points are often at the quarter-quarter section, not on the embankment: on 10 southwest
ND LiDAR tiles the nearest fill to an intact DWR dam was a median 194 m (640 ft) away, 68 % within
300 m. With the DWR lists use about 1000 ft for fills (unsure up to twice it), and look at the
"unsure" ones.

## How a fill is found (`core/embankments.py`)

1. Each stream line is walked downstream over the DEM. A hump is where the ground rises more than
   0.15 m above the lowest ground already passed and falls back below it within `max_len`.
2. **Spill level**: the highest water level at which the ground just above the hump and the toe
   below it are still separate pools. Above it the water gets over or round the fill (a
   spillway, a saddle, the low end). This 2-D test is what drops a bank the line wanders onto:
   above and below join along the real channel at about the toe level.
3. **Height** = spill level - toe (the foot of the downstream face). **Head** = the upstream level
   - toe, less the fall the valley itself makes over that distance. A head of at least
   `min_head`, or a flat pool surface behind the fill (flat ground whose rim is all higher, as a
   hydro-flattened lake is), = the fill holds water.
4. **Storage** and pool area at the spill level (the LiDAR cannot see under water: a pool surface
   counts as ground, so storage is above the water surface only). A pool reaching the analysis
   window is marked `open_pool` (storage is a minimum).
5. A road / rail mask (the centrelines, 6 m either side) tells a road fill from a dam.
   A fill on no road layer whose **raised ground runs on** (`ridge_len_ft`: the cells standing
   more than max(0.5 m, 30 % of the crest height) above a 75 m grey opening of the ground, joined
   to the crest, measured along their long axis within 600 m) for `long_fill_m` (600 m) or more
   is a **long fill**: a farm dam ends on the valley sides. Added in 0.3.0 after a Wells County
   review (2026-11-12): the top-scored "dams" were canal banks and a divided highway missing from
   the road layers; every dam the reviewer confirmed was under 400 m.
6. **Spillway**: where the pool first gets out when the water rises a few centimetres above the
   spill level (the middle of the shortest way out through the cells it floods). On the fill at
   the line = it overtops there or has a notch / pipe there; beside it = an auxiliary spillway, a
   saddle or the end of the fill. Layer `spillways`, and `spillway`, `spill_dist_ft`,
   `spill_width_ft` on each fill.

**Draws with no stream line** (`DRAIN_AC`, 10 acres; 0 = off; `core/terrain.py`). The DEM is read
again at 10 m, the narrow raised features (fills, roads, embankments narrower than 60 m) are opened
away, and flow is routed by a priority flood (each cell drains to the cell it was reached from, so
a pit drains over its rim). Every draw that drains at least `DRAIN_AC` becomes a line and is walked
exactly like a stream line; `line_source` says which kind of line found the fill. The pad round
each 5 km square is 3 km so most of a draw's basin is in the window.

**Lines out of each pond** (`POOLS`, on whenever the draws are; `POOL_MAX_AC`, 50 acres; 0.6.0;
`core/terrain.py` `pool_seeds` / `pool_lines`, step 11 of `core/embankments.py`). Most farm ponds
drain only a few acres, less than the draws take, and a draw that does reach a pond can cross its
dam at a low spot. So every pool in the DEM gets a short line of its own: the most interior cell of
each flat water surface (level, with higher ground all round it, read two cells out; a pond in a
swale with gentle sides is tried again on its own water level) and the deepest cell of each closed
depression at least 0.15 m deep, walked out through its outlet down the same opened 10 m routing as
the draws. On such a line only a hump within 50 m below where it leaves its own pool is tested (the
pool's own fill), the toe is looked for within `pool_toe_m` (40 m) of it, the line is never turned
round, the pool must reach `min_pool_m2` (400 m2; see small ponds below), a road over the outlet is
left to the road tools, and a
pool line whose own path drains `POOL_MAX_AC` or more at the crest is left to the draws. Its
`drain_ac` is the most of: its own path at the crest, all the ground whose water reaches the seed's
own pool (each cell once, though flat routing can split a pond's water over several outlet cells
and a path can step out of the pool and back), and, when the fill holds a closed pool at its
outlet, all the ground draining into that pool whose water the routing takes out near this fill
(a creek the routing sends out through a culvert elsewhere is not this fill's; a pool the window
cuts is not read). A pool covers a 10 m routing cell only where it holds at least 40 % of it, so a
creek or another pond beside it is not part of its pool. So `drain_ac` on a pool line is the
ground that feeds the pool, not the flow at one point, and it can differ from the flow over the
crest either way. It is written and it feeds the score; it does not decide whether a fill is
kept or what kind it is. For 0.7.0 a change was looked at for long fills (road, rail, canal
or levee), whose drainage looked too big: leave out the seed's pool when the held pool was read.
It was **not** made. On two ND tiles (`z14x48y523` and `z14x63y516`, 574 long fills on pool
lines) 20 long fills (3.5 %) have a `drain_ac` over twice the largest flow within two routing
cells of the crest and more than 1 acre above it; in 17 of the 20 that comes from the pool the
fill holds (a road ponds water from more ground than runs over any one point of it), which the
change would have kept, and in 3 from the seed's pool. The change would have altered 17 of the
574, most by under an acre, and left 2 under half the flow at the crest. Many more long fills
read low than high (74 of the 574 under half the largest flow near the crest, which is often a
draw beside the pool and not its own water). The limit stands: on a pool line `drain_ac` is good
to tell a few acres from a few hundred, not to size a pipe. Where a draw and a pool line read the
same fill, the draw's reading is kept. `line_source` = `DEM pool outlet`. The flat-water rim test
reads the ground two 3 m cells out and allows at most 16 % of it 0.1 m or more below the water
(`max_lower` in `terrain.flat_pools`). That cut is a known limit and is left as it is in 0.7.0: a
pond whose rim reads right at 16 % is found or missed on a small difference (one Iowa census pond
read 14 % with the cells laid one way and 20 % laid another). What has changed is that the cells
are now on a fixed grid, so such a pond gets the same answer in every run - found every time or
missed every time - instead of an answer that moved with the run's box.

**Small ponds** (0.7.0). On Iowa's census of pond dams most of the missed dams with a crest under
40 m had a pond under 400 m2, too small for the pool-line tests (on three tiles: 60 of the 85
missed by the study's measure and 67 of 85 by an independent check; median pond 270 m2 and
194 m2). Two things changed: a flat water surface now seeds a line from 100 m2 (it was 300 m2;
the area counted is that of the cells whose neighbours are all at the water level, which leaves
out the water's edge cells, so this is a pond of about 250 m2 on 3 m cells), and on a line that
comes out of a flat water surface a pool of `own_pool_m2` (100 m2) is enough when the pool the
fill holds contains that water surface. A small pond is usually a flat water surface and a closed
depression at once, and their two seeds often fall in one 10 m routing cell, where only one line
starts: that line counts as coming out of the flat water too. A line out of a closed depression
with no flat water in its cell keeps the 400 m2: there the small pools were mostly field hollows
and ditch pits (in the study, letting every seed keep a 100 m2 pool gained 17 dams for 375 fills
that were not on one).

What this buys is small and uneven, and no dam was lost to it on any tile tried. With the 0.6
engine, on the four Iowa tiles of the study: 14 more census dams found for 21 more fills not on
one. On six Iowa tiles the study had not used: 2 more dams for 43 more fills not on one, and on
the two of those where both were run the second change added no dam over the first. Expect a few
more dams per thousand outside pond country like south-west and east Iowa, for about 1 % more
fills. With 0.7.0's fixed grid, on the four Iowa tiles of the study (768 census dams present),
the two changes together find 21 more dams and lose none (583 against 562; crests under 40 m:
111 against 99 of 203) for 15 more fills not on a census dam. On six ND tiles they add 31 fills
and drop 13 of 2,545 (a fill counts as the same when one is within 30 m in the other run; matched
by `find_id`, or within 10 m where the id differs, it is 40 added and 22 dropped, the same 18 more: nine fills moved 10 to 30 m), and
the same 61 of 76 Intact listed dams have a fill within 300 ft.

`pool_toe_reach_m` (a script setting, off = 0) takes the toe of a pool-line fill as at least the
lowest ground that far below the fill. With 10 m it found 28 more dams for 223 more fills not on
one on the study's tiles, and on three tiles the study had not used 12 more dams for 396 more
fills not on one; it also raised the height of 4 in 10 pool-line fills already found (median
1 ft). It is left off: it costs many fills per dam, and turning it on changes the heights the
score was learned on.

**Brim-full ponds** (step 12; 0.6.0). A pond full to within 0.15 m of its spill level reads as
joined to the ground below its dam from the beach cell just above the dam, so it used to be
dropped. Such a fill is tested again from the pool's lowest ground on the line, with its toe within
`pool_toe_m`; it is kept only when that pool reaches `min_pool_m2`, gets out at this fill (outlet
within `outlet_m`) and drains under 200 acres (a floodplain beside a creek reads the same way).
Its original ground and dug share are read from the pool's far shore, not the beach. `rescued` =
yes.

**Dug pits** (`DUGOUTS`, on; `core/ridges.py`). A pit below the DEM's grey closing by 120 m, at
least 1 m deep, 150 m2 to 2 ha, filling at least 85 % of its smallest rectangle, no more than 8
times as long as wide, with spoil (the upper quarter of the ground within 8 m at least 0.3 m above
the ground 20-40 m out). Layer `dugouts` (depth below the rim / spoil tops, area, sides,
rectangularity, spoil height, volume), checked against the known structures.

**Raised ridges** (`RIDGES`, off; `core/ridges.py`). The DEM minus its grey opening by 60 m (what
stands up and is narrower than that), at least 1 m high, at least 80 m long, 5 times as long as
wide and straight (it fills at least 60 % of its smallest rectangle), off the road /
rail mask widened to an embankment's base and not one of the fills already found. **dike / levee
(holds water)** when a closed depression at least 0.3 m deep lies along it. A review list: farm
pads, drain spoil banks, shelterbelt snow berms and natural ridges pass too (in the Absaraka box
before the straightness and rail-base tests: 43 ridges, many rail beds and meander spurs).

**Score** (`MODEL`; `core/score.py`). A ranking of the new fills by how much they look like listed
dams, not a probability. DamSafety Finder ships two models:

- `models/nd_fill_score_trees_2026-11.json`, **the default since 0.5.0**. It is the **0.5 trees**
  kind (see Scores below), learned 2026-11-13 on 66 USGS 1 m tiles in 7 ND regions (Red River
  Valley, drift prairie north and south, Coteau north, central south, northwest, southwest) with
  the 0.5 engine. That is 7,612 fills, 678 of them "listed": within 300 ft of a dam on one of the
  dam layers the runs were given - the State's dam layers, the NID and the SARP barrier layer -
  not only of an Intact dam on the ND dam list, as this page said until 0.7.0. 206 of the 678
  were matched to the SARP layer and 6 to the NID, the rest to the State's layers. Of the 206
  SARP rows, 94 are dams SARP itself estimated (they are on no dam list), 71 are copies of the
  State list, 36 come from the NID, 4 from OpenStreetMap and 1 from another source. (A SARP
  row's `known_id` is its NID id when it has one, as before - 1,093 of the 7,888 rows of the
  pack's SARP layer - and otherwise, since 0.7.0, its SARPID; until 0.7.0 such a row had its dam
  name (4,425 rows, a name many rows share, such as "Wetland 2") or its feature number (2,370).
  The model was not relearned.) Left out: fills listed 300-1000 ft away, and 64 fills on listed dams that the list calls
  breached, removed, not built, submerged or inconclusive. No reviewer marks are in it.
  - **Each region held out** and scored by a model learned on the other six (AUC against listed
    dams): Red River 0.87, drift north 0.87, drift south 0.85, Coteau north 0.89, central south
    0.93, northwest 0.91, southwest 0.91. The 0.4 score's 11 measurements, learned on the same
    fills, give 0.82, 0.75, 0.78, 0.69, 0.87, 0.82 and 0.83.
  - **On a reviewer's aerial marks** (245 cards in Wells, McLean and Billings counties, 31 dams,
    none used in learning), it ranks the dams with AUC 0.89. The 0.4 model, on the 0.4 candidates
    that were reviewed, gave 0.63: a difference of +0.26 (95 % interval +0.16 to +0.36). Leaving
    out the 21 cards inside a training tile gives 0.87 against 0.62.
  - **Top 30 cards of each county:** 25 dams with this model against 18 with the 0.4 model (paired
    bootstrap +1 to +11). Wells, the flat drift prairie where most ND stock dams are, gains too:
    AUC 0.85 against 0.73.
- `models/nd_fill_score_statewide_2026-11.json`, the 0.4 default. It is a logistic score on 11
  measurements, learned on 66 tiles plus Wells County with 12 marked dams. It still scores.

The reviewed cards were picked by the 0.4 model (its top 60 and 30 at random in each county), so
these figures compare rankings within that set. Most not-listed fills are still not dams: review
them. Relearn the score for your area with the score tool, from runs over areas with many listed
dams. The cross-validated AUC it reports says how well it ranks dams it has not seen.

Fills closer than 60 m are one. The DEM is read in 5 km squares with a pad, so a county runs in
bounded memory.

**The same ground gives the same fills, whatever box you run** (0.7.0). Up to 0.6 the squares and
the 3 m and 10 m cells were laid out from the south-west corner of the run's box, so moving the box
by one metre moved every cell: most crest points shifted by a cell or two and almost every
`find_id` changed. Now:

- the squares are those of a **fixed lattice** in EPSG:5070 (corners at whole multiples of the
  square size, 5 km). A square the box only touches is still read and searched whole, with its
  full pad; one fill per pool and one fill per 60 m are settled over those whole squares, and only
  then are the fills outside your box left out;
- every DEM window is grown outward to a fixed grid: whole multiples of 30 m, the smallest length
  that both the 3 m fill cells and the 10 m routing cells divide. For other cell sizes it is their
  smallest common multiple (2 m and 10 m: 10 m). When that is over 300 m, or a cell size is not a
  whole millimetre (3.3 m and 10 m meet only every 330 m), each grid is grown to whole multiples
  of its own cell size instead: the cells still fall on the same ground in every run, the two
  windows just end up to one routing cell apart.

So a fill inside two different boxes is the same fill in both: same point, same `find_id`, same
readings. What can still differ is a fill near a line of the 5 km lattice when the square on the
other side of that line is in one run and not in the other: two squares can read the same fill or
the same pool, and which reading is kept is settled between the squares a run has (the log says
how many fills were dropped that way). A box that only clips a square costs the whole square in
time. The square size (`tile_m` in a script) is part of the lattice: change it and fills near the
square edges can change.

**A 0.7.0 run next to a 0.6 run of the same area.** Where the cells fall decides more than one
would like: a pond near a threshold (5 ft of height, 400 m2 of pool, a rim reading) is found with
the cells laid one way and missed with them laid another. Measured with 0.6.0 itself on two Iowa
tiles, by moving its box 7 m: 474 of 1,569 fills (3 in 10) had no fill within 30 m in the other
run, and of 277 census dams found 22 were lost and 18 others gained. On one of those tiles three
box positions of 0.6.0 found 118, 118 and 111 of the census dams, and three cell positions of
0.7.0's first change found 113, 111 and 111. Fixing the grid ends that change from run to run. It
does not make the choice of grid a better one: the fills of 0.7.0 differ from a 0.6 run's by
about as much as two 0.6 runs differed (six ND tiles, the fixed grid alone: 738 of 2,535 fills of
0.6.0 have no fill within 30 m, 748 are new; Intact listed dams with a fill within 300 ft 63,
then 61; four Iowa tiles: 586 census dams found, then 562, and 583 with the small-pond changes
above), and a real pond near a threshold that the fixed grid misses is now missed in every run.
Review marks are matched by location for the same reason: of 24 cards marked on 0.6 fills in
those ND tiles, 19 still have a fill within 30 m (6 of the 8 marked yes) and 21 within 60 m
(all 8 marked yes).

**Ids.** `find_id` is made from the crest point (an 8-digit code of its x, y rounded to 1 m), so
it is stable between runs of 0.7.0 and later over the same terrain data and settings, whatever
the box. It is **not** stable across versions: ids from 0.6 and earlier do not carry over, and a
later version that moves a crest point by a cell changes that id. Marks made on an older version
are matched to the new fills by location, not by id.

The crossings tool (drainage areas) and the evidence tool (flow paths below a fill) route the DEM
in squares of the same kind of fixed lattice, and the open-water tool lays its squares and its
cells the same way, so their results do not depend on what else is in the run either. The pond
tool reads each water body in a window round its own outline, and the evidence tool reads imagery
in a window round each fill's pool: neither depends on a run's box, so they are as they were.

**The edge of the terrain data** (0.7.0; step 13 of `core/embankments.py`). Where the DEM has no
cells - outside a LiDAR project, past the end of the file, in a hole - the spill test cannot see
the ground, and the missing cells stand as a wall. A spur beside the edge then reads as a dam
holding back everything on its other side. The case that showed it is on the ND / SD line (tile
`USGS_1M_14_x61y509`, 45.935419, -97.520507): 0.6 read it as a 17 ft "dam" with a 262 acre pool
and a score of 0.69, 39 m from where the terrain stops; its "toe" is a draw that really drains
away through the missing ground. (0.7.0, on its fixed grid, reads the same fill as 15.3 ft with a
263 acre pool, 128 ft from the missing cells, and with the edge rule off scores it 0.34 with the
default model.) So:

- every fill has `edge_ft`, the distance from its crest to the nearest missing terrain cell (blank
  when there is none within 1,000 m). It is measured on the 3 m cells of the run, so no edge can
  be stepped over. Holes smaller than 100 m2 are not counted (`edge_min_m2`): a few missing cells
  inside the data are not its edge;
- the wall can only change a reading when the fill's pool, at its spill level, touches the
  missing cells. So a fill within 150 m of missing terrain (`edge_m_max` in a script; 0 = off)
  **whose pool reaches the missing terrain** is kept, with the kind **at the edge of the terrain
  data** and a note that starts "at the edge of the terrain data: missing terrain acts as a wall
  here" and says what it would otherwise have been called. It is **not a candidate**: it has no
  score, it is not handed to Screening, a review batch does not pick it, and the score tool
  neither learns from it nor scores it. Its height and pool are written as read, wall and all;
- a fill that near the edge whose pool stays clear of the missing cells keeps its kind: nothing
  missing takes part in its reading. `edge_ft` says how near it is;
- farther off than 150 m, a fill whose pool reaches missing terrain keeps its kind, with low
  confidence and a note of how high above its toe the pool first touches the missing cells.

Why not every fill within 150 m (`edge_needs_pool` False in a script does that)? It was tried
first. On an Iowa tile that is 45 % outside its LiDAR project (`z15x41y460`) it set aside 10
fills, 6 of them on dams of the State's pond-dam census: real ponds read correctly, with no
missing cell anywhere near their water. With the pool test 1 of the 10 is set aside (a census dam
whose 1.5 acre pond does run into the edge of the data) and the other 9 keep their kinds. On the ND
tile of the case above it is 4 of 246 fills with the pool test, the case above among them (15.3 ft
on 0.7.0, 128 ft from missing terrain, which its pool reaches), against 7 without it; none of
them is listed.

It is a kind, not a yes / no field, because everything downstream already chooses by kind:
Screening is handed the kind `dam` only and a review batch takes `dam` and `dry embankment`. A
new kind falls out of both with no further change, and anyone filtering or colouring the layer by
`kind` sees it at once; a flag would have needed a test added in each place, and a place missed
would have passed these fills on as candidates.

Taking the missing cells as open ground, where water gets out, instead of as a wall was tried and
is **not** done (`edge_open`, a script setting, off). It does not remove the case above: that pool
meets the missing cells only 0.1 ft under its spill level, so with the cells open it is still a
15 ft "dam". What makes it is the ground behind the spur: a valley far deeper than the "toe" (the
"pool" averages 32 ft deep for a 15 ft "dam") that leaves through the side of the 1,200 m search
window, which stands as a wall too. And it would drop real dams: a reservoir's flat water surface cut by the end of the data gets out at
once through open cells.

Limits. A real dam within 150 m of the edge of the data whose pool reaches the edge is set aside
too: run it again with terrain that covers both sides. A false dam of this kind more than 150 m
from missing terrain is not set aside (it carries the pool note when its pool reaches the missing
cells). The search window acts as a wall in the same way wherever a pool runs off it (`open_pool`
= yes, "storage is a minimum"): that is as it was. A DEM that stores open water as missing cells
would put many pond dams at an "edge": raise `edge_min_m2` above the largest water body, or set
`edge_m_max` to 0, for such data (USGS 3DEP 1 m tiles store water as a level surface, not as
missing cells). An edge fill can still take the place of a real fill within 60 m of it or on the
same pool, as before.

The elevation unit is what the raster records (its band unit or a vertical CRS;
USGS 3DEP files, `USGS_*`, are metres); a DEM that records none is refused until you choose Metres
or Feet (feet read as metres made every fill 3.28 times too high). The log says which unit was
used and warns when the ground it reads is outside North Dakota's 229-1070 m. The warp reads the
full-resolution cells and keeps the values as stored (`core/warp_opts.py`, as Screening).

**What the output is.** A list to review, not a set of dams ([REVIEW.md](REVIEW.md) is the
reviewer's page). In the review of 2026-11-11 none of
5 "new dam" candidates checked on aerial photos was a dam (farm and road-ditch fills, a rail
curve), and dikes beside a channel (lagoon and pond dikes) are not fills across it: turn on the
raised-ridge search for those. Sort by the score and check each candidate on imagery.

**Cancel** stops within the tile and the tool fails with "Cancelled" (the GeoPackage holds only
the part done). Every output GeoPackage has a `run_info` table: the tool, the Finder version,
GDAL, the time and every setting and input.

What it cannot find: a fill the DEM has been hydro-enforced through (a culvert cut through it), a
breached dam (correctly: it no longer blocks the valley), a pond with no polygon (draw it from imagery with the fourth tool).

## How open water is found (`core/water.py`)

NDWI = (green - near-infrared) / (green + near-infrared). A cell is water when NDWI is at least
`threshold` (0.15; YOUR value - check it on a known pond in the image you use) **and** its
near-infrared is at most `nir_frac` (0.25) of the land's median (open water is dark in NIR; a
metal roof, gravel, rail cars and shadows can have a positive NDWI but are not). The mask is
opened and closed by one cell, and a patch must be at least `min_ac` and somewhere at least
`min_width` (10 m) wide, which drops road and rail ditches. Each patch is marked `mapped` when at
least half of it lies on the mapped water-body layer. Give the `water` layer to *Find ponds and
dugouts* to ask the LiDAR whether each pool is held above the ground.

**From a classified LiDAR point cloud instead of imagery** (`core/lidar.py`): give a `.las`/`.laz`
tile, or a folder of them, in `LAS` / `LAS_DIR`. A cell is water when the cloud holds at least
`LAS_MIN_PTS` points of a water class (`LAS_CLASSES`, ASPRS class 9 by default) - no NDWI, sun
angle, shadow or imagery-year to guess at, because the classification is already made (USGS 3DEP
delivers classified LAZ). The points are read with laspy when it is installed (LAS and LAZ), else
a small pure-numpy reader here for uncompressed LAS (so the class filter and rasteriser are
unit-tested without laspy or GDAL); the reader launches no outside process. The same open /
min-size / min-width filters and output follow. Pass `LAS_EPSG` only when a tile carries no CRS of
its own.

**From a prebuilt class-9 water-count raster** (`WATER_RASTER`, band `WATER_BAND`): the statewide
LiDAR class-9 mosaic, rasterised once (point count per cell), is read as the water source - a cell
is water where its count is at least `WATER_COUNT_MIN`. This is the scalable path: reading the raw
LAS for a whole state is far too much, so you pre-rasterise it once and the tool reads the raster
(its nodata, and the -999999 LiDAR nodata, read as no water). Imagery, a raw-LAS folder and this
mosaic are three alternative sources for the one tool.

The mosaic itself is built by the **Build a class-9 water mosaic from LiDAR tiles**
(`ndfind:water_mosaic`) tool: point it at a folder of classified tiles and it writes, per tile, a
water-count GeoTIFF (class-9 points per cell) and a mean-elevation GeoTIFF (the pond water
surface), then a `water_count.vrt` / `water_elev.vrt` over them in the regional metric grid (North
Dakota's UTM 14N here; CONUS Albers in the U.S.-wide DamIT build). Every tile snaps to one global
grid so the VRT has no seams, and the builder reuses `core/lidar` so it launches no outside
process. Build the mosaic once, then feed `water_count.vrt` to the open-water tool above; the
mean-elevation mosaic is the pond starting level for a later *Find ponds* / Runner step.

An image service is downloaded for the extent only (grown outward to whole multiples of the
cell size since 0.7.0, so the service resamples on to the same cells for any box), in 2000-pixel
GeoTIFF tiles kept beside the output (`<output>_imagery/`; a rerun reuses them). A kept tile is
read again only when its corner and size are the ones asked for, to a hundredth of a cell; any
other file of that name (a tile kept from an older run whose corner was not on that grid: the
file name rounds the corner to the metre) or a tile that cannot be opened is downloaded again. The ND GIS Hub's 2021-2024 statewide NAIP is
natural colour only (no near-infrared band) and cannot be used. Imagery shows the day it was flown: a dry year misses ponds, a wet year adds flooded
fields. Pick several years: a cell is then water when it is water in at least `PERSIST` (half)
of the images that cover it, so the ponds stay and a field flooded in one wet year goes
(`wet_share`, `images` on each patch).

## Ponds: NWI codes and dugout shape

The ponds tool reads an NWI layer's wetland code (its `ATTRIBUTE` field, when no type field is
given): a code ending in **x** (excavated) is a dug pit for the pond engine, **h** (diked /
impounded) is noted when the LiDAR shows no embankment holding it (`nwi_modifier`). A natural
depression whose outline fills at least `DUG_RECT` (85 %) of its smallest rectangle (and is at
most 2 acres) is called a dugout: potholes are round or ragged, dug pits are rectangles
(`rectangularity`).

## What 0.5 adds to each fill (`core/embankments.py` steps 7-10)

New fields on every fill; they describe it, and only one of them drops a fill (one fill per pool):

* **The pool's outlet**: `outlet_dist_ft` (how far the spill point is from the raised fill; a dam
  holds its pool at the outlet), `spill_on_fill`, `same_pool` (other humps on the same pool that
  were dropped: spoil heaps round one dug pit, a road across a pond), `drain_ac` and `drain_ratio`
  (contributing area, and its ratio to storage: a "dam" with no drainage is a pit, a hilltop or a
  ridge nose).
* **Above original ground** (the NRCS 378 idea: an embankment pond holds 3 ft or more of water
  against its fill above the original ground; a dug pond holds none): `ag_head_ft` = spill level -
  the original ground put back under the fill, and `below_frac` = the share of the pool's volume
  below that ground (about 1 for a pit dug into level ground, about 0 for a pool behind a fill).
  This is reasoning from the definitions, not a published method.
* **Shape**: of the pool, `rect` (area / smallest rectangle), `elong`, `wall_slope` (dug pits
  are about 1.5:1) and `mounds` (spoil heaps round it); of the fill, `top_w_ft` and `side_sum`
  (upstream + downstream face, horizontal per vertical).
* **Terrain** round the crest: `relief_ft` and `slope_pct` (flat prairie, rolling breaks, cut
  badlands), for the terrain-aware score; `pool_lat` / `pool_lon` (the pool's middle, where the
  evidence tool looks for water).

Distances along the stream line are true metres whatever the line's direction, and the toe walk
stops at the foot of the downstream face on a steep draw (before 0.5.0 a steep draw could carry
the toe on and make a fill 2-3 times too high).

## Scores: four kinds, and reviewers' marks (`ndfind:score`)

`KIND`: **v1** (the 11 measurements of 0.4), **0.5** (every 0.5 measurement, one fill per listed
dam: the fill nearest each listed point is the dam, the rest of its bag is left out), **0.5
terrain** (also hinge terms and flat / rolling / cut copies of every weight) and **0.5 trees**
(bagged PU boosted trees on the 0.5 measurements). `MARKS`: a CSV of `find_id, mark` (yes / no /
unsure) from a review: each mark replaces that fill's own listed / not-listed label, at weight
`marks_weight` (an unsure one as half a dam, half not). Learn marks per region (a prairie model, a
breaks model): marks from one terrain can misrank another. Each fill gets `score` and
`score_note` (outside the training range, or a terrain group with few listed dams to learn from).
A fill on a listed dam that the list itself says is not there (a dam layer with a `status` field,
as the DWR list has: Breached, Not Built, Removed, Submerged, Location Inconclusive ...; only
Intact counts) is left out of training and of the checks: neither a dam nor background. Every
candidate carries that status as `known_state`.

## Evidence the DEM cannot give (`ndfind:evidence`, `core/evidence.py`)

For each fill of an `embankments` layer, every source optional:

* **Water year after year** (`IMAGES`, one line per image: `YEAR | file or ImageServer | bands`):
  NDWI in the pool on each image, `img_years`, `wet_years`, `wet_share`, `first_wet`, `wet_list`.
  The default is every ND GIS Hub year with a near-infrared band (NAIP colour-infrared 2009-2020,
  the 2018 4-band 30 cm). **Check a service's band order** in its keyProperties: the GIS Hub
  colour-infrared years are NIR, green, blue (`nir=1 green=2`), not the classic NIR, red, green.
  Two images of one year count as one year, water in either. `bare_share`: bright bare ground
  (pits, quarries, fresh spoil) on a 4-band image.
* **NWI** (`nwi_code`, `nwi_h` impounded, `nwi_x` excavated, `nwi_regime`), a **quarry** layer
  (`in_quarry`, 50 m), the **pasture** share of a land-cover raster (CDL), a **soil** rating.
* **LiDAR drop-out** (`lidar_points`: the per-cell count of all returns that *Build a class-9 water
  mosaic* writes with `POINTS`; `lidar_water`: its class-9 count): water swallows the pulses, so a
  pond too small to be flattened or classed shows as empty cells. `lidar_pool_empty`,
  `lidar_ring_empty`, `lidar_contrast`, `lidar_class9`; blank where no survey covers the pool
  (a gap between tiles, the empty corner of a tile cut by a project edge or a VRT of
  per-project VRTs is not "empty": a cell counts as surveyed inside a tile and within reach of
  that tile's own returns, so a pond void inside the survey still reads empty and a gap between
  two surveys is not bridged).
* **What is below** (with a DEM and buildings / roads): buildings and road crossings down the flow
  path within 1, 3 and 5 miles, and `conseq`, a second sort for the review. `permit_check` = yes
  when the storage is over 12.5 acre-feet (an ND water permit), for every fill with a storage.

The image years of one fill are asked for together (6 at a time). Two things are left alone
once they give **no answer** 3 times in a row (they cannot be reached, the wait runs out, or they
say they are unavailable: HTTP 502, 503 or 504), with one line in the log instead of one per fill
and year, and tried again after 10 minutes:

* an **image host**, when no request sent to it for a fill was answered, they were all asked once
  more and again none was answered (no network, the server down);
* **one image year**, when it gave no answer for 3 fills in a row while the host's other years
  answered. A year that is down does not cost its time-out on every fill, and never stops the
  other years.

An answer that is an error about the place asked for (an HTTP 500 over a gap in one year's
imagery, a page that is not an image) is "no image" for that fill only and is never a reason to
leave the year alone: a gap a few fills wide does not take the year from the fills beyond it,
which read as they did in 0.6.0. A fill whose year was not asked because its service had been
left alone says so: the evidence layer then has a field `img_skipped` (the years, e.g. `2013`;
the field is there only when this happened), and a review card says it in `evid_note`.

A service can answer with an image that holds no data. (On 2026-11-13, while the ND GIS Hub was
slow, 13 of 670 images gave no reading from tiles that were on disk, and read normally when
downloaded again; the tiles themselves were not inspected.) Such an image is not kept: that
year is "not read" for the fill, and the next run asks for it again. The same goes for a tile on
disk that cannot be read (a download cut short): it is removed, and the next run asks for it.

### Sort by water and what is downstream, as a second sort (`review_order`)

When the fills carry a score, the evidence tool writes `review_order` (1 = look at this first):

1. by **score band** first: bands 0.1 wide, the highest first (0.9 to 1.0, then 0.8 to 0.9 ...).
   A fill on a **pond-outlet line** (`line_source` "DEM pool outlet") counts **four bands lower**
   than its score, after the other fills of that band (0.7.2): one scoring 0.85 is looked at with
   the others of 0.4 to 0.5. Its score is not changed;
2. inside a band, **water first**: a fill with open water in its pool in 2 or more of the image
   years read (`wet_years`) before one with less (0.7.1). A yes / no, not a count;
3. then by **`conseq`**, the highest first, when it was computed (a DEM with buildings
   and / or roads). `conseq` counts 3 for each building in the first mile down the flow path, 2
   for each in miles 1 to 3, 1 for each in miles 3 to 5, and 1 for each road crossing in the
   first mile;
4. then by the score itself, then in the order the fills came.

So water and what is downstream only reorder fills the score cannot tell apart: a fill never
passes one in a higher band, however wet it is or however much is below it. A fill with no
water history read or nothing computed below it counts as dry / as 0 there, and a fill with no
score comes last. Why water: on a North Dakota review sheet of 90 dry fills (no pool in the
LiDAR) picked at random, 6 of the 22 with water in 2 or more of the 10 image years were dams,
against 2 of the other 68. Water says pond, not dam: a dug pond holds water too.

**How far down to work.** On the two North Dakota review sheets of 2026-11-16 (Finder 0.7.0
fills, 66 tiles), 55 of the 60 top-scored unlisted fills (0.73 and up) were dams, and the dams
with no pool in the LiDAR, which are rare (about 9 % of such fills), scored 0.5 to 0.75. On the
statewide sheet of 2026-11-18 (90 cards at random inside score bands of the statewide run) the
fills off pond-outlet lines were dams:

| score | dams |
|---|---|
| 0.73 and up | 10 of 10 |
| 0.60 to 0.73 | 13 of 16 |
| 0.50 to 0.60 | 11 of 16 |
| 0.40 to 0.50 | 6 of 12 |
| 0.30 to 0.40 | 2 of 10 |

and the pond-outlet fills 3 of 8 at 0.73 and up, 2 of 10 at 0.5 to 0.73, 0 of 8 at 0.3 to 0.5.
Work down the list to a score of about **0.5** (about 0.4 if one dam in two cards is worth the
time); below that, real dams are few and far between. The **CSV is written in this order; the layer keeps
the fills' own order** (sort it on `review_order` in the attribute table). Without a DEM there is
no downstream step: the order is by score band (pond-outlet fills four bands lower), then water
(2 or more image years), then score. With neither a DEM nor image years it is by score band, with
the pond-outlet drop, then score. The rule is `core/evidence.py` `review_order`.

`BUILDINGS` and `ROADS` start from the suite's offline data pack when one is set up in DamSafety
Core: the structure inventory the Hazard tool counts (`NSI_structures`; else `USA_Structures`,
else `NDGISHUB_address_points`) and the NG9-1-1 roads (`ND_roads_NG911`; else `ND_county_roads`).
They are used only with a DEM, can be changed or cleared, and stay empty when no pack is set up.
Both layers are read through their spatial index, a 10 km tile at a time.

`review_order` is a work list, not a ranking of dams and not a hazard class: `conseq` counts
buildings near the flow path below a fill, not what a breach would reach. **The review batch does
not use it** (next section).

## Review batches and honest numbers (`ndfind:review_batch`, `core/review.py`, `core/evaluate.py`)

**Marking a batch:** [REVIEW.md](REVIEW.md) is the step-by-step page for a reviewer: how to set
QGIS up so one card takes about half a minute, what each mark means, and how the marks get back
into the score.

A review batch is the Finder's experiment: the marks are the only ground truth. A batch samples
the cards not yet reviewed (give it the earlier marks file as `REVIEWED`). It holds a **random
control** (about 18 %: the unreviewed cards with the smallest hash of the card id for the `SEED`,
so the control stays put from one model version to the next, and a later round with the same
seed takes the next-smallest hashes), the **top-ranked** unreviewed cards (about 37 %) and cards
**near the cut** (ranks k to 3k, at most `CAP` from one 5 km tile), and flags about 12 % for a
blind second reviewer. Every card carries `incl_prob`, the chance it had of being picked from the
unreviewed pool (`pool_n` cards; the tile cap counted), so `evaluate.ht_share` turns a batch's
marks into the share of real dams among the unreviewed cards with an honest interval (a control
with no dams still gives an upper bound, not 0 +/- 0). For the whole list, add the cards marked in
earlier rounds at `incl_prob` 1: they are a census of what has been looked at.

### The water evidence on each card (`EVIDENCE`, on by default)

After the batch is picked and written, the tool reads the water evidence of the picked cards only
and writes the layer and the CSV again with these fields right after the batch's own:

| field | meaning |
|---|---|
| `water_years` | the card line, for example `6 of 10`: open water in the pool in 6 of the 10 image years read |
| `wet_years`, `img_years`, `wet_share`, `wet_list` | the same as numbers, and the years with water |
| `nwi_code`, `nwi_h`, `nwi_x` | the NWI wetland code at the pool; h = impounded, x = excavated (needs `NWI`) |
| `lidar_pool_empty`, `lidar_contrast` | the share of the pool with no LiDAR returns, and that share less the ring's round it (needs `LIDAR_POINTS`) |
| `evid_note` | in words, why something is blank or short: `no image year could be read`, `2 of 10 image years could not be read`, `no NWI layer given`, `no LiDAR count raster given` ... |
| `bld_1mi`, `roads_1mi`, `conseq` | what is below the fill, **only when the fills came with it** (an `evidence` layer made with a DEM); the batch never computes it |

* **Only the water years need no input in North Dakota**: `IMAGES` starts as the ND GIS Hub
  years with a near-infrared band. The NWI code and the LiDAR drop-out appear when you give those
  layers. A card whose fill already carries a water history (the fills are an `evidence` layer)
  keeps it, and nothing is downloaded for it.
* **Time**: a few seconds a card the first time with the default ten image years (one small
  image per card and year, six asked for at a time). Measured on 68 marked McLean County cards
  with the NWI and LiDAR layers too: 119 and 134 seconds (670 requests, 2026-11-13), 310 seconds
  in a run while the service was slow, and 236 seconds (3.5 seconds a card) on 2026-11-14; 23 to 26 seconds for a second run, which asks for
  nothing it has (the image tiles are kept in `<output>_imagery` beside the GeoPackage, 134 MB
  for those cards).
* **Offline, or the image service is down**: the batch is on disk before the first request. A
  request is given up when the service does not connect, or sends nothing more, for 30 seconds
  (the time-out bounds each wait, not the whole request: a service that keeps sending, however
  slowly, is not cut off). When no request to a host is answered for a card, its years are asked
  once more, and then the host is not asked again in that run (one warning). The cards then have
  `water_years` **blank**, not `0 of 10`, and `evid_note` says no image year could be read. One
  image year that gives no answer for 3 cards in a row is left alone the same way while the
  other years go on, and the cards after say which year was not asked. An error answer over a
  gap in one year's imagery is a missing year for those cards only. A source that cannot be read, or any error in the evidence step, is a
  warning; the batch stays as picked.
* **A slow service**: a card reads `4 of 8` when two of ten years could not be read, and
  `evid_note` says so. Run the tool again with the same settings: the same cards are picked and
  only the missing images are asked for.
* **The evidence never picks.** The pick reads the card's id, place and score only, and is made
  first. The cards, their order, `rank`, `incl_prob` and `second` are the same with `EVIDENCE` on
  or off; the tool checks that after the evidence step and stops if anything moved. Water years,
  NWI, LiDAR drop-out and `conseq` are not in the score either. What is below a fill is a second
  sort for a work list (`review_order` from the evidence tool), never a reason to put a card in a
  batch: a batch picked by consequence would no longer say how many dams the list holds.
* **Warning: marks made with the evidence on the card are not an independent test of that
  evidence.** A reviewer who sees `6 of 10` leans on it, so the agreement between `wet_share`
  and the marks of such a batch cannot be read as a measurement of how well water years tell a
  dam. The `run_info` table of the output records `evidence = True` for such a batch, so those
  marks can be told apart. For a blind check of the evidence, turn `EVIDENCE` off; whether the
  blind second look should also be made without it is the review lead's call.
* A cancelled run keeps the whole batch as picked, with the evidence on the cards done so far.

A review sheet (an aerial and a hillshade chip per card; yes / no / unsure / offset, where offset is
a real dam just off the point) gives the marks the score tool's `MARKS` takes, and
`core/dataset.py` files every reviewed card with its chips (a training set for an image model once
there are about 100 confirmed dams; `stats()` says when).

## Culvert size at a crossing (`core/crossings.py`)

With a DEM the crossings tool reads the drainage area above each crossing (the same priority-flood
routing at 10 m, the crossing snapped to the largest flow within 30 m) and its longest flow path,
then: Kirpich time of concentration, rational-method peak Q = C i A for YOUR runoff coefficient C
(0.35) and rainfall intensity i (2 in/hr: take it from NOAA Atlas 14 at the time of concentration
and your return period), and the round pipe that carries Q flowing full at YOUR velocity (8 ft/s;
`pipe_in`, `pipe_size`, or "box culvert / bridge"). An order of magnitude for screening: the
rational method is meant for areas up to about 200 acres (flagged above that; use a regional
regression, USGS StreamStats), and a basin longer than the DEM read is a minimum. Not a design.

## Outputs

One GeoPackage per tool run (EPSG:5070 points or polygons, lat / lon fields) and a CSV beside it:

* `embankments` / `ponds` / `crossings`: every candidate, new first, with `status`, `known_id`,
  `known_layer`, `known_state` (the list's own status of that structure, when it has one), `known_ft`, heights in feet, storage in acre-feet, areas in acres, `edge_ft` (fills: feet from the crest to the nearest missing terrain), `confidence`
  and `notes`.
* `screening_dams` / `screening_ponds`: the not-listed candidates that could release water
  (dams, dry embankments, levees; never a road fill, which Screening cuts to open its culvert), as
  DWR-export dam records (`structure_id` = FIND-… / POND-…, `dam_name`, `max_dam_height`,
  `max_pool_vol`, `max_pool_area`, `status` = Candidate). DamSafety Screening tool 1 reads them
  (set its status filter to Candidate; their IDs become DWR-FIND-… / DWR-POND-…).
* `spillways`, `dugouts`, `ridges`: points, as above; `osm_structures` from the OpenStreetMap
  tool; `scored_fills` and `<output>_score_model.json` from the score tool.
* `water`: open-water polygons (`water_id` WATER-…, `area_ac`, mean `ndwi`, `mapped`,
  `mapped_share`, lat / lon) and `<output>_water.csv`.
* `<output>_hillshade.tif`: a hillshade lit from all round (`gdaldem hillshade -multidirectional`)
  for the review. A fill parallel to a single sun direction does not show; this shows every
  embankment and pond rim.

## Files

`core/embankments.py`, `core/listed.py`, `core/crossings.py`, `core/water.py`, `core/terrain.py`, `core/ridges.py`, `core/score.py`, `core/challenger.py` (boosted trees), `core/evidence.py`, `core/review.py`, `core/evaluate.py` (AUC with DeLong intervals, Wilson, Horvitz-Thompson), `core/dataset.py`, `core/ponds.py`,
`core/storage.py`, `core/warp_opts.py` (byte-identical to Screening's, checked by
`tools/ci_checks.py`), `finder.py` (the runs on files: GDAL / OGR, no QGIS), `plugin.py`
(the Processing tools), `brand.py` (what differs from DamIT Finder in the damit repository).

Tests: `python -m unittest DamSafety_Finder.tests.test_core DamSafety_Finder.tests.test_finder
DamSafety_Finder.tests.test_qgis` (synthetic terrain and imagery, a mocked image service; the QGIS tests skip without QGIS).
