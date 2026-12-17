"""Which dam-record layout a folder uses. Does not rename or rewrite it."""

import json
import os

FORMATS = {
    "damit/dam_record": "damit",
    "nd_dam_suite/dam_record": "nd",
}


def record_format(folder):
    """'damit', 'nd', or None when dam.json is missing or names neither layout."""
    path = os.path.join(folder, "dam.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return FORMATS.get(data.get("format"))
