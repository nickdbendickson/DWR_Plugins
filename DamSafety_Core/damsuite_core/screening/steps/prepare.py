"""Prepare the dam inventory. One chain step, no QGIS.

Copied from ``DamSafety_Screening/algorithms/prepare_dams.py`` in DWR_Plugins
``7e7a1cc0d270059fed43919092762d06028b4fb9``.

* Field lists and defaults: lines 19-53.
* ``PrepareDams._read``: lines 141-182.
* ``processAlgorithm`` from the match through the sink: lines 184-331.
* ``_write_dugouts``: lines 333-347. ``_write_field_map``: lines 349-371.
* Dugout index: ``algorithms/_common.py`` ``dugout_index`` lines 581-624.
* Structure id of a dugout feature: ``_sid`` lines 581-591.

Left in the plugin: the Processing parameters, the feature sink, the log
widget, ``QgsCoordinateTransform`` and ``QgsSpatialIndex``. Coordinates go
through OSR. The NID nearest-neighbour test is the same predicate (within
the match distance, and not already matched): a linear scan, not a spatial
index. ``reach`` is the chain's max extent. This tool does not read it; the
plugin's match distance stays 1,600 ft unless the dam dict sets one.
"""
import csv
import json
import os

from damsuite_core.screening.science import dugouts as dg
from damsuite_core.screening.science import inventory as inv
from damsuite_core.screening.science import structure_flags as SF
from damsuite_core.screening.steps import io

# prepare_dams.py lines 19-35. Types there are QVariant codes; the names and
# the order are the layer the later tools read.
OUT_FIELDS = [
    ("dam_id", "string"), ("name", "string"), ("source", "string"), ("nid_id", "string"),
    ("height_m", "real"), ("inv_norm_m3", "real"), ("inv_max_m3", "real"),
    ("inv_area_m2", "real"), ("haz_existing", "string"), ("status", "string"),
    ("crest_len_m", "real"), ("shared_vol", "string"),
    ("struct_cls", "string"), ("flag_note", "string"),
    ("inv_maxa_m2", "real"),
    ("inv_norm_elev_m", "real"), ("inv_max_elev_m", "real"),
]
FIELD_ROLES = ("ID", "NAME", "H", "NS", "MS", "SA", "HZ", "STATUS", "NIDREF", "LEN", "MA", "NE", "ME")
FIELD_DEFAULTS = {("DWR_" + key): value for key, value in inv.DWR_DEFAULTS.items()}
FIELD_DEFAULTS.update({("NID_" + key): value for key, value in inv.NID_DEFAULTS.items()})


def _sid(feature, names, fid):
    """_common.py _sid lines 581-591."""
    for name in ("structure_id", "STRUCTURE_ID", "structure", "struct_id"):
        if name in names and feature[name] not in (None, ""):
            value = feature[name]
            try:
                if float(value) == int(float(value)):
                    value = int(float(value))
            except (TypeError, ValueError):
                pass
            return str(value)
    return "fid {}".format(fid)


def _field_map(dam, tag):
    """The tool's field boxes: an override, else the plugin default, else blank."""
    overrides = dam.get("fields") or {}
    out = {}
    for role in FIELD_ROLES:
        key = "{}_{}".format(tag, role)
        if key in overrides:
            out[role] = overrides[key] or None
        else:
            out[role] = FIELD_DEFAULTS.get(key)
    return out


def _read(uri, tag, metric, dam, county, log):
    """[(WGS84 geometry, standardized record)] for one source. prepare_dams.py _read."""
    layer = io.read_layer(uri)
    names = layer.fields().names()
    aliases = inv.DWR_ALIASES if tag == "DWR" else inv.NID_ALIASES
    chosen, notes = inv.resolve_fields(_field_map(dam, tag), names, aliases, tag)
    for role, text in sorted(notes.items()):
        if role not in ("MA", "NE", "ME"):
            log.append(text)
    if inv.is_max_pool_area(chosen.get("SA")):
        log.append(
            "{}: the surface area field is {}, the MAXIMUM-pool area; inv_area_m2 is the "
            "normal-pool area (DWR normal_area / normal_are) - pick that field unless you "
            "mean it".format(tag, chosen["SA"]))
    to_wgs = io.transformer(layer.srs, io.WGS84)
    # A county attribute uses inventory.feature_in_county and never opens an outline.
    # With no such field the plugin asks nd_counties, then dem_download's boxes.
    # dem_download is not ported. The outline is the same answer for a North
    # Dakota county, and a point outside those outlines is left out. An unknown
    # county name is refused up front instead of importing the missing module.
    county_field = any(str(n).lower() in ("county", "countystate", "county_state") for n in names)
    canon = ""
    if county and not county_field:
        from damsuite_core.screening.science import nd_counties
        canon = nd_counties.normalize(county)
        if not canon:
            from damsuite_core.screening.chain import ChainError
            raise ChainError("county {!r} is not in the North Dakota outlines".format(county))
    out = []
    for i, feature in enumerate(layer.features):
        geom = feature.geometry()
        if geom.isNull() or geom.isEmpty():
            continue
        if county:
            projected = geom.clone()
            try:
                projected.transform(to_wgs)
            except RuntimeError:
                projected = None
            point = None
            if projected is not None and not projected.isEmpty():
                point = projected.centroid().asPoint()
            if county_field:
                inside = inv.feature_in_county(feature, county, point=point)
            elif point is None:
                inside = False
            else:
                from damsuite_core.screening.science import nd_counties
                inside = nd_counties.contains(canon, point.x(), point.y())
            if not inside:
                continue
        geom.transform(to_wgs)
        if geom.isMultipart():
            geom = geom.centroid()
        out.append((geom, inv.standardize(lambda name, _f=feature: _f[name], chosen, metric, tag, i)))
    return out


def _dugout_index(dam, work):
    """A dugouts.DugoutIndex in EPSG:5070, or None when both layers are absent."""
    points_uri = io.layer_uri(dam, work, "dugouts", ("dwr_dugouts.gpkg", "dugouts.gpkg"))
    polys_uri = io.layer_uri(
        dam, work, "dugout_polygons", ("dwr_dugout_polygons.gpkg", "dugout_polygons.gpkg"))
    if not points_uri and not polys_uri:
        return None
    buf_m = io.feet_or_metres(dam, "dugout_buf_ft", "dugout_buf_m", dg.DEFAULT_BUFFER_FT)
    points, polygons, above = [], [], {}
    for uri, kind in ((points_uri, "point"), (polys_uri, "polygon")):
        if not uri:
            continue
        layer = io.read_layer(uri)
        names = layer.fields().names()
        to_alb = io.transformer(layer.srs, io.ALBERS)
        grade = next((n for n in ("storage_above_grade_acft", "storage_ab") if n in names), None)
        for feature in layer.features:
            geom = feature.geometry()
            if geom.isNull() or geom.isEmpty():
                continue
            geom.transform(to_alb)
            sid = _sid(feature, names, feature.id())
            if grade and feature[grade] not in (None, ""):
                try:
                    above.setdefault(sid, float(feature[grade]))
                except (TypeError, ValueError):
                    pass
            if kind == "point" and geom.kind() == "point":
                points.extend((sid, x, y) for x, y in geom.point_coords())
            elif kind == "polygon" and geom.kind() == "polygon":
                rings = geom.exterior_rings()
                if rings:
                    polygons.append((sid, rings))
    return dg.DugoutIndex(points, polygons, buf_m, above_grade_af=above)


def _to_albers(geom):
    out = geom.clone()
    out.transform(io.transformer(io.epsg_srs(io.WGS84), io.ALBERS))
    return out.asPoint()


def _nearest(points, target, dist, taken):
    """The closest index within dist that is not already matched, or None.

    prepare_dams.py lines 232-235: nearest neighbour, then distance <= dist,
    and the DWR dam is not already filled from an NID id.
    """
    best = None
    for index, point in points.items():
        if index in taken:
            continue
        gap = point.distance(target)
        if gap <= dist and (best is None or gap < best[0]):
            best = (gap, index)
    return None if best is None else best[1]


def _write_dugouts(folder, rows):
    """1_dugouts.csv. prepare_dams.py _write_dugouts lines 333-347."""
    if not folder or not os.path.isdir(folder):
        return
    try:
        with open(os.path.join(folder, "1_dugouts.csv"), "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["dam_id", "name", "dwr_dugout", "action", "reason"])
            for row in rows:
                writer.writerow(["{}".format(value) for value in row])
    except OSError:
        pass


def _write_field_map(folder, dam):
    """1_fields.json. prepare_dams.py _write_field_map lines 349-371.

    The boxes that have a value, including the plugin defaults. A later chain
    run reads this instead of guessing the field names again.
    """
    if not folder:
        return
    overrides = dam.get("fields") or {}
    fields = {}
    for tag in ("DWR", "NID"):
        for role in FIELD_ROLES:
            key = "{}_{}".format(tag, role)
            if key in overrides:
                value = overrides[key]
            else:
                value = FIELD_DEFAULTS.get(key)
            if value:
                fields[key] = value
    if not fields:
        return
    try:
        with open(os.path.join(folder, "1_fields.json"), "w", encoding="utf-8") as handle:
            json.dump(fields, handle, indent=1, sort_keys=True)
    except OSError:
        pass


def run(dam, work, reach):
    """Write 1_dams.gpkg (EPSG:4326) plus 1_dugouts.csv and 1_fields.json.

    DWR and NID layers come from the dam dict (``dwr``, ``nid``) or from
    ``dwr_dams.gpkg`` / ``nid.gpkg`` in the work folder. ``reach`` is accepted
    because every chain step has the same signature. This step does not use it.
    """
    from damsuite_core.screening.chain import ChainError

    del reach
    dam = dam or {}
    log = []
    dist = io.feet_or_metres(dam, "dist_ft", "dist_m", 1600.0)
    keep = inv.parse_status_list(dam.get("keep", "Intact"))
    min_h = float(dam.get("min_h_ft", 0.0) or 0.0)
    min_v = float(dam.get("min_v_af", 0.0) or 0.0)
    county = dam.get("county") or ""
    dwr_uri = io.layer_uri(dam, work, "dwr", ("dwr_dams.gpkg", "dwr.gpkg"))
    nid_uri = io.layer_uri(dam, work, "nid", ("nid.gpkg", "nid_dams.gpkg"))
    if not dwr_uri and not nid_uri:
        raise ChainError("Provide a DWR layer, an NID layer, or both.")
    dwr = _read(dwr_uri, "DWR", int(dam.get("dwr_units", 0) or 0) == 1, dam, county, log) if dwr_uri else []
    nid = _read(nid_uri, "NID", int(dam.get("nid_units", 0) or 0) == 1, dam, county, log) if nid_uri else []
    if not dwr and not nid:
        raise ChainError("Provide a DWR layer, an NID layer, or both.")

    # Match NID to DWR against every DWR record, so a NID dam whose DWR twin is
    # breached is dropped with it instead of coming back as NID only.
    # prepare_dams.py lines 210-235.
    fill, used = {}, set()
    # prepare_dams.py lines 213-217: NID id, upper case, against the DWR national id.
    nid_by_id = {record["id"].strip().upper(): j for j, (_geom, record) in enumerate(nid)}
    for i, (_geom, record) in enumerate(dwr):
        j = nid_by_id.get(record["nidref"]) if record["nidref"] else None
        if j is not None and j not in used:
            fill[i] = nid[j][1]
            used.add(j)
    n_by_id = len(fill)
    if dwr and nid:
        dwr_pts = {}
        for i, (geom, _record) in enumerate(dwr):
            if i in fill:
                continue
            dwr_pts[i] = _to_albers(geom)
        for j, (geom, _record) in enumerate(nid):
            if j in used:
                continue
            hit = _nearest(dwr_pts, _to_albers(geom), dist, fill)
            if hit is not None:
                fill[hit] = nid[j][1]
                used.add(j)

    only_text = dam.get("only_ids") or ""
    if isinstance(only_text, (list, tuple)):
        only_text = ",".join(str(item) for item in only_text)
    only = {item.strip().upper() for item in str(only_text).split(",") if item.strip()}

    def wanted(*ids):
        return not only or any(str(item).strip().upper() in only for item in ids if item not in (None, ""))

    dug = _dugout_index(dam, work)
    dug_rows = []
    if dug is not None:
        log.append(dug.summary())

    def is_dugout(geom, record, nid_id):
        if dug is None:
            return False
        point = _to_albers(geom)
        decision = dg.decide(dug, point.x(), point.y(), record.get("hz"), nid_id)
        if decision is None:
            return False
        action, sid, text = decision
        dug_rows.append((record["id"], record.get("name") or "", sid, action, text))
        if action == "exclude":
            log.append("{}: left out - {}".format(record["id"], text))
            return True
        log.append("{}: {}".format(record["id"], text))
        return False

    records, n_status, n_size, n_only = [], 0, 0, 0
    for i, (geom, record) in enumerate(dwr):
        if not inv.status_ok(record["status"], keep):
            n_status += 1
            continue
        record = dict(record)
        record["id"] = "DWR-{}".format(record["id"])
        if not wanted(record["id"], record["id"][4:], record["nidref"]):
            n_only += 1
            continue
        source, nid_id = "DWR", record["nidref"]
        if i in fill:
            other = fill[i]
            source = "DWR+NID"
            nid_id = nid_id or other["id"]
            for key in ("h", "ns", "ms", "sa", "len", "ne", "me"):
                if record[key] is None:
                    record[key] = other[key]
            if not record["name"]:
                record["name"] = other["name"]
            if not record["hz"]:
                record["hz"] = other["hz"]
        if inv.size_skip(record["h"], record["ns"] or record["ms"], min_h, min_v):
            n_size += 1
            continue
        if is_dugout(geom, record, nid_id):
            continue
        records.append((geom, record, source, nid_id))
    for j, (geom, record) in enumerate(nid):
        if j in used:
            continue
        if inv.size_skip(record["h"], record["ns"] or record["ms"], min_h, min_v):
            n_size += 1
            continue
        record = dict(record)
        record["id"] = "NID-{}".format(record["id"])
        if not wanted(record["id"], record["id"][4:]):
            n_only += 1
            continue
        if is_dugout(geom, record, record["id"][4:]):
            continue
        records.append((geom, record, "NID", record["id"][4:]))

    shared = inv.shared_volume_flags([row[1]["ms"] or row[1]["ns"] for row in records])
    n_flag = 0
    rows = []
    ids = []
    for (geom, record, source, nid_id), flag in zip(records, shared):
        entry = SF.lookup(record["id"], nid_id)
        if entry:
            n_flag += 1
            log.append("{}: flagged structure ({}): {}".format(
                record["id"], SF.short_ref(entry), SF.note(entry)))
        attrs = [
            record["id"], record["name"], source, nid_id, record["h"], record["ns"], record["ms"],
            record["sa"], record["hz"], record["status"], record["len"], "YES" if flag else "",
            entry["structure_class"] if entry else None,
            SF.note(entry) if entry else None, record.get("ma"),
            record.get("ne"), record.get("me"),
        ]
        rows.append((geom, dict(zip([name for name, _kind in OUT_FIELDS], attrs))))
        ids.append(record["id"])
    summary = (
        "{} dams written | dropped by status: {}, by size: {} | "
        "NID matched: {} ({} by ID) | flagged shared volume: {}".format(
            len(records), n_status, n_size, len(used), n_by_id, sum(shared)))
    if only:
        summary += " | not in the chosen IDs: {}".format(n_only)
    if n_flag:
        summary += " | flagged structures (no breach analysis): {}".format(n_flag)
    if dug is not None:
        summary += " | DWR dugouts left out: {}, kept with a warning: {}".format(
            sum(1 for row in dug_rows if row[3] == "exclude"),
            sum(1 for row in dug_rows if row[3] == "keep"))
    log.append(summary)
    if only and not records:
        raise ChainError(
            "None of the dams matches the chosen IDs ({}); check the ID "
            "(DWR structure ID such as 5289, or DWR-5289).".format(", ".join(sorted(only))))

    dest = io.output_path(work, "1", "OUT")
    io.write_layer(dest, "dams", io.WGS84, "point", OUT_FIELDS, rows)
    folder = os.path.dirname(dest)
    _write_field_map(folder, dam)
    if dug is not None:
        _write_dugouts(folder, dug_rows)
    return {"out": dest, "n": len(records), "dam_ids": ids, "log": log}
