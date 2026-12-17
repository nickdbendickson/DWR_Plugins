"""ND dam class from REG_05.2026 5.2 and 5.3. No QGIS.

Stage 4 of ``hazard.STAGES``. The class is ``nd_hazard.classify``, the
pinned screening copy of the plugin rule. The highest finding wins. A
dry inventory is Low. This module does not sample a raster and it does
not write a report.

The default lethality is the ACER TM 11 charts (2D). Pass
``Settings(lethality="depth_2ft")`` for the 1D rule: a habitable
structure deeper than 2 ft is High, and a shallower wet one is Medium.
"""

from damsuite_core.screening.science.nd_hazard import Settings, classify


def dam_class(structures=(), roads=(), railroads=(), lifelines=(),
              downstream_dams=(), settings=None):
    """The pinned classification for one dam.

    Returns the ``Classification``. ``hazard_class`` is Low, Medium, or
    High. ``governing`` is every finding at that level.
    """
    return classify(
        structures, roads, railroads, lifelines, downstream_dams,
        settings or Settings(),
    )
