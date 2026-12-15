"""Work-folder paths and GeoPackage read/write. No QGIS.

File names are ``STEP_OUTPUTS`` in ``DamSafety_Core/damsuite/layout.py``
(pinned as ``screening/science/layout.py``), the table the Screening window
copies into ``core/workflow.py``. A QGIS project can open these files.

Geometries are OGR geometries. The calls the four algorithms make on a
QgsGeometry (transform, distance, area, centroid, polyline, WKB) are made
here on OGR. ``more_layers._parse_uri`` and ``_select_layer`` choose the
layer inside a GeoPackage, the same URI grammar as a Processing source.
"""
import os

from damsuite_core.screening.more_layers import _parse_uri, _select_layer
from damsuite_core.screening.science.layout import STEP_OUTPUTS

ALBERS = 5070
WGS84 = 4326


class Point(object):
    """x/y pair with the distance call the prepare match uses on a QgsPoint."""

    def __init__(self, x, y):
        self._x = float(x)
        self._y = float(y)

    def x(self):
        return self._x

    def y(self):
        return self._y

    def distance(self, other):
        return ((self._x - other.x()) ** 2 + (self._y - other.y()) ** 2) ** 0.5


class _Field(object):
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class FieldList(object):
    """names(), and iteration of objects with name(), as QgsFields does."""

    def __init__(self, names):
        self._names = list(names)

    def names(self):
        return list(self._names)

    def __iter__(self):
        for name in self._names:
            yield _Field(name)


class Geometry(object):
    """The QgsGeometry operations the four algorithms use, on an OGR geometry."""

    def __init__(self, geom):
        self._g = geom

    def clone(self):
        if self._g is None:
            return Geometry(None)
        return Geometry(self._g.Clone())

    def isNull(self):
        return self._g is None

    def isEmpty(self):
        return self._g is None or bool(self._g.IsEmpty())

    def _flat(self):
        from osgeo import ogr
        return ogr.GT_Flatten(self._g.GetGeometryType())

    def kind(self):
        if self._g is None:
            return None
        from osgeo import ogr
        flat = self._flat()
        if flat in (ogr.wkbPoint, ogr.wkbMultiPoint):
            return "point"
        if flat in (ogr.wkbLineString, ogr.wkbMultiLineString):
            return "line"
        if flat in (ogr.wkbPolygon, ogr.wkbMultiPolygon):
            return "polygon"
        return None

    def isMultipart(self):
        if self._g is None:
            return False
        from osgeo import ogr
        return self._flat() in (ogr.wkbMultiPoint, ogr.wkbMultiLineString, ogr.wkbMultiPolygon)

    def transform(self, ct):
        """Reproject in place. ct None leaves the geometry where it is."""
        if ct is None or self._g is None:
            return
        if self._g.Transform(ct) != 0:
            raise RuntimeError("coordinate transform failed")

    def centroid(self):
        if self._g is None:
            return Geometry(None)
        return Geometry(self._g.Centroid())

    def asPoint(self):
        return Point(self._g.GetX(), self._g.GetY())

    def distance(self, other):
        from osgeo import ogr
        if isinstance(other, Geometry):
            other_g = other._g
        elif isinstance(other, Point):
            other_g = ogr.CreateGeometryFromWkt(
                "POINT ({} {})".format(other.x(), other.y()))
        else:
            other_g = other
        return float(self._g.Distance(other_g))

    def area(self):
        return float(self._g.GetArea())

    def asWkb(self):
        return self._g.ExportToWkb()

    def envelope(self):
        return self._g.GetEnvelope()

    def _point_list(self, geom):
        return [Point(geom.GetX(i), geom.GetY(i)) for i in range(geom.GetPointCount())]

    def asPolyline(self):
        return self._point_list(self._g)

    def asMultiPolyline(self):
        if not self.isMultipart():
            return [self.asPolyline()]
        out = []
        for i in range(self._g.GetGeometryCount()):
            out.append(self._point_list(self._g.GetGeometryRef(i)))
        return out

    def point_coords(self):
        """[(x, y)] of a point or multipoint. geom_parts for points."""
        if self.isMultipart():
            coords = []
            for i in range(self._g.GetGeometryCount()):
                part = self._g.GetGeometryRef(i)
                coords.append((part.GetX(), part.GetY()))
            return coords
        return [(self._g.GetX(), self._g.GetY())]

    def exterior_rings(self):
        """Exterior rings of a polygon or multipolygon, interior rings left out.

        DamSafety_Screening/algorithms/_common.py geom_parts, lines 534-537.
        """
        from osgeo import ogr
        flat = self._flat()
        if flat == ogr.wkbPolygon:
            polys = [self._g]
        elif flat == ogr.wkbMultiPolygon:
            polys = [self._g.GetGeometryRef(i) for i in range(self._g.GetGeometryCount())]
        else:
            return []
        rings = []
        for poly in polys:
            if poly is None or poly.GetGeometryCount() < 1:
                continue
            ring = poly.GetGeometryRef(0)
            pts = [(ring.GetX(i), ring.GetY(i)) for i in range(ring.GetPointCount())]
            if len(pts) >= 3:
                rings.append(pts)
        return rings

    @staticmethod
    def point(x, y):
        from osgeo import ogr
        return Geometry(ogr.CreateGeometryFromWkt("POINT ({} {})".format(float(x), float(y))))

    @staticmethod
    def line(coords):
        from osgeo import ogr
        text = ", ".join("{} {}".format(float(x), float(y)) for x, y in coords)
        return Geometry(ogr.CreateGeometryFromWkt("LINESTRING ({})".format(text)))


class Feature(object):
    """One vector feature. geometry() is a clone, so transforming it leaves the feature."""

    def __init__(self, names, values, geom, fid, field_defs):
        self._names = list(names)
        self._values = dict(values)
        self._geom = geom
        self._fid = fid
        self.field_defs = list(field_defs)

    def __getitem__(self, key):
        if key not in self._values:
            raise KeyError(key)
        return self._values[key]

    def fields(self):
        return FieldList(self._names)

    def geometry(self):
        if self._geom is None:
            return Geometry(None)
        return self._geom.clone()

    def id(self):
        return self._fid

    def attributes(self):
        return [self._values.get(name) for name in self._names]


class Layer(object):
    def __init__(self, uri, name, features, srs, field_defs):
        self.uri = uri
        self.layer_name = name
        self.features = list(features)
        self.srs = srs
        self.field_defs = list(field_defs)
        self._names = [name for name, _kind in field_defs]

    def fields(self):
        return FieldList(self._names)

    def featureCount(self):
        return len(self.features)

    def epsg(self):
        return epsg_of(self.srs)

    def in_box(self, xmin, ymin, xmax, ymax):
        """Features whose envelope meets the box, in this layer's CRS.

        The same bbox test as a feature request's filter rectangle: a feature
        that only touches the box is included, and the caller still checks distance.
        """
        for feature in self.features:
            geom = feature.geometry()
            if geom.isNull() or geom.isEmpty():
                continue
            minx, maxx, miny, maxy = geom.envelope()
            if maxx < xmin or minx > xmax or maxy < ymin or miny > ymax:
                continue
            yield feature


def output_path(work, step, param="OUT"):
    """Absolute path of one STEP_OUTPUTS entry. The file need not exist yet."""
    return os.path.join(work, STEP_OUTPUTS[step][param])


def output_file(work, step, param="OUT"):
    """That path when it is a file, else None. workflow.out for a file output."""
    path = output_path(work, step, param)
    return path if os.path.isfile(path) else None


def epsg_of(srs):
    if srs is None:
        return None
    code = srs.GetAuthorityCode(None) or srs.GetAuthorityCode("PROJCS") or srs.GetAuthorityCode("GEOGCS")
    try:
        return int(code)
    except (TypeError, ValueError):
        return None


def _traditional(srs):
    """x east / longitude, y north / latitude. GDAL 3 keeps the CRS axis order otherwise."""
    from osgeo import osr
    out = srs.Clone()
    out.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return out


def epsg_srs(epsg):
    from osgeo import osr
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(int(epsg))
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def known_srs(srs):
    """False for a missing CRS and for GDAL's placeholder when a GeoPackage has none.

    That placeholder is an undefined geographic SRS. Treating its coordinates as
    degrees, or labelling them WGS84, moves a projected point.
    """
    if srs is None:
        return False
    name = srs.GetName() or ""
    return "Undefined" not in name


def _no_crs():
    from damsuite_core.screening.chain import ChainError
    raise ChainError("a layer has no CRS; it is not treated as WGS84 or Albers")


def _same(src, dst):
    try:
        return bool(src.IsSame(dst))
    except Exception:
        return False


def transformer(src_srs, dst_epsg):
    """CoordinateTransformation into an EPSG code, or None when src is already that CRS.

    A layer with no CRS is an error. It is not assumed to be the destination.
    """
    from osgeo import osr
    if not known_srs(src_srs):
        _no_crs()
    src = _traditional(src_srs)
    dst = epsg_srs(dst_epsg)
    if _same(src, dst):
        return None
    return osr.CoordinateTransformation(src, dst)


def transformer_between(src_srs, dst_srs):
    """CoordinateTransformation between two layer CRS, or None when they match.

    The destination is the layer's own SRS, including one with no EPSG code.
    A missing SRS is an error. EPSG:5070 is not substituted for it.
    """
    from osgeo import osr
    if not known_srs(src_srs) or not known_srs(dst_srs):
        _no_crs()
    src = _traditional(src_srs)
    dst = _traditional(dst_srs)
    if _same(src, dst):
        return None
    return osr.CoordinateTransformation(src, dst)


def transform_box(ct, xmin, ymin, xmax, ymax):
    """The box in the destination CRS. Corners only: these boxes are a few hundred metres."""
    if ct is None:
        return xmin, ymin, xmax, ymax
    xs, ys = [], []
    for x in (xmin, xmax):
        for y in (ymin, ymax):
            x2, y2, _z = ct.TransformPoint(float(x), float(y))
            xs.append(x2)
            ys.append(y2)
    return min(xs), min(ys), max(xs), max(ys)


def _field_kind(defn):
    from osgeo import ogr
    code = defn.GetType()
    if code == ogr.OFTReal:
        return "real"
    if code == ogr.OFTInteger:
        return "int"
    if code == ogr.OFTInteger64:
        return "int64"
    return "string"


def _field_value(feature, index, kind):
    if not feature.IsFieldSet(index) or feature.IsFieldNull(index):
        return None
    if kind == "string":
        return feature.GetFieldAsString(index)
    if kind == "real":
        return feature.GetFieldAsDouble(index)
    return feature.GetField(index)


def read_layer(uri):
    """Open one OGR URI into a Layer. Raises ChainError when the file or the layer is missing.

    osgeo is imported here, so importing this module does not need GDAL.
    """
    from osgeo import ogr

    from damsuite_core.screening.chain import ChainError

    path, layer_name, layer_id, id_was_set = _parse_uri(uri)
    if not path or not os.path.isfile(path):
        raise ChainError("could not open {}".format(uri))
    dataset = ogr.Open(path, 0)
    if dataset is None:
        raise ChainError("could not open {}".format(uri))
    ogr_layer = _select_layer(dataset, layer_name, layer_id, id_was_set)
    if ogr_layer is None:
        raise ChainError("could not open {}".format(uri))
    defn = ogr_layer.GetLayerDefn()
    field_defs = [(defn.GetFieldDefn(i).GetName(), _field_kind(defn.GetFieldDefn(i)))
                  for i in range(defn.GetFieldCount())]
    srs = ogr_layer.GetSpatialRef()
    srs = _traditional(srs) if srs is not None else None
    features = []
    ogr_layer.ResetReading()
    while True:
        raw = ogr_layer.GetNextFeature()
        if raw is None:
            break
        values = {}
        for i, (name, kind) in enumerate(field_defs):
            values[name] = _field_value(raw, i, kind)
        geom_ref = raw.GetGeometryRef()
        geom = Geometry(geom_ref.Clone()) if geom_ref is not None else Geometry(None)
        features.append(Feature( [n for n, _k in field_defs], values, geom, raw.GetFID(), field_defs))
    name = ogr_layer.GetName()
    dataset = None
    return Layer(uri, name, features, srs, field_defs)


def _ogr_type(kind):
    from osgeo import ogr
    return {
        "string": ogr.OFTString,
        "real": ogr.OFTReal,
        "int": ogr.OFTInteger,
        "int64": ogr.OFTInteger64,
    }[kind]


def _coerce(value, kind):
    if value is None:
        return None
    if kind == "string":
        return str(value)
    if kind == "real":
        return float(value)
    return int(value)


def _as_srs(srs_or_epsg):
    """An EPSG integer, a spatial reference, or None (unlabeled, not WGS84)."""
    if srs_or_epsg is None or isinstance(srs_or_epsg, int):
        return None if srs_or_epsg is None else epsg_srs(srs_or_epsg)
    return _traditional(srs_or_epsg)


def _discard(path):
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass
        except OSError:
            pass


def _write_dataset(tmp, layer_name, srs_or_epsg, geom_kind, field_defs, rows):
    """Write a new GeoPackage at ``tmp``. The caller publishes it with os.replace."""
    from osgeo import ogr

    driver = ogr.GetDriverByName("GPKG")
    dataset = driver.CreateDataSource(tmp)
    try:
        srs = _as_srs(srs_or_epsg)
        wkb = ogr.wkbPoint if geom_kind == "point" else ogr.wkbLineString
        layer = dataset.CreateLayer(layer_name, srs, wkb)
        for name, kind in field_defs:
            layer.CreateField(ogr.FieldDefn(name, _ogr_type(kind)))
        defn = layer.GetLayerDefn()
        for geom, attrs in rows:
            feature = ogr.Feature(defn)
            for i, (name, kind) in enumerate(field_defs):
                value = _coerce(attrs.get(name), kind)
                if value is None:
                    feature.UnsetField(i)
                else:
                    feature.SetField(name, value)
            if geom is not None and not geom.isNull() and not geom.isEmpty():
                feature.SetGeometry(geom._g.Clone())
            layer.CreateFeature(feature)
            feature = None
        layer = None
    finally:
        dataset = None


def write_layer(path, layer_name, srs_or_epsg, geom_kind, field_defs, rows):
    """Write one GeoPackage layer, replacing the file only when the new one is complete.

    rows is an iterable of (Geometry or None, {field: value}). Nulls stay null.
    geom_kind is "point" or "line". srs_or_epsg is an EPSG code or the layer's
    own spatial reference. None writes no CRS. It does not mean EPSG:4326.

    The previous file stays in place until the new dataset has been closed.
    A failure while creating it leaves the last finished output for a resume
    that still matches that output's inputs.
    """
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, ".{}.writing".format(os.path.basename(path)))
    _discard(tmp)
    try:
        _write_dataset(tmp, layer_name, srs_or_epsg, geom_kind, field_defs, rows)
        os.replace(tmp, path)
    except Exception:
        _discard(tmp)
        raise
    return path


def _publish_all(temps):
    """Move every finished file into place, or put the previous files back.

    ``os.replace`` is atomic for one path. A later replace can still fail
    after an earlier destination has the new file. Each previous file is
    moved aside first and restored if any later replace fails, so a pair
    does not end as new points beside old arrows.
    """
    published = []
    try:
        for tmp, path in temps:
            backup = path + ".previous"
            _discard(backup)
            had_old = os.path.exists(path)
            if had_old:
                os.replace(path, backup)
            try:
                os.replace(tmp, path)
            except Exception:
                if had_old and os.path.exists(backup):
                    os.replace(backup, path)
                raise
            published.append((path, backup if had_old else None))
    except Exception:
        for path, backup in reversed(published):
            if backup and os.path.exists(backup):
                os.replace(backup, path)
            elif not backup:
                # This destination did not exist before. Leaving the new file
                # would split the pair (new points, no new arrows).
                _discard(path)
        raise
    for _path, backup in published:
        if backup:
            _discard(backup)


def write_layers(specs):
    """Write every GeoPackage, then publish them together.

    ``specs`` is a list of the arguments ``write_layer`` takes. If one dataset
    fails, or a later publish fails, every destination is the previous file
    again. Breach points and flow arrows are one result.
    """
    temps = []
    pending = None
    try:
        for path, layer_name, srs_or_epsg, geom_kind, field_defs, rows in specs:
            directory = os.path.dirname(os.path.abspath(path)) or "."
            os.makedirs(directory, exist_ok=True)
            tmp = os.path.join(directory, ".{}.writing".format(os.path.basename(path)))
            pending = tmp
            _discard(tmp)
            _write_dataset(tmp, layer_name, srs_or_epsg, geom_kind, field_defs, rows)
            temps.append((tmp, path))
            pending = None
        _publish_all(temps)
    except Exception:
        if pending:
            _discard(pending)
        for tmp, _path in temps:
            _discard(tmp)
        raise
    return [path for _tmp, path in temps]


def layer_uri(dam, work, key, filenames, package_layer=None):
    """A layer path or URI.

    The dam dict's key wins (the Inputs override). Then a file of one of
    `filenames` in the work folder. Then a layer of 0_data_package.gpkg, which
    is where workflow.slot_source looks when the package has that table.
    """
    given = dam.get(key) if dam else None
    if given:
        return given
    for name in filenames:
        path = os.path.join(work, name)
        if os.path.isfile(path):
            return path
    if not package_layer:
        return None
    package = output_path(work, "0", "OUT")
    if not os.path.isfile(package):
        return None
    if _package_has_layer(package, package_layer):
        return "{}|layername={}".format(package, package_layer)
    return None


def _package_has_layer(path, name):
    from osgeo import ogr
    dataset = ogr.Open(path, 0)
    if dataset is None:
        return False
    found = dataset.GetLayerByName(name) is not None
    dataset = None
    return found


def feet_or_metres(dam, ft_key, m_key, default_ft):
    """Metres of a distance. Feet win; a metre value alone is kept.

    DamSafety_Screening/algorithms/_common.py feet_or_legacy lines 60-73 and
    distance_m lines 90-94. The plugin's number boxes are feet. The hidden
    metre twin is only for a saved model from before 0.13.
    """
    legacy = m_key in dam and dam.get(m_key) not in (None, "") and ft_key not in dam
    if legacy:
        return float(dam[m_key])
    ft = dam.get(ft_key, default_ft)
    if ft is None:
        ft = default_ft
    return float(ft) * 0.3048
