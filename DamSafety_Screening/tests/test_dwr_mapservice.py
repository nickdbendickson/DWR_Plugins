"""County download: DWR dams and dam lines from the DWR MapService. No network.

The form is the one packengine.dwr_request already locks (qlay name, partial extent,
srid 4269, spat, mapext). A non-zip answer is a note, not a failed county download.
"""
import io
import os
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

from qgis.core import QgsProcessingContext, QgsProcessingException, QgsProcessingFeedback  # noqa: E402
import nd_dam_screening.core.offline as off  # noqa: E402
from nd_dam_screening.algorithms.download_layers import DownloadLayers  # noqa: E402
from DamSafety_Core.ui import suite_home  # noqa: E402


def _zip(member):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(member, b"not a real spatialite")
    return buf.getvalue()


class _Resp(object):
    def __init__(self, raw):
        self.raw = raw

    def read(self):
        return self.raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Server(object):
    def __init__(self, answers):
        self.calls, self.answers = [], answers

    def __call__(self, req, timeout=None):
        assert isinstance(req, urllib.request.Request)
        form = dict(urllib.parse.parse_qsl(req.data.decode()))
        self.calls.append(form)
        assert req.get_header("User-agent") == "nd-dam-offline"
        q = form.get("qlay")
        raw = self.answers.get(q, b"")
        if isinstance(raw, Exception):
            raise raw
        return _Resp(raw)


def _assert_form(form, qlay):
    assert form["qlay"] == qlay
    assert form["whichextent"] == "partial"
    assert form["srid"] == "4269"
    assert form["downloadformat"] == "spat"
    assert "+" in form["mapext"] and form["mapext"].count("+") == 3
    assert form["map"]
    for banned in ("layer", "format", "extent"):
        assert banned not in form


# box: half-width in miles, wider in longitude than latitude at this latitude
w, s, e, n = off.box_around(-100.7, 46.8, 10)
assert abs((n - s) / 2.0 - 10.0 / 69.0) < 1e-9
assert (e - w) > (n - s)
assert w < -100.7 < e and s < 46.8 < n
w2, s2, e2, n2 = off.box_around(-100.7, 46.8, 0)
assert n2 - s2 > 0 and e2 > w2

dest = tempfile.mkdtemp(prefix="dwr_ms_")
gpkg = os.path.join(dest, "county.gpkg")
server = _Server({"Dams": _zip("Dams.sqlite"), "Damsline": _zip("Damsline.sqlite")})
written = []
real_open = urllib.request.urlopen
real_write = off._sqlite_to_gpkg
urllib.request.urlopen = server
off._sqlite_to_gpkg = lambda path, table, gpkg_path, layer: written.append((table, layer)) or open(gpkg_path, "ab").close()
try:
    notes = off.add_dwr_mapservice(gpkg, (-100.85, 46.75, -100.70, 46.85), dest)
finally:
    urllib.request.urlopen = real_open
    off._sqlite_to_gpkg = real_write
assert [c["qlay"] for c in server.calls] == ["Dams", "Damsline"]
for form, qlay in zip(server.calls, ("Dams", "Damsline")):
    _assert_form(form, qlay)
assert written == [("dams", "dwr_dams"), ("damsline", "dwr_dam_lines")]
assert notes == ["dwr_dams: DWR MapService", "dwr_dam_lines: DWR MapService"]

bad = _Server({"Dams": b"<html>no</html>", "Damsline": RuntimeError("down")})
urllib.request.urlopen = bad
off._sqlite_to_gpkg = lambda *a, **k: None
try:
    notes = off.add_dwr_mapservice(gpkg, (-100.85, 46.75, -100.70, 46.85), dest)
finally:
    urllib.request.urlopen = real_open
    off._sqlite_to_gpkg = real_write
assert len(notes) == 2 and all("DWR MapService" not in n or n.startswith("dwr_") for n in notes)
assert any("no file" in n for n in notes)
assert any("down" in n for n in notes)

# Around a dam calls download_county with the box. A bad longitude is refused. No network.
calls = []
real_dl = off.download_county

def _fake_dl(gpkg_path, county="Eddy", feedback=None, bbox=None):
    calls.append((county, bbox, gpkg_path))
    return {"gpkg": gpkg_path, "servers": "servers.json", "notes": ["dwr_dams: DWR MapService"]}

off.download_county = _fake_dl
try:
    alg = DownloadLayers()
    alg.initAlgorithm()
    ctx, fb = QgsProcessingContext(), QgsProcessingFeedback()
    out = os.path.join(dest, "around.gpkg")
    res = alg.processAlgorithm(
        {"AREA": 1, "LON": "-100.7", "LAT": "46.8", "MILES": 5, "COUNTY": 0, "OUT": out}, ctx, fb)
    assert res["OUT"] == out
    assert calls[-1][0] == "around a dam"
    box = calls[-1][1]
    assert len(box) == 4 and box[0] < -100.7 < box[2] and box[1] < 46.8 < box[3]
    try:
        alg.processAlgorithm(
            {"AREA": 1, "LON": "999", "LAT": "46.8", "OUT": out}, ctx, fb)
        raise SystemExit("a longitude of 999 was accepted")
    except QgsProcessingException as exc:
        assert "longitude" in str(exc).lower()
    try:
        alg.processAlgorithm({"AREA": 1, "LON": "", "LAT": "", "OUT": out}, ctx, fb)
        raise SystemExit("a blank point was accepted")
    except QgsProcessingException:
        pass
    alg.processAlgorithm({"AREA": 0, "COUNTY": 0, "OUT": os.path.join(dest, "county2.gpkg")}, ctx, fb)
    assert calls[-1][1] is None
    assert calls[-1][0] == sorted(off.COUNTIES)[0]
finally:
    off.download_county = real_dl


class _Act(object):
    def __init__(self, text, name=""):
        self._text, self._name, self._menu = text, name, None

    def text(self):
        return self._text

    def objectName(self):
        return self._name

    def menu(self):
        return self._menu


class _Menu(object):
    def __init__(self, title):
        self._title = title
        self._actions = []

    def title(self):
        return self._title

    def actions(self):
        return list(self._actions)

    def addAction(self, action):
        self._actions.append(action)
        return action

    def removeAction(self, action):
        self._actions.remove(action)


class _Data(object):
    def title(self):
        return "Data"


data = _Act("Data")
data._menu = _Data()
home_menu = _Menu("&Dam safety")
labels = [
    "About DamSafety Core\u2026",
    "DamSafety Hazard Lite\u2026",
    "Classify\u2026",
    "Get basin data from StreamStats\u2026",
    "Run a dam\u2026",
    "Screen a county\u2026",
    "Dam suite home\u2026",
    "Start here\u2026",
    "Suite settings\u2026",
    "Shared defaults\u2026",
    "Suite setup / status\u2026",
    "Suite status dock\u2026",
]
for label in labels:
    home_menu.addAction(_Act(label))
home_menu.addAction(data)


class _PluginMenu(object):
    def findChildren(self, cls):
        return [home_menu]


class _Iface(object):
    def pluginMenu(self):
        return _PluginMenu()


suite_home.order_suite_menu(_Iface())
got = [a.text() for a in home_menu.actions()]
assert got == [
    "Start here\u2026",
    "Dam suite home\u2026",
    "Screen a county\u2026",
    "Run a dam\u2026",
    "Classify\u2026",
    "Data",
    "Get basin data from StreamStats\u2026",
    "DamSafety Hazard Lite\u2026",
    "Suite settings\u2026",
    "Shared defaults\u2026",
    "Suite setup / status\u2026",
    "Suite status dock\u2026",
    "About DamSafety Core\u2026",
], got
suite_home.order_suite_menu(object())
suite_home.schedule_menu_order(object())
print("test_dwr_mapservice ok")
