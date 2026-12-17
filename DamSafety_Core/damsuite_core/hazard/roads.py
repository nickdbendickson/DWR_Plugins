"""Roads and rail overtopping. No QGIS, no line tracing.

Stage 3 of ``hazard.STAGES``. A road or a railroad is overtopped when its
maximum depth is at least the wet threshold. The class then comes from the
pinned ``nd_hazard.road_class`` and ``rail_class`` (REG_05.2026 5.2.1.2 and
5.2.1.3). This module does not walk a road line across a depth raster.
That sampling is still ``DamSafety_Hazard/linear.py`` ``inundated_stretches``.
It does not assign the dam's ND class. That is stage 4.

The wet test is ``nd_hazard._dry`` (lines 1011-1017) inverted. The default
threshold is ``Settings.wet_ft``, 0.1 ft: any depth, less model noise.
A missing depth, a NaN, and a depth below the threshold are dry.
"""

from damsuite_core.screening.science.nd_hazard import (
    Railroad, Road, Settings, rail_class, road_class,
)

WET_FT = Settings().wet_ft


def overtopped(depth_ft, wet_ft=WET_FT):
    """True when ``depth_ft`` is a finite depth of at least ``wet_ft``."""
    try:
        depth = float(depth_ft)
    except (TypeError, ValueError):
        return False
    return depth >= wet_ft and depth == depth


def classify_road(road_id, depth_ft, aadt=None, interstate=False, private=False,
                  sole_access=False, us_state=False, wet_ft=WET_FT, settings=None):
    """Class of one overtopped road, or None when it is dry.

    Returns ``(level, reason, gap)``. ``level`` is Low, Medium, or High.
    ``gap`` is empty when the count was usable.
    """
    if not overtopped(depth_ft, wet_ft):
        return None
    road = Road(str(road_id), float(depth_ft), aadt, bool(interstate), bool(private),
                bool(sole_access), us_state=bool(us_state))
    return road_class(road, settings or Settings())


def classify_rail(rail_id, depth_ft, trains_per_day=None, passenger=False,
                  wet_ft=WET_FT, settings=None):
    """Class of one overtopped railroad, or None when it is dry."""
    if not overtopped(depth_ft, wet_ft):
        return None
    rail = Railroad(str(rail_id), float(depth_ft), trains_per_day, bool(passenger))
    return rail_class(rail, settings or Settings())
