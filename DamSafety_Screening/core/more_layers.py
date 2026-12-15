"""Individual GeoPackage paths passed to a processing tool as one string.

Screening 0.80.0 / DamSafety Core 1.26.0: uris, pick and layer_name are damsuite-core's
screening/more_layers.py (vendored in DamSafety_Core/damsuite_core). open_uris here opens each URI
as a QGIS vector layer, as before; the QGIS-free copy opens it with OGR unless it is handed a
reader, so this passes QgsVectorLayer as that reader.
"""
from DamSafety_Core.damsuite_core.screening import more_layers as _core
from DamSafety_Core.damsuite_core.screening.more_layers import layer_name, pick, uris  # noqa: F401


def open_uris(text):
    """Open each GeoPackage URI. Returns (valid layers, URIs that did not open)."""
    from qgis.core import QgsVectorLayer
    return _core.open_uris(text, reader=lambda uri, name: QgsVectorLayer(uri, name, "ogr"))
