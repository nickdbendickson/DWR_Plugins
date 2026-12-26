"""The evaluation cache re-samples after a sampling-stage fix that ships without a plugin
version bump (adversarial review of #790 / #791).

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Hazard/tests/test_eval_key_version.py

'Re-use the last evaluation' (the default) serves the road / rail stretch records of the last
run - in memory (_EVAL_CACHE) or from QA/_evaluation_cache.bin - whenever evaluation_key(cfg)
and the plugin version are unchanged. The #790 / #791 fixes change what those records mean
(velocity fill, Max_Vel_fps None, where nodata_dry_review lands) without a version bump, so
the key's schema version (pipeline.EVAL_KEY_VERSION) carries the invalidation: it is part of
the key, it is at least 3, and a cache written under the old key is refused.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import QgsApplication  # noqa: E402
_app = QgsApplication.instance() or QgsApplication([], False)
_app.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/home/box/miniforge3/envs/qgis334"), True)
_app.initQgis()

from DamSafety_Hazard import pipeline as PL  # noqa: E402
from DamSafety_Hazard import evalcache as EC  # noqa: E402
from DamSafety_Hazard.constants import PLUGIN_VERSION  # noqa: E402


def _cfg(out):
    c = dict(PL.DEFAULTS)
    c.update({"output_folder": out, "dam_folder": out, "scenarios": [], "point_sources": []})
    return c


def _clean_env():
    saved = {k: os.environ.get(k) for k in PL.EVAL_ENV_VARS}
    for k in PL.EVAL_ENV_VARS:
        os.environ.pop(k, None)
    return saved


def _restore_env(saved):
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def test_schema_version_is_part_of_the_key_and_past_the_0_filled_velocity_era():
    """Version 2 keyed the evaluations whose stretches read a NoData velocity as 0 ft/s and
    flagged every stretch of a line for one dry-review hole; 3 is the first that does not."""
    assert PL.EVAL_KEY_VERSION >= 3, PL.EVAL_KEY_VERSION
    out = tempfile.mkdtemp()
    saved = _clean_env()
    orig = PL.EVAL_KEY_VERSION
    try:
        k_now = PL.evaluation_key(_cfg(out))
        assert k_now == PL.evaluation_key(_cfg(out))          # deterministic
        PL.EVAL_KEY_VERSION = 2
        k_old = PL.evaluation_key(_cfg(out))
        assert k_old != k_now, "the schema version is not part of the evaluation key"
    finally:
        PL.EVAL_KEY_VERSION = orig
        _restore_env(saved)


def test_a_cache_saved_under_the_old_key_is_refused_with_the_same_plugin_version():
    """The on-disk cache of a 2.28.0 run (schema 2) must not be served to the fixed 2.28.0:
    the plugin version gate passes, the key gate must not."""
    out = tempfile.mkdtemp()
    saved = _clean_env()
    orig = PL.EVAL_KEY_VERSION
    try:
        PL.EVAL_KEY_VERSION = 2
        k_old = PL.evaluation_key(_cfg(out))
        PL.EVAL_KEY_VERSION = orig
        k_now = PL.evaluation_key(_cfg(out))
        state = {"sources": [], "results": {"breach": {"roads": [{"max_vel": 0.0}]}}}
        path, size = EC.save(out, k_old, state, "2026-12-19 10:00", PLUGIN_VERSION)
        assert path and os.path.isfile(path), (path, size)
        # the same key and plugin version: served (the cache itself works)
        st, when, why = EC.load(out, k_old, PLUGIN_VERSION)
        assert st is not None and why is None, why
        assert st["results"]["breach"]["roads"][0]["max_vel"] == 0.0
        # the fixed plugin's key: refused, with the reason the run log prints
        st, when, why = EC.load(out, k_now, PLUGIN_VERSION)
        assert st is None and when is None, (st, when)
        assert why and "changed since" in why, why
    finally:
        PL.EVAL_KEY_VERSION = orig
        _restore_env(saved)


def test_the_parts_literal_is_not_hard_coded():
    """The key must read the constant, not a literal, or the next bump misses it."""
    import inspect
    src = inspect.getsource(PL.evaluation_key)
    assert '"version": EVAL_KEY_VERSION' in src, src[:400]
    assert '"version": 2' not in src and '"version": 3' not in src


def _outlines(path, xs):
    """A FEMA_Structures.gpkg with a 10 m square building at each x."""
    from osgeo import ogr, osr
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(5070)
    if os.path.exists(path):
        os.remove(path)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(path)
    lyr = ds.CreateLayer("FEMA_Structures", srs, ogr.wkbPolygon)
    for x in xs:
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetGeometry(ogr.CreateGeometryFromWkt(
            "POLYGON(({0} 0,{1} 0,{1} 10,{0} 10,{0} 0))".format(x, x + 10)))
        lyr.CreateFeature(f)
    lyr = ds = None


def test_the_outline_file_auto_resolves_to_is_part_of_the_key():
    """2.30.0: with osm_layer "auto" (Processing, batch) the FEMA_Structures file the run finds
    was not signed: a building the engineer drew into it was left out of a re-run."""
    out = tempfile.mkdtemp()
    path = os.path.join(out, "FEMA_Structures.gpkg")
    saved = _clean_env()
    try:
        cfg = _cfg(out)
        assert cfg["osm_layer"] == "auto"
        keys = [PL.evaluation_key(cfg)]                       # no outline file
        assert PL.evaluation_key(cfg) == keys[0]
        for xs in ((0.0,), (0.0, 50.0), (0.0, 60.0)):         # added, drawn, moved
            _outlines(path, xs)
            keys.append(PL.evaluation_key(cfg))
            assert PL.evaluation_key(cfg) == keys[-1]         # deterministic
        assert len(set(keys)) == 4, keys
        os.remove(path)
        assert PL.evaluation_key(cfg) == keys[0]              # its absence
    finally:
        _restore_env(saved)


def test_opening_the_outline_file_does_not_change_the_key():
    """QGIS can switch a GeoPackage's journal mode when it opens one, which rewrites the file's
    header: other bytes, the same buildings, so the same key."""
    import hashlib
    import sqlite3
    out = tempfile.mkdtemp()
    path = os.path.join(out, "FEMA_Structures.gpkg")
    saved = _clean_env()

    def digest():
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()

    try:
        cfg = _cfg(out)
        _outlines(path, (0.0, 50.0))
        key, before = PL.evaluation_key(cfg), digest()
        for mode in ("WAL", "DELETE", "WAL"):
            con = sqlite3.connect(path)
            con.execute("PRAGMA journal_mode={}".format(mode)).fetchall()
            con.close()
            assert digest() != before, "the journal switch did not rewrite the file"
            assert PL.evaluation_key(cfg) == key, mode
        # one corner moved inside the same bounding box is another building
        from osgeo import ogr
        ds = ogr.Open(path, 1)
        lyr = ds.GetLayer(0)
        f = lyr.GetNextFeature()
        f.SetGeometry(ogr.CreateGeometryFromWkt("POLYGON((0 0,10 0,10 10,5 9,0 10,0 0))"))
        lyr.SetFeature(f)
        f = lyr = ds = None
        assert PL.evaluation_key(cfg) != key
    finally:
        _restore_env(saved)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print("ok", t.__name__)
    print("{} tests passed".format(len(tests)))


if __name__ == "__main__":
    try:
        main()
    finally:
        _app.exitQgis()
