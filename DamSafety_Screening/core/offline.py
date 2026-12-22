"""Download the layers all three plugins need, and connect a package in QGIS.

Writes the GeoPackage with GDAL's Python bindings. QGIS on macOS has those
bindings and does not put ogr2ogr on PATH.
"""
import json
import os
import urllib.parse
import urllib.request

try:
    from ..damsuite.servers import SERVERS, VECTOR_SOURCES
except ImportError:
    from damsuite.servers import SERVERS, VECTOR_SOURCES

try:
    from .dem_download import COUNTIES as _COUNTY_BOXES
except ImportError:
    _COUNTY_BOXES = {}

# Name -> west, south, east, north. The full North Dakota list, not one county.
COUNTIES = dict(_COUNTY_BOXES) or {
    "Eddy": (-99.25, 47.50, -98.45, 47.95),
}


def _normaliser(url):
    """damsuite.hydro3dhp.normaliser_for_url (None for a layer that is not 3DHP)."""
    try:
        try:
            from ..damsuite import hydro3dhp
        except ImportError:
            from damsuite import hydro3dhp
        return hydro3dhp.normaliser_for_url(url)
    except Exception:                                            # noqa
        return None


def servers_path(gpkg):
    return os.path.splitext(gpkg)[0] + "_servers.json"


def write_servers(gpkg):
    path = servers_path(gpkg)
    json.dump({"servers": SERVERS, "vectors": [s["layer"] for s in VECTOR_SOURCES]},
              open(path, "w", encoding="utf-8"), indent=2)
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


QUERY_PAGE = 2000             # rows asked for per request (ArcGIS's usual maxRecordCount)
QUERY_CEILING = 250000        # rows per layer after which the download stops and warns


def _exceeded_transfer_limit(fc):
    """The service's 'there are more rows' flag, or None when the answer has none. f=geojson
    answers carry it under "properties" (classic f=json at the top level)."""
    for holder in (fc, fc.get("properties") or {}):
        if isinstance(holder, dict) and "exceededTransferLimit" in holder:
            return bool(holder["exceededTransferLimit"])
    return None


def _query(url, bbox, feedback=None, name="", page=QUERY_PAGE, ceiling=QUERY_CEILING):
    """All features in the box, page by page.

    Paging goes on while the service flags more rows (exceededTransferLimit) or sent a full
    page (an answer without the flag), and the offset advances by the rows actually received:
    a service whose maxRecordCount is below `page` answers a flagged SHORT page, and stopping
    at the first short page (or advancing by `page`) silently truncated the layer. Stops, with
    a warning, when `ceiling` rows have been read (a box that large is not one county).
    """
    feats = []
    offset = 0
    pages = 0
    while True:
        fc = _query_page(url, bbox, offset, page)
        if "error" in fc:
            raise RuntimeError(fc["error"].get("message") or fc["error"])
        batch = fc.get("features") or []
        feats.extend(batch)
        pages += 1
        if not batch:
            break
        flagged = _exceeded_transfer_limit(fc)
        more = flagged if flagged is not None else len(batch) >= page
        if not more:
            break
        offset += len(batch)
        if offset >= ceiling:
            msg = ("{}: stopped at {} features ({} pages) - the service reports more; the "
                   "layer is incomplete, download a smaller area".format(name, len(feats), pages))
            if feedback is not None and hasattr(feedback, "pushWarning"):
                feedback.pushWarning(msg)
            elif feedback is not None:
                feedback.pushInfo("WARNING " + msg)
            break
    if feedback is not None:
        feedback.pushInfo("{}: {} features in {} page(s)".format(name, len(feats), pages))
    return feats


def _to_gpkg(geojson_path, gpkg, layer_name):
    """GDAL Python, not the ogr2ogr program. QGIS always has the bindings."""
    from osgeo import gdal
    # No process-wide GDAL exception switch (it would change GDAL for QGIS and
    # every other plugin). Check the result and GDAL's last error here instead.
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
    import math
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


def _dwr_sqlite(qlay, bbox, dest):
    """One DWR MapService layer for `bbox` (west, south, east, north), as an extracted sqlite."""
    import urllib.parse
    import urllib.request
    import zipfile
    try:
        from ..damsuite.packengine import DWR_DOWNLOAD_URL, dwr_request
    except ImportError:
        from damsuite.packengine import DWR_DOWNLOAD_URL, dwr_request
    data = urllib.parse.urlencode(dwr_request(qlay, bbox, "spat")).encode()
    req = urllib.request.Request(DWR_DOWNLOAD_URL, data=data,
                                 headers={"User-Agent": "nd-dam-offline"})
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
    """Copy one SpatiaLite table into the county GeoPackage. Needs GDAL (QGIS has it)."""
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
    for i, (layer_name, qlay, table) in enumerate(DWR_MAP_LAYERS):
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


def connect_package(gpkg):
    """Add the package layers and the raster servers to the open QGIS project."""
    from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer
    from urllib.parse import quote
    project = QgsProject.instance()
    added = []
    root = project.layerTreeRoot()
    group = root.findGroup("ND Dam offline") or root.addGroup("ND Dam offline")
    if os.path.isfile(gpkg):
        try:
            from osgeo import ogr
            ds = ogr.Open(gpkg)
            names = [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())] if ds else []
        except Exception:
            names = []
        for name in names:
            layer = QgsVectorLayer("{}|layername={}".format(gpkg, name), name, "ogr")
            if layer.isValid():
                project.addMapLayer(layer, False)
                group.addLayer(layer)
                added.append(name)
    side = servers_path(gpkg)
    servers = SERVERS
    if os.path.isfile(side):
        servers = json.load(open(side, encoding="utf-8")).get("servers") or SERVERS
    for s in servers:
        if s["kind"] == "xyz":
            src = "type=xyz&url={}&zmin=0&zmax=19".format(quote(s["url"], safe=":/{}"))
            layer = QgsRasterLayer(src, s["name"], "wms")
        elif s["kind"] == "wms":
            src = "contextualWMSLegend=0&crs=EPSG:3857&dpiMode=7&format=image/png&styles=&url={}".format(
                quote(s["url"], safe=""))
            layer = QgsRasterLayer(src, s["name"], "wms")
        else:
            src = "url={}".format(s["url"])
            layer = QgsRasterLayer(src, s["name"], "arcgismapserver")
            if not layer.isValid():
                layer = QgsRasterLayer(src, s["name"], "wms")
        if layer.isValid():
            project.addMapLayer(layer, False)
            group.addLayer(layer)
            added.append(s["name"])
    return added
