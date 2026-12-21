"""Breach parameters and the outflow hydrograph. One chain step, no QGIS.

Copied from ``DamSafety_Screening/algorithms/breach_hydrograph.py`` in
DWR_Plugins ``7e7a1cc0d270059fed43919092762d06028b4fb9``.

* Scenario and base fields, the parameter-source list and ``USER_PARAMS``:
  lines 20-43.
* ``_read_curve`` and ``_write_csv``: lines 142-153.
* ``processAlgorithm``: lines 155-315.
* The sentence carried forward is ``core/proposed.py`` ``PHRASE``.

Left in the plugin: the Processing parameters, the feature sink, and the
log widget. The level-pool routing is ``breach_hydro.analyze_dam``, unchanged.
``reach`` is the chain's max extent. This tool does not read it. The breach
equation stays Froehlich (2008), piping, below-pool exponent 2, unless the
dam dict sets another of the tool's own parameters.
"""
import csv
import os

import numpy as np

from damsuite_core.screening.science import breach_hydro as bh
from damsuite_core.screening.science import errors as er
from damsuite_core.screening.science.proposed import PHRASE as PROPOSED_PHRASE
from damsuite_core.screening.steps import common as cm
from damsuite_core.screening.steps import io

AF_M3 = 1233.4818375
FT_M = 0.3048
SCEN_FIELDS = [
    ("start_m", "real"), ("vw_m3", "real"), ("hb_m", "real"), ("bavg_m", "real"),
    ("bb_m", "real"), ("z", "real"), ("tf_min", "real"), ("qp_m3s", "real"),
    ("tp_min", "real"), ("qp_f95", "real"), ("qp_tr60", "real"), ("rel_m3", "real"),
    ("csv", "string"),
]
BASE_FIELDS = [
    ("base_m", "real"), ("store_af", "real"), ("brch_eq", "string"), ("brch_src", "string"),
    ("simplified", "string"), ("flow_az", "real"), ("dir_conf", "string"),
    ("brch_conf", "string"), ("brch_notes", "string"),
]
PARAM_SOURCES = [
    "Equation chosen below",
    "Fields of the dams layer (where filled; equation elsewhere)",
    "These values for every dam (fields of the dams layer still win where filled)",
]
USER_PARAMS = [
    ("bavg_m", "average breach width", "ft", FT_M),
    ("tf_s", "breach formation time", "hr", 3600.0),
    ("z", "breach side slope", "H:1V", 1.0),
    ("invert_m", "breach bottom elevation", "ft, same datum as the DEM", FT_M),
]
METHODS = list(bh.BREACH_METHODS)


class _NoFlood(Exception):
    """A pond marked no_flood = YES, or a flagged or excluded dam. No hydrograph."""


def _read_curve(path):
    with open(path, encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [float(row["elev_m"]) for row in rows], [float(row["storage_m3"]) for row in rows]


def _write_csv(path, times, discharge):
    """breach_hydrograph.py _write_csv lines 148-153. At most 600 samples, plus the peak."""
    index = np.unique(np.concatenate((
        np.linspace(0, len(times) - 1, min(len(times), 600)).astype(int),
        [int(np.argmax(discharge))])))
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time_s", "discharge_m3s"])
        for i in index:
            writer.writerow(["{:.1f}".format(times[i]), "{:.3f}".format(discharge[i])])


def _blank(fields):
    return {key: None for key, _kind in fields}


def asked_value(asked_values, key, param_source):
    """The "these values for every dam" entry for one USER_PARAMS key, or None.

    Read only for parameter source 2. A key that is absent, None or "" is
    not given. The value must be positive, except invert_m: a breach bottom
    elevation of 0 (ft, the DEM's datum) is a value, as the dams-layer
    fields path accepts it. A value that is not a number raises ValueError.
    The tool's dialog cannot express "not given" and used 0 for it, which
    dropped an invert of exactly 0; the dam dict can leave the key out.
    """
    if param_source != 2 or not asked_values:
        return None
    raw = asked_values.get(key)
    if raw is None or raw == "":
        return None
    raw = float(raw)
    if raw > 0 or key == "invert_m":
        return raw
    return None


def run(dam, work, reach):
    """Write 5_dams_breach.gpkg and 5_hydrographs/hydro_<id>_td.csv.

    Dams are 3_dams_storage.gpkg, curves are 3_stage_storage, breach points
    are 4_breach_points.gpkg when that file exists. ``reach`` is not used.
    """
    from damsuite_core.screening.chain import ChainError

    del reach
    dam = dam or {}
    dams_uri = dam.get("dams") or io.output_file(work, "3", "OUT")
    if not dams_uri:
        raise ChainError("no dams-with-storage layer (3_dams_storage.gpkg)")
    dams = io.read_layer(dams_uri)
    if not io.known_srs(dams.srs):
        raise ChainError("dams layer has no CRS; it is not treated as WGS84")
    curves = dam.get("curves") or io.output_path(work, "3", "CURVES")
    outdir = dam.get("hydrographs") or io.output_path(work, "5", "OUTDIR")
    os.makedirs(outdir, exist_ok=True)
    points_uri = dam.get("breach_points") or io.output_file(work, "4", "OUTP")
    breach_points = io.read_layer(points_uri) if points_uri else None
    mode_value = dam.get("breach_mode", 0)
    if mode_value in (0, "0", "piping"):
        mode = "piping"
    elif mode_value in (1, "1", "overtopping"):
        mode = "overtopping"
    else:
        mode = str(mode_value)
    sunny = bool(dam.get("sunny", False))
    exponent = float(dam.get("below_exp", 2.0) if dam.get("below_exp") is not None else 2.0)
    method_value = dam.get("breach_method", 0)
    if isinstance(method_value, int) or (isinstance(method_value, str) and method_value.isdigit()):
        method = METHODS[int(method_value)]
    else:
        method = str(method_value)
    param_source = int(dam.get("param_source", 0) or 0)
    log = cm.Log()
    user_fields, user_values = {}, {}
    asked_fields = dam.get("breach_fields") or {}
    asked_values = dam.get("breach_values") or {}
    layer_names = dams.fields().names()
    for key, label, unit, factor in USER_PARAMS:
        field_name = asked_fields.get(key, "") if param_source else ""
        if field_name and field_name in layer_names:
            user_fields[key] = (field_name, factor)
        elif field_name:
            log.reportError("{}: field '{}' is not in the dams layer; ignored".format(label, field_name))
        try:
            raw = asked_value(asked_values, key, param_source)
        except (TypeError, ValueError):
            log.reportError("{}: value {!r} is not a number; ignored".format(label, asked_values.get(key)))
            raw = None
        if raw is not None:
            user_values[key] = (raw * factor, "value {:g} {}".format(raw, unit.split(",")[0]))
    if param_source:
        log.pushInfo("breach parameters: " + PARAM_SOURCES[param_source] + "; fields: " +
                     (", ".join("{} <- {}".format(key, item[0]) for key, item in user_fields.items()) or "none") +
                     "; values: " + (", ".join(item[1] for item in user_values.values()) or "none"))

    by_id = {}
    if breach_points is not None:
        for feature in breach_points.features:
            by_id[str(feature["dam_id"])] = feature

    prefixes = ["td"] + (["sd"] if sunny else [])
    out_defs = list(dams.field_defs) + BASE_FIELDS
    for prefix in prefixes:
        out_defs.extend([("{}_{}".format(prefix, name), kind) for name, kind in SCEN_FIELDS])
    names = dams.fields().names()
    done = fail = skipped = 0
    rows = []
    ids = []

    for feature in dams.features:
        dam_id = str(cm.fval(feature, names, "dam_id") or feature.id())
        ids.append(dam_id)
        values = list(feature.attributes())
        extra = _blank(BASE_FIELDS)
        scenarios = {prefix: _blank(SCEN_FIELDS) for prefix in prefixes}
        notes = []
        try:
            flood, flood_why = cm.no_flood(feature, names)
            excluded, excluded_why = cm.excluded(feature, names)
            flag_entry, flag_why = cm.flagged(feature, names)
            if flag_entry:
                notes.append(flag_why)
                extra["brch_conf"] = "flagged"
                skipped += 1
                raise _NoFlood()
            if excluded:
                notes.append(excluded_why)
                extra["brch_conf"] = "excluded"
                skipped += 1
                raise _NoFlood()
            if flood:
                notes.append("no breach flood: " + flood_why)
                extra["brch_conf"] = "none"
                skipped += 1
                raise _NoFlood()
            # stor_method "none" is the failure this step's storage output writes.
            # An older curve file must not be read as this run's stage-storage.
            if str(cm.fval(feature, names, "stor_method") or "") == "none":
                raise FileNotFoundError("no stage-storage curve (tool 3 failed for this dam)")
            curve_path = os.path.join(curves, "curve_{}.csv".format(dam_id))
            if not os.path.exists(curve_path):
                raise FileNotFoundError("no stage-storage curve (tool 3 failed for this dam)")
            curve_e, curve_v = _read_curve(curve_path)
            pool = cm.fval(feature, names, "est_pool_m")
            crest = cm.fval(feature, names, "est_crest_m")
            pool = float(pool) if pool not in (None, "") else 0.0
            crest = float(crest) if crest not in (None, "") else pool + float(cm.fval(feature, names, "height_m") or 0)
            height = cm.fval(feature, names, "height_m")
            height = float(height) if height is not None else None
            maxdep = cm.fval(feature, names, "est_maxdep_m")
            maxdep = float(maxdep) if maxdep is not None else 3.0
            scale = 1.0
            if height:
                base = crest - height
            else:
                base = pool - maxdep
                notes.append("no dam height: breach depth taken from estimated max depth")
            bed = pool - maxdep

            breach = by_id.get(dam_id)
            crest_len = None
            if breach is not None and breach["crest_len_m"] not in (None, ""):
                crest_len = float(breach["crest_len_m"])
            if crest_len is None and cm.fval(feature, names, "crest_len_m"):
                crest_len = float(cm.fval(feature, names, "crest_len_m"))
            if breach is not None:
                extra["flow_az"] = breach["flow_az"]
                extra["dir_conf"] = breach["dir_conf"]

            user = {}
            for key, (field_name, factor) in user_fields.items():
                raw = cm.fval(feature, names, field_name)
                try:
                    raw = float(raw) if raw is not None else None
                except (TypeError, ValueError):
                    raw = None
                if raw is not None and (raw > 0 or key == "invert_m"):
                    user[key] = (raw * factor, "fields")
            for key, pair in user_values.items():
                user.setdefault(key, pair)
            result = bh.analyze_dam(
                curve_e, curve_v, pool, crest, base, mode, crest_len, scale,
                bed, exponent, sunny, method=method, user=user or None)
            notes += result["notes"]
            base = result["invert_m"]
            for prefix in prefixes:
                one = result[prefix]
                if "skipped" in one:
                    notes.append("{}: {}".format(prefix, one["skipped"]))
                    continue
                csv_path = os.path.join(outdir, "hydro_{}_{}.csv".format(dam_id, prefix))
                _write_csv(csv_path, one["t"], one["q"])
                scenarios[prefix] = {
                    "start_m": one["start_elev"], "vw_m3": one["vw_m3"], "hb_m": one["hb_m"],
                    "bavg_m": one["bavg_m"], "bb_m": one["bb_m"], "z": one["z"],
                    "tf_min": one["tf_s"] / 60.0, "qp_m3s": one["qp_route"],
                    "tp_min": one["tp_s"] / 60.0, "qp_f95": one["qp_f95"],
                    "qp_tr60": one["qp_tr60"], "rel_m3": one["released_m3"], "csv": csv_path,
                }
                notes += ["{}: {}".format(prefix, item) for item in one["notes"]]
            top = result["td"]
            volume = top.get("vw_m3")
            extra.update({
                "base_m": base, "brch_eq": method,
                "brch_src": top.get("src_text") or "equation {}".format(method),
                "store_af": (volume / AF_M3) if volume else None,
                "simplified": ("YES" if volume and volume / AF_M3 < 200 else "no") if volume else None,
            })
            conf = "medium"
            if str(cm.fval(feature, names, "stor_conf")) in ("low", "none") or not height:
                conf = "low"
            if str(cm.fval(feature, names, "stor_method")) == "inventory" and height:
                conf = "medium"
            extra["brch_conf"] = conf
            done += 1
        except _NoFlood:
            pass
        except Exception as exc:
            fail += 1
            notes.append("FAILED: " + er.plain(exc, dam_id, "5"))
            extra["brch_conf"] = "none"
            log.reportError("dam {}: {}".format(dam_id, exc))

        extra["brch_notes"] = "; ".join(notes)
        carried = " ".join(str(cm.fval(feature, names, key) or "") for key in ("stor_notes", "status", "source"))
        if PROPOSED_PHRASE in carried and PROPOSED_PHRASE not in extra["brch_notes"]:
            extra["brch_notes"] = PROPOSED_PHRASE + ("; " + extra["brch_notes"] if extra["brch_notes"] else "")
        values += [extra[key] for key, _kind in BASE_FIELDS]
        for prefix in prefixes:
            values += [scenarios[prefix][key] for key, _kind in SCEN_FIELDS]
        attrs = {name: value for (name, _kind), value in zip(out_defs, values)}
        rows.append((feature.geometry(), attrs))

    log.pushInfo("breach hydrographs: {} ok, {} failed".format(done, fail) + (
        ", {} with no breach flood (tool 16: nothing above the natural ground)".format(skipped) if skipped else ""))
    dest = io.output_path(work, "5", "OUT")
    io.write_layer(dest, "dams", dams.srs, "point", out_defs, rows)
    return {
        "out": dest, "hydrographs": outdir, "n": done, "failed": fail, "skipped": skipped,
        "dam_ids": ids, "log": log.lines,
    }
