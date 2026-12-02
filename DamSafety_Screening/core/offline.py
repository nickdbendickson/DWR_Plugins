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
        if len(batch) < page or not fc.get("exceededTransferLimit", len(batch) == page):
            if len(batch) < page:
                break
        offset += len(batch)
        if not batch:
            break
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


# ND DWR MapService (the same request the pack builder sends). qlay is the layer name.
# The county GeoPackage uses the suite folder's names (dwr_dams / dwr_dam_lines), not the
# service's "dams" table, so it does not collide with the NID "dams" layer.
DWR_MAP_LAYERS = (
    ("Dams", "dwr_dams"),
    ("Damsline", "dwr_dam_lines"),
)
# Short names tool 1's boxes default to, copied from the MapService's full names when absent.
_DWR_ALIASES = (
    ("structure_", "structure_id"),
    ("max_dam_he", "max_dam_height"),
    ("max_pool_v", "max_pool_vol"),
    ("hazard_cla", "hazard_class"),
)
_SKIP_FIELDS = {"the_geom", "geometry", "set_geometry_null", "ogc_fid"}


def _parse_spatialite(buf, i, endian):
    """One geometry at offset i of a SpatiaLite blob (class int32, then the body)."""
    import struct
    fmt = "<" if endian == 1 else ">"
    typ = struct.unpack_from(fmt + "I", buf, i)[0]
    i += 4
    if typ == 1:
        x, y = struct.unpack_from(fmt + "dd", buf, i)
        return {"type": "Point", "coordinates": [x, y]}, i + 16
    if typ == 2:
        n = struct.unpack_from(fmt + "I", buf, i)[0]
        i += 4
        pts = []
        for _n in range(n):
            x, y = struct.unpack_from(fmt + "dd", buf, i)
            pts.append([x, y])
            i += 16
        return {"type": "LineString", "coordinates": pts}, i
    if typ == 5:
        n = struct.unpack_from(fmt + "I", buf, i)[0]
        i += 4
        lines = []
        for _n in range(n):
            if i >= len(buf) or buf[i] != 0x69:
                raise ValueError("DWR dam line is not a SpatiaLite collection entity")
            i += 1
            geom, i = _parse_spatialite(buf, i, endian)
            lines.append(geom["coordinates"])
        return {"type": "MultiLineString", "coordinates": lines}, i
    raise ValueError("DWR geometry type {} is not a point or a line".format(typ))


def geom_from_spatialite(blob):
    """GeoJSON geometry of one SpatiaLite BLOB (NAD83 lon/lat from the MapService)."""
    if not blob or blob[0] != 0x00 or len(blob) < 43 or blob[38] != 0x7C or blob[-1] != 0xFE:
        raise ValueError("not a SpatiaLite geometry")
    geom, _i = _parse_spatialite(blob, 39, blob[1])
    return geom


def _dwr_form(qlay, bbox):
    """(url, form fields) of one MapService download. The pack builder owns the map path."""
    try:
        from ..damsuite.packengine import DWR_DOWNLOAD_URL, dwr_request
    except ImportError:
        from damsuite.packengine import DWR_DOWNLOAD_URL, dwr_request
    return DWR_DOWNLOAD_URL, dwr_request(qlay, bbox, "spat")


def _fetch_dwr_sqlite(qlay, bbox, dest):
    """Download one MapService layer (SpatiaLite, this bbox) and return the .sqlite path."""
    import zipfile
    url, fields = _dwr_form(qlay, bbox)
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "nd-dam-offline"})
    with urllib.request.urlopen(req, timeout=180) as r:
        raw = r.read()
    if not raw.startswith(b"PK"):
        raise RuntimeError("the ND DWR MapService sent no file for {} ({} bytes)".format(
            qlay, len(raw)))
    os.makedirs(dest, exist_ok=True)
    zp = os.path.join(dest, "DWR_{}.zip".format(qlay))
    with open(zp + ".part", "wb") as handle:
        handle.write(raw)
    os.replace(zp + ".part", zp)
    with zipfile.ZipFile(zp) as zf:
        names = [n for n in zf.namelist()
                 if n.lower().endswith(".sqlite") and ".." not in n.replace("\\", "/")]
        if not names:
            raise RuntimeError("{} holds no SpatiaLite file".format(qlay))
        member = names[0]
        target = os.path.join(dest, os.path.basename(member))
        with zf.open(member) as src, open(target + ".part", "wb") as out:
            out.write(src.read())
        os.replace(target + ".part", target)
    return target


def _dwr_features(sqlite_path):
    """GeoJSON features of the MapService SpatiaLite, with the short field names added."""
    import sqlite3
    con = sqlite3.connect("file:{}?mode=ro".format(sqlite_path), uri=True)
    try:
        try:
            table = con.execute(
                "SELECT f_table_name FROM geometry_columns LIMIT 1").fetchone()
            table = table[0] if table else None
        except sqlite3.Error:
            table = None
        if not table:
            raise RuntimeError("no geometry table in {}".format(os.path.basename(sqlite_path)))
        cols = [r[1] for r in con.execute('PRAGMA table_info("{}")'.format(table))]
        keep = [c for c in cols if c.lower() not in _SKIP_FIELDS]
        geom_col = "the_geom" if "the_geom" in cols else None
        if geom_col is None:
            raise RuntimeError("{} has no the_geom column".format(table))
        quoted = ", ".join('"{}"'.format(c) for c in keep + [geom_col])
        rows = con.execute('SELECT {} FROM "{}"'.format(quoted, table)).fetchall()
    finally:
        con.close()
    feats = []
    for row in rows:
        props = {}
        for name, value in zip(keep, row[:-1]):
            if isinstance(value, bytes):
                continue
            props[name] = value
        lower = {k.lower(): k for k in props}
        for short, full in _DWR_ALIASES:
            if short not in lower and full in lower:
                props[short] = props[lower[full]]
        blob = row[-1]
        if not blob:
            continue
        geom = geom_from_spatialite(blob)
        feats.append({"type": "Feature", "geometry": geom, "properties": props})
    return feats


def _append_dwr(gpkg, bbox, tmp, feedback, notes):
    """Dams and dam lines for this county, from the ND DWR MapService, into the GeoPackage."""
    for qlay, layer_name in DWR_MAP_LAYERS:
        if feedback is not None:
            feedback.pushInfo("downloading ND DWR {} (ND DWR MapService)".format(qlay))
        try:
            path = _fetch_dwr_sqlite(qlay, bbox, tmp)
            feats = _dwr_features(path)
            if not feats:
                notes.append("{}: no features in this county".format(layer_name))
                continue
            geo = os.path.join(tmp, layer_name + ".geojson")
            with open(geo, "w", encoding="utf-8") as handle:
                json.dump({"type": "FeatureCollection", "features": feats}, handle)
            _to_gpkg(geo, gpkg, layer_name)
            notes.append("{}: {}".format(layer_name, len(feats)))
            if feedback is not None:
                feedback.pushInfo("{}: {} features written".format(layer_name, len(feats)))
        except Exception as e:
            notes.append("{}: {}".format(layer_name, e))
            if feedback is not None:
                feedback.reportError("{}: {}".format(layer_name, e))


def download_county(gpkg, county="Eddy", feedback=None):
    """Write one GeoPackage of the vector layers for a county, plus the server list.

    NID, streams, water, roads, rail and structures come from their ArcGIS services.
    ND DWR dams and dam lines come from the ND DWR MapService (qlay Dams and Damsline).
    """
    key = county
    bbox = COUNTIES.get(key)
    if bbox is None:
        for name, box in COUNTIES.items():
            if name.lower() == str(county).lower():
                key, bbox = name, box
                break
    if bbox is None:
        raise ValueError("no box for county {}; known: {}".format(county, ", ".join(sorted(COUNTIES))))
    os.makedirs(os.path.dirname(os.path.abspath(gpkg)) or ".", exist_ok=True)
    if os.path.exists(gpkg):
        os.remove(gpkg)
    notes = []
    tmp = os.path.join(os.path.dirname(os.path.abspath(gpkg)) or ".", "_layers")
    os.makedirs(tmp, exist_ok=True)
    total = max(len(VECTOR_SOURCES) + len(DWR_MAP_LAYERS), 1)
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
    if feedback is not None:
        feedback.setProgress(int(100 * len(VECTOR_SOURCES) / total))
    _append_dwr(gpkg, bbox, tmp, feedback, notes)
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
