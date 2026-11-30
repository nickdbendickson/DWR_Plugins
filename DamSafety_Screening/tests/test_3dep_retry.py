"""0.66.0 (installer test 2026-11-30, Absaraka on a Mac): the 3DEP export answered HTTP 502 while step 7 grew
the dam's clip, and terrain.fetch_3dep_tile gave up after three tries over about 12 s, so the dam's flood
failed. A busy or unreachable service (5xx, 429, a failed name lookup, a timeout, an answer that is not a TIFF) is now tried 5 times over about
2.5 minutes, with the waits logged; a request the service refuses as such (other 4xx) is not retried.

    python3 DamSafety_Screening/tests/test_3dep_retry.py
"""
import io
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from nd_dam_screening.core import terrain  # noqa: E402

TIFF = b"II*\x00" + b"\x00" * 60


class Body(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http(code):
    return urllib.error.HTTPError(terrain.EXPORT_URL, code, "error {}".format(code), {}, None)


def serve(answers):
    """urlopen stand-in: each call takes the next answer (an exception is raised, bytes are the body)."""
    calls = []

    def urlopen(url, timeout=None):
        calls.append(url)
        a = answers[min(len(calls) - 1, len(answers) - 1)]
        if isinstance(a, BaseException):
            raise a
        return Body(a)
    return urlopen, calls


def fresh():
    """Each case starts with the service counted as up and no recorded waits."""
    terrain._down["until"] = 0.0
    del sleeps[:]
    del logs[:]


base = tempfile.mkdtemp(prefix="dep_retry_")
real_open, real_sleep = urllib.request.urlopen, terrain._sleep
sleeps, logs = [], []
terrain._sleep = sleeps.append
real_down = dict(terrain._down)
try:
    out = os.path.join(base, "t.tif")
    ext = (0.0, 0.0, 100.0, 100.0)

    # 502 four times, then the tile: it is fetched, after the four waits, each one logged
    fresh()
    urllib.request.urlopen, calls = serve([http(502)] * 4 + [TIFF])
    assert terrain.fetch_3dep_tile(ext, 10.0, out, log=logs.append) == out
    assert len(calls) == 5 and sleeps == list(terrain.RETRY_WAITS), (len(calls), sleeps)
    assert sum(terrain.RETRY_WAITS) >= 120, "a busy service is tried for at least two minutes"
    assert len(logs) == 4 and "502" in logs[0] and "try 2 of 5" in logs[0], logs
    assert open(out, "rb").read() == TIFF

    # always 503: five tries, then the error names the last answer
    fresh()
    urllib.request.urlopen, calls = serve([http(503)])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, out)
        raise AssertionError("should fail")
    except IOError as e:
        assert "503" in str(e), e
    assert len(calls) == 5 and len(sleeps) == 4

    # a failed name lookup (Mac run 3: "[Errno 8] nodename nor servname provided"), a timeout, a dropped
    # connection, a 429 and a non-TIFF answer are all tried again
    fresh()
    dns = urllib.error.URLError(OSError(8, "nodename nor servname provided, or not known"))
    urllib.request.urlopen, calls = serve([dns, TimeoutError("timed out"), ConnectionResetError("reset"), http(429),
                                           b'{"error": "busy"}', TIFF])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, out)
        raise AssertionError("six bad answers is one more than the five tries")
    except IOError as e:
        assert "busy" in str(e), e
    fresh()
    urllib.request.urlopen, calls = serve([dns, TimeoutError("timed out"), http(429), b'{"error": "busy"}', TIFF])
    assert terrain.fetch_3dep_tile(ext, 10.0, out) == out and len(calls) == 5

    # a 400 says the request is wrong: no waiting, no retry
    fresh()
    urllib.request.urlopen, calls = serve([http(400), TIFF])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, out)
        raise AssertionError("should fail")
    except terrain.Refused as e:
        assert "400" in str(e) and "3DEP request failed" not in str(e), e
    assert len(calls) == 1 and not sleeps and not terrain.service_down()

    # the old retries= argument still counts the tries in all
    fresh()
    urllib.request.urlopen, calls = serve([http(502)])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, out, retries=2)
    except IOError:
        pass
    assert len(calls) == 2 and sleeps == [terrain.RETRY_WAITS[0]], (len(calls), sleeps)

    # fetch_3dep: a large tile that still fails is asked for as quarters (each with DOWN_WAITS, as the whole tile
    # used up its waits)
    fresh()
    cell = 1.0
    big = (0.0, 0.0, terrain.SPLIT_MIN_PX * cell, terrain.SPLIT_MIN_PX * cell)
    urllib.request.urlopen, calls = serve([http(502)] * 5 + [TIFF])
    tiles = terrain.fetch_3dep(big, cell, os.path.join(base, "q"), "s", max_px=terrain.SPLIT_MIN_PX)
    assert len(tiles) == 4 and len(calls) == 9, (len(tiles), len(calls))
    assert sleeps == list(terrain.RETRY_WAITS), sleeps
    # a JSON error the service sends with HTTP 200 for a bad request is final; a JSON 5xx / 429 is asked again
    fresh()
    urllib.request.urlopen, calls = serve([b'{"error": {"code": 400, "message": "Invalid bbox", "details": []}}', TIFF])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, out)
        raise AssertionError("should fail")
    except terrain.Refused as e:
        assert "400" in str(e) and "Invalid bbox" in str(e), e
    assert len(calls) == 1 and not sleeps and not terrain.service_down()
    fresh()
    urllib.request.urlopen, calls = serve([b'{"error": {"code": 503, "message": "busy"}}', TIFF])
    assert terrain.fetch_3dep_tile(ext, 10.0, out) == out and len(calls) == 2

    # a local write error is not the service's: the tile is asked for once
    fresh()
    urllib.request.urlopen, calls = serve([TIFF])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, os.path.join(base, "no-such-folder", "t.tif"))
        raise AssertionError("should fail")
    except OSError:
        pass
    assert len(calls) == 1 and not sleeps

    # the service is down: the first tile uses up its waits, the next tiles (the next dam) wait 5 s once, and a
    # tile that arrives ends it
    fresh()
    urllib.request.urlopen, calls = serve([http(502)])
    for _ in range(2):
        try:
            terrain.fetch_3dep_tile(ext, 10.0, out)
        except IOError:
            pass
    assert sleeps == list(terrain.RETRY_WAITS) + list(terrain.DOWN_WAITS), sleeps
    assert len(calls) == 5 + 2 and terrain.service_down()
    urllib.request.urlopen, calls = serve([TIFF])
    assert terrain.fetch_3dep_tile(ext, 10.0, out) == out and not terrain.service_down()

    # a stop while waiting: cancel() is asked every second of the wait, and nothing else is asked for
    fresh()
    asked = []

    def cancel():
        asked.append(1)
        return len(asked) > 3
    urllib.request.urlopen, calls = serve([http(502)])
    try:
        terrain.fetch_3dep(ext, 10.0, os.path.join(base, "c"), "s", cancel=cancel)
        raise AssertionError("should be cancelled")
    except terrain.Cancelled:
        pass
    assert len(calls) == 1 and sleeps == [1.0, 1.0], (len(calls), sleeps)

    # step 7's loader passes the dam's own log to the download, so its waits show in tool 7's log
    try:
        from nd_dam_screening.algorithms import _common as cm
    except Exception as e:  # noqa: BLE001 - _common needs GDAL / numpy
        print("SKIP loader log: {}".format(e))
    else:
        fresh()
        seen = []
        real_fetch = terrain.fetch_3dep
        try:
            terrain.fetch_3dep = lambda *a, **k: (seen.append(k), (_ for _ in ()).throw(IOError("stop")))[1]
            loader = cm.TerrainLoader(None, "3dep", tmpdir=base)
            mine = []
            try:
                loader.load("D1", (0.0, 0.0), 100.0, 10.0, condition=False, log=mine.append, cancel=lambda: False)
            except IOError:
                pass
            assert seen and seen[0].get("log") == mine.append and seen[0].get("cancel")() is False, seen
        finally:
            terrain.fetch_3dep = real_fetch
    print("OK")
finally:
    urllib.request.urlopen, terrain._sleep = real_open, real_sleep
    terrain._down.update(real_down)
    shutil.rmtree(base, ignore_errors=True)


# ---- preflight's "USGS 3DEP service" check (Mac run 4: one 6 s read timeout stopped the run before it began)
from nd_dam_screening.core import preflight as pf  # noqa: E402


class Quick(pf.Env):
    def __init__(self):
        self.slept = []

    def _sleep(self, secs):
        self.slept.append(secs)


real_open = urllib.request.urlopen
try:
    seen = []

    def opener(answers):
        def urlopen(req, timeout=None):
            seen.append(timeout)
            a = answers[min(len(seen) - 1, len(answers) - 1)]
            if isinstance(a, BaseException):
                raise a
            body = Body(b"{}")
            body.status = a
            return body
        return urlopen

    # a timeout, then an answer: OK on the second try, which waited longer
    del seen[:]
    env = Quick()
    urllib.request.urlopen = opener([TimeoutError("The read operation timed out"), 200])
    ok, detail = env.url_ok(pf.THREEDEP_URL)
    assert ok and "HTTP 200" in detail and "try 2 of 3" in detail, detail
    assert seen == [6.0, 12.0] and env.slept == [2.0], (seen, env.slept)

    # never an answer: three tries, the last error and the count in the detail
    del seen[:]
    env = Quick()
    urllib.request.urlopen = opener([TimeoutError("The read operation timed out")])
    ok, detail = env.url_ok(pf.THREEDEP_URL)
    assert not ok and "timed out" in detail and "3 tries" in detail, detail
    assert seen == [6.0, 12.0, 20.0] and env.slept == [2.0, 5.0], (seen, env.slept)

    # a 502 is asked again; a 404 is final at once
    del seen[:]
    env = Quick()
    urllib.request.urlopen = opener([http(502), 200])
    ok, detail = env.url_ok(pf.THREEDEP_URL)
    assert ok and len(seen) == 2, detail
    del seen[:]
    env = Quick()
    urllib.request.urlopen = opener([http(404), 200])
    ok, detail = env.url_ok(pf.THREEDEP_URL)
    assert not ok and detail == "HTTP 404" and len(seen) == 1 and not env.slept, (detail, seen)

    # the first try answers: one call, the old wording
    del seen[:]
    env = Quick()
    urllib.request.urlopen = opener([200])
    ok, detail = env.url_ok(pf.THREEDEP_URL)
    assert ok and detail.endswith("(HTTP 200)") and len(seen) == 1 and not env.slept, detail
    # the window (GUI thread) asks twice, about 20 s at most
    try:
        from nd_dam_screening import dialog as dlg
    except Exception as e:  # noqa: BLE001
        print("SKIP window preflight budget: {}".format(e))
    else:
        assert tuple(dlg.QgisEnv.timeouts) == (6.0, 12.0) and tuple(dlg.QgisEnv.retry_waits) == (2.0,)
        assert sum(dlg.QgisEnv.timeouts) + sum(dlg.QgisEnv.retry_waits) <= 20.0
    print("OK preflight")
finally:
    urllib.request.urlopen = real_open
