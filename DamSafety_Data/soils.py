"""1.13.0: the USDA soils of the offline pack - hydrologic soil group and surface texture as two
30 m rasters on the land cover's grid (EPSG:5070).

    SSURGO_hydrologic_group   1-4 = A, B, C, D;  5-7 = A/D, B/D, C/D;  0 = none (water, no survey)
    SSURGO_soil_texture       1-11 = the USDA classes of TEXTURES;     0 = none

The codes are those `boann losses` reads (boann/hydro/losses_prep.py), so a storm on the model
grid can take its curve numbers or Green-Ampt values from them (Runner, storm losses).

Two downloads, both public and without a login:

1. SoilWeb's web coverage service (UC Davis and USDA-NRCS): the map unit key of every 30 m cell of
   gNATSGO, which is SSURGO where a detailed survey exists and the coarser STATSGO2 / raster
   surveys in its gaps.
2. USDA Soil Data Access: for those keys, the map unit's dominant-condition hydrologic group
   (muaggatt.hydgrpdcd) and its major components' groups and horizon textures.

One value per map unit: the group is the dominant condition, else the group with the most of the
map unit's area; the texture is that of the largest major component that has one, in its uppermost
mineral horizon starting above 30 cm (an organic layer has no USDA texture, so the next one down is
taken), from the texture class, else from the sand and clay percentages.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .damsuite import netproxy

HSG_NAME = "SSURGO_hydrologic_group"
TEX_NAME = "SSURGO_soil_texture"
NAMES = (HSG_NAME, TEX_NAME)
GROUP = "soils"
LABELS = {
    HSG_NAME: "USDA hydrologic soil group, 30 m (1-4 = A, B, C, D; 5-7 = A/D, B/D, C/D)",
    TEX_NAME: "USDA surface soil texture, 30 m (1 sand ... 11 clay)"}
WCS_SPEC = "https://casoilresource.lawr.ucdavis.edu/wcs/mukey-grids.json"
WCS = "https://casoilresource.lawr.ucdavis.edu/cgi-bin/mapserv"
WCS_DB = "gnatsgo"
SDA = "https://sdmdataaccess.sc.egov.usda.gov/Tabular/post.rest"
SOURCE = ("USDA-NRCS gNATSGO map units (SSURGO, with STATSGO2 in its gaps) from the SoilWeb web "
          "coverage service, attributes from Soil Data Access")
CELL = 30.0
TILE = 4000                      # pixels per side of one request (the service allows 5000)
KEYS_PER_QUERY = 1000
TOP_CM = 30
TIMEOUT_S = 180
TRIES = 3
WAIT_S = 5.0

HSG_CODES = {"A": 1, "B": 2, "C": 3, "D": 4, "A/D": 5, "B/D": 6, "C/D": 7}
TEXTURES = ("sand", "loamy sand", "sandy loam", "loam", "silt loam", "sandy clay loam",
            "clay loam", "silty clay loam", "sandy clay", "silty clay", "clay")
CODES = {HSG_NAME: {str(v): k for k, v in HSG_CODES.items()},
         TEX_NAME: {str(k): t for k, t in enumerate(TEXTURES, start=1)}}


class SoilsError(Exception):
    pass


# ------------------------------------------------------------------ classes --
def hsg_code(text):
    return HSG_CODES.get(str(text or "").strip().upper(), 0)


def texture_code(texcl):
    """1-11 for a USDA texture class name, its sand sizes folded in ("Fine sandy loam" ->
    sandy loam, "Loamy very fine sand" -> loamy sand); silt is taken as silt loam, the nearest
    class with Green-Ampt values. 0 for no class."""
    words = [w for w in str(texcl or "").lower().split() if w not in ("coarse", "fine", "very")]
    name = " ".join(words)
    if name == "silt":
        name = "silt loam"
    return TEXTURES.index(name) + 1 if name in TEXTURES else 0


def texture_from_percent(sand, clay):
    """1-11 from sand and clay percentages (the USDA texture triangle, Soil Survey Manual)."""
    try:
        s, c = float(sand), float(clay)
    except (TypeError, ValueError):
        return 0
    si = 100.0 - s - c
    if s < 0 or c < 0 or si < -1.0:
        return 0
    if si + 1.5 * c < 15:
        t = "sand"
    elif si + 2 * c < 30:
        t = "loamy sand"
    elif (7 <= c < 20 and s > 52) or (c < 7 and si < 50):
        t = "sandy loam"
    elif 7 <= c < 27 and 28 <= si < 50 and s <= 52:
        t = "loam"
    elif c < 27 and si >= 50:
        t = "silt loam"                      # silt (si >= 80, c < 12) with it
    elif 20 <= c < 35 and si < 28 and s > 45:
        t = "sandy clay loam"
    elif 27 <= c < 40 and 20 < s <= 45:
        t = "clay loam"
    elif 27 <= c < 40 and s <= 20:
        t = "silty clay loam"
    elif c >= 35 and s > 45:
        t = "sandy clay"
    elif c >= 40 and si >= 40:
        t = "silty clay"
    else:
        t = "clay"
    return TEXTURES.index(t) + 1


# --------------------------------------------------------------- Soil Data Access --
def _open(req, what, cancel):
    """The body of a request; TRIES times on a network error or a server's 5xx / 429."""
    for k in range(TRIES):
        if cancel():
            raise _cancelled()
        try:
            with netproxy.urlopen(req, timeout=TIMEOUT_S) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if (e.code < 500 and e.code != 429) or k == TRIES - 1:
                try:
                    note = " ".join(e.read(300).decode("utf-8", "replace").split())
                except Exception:                                # noqa: BLE001
                    note = ""
                raise SoilsError("{}: HTTP {} {}".format(what, e.code, note).strip())
        except OSError as e:                                     # URLError, a timeout, a reset
            if k == TRIES - 1:
                raise SoilsError("{}: {}".format(what, e))
        time.sleep(WAIT_S * (k + 1))


def _cancelled():
    from . import build_nd_pack as BP
    return BP.BuildCancelled("cancelled")


def _agent():
    from . import build_nd_pack as BP
    return BP._ua()


def sda(query, cancel=lambda: False):
    """The rows of a Soil Data Access query, as dicts by lower-case column name."""
    body = json.dumps({"query": query, "format": "JSON+COLUMNNAME"}).encode("utf-8")
    req = urllib.request.Request(SDA, data=body, headers={
        "Content-Type": "application/json", "User-Agent": _agent()})
    raw = _open(req, "USDA Soil Data Access", cancel)
    try:
        t = (json.loads(raw.decode("utf-8")) or {}).get("Table") or []
    except (ValueError, AttributeError):
        raise SoilsError("USDA Soil Data Access: not a table ({!r})".format(raw[:80]))
    if not t:
        return []
    cols = [str(c).lower() for c in t[0]]
    return [dict(zip(cols, r)) for r in t[1:]]


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def classify(agg, comp):
    """{mukey: (group code, texture code)} from the rows of the two queries."""
    out = {int(r["mukey"]): [hsg_code(r.get("hydgrpdcd")), 0] for r in agg}
    units = {}
    for r in comp:
        c = units.setdefault(int(r["mukey"]), {}).setdefault(str(r["cokey"]), {
            "pct": _num(r.get("comppct_r")), "hsg": hsg_code(r.get("hydgrp")), "hz": []})
        t = texture_code(r.get("texcl")) or texture_from_percent(r.get("sandtotal_r"),
                                                                 r.get("claytotal_r"))
        if t:
            c["hz"].append((_num(r.get("hzdept_r")), t))
    for mu, comps in units.items():
        e = out.setdefault(mu, [0, 0])
        order = sorted(comps.items(), key=lambda kv: (-kv[1]["pct"], kv[0]))
        if not e[0]:
            tot = {}
            for _k, c in order:
                if c["hsg"]:
                    tot[c["hsg"]] = tot.get(c["hsg"], 0.0) + c["pct"]
            if tot:
                e[0] = max(sorted(tot), key=lambda g: tot[g])
        for _k, c in order:
            if c["hz"]:
                e[1] = min(c["hz"])[1]
                break
    return {k: tuple(v) for k, v in out.items()}


def attributes(mukeys, log=lambda m: None, cancel=lambda: False):
    """{mukey: (group code, texture code)} from Soil Data Access."""
    keys = sorted(set(int(k) for k in mukeys))
    out = {}
    n = max(1, (len(keys) + KEYS_PER_QUERY - 1) // KEYS_PER_QUERY)
    for i in range(0, len(keys), KEYS_PER_QUERY):
        ids = ",".join(str(k) for k in keys[i:i + KEYS_PER_QUERY])
        agg = sda("SELECT mukey, hydgrpdcd FROM muaggatt WHERE mukey IN ({})".format(ids), cancel)
        comp = sda(
            "SELECT c.mukey, c.cokey, c.comppct_r, c.hydgrp, h.hzdept_r, h.sandtotal_r, "
            "h.claytotal_r, t.texcl FROM component AS c "
            "LEFT JOIN chorizon AS h ON h.cokey = c.cokey AND h.hzdept_r < {} "
            "LEFT JOIN chtexturegrp AS g ON g.chkey = h.chkey AND g.rvindicator = 'Yes' "
            "LEFT JOIN chtexture AS t ON t.chtgkey = g.chtgkey "
            "WHERE c.majcompflag = 'Yes' AND c.mukey IN ({})".format(TOP_CM, ids), cancel)
        out.update(classify(agg, comp))
        log("  soil attributes {}/{}".format(i // KEYS_PER_QUERY + 1, n))
    return out


# ------------------------------------------------------------- map unit grid --
def coverage(cancel=lambda: False):
    """(coverage id, vintage) of the CONUS gNATSGO grid, from the service's own list."""
    req = urllib.request.Request(WCS_SPEC, headers={"User-Agent": _agent()})
    raw = _open(req, "SoilWeb", cancel)

    def one(v):
        return v[0] if isinstance(v, list) and v else v
    try:
        e = json.loads(raw.decode("utf-8"))[WCS_DB]
        return str(one(e["dsn"])), str(one(e.get("vintage")) or "")
    except (ValueError, KeyError, TypeError):
        raise SoilsError("SoilWeb: its list of soil grids has no {}".format(WCS_DB))


def tile_url(cov, box):
    q = [("map", "mukey-wcs"), ("SERVICE", "WCS"), ("VERSION", "2.0.1"),
         ("REQUEST", "GetCoverage"), ("COVERAGEID", cov), ("FORMAT", "image/tiff"),
         ("GEOTIFF:COMPRESSION", "DEFLATE"), ("SUBSETTINGCRS", "EPSG:5070"),
         ("SUBSET", "x({:.0f},{:.0f})".format(box[0], box[2])),
         ("SUBSET", "y({:.0f},{:.0f})".format(box[1], box[3])),
         ("RESOLUTION", "x(30)"), ("RESOLUTION", "y(30)")]
    return WCS + "?" + urllib.parse.urlencode(q, safe=":(),/")


def _fetch_tile(cov, box, fn, cancel):
    raw = _open(urllib.request.Request(tile_url(cov, box), headers={"User-Agent": _agent()}),
                "SoilWeb", cancel)
    if raw[:4] not in (b"II*\x00", b"MM\x00*", b"II+\x00"):
        raise SoilsError("SoilWeb: not a GeoTIFF ({} bytes: {!r})".format(len(raw), raw[:120]))
    with open(fn + ".part", "wb") as f:
        f.write(raw)
    os.replace(fn + ".part", fn)


def read_tile(fn, box):
    """The map unit keys of `box` (int64, 0 = none). The service cuts a request that leaves its
    coverage, so the answer is put where its own georeference says."""
    import numpy as np
    from osgeo import gdal
    ds = gdal.Open(fn)
    if ds is None:
        raise SoilsError("SoilWeb: an unreadable tile ({})".format(os.path.basename(fn)))
    gt = ds.GetGeoTransform()
    if abs(gt[1] - CELL) > 0.05 or abs(gt[5] + CELL) > 0.05:
        raise SoilsError("SoilWeb: a tile with {:g} x {:g} m cells, not 30 m".format(gt[1], -gt[5]))
    a = ds.GetRasterBand(1).ReadAsArray()
    ds = None
    a = np.where(np.isfinite(a) & (a > 0) & (a < 2147483647), a, 0).astype(np.int64)
    w, h = int(round((box[2] - box[0]) / CELL)), int(round((box[3] - box[1]) / CELL))
    c0, r0 = int(round((gt[0] - box[0]) / CELL)), int(round((box[3] - gt[3]) / CELL))
    out = np.zeros((h, w), np.int64)
    r1, r2, c1, c2 = max(r0, 0), min(r0 + a.shape[0], h), max(c0, 0), min(c0 + a.shape[1], w)
    if r2 > r1 and c2 > c1:
        out[r1:r2, c1:c2] = a[r1 - r0:r2 - r0, c1 - c0:c2 - c0]
    return out


# ------------------------------------------------------------------ download --
def tiles(grid):
    x0, y0, x1, y1 = grid
    step = TILE * CELL
    nx, ny = int(-(-(x1 - x0) // step)), int(-(-(y1 - y0) // step))
    return [(x0 + i * step, y0 + j * step, min(x0 + (i + 1) * step, x1),
             min(y0 + (j + 1) * step, y1)) for i in range(nx) for j in range(ny)]


def download(grid, dest, log=lambda m: None, cancel=lambda: False, fresh=False):
    """The two rasters for grid (x0, y0, x1, y1 in EPSG:5070, on the 30 m grid), as GeoTIFFs in
    dest: ({name: tif}, info). Tiles already in dest are kept (a stopped build goes on); fresh:
    download them again."""
    import numpy as np
    from osgeo import gdal, osr
    os.makedirs(dest, exist_ok=True)
    if fresh:
        for f in os.listdir(dest):
            if f.startswith("mukey_"):
                os.remove(os.path.join(dest, f))
    boxes = tiles(grid)
    cov, vintage = coverage(cancel)
    files, keys = [], set()
    for k, box in enumerate(boxes):
        if cancel():
            raise _cancelled()
        fn = os.path.join(dest, "mukey_{}_{:.0f}_{:.0f}_{:.0f}_{:.0f}.tif".format(
            vintage or "x", *box).replace("/", "-"))
        if not os.path.isfile(fn):
            _fetch_tile(cov, box, fn, cancel)
        try:
            keys.update(int(v) for v in np.unique(read_tile(fn, box)) if v)
        except SoilsError:
            os.remove(fn)                    # not kept for the next try
            raise
        files.append(fn)
        log("  soil map units, tile {}/{}".format(k + 1, len(boxes)))
    if not keys:
        raise SoilsError("SoilWeb: no soil map units in this area")
    attr = attributes(keys, log, cancel)
    order = np.array([0] + sorted(keys), np.int64)
    lut = np.array([(0, 0)] + [attr.get(int(k), (0, 0)) for k in order[1:]], np.uint8)
    if not lut.any(axis=0).all():
        raise SoilsError("USDA Soil Data Access gave no soil group or no texture for this area")
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(5070)
    nx, ny = int(round((grid[2] - grid[0]) / CELL)), int(round((grid[3] - grid[1]) / CELL))
    out, dss = {}, []
    for name in NAMES:
        p = out[name] = os.path.join(dest, name + ".tif")
        ds = gdal.GetDriverByName("GTiff").Create(p, nx, ny, 1, gdal.GDT_Byte,
                                                  ["COMPRESS=DEFLATE", "TILED=YES"])
        if ds is None:
            raise SoilsError("could not write " + p)
        ds.SetGeoTransform((grid[0], CELL, 0.0, grid[3], 0.0, -CELL))
        ds.SetProjection(srs.ExportToWkt())
        ds.GetRasterBand(1).SetNoDataValue(0)
        dss.append(ds)
    for fn, box in zip(files, boxes):
        if cancel():
            raise _cancelled()
        idx = np.searchsorted(order, read_tile(fn, box))
        c, r = int(round((box[0] - grid[0]) / CELL)), int(round((grid[3] - box[3]) / CELL))
        for j, ds in enumerate(dss):
            ds.GetRasterBand(1).WriteArray(lut[idx, j], c, r)
    for ds in dss:
        ds.FlushCache()
    ds = None
    del dss
    return out, {"url": WCS, "source": SOURCE, "attributes_url": SDA, "vintage": vintage,
                 "map_units": len(keys)}
