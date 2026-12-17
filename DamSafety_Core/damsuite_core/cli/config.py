"""Build the JSON ndbreach_cli.py already accepts.

Keys match DamSafety_Runner/scripts/ndbreach_cli.py: dem, dam, breach,
scenario, layers, manning, model, output. This does not run the model.
A missing required field is a ValueError, which the desk maps to exit 2.
"""

REQUIRED = ("dam_id", "dem", "output")


def build_config(dam):
    """dam is the desk record: id, dem path, point, height, storage, method.

    max_extent_mi is passed through when the desk set it. It is not invented.
    """
    missing = [k for k in REQUIRED if not dam.get(k)]
    if missing:
        raise ValueError("runner CLI config missing: {}".format(", ".join(missing)))
    point = dam.get("point")
    model = {}
    if dam.get("tier"):
        model["tier"] = dam["tier"]
    if dam.get("cell_size_m") is not None:
        model["cell_size_m"] = dam["cell_size_m"]
    if dam.get("max_extent_mi") is not None:
        model["max_extent_mi"] = dam["max_extent_mi"]
    if dam.get("lisflood_exe"):
        model["lisflood_exe"] = dam["lisflood_exe"]
    out = {
        "dem": {"path": dam["dem"], "z_units": dam.get("z_units") or "auto"},
        "dam": {
            "dam_id": str(dam["dam_id"]),
            "name": dam.get("name") or str(dam["dam_id"]),
            "point": list(point) if point else None,
            "dam_height_ft": dam.get("height_ft"),
            "storage_top_acft": dam.get("storage_acft"),
            "top_of_dam_ft": dam.get("top_ft"),
        },
        "breach": {"method": dam.get("method") or "froehlich"},
        "model": model,
        "output": {"folder": dam["output"], "resume": bool(dam.get("resume", True))},
    }
    return out
