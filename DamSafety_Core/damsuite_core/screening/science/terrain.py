"""Terrain acquisition: USGS 3DEP ImageServer or a local folder of ND LiDAR DEMs.

Everything is requested/warped to EPSG:5070 (CONUS Albers, equal-area) so
cell areas are true and volumes are not distorted (Web Mercator would inflate
areas ~1.5x at ND latitudes).
"""
import os
import time
import urllib.error
import urllib.parse
import urllib.request

EXPORT_URL = ("https://elevation.nationalmap.gov/arcgis/rest/services/"
              "3DEPElevation/ImageServer/exportImage")
MAX_PX = 8000          # service maxImageWidth / maxImageHeight
TARGET_EPSG = 5070
SPLIT_MIN_PX = 1000    # a failed tile this large is asked for as four quarters
#: 0.66.0 (installer test 2026-11-30, Absaraka on a Mac): seconds to wait before each retry of a tile. The service
#: answered HTTP 502 for longer than the old three tries over about 12 s, and step 7 failed the dam. Now a busy or
#: unreachable service (5xx, 408, 429, a failed name lookup, a timeout, a dropped connection, an answer that is not a
#: TIFF) is tried 5 times over about 2.5 minutes. A request the service refuses as such (any other 4xx, as an HTTP
#: status or as the JSON error the service sends with HTTP 200) is not retried.
RETRY_WAITS = (5, 15, 45, 90)
#: The shorter waits for each quarter of a tile that failed (fetch_3dep): the whole tile already waited.
QUARTER_WAITS = (5, 15, 45)
#: Once a tile has used up its waits, the service counts as down for DOWN_S seconds: later tiles (the next dam of a
#: batch, the next water body) wait DOWN_WAITS only, so a batch with the service down is not held 2.5 minutes per
#: item. Any tile that arrives ends it.
DOWN_WAITS = (5,)
DOWN_S = 600.0
_down = {"until": 0.0}


class Cancelled(IOError):
    """The caller's cancel() said stop while a tile was waiting to be asked again."""


class Refused(IOError):
    """The service answered that the request itself is wrong: asking again gives the same answer."""


def service_down():
    """True while the 3DEP service counts as down (a tile used up its waits within the last DOWN_S seconds)."""
    return time.time() < _down["until"]


def _sleep(secs):
    time.sleep(secs)    # looked up at each call, so a test's time.sleep stand-in is used


def _wait(secs, cancel=None):
    """Wait secs seconds; with cancel, in one-second slices, raising Cancelled as soon as cancel() is true."""
    if cancel is None:
        _sleep(secs)
        return
    left = float(secs)
    while left > 0:
        if cancel():
            raise Cancelled("3DEP download cancelled")
        step = min(1.0, left)
        _sleep(step)
        left -= step
    if cancel():
        raise Cancelled("3DEP download cancelled")


def _retryable(err):
    """False for an answer that says the request itself is wrong (4xx other than 408 and 429), and for a stop."""
    if isinstance(err, (Refused, Cancelled)):
        return False
    if isinstance(err, urllib.error.HTTPError):
        return err.code >= 500 or err.code in (408, 429)
    return True


def _service_error(data):
    """IOError for a body that is not a TIFF: Refused when it is the service's JSON error with a 4xx code other
    than 408 / 429 (ArcGIS answers a bad request with HTTP 200 and {"error": {"code": 400, ...}})."""
    try:
        import json
        err = json.loads(data.decode("utf-8", "replace")).get("error") or {}
        code = int(err.get("code") or 0)
    except Exception:  # noqa: BLE001 - not JSON: a proxy page, a cut-off answer
        code, err = 0, {}
    if 400 <= code < 500 and code not in (408, 429):
        return Refused("the service refused the request (error {}: {})".format(
            code, err.get("message") or "; ".join(map(str, err.get("details") or [])) or "no message"))
    return IOError("response is not a TIFF: %r" % data[:120])


def _quarters(extent):
    """Four boxes that cover extent. Callers already accept a list of tiles."""
    xmin, ymin, xmax, ymax = extent
    mx = (xmin + xmax) / 2.0
    my = (ymin + ymax) / 2.0
    return (
        (xmin, ymin, mx, my),
        (mx, ymin, xmax, my),
        (xmin, my, mx, ymax),
        (mx, my, xmax, ymax),
    )


def tile_extents(xmin, ymin, xmax, ymax, cell, max_px=None):
    """Split an extent into tiles no larger than max_px on a side.

    The default is 1,200 pixels. A 10-mile box at 10 m is about 3,200 pixels
    and the 3DEP export timed out when that was requested as one tile.
    """
    from .solve_gate import TILE_PX
    max_px = TILE_PX if max_px is None else max_px
    step = max_px * cell
    x = xmin
    while x < xmax:
        y = ymin
        while y < ymax:
            yield (x, y, min(x + step, xmax), min(y + step, ymax))
            y += step
        x += step


def fetch_3dep_tile(extent, cell, out_path, retries=None, timeout=120, waits=None, log=None, cancel=None):
    """Download one GeoTIFF tile (float32, metres) in EPSG:5070.

    A busy or unreachable service is tried again after each of `waits` seconds (default RETRY_WAITS, or DOWN_WAITS
    while service_down()); `retries`, when given, is the number of tries in all (the old argument). `log` gets a
    line before each wait; `cancel()` true during a wait raises Cancelled."""
    xmin, ymin, xmax, ymax = extent
    w = int(round((xmax - xmin) / cell))
    h = int(round((ymax - ymin) / cell))
    if w > MAX_PX or h > MAX_PX:
        raise ValueError("tile exceeds service limit")
    params = {
        "f": "image", "format": "tiff", "pixelType": "F32",
        "bbox": f"{xmin},{ymin},{xmax},{ymax}",
        "bboxSR": TARGET_EPSG, "imageSR": TARGET_EPSG,
        "size": f"{w},{h}", "interpolation": "RSP_BilinearInterpolation",
    }
    url = EXPORT_URL + "?" + urllib.parse.urlencode(params)
    if waits is None:
        waits = DOWN_WAITS if retries is None and service_down() else RETRY_WAITS
    waits = tuple(waits)
    if retries is not None:
        waits = (waits + (waits[-1:] or (5,)) * retries)[:max(int(retries) - 1, 0)]
    last, data = None, None
    for attempt in range(len(waits) + 1):
        if cancel is not None and cancel():
            raise Cancelled("3DEP download cancelled")
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                body = r.read()
            if body[:4] not in (b"II*\x00", b"MM\x00*"):
                raise _service_error(body)
            data = body
            break
        except Exception as e:  # noqa: BLE001
            last = e
            if isinstance(e, urllib.error.HTTPError):
                e.close()            # 0.76.0: kept as `last`, it would hold the connection open (ResourceWarning)
            if attempt >= len(waits) or not _retryable(e):
                break
            if log:
                log("3DEP did not answer ({}); trying again in {} s (try {} of {})".format(
                    e, waits[attempt], attempt + 2, len(waits) + 1))
            _wait(waits[attempt], cancel)
    if data is None:
        if _retryable(last):
            _down["until"] = time.time() + DOWN_S
        elif isinstance(last, urllib.error.HTTPError):
            last = Refused("the service refused the request (HTTP {} {})".format(last.code, last.reason))
        raise (last if isinstance(last, Refused) else IOError(f"3DEP request failed: {last}"))
    _down["until"] = 0.0
    with open(out_path, "wb") as f:          # a local write error is not the service's: not asked again
        f.write(data)
    return out_path


def fetch_3dep(extent, cell, out_dir, stem, max_px=None, log=None, progress=None, cancel=None):
    """Fetch all tiles for an extent; returns list of tile paths."""
    os.makedirs(out_dir, exist_ok=True)
    tiles = list(tile_extents(*extent, cell, max_px))
    paths = []
    for i, ext in enumerate(tiles):
        if progress:
            progress(i, len(tiles))
        if log:
            log("3DEP tile {} of {} for {}".format(i + 1, len(tiles), stem))
        p = os.path.join(out_dir, f"{stem}_t{i}.tif")
        try:
            paths.append(fetch_3dep_tile(ext, cell, p, log=log, cancel=cancel))
        except (Cancelled, Refused):
            raise
        except IOError as err:
            w = int(round((ext[2] - ext[0]) / cell))
            h = int(round((ext[3] - ext[1]) / cell))
            if max(w, h) < SPLIT_MIN_PX:
                raise
            if log:
                log("3DEP tile {} failed ({}); requesting four quarters".format(i + 1, err))
            for q, qext in enumerate(_quarters(ext)):
                qp = os.path.join(out_dir, "{}_t{}q{}.tif".format(stem, i, q))
                paths.append(fetch_3dep_tile(qext, cell, qp, log=log, cancel=cancel,
                                             waits=DOWN_WAITS if service_down() else QUARTER_WAITS))
    return paths


def list_local_tiles(folder, exts=(".tif", ".tiff", ".img", ".vrt")):
    out = []
    for root, _d, files in os.walk(folder):
        out += [os.path.join(root, f) for f in files
                if f.lower().endswith(exts)]
    return sorted(out)
