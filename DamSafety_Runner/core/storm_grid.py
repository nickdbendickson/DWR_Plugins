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
                    "soils": false,                true: the curve number or the texture of every
                                                   cell from the offline pack's USDA soils and
                                                   land cover (Runner 3.210.0); or your own
                                                   {"hsg", "texture", "landcover": raster}
                    "words": []}                   any further Boann .par words, as written

With "soils" the curve number of a cell comes from its land cover (NLCD) and hydrologic soil group
by Boann's TR-55 table, and its Green-Ampt values from its surface texture (Rawls et al. 1983);
"cn" / "texture" then stand where the layers have no value. Open water and the wetland classes
need no soil group (their curve number is the same for all four); with Green-Ampt nothing soaks
in on open water. Roofs and pavement are in the curve numbers, not in the Green-Ampt values.

Losses run on ACC, FV1, NIT and (Runner 3.152.0, Boann 13.8.0) the quadtree FV1 / ACC, there
without runon; a storm with losses on another Boann engine is refused. On NIT
the deck also gets `nitfloor 1` (the thin-sheet work after Boann 12.4.0: NIT's depth floor for thin rain sheets on the slope
face rule; an earlier Boann ignores the word).
"""
import csv
import os

import numpy as np

from .lisflood import ModelError

# the offline pack's rasters (DamSafety Data soils.py) and their codes: soil group 1-4 = A-D,
# 5-7 = A/D, B/D, C/D; texture 1-11 = TEXTURES; 0 = none
SOILS_PACK = {"hsg": "SSURGO_hydrologic_group", "texture": "SSURGO_soil_texture"}
SOILS_WHAT = {"hsg": "hydrologic soil groups", "texture": "soil texture",
              "landcover": "land cover (NLCD)"}
OPEN_WATER = (11, 12)               # NLCD: water, ice
ANY_GROUP = (11, 12, 90, 95)        # NLCD classes whose curve number is the same in every group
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
    so = s.get("soils")
    if so:
        if m == "none":
            raise ModelError("storm losses: soils needs the method scs or greenampt")
        if so is not True and not isinstance(so, dict):
            raise ModelError("storm losses: soils is true (the offline pack's layers) or a table "
                             "of rasters: hsg, texture, landcover")
        if isinstance(so, dict) and not set(so) <= set(SOILS_WHAT) | {"stamp"}:
            raise ModelError("storm losses: soils names {}; it takes hsg, texture and "
                             "landcover".format(", ".join(sorted(set(so) - set(SOILS_WHAT)))))
    return s


def soils_paths(spec):
    """The rasters the checked losses `spec` reads its soils from: {"hsg", "landcover"} for scs,
    {"texture", "landcover"} for greenampt ("landcover" left out there when there is none), and
    "stamp", their size and date, so a flood is run again when a layer has changed. The spec's own
    files first, then the active offline pack's."""
    given = spec["soils"] if isinstance(spec["soils"], dict) else {}
    need = ("hsg", "landcover") if spec["method"] == "scs" else ("texture", "landcover")
    out, missing = {}, []
    for k in need:
        p = str(given.get(k) or "")
        if p and not os.path.isfile(p):
            raise ModelError("storm losses: the {} raster {} does not exist".format(
                SOILS_WHAT[k], p))
        if not p:
            from ..damsuite import suitedata as SD
            p = SD.nlcd_raster() if k == "landcover" else SD.pack_file(SOILS_PACK[k],
                                                                       kind="rasters")
        if p:
            out[k] = p
        elif k != "landcover" or spec["method"] == "scs":
            missing.append(SOILS_WHAT[k])
    if missing:
        raise ModelError(
            "storm losses from the soils layers: the offline pack in use has no {}. Run Build "
            "offline pack again (DamSafety Data 1.13.0 or newer adds the soils), or turn the "
            "option off and give one curve number or texture".format(" and no ".join(missing)))
    out["stamp"] = [[os.path.getsize(out[k]), int(os.path.getmtime(out[k]))]
                    for k in need if k in out]
    return out


def prepare(st):
    """Before a run: the losses settings checked and the soils layers found, so a missing layer
    stops the run at its start and the report and the checkpoint key name the files used."""
    if settings_storm(st) is None:
        return
    s = check_losses(st.storm_losses)
    if s and s.get("soils"):
        st.storm_losses = dict(st.storm_losses, soils=soils_paths(s))


def soils_grids(spec, dem):
    """({"cn"} or {"ga_ks", "ga_psi", "ga_dtheta"}: array on dem's grid, NaN = the run's own
    value), and a line that says what was read. dem: a Grid in the model's coordinate system."""
    from . import gdal_io
    from .metalflood import losses_prep
    if not getattr(dem, "crs_wkt", None):
        raise ModelError("storm losses from the soils layers need a DEM with a coordinate system")
    paths = soils_paths(spec)
    lc = gdal_io.read_like(paths["landcover"], dem, alg="near") if "landcover" in paths else None
    lay = gdal_io.read_like(paths["hsg" if spec["method"] == "scs" else "texture"], dem,
                            alg="near")
    lay = np.where(lay > 0, lay, np.nan)
    land = dem.valid()
    if not np.isfinite(lay[land]).any():
        raise ModelError("storm losses: the soils layers do not cover this model's area. Give one "
                         "curve number or texture instead, or a pack that covers it")
    if spec["method"] == "scs":
        g = np.where(~np.isfinite(lay) & np.isin(lc, ANY_GROUP), 4.0, lay)
        a = losses_prep.curve_numbers(lc, g)
        grids = {"cn": a}
        v, own = a[land], "curve number {:g}".format(spec["cn"])
        v = v[np.isfinite(v)]
        what = "curve number {:.0f} to {:.0f}, mean {:.1f}".format(
            v.min(), v.max(), v.mean()) if v.size else "no curve number"
    else:
        ks, psi, dth = losses_prep.green_ampt(lay, spec["saturation"])
        row = [t for t in losses_prep.TEXTURES if t[0] == spec["texture"]][0]
        if lc is not None:
            wet = np.isin(lc, OPEN_WATER)
            ks = np.where(wet, 0.0, ks)
            psi = np.where(wet, np.where(np.isfinite(psi), psi, row[2] * 10.0), psi)
            dth = np.where(wet, 0.0, dth)
        a = ks
        grids = {"ga_ks": ks, "ga_psi": psi, "ga_dtheta": dth}
        cls = np.round(lay[land & np.isfinite(lay)]).astype(int)
        n = np.bincount(cls, minlength=12)
        what = "Green-Ampt by soil texture, mostly " + " and ".join(
            losses_prep.TEXTURES[k - 1][0] for k in np.argsort(-n)[:2] if n[k])
        own = spec["texture"]
    gap = float(np.mean(~np.isfinite(a[land])))
    return grids, "Storm losses from the USDA soils layers: {}{}".format(
        what, "; {:.1f}% of the cells have no soils value and take {}".format(100.0 * gap, own)
        if gap > 0 else "")


def losses_words(workdir, name, spec, dem=None, log=None):
    """The Boann .par lines for the checked losses settings (and the melt file and the soils
    grids they name). dem: the model's Grid in its real coordinates (soils only)."""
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
    if s.get("soils"):
        if dem is None:
            raise ModelError("storm losses from the soils layers need the model's DEM")
        grids, said = soils_grids(s, dem)
        for key, a in grids.items():            # the single value above fills their no-data cells
            fn = "{}.{}.asc".format(name, key)
            g = dem.like(a)
            g.x0, g.y0 = 0.0, g.ny * g.dx       # the deck's own origin (lisflood.local_grid)
            g.write_asc(os.path.join(workdir, fn), fmt="%.4f" if key == "ga_dtheta" else "%.2f")
            out.append("{}file {}".format(key, fn))
        if log is not None:
            log(said)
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


def write(workdir, name, storm, exe, dem=None):
    """Write <name>.rain and return the .par lines for the storm and its losses. storm:
    {"rain": path, "losses": spec} (RunSettings.storm_rain / storm_losses), "log" (optional). dem:
    the model's Grid in its real coordinates."""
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
    lines += losses_words(workdir, name, storm.get("losses"), dem, storm.get("log"))
    if lf.is_gpu_subli(exe) and lines:
        lines.append("nitfloor 1")     # NIT's thin-sheet depth floor (after Boann 12.4.0; else ignored)
    return lines


def settings_storm(st, log=None):
    """The storm of a RunSettings (None when it names none)."""
    rain = getattr(st, "storm_rain", "") or ""
    lo = getattr(st, "storm_losses", None) or {}
    if not rain and not lo.get("snowmelt"):
        return None
    out = {"rain": rain, "losses": lo}
    if log is not None and lo.get("soils"):
        out["log"] = log
    return out
