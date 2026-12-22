"""Breach point and flow direction. One chain step, no QGIS.

Copied from ``DamSafety_Screening/algorithms/breach_direction.py`` in
DWR_Plugins ``7e7a1cc0d270059fed43919092762d06028b4fb9``.

* Point and arrow fields: lines 19-29.
* ``_dem_fn``: lines 83-98 (``steps/common.py`` ``dem_sampler``).
* ``_midcrest``: lines 100-116.
* ``processAlgorithm``: lines 118-286.

Left in the plugin: the Processing parameters, the two sinks, progress, and
the QGIS transforms and feature-request filter. Dam lines are indexed with
``breach_dir.structure_key`` (lines 148-165) and matched by the same distance
test (lines 176-196). Water distance is OGR distance to the water-body
polygons, which is the call ``QgsGeometry.distance`` makes. ``reach`` is the
chain's max extent. The match distance stays 1,000 ft and the arrow 800 ft
unless the dam dict sets them. The 1,000 m water-body window in the tool
(line 201) is not the reach.
"""
import math
import os

from damsuite_core.screening.science import breach_dir as bd
from damsuite_core.screening.steps import common as cm
from damsuite_core.screening.steps import io

PT_FIELDS = [
    ("dam_id", "string"), ("name", "string"), ("line_fid", "int64"), ("n_lines", "int"),
    ("crest_len_m", "real"), ("dam_az", "real"), ("flow_az", "real"), ("dir_method", "string"),
    ("dir_conf", "string"), ("brch_method", "string"), ("height_m", "real"), ("notes", "string"),
    ("mc_x", "real"), ("mc_y", "real"), ("mc_z_m", "real"), ("mc_moved_m", "real"),
]
ARROW_FIELDS = [("dam_id", "string"), ("flow_az", "real"), ("dir_conf", "string")]


def _midcrest(verts, path, ref):
    """breach_direction.py _midcrest lines 100-116."""
    if not path or not os.path.exists(path):
        return None
    try:
        array, transform = cm.read_dem(path)
    except Exception:
        return None
    return cm.midcrest_on_dem(verts, array, transform, ref)


def _optional_float(feature, names, key):
    if key not in names:
        return None
    value = feature[key]
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def run(dam, work, reach):
    """Write 4_breach_points.gpkg and 4_flow_arrows.gpkg, both EPSG:5070.

    Dams are the storage layer when it exists, otherwise 1_dams.gpkg, which
    is what workflow.defaults gives this tool. ``reach`` is not used.
    """
    from damsuite_core.screening.chain import ChainError

    del reach
    dam = dam or {}
    dams_uri = dam.get("dams") or io.output_file(work, "3", "OUT") or io.output_file(work, "1", "OUT")
    if not dams_uri:
        raise ChainError("no dams layer for breach direction")
    lines_uri = io.layer_uri(dam, work, "dam_lines", ("dam_lines.gpkg",), "dam_lines")
    if not lines_uri:
        raise ChainError("no dam-line layer")
    dams = io.read_layer(dams_uri)
    lines = io.read_layer(lines_uri)
    water_uri = io.layer_uri(dam, work, "waterbodies", ("waterbodies.gpkg",), "waterbodies")
    waters = io.read_layer(water_uri) if water_uri else None
    demdir = dam.get("demdir") or io.output_path(work, "2", "OUT")
    if not os.path.isdir(demdir):
        demdir = ""
    lname = dam.get("line_name_field") or None
    lid = dam.get("line_id_field") or None
    match = io.feet_or_metres(dam, "match_ft", "match_m", 1000.0)
    arrow = io.feet_or_metres(dam, "arrow_ft", "arrow_m", 800.0)
    log = cm.Log()

    to_albers = io.transformer(dams.srs, io.ALBERS)
    line_to_albers = io.transformer(lines.srs, io.ALBERS)
    albers_to_line = io.transformer_between(io.epsg_srs(io.ALBERS), lines.srs)
    water_to_albers = io.transformer(waters.srs, io.ALBERS) if waters is not None else None
    albers_to_water = (
        io.transformer_between(io.epsg_srs(io.ALBERS), waters.srs) if waters is not None else None)
    names = dams.fields().names()
    stats = {"line": 0, "fallback": 0, "none": 0, "low": 0, "by_id": 0, "mid": 0}

    by_id = {}
    line_names = lines.fields().names()
    id_fields = bd.id_fields_present(line_names, lid or "")
    if id_fields:
        for feature in lines.features:
            values = []
            for name in id_fields:
                try:
                    values.append(feature[name])
                except Exception:
                    values.append(None)
            for key in bd.line_structure_keys(values):
                by_id.setdefault(key, []).append(feature)
        log.pushInfo("indexed {} dam lines by {} ({} structures)".format(
            sum(len(value) for value in by_id.values()), ", ".join(id_fields), len(by_id)))

    points = []
    arrows = []
    ids = []
    for feature in dams.features:
        dam_id = str(feature["dam_id"]) if "dam_id" in names else str(feature.id())
        ids.append(dam_id)
        name = str(feature["name"]) if "name" in names and feature["name"] else ""
        height = _optional_float(feature, names, "height_m")
        geom = feature.geometry()
        geom.transform(to_albers)
        point = geom.asPoint()
        ref = (point.x(), point.y())

        candidates, named, by_id_used = [], [], False
        sid = bd.structure_key(dam_id)
        if sid and sid in by_id:
            for line_feature in by_id[sid]:
                line_geom = line_feature.geometry()
                line_geom.transform(line_to_albers)
                candidates.append((line_geom.distance(geom), line_feature.id(), line_geom, None))
            candidates.sort(key=lambda item: item[0])
            by_id_used = True
        else:
            box = io.transform_box(
                albers_to_line,
                point.x() - match, point.y() - match, point.x() + match, point.y() + match)
            for line_feature in lines.in_box(*box):
                line_geom = line_feature.geometry()
                line_geom.transform(line_to_albers)
                gap = line_geom.distance(geom)
                if gap <= match:
                    line_name = line_feature[lname] if lname and lname in line_names else None
                    candidates.append((gap, line_feature.id(), line_geom, line_name))
            candidates.sort(key=lambda item: item[0])
            named = [item for item in candidates if bd.names_match(item[3], name)] if (name and lname) else []
            if named:
                candidates = named

        water_geoms = []
        if waters is not None:
            water_box = io.transform_box(
                albers_to_water, point.x() - 1000, point.y() - 1000, point.x() + 1000, point.y() + 1000)
            for water in waters.in_box(*water_box):
                water_geom = water.geometry()
                water_geom.transform(water_to_albers)
                water_geoms.append(water_geom)

        def _water(x, y, _geoms=water_geoms):
            return min(item.distance(io.Geometry.point(x, y)) for item in _geoms)

        water_fn = _water if water_geoms else None
        dem_path = os.path.join(demdir, "dam_{}.tif".format(dam_id)) if demdir else None
        dem_fn = cm.dem_sampler(dem_path)
        mc_vals = [None] * 4

        notes, result = [], None
        if candidates:
            line_geom = candidates[0][2]
            parts = line_geom.asMultiPolyline() if line_geom.isMultipart() else [line_geom.asPolyline()]
            part = max(parts, key=len)
            verts = [(item.x(), item.y()) for item in part]
            if by_id_used:
                stats["by_id"] += 1
                if candidates[0][0] > 300:
                    notes.append("ID-matched dam line is {:.0f} m from the inventory point; check the location".format(
                        candidates[0][0]))
                if len(candidates) > 1:
                    notes.append("{} lines share this structure ID; nearest used".format(len(candidates)))
            elif named:
                notes.append("dam line chosen by name match")
            elif len(candidates) > 1:
                notes.append("{} dam lines within {:.0f} m; nearest used".format(len(candidates), match))
            result = bd.resolve_breach(verts, ref, water_fn, dem_fn, height)
            mc = _midcrest(verts, dem_path, ref)
            if mc is not None:
                mc_vals = [round(mc["xy"][0], 3), round(mc["xy"][1], 3),
                           round(mc["z_m"], 3), round(mc["moved_m"], 2)]
                stats["mid"] += 1
                if mc.get("review"):
                    notes.append("REVIEW mid-crest: " + mc["review"])
            else:
                notes.append("dam point not moved to mid-crest (no cached DEM across the dam line's midpoint)")
            if result["ok"]:
                stats["line"] += 1
            else:
                notes.append(result["reason"])
                result = None

        if result is None:
            centre = None
            if water_geoms:
                near = min(water_geoms, key=lambda item: item.distance(geom))
                centre_point = near.centroid().asPoint()
                centre = (centre_point.x(), centre_point.y())
            azimuth = bd.fallback_direction(ref, centre) if centre else None
            if azimuth is None:
                stats["none"] += 1
                attrs = [dam_id, name, None, len(candidates), None, None, None, "none",
                         "none", "none", height, "; ".join(notes + ["no direction"])] + mc_vals
                points.append((io.Geometry.point(*ref), dict(zip([n for n, _k in PT_FIELDS], attrs))))
                continue
            stats["fallback"] += 1
            bearing = math.radians(azimuth)
            result = {
                "ok": True, "breach": ref, "flow_az": azimuth, "axis_az": None,
                "length_m": None, "dir_method": "centroid", "dir_conf": "low",
                "breach_method": "dam point", "notes": ["no dam line; centroid method"],
                "down": (math.sin(bearing), math.cos(bearing)),
            }
        if result["dir_conf"] == "low":
            stats["low"] += 1

        bx, by = result["breach"]
        dx, dy = result["down"]
        attrs = [
            dam_id, name, candidates[0][1] if candidates else None, len(candidates),
            result["length_m"], result["axis_az"], result["flow_az"], result["dir_method"],
            result["dir_conf"], result["breach_method"], height,
            "; ".join(notes + result["notes"]),
        ] + mc_vals
        points.append((io.Geometry.point(bx, by), dict(zip([n for n, _k in PT_FIELDS], attrs))))
        arrows.append((
            io.Geometry.line([(bx, by), (bx + dx * arrow, by + dy * arrow)]),
            {"dam_id": dam_id, "flow_az": result["flow_az"], "dir_conf": result["dir_conf"]},
        ))

    log.pushInfo(
        "dam line used: {} ({} by structure ID), centroid fallback: {}, no direction: {}, "
        "low confidence (review): {}; dam point at mid-crest: {}".format(
            stats["line"], stats["by_id"], stats["fallback"], stats["none"], stats["low"], stats["mid"]))
    points_path = io.output_path(work, "4", "OUTP")
    arrows_path = io.output_path(work, "4", "OUTL")
    io.write_layers([
        (points_path, "breach_points", io.ALBERS, "point", PT_FIELDS, points),
        (arrows_path, "flow_arrows", io.ALBERS, "line", ARROW_FIELDS, arrows),
    ])
    return {
        "out_points": points_path, "out_lines": arrows_path, "n": len(points),
        "dam_ids": ids, "stats": stats, "log": log.lines,
    }
