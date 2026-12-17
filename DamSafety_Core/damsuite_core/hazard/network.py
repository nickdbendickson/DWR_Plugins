"""Lifelines and dams in series. No QGIS.

Stage 5 of ``hazard.STAGES``. Which dams are in series is
``subject.mark_subject`` and ``subject.series_dams``. A wet lifeline or an
affected downstream dam changes the class only through
``nd_hazard.classify``.

The structure self-match is not fixed. When a subject NID is given and no
record carries it, ``mark_subject`` does not fall back to the name
(``subject.py`` lines 7-10, ``elif not sid``). That dam stays in the series
list. Changing the match would change the count. It waits for a
side-by-side. ``self_match_fixed`` stays false.
"""

from damsuite_core.hazard.subject import mark_subject, series_dams
from damsuite_core.screening.science.nd_hazard import Settings, classify

self_match_fixed = False


def in_series(dams, subject_nid="", dam_name=""):
    """Dams other than the one being classified.

    The list is copied, then marked. The caller's dicts are not changed.
    """
    marked = [dict(dam) for dam in dams]
    mark_subject(marked, subject_nid, dam_name)
    return series_dams(marked)


def network_class(lifelines=(), downstream_dams=(), settings=None):
    """Class from lifelines and dams in series alone. No structures or roads."""
    return classify(
        lifelines=lifelines, downstream_dams=downstream_dams,
        settings=settings or Settings(),
    )
