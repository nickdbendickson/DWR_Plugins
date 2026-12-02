# Run the Finder over the whole state (on the Mac)

This runs the DamSafety Finder tool *Fills across streams and draws* over all of North Dakota
from the 1 m terrain on the SSD, in 10 km tiles, and puts every fill it finds into one
GeoPackage with a ranked list of the dam candidates that are on no list, and a short list of
the top 2,000 to open first.

Two files do it: `run_finder_statewide.sh` (what you run) and `run_finder_statewide.py` (what it
starts). Keep them together in `tools/mac`, next to `run_nickreview.sh`.

**It only reads** the terrain on the SSD, the ND data pack and the installed Finder plugin. It
writes into one folder, `~/ND_Finder_Statewide`, and nowhere else. It downloads nothing.

## Before you start

* The suite is installed (`install_dwr_suite_mac.sh`) and **DamSafety Finder is 0.7.0**: update
  the plugin first, then start. (0.6.0 still runs, but 0.7.0 is the one to use: its ids stay
  the same from run to run, and it sets the false dams at the edge of the terrain aside
  itself; see "The ids" and `at_data_edge` below.) The first lines the script prints say which
  Finder it found. Do the whole state with **one** Finder version: tiles made by another
  version are kept but are neither run again nor merged (see "If something goes wrong").
* The SSD is plugged in: `/Volumes/Extreme SSD/ND_DEM_1m/ND_1m_26914.vrt`.
* The data pack is in your suite data folder (`~/ND_Suite_Data/ND_Dam_Suite_Pack`). From script 1.3
  it also looks in the suite data folder and pack location set in QGIS (DamSafety Core / the ND
  Data Updater, `damsafety` profile) and in `~/ND_Suite_Data`. It reads the format-2 pack
  `ND_Dam_Suite_Pack` (folders `hydro/`, `dwr/`, `roads/` ...: the three
  `ND_Dam_Suite_Pack_part*.zip` downloads, or what Build offline pack writes). It finds each
  layer the way the plugins do, through the pack's `manifest.json`, and under either name: the
  downloaded pack calls the streams `3DHP_flowlines` and the barrier dams `SARP_dams`, a pack made
  by Build offline pack `NHD_flowlines` and `ABI_dams`. It cannot read the
  older `nd_offline_pack` (one SQLite file); when that is all it finds, it says so. It also says
  when a pack is still being built, when not all three parts were unzipped into one folder, and
  when there is a pack in `~/Downloads`. To look yourself:
  `find ~ -maxdepth 5 -name "*_flowlines.gpkg"`, then give `--data` the folder above `hydro`.
* The Mac is on power. The script keeps it awake while it runs.
* About 3 GB free on the Mac's own disk.

## 1. Look first (about a minute, writes nothing)

Open Terminal, then:

```bash
cd ~/Downloads/DWR_Mac_Setup          # the folder that holds run_finder_statewide.sh
bash run_finder_statewide.sh --dry-run
```

It prints which Finder, terrain and pack it found, how many tiles there are, how many have
terrain, and its estimate of the time, memory and disk. Expect about **1,950 tiles** of 10 km.
The time is an estimate from the cloud test box, not from your Mac, and the line says so.
If it says `N whose terrain COULD NOT BE READ`, a terrain file the VRT lists is missing or
the drive is not fully connected: sort that out before the long run.
If it says something was not found, it also says which option to give. The two you may need:

```bash
bash run_finder_statewide.sh --dry-run --dem "/Volumes/Extreme SSD/ND_DEM_1m/ND_1m_26914.vrt" --data "$HOME/ND_Suite_Data"
```

(Paths with spaces go in quotes.)

## 2. A trial (about 10 to 20 minutes)

```bash
bash run_finder_statewide.sh --limit 4
```

This runs the first 4 tiles (the south-west corner of the state), then merges them. Open
`~/ND_Finder_Statewide/ND_finder_summary.txt`. If it looks right, go on. The 4 tiles are kept
and are not run again.

The trial shows that everything is in place; it does **not** settle the time. A tile at the
edge of the terrain has little terrain in it and is many times quicker than a full one (on the
test box: 8 to 35 seconds against 2.5 to 4 minutes), and the first tiles of a run, in the
corner of the terrain, can be such tiles. So `--dry-run` keeps the test box's figure until
**three tiles full of terrain** have finished on the Mac, and it says which figure it used and
how many full tiles it has so far. Every estimate counts a tile by how much terrain it holds.
`--list` shows each tile's share of terrain.

## 3. The whole state

```bash
bash run_finder_statewide.sh
```

* It runs 4 tiles at a time. Every time a tile finishes it prints a line like
  `tiles 212/1947 done, 4 running, 0 failed - 48,120 fills so far - 5 h 02 min elapsed, about 1 d 9 h left (to Sun 07:40)`.
* **How long:** not timed on your Mac. On the cloud test box a tile full of terrain took
  4.5 minutes of processor time, which makes the state about **130 processor-hours: about a day
  and a half with 4 at a time** if a Mac core is as fast as a test-box core. At first the time
  left is marked `a first guess, not yet this computer's own figure`. Once a few full tiles are
  done that note goes, and the time left is worked out from your Mac's own run: go by that.
* **Memory:** each tile used 1.2 GB at its peak on the test box, so 4 at a time is about 5 GB of
  your 32 GB. If you want it faster, `--workers 6` or `--workers 8` is safe for memory; whether
  it is faster depends on how fast the SSD reads.
* **To stop:** press **Ctrl-C** once. It stops the tiles that are running, keeps every finished
  tile, and says so. Closing the Terminal window or a restart of the Mac does the same thing
  less politely; nothing is lost but the tiles that were running.
* **To go on:** run the same command again. It skips the finished tiles and says how many are
  left. You can stop and go on as often as you like.
* Do not unplug the SSD while it runs. If you do, the running tiles fail, and after a few
  failures in a row it stops by itself; plug the drive in and run the same command again.
* A tile that fails is tried once more. If it fails again the run goes on without it and names
  it at the end, with the reason (its own error, or how its process ended); the same command
  again tries it again. Its log is in `failed/` and is taken away when the tile later finishes,
  so what is in `failed/` is what still fails.

When the last tile is done it merges everything (about 5 minutes for the whole state on the test
box) and prints the summary.

## What you get

All in `~/ND_Finder_Statewide`:

| file | what it is |
|---|---|
| `ND_finder_summary.txt` | the Finder version, counts by status and kind, how many candidates score 0.5 or more, tiles run / skipped / failed, the settings used, checksums of the inputs |
| `ND_finder_candidates_top.csv` | **open this one first.** The first 2,000 candidates in the order to look at them (below): rank, score, kind, status, height, storage, `lat`, `lon`, tile, `find_id`, `link`, `line_source` and `pool` (script 1.4), and the three columns of the crowded-ground note (below). The link opens Google Maps on the satellite picture at that point (nothing is sent anywhere until you click one). It opens at once in Excel or Numbers. `--top 5000` makes it longer |
| `ND_finder_candidates_ranked.csv` | every candidate: fills that are **not on a list** (new or unsure), of kind **dam** or **dry embankment**, inside North Dakota, not at the edge of the terrain - in the order to look at them (below), every column. About 240,000 rows for the state |
| `ND_finder_fills.gpkg` | for QGIS. Layer `embankments` = every fill (scored); `candidates` = the ranked list as points; `spillways`; `ridges` (channel-side dikes); `run_info` |
| `tiles/` | one folder per tile (what lets it go on after a stop). Leave it there until you are done |
| `logs/`, `failed/` | a log per run; the log of any tile that failed |

The script adds these columns. The first three explain why a fill is **not** in the
ranked lists:

* `in_state` = `no`: the fill is outside North Dakota (the terrain covers a strip of the
  neighbouring states).
* `at_data_edge` = `yes`: the fill is at the edge of the terrain data. Where the terrain stops
  (the state line, the hole in the terrain over Fort Berthold), the missing ground acts like a
  wall, and a spur beside it can read as a dam that is not there. Finder 0.7.0 tests for this
  itself: a fill within 150 m of missing terrain **whose pool reaches the missing terrain**
  gets the kind `at the edge of the terrain data` and no score. Those are the fills marked
  here. A pond just as close to the edge whose water stays clear of it is read correctly: it
  keeps its kind and its place in the lists. `edge_ft` is the distance from the fill to the
  nearest missing terrain, whether or not the fill is set aside (blank: none within 1,000 m).
  (Finder 0.6.x had no such test. For its tiles the script measures the distance itself, to
  200 m, and marks every fill within 150 m of missing terrain, real ponds among them;
  `--edge-m` changes that distance and does nothing with 0.7.0.)
* `excluded` = `yes`: the fill is inside an area you gave with `--exclude-polygons` (below).
  Without that option it is `no` for every fill.
* `id_clash` = `yes`: two different fills got the same `find_id` (expect about 20 pairs in the
  whole state). Tell them apart by `tile` and `lat` / `lon`.
* `near_n`, `near_km2`, `crowded`: the crowded-ground note, the last three columns of every
  list. See "Crowded ground" below. They leave nothing out of the lists.

The 2026-11-18 statewide run found 325,399 fills, 236,805 of them in the full ranked list (a
CSV of about 130 MB: it opens slowly in Excel or Numbers, which is why the short list is there).

**The order (script 1.4).** The lists are in the order to look at the fills: the score in bands
0.1 wide, the highest first, and a fill on a **pond-outlet line** (`line_source` = `DEM pool
outlet`: the line traced out of a pool in the DEM, not a mapped stream or draw) counted **four
bands lower** than its score, after the other fills of the band it lands in. So a pond-outlet
fill scoring 0.85 sits with the other fills of 0.4 to 0.5. The score itself is not changed. On
PierreD's statewide review sheet of 2026-11-18 (90 cards picked at random inside score bands):

| score | other fills: dams | pond-outlet fills: dams |
|---|---|---|
| 0.73 and up | 10 of 10 | 3 of 8 |
| 0.6 to 0.73 | 13 of 16 | 2 of 10 (0.5 to 0.73) |
| 0.5 to 0.6 | 11 of 16 | |
| 0.4 to 0.5 | 6 of 12 | 0 of 8 (0.3 to 0.5) |
| 0.3 to 0.4 | 2 of 10 | |

**Work down the list to about a score of 0.5, or 0.4 if one dam in two cards is worth the
time.** The summary counts the candidates at 0.5 or more (and how many of them are pond-outlet
fills, which come later in the list). `--outlet-drop 0` ranks by the score alone, as script 1.3
did. The order is made in the merge: `--merge-only` puts an earlier run in this order without
running a tile, with the Finder that made the tiles. If more fills are worth a look than the
short list holds, `--top N` makes it longer. In QGIS the `candidates` layer is the full ranked
list as points; filter it on `rank` for the top ones.

**The ids.** `find_id` is made from the crest point of a fill.

* With **Finder 0.7.0** a fill has the same `find_id` in every run over the same terrain,
  whatever area the run covered, so a mark made on one 0.7.0 run finds its fill in the next
  by id.
* With **Finder 0.6.x** the crest point moves by a few metres with the area a run covers, and
  the id with it.
* An id does not carry over from one Finder version to another. Marks made on a 0.6 run (a
  county run from the toolbox, the cloud test tiles, or a statewide run made with 0.6) are
  matched to a 0.7.0 run **by location** (`lat` / `lon`), not by id; the same holds if a later
  version moves a fill's crest point.

The summary's second and third lines say which Finder the run used and which of the two holds.

**The outline of the state.** The pack has no county layer yet, so the script uses a simple
built-in outline: straight west and north borders, the Red River and Bois de Sioux on the east,
and on the south a line that follows the surveyed border (which is not one parallel: it runs
from 45.9452 N at the Montana corner to 45.9351 N in the east), all with a 600 m allowance. It
never drops a fill that is in North Dakota; within about 1 km of the border it can keep one that
is not. If you have a state boundary file, add `--state-outline "/path/to/ND_boundary.shp"`: it
needs only `--merge-only` to apply, not a new run.

**Ground to leave out.** Some ground makes fills that are not dams whatever their shape. Of 90
candidates marked by hand, 8 were coal-mine spoil and 13 lay in one tile of the Sheyenne sand
hills, none of those a dam. The script has no map of such ground. If you have one (any polygon file: mine permit areas, a
sand-hills outline you draw in QGIS), give it with `--exclude-polygons "/path/to/file.gpkg"`.
A fill inside any polygon stays in the `embankments` layer with `excluded` = `yes` and is left
out of the ranked lists. It too needs only `--merge-only`, not a new run.

## Crowded ground

In the Sheyenne sand hills the Finder found hollows by the hundred: in the dunes and on the
river bottom it read each one as a small pond with a low fill at its outlet, many of them close
together. Real stock dams seldom stand that close. So every fill has three more columns, the
last three of every list:

* `near_n`: how many **other** fills within 1 km are found on a pond line (`line_source` =
  `DEM pool outlet`: a line out of a pool the terrain shows) and are of kind dam or dry
  embankment. The fill itself is not counted.
* `near_km2`: that count for each square kilometre of searched ground inside the 1 km circle.
  For most fills that is the whole circle, 3.14 km2. Beside a tile that has not run yet, or at
  the State line, only the part of the circle that was searched is counted (and only the fills
  on it), so such a fill does not read as standing more alone than it does. Where less than
  a quarter of the circle was searched (a thin strip of the State, a corner between unfinished
  tiles) the count is still divided by a quarter circle (0.785 km2), so a fill in a sliver
  needs at least 7 others to read 8 per km2: one or two neighbours can never make a crowd. The
  figure is cut to one decimal, not rounded.
* `crowded` = `yes`: the fill is itself a pond-line dam or dry embankment **and** `near_km2` is
  8 or more (26 or more others in a whole circle; 25 are 7.96 per km2, written 7.9, and are
  not crowded). Otherwise `no`. The test is made on the unrounded density, and the written
  figure never contradicts it: a pond-line dam or dry embankment whose `near_km2` reads 8.0 is
  always `crowded` = `yes` (with the limit of 8, or any limit with one decimal; a limit such as
  8.05 can show 8.0 on both sides of it). For a fill beyond the State outline (`in_state` = `no`) `crowded`
  is left blank: such a fill is in none of the lists, and most of its circle is ground the run
  did not search, so neither `yes` nor `no` would mean anything.

**It is a note, nothing more.** It leaves no row out, changes no score and does not change the
order of any list: with the three columns taken off, the lists are the same files as before.
Sort or filter on `crowded` yourself. The summary says how many candidates are in crowded
ground and how many of the short list. Read `crowded = yes` as "look at the ground before you
count this one", not as "not a dam".

**What it rests on is small.** Unless it says otherwise, every figure here was measured on
**Finder 0.6.0** fills (the 66 North Dakota test tiles and 15 Iowa tiles, each tile on its
own), not on the 0.7.0 fills your lists are made of, and the limit of 8 per km2
was chosen on the **same 90 cards** it is reported on (marked by hand on 13 November), so these
are the best the rule can look, not a test of it:

* The 13 false finds in the sand-hill tile: the note marks 10. Those 10 are hollows in the
  dune sand (5) **and** on the Sheyenne river bottom (5: flood plain or open water by the
  soil map); the 3 it misses are in the dunes.
* The 24 cards that were real dams: it marks none. The margin is small: the most crowded of
  them reads 6.6 per km2, and on a recount with Finder 0.7.0 one of them rose to about 7.6.
* Listed Intact dams: of the 523 the Finder found in the test tiles, 2 stand in ground at 8 or
  more, both in the sand-hill tile at about 14 per km2 (Mirror Pool WMA Dams 1 and 4). The
  fills at those two dams are on drainage lines, so the column reads `no` on them (with
  Finder 0.6.0 and 0.7.0 alike). But the Finder finds many other fills within 2,000 ft of the
  four Mirror Pool dams, and every one of them found as a pond-line dam or dry embankment
  reads `yes` (24 of those 46 fills with 0.6.0, 26 of 49 with 0.7.0; some are `unsure`, and
  so in the ranked list). **Real dams stand in such ground too**: the note describes the
  ground, not the fill.
* Iowa census pond dams: 30 of the 929 the Finder found (about 3 %) stand in ground at 8 or
  more; the column reads `yes` on 7 of them (the other 23 were not found as pond-line dams
  or dry embankments).
* Three quarters of everything it marks in the 66 North Dakota test tiles is in that **one**
  sand-hill tile (693 of 929 fills). Outside it, it marked 7 of 52 other false finds (pothole
  ground, old river bends, one mine) and none of the real dam cards: too few to say whether it
  means anything there. On other ground expect it to mark some real dams.
* A recount on the fills of a near-final Finder 0.7.0 (six North Dakota and four Iowa tiles)
  kept the picture but moved single cards across the limit both ways: 10 of the 13 sand-hill
  card places again stand in ground at 8 or more, but not the same ten, and at 3 of the 13 places
  0.7.0 finds no fill at all, so the column itself reads `yes` on 8 of the 13 cards; no listed
  Intact dam's own fill marked; Iowa census dams
  marked in those four tiles 2 (6 with 0.6.0).

**It does not catch mine spoil** (1 of the 8 mine cards). For mined land, give the outline of
the mine with `--exclude-polygons` (above) if you have a permit-area layer.

Three things to know:

* The columns are made in the merge, from the tiles as they are. Tiles that are already
  finished, also by an earlier version of this script, do **not** run again:
  `bash run_finder_statewide.sh --merge-only` adds the columns.
* `--crowd-km2 10` sets another limit; `--crowd-km2 0` switches the mark off (the two numbers
  are still written). Both need only `--merge-only`.
* While the run is not finished, the numbers of a fill near a tile still to run can change
  when that tile finishes. And where a finished tile has no terrain in part of it (round the
  hole in the terrain over Fort Berthold) the script cannot know which part: it takes the
  whole tile as searched, the density there reads low, and a note can be missed there.

## Useful variations

```bash
bash run_finder_statewide.sh --list                          # every tile and what it would do; writes nothing
bash run_finder_statewide.sh --bbox=-101.0,46.4,-100.5,46.8  # only the tiles that touch this box (W,S,E,N)
bash run_finder_statewide.sh --merge-only                    # merge what is finished so far (after a stop; the SSD is not needed)
bash run_finder_statewide.sh --merge-only --top 5000         # a longer short list (0 = none)
bash run_finder_statewide.sh --merge-only --exclude-polygons "/path/to/mine_areas.gpkg"   # leave that ground out of the lists
bash run_finder_statewide.sh --merge-only --crowd-km2 10     # another limit for the crowded-ground note (0 = off)
bash run_finder_statewide.sh --merge-only --no-score         # no score; the list is ranked by height
bash run_finder_statewide.sh --merge-only --outlet-drop 0    # rank by the score alone (no pond-outlet drop)
bash run_finder_statewide.sh --merge-only --review-batch 90  # also draw a 90-card review batch from the candidates
bash run_finder_statewide.sh --workers 6                     # 6 tiles at a time
bash run_finder_statewide.sh --redo --bbox=...               # run finished tiles again
bash run_finder_statewide.sh --out "/Volumes/Extreme SSD/ND_Finder_Statewide"   # write somewhere else
```

* `--bbox` and `--limit` runs are kept: a later full run does not run those tiles again.
* `--county NAME` works once the pack has its county layer (`boundaries/ND_counties.gpkg`), or
  with `--county-file` and any polygon file that has the county names. Until then use `--bbox`.
* `--merge-only` can be run while a full run is stopped, never at the same time as one (it
  says so and refuses). It reads the finished tiles, not the terrain, so it also works with the
  SSD unplugged: it then says `terrain NOT READ`, merges the tiles as they are, and leaves the
  count of tiles still to run out of the summary. The Finder must be the version that made the
  tiles.
* Do not point `--out` into the data folder, the pack, the terrain folder or the QGIS profile;
  it refuses.

## What to send back

1. `ND_finder_summary.txt`
2. `ND_finder_candidates_top.csv` and `ND_finder_candidates_ranked.csv`
3. `ND_finder_fills.gpkg` (zip it; expect a few hundred MB to 1 GB)
4. the `logs` folder, and the `failed` folder if there is one
5. two numbers from the summary's line `tile time:` - the time per tile and the highest memory
   of one tile on the Mac. Neither has been measured on a Mac yet.

Not the `tiles` folder.

## If something goes wrong

| it says | do this |
|---|---|
| `the terrain file was not found ... The drive ... is not connected` | plug the SSD in; or give `--dem` |
| `the ND data pack was not found` | read the lines under it (older pack, still being built, parts not unzipped, a pack in Downloads); else run `find ~ -maxdepth 5 -name "*_flowlines.gpkg"` and give `--data` the folder above `hydro` |
| `the DamSafety_Finder plugin was not found` | install the suite, or give `--plugins` with the folder that holds `DamSafety_Finder` |
| `DamSafety_Finder ... is version 0.5.0; 0.6.0 or later is needed` | update the plugin |
| `another run (process N ...) is using ...` | one is already running. If you are sure none is, delete `run.lock` in the output folder |
| `N finished tile(s) were made with other settings` | the Finder version or the terrain changed since those tiles ran. They are kept but not merged: one result never mixes Finder versions, and the summary names the versions left out. `--redo` runs them again with the Finder you have now; or keep the old plugin until the run is finished |
| `N whose terrain COULD NOT BE READ` | a terrain file the VRT lists is not where the VRT says (the line under it names the file). Check the SSD; those tiles fail until the file can be read, the others run |
| `N tile(s) FAILED` | run the same command again. If the same tiles fail again, send `failed/<tile>.log` (only tiles that still fail have a log there) |
| `its process was ended from outside by SIGKILL` | the tile itself reported no error: something stopped it - by hand, or macOS when memory ran out. If it happens again, use a smaller `--workers` |
| `could not start the Python of the 'ndqgis' env` | the lines under it are what conda or mamba answered. If the QGIS env has another name, put `DS_QGIS_ENV=thatname` in front of the command |
| nothing prints for a long time | with some conda versions the screen shows nothing until the end. The log is always live: `tail -f ~/ND_Finder_Statewide/logs/run_*.log` in a second Terminal window |
