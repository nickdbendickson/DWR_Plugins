"""Classification report text. No QGIS, no map book, no PDF.

Stage 7 of ``hazard.STAGES``. The class page is ``nd_hazard.markdown``.
The structure list is ``DamSafety_Hazard/report.py`` ``report_structures``
(lines 367-381): every flooded habitable structure, and an unverified
structure only when its zone is high or judgment. Most severe first.

The map pages, the print layout, and the PDF stay in the plugin. They
need a QGIS layout and a basemap.
"""

from damsuite_core.screening.science.nd_hazard import markdown

_DRY = "Not inundated"
_RANK = {"high": 0, "judgment": 1, "low": 2}


def listed_structures(structures):
    """Structures that belong in the report, most severe first."""
    chosen = []
    for record in structures:
        if record.get("outcome") in (None, _DRY):
            continue
        habitable = record.get("habitable")
        if habitable == "Yes" or (
                habitable == "Unverified" and record.get("zone") in ("high", "judgment")):
            chosen.append(record)
    return sorted(chosen, key=lambda record: (
        _RANK.get(record.get("zone"), 3),
        -(record.get("max_depth") or 0),
        record.get("id", 0),
    ))


def structure_lines(structures):
    """One text line per listed structure: id, zone, depth, outcome."""
    lines = []
    for record in listed_structures(structures):
        depth = record.get("max_depth")
        depth_text = "" if depth is None else "{:.1f} ft".format(depth)
        lines.append("{}  {}  {}  {}".format(
            record.get("id"), record.get("zone") or "", depth_text,
            record.get("outcome") or ""))
    return lines


def class_page(classification, dam_id=""):
    """The classification page as text. ``classification`` is a ``Classification``."""
    return markdown(classification, dam_id)
