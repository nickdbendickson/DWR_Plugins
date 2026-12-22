"""Terrain clip per dam. One chain step, no QGIS.

Copied from ``DamSafety_Screening/algorithms/terrain_cache.py`` in DWR_Plugins
``7e7a1cc0d270059fed43919092762d06028b4fb9``.

* Elevation units and the local mosaic (``z_unit_scale``, ``dem_z_scale``,
  ``_crs_name``, ``_same_crs``, ``_cell_m``, ``local_mosaic``): lines 20-97, 159-232.
* ``_no_ground_at_centre``, ``_clip_has_ground``, ``no_terrain_hint``: lines 99-156.
* ``processAlgorithm``: lines 269-380.

Left in the plugin: the Processing parameters, progress and the QGIS
transform (an OGR transform here). The 3DEP request is
``science/terrain.fetch_3dep``, unchanged; area downloads (the Download DEM
tool, ``screening/dem_download.py``) are a separate tool whose output is
passed here as a DEM.

Sources, from the dam dict (the plugin's SRC / LOCAL / CELL / RADIUS_FT):

* ``dem``: an existing DEM file or VRT, or a folder of tiles. Clipped as the
  tool clips its local mosaic. This is the default and never downloads.
* ``local_dem``: a folder of DEM tiles (the plugin's "Local DEM folder").
* ``terrain_source = "3dep"``: USGS 3DEP. Only then, or with ``download = True``,
  does this step reach the network.

Differences from the tool, on purpose: a clip is reused only when its
sidecar (dam_<ID>.source.json) names the same DEM file(s), size and mtime,
half-width and cell; the tool reuses any clip with ground at the dam, so a
replaced DEM or a new half-width would keep the old clip. A clip with no
sidecar (written by the plugin) is reused as the tool does. When the local DEM has no ground at a
dam, the tool fetches that dam from 3DEP on its own (lines 324-350). Here
that fill happens only when ``download`` is true; otherwise the dam fails with
the tool's message, so a test or an offline run never reaches the network.
``run`` takes ``fetch=`` (terrain.fetch_3dep's signature) for a caller that
supplies its own download.
"""
import json
import os
import shutil
import tempfile

import numpy as np

from damsuite_core.screening.science import errors as er
from damsuite_core.screening.science import terrain
from damsuite_core.screening.science.warp_opts import no_overviews
from damsuite_core.screening.steps import common as cm
from damsuite_core.screening.steps import io

ALBERS = "EPSG:5070"
FT = 0.3048
US_FT = 1200.0 / 3937.0
_FT_WORDS = ("ft", "foot", "feet", "intl foot", "international foot", "ft_intl", "foot_intl")
_M_WORDS = ("m", "metre", "meter", "metres", "meters", "metre (m)")
RADIUS_FT = 5000.0
MIN_RADIUS_FT = 600.0
CELL_M = 10.0


def z_unit_scale(unit):
    """(metres per elevation unit, kind). terrain_cache.py lines 34-49."""
    u = " ".join(str(unit or "").strip().lower().replace("-", " ").replace(".", " ").split())
    if not u:
        return 1.0, ""
    if u in _M_WORDS:
        return 1.0, "m"
    squashed = u.replace(" ", "").replace("_", "")
    if ("us" in squashed or "survey" in squashed) and any(w in squashed for w in ("ft", "foot", "feet")):
        return US_FT, "us-ft"
    if u in _FT_WORDS or squashed in ("ft", "foot", "feet", "intlfoot", "ftintl", "footintl"):
        return FT, "ft"
    return 1.0, "other"


def dem_z_scale(path):
    """(metres per elevation unit, kind, unit tag) of band 1. terrain_cache.py lines 52-60."""
    ds = cm.gdal_open(path)
    try:
        unit = ds.GetRasterBand(1).GetUnitType()
    except AttributeError:
        unit = ""
    ds = None
    scale, kind = z_unit_scale(unit)
    return scale, kind, unit or ""


def _crs_name(wkt):
    from osgeo import osr
    try:
        srs = osr.SpatialReference()
        srs.ImportFromWkt(wkt)
        code = srs.GetAuthorityCode(None)
        name = srs.GetName() or "unnamed CRS"
        return "EPSG:{} {}".format(code, name) if code else name
    except Exception:
        return str(wkt)[:60] or "no CRS"


def _same_crs(a, b):
    from osgeo import osr
    if a == b:
        return True
    if not a or not b:
        return False
    try:
        sa, sb = osr.SpatialReference(), osr.SpatialReference()
        sa.ImportFromWkt(a)
        sb.ImportFromWkt(b)
        return bool(sa.IsSame(sb))
    except Exception:
        return False


def _cell_m(wkt, gt):
    from osgeo import osr
    try:
        srs = osr.SpatialReference()
        srs.ImportFromWkt(wkt)
        f = srs.GetLinearUnits() if srs.IsProjected() else 111320.0
        return abs(gt[1]) * f or None
    except Exception:
        return None


def _centre(path, half):
    """(centre window as float array, nodata) of band 1, or None when it does not open."""
    from osgeo import gdal
    ds = gdal.Open(path)
    if ds is None:
        return None
    band = ds.GetRasterBand(1)
    nd = band.GetNoDataValue()
    a = cm.read_band(band)
    ds = None
    ny, nx = a.shape[:2]
    cy, cx = ny // 2, nx // 2
    return np.asarray(a[max(0, cy - half):cy + half + 1, max(0, cx - half):cx + half + 1], dtype=float), nd


def no_ground_at_centre(path, half=1):
    """True when the 3 x 3 cells at the clip centre are all NoData. terrain_cache.py lines 99-121."""
    try:
        got = _centre(path, half)
        if got is None:
            return False
        a, nd = got
        bad = ~np.isfinite(a)
        if nd is not None:
            bad |= a == nd
        return bool(bad.all())
    except Exception:
        return False


def clip_has_ground(path):
    """True when the clip opens and has an elevation in the 3 x 3 centre cells. Lines 124-148."""
    try:
        got = _centre(path, 1)
        if got is None:
            return False
        a, nd = got
        good = np.isfinite(a)
        if nd is not None:
            good &= a != nd
        return bool(good.any())
    except Exception:
        return False


def no_terrain_hint(use_local):
    """terrain_cache.py lines 151-156."""
    if use_local:
        return ("the local DEM does not cover the dams, or the drive that holds it is not mounted; "
                "the preflight check 'Local LiDAR DEM' opens it")
    return "USGS 3DEP did not answer or has no data there; try again later, or use a local DEM folder"


def local_mosaic(tiles, vrt, log=None):
    """One VRT in metres over local tiles. terrain_cache.py lines 159-232."""
    from osgeo import gdal

    from damsuite_core.screening.science import gdalsafe as GS
    say = log or (lambda _m: None)
    groups, feet, untagged, other = [], [], [], []
    scales, cells = [], []
    for t in tiles:
        ds = cm.gdal_open(t)
        wkt = ds.GetProjection() or ""
        cells.append(_cell_m(wkt, ds.GetGeoTransform()))
        ds = None
        scale, kind, unit = dem_z_scale(t)
        scales.append(scale)
        if kind in ("ft", "us-ft"):
            feet.append("{} ({})".format(os.path.basename(t), unit))
        elif kind == "":
            untagged.append(os.path.basename(t))
        elif kind == "other":
            other.append("{} ({!r})".format(os.path.basename(t), unit))
        for g in groups:
            if _same_crs(g[0], wkt):
                g[1].append(t)
                break
        else:
            groups.append((wkt, [t]))
    if len(groups) > 1 and any(not g[0] for g in groups):
        raise RuntimeError("The local DEM folder mixes tiles with and without a CRS; give every tile "
                           "a CRS (a .prj / .aux.xml) or remove these: {}".format(
                               ", ".join(os.path.basename(t) for g in groups if not g[0] for t in g[1][:5])))
    if feet:
        say("Local DEM: {} tile(s) tagged in feet, converted to metres: {}{}".format(
            len(feet), ", ".join(feet[:5]), " ..." if len(feet) > 5 else ""))
    if untagged:
        say("WARNING: local DEM: {} tile(s) have no elevation unit tag; their elevations are assumed to be "
            "METRES (a feet DEM would be read 3.28x too high): {}{}".format(
                len(untagged), ", ".join(untagged[:5]), " ..." if len(untagged) > 5 else ""))
    if other:
        say("WARNING: local DEM: unknown elevation unit, assumed metres: {}".format(", ".join(other[:5])))
    mixed = len(groups) > 1
    if mixed:
        say("Local DEM: tiles in {} CRSs ({}), each warped to EPSG:5070 for the mosaic".format(
            len(groups), "; ".join("{} - {} tile(s)".format(_crs_name(g[0]), len(g[1])) for g in groups)))
    if not mixed and all(sc == 1.0 for sc in scales):
        GS.checked(gdal.BuildVRT(vrt, tiles), "building " + vrt)
        return vrt
    work = os.path.splitext(vrt)[0] + "_tiles"
    os.makedirs(work, exist_ok=True)
    parts = []
    res = min([c for c in cells if c] or [1.0])
    for i, (t, sc) in enumerate(zip(tiles, scales)):
        p = t
        if sc != 1.0:
            p = os.path.join(work, "{:05d}_m.vrt".format(i))
            ds = GS.checked(gdal.Translate(p, t, format="VRT", outputType=gdal.GDT_Float32,
                                           scaleParams=[[0.0, 1.0, 0.0, sc]]), "converting {} to metres".format(t))
            ds = None
            ds = gdal.Open(p, gdal.GA_Update)
            ds.GetRasterBand(1).SetUnitType("m")
            ds = None
        if mixed:
            q = os.path.join(work, "{:05d}_5070.vrt".format(i))
            GS.checked(gdal.Warp(q, p, format="VRT", dstSRS=ALBERS, resampleAlg="bilinear",
                                 xRes=res, yRes=res, targetAlignedPixels=True,
                                 dstNodata=-9999, outputType=gdal.GDT_Float32),
                       "warping {} to EPSG:5070".format(t))
            p = q
        parts.append(p)
    GS.checked(gdal.BuildVRT(vrt, parts), "building " + vrt)
    return vrt


def _remove(path):
    if os.path.exists(path):
        os.remove(path)


def _local_source(dam):
    """(tiles or None, single raster or None) from the dam dict, else (None, None)."""
    for key in ("local_dem", "dem"):
        value = dam.get(key)
        if not value:
            continue
        if os.path.isdir(str(value)):
            return terrain.list_local_tiles(str(value)), None
        return None, str(value)
    return None, None


def _stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [os.path.abspath(path), st.st_size, st.st_mtime_ns]


def source_key(tiles, single, use_local, radius, cell, z_scale=1.0):
    """What a clip was cut from: the DEM file(s) with size and mtime, the half-width and the cell.

    ``z_scale`` (metres per elevation unit of a single DEM) is part of the key
    only when it is not 1, so a clip cut from a feet DEM before the single-file
    path converted to metres (no "z_scale" in its sidecar) is cut again, while
    every metre clip keeps its key.
    """
    if not use_local:
        src = "3dep"
    elif tiles:
        src = [_stamp(t) for t in sorted(tiles)]
    else:
        src = _stamp(single)
    key = {"source": src, "radius_m": round(float(radius), 3), "cell_m": round(float(cell), 3)}
    if z_scale != 1.0:
        key["z_scale"] = round(float(z_scale), 9)
    return key


def _key_path(dst):
    return os.path.splitext(dst)[0] + ".source.json"


def same_source(dst, key):
    """True when the clip's sidecar names this source, or the clip has no sidecar (a clip the plugin wrote)."""
    try:
        with open(_key_path(dst), encoding="utf-8") as fh:
            return json.load(fh) == key
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False


def _write_key(dst, key):
    with open(_key_path(dst), "w", encoding="utf-8") as fh:
        json.dump(key, fh, sort_keys=True)


def _clip_3dep(fetch, ext, cell, out, dam_id, log, dst):
    from osgeo import gdal

    from damsuite_core.screening.science import gdalsafe as GS
    tiles = fetch(ext, cell, os.path.join(out, "_tmp"), "d{}".format(dam_id), log=log, cancel=None)
    _remove(dst)
    GS.checked(gdal.Warp(dst, tiles, dstNodata=-9999, creationOptions=["COMPRESS=DEFLATE"]),
               "mosaicking the 3DEP tiles")
    for t in tiles:
        _remove(t)


def run(dam, work, reach, fetch=None):
    """Write 2_terrain/dam_<ID>.tif (float32 metres, EPSG:5070) for every dam.

    Dams are dam["dams"] or 1_dams.gpkg. An existing clip with ground at the
    dam is reused. ``reach`` is not the clip half-width (the tool's 5,000 ft
    default unless the dam dict sets radius_ft).
    """
    from damsuite_core.screening.chain import ChainError

    del reach
    dam = dam or {}
    log = cm.Log()
    dams_uri = dam.get("dams") or io.output_file(work, "1", "OUT")
    if not dams_uri:
        raise ChainError("no dams layer for the terrain step")
    source = str(dam.get("terrain_source") or "").strip().lower()
    download = source == "3dep" or bool(dam.get("download"))
    fetch = fetch or terrain.fetch_3dep
    tiles, single = _local_source(dam)
    use_local = source != "3dep" and (bool(tiles) or bool(single))
    if not use_local and not download:
        raise ChainError("terrain: give a DEM (dam['dem'] or dam['local_dem']), or set "
                         "terrain_source = '3dep' to download one")
    if source != "3dep" and tiles is not None and not tiles:
        raise ChainError("No DEM tiles found in the local folder")
    radius = io.feet_or_metres(dam, "radius_ft", "radius_m", RADIUS_FT)
    if radius < MIN_RADIUS_FT * FT:
        raise ChainError("the clip half-width is below the tool's {:.0f} ft minimum".format(MIN_RADIUS_FT))
    cell = float(dam.get("dem_cell") or CELL_M)
    out = dam.get("demdir") or io.output_path(work, "2", "OUT")
    os.makedirs(out, exist_ok=True)

    # The mosaic VRT (and the _tiles/ folder of per-tile VRTs behind a feet or mixed-CRS
    # mosaic) is built in a scratch folder of its own, never in the clip folder: step 7 lists
    # every raster under 2_terrain as its terrain tiles, and a VRT in the DEM's own CRS beside
    # the EPSG:5070 clips failed its "One CRS" preflight gate. The scratch folder goes when the
    # step ends; the log names the tiles that went into the mosaic.
    scratch = tempfile.mkdtemp(prefix="damsuite_terrain_") if use_local else None
    try:
        return _clip_all(dam, dams_uri, tiles, single, use_local, download, fetch, radius, cell, out,
                         scratch, log)
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)


def _clip_all(dam, dams_uri, tiles, single, use_local, download, fetch, radius, cell, out, scratch, log):
    """Clip every dam from the local mosaic (built in ``scratch``) or from 3DEP. terrain.run's body."""
    from osgeo import gdal

    from damsuite_core.screening.chain import ChainError
    from damsuite_core.screening.science import gdalsafe as GS

    vrt = None
    z_scale = 1.0
    if use_local:
        if tiles:
            log.pushInfo("Building a mosaic of {} tile(s).".format(len(tiles)))
            vrt = os.path.join(scratch, "_local_mosaic.vrt")
            try:
                local_mosaic(tiles, vrt, log.pushInfo)
            except RuntimeError as exc:
                raise ChainError(str(exc))
        else:
            if not os.path.exists(single):
                raise ChainError("DEM not found: {}".format(single))
            # One raster is a one-tile mosaic: a feet-tagged DEM is converted to metres and
            # an untagged one gets the same warning as a tile in a folder, instead of being
            # clipped as it is and labelled metres (#47).
            vrt = os.path.join(scratch, "_local_single.vrt")
            try:
                z_scale = dem_z_scale(single)[0]
                local_mosaic([single], vrt, log.pushInfo)
            except RuntimeError as exc:
                raise ChainError(str(exc))

    key = source_key(tiles, single, use_local, radius, cell, z_scale=z_scale)
    dams = io.read_layer(dams_uri)
    names = dams.fields().names()
    ct = io.transformer(dams.srs, io.ALBERS)
    ok = fail = skipped = 0
    written, failed = [], {}
    total = dams.featureCount() or 1
    for i, f in enumerate(dams.features):
        dam_id = str(f["dam_id"]) if "dam_id" in names else str(f.id())
        dst = os.path.join(out, "dam_{}.tif".format(dam_id))
        if os.path.exists(dst):
            if not same_source(dst, key):
                os.remove(dst)
                log.pushInfo("Dam {} of {}: {} was clipped from another DEM, half-width or cell; clipping it "
                             "again".format(i + 1, total, dam_id))
            elif clip_has_ground(dst):
                ok += 1
                skipped += 1
                written.append(dam_id)
                log.pushInfo("Dam {} of {}: {} already cached".format(i + 1, total, dam_id))
                continue
            else:
                os.remove(dst)
                log.pushInfo("Dam {} of {}: {} had no ground at the dam; fetching it again".format(i + 1, total, dam_id))
        g = f.geometry()
        g.transform(ct)
        p = g.asPoint()
        ext = (p.x() - radius, p.y() - radius, p.x() + radius, p.y() + radius)
        try:
            if use_local:
                GS.checked(gdal.Warp(dst, vrt, **no_overviews(gdal, dict(
                    dstSRS=ALBERS, outputBounds=ext, xRes=cell, yRes=cell,
                    resampleAlg="bilinear", outputType=gdal.GDT_Float32, dstNodata=-9999,
                    creationOptions=["COMPRESS=DEFLATE"]))), "clipping the DEM")
                if no_ground_at_centre(dst):
                    if not download:
                        _remove(dst)
                        raise RuntimeError(
                            "the local DEM has no ground at the dam, and downloads are off (set download = "
                            "True to fill it from USGS 3DEP). Check the dam point, that the DEM covers it, "
                            "and that the drive holding the DEM is mounted.")
                    log.pushWarning("Dam {}: the local DEM has no ground at the dam; this dam's terrain is "
                                    "downloaded from USGS 3DEP instead".format(dam_id))
                    try:
                        _clip_3dep(fetch, ext, cell, out, dam_id, log.pushInfo, dst)
                    except terrain.Cancelled:
                        _remove(dst)
                        raise
                    except Exception as e2:
                        _remove(dst)
                        raise RuntimeError(
                            "the local DEM has no ground at the dam and the USGS 3DEP fill failed ({}). "
                            "Check the dam point, that the DEM covers it, and that the drive holding the DEM "
                            "is mounted.".format(e2))
            else:
                _clip_3dep(fetch, ext, cell, out, dam_id, log.pushInfo, dst)
            if not clip_has_ground(dst):
                _remove(dst)
                raise RuntimeError("the terrain has no ground at the dam. Check the DEM covers the dam, and that "
                                   "the drive holding a local DEM is mounted.")
            _write_key(dst, key)
            ok += 1
            written.append(dam_id)
            log.pushInfo("Dam {} of {}: {} written".format(i + 1, total, dam_id))
        except Exception as exc:
            fail += 1
            why = er.plain(exc, dam_id, "2")
            failed[dam_id] = why
            log.reportError(why if why.startswith("dam {}".format(dam_id)) else "dam {}: {}".format(dam_id, why))
    log.pushInfo("terrain cached: {} written or reused, {} skipped, {} failed".format(ok, skipped, fail))
    if ok == 0 and fail > 0:
        raise ChainError(
            "step 2: no terrain for any of the {} dam(s). The later steps need it, so the chain stops here. "
            "The errors above say why ({}). {}".format(fail, no_terrain_hint(use_local), "; ".join(
                "{}: {}".format(k, v) for k, v in sorted(failed.items()))))
    return {"out": out, "n": ok, "skipped": skipped, "failed": fail, "dam_ids": written,
            "errors": failed, "log": log.lines}


def make(fetch=None):
    """A terrain step that uses ``fetch`` for any 3DEP request (default_steps(terrain=make(f)))."""

    def step(dam, work, reach):
        return run(dam, work, reach, fetch=fetch)

    return step
