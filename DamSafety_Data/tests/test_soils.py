"""Data 1.13.0: the USDA soils rasters of the offline pack (soils.py), every download mocked.

    python -m pytest -q DamSafety_Data/tests/test_soils.py   (from the repository root)

Needs GDAL (osgeo); skipped without it."""
import io
import json
import os
import urllib.error
import urllib.parse

import pytest

gdal = pytest.importorskip("osgeo.gdal")
np = pytest.importorskip("numpy")

from osgeo import osr  # noqa: E402

from DamSafety_Data import pack_build as PB  # noqa: E402
from DamSafety_Data import soils as SL  # noqa: E402
from DamSafety_Data.tests.test_pack_build import BBOX, _build, mocked  # noqa: E402,F401

DOWNLOAD = SL.download                       # test_pack_build's fixture puts a mock in its place
GRID = (-375945.0, 2660085.0, -375945.0 + 30 * 40, 2660085.0 + 30 * 20)
# mukey: (muaggatt group, components [(cokey, percent, group, [(top cm, class, sand, clay)])])
UNITS = {
    101: ("B", [("1", 80, "B", [(0, "Fine sandy loam", 60, 12), (20, "Clay", 20, 50)])]),
    102: ("C/D", [("2", 40, "C/D", [(0, "Loam", 40, 20)]), ("3", 45, "D", [(0, "Silty clay", 5, 45)])]),
    103: (None, [("4", 50, "A", [(0, None, None, None), (8, "Loamy fine sand", 80, 8)]),
                 ("5", 30, "B", [(0, "Loam", 40, 20)])]),      # no group; an organic layer on top
    104: (None, [("6", 100, None, [(None, None, None, None)])]),                       # water
    105: ("D", [("7", 90, "D", [(0, None, 20, 50)])]),           # percentages only -> clay
}
WANT = {101: (2, 3), 102: (7, 10), 103: (1, 2), 104: (0, 0), 105: (4, 11)}


def _mukeys(x, y):
    """The key of the cells whose centres are x, y (a pattern in the ground, not in the tile)."""
    k = 101 + (np.floor(x / 90.0) + np.floor(y / 60.0)).astype(int) % 5
    return np.where(x < GRID[0] + 60, 0, k)


class _Resp(io.BytesIO):
    pass


class Service:
    def __init__(self, tmp, clip=None):
        self.tmp, self.clip, self.wcs, self.sda, self.fail = str(tmp), clip, [], [], 0

    def __call__(self, req, timeout=None, **_kw):
        url = req.full_url
        if self.fail:
            self.fail -= 1
            raise urllib.error.HTTPError(url, 503, "busy", {}, io.BytesIO(b"busy"))
        if url == SL.WCS_SPEC:
            return _Resp(json.dumps({"gnatsgo": {"dsn": ["gnatsgo"], "vintage": ["FY2027"]}}).encode())
        if url == SL.SDA:
            q = json.loads(req.data.decode())["query"]
            self.sda.append(q)
            ids = [int(v) for v in q.split("mukey IN (")[1].split(")")[0].split(",")]
            if "muaggatt" in q:
                rows = [["mukey", "hydgrpdcd"]] + [[str(k), UNITS[k][0]] for k in ids]
            else:
                rows = [["mukey", "cokey", "comppct_r", "hydgrp", "hzdept_r", "sandtotal_r",
                         "claytotal_r", "texcl"]]
                for k in ids:
                    for co, pct, g, hz in UNITS[k][1]:
                        rows += [[str(k), co, str(pct), g, top, sa, cl, t] for top, t, sa, cl in hz]
            return _Resp(json.dumps({"Table": rows}).encode())
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.wcs.append(url)
        sub = dict((v[0], [float(n) for n in v[2:-1].split(",")]) for v in q["SUBSET"])
        x0, x1, y0, y1 = sub["x"][0], sub["x"][1], sub["y"][0], sub["y"][1]
        if self.clip:                                # the service cuts at its coverage's edge
            x1, y1 = min(x1, self.clip[0]), min(y1, self.clip[1])
        w, h = int(round((x1 - x0) / 30)), int(round((y1 - y0) / 30))
        X, Y = np.meshgrid(x0 + 15 + 30 * np.arange(w), y1 - 15 - 30 * np.arange(h))
        p = os.path.join(self.tmp, "t.tif")
        ds = gdal.GetDriverByName("GTiff").Create(p, w, h, 1, gdal.GDT_UInt32)
        ds.SetGeoTransform((x0, 30, 0, y1, 0, -30))
        s = osr.SpatialReference()
        s.ImportFromEPSG(5070)
        ds.SetProjection(s.ExportToWkt())
        ds.GetRasterBand(1).WriteArray(_mukeys(X, Y).astype(np.uint32))
        ds = None
        with open(p, "rb") as f:
            return _Resp(f.read())


@pytest.fixture
def service(tmp_path, monkeypatch):
    d = tmp_path / "svc"
    d.mkdir()
    s = Service(d)
    monkeypatch.setattr(SL.netproxy, "urlopen", s)
    monkeypatch.setattr(SL, "WAIT_S", 0.0)
    return s


@pytest.fixture
def pack(mocked, service, monkeypatch):  # noqa: F811
    """test_pack_build's mocked layers, with the real soils download on the mocked service."""
    monkeypatch.setattr(SL, "download", DOWNLOAD)
    return service


def _expect(grid, j, clip=None):
    nx, ny = int((grid[2] - grid[0]) / 30), int((grid[3] - grid[1]) / 30)
    X, Y = np.meshgrid(grid[0] + 15 + 30 * np.arange(nx), grid[3] - 15 - 30 * np.arange(ny))
    k = _mukeys(X, Y)
    if clip:
        k = np.where((X > clip[0]) | (Y > clip[1]), 0, k)
    return np.vectorize(lambda v: WANT.get(int(v), (0, 0))[j])(k)


def test_classes():
    names = {"Very fine sandy loam": 3, "Coarse sand": 1, "Loamy very fine sand": 2, "Silt": 5,
             "Silty clay loam": 8, "Muck": 0, None: 0, "": 0}
    assert {k: SL.texture_code(k) for k in names} == names
    # one point well inside each class of the USDA triangle (sand, clay)
    for (s, c), t in (((92, 4), "sand"), ((82, 6), "loamy sand"), ((65, 10), "sandy loam"),
                      ((40, 18), "loam"), ((20, 15), "silt loam"), ((60, 28), "sandy clay loam"),
                      ((32, 34), "clay loam"), ((10, 34), "silty clay loam"),
                      ((52, 42), "sandy clay"), ((6, 47), "silty clay"), ((20, 60), "clay"),
                      ((5, 5), "silt loam")):
        assert SL.TEXTURES[SL.texture_from_percent(s, c) - 1] == t, (s, c, t)
    assert SL.texture_from_percent(None, 20) == 0 and SL.texture_from_percent(90, 30) == 0
    assert [SL.hsg_code(g) for g in ("A", "b", "C/D", None, "")] == [1, 2, 7, 0, 0]
    # the codes are the ones Boann reads
    prep = open(os.path.join(os.path.dirname(PB.__file__), "..", "DamSafety_Core", "boann", "hydro",
                             "losses_prep.py"), encoding="utf-8").read()
    at = [prep.index('("{}",'.format(t)) for t in SL.TEXTURES]
    assert at == sorted(at) and "5-7 = A/D, B/D, C/D" in prep


@pytest.mark.parametrize("tile,clip", [(4000, None), (16, None),
                                       (16, (GRID[2] - 90, GRID[3] - 60))])
def test_download(tmp_path, service, monkeypatch, tile, clip):
    """The same rasters from one tile, from several, and where the service cuts a tile short."""
    monkeypatch.setattr(SL, "TILE", tile)
    monkeypatch.setattr(SL, "KEYS_PER_QUERY", 2)
    service.clip = clip
    service.fail = 1                                            # one busy answer is tried again
    out, info = SL.download(GRID, str(tmp_path / "w"))
    assert info["vintage"] == "FY2027" and info["map_units"] == 5
    for j, name in enumerate(SL.NAMES):
        ds = gdal.Open(out[name])
        assert ds.GetGeoTransform() == (GRID[0], 30.0, 0.0, GRID[3], 0.0, -30.0)
        assert ds.GetRasterBand(1).GetNoDataValue() == 0
        assert (ds.ReadAsArray() == _expect(GRID, j, clip)).all(), name
    n = len(service.wcs)
    assert n == (1 if tile == 4000 else 6)
    SL.download(GRID, str(tmp_path / "w"))
    assert len(service.wcs) == n                                 # tiles kept
    SL.download(GRID, str(tmp_path / "w"), fresh=True)
    assert len(service.wcs) == 2 * n


def test_pack_holds_soils(tmp_path, pack):
    out = tmp_path / "out"
    out.mkdir()
    only = ["ND_counties"] + list(SL.NAMES)
    r, lines = _build(out, None, only=only)
    assert not r["failed"], r["failed"]
    ok, said = PB.verify(str(out))
    assert ok and any("the same 2 raster" in ln for ln in said), said
    e = r["manifest2"]["rasters"][SL.HSG_NAME]
    assert e["file"] == "soils/SSURGO_hydrologic_group.gpkg" and e["codes"]["7"] == "C/D"
    a = gdal.Open(str(out / PB.PACK2 / "soils" / (SL.TEX_NAME + ".gpkg")))
    assert a.RasterCount and (a.GetRasterBand(1).ReadAsArray() == _expect(
        PB.nlcd_grid(BBOX), 1)).all()
    assert "SOILS" in (out / PB.PACK2 / "LAYERS.txt").read_text()
    # the suite's own lookup, in both formats
    from DamSafety_Data.damsuite import suitedata as SD
    for p in (PB.PACK1, PB.PACK2):
        assert SD.pack_file(SL.TEX_NAME, str(out / p), "rasters").endswith(SL.TEX_NAME + ".gpkg")
    n = len(pack.wcs)
    _r, lines = _build(out, None, only=only)
    assert len(pack.wcs) == n and any("already in the pack" in ln for ln in lines)


def test_failure_keeps_the_rest(tmp_path, pack, monkeypatch):
    monkeypatch.setattr(SL.netproxy, "urlopen", lambda *a, **k: (_ for _ in ()).throw(
        urllib.error.URLError("no route")))
    out = tmp_path / "out"
    out.mkdir()
    r, _ = _build(out, None, only=["ND_counties"] + list(SL.NAMES))
    assert set(r["failed"]) == set(SL.NAMES) and "no route" in r["failed"][SL.HSG_NAME]
    assert set(SL.NAMES) <= set(r["left_out"]) and "ND_counties" in r["manifest2"]["datasets"]
    assert PB.verify(str(out))[0]


def test_refresh_plan(tmp_path, pack):
    import datetime
    from DamSafety_Data import packsource as PS
    out = tmp_path / "out"
    out.mkdir()
    _build(out, None, only=["ND_counties", SL.HSG_NAME])
    today = datetime.date.today()
    for days, stale in ((60, False), (400, True)):
        src = PS.DataPackSource("p", "Pack", str(out), builder=PB,
                            now=lambda d=days: today + datetime.timedelta(days=d))
        missing, old, _why = src.plan()
        assert SL.TEX_NAME in missing and SL.HSG_NAME not in missing
        assert (SL.HSG_NAME in old) == stale
