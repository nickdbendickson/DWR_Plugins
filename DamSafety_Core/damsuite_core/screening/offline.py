"""Download the layers all three plugins need, and connect a package to a project.

Writes the GeoPackage with GDAL's Python bindings. connect_package adds the
vector layers and the raster servers to a plain project (pass one in, or the
module keeps a single open project). A reader(uri, name, provider) can stand
in for the opener. Nothing here loads a QGIS library.
"""
import json
import math
import os
import urllib.parse
import urllib.request

try:
    from damsuite.servers import SERVERS, VECTOR_SOURCES
except ImportError:
    from damsuite_core.screening.servers import SERVERS, VECTOR_SOURCES

try:
    from .dem_download import COUNTIES as _COUNTY_BOXES
except ImportError:
    _COUNTY_BOXES = {}

from damsuite_core.screening.counties import ND_COUNTIES as _ND_COUNTIES

# Name -> west, south, east, north. The full North Dakota list, not one county.
# dem_download.COUNTIES wins once that module is ported. Until then the table
# is the same padded outline dem_download builds.
COUNTIES = dict(_COUNTY_BOXES) or dict(_ND_COUNTIES)


def _normaliser(url):
    """damsuite.hydro3dhp.normaliser_for_url (None for a layer that is not 3DHP)."""
    try:
        try:
            from damsuite import hydro3dhp
        except ImportError:
            from damsuite_core.screening import hydro3dhp
        return hydro3dhp.normaliser_for_url(url)
    except Exception:                                            # noqa
        return None


def servers_path(gpkg):
    return os.path.splitext(gpkg)[0] + "_servers.json"


def write_servers(gpkg):
    path = servers_path(gpkg)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"servers": SERVERS, "vectors": [s["layer"] for s in VECTOR_SOURCES]},
                  handle, indent=2)
    return path


def _query_page(url, bbox, offset, page):
    west, south, east, north = bbox
    geom = {"xmin": west, "ymin": south, "xmax": east, "ymax": north,
            "spatialReference": {"wkid": 4326}}
    q = urllib.parse.urlencode({
        "where": "1=1", "geometry": json.dumps(geom), "geometryType": "esriGeometryEnvelope",
        "inSR": "4326", "spatialRel": "esriSpatialRelIntersects", "outFields": "*",
        "returnGeometry": "true", "f": "geojson",
        "resultRecordCount": str(page), "resultOffset": str(offset),
    })
    req = urllib.request.Request(url + "/query?" + q, headers={"User-Agent": "nd-dam-offline"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _query(url, bbox, feedback=None, name=""):
    """All features in the box. ArcGIS pages at 2,000 records."""
    feats = []
    offset = 0
    page = 2000
    while offset < 250000:
        fc = _query_page(url, bbox, offset, page)
        if "error" in fc:
            raise RuntimeError(fc["error"].get("message") or fc["error"])
        batch = fc.get("features") or []
        feats.extend(batch)
        if feedback is not None and (offset == 0 or len(feats) % 2000 == 0):
            feedback.pushInfo("{}: {} features".format(name, len(feats)))
        # Same stop rule as DamSafety_Screening/core/offline.py. A short page
        # ends the query even when exceededTransferLimit is true. A full page
        # is requested again even when that flag is false. County packages
        # match the plugin only while this stays as it is.
        if len(batch) < page or not fc.get("exceededTransferLimit", len(batch) == page):
            if len(batch) < page:
                break
        offset += len(batch)
        if not batch:
            break
    return feats


def _to_gpkg(geojson_path, gpkg, layer_name):
    """GDAL Python, not the ogr2ogr program."""
    from osgeo import gdal
    # No process-wide GDAL exception switch. Check the result and GDAL's last
    # error here instead.
    exists = os.path.exists(gpkg)
    options = gdal.VectorTranslateOptions(
        format="GPKG",
        layerName=layer_name,
        dstSRS="EPSG:4326",
        accessMode="append" if exists else "overwrite",
    )
    gdal.ErrorReset()
    ds = gdal.VectorTranslate(gpkg, geojson_path, options=options)
    if ds is None:
        raise RuntimeError("GDAL could not write {} to {}: {}".format(
            layer_name, gpkg, gdal.GetLastErrorMsg() or "unknown error"))
    ds = None                                     # close: flush the GeoPackage


def box_around(lon, lat, miles):
    """A lon/lat box around a point. `miles` is the half-width (5 miles reaches about 5 miles
    north, south, east and west)."""
    miles = max(float(miles), 0.1)
    dlat = miles / 69.0
    dlon = miles / (69.0 * max(0.2, math.cos(math.radians(float(lat)))))
    return (float(lon) - dlon, float(lat) - dlat, float(lon) + dlon, float(lat) + dlat)


# DWR MapService (mapservice.dwr.nd.gov). SpatiaLite keeps the full field names
# (structure_id, dam_name), which the suite folder match needs. Shapefile names are cut at 10.
DWR_MAP_LAYERS = (
    ("dwr_dams", "Dams", "dams"),
    ("dwr_dam_lines", "Damsline", "damsline"),
)

# The form packengine.dwr_request posts. Used when that module is not installed.
# mapext is the EPSG:2266 box in international feet, the same Lambert conformal
# conic DamSafety_Core/damsuite/dwrfiles.py uses for EPSG:2266.
_DWR_DOWNLOAD_URL = "https://mapservice.dwr.nd.gov/php/downloadShape.php"
_DWR_MAPFILE = "/Volumes/Data/WebServer/newswcprivate/mapfiles/swc.map"
_DWR_FULL_EXTENT = (1026879.6641881, 54774.288373765, 2999091.3458676, 1331032.7378794)
_DWR_FORMATS = {"shp": ".shp", "spat": ".sqlite"}
_GRS80_A = 6378137.0
_GRS80_INVF = 298.257222101
_ND_SOUTH = (46.0 + 11.0 / 60, 47.0 + 29.0 / 60, 45.0 + 40.0 / 60, -100.5, 600000.0)


class _LCC(object):
    """Lambert conformal conic, two standard parallels, GRS 80. x / y in metres."""

    def __init__(self, lat1, lat2, lat0, lon0, x0, y0=0.0):
        f = 1.0 / _GRS80_INVF
        self.e2 = f * (2.0 - f)
        self.e = math.sqrt(self.e2)
        self.lon0, self.x0, self.y0 = math.radians(lon0), x0, y0
        p1, p2, p0 = (math.radians(v) for v in (lat1, lat2, lat0))
        m1, m2 = self._m(p1), self._m(p2)
        t1, t2, t0 = self._t(p1), self._t(p2), self._t(p0)
        self.n = (math.log(m1) - math.log(m2)) / (math.log(t1) - math.log(t2))
        self.F = m1 / (self.n * t1 ** self.n)
        self.rho0 = _GRS80_A * self.F * t0 ** self.n

    def _m(self, phi):
        s = math.sin(phi)
        return math.cos(phi) / math.sqrt(1.0 - self.e2 * s * s)

    def _t(self, phi):
        s = math.sin(phi)
        return math.tan(math.pi / 4.0 - phi / 2.0) / ((1.0 - self.e * s) / (1.0 + self.e * s)) ** (
            self.e / 2.0)

    def forward(self, lon, lat):
        rho = _GRS80_A * self.F * self._t(math.radians(lat)) ** self.n
        th = self.n * (math.radians(lon) - self.lon0)
        return self.x0 + rho * math.sin(th), self.y0 + self.rho0 - rho * math.cos(th)


def _dwr_extent(bbox):
    if bbox is None:
        box = _DWR_FULL_EXTENT
    else:
        proj = _LCC(*_ND_SOUTH)
        unit = 0.3048
        w, s, e, n = (float(v) for v in bbox)
        pts = [proj.forward(x, y) for x in (w, e) for y in (s, n)]
        pts += [proj.forward((w + e) / 2.0, y) for y in (s, n)]
        xs = [p[0] / unit for p in pts]
        ys = [p[1] / unit for p in pts]
        box = (min(xs), min(ys), max(xs), max(ys))
    return "+".join("{:.3f}".format(v) for v in box)


def _dwr_request(qlay, bbox=None, fmt="shp"):
    """The form fields of one DWR MapService download."""
    if fmt not in _DWR_FORMATS:
        raise ValueError("DWR download format must be one of {}".format(", ".join(_DWR_FORMATS)))
    return {"whichextent": "all" if bbox is None else "partial", "srid": "4269",
            "downloadformat": fmt, "qlay": qlay, "mapext": _dwr_extent(bbox),
            "map": _DWR_MAPFILE}


def _dwr_download():
    """packengine's URL and form when that module is installed, else the copy here."""
    try:
        from damsuite.packengine import DWR_DOWNLOAD_URL, dwr_request
        return DWR_DOWNLOAD_URL, dwr_request
    except ImportError:
        return _DWR_DOWNLOAD_URL, _dwr_request


def _dwr_sqlite(qlay, bbox, dest):
    """One DWR MapService layer for `bbox` (west, south, east, north), as an extracted sqlite."""
    import zipfile
    url, request = _dwr_download()
    data = urllib.parse.urlencode(request(qlay, bbox, "spat")).encode()
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "nd-dam-offline"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        raw = resp.read()
    if not raw.startswith(b"PK"):
        raise RuntimeError("the DWR MapService sent no file for {} ({} bytes)".format(
            qlay, len(raw)))
    os.makedirs(dest, exist_ok=True)
    zpath = os.path.join(dest, qlay + ".zip")
    with open(zpath, "wb") as handle:
        handle.write(raw)
    with zipfile.ZipFile(zpath) as zf:
        name = next((n for n in zf.namelist()
                     if n.lower().endswith(".sqlite") and ".." not in n.replace("\\", "/")
                     and not n.startswith("/") and not n.startswith("\\")), None)
        if not name:
            raise RuntimeError("{} holds no SpatiaLite file".format(qlay))
        zf.extract(name, dest)
    return os.path.join(dest, name)


def _sqlite_to_gpkg(sqlite_path, table, gpkg, layer_name):
    """Copy one SpatiaLite table into the county GeoPackage. Needs GDAL."""
    from osgeo import gdal
    exists = os.path.exists(gpkg) and os.path.getsize(gpkg) > 0
    options = gdal.VectorTranslateOptions(
        format="GPKG",
        layerName=layer_name,
        layers=[table],
        dstSRS="EPSG:4326",
        accessMode="append" if exists else "overwrite",
    )
    gdal.ErrorReset()
    ds = gdal.VectorTranslate(gpkg, sqlite_path, options=options)
    if ds is None:
        raise RuntimeError("GDAL could not write {}: {}".format(
            layer_name, gdal.GetLastErrorMsg() or "unknown error"))
    ds = None


def add_dwr_mapservice(gpkg, bbox, dest, feedback=None, notes=None):
    """DWR dams and dam lines for this box, from the DWR MapService, into the county package.

    A layer that fails is noted. The other county layers are left as they are.
    """
    notes = notes if notes is not None else []
    for layer_name, qlay, table in DWR_MAP_LAYERS:
        if feedback is not None:
            feedback.pushInfo("downloading DWR {} from the DWR MapService".format(qlay))
        try:
            sqlite_path = _dwr_sqlite(qlay, bbox, os.path.join(dest, qlay))
            _sqlite_to_gpkg(sqlite_path, table, gpkg, layer_name)
            notes.append("{}: DWR MapService".format(layer_name))
            if feedback is not None:
                feedback.pushInfo("{}: written from the DWR MapService".format(layer_name))
        except Exception as exc:
            notes.append("{}: {}".format(layer_name, exc))
            if feedback is not None:
                feedback.reportError("{}: {}".format(layer_name, exc))
    return notes


def download_county(gpkg, county="Eddy", feedback=None, bbox=None):
    """Write one GeoPackage of the vector layers for a county, plus the server list."""
    if bbox is None:
        key = county
        bbox = COUNTIES.get(key)
        if bbox is None:
            for name, box in COUNTIES.items():
                if name.lower() == str(county).lower():
                    key, bbox = name, box
                    break
        if bbox is None:
            raise ValueError("no box for county {}; known: {}".format(
                county, ", ".join(sorted(COUNTIES))))
    else:
        bbox = tuple(float(v) for v in bbox)
        if len(bbox) != 4:
            raise ValueError("bbox must be west, south, east, north")
        key = county or "around a dam"
    os.makedirs(os.path.dirname(os.path.abspath(gpkg)) or ".", exist_ok=True)
    if os.path.exists(gpkg):
        os.remove(gpkg)
    notes = []
    tmp = os.path.join(os.path.dirname(os.path.abspath(gpkg)) or ".", "_layers")
    os.makedirs(tmp, exist_ok=True)
    total = max(len(VECTOR_SOURCES), 1)
    for i, src in enumerate(VECTOR_SOURCES):
        if feedback is not None:
            feedback.setProgress(int(100 * i / total))
            feedback.pushInfo("downloading {} ({}/{})".format(src["name"], i + 1, total))
        geo = os.path.join(tmp, src["layer"] + ".geojson")
        try:
            feats = _query(src["url"], bbox, feedback, src["name"])
            norm = _normaliser(src["url"])
            if norm is not None and feats:
                feats = norm(feats)         # 3DHP: the NHD-style gnis_name, ftype ... added
            if not feats:
                notes.append("{}: no features in {}".format(src["layer"], key))
                continue
            with open(geo, "w", encoding="utf-8") as handle:
                json.dump({"type": "FeatureCollection", "features": feats}, handle)
            _to_gpkg(geo, gpkg, src["layer"])
            notes.append("{}: {}".format(src["layer"], len(feats)))
            if feedback is not None:
                feedback.pushInfo("{}: {} features written".format(src["layer"], len(feats)))
        except Exception as e:
            notes.append("{}: {}".format(src["layer"], e))
            if feedback is not None:
                feedback.reportError("{}: {}".format(src["layer"], e))
    add_dwr_mapservice(gpkg, bbox, tmp, feedback, notes)
    if feedback is not None:
        feedback.setProgress(100)
    side = write_servers(gpkg)
    return {"gpkg": gpkg, "servers": side, "notes": notes, "county": key}


class LayerTreeGroup(object):
    """The layer-tree group connect_package adds to. findGroup walks nested groups."""

    def __init__(self, name):
        self._name = name
        self._layers = []
        self._groups = []

    def name(self):
        return self._name

    def addLayer(self, layer):
        self._layers.append(layer)
        return layer

    def layers(self):
        return list(self._layers)

    def addGroup(self, name):
        group = LayerTreeGroup(name)
        self._groups.append(group)
        return group

    def groups(self):
        return list(self._groups)

    def findGroup(self, name):
        for group in self._groups:
            if group.name() == name:
                return group
            found = group.findGroup(name)
            if found is not None:
                return found
        return None


class Project(object):
    """The open project connect_package fills.

    addMapLayer registers the layer. The group, not the project root, holds it
    in the tree, matching a call that passes False for the legend flag.
    """

    def __init__(self):
        self._root = LayerTreeGroup("")
        self._layers = {}

    def layerTreeRoot(self):
        return self._root

    def addMapLayer(self, layer, add_to_legend=True):
        self._layers[id(layer)] = layer
        return layer

    def mapLayers(self):
        return dict(self._layers)


class RasterLayer(object):
    """A server layer. Valid unless the caller says it is not."""

    def __init__(self, uri, name, provider, valid=True):
        self._uri = uri
        self._name = name
        self._provider = provider
        self._valid = bool(valid)

    def name(self):
        return self._name

    def source(self):
        return self._uri

    def provider(self):
        return self._provider

    def isValid(self):
        return self._valid


_PROJECT = None


def current_project():
    """The single project connect_package(gpkg) uses when no project is passed."""
    global _PROJECT
    if _PROJECT is None:
        _PROJECT = Project()
    return _PROJECT


def _ogr_layer_names(gpkg):
    """(opened, names). opened is false only when osgeo cannot be imported."""
    try:
        from osgeo import ogr
    except ImportError:
        return False, []
    try:
        dataset = ogr.Open(gpkg)
        try:
            if not dataset:
                return True, []
            return True, [dataset.GetLayer(i).GetName() for i in range(dataset.GetLayerCount())]
        finally:
            dataset = None
    except Exception:
        return True, []


def _sqlite_feature_names(gpkg):
    """Feature tables in gpkg_contents, in row order. [] when it is not a GeoPackage.

    Used only when a reader was passed and OGR is not installed, so that reader
    still receives one URI per feature layer. mode=ro does not create a file.
    """
    import sqlite3
    path = os.path.abspath(gpkg).replace("\\", "/")
    # POSIX file:///abs. A drive path needs the extra slash: file:///C:/abs.
    prefix = "file://" if path.startswith("/") else "file:///"
    uri = "{}{}?mode=ro".format(prefix, urllib.parse.quote(path, safe="/:"))
    try:
        con = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            "SELECT table_name FROM gpkg_contents "
            "WHERE lower(data_type) = 'features' ORDER BY rowid"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    return [row[0] for row in rows]


def _package_layer_names(gpkg, reader):
    """Layer names to hand to the opener. OGR when it is installed.

    A passed-in reader with no OGR reads the names from the GeoPackage's own
    contents table, then the reader opens each one.
    """
    opened, names = _ogr_layer_names(gpkg)
    if opened or reader is None:
        return names
    return _sqlite_feature_names(gpkg)


def _open_connected(reader, uri, name, provider):
    if reader is not None:
        return reader(uri, name, provider)
    if provider == "ogr":
        from damsuite_core.screening.more_layers import ogr_reader
        return ogr_reader(uri, name)
    return RasterLayer(uri, name, provider)


def connect_package(gpkg, project=None, reader=None):
    """Add the package layers and the raster servers to the open project.

    project defaults to current_project(). reader(uri, name, provider) opens
    one layer; the default is OGR for a vector layer and a valid server layer
    for xyz, wms, and arcgismapserver. An arcgismapserver layer that is not
    valid is opened again as wms, and kept only when that is valid. When a
    reader is passed and OGR is not installed, feature-layer names come from
    the GeoPackage contents table and that reader opens them.
    Returns the names that were added.
    """
    from urllib.parse import quote
    if project is None:
        project = current_project()
    added = []
    root = project.layerTreeRoot()
    group = root.findGroup("ND Dam offline") or root.addGroup("ND Dam offline")
    if os.path.isfile(gpkg):
        for name in _package_layer_names(gpkg, reader):
            uri = "{}|layername={}".format(gpkg, name)
            layer = _open_connected(reader, uri, name, "ogr")
            if layer is not None and layer.isValid():
                project.addMapLayer(layer, False)
                group.addLayer(layer)
                added.append(name)
    side = servers_path(gpkg)
    servers = SERVERS
    if os.path.isfile(side):
        with open(side, encoding="utf-8") as handle:
            servers = json.load(handle).get("servers") or SERVERS
    for s in servers:
        if s["kind"] == "xyz":
            src = "type=xyz&url={}&zmin=0&zmax=19".format(quote(s["url"], safe=":/{}"))
            layer = _open_connected(reader, src, s["name"], "wms")
        elif s["kind"] == "wms":
            src = ("contextualWMSLegend=0&crs=EPSG:3857&dpiMode=7&format=image/png"
                   "&styles=&url={}").format(quote(s["url"], safe=""))
            layer = _open_connected(reader, src, s["name"], "wms")
        else:
            src = "url={}".format(s["url"])
            layer = _open_connected(reader, src, s["name"], "arcgismapserver")
            if layer is None or not layer.isValid():
                layer = _open_connected(reader, src, s["name"], "wms")
        if layer is not None and layer.isValid():
            project.addMapLayer(layer, False)
            group.addLayer(layer)
            added.append(s["name"])
    return added
