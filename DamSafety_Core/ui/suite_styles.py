# -*- coding: utf-8 -*-
"""The suite's layer styles (QML in DamSafety_Core/ui/styles/), one look for the three plugins.

One copy, in the DamSafety Core plugin (DamSafety_Core/ui/suite_styles.py, with the QML files in
DamSafety_Core/ui/styles/); Hazard, Runner and Screening carry a three-line shim onto it (Core
1.0.0; the QML used to ship in each plugin's styles/). Pure Python except for the QGIS calls
inside try blocks: a style that cannot be applied never fails a run.

    style_for_path(path)      -> QML file name for an output file, by its name / fields, or None
    apply(layer, qml=None)    -> True when a style was loaded onto the layer
    attach(context, dest_id, qml) -> Processing post-processor so a tool's output is styled when
                                     QGIS loads it (QGIS 3.x / 4.x; silently nothing in a test double)
    styles_folder()           -> the folder of the QML files

Nothing here was opened in a real QGIS: the QML was written by hand to the 3.28 schema.
"""
import os
import re

STYLES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "styles")

# Core 1.23.0: an absolute elevation (water surface, model terrain) has no fixed breaks: its
# colours are stretched over the layer's own 2-98 % range when it is styled (apply)
DYNAMIC_WSE = "dynamic:wse"
DYNAMIC_TERRAIN = "dynamic:terrain"
DYNAMIC_RAMPS = {
    DYNAMIC_WSE: ("#c6dbef", "#6baed6", "#2171b5", "#08306b"),
    DYNAMIC_TERRAIN: ("#1a9641", "#a6d96a", "#ffffbf", "#fdae61", "#a6611a"),
}

# output file name (lower case, regex) -> QML
BY_NAME = (
    (r"^depth \(max\)\.tif$", "depth_ft.qml"),                  # the Runner (ft)
    (r"^baseline depth \(max\)\.tif$", "depth_ft.qml"),
    (r"^incremental depth \(max\)\.tif$", "depth_ft.qml"),
    (r"^velocity \(max\)\.tif$", "velocity_fps.qml"),
    (r"^baseline velocity \(max\)\.tif$", "velocity_fps.qml"),
    (r"^arrival time\.tif$", "arrival_h.qml"),
    (r"^baseline arrival time\.tif$", "arrival_h.qml"),
    (r"_(base_)?depth\.tif$", "depth_m.qml"),                   # Screening tool 7 (m)
    (r"_incr_depth\.tif$", "depth_m.qml"),
    (r"_(base_)?vel\.tif$", "velocity_ms.qml"),
    (r"_arrive\.tif$", "arrival_h.qml"),
    (r"^hazard_(foundations|mobilehomes|vehicles)\.tif$", "acer_zones.qml"),   # ND zone rasters
    (r"^8_hazard\.gpkg$", "hazard_class_points.qml"),
    (r"^7b_runner_results\.gpkg$", "hazard_class_points.qml"),
    (r"^9_sensitivity\.gpkg$", "hazard_class_points.qml"),
    (r"^6_triage\.gpkg$", "triage_points.qml"),
    (r"^7_simulations\.gpkg$", "sim_status_points.qml"),
    (r"^(4|16_pond|18|19)_breach_points(_all)?\.gpkg$", "breach_points.qml"),
    (r"^(4|16_pond|18|19)_flow_arrows(_all)?\.gpkg$", "flow_arrows.qml"),
    (r"^(1_dams|3_dams_storage|5_dams_breach|13_changed_dams|16_ponds|18_dams_all|19_proposed)\.gpkg$", "dams_points.qml"),
    (r"^flood extent\.geojson$", "flood_extent.qml"),
    # Core 1.23.0: the Runner's other outputs had no style and loaded grey / one colour
    (r"^flood polygons \(max depth\)\.geojson$", "depth_classes.qml"),
    (r"^velocity polygons\.geojson$", "velocity_classes.qml"),
    (r"^arrival zones\.geojson$", "arrival_zones.qml"),
    (r"^water body mask\.geojson$", "water_mask.qml"),
    (r"_dem_edits\.tif$", "dem_edits.qml"),
    (r"^(baseline )?wse \(max\)\.tif$", DYNAMIC_WSE),
    (r"^lisflood_wsemax_ft\.tif$", DYNAMIC_WSE),
    (r"^model terrain \(lisflood\)\.tif$", DYNAMIC_TERRAIN),
)
# Core 1.23.0: layers of the Runner's Breach Products.gpkg, by layer name
BY_LAYERNAME = (("max_depth_classes", "depth_classes.qml"), ("flood_extent", "flood_extent.qml"),
                ("arrival_zones", "arrival_zones.qml"), ("flow_path", "flow_path.qml"),
                ("dem_edits", "dem_edits_areas.qml"))
HECRAS = {"depth": "depth_ft.qml", "velocity": "velocity_fps.qml", "arrival": "arrival_h.qml"}
# a vector layer with one of these fields gets that style (when the name says nothing)
BY_FIELD = (("hz_class", "hazard_class_points.qml"), ("ND_Class", "hazard_class_points_nd.qml"),
            ("ACER_Zone", "acer_zone_points.qml"), ("tri_result", "triage_points.qml"),
            ("sim_status", "sim_status_points.qml"))
_keep = []          # post-processor objects must stay alive until QGIS has used them


def styles_folder():
    return STYLES_DIR


def available():
    try:
        return sorted(n for n in os.listdir(STYLES_DIR) if n.endswith(".qml"))
    except OSError:
        return []


def style_for_path(path):
    """QML file name for an output file by its name, or None."""
    text = str(path or "")
    name = os.path.basename(text.split("|")[0]).lower()
    if not name:
        return None
    m = re.search(r"\|layername=([^|]+)", text)
    if m and name == "breach products.gpkg":
        for layer_name, qml in BY_LAYERNAME:
            if m.group(1).strip().lower() == layer_name:
                return qml
        return None
    m = re.match(r"^hecras (depth|velocity|arrival)", name)
    if m:
        return HECRAS[m.group(1)]
    for pat, qml in BY_NAME:
        if qml and re.search(pat, name):
            return qml
    return None


def style_for_layer(layer):
    """QML for a layer: by its source file name, else by a telling field."""
    qml = None
    try:
        qml = style_for_path(layer.source())
    except Exception:                                            # noqa
        pass
    if qml:
        return qml
    try:
        names = set(layer.fields().names())
    except Exception:                                            # noqa
        return None
    for field, q in BY_FIELD:
        if field in names:
            return q
    return None


def relabel_legend(layer):
    """Under the suite's SI display units, a raster style's legend labels ('1 ft', '>= 10 ft',
    '3 ft/s') name SI values; the class breaks stay on the raster's own US values. Returns the
    number of labels changed; never raises."""
    try:
        from ..damsuite import display_units as DU
        if DU.system() != DU.SI:
            return 0
        ren = layer.renderer()
        shader = ren.shader() if hasattr(ren, "shader") else None
        fn = shader.rasterShaderFunction() if shader is not None else None
        if fn is None or not hasattr(fn, "colorRampItemList"):
            return 0
        items, n = fn.colorRampItemList(), 0
        for it in items:
            new = DU.convert_text(it.label)
            if new != it.label:
                it.label, n = new, n + 1
        if n:
            fn.setColorRampItemList(items)
            try:
                ren.setClassificationMin(ren.classificationMin())     # refresh the legend
            except Exception:                                        # noqa
                pass
        return n
    except Exception:                                                # noqa
        return 0


def _stretch(layer, colours, log=None):
    """A pseudocolour ramp of `colours` over the raster's own 2-98 % range (min / max when the
    histogram cannot be read). Returns True when the renderer was set; never raises."""
    try:
        from qgis.core import (QgsColorRampShader, QgsRasterShader,
                               QgsSingleBandPseudoColorRenderer)
        from qgis.PyQt.QtGui import QColor
        prov = layer.dataProvider()
        lo = hi = None
        try:
            from qgis.core import QgsRasterBandStats
            st = prov.bandStatistics(1, QgsRasterBandStats.Min | QgsRasterBandStats.Max)
            lo, hi = st.minimumValue, st.maximumValue
            hist = prov.histogram(1, 256)
            counts = list(hist.histogramVector or [])
            total = float(sum(counts))
            if total > 0 and hi > lo:
                step = (hi - lo) / len(counts)
                acc, q2, q98 = 0.0, None, None
                for i, c in enumerate(counts):
                    acc += c
                    if q2 is None and acc >= 0.02 * total:
                        q2 = lo + i * step
                    if q98 is None and acc >= 0.98 * total:
                        q98 = lo + (i + 1) * step
                if q2 is not None and q98 is not None and q98 > q2:
                    lo, hi = q2, q98
        except Exception:                                        # noqa
            pass
        if lo is None or hi is None or not hi > lo:
            return False
        n = len(colours) - 1
        items = [QgsColorRampShader.ColorRampItem(lo + (hi - lo) * i / n, QColor(c),
                                                  "{:.1f}".format(lo + (hi - lo) * i / n))
                 for i, c in enumerate(colours)]
        ramp = QgsColorRampShader(lo, hi)
        ramp.setColorRampType(QgsColorRampShader.Interpolated)
        ramp.setColorRampItemList(items)
        shader = QgsRasterShader()
        shader.setRasterShaderFunction(ramp)
        renderer = QgsSingleBandPseudoColorRenderer(prov, 1, shader)
        renderer.setClassificationMin(lo)
        renderer.setClassificationMax(hi)
        layer.setRenderer(renderer)
        layer.triggerRepaint()
        if log:
            log("colours stretched over {:.1f} to {:.1f} on {}".format(lo, hi, layer.name()))
        return True
    except Exception as e:                                       # noqa - a test double, an old QGIS
        if log:
            log("colours not stretched ({})".format(e))
        return False


def apply(layer, qml=None, log=None):
    """Load a QML onto a layer. Returns True when applied; never raises."""
    qml = qml or style_for_layer(layer)
    if not qml:
        return False
    if qml in DYNAMIC_RAMPS:
        return _stretch(layer, DYNAMIC_RAMPS[qml], log=log)
    path = os.path.join(STYLES_DIR, qml)
    if not os.path.isfile(path):
        return False
    try:
        res = layer.loadNamedStyle(path)
        ok = True
        if isinstance(res, (tuple, list)) and len(res) >= 2:
            ok = bool(res[1])
        if ok:
            relabel_legend(layer)          # Core 1.1.0: SI legend labels when chosen
            try:
                layer.triggerRepaint()
            except Exception:                                    # noqa
                pass
            if log:
                nm = getattr(layer, "name", "layer")
                try:
                    nm = nm() if callable(nm) else nm
                except Exception:                                # noqa
                    nm = "layer"
                log("style {} applied to {}".format(qml, nm))
        return ok
    except Exception as e:                                       # noqa
        if log:
            log("style {} not applied ({})".format(qml, e))
        return False


def attach(context, dest_id, qml=None, path_hint=None):
    """Ask Processing to style the output `dest_id` with `qml` (or the style for `path_hint`)
    when it loads it. Returns True when a post-processor was attached."""
    qml = qml or style_for_path(path_hint or dest_id)
    if not qml or not dest_id or not isinstance(dest_id, str):
        return False
    try:
        from qgis.core import QgsProcessingLayerPostProcessorInterface
    except Exception:                                            # noqa (test doubles)
        return False
    try:
        details = context.layerToLoadOnCompletionDetails(dest_id)
    except Exception:                                            # noqa
        return False

    class _Styler(QgsProcessingLayerPostProcessorInterface):
        def postProcessLayer(self, layer, ctx, feedback):
            apply(layer, qml, log=getattr(feedback, "pushInfo", None))

    try:
        pp = _Styler()
        _keep.append(pp)
        details.setPostProcessor(pp)
        return True
    except Exception:                                            # noqa
        return False


def attach_results(context, result, log=None):
    """attach() for every string output of a tool result that has a style. Returns the count."""
    n = 0
    for key, value in (result or {}).items():
        if isinstance(value, str) and value and value.upper() != "TEMPORARY_OUTPUT":
            if attach(context, value, path_hint=value):
                n += 1
    return n
