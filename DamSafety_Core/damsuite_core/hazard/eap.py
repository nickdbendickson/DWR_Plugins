"""Emergency Action Plan notification list. No QGIS, no rasters.

Stage 6 of ``hazard.STAGES``. The rows are the plugin's
``DamSafety_Hazard/eap.py`` ``notification_rows`` (lines 96-165) for
structures and overtopped roads, and ``structure_priority`` (lines 76-84)
and ``hhmm`` (lines 45-50). A record is a dict. ``x`` and ``y`` stand in
for the QGIS geometry, so a row with no point is left off the list.

Not copied: lifeline and downstream-dam rows (they need the facility
evaluator), the GeoPackage, the spreadsheet, and the arrival-time raster
and contours.
"""

import re

PRIORITY_VULNERABLE = "1 - vulnerable occupants"
PRIORITY_LIFELINE = "2 - emergency response / lifeline"
_VULNERABLE_RE = re.compile(
    r"\b(school|schools|education|kindergarten|preschool|pre school|daycare|day care|child ?care|"
    r"nursery school|nursing|assisted living|basic care|care home|hospital|edu1|edu2|"
    r"res6|com6)\b", re.I)
_DRY = "Not inundated"


def hhmm(hours):
    """Hours as H:MM. A negative time keeps its sign."""
    if hours is None:
        return ""
    minutes = int(round(float(hours) * 60.0))
    sign, minutes = ("-" if minutes < 0 else ""), abs(minutes)
    return "{}{}:{:02d}".format(sign, minutes // 60, minutes % 60)


def structure_priority(record):
    """1 for a place people cannot leave on their own, 2 for a lifeline, else blank."""
    texts = " ; ".join(
        text for source in record.get("sources", ()) for text in source.get("texts", ()))
    texts = re.sub(r"[_\-/]+", " ", "{} ; {}".format(texts, record.get("occupancy") or ""))
    if _VULNERABLE_RE.search(texts):
        return PRIORITY_VULNERABLE
    if record.get("lifeline"):
        return PRIORITY_LIFELINE
    return ""


def _wet(record):
    depth = record.get("max_depth")
    return depth is not None and depth > 0 and record.get("outcome", _DRY) != _DRY


def notification_list(structures=(), roads=()):
    """Places to warn, earliest arrival first. A missing arrival is last."""
    rows = []
    for record in structures:
        if record.get("habitable") == "No":
            continue
        wet = _wet(record)
        if not wet and not record.get("cut_off"):
            continue
        if record.get("x") is None or record.get("y") is None:
            continue
        rows.append({
            "type": "Structure" if wet else "Structure - road access cut",
            "priority": structure_priority(record),
            "name": record.get("occupancy") or "",
            "arrival": record.get("arrival"),
            "arrival_hhmm": hhmm(record.get("arrival")),
            "depth": record.get("max_depth") if wet else None,
            "zone": record.get("zone") or "" if wet else "",
            "x": record["x"],
            "y": record["y"],
            "ref": "Struct {}".format(record.get("id")),
        })
    for road in roads:
        if road.get("x") is None or road.get("y") is None:
            continue
        rows.append({
            "type": "Road - closure",
            "priority": "",
            "name": road.get("name") or "unnamed road",
            "arrival": road.get("arrival"),
            "arrival_hhmm": hhmm(road.get("arrival")),
            "depth": road.get("max_depth"),
            "zone": road.get("zone") or "",
            "x": road["x"],
            "y": road["y"],
            "ref": "{:.0f} ft overtopped".format(road.get("length_ft") or 0),
        })
    rows.sort(key=lambda row: (
        row["arrival"] is None,
        row["arrival"] if row["arrival"] is not None else 0.0,
        -(row["depth"] or 0.0),
    ))
    return rows
