"""Tests of run_finder_statewide.py on small made-up data (seconds; no terrain, no pack needed).

    python3 tools/mac/test_run_finder_statewide.py                      (from the DWR_Plugins checkout)

The tests that need GDAL are skipped where there is none (the QGIS-free CI job); the tests that
call the engine's own functions look for DamSafety_Finder in $DAMSAFETY_PLUGINS, then two folders
above this file (the checkout), and are skipped when it is not there. Nothing is written outside
a temporary folder.
"""
import contextlib
import csv
import importlib.util
import io
import json
import math
import os
import random
import shutil
import signal
import sys
import tempfile
import types
import unittest
import warnings

sys.dont_write_bytecode = True
warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("run_finder_statewide", os.path.join(HERE, "run_finder_statewide.py"))
rfs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rfs)

import numpy as np                                                      # noqa: E402
try:
    from osgeo import gdal, ogr, osr                                    # noqa: E402
except ImportError:                                                     # the QGIS-free CI job
    gdal = ogr = osr = None
needs_gdal = unittest.skipIf(gdal is None, "GDAL (osgeo) is not installed here")


def _plugins():
    for p in (os.environ.get("DAMSAFETY_PLUGINS"), os.path.normpath(os.path.join(HERE, "..", ".."))):
        if p and os.path.isfile(os.path.join(p, rfs.ENGINE, "finder.py")):
            return p
    return None


def _old_finder(finder):
    """A stand-in for a Finder from before 0.7.0, made from the one that is installed: it has no
    edge_ft among its fields, no kind for the edge of the terrain data, no fixed lattice, and it
    says it is 0.6.0. Everything else is the installed Finder's own."""
    f = types.SimpleNamespace(**{k: getattr(finder, k) for k in dir(finder) if not k.startswith("__")})
    f.em = types.SimpleNamespace(**{k: getattr(finder.em, k) for k in dir(finder.em)
                                    if not k.startswith("__") and k != "K_EDGE"})
    f.EMB_FIELDS = [q for q in finder.EMB_FIELDS if q[0] != "edge_ft"]
    f.VERSION = "0.6.0"
    if hasattr(f, "lattice_squares"):
        del f.lattice_squares
    return f


def _tif(path, a, x0, y1, epsg=26914, nodata=-999999.0, overviews=False):
    ds = gdal.GetDriverByName("GTiff").Create(path, a.shape[1], a.shape[0], 1, gdal.GDT_Float32,
                                              options=["TILED=YES", "BLOCKXSIZE=256", "BLOCKYSIZE=256"])
    ds.SetGeoTransform((x0, 1.0, 0.0, y1, 0.0, -1.0))
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    ds.SetProjection(s.ExportToWkt())
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(nodata)
    b.WriteArray(a.astype("float32"))
    if overviews:
        ds.BuildOverviews("AVERAGE", [2, 4, 8, 16])
    ds = None


class NoGdal(unittest.TestCase):
    """What needs neither GDAL nor the plugin."""

    def test_lattice_touches_and_never_overlaps(self):
        box = (-381234.5, 2611111.0, -349000.0, 2640000.0)
        tiles = rfs.lattice(box, 10000.0)
        self.assertEqual(len(set(t.id for t in tiles)), len(tiles))
        for t in tiles:                                      # corners are whole multiples of the tile size
            self.assertTrue(all(v % 10000.0 == 0 for v in t.box))
            self.assertEqual((t.box[2] - t.box[0], t.box[3] - t.box[1]), (10000.0, 10000.0))
        rnd = random.Random(1)
        for _ in range(2000):                                # a point is in exactly one tile (west / south edge in)
            x, y = rnd.uniform(box[0], box[2]), rnd.uniform(box[1], box[3])
            n = sum(1 for t in tiles if t.box[0] <= x < t.box[2] and t.box[1] <= y < t.box[3])
            self.assertEqual(n, 1)
        # a box that ends on a lattice line does not take the next tile
        self.assertEqual(len(rfs.lattice((-370000.0, 2620000.0, -360000.0, 2630000.0), 10000.0)), 1)
        # the 10 km lattice sits on the engine's 5 km squares
        self.assertEqual(10000.0 % rfs.ENGINE_TILE_M, 0.0)

    def test_tile_id(self):
        self.assertEqual(rfs.tile_id(-37, 262, 10), "T10_W0370_N2620")
        self.assertEqual(rfs.tile_id(3, -1, 5), "T05_E0015_S0005")

    @needs_gdal
    def test_bbox(self):
        b = rfs.parse_bbox("-101.0,46.4,-100.5,46.8")
        self.assertTrue(-420000 < b[0] < b[2] < -330000 and 2590000 < b[1] < b[3] < 2680000)
        self.assertEqual(rfs.parse_bbox("-370000,2620000,-360000,2630000"), (-370000.0, 2620000.0, -360000.0, 2630000.0))
        for bad in ("1,2,3", "-100,46,-101,47", "a,b,c,d"):
            with self.assertRaises(rfs.UserError):
                rfs.parse_bbox(bad)
        self.assertEqual(rfs.fix_argv(["--bbox", "-101,46,-100,47", "--list"]), ["--bbox=-101,46,-100,47", "--list"])
        self.assertEqual(rfs.fix_argv(["--out", "-x", "--bbox=1,2,3,4"]), ["--out", "-x", "--bbox=1,2,3,4"])

    def test_inside(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "data", "pack"))
            self.assertTrue(rfs.inside(os.path.join(d, "data", "pack", "out"), os.path.join(d, "data")))
            self.assertTrue(rfs.inside(os.path.join(d, "data"), os.path.join(d, "data")))
            self.assertFalse(rfs.inside(os.path.join(d, "data2"), os.path.join(d, "data")))
            os.symlink(os.path.join(d, "data"), os.path.join(d, "link"))
            self.assertTrue(rfs.inside(os.path.join(d, "link", "out"), os.path.join(d, "data")))
        finally:
            shutil.rmtree(d)

    def test_inside_on_a_disk_that_ignores_case(self):
        """A Mac's disk: ~/nd_suite_data and ~/ND_Suite_Data are one folder. The path strings differ,
        so only asking the disk (os.path.samefile) can tell; here a stand-in that behaves like such
        a disk: two paths are the same file when they are equal without regard to case, and a path
        that is not there raises, as os.path.samefile does."""
        d = tempfile.mkdtemp()
        try:
            data = os.path.join(d, "ND_Suite_Data")
            os.makedirs(os.path.join(data, "ND_Dam_Suite_Pack"))
            there = {rfs.real(q).lower() for q in (d, data, os.path.join(data, "ND_Dam_Suite_Pack"))}
            asked = []

            def samefile(a, b):
                asked.append(a)
                for q in (a, b):
                    if q != os.sep and rfs.real(q).lower() not in there and not os.path.exists(q):
                        raise FileNotFoundError(q)
                return rfs.real(a).lower() == rfs.real(b).lower()

            low = os.path.join(d, "nd_suite_data")
            for out in (low, os.path.join(low, "out"), os.path.join(low, "a", "b", "c"),
                        os.path.join(d, "ND_SUITE_DATA", "nd_dam_suite_pack", "x")):
                self.assertFalse(rfs.inside(out, data, samefile=lambda a, b: False), out)   # the strings alone: no
                self.assertTrue(rfs.inside(out, data, samefile=samefile), out)             # the disk: yes
            # the pack, spelled otherwise, is found too; a sister folder is not
            self.assertTrue(rfs.inside(os.path.join(low, "ND_DAM_SUITE_PACK", "out"),
                                       os.path.join(data, "ND_Dam_Suite_Pack"), samefile=samefile))
            self.assertFalse(rfs.inside(os.path.join(d, "ND_Finder_Statewide"), data, samefile=samefile))
            self.assertFalse(rfs.inside(os.path.join(d, "nd_suite_data2", "out"), data, samefile=samefile))
            # the walk went up through folders that do not exist yet, to the first that does
            self.assertIn(rfs.real(low), asked)
            # the real os.path.samefile: a hard-to-spell twin made with a link is caught, nothing raises
            self.assertFalse(rfs.inside(os.path.join(d, "no", "such", "folder"), data))
            self.assertFalse(rfs.inside(os.path.join(d, "out"), os.path.join(d, "not there")))
        finally:
            shutil.rmtree(d)

    def test_time_estimate_counts_a_tile_by_its_terrain(self):
        """The fault found in review: the plain mean of the finished tiles, pulled down by the
        quick tiles at the edge of the terrain, was given as 'this computer's own figure'."""
        # the reviewer's 7 finished tiles: (seconds, share of terrain); the two left took 155 s and 28 s
        done = [(33.7, 0.12), (34.9, 0.10), (7.9, 0.005), (165.2, 0.95), (229.1, 0.91), (20.9, 0.04), (16.5, 0.007)]
        sec, n = rfs.full_tile_seconds(done)
        self.assertEqual((sec, n), (rfs.EST_SEC_PER_TILE, 2))             # two full tiles: not yet its own figure
        sec, n = rfs.full_tile_seconds(done + [(155.2, 0.86)])
        self.assertEqual(n, 3)
        self.assertAlmostEqual(sec, (165.2 + 229.1 + 155.2) / 3.0)        # the full tiles only, not the mean of all 8
        self.assertGreater(sec, 2.0 * sum(d[0] for d in done) / len(done))
        self.assertEqual(rfs.full_tile_seconds([(100.0, None), (0, 1.0), (None, 1.0)]), (rfs.EST_SEC_PER_TILE, 0))
        # a tile's cost: the start for a sliver, the full figure for a full or unknown one, in between by share
        self.assertEqual(rfs.tile_cost(0.0, 200.0), rfs.EST_TILE_START_SEC)
        self.assertEqual(rfs.tile_cost(1.0, 200.0), 200.0)
        self.assertEqual(rfs.tile_cost(None, 200.0), 200.0)
        self.assertEqual(rfs.tile_cost(0.5, 200.0), rfs.EST_TILE_START_SEC + 0.5 * (200.0 - rfs.EST_TILE_START_SEC))
        self.assertEqual(rfs.tile_cost(0.5, 10.0), 10.0)                  # never above the full figure
        # the two tiles left (a full one and a sliver), 2 at a time: the full one sets the time
        self.assertAlmostEqual(rfs.time_for([0.86, 0.03], 183.2, 2), rfs.tile_cost(0.86, 183.2))
        self.assertEqual(rfs.time_for([], 183.2, 2), 0.0)
        self.assertAlmostEqual(rfs.time_for([1.0] * 8, 100.0, 4), 200.0)

    def test_why_a_tile_failed(self):
        d = tempfile.mkdtemp()
        try:
            log = os.path.join(d, "t.log")
            with open(log, "w") as fh:
                fh.write("2026-11-13 20:48:24  83 stream line(s), 57 road / rail line(s), 98 known structure(s)\n")
            why = rfs.why_failed(-9, log)                    # killed: the last log line is NOT the reason
            self.assertIn("SIGKILL", why)
            self.assertIn("signal 9", why)
            self.assertNotIn("stream line", why)
            self.assertIn("SIGTERM", rfs.why_failed(-int(signal.SIGTERM), log))
            self.assertIn("exit code 137", rfs.why_failed(137, log))
            self.assertIn("83 stream line(s)", rfs.why_failed(137, log))     # named as the last line, not as the reason
            self.assertIn("--tile-timeout-min", rfs.why_failed(-9, log, "4 h 00 min"))
            with open(log, "a") as fh:
                fh.write("Traceback (most recent call last):\n  ...\n" + rfs.FAIL_MARK + "RuntimeError: no terrain\n\n")
            self.assertEqual(rfs.why_failed(1, log), "RuntimeError: no terrain")   # its own error line
            self.assertIn("exit code 1", rfs.why_failed(1, os.path.join(d, "no such.log")))
        finally:
            shutil.rmtree(d)

    def test_failed_log_goes_when_the_tile_finishes(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "failed"))
            for tid in ("T10_W0370_N2620", "T10_W0360_N2620"):
                with open(os.path.join(d, "failed", tid + ".log"), "w") as fh:
                    fh.write("x\n")
            os.makedirs(os.path.join(d, "tiles", "T10_W0370_N2620"))
            rfs.write_json(os.path.join(d, "tiles", "T10_W0370_N2620", "done.json"), {"id": "T10_W0370_N2620"})
            rfs.clear_failed(d)                              # one finished since, one still failing
            self.assertEqual(os.listdir(os.path.join(d, "failed")), ["T10_W0360_N2620.log"])
            os.makedirs(os.path.join(d, "tiles", "T10_W0360_N2620"))
            rfs.write_json(os.path.join(d, "tiles", "T10_W0360_N2620", "done.json"), {"id": "T10_W0360_N2620"})
            rfs.clear_failed(d, "T10_W0360_N2620")
            self.assertFalse(os.path.exists(os.path.join(d, "failed")))   # empty: the folder goes too
            rfs.clear_failed(d)                              # no folder: nothing to do
        finally:
            shutil.rmtree(d)

    def test_map_link(self):
        u = rfs.map_link(46.497756, -100.747986)
        self.assertTrue(u.startswith("https://www.google.com/maps/@?api=1&map_action=map&center=46.497756%2C-100.747986"))
        self.assertIn("basemap=satellite", u)
        self.assertNotIn(",", u)                             # safe in a CSV cell
        self.assertNotIn(" ", u)

    def test_ids_are_stable_from_0_7(self):
        self.assertFalse(rfs.ids_are_stable(types.SimpleNamespace(VERSION="0.6.0")))
        self.assertFalse(rfs.ids_are_stable(types.SimpleNamespace(VERSION="0.6.9")))
        self.assertTrue(rfs.ids_are_stable(types.SimpleNamespace(VERSION="0.7.0")))
        self.assertTrue(rfs.ids_are_stable(types.SimpleNamespace(VERSION="1.0.0")))
        self.assertTrue(rfs.ids_are_stable(types.SimpleNamespace(VERSION="0.6.0", lattice_squares=len)))
        self.assertFalse(rfs.ids_are_stable(types.SimpleNamespace(VERSION="dev")))

    def test_edge_distance_is_the_engines_when_it_gives_one(self):
        class Dem:
            asked = 0

            def edge_m(self, x, y):
                self.asked += 1
                return 12.3
        dem = Dem()
        old = [{"find_id": "FIND-1", "x": 1.0, "y": 2.0}, {"find_id": "FIND-2", "x": 3.0, "y": 4.0}]
        edge, how = rfs.edge_distances(old, dem)             # Finder 0.6: no edge_ft, measured here
        self.assertEqual(edge, [["FIND-1", 12.3], ["FIND-2", 12.3]])
        self.assertEqual(dem.asked, 2)
        self.assertIn("this script", how)
        new = [dict(old[0], edge_ft=100.0), dict(old[1], edge_ft=None)]
        edge, how = rfs.edge_distances(new, dem)             # Finder 0.7: its own figure, the DEM is not read
        self.assertEqual(edge, [["FIND-1", 30.5], ["FIND-2", None]])
        self.assertEqual(dem.asked, 2)
        self.assertIn("Finder", how)
        self.assertEqual(rfs.edge_distances([], dem)[0], [])
        # a tile with no fill at all is recorded as its Finder works, not as the rows would say
        f7 = types.SimpleNamespace(EMB_FIELDS=[("find_id", "str"), ("edge_ft", "float")])
        f6 = types.SimpleNamespace(EMB_FIELDS=[("find_id", "str")])
        self.assertEqual(rfs.edge_distances([], dem, f7), ([], "edge_ft as the Finder measured it"))
        self.assertIn("this script", rfs.edge_distances([], dem, f6)[1])
        self.assertEqual(rfs.edge_distances(new, dem, f7)[1], "edge_ft as the Finder measured it")
        self.assertIn("this script", rfs.edge_distances(old, dem, f6)[1])
        self.assertEqual(dem.asked, 4)
        self.assertTrue(rfs.finder_measures_edge(f7))
        self.assertFalse(rfs.finder_measures_edge(f6))
        self.assertFalse(rfs.finder_measures_edge(types.SimpleNamespace()))

    def test_settings_key_separates_finder_versions(self):
        a = types.SimpleNamespace(tile_km=10)
        dem = types.SimpleNamespace(path="/x/ND_1m_26914.vrt", nx=10, ny=20, gt=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0), epsg="26914")
        k6, k7 = rfs.settings_key("0.6.0", a, dem), rfs.settings_key("0.7.0", a, dem)
        self.assertNotEqual(k6, k7)
        self.assertEqual({k for k in k6 if k6[k] != k7[k]}, {"finder"})
        self.assertEqual(k6, json.loads(json.dumps(k6)))      # as it comes back from done.json
        self.assertIsNone(rfs.settings_key("0.6.0", a, None)["dem"])
        # a tile made by script 1.0 or 1.1 is a tile of script 1.2: the key holds the first number only
        self.assertEqual((rfs.SCRIPT_VERSION, k6["script"]), ("1.4", "1"))

    def test_tile_box_from_done_json_or_from_the_id(self):
        self.assertEqual(rfs.tile_box("T10_W0370_N2620"), (-370000.0, 2620000.0, -360000.0, 2630000.0))
        self.assertEqual(rfs.tile_box("T05_E0015_S0005", {}), (15000.0, -5000.0, 20000.0, 0.0))
        self.assertEqual(rfs.tile_box("x", {"box": [1, 2, 3, 4]}), (1.0, 2.0, 3.0, 4.0))
        for t in rfs.lattice((-381234.5, -12000.0, 9000.0, 26000.0), 10000.0) + rfs.lattice((-7000.0, -7000.0, 7000.0, 7000.0), 5000.0):
            self.assertEqual(rfs.tile_box(t.id), t.box)


class RankOrder(unittest.TestCase):
    """rank_order_sql (script 1.4) in SQLite gives the order of the Finder's review_order."""

    def test_sql_order_is_the_review_order(self):
        import sqlite3
        p = os.path.normpath(os.path.join(HERE, "..", "..", rfs.ENGINE, "core", "evidence.py"))
        if not os.path.isfile(p):
            self.skipTest("no Finder checkout beside the script")
        spec = importlib.util.spec_from_file_location("finder_evidence", p)
        ev = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ev)
        rng = random.Random(7)
        pool = "DEM pool outlet"
        edges = [1.0, 0.9, 0.3, 0.7, 0.29999, 0.5, 0.0, 0.4, 0.8, 0.1, 0.2, 0.6]
        for trial in range(40):
            n = 60
            scores = [rng.choice(edges) if rng.random() < 0.3 else round(rng.random(), 3) for _ in range(n)]
            scores = [None if rng.random() < 0.05 else s_ for s_ in scores]
            outs = [rng.random() < 0.3 for _ in range(n)]
            drop = rng.choice([1, 4, 4, 9])
            db = sqlite3.connect(":memory:")
            db.execute("CREATE TABLE embankments (i INTEGER, score REAL, line_source TEXT, height_ft REAL, "
                       "find_id TEXT, tile TEXT)")
            db.executemany("INSERT INTO embankments VALUES (?, ?, ?, ?, ?, ?)",
                           [(i, scores[i], pool if outs[i] else "stream line", float(n - i), "F{:04d}".format(i), "T")
                            for i in range(n)])
            got = [r[0] for r in db.execute("SELECT i FROM embankments ORDER BY " + rfs.rank_order_sql(drop, pool))]
            want = ev.review_order(scores, outlets=outs, outlet_drop=drop)
            self.assertEqual(got, sorted(range(n), key=want.__getitem__), (trial, drop))
        self.assertIn("''", rfs.rank_order_sql(4, "it's"))       # a quote in the name is escaped
        self.assertEqual((rfs.OUTLET_DROP_DEFAULT, rfs.SCORE_BAND), (ev.OUTLET_DROP_BANDS, ev.SCORE_BAND))


class PackLookup(unittest.TestCase):
    """Where the script looks for the data pack (script 1.3): --data, $NDSUITE_DATA, the suite data
    folder and pack location set in the damsafety QGIS profile (qgis.org/QGIS3.ini on a Mac,
    QGIS/QGIS3.ini elsewhere), ~/ND_Suite_Data; and what it says when it finds the wrong pack or none.
    Pure Python, no GDAL. Nothing is written outside the temp folder."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rfs pack ")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        env = {k: os.environ.get(k) for k in ("HOME", "NDSUITE_DATA", "NDSUITE_PACK", "DAMSAFETY_PROFILE", "DS_QGIS_PROFILE")}
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) if v is not None else os.environ.pop(k, None)
                                 for k, v in env.items()])
        os.environ["HOME"] = self.home
        for k in ("NDSUITE_DATA", "NDSUITE_PACK", "DAMSAFETY_PROFILE", "DS_QGIS_PROFILE"):
            os.environ.pop(k, None)

    def pack(self, folder):
        f = os.path.join(folder, *rfs.STREAMS[0].split("/"))
        os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, "w").close()
        return folder

    def old_pack(self, folder):
        """A real-shaped format-1 pack: nd_offline_pack/ with the .sqlite and manifest.json."""
        d = os.path.join(folder, "nd_offline_pack")
        os.makedirs(os.path.join(d, "landcover"), exist_ok=True)
        for n in ("nd_offline_pack.sqlite", "manifest.json", os.path.join("landcover", "NLCD_2021_landcover.gpkg")):
            open(os.path.join(d, n), "w").close()
        return d

    def ini(self, text, prof="damsafety", sub=None):
        sub = sub or ("qgis.org" if sys.platform == "darwin" else "QGIS")
        d = os.path.join(self.home, "Library", "Application Support", "QGIS", "QGIS3", "profiles", prof, sub)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "QGIS3.ini"), "w", encoding="utf-8") as fh:
            fh.write(text)

    def args(self, data=""):
        return types.SimpleNamespace(data=data)

    def missing(self, data=None):
        with self.assertRaises(rfs.UserError) as cm:
            rfs.find_pack(rfs.find_data(self.args()) if data is None else data)
        return str(cm.exception)

    def test_default_folder(self):
        self.pack(os.path.join(self.home, "ND_Suite_Data", "ND_Dam_Suite_Pack"))
        data = rfs.find_data(self.args())
        self.assertEqual(data, os.path.realpath(os.path.join(self.home, "ND_Suite_Data")))
        self.assertTrue(rfs.find_pack(data).endswith("ND_Dam_Suite_Pack"))

    def test_a_pack_made_by_build_offline_pack(self):
        """DamSafety Data's builder keeps the names NHD_flowlines and ABI_dams (PierreD's Mac, 2026-11-16:
        a finished statewide build beside its _build work folder and nd_offline_pack)."""
        base = os.path.join(self.home, "ND_Suite_Data")
        pk = os.path.join(base, "ND_Dam_Suite_Pack")
        rels = ["hydro/NHD_flowlines.gpkg", "roads/ND_roads_NG911.gpkg", "railroads/NARN_rail_lines.gpkg",
                "dwr/DWR_dams.gpkg", "dwr/DWR_dam_lines.gpkg", "dwr/DWR_dugouts.gpkg",
                "dwr/DWR_unknown_structures.gpkg", "hydro/NID_dams.gpkg", "barriers/ABI_dams.gpkg"]
        for rel in rels:
            f = os.path.join(pk, *rel.split("/"))
            os.makedirs(os.path.dirname(f), exist_ok=True)
            open(f, "w").close()
        os.makedirs(os.path.join(base, "ND_Dam_Suite_Pack_build"))
        self.old_pack(base)
        pack = rfs.find_pack(rfs.find_data(self.args()))
        self.assertEqual(pack, os.path.realpath(pk))
        got = rfs.pack_inputs(pack)
        self.assertTrue(got["streams"].endswith(os.path.join("hydro", "NHD_flowlines.gpkg")))
        self.assertTrue(got["known: SARP dams"].endswith(os.path.join("barriers", "ABI_dams.gpkg")))
        # the newer name wins when both are there
        open(os.path.join(pk, "hydro", "3DHP_flowlines.gpkg"), "w").close()
        self.assertTrue(rfs.pack_inputs(pack)["streams"].endswith("3DHP_flowlines.gpkg"))
        # a missing layer is named with both its names
        os.remove(os.path.join(pk, "barriers", "ABI_dams.gpkg"))
        with self.assertRaises(rfs.UserError) as cm:
            rfs.pack_inputs(pack)
        self.assertIn("barriers/SARP_dams.gpkg or barriers/ABI_dams.gpkg", str(cm.exception))

    def test_layers_are_read_through_the_manifest_like_the_plugins(self):
        pk = os.path.join(self.tmp, "mf", "ND_Dam_Suite_Pack")
        for rel in ("hydro/3DHP_flowlines.gpkg", "hydro/NHD_flowlines.gpkg", "elsewhere/abi.gpkg"):
            f = os.path.join(pk, *rel.split("/"))
            os.makedirs(os.path.dirname(f), exist_ok=True)
            open(f, "w").close()
        man = {"datasets": {"3DHP_flowlines": {"file": "hydro/3DHP_flowlines.gpkg", "status": "failed"},
                            "NHD_flowlines": {"file": "hydro/NHD_flowlines.gpkg", "status": "partial"},
                            "ABI_dams": {"file": "elsewhere/abi.gpkg", "status": "complete"},
                            "SARP_dams": {"file": "../../outside.gpkg", "status": "complete"}}}
        with open(os.path.join(pk, "manifest.json"), "w") as fh:
            json.dump(man, fh)
        # a failed layer is not used even though its file is there; the other name is
        self.assertTrue(rfs.pack_file(pk, rfs.STREAMS).endswith("NHD_flowlines.gpkg"))
        # the manifest's file entry is followed; one that leaves the pack is not
        self.assertTrue(rfs.pack_file(pk, dict((k[1], k[0]) for k in rfs.KNOWN)["SARP dams"])
                        .endswith(os.path.join("elsewhere", "abi.gpkg")))
        # no manifest entry: the plain path
        self.assertEqual(rfs.pack_file(pk, ("hydro/NID_dams.gpkg",)), "")
        open(os.path.join(pk, "hydro", "NID_dams.gpkg"), "w").close()
        self.assertTrue(rfs.pack_file(pk, ("hydro/NID_dams.gpkg",)).endswith("NID_dams.gpkg"))

    def test_the_format1_pack_is_named_not_taken(self):
        """nd_offline_pack (one SQLite file) holds no hydro/: the error says it is the other kind."""
        self.old_pack(os.path.join(self.home, "ND_Suite_Data"))
        msg = self.missing()
        self.assertIn("nd_offline_pack.sqlite is the older offline pack (format 1", msg)
        self.assertIn("ND_Dam_Suite_Pack", msg)
        # also when QGIS's pack location names the zip of it
        zp = os.path.join(self.tmp, "dl", "nd_offline_pack.zip")
        os.makedirs(os.path.dirname(zp))
        open(zp, "w").close()
        self.ini("[ndsuite]\npack_path={}\n".format(zp))
        self.assertIn("the pack location set in QGIS, {}, is the older offline pack".format(zp), self.missing())
        # and a format-2 pack beside that zip is found
        self.pack(os.path.join(self.tmp, "dl", "ND_Dam_Suite_Pack"))
        self.assertEqual(rfs.find_pack(rfs.find_data(self.args())),
                         os.path.realpath(os.path.join(self.tmp, "dl", "ND_Dam_Suite_Pack")))

    def test_a_pack_being_built_or_not_all_unzipped(self):
        base = os.path.join(self.home, "ND_Suite_Data")
        os.makedirs(os.path.join(base, "ND_Dam_Suite_Pack", "roads"))
        self.assertIn("not all of the pack's parts were unzipped", self.missing())
        os.makedirs(os.path.join(base, "ND_Dam_Suite_Pack_build"))
        self.assertIn("the build may still be running, or it ended without that layer", self.missing())

    def test_a_pack_in_downloads_is_shown_not_used(self):
        d = self.pack(os.path.join(self.home, "Downloads", "ND_Dam_Suite_Pack_part1", "ND_Dam_Suite_Pack"))
        msg = self.missing()
        self.assertIn('there is a pack in {}: give --data "{}"'.format(d, d), msg)
        with self.assertRaises(rfs.UserError):       # shown, never used by itself
            rfs.find_pack(rfs.find_data(self.args()))

    def test_the_data_folder_set_in_qgis(self):
        other = os.path.join(self.tmp, "Suite data, 2026")
        self.pack(os.path.join(other, "ND_Dam_Suite_Pack"))
        self.ini('[General]\nfoo=1\n\n[ndsuite]\ndata_folder="{}"\npack_path=@Invalid()\n'.format(other))
        self.assertEqual(rfs.profile_settings(), {"data_folder": other})
        data = rfs.find_data(self.args())
        self.assertEqual(data, os.path.realpath(other))
        self.assertTrue(rfs.find_pack(data).endswith("ND_Dam_Suite_Pack"))
        # --data and $NDSUITE_DATA still come first
        self.assertEqual(rfs.find_data(self.args("/x/y")), os.path.realpath("/x/y"))
        os.environ["NDSUITE_DATA"] = "/p/q"
        self.assertEqual(rfs.find_data(self.args()), os.path.realpath("/p/q"))

    def test_a_qgis_data_folder_without_the_pack_falls_back_to_the_default(self):
        """A data folder set in QGIS does not hide a pack in ~/ND_Suite_Data."""
        other = os.path.join(self.tmp, "empty suite folder")
        os.makedirs(other)
        self.ini("[ndsuite]\ndata_folder={}\n".format(other))
        self.pack(os.path.join(self.home, "ND_Suite_Data", "ND_Dam_Suite_Pack"))
        self.assertTrue(rfs.find_pack(rfs.find_data(self.args())).endswith("ND_Dam_Suite_Pack"))
        # a data folder set in QGIS that does not exist is not used as the data folder
        self.ini("[ndsuite]\ndata_folder={}\n".format(os.path.join(self.tmp, "gone")))
        self.assertEqual(rfs.find_data(self.args()), os.path.realpath(os.path.join(self.home, "ND_Suite_Data")))

    def test_the_pack_location_set_in_qgis(self):
        packdir = self.pack(os.path.join(self.tmp, "elsewhere", "mypack"))
        self.ini("[ndsuite]\npack_path={}\n".format(packdir))
        data = rfs.find_data(self.args())          # no data_folder set: ~/ND_Suite_Data, which has none
        self.assertEqual(rfs.find_pack(data), os.path.realpath(packdir))

    def test_both_settings_files_are_read_the_one_qgis_uses_first(self):
        first, second = ("qgis.org", "QGIS") if sys.platform == "darwin" else ("QGIS", "qgis.org")
        self.ini("[ndsuite]\ndata_folder=/from/second\npack_path=/p2\n", sub=second)
        self.assertEqual(rfs.profile_settings(), {"data_folder": "/from/second", "pack_path": "/p2"})
        self.ini("[ndsuite]\ndata_folder=/from/first\n", sub=first)
        self.assertEqual(rfs.profile_settings(), {"data_folder": "/from/first", "pack_path": "/p2"})

    def test_qt_escapes_in_a_path(self):
        self.ini('[ndsuite]\ndata_folder="/Users/n/Suite \\x00e9t\\xe9, \\\\x \\"q\\""\n')
        self.assertEqual(rfs.profile_settings(), {"data_folder": '/Users/n/Suite \u00e9t\u00e9, \\x "q"'})

    def test_no_pack_says_how_to_find_it(self):
        msg = self.missing()
        self.assertIn('find ~ -maxdepth 5 -name "*_flowlines.gpkg"', msg)
        self.assertIn("still being built", msg)

    def test_an_unreadable_or_other_profile_settings_file(self):
        self.ini("not an ini file at all\n[[[")
        self.assertEqual(rfs.profile_settings(), {})
        self.ini("[ndsuite]\ndata_folder=/a/b\n", prof="other")
        self.assertEqual(rfs.profile_settings(), {})
        os.environ["DAMSAFETY_PROFILE"] = "other"
        self.assertEqual(rfs.profile_settings(), {"data_folder": "/a/b"})


@needs_gdal
class Plain(unittest.TestCase):
    def test_builtin_outline(self):
        g = rfs.builtin_outline()
        self.assertTrue(g.IsValid())
        self.assertTrue(182000 < g.GetArea() / 1e6 < 185000)             # North Dakota is 183,100 km2
        gb = g.Buffer(rfs.BUILTIN_BUFFER_M, 8)
        ct = rfs.transformer(rfs.srs_of(4326), rfs.srs_of(5070))
        places = {"Bismarck": (-100.78, 46.81, True), "Fargo": (-96.80, 46.88, True), "Williston": (-103.62, 48.15, True),
                  "Pembina": (-97.25, 48.966, True), "Bowman": (-103.39, 46.18, True),
                  "Moorhead MN": (-96.74, 46.87, False), "Sidney MT": (-104.16, 47.72, False),
                  "Lemmon SD": (-102.16, 45.92, False), "Emerson MB": (-97.21, 49.02, False),
                  "Breckenridge MN": (-96.57, 46.26, False),
                  # the south border is not one parallel: 45.9452 N in the west, 45.9351 N in the east.
                  # 1.2 km into South Dakota in the south-west (inside a straight line at 45.9350 N):
                  "SD, 1.2 km south of the line at 103.5 W": (-103.5, 45.9340, False),
                  "SD, 1.2 km south of the line at 100.9 W": (-100.9, 45.9320, False),
                  # North Dakota's southernmost roads (the pack's NG911 roads), west, middle and east:
                  "ND border road at 103.9 W": (-103.9, 45.9453, True), "ND border road at 102.1 W": (-102.1, 45.9441, True),
                  "ND border road at 100.6 W": (-100.6, 45.9419, True), "ND border road at 99.3 W": (-99.3, 45.9383, True),
                  "ND border road at 97.6 W": (-97.6, 45.9351, True)}
        xs, ys, want = [], [], []
        for lon, lat, w in places.values():
            x, y = ct.TransformPoint(lon, lat)[:2]
            xs.append(x)
            ys.append(y)
            want.append(w)
        self.assertEqual(rfs.points_in_rings(xs, ys, rfs.rings_of(gb)).tolist(), want)
        # the bare outline (no allowance) holds North Dakota's border roads too
        bare = rfs.points_in_rings(xs, ys, rfs.rings_of(g)).tolist()
        self.assertTrue(all(b for b, name in zip(bare, places) if name.startswith("ND border road")))
        # the south line runs west to east and ends under the first point of the east side
        lons = [q[0] for q in rfs.BUILTIN_SOUTH]
        self.assertEqual(lons, sorted(lons))
        self.assertEqual((lons[0], lons[-1]), (rfs.BUILTIN_W, rfs.BUILTIN_EAST[0][0]))

    def test_points_in_rings_is_ogr_contains(self):
        g = rfs.builtin_outline()
        e = g.GetEnvelope()
        rnd = random.Random(2)
        xs = [rnd.uniform(e[0] - 20000, e[1] + 20000) for _ in range(1500)]
        ys = [rnd.uniform(e[2] - 20000, e[3] + 20000) for _ in range(1500)]
        got = rfs.points_in_rings(xs, ys, rfs.rings_of(g))
        for x, y, v in zip(xs, ys, got):
            p = ogr.Geometry(ogr.wkbPoint)
            p.AddPoint_2D(x, y)
            self.assertEqual(bool(v), bool(g.Contains(p)))
        # a polygon with a hole
        outer = rfs.box_geom((0, 0, 10, 10))
        hole = rfs.box_geom((4, 4, 6, 6))
        d = outer.Difference(hole)
        self.assertEqual(rfs.points_in_rings([1, 5, 11], [1, 5, 5], rfs.rings_of(d)).tolist(), [True, False, False])

    def test_a_state_outline_that_crosses_itself_is_mended_quietly(self):
        """A --state-outline file whose polygon crosses itself (a bow tie, with a square drawn over
        one half): no raw GDAL error line on the screen, both halves of the bow tie are kept, and
        the run's own words say it was mended."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "bow tie.gpkg")
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(path)
        lyr = ds.CreateLayer("state", rfs.srs_of(5070), ogr.wkbMultiPolygon)
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetGeometry(ogr.CreateGeometryFromWkt(
            "MULTIPOLYGON (((-108000 2612000,-92000 2628000,-92000 2612000,-108000 2628000,-108000 2612000)),"
            "((-107000 2618000,-103000 2618000,-103000 2622000,-107000 2622000,-107000 2618000)))"))
        lyr.CreateFeature(f)
        f = lyr = ds = None
        a = rfs.parser().parse_args(["--state-outline", path, "--state-buffer-m", "0"])
        err = os.path.join(d, "stderr.txt")
        sys.stderr.flush()
        keep = os.dup(2)
        try:
            with open(err, "w") as fh:
                os.dup2(fh.fileno(), 2)
                geom, what = rfs.state_outline(a, None)
                g = rfs.Ground([(-110000.0, 2610000.0, -100000.0, 2620000.0)], geom)
                g.share([-104000.0], [2619000.0])
        finally:
            os.dup2(keep, 2)
            os.close(keep)
        with open(err) as fh:
            said = fh.read()
        self.assertNotIn("ERROR", said)
        self.assertNotIn("TopologyException", said)
        self.assertNotIn("Self-intersection", said)
        self.assertTrue(geom.IsValid())
        self.assertAlmostEqual(geom.GetArea(), 2 * 16000.0 * 8000.0 / 2, delta=1.0)     # both triangles, 64 km2 each
        self.assertIn("cross themselves: mended", what)
        # a point in each half of the bow tie, one in the square, two outside it
        self.assertEqual(rfs.points_in_rings([-106000.0, -94000.0, -105000.0, -100000.0, -100000.0],
                                             [2620000.0, 2620000.0, 2619000.0, 2626000.0, 2614000.0],
                                             rfs.rings_of(geom)).tolist(), [True, True, True, False, False])
        # a valid outline is handed back as it is, and nothing is said
        box = rfs.box_geom((0.0, 0.0, 10.0, 10.0))
        self.assertEqual(rfs.mend_polygon(box), (box, False))


@needs_gdal
class Engine(unittest.TestCase):
    """What this script takes for granted about the Finder beside it, asked of the Finder itself."""

    def setUp(self):
        if _plugins() is None:
            self.skipTest("DamSafety_Finder not found")
        self.finder = rfs.load_engine(_plugins())
        if not hasattr(self.finder, "lattice_squares"):
            self.skipTest("this Finder is older than 0.7.0")

    def test_a_tile_is_whole_squares_of_the_engines_lattice(self):
        """A tile of this script handed to run_embankments as its box: the engine works on exactly
        the 5 km squares that make up the tile - none beyond it, none twice, none left out."""
        f = self.finder
        size = rfs.ENGINE_TILE_M
        for km, box in ((10, (-381234.5, 2611111.0, -349000.0, 2640000.0)), (5, (-12000.0, -7000.0, 9000.0, 6000.0)),
                        (15, (-400000.0, 2590000.0, -350000.0, 2640000.0)), (10, (1000.0, 2000.0, 31000.0, 22000.0))):
            tiles = rfs.lattice(box, km * 1000.0)
            self.assertTrue(tiles)
            seen = set()
            for t in tiles:
                sq = f.lattice_squares(t.box, size)
                self.assertEqual(len(sq), (km // 5) ** 2, t.id)
                self.assertEqual(len(set(sq)), len(sq))
                for q in sq:
                    self.assertEqual((q[2] - q[0], q[3] - q[1]), (size, size))
                    self.assertTrue(all(v % size == 0 for v in q))
                    self.assertTrue(t.box[0] <= q[0] and q[2] <= t.box[2] and t.box[1] <= q[1] and q[3] <= t.box[3])
                    self.assertNotIn(q, seen)                 # no square belongs to two tiles
                    seen.add(q)
            # together the tiles' squares are every square of the lattice over the tiles, once
            x0, y0 = min(t.box[0] for t in tiles), min(t.box[1] for t in tiles)
            x1, y1 = max(t.box[2] for t in tiles), max(t.box[3] for t in tiles)
            self.assertEqual(len(seen), int(round((x1 - x0) / size)) * int(round((y1 - y0) / size)))

    def test_what_a_tile_reads_covers_what_the_engine_reads(self):
        """The engine reads a square's terrain over the square + 3 km grown to its grid (30 m for
        3 m and 10 m cells) and every stream line that reaches that window: the tile's terrain
        window and its extracts must reach at least as far."""
        f = self.finder
        snap = f.grid_lattice(rfs.CALL["cell"], 10.0)
        self.assertEqual(snap, 30.0)
        for t in rfs.lattice((-381234.5, 2611111.0, -349000.0, 2640000.0), 10000.0):
            have = rfs.grow(t.box, rfs.ENGINE_PAD_M + rfs.WINDOW_MARGIN_M)
            lines = rfs.grow(t.box, rfs.EXTRACT_M)
            for q in f.lattice_squares(t.box, rfs.ENGINE_TILE_M):
                w = f.snap_out(rfs.grow(q, rfs.ENGINE_PAD_M), snap)
                self.assertTrue(w[0] - q[0] > -rfs.ENGINE_PAD_M - snap and w[2] - q[2] < rfs.ENGINE_PAD_M + snap)
                for box in (have, lines):
                    self.assertTrue(box[0] <= w[0] and box[1] <= w[1] and w[2] <= box[2] and w[3] <= box[3])

    def test_this_finder_is_known_by_what_it_has_not_by_its_number(self):
        """Its ids are stable because it has the fixed lattice, whatever its version number says,
        and its edge rule is read from the Finder itself."""
        f = self.finder
        self.assertTrue(rfs.ids_are_stable(f))
        self.assertTrue(rfs.ids_are_stable(types.SimpleNamespace(VERSION="0.6.0", lattice_squares=f.lattice_squares)))
        self.assertEqual(rfs.edge_rule(f), (f.em.K_EDGE, 150.0, 1000.0))
        self.assertIn("edge_ft", [n for n, _t in f.EMB_FIELDS])
        self.assertIn(f.em.K_EDGE, f.em.KINDS)
        old = _old_finder(f)
        self.assertFalse(rfs.ids_are_stable(old))
        self.assertEqual(rfs.edge_rule(old), (None, None, None))
        self.assertTrue(rfs.finder_measures_edge(f))       # a tile of it with no fill is recorded as the Finder's
        self.assertFalse(rfs.finder_measures_edge(old))
        self.assertEqual(rfs.edge_distances([], None, f)[1], "edge_ft as the Finder measured it")
        self.assertIsNone(rfs.edge_kind(types.SimpleNamespace(VERSION="0.6.0")))
        # the words the merge writes for a fill it does not score are the Finder's own
        import inspect
        self.assertIn('"{}"'.format(rfs.EDGE_NOT_SCORED), inspect.getsource(f.run_embankments))


@needs_gdal
class Terrain(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="rfs test ")           # a space in the path, as on the SSD

    def tearDown(self):
        shutil.rmtree(self.d)

    def _two_tiles(self, overviews):
        """Two 2 km tiles side by side with a 1 km gap of nothing between them; the east one is
        half NoData; a 6 x 6 m hole and a 20 x 20 m hole in the west one."""
        a = np.full((2000, 2000), 500.0)
        a[1000:1006, 1000:1006] = -999999.0                          # 36 m2: not an edge
        a[300:320, 300:320] = -999999.0                              # 400 m2: an edge
        b = np.full((2000, 2000), 510.0)
        b[:, 1000:] = -999999.0
        _tif(os.path.join(self.d, "w.tif"), a, 360000.0, 5162000.0, overviews=overviews)
        _tif(os.path.join(self.d, "e.tif"), b, 363000.0, 5162000.0, overviews=overviews)
        vrt = os.path.join(self.d, "two tiles.vrt")
        gdal.BuildVRT(vrt, [os.path.join(self.d, "w.tif"), os.path.join(self.d, "e.tif")])
        return rfs.Dem(vrt)

    def test_where_the_terrain_is(self):
        for ovr in (True, False):
            dem = self._two_tiles(ovr)
            self.assertEqual(len(dem.rects), 2)
            self.assertEqual(bool(dem.overviews), ovr)
            self.assertTrue(dem.has_source((0, 0, 2000, 2000)) and dem.has_data((0, 0, 2000, 2000)))
            self.assertFalse(dem.has_source((2100, 0, 800, 2000)))               # the gap: no source file
            self.assertTrue(dem.has_source((3000, 0, 2000, 2000)))
            self.assertTrue(dem.has_data((3000, 0, 1000, 2000)))                 # the east tile's west half
            # its NoData half: a source file, no terrain. (Started 100 m in: read from an overview,
            # GDAL can take in the cell beside the window, so a window that touches terrain may
            # read as having some. That errs on the side of running the tile.)
            self.assertFalse(dem.has_data((4100, 0, 900, 2000)))
            self.assertTrue(dem.has_data((3900, 0, 1100, 2000)))                 # a 100 m strip of terrain is found

    def test_share_of_terrain_is_of_the_tile_not_of_its_window(self):
        """A tile half off the raster has a full window (the window is cut to the raster) and half
        a share: the time estimate must count it as half a tile."""
        for ovr in (True, False):
            dem = self._two_tiles(ovr)
            x, y = dem.from_dem.TransformPoint(361000.0, 5161000.0)[:2]      # the middle of the west tile
            inner = (x - 500, y - 500, x + 500, y + 500)                     # 1 km, all terrain
            has, share = dem.terrain(dem.window(inner), inner)
            self.assertTrue(has)
            self.assertGreater(share, 0.9)
            x, y = dem.from_dem.TransformPoint(360000.0, 5161000.0)[:2]      # on the raster's west edge
            half = (x - 500, y - 500, x + 500, y + 500)
            has, share = dem.terrain(dem.window(half), half)
            self.assertTrue(has)
            self.assertTrue(0.35 < share < 0.65, share)
            self.assertGreater(dem.terrain(dem.window(half))[1], 0.9)        # the window alone: full
            x, y = dem.from_dem.TransformPoint(364500.0, 5161000.0)[:2]      # the east tile's NoData half
            empty = (x - 300, y - 300, x + 300, y + 300)
            self.assertEqual(dem.terrain(dem.window(empty), empty), (False, 0.0))

    def test_terrain_that_cannot_be_read_is_told_apart(self):
        """A VRT whose source file is gone: not 'with terrain', not 'no terrain' - unreadable, with
        GDAL's reason, and nothing printed by GDAL itself."""
        dem = self._two_tiles(True)
        os.remove(os.path.join(self.d, "w.tif"))
        dem = rfs.Dem(dem.path)
        has, share = dem.terrain((0, 0, 2000, 2000))
        self.assertIsNone(has)
        self.assertIn("w.tif", dem.read_error)
        self.assertTrue(dem.has_data((0, 0, 2000, 2000)))                      # the old question: let the tile run
        self.assertEqual(dem.terrain((3000, 0, 1000, 2000))[0], True)          # the other source file is still there
        # the plan, on two source files 20 km apart with one of them gone: the tiles under the lost
        # file are 'unreadable' (still to run, not remembered), the others as before
        far = os.path.join(self.d, "far")
        os.makedirs(far)
        for name, x0 in (("w.tif", 360000.0), ("e.tif", 380000.0)):
            _tif(os.path.join(far, name), np.full((2000, 2000), 500.0), x0, 5162000.0, overviews=True)
        vrt = os.path.join(far, "far apart.vrt")
        gdal.BuildVRT(vrt, [os.path.join(far, "w.tif"), os.path.join(far, "e.tif")])
        os.remove(os.path.join(far, "w.tif"))
        dem = rfs.Dem(vrt)
        out = os.path.join(self.d, "out")
        os.makedirs(out)
        a = types.SimpleNamespace(tile_km=5)
        plan, shares = rfs.make_plan(a, dem, out, {"k": 1}, None, None, lambda m: None, cache_ok=True)
        states = [st for _t, st in plan]
        self.assertIn("unreadable", states)
        self.assertIn("todo", states)
        self.assertIn("nosource", states)
        self.assertIn("w.tif", dem.read_error)
        cache = rfs.read_json(os.path.join(out, "plan_cache.json"))["share"]
        for t, st in plan:
            self.assertEqual(t.id in cache, st in ("todo", "nodata"), (t.id, st))
            if st == "unreadable":
                self.assertIsNone(shares[t.id])
            elif st == "todo":
                self.assertTrue(0.0 < shares[t.id] <= 1.0)

    def test_plan_cache_of_script_1_0_is_read(self):
        dem = self._two_tiles(True)
        out = os.path.join(self.d, "out")
        os.makedirs(out)
        a = types.SimpleNamespace(tile_km=5)
        plan, shares = rfs.make_plan(a, dem, out, {"k": 1}, None, None, lambda m: None, cache_ok=True)
        new = rfs.read_json(os.path.join(out, "plan_cache.json"))
        # as script 1.0 wrote it: yes / no per tile, no shares
        rfs.write_json(os.path.join(out, "plan_cache.json"),
                       {"stamp": new["stamp"], "terrain": {k: v > 0 for k, v in new["share"].items()}})
        plan2, shares2 = rfs.make_plan(a, dem, out, {"k": 1}, None, None, lambda m: None, cache_ok=True)
        self.assertEqual(plan, plan2)
        self.assertEqual(shares, shares2)
        self.assertEqual(rfs.read_json(os.path.join(out, "plan_cache.json")), new)

    def test_window(self):
        dem = self._two_tiles(False)
        x, y = dem.from_dem.TransformPoint(361000.0, 5161000.0)[:2]
        w = dem.window((x - 100, y - 100, x + 100, y + 100))
        self.assertTrue(880 <= w[0] <= 900 and 880 <= w[1] <= 900 and 200 <= w[2] <= 240 and 200 <= w[3] <= 240)
        self.assertIsNone(dem.window((x + 50000, y, x + 51000, y + 1000)))
        big = dem.window((x - 100, y - 100, x + 100, y + 100), 50000.0)          # cut to the raster
        self.assertEqual(big, (0, 0, dem.nx, dem.ny))

    def test_edge_distance(self):
        dem = self._two_tiles(False)

        def at(col, row):                                    # the centre of a cell of the west tile, in EPSG:5070
            return dem.from_dem.TransformPoint(360000.0 + col + 0.5, 5162000.0 - row - 0.5)[:2]
        self.assertIsNone(dem.edge_m(*at(1000, 1500)))                          # the 36 m2 hole 500 m away, rim 500 m
        self.assertIsNone(dem.edge_m(*at(1000, 1010)))                          # beside the 36 m2 hole: ignored
        self.assertAlmostEqual(dem.edge_m(*at(400, 310)), 81.0, delta=1.5)      # 81 cells east of the 400 m2 hole
        self.assertAlmostEqual(dem.edge_m(*at(100, 1000)), 101.0, delta=1.5)    # the west end of the raster
        self.assertAlmostEqual(dem.edge_m(*at(1900, 1000)), 100.0, delta=1.5)   # the gap between the tiles (no source)
        self.assertIsNone(dem.edge_m(*at(1700, 1000)))                          # 300 m from it: beyond the search
        x, y = dem.from_dem.TransformPoint(363900.5, 5161000.5)[:2]             # east tile, 100 m from its NoData half
        self.assertAlmostEqual(dem.edge_m(x, y), 100.0, delta=1.5)

    def test_extract_keeps_order_ids_and_fields(self):
        if _plugins() is None:
            self.skipTest("DamSafety_Finder not found")
        finder = rfs.load_engine(_plugins())
        src = os.path.join(self.d, "lines src.gpkg")
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(src)
        s = osr.SpatialReference()
        s.ImportFromEPSG(4326)
        s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        lyr = ds.CreateLayer("flow", s, ogr.wkbMultiLineString)
        lyr.CreateField(ogr.FieldDefn("gnis_name", ogr.OFTString))
        lyr.CreateField(ogr.FieldDefn("status", ogr.OFTString))
        rnd = random.Random(3)
        for i in range(400):
            lon, lat = rnd.uniform(-101.6, -99.9), rnd.uniform(46.0, 47.2)
            g = ogr.Geometry(ogr.wkbMultiLineString)
            for _k in range(rnd.randint(1, 3)):
                ln = ogr.Geometry(ogr.wkbLineString)
                ln.AddPoint_2D(lon, lat)
                lon, lat = lon + rnd.uniform(-0.02, 0.02), lat + rnd.uniform(-0.02, 0.02)
                ln.AddPoint_2D(lon, lat)
                g.AddGeometry(ln)
            f = ogr.Feature(lyr.GetLayerDefn())
            f.SetGeometry(g)
            f.SetField("gnis_name", "creek {}".format(i))
            if i % 3:
                f.SetField("status", "Intact")
            lyr.CreateFeature(f)
        ds = None
        box = (-370000.0, 2620000.0, -360000.0, 2630000.0)
        dst = os.path.join(self.d, "lines cut.gpkg")
        n = rfs.extract(finder, src, dst, box)
        self.assertTrue(0 < n < 400)
        # what the engine reads for the tile is the same from the whole layer and from the extract
        self.assertEqual(finder.read_lines(src, box), finder.read_lines(dst, box))
        pad = rfs.grow(box, rfs.ENGINE_PAD_M)
        whole = [ln for ln in finder.read_lines(src, None) if finder._meets(ln, pad)]
        cut = [ln for ln in finder.read_lines(dst, None) if finder._meets(ln, pad)]
        self.assertEqual(whole, cut)
        self.assertTrue(len(cut) > 0)
        # Finder 0.7.0 reads the lines over the windows of the tile's squares (3 km + up to 30 m)
        win = rfs.grow(box, rfs.ENGINE_PAD_M + 30.0)
        got = finder.read_lines(dst, win)
        self.assertEqual(finder.read_lines(src, win), got)
        self.assertGreater(len(got), len(finder.read_lines(dst, box)))
        a, b = ogr.Open(src), ogr.Open(dst)
        la, lb = a.GetLayer(0), b.GetLayer(0)
        self.assertEqual(la.GetName(), lb.GetName())
        fids = [f.GetFID() for f in lb]
        self.assertEqual(fids, sorted(fids))
        for fid in fids[:25]:
            fa, fb = la.GetFeature(fid), lb.GetFeature(fid)
            self.assertEqual(fa.items(), fb.items())
            self.assertEqual(fa.GetGeometryRef().ExportToWkb(), fb.GetGeometryRef().ExportToWkb())


def _segment_share(d, r=1000.0):
    """The share of a circle of radius r on the near side of a straight line d from its centre
    (the centre on the near side): 1 - the far segment / the circle."""
    return 1.0 - (r * r * math.acos(d / r) - d * math.sqrt(r * r - d * d)) / (math.pi * r * r)


def _cut1(v):
    """A density as it is written: cut to one decimal, not rounded."""
    return math.floor(v * 10.0 + 1e-9) / 10.0


@needs_gdal
class Crowd(unittest.TestCase):
    """The crowded-ground note: the count, the searched ground, the density - on made-up points."""

    W = (-370000.0, 2620000.0, -360000.0, 2630000.0)        # tile T10_W0370_N2620
    E = (-360000.0, 2620000.0, -350000.0, 2630000.0)        # its east neighbour

    def setUp(self):
        try:
            import scipy.spatial                                        # noqa - near_counts needs it
        except ImportError:
            self.skipTest("scipy is not installed here")

    def test_other_fills_within_1000_m_counted_by_hand(self):
        # A, B, C, D: a 600 x 800 m rectangle (its diagonals are 1,000 m: at the radius counts);
        # E: alone; F, G: beside A, not of the set
        x = [0.0, 600.0, 0.0, 600.0, 5000.0, 100.0, 200.0]
        y = [0.0, 0.0, 800.0, 800.0, 5000.0, 100.0, 200.0]
        member = [True, True, True, True, True, False, False]
        self.assertEqual(rfs.near_counts(x, y, member).tolist(), [3, 3, 3, 3, 0, 4, 4])   # itself is never counted
        self.assertEqual(rfs.near_counts(x, y, member, 999.0).tolist(), [2, 2, 2, 2, 0, 4, 4])
        self.assertEqual(rfs.near_counts(x, y, [False] * 7).tolist(), [0] * 7)
        self.assertEqual(rfs.near_counts([], [], []).tolist(), [])
        # against a plain double loop, on scattered points
        rnd = random.Random(5)
        px = [rnd.uniform(0, 6000) for _ in range(400)]
        py = [rnd.uniform(0, 6000) for _ in range(400)]
        mem = [rnd.random() < 0.4 for _ in range(400)]
        want = [sum(1 for j in range(400) if j != i and mem[j] and math.hypot(px[i] - px[j], py[i] - py[j]) <= 1000.0)
                for i in range(400)]
        self.assertEqual(rfs.near_counts(px, py, mem).tolist(), want)

    def test_share_of_the_circle_on_the_searched_ground(self):
        x0, y0, x1, y1 = self.W
        ym = 0.5 * (y0 + y1)
        g = rfs.Ground([self.W])                             # one finished tile, no outline
        pts = [(x0 + 5000.0, ym),                            # the middle: all of the circle
               (x0 + 1000.0, ym),                            # exactly 1 km in: still all of it
               (x0, ym),                                     # on the west edge: half the circle was not searched
               (x0, y0),                                     # the corner: a quarter
               (x0 + 500.0, ym),                             # 500 m in
               (x0 + 100.0, y0 + 300.0),                     # near the corner, two edges cut the circle
               (x0 - 1000.0, ym),                            # outside, the circle only touches
               (x0 - 20000.0, ym)]                           # far outside
        sh = g.share([p[0] for p in pts], [p[1] for p in pts]).tolist()
        self.assertEqual(sh[0], 1.0)
        self.assertEqual(sh[1], 1.0)
        self.assertAlmostEqual(sh[2], 0.5, places=6)
        self.assertAlmostEqual(sh[3], 0.25, places=6)
        self.assertAlmostEqual(sh[4], _segment_share(500.0), delta=0.0005)      # 0.8045; the 64-sided ring: within 0.05 %
        self.assertTrue(0.25 < sh[5] < 0.5)
        self.assertAlmostEqual(sh[6], 0.0, delta=1e-5)       # the ring's corners reach 0.4 m beyond the circle
        self.assertEqual(sh[7], 0.0)
        self.assertEqual(g.share([], []).tolist(), [])
        # checked against a fine grid of points (5 m) for the corner case
        n = 400
        cnt = sum(1 for i in range(n) for j in range(n)
                  if (-1000.0 + (i + 0.5) * 5.0) ** 2 + (-1000.0 + (j + 0.5) * 5.0) ** 2 <= 1e6
                  and pts[5][0] - 1000.0 + (i + 0.5) * 5.0 >= x0 and pts[5][1] - 1000.0 + (j + 0.5) * 5.0 >= y0)
        self.assertAlmostEqual(sh[5], cnt * 25.0 / (math.pi * 1e6), delta=0.002)
        # two finished tiles side by side: a fill on their seam has all of its circle
        g2 = rfs.Ground([self.W, self.E])
        self.assertEqual(g2.share([x1, x1 - 1.0, x1 + 999.0], [ym, ym, ym]).tolist(), [1.0, 1.0, 1.0])
        self.assertAlmostEqual(float(g2.share([x1 + 5000.0], [y1])[0]), 0.5, places=6)   # the north edge of both
        self.assertEqual(g2.state_at([x0 + 1.0, x1 + 1.0, x0 - 1.0], [ym, ym, ym]).tolist(), [2, 2, 0])
        with self.assertRaises(ValueError):
            g.share([x0], [y0], 20000.0)
        # the ring the circle is cut as has the circle's own area
        p = ogr.Geometry(ogr.wkbPoint)
        p.AddPoint_2D(0.0, 0.0)
        ring = 1000.0 * math.sqrt(math.pi / (32.0 * math.sin(math.pi / 32.0)))
        self.assertAlmostEqual(p.Buffer(ring, 16).GetArea() / (math.pi * 1e6), 1.0, places=9)
        self.assertLess(ring - 1000.0, 1.0)

    def test_the_state_outline_cuts_the_ground(self):
        x0, y0, x1, y1 = self.W
        ym = 0.5 * (y0 + y1)
        # the State is everything west of x = x0 + 4000: it cuts tile W, and tile E lies outside it
        state = rfs.box_geom((x0 - 50000.0, y0 - 50000.0, x0 + 4000.0, y1 + 50000.0))
        g = rfs.Ground([self.W, self.E], state)
        self.assertEqual(g.state_at([x0 + 1.0, x1 + 1.0], [ym, ym]).tolist(), [1, 0])
        sh = g.share([x0 + 4000.0, x0 + 3500.0, x0 + 2000.0, x0 + 4900.0, x1 + 3000.0], [ym] * 5).tolist()
        self.assertAlmostEqual(sh[0], 0.5, places=6)                           # on the State line
        self.assertAlmostEqual(sh[1], _segment_share(500.0), delta=0.0005)     # 500 m inside it
        self.assertAlmostEqual(sh[2], 1.0, places=9)                           # well inside, in the cut tile
        self.assertAlmostEqual(sh[3], 1.0 - _segment_share(900.0), delta=0.0005)   # 900 m beyond the line: a sliver
        self.assertEqual(sh[4], 0.0)
        # a State that holds both tiles whole, and one that holds neither
        self.assertEqual(rfs.Ground([self.W, self.E], rfs.box_geom((x0 - 1.0, y0 - 1.0, x1 + 10001.0, y1 + 1.0)))
                         .state_at([x0 + 1.0, x1 + 1.0], [ym, ym]).tolist(), [2, 2])
        self.assertEqual(rfs.Ground([self.W], rfs.box_geom((0.0, 0.0, 10.0, 10.0))).state_at([x0 + 1.0], [ym]).tolist(), [0])
        # tiles far apart (several blocks of the outline) and a State with a hole
        far = (x0 + 250000.0, y0, x0 + 260000.0, y1)
        holed = rfs.box_geom((x0 - 1.0, y0 - 1.0, far[2] + 1.0, y1 + 1.0)).Difference(
            rfs.box_geom((x0 + 3000.0, y0 + 3000.0, x0 + 7000.0, y0 + 7000.0)))
        g = rfs.Ground([self.W, far], holed)
        self.assertEqual(g.state_at([x0 + 1.0, far[0] + 1.0], [ym, ym]).tolist(), [1, 2])
        self.assertAlmostEqual(float(g.share([x0 + 3000.0], [ym])[0]), 0.5, places=6)    # on the rim of the hole
        self.assertAlmostEqual(float(g.share([far[0] + 5000.0], [ym])[0]), 1.0, places=9)
        # on the ground or not: as OGR says of the outline itself, for points all over both tiles and beyond
        rnd = random.Random(9)
        px = [rnd.uniform(x0 - 2000.0, x1 + 2000.0) for _ in range(600)] + [rnd.uniform(far[0], far[2]) for _ in range(50)]
        py = [rnd.uniform(y0 - 2000.0, y1 + 2000.0) for _ in range(600)] + [rnd.uniform(y0, y1) for _ in range(50)]
        want = []
        for qx, qy in zip(px, py):
            p = ogr.Geometry(ogr.wkbPoint)
            p.AddPoint_2D(qx, qy)
            in_tile = any(b[0] <= qx < b[2] and b[1] <= qy < b[3] for b in (self.W, far))
            want.append(bool(in_tile and holed.Contains(p)))
        self.assertEqual(g.on(px, py).tolist(), want)
        self.assertTrue(0 < sum(want) < len(want))
        # an outline that crosses itself (a bow tie over the west half of tile W) is mended, not dropped
        bow = ogr.CreateGeometryFromWkt("POLYGON (({a} {c},{b} {d},{b} {c},{a} {d},{a} {c}))".format(
            a=x0, b=x0 + 4000.0, c=y0, d=y1))
        gdal.PushErrorHandler("CPLQuietErrorHandler")       # GDAL says why it is not valid
        self.assertFalse(bow.IsValid())
        gdal.PopErrorHandler()
        gb = rfs.Ground([self.W], bow)
        self.assertEqual(gb.state_at([x0 + 1.0], [ym]).tolist(), [1])
        # 500 m inside its west triangle (the tile's west edge is the only thing the circle meets)
        self.assertAlmostEqual(float(gb.share([x0 + 500.0], [ym])[0]), _segment_share(500.0), delta=0.0005)
        self.assertEqual(gb.on([x0 + 500.0, x0 + 3500.0, x0 + 2000.0], [ym, ym, y0 + 1000.0]).tolist(), [True, True, False])
        # what a cut can hand back beside polygons (a line where two boxes only touch) is not ground
        touch = rfs.box_geom((0.0, 0.0, 10.0, 10.0)).Intersection(rfs.box_geom((10.0, 0.0, 20.0, 10.0)))
        self.assertIsNone(rfs.polygons_only(touch))
        both = ogr.Geometry(ogr.wkbGeometryCollection)
        both.AddGeometry(touch)
        both.AddGeometry(rfs.box_geom((0.0, 0.0, 10.0, 10.0)))
        self.assertEqual(rfs.polygons_only(both).GetArea(), 100.0)

    def _field(self, x_east, y_south, nx, ny, step=200.0):
        """A field of pond fills on a square grid, its east column at x_east."""
        return [(x_east - i * step, y_south + j * step) for i in range(nx) for j in range(ny)]

    def _notes(self, pts, boxes, outline=None, cut=8.0, pool=None, dd=None, drop=()):
        """crowd_notes on points given as [(x, y)], in tile order (the tile of a point is found
        from the boxes)."""
        n = len(pts)
        ti = [[k for k, b in enumerate(boxes) if b[0] <= x < b[2] and b[1] <= y < b[3]][0] for x, y in pts]
        order = sorted(range(n), key=lambda i: ti[i])
        p = {"ti": np.array([ti[i] for i in order]), "x": np.array([pts[i][0] for i in order], float),
             "y": np.array([pts[i][1] for i in order], float),
             "pool": np.array([True if pool is None else pool[i] for i in order]),
             "dd": np.array([True if dd is None else dd[i] for i in order])}
        got = rfs.crowd_notes(p, set(drop), boxes, outline, cut, lambda m: None)
        back = {i: q for q, i in enumerate(order)}
        return {k: [got[k][back[i]].item() for i in range(n)] for k in ("near_n", "near_km2", "crowded", "share")}

    def test_a_dense_cluster_and_fills_alone(self):
        x0, y0, x1, y1 = self.W
        # a cluster: 6 x 6 pond fills 200 m apart (25 per km2) in the middle of the tile; three alone
        cl = self._field(x0 + 5500.0, y0 + 4500.0, 6, 6)
        alone = [(x0 + 1500.0, y0 + 1500.0), (x0 + 8500.0, y0 + 1500.0), (x0 + 1500.0, y0 + 8500.0)]
        # in the cluster, 141 m from its fills: a fill on a stream line, a road fill on a pond line
        other = [(cl[14][0] + 100.0, cl[14][1] + 100.0), (cl[21][0] + 100.0, cl[21][1] + 100.0)]
        pts = cl + alone + other
        pool = [True] * 39 + [False, True]
        dd = [True] * 39 + [True, False]
        r = self._notes(pts, [self.W], pool=pool, dd=dd)
        # by hand: a corner fill of the cluster has 25 others within 1,000 m (grid steps (i, j) with
        # i2 + j2 <= 25, i and j from 0 to 5: 6 + 5 + 5 + 5 + 4 + 1 = 26, less itself); a fill of the
        # middle four has all 35 others (the farthest is 3 steps by 3: 849 m)
        self.assertEqual([r["near_n"][i] for i in (0, 5, 30, 35)], [25, 25, 25, 25])
        self.assertEqual([r["near_n"][i] for i in (14, 15, 20, 21)], [35, 35, 35, 35])
        want = [sum(1 for q in cl if q != p and math.hypot(p[0] - q[0], p[1] - q[1]) <= 1000.0) for p in cl]
        self.assertEqual(r["near_n"][:36], want)             # the two other fills among them are not counted
        self.assertEqual(r["share"][:36], [1.0] * 36)
        # 25 others in a whole circle: 25 / 3.1416 km2 = 7.96 per km2. That is under 8: not crowded,
        # and written 7.9 (cut, not rounded), so that no row reads "8.0, not crowded"
        self.assertEqual((r["near_km2"][0], r["crowded"][0]), (7.9, False))
        self.assertEqual((r["near_km2"][14], r["crowded"][14]), (11.1, True))             # 35 / 3.1416 = 11.14
        self.assertEqual(r["crowded"][:36], [v >= 26 for v in want])                       # 8 per km2 is 26 or more
        self.assertEqual(r["near_km2"][:36], [_cut1(v / math.pi) for v in want])
        self.assertEqual(sum(r["crowded"]), 32)              # all but the four corner fills
        self.assertEqual((r["near_n"][36:39], r["near_km2"][36:39], r["crowded"][36:39]), ([0] * 3, [0.0] * 3, [False] * 3))
        # the two that are not pond-line dams / dry embankments: they see the cluster, and are never crowded
        self.assertEqual(r["near_n"][39:], [36, 36])
        self.assertEqual(r["near_km2"][39:], [11.4, 11.4])     # 36 / 3.1416 = 11.46
        self.assertEqual(r["crowded"][39:], [False, False])
        # a higher limit, and the note switched off: the numbers stay, the mark goes
        r9 = self._notes(pts, [self.W], pool=pool, dd=dd, cut=9.0)
        self.assertEqual(sum(r9["crowded"]), sum(1 for v in r["near_n"][:36] if v / math.pi >= 9.0))
        self.assertTrue(0 < sum(r9["crowded"]) < 36)
        r0 = self._notes(pts, [self.W], pool=pool, dd=dd, cut=0.0)
        self.assertEqual((r0["near_n"], r0["near_km2"]), (r["near_n"], r["near_km2"]))
        self.assertEqual(r0["crowded"], [False] * 41)
        # a fill removed across a seam is not counted by the others
        rd = self._notes(pts, [self.W], pool=pool, dd=dd, drop=[(0, 14)])
        self.assertEqual(rd["near_n"][15], 34)
        self.assertEqual(self._notes([], [self.W])["near_n"], [])

    def test_the_edge_of_the_searched_ground_does_not_thin_a_cluster(self):
        """The same field of pond fills (200 m apart, 25 per km2), once in the middle of the
        searched ground and once against a tile that is not finished: a fill reads the same density
        in both, within 5 % - not about half, as the bare count would have it."""
        x0, y0, x1, y1 = self.W
        ym = y0 + 3000.0
        mid = self._field(x1 - 3000.0, ym, 20, 20)           # its east column 3 km from the seam
        edge = self._field(x1 - 100.0, ym, 20, 20)           # its east column 100 m from the seam
        both, alone = [self.W, self.E], [self.W]
        a = self._notes(mid, both)
        b = self._notes(edge, alone)                         # tile E is not finished: nothing east of the seam
        c = self._notes(edge, both, outline=rfs.box_geom((x0 - 9e4, y0 - 9e4, x1, y1 + 9e4)))   # or: E is beyond the State line
        i_mid, i_edge = 5 * 20 + 10, 0 * 20 + 10             # column 5 / the east column, row 10
        # by hand, the middle: the grid steps within 5 of a point are 81, less itself
        self.assertEqual((a["near_n"][i_mid], a["share"][i_mid], a["near_km2"][i_mid]), (80, 1.0, 25.4))   # 80 / 3.1416
        # the edge: only the 45 on its own side are there (35 west of its column, 10 in it)
        self.assertEqual(b["near_n"][i_edge], 45)
        self.assertAlmostEqual(b["share"][i_edge], _segment_share(100.0), delta=0.0005)   # 0.5636 of the circle
        self.assertEqual(b["near_km2"][i_edge], 25.4)        # 45 / (3.1416 x 0.5636) = 25.42
        self.assertLess(abs(b["near_km2"][i_edge] - a["near_km2"][i_mid]) / a["near_km2"][i_mid], 0.05)
        self.assertAlmostEqual(45 / math.pi, 14.3, delta=0.05)                            # what no correction would say
        self.assertEqual((c["near_n"][i_edge], c["near_km2"][i_edge]), (b["near_n"][i_edge], b["near_km2"][i_edge]))
        # every fill of the field at least 1 km from the field's own west, north and south ends:
        # the same density within 5 %, however near the seam
        for col in range(0, 15):
            i = col * 20 + 10
            self.assertLess(abs(b["near_km2"][i] - 25.46) / 25.46, 0.05, col)
        # with tile E finished and empty the ground east of the seam WAS searched and held nothing:
        # then the edge fill really has fewer neighbours per km2
        self.assertEqual(self._notes(edge, both)["near_km2"][i_edge], 14.3)

    def test_a_circle_half_unsearched_and_a_sliver(self):
        x0, y0, x1, y1 = self.W
        ym = 0.5 * (y0 + y1)
        # a fill on the west edge of the only finished tile, 3 pond fills east of it
        pts = [(x0, ym), (x0 + 300.0, ym), (x0 + 600.0, ym), (x0 + 900.0, ym)]
        r = self._notes(pts, [self.W])
        self.assertEqual(r["near_n"][0], 3)
        self.assertAlmostEqual(r["share"][0], 0.5, places=6)
        self.assertEqual(r["near_km2"][0], 1.9)              # 3 / (3.1416 / 2) = 1.91, not 3 / 3.1416 = 0.95
        # beyond the State line: a fill 900 m outside it is not on the searched ground - it is not
        # counted by the others, and its own density is worked out over a quarter circle, not over
        # the 1.9 % sliver of its circle that was searched (2 / 0.059 km2 would read 34 per km2)
        state = rfs.box_geom((x0 - 9e4, y0 - 9e4, x0 + 5000.0, y1 + 9e4))
        pts = [(x0 + 5900.0, ym), (x0 + 4950.0, ym + 100.0), (x0 + 4950.0, ym - 100.0)]
        r = self._notes(pts, [self.W], outline=state)
        self.assertEqual(r["near_n"], [2, 1, 1])
        self.assertAlmostEqual(r["share"][0], 1.0 - _segment_share(900.0), delta=0.0005)
        self.assertEqual(r["near_km2"][0], round(2 / (math.pi * rfs.CROWD_MIN_SHARE), 1))
        self.assertEqual(r["near_km2"][0], 2.5)
        self.assertEqual(r["near_km2"][1], _cut1(1 / (math.pi * _segment_share(50.0))))   # 0.5: on the ground, 50 m in

    def test_25_and_26_others_in_a_whole_circle(self):
        """8 per km2 is 25.13 others in a whole circle: 25 are under the limit, 26 are not. The test
        is on the density itself; the written figure is cut, so 25 read 7.9 and never 8.0."""
        x0, y0, x1, y1 = self.W
        cx, cy = x0 + 5000.0, y0 + 5000.0
        for n, km2, yes in ((25, 7.9, False), (26, 8.2, True)):
            ring = [(cx + 500.0 * math.cos(2 * math.pi * k / n), cy + 500.0 * math.sin(2 * math.pi * k / n))
                    for k in range(n)]
            r = self._notes([(cx, cy)] + ring, [self.W])
            self.assertEqual((r["near_n"][0], r["share"][0]), (n, 1.0))
            self.assertEqual((r["near_km2"][0], r["crowded"][0]), (km2, yes), n)
        self.assertLess(25 / math.pi, 8.0)
        self.assertGreaterEqual(26 / math.pi, 8.0)

    def test_the_written_figure_and_the_mark_never_disagree(self):
        """crowd_figures: the mark is the test on the density; the figure written is the density cut
        to one decimal. For a limit of one decimal a written figure at the limit or over it goes
        with crowded = yes and one under it with no, also a hair under the limit."""
        cut = 8.0
        dens = np.array([0.0, 7.9, 7.95, 25 / math.pi, 8.0 - 1e-12, 7.99999999995, 8.0, 8.0 + 1e-12, 8.04, 26 / math.pi,
                         0.3, 11.14])
        km2, yes = rfs.crowd_figures(dens, np.ones(len(dens), bool), cut)
        self.assertEqual(km2.tolist(), [0.0, 7.9, 7.9, 7.9, 7.9, 7.9, 8.0, 8.0, 8.0, 8.2, 0.3, 11.1])
        self.assertEqual(yes.tolist(), [False] * 6 + [True] * 4 + [False, True])
        # a fill the test does not apply to (not a pond-line dam / dry embankment, or off the ground)
        # keeps its figure and is never marked
        km2n, yesn = rfs.crowd_figures(dens, np.zeros(len(dens), bool), cut)
        self.assertEqual(km2n.tolist(), km2.tolist())
        self.assertFalse(yesn.any())
        # the note off: the figures stay, no mark
        km20, yes0 = rfs.crowd_figures(dens, np.ones(len(dens), bool), 0.0)
        self.assertFalse(yes0.any())
        self.assertEqual(km20[[0, 9, 11]].tolist(), [0.0, 8.2, 11.1])
        # many densities near several limits of one decimal: written >= limit exactly when marked
        rnd = random.Random(3)
        for cut in (8.0, 4.5, 10.0, 0.1):
            d = np.array([cut + rnd.uniform(-0.2, 0.2) for _ in range(3000)] + [cut, cut - 1e-12, cut + 1e-12,
                                                                                np.nextafter(cut, 0.0)])
            k, y = rfs.crowd_figures(d, np.ones(len(d), bool), cut)
            self.assertEqual((k >= cut).tolist(), y.tolist(), cut)
            self.assertEqual(y.tolist(), (d >= cut).tolist(), cut)
            self.assertTrue((k <= d + 1e-9).all())       # cut, never rounded up

    def test_a_tiny_share_of_searched_ground_and_two_neighbours_is_not_crowded(self):
        """A State that is only a strip 100 m wide through the tile: a fill on it has about 6 % of
        its circle on the searched ground. Without the floor 2 neighbours would read 10 per km2
        (crowded); over a quarter circle they read 2.5. It takes 7 neighbours in such a sliver to
        reach 8 per km2 (7 / 0.785 km2 = 8.9), 6 do not (7.6)."""
        x0, y0, x1, y1 = self.W
        sx, ym = x0 + 5000.0, 0.5 * (y0 + y1)
        strip = rfs.box_geom((sx - 50.0, y0 - 5000.0, sx + 50.0, y1 + 5000.0))
        two = [(sx, ym), (sx, ym + 300.0), (sx, ym - 600.0)]
        r = self._notes(two, [self.W], outline=strip)
        self.assertAlmostEqual(r["share"][0], 0.0637, delta=0.001)      # 100 m x 2 km of 3.14 km2
        self.assertLess(r["share"][0], rfs.CROWD_MIN_SHARE)
        self.assertEqual(r["near_n"][0], 2)
        self.assertGreater(2 / (math.pi * r["share"][0]), 8.0)            # what no floor would say
        self.assertEqual((r["near_km2"][0], r["crowded"][0]), (2.5, False))
        for n, yes in ((6, False), (7, True)):
            pts = [(sx, ym)] + [(sx, ym + d) for d in (-990.0, -700.0, -400.0, 300.0, 600.0, 900.0, 950.0)[:n]]
            r = self._notes(pts, [self.W], outline=strip)
            self.assertEqual(r["near_n"][0], n)
            self.assertEqual(r["crowded"][0], yes, n)


@needs_gdal
class Seams(unittest.TestCase):
    """The merge's rules across tile seams, on two made-up tiles that meet at x = -360000."""

    def setUp(self):
        if _plugins() is None:
            self.skipTest("DamSafety_Finder not found")
        self.finder = rfs.load_engine(_plugins())
        self.d = tempfile.mkdtemp(prefix="rfs seam ")

    def tearDown(self):
        shutil.rmtree(self.d)

    def _tile(self, tid, fills, key=None, finder_version=None, edge_ft=None, edge_m=None, out=None, kinds=None,
              finder=None):
        """fills: [(x, y, height_ft, spill (x, y) or None, spill_ft, outlet_dist_ft, line_source)].
        The tile is written with the fields of `finder` (the installed one unless given). With a
        Finder that measures edge_ft itself (0.7.0) every row carries edge_ft: the list edge_ft,
        one per fill, or None for all; with one that does not (_old_finder) the tile has no such
        field and edge_m is what this script measured (done.json), one per fill. kinds: one per
        fill (all 'dam' unless given)."""
        f = finder or self.finder
        out = out or self.d
        engine_edge = "edge_ft" in [q[0] for q in f.EMB_FIELDS]
        os.makedirs(os.path.join(out, "tiles", tid))
        rows, spills = [], []
        ll = rfs.transformer(rfs.srs_of(5070), rfs.srs_of(4326))
        for i, (x, y, h, sp, sft, od, src) in enumerate(fills):
            fid = f.find_id("FIND", x, y)
            lon, lat = ll.TransformPoint(x, y)[:2]
            rows.append({"x": x, "y": y, "find_id": fid, "kind": kinds[i] if kinds else f.em.K_DAM,
                         "status": "new", "height_ft": h,
                         "spill_ft": sft, "outlet_dist_ft": od, "spill_dist_ft": od, "line_source": src,
                         "storage_af": 1.5, "same_pool": 0, "notes": "a note", "lat": round(lat, 6),
                         "lon": round(lon, 6)})
            if engine_edge:
                rows[-1]["edge_ft"] = edge_ft[i] if edge_ft is not None else None
            if sp:
                spills.append({"x": sp[0], "y": sp[1], "find_id": fid, "kind": "overtop"})
        g = os.path.join(out, "tiles", tid, tid + ".gpkg")
        f.write_points(g, "embankments", f.EMB_FIELDS, rows)
        f.write_points(g, "spillways", f.SPILL_FIELDS, spills)
        f.write_points(g, "ridges", f.RIDGE_FIELDS, [])
        edge = [[r["find_id"], None if edge_m is None else edge_m[i]] for i, r in enumerate(rows)]
        if engine_edge:
            edge = rfs.edge_distances(rows, None)[0]
        rfs.write_json(os.path.join(out, "tiles", tid, "done.json"),
                       {"id": tid, "key": key or {"k": 1}, "fills": len(rows), "seconds": 1.0, "peak_rss_mb": 1.0,
                        "finder": finder_version or f.VERSION, "edge_m": edge})
        return [r["find_id"] for r in rows]

    def _merged(self, layer="embankments", out=None):
        ds = ogr.Open(os.path.join(out or self.d, rfs.OUT_GPKG))
        lyr = ds.GetLayerByName(layer)
        return [f.items() for f in lyr]

    def _csv(self, name, out=None):
        with open(os.path.join(out or self.d, name), newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def _model(self):
        return os.path.join(_plugins(), rfs.ENGINE, "models", rfs.MODEL_NAME)

    def test_rules_across_a_seam(self):
        S = self.finder.LINE_STREAM
        west = self._tile("T10_W0370_N2620", [
            (-360010.0, 2625000.0, 12.0, (-360020.0, 2625030.0), 1600.00, 30.0, S),   # 0: 25 m from east fill 0, higher
            (-360005.0, 2626000.0, 9.0, (-360001.0, 2626050.0), 1650.00, 80.0, S),    # 1: shares a pool with east fill 1
            (-365000.0, 2623000.0, 7.0, None, 1700.0, None, S),                       # 2: far from any seam
            (-365000.0, 2623030.0, 6.0, None, 1700.0, None, S),                       # 3: 30 m from 2, the SAME tile
        ])
        east = self._tile("T10_W0360_N2620", [
            (-359990.0, 2625015.0, 10.0, (-359900.0, 2625100.0), 1601.00, 20.0, S),   # 0: the lower of the pair: goes
            (-359960.0, 2626090.0, 8.0, (-359999.0, 2626052.0), 1650.01, 15.0, S),    # 1: nearer the outlet: stays
            (-355000.0, 2628000.0, 20.0, None, 1500.0, None, S),                      # 2: untouched
        ])
        tiles, _other = rfs.finished_tiles(self.d, {"k": 1})
        self.assertEqual([t for t, _m in tiles], ["T10_W0360_N2620", "T10_W0370_N2620"])
        msgs = []
        drop, same, n = rfs.cross_tile_rules(self.finder, tiles, self.d, msgs.append)
        self.assertEqual(n, 7)
        # tiles are in id order: index 0 = the east tile, 1 = the west tile
        self.assertEqual(drop, {(0, 0), (1, 1)})
        self.assertEqual(same, {(0, 1): 1})                   # the kept fill counts the hump dropped on its pool
        self.assertIn("1 fill(s) on a pool", msgs[0])
        self.assertIn("1 within 60 m", msgs[0])
        self.assertTrue(west and east)

    def test_merge_writes_what_is_left(self):
        S = self.finder.LINE_STREAM
        self._tile("T10_W0370_N2620", [(-360010.0, 2625000.0, 12.0, None, 1600.0, None, S),
                                       (-365000.0, 2623000.0, 7.0, None, 1700.0, None, S)])
        self._tile("T10_W0360_N2620", [(-359990.0, 2625015.0, 10.0, None, 1601.0, None, S)])
        a = rfs.parser().parse_args(["--no-score", "--no-checksums"])
        out = []
        rfs.merge(a, self.finder, self.d, {"k": 1}, "/no/such/dem.vrt", None, "none", {}, {}, "", out.append)
        ds = ogr.Open(os.path.join(self.d, rfs.OUT_GPKG))
        ids = sorted(f.GetField("find_id") for f in ds.GetLayerByName("embankments"))
        self.assertEqual(len(ids), 2)
        self.assertEqual(ds.GetLayerByName("candidates").GetFeatureCount(), 2)
        heights = [f.GetField("height_ft") for f in ds.GetLayerByName("candidates")]
        self.assertEqual(heights, [12.0, 7.0])                # --no-score: ranked by height
        info = dict((f.GetField("key"), f.GetField("value")) for f in ds.GetLayerByName("run_info"))
        self.assertEqual(info["fills_removed_across_seams"], "1")
        self.assertTrue(os.path.isfile(os.path.join(self.d, rfs.OUT_CSV)))
        self.assertTrue(os.path.isfile(os.path.join(self.d, rfs.OUT_SUMMARY)))
        self.assertEqual(info["finder_version"], self.finder.VERSION)
        with open(os.path.join(self.d, rfs.OUT_SUMMARY), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("Finder version {}".format(self.finder.VERSION), text)
        self.assertIn("find_id:", text)
        self.assertEqual(set(r["excluded"] for r in self._merged()), {"no"})   # no --exclude-polygons: all 'no'
        self.assertEqual(os.listdir(os.path.join(self.d, "work")), [])          # no part file left behind

    def _five(self):
        """One tile of five fills far from each other, of different heights."""
        S = self.finder.LINE_STREAM
        return self._tile("T10_W0370_N2620", [(-369000.0 + 1500.0 * i, 2621000.0 + 1500.0 * i, 4.0 + 3.0 * i, None,
                                               1600.0, None, S) for i in range(5)])

    def test_pond_outlet_fills_rank_four_bands_lower(self):
        """Script 1.4: the ranked lists are the Finder's review order without the imagery - a fill
        on a pond-outlet line counts --outlet-drop (4) score bands lower and after the other fills
        of its band. --outlet-drop 0 gives the score order of script 1.3."""
        from importlib import import_module
        ev = import_module(rfs.ENGINE + ".core.evidence")
        if not hasattr(ev, "OUTLET_DROP_BANDS"):
            self.skipTest("this Finder is older than 0.7.2 (no pond-outlet review order to compare with)")
        S, P = self.finder.LINE_STREAM, self.finder.LINE_POOL
        src = [P, S, P, S, S, P, S, S]
        self._tile("T10_W0370_N2620", [(-369000.0 + 1100.0 * i, 2621000.0 + 900.0 * i, 4.0 + 2.0 * i, None,
                                        1600.0, None, src[i]) for i in range(len(src))])
        out = []
        rfs.merge(rfs.parser().parse_args(["--no-checksums", "--top", "8"]), self.finder, self.d, {"k": 1},
                  "/no/such/dem.vrt", None, "none", {}, {}, self._model(), out.append)
        ranked, top = self._csv(rfs.OUT_CSV), self._csv(rfs.OUT_TOP)
        self.assertEqual(len(ranked), 8)
        self.assertEqual([r["find_id"] for r in top], [r["find_id"] for r in ranked])
        scores = [float(r["score"]) for r in ranked]
        outs = [r["line_source"] == P for r in ranked]
        self.assertEqual(sum(outs), 3)
        # the order is the engine's review_order on these scores and flags (the CSV is in it)
        self.assertEqual(ev.review_order(scores, outlets=outs), list(range(1, 9)))
        # the test fills all score under 0.1, one band: the pond-outlet fills come last, by score
        self.assertEqual(outs, [False] * 5 + [True] * 3)
        self.assertEqual(scores[5:], sorted(scores[5:], reverse=True))
        self.assertTrue(any(ln.startswith("  in the order to look at them") and "(3)" in ln for ln in out))
        info = dict((r["key"], r["value"]) for r in self._merged("run_info"))
        self.assertIn("4 band(s) lower", info["order"])
        cand = self._merged("candidates")
        self.assertEqual([r["find_id"] for r in cand], [r["find_id"] for r in ranked])
        self.assertEqual([r["rank"] for r in cand], list(range(1, 9)))
        # --outlet-drop 0: highest score first, as script 1.3
        rfs.merge(rfs.parser().parse_args(["--no-checksums", "--outlet-drop", "0"]), self.finder, self.d, {"k": 1},
                  "/no/such/dem.vrt", None, "none", {}, {}, self._model(), out.append)
        plain = [float(r["score"]) for r in self._csv(rfs.OUT_CSV)]
        self.assertEqual(plain, sorted(plain, reverse=True))
        self.assertEqual(dict((r["key"], r["value"]) for r in self._merged("run_info"))["order"], "score, height")
        self.assertIn("  highest score first (--outlet-drop 0)", out)
        self.assertFalse(any("Pond-outlet fills come later" in ln for ln in out[out.index("  highest score first (--outlet-drop 0)"):]))
        with self.assertRaises(rfs.UserError):
            rfs.outlet_drop(rfs.parser().parse_args(["--outlet-drop", "-1"]))

    def test_short_list_and_score_count(self):
        ids = self._five()
        a = rfs.parser().parse_args(["--no-checksums", "--top", "3"])
        out = []
        rfs.merge(a, self.finder, self.d, {"k": 1}, "/no/such/dem.vrt", None, "none", {}, {}, self._model(), out.append)
        ranked, top = self._csv(rfs.OUT_CSV), self._csv(rfs.OUT_TOP)
        self.assertEqual(len(ranked), 5)                      # the full list is kept whole
        self.assertEqual(len(top), 3)                         # the short list: the first --top rows of it
        self.assertEqual(list(top[0].keys()), rfs.TOP_COLUMNS)
        for r, t in zip(ranked, top):
            for c in ("rank", "score", "kind", "status", "height_ft", "storage_af", "lat", "lon", "tile", "find_id"):
                self.assertEqual(r[c], t[c])
            self.assertEqual(t["link"], rfs.map_link(float(t["lat"]), float(t["lon"])))
            self.assertIn("basemap=satellite", t["link"])
            self.assertTrue(46.0 < float(t["lat"]) < 47.0 and -101.5 < float(t["lon"]) < -100.0)
        scores = [float(r["score"]) for r in ranked]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(sorted(r["find_id"] for r in ranked), sorted(ids))
        # the summary and run_info count the candidates at 0.5 or more, as the plugin's own score has them
        from importlib import import_module
        sc = import_module(rfs.ENGINE + ".core.score")
        rows = self._merged()
        want = sum(1 for s_ in sc.score(sc.load(self._model()), rows) if round(float(s_), 3) >= 0.5)
        info = dict((r["key"], r["value"]) for r in self._merged("run_info"))
        self.assertEqual(info["candidates_score_0.5_or_more"], str(want))
        self.assertEqual(info["short_list_rows"], "3")
        self.assertIn("  with a score of 0.5 or more: {:,} (0 of them on a pond-outlet line)".format(want), out)
        self.assertTrue(any(ln.startswith("    work down the list to about a score of 0.5") for ln in out))
        self.assertTrue(any(ln.startswith("  in the order to look at them") for ln in out))
        self.assertEqual([t["line_source"] for t in top], [r["line_source"] for r in ranked[:3]])
        self.assertEqual([t["pool"] for t in top], [r["pool"] for r in ranked[:3]])
        self.assertEqual(set(t["line_source"] for t in top), {self.finder.LINE_STREAM})
        self.assertTrue(any(rfs.OUT_TOP in ln and "top 3" in ln for ln in out))
        # --top 0: no short list, and the one of an earlier merge is taken away
        a = rfs.parser().parse_args(["--no-checksums", "--top", "0"])
        rfs.merge(a, self.finder, self.d, {"k": 1}, "/no/such/dem.vrt", None, "none", {}, {}, self._model(), out.append)
        self.assertFalse(os.path.exists(os.path.join(self.d, rfs.OUT_TOP)))
        self.assertEqual(len(self._csv(rfs.OUT_CSV)), 5)
        # the default is 2,000 rows
        self.assertEqual(rfs.parser().parse_args([]).top, 2000)

    def test_exclude_polygons_hook(self):
        """--exclude-polygons FILE: a fill inside a polygon stays in 'embankments' with excluded =
        yes and is in none of the ranked lists; the others are untouched."""
        ids = self._five()
        # two polygons (lon / lat, another CRS than the fills): round fill 1 and round fill 3
        ll = rfs.transformer(rfs.srs_of(5070), rfs.srs_of(4326))
        path = os.path.join(self.d, "mine spoil.geojson")
        feats = []
        for i in (1, 3):
            x, y = -369000.0 + 1500.0 * i, 2621000.0 + 1500.0 * i
            ring = [list(ll.TransformPoint(x + dx, y + dy)[:2]) for dx, dy in
                    ((-200, -200), (200, -200), (200, 200), (-200, 200), (-200, -200))]
            feats.append({"type": "Feature", "properties": {"what": "spoil"},
                          "geometry": {"type": "Polygon", "coordinates": [ring]}})
        with open(path, "w") as fh:
            json.dump({"type": "FeatureCollection", "features": feats}, fh)
        a = rfs.parser().parse_args(["--no-checksums", "--exclude-polygons", path])
        geom, what = rfs.exclude_areas(a)
        self.assertIn("mine spoil.geojson", what)
        out = []
        rfs.merge(a, self.finder, self.d, {"k": 1}, "/no/such/dem.vrt", None, "none", {}, {}, self._model(), out.append,
                  exclude=(geom, what))
        emb = {r["find_id"]: r["excluded"] for r in self._merged()}
        self.assertEqual(len(emb), 5)                         # every fill is still in the full layer
        self.assertEqual([emb[i] for i in ids], ["no", "yes", "no", "yes", "no"])
        keep = sorted(ids[i] for i in (0, 2, 4))
        self.assertEqual(sorted(r["find_id"] for r in self._merged("candidates")), keep)
        self.assertEqual(sorted(r["find_id"] for r in self._csv(rfs.OUT_CSV)), keep)
        self.assertEqual(sorted(r["find_id"] for r in self._csv(rfs.OUT_TOP)), keep)
        info = dict((r["key"], r["value"]) for r in self._merged("run_info"))
        self.assertEqual(info["fills_excluded"], "2")
        self.assertEqual(info["candidates_ranked"], "3")
        self.assertIn("mine spoil.geojson", info["exclude_polygons"])
        self.assertTrue(any("excluded" in ln and ln.rstrip().endswith(" 2") for ln in out))
        # a wrong file name, or a file with no polygon, is said before anything runs
        with self.assertRaises(rfs.UserError):
            rfs.exclude_areas(rfs.parser().parse_args(["--exclude-polygons", os.path.join(self.d, "nope.gpkg")]))
        pts = os.path.join(self.d, "points.geojson")
        with open(pts, "w") as fh:
            json.dump({"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [-100.7, 46.5]}}]}, fh)
        with self.assertRaises(rfs.UserError):
            rfs.exclude_areas(rfs.parser().parse_args(["--exclude-polygons", pts]))
        self.assertEqual(rfs.exclude_areas(rfs.parser().parse_args([])), (None, "none"))

    def test_tiles_of_two_finder_versions_are_never_merged_together(self):
        S = self.finder.LINE_STREAM
        now_key = {"finder": self.finder.VERSION, "tile_km": 10}
        old_key = {"finder": "0.5.9", "tile_km": 10}
        self._tile("T10_W0370_N2620", [(-365000.0, 2623000.0, 7.0, None, 1700.0, None, S)], key=now_key)
        self._tile("T10_W0360_N2620", [(-355000.0, 2623000.0, 9.0, None, 1700.0, None, S)], key=old_key,
                   finder_version="0.5.9")
        good, other = rfs.finished_tiles(self.d, now_key)
        self.assertEqual(([t for t, _m in good], [t for t, _m in other]), (["T10_W0370_N2620"], ["T10_W0360_N2620"]))
        self.assertEqual(rfs.other_versions(other), "Finder 0.5.9: 1 tile(s)")
        a = rfs.parser().parse_args(["--no-score", "--no-checksums"])
        out = []
        rfs.merge(a, self.finder, self.d, now_key, "/no/such/dem.vrt", None, "none", {}, {}, "", out.append)
        self.assertEqual(set(r["tile"] for r in self._merged()), {"T10_W0370_N2620"})   # the old tile is left out
        text = "\n".join(out)
        self.assertIn("Finder version {}".format(self.finder.VERSION), text)
        self.assertIn("left out, made with other settings", text)
        self.assertIn("Finder 0.5.9: 1 tile(s)", text)
        # asked for with the old version's key, the merge refuses: this Finder did not make that tile
        with self.assertRaises(rfs.UserError) as e:
            rfs.merge(a, self.finder, self.d, old_key, "/no/such/dem.vrt", None, "none", {}, {}, "", out.append)
        self.assertIn("never merged", str(e.exception))
        # a done.json changed by hand (the key of this run, another Finder inside): refused too
        m = rfs.read_json(os.path.join(self.d, "tiles", "T10_W0360_N2620", "done.json"))
        m["key"] = now_key
        rfs.write_json(os.path.join(self.d, "tiles", "T10_W0360_N2620", "done.json"), m)
        with self.assertRaises(rfs.UserError) as e:
            rfs.merge(a, self.finder, self.d, now_key, "/no/such/dem.vrt", None, "none", {}, {}, "", out.append)
        self.assertIn("0.5.9", str(e.exception))
        # only tiles of another version: nothing to merge, and it says which version they are
        m["key"] = old_key
        rfs.write_json(os.path.join(self.d, "tiles", "T10_W0360_N2620", "done.json"), m)
        shutil.rmtree(os.path.join(self.d, "tiles", "T10_W0370_N2620"))
        with self.assertRaises(rfs.UserError) as e:
            rfs.merge(a, self.finder, self.d, now_key, "/no/such/dem.vrt", None, "none", {}, {}, "", out.append)
        self.assertIn("Finder 0.5.9: 1 tile(s)", str(e.exception))

    def _three(self):
        S = self.finder.LINE_STREAM
        return [(-365000.0, 2623000.0, 7.0, None, 1700.0, None, S), (-364000.0, 2624000.0, 9.0, None, 1700.0, None, S),
                (-363000.0, 2625000.0, 5.0, None, 1700.0, None, S)]

    def _run_info(self, out=None):
        return dict((r["key"], r["value"]) for r in self._merged("run_info", out=out))

    def test_a_finder_without_an_edge_test_gets_this_scripts_distance(self):
        """Finder 0.6.x: its tiles carry no edge_ft and it has no kind for the edge of the terrain
        data. The merged layer gets the distance this script measured for the tile (done.json)
        and at_data_edge = yes within --edge-m of missing terrain - distance alone."""
        old = _old_finder(self.finder)
        self.assertNotIn("edge_ft", [q[0] for q in old.EMB_FIELDS])
        key = {"finder": "0.6.0"}
        ids = self._tile("T10_W0370_N2620", self._three(), edge_m=[30.0, 120.0, None], finder=old, key=key,
                         finder_version="0.6.0")
        ds = ogr.Open(os.path.join(self.d, "tiles", "T10_W0370_N2620", "T10_W0370_N2620.gpkg"))
        self.assertNotIn("edge_ft", rfs.field_names(ds.GetLayerByName("embankments")))   # as 0.6.0 wrote its tiles
        ds = None
        out = []
        a = rfs.parser().parse_args(["--no-checksums"])
        rfs.merge(a, old, self.d, key, "/no/such/dem.vrt", None, "none", {}, {}, self._model(), out.append)
        got = {r["find_id"]: (r["edge_ft"], r["at_data_edge"]) for r in self._merged()}
        self.assertEqual([got[i] for i in ids], [(98.0, "yes"), (394.0, "yes"), (None, "no")])   # 150 m is the limit
        ds = ogr.Open(os.path.join(self.d, rfs.OUT_GPKG))
        self.assertEqual(rfs.field_names(ds.GetLayerByName("embankments")).count("edge_ft"), 1)
        ds = None
        self.assertEqual(len(self._merged("candidates")), 1)
        self.assertTrue(all(r["score"] is not None for r in self._merged()))   # 0.6.x scored every fill
        self.assertIn("  within 150 m of missing terrain (at_data_edge):   2", out)
        info = self._run_info()
        self.assertTrue(info["edge_m"].startswith("150 "))
        self.assertIn("this script's own test", info["data_edge"])
        self.assertIn("NOT stable", info["find_ids"])
        # --edge-m is this test's limit
        a = rfs.parser().parse_args(["--no-checksums", "--edge-m", "100"])
        rfs.merge(a, old, self.d, key, "/no/such/dem.vrt", None, "none", {}, {}, self._model(), out.append)
        got = {r["find_id"]: r["at_data_edge"] for r in self._merged()}
        self.assertEqual([got[i] for i in ids], ["yes", "no", "no"])

    def test_the_finders_own_edge_kind_decides_not_the_distance(self):
        """Finder 0.7.0 sets a fill aside itself: within 150 m of missing terrain AND its pool
        reaches it -> the kind K_EDGE. at_data_edge follows that kind and nothing else: a fill
        just as near whose pool stays clear keeps its kind and its place in the ranked lists.
        A fill of the edge kind stays in 'embankments', has no score, and is in none of the lists."""
        f = self.finder
        if rfs.edge_kind(f) is None:
            self.skipTest("this Finder has no edge kind")
        S = f.LINE_STREAM
        fills = self._three() + [(-362000.0, 2626000.0, 17.0, None, 1700.0, None, S),     # 3: the false dam: the tallest
                                 (-361000.0, 2627000.0, 6.0, None, 1700.0, None, S)]
        kinds = [f.em.K_DAM, f.em.K_DRY, f.em.K_DAM, f.em.K_EDGE, f.em.K_DAM]
        # 0: 120 ft from missing terrain, pool clear of it: an ordinary dam. 3: 128 ft, pool reaches it.
        edge_ft = [120.0, 600.0, None, 128.0, 3100.0]
        ids = self._tile("T10_W0370_N2620", fills, edge_ft=edge_ft, kinds=kinds)
        self.assertEqual(rfs.read_json(os.path.join(self.d, "tiles", "T10_W0370_N2620", "done.json"))["edge_m"],
                         [[ids[0], 36.6], [ids[1], 182.9], [ids[2], None], [ids[3], 39.0], [ids[4], 944.9]])
        for args in (["--no-checksums"], ["--no-checksums", "--edge-m", "10"], ["--no-checksums", "--no-score"]):
            out = []
            a = rfs.parser().parse_args(args)
            rfs.merge(a, f, self.d, {"k": 1}, "/no/such/dem.vrt", None, "none", {}, {}, self._model(), out.append)
            ds = ogr.Open(os.path.join(self.d, rfs.OUT_GPKG))
            names = rfs.field_names(ds.GetLayerByName("embankments"))
            self.assertEqual(names.count("edge_ft"), 1)       # the Finder's field, not added a second time
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual([n for n in names if n in [q[0] for q in f.EMB_FIELDS]], [q[0] for q in f.EMB_FIELDS])
            ds = None
            rows = {r["find_id"]: r for r in self._merged()}
            self.assertEqual(len(rows), 5)                    # every fill is still in the full layer
            self.assertEqual([(rows[i]["edge_ft"], rows[i]["at_data_edge"]) for i in ids],
                             [(120.0, "no"), (600.0, "no"), (None, "no"), (128.0, "yes"), (3100.0, "no")], args)
            keep = sorted(ids[i] for i in (0, 1, 2, 4))
            self.assertEqual(sorted(r["find_id"] for r in self._merged("candidates")), keep)
            self.assertEqual(sorted(r["find_id"] for r in self._csv(rfs.OUT_CSV)), keep)
            self.assertEqual(sorted(r["find_id"] for r in self._csv(rfs.OUT_TOP)), keep)
            self.assertEqual(self._csv(rfs.OUT_CSV)[0]["rank"], "1")
            if "--no-score" in args:                          # ranked by height: the 17 ft false dam is not first
                self.assertEqual([r["height_ft"] for r in self._csv(rfs.OUT_CSV)], ["9.0", "7.0", "6.0", "5.0"])
                self.assertTrue(all(r["score"] is None for r in rows.values()))
            else:
                self.assertIsNone(rows[ids[3]]["score"])      # as the Finder itself: not scored
                self.assertEqual(rows[ids[3]]["score_note"], rfs.EDGE_NOT_SCORED)
                self.assertTrue(all(rows[ids[i]]["score"] is not None for i in (0, 1, 2, 4)))
                scores = [float(r["score"]) for r in self._csv(rfs.OUT_CSV)]
                self.assertEqual(scores, sorted(scores, reverse=True))
            self.assertIn("  at the edge of the terrain data (at_data_edge):  1", out)
            self.assertFalse(any("of missing terrain (at_data_edge)" in ln for ln in out))
            self.assertTrue(any(ln.startswith("  {:<42}".format(f.em.K_DAM)) for ln in out))
            self.assertFalse(any(ln.startswith("  {:<42}".format(f.em.K_EDGE)) for ln in out))   # no row of the kind table
            info = self._run_info()
            self.assertEqual(info["fills_at_data_edge"], "1")
            self.assertEqual(info["candidates_ranked"], "4")
            self.assertIn(f.em.K_EDGE, info["data_edge"])
            self.assertIn("--edge-m is not used", info["data_edge"])
            self.assertNotIn("edge_m", info)
            self.assertIn("stable", info["find_ids"])
            self.assertNotIn("NOT stable", info["find_ids"])

    def test_tiles_made_with_and_without_the_edge_test_are_each_merged_their_own_way(self):
        """A tile is merged by what it holds: with the Finder's edge_ft -> the Finder's kind; without
        (a tile an older Finder made) -> this script's distance. (Until the version number of the
        Finder is raised, both kinds of tile can carry the same number.)"""
        f = self.finder
        if rfs.edge_kind(f) is None:
            self.skipTest("this Finder has no edge kind")
        S = f.LINE_STREAM
        new = self._tile("T10_W0370_N2620", self._three(), edge_ft=[30.0, 128.0, None],
                         kinds=[f.em.K_DAM, f.em.K_EDGE, f.em.K_DAM])
        old = self._tile("T10_W0360_N2620", [(-355000.0, 2623000.0, 7.0, None, 1700.0, None, S),
                                             (-354000.0, 2624000.0, 9.0, None, 1700.0, None, S)],
                         edge_m=[30.0, 190.0], finder=_old_finder(f), finder_version=f.VERSION)
        out = []
        a = rfs.parser().parse_args(["--no-checksums"])
        rfs.merge(a, f, self.d, {"k": 1}, "/no/such/dem.vrt", None, "none", {}, {}, self._model(), out.append)
        got = {r["find_id"]: (r["edge_ft"], r["at_data_edge"]) for r in self._merged()}
        self.assertEqual([got[i] for i in new], [(30.0, "no"), (128.0, "yes"), (None, "no")])
        self.assertEqual([got[i] for i in old], [(98.0, "yes"), (623.0, "no")])
        self.assertIn("  at the edge of the terrain data (at_data_edge):  2", out)
        self.assertTrue(any("1 tile(s) by the Finder's own kind, 1 tile(s) made without that test" in ln for ln in out))
        info = self._run_info()
        self.assertIn("1 tile(s) made without the Finder's edge test", info["data_edge"])
        self.assertTrue(info["edge_m"].startswith("150 "))

    def _crowd_tiles(self):
        """Two tiles. West: a cluster of 16 pond-line dams 200 m apart, with a stream-line dam and a
        pond-line fill of another kind in it, and one pond-line dam alone. East: one pond-line dam
        alone, and a dry embankment 500 m from the seam."""
        f = self.finder
        S, P = f.LINE_STREAM, f.LINE_POOL
        x0, y0 = -370000.0, 2620000.0
        cl = [(x0 + 4000.0 + 200.0 * i, y0 + 4000.0 + 200.0 * j) for i in range(4) for j in range(4)]
        west = [(x, y, 5.0 + 0.5 * n, None, 1700.0, None, P) for n, (x, y) in enumerate(cl)]
        west += [(cl[5][0] + 100.0, cl[5][1] + 100.0, 14.0, None, 1700.0, None, S),       # 16: on a stream line
                 (cl[10][0] + 100.0, cl[10][1] + 100.0, 15.0, None, 1700.0, None, P),     # 17: a road fill on a pond line
                 (x0 + 1500.0, y0 + 8500.0, 16.0, None, 1700.0, None, P)]                 # 18: alone
        kinds = [f.em.K_DAM, f.em.K_DRY] * 8 + [f.em.K_DAM, f.em.K_ROAD, f.em.K_DAM]
        w = self._tile("T10_W0370_N2620", west, kinds=kinds)
        e = self._tile("T10_W0360_N2620", [(-355000.0, 2625000.0, 17.0, None, 1700.0, None, P),
                                           (-359500.0, 2621000.0, 18.0, None, 1700.0, None, P)],
                       kinds=[f.em.K_DAM, f.em.K_DRY])
        return w, e

    def _merge(self, args, out=None):
        log = []
        a = rfs.parser().parse_args(["--no-checksums"] + args)
        rfs.merge(a, self.finder, out or self.d, {"k": 1}, "/no/such/dem.vrt", None, "none", {}, {}, self._model(),
                  log.append)
        return log

    def _bytes(self, name):
        with open(os.path.join(self.d, name), "rb") as fh:
            return fh.read()

    def test_crowded_ground_is_noted_in_every_list(self):
        w, e = self._crowd_tiles()
        log = self._merge(["--top", "5"])
        rows = {r["find_id"]: r for r in self._merged()}
        self.assertEqual(len(rows), 21)
        # the cluster: every fill has the 15 others (the farthest 849 m), 15 / 3.1416 = 4.77 per km2
        self.assertEqual([(rows[i]["near_n"], rows[i]["near_km2"], rows[i]["crowded"]) for i in w[:16]],
                         [(15, 4.7, "no")] * 16)
        self.assertEqual((rows[w[16]]["near_n"], rows[w[16]]["crowded"]), (16, "no"))    # sees the cluster, is not of it
        self.assertEqual((rows[w[17]]["near_n"], rows[w[17]]["crowded"]), (16, "no"))
        for i in (w[18], e[0], e[1]):
            self.assertEqual((rows[i]["near_n"], rows[i]["near_km2"], rows[i]["crowded"]), (0, 0.0, "no"))
        self.assertTrue(any(ln.startswith("  in crowded ground (crowded = yes): 0 of them, 0 of the first 5") for ln in log))
        # a lower limit marks the cluster: 16 of the candidates
        log = self._merge(["--top", "5", "--crowd-km2", "4.5"])
        rows = {r["find_id"]: r for r in self._merged()}
        self.assertEqual([i for i in w + e if rows[i]["crowded"] == "yes"], w[:16])
        ranked, top = self._csv(rfs.OUT_CSV), self._csv(rfs.OUT_TOP)
        self.assertEqual(len(ranked), 20)                    # the road fill is not a candidate; everything else is
        for name, got in ((rfs.OUT_CSV, ranked), (rfs.OUT_TOP, top)):
            self.assertEqual(list(got[0].keys())[-3:], ["near_n", "near_km2", "crowded"], name)   # after the others
            for r in got:
                m = rows[r["find_id"]]
                self.assertEqual((r["near_n"], r["near_km2"], r["crowded"]), (str(m["near_n"]), str(m["near_km2"]), m["crowded"]))
        self.assertEqual(list(top[0].keys())[:11], ["rank", "score", "kind", "status", "height_ft", "storage_af", "lat",
                                                    "lon", "tile", "find_id", "link"])
        cand = self._merged("candidates")
        self.assertEqual([r["find_id"] for r in cand], [r["find_id"] for r in ranked])
        self.assertEqual(sum(1 for r in cand if r["crowded"] == "yes"), 16)
        in_top = sum(1 for r in top if r["crowded"] == "yes")
        self.assertIn("  in crowded ground (crowded = yes): 16 of them, {} of the first 5".format(in_top), log)
        self.assertTrue(any("hollows in dunes and on the river bottom, not dams" in ln for ln in log))
        self.assertTrue(any("real dams stand in such ground too" in ln for ln in log))
        self.assertFalse(any("0 of 55" in ln for ln in log))
        info = self._run_info()
        self.assertEqual((info["candidates_crowded"], info["short_list_crowded"]), ("16", str(in_top)))
        self.assertTrue(info["crowd_km2"].startswith("4.5 "))
        self.assertEqual(info["crowd_fills_counted"], "19")  # the 16, the one alone and the two of the east tile
        self.assertEqual(info["script"], "run_finder_statewide.py 1.4")
        ds = ogr.Open(os.path.join(self.d, rfs.OUT_GPKG))
        for layer, lead in (("embankments", []), ("candidates", ["rank"])):
            names = rfs.field_names(ds.GetLayerByName(layer))
            self.assertEqual(names[-3:], ["near_n", "near_km2", "crowded"])
            self.assertEqual(names[:len(lead) + len(self.finder.EMB_FIELDS)], lead + [q[0] for q in self.finder.EMB_FIELDS])
        ds = None

    def test_the_note_changes_no_row_no_order_and_no_other_column(self):
        """The ranked CSV and the short list with the three new columns taken off are, byte for
        byte, the files a merge without the note writes - whatever --crowd-km2 is."""
        self._crowd_tiles()

        def without_last_three(data):
            rows = list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))
            buf = io.StringIO(newline="")
            wr = csv.writer(buf)
            for r in rows:
                wr.writerow(r[:-3])
            return buf.getvalue().encode("utf-8")

        # as script 1.1 wrote them: the same merge with the three fields not there
        keep = (rfs.EXTRA_FIELDS, rfs.TOP_COLUMNS)
        rfs.EXTRA_FIELDS = [q for q in keep[0] if q not in rfs.CROWD_FIELDS]
        rfs.TOP_COLUMNS = [c for c in keep[1] if c not in [q[0] for q in rfs.CROWD_FIELDS]]
        try:
            self._merge(["--top", "7"])
        finally:
            rfs.EXTRA_FIELDS, rfs.TOP_COLUMNS = keep
        old = (self._bytes(rfs.OUT_CSV), self._bytes(rfs.OUT_TOP))
        self.assertNotIn(b"crowded", old[0] + old[1])
        self.assertEqual(old[0].count(b"\n"), 21)             # the heading and 20 candidates
        seen = set()
        for cut in ("8", "4.5", "1", "0"):
            self._merge(["--top", "7", "--crowd-km2", cut])
            new = (self._bytes(rfs.OUT_CSV), self._bytes(rfs.OUT_TOP))
            self.assertEqual(without_last_three(new[0]), old[0], cut)
            self.assertEqual(without_last_three(new[1]), old[1], cut)
            seen.add(sum(1 for r in self._csv(rfs.OUT_CSV) if r["crowded"] == "yes"))
        self.assertEqual(seen, {0, 16})                      # the mark did change between those runs; nothing else did
        self.assertEqual(without_last_three(b"a,b,c,d\r\n1,2,3,4\r\n"), b"a\r\n1\r\n")

    def test_crowd_km2_0_switches_the_note_off(self):
        w, _e = self._crowd_tiles()
        log = self._merge(["--crowd-km2", "0"])
        rows = {r["find_id"]: r for r in self._merged()}
        self.assertEqual(set(r["crowded"] for r in rows.values()), {"no"})
        self.assertEqual((rows[w[0]]["near_n"], rows[w[0]]["near_km2"]), (15, 4.7))   # the numbers are still written
        self.assertIn("  crowded ground: not marked (--crowd-km2 0)", log)
        self.assertTrue(self._run_info()["crowd_km2"].startswith("0 (off"))
        self.assertEqual(rfs.parser().parse_args([]).crowd_km2, 8.0)

    def test_no_mark_beyond_the_state_line(self):
        """A State line through the cluster: the fills beyond it (in_state = no) are in no list and
        get no mark - crowded is blank there, also when their density is over the limit - while
        those inside it are marked as usual. near_n and near_km2 are written for every fill."""
        w, e = self._crowd_tiles()
        x0, y0 = -370000.0, 2620000.0
        state = rfs.box_geom((x0 - 90000.0, y0 - 90000.0, x0 + 4300.0, y0 + 90000.0))   # between the 2nd and 3rd column
        for cut, mark in (("3", "yes"), ("0", "no")):
            a = rfs.parser().parse_args(["--no-checksums", "--crowd-km2", cut])
            rfs.merge(a, self.finder, self.d, {"k": 1}, "/no/such/dem.vrt", state, "a made-up State", {}, {},
                      self._model(), lambda m: None)
            rows = {r["find_id"]: r for r in self._merged()}
            inside = [rows[i] for i in w[:16] if rows[i]["in_state"] == "yes"]
            beyond = [rows[i] for i in w[:16] if rows[i]["in_state"] == "no"]
            self.assertEqual((len(inside), len(beyond)), (8, 8))
            self.assertEqual(set(r["crowded"] for r in inside), {mark}, cut)
            self.assertEqual(set(r["crowded"] for r in beyond), {None}, cut)
            self.assertTrue(all(r["near_km2"] >= 3.0 and r["near_n"] == 8 for r in beyond))   # over the limit all the same
            self.assertEqual(set(r["crowded"] for r in rows.values() if r["in_state"] == "no"), {None})
            self.assertTrue(all(r["crowded"] in ("yes", "no") for r in rows.values() if r["in_state"] == "yes"))
            # the lists hold only fills in the state, so no blank there
            self.assertTrue(all(r["crowded"] in ("yes", "no") for r in self._csv(rfs.OUT_CSV)))
            self.assertEqual(int(self._run_info()["candidates_crowded"]),
                             sum(1 for r in self._csv(rfs.OUT_CSV) if r["crowded"] == "yes"))

    def test_a_run_with_no_fill_at_all(self):
        self._tile("T10_W0370_N2620", [])
        self._tile("T10_W0360_N2620", [])
        log = self._merge([])
        self.assertEqual(self._merged(), [])
        self.assertEqual(self._csv(rfs.OUT_CSV), [])
        with open(os.path.join(self.d, rfs.OUT_CSV), newline="", encoding="utf-8") as fh:
            head = next(csv.reader(fh))
        self.assertEqual(head[-3:], ["near_n", "near_km2", "crowded"])
        self.assertIn("  in crowded ground (crowded = yes): 0 of them, 0 of the first 0", log)
        info = self._run_info()
        self.assertEqual((info["fills"], info["candidates_crowded"], info["crowd_fills_counted"]), ("0", "0", "0"))

    def test_a_fill_beside_a_tile_not_yet_run_and_beyond_the_state_line(self):
        """The merge hands the note the finished tiles and the State outline: the same four pond
        fills read 0.9 per km2 with all their ground searched, and more where part of it was not."""
        f = self.finder
        P = f.LINE_POOL
        x1, ym = -360000.0, 2625000.0                         # the seam of the two tiles
        fills = [(x1 - 50.0 - 250.0 * i, ym, 6.0 + i, None, 1700.0, None, P) for i in range(4)]
        ids = self._tile("T10_W0370_N2620", fills)
        self._merge([])                                      # the east tile is not finished
        rows = {r["find_id"]: r for r in self._merged()}
        self.assertEqual(rows[ids[0]]["near_n"], 3)
        self.assertEqual(rows[ids[0]]["near_km2"], _cut1(3 / (math.pi * _segment_share(50.0))))   # 1.79, not 0.95
        self.assertEqual(rows[ids[0]]["near_km2"], 1.7)
        self.assertEqual(rows[ids[3]]["near_km2"], _cut1(3 / (math.pi * _segment_share(800.0))))
        self._tile("T10_W0360_N2620", [])                    # now it is, and it holds nothing
        self._merge([])
        rows = {r["find_id"]: r for r in self._merged()}
        self.assertEqual((rows[ids[0]]["near_n"], rows[ids[0]]["near_km2"]), (3, 0.9))
        # the State ends 50 m east of the first fill: the same answer as with the tile not run
        a = rfs.parser().parse_args(["--no-checksums"])
        state = rfs.box_geom((-470000.0, 2520000.0, x1, 2730000.0))
        rfs.merge(a, f, self.d, {"k": 1}, "/no/such/dem.vrt", state, "a made-up State", {}, {}, self._model(), lambda m: None)
        rows = {r["find_id"]: r for r in self._merged()}
        self.assertEqual((rows[ids[0]]["in_state"], rows[ids[0]]["near_n"], rows[ids[0]]["near_km2"]), ("yes", 3, 1.7))

    def test_merge_only_without_the_terrain_file(self):
        """--merge-only with the terrain drive unplugged: the settings come from the finished
        tiles, as long as they are of this Finder and of one terrain raster."""
        S = self.finder.LINE_STREAM
        a = types.SimpleNamespace(tile_km=10)
        dem = types.SimpleNamespace(path="/Volumes/Extreme SSD/ND_DEM_1m/ND_1m_26914.vrt", nx=10, ny=20,
                                    gt=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0), epsg="26914")
        key = rfs.settings_key(self.finder.VERSION, a, dem)
        with self.assertRaises(rfs.UserError):                # nothing finished: nothing to go by
            rfs.key_without_terrain(self.d, self.finder.VERSION, a)
        self._tile("T10_W0370_N2620", [(-365000.0, 2623000.0, 7.0, None, 1700.0, None, S)], key=key)
        self._tile("T10_W0360_N2620", [(-355000.0, 2623000.0, 9.0, None, 1700.0, None, S)],
                   key=rfs.settings_key("0.5.9", a, dem), finder_version="0.5.9")
        got, n = rfs.key_without_terrain(self.d, self.finder.VERSION, a)
        self.assertEqual((got, n), (key, 1))                  # the tile of the other Finder does not count
        with self.assertRaises(rfs.UserError):                # another tile size: none of these tiles
            rfs.key_without_terrain(self.d, self.finder.VERSION, types.SimpleNamespace(tile_km=5))
        dem2 = types.SimpleNamespace(path="/x/other.vrt", nx=11, ny=20, gt=dem.gt, epsg="26914")
        self._tile("T10_W0350_N2620", [(-345000.0, 2623000.0, 9.0, None, 1700.0, None, S)],
                   key=rfs.settings_key(self.finder.VERSION, a, dem2))
        with self.assertRaises(rfs.UserError) as e:           # two terrain rasters: the drive must say which
            rfs.key_without_terrain(self.d, self.finder.VERSION, a)
        self.assertIn("2 different terrain rasters", str(e.exception))


@needs_gdal
class WholeRun(unittest.TestCase):
    """main() from the command line down, on a made-up pack and made-up finished tiles (no tile is
    run: that needs real terrain and minutes)."""

    def setUp(self):
        if _plugins() is None:
            self.skipTest("DamSafety_Finder not found")
        self.finder = rfs.load_engine(_plugins())
        self.d = tempfile.mkdtemp(prefix="rfs run ")
        self.pack = os.path.join(self.d, "ND_Suite_Data", "ND_Dam_Suite_Pack")
        s = osr.SpatialReference()
        s.ImportFromEPSG(4326)
        for rel in [rfs.STREAMS[0], rfs.ROADS[0], rfs.RAILS[0]] + [k[0][0] for k in rfs.KNOWN]:
            p = os.path.join(self.pack, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            ds = ogr.GetDriverByName("GPKG").CreateDataSource(p)
            ds.CreateLayer("layer", s, ogr.wkbPoint)
            ds = None
        self.out = os.path.join(self.d, "ND Finder Statewide")
        self.base = ["--data", os.path.join(self.d, "ND_Suite_Data"), "--plugins", _plugins(), "--no-checksums"]

    def tearDown(self):
        shutil.rmtree(self.d)

    def _main(self, args):
        so, se = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(so), contextlib.redirect_stderr(se):
            rc = rfs.main(self.base + args)
        return rc, so.getvalue(), se.getvalue()

    def _dem(self):
        """1 km of flat made-up terrain near Bismarck, as a VRT in a folder with a space."""
        folder = os.path.join(self.d, "terrain drive")
        os.makedirs(folder)
        _tif(os.path.join(folder, "a.tif"), np.full((1000, 1000), 500.0), 360000.0, 5162000.0, overviews=True)
        vrt = os.path.join(folder, "ND test.vrt")
        gdal.BuildVRT(vrt, [os.path.join(folder, "a.tif")])
        return vrt

    def test_negative_outlet_drop_is_refused_before_anything_runs(self):
        rc, _so, se = self._main(["--dem", self._dem(), "--out", self.out, "--outlet-drop", "-1"])
        self.assertEqual(rc, 2)
        self.assertIn("--outlet-drop must be 0 or more", se)
        self.assertFalse(os.path.exists(os.path.join(self.out, "tiles")))

    def test_out_inside_the_data_folder_is_refused_also_under_another_spelling(self):
        vrt = self._dem()
        data = os.path.join(self.d, "ND_Suite_Data")
        for bad in (os.path.join(data, "out"), os.path.join(self.pack, "x", "y"), os.path.join(os.path.dirname(vrt), "out")):
            rc, _so, se = self._main(["--dem", vrt, "--out", bad, "--dry-run"])
            self.assertEqual(rc, 2, bad)
            self.assertIn("nothing is ever written there", se)
        # a disk that ignores case (a Mac's): the same folder under a lower-case spelling. On this
        # disk the two spellings are two folders, so os.path.samefile is given such a disk's answer.
        low = os.path.join(self.d, "nd_suite_data", "out")
        real_same = os.path.samefile

        def samefile(p, q):
            if os.path.exists(p) and os.path.exists(q):
                return real_same(p, q)
            if p.lower() == q.lower():
                return True
            raise FileNotFoundError(p)
        rfs.os.path.samefile = samefile
        try:
            rc, _so, se = self._main(["--dem", vrt, "--out", low, "--dry-run"])
            self.assertEqual(rc, 2)
            self.assertIn("nothing is ever written there", se)
            rc, _so, se = self._main(["--dem", vrt, "--out", low, "--merge-only"])
            self.assertEqual(rc, 2)
        finally:
            rfs.os.path.samefile = real_same
        self.assertFalse(os.path.exists(os.path.join(self.d, "nd_suite_data")))
        self.assertEqual(sorted(os.listdir(data)), ["ND_Dam_Suite_Pack"])

    def test_dry_run_and_list_write_nothing(self):
        vrt = self._dem()
        before = sorted(os.listdir(self.d))
        for opt in ("--dry-run", "--list"):
            rc, so, _se = self._main(["--dem", vrt, "--out", self.out, opt, "--state-outline", "none"])
            self.assertEqual(rc, 0, so)
            self.assertIn("Nothing was run and nothing was written", so)
            self.assertIn("NOT timed on this computer", so)   # no finished full tile: the test box's figure, said so
            self.assertIn("0 so far", so)
        self.assertFalse(os.path.exists(self.out))
        self.assertEqual(sorted(os.listdir(self.d)), before)
        rc, _so, se = self._main(["--dem", vrt, "--out", self.out, "--dry-run", "--crowd-km2", "-1"])
        self.assertEqual(rc, 2)
        self.assertIn("--crowd-km2", se)
        # a wrong --exclude-polygons is said at once, also in a dry run
        rc, _so, se = self._main(["--dem", vrt, "--out", self.out, "--dry-run", "--exclude-polygons", "/no/such.gpkg"])
        self.assertEqual(rc, 2)
        self.assertIn("--exclude-polygons", se)
        self.assertFalse(os.path.exists(self.out))

    def test_terrain_file_gone_is_said_and_stops_a_run_before_it_starts(self):
        vrt = self._dem()
        os.remove(os.path.join(os.path.dirname(vrt), "a.tif"))             # the VRT is there, its tile is not
        for opt in ("--dry-run", "--list"):
            rc, so, _se = self._main(["--dem", vrt, "--out", self.out, opt, "--state-outline", "none"])
            self.assertEqual(rc, 0, so)
            self.assertIn("0 with terrain (0 finished, 0 to run), ", so)
            self.assertIn("whose terrain COULD NOT BE READ", so)
            self.assertIn("a.tif", so)                        # GDAL's reason, once
        self.assertFalse(os.path.exists(self.out))
        rc, _so, se = self._main(["--dem", vrt, "--out", self.out, "--state-outline", "none"])
        self.assertEqual(rc, 2)                               # a real run: stopped before any tile is tried
        self.assertIn("can be read", se)
        self.assertFalse(os.path.exists(os.path.join(self.out, "run.lock")))
        self.assertEqual(os.listdir(os.path.join(self.out, "tiles")), [])

    def test_dry_run_uses_this_folders_own_full_tiles_also_for_a_redo(self):
        """Three finished tiles full of terrain make this computer's own figure; the quick edge tiles
        do not pull it down; and --redo, which runs them all again, still goes by what they took."""
        vrt = self._dem()
        dem = rfs.Dem(vrt)
        key = rfs.settings_key(self.finder.VERSION, types.SimpleNamespace(tile_km=5), dem)
        ids = [t.id for t in rfs.lattice(dem.box_5070, 5000.0)]
        self.assertGreaterEqual(len(ids), 1)
        seams = Seams("test_rules_across_a_seam")
        seams.finder, seams.d = self.finder, self.out
        seams._tile(ids[0], [], key=key)
        m = rfs.read_json(os.path.join(self.out, "tiles", ids[0], "done.json"))
        # the plan knows the tile by its place; its time and share are what done.json says
        times = [(400.0, 0.95), (500.0, 0.9), (600.0, 1.0), (10.0, 0.01), (12.0, 0.02), (9.0, 0.0)]
        self.assertEqual(rfs.full_tile_seconds(times), (500.0, 3))
        m.update(seconds=500.0, terrain_share=0.95, finished_epoch=1.0)
        rfs.write_json(os.path.join(self.out, "tiles", ids[0], "done.json"), m)
        args = ["--dem", vrt, "--out", self.out, "--tile-km", "5", "--state-outline", "none", "--dry-run"]
        rc, so, _se = self._main(args)
        self.assertEqual(rc, 0, so)
        self.assertIn("(1 so far)", so)                       # one full tile: still the test box's figure, and said
        self.assertIn("NOT timed on this computer", so)
        timed = {}
        plan, shares = rfs.make_plan(types.SimpleNamespace(tile_km=5), dem, self.out, key, None, None,
                                     lambda q: None, cache_ok=False, since=2.0, timed=timed)
        self.assertEqual(dict(plan)[[t for t, _s in plan if t.id == ids[0]][0]], "todo")    # --redo: to run again
        self.assertEqual(timed, {ids[0]: (500.0, 0, 0.95)})   # and what it took last time is still known
        rc, so, _se = self._main(args + ["--redo"])
        self.assertEqual(rc, 0, so)
        self.assertIn("(1 so far)", so)

    def test_merge_only_with_the_terrain_drive_unplugged(self):
        seams = Seams("test_rules_across_a_seam")
        seams.finder, seams.d = self.finder, self.out
        S = self.finder.LINE_STREAM
        a = types.SimpleNamespace(tile_km=10)
        dem = types.SimpleNamespace(path="/Volumes/Extreme SSD/ND_DEM_1m/ND_1m_26914.vrt", nx=10, ny=20,
                                    gt=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0), epsg="26914")
        gone = os.path.join(self.d, "not connected", "ND_1m_26914.vrt")
        # no finished tile: it says both things - the terrain is not there, and there is nothing to merge
        rc, _so, se = self._main(["--dem", gone, "--out", self.out, "--merge-only", "--no-score"])
        self.assertEqual(rc, 2)
        self.assertIn("terrain file was not found", se)
        self.assertIn("no finished tile", se)
        self.assertFalse(os.path.exists(self.out))            # and nothing was made
        seams._tile("T10_W0370_N2620", [(-365000.0, 2623000.0, 7.0, None, 1700.0, None, S)],
                    key=rfs.settings_key(self.finder.VERSION, a, dem))
        seams._tile("T10_W0360_N2620", [(-355000.0, 2623000.0, 9.0, None, 1700.0, None, S)],
                    key=rfs.settings_key("0.5.9", a, dem), finder_version="0.5.9")
        rc, so, se = self._main(["--dem", gone, "--out", self.out, "--merge-only", "--no-score",
                                 "--state-outline", "none"])
        self.assertEqual(rc, 0, so + se)
        self.assertIn("terrain  NOT READ", so)
        self.assertIn("Finder 0.5.9: 1 tile(s)", so)          # the other version's tile: left out, and said
        rows = seams._merged()
        self.assertEqual([r["tile"] for r in rows], ["T10_W0370_N2620"])
        self.assertTrue(os.path.isfile(os.path.join(self.out, rfs.OUT_TOP)))
        self.assertFalse(os.path.exists(os.path.join(self.out, "run.lock")))
        # without --merge-only the missing terrain stops the run, as before
        rc, _so, se = self._main(["--dem", gone, "--out", self.out])
        self.assertEqual(rc, 2)
        self.assertIn("terrain file was not found", se)
        # and a dry run needs the terrain too
        rc, _so, se = self._main(["--dem", gone, "--out", self.out, "--merge-only", "--dry-run"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
