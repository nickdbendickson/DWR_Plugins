"""dem_refill.fetch_3dep: the 3DEP hole-refill must be requested in the model grid's working
CRS (not a hard-coded EPSG:5070, which fetched the wrong ground off-5070 and so silently did
nothing), and the download must go through damsuite.netproxy (QGIS's proxy / SSL), not raw
urllib (which bypasses the proxy and fails silently behind one).

Runnable standalone (no scipy / GDAL needed):
    python3 nd_breach_runner/tests/test_dem_refill_crs_proxy.py
or as part of the suite through the registry.
"""
import io
import os
import sys
import tempfile
import urllib.error
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))          # the checkout root (holds nd_breach_runner)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from nd_breach_runner.core import dem_refill            # noqa: E402
from nd_breach_runner.damsuite import netproxy          # noqa: E402
from nd_breach_runner.tests.registry import test as register, need_osgeo, Skip  # noqa: E402

# A minimal but valid little-endian TIFF signature padded past the 1,000-byte floor fetch_3dep
# uses to reject an empty answer.
FAKE_TIFF = b"II*\x00" + b"\x00" * 2000


class _FakeResp(object):
    def __init__(self, data):
        self._data = data

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _capture_fetch(crs, bounds=(100.0, 200.0, 1100.0, 1200.0), cell=10.0, data=FAKE_TIFF):
    """Call fetch_3dep with netproxy.urlopen stubbed; return (requested query dict, out_path)."""
    seen = {}

    def fake_urlopen(req, timeout=60, settings=None):
        seen["url"] = req.full_url if hasattr(req, "full_url") else str(req)
        seen["timeout"] = timeout
        seen["req"] = req
        return _FakeResp(data)

    real = netproxy.urlopen
    netproxy.urlopen = fake_urlopen
    d = tempfile.mkdtemp()
    out = os.path.join(d, "refill.tif")
    try:
        dem_refill.fetch_3dep(bounds, cell, out, crs=crs)
    finally:
        netproxy.urlopen = real
    assert "url" in seen, "fetch_3dep did not go through damsuite.netproxy.urlopen"
    q = urllib.parse.parse_qs(urllib.parse.urlparse(seen["url"]).query)
    return seen, q, out


@register
def refill_requests_the_grids_working_crs_not_hardcoded_5070():
    # a North Dakota metric CRS (UTM 14N); before the fix bboxSR/imageSR were nailed to 5070
    seen, q, out = _capture_fetch(26914)
    assert q["bboxSR"] == ["26914"], q.get("bboxSR")
    assert q["imageSR"] == ["26914"], q.get("imageSR")
    # the bbox is sent verbatim (it is already in that CRS)
    assert q["bbox"] == ["100.0,200.0,1100.0,1200.0"], q.get("bbox")
    assert os.path.isfile(out) and os.path.getsize(out) >= 1000


@register
def refill_accepts_epsg_string_and_defaults_to_5070():
    _seen, q, _out = _capture_fetch("EPSG:26915")
    assert q["bboxSR"] == ["26915"] and q["imageSR"] == ["26915"], q
    # no CRS given -> the documented 5070 fall-back (so existing 5070 callers are unchanged)
    _seen, q2, _o2 = _capture_fetch(None)
    assert q2["bboxSR"] == ["5070"] and q2["imageSR"] == ["5070"], q2
    assert dem_refill._sr("epsg:2266") == 2266 and dem_refill._sr(3857) == 3857


@register
def refill_download_is_routed_through_the_qgis_proxy_layer():
    # netproxy.urlopen must be the transport (raw urllib.request.urlretrieve bypasses QGIS's
    # proxy). The stub records the call; a Request with a User-Agent is what reaches it.
    seen, _q, _out = _capture_fetch(26914)
    req = seen["req"]
    assert isinstance(req, dem_refill.urllib.request.Request), type(req)
    assert req.get_header("User-agent"), "no User-Agent header on the refill request"
    assert seen["url"].startswith(dem_refill.EXPORT_URL)


@register
def refill_rejects_a_non_tiff_answer():
    # an ArcGIS error comes back as JSON with HTTP 200; it must not be written as a "tile"
    try:
        _capture_fetch(26914, data=b'{"error":{"code":400}}' + b" " * 2000)
        raise AssertionError("a non-TIFF answer should raise")
    except IOError as e:
        assert "GeoTIFF" in str(e), str(e)


# A little-endian BigTIFF leader (one of the four TIFF_MAGIC signatures), padded past the floor.
FAKE_BIGTIFF = b"II+\x00" + b"\x00" * 2000


def _run_fetch(data=FAKE_TIFF, urlopen=None, crs=26914,
               bounds=(100.0, 200.0, 1100.0, 1200.0), cell=10.0):
    """fetch_3dep with netproxy.urlopen stubbed and dem_refill.time.sleep neutralised so retries
    are instant. Returns (out_path, calls, error): error is whatever fetch_3dep raised, or None.
    `urlopen`, when given, is called as urlopen(call_number, data) and returns a _FakeResp (or
    raises) so a flaky transport can be simulated; otherwise every call returns _FakeResp(data)."""
    calls = {"n": 0}

    def fake_urlopen(req, timeout=60, settings=None):
        calls["n"] += 1
        if urlopen is not None:
            return urlopen(calls["n"], data)
        return _FakeResp(data)

    real = netproxy.urlopen
    real_sleep = dem_refill.time.sleep
    netproxy.urlopen = fake_urlopen
    dem_refill.time.sleep = lambda *a, **k: None       # retries fire with no real delay
    d = tempfile.mkdtemp()
    out = os.path.join(d, "refill.tif")
    error = None
    try:
        dem_refill.fetch_3dep(bounds, cell, out, crs=crs)
    except Exception as e:                               # noqa: BLE001 - the test inspects it
        error = e
    finally:
        netproxy.urlopen = real
        dem_refill.time.sleep = real_sleep
    return out, calls["n"], error


@register
def refill_empty_body_raises_and_writes_no_file():
    out, _n, err = _run_fetch(data=b"")
    assert isinstance(err, IOError), repr(err)
    assert not os.path.exists(out), "an empty answer left a file at out_path"


@register
def refill_short_tiff_body_raises_short_and_writes_no_file():
    # a real TIFF leader but under the 1000-byte floor: a truncated tile, not a usable one
    out, _n, err = _run_fetch(data=b"II*\x00" + b"\x00" * 100)
    assert isinstance(err, IOError), repr(err)
    assert "short" in str(err), str(err)
    assert not os.path.exists(out), "a short answer left a file at out_path"


@register
def refill_html_body_raises_geotiff_and_writes_no_file():
    out, _n, err = _run_fetch(data=b"<!DOCTYPE html><html><body>error</body></html>" + b" " * 2000)
    assert isinstance(err, IOError), repr(err)
    assert "GeoTIFF" in str(err), str(err)
    assert not os.path.exists(out), "an HTML answer left a file at out_path"


@register
def refill_bigtiff_body_over_floor_succeeds():
    out, _n, err = _run_fetch(data=FAKE_BIGTIFF)
    assert err is None, repr(err)
    assert os.path.isfile(out) and os.path.getsize(out) >= 1000, out


@register
def refill_retries_transport_errors_then_succeeds():
    # URLError on the first (RETRIES - 1) calls, then a valid tile: the loop retries transport
    # failures and the call count lands on exactly RETRIES.
    def flaky(n, _data):
        if n <= dem_refill.RETRIES - 1:
            raise urllib.error.URLError("transient")
        return _FakeResp(FAKE_TIFF)

    out, calls, err = _run_fetch(urlopen=flaky)
    assert err is None, repr(err)
    assert os.path.isfile(out) and os.path.getsize(out) >= 1000, out
    assert calls == dem_refill.RETRIES, "expected {} calls, got {}".format(dem_refill.RETRIES, calls)


@register
def refill_asks_3dep_to_mark_cells_without_ground():
    # 3.20.14: without noData, 3DEP writes 0 m where it has no ground, and 0 m was filled in
    _seen, q, _out = _capture_fetch(26916)
    assert q.get("noData") == [str(dem_refill.NODATA_OUT)], q.get("noData")


def _tif(path, arr, nodata=None):
    from osgeo import gdal, osr
    import numpy as np
    gdal.UseExceptions()
    a = np.asarray(arr, dtype="float32")
    ds = gdal.GetDriverByName("GTiff").Create(path, a.shape[1], a.shape[0], 1, gdal.GDT_Float32)
    ds.SetGeoTransform((700000.0, 30.0, 0.0, 4840000.0, 0.0, -30.0))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(26916)
    ds.SetProjection(srs.ExportToWkt())
    b = ds.GetRasterBand(1)
    if nodata is not None:
        b.SetNoDataValue(nodata)
    b.WriteArray(a)
    ds = None
    return path


@register
def refill_tile_without_ground_is_refused():
    # Edenville-Sanford 2020 storm runs: a box asked in the wrong CRS came back all 0 m, became a
    # 5 km2 pit in the model, and its rim stopped the domain from growing past the Midland gauge
    need_osgeo()
    import numpy as np
    d = tempfile.mkdtemp()
    for name, arr, nd in (("zeros", np.zeros((4, 5)), None),
                          ("nodata_tagged", np.full((4, 5), -9999.0), -9999.0),
                          ("nodata_untagged", np.full((4, 5), -9999.0), None),
                          ("flat", np.full((4, 5), 191.87), None)):
        path = _tif(os.path.join(d, name + ".tif"), arr, nd)
        try:
            dem_refill.check_tile(path)
        except IOError as e:
            assert "ground" in str(e), (name, e)
        else:
            raise AssertionError("{} tile was accepted".format(name))
    ok = np.array([[190.0, 191.5, 193.0], [189.0, -9999.0, 192.0]])
    dem_refill.check_tile(_tif(os.path.join(d, "ok.tif"), ok, -9999.0))    # ground, with a hole


def _must_refuse(path, *words):
    """check_tile must raise IOError whose message contains every word in `words`."""
    try:
        dem_refill.check_tile(path)
    except IOError as e:
        text = str(e)
        for w in words:
            assert w in text, (path, w, text)
        return text
    raise AssertionError("tile was accepted: {}".format(path))


@register
def refill_flat_valid_cells_are_refused_even_with_nodata():
    # #789: the flat-value guard used to require good.all(), so a 0 m (or any one-value) tile with
    # even one no-data / invalid cell was accepted and fill_grid could patch holes at that value.
    # Fully valid tiles and fully invalid tiles stay refused; varied ground stays accepted.
    need_osgeo()
    import numpy as np
    d = tempfile.mkdtemp()
    nd = -9999.0
    flat0 = np.zeros((4, 5), dtype="float32")
    _must_refuse(_tif(os.path.join(d, "flat0.tif"), flat0, None), "flat", "ground")
    collar = flat0.copy()
    collar[0, 0] = nd
    _must_refuse(_tif(os.path.join(d, "flat0_collar.tif"), collar, nd), "flat", "ground")
    nan_collar = flat0.astype("float32")
    nan_collar[-1, -1] = np.nan
    _must_refuse(_tif(os.path.join(d, "flat0_nan.tif"), nan_collar, None), "flat", "ground")
    flat_nd = np.full((4, 5), 191.87, dtype="float32")
    _must_refuse(_tif(os.path.join(d, "flat.tif"), flat_nd, None), "flat", "ground")
    collar_nd = flat_nd.copy()
    collar_nd[:, 0] = nd
    _must_refuse(_tif(os.path.join(d, "flat_collar.tif"), collar_nd, nd), "flat", "ground")
    _must_refuse(_tif(os.path.join(d, "all_nodata.tif"), np.full((4, 5), nd), nd), "no ground")
    _must_refuse(_tif(os.path.join(d, "all_nodata_untagged.tif"), np.full((4, 5), nd), None),
                 "no ground")
    _must_refuse(_tif(os.path.join(d, "all_nan.tif"), np.full((4, 5), np.nan), None), "no ground")
    varied = np.array([[190.0, 191.5, 193.0], [189.0, 192.0, 194.5]], dtype="float32")
    dem_refill.check_tile(_tif(os.path.join(d, "varied.tif"), varied, None))
    varied_hole = varied.copy()
    varied_hole[1, 1] = nd
    dem_refill.check_tile(_tif(os.path.join(d, "varied_hole.tif"), varied_hole, nd))


def _run():
    tests = [refill_requests_the_grids_working_crs_not_hardcoded_5070,
             refill_accepts_epsg_string_and_defaults_to_5070,
             refill_download_is_routed_through_the_qgis_proxy_layer,
             refill_rejects_a_non_tiff_answer,
             refill_empty_body_raises_and_writes_no_file,
             refill_short_tiff_body_raises_short_and_writes_no_file,
             refill_html_body_raises_geotiff_and_writes_no_file,
             refill_bigtiff_body_over_floor_succeeds,
             refill_retries_transport_errors_then_succeeds,
             refill_asks_3dep_to_mark_cells_without_ground,
             refill_tile_without_ground_is_refused,
             refill_flat_valid_cells_are_refused_even_with_nodata]
    failed = 0
    for fn in tests:
        try:
            fn()
            print("ok    ", fn.__name__)
        except Skip as e:
            print("skip  ", fn.__name__, "->", e)
        except Exception as e:                           # noqa: BLE001
            failed += 1
            print("FAIL  ", fn.__name__, "->", repr(e))
    print("\n{} tests, {} failed".format(len(tests), failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_run())
