"""Which downloaded dam is the one being classified.

This is the rule in DamSafety Hazard facilities.mark_subject_dam, without
QGIS. The subject, and every other record with its NID or its name, is not
a dam in series. The rule is copied, not changed: a different match would
change the dams-in-series count.

Not fixed here: when a subject NID is set and no record carries it, a record
with the same name is still counted. That is today's rule (`elif not sid`).
Changing it moves a count, so it waits for a side-by-side.
"""


def _norm(name):
    return " ".join((name or "").split()).lower()


def mark_subject(dams, subject_nid="", dam_name=""):
    """Set subject=True on the dam being classified. Returns that record, or None.

    dams is a list of dicts with nid and name. The list is mutated, as the
    Hazard function mutates its records.
    """
    sid = (subject_nid or "").strip().upper()
    target = _norm(dam_name)
    hit = None
    for dam in dams:
        dam["subject"] = False
        nid = (dam.get("nid") or "").upper()
        if sid and nid == sid:
            hit = hit or dam
        elif not sid and target and _norm(dam.get("name")) == target:
            hit = hit or dam
    if hit is None:
        return None
    hit["subject"] = True
    hit_name = _norm(hit.get("name"))
    hit_nid = (hit.get("nid") or "").upper()
    for dam in dams:
        if dam is hit:
            continue
        if hit_name and _norm(dam.get("name")) == hit_name:
            dam["subject"] = True
        elif hit_nid and (dam.get("nid") or "").upper() == hit_nid:
            dam["subject"] = True
    return hit


def series_dams(dams):
    """Dams that are not the subject. Does not drop a dam for any other reason."""
    return [d for d in dams if not d.get("subject")]
