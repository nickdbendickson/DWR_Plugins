"""Estimate reservoir storage. One chain step, no QGIS.

Copied from ``DamSafety_Screening/algorithms/estimate_storage.py`` in
DWR_Plugins ``7e7a1cc0d270059fed43919092762d06028b4fb9``.

* Output fields: lines 22-33.
* ``_storage_choice``: lines 36-41. ``_inventory_curve``: lines 143-171.
* ``processAlgorithm``: lines 173-391.
* Dam-line index and vertices: ``algorithms/_common.py`` ``dam_line_index``
  lines 643-652 and ``dam_line_verts`` lines 655-686.
* The water-body mask is ``_rasterize`` lines 128-141 (``steps/common.py``).

Left in the plugin: the Processing parameters, the feature sink, progress,
and the QGIS transforms. Dam points and water bodies are moved to EPSG:5070
with OSR, which is the CRS the terrain cache writes the DEM in. The DEM grid
is indexed directly, as the tool does: it is not reprojected. ``reach`` is
the chain's max extent. The water-body search stays 500 ft unless the dam
dict sets one. Using the reach as that search would move which pool is chosen.
"""
import os

import numpy as np

from damsuite_core.screening.science import errors as er
from damsuite_core.screening.science import storage as st
from damsuite_core.screening.steps import common as cm
from damsuite_core.screening.steps import io

NEW_FIELDS = [
    ("est_pool_m", "real"), ("est_crest_m", "real"), ("est_area_m2", "real"),
    ("est_below_m3", "real"), ("est_above_m3", "real"), ("est_total_m3", "real"),
    ("est_maxdep_m", "real"), ("shore_deg", "real"), ("stor_used_m3", "real"),
    ("stor_method", "string"), ("stor_conf", "string"), ("inv_vs_est", "real"),
    ("stor_notes", "string"), ("below_scale", "real"), ("cal_total_m3", "real"),
]
ANCHOR_FIELDS = [("stor_anchor", "string"), ("stor_anchor_m", "real")]


def _num(feature, names, key):
    if key not in names:
        return 0.0
    value = feature[key]
    try:
        return float(value) if value not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _inventory_curve(feature, names, array, row, col, choice, why):
    """The assumed full-height curve. estimate_storage.py lines 143-171."""
    inv_max, inv_norm, height = (
        _num(feature, names, "inv_max_m3"),
        _num(feature, names, "inv_norm_m3"),
        _num(feature, names, "height_m"),
    )
    pick = st.resolve_storage_choice(inv_norm, inv_max, choice)
    volume = pick["volume_m3"]
    how = "{} storage".format(pick["kind"])
    if volume is None or not height > 0.5:
        return None
    ground = None
    if array is not None and row is not None and col is not None:
        try:
            ground = float(np.nanmedian(
                array[max(0, row - 2):row + 3, max(0, col - 2):col + 3]))
        except Exception:
            ground = None
    if ground is None or ground != ground:
        ground = 0.0
    curve = [(ground + i * height / 10.0, volume * (i / 10.0) ** 2) for i in range(11)]
    note = ("dry-dam inventory curve: assumption, using {} {:.0f} m3 (normal {:.0f}, maximum "
            "{:.0f}) and height {:.1f} m; {}").format(how, volume, inv_norm, inv_max, height, why)
    return st.StorageResult(
        ground, ground + height, 0.0, 0.0, volume, volume, height, 0.0,
        "inventory", curve, [note])


def _line_index(lines, lid):
    """{structure id (int): [features]}. _common.py dam_line_index lines 643-652."""
    out = {}
    if lines is None or not lid or lid not in lines.fields().names():
        return out
    for feature in lines.features:
        try:
            out.setdefault(int(feature[lid]), []).append(feature)
        except (TypeError, ValueError):
            continue
    return out


def _line_vertices(lines, by_id, dam_id, dam_albers, to_albers, line_srs, match_m):
    """Vertices of the dam line in EPSG:5070. _common.py dam_line_verts lines 655-686."""
    candidates = []
    sid = None
    if str(dam_id).startswith("DWR-"):
        try:
            sid = int(str(dam_id)[4:])
        except ValueError:
            sid = None
    how = "DWR structure id"
    if sid is not None and sid in by_id:
        for feature in by_id[sid]:
            geom = feature.geometry()
            geom.transform(to_albers)
            candidates.append((geom.distance(dam_albers), geom))
    elif lines is not None:
        point = dam_albers.asPoint()
        xmin, ymin, xmax, ymax = point.x() - match_m, point.y() - match_m, point.x() + match_m, point.y() + match_m
        back = io.transformer_between(io.epsg_srs(io.ALBERS), line_srs)
        box = io.transform_box(back, xmin, ymin, xmax, ymax)
        for feature in lines.in_box(*box):
            geom = feature.geometry()
            geom.transform(to_albers)
            gap = geom.distance(dam_albers)
            if gap <= match_m:
                candidates.append((gap, geom))
        how = "nearest dam line"
    if not candidates:
        return None, "no dam line within {:.0f} m".format(match_m)
    geom = min(candidates, key=lambda item: item[0])[1]
    parts = geom.asMultiPolyline() if geom.isMultipart() else [geom.asPolyline()]
    part = max(parts, key=len)
    return [(point.x(), point.y()) for point in part], how


def _replace_curve(path, curve):
    """Replace a stage-storage CSV only after the new text is fully written."""
    directory = os.path.dirname(path) or "."
    tmp = path + ".writing"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write("elev_m,storage_m3\n")
        for elev, volume in curve:
            handle.write("{:.3f},{:.1f}\n".format(elev, volume))
    os.replace(tmp, path)


def _optional_float(feature, names, key):
    if key not in names:
        return None
    value = feature[key]
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def run(dam, work, reach):
    """Write 3_dams_storage.gpkg and 3_stage_storage/curve_<id>.csv.

    Dams are 1_dams.gpkg. Water bodies and dam lines come from the dam dict or
    from the work folder (a file, or the offline package). Cached DEMs are
    ``2_terrain/dam_<id>.tif``. ``reach`` is not the search distance.
    """
    from damsuite_core.screening.chain import ChainError

    del reach
    dam = dam or {}
    dams_uri = dam.get("dams") or io.output_file(work, "1", "OUT")
    if not dams_uri:
        raise ChainError("no standardized dams (1_dams.gpkg)")
    water_uri = io.layer_uri(dam, work, "waterbodies", ("waterbodies.gpkg",), "waterbodies")
    if not water_uri:
        raise ChainError("no waterbody layer")
    dams = io.read_layer(dams_uri)
    waters = io.read_layer(water_uri)
    demdir = dam.get("demdir") or io.output_path(work, "2", "OUT")
    search = io.feet_or_metres(dam, "search_ft", "search_m", 500.0)
    shape = float(dam.get("shape_factor", 1.0) if dam.get("shape_factor") is not None else 1.0)
    curves = dam.get("curves") or io.output_path(work, "3", "CURVES")
    os.makedirs(curves, exist_ok=True)
    choice = int(dam.get("storage_choice", st.STORAGE_MAX) or 0)
    log = cm.Log()
    log.pushInfo("Storage to use: {}".format(st.resolve_storage_choice(0, 0, choice)["label"]))
    names = dams.fields().names()
    out_defs = list(dams.field_defs) + NEW_FIELDS + ANCHOR_FIELDS
    to_albers = io.transformer(dams.srs, io.ALBERS)
    water_to_albers = io.transformer(waters.srs, io.ALBERS)
    albers_to_water = io.transformer_between(io.epsg_srs(io.ALBERS), waters.srs)
    lines_uri = io.layer_uri(dam, work, "dam_lines", ("dam_lines.gpkg",), "dam_lines")
    lines = io.read_layer(lines_uri) if lines_uri else None
    line_to_albers = io.transformer(lines.srs, io.ALBERS) if lines is not None else None
    lid = dam.get("line_id_field") or "structure_id"
    by_id = _line_index(lines, lid)
    n_mid = 0
    rows = []
    ids = []

    for feature in dams.features:
        dam_id = str(feature["dam_id"]) if "dam_id" in names else str(feature.id())
        ids.append(dam_id)
        values = list(feature.attributes()) + [None] * (len(NEW_FIELDS) + len(ANCHOR_FIELDS))
        result, note = None, ""
        assumed = False
        array = row = col = None
        try:
            dem_path = os.path.join(demdir, "dam_{}.tif".format(dam_id))
            if not os.path.exists(dem_path):
                raise FileNotFoundError("no cached DEM")
            dataset = cm.gdal_open(dem_path)
            try:
                band = dataset.GetRasterBand(1)
                array = cm.read_band(band).astype("float64")
                nodata = band.GetNoDataValue()
                if nodata is not None:
                    array[array == nodata] = np.nan
                gt = dataset.GetGeoTransform()
                cell = abs(gt[1])
                geom = feature.geometry()
                geom.transform(to_albers)
                point = geom.asPoint()
                col = int((point.x() - gt[0]) / gt[1])
                row = int((point.y() - gt[3]) / gt[5])
                box = (point.x() - search, point.y() - search, point.x() + search, point.y() + search)
                box_w = io.transform_box(albers_to_water, *box)
                candidates = []
                for water in waters.in_box(*box_w):
                    water_geom = water.geometry()
                    water_geom.transform(water_to_albers)
                    gap = water_geom.distance(geom)
                    if gap <= search:
                        candidates.append((gap, -water_geom.area(), water_geom))
                if not candidates:
                    raise LookupError("no waterbody within search distance")
                candidates.sort(key=lambda item: (round(item[0]), item[1]))
                height = _optional_float(feature, names, "height_m")
                mask, wb_note = st.pick_water_body(
                    array, (cm.rasterize_water(dataset, [c[2].asWkb()]) for c in candidates),
                    cell, (row, col), height)
                if wb_note:
                    log.pushWarning("dam {}: {}".format(dam_id, wb_note))
            finally:
                dataset = None
            mc = mc_note = None
            if lines is not None:
                verts, how = _line_vertices(
                    lines, by_id, dam_id, geom, line_to_albers, lines.srs, search)
                mc = cm.midcrest_on_dem(verts, array, gt, (point.x(), point.y())) if verts else None
                if mc is not None:
                    n_mid += 1
                    mc_note = ("crest at mid-crest ({}): {:.2f} m NAVD88 at ({:.1f}, {:.1f}), "
                               "{:.1f} m from the dam point").format(
                        how, mc["z_m"], mc["xy"][0], mc["xy"][1], mc["moved_m"])
                else:
                    mc_note = "crest not at mid-crest: {}".format(
                        how if not verts else "no DEM across the dam line's midpoint")
                    log.pushWarning("dam {}: {}; the crest is read near the dam "
                                    "point".format(dam_id, mc_note))
            result = st.estimate_storage(
                array, mask, cell, (row, col), known_height_m=height, shape_factor=shape,
                crest_z_m=mc["_z_m"] if mc else None)
            if wb_note:
                result.notes.append(wb_note)
            if mc_note:
                result.notes.append(mc_note)
            note = "; ".join(result.notes)
            span = st.curve_span_m(result)
            if st.is_shallow_basin(span, height):
                alt = _inventory_curve(
                    feature, names, array, row, col, choice,
                    st.SHALLOW_BASIN_WHY.format(span / st.FT_M, height / st.FT_M))
                if alt is not None:
                    result, note = alt, "{} (water body: {})".format(alt.notes[0], note)
                    assumed = True
                    log.pushWarning("dam {}: {}".format(dam_id, alt.notes[0]))
        except Exception as exc:
            note = "FAILED: " + er.plain(exc, dam_id, "3")
            alt = None
            if "no waterbody" in note:
                alt = _inventory_curve(
                    feature, names, array, row, col, choice, str(exc))
            if alt is not None:
                result, note = alt, alt.notes[0]
                assumed = True
                log.pushWarning("dam {}: {}".format(dam_id, note))
            else:
                log.reportError("dam {}: {}".format(dam_id, er.plain(exc, dam_id, "3")))

        start = len(feature.attributes())
        if result is not None:
            # estimate_storage.py lines 299-305: None when the field is blank, 0 when it is 0.
            inv = _optional_float(feature, names, "inv_norm_m3")
            inv_max = _num(feature, names, "inv_max_m3")
            inv_norm = inv or 0.0
            pick = st.resolve_storage_choice(inv_norm, inv_max, choice)
            anchor_m = None
            if assumed:
                curve, scale, cnote = st.calibrate_below_pool(result.curve, result.below_pool_m3, inv)
                if cnote:
                    note = (note + "; " if note else "") + cnote
                anchor = "assumed inventory curve"
                if pick["kind"] == "maximum":
                    curve, tnote = st.ensure_top_of_dam(
                        curve, pick["volume_m3"], getattr(result, "crest_elev", None))
                    if tnote:
                        note = (note + "; " if note else "") + tnote
            else:
                norm_elev = feature["inv_norm_elev_m"] if "inv_norm_elev_m" in names else None
                max_elev = feature["inv_max_elev_m"] if "inv_max_elev_m" in names else None
                curve, scale, info = st.anchor_inventory_storage(
                    result.curve, result.below_pool_m3, result.pool_elev, inv_norm, inv_max,
                    pick["kind"], norm_elev, max_elev, getattr(result, "crest_elev", None))
                anchor, anchor_m = info["anchor"], info["anchor_m"]
                extra = info["notes"] + info["flags"]
                if extra:
                    note = (note + "; " if note else "") + "; ".join(extra)
                for flag in info["flags"]:
                    (log.pushInfo if flag.startswith("MAXPOOL-ELEV-MISSING") else log.pushWarning)(
                        "dam {}: {}".format(dam_id, flag))
            note = pick["text"] + ("; " + note if note else "")
            (log.pushWarning if pick["fallback"] else log.pushInfo)(
                "dam {}: {}".format(dam_id, pick["text"]))
            if inv_max > 1.0 and inv_norm > 1.0 and inv_max > 3.0 * inv_norm:
                note = (note + "; " if note else "") + "assumption: maximum storage is more than 3 times normal"
            purpose = ""
            for key in ("purpose", "purposes", "dam_purpose"):
                if key in names and feature[key]:
                    purpose = str(feature[key])
                    break
            if "flood" in purpose.lower():
                note = (note + "; " if note else "") + "assumption: purpose is flood control; used {}".format(
                    "{} storage".format(pick["kind"]) if pick["kind"] != "none" else "the DEM estimate")
            cal_total = curve[-1][1]
            used, method, conf = (
                (inv, "inventory", "high") if inv else (result.total_m3, "estimated", result.confidence))
            if assumed:
                used, method, conf = result.total_m3, "inventory curve", "low"
            values[start:] = [
                result.pool_elev, result.crest_elev, result.surface_area_m2, result.below_pool_m3,
                result.above_pool_m3, result.total_m3, result.max_depth_m, result.shore_slope_deg,
                used, method, conf,
                (inv / result.below_pool_m3) if inv and result.below_pool_m3 else None,
                note, scale, cal_total, anchor, anchor_m]
            curve_path = os.path.join(curves, "curve_{}.csv".format(dam_id))
            _replace_curve(curve_path, curve)
        else:
            values[start + 9] = "none"
            values[start + 10] = "none"
            values[start + 12] = note
            # A failed rerun must not leave the previous curve for hydrograph to treat as current.
            stale = os.path.join(curves, "curve_{}.csv".format(dam_id))
            try:
                os.remove(stale)
            except FileNotFoundError:
                pass
            except OSError:
                pass
        attrs = {}
        for (name, _kind), value in zip(out_defs, values):
            attrs[name] = value
        rows.append((feature.geometry(), attrs))

    if lines is not None:
        log.pushInfo("crest at mid-crest of the dam line: {} of {} dams".format(n_mid, dams.featureCount()))
    else:
        log.pushInfo("no dam lines given: the crest is read near each dam point (not at mid-crest)")
    dest = io.output_path(work, "3", "OUT")
    io.write_layer(dest, "dams", dams.srs, "point", out_defs, rows)
    return {"out": dest, "curves": curves, "n": len(rows), "dam_ids": ids, "log": log.lines}
