"""A busy Overpass (HTTP 502 and the same family) is the signal to use Geofabrik."""
from DamSafety_Data.pack_build import _overpass_gave_up


def test_busy_overpass_switches_to_geofabrik():
    assert _overpass_gave_up(RuntimeError("HTTP 502 Bad Gateway"))
    assert _overpass_gave_up(RuntimeError("timed out"))
    assert not _overpass_gave_up(RuntimeError("no space left on device"))
