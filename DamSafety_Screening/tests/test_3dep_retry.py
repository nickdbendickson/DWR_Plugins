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


base = tempfile.mkdtemp(prefix="dep_retry_")
real_open, real_sleep = urllib.request.urlopen, terrain._sleep
sleeps, logs = [], []
terrain._sleep = sleeps.append
try:
    out = os.path.join(base, "t.tif")
    ext = (0.0, 0.0, 100.0, 100.0)

    # 502 four times, then the tile: it is fetched, after the four waits, each one logged
    urllib.request.urlopen, calls = serve([http(502)] * 4 + [TIFF])
    assert terrain.fetch_3dep_tile(ext, 10.0, out, log=logs.append) == out
    assert len(calls) == 5 and sleeps == list(terrain.RETRY_WAITS), (len(calls), sleeps)
    assert sum(terrain.RETRY_WAITS) >= 120, "a busy service is tried for at least two minutes"
    assert len(logs) == 4 and "502" in logs[0] and "try 2 of 5" in logs[0], logs
    assert open(out, "rb").read() == TIFF

    # always 503: five tries, then the error names the last answer
    del sleeps[:]
    urllib.request.urlopen, calls = serve([http(503)])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, out)
        raise AssertionError("should fail")
    except IOError as e:
        assert "503" in str(e), e
    assert len(calls) == 5 and len(sleeps) == 4

    # a failed name lookup (Mac run 3: "[Errno 8] nodename nor servname provided"), a timeout, a dropped
    # connection, a 429 and a non-TIFF answer are all tried again
    del sleeps[:]
    dns = urllib.error.URLError(OSError(8, "nodename nor servname provided, or not known"))
    urllib.request.urlopen, calls = serve([dns, TimeoutError("timed out"), ConnectionResetError("reset"), http(429),
                                           b'{"error": "busy"}', TIFF])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, out)
        raise AssertionError("six bad answers is one more than the five tries")
    except IOError as e:
        assert "busy" in str(e), e
    del sleeps[:]
    urllib.request.urlopen, calls = serve([dns, TimeoutError("timed out"), http(429), b'{"error": "busy"}', TIFF])
    assert terrain.fetch_3dep_tile(ext, 10.0, out) == out and len(calls) == 5

    # a 400 says the request is wrong: no waiting, no retry
    del sleeps[:]
    urllib.request.urlopen, calls = serve([http(400), TIFF])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, out)
        raise AssertionError("should fail")
    except IOError as e:
        assert "400" in str(e), e
    assert len(calls) == 1 and not sleeps

    # the old retries= argument still counts the tries in all
    del sleeps[:]
    urllib.request.urlopen, calls = serve([http(502)])
    try:
        terrain.fetch_3dep_tile(ext, 10.0, out, retries=2)
    except IOError:
        pass
    assert len(calls) == 2 and sleeps == [terrain.RETRY_WAITS[0]], (len(calls), sleeps)

    # fetch_3dep: a large tile that still fails is asked for as quarters, each with the shorter waits
    del sleeps[:]
    cell = 1.0
    big = (0.0, 0.0, terrain.SPLIT_MIN_PX * cell, terrain.SPLIT_MIN_PX * cell)
    urllib.request.urlopen, calls = serve([http(502)] * 5 + [TIFF])
    tiles = terrain.fetch_3dep(big, cell, os.path.join(base, "q"), "s", max_px=terrain.SPLIT_MIN_PX)
    assert len(tiles) == 4 and len(calls) == 9, (len(tiles), len(calls))
    assert sleeps == list(terrain.RETRY_WAITS), sleeps
    print("OK")
finally:
    urllib.request.urlopen, terrain._sleep = real_open, real_sleep
    shutil.rmtree(base, ignore_errors=True)
