"""Individual GeoPackage paths passed to a processing tool as one string.

The QGIS build opens each URI with a vector layer. This module opens the same
URI with GDAL/OGR, or with a reader the caller passes in. Nothing here loads
a QGIS library.
"""
import os


def uris(text):
    """Split 'a.gpkg|layername=a;;b.gpkg|layername=b' into paths."""
    return [p.strip() for p in str(text or "").split(";;") if p.strip()]


def pick(names, *cands):
    """The layer's own spelling of the first candidate it has, or None."""
    low = {str(n).lower(): n for n in (names or [])}
    for cand in cands:
        if cand and str(cand).lower() in low:
            return low[str(cand).lower()]
    return None


def layer_name(lyr):
    """Layer.name() when that is a method; some test doubles store the name as a string."""
    n = getattr(lyr, "name", None)
    if callable(n):
        try:
            n = n()
        except Exception:
            n = ""
    return str(n or "layer")


class FieldList(object):
    """names() for the attribute fields on an opened layer."""

    def __init__(self, names):
        self._names = list(names)

    def names(self):
        return list(self._names)


class VectorLayer(object):
    """One OGR layer. name() is the display name passed to the reader, not the table name."""

    def __init__(self, uri, name, valid, fields, dataset=None):
        self._uri = uri
        self._name = name
        self._valid = bool(valid)
        self._fields = list(fields or [])
        self._dataset = dataset

    def name(self):
        return self._name

    def source(self):
        return self._uri

    def isValid(self):
        return self._valid

    def fields(self):
        return FieldList(self._fields)


def _parse_uri(uri):
    """Return (path, layer name or None, layer id or None, id_was_set).

    A layer name wins over a layer id. id_was_set is true when the URI asked
    for a layerid, including a value that is not an integer. That request must
    not fall through to the first layer.
    """
    path, _, rest = str(uri).partition("|")
    layer_name = None
    layer_id = None
    id_was_set = False
    if rest:
        for part in rest.split("|"):
            key, sep, value = part.partition("=")
            if not sep:
                continue
            if key.lower() == "layername":
                layer_name = value
            elif key.lower() == "layerid":
                id_was_set = True
                try:
                    layer_id = int(value)
                except (TypeError, ValueError):
                    layer_id = None
    return path, layer_name, layer_id, id_was_set


def _select_layer(dataset, layer_name, layer_id, id_was_set):
    """The OGR layer the URI names, or None when that request cannot be met."""
    count = dataset.GetLayerCount()
    if layer_name is not None:
        return dataset.GetLayerByName(layer_name)
    if id_was_set:
        if layer_id is not None and 0 <= layer_id < count:
            return dataset.GetLayer(layer_id)
        return None
    if count > 0:
        return dataset.GetLayer(0)
    return None


def ogr_reader(uri, name):
    """Open one OGR URI. Raises ImportError when GDAL is not installed.

    A missing file, a missing layer name, a layer id that is not a layer in
    the file, or an empty dataset is an invalid layer, not an exception. The
    dataset stays open on a valid layer.
    """
    from osgeo import ogr
    path, layer_name, layer_id, id_was_set = _parse_uri(uri)
    dataset = ogr.Open(path, 0)
    layer = None
    if dataset is not None:
        layer = _select_layer(dataset, layer_name, layer_id, id_was_set)
    fields = []
    if layer is not None:
        defn = layer.GetLayerDefn()
        fields = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    else:
        dataset = None
    return VectorLayer(str(uri), name, layer is not None, fields, dataset)


def open_uris(text, reader=None):
    """Open each GeoPackage URI. Returns (valid layers, URIs that did not open).

    reader(uri, name) opens one layer. The default reader is GDAL/OGR. The
    display name is the file stem, as the processing tools name the layer.
    A layer is kept when isValid() is true. An exception from isValid() counts
    as did-not-open. An exception from the reader itself is raised.
    """
    open_one = reader or ogr_reader
    layers, bad = [], []
    for uri in uris(text):
        stem = os.path.splitext(os.path.basename(uri.split("|", 1)[0]))[0] or "layer"
        lyr = open_one(uri, stem)
        try:
            ok = bool(lyr is not None and lyr.isValid())
        except Exception:
            ok = False
        if ok:
            layers.append(lyr)
        else:
            bad.append(uri)
    return layers, bad
