"""Structures and habitability. No QGIS, no flood model, no ACER zone.

Stage 1 of ``hazard.STAGES``. A structure is a point (or a footprint ring)
with source attributes, plus a depth raster and an optional velocity raster.
The rasters are numpy arrays and a GDAL geotransform
``(x_left, dx, 0, y_top, 0, dy)`` — the three values ``ReadAsArray``,
``GetGeoTransform`` and ``GetNoDataValue`` already give. This module does
not open a dataset and it does not assign an ACER TM 11 zone. That is stage
2 (charts).

The rules are copied from ``nickdbendickson/DWR_Plugins`` commit
``105f50917f41e302b886ae041c239fd49ad04943``.

* 20 m NoData-receptor rule: ``DamSafety_Core/damsuite/nodata_sample.py``
  lines 1-237, applied in ``DamSafety_Hazard/structures.py``
  ``evaluate_structures`` lines 2946-3226.
* Habitability of a source record: ``DamSafety_Hazard/structures.py``
  ``_interpret`` lines 1916-2299, keywords lines 160-190, NENA place types
  lines 349-408, ``_SourceReader.describe`` lines 524-598.
* Habitable-only filter (911 address points until an engineer reviews
  them): ``DamSafety_Hazard/dvchart.py`` lines 127-338. The chart's TM 11
  zone is not computed here.
* Not-habitable structures, and dry structures other than a
  ``nodata_dry_review`` flag, are left off the review list:
  ``structures_to_layer`` lines 3745-3751.

Not copied, because they need QGIS geometries or they are a later stage:
building the inventory from layers, outline snapping, ACER zone
classification, roads, the ND class table.
"""

import math
import re

import numpy as np

# ---------------------------------------------------------------- constants --
# DamSafety_Hazard/structures.py lines 80-86, 129-148, 196-207.
# DamSafety_Hazard/constants.py lines 39, 231, 251-252, 677, 680-681.

TYPE_HOUSE = "House on foundation"
TYPE_MOBILE = "Mobile home"
TYPE_HABITABLE = "Habitable"

CAT_DWELLING = "Dwelling"
CAT_OCCUPIED = "Occupied non-residential"
CAT_UNVERIFIED = "Unverified"
CAT_NOT_HABITABLE = "Not habitable"

OUT_DRY = "Not inundated"
OUT_TRACE = "Below consequence depth"
OUT_ECONOMIC = "Inundated (economic loss)"
OUT_FAILED = "Evaluation failed - verify"
CONSEQUENCE_DEPTH_FT = 0.1

TM11_PERSONS_PER_DWELLING = 3
DEFAULT_MIN_UNVERIFIED_AREA_FT2 = 400.0
DEFAULT_POINT_RADIUS_FT = 20.0
OSM_EDGE_BUFFER_FT = 5.0
ADDRESS_SNAP_FT = 100.0
FT_PER_M = 3.28083989501312
METERS_PER_DEGREE_EQUATOR = 111320.0

MOBILE_MAX_WIDTH_FT = 18.0
MOBILE_MIN_RATIO = 2.5
MOBILE_MIN_LENGTH_FT = 30.0
MOBILE_MAX_LENGTH_FT = 90.0
MOBILE_MS_WIDTH_ALLOWANCE_FT = 3.0
MOBILE_LOT_UNIT_WORDS = ("lot", "trlr", "trailer", "space", "spc")
KIND_MS = "Microsoft footprints"
LONE_911_MS_FT = 300.0
MS_IMAGERY_ASSUMED_DATE = "2022-12-31"

# nodata_sample.py lines 25-34
NODATA_NEIGHBOURHOOD_MIN_CELL_M = 20.0
M_PER_DEG_LAT = 110540.0
M_PER_DEG_LON_EQ = 111320.0
SAMPLING_NEIGHBOURHOOD = "neighbourhood"
SAMPLING_CENTRE_NODATA_DRY = "centre_nodata_dry"
SAMPLING_CENTRE = "centre"
FLAG_NEIGHBOURHOOD = "nodata_neighbourhood"
FLAG_DRY_REVIEW = "nodata_dry_review"
# evaluate_structures lines 3163-3164 and 3203-3204. An empty sampling string
# is replaced with this before the NoData decision.
SAMPLING_COARSE = "grid coarser than the area: the cell under its centre"
# evaluate_structures line 3164, the wet-cell label.
SAMPLING_AREA = "GEOS region: cells whose centre lies in the area"

# dvchart.py lines 63-72
YES, UNVERIFIED, NO = "yes", "unverified", "no"
BASIS_911, BASIS_REVIEWED = "911_address", "reviewed_habitable"
BASIS_REVIEWED_NOT, BASIS_911_NOT = "reviewed_not_habitable", "911_not_habitable"
BASIS_UNREVIEWED = "unreviewed_not_911"
SOURCES_911 = ("nd911", "nd_911", "911", "e911", "ng911", "address_point_911", "ndgishub")
ND_FAMILY = "NDGISHUB"
ROLE_911 = "911"
ROLE_REVIEWED = "reviewed_habitable"

_PT_DWELLING, _PT_MOBILE, _PT_OCCUPIED, _PT_NONHAB, _PT_UNVERIFIED = (
    "dwelling", "mobile", "occupied", "nonhab", "unverified")


def _kw(*words):
    # structures.py lines 156-157
    return re.compile(r"\b(?:%s)\b" % "|".join(re.escape(w) for w in words))


# structures.py lines 160-190
KW_MOBILE = _kw("manufactured", "manufactured home", "mobile home", "mobile",
                "trailer", "static caravan", "caravan", "mobile home park",
                "trailer park")
KW_DWELLING = _kw("residential", "residence", "dwelling", "house", "home", "detached",
                  "semidetached house", "apartments", "apartment", "bungalow", "cabin",
                  "farmhouse", "farm", "duplex", "condominium", "condo", "townhouse",
                  "terrace", "dormitory", "single family", "multi family", "hotel",
                  "motel", "nursing home", "lodge", "houseboat")
KW_OCCUPIED = _kw("commercial", "industrial", "office", "retail", "school", "church",
                  "hospital", "government", "public", "civic", "warehouse", "education",
                  "assembly", "religious", "fire station", "police", "clinic", "college",
                  "university", "kindergarten", "restaurant", "store", "shop", "factory",
                  "manufacturing", "place of worship", "campground", "camp site",
                  "resort", "community centre", "community center", "library", "bank",
                  "supermarket", "service station", "fuel", "worship")
KW_NONHAB = _kw("non habitable", "garage", "garages", "shed", "barn", "silo", "grain bin", "bin",
                "greenhouse", "carport", "roof", "storage tank", "tank", "hut", "stable",
                "cowshed", "sty", "farm auxiliary", "outbuilding", "quonset",
                "utility and misc", "transformer tower", "ruins", "construction",
                "bunker silo", "kiosk", "toilets", "shelter")
KW_LIFELINE = _kw("fire station", "police", "hospital", "emergency", "water treatment",
                  "wastewater", "sewage", "substation", "power plant", "pumping station",
                  "dispatch")
KW_HOUSE_EXPLICIT = _kw("house", "detached", "single family", "farmhouse", "bungalow")
KW_MOBILE_HOME = _kw("manufactured home", "manufactured homes", "manufactured housing",
                     "mobile home", "mobile homes", "mobile residence", "static caravan",
                     "house trailer", "trailer home", "trailer house", "mobile home park",
                     "mobile home court", "trailer park", "trailer court")

# structures.py lines 320-347
_TEXT_HINTS = ("occ", "use", "type", "class", "building", "amenity", "tourism",
               "landuse", "residential", "descr", "category", "struct", "bldg", "landmk")
_ADDRESS_HINTS = ("addr", "address", "add_num", "fulladd", "st_num", "house_num")
_NSI_FIELDS = ("occtype", "bldgtype", "fd_id", "sqft", "pop2amu65", "pop2amo65",
               "pop2pmu65", "pop2pmo65", "val_struct", "val_cont", "found_ht", "found_type",
               "num_story", "ftprntsqft")
_FEMA_FIELDS = ("occ_cls", "prim_occ")
_FEMA_PARCEL_ADDR = ("prop_addr", "prop_zip")
_NENA_MARKERS = ("site_nguid", "add_number", "addnum_pre", "st_name", "placement",
                 "place_type", "msagcomm")
_STREET_FIELD = re.compile(r"^(l?st_|street|road|msag)")
_UNIT_FIELDS = ("unit", "building", "floor", "room", "seat")
_NENA_ADDR_FIELDS = ("addnum_pre", "add_number", "addnum_suf", "st_premod", "st_predir",
                     "st_pretyp", "st_presep", "st_name", "st_postyp", "st_posdir",
                     "st_posmod")
_CITY_FIELDS = ("post_comm", "inc_muni", "prop_city", "city", "addr:city", "msagcomm",
                "postal_community")
_ZIP_FIELDS = ("post_code", "prop_zip", "zip", "zipcode", "zip_code", "addr:postcode")
_ADDR_NOT_STREET = ("addr:state", "addr:country", "prop_st", "addr_id", "address_id",
                    "addnum_sep")

# structures.py lines 354-408
PLACE_TYPES = {
    "residence": ("residence", _PT_DWELLING), "residential": ("residential", _PT_DWELLING),
    "home": ("home", _PT_DWELLING), "single family home": ("single family", _PT_DWELLING),
    "single family residence": ("single family", _PT_DWELLING),
    "single residential": ("residential", _PT_DWELLING),
    "apartment": ("apartment", _PT_DWELLING), "apartment complex": ("apartments", _PT_DWELLING),
    "fema residence": ("residence", _PT_DWELLING), "hotel": ("hotel", _PT_DWELLING),
    "motel": ("motel", _PT_DWELLING),
    "mobile home": ("mobile home", _PT_MOBILE), "mobile residence": ("mobile home", _PT_MOBILE),
    "manufactured home": ("manufactured home", _PT_MOBILE), "trailer": ("trailer", _PT_MOBILE),
    "mobile homes": ("mobile home", _PT_MOBILE), "mobile home park": ("mobile home park", _PT_MOBILE),
    "mobile home court": ("mobile home court", _PT_MOBILE),
    "mobile home community": ("mobile home", _PT_MOBILE),
    "mobile home parks": ("mobile home park", _PT_MOBILE),
    "trailer park": ("trailer park", _PT_MOBILE), "trailer court": ("trailer court", _PT_MOBILE),
    "trailer home": ("trailer home", _PT_MOBILE), "trailer house": ("trailer house", _PT_MOBILE),
    "manufactured homes": ("manufactured home", _PT_MOBILE),
    "manufactured housing": ("manufactured housing", _PT_MOBILE),
    "manufactured home park": ("manufactured home", _PT_MOBILE),
    "manufactured home community": ("manufactured home", _PT_MOBILE),
    "manufactured housing community": ("manufactured housing", _PT_MOBILE),
    "mhp": ("mobile home park", _PT_MOBILE),
    "business": ("commercial", _PT_OCCUPIED), "office": ("office", _PT_OCCUPIED),
    "offices": ("office", _PT_OCCUPIED), "office lab testing": ("office", _PT_OCCUPIED),
    "medical": ("clinic", _PT_OCCUPIED), "medical office": ("clinic", _PT_OCCUPIED),
    "hospital": ("hospital", _PT_OCCUPIED), "fire": ("fire station", _PT_OCCUPIED),
    "police": ("police", _PT_OCCUPIED), "retail": ("retail", _PT_OCCUPIED),
    "store": ("store", _PT_OCCUPIED), "shop": ("shop", _PT_OCCUPIED),
    "shopping area": ("retail", _PT_OCCUPIED), "bank": ("bank", _PT_OCCUPIED),
    "bar": ("restaurant", _PT_OCCUPIED), "cafe": ("restaurant", _PT_OCCUPIED),
    "restaurant": ("restaurant", _PT_OCCUPIED), "club": ("assembly", _PT_OCCUPIED),
    "community": ("community center", _PT_OCCUPIED), "recreation": ("assembly", _PT_OCCUPIED),
    "arena": ("assembly", _PT_OCCUPIED), "stadium": ("assembly", _PT_OCCUPIED),
    "theater": ("assembly", _PT_OCCUPIED), "convention center": ("assembly", _PT_OCCUPIED),
    "church": ("church", _PT_OCCUPIED), "place of worship": ("place of worship", _PT_OCCUPIED),
    "school": ("school", _PT_OCCUPIED), "education": ("education", _PT_OCCUPIED),
    "educationl": ("education", _PT_OCCUPIED), "classroom": ("school", _PT_OCCUPIED),
    "childcare": ("school", _PT_OCCUPIED), "daycare": ("school", _PT_OCCUPIED),
    "library": ("library", _PT_OCCUPIED), "government": ("government", _PT_OCCUPIED),
    "public": ("public", _PT_OCCUPIED), "prison": ("government", _PT_OCCUPIED),
    "airport": ("commercial", _PT_OCCUPIED), "bus station": ("commercial", _PT_OCCUPIED),
    "train station": ("commercial", _PT_OCCUPIED), "industrial": ("industrial", _PT_OCCUPIED),
    "warehouse": ("warehouse", _PT_OCCUPIED), "loading facility": ("industrial", _PT_OCCUPIED),
    "city garage shop": ("industrial", _PT_OCCUPIED),
    "campground": ("campground", _PT_OCCUPIED),
    "parking": ("non habitable", _PT_NONHAB), "park": ("non habitable", _PT_NONHAB),
    "outdoors": ("non habitable", _PT_NONHAB), "street": ("non habitable", _PT_NONHAB),
    "water": ("non habitable", _PT_NONHAB), "landfill": ("non habitable", _PT_NONHAB),
    "lay down yard": ("non habitable", _PT_NONHAB),
    "lift station": ("non habitable", _PT_NONHAB), "utility": ("non habitable", _PT_NONHAB),
    "truck barn": ("barn", _PT_NONHAB), "construction": ("construction", _PT_NONHAB),
    "vacant": ("", _PT_UNVERIFIED), "lot": ("", _PT_UNVERIFIED),
    "structure": ("", None), "other": ("", None), "unknown": ("", None),
}

HAZUS_OCCUPANCY = {
    "RES1": "Single family dwelling", "RES2": "Manufactured housing",
    "RES3": "Multi family dwelling", "RES4": "Temporary lodging",
    "RES5": "Institutional dormitory", "RES6": "Nursing home",
    "COM1": "Retail trade", "COM2": "Wholesale trade", "COM3": "Personal and repair services",
    "COM4": "Professional / technical services", "COM5": "Banks", "COM6": "Hospital",
    "COM7": "Medical office / clinic", "COM8": "Entertainment and recreation",
    "COM9": "Theaters", "COM10": "Parking", "IND1": "Heavy industry", "IND2": "Light industry",
    "IND3": "Food / drugs / chemicals", "IND4": "Metals / minerals processing",
    "IND5": "High technology", "IND6": "Construction", "AGR1": "Agriculture",
    "REL1": "Church / membership organization", "GOV1": "General government services",
    "GOV2": "Emergency response", "EDU1": "Grade school", "EDU2": "College / university",
}

# structures.py lines 927-942
_NONDWELLING_NOTES = re.compile(
    r"\b(station|tower|towers|communications?|comm hut|cell site|store|restaurant|"
    r"farm building|substation|utility|utilities|well site|well pad|cell tower|"
    r"business|commercial|office|shop|warehouse|church|school|garage|shed|grain bins?|bins?|"
    r"elevator|lift station|pump|pump house|sign|billboard|cemetery|park|"
    r"temporary address)\b", re.I)
_FOR_NEW = re.compile(r"\bfor (?:a |the )?new ([a-z][a-z'&.-]*)", re.I)
_FOR_NEW_DWELLING = frozenset((
    "residence", "residences", "residential", "house", "houses", "home", "homes", "dwelling",
    "dwellings", "mobile", "manufactured", "modular", "trailer", "apartment", "apartments",
    "apt", "duplex", "triplex", "fourplex", "twin", "twinhome", "townhome", "townhomes",
    "townhouse", "condo", "condos", "condominium", "cabin", "single", "family", "farmhouse",
    "farmstead", "rental", "unit", "units", "construction", "build", "building", "buildings",
    "structure", "lot", "lots", "address", "addresses", "development", "subdivision",
    "owner", "owners", "parcel", "site", "lake", "basement", "addition"))


def _lot_unit_re(words):
    # structures.py lines 210-212
    return re.compile(r"(?:^|[^a-z0-9])(?:%s)\.?\s*#?\s*-?\s*(?:\d+[a-z]?|[a-z]\d*)(?![a-z])"
                      % "|".join(re.escape(w) for w in words), re.I)


_LOT_UNIT = _lot_unit_re(MOBILE_LOT_UNIT_WORDS)


# ------------------------------------------------------- 20 m NoData rule --
# Copied from DamSafety_Core/damsuite/nodata_sample.py lines 37-237.
# osgeo is not imported. Pass linear_units (metres per map unit) instead of a WKT.

def neighbourhood_from_cell(cell_m, min_m=NODATA_NEIGHBOURHOOD_MIN_CELL_M):
    """True when neighbourhood fill is used: cell size strictly greater than min_m.

    nodata_sample.py lines 37-39. At 20 m exactly the receptor stays dry.
    """
    return cell_m is not None and float(cell_m) > float(min_m)


def nodata_policy(cell_m, min_m=NODATA_NEIGHBOURHOOD_MIN_CELL_M):
    """The NoData-receptor rule for this depth raster.

    nodata_sample.py lines 42-48.
    """
    cell = None if cell_m is None else float(cell_m)
    return {"cell_m": None if cell is None else round(cell, 6),
            "nodata_neighbourhood_min_cell_m": float(min_m),
            "neighbourhood_allowed": neighbourhood_from_cell(cell, min_m)}


def cell_sides_m(dx, dy, linear_units=1.0, geographic=False, lat=None):
    """(width_m, height_m) of one cell. nodata_sample.py lines 51-69."""
    dx, dy = abs(float(dx)), abs(float(dy))
    if geographic:
        phi = 0.0 if lat is None else max(-89.999, min(89.999, float(lat)))
        return (dx * M_PER_DEG_LON_EQ * math.cos(math.radians(phi)), dy * M_PER_DEG_LAT)
    factor = 1.0
    try:
        if linear_units and float(linear_units) > 0:
            factor = float(linear_units)
    except (TypeError, ValueError):
        factor = 1.0
    return dx * factor, dy * factor


def cell_size_m(dx, dy, linear_units=1.0, geographic=False, lat=None):
    """Larger side of one cell, in metres. nodata_sample.py lines 72-75."""
    a, b = cell_sides_m(dx, dy, linear_units=linear_units, geographic=geographic, lat=lat)
    return max(a, b)


def is_nodata(value):
    """True when value is NoData (None or non-finite). A finite 0 is not NoData.

    nodata_sample.py lines 111-119.
    """
    if value is None:
        return True
    try:
        x = float(value)
    except (TypeError, ValueError):
        return True
    return not math.isfinite(x)


def is_wet_value(value):
    """True when value is a finite depth strictly greater than 0.

    nodata_sample.py lines 122-130. Named is_wet there. This name leaves
    ``is_wet`` for a structure record, as dvchart.py uses it.
    """
    if value is None:
        return False
    try:
        x = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(x) and x > 0


def peak_wet_cells(depths, vels=None):
    """(peak_depth, peak_velocity, n_wet). The two peaks may come from different cells.

    nodata_sample.py lines 133-156 (option C).
    """
    dmax, vmax, n = None, None, 0
    if vels is None:
        vels = [None] * len(depths)
    for d, v in zip(depths, vels):
        if not is_wet_value(d):
            continue
        n += 1
        df = float(d)
        if dmax is None or df > dmax:
            dmax = df
        if v is not None:
            try:
                vf = float(v)
            except (TypeError, ValueError):
                vf = None
            if vf is not None and math.isfinite(vf) and (vmax is None or vf > vmax):
                vmax = vf
    if n == 0:
        return None
    return dmax, vmax, n


def neighbourhood_rc(row, col, nrows, ncols):
    """(r, c) of the 3x3 around (row, col), clipped to the raster.

    nodata_sample.py lines 159-167.
    """
    out = []
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            r, c = int(row) + dr, int(col) + dc
            if 0 <= r < int(nrows) and 0 <= c < int(ncols):
                out.append((r, c))
    return out


def neighbourhood_centres(gt, xsize, ysize, points):
    """Unique cell centres of the 3x3 around each (x, y). nodata_sample.py lines 170-190."""
    g = tuple(gt)
    seen, xs, ys = set(), [], []
    dx, dy = float(g[1]), float(g[5])
    if dx == 0 or dy == 0:
        return xs, ys
    for x, y in points:
        try:
            c0 = int(math.floor((float(x) - g[0]) / dx))
            r0 = int(math.floor((float(y) - g[3]) / dy))
        except (TypeError, ValueError):
            continue
        for r, c in neighbourhood_rc(r0, c0, ysize, xsize):
            if (c, r) in seen:
                continue
            seen.add((c, r))
            xs.append(g[0] + (c + 0.5) * g[1] + (r + 0.5) * g[2])
            ys.append(g[3] + (c + 0.5) * g[4] + (r + 0.5) * g[5])
    return xs, ys


def resolve_nodata(centre_is_nodata, neighbour_peak, policy, plain_sampling=SAMPLING_CENTRE):
    """Decide the sampling path when every requested cell is NoData.

    nodata_sample.py lines 193-221. A finite-0 centre is not handled here.
    """
    if not centre_is_nodata:
        return {"sampling": plain_sampling, "flag": None, "neighbourhood": False,
                "depth": None, "velocity": None,
                "cell_m": policy.get("cell_m"),
                "nodata_neighbourhood_min_cell_m": policy.get("nodata_neighbourhood_min_cell_m")}
    allowed = bool(policy.get("neighbourhood_allowed"))
    if allowed and neighbour_peak is not None:
        d, v = neighbour_peak[0], neighbour_peak[1]
        return {"sampling": SAMPLING_NEIGHBOURHOOD, "flag": FLAG_NEIGHBOURHOOD,
                "neighbourhood": True, "depth": d, "velocity": v,
                "cell_m": policy.get("cell_m"),
                "nodata_neighbourhood_min_cell_m": policy.get("nodata_neighbourhood_min_cell_m")}
    if (not allowed) and neighbour_peak is not None:
        return {"sampling": SAMPLING_CENTRE_NODATA_DRY, "flag": FLAG_DRY_REVIEW,
                "neighbourhood": False, "depth": 0.0, "velocity": None,
                "cell_m": policy.get("cell_m"),
                "nodata_neighbourhood_min_cell_m": policy.get("nodata_neighbourhood_min_cell_m")}
    return {"sampling": plain_sampling, "flag": None, "neighbourhood": False,
            "depth": 0.0, "velocity": None,
            "cell_m": policy.get("cell_m"),
            "nodata_neighbourhood_min_cell_m": policy.get("nodata_neighbourhood_min_cell_m")}


def note_for_flag(flag, cell_m=None, min_m=NODATA_NEIGHBOURHOOD_MIN_CELL_M):
    """Notes line for a nodata flag, or None. nodata_sample.py lines 224-237."""
    min_m = float(min_m) if min_m is not None else NODATA_NEIGHBOURHOOD_MIN_CELL_M
    cell_s = "{:g} m".format(cell_m) if cell_m is not None else "unknown"
    if flag == FLAG_NEIGHBOURHOOD:
        return ("{}: centre cell was NoData; peak depth and velocity taken from wet cells "
                "in the 3x3 neighbourhood (depth-grid cell {} is coarser than "
                "NODATA_NEIGHBOURHOOD_MIN_CELL_M = {:g} m) - verify"
                .format(FLAG_NEIGHBOURHOOD, cell_s, min_m))
    if flag == FLAG_DRY_REVIEW:
        return ("{}: centre cell was NoData on a depth grid of {} "
                "(NODATA_NEIGHBOURHOOD_MIN_CELL_M = {:g} m; 20 m or finer scores NoData dry) "
                "- verify".format(FLAG_DRY_REVIEW, cell_s, min_m))
    return None


def feet_to_map_units(distance_ft, linear_units=1.0, geographic=False, lat=None):
    """Feet to raster map units.

    helpers.py ``buffer_distance_in_layer_units`` lines 637-640, then
    ``_ft_units`` / ``distance_xy_in_crs`` (structures.py lines 630-634,
    extent.py lines 59-78) when ``lat`` is set on a geographic CRS: the
    radius is the larger axis, so longitude shrinks with cos(latitude).
    ``linear_units`` is the GDAL metres-per-map-unit (1 on a metre CRS).
    """
    metres = float(distance_ft) / FT_PER_M
    if geographic:
        d = metres / METERS_PER_DEGREE_EQUATOR
        if lat is None:
            return d
        c = math.cos(math.radians(max(-85.0, min(85.0, float(lat)))))
        if c <= 1e-6:
            return d
        return d / c
    factor = 1.0
    try:
        if linear_units and float(linear_units) > 0:
            factor = float(linear_units)
    except (TypeError, ValueError):
        factor = 1.0
    return metres / factor


def _raster_latitude(gt, shape):
    """Mid-raster latitude for a geographic grid.

    helpers.py ``sampler_cell_size_m`` lines 56-60: mid_y when it is a
    latitude, otherwise mid_x.
    """
    mid_y = float(gt[3]) + int(shape[0]) * float(gt[5]) / 2.0
    mid_x = float(gt[0]) + int(shape[1]) * float(gt[1]) / 2.0
    if abs(mid_y) <= 90.0:
        return mid_y
    if abs(mid_x) <= 90.0:
        return mid_x
    return None


def parse_record_date(v):
    """A date from a 911 DateUpdate. structures.py lines 428-453, without QDate."""
    import datetime
    if v is None or _is_null(v):
        return None
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        try:
            return datetime.datetime.fromtimestamp(v / 1000.0 if v > 1e11 else v,
                                                   datetime.timezone.utc).date()
        except Exception:
            return None
    dates = dates_in_text(str(v))
    return dates[0] if dates else None


def dates_in_text(text):
    """Dates in a text (yyyy-mm-dd or m/d/yyyy). structures.py lines 456-468."""
    import datetime
    out = []
    for m in re.finditer(r"(\d{4})-(\d{1,2})-(\d{1,2})|(\d{1,2})/(\d{1,2})/(\d{4})", text or ""):
        try:
            if m.group(1):
                out.append(datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
            else:
                out.append(datetime.date(int(m.group(6)), int(m.group(4)), int(m.group(5))))
        except ValueError:
            continue
    return out


# --------------------------------------------------------------- attributes --

def _is_null(v):
    # helpers.py is_null lines 647-653, without a QGIS NULL singleton.
    return v is None


def _text(v):
    # structures.py lines 424-425
    return "" if _is_null(v) else str(v).strip()


def _norm_text(v):
    # structures.py lines 411-412
    return re.sub(r"[_\-/]+", " ", str(v).lower())


def place_type_info(value):
    """(phrase, kind) for a NENA Place_Type. structures.py lines 415-421."""
    key = re.sub(r"\s+", " ", _norm_text(value)).strip()
    if not key:
        return "", None
    return PLACE_TYPES.get(key, (key, None))


def _num(v):
    # structures.py lines 1908-1913
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def is_lot_unit(unit, words=None):
    """True when a NENA unit text names a lot or space. structures.py lines 218-221."""
    if not unit:
        return False
    rx = _LOT_UNIT if not words else _lot_unit_re(words)
    return rx.search(str(unit)) is not None


def hazus_label(occtype):
    """structures.py lines 121-127."""
    code = str(occtype or "").upper().split("-")[0].strip()
    base = code if code in HAZUS_OCCUPANCY else code.rstrip("ABCDEF")
    label = HAZUS_OCCUPANCY.get(base)
    return "{} {}".format(base, label) if label else code


def single_wide_shape(dims, max_width_ft=MOBILE_MAX_WIDTH_FT, min_ratio=MOBILE_MIN_RATIO,
                      min_length_ft=MOBILE_MIN_LENGTH_FT, max_length_ft=MOBILE_MAX_LENGTH_FT):
    """structures.py lines 284-297."""
    if not dims:
        return False
    try:
        w, ln = sorted(float(v) for v in dims)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(w) and math.isfinite(ln)) or w <= 0:
        return False
    return (w <= float(max_width_ft) and ln / w >= float(min_ratio)
            and float(min_length_ft) <= ln <= float(max_length_ft))


def single_wide_outline(rec, max_width_ft=MOBILE_MAX_WIDTH_FT, min_ratio=MOBILE_MIN_RATIO,
                        min_length_ft=MOBILE_MIN_LENGTH_FT, max_length_ft=MOBILE_MAX_LENGTH_FT,
                        ms_allowance_ft=MOBILE_MS_WIDTH_ALLOWANCE_FT):
    """structures.py lines 299-317. dims_ft / shape_dims are attributes, not a geometry."""
    cands = list(rec.get("shape_dims") or [])
    if not cands and rec.get("dims_ft"):
        cands = [(rec["dims_ft"], rec.get("geom_kind"))]
    cands.sort(key=lambda c: c[1] == KIND_MS)
    for dims, kind in cands:
        if not dims:
            continue
        w = float(max_width_ft) + (float(ms_allowance_ft or 0.0) if kind == KIND_MS else 0.0)
        if single_wide_shape(dims, w, min_ratio, min_length_ft, max_length_ft):
            return tuple(sorted(float(v) for v in dims)), kind
    return None


def nondwelling_note(notes):
    """structures.py lines 953-961."""
    notes = notes or ""
    if _NONDWELLING_NOTES.search(notes):
        return notes
    for m in _FOR_NEW.finditer(notes):
        if m.group(1).lower() not in _FOR_NEW_DWELLING:
            return notes
    return ""


def _nondwelling_911(srcs):
    """structures.py lines 964-982."""
    why = []
    for s in srcs:
        if nondwelling_note(s.get("nena_notes")):
            why.append('911 NOTES name a non-residential use ("{}")'.format(
                (s.get("nena_notes") or "")[:80]))
        num = (s.get("add_number") or "").strip()
        if num and re.sub(r"[^0-9]", "", num) and int(re.sub(r"[^0-9]", "", num)) == 0:
            why.append("address number 0")
    out = []
    for w in why:
        if w not in out:
            out.append(w)
    return "; ".join(out)


def _parcel_911_note(srcs):
    """structures.py lines 985-989."""
    if any((s.get("placement") or "") == "parcel" for s in srcs):
        return "Placement=Parcel (parcel centroid, not the building) - counted; verify"
    return ""


def _no_building_911(rec, srcs, assumed_imagery=None):
    """structures.py lines 992-1029. counted is None when the rule does not apply."""
    if not rec.get("ms_none_within") or rec.get("_ms_count_anyway"):
        return None, ""
    if any((s.get("placement") or "") == "structure" for s in srcs):
        return None, ""
    import datetime
    assumed_imagery = assumed_imagery or MS_IMAGERY_ASSUMED_DATE
    upd = [s.get("date_update") for s in srcs if s.get("date_update")]
    upd = max(upd) if upd else None
    img, basis = rec.get("ms_imagery") or (None, "")
    if img is None:
        try:
            img = datetime.date(*(int(x) for x in str(assumed_imagery).split("-")))
        except Exception:
            img = None
        why = rec.get("img_fallback_why")
        basis = "date not published for these footprints, assumed {} (setting " \
            "ms_imagery_assumed_date{})".format(
                assumed_imagery, "; fallback: {}".format(why) if why else "")
        rec["_ms_assumed"] = str(assumed_imagery)
        rec["_ms_img"] = str(assumed_imagery)
    else:
        rec.pop("_ms_assumed", None)
        rec["_ms_img"] = img.isoformat() if hasattr(img, "isoformat") else str(img)
    rec["_ms_basis"] = basis
    rec["_ms_upd"] = upd
    if upd is not None and img is not None and upd > img:
        return True, "no building within {:.0f} ft in Microsoft footprints, but the 911 " \
            "record ({}) is newer than the footprint imagery ({}) - possibly built after " \
            "the footprint imagery; counted; verify".format(LONE_911_MS_FT, upd, basis)
    return False, "no building within {:.0f} ft in Microsoft footprints (imagery {}; 911 " \
        "record {}) - vacant lot, field access or utility site? not counted (unverified); " \
        "verify".format(LONE_911_MS_FT, basis, upd or "undated")


def source_from_attributes(family, attributes):
    """One source dict, as ``_SourceReader.describe`` builds it from a feature.

    DamSafety_Hazard/structures.py lines 524-598. ``attributes`` is a field
    name to value mapping. Names are matched case-insensitively.
    """
    attributes = attributes or {}
    names = list(attributes.keys())
    values = [attributes[n] for n in names]
    low = [n.lower() for n in names]

    def at(name):
        return low.index(name) if name in low else None

    def text_at(i):
        return "" if i is None else _text(values[i])

    nena = any(m in low for m in _NENA_MARKERS)
    nsi_idx = {k: low.index(k) for k in _NSI_FIELDS if k in low}
    place_idx = at("place_type")
    fema_idx = [low.index(n) for n in _FEMA_FIELDS if n in low]
    fema_parcel = bool(fema_idx)
    parcel_idx = [low.index(n) for n in _FEMA_PARCEL_ADDR if n in low] if fema_parcel else []
    placement_idx = at("placement")
    notes_idx = at("notes") if nena and "notes" in low else None
    addnum_idx = at("add_number") if nena and "add_number" in low else None
    nguid_idx = at("site_nguid")
    unit_idx = [i for i, n in enumerate(low) if n in _UNIT_FIELDS] if nena else []
    text_idx = [i for i, n in enumerate(low)
                if any(h in n for h in _TEXT_HINTS) and n not in nsi_idx
                and i != place_idx and i not in unit_idx
                and not (nena and _STREET_FIELD.match(n))]
    addr_idx = [i for i, n in enumerate(low) if any(h in n for h in _ADDRESS_HINTS)]
    key_idx = [low.index(n) for n in _NENA_ADDR_FIELDS if n in low] if nena else []
    city_idx = next((low.index(n) for n in _CITY_FIELDS if n in low), None)
    zip_idx = next((low.index(n) for n in _ZIP_FIELDS if n in low), None)
    skip = {city_idx, zip_idx} | {i for i, n in enumerate(low)
                                  if n in _CITY_FIELDS or n in _ZIP_FIELDS or n in _ADDR_NOT_STREET}
    street_idx = key_idx or [i for i in addr_idx if i not in skip]

    rec = {"family": family, "texts": [], "address": False, "nsi": None,
           "addr_key": None, "unit": "", "placement": None, "place_kind": None,
           "nena": nena, "place_type": "", "fema": "", "fema_parcel": fema_parcel}
    if nguid_idx is not None:
        rec["nguid"] = text_at(nguid_idx)
    if fema_idx:
        parts = []
        for i in fema_idx:
            v = text_at(i)
            if v and v.lower() not in (p.lower() for p in parts):
                parts.append(v)
        rec["fema"] = " - ".join(parts)
    for i in text_idx:
        name = names[i]
        v = values[i]
        if not _is_null(v) and str(v).strip() and str(v).strip().lower() not in ("yes", "no"):
            rec["texts"].append("{}={}".format(name, v))
        elif name.lower() == "building" and not _is_null(v):
            rec["texts"].append("building={}".format(v))
    if place_idx is not None:
        v = text_at(place_idx)
        if v:
            phrase, kind = place_type_info(v)
            rec["place_kind"] = kind
            rec["place_type"] = v
            rec["texts"].append("Place_Type={}{}".format(
                v, " [{}]".format(phrase) if phrase and phrase != v.lower() else ""))
    if placement_idx is not None:
        rec["placement"] = text_at(placement_idx).lower() or None
    if notes_idx is not None:
        rec["nena_notes"] = text_at(notes_idx)
    if addnum_idx is not None:
        rec["add_number"] = text_at(addnum_idx)
    # describe() lines 531-532. DateUpdate is what _no_building_911 compares
    # with the footprint imagery.
    date_idx = at("dateupdate") if nena and "dateupdate" in low else None
    if date_idx is not None:
        rec["date_update"] = parse_record_date(values[date_idx])
    if parcel_idx and text_at(parcel_idx[0]):
        rec["parcel"] = re.sub(r"\s+", " ", " | ".join(
            text_at(i) for i in parcel_idx).upper()).strip(" |")
    street_parts = [p for p in (text_at(i) for i in street_idx) if p]
    key_parts = [p for p in (text_at(i) for i in key_idx) if p]
    if (street_parts or key_parts) and not fema_parcel:
        rec["address"] = True
        id_parts = [p for p in (text_at(i) for i in addr_idx) if p]
        rec["unit"] = " ".join(p for p in (text_at(i) for i in unit_idx) if p)
        use = key_parts or street_parts or id_parts
        rec["addr_key"] = re.sub(r"\s+", " ", " | ".join(use + [rec["unit"]]).lower())
    street = " ".join(p for p in (text_at(i) for i in street_idx) if p)
    if street:
        if rec["unit"]:
            street += " " + rec["unit"]
        rec["addr_text"] = re.sub(r"\s+", " ", street).strip()
        rec["city"] = text_at(city_idx) if city_idx is not None else ""
        rec["zip"] = text_at(zip_idx) if zip_idx is not None else ""
    if nsi_idx:
        nsi = {}
        for k, i in nsi_idx.items():
            v = values[i]
            nsi[k] = None if _is_null(v) else v
        rec["nsi"] = nsi
    return rec


def _apply_review(rec, rv, n_units, per):
    """structures.py lines 2302-2335. An engineer review wins over the automatic reading."""
    done = []
    cat = rv.get("category")
    if cat in (CAT_DWELLING, CAT_OCCUPIED, CAT_UNVERIFIED, CAT_NOT_HABITABLE) \
            and cat != rec["category"]:
        rec["category"] = cat
        rec["habitable"] = ("Yes" if cat in (CAT_DWELLING, CAT_OCCUPIED)
                            else "Unverified" if cat == CAT_UNVERIFIED else "No")
        if cat == CAT_DWELLING and not rec["persons"]:
            rec["persons"], rec["persons_basis"] = n_units * per, \
                "{} per dwelling (TM 11)".format(per)
        elif cat in (CAT_UNVERIFIED, CAT_NOT_HABITABLE):
            rec["persons"], rec["persons_basis"] = 0, "-"
        done.append("category")
    typ = rv.get("acer_type")
    if typ in (TYPE_HABITABLE, TYPE_HOUSE, TYPE_MOBILE):
        rec["mobile_rule"], rec["mobile_occupied"] = "", False
    if typ in (TYPE_HABITABLE, TYPE_HOUSE, TYPE_MOBILE) and typ != rec["acer_type"]:
        rec["acer_type"] = typ
        rec["type_basis"] = "engineer review"
        rec["type_conflict"] = False
        done.append("type")
    if rv.get("persons") is not None:
        rec["persons"] = int(rv["persons"])
        rec["persons_basis"] = "engineer review"
        done.append("persons")
    rec["reviewed"] = "{} {}{}{}".format(
        rv.get("reviewer", ""), rv.get("date", ""),
        " ({})".format(", ".join(done)) if done else " (confirmed)",
        ": " + rv["note"] if rv.get("note") else "").strip()


def _misplaced_text(m):
    # lone911.py lines 294-296
    return "possibly misplaced: {:.0f} m from its address on {}; expected location near " \
        "{:.5f},{:.5f}".format(m["dist_m"], m["street"], m["lat"], m["lon"])


def _interpret(rec, min_area_ft2=DEFAULT_MIN_UNVERIFIED_AREA_FT2,
               persons_per_dwelling=TM11_PERSONS_PER_DWELLING, mobile_shape=True,
               mobile_max_width_ft=MOBILE_MAX_WIDTH_FT, mobile_min_ratio=MOBILE_MIN_RATIO,
               mobile_min_length_ft=MOBILE_MIN_LENGTH_FT,
               mobile_max_length_ft=MOBILE_MAX_LENGTH_FT, mobile_lot_units=True,
               mobile_ms_width_allowance_ft=MOBILE_MS_WIDTH_ALLOWANCE_FT,
               ms_imagery_assumed_date=None):
    """Category, habitability, ACER type and occupancy. structures.py lines 1916-2299.

    The body is the plugin function. Geometry-only steps (oriented boxes,
    park polygons) are replaced by attributes the caller already has:
    ``dims_ft`` / ``shape_dims``, ``mobile_park``, ``lone_address``,
    ``site_anchor``, ``dup_of``.
    """
    nsi_recs = [s["nsi"] for s in rec["sources"] if s.get("nsi")]
    texts = " ; ".join(t for s in rec["sources"] if not s.get("fema_parcel")
                       for t in s["texts"])
    norm = _norm_text(texts)
    mobile_basis, category, lifeline, occ_codes = [], None, False, []
    units, night, day = 0, 0.0, 0.0
    has_pop = False
    sqft = None
    unit_keys = set()
    nsi_units = []

    for src in rec["sources"]:
        n = src.get("nsi")
        if not n:
            continue
        # structures.py line 1953. The inventory always sets xy (line 1537)
        # from the feature point, so a missing xy is not "the same structure".
        key = n.get("fd_id") if n.get("fd_id") is not None else src.get("xy")
        if key is None:
            key = id(src)
        if key in unit_keys:
            continue
        unit_keys.add(key)
        nsi_units.append(n)
        occ = str(n.get("occtype") or "").upper()
        bt = str(n.get("bldgtype") or "").upper()
        occ_codes.append(occ or "?")
        if _num(n.get("sqft")):
            sqft = max(sqft or 0, _num(n.get("sqft")))
        if any(_num(n.get(k)) is not None for k in ("pop2amu65", "pop2amo65",
                                                      "pop2pmu65", "pop2pmo65")):
            has_pop = True
        night += sum(_num(n.get(k)) or 0 for k in ("pop2amu65", "pop2amo65"))
        day += sum(_num(n.get(k)) or 0 for k in ("pop2pmu65", "pop2pmo65"))
        if occ.startswith("RES2") or bt == "H":
            mobile_basis.append("NSI {}".format("RES2" if occ.startswith("RES2") else "bldgtype H"))
        if occ.startswith("RES"):
            category = CAT_DWELLING
            units += 1
        elif occ.startswith(("COM", "IND", "EDU", "GOV", "REL")):
            category = category or CAT_OCCUPIED
            if occ.startswith(("COM6", "GOV2")):
                lifeline = True
        elif occ.startswith("AGR"):
            category = category or CAT_UNVERIFIED
    nsi_category = category

    if KW_MOBILE.search(norm):
        mobile_basis.append("attributes: {}".format(KW_MOBILE.search(norm).group(0)))
    if KW_LIFELINE.search(norm):
        lifeline = True
    norm_hab = KW_NONHAB.sub(" ", norm)
    kw_dwelling = bool(KW_DWELLING.search(norm_hab)) or bool(KW_MOBILE.search(norm))
    kw_occupied = bool(KW_OCCUPIED.search(norm_hab))
    kw_nonhab = bool(KW_NONHAB.search(norm))
    has_address = any(s.get("address") for s in rec["sources"] if not s.get("fema_parcel"))
    place_kinds = {s.get("place_kind") for s in rec["sources"]}
    if _PT_MOBILE in place_kinds and not mobile_basis:
        mobile_basis.append("address Place_Type")

    if category is None:
        if kw_dwelling:
            category = CAT_DWELLING
        elif kw_occupied or lifeline:
            category = CAT_OCCUPIED
        elif kw_nonhab:
            category = CAT_NOT_HABITABLE
        elif _PT_UNVERIFIED in place_kinds:
            category = CAT_UNVERIFIED
        elif has_address:
            category = CAT_DWELLING
        elif rec["footprint"] and rec["area_ft2"] is not None and rec["area_ft2"] < min_area_ft2:
            category = CAT_NOT_HABITABLE
        else:
            category = CAT_UNVERIFIED
    elif category == CAT_UNVERIFIED and (kw_dwelling or kw_occupied):
        category = CAT_DWELLING if kw_dwelling else CAT_OCCUPIED

    nd_srcs = [s for s in rec["sources"] if s.get("nena") and s.get("address")
               and s.get("family") == "NDGISHUB"]
    nd_addr = bool(nd_srcs)

    site_note = ""
    site = rec.get("site_anchor")
    fema_txt = " ".join(s.get("fema") or "" for s in rec["sources"]).lower()
    if site and not nd_addr and not mobile_basis and rec.get("mobile_park") is None \
            and "multi" not in fema_txt and "manufactured" not in fema_txt:
        where = "the 911 address of its parcel ({}) is on structure {}".format(
            site["parcel"], ", ".join(str(i) for i in site["ids"][:3])
            + (" ..." if len(site["ids"]) > 3 else ""))
        if category == CAT_DWELLING and nsi_category == CAT_DWELLING and not kw_dwelling:
            category = CAT_UNVERIFIED
            site_note = "NSI lists it as residential ({}), but {} - probably an outbuilding; " \
                "verify".format(", ".join(sorted({c for c in occ_codes if c.startswith("RES")})),
                                where)
        elif category == CAT_UNVERIFIED and nsi_category in (None, CAT_UNVERIFIED) \
                and not (kw_dwelling or kw_occupied or has_address):
            category = CAT_NOT_HABITABLE
            site_note = "outbuilding: no source says it is habitable and {}".format(where)
    lone = bool(rec.get("lone_address")) and not (
        place_kinds & {_PT_DWELLING, _PT_MOBILE, _PT_OCCUPIED})
    nondwelling = _nondwelling_911(nd_srcs) if lone else ""
    no_bldg_counted, no_bldg_note = _no_building_911(rec, nd_srcs, ms_imagery_assumed_date) \
        if lone else (None, "")
    mis = rec.get("misplaced") if lone else None
    mis_far = bool(mis and mis.get("far"))
    other_evidence = bool(nondwelling)
    if no_bldg_counted is True and not other_evidence:
        rec["ms_kept_newer"] = {"upd": rec.get("_ms_upd"), "img": rec.get("_ms_img"),
                                "assumed": rec.get("_ms_assumed"),
                                "basis": rec.get("_ms_basis")}
    else:
        rec.pop("ms_kept_newer", None)
    if no_bldg_counted is False and not other_evidence:
        rec["ms_dropped"] = {"upd": rec.get("_ms_upd"), "assumed": rec.get("_ms_assumed"),
                             "img": rec.get("_ms_img"), "basis": rec.get("_ms_basis"),
                             "review": bool(mis_far and mis.get("ms_near_expected"))}
    else:
        rec.pop("ms_dropped", None)
    if no_bldg_counted is False and not nondwelling:
        nondwelling = no_bldg_note
    parcel_note = _parcel_911_note(nd_srcs) if lone else ""
    mis_note = ""
    if mis_far:
        mis_note = _misplaced_text(mis)
        if mis.get("ms_near_expected"):
            mis_note += "; a Microsoft footprint is within {:.0f} ft of the expected " \
                "location{}".format(LONE_911_MS_FT, " - review item, not a silent drop"
                                    if no_bldg_counted is False else "")
    rec["lone_flags"] = [n for n in (no_bldg_note if no_bldg_counted else "", parcel_note,
                                     mis_note) if n] if lone else []
    dup = rec.get("dup_of") if lone else None
    if lone:
        site_note = "911 point with no building (H1 default): no building outline within " \
            "{:.0f} ft and no NSI structure - counted as habitable by the ND site address " \
            "rule; field access, vacant lot, tower or utility site? verify".format(
                ADDRESS_SNAP_FT)
        if rec.get("ms_near_300"):
            site_note += "; a Microsoft footprint is within {:.0f} ft, so the no-building " \
                "rule does not apply".format(LONE_911_MS_FT)
        if nondwelling and nondwelling == no_bldg_note:
            category = CAT_UNVERIFIED
            site_note = "911 point with no building: {}".format(no_bldg_note)
            if mis_note:
                site_note += "; " + mis_note
        elif nondwelling:
            category = CAT_UNVERIFIED
            site_note = "911 point with no building: {} - probably not a dwelling, not " \
                "counted (unverified); verify".format(nondwelling)
        elif dup:
            site_note = "911 point with no building - the same site as structure {} ({}); " \
                "not counted again".format(dup[0], dup[1])
        if rec["lone_flags"] and not nondwelling:
            site_note += "; " + "; ".join(rec["lone_flags"])

    addr_note = ""
    if nd_addr and category not in (CAT_DWELLING, CAT_OCCUPIED) and not nondwelling:
        odd = sorted({s.get("place_type") or "" for s in nd_srcs
                      if s.get("place_kind") in (_PT_NONHAB, _PT_UNVERIFIED)} - {""})
        was = category
        category = CAT_OCCUPIED if (kw_occupied or _PT_OCCUPIED in place_kinds) \
            else CAT_DWELLING
        addr_note = "ND site address{} - habitable by rule (automatic reading: {}); " \
            "verify".format(" (Place_Type {})".format(", ".join(odd)) if odd else "",
                            was.lower())

    strong = list(mobile_basis)
    weak = []
    if mobile_lot_units:
        lots = []
        for s in rec["sources"]:
            u = s.get("unit") or ""
            if s.get("nena") and u and is_lot_unit(u) and u not in lots:
                lots.append(u)
        if lots:
            weak.append("address unit {}{}".format(
                ", ".join("'{}'".format(u) for u in lots[:3]),
                " (+{} more)".format(len(lots) - 3) if len(lots) > 3 else ""))
    if rec.get("mobile_park") is not None:
        weak.append("inside mobile-home park '{}'".format(rec["mobile_park"] or "unnamed"))
    evidence = strong + weak
    dwelling_like = category in (CAT_DWELLING, CAT_UNVERIFIED)
    is_mobile = bool(evidence) and dwelling_like
    mobile_occupied = (not is_mobile and category == CAT_OCCUPIED and bool(strong)
                       and (_PT_MOBILE in place_kinds or bool(KW_MOBILE_HOME.search(norm))))
    if mobile_occupied:
        is_mobile = True
    conflict = is_mobile and bool(KW_HOUSE_EXPLICIT.search(KW_MOBILE.sub(" ", norm)))
    mobile_rule = "park_lot" if is_mobile and weak and not strong else ""
    shape_txt, shape_conflict = "", False
    shape_hit = None
    if mobile_shape and not evidence and dwelling_like and rec.get("footprint"):
        shape_hit = single_wide_outline(rec, mobile_max_width_ft, mobile_min_ratio,
                                        mobile_min_length_ft, mobile_max_length_ft,
                                        mobile_ms_width_allowance_ft)
    if shape_hit is not None:
        (w_ft, l_ft), kind = shape_hit
        shape_txt = "footprint shape suggests a single-wide manufactured home " \
            "({:.0f} x {:.0f} ft{})".format(
                w_ft, l_ft, ", {} outline".format(kind) if kind and kind != rec.get(
                    "geom_kind") else "")
        house = KW_HOUSE_EXPLICIT.search(norm)
        if house:
            shape_conflict = conflict = True
            shape_txt += " but the attributes say '{}' - house curve kept, verify".format(
                house.group(0))
        else:
            is_mobile = True
            evidence = [shape_txt]
            mobile_rule = "shape"
    mobile_basis = evidence
    if mobile_occupied:
        mobile_basis = evidence + ["on a building read as occupied non-residential - verify"]
    addr_units = 0
    if not units:
        keys = {s["addr_key"] for s in rec["sources"]
                if s.get("nena") and s.get("addr_key")
                and s.get("place_kind") not in (_PT_OCCUPIED, _PT_NONHAB)}
        with_unit = {s["addr_key"] for s in rec["sources"]
                     if s.get("addr_key") in keys and s.get("unit")}
        addr_units = len(with_unit) if with_unit else len(keys)
    if category == CAT_DWELLING:
        per = persons_per_dwelling
        n_units = max(1, units or addr_units)
        persons = n_units * per
        if any(str(c).startswith(("RES3", "RES4", "RES5", "RES6")) for c in occ_codes):
            persons = max(persons, int(round(night)))
        if persons != n_units * per:
            basis = "NSI night population"
        elif not units and addr_units > 1:
            basis = "{} per dwelling (TM 11) x {} address units".format(per, addr_units)
        else:
            basis = "{} per dwelling (TM 11)".format(per)
    elif category == CAT_OCCUPIED:
        persons = int(round(max(day, night)))
        basis = "NSI day/night population" if persons else "no occupancy data"
        if not persons and nd_addr:
            persons = persons_per_dwelling
            basis = "{} per dwelling (TM 11) - ND address, no occupancy data; " \
                "verify".format(persons_per_dwelling)
    else:
        persons, basis = 0, "-"

    fema = []
    for s in rec["sources"]:
        if s.get("fema") and s["fema"] not in fema:
            fema.append(s["fema"])
    if not fema:
        for c in occ_codes:
            lab = hazus_label(c) if c and c != "?" else ""
            if lab and lab not in fema:
                fema.append(lab)
    fema_category = "; ".join(fema)

    camp = next((s["camp"] for s in rec["sources"] if s.get("camp")), None)
    if camp is not None:
        category, lifeline, conflict = CAT_OCCUPIED, False, False
        is_mobile = True
        mobile_rule, mobile_occupied, shape_conflict = "", False, False
        mobile_basis = ["campground / RV park (RVs, trailers, tents) - TM 11 Fig. 3 curve"]
        sites = camp.get("sites")
        if sites:
            persons = int(sites) * persons_per_dwelling
            basis = "{} sites x {} persons (OSM capacity) - seasonal, verify".format(
                sites, persons_per_dwelling)
        else:
            persons = persons_per_dwelling
            basis = "campground: number of sites unknown - counted as one party, verify"
    rec.update({
        "category": category,
        "habitable": ("Yes" if category in (CAT_DWELLING, CAT_OCCUPIED)
                      else "Unverified" if category == CAT_UNVERIFIED else "No"),
        "acer_type": TYPE_MOBILE if is_mobile else TYPE_HABITABLE if nd_addr and camp is None
        else TYPE_HOUSE,
        "type_basis": "; ".join(mobile_basis) if is_mobile else "; ".join(
            ["ND site address - habitable; house-on-foundation curve (TM 11 Fig. 2)"
             if nd_addr and camp is None else "no manufactured-home evidence"]
            + ([shape_txt] if shape_conflict else [])),
        "mobile_rule": mobile_rule,
        "mobile_occupied": bool(mobile_occupied),
        "nd_address": bool(nd_addr and camp is None),
        "address_note": addr_note if camp is None else "",
        "site_note": site_note if camp is None else "",
        "fema_category": fema_category,
        "type_conflict": conflict,
        "lifeline": lifeline,
        "persons": persons,
        "persons_basis": basis,
        "occupancy": ", ".join(sorted(set(occ_codes))) if occ_codes else texts[:120],
        "sqft": sqft,
        "fd_id": ", ".join(sorted({str(n.get("fd_id")) for n in nsi_recs
                                   if n.get("fd_id") is not None})),
        "nsi_units": nsi_units,
        "pop_night": night if has_pop else None, "pop_day": day if has_pop else None,
        "reviewed": "",
        "camp": camp,
    })
    if camp is not None:
        rec["occupancy"] = "{} (overnight recreation){}".format(
            camp.get("category") or "Campground",
            ": " + camp["name"] if camp.get("name") else "")
    if dup and rec["habitable"] == "Yes":
        rec["dwelling_extra"] = True
        rec["_restored_dup"] = True
        rec["persons"] = 0
        rec["persons_basis"] = "same dwelling as structure {} ({})".format(dup[0], dup[1])
    elif rec.pop("_restored_dup", None):
        rec["dwelling_extra"] = False
    rv = rec.get("review")
    if rv:
        _apply_review(rec, rv, max(1, units or addr_units), persons_per_dwelling)


def interpret(rec, **kwargs):
    """Run ``_interpret`` on one plain record. Returns the same dict."""
    rec.setdefault("sources", [])
    rec.setdefault("footprint", False)
    if "area_ft2" not in rec:
        rec["area_ft2"] = None
    _interpret(rec, **kwargs)
    return rec


def make_structure(struct_id, x, y, parts, **extra):
    """A structure point from ``(family, attributes)`` parts, then ``interpret``.

    ``parts`` is what a QGIS feature's fields would have been. ``extra`` may
    set ``footprint``, ``ring``, ``dims_ft``, ``lone_address``, ``review``
    and the other inputs ``_interpret`` reads. ``interpret`` clears
    ``reviewed``; set that string afterwards if it is the Review column.
    """
    sources = [source_from_attributes(fam, attrs) for fam, attrs in parts]
    rec = {
        "id": struct_id,
        "x": float(x),
        "y": float(y),
        "sources": sources,
        "families": {s["family"] for s in sources},
        "footprint": False,
        "area_ft2": None,
    }
    rec.update(extra)
    return interpret(rec)


# ------------------------------------------------- habitable-only filter --
# Copied from DamSafety_Hazard/dvchart.py lines 94-338, without TM 11 zones
# and without writing a chart. select() there calls TM11.zone; habitable_only
# does not.

def _dv_text(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    return str(v).strip()


# A US thousands-grouped number: 1,234 or 12,345,678.9. Anything else with a
# comma is read with a decimal comma (2,5 -> 2.5), as dvchart.py reads every comma.
_THOUSANDS_GROUPED = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d*)?$")


def _dv_num(v, default=None):
    """float(v), or default when v is empty or not a number.

    A string with commas: thousands groups ('2,000' -> 2000.0, '1,234.5' ->
    1234.5, the form a US attribute table or CSV export writes) are read as
    such; a comma not grouping three digits is a decimal comma ('2,5' -> 2.5).
    dvchart.py replaced every comma with a point, which read '2,000' as 2.0
    and could not read '1,234.5' at all.
    """
    if v is None or v == "":
        return default
    try:
        text = str(v).strip()
        if "," in text:
            if _THOUSANDS_GROUPED.match(text):
                text = text.replace(",", "")
            elif "." in text:
                return default
            else:
                text = text.replace(",", ".")
        return float(text)
    except (TypeError, ValueError):
        return default


def _truthy_flag(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    k = str(v).strip().lower()
    if k in ("1", "true", "t", "yes", "y"):
        return True
    if k in ("0", "false", "f", "no", "n"):
        return False
    return None


def has_911(rec):
    """True when this structure is an ND 911 address point. dvchart.py lines 127-184."""
    flag = rec.get("is_911")
    if flag is None:
        for k in ("nd911", "address_point_911"):
            if rec.get(k) is not None and rec.get(k) != "":
                flag = rec.get(k)
                break
    tf = _truthy_flag(flag)
    if tf is not None:
        return tf
    src = str(rec.get("address_source") or rec.get("source") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if src in SOURCES_911:
        return True
    if str(rec.get("placed") or "").strip().lower() == "911 address point":
        return True
    nguid = rec.get("nguid") or rec.get("ND_Site_NGUID") or rec.get("ng911_guid")
    if _dv_text(nguid):
        return True
    n = rec.get("ND_Address_Points", rec.get("nd_address_points"))
    if _dv_num(n, 0) > 0:
        return True
    fams = rec.get("families") or ()
    fam_l = {str(f).strip().upper() for f in fams}
    if ND_FAMILY in fam_l or "ND GIS HUB" in fam_l:
        return True
    if any(str(f).strip().lower().replace("-", "_").replace(" ", "_") in SOURCES_911 for f in fams):
        return True
    srcs = rec.get("sources")
    if isinstance(srcs, (list, tuple)):
        for s in srcs:
            if not isinstance(s, dict):
                continue
            if (s.get("family") or "").upper() == ND_FAMILY:
                return True
            if _dv_text(s.get("nguid") or s.get("ng911_guid")):
                return True
            fam = str(s.get("family") or s.get("source") or "").strip().lower().replace("-", "_")
            if fam in SOURCES_911:
                return True
            if str(s.get("placed") or "").strip().lower() == "911 address point":
                return True
    col = rec.get("Sources")
    if isinstance(col, str):
        bits = [b.strip().lower().replace("-", "_").replace(" ", "_") for b in col.replace(";", ",").split(",")]
        if ND_FAMILY.lower() in bits or any(b in SOURCES_911 for b in bits):
            return True
    return False


def is_habitable_yes(rec):
    """dvchart.py lines 256-262."""
    v = rec.get("habitable", rec.get("Habitable"))
    if v is True:
        return True
    if v is False:
        return False
    return _dv_text(v).lower() in ("yes", "1", "true", "y")


def _review_from_existing(rec):
    """dvchart.py lines 187-224."""
    from_file = rec.get("reviewed_habitable")
    if from_file in (YES, NO, True, False):
        return YES if from_file in (YES, True) else NO
    if isinstance(from_file, str) and from_file.strip():
        k = from_file.strip().lower()
        if k in ("yes", "y", "true"):
            return YES
        if k in ("no", "n", "false"):
            return NO
    rv = rec.get("review")
    if isinstance(rv, dict):
        cat = _dv_text(rv.get("category") or "").lower()
        if cat in ("dwelling", "occupied non-residential", "occupied"):
            return YES
        if cat in ("not habitable", "not_habitable"):
            return NO
        if cat in ("unverified",):
            return UNVERIFIED
        if cat in ("confirmed", "") and (rv.get("reviewer") or rv.get("date") or rv.get("note")
                                         or rv.get("acer_type") or rv.get("persons") is not None):
            if is_habitable_yes(rec):
                return YES
            hab = _dv_text(rec.get("habitable", rec.get("Habitable"))).lower()
            if hab in ("no", "false", "0"):
                return NO
            return UNVERIFIED
    if any(_dv_text(rec.get(k)) for k in ("reviewed", "Reviewed")):
        if is_habitable_yes(rec):
            return YES
        hab = _dv_text(rec.get("habitable", rec.get("Habitable"))).lower()
        if hab in ("no", "false", "0"):
            return NO
        return UNVERIFIED
    return None


def reviewed_habitable_of(rec):
    """dvchart.py lines 227-232. yes / no, or None when not explicitly reviewed."""
    v = _review_from_existing(rec)
    if v in (YES, NO):
        return v
    return None


def is_reviewed(rec):
    """dvchart.py lines 235-253."""
    if reviewed_habitable_of(rec) in (YES, NO):
        return True
    rv = rec.get("review")
    if isinstance(rv, dict) and any(_dv_text(str(rv.get(k) or "")) for k in
                                    ("category", "acer_type", "persons", "reviewer",
                                     "date", "note")):
        return True
    for key in ("reviewed", "Reviewed"):
        if _dv_text(rec.get(key)):
            return True
    return False


def habitability_status(rec):
    """(status, basis) under the 911 / reviewed rule. dvchart.py lines 265-284.

    The review wins. A non-911 structure is unverified until reviewed. A 911
    point is yes unless Habitable is No (or a review says no).
    """
    rv = reviewed_habitable_of(rec)
    if rv == YES:
        return YES, BASIS_REVIEWED
    if rv == NO:
        return NO, BASIS_REVIEWED_NOT
    if not has_911(rec):
        return UNVERIFIED, BASIS_UNREVIEWED
    hab = rec.get("habitable", rec.get("Habitable"))
    if hab is False or _dv_text(hab).lower() in ("no", "false", "0"):
        return NO, BASIS_911_NOT
    if is_habitable_yes(rec) or hab in (None, ""):
        return YES, BASIS_911
    return UNVERIFIED, BASIS_911_NOT


def depth_of(rec):
    """dvchart.py lines 287-288."""
    return _dv_num(rec.get("max_depth", rec.get("Max_Depth_ft", rec.get("depth_ft"))))


def velocity_of(rec):
    """dvchart.py lines 291-293."""
    v = _dv_num(rec.get("max_vel", rec.get("Max_Vel_fps", rec.get("velocity_fps"))))
    return 0.0 if v is None else v


def is_wet(rec, wet_min=0.0):
    """dvchart.py lines 313-315."""
    d = depth_of(rec)
    return d is not None and d > wet_min


def role_of(rec, wet_min=0.0):
    """Chart bucket. dvchart.py lines 318-338.

    One of dry, 911, reviewed_habitable, unreviewed_non911, not_plotted.
    """
    if rec.get("dwelling_extra"):
        return "not_plotted"
    if not is_wet(rec, wet_min):
        return "dry"
    status, basis = habitability_status(rec)
    if status == YES and has_911(rec) and basis == BASIS_911:
        return ROLE_911
    if status == YES and (basis == BASIS_REVIEWED or (reviewed_habitable_of(rec) == YES and not has_911(rec))):
        return ROLE_REVIEWED
    if status == YES and has_911(rec):
        return ROLE_911
    if not has_911(rec):
        return "unreviewed_non911"
    return "not_plotted"


def habitable_only(structs, wet_min=0.0):
    """The habitable-only filter. dvchart.py ``select`` lines 436-501, without zones.

    Plotted roles are ``911`` and ``reviewed_habitable``. Classification
    fields on the records are not written. There is no ACER zone on the points.
    """
    pts, left = [], {"dry": 0, "unreviewed_non911": 0, "unreviewed_non911_habitable": 0,
                     "not_plotted": 0, "no_depth": 0}
    for rec in structs or []:
        role = role_of(rec, wet_min)
        if role == "dry":
            if depth_of(rec) is None:
                left["no_depth"] += 1
            else:
                left["dry"] += 1
            continue
        if role == "unreviewed_non911":
            left["unreviewed_non911"] += 1
            if is_habitable_yes(rec):
                left["unreviewed_non911_habitable"] += 1
            continue
        if role == "not_plotted":
            left["not_plotted"] += 1
            continue
        status, basis = habitability_status(rec)
        pts.append({
            "id": "" if rec.get("id") is None else str(rec.get("id")),
            "role": role,
            "habitable_status": status,
            "habitability_basis": basis,
            "has_911": has_911(rec),
            "depth_ft": float(depth_of(rec)),
            "velocity_fps": float(velocity_of(rec)),
            "acer_type": rec.get("acer_type") or "",
        })
    return {"points": pts, "left_out": left}


def listed_for_review(rec):
    """True when ``structures_to_layer`` would keep the structure.

    structures.py lines 3745-3751. Not habitable is dropped. Dry is dropped
    unless the 20 m rule flagged ``nodata_dry_review``. Zone is not set in
    this stage, so a positive depth is not dry (structure_outcome lines
    3404-3423 with zone unset).
    """
    if rec.get("category") == CAT_NOT_HABITABLE:
        return False
    if rec.get("max_depth") is None and rec.get("eval_failed"):
        return True
    depth = rec.get("max_depth")
    if depth is None or depth <= 0:
        return rec.get("nodata_flag") == FLAG_DRY_REVIEW
    return True


# ----------------------------------------------------------------- sampling --

_SAMPLE_KEYS = ("max_depth", "max_vel", "sampling", "n_cells", "nodata_flag", "cell_m",
                "neighbourhood", "nodata_neighbourhood_min_cell_m", "eval_failed",
                "vel_missing")


def _reset_sample(rec):
    # The sampling half of structures.py _RESET, lines 2856-2869. Zone keys
    # are not created.
    rec["max_depth"] = None
    rec["max_vel"] = None
    rec["sampling"] = ""
    rec["n_cells"] = 0
    rec["nodata_flag"] = None
    rec["cell_m"] = None
    rec["neighbourhood"] = False
    rec["nodata_neighbourhood_min_cell_m"] = None
    rec["eval_failed"] = None
    rec["vel_missing"] = False


def _as_raster(raster, gt, nodata):
    """(array, geotransform, nodata) from an array or a mapping with those keys."""
    if isinstance(raster, dict):
        arr = np.asarray(raster["array"], dtype=np.float64)
        gt = raster.get("gt", gt)
        if "nodata" in raster:
            nodata = raster["nodata"]
        return arr, gt, nodata
    return np.asarray(raster, dtype=np.float64), gt, nodata


def _cell_rc(gt, x, y):
    c = int(math.floor((float(x) - float(gt[0])) / float(gt[1])))
    r = int(math.floor((float(y) - float(gt[3])) / float(gt[5])))
    return r, c


def _inside(shape, r, c):
    return 0 <= r < shape[0] and 0 <= c < shape[1]


def _centre(gt, r, c):
    return (gt[0] + (c + 0.5) * gt[1] + (r + 0.5) * gt[2],
            gt[3] + (c + 0.5) * gt[4] + (r + 0.5) * gt[5])


def _read_at(arr, gt, nodata, x, y):
    r, c = _cell_rc(gt, x, y)
    if not _inside(arr.shape, r, c):
        return None
    v = float(arr[r, c])
    if nodata is not None:
        try:
            nv = float(nodata)
        except (TypeError, ValueError):
            nv = None
        if nv is not None and math.isfinite(nv) and v == nv:
            return None
    if not math.isfinite(v):
        return None
    return v


def _ring_contains(x, y, ring):
    n = len(ring)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-30) + xi):
            inside = not inside
        j = i
    return inside


def _dist_to_seg(x, y, x0, y0, x1, y1):
    dx, dy = x1 - x0, y1 - y0
    len2 = dx * dx + dy * dy
    if len2 <= 0:
        return math.hypot(x - x0, y - y0)
    t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / len2))
    return math.hypot(x - (x0 + t * dx), y - (y0 + t * dy))


def _near_ring(x, y, ring, edge):
    if _ring_contains(x, y, ring):
        return True
    if edge <= 0:
        return False
    n = len(ring)
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        if _dist_to_seg(x, y, x0, y0, x1, y1) <= edge + 1e-9:
            return True
    return False


def _cells_for(rec, gt, shape, radius, edge):
    """Cell centres the plugin would read, and the sampling label if they are wet.

    A point uses the disc of its radius (evaluate_structures lines 3019-3027).
    A footprint ring uses centres inside the ring, or within ``edge`` of it
    when the edge buffer is not zero (lines 2994-3006, edge_ft 0 in the
    NoData tests). No centre in that area: the cell under the point
    (lines 3136-3147).
    """
    ny, nx = shape
    found = []
    ring = rec.get("ring") if rec.get("footprint") else None
    if ring:
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        minx, maxx = min(xs) - edge, max(xs) + edge
        miny, maxy = min(ys) - edge, max(ys) + edge
        # cell window covering the ring
        corners = [(minx, miny), (minx, maxy), (maxx, miny), (maxx, maxy)]
        rows, cols = zip(*(_cell_rc(gt, x, y) for x, y in corners))
        r0, r1 = max(0, min(rows) - 1), min(ny - 1, max(rows) + 1)
        c0, c1 = max(0, min(cols) - 1), min(nx - 1, max(cols) + 1)
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                cx, cy = _centre(gt, r, c)
                if _near_ring(cx, cy, ring, edge):
                    found.append((r, c, cx, cy))
        label = SAMPLING_AREA
    else:
        x, y = float(rec["x"]), float(rec["y"])
        dx, dy = abs(float(gt[1])), abs(float(gt[5]))
        n = int(math.ceil(radius / min(dx, dy))) + 1 if radius > 0 and min(dx, dy) > 0 else 1
        r0, c0 = _cell_rc(gt, x, y)
        for r in range(r0 - n, r0 + n + 1):
            for c in range(c0 - n, c0 + n + 1):
                if not _inside(shape, r, c):
                    continue
                cx, cy = _centre(gt, r, c)
                if math.hypot(cx - x, cy - y) <= radius + 1e-9:
                    found.append((r, c, cx, cy))
        label = SAMPLING_AREA
    if found:
        return found, label
    r, c = _cell_rc(gt, rec["x"], rec["y"])
    if _inside(shape, r, c):
        cx, cy = _centre(gt, r, c)
        return [(r, c, cx, cy)], SAMPLING_COARSE
    return [], SAMPLING_COARSE


def _point_radius_ft(rec, point_radius_ft):
    # evaluate_structures lines 3020-3023
    r_ft = float(point_radius_ft)
    if rec.get("sqft"):
        r_ft = max(5.0, math.sqrt(float(rec["sqft"]) / math.pi))
    return r_ft


def _fill_missing_velocity(vals):
    """structures.py lines 2440-2453."""
    finite = [v for v in vals if v is not None and math.isfinite(v)]
    fill = max(finite) if finite else 0.0
    return [fill if (v is None or not math.isfinite(v)) else v for v in vals]


def evaluate_structures(structs, depth, velocity=None, gt=None, nodata=-9999.0,
                        point_radius_ft=DEFAULT_POINT_RADIUS_FT, edge_ft=OSM_EDGE_BUFFER_FT,
                        linear_units=1.0, geographic=False, lat=None):
    """Sample depth and velocity and apply the 20 m NoData-receptor rule.

    ``depth`` and ``velocity`` are arrays, or mappings with ``array``,
    ``gt`` and ``nodata``. ``gt`` is a GDAL geotransform. A velocity mapping
    keeps its own geotransform; both rasters are read in the same coordinates.
    Values equal to ``nodata`` are NoData. A point outside the depth raster
    is NoData, as ``RasterSampler.values_at`` returns NaN there. A finite 0
    stays dry and is not filled from a neighbour (structures.py lines
    3148-3218).

    A point is read over a disc of its radius plus the edge buffer
    (structures.py lines 3019-3025: ``reach = r_disc + edge``). On a
    geographic grid with no ``lat``, the latitude is the raster midpoint
    (``sampler_cell_size_m`` lines 56-60).

    Does not set ``zone``. ACER TM 11 is stage 2. Returns ``structs``.
    """
    depth, gt, nodata = _as_raster(depth, gt, nodata)
    if gt is None:
        raise ValueError("a GDAL geotransform is required")
    gt = tuple(float(v) for v in gt)
    vel_arr, vel_gt, vel_nodata = None, gt, nodata
    if velocity is not None:
        vel_arr, vel_gt, vel_nodata = _as_raster(velocity, gt, nodata)
        vel_gt = tuple(float(v) for v in vel_gt)
    if geographic and lat is None:
        lat = _raster_latitude(gt, depth.shape)
    policy = nodata_policy(cell_size_m(
        gt[1], gt[5], linear_units=linear_units, geographic=geographic, lat=lat))
    edge_map = feet_to_map_units(
        edge_ft, linear_units=linear_units, geographic=geographic, lat=lat)

    for rec in structs:
        _reset_sample(rec)
        try:
            r_ft = _point_radius_ft(rec, point_radius_ft)
            radius = feet_to_map_units(
                r_ft, linear_units=linear_units, geographic=geographic, lat=lat)
            radius += edge_map
            cells, label = _cells_for(rec, gt, depth.shape, radius, edge_map)
            depths = [_read_at(depth, gt, nodata, cx, cy) for _r, _c, cx, cy in cells]
            finite = [d for d in depths if d is not None]
            wet_idx = [i for i, d in enumerate(depths) if is_wet_value(d)]
            if wet_idx:
                rec["sampling"] = label
                dsel = [depths[i] for i in wet_idx]
                if vel_arr is None:
                    rec["max_vel"] = None
                else:
                    raw = []
                    for i in wet_idx:
                        _r, _c, cx, cy = cells[i]
                        raw.append(_read_at(vel_arr, vel_gt, vel_nodata, cx, cy))
                    if any(v is None or not math.isfinite(v) for v in raw):
                        rec["vel_missing"] = True
                        raw = _fill_missing_velocity(raw)
                    rec["max_vel"] = float(max(raw)) if raw else None
                rec["max_depth"] = float(max(dsel))
                rec["n_cells"] = len(dsel)
                continue
            # Finite 0 is dry. Do not fill it. max_depth stays None, as _RESET left it
            # (test_nodata_receptors.py test_finite_zero_is_not_filled).
            if finite:
                continue
            # Every requested cell is NoData (or there was no cell). The centre
            # read decides the 20 m path. structures.py lines 3167-3218.
            x, y = float(rec["x"]), float(rec["y"])
            centre = _read_at(depth, gt, nodata, x, y)
            if not is_nodata(centre):
                continue
            xs, ys = neighbourhood_centres(gt, depth.shape[1], depth.shape[0], [(x, y)])
            nd, nv = [], []
            for x1, y1 in zip(xs, ys):
                nd.append(_read_at(depth, gt, nodata, x1, y1))
                if vel_arr is None:
                    nv.append(None)
                else:
                    nv.append(_read_at(vel_arr, vel_gt, vel_nodata, x1, y1))
            peak = peak_wet_cells(nd, None if vel_arr is None else nv)
            # An empty sampling string is the coarse-centre label. The area
            # label is not used here: evaluate_structures only keeps it once
            # a wet cell has been kept. structures.py lines 3202-3204.
            plain = rec.get("sampling") or SAMPLING_COARSE
            decided = resolve_nodata(True, peak, policy, plain_sampling=plain)
            rec["sampling"] = decided["sampling"]
            rec["nodata_flag"] = decided["flag"]
            rec["cell_m"] = decided["cell_m"]
            rec["nodata_neighbourhood_min_cell_m"] = decided["nodata_neighbourhood_min_cell_m"]
            rec["neighbourhood"] = decided["neighbourhood"]
            if decided["flag"] == FLAG_NEIGHBOURHOOD:
                pairs = [(d, v) for d, v in zip(nd, nv) if is_wet_value(d)]
                if pairs:
                    ds = [p[0] for p in pairs]
                    vs = [p[1] for p in pairs]
                    rec["max_depth"] = float(max(ds))
                    if vel_arr is None:
                        rec["max_vel"] = None
                    else:
                        if any(v is None or not math.isfinite(v) for v in vs):
                            rec["vel_missing"] = True
                            vs = _fill_missing_velocity(vs)
                        finite_v = [v for v in vs if v is not None and math.isfinite(v)]
                        rec["max_vel"] = float(max(finite_v)) if finite_v else 0.0
                    rec["n_cells"] = len(ds)
            # nodata_dry_review does not write max_depth. The plugin leaves the
            # reset value None. resolve_nodata's depth 0 is not copied across.
        except Exception as e:
            rec["eval_failed"] = "{}: {}".format(type(e).__name__, e) if str(e) else type(e).__name__
            rec["max_depth"] = None
            rec["max_vel"] = None
    return structs


def structure_flags(rec):
    """The stage-1 flags for one structure. No ACER zone.

    These are the fields a change in the copied rules moves: habitability,
    the 20 m flag, the sample, and the habitable-only role.
    """
    status, basis = habitability_status(rec)
    return {
        "id": "" if rec.get("id") is None else str(rec.get("id")),
        "habitable": rec.get("habitable"),
        "category": rec.get("category"),
        "acer_type": rec.get("acer_type"),
        "persons": rec.get("persons"),
        "persons_basis": rec.get("persons_basis"),
        "nd_address": bool(rec.get("nd_address")),
        "mobile_rule": rec.get("mobile_rule") or "",
        "type_conflict": bool(rec.get("type_conflict")),
        "type_basis": rec.get("type_basis") or "",
        "address_note": rec.get("address_note") or "",
        "site_note": rec.get("site_note") or "",
        "nodata_flag": rec.get("nodata_flag"),
        "sampling": rec.get("sampling") or "",
        "neighbourhood": bool(rec.get("neighbourhood")),
        "cell_m": rec.get("cell_m"),
        "nodata_neighbourhood_min_cell_m": rec.get("nodata_neighbourhood_min_cell_m"),
        "max_depth": rec.get("max_depth"),
        "max_vel": rec.get("max_vel"),
        "chart_role": role_of(rec),
        "habitability_status": status,
        "habitability_basis": basis,
        "listed": listed_for_review(rec),
        "nodata_note": note_for_flag(
            rec.get("nodata_flag"), rec.get("cell_m"),
            rec.get("nodata_neighbourhood_min_cell_m") or NODATA_NEIGHBOURHOOD_MIN_CELL_M),
    }
