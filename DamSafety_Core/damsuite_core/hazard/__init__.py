"""Hazard classification. No QGIS.

Stage 1, structures and habitability, is ``structures.py``. It samples
depth and velocity rasters and decides which structures are habitable.
Stage 2, the ACER TM-11 depth x velocity chart, is ``charts.py``. It
assigns each habitable chart point its zone and the chart summary. It
does not draw a PNG, and it does not assign an ND class or a TM 11 dam
class. The later names in STAGES are still the planned port order. Each
of those lands as its own pull request with a golden test before the
next stage starts.

1. structures (landed)
2. charts (landed: ACER TM-11 zone and summary; no PNG)
3. roads (landed: overtopping threshold and the ND road and rail class;
   no line tracing)
4. nd_class (landed: the dam class is the pinned ``nd_hazard.classify``
   result; the highest finding wins)
5. network (landed: lifelines and dams in series; the subject self-match
   is not changed)
6. eap (landed: notification list for structures and roads; no raster,
   no spreadsheet)
7. report (landed: classification page and the structure list; no map
   book and no PDF)
"""

from damsuite_core.hazard.charts import (
    COLORS, HIGH, JUDGMENT, LOW, assign_zones, chart, counts, counts_text, zone,
)
from damsuite_core.hazard.eap import hhmm, notification_list, structure_priority
from damsuite_core.hazard.nd_class import dam_class
from damsuite_core.hazard.report import class_page, listed_structures, structure_lines
from damsuite_core.hazard.network import in_series, network_class, self_match_fixed
from damsuite_core.hazard.roads import classify_rail, classify_road, overtopped
from damsuite_core.hazard.structures import (
    evaluate_structures, habitable_only, interpret, make_structure, structure_flags,
)
from damsuite_core.hazard.subject import mark_subject, series_dams

# Port order. All seven stages have a module. The map book has not.
STAGES = (
    "structures",
    "charts",
    "roads",
    "nd_class",
    "network",
    "eap",
    "report",
)

__all__ = [
    "STAGES", "mark_subject", "series_dams",
    "evaluate_structures", "habitable_only", "interpret", "make_structure",
    "structure_flags",
    "classify_rail", "classify_road", "overtopped",
    "dam_class",
    "in_series", "network_class", "self_match_fixed",
    "hhmm", "notification_list", "structure_priority",
    "class_page", "listed_structures", "structure_lines",
    "COLORS", "HIGH", "JUDGMENT", "LOW",
    "assign_zones", "chart", "counts", "counts_text", "zone",
]
