"""A storm on the model grid, with Boann's losses (Runner 3.147.0).

The Runner's flood is a breach hydrograph at the dam. This adds, when asked, rain on every cell
of the model domain during the same run (a concurrent storm downstream of the dam, as in a PMF
scenario), with the ground soaking up part of it (Boann's losses: SCS curve number or Green-Ampt,
ponded water soaking in, frozen ground, snowmelt, soil recovery). Off unless the run names a
storm file: without one nothing is written and no result moves.

Boann engines only (ACC, FV1 and the sub-grid local-inertial NIT): LISFLOOD-FP, ANUGA and
HEC-RAS runs refuse a storm rather than drop it.

Settings (RunSettings.storm_rain, RunSettings.storm_losses; CLI model.storm_rain,
model.storm_losses; run tool STORM_RAIN, STORM_LOSSES, STORM_CN, STORM_TEXTURE):

    storm_rain     a CSV of hour, mm/h (a header line is skipped), or a .rain file
    storm_losses   {"method": "scs" | "greenampt" | "none",
                    "cn": 75,                      scs
                    "texture": "loam",             greenampt: a USDA class (Rawls et al. 1983)
                    "saturation": 0.3,             greenampt: wetness at the start, 0-1
                    "runon": false,                greenampt: ponded water soaks in too
                    "recovery_hours": null,        dry spell after which the soil recovers
                    "frozen": "",                  restricted | limited | unlimited
                    "frozen_cap_mm": null, "frozen_until_hr": null,
                    "snowmelt": "", "swe_mm": null,  melt-rate CSV (hour, mm/h) and snow water
                    "return_frac": null,           share of the soaked-in water that comes back
                    "return_hours": null,          ... through a store of this time constant
                    "words": []}                   any further Boann .par words, as written

Losses run on ACC, FV1, NIT and (Runner 3.152.0, Boann 13.8.0) the quadtree FV1 / ACC, there
without runon; a storm with losses on another Boann engine is refused. On NIT
the deck also gets `nitfloor 1` (the thin-sheet work after Boann 12.4.0: NIT's depth floor for thin rain sheets on the slope
face rule; an earlier Boann ignores the word).
"""
import csv
import os

import numpy as np

from .lisflood import ModelError

LOSS_METHODS = ("scs", "greenampt", "none")
FROZEN = ("", "restricted", "limited", "unlimited")
# the USDA texture classes of Boann's Green-Ampt table (losses_prep.TEXTURES order), for the
# run tool's menu (no Boann import there)
TEXTURES = ("sand", "loamy sand", "sandy loam", "loam", "silt loam", "sandy clay loam",
            "clay loam", "silty clay loam", "sandy clay", "silty clay", "clay")


def read_series(path, what="storm"):
    """(t_s, mm/h) from a CSV of hour, mm/h, or from a .rain file (comment line, '<n> <unit>',
    then '<mm/h> <time>' lines)."""
    if not path or not os.path.isfile(path):
        raise ModelError("the {} file {} does not exist".format(what, path))
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) >= 2 and len(lines[1].split()) >= 1 and "," not in lines[1] and \
            lines[1].split()[-1].lower() in ("seconds", "minutes", "hours", "days"):
        from .metalflood import deckio
        try:
            t, r = deckio.read_rain(path)
        except (ValueError, IndexError) as e:
            raise ModelError("the {} file {} is not a readable .rain file ({})".format(
                what, path, e))
        return np.asarray(t, float), np.asarray(r, float) * 3.6e6
    rows = []
    for row in csv.reader(lines):
        try:
            rows.append((float(row[0]) * 3600.0, float(row[1])))
        except (ValueError, IndexError):
            if rows:
                raise ModelError("the {} file {}: '{}' is not 'hour, mm/h'".format(
                    what, path, ",".join(row)))
    if len(rows) < 2:
        raise ModelError("the {} file {} needs at least two 'hour, mm/h' rows".format(what, path))
    t = np.array([r[0] for r in rows])
    v = np.array([r[1] for r in rows])
    if np.any(np.diff(t) < 0) or np.any(v < 0):
        raise ModelError("the {} file {}: hours must go up and rates not be negative".format(
            what, path))
    return t, v


def _write_series(path, t, v, title):
    with open(path, "w", encoding="utf-8") as f:
        f.write("{}\n{} seconds\n".format(title, len(t)))
        for tv, vv in zip(t, v):
            f.write("{:.6f} {:.1f}\n".format(vv, tv))


def check_losses(spec):
    """The losses settings checked and filled in, or None for none."""
    if not spec:
        return None
    s = dict(spec)
    m = str(s.get("method") or "scs").lower()
    if m not in LOSS_METHODS:
        raise ModelError("storm losses: the method is scs, greenampt or none (got {})".format(m))
    s["method"] = m
    fz = str(s.get("frozen") or "").lower()
    if fz not in FROZEN:
        raise ModelError("storm losses: frozen is restricted, limited or unlimited")
    s["frozen"] = fz
    if s.get("runon") and m != "greenampt":
        raise ModelError("storm losses: ponded water soaking in (runon) needs greenampt")
    if s.get("return_frac") not in (None, "", 0, 0.0):
        b = float(s["return_frac"])
        if not 0.0 <= b <= 1.0:
            raise ModelError("storm losses: return_frac is 0 to 1")
        if s.get("return_hours") in (None, "") or not float(s["return_hours"]) > 0.0:
            raise ModelError("storm losses: return_frac needs return_hours (positive)")
        if m == "none" and not fz:
            raise ModelError("storm losses: return flow needs a losses method or frozen ground")
    if fz == "limited" and s.get("frozen_cap_mm") in (None, ""):
        raise ModelError("storm losses: frozen limited needs frozen_cap_mm")
    if m == "scs":
        cn = float(s.get("cn") if s.get("cn") not in (None, "") else 75.0)
        if not 1.0 <= cn <= 100.0:
            raise ModelError("storm losses: the curve number is 1 to 100")
        s["cn"] = cn
    if m == "greenampt":
        from .metalflood import losses_prep
        names = [t[0] for t in losses_prep.TEXTURES]
        tex = str(s.get("texture") or "loam").lower()
        if tex not in names:
            raise ModelError("storm losses: texture is one of {}".format(", ".join(names)))
        s["texture"] = tex
        sat = float(s.get("saturation") if s.get("saturation") not in (None, "") else 0.3)
        if not 0.0 <= sat <= 1.0:
            raise ModelError("storm losses: saturation is 0 to 1")
        s["saturation"] = sat
    return s


def losses_words(workdir, name, spec):
    """The Boann .par lines for the checked losses settings (and the melt file they name)."""
    s = check_losses(spec)
    if s is None:
        return []
    out = ["losses {}".format(s["method"])]
    if s["method"] == "scs":
        out.append("cn {:g}".format(s["cn"]))
        if s.get("recovery_hours"):
            out.append("scs_dry_h {:g}".format(float(s["recovery_hours"])))
    elif s["method"] == "greenampt":
        from .metalflood import losses_prep
        row = [t for t in losses_prep.TEXTURES if t[0] == s["texture"]][0]
        _n, ks_cmh, psi_cm, _por, eff = row
        out += ["ga_ks {:g}".format(ks_cmh * 10.0), "ga_psi {:g}".format(psi_cm * 10.0),
                "ga_dtheta {:.6g}".format(eff * (1.0 - s["saturation"]))]
        if s.get("runon"):
            out.append("runon")
        if s.get("recovery_hours"):
            out.append("ga_recover_h {:g}".format(float(s["recovery_hours"])))
    if s["frozen"]:
        out.append("frozen {}".format(s["frozen"]))
        if s.get("frozen_cap_mm") not in (None, ""):
            out.append("frozen_cap {:g}".format(float(s["frozen_cap_mm"])))
        if s.get("frozen_until_hr") not in (None, ""):
            out.append("frozen_until {:g}".format(float(s["frozen_until_hr"])))
    if s.get("snowmelt"):
        t, v = read_series(s["snowmelt"], "snowmelt")
        _write_series(os.path.join(workdir, name + ".melt"), t, v,
                      "snowmelt (mm/h) written by the Runner")
        out.append("snowmelt {}.melt".format(name))
        if s.get("swe_mm") not in (None, ""):
            out.append("swe {:g}".format(float(s["swe_mm"])))
    if s.get("return_frac") not in (None, "", 0, 0.0):
        out += ["return_frac {:g}".format(float(s["return_frac"])),
                "return_k_h {:g}".format(float(s["return_hours"]))]
    out += [str(w) for w in (s.get("words") or [])]
    return out


def write(workdir, name, storm, exe):
    """Write <name>.rain and return the .par lines for the storm and its losses. storm:
    {"rain": path, "losses": spec} (RunSettings.storm_rain / storm_losses)."""
    from . import lisflood as lf
    if not lf.is_gpu_any(exe):
        raise ModelError("a storm on the grid (storm_rain) runs on Boann engines only; this run's "
                         "engine is {}".format(lf.engine_label(exe)))
    lo = storm.get("losses")
    if lo and not (lf.is_gpu(exe) or lf.is_gpu_fv(exe) or lf.is_gpu_fv2(exe)
                   or lf.is_gpu_dg2(exe) or lf.is_gpu_subli(exe) or lf.is_gpu_quadtree(exe)):
        raise ModelError("storm losses run on Boann ACC, FV1, FV2, DG2, NIT and the quadtree "
                         "FV1 / ACC; "
                         "this run's engine is {}".format(lf.engine_label(exe)))
    if lo and lo.get("runon") and lf.is_gpu_quadtree(exe):
        raise ModelError("storm losses: ponded water soaking in (runon) does not run on the "
                         "quadtree yet (Boann 13.8.0); use Boann ACC or FV1, or turn runon off")
    lines = []
    if storm.get("rain"):
        t, v = read_series(storm["rain"])
        _write_series(os.path.join(workdir, name + ".rain"), t, v,
                      "storm on the grid (mm/h) written by the Runner")
        lines.append("rainfall {}.rain".format(name))
    lines += losses_words(workdir, name, storm.get("losses"))
    if lf.is_gpu_subli(exe) and lines:
        lines.append("nitfloor 1")     # NIT's thin-sheet depth floor (after Boann 12.4.0; else ignored)
    return lines


def settings_storm(st):
    """The storm of a RunSettings (None when it names none)."""
    rain = getattr(st, "storm_rain", "") or ""
    lo = getattr(st, "storm_losses", None) or {}
    if not rain and not lo.get("snowmelt"):
        return None
    return {"rain": rain, "losses": lo}
