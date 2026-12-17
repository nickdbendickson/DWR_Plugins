"""One view of two habitability files that can disagree.

Structure_Review_Decisions.csv is the ReviewStore file (Struct_ID, Category).
habitable_review.json is the sign-off file (reviews -> reviewed_habitable),
schema dwr-habitable-review-v1 or damit-habitable-review-v1.

A conflict is the same structure id with yes in one file and no in the other.
Any other category is reported as not comparable. Nothing is deleted.
"""

import csv
import json
import os

YES = "yes"
NO = "no"
_YES = {"yes", "y", "true", "habitable"}
_NO = {"no", "n", "false", "not habitable", "not_habitable"}
SCHEMAS = ("dwr-habitable-review-v1", "damit-habitable-review-v1")


def _level(value):
    if isinstance(value, bool):
        return YES if value else NO
    key = str(value or "").strip().lower()
    if key in _YES:
        return YES
    if key in _NO:
        return NO
    return None


def read_csv(path):
    """{Struct_ID: level or None}. A missing file is {}."""
    if not path or not os.path.isfile(path):
        return {}
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            sid = (row.get("Struct_ID") or row.get("struct_id") or "").strip()
            if not sid:
                continue
            out[sid] = _level(row.get("Category") or row.get("reviewed_habitable"))
    return out


def read_json(path):
    """{key: level}. A missing file is {}. A bad schema raises ValueError."""
    if not path or not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or data.get("schema") not in SCHEMAS:
        raise ValueError("{} is not a habitability review".format(os.path.basename(path)))
    reviews = data.get("reviews")
    if not isinstance(reviews, dict):
        raise ValueError("{} has no reviews".format(os.path.basename(path)))
    out = {}
    for key, entry in reviews.items():
        if isinstance(entry, dict):
            out[str(key)] = _level(entry.get("reviewed_habitable"))
    return out


def conflicts(csv_levels, json_levels):
    """Rows where both files speak and they disagree. Does not pick a winner."""
    rows = []
    for key in sorted(set(csv_levels) & set(json_levels)):
        a, b = csv_levels[key], json_levels[key]
        if a is None or b is None or a == b:
            continue
        rows.append({"id": key, "csv": a, "json": b})
    return rows
