"""A busy Overpass (HTTP 502 and the same family) is the signal to use Geofabrik.

A parse error is not that: a truncated answer reads "char 50242", and those digits are no status.

    python -m pytest -q DamSafety_Data/tests/test_overpass_fallback.py
"""
from DamSafety_Data import build_nd_pack as BP
from DamSafety_Data import constants as C
from DamSafety_Data.pack_build import _overpass_gave_up

# The causes packengine.http_json puts in parentheses when every try failed: a truncated body
# (json.loads raises ValueError) and a service that is down.
PARSE = "Expecting ',' delimiter: line 1 column 50243 (char 50242)"
BUSY = "HTTP Error 503: Service Unavailable"


def _failed(cause, http_code=None):
    """The BuildError packengine.http_json raises after the last try (packengine ~584): the data
    set, the URL and the cause, plus the HTTP status when the cause carried one."""
    e = BP.BuildError("Overpass: {} ({})".format(C.OVERPASS_URL, cause))
    e.http_code = http_code
    return e


def _areas_failed(cause):
    """packengine.fetch_osm fails the data set on the first tile error: "{} of {} areas failed"."""
    return BP.BuildError("1 of 4 areas failed: {}".format(_failed(cause)))


def test_busy_overpass_switches_to_geofabrik():
    assert _overpass_gave_up(RuntimeError("HTTP 502 Bad Gateway"))
    assert _overpass_gave_up(RuntimeError("timed out"))
    assert not _overpass_gave_up(RuntimeError("no space left on device"))


def test_parse_error_is_not_a_busy_service():
    """The digits of "column 50243 (char 50242)" are not a status, so a truncated answer does not
    start the ~200 MB Geofabrik download - bare or inside the areas-failed wrapper."""
    assert not _overpass_gave_up(_failed(PARSE))
    assert not _overpass_gave_up(_areas_failed(PARSE))


def test_busy_counts_wrapped_and_from_the_status_it_carries():
    """A real 503 is still a busy service: as the message, through the wrapper, and from the
    status the exception carries when its text does not spell it out."""
    assert _overpass_gave_up(_failed(BUSY, http_code=503))
    assert _overpass_gave_up(_areas_failed(BUSY))
    assert _overpass_gave_up(_failed("service error: slow down", http_code=503))
    assert _overpass_gave_up(BP.ServiceBusy(503, "service error: slow down"))
