"""GDAL side: read the (statewide) DEM into the model's metric CRS and write
GeoTIFFs. Works offline on local files, VRT mosaics included."""
import itertools
import math
import os
import threading

import numpy as np

from .grid import Grid, NODATA
from .units import FT, US_FT
from ..damsuite import gdalsafe as GS
from . import dem_zunit as ZU
from . import geotiff_crs as GCRS
from .warp_opts import no_overviews, no_vshift

GCRS.install_boann_geotiff11()

Z_AUTO, Z_FEET, Z_US_FEET, Z_METERS = "auto", ZU.FEET, ZU.US_FEET, ZU.METERS
# 3.10.89 review round 3: an explicit unit used although the raster's unit tag says otherwise
# ('Feet (the raster's unit tag is wrong)' ...). Appended: the DEM_Z indices 0-3 of saved
# parameters, rundam.json and the wizard keep their meaning.
Z_FEET_TAG_WRONG, Z_US_FEET_TAG_WRONG, Z_METERS_TAG_WRONG = (
    "feet_tag_wrong", "us_feet_tag_wrong", "meters_tag_wrong")
Z_TAG_WRONG = {Z_FEET_TAG_WRONG: Z_FEET, Z_US_FEET_TAG_WRONG: Z_US_FEET,
               Z_METERS_TAG_WRONG: Z_METERS}
Z_CHOICES = (Z_AUTO, Z_FEET, Z_US_FEET, Z_METERS, Z_FEET_TAG_WRONG, Z_US_FEET_TAG_WRONG,
             Z_METERS_TAG_WRONG)
Z_LABELS = {Z_FEET: "Feet", Z_US_FEET: "US survey feet", Z_METERS: "Meters"}
Z_LABELS.update({k: "{} (the raster's unit tag is wrong)".format(Z_LABELS[v])
                 for k, v in Z_TAG_WRONG.items()})
Z_CHOICE_LABELS = dict(Z_LABELS, **{Z_AUTO: "Detect from the raster"})   # the DEM_Z enum text
_TO_M = {Z_FEET: FT, Z_US_FEET: US_FT, Z_METERS: 1.0}

# 3.10.89: one list of unit names with Screening (core/dem_zunit.py, byte-identical there)
_FEET_NAMES = ZU.FEET_NAMES
_US_FEET_NAMES = ZU.US_FEET_NAMES
_METER_NAMES = ZU.METER_NAMES


def _gdal():
    # 3.4.1: no gdal.UseExceptions() here any more - it is process-wide and changed GDAL for
    # QGIS and the other plugins. Calls go through damsuite.gdalsafe (same errors, both modes).
    from osgeo import gdal, osr
    return gdal, osr


def _file(path):
    """The file of a QGIS raster source: 'x.tif|option:...' -> 'x.tif' (3.10.89)."""
    return str(path).split("|", 1)[0]


def base_choice(choice):
    """The unit of a DEM_Z choice: 'feet_tag_wrong' -> 'feet'; others as they are."""
    return Z_TAG_WRONG.get(choice, choice)


def z_to_m_factor(path, choice=Z_AUTO):
    """Factor that converts the DEM's elevations to metres, and how it was decided. An explicit
    choice as given; 'auto' (Detect from the raster) the unit the raster records, through
    resolve_dem_z - the rule of a model run (3.10.89: the culvert pre-check, the CLI and the
    self-test guessed feet or metres from the CRS units and the median here, so they could read
    a DEM in another unit than the run did). ValueError, naming the setting, when 'auto' finds
    no unit it can trust. A tool without that setting uses z_factor_or_guess."""
    choice = base_choice(choice)
    if choice == Z_FEET:
        return FT, "feet (chosen)"
    if choice == Z_US_FEET:
        return US_FT, "US survey feet (chosen)"
    if choice == Z_METERS:
        return 1.0, "metres (chosen)"
    got, how = resolve_dem_z(path, Z_AUTO)
    return _TO_M[got], detected_z_note(got, how)


def guess_z_from_crs(path):
    """(factor, note) by the rule of Runner 3.10.0-3.10.87 for a raster that records no unit: a
    feet (or US feet) projected CRS gives feet unless the median fits North Dakota's ground only
    as metres; any other CRS metres. Never for a model run (resolve_dem_z): only for what a tool
    without a 'DEM elevation units' setting must read anyway - a HEC-RAS terrain, the
    animation's hillshade, the HEC-RAS export of a run report older than 3.10.16 - and always
    with a warning (z_factor_or_guess)."""
    _, osr = _gdal()
    ds = GS.open_raster(_file(path))
    unit = (ds.GetRasterBand(1).GetUnitType() or "").strip()
    got = ZU.unit_choice(unit) or ZU.vertical_unit(ds)
    if got:                     # a band unit or vertical CRS the record rules did not trust
        return _TO_M[got], "{} (assumed from the raster's {})".format(
            ZU.NAMES[got], "band unit '{}'".format(unit.lower()) if unit else "vertical CRS")
    wkt = ds.GetProjection()
    lin = None
    if wkt:
        srs = osr.SpatialReference()
        srs.ImportFromWkt(wkt)
        lin = srs.GetLinearUnits() if srs.IsProjected() else None
    if lin and (abs(lin - US_FT) < 1e-7 or abs(lin - FT) < 1e-7):
        f, name = (US_FT, "US survey feet") if abs(lin - US_FT) < 1e-7 else (FT, "feet")
        med, _n = sample_median(ds)
        if med is not None and _nd_ground(med) and not _nd_ground(med * f):
            return 1.0, ("metres (assumed: the CRS is in {} but a median of {:.0f} is North "
                         "Dakota ground only as metres)").format(name, med)
        return f, "{} (assumed from the CRS's linear unit)".format(name)
    return 1.0, "metres (assumed: the CRS is not in feet)"


def z_factor_or_guess(path, choice=Z_AUTO, setting="'DEM elevation units'"):
    """(factor, how, warning) for a tool that must read the raster's values whatever it records:
    an explicit choice as given; 'auto' the unit the raster records (resolve_dem_z), else
    guess_z_from_crs - the rule before 3.10.88 - with a warning naming the unit used and
    `setting`, the tool's own way to choose it. 3.10.89 review round 3: the HEC-RAS terrain
    stopped there, naming a 'DEM elevation units' its tools do not have."""
    unit = base_choice(choice)
    name = os.path.basename(_file(path)) or str(path)
    if unit in _TO_M:
        f, how = z_to_m_factor(path, unit)
        try:
            got, rhow = recorded_z_unit(path)
        except Exception:                                # noqa - GDAL reports it on the read
            got, rhow = "", ""
        if got and not _same_family(got, unit):
            return f, how, ("{} records {} ({}), but {} is {}: read as {}, as chosen.".format(
                name, ZU.NAMES[got], rhow, setting, Z_LABELS[unit], ZU.NAMES[unit]))
        return f, how, ""
    try:
        f, how = z_to_m_factor(path, Z_AUTO)
        return f, how, ""
    except ValueError:
        pass
    got, why = recorded_z_unit(path)
    f, how = guess_z_from_crs(path)
    return f, how, ("{}: {}; its elevations are read as {}, as before Runner 3.10.88. If that is "
                    "wrong, set {}.").format(name, why or ZU.NONE_RECORDED, how, setting)


def recorded_z_unit(path):
    """(choice, how) from the elevation unit the DEM itself records - its band unit type (not
    when band 1 has a scale / offset), else a compound CRS's vertical unit, else (3.10.89) the
    Download DEM tool's own record of a USGS 3DEP download - or ("", why) when it records none
    that can be trusted. choice is Z_FEET, Z_US_FEET or Z_METERS. Never guesses from the
    horizontal CRS or the values (3.10.88). The rules are core/dem_zunit.recorded, which
    Screening's Download DEM uses for what it writes."""
    _gdal()
    ds = GS.open_raster(_file(path))                     # 3.10.89: a QGIS '|option:' source
    return ZU.recorded(ds, path)


DEM_Z_HELP = ("Set 'DEM elevation units' to Meters or Feet. Metres: the 'Download DEM' "
              "outputs (<id>_10m_5070.tif / <id>_1m_5070.tif - ND DWR ASCII_Grids_ft are "
              "converted x 0.3048 - and <id>_1m_lidar.vrt), USGS 3DEP 1 m lidar tiles, ND DWR "
              "DEM_Imagine (.img, UTM metres). Feet: the raw ND DWR QL2 ASCII_Grids_ft grids "
              "(.asc, ND State Plane feet).")


_GDAL_EDIT_UNIT = {Z_FEET: "ft", Z_US_FEET: '"US survey foot"', Z_METERS: "m"}


def _same_family(a, b):
    """Feet and US survey feet (2 ppm apart) count as one unit; metres is the other."""
    return (a == Z_METERS) == (b == Z_METERS)


def file_problem(ds, path=""):
    """Why no unit choice reads this raster's values right, or "": band 1's scale / offset (a
    run reads the raw values), a warped VRT whose vertical shift converted the values under the
    source's band unit, an old Download DEM file (dem_zunit.data_problem). 3.10.89 review round
    3: an explicit unit stops on these as 'Detect from the raster' does - before, Meters on a
    raw-feet band with scale 0.3048 read the feet as metres, and Feet on a vertical-shift VRT
    converted its metres again."""
    try:
        band = ds.GetRasterBand(1)
    except Exception:                                    # noqa - unreadable: GDAL says so later
        return ""
    return ZU.scale_offset_problem(band) or ZU.vshift_problem(ds) or ZU.data_problem(ds, path)


def _ground_verdict(med, chosen, rec):
    """Which of two readings of a DEM median is North Dakota ground: 'chosen', 'record', or
    'unclear' (both, neither, or no valid cell found)."""
    if med is None:
        return "unclear"
    c, r = _nd_ground(med * _TO_M[chosen]), _nd_ground(med * _TO_M[rec])
    if c and not r:
        return "chosen"
    if r and not c:
        return "record"
    return "unclear"


def _readings(med, a, b):
    return "{:.0f} m as {}, {:.0f} m as {}".format(med * _TO_M[a], ZU.NAMES[a],
                                                     med * _TO_M[b], ZU.NAMES[b])


def resolve_dem_z(path, choice=Z_AUTO):
    """The DEM elevation unit a model run uses, and how: "chosen", "chosen: <warning>" (an
    explicit unit used against the raster's record - the run report says so; z_how_parts), or
    "detected: ...". 'auto' (Detect from the raster): the unit the raster records
    (recorded_z_unit); ValueError naming the setting when it records none it can trust - a run
    never guesses feet or metres (3.10.88; before, 'auto' was refused even for a raster that
    records its unit).

    3.10.89: an explicit Feet / US survey feet / Meters is checked against the unit the raster
    records - a Download DEM output tagged metres run as Feet read the ground x 0.3048, and the
    ND ground check let it through above 656 m (south-west North Dakota). Feet and US survey
    feet do not stop each other (2 ppm). A raster whose values no single unit reads right
    (file_problem) stops whatever the choice. Review round 3: when the record says the other
    unit, the DEM's median decides - North Dakota ground only in the chosen unit: the choice is
    used, with a warning to correct the record; only in the recorded unit: stop, the record is
    right; both, neither or no sample: stop, naming 'Feet (the raster's unit tag is wrong)' (the
    Z_TAG_WRONG choices), the way through inside QGIS when the record is the wrong one."""
    file_ = _file(path)
    name = os.path.basename(file_) or str(path)
    _gdal()
    ds = GS.open_raster(file_)
    if choice in Z_LABELS:
        unit = base_choice(choice)
        bad = file_problem(ds, path)
        if bad:
            raise ValueError("'DEM elevation units' is {}, but {}: {}. No unit choice reads this "
                             "file right.".format(Z_LABELS[choice], name, bad))
        got, how = ZU.recorded(ds, path)
        if not got or _same_family(got, unit):
            return unit, "chosen"
        med, _n = sample_median(ds)
        ds = None
        verdict = _ground_verdict(med, unit, got)
        fix = ("gdal_edit -units {} \"{}\" (for a format GDAL cannot edit, make a GeoTIFF copy "
               "with gdal_translate and edit that)").format(_GDAL_EDIT_UNIT[unit], file_)
        if verdict == "record":
            raise ValueError(
                "'DEM elevation units' is {}, but {} records {} ({}) and its median {:.1f} is "
                "North Dakota ground only as {} ({}): set 'DEM elevation units' to {} (or "
                "'Detect from the raster').".format(
                    Z_LABELS[choice], name, ZU.NAMES[got], how, med, ZU.NAMES[got],
                    _readings(med, got, unit), Z_LABELS[got]))
        if verdict == "chosen" or choice in Z_TAG_WRONG:
            why = ("its median {:.1f} is North Dakota ground only as {} ({})".format(
                med, ZU.NAMES[unit], _readings(med, unit, got)) if verdict == "chosen" else
                "'DEM elevation units' says the tag is wrong")
            return unit, ("chosen: {} records {} ({}), but {}: read as {}, as chosen. Correct "
                          "the record so 'Detect from the raster' reads it: {}.").format(
                              name, ZU.NAMES[got], how, why, ZU.NAMES[unit], fix)
        seen = ("no valid elevation was found to check which is right" if med is None else
                "its median {:.1f} cannot tell which is right ({})".format(
                    med, _readings(med, unit, got)))
        raise ValueError(
            "'DEM elevation units' is {}, but {} records {} ({}), and {}. If the record is right, "
            "set 'DEM elevation units' to {} (or 'Detect from the raster'). If the elevations "
            "really are {}, choose '{}', or correct the record first: {}.".format(
                Z_LABELS[choice], name, ZU.NAMES[got], how, seen, Z_LABELS[got],
                ZU.NAMES[unit], Z_LABELS[{v: k for k, v in Z_TAG_WRONG.items()}[unit]], fix))
    got, how = ZU.recorded(ds, path)
    if got:
        return got, "detected: " + how
    bad = file_problem(ds, path)
    ds = None
    if bad:                     # no choice reads it right: do not send the user to one
        raise ValueError("'DEM elevation units' is 'Detect from the raster', but {}: {}. No "
                         "unit choice reads this file right.".format(name, bad))
    raise ValueError("'DEM elevation units' is 'Detect from the raster', but {}: {}. {}".format(
        name, how, DEM_Z_HELP))


def z_how_parts(how):
    """(detected, warning) of resolve_dem_z's how: "detected: ..." -> (how, ""); "chosen" ->
    ("", ""); "chosen: <warning>" -> ("", warning) - the run report's units warning."""
    how = str(how or "")
    if how.startswith("chosen: "):
        return "", how[len("chosen: "):]
    if how == "chosen":
        return "", ""
    return how, ""


def detected_z_note(choice, how):
    """The 'DEM elevations in ...' note (run log, report.json dem_elevation_units, the docx) of a
    run whose unit was detected: "metres (detected: raster unit 'm')". 3.10.89: it said
    "metres (chosen)" although the user had picked 'Detect from the raster'."""
    return "{} ({})".format(ZU.NAMES.get(choice, choice), how)


ND_GROUND_M = (200.0, 1100.0)      # North Dakota: 229 m (Pembina) to 1069 m (White Butte)


def _nd_ground(z_m):
    return ND_GROUND_M[0] <= z_m <= ND_GROUND_M[1]


def median_unit_problem(med, zc, how=""):
    """None when a DEM median `med` read in the unit `zc` is plausible North Dakota ground; else
    the message, naming the unit that does fit (3.10.89). Stops when the metres value is outside
    100-1200 m (as before), and also when the chosen reading is outside North Dakota's ground
    (200-1100 m) while the other unit's fits: a 3DEP metre DEM run as Feet (about 99-200 m),
    which passed before, and (3.10.89) a feet DEM read as metres at 1100-1200 m. `how` (the
    detection, "detected: raster unit 'm'") is named when the unit was not chosen."""
    zc = base_choice(zc)
    f = _TO_M.get(zc, 1.0)
    med_m = med * f
    alt = Z_METERS if f != 1.0 else Z_FEET
    alt_m = med * _TO_M[alt]
    bad = med_m < 100 or med_m > 1200 or (not _nd_ground(med_m) and _nd_ground(alt_m))
    if not bad:
        return None
    text = ("DEM median {:.1f} with units '{}'{} is {:.0f} m, outside the North Dakota ground "
            "range (about 230-1070 m). ").format(
                med, Z_LABELS.get(zc, zc), " ({})".format(how) if how else "", med_m)
    if _nd_ground(alt_m):
        text += ("Read as {} it is {:.0f} m, which fits: set 'DEM elevation units' to {}{}.").format(
            "metres" if alt == Z_METERS else "feet", alt_m, Z_LABELS[alt],
            " (USGS 3DEP downloads are metres)" if alt == Z_METERS else "")
        if how:
            # review round 3: that choice runs (resolve_dem_z: the values fit only it), with a
            # warning in the run report; correcting the record lets Detect read it
            text += (" The unit was read from the raster, so its record is wrong: the run goes "
                     "on as {} with a warning in its report, or correct the record "
                     "(gdal_edit -units {}) and keep 'Detect from the raster'.").format(
                         Z_LABELS[alt], _GDAL_EDIT_UNIT[alt])
    else:
        text += ("Neither feet nor metres fits: check the DEM (a nodata value that is not set, "
                 "or not this dam's DEM).")
    return text


def sample_median(ds, grid=7, win=24, size=256):
    """(median, cells) of the DEM's valid cells (finite, not its nodata value - as stored: an
    unset nodata of -3.4e38 makes the median fail the ground check, which says so) in a
    grid x grid pattern of win x win full-resolution windows spread over the whole raster -
    corners, edges and centre - else in a decimated read of the whole raster (size x size);
    (None, 0) when neither finds a valid cell. 3.10.89: the run's ND ground check read only the
    top-left 200 x 200 cells and was skipped without a word when they were nodata - a 1 m DEM
    clipped to a dam's box or warped to EPSG:5070 - so Feet ran a metre DEM x 0.3048."""
    def valid(a, nd):
        a = np.asarray(a, dtype=np.float64).ravel()
        ok = np.isfinite(a)
        if nd is not None:
            ok &= a != nd
        return a[ok]
    try:
        b = ds.GetRasterBand(1)
        nx, ny = ds.RasterXSize, ds.RasterYSize
        nd = b.GetNoDataValue()
        w, h = min(win, nx), min(win, ny)
        xs = sorted({int(round((nx - w) * i / float(grid - 1))) for i in range(grid)})
        ys = sorted({int(round((ny - h) * j / float(grid - 1))) for j in range(grid)})
        parts = [valid(b.ReadAsArray(x, y, w, h), nd) for y in ys for x in xs]
        flat = np.concatenate(parts) if parts else np.empty(0)
        if flat.size <= 10:
            flat = valid(b.ReadAsArray(0, 0, nx, ny, buf_xsize=min(nx, size),
                                       buf_ysize=min(ny, size)), nd)
    except Exception:                                    # noqa - unreadable: no sample
        flat = np.empty(0)
    if flat.size > 10:
        return float(np.median(flat)), int(flat.size)
    return None, 0


NO_SAMPLE = ("the North Dakota ground check of the elevation unit found no valid elevation in a "
             "sample of the whole DEM (check its nodata value); the unit is not checked")


def utm_epsg(lon, lat):
    """NAD83 / UTM zone N for a longitude (North Dakota: zones 13 and 14)."""
    zone = int((lon + 180.0) // 6.0) + 1
    if lat < 0 or not (1 <= zone <= 23):
        return 32600 + zone if lat >= 0 else 32700 + zone
    return 26900 + zone


# DEM resampling onto the model grid. Precedence: an explicit value (the DEM_RESAMPLE tool
# parameter / the CLI dem "resample" key) > the NDBREACH_DEM_RESAMPLE environment variable >
# DEFAULT_RESAMPLE. "average" area-averages fine terrain (e.g. 5 m to a 40 m grid), which is
# what the regression baselines use; "bilinear" samples it, which can miss channel bottoms and
# berms at coarse cells (flooded areas came out 3-40% high on the baselines).
ENV_RESAMPLE = "NDBREACH_DEM_RESAMPLE"
DEFAULT_RESAMPLE = "average"
RESAMPLE_METHODS = ("bilinear", "average", "near", "cubic", "cubicspline", "lanczos",
                    "mode", "min", "max", "med", "q1", "q3")


def check_resample(method, what="DEM resample method"):
    """`method` lower-cased if it is a GDAL warp resampling name, else ValueError."""
    m = str(method).strip().lower()
    if m not in RESAMPLE_METHODS:
        raise ValueError("{} {!r} is not one of: {}".format(what, method, ", ".join(RESAMPLE_METHODS)))
    return m


def resolve_resample(explicit=None, environ=None):
    """(method, source) for the DEM warp: source is "parameter", "environment" or "default"."""
    if explicit is not None and str(explicit).strip():
        return check_resample(explicit), "parameter"
    env = (os.environ if environ is None else environ).get(ENV_RESAMPLE, "")
    if str(env).strip():
        return check_resample(env, "{} value".format(ENV_RESAMPLE)), "environment"
    return DEFAULT_RESAMPLE, "default"


DEM_CACHE_ENTRIES = 3      # audit P3: warped DEM windows kept per GdalTerrain
# Output cells per cancel-checked warp tile. A 1 m VRT onto a 30 m planning
# grid is a small output (Absaraka ~540 cells) from a huge source; GDAL then
# reports progress only at 0 % and 100 %, so Cancel is ignored for the whole
# read. 64 cells at 30 m is ~1.9 km of 1 m source (~3.7e6 pixels) and can sit
# inside one gdal.Warp while QGIS's map canvas holds the same VRT (Job Q: ~96 s
# from Cancel to Cancelled on a first session after sudo purge; CLI of the same
# window is ~4 s). Cap also by source pixels (one USGS 3DEP COG 512-cell block)
# so the in-flight Warp is a few hundred metres of 1 m LiDAR, not 2 km.
# 3.213.1: a 46.8 km planning window at 30 m is ~1,560 cells; 17-cell tiles
# would be ~8,400 Warps. Cap the tile count so a GUI run of a huge window
# is not thousands of Warps, but keep 17-cell tiles on a default first-domain
# read (~540 cells at 30 m → 32×32 = 1,024 Warps, the Job Q/R Cancel budget).
WARP_TILE_CELLS = 64
WARP_TILE_SRC_PX = 512
WARP_MAX_TILES = 1024
# 3.215.0: how often the GUI thread pumps Qt while a live-Cancel Warp runs on a
# worker, and how long Cancel waits for a cooperative GDAL abort before the
# worker is abandoned (the cold first VRT Open never calls the Warp callback).
WARP_OFFLOAD_POLL_S = 0.05
WARP_CANCEL_JOIN_S = 0.25
# Tests force the worker-thread path without a QGIS iface / GUI thread.
_FORCE_WARP_OFFLOAD = False
# Unique /vsimem/ names so an abandoned worker cannot collide with a rerun
# of the same GdalTerrain (id(self) + pid was not unique). 3.215.0 Bugbot.
_vsimem_seq = itertools.count(1)


def warp_tile_cells(out_cell, src_cell, max_out=WARP_TILE_CELLS, max_src_px=WARP_TILE_SRC_PX):
    """Output cells per live-Cancel warp tile: never more than `max_out`, and
    never more than `max_src_px` source pixels on a side (Job R / 3.210.0)."""
    out_cell = float(out_cell)
    src_cell = float(src_cell) if src_cell and src_cell > 0 else out_cell
    by_src = max(1, int(max_src_px * src_cell / out_cell))
    return max(1, min(int(max_out), by_src))


def warp_tile_step(nx, ny, out_cell, src_cell, max_out=WARP_TILE_CELLS,
                   max_src_px=WARP_TILE_SRC_PX, max_tiles=WARP_MAX_TILES):
    """Output cells per side for a live-Cancel tiled warp.

    Starts from `warp_tile_cells` (Cancel within about 2 s on a 1 m VRT) and
    grows the tile only when that would exceed `max_tiles` Warps. A default
    ~540-cell first-domain window stays 17-cell tiles; a 46.8 km window grows
    instead of ~8,400 Warps. Headless runs never tile: they stay one Warp."""
    base = warp_tile_cells(out_cell, src_cell, max_out=max_out, max_src_px=max_src_px)
    nx = max(1, int(nx))
    ny = max(1, int(ny))
    max_tiles = max(1, int(max_tiles))
    n = ((nx + base - 1) // base) * ((ny + base - 1) // base)
    if n <= max_tiles:
        return base
    side = max(1, int(math.ceil(math.sqrt(max_tiles))))
    return max(base, int(math.ceil(nx / float(side))), int(math.ceil(ny / float(side))))


def _qt_core():
    """(QCoreApplication, QThread) or (None, None). Qt5 and Qt6 (QGIS 4)."""
    try:
        from qgis.PyQt.QtCore import QCoreApplication, QThread
        return QCoreApplication, QThread
    except Exception:
        try:
            from PyQt5.QtCore import QCoreApplication, QThread
            return QCoreApplication, QThread
        except Exception:
            try:
                from PyQt6.QtCore import QCoreApplication, QThread
                return QCoreApplication, QThread
            except Exception:
                return None, None


def _on_gui_thread():
    """True when this is the QApplication thread. False in CLI, tests, workers."""
    QCoreApplication, QThread = _qt_core()
    if QCoreApplication is None:
        return False
    app = QCoreApplication.instance()
    if app is None:
        return False
    try:
        return QThread.currentThread() is app.thread()
    except Exception:
        return False


def pump_gui_events():
    """Let QGIS see a Cancel click when the algorithm is on the GUI thread.

    QgsProcessingFeedback.isCanceled() is only updated when Qt runs the event
    loop. A blocking gdal.Warp on the main thread (QGIS 3.34 Processing dialog
    on macOS) queues the click until Warp returns, which is the Job Q 96 s
    freeze. Worker-thread runs must not call processEvents. Missing PyQt is a
    no-op (CLI, stub suite)."""
    if not _on_gui_thread():
        return
    QCoreApplication, _ = _qt_core()
    app = QCoreApplication.instance()
    if app is None:
        return
    try:
        app.processEvents()
    except Exception:
        return


def _offload_gui_warp(cancel_tiles):
    """True when a live-Cancel Warp must not run on the QGIS GUI thread.

    3.215.0: tiled Cancel (#853–#868) still left the first cold gdal.Warp of
    the project VRT on the GUI thread, so Cancel sat ~105 s (Job Q/R, macOS
    QGIS 3.34). Headless bound-method Cancel (`_cancel_tiles` False) stays
    one multithreaded Warp in-process. A worker thread, not a subprocess:
    QGIS's sys.executable on macOS is the app binary, and the same GDAL
    Warp keeps the tiled / untiled arrays identical. Tests set
    `_FORCE_WARP_OFFLOAD`."""
    if not cancel_tiles:
        return False
    if _FORCE_WARP_OFFLOAD:
        return True
    return bool(_interactive_qgis() and _on_gui_thread())


def run_off_gui_thread(fn, cancelled, cleanup=None, stop=None,
                       poll_s=WARP_OFFLOAD_POLL_S, join_s=WARP_CANCEL_JOIN_S):
    """Run `fn()` on a daemon worker; pump Qt on this thread until it finishes.

    On Cancel: set `stop` (a threading.Event the worker closes over, so
    workflow's later apply_cancel(..., None) cannot un-cancel the in-flight
    Warp), wait up to `join_s` for a cooperative abort, then abandon the
    worker, call `cleanup` (unlink /vsimem), and raise Cancelled. Headless
    callers never use this: they stay on `_warp_window` with one multithreaded
    Warp. The worker is daemon so QGIS Cancel is not a 105 s quit wait; the
    stop Event plus Unlink is the abort. A subprocess would SIGKILL instead."""
    box = {"val": None, "err": None}

    def work():
        try:
            box["val"] = fn()
        except Exception as e:
            box["err"] = e

    t = threading.Thread(target=work, name="dwr-plan-warp", daemon=True)
    t.start()
    while t.is_alive():
        pump_gui_events()
        if cancelled is not None and cancelled():
            if stop is not None:
                stop.set()
            t.join(join_s)
            if t.is_alive():
                if cleanup is not None:
                    try:
                        cleanup()
                    except Exception:
                        pass
                _raise_cancelled()
            break
        t.join(poll_s)
    if box["err"] is not None:
        raise box["err"]
    if cancelled is not None and cancelled():
        if stop is not None:
            stop.set()
        _raise_cancelled()
    return box["val"]


def _gdal_config_fns(gdal):
    """(setter, getter) for GDAL config. Off the GUI thread, thread-local so a
    worker Warp cannot leak PAM / readdir into the canvas (3.215.0 Bugbot).
    Missing thread-local bindings: no-op off the GUI thread (do not touch
    process-wide options from a worker). On the GUI thread, process-wide as
    in 3.211.0 (the in-process live-Cancel path)."""
    if not _on_gui_thread():
        setter = getattr(gdal, "SetThreadLocalConfigOption", None)
        getter = getattr(gdal, "GetThreadLocalConfigOption", None)
        if setter and getter:
            return setter, getter
        return None, None
    return gdal.SetConfigOption, gdal.GetConfigOption


def _gdal_cancel_config(gdal, src_path=None):
    """Live-Cancel Warp: PAM off so a MEM warp writes no sidecars.

    `GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR` is only for a VRT / /vsimem/
    source (Job R). A GeoTIFF whose CRS lives in .aux.xml must still be
    probed (Bugbot on #862). Restores the previous GDAL options. Off the GUI
    thread this is thread-local (3.215.0)."""
    import contextlib

    @contextlib.contextmanager
    def _ctx():
        setter, getter = _gdal_config_fns(gdal)
        if setter is None:
            yield
            return
        keys = ["GDAL_PAM_ENABLED"]
        src = (src_path or "").replace("\\", "/").lower()
        readdir = src.startswith("/vsimem/") or src.endswith(".vrt")
        if readdir:
            keys.append("GDAL_DISABLE_READDIR_ON_OPEN")
        old = {k: getter(k) for k in keys}
        setter("GDAL_PAM_ENABLED", "NO")
        if readdir:
            setter("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
        try:
            yield
        finally:
            for k, v in old.items():
                setter(k, v)
    return _ctx()


def _unshared_raster(path, tag):
    """A raster GDAL Warp can Open without sharing QGIS's handle of `path`.

    `gdal.Open` is shared: Warp of the project 1 m VRT contends with the map
    canvas (Job Q first QGIS after purge). A VRT is copied to /vsimem/ with
    absolute source paths so the mosaic grid, mixed-resolution sources and
    resampling neighbours stay those of the project VRT. A GeoTIFF is used
    as-is (the canvas holds the mosaic, not the COGs). Returns (path, owned)."""
    path = _file(path)
    gdal, _ = _gdal()
    try:
        ds = GS.open_raster(path)
    except Exception:
        return path, False
    drv = ds.GetDriver()
    short = drv.ShortName if drv is not None else ""
    ds = None
    if short != "VRT":
        return path, False
    xml_bytes = _vrt_xml_absolute_sources(path)
    if not xml_bytes:
        return path, False
    vpath = "/vsimem/dwr_plan_{}_{}_{}.vrt".format(
        os.getpid(), tag, next(_vsimem_seq))
    try:
        gdal.FileFromMemBuffer(vpath, xml_bytes)
    except Exception:
        return path, False
    return vpath, True


def _gdal_virtual_source(fname):
    """True for a GDAL virtual / URL source that must not go through os.path."""
    f = (fname or "").strip().replace("\\", "/")
    return f.startswith("/vsi") or f.startswith("http://") or f.startswith("https://") \
        or f.startswith("ftp://")


def _vrt_abs_source(fname, dirname, relative_to_vrt):
    """Resolve a VRT source for a /vsimem/ copy the way GDAL would on disk.

    relativeToVRT 1/true: path is beside the VRT file. relativeToVRT 0/false
    or omitted: an absolute path is kept; a relative path is CWD-relative and
    must not be joined to the VRT directory (Bugbot on #862)."""
    fname = (fname or "").strip()
    if not fname or _gdal_virtual_source(fname):
        return fname
    rel = str(relative_to_vrt or "0").lower() in ("1", "true")
    if rel:
        return os.path.abspath(os.path.normpath(os.path.join(dirname, fname)))
    if os.path.isabs(fname):
        return os.path.abspath(fname)
    return fname


def _vrt_xml_absolute_sources(path):
    """Project VRT XML with source paths rewritten to absolute paths.

    A /vsimem/ copy cannot use relativeToVRT. Rewrites SourceFilename and
    SourceDataset (warped VRTs). Leaves /vsicurl/ and other virtual sources
    unchanged. The mosaic definition is otherwise unchanged."""
    import xml.etree.ElementTree as ET
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    xml_text = None
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            xml_text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if xml_text is None:
        return None
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    dirname = os.path.dirname(os.path.abspath(path))
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag not in ("SourceFilename", "SourceDataset"):
            continue
        fname = (el.text or "").strip()
        if not fname:
            continue
        el.text = _vrt_abs_source(fname, dirname, el.attrib.get("relativeToVRT", "0"))
        if "relativeToVRT" in el.attrib:
            el.set("relativeToVRT", "0")
    try:
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)
    except TypeError:
        return ET.tostring(root, encoding="utf-8")


def _unlink_vsimem(path):
    if not path:
        return
    try:
        gdal, _ = _gdal()
        gdal.Unlink(path)
    except Exception:
        pass


class WarpCache:
    """Audit P3 (2026-11-07): a small LRU of warped DEM windows, so the crest window, the inflow
    window, the planning grid and the model domain are not re-warped from disk every time a
    run asks for them (a run read the same window about six times: the terrain classifier,
    the crest / toe reads, each growth pass, a clock extension, the resume load, ANUGA's bed).

    Key: (bounds snapped to the cell, cell, resample method, z factor, source nodata), so a
    window that differs by less than a cell in any edge still misses (it would warp onto other
    cell centres). The source file is identified by (path, size, mtime) when the cache is
    built; a change in any of them (another DEM, a rewritten VRT, a refilled tile) empties the
    cache before the next read, so a stale window is never handed out. Entries are returned
    as COPIES: the callers edit the array in place (lisflood.raise_crest, the crest burn,
    conditioning), and a copy of a few million floats is far cheaper than the warp.

    Pure Python / numpy: the warp itself is the `warp` callable the owner passes in."""

    def __init__(self, warp, entries=DEM_CACHE_ENTRIES, stamp=None):
        self.warp = warp                      # (bounds, cell) -> Grid
        self.entries = max(0, int(entries))
        self.stamp_fn = stamp or (lambda: None)
        self.stamp = self.stamp_fn()
        self.items = []                       # [(key, Grid)] most recent last
        self.hits = self.misses = 0

    @staticmethod
    def key_of(bounds, cell, *extra):
        c = float(cell)
        xmin, ymin, xmax, ymax = (float(b) for b in bounds)
        # the warp snaps the window to whole cells from (xmin, ymax): the same snap here
        nx = int(round((xmax - xmin) / c))
        ny = int(round((ymax - ymin) / c))
        return (round(xmin, 6), round(ymax, 6), nx, ny, round(c, 6)) + tuple(extra)

    def _fresh(self):
        s = self.stamp_fn()
        if s != self.stamp:
            self.stamp = s
            self.items = []

    def get(self, bounds, cell, *extra):
        """A copy of the cached Grid for this window, or None (the cache is checked for a
        changed source first)."""
        if self.entries <= 0:
            return None
        self._fresh()
        key = self.key_of(bounds, cell, *extra)
        for i, (k, g) in enumerate(self.items):
            if k == key:
                self.items.append(self.items.pop(i))         # most recently used last
                self.hits += 1
                return Grid(g.data.copy(), g.x0, g.y0, g.dx, g.nodata, g.crs_wkt)
        self.misses += 1
        return None

    def put(self, bounds, cell, grid, *extra):
        """Remember `grid` for this window (a copy; the caller keeps editing its own)."""
        if self.entries <= 0:
            return grid
        key = self.key_of(bounds, cell, *extra)
        self.items = [(k, g) for k, g in self.items if k != key]
        self.items.append((key, Grid(grid.data.copy(), grid.x0, grid.y0, grid.dx, grid.nodata,
                                     grid.crs_wkt)))
        while len(self.items) > self.entries:
            self.items.pop(0)
        return grid

    def read(self, bounds, cell, *extra):
        """The window from the cache, else warped and remembered."""
        g = self.get(bounds, cell, *extra)
        if g is not None:
            return g
        g = self.warp(bounds, cell)
        self.put(bounds, cell, g, *extra)
        return g

    def clear(self):
        self.items = []


def file_stamp(path):
    """(path, size, mtime ns) of a file, or (path, None, None) when it cannot be read: what the
    WarpCache watches for a changed source."""
    try:
        st = os.stat(path)
        return (path, st.st_size, getattr(st, "st_mtime_ns", st.st_mtime))
    except OSError:
        return (path, None, None)


def _live_cancel(cancel):
    """True when `cancel` can actually become True (QGIS Cancel). False for None and
    for `lambda: False`, the stand-in run_dam / preview use when no callback is given.
    A dummy is not a live cancel: planning-window warps then stay multithreaded."""
    if cancel is None:
        return False
    code = getattr(cancel, "__code__", None)
    if code is None:
        return True
    if (code.co_argcount == 0 and not code.co_freevars and not code.co_cellvars
            and code.co_names == ()
            and code.co_consts in ((False,), (None, False))):
        return False
    return True


def _interactive_qgis():
    """True in an interactive QGIS session (`iface` set): a dialog Cancel can land.

    qgis_process, processing.run from a script with no GUI, the CLI and batch
    leave iface unset. Missing qgis is a no-op (CLI, stub suite). 3.213.1."""
    try:
        import qgis.utils as qu
    except Exception:
        return False
    return getattr(qu, "iface", None) is not None


def _tile_for_cancel(cancel):
    """True when a live Cancel should warp in tiles (GUI dialog, or a test lambda).

    `_Feedback.cancel` and CLI `Progress.cancel` are bound methods wrapping
    `isCanceled()` / a flag. In headless processing.run, qgis_process, CLI and
    batch they stay False, but `_live_cancel` still treats them as live — that
    was the 3.211.0 Absaraka hang (thousands of 17-cell single-thread Warps).
    Bound methods tile only in interactive QGIS. Explicit zero-arg callbacks
    (tests, a lambda that can trip) still tile. 3.213.1."""
    if not _live_cancel(cancel):
        return False
    if getattr(cancel, "__self__", None) is not None:
        return bool(_interactive_qgis())
    return True


def apply_cancel(src, cancel):
    """Set the cooperative-cancel callback on this terrain and every wrapped inner
    source (CrestBurnTerrain.base, ConditionedTerrain.base, PatchedTerrain.inner
    and .patch, CarvedTerrain.inner). GdalTerrain._warp reads `_cancel` from the
    Warp progress callback. Pass cancel=None to clear it. A `lambda: False` dummy
    is stored as None so CLI/batch warps stay multithreaded. 3.206.0.

    `_cancel_tiles` is set only when a Cancel can really arrive from a GUI
    dialog (or an explicit test lambda). Headless `_Feedback.cancel` still
    arms `_cancel` so a click is seen between steps, but the planning DEM is
    one multithreaded Warp. 3.213.1.

    Only follows `base` / `inner` / `patch` on the instance __dict__: a MagicMock
    would otherwise grow an infinite .base.base... chain."""
    tiles = False
    if not _live_cancel(cancel):
        cancel = None
    else:
        tiles = _tile_for_cancel(cancel)
    seen = set()
    queue = [src]
    while queue:
        cur = queue.pop()
        if cur is None or id(cur) in seen:
            continue
        seen.add(id(cur))
        try:
            cur._cancel = cancel
            cur._cancel_tiles = bool(tiles and cancel)
        except Exception:                                # noqa - a mock without __dict__
            pass
        d = getattr(cur, "__dict__", None)
        if isinstance(d, dict):
            for key in ("base", "inner", "patch"):
                if key in d and d[key] is not None:
                    queue.append(d[key])


def _pixel_window(gt, bounds):
    """(col0, row0, col1, row1) of `bounds` (xmin, ymin, xmax, ymax) on geotransform `gt`."""
    xmin, ymin, xmax, ymax = bounds
    to_c = lambda x: (x - gt[0]) / gt[1] if gt[1] else 0.0
    to_r = lambda y: (y - gt[3]) / gt[5] if gt[5] else 0.0
    c0, c1 = sorted((to_c(xmin), to_c(xmax)))
    r0, r1 = sorted((to_r(ymin), to_r(ymax)))
    return c0, r0, c1, r1


def _vrt_source_paths(ds, path):
    """GeoTIFF (and other) files a VRT names, excluding the VRT itself."""
    files = [f for f in (ds.GetFileList() or []) if os.path.abspath(f) != os.path.abspath(path)]
    return files or [path]


def _bounds_in_raster_crs(ds, bounds, src_srs):
    """`bounds` (xmin, ymin, xmax, ymax) in `src_srs` mapped into the raster CRS, or
    None when the mapping cannot be trusted (caller then opens every VRT source so
    Cancel still polls). Same-CRS bounds are returned as given."""
    wkt = GCRS.projection_wkt(ds)
    if not wkt or src_srs is None:
        return None
    _, osr = _gdal()
    src = osr.SpatialReference()
    dst = osr.SpatialReference()
    try:
        if src.SetFromUserInput(str(src_srs)) != 0 or dst.ImportFromWkt(wkt) != 0:
            return None
        if hasattr(src, "SetAxisMappingStrategy"):
            src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        if src.IsSame(dst):
            return bounds
        ct = osr.CoordinateTransformation(src, dst)
        xmin, ymin, xmax, ymax = (float(v) for v in bounds)
        xs, ys = [], []
        for x, y in ((xmin, ymin), (xmin, ymax), (xmax, ymin), (xmax, ymax)):
            p = ct.TransformPoint(x, y)
            xs.append(p[0])
            ys.append(p[1])
        return (min(xs), min(ys), max(xs), max(ys))
    except Exception:                                    # noqa - open every source instead
        return None


def vrt_sources_overlapping(path, bounds, src_srs=None):
    """Source files of a VRT that overlap `bounds`. `bounds` are in `src_srs` when
    that is given (the work CRS of a GdalTerrain warp); otherwise they are in the
    VRT's CRS. A non-VRT is `[path]`. Used so Cancel can land between GeoTIFF
    opens on a cold 1 m mosaic (DWR-2801). When the CRS cannot be mapped, every
    VRT source is returned so Cancel still polls."""
    import xml.etree.ElementTree as ET
    gdal, _ = _gdal()
    ds = GS.open_raster(path)
    drv = ds.GetDriver()
    short = drv.ShortName if drv is not None else ""
    if short != "VRT":
        return [path]
    if src_srs is not None:
        mapped = _bounds_in_raster_crs(ds, bounds, src_srs)
        if mapped is None:
            return _vrt_source_paths(ds, path)
        bounds = mapped
    gt = ds.GetGeoTransform()
    c0, r0, c1, r1 = _pixel_window(gt, bounds)
    xml_text = None
    try:
        with open(path, encoding="utf-8") as fh:
            xml_text = fh.read()
    except OSError:
        xml_text = None
    if not xml_text:
        return _vrt_source_paths(ds, path)
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return _vrt_source_paths(ds, path)
    dirname = os.path.dirname(os.path.abspath(path))
    out, seen = [], set()
    for src in root.iter():
        tag = src.tag.split("}")[-1]
        if tag not in ("SimpleSource", "ComplexSource", "AveragedSource"):
            continue
        fname, dst, rel = "", None, "0"
        for child in src:
            ctag = child.tag.split("}")[-1]
            if ctag == "DstRect":
                dst = child.attrib
            elif ctag == "SourceFilename":
                fname = (child.text or "").strip()
                rel = child.attrib.get("relativeToVRT", "0")
        if not fname:
            continue
        if dst:
            xoff = float(dst.get("xOff", 0))
            yoff = float(dst.get("yOff", 0))
            xsz = float(dst.get("xSize", 0))
            ysz = float(dst.get("ySize", 0))
            if xoff + xsz < c0 or xoff > c1 or yoff + ysz < r0 or yoff > r1:
                continue
        if rel not in ("0", "false", "False") and not os.path.isabs(fname):
            full = os.path.normpath(os.path.join(dirname, fname))
        else:
            full = fname if os.path.isabs(fname) else os.path.normpath(os.path.join(dirname, fname))
        key = os.path.abspath(full)
        if key in seen:
            continue
        seen.add(key)
        out.append(full)
    return out or [path]


def _raise_cancelled():
    from .lisflood import Cancelled
    raise Cancelled("cancelled")


class GdalTerrain:
    """terrain_src for workflow.run_dam."""

    def __init__(self, dem_path, work_srs, z_choice=Z_AUTO, manning_path=None,
                 default_n=0.05, resample=None, manning_lut=None, cache_entries=None):
        gdal, _ = _gdal()
        self.dem_path = _file(dem_path)   # 3.10.89: a QGIS 'x.tif|option:...' source
        self.work_srs = work_srs          # "EPSG:26914" or WKT
        self.z_to_m, self.z_note = z_to_m_factor(dem_path, z_choice)
        self.z_check = ""            # 3.10.89: why the unit needs checking (a run report warning)
        self.manning_path = manning_path
        self.manning_lut = manning_lut       # set: the raster holds NLCD class codes
        self.default_n = default_n
        self.resample, self.resample_source = resolve_resample(resample)
        ds = GS.open_raster(self.dem_path)
        # audit: refuse an untagged terrain source instead of warping it as if it were already
        # in work_srs. A no-CRS source (an ESRI .asc carries none) warped with dstSRS=work_srs
        # lands off-map, and a hole refill of that terrain then defaults to EPSG:5070 (the
        # Edenville-Sanford 2020 storm: a 0 m pit stopped the domain below Midland). #397 caught
        # that pit downstream on the first refill; this refuses the terrain read itself, so the
        # case must tag or supply the DEM's CRS and no read is silently reprojected.
        if not GCRS.projection_wkt(ds):
            raise ValueError(
                "the terrain {0} has no coordinate system; a terrain read must not be silently "
                "reprojected or default to EPSG:5070. Tag the DEM's CRS, e.g. "
                "gdal_edit.py -a_srs EPSG:26914 {0}".format(self.dem_path))
        self.src_nodata = ds.GetRasterBand(1).GetNoDataValue()
        # audit P3: warped DEM windows, keyed by window / cell / method / z factor; a VRT's
        # own stamp changes when it is rebuilt, which is what a refill or a new mosaic does
        n = DEM_CACHE_ENTRIES if cache_entries is None else cache_entries
        self.cache = WarpCache(self._warp_dem, n, stamp=lambda: file_stamp(self.dem_path))

    def _cancelled(self, stop=None):
        if stop is not None and stop.is_set():
            return True
        c = getattr(self, "_cancel", None)
        return bool(c and c())

    def _src_cell_m(self):
        cached = getattr(self, "_src_cell_m_cached", None)
        if cached is not None:
            return cached
        try:
            cached = float(self.native_cell_m())
        except Exception:
            cached = 0.0
        self._src_cell_m_cached = cached
        return cached

    def _open_sources(self, path, bounds):
        """Overlapping VRT GeoTIFFs for `bounds`, polling Cancel between names.

        Does not Open the files (Job R: those Opens are milliseconds; the stall
        is gdal.Warp of the project VRT on the GUI thread). Returns [] when the
        mosaic cannot be parsed; Warp then uses `path` as before."""
        if self._cancelled():
            _raise_cancelled()
        try:
            files = vrt_sources_overlapping(path, bounds, src_srs=self.work_srs)
        except Exception:                                # noqa - Warp still opens them
            return []
        out = []
        for f in files:
            pump_gui_events()
            if self._cancelled():
                _raise_cancelled()
            out.append(f)
        return out

    def _warp(self, path, bounds, cell, alg, src_nodata=None):
        xmin, ymin, xmax, ymax = bounds
        nx = int(round((xmax - xmin) / cell))
        ny = int(round((ymax - ymin) / cell))
        xmax, ymin = xmin + nx * cell, ymax - ny * cell
        snapped = (xmin, ymin, xmax, ymax)
        pump_gui_events()
        if self._cancelled():
            _raise_cancelled()
        # 3.213.1: tile / vsimem / single-thread only when a GUI Cancel can land
        # (`_cancel_tiles`). Headless `_Feedback.cancel` is live for polling but
        # must stay one multithreaded Warp of the original path (Absaraka DWR-2801:
        # 17-cell tiles of a 46.8 km window were ~8,400 Warps / ~1.5 h).
        # 3.215.0: that tiled Warp still ran on the GUI thread, so the first cold
        # tile of a 1 m VRT queued Cancel for ~105 s. Interactive QGIS offloads
        # the same tiled path to a worker and abandons it on Cancel.
        tile_cancel = bool(getattr(self, "_cancel_tiles", False))
        src, is_owned = path, False
        if tile_cancel:
            self._open_sources(path, snapped)
            src, is_owned = _unshared_raster(
                path, "{}_{}".format(id(self) & 0xFFFFFFFF, os.getpid()))
        tile = warp_tile_step(nx, ny, cell, self._src_cell_m())
        owned = [src if is_owned else None]
        stop = threading.Event()

        def body():
            if tile_cancel and (nx > tile or ny > tile):
                return self._warp_tiles(src, snapped, cell, alg, src_nodata, nx, ny,
                                        tile, stop)
            return self._warp_window(src, snapped, cell, alg, src_nodata, nx, ny,
                                     stop)

        def cleanup():
            p = owned[0]
            owned[0] = None
            if p:
                _unlink_vsimem(p)

        try:
            if _offload_gui_warp(tile_cancel):
                return run_off_gui_thread(body, self._cancelled, cleanup=cleanup,
                                          stop=stop)
            return body()
        finally:
            cleanup()

    def _warp_tiles(self, path, bounds, cell, alg, src_nodata, nx, ny, step=None,
                    stop=None):
        """Warp `bounds` as output tiles so Cancel is polled between them.

        A 30 m planning grid of a 10 mi window is ~500 cells: GDAL treats that as
        one chunk, so its Warp callback fires only at 0 % and 100 % while it
        reads the 1 m VRT (DWR-2801: ~100 s cold, 0.2 s from WarpCache). Tiles
        are sized by source pixels (3.210.0) so a 1 m→30 m tile is ~17 cells,
        not 64 (~2 km of 1 m source). Live Cancel Warps a private copy of the
        project VRT (same mosaic, not a subset of GeoTIFFs) so mixed-resolution
        sources and resampling neighbours at tile seams stay as a single Warp
        of that VRT. Qt events are pumped so a GUI-thread Cancel click lands."""
        xmin, ymin, xmax, ymax = bounds
        a = np.full((ny, nx), np.nan)
        wkt = None
        if step is None:
            step = warp_tile_step(nx, ny, cell, self._src_cell_m())
        for i0 in range(0, ny, step):
            for j0 in range(0, nx, step):
                pump_gui_events()
                if self._cancelled(stop):
                    _raise_cancelled()
                i1 = min(i0 + step, ny)
                j1 = min(j0 + step, nx)
                tile_bounds = (xmin + j0 * cell, ymax - i1 * cell,
                               xmin + j1 * cell, ymax - i0 * cell)
                g = self._warp_window(path, tile_bounds, cell, alg, src_nodata,
                                      j1 - j0, i1 - i0, stop)
                a[i0:i1, j0:j1] = g.data
                wkt = g.crs_wkt
        return Grid(a, xmin, ymax, cell, crs_wkt=wkt)

    def _warp_window(self, path, bounds, cell, alg, src_nodata, nx, ny, stop=None):
        gdal, _ = _gdal()
        xmin, ymin, xmax, ymax = bounds
        # 3.10.43: from the full-resolution data, never the source's overviews (core/warp_opts).
        # 3.10.89: the values as stored (no vertical shift): read() applies z_to_m once - GDAL's
        # default shift turned a feet compound-CRS DEM into metres when the work CRS is 2D, and
        # z_to_m then converted it again (1300 ftUS read as 120.8 m, not 396.2 m)
        # 3.206.0: Warp callback returns 0 when Cancel is down so a 1 m VRT of a large
        # planning window (DWR-2801) stops in about a second, not after the whole warp.
        # 3.209.0: the callback still does not fire during source opens or a one-chunk
        # resample of a small output; `_open_sources` and `_warp_tiles` cover those.
        # 3.211.0: live Cancel Warps a /vsimem/ copy of the project VRT (same
        # mosaic, not shared with the canvas), tiles by source pixels, pumps Qt
        # events between tiles, and sets GDAL_DISABLE_READDIR_ON_OPEN / PAM off.
        # 3.215.0: `_warp` runs this on a worker when a GUI Cancel can land, so
        # the first cold VRT Open does not pin the Qt thread.
        kw = dict(
            format="MEM", dstSRS=self.work_srs, outputBounds=(xmin, ymin, xmax, ymax),
            width=nx, height=ny, resampleAlg=alg, dstNodata=NODATA,
            outputType=gdal.GDT_Float32, srcNodata=src_nodata, multithread=True)
        cb = None
        if getattr(self, "_cancel_tiles", False):
            # A progress callback on a multithreaded Warp can ignore the abort (or
            # deadlock) until workers finish; a GUI Cancel has to run on one thread.
            # Dummy `lambda: False` never sets `_cancel` (apply_cancel). Headless
            # `_Feedback.cancel` sets `_cancel` but not `_cancel_tiles`, so CLI /
            # qgis_process / processing.run keep multithread=True and one Warp.
            # Interactive QGIS (iface) tiles and stays single-threaded — the
            # DWR-2801 hang. Multithreaded abort was not confirmed on macOS.
            # Pass callback both on WarpOptions and on gdal.Warp: QGIS 3.34's SWIG
            # WarpOptions has dropped the progress pointer, so Cancel sat until the
            # whole 1 m VRT warp finished (~108 s).
            kw["multithread"] = False
            cb = lambda complete, message, data: 0 if self._cancelled(stop) else 1
            kw["callback"] = cb
        opts = gdal.WarpOptions(**no_vshift(gdal, no_overviews(gdal, kw)))
        try:
            import contextlib
            cfg = _gdal_cancel_config(gdal, path) if cb is not None else contextlib.nullcontext()
            with cfg:
                if cb is not None:
                    try:
                        out = gdal.Warp("", path, options=opts, callback=cb)
                    except TypeError:
                        out = gdal.Warp("", path, options=opts)
                else:
                    out = gdal.Warp("", path, options=opts)
        except RuntimeError as e:
            if self._cancelled(stop):
                import warnings
                warnings.warn("GdalTerrain._warp: GDAL error at Cancel: {}".format(e),
                              RuntimeWarning, stacklevel=2)
                _raise_cancelled()
            raise
        if out is None:
            if self._cancelled(stop):
                _raise_cancelled()
            out = GS.checked(out, "warping {}".format(path))
        if self._cancelled(stop):
            _raise_cancelled()
        a = out.GetRasterBand(1).ReadAsArray().astype(np.float64)
        if self._cancelled(stop):
            _raise_cancelled()
        a[a == NODATA] = np.nan
        return Grid(a, xmin, ymax, cell, crs_wkt=out.GetProjection())

    def native_cell_m(self):
        """The DEM's own cell size in metres (3.10.31: ANUGA's bed is read at it). A
        geographic raster's degrees are converted at its centre latitude."""
        gdal, osr = _gdal()
        ds = GS.open_raster(self.dem_path)
        gt = ds.GetGeoTransform()
        px = min(abs(gt[1]), abs(gt[5]))
        wkt = GCRS.projection_wkt(ds)
        if not wkt:
            return float(px)
        srs = osr.SpatialReference()
        srs.ImportFromWkt(wkt)
        if srs.IsGeographic():
            lat = gt[3] + gt[5] * ds.RasterYSize / 2.0
            return float(px * 111320.0 * max(math.cos(math.radians(lat)), 0.1))
        return float(px * (srs.GetLinearUnits() or 1.0))

    def _warp_dem(self, bounds, cell):
        """The DEM window in metres (z_to_m applied once); what the cache stores."""
        g = self._warp(self.dem_path, bounds, cell, self.resample, self.src_nodata)
        g.data = g.data * self.z_to_m
        return g

    def read(self, bounds, cell):
        # audit P3: the cache key carries the method, the z factor and the source nodata too, so
        # a GdalTerrain whose resample or unit is changed after a read never gets an old window
        return self.cache.read(bounds, cell, self.resample, float(self.z_to_m), self.src_nodata)

    def read_average(self, bounds, cell):
        """3.20.11 (the dam point check, core/dam_point_check.read_grids): the DEM window with
        GDAL average resampling whatever the run's resample method, so a bilinear, cubic or
        lanczos choice never changes the flat-water test or the crest heights. Not kept in the
        run's window cache (the check's 2.2 km windows would push the run's own out)."""
        g = self._warp(self.dem_path, bounds, cell, "average", self.src_nodata)
        g.data = g.data * self.z_to_m
        return g

    def manning(self, bounds, cell):
        if not self.manning_path:
            return None
        g = self._warp(self.manning_path, bounds, cell, "near")
        if self.manning_lut:
            from . import nd_data
            lut = dict(self.manning_lut)
            lut["default"] = self.default_n
            counts = {}
            g.data = nd_data.nlcd_to_manning(g.data, lut, counts)
            self._record_manning_coverage(counts)      # H9: reporting only, n unchanged
            return g
        bad = ~np.isfinite(g.data) | (g.data <= 0) | (g.data > 1.0)
        g.data[bad] = self.default_n
        return g

    def _record_manning_coverage(self, counts):
        """H9: keep the coverage of the land-cover read with the most cells (the largest /
        final model domain), so the run report can state how many cells took the default n
        because the raster did not cover them. Does not touch any n value."""
        if not counts:
            return
        prev = getattr(self, "_manning_cov", None)
        if prev is None or counts.get("total_cells", 0) >= prev.get("total_cells", 0):
            self._manning_cov = dict(counts)

    def manning_coverage(self):
        """H9: the recorded land-cover coverage (total_cells, default_cells, nodata_cells,
        default_n), or None when n did not come from a land-cover raster."""
        return getattr(self, "_manning_cov", None)


def horizontal_wkt(text):
    """The WKT of a CRS (any SetFromUserInput text) without its vertical part, or `text` when it
    has none or cannot be read: 'NAD83 / North Dakota North (ft) + NAVD88 height (ftUS)' ->
    'NAD83 / North Dakota North (ft)'."""
    _, osr = _gdal()
    s = osr.SpatialReference()
    try:
        if s.SetFromUserInput(str(text)) != 0 or not s.IsCompound():
            return text
        if hasattr(s, "StripVertical"):                  # GDAL 3.6+
            s.StripVertical()
            return s.ExportToWkt()
        h = osr.SpatialReference()                       # older GDAL: the PROJCS / GEOGCS node
        for node in ("PROJCS", "GEOGCS"):
            wkt = s.ExportToWkt()
            i = wkt.find(node + "[")
            if i < 0:
                continue
            depth, j = 0, i
            for j in range(i, len(wkt)):
                depth += {"[": 1, "]": -1}.get(wkt[j], 0)
                if depth == 0 and wkt[j] == "]":
                    break
            if h.ImportFromWkt(wkt[i:j + 1]) == 0:
                return h.ExportToWkt()
    except Exception:                                    # noqa - not a CRS: as given
        return text
    return text


# 3.146.0 (2026-12-07 CRS and units review): the unit of a result raster, by its file name, written
# as the band's unit type. The Runner's results are in feet, ft/s and hours while Boann's own
# GeoTIFFs of the same flood are in metres and say so; a feet raster with no unit said nothing,
# and DamSafety Hazard had to judge it from the file name. The names are workflow.py's
# (FINAL_NAMES, the "Baseline " copies, INCREMENT_NAMES, PEAK_DV_NAME, QA_NAMES); any other raster
# this writer makes (a conditioned DEM, a Manning grid) is left without a unit, as before.
RESULT_UNITS = (("d x v (max).tif", "ft2/s"), ("incremental wse rise (max).tif", "ft"),
                ("depth (max).tif", "ft"), ("wse (max).tif", "ft"), ("velocity (max).tif", "ft/s"),
                ("arrival time.tif", "h"), ("hmax_ft.tif", "ft"), ("wsemax_ft.tif", "ft"),
                ("vmax_fps.tif", "ft/s"), ("arr_hr.tif", "h"))


def result_unit(path):
    """'ft', 'ft/s', 'ft2/s' or 'h' for a Runner result raster's file name ('Depth (Max).tif',
    'Baseline WSE (Max).tif', 'Incremental Depth (Max).tif' ...), else ''."""
    name = os.path.basename(str(path or "")).lower()
    for end, unit in RESULT_UNITS:
        if name.endswith(end):
            return unit
    return ""


def tag_result_unit(path):
    """Write result_unit(path) as band 1's unit type. Values are not touched. Returns the unit
    ('' when the name is not a result raster or the file cannot be updated - never raises)."""
    unit = result_unit(path)
    if not unit or not os.path.isfile(str(path)):
        return ""
    try:
        gdal, _ = _gdal()
        ds = GS.open_raster(path, update=True)
        ds.GetRasterBand(1).SetUnitType(unit)
        ds.FlushCache()
        ds = None
    except Exception:                                    # noqa - a label only
        return ""
    return unit


class GeoTiffWriter:
    """writer for workflow.run_dam: writes the grid in the model CRS, then
    (optionally) re-projects it to the DEM's CRS with nearest-neighbour.

    3.10.89 review round 3: in the horizontal part of those CRSs only. Depth, velocity, WSE and
    arrival are written as computed; a compound target CRS (the DEM's 'ND North (ft) + NAVD88
    height (ftUS)') labelled them with a vertical unit they are not in, and a later warp of the
    file without -novshift (DamSafety Hazard's reproject_raster, QGIS's Warp) rescaled them by
    that unit - depths x 0.3048. Main's writer had scaled them x 3.28 on the way in instead."""

    def __init__(self, work_srs, target_srs=None, target_res=None):
        self.work_srs = work_srs
        self.target_srs = target_srs
        self.target_res = target_res

    def __call__(self, grid, path):
        gdal, osr = _gdal()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".work.tif" if self.target_srs else path
        drv = gdal.GetDriverByName("GTiff")
        if os.path.exists(tmp):
            drv.Delete(tmp)
        ds = GS.checked(drv.Create(tmp, grid.nx, grid.ny, 1, gdal.GDT_Float32,
                                   options=GCRS.create_options(
                                       "COMPRESS=DEFLATE", "TILED=YES", "PREDICTOR=3")),
                        "creating {}".format(tmp))
        ds.SetGeoTransform((grid.x0, grid.dx, 0.0, grid.y0, 0.0, -grid.dx))
        srs = osr.SpatialReference()
        srs.SetFromUserInput(horizontal_wkt(self.work_srs))
        GCRS.set_srs(ds, srs)
        b = ds.GetRasterBand(1)
        b.SetNoDataValue(NODATA)
        a = np.where(np.isfinite(grid.data), grid.data, NODATA).astype(np.float32)
        b.WriteArray(a)
        b.FlushCache()
        ds = None
        if self.target_srs:
            if os.path.exists(path):
                drv.Delete(path)
            kw = dict(dstSRS=horizontal_wkt(self.target_srs), resampleAlg="near", srcNodata=NODATA,
                      dstNodata=NODATA,
                      creationOptions=GCRS.create_options("COMPRESS=DEFLATE", "TILED=YES"))
            if self.target_res:
                kw.update(xRes=self.target_res, yRes=self.target_res)
            # 3.10.89: metres stay metres in a compound target CRS (no vertical shift)
            GS.checked(gdal.Warp(path, tmp, options=gdal.WarpOptions(**no_vshift(gdal, kw))),
                       "reprojecting {}".format(path))
            # Warp copies DWR_SRS_WKT from the work file (the model CRS). Rewrite it
            # to the output CRS so a later restore cannot put the work CRS on this file.
            GCRS.stamp_file(path, horizontal_wkt(self.target_srs))
            drv.Delete(tmp)
        tag_result_unit(path)            # 3.146.0: 'ft', 'ft/s', 'h' on the result rasters
        return path


def same_crs(wkt_a, wkt_b):
    _, osr = _gdal()
    a, b = osr.SpatialReference(), osr.SpatialReference()
    try:
        a.SetFromUserInput(wkt_a)
        b.SetFromUserInput(wkt_b)
        return bool(a.IsSame(b))
    except Exception:
        return False


def linear_unit_m(wkt):
    """Metres per CRS unit, or None for geographic CRSs."""
    if not wkt:
        return None
    _, osr = _gdal()
    s = osr.SpatialReference()
    try:
        s.SetFromUserInput(wkt)
    except Exception:
        return None
    return s.GetLinearUnits() if s.IsProjected() else None


# --------------------------------------------------------------------------------------
# statewide LiDAR: tiles -> one VRT, gaps -> filled
# --------------------------------------------------------------------------------------
RASTER_EXT = (".tif", ".tiff", ".img", ".asc", ".vrt", ".dt2", ".hgt", ".bil")


def find_rasters(folder, recursive=True, exts=RASTER_EXT):
    out = []
    if recursive:
        for root, _d, files in os.walk(folder):
            out += [os.path.join(root, f) for f in files if f.lower().endswith(exts)]
    else:
        out = [os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith(exts)]
    return sorted(out)


def build_vrt(sources, out_path, nodata=None, resolution="highest"):
    """Mosaic tiles (a folder or a list of files) into a VRT without copying
    any data. Returns a dict describing what went in and any problems: tiles
    in different CRSs cannot be mosaicked and are left out and listed."""
    gdal, osr = _gdal()
    if isinstance(sources, str):
        files = find_rasters(sources) if os.path.isdir(sources) else [sources]
        if os.path.isdir(sources):      # a mosaic or filled copy in the tile folder is no tile
            files = [f for f in files if not f.lower().endswith(".vrt")
                     and "_filled" not in os.path.basename(f).lower()]
    else:
        files = list(sources)
    files = [f for f in files if os.path.abspath(f) != os.path.abspath(out_path)]
    if not files:
        raise ValueError("no raster tiles found")
    info, crs_groups, known = [], {}, []
    for f in files:
        try:
            ds = GS.open_raster(f)
        except RuntimeError as e:
            info.append({"file": f, "problem": str(e)[:100]})
            continue
        gt = ds.GetGeoTransform()
        wkt = ds.GetProjection()
        srs = osr.SpatialReference()
        key = "none"
        if wkt:
            srs.SetFromUserInput(wkt)
            for k, other in known:      # the same CRS however it is labelled
                if srs.IsSame(other):
                    key = k
                    break
            else:
                key = srs.GetAuthorityCode(None) or srs.GetName() or "crs{}".format(len(known))
                if any(k == key for k, _o in known):
                    key = "{} ({})".format(key, len(known))
                known.append((key, srs))
        b = ds.GetRasterBand(1)
        rec = {"file": f, "res": abs(gt[1]), "crs": key, "nodata": b.GetNoDataValue(),
               "unit": (b.GetUnitType() or ""), "size": (ds.RasterXSize, ds.RasterYSize),
               "bounds": (gt[0], gt[3] + gt[5] * ds.RasterYSize, gt[0] + gt[1] * ds.RasterXSize,
                          gt[3])}
        info.append(rec)
        crs_groups.setdefault(key, []).append(rec)
    good = [r for r in info if "crs" in r]
    if not good:
        raise ValueError("none of the tiles could be opened")
    main_key = max(crs_groups, key=lambda k: len(crs_groups[k]))
    use = crs_groups[main_key]
    left_out = [r["file"] for k, v in crs_groups.items() if k != main_key for r in v]
    kw = {"resolution": resolution}
    nd = nodata if nodata is not None else use[0]["nodata"]
    if nd is not None:
        kw["srcNodata"] = nd
        kw["VRTNodata"] = nd
    if os.path.exists(out_path):
        os.remove(out_path)
    vrt = GS.checked(gdal.BuildVRT(out_path, [r["file"] for r in use],
                                   options=gdal.BuildVRTOptions(**kw)), "building {}".format(out_path))
    vrt = None
    res = sorted({round(r["res"], 4) for r in use})
    units = sorted({r["unit"] for r in use})
    if len(units) == 1 and units[0]:        # keep the elevation unit on the mosaic
        try:
            v = GS.open_raster(out_path, update=True)
            v.GetRasterBand(1).SetUnitType(units[0])
            v = None
        except Exception:
            pass
    b = [r["bounds"] for r in use]
    notes = []
    if left_out:
        notes.append("{} tile(s) in a different CRS than the majority ({}) were left out; "
                     "reproject them first: {}".format(len(left_out), main_key,
                                                       ", ".join(os.path.basename(x)
                                                                 for x in left_out[:5])))
    if len(res) > 1:
        notes.append("the tiles have different cell sizes {}; the VRT uses the {}".format(
            res, resolution))
    if len(units) > 1:
        notes.append("the tiles record different elevation units {}".format(units))
    nds = sorted({str(r["nodata"]) for r in use})
    if len(nds) > 1:
        notes.append("the tiles have different no-data values {}; only {} is applied, so "
                     "voids in the others read as terrain. Give the no-data value "
                     "explicitly or fix the tiles.".format(nds, nd))
    return {"vrt": out_path, "tiles": len(use), "crs": main_key, "cell_sizes": res,
            "elevation_units": units, "bounds": (min(x[0] for x in b), min(x[1] for x in b),
                                                 max(x[2] for x in b), max(x[3] for x in b)),
            "left_out": left_out, "problems": [r for r in info if "problem" in r],
            "notes": notes}


def fill_gaps(src_path, out_path, extent=None, max_distance_px=100, smoothing=0):
    """Fill no-data holes (water bodies, missing returns) by interpolation
    from the edges, on the whole raster or only `extent` (xmin, ymin, xmax,
    ymax in the raster's CRS). The whole file is read into memory, so clip to
    the area of interest for a statewide mosaic. Returns
    {"out", "cells_filled", "cells_left"}."""
    gdal, _ = _gdal()
    ds = GS.open_raster(src_path)
    nodata = ds.GetRasterBand(1).GetNoDataValue()
    if nodata is None:
        raise ValueError("the raster has no no-data value, so there are no gaps to fill")
    # Read-only open_raster restores a 3-axis projected CRS onto `ds`. Translate
    # then writes that CRS, which GeoTIFF cannot store, and does not write the
    # 2-D GeoKeys. Stamp the copy from DWR_SRS_WKT / WKT2, not default WKT1
    # (WKT1 drops geographic 3-D EPSG:7912).
    wkt = GCRS.projection_wkt(ds)
    kw = {"format": "GTiff", "creationOptions": GCRS.create_options(
        "COMPRESS=DEFLATE", "TILED=YES", "BIGTIFF=IF_SAFER")}
    if extent:
        kw["projWin"] = (extent[0], extent[3], extent[2], extent[1])
    tmp = out_path + ".tmp.tif"
    GS.checked(gdal.Translate(tmp, ds, options=gdal.TranslateOptions(**kw)), "copying {}".format(src_path))
    GCRS.stamp_file(tmp, wkt)
    o = GS.open_raster(tmp, update=True)
    band = o.GetRasterBand(1)
    a0 = band.ReadAsArray()
    holes0 = int((a0 == nodata).sum() if not np.isnan(nodata) else np.isnan(a0).sum())
    mask = o.GetRasterBand(1).GetMaskBand()
    gdal.FillNodata(band, mask, max_distance_px, smoothing)
    band.FlushCache()
    a1 = band.ReadAsArray()
    left = int((a1 == nodata).sum() if not np.isnan(nodata) else np.isnan(a1).sum())
    o = None
    ds = None
    if os.path.exists(out_path):
        os.remove(out_path)
    os.replace(tmp, out_path)
    return {"out": out_path, "cells_filled": holes0 - left, "cells_left": left}


def nlcd_to_manning_raster(nlcd_path, out_path, lut=None, like_path=None):
    """Write a Manning's n raster from an NLCD class raster (offline). The
    output is on the NLCD grid unless `like_path` is given (a DEM, say), in
    which case it is resampled (nearest) onto that grid first."""
    from . import nd_data
    gdal, _ = _gdal()
    src = GS.open_raster(nlcd_path)
    if like_path:
        like = GS.open_raster(like_path)
        gt = like.GetGeoTransform()
        opts = gdal.WarpOptions(**no_vshift(gdal, dict(   # 3.10.89: class codes as stored
            format="MEM", dstSRS=like.GetProjection(), xRes=abs(gt[1]), yRes=abs(gt[5]),
            outputBounds=(gt[0], gt[3] + gt[5] * like.RasterYSize,
                          gt[0] + gt[1] * like.RasterXSize, gt[3]),
            resampleAlg="near", outputType=gdal.GDT_Float32)))
        src = GS.checked(gdal.Warp("", src, options=opts), "warping {}".format(nlcd_path))
    band = src.GetRasterBand(1)
    codes = band.ReadAsArray().astype(np.float64)
    nd = band.GetNoDataValue()
    if nd is not None:
        codes[codes == nd] = np.nan
    n = nd_data.nlcd_to_manning(codes, lut or nd_data.manning_lut()).astype(np.float32)
    drv = gdal.GetDriverByName("GTiff")
    if os.path.exists(out_path):
        drv.Delete(out_path)
    out = GS.checked(drv.Create(out_path, src.RasterXSize, src.RasterYSize, 1, gdal.GDT_Float32,
                                options=GCRS.create_options("COMPRESS=DEFLATE", "TILED=YES")),
                     "creating {}".format(out_path))
    out.SetGeoTransform(src.GetGeoTransform())
    GCRS.set_srs(out, GCRS.projection_wkt(src))
    out.GetRasterBand(1).WriteArray(n)
    out.GetRasterBand(1).SetNoDataValue(-9999)
    out = None
    seen = sorted({int(c) for c in np.unique(codes[np.isfinite(codes)])})
    unknown = [c for c in seen if c not in (lut or nd_data.NLCD_N)]
    return {"out": out_path, "classes": seen, "unknown_classes": unknown}


def read_like(path, grid, alg="bilinear"):
    """Read any raster onto the grid of `grid` (a core.Grid, model CRS) as an
    array with NaN for no data. Used to compare with another model's rasters."""
    gdal, _ = _gdal()
    xmin, ymin, xmax, ymax = grid.bounds
    opts = gdal.WarpOptions(**no_vshift(gdal, no_overviews(gdal, dict(   # 3.10.43 / 3.10.89
        format="MEM", dstSRS=grid.crs_wkt or None, outputBounds=(xmin, ymin, xmax, ymax),
        width=grid.nx, height=grid.ny, resampleAlg=alg, dstNodata=NODATA,
        outputType=gdal.GDT_Float32))))
    out = GS.checked(gdal.Warp("", _file(path), options=opts), "warping {}".format(path))
    a = out.GetRasterBand(1).ReadAsArray().astype(np.float64)
    a[a == NODATA] = np.nan
    return a


def read_grid(path):
    """A raster file as a core Grid (north-up, square cells assumed), NaN for
    no data, with its CRS."""
    gdal, _ = _gdal()
    ds = GS.open_raster(path)
    gt = ds.GetGeoTransform()
    b = ds.GetRasterBand(1)
    raw = b.ReadAsArray()
    a = raw.astype(np.float64)
    nd = b.GetNoDataValue()
    if nd is not None:
        if np.isnan(nd):
            pass
        elif raw.dtype.kind == "f":      # the file's own precision: -3.4e38 is not exact in f32
            a[raw == raw.dtype.type(nd)] = np.nan
        else:
            a[a == nd] = np.nan
    a[~np.isfinite(a)] = np.nan
    if abs(abs(gt[1]) - abs(gt[5])) > 1e-6 * abs(gt[1]) or gt[2] or gt[4] or gt[5] > 0:
        raise ValueError("{}: the cells are not square and north-up".format(path))
    return Grid(a, gt[0], gt[3], abs(gt[1]), crs_wkt=ds.GetProjection())


def epsg_of(wkt):
    """'EPSG:26914' for a CRS when it has a code, else None."""
    _, osr = _gdal()
    s = osr.SpatialReference()
    try:
        s.SetFromUserInput(wkt)
        code = s.GetAuthorityCode(None)
        if not code:
            try:
                s.AutoIdentifyEPSG()
            except Exception:
                pass
            code = s.GetAuthorityCode(None)
        return "EPSG:{}".format(code) if code else None
    except Exception:
        return None
