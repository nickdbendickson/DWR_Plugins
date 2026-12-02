"""Shared QGIS/GDAL helpers for the processing tools."""
import os
import threading

import numpy as np
from osgeo import gdal, osr
from qgis.core import (QgsFields, QgsField, QgsCoordinateReferenceSystem, QgsCoordinateTransform,
                       QgsProject, QgsFeatureRequest, QgsRectangle, QgsWkbTypes)

from ..core import terrain, hydrocond, gridutil as gu
from ..core.warp_opts import no_overviews
from ..compat import (GEOM_LINE, GEOM_POINT, GEOM_POLYGON)
from ..damsuite import gdalsafe as GS
from ..damsuite import structure_flags as SF
from ..damsuite import midcrest as MC

from qgis.core import QgsProcessingAlgorithm  # noqa: E402


try:            # Core 1.1.0: number inputs in the chosen display unit system (SI or US)
    from DamSafety_Core.ui.unit_widgets import UnitParamsMixin as _UnitParams
except Exception:                                                 # noqa - Core older than 1.1.0
    class _UnitParams(object):
        pass


class UnitAlgorithm(_UnitParams, QgsProcessingAlgorithm):
    """QgsProcessingAlgorithm whose number inputs follow the suite's display units (Core 1.1.0)."""


ALBERS = "EPSG:5070"
FT = 0.3048                      # metres per foot (user-facing depths are in feet since 0.11)
# 0.11.1: no gdal.UseExceptions() - it is process-wide (QGIS and the other plugins); GDAL
# calls go through damsuite.gdalsafe instead, which raises the same errors in both modes.
_lock = threading.Lock()


def hide(param):
    """Mark a Processing parameter hidden (kept for old models / saved histories that still pass
    the metre value; the dialog shows the feet parameter). Works on QGIS 3.x (legacy
    FlagHidden), QGIS 3.36+ / 4 (Qgis.ProcessingParameterFlag.Hidden) and the test mock (no
    flags: ignored)."""
    try:
        from qgis.core import Qgis
        flag = Qgis.ProcessingParameterFlag.Hidden
    except Exception:
        try:
            from qgis.core import QgsProcessingParameterDefinition as D
            flag = D.FlagHidden
        except Exception:
            flag = None
    if flag is not None:
        try:
            param.setFlags(param.flags() | flag)
        except Exception:
            pass
    return param


def feet_or_legacy(alg, params, context, ft_key, m_key, default_ft):
    """The value of a depth threshold in METRES for the model: from the feet parameter
    `ft_key`, unless the caller passed only the old metre parameter `m_key` (a saved model /
    history from before 0.11), which then wins. Returns (metres, feet, source)."""
    legacy = m_key in params and params.get(m_key) not in (None, "") and ft_key not in params
    if legacy:
        m = float(alg.parameterAsDouble(params, m_key, context))
        return m, m / FT, m_key
    ft = alg.parameterAsDouble(params, ft_key, context)
    if ft is None or ft == 0 and ft_key not in params:
        ft = default_ft
    return float(ft) * FT, float(ft), ft_key


def distance_params(add, ft_key, m_key, label_ft, default_ft, min_ft=None, max_ft=None, legacy_label=None):
    """0.13: a user-facing DISTANCE in feet plus its hidden metre twin for saved models / histories
    from before 0.13 (`feet_or_legacy` reads them). `add` is the tool's addParameter; `label_ft`
    should name the unit, e.g. 'Toe search distance beyond the water edge (ft; YOUR value)'."""
    from qgis.core import QgsProcessingParameterNumber
    from ..compat import NUM_DOUBLE
    kw = {}
    if min_ft is not None:
        kw["minValue"] = min_ft
    if max_ft is not None:
        kw["maxValue"] = max_ft
    add(QgsProcessingParameterNumber(ft_key, label_ft, NUM_DOUBLE, default_ft, **kw))
    add(hide(QgsProcessingParameterNumber(m_key, legacy_label or "(before 0.13) {} (m)".format(
        label_ft.split("(")[0].strip()), NUM_DOUBLE, None, optional=True)))


def distance_m(alg, params, context, ft_key, m_key, default_ft):
    """The metres of a distance parameter made by distance_params (feet wins; a saved metre value
    alone is honoured)."""
    m, _ft, _src = feet_or_legacy(alg, params, context, ft_key, m_key, default_ft)
    return m


def no_flood(f, names):
    """(True, reason) when tool 16 marked this dam 'no breach flood' (no_flood = YES: a dugout or
    pond with no water above the natural ground); (False, "") otherwise."""
    if fval(f, names, "no_flood") is None or str(fval(f, names, "no_flood")).strip().upper() != "YES":
        return False, ""
    return True, str(fval(f, names, "no_flood_why") or "no water above the natural ground")


def excluded(f, names):
    """(True, reason) when the Review tab excluded this dam (rev_decision = exclude); (False, "")
    otherwise. Tools 5, 6, 7, 8 and 12 skip such a dam ("excluded by review")."""
    v = fval(f, names, "rev_decision")
    if v is None or str(v).strip().lower() != "exclude":
        return False, ""
    who, when = fval(f, names, "rev_by"), fval(f, names, "rev_date")
    return True, "excluded by review ({}{})".format(who or "reviewer", ", " + str(when)[:10] if when else "")


def flagged(f, names):
    """0.17.26: (entry, note) when the dam is a flagged structure (damsuite/structure_flags.py,
    e.g. DWR-3161 / ND00597, a road fill over backwater): matched on dam_id, or nid_id.
    (None, "") otherwise. Tools 5, 6, 7, 7b, 8 and 12 list
    such a dam with the note instead of computing a breach flood or a breach hazard."""
    try:
        e = SF.lookup(fval(f, names, "dam_id"), fval(f, names, "nid_id"))
    except Exception:                                      # noqa  (a flag check never fails a tool)
        e = None
    if not e:
        return None, ""
    return e, "flagged structure ({}): {}".format(SF.short_ref(e), SF.note(e))


def albers():
    return QgsCoordinateReferenceSystem(ALBERS)


def to_albers(src):
    return QgsCoordinateTransform(src.sourceCrs(), albers(), QgsProject.instance())


def from_albers(src):
    return QgsCoordinateTransform(albers(), src.sourceCrs(), QgsProject.instance())


# ------------------------------------------------------------------ AADT join (0.58.0) --
AADT_LAYERS_LABEL = ("Traffic (AADT) GeoPackages for roads without a count, separated by ;; "
                     "(HPMS, NDDOT traffic counts, county roads; empty = those next to the roads "
                     "file; the ROADS_MORE files are read too)")
AADT_JOIN_LABEL = ("Give a road without AADT the count of the traffic line it runs along or the "
                   "count station on it (HPMS, NDDOT, county roads; as the Runner)")


def layer_path(params, key):
    """File path of a layer parameter (a path, a 'path|layername=' URI, a layer or a feature
    source definition), without the |layername part; '' when it is not a file (a memory layer,
    a layer id of the project resolves through the project)."""
    v = params.get(key) if params else None
    try:
        if v is not None and not isinstance(v, str) and hasattr(v, "source"):
            s = v.source
            v = s() if callable(s) else (s.staticValue() if hasattr(s, "staticValue") else s)
        if isinstance(v, str) and v and not os.path.isfile(v.split("|", 1)[0]):
            lyr = QgsProject.instance().mapLayer(v) if hasattr(QgsProject.instance(), "mapLayer") else None
            if lyr is not None:
                v = lyr.source()
    except Exception:                                            # noqa  (no sibling search then)
        return ""
    p = str(v).split("|", 1)[0] if isinstance(v, str) else ""
    return p if p and os.path.isfile(p) else ""


_ISYS_FIELDS = ("func_sys", "f_system", "route_signing", "routesigning", "shield", "shield_lbl")


def _isys_values(feat):
    low = {str(n).lower(): n for n in feat.fields().names()}
    return {k: feat[low[k]] for k in _ISYS_FIELDS if k in low}


def interstate_system(feat):
    """core.road_aadt.interstate_system for a road feature (F_SYSTEM / FUNC_SYS 1, ROUTE_SIGNING 2, SHIELD I with
    a route number in SHIELD_LBL: rated Interstate), read by field name (any letter case); False when the
    feature has none of those fields."""
    from ..core import road_aadt as RA
    try:
        return RA.interstate_system(_isys_values(feat))
    except Exception:                                            # noqa  (never fails the tool)
        return False


def interstate_shield(feat):
    """core.road_aadt.interstate_shield for a road feature (SHIELD I / EXIT: a matched count never lowers it)."""
    from ..core import road_aadt as RA
    try:
        return RA.interstate_shield(_isys_values(feat))
    except Exception:                                            # noqa  (never fails the tool)
        return False


def aadt_join(paths):
    """core.road_aadt.Join for these traffic GeoPackages, with QGIS transforms from each file's
    CRS to EPSG:5070 (a file in EPSG:5070 is read as it is)."""
    from ..core import road_aadt as RA
    from qgis.core import QgsPointXY
    alb = albers()
    cache = {}

    def crs(srs):
        c = QgsCoordinateReferenceSystem("EPSG:{}".format(int(srs)))
        if hasattr(c, "isValid") and not c.isValid():
            raise ValueError("unknown CRS (srs_id {})".format(srs))
        return c

    def to_work(srs):
        if int(srs) == 5070:
            return None
        t = QgsCoordinateTransform(crs(srs), alb, QgsProject.instance())
        return lambda x, y: (lambda q: (q.x(), q.y()))(t.transform(QgsPointXY(x, y)))

    def to_layer_box(srs, box):
        if int(srs) == 5070:
            return box
        if srs not in cache:
            cache[srs] = QgsCoordinateTransform(alb, crs(srs), QgsProject.instance())
        r = cache[srs].transformBoundingBox(QgsRectangle(*box))
        return r.xMinimum(), r.yMinimum(), r.xMaximum(), r.yMaximum()
    return RA.Join(paths, to_work, to_layer_box)


def extend_fields(src_fields, new):
    """Copy src fields and add `new` [(name, QVariant type)], reusing names that already exist.

    Returns (fields, setter) where setter(attrs_list, name, value) writes by name.
    """
    fields = QgsFields(src_fields)
    for n, t in new:
        if fields.indexOf(n) < 0:
            fields.append(QgsField(n, t))

    def setter(attrs, name, value):
        attrs[fields.indexOf(name)] = value
    return fields, setter


def blank_attrs(fields, feature):
    a = list(feature.attributes()) + [None] * (fields.count() - len(feature.attributes()))
    return a[:fields.count()]


def fval(f, names, k, cast=None):
    """Feature value by name, None if missing/NULL/blank; optional cast."""
    if k is None or k not in names:
        return None
    v = f[k]
    if v is None or v == "" or (hasattr(v, "isNull") and v.isNull()):
        return None
    if cast is not None:
        try:
            return cast(v)
        except (TypeError, ValueError):
            return None
    return v


def _gdal_msg():
    try:
        return gdal.GetLastErrorMsg()
    except Exception:                                            # noqa
        return ""


def gdal_open(path):
    """gdal.Open, or an error that names the file (GDAL returns None for an unreadable or
    damaged file; v0.11.1 - it used to surface as "'NoneType' object has no attribute ...")."""
    ds = gdal.Open(path)
    if ds is None:
        raise RuntimeError("GDAL cannot open {} ({}) - delete it to have it made again".format(
            path, _gdal_msg() or "missing or damaged file"))
    return ds


def write_tif(path, arr, gt, nodata=None):
    ds = GS.checked(gdal.GetDriverByName("GTiff").Create(path, arr.shape[1], arr.shape[0], 1,
                                               gdal.GDT_Float32, ["COMPRESS=DEFLATE"]), "creating " + path)
    ds.SetGeoTransform(gt)
    srs = osr.SpatialReference(); srs.ImportFromEPSG(5070)
    ds.SetProjection(srs.ExportToWkt())
    b = ds.GetRasterBand(1)
    if nodata is not None:
        b.SetNoDataValue(nodata)
    b.WriteArray(np.asarray(arr, "float32")); ds.FlushCache(); ds = None


def read_tif(path):
    ds = gdal_open(path)
    b = ds.GetRasterBand(1)
    a = b.ReadAsArray().astype("float64")
    nd = b.GetNoDataValue()
    if nd is not None:
        a[a == nd] = gu.NODATA
    return a, ds.GetGeoTransform()


def lines_near(source, xy, radius, key_field=None):
    """Line geometries (EPSG:5070 numpy arrays) of `source` within radius of xy.

    Returns list of (key, [array, ...]) - one entry per feature, parts separately.
    """
    if source is None:
        return []
    ta, fa = to_albers(source), from_albers(source)
    box = fa.transformBoundingBox(QgsRectangle(xy[0] - radius, xy[1] - radius,
                                               xy[0] + radius, xy[1] + radius))
    out = []
    names = source.fields().names()
    for f in source.getFeatures(QgsFeatureRequest().setFilterRect(box)):
        g = f.geometry()
        if g.isEmpty():
            continue
        g.transform(ta)
        if QgsWkbTypes.geometryType(g.wkbType()) != QgsWkbTypes.LineGeometry:
            continue
        parts = g.asMultiPolyline() if g.isMultipart() else [g.asPolyline()]
        arrs = [np.array([(p.x(), p.y()) for p in pl]) for pl in parts if len(pl) >= 2]
        key = f[key_field] if key_field and key_field in names else f.id()
        if arrs:
            out.append((key, arrs))
    return out


PROTECT_HALF_M = 20.0      # a protected point covers a cross 40 m across: it meets the stream at the fill
                           # without reaching a road fill a few dozen metres away


def point_cross(x, y, half=PROTECT_HALF_M):
    """Two short lines crossing at (x, y) (EPSG:5070 m), so a point can be protected from the
    road-crossing cuts as a dam line is: rasterized and dilated, the cross covers the fill the
    point stands on whichever way the stream crosses it."""
    return [np.array([(x - half, y), (x + half, y)]), np.array([(x, y - half), (x, y + half)])]


KIND_FIELDS = ("finder_kind", "kind")     # the Finder's screening_dams / embankments layers


def is_road_fill(kind):
    """True for a Finder kind that is a road or rail fill ('road fill', 'road fill (ponding)'):
    those keep being cut so the culvert under them is open."""
    return "road" in str(kind or "").lower() or "rail" in str(kind or "").lower()


def is_dam_kind(kind):
    """True for a Finder kind Screening should protect from road-crossing cuts: a dam, or a
    channel-side dike / levee that holds water. A dry embankment, road fill or long fill is not."""
    k = str(kind or "").strip().lower()
    if k == "dam" or k.startswith("dam "):
        return True
    if "dike" in k or "levee" in k:
        return "holds water" in k or k in ("dike", "levee")
    return False


def protect_near(source, xy, radius, half=PROTECT_HALF_M):
    """0.19.6: fills to leave uncut, from any layer - lines as they are, polygon outlines, and a
    point as a cross `half` m each way (the Finder's screening_dams / embankments points stand on
    the fill where the stream crosses it). When the layer has finder_kind / kind, only dam-kind
    candidates (a dam, or a dike / levee that holds water) are protected; a road fill, dry
    embankment or long fill is not. A layer with no kind field (DWR dam lines) is unchanged.
    EPSG:5070 numpy arrays within radius of xy."""
    if not source:          # None, or False from an unset optional input
        return []
    ta, fa = to_albers(source), from_albers(source)
    box = fa.transformBoundingBox(QgsRectangle(xy[0] - radius, xy[1] - radius,
                                               xy[0] + radius, xy[1] + radius))
    out = []
    names = source.fields().names()
    kf = next((n for n in names if str(n).lower() in KIND_FIELDS), None)
    for f in source.getFeatures(QgsFeatureRequest().setFilterRect(box)):
        if kf is not None and not is_dam_kind(f[kf]):
            continue                    # only dam-kind candidates protect; a road fill is cut
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        g.transform(ta)
        kind = QgsWkbTypes.geometryType(g.wkbType())
        if kind == QgsWkbTypes.LineGeometry:
            parts = g.asMultiPolyline() if g.isMultipart() else [g.asPolyline()]
        elif kind == QgsWkbTypes.PolygonGeometry:
            polys = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
            parts = [ring for poly in polys for ring in poly[:1]]
        elif kind == QgsWkbTypes.PointGeometry:
            pts = g.asMultiPoint() if g.isMultipart() else [g.asPoint()]
            for p in pts:
                out.extend(point_cross(p.x(), p.y(), half))
            continue
        else:
            continue
        out.extend(np.array([(p.x(), p.y()) for p in pl]) for pl in parts if len(pl) >= 2)
    return out


def mosaic_key(tiles):
    """A short hash of the sorted tile list (path, size, modified time): the name of a mosaic
    that is reused only while the local DEM folder holds exactly these files (Grok audit
    2026-11-07 finding 3.2; as the ND copy's _common.mosaic_key)."""
    import hashlib
    h = hashlib.sha1(usedforsecurity=False)  # cache key of tile paths, not a security hash
    for t in sorted(tiles):
        try:
            st = os.stat(t)
            h.update("{}|{}|{}\n".format(os.path.abspath(t), st.st_size,
                                         int(st.st_mtime)).encode("utf-8"))
        except OSError:
            h.update("{}|-\n".format(os.path.abspath(t)).encode("utf-8"))
    return h.hexdigest()[:12]


class TerrainLoader:
    """Loads terrain for any extent at any cell size and conditions it.

    Source order: the cached per-dam clip from tool 2 when it covers the extent,
    otherwise the configured source (USGS 3DEP or a local DEM folder); with
    neither, the cached clip is used as far as it reaches (outside = wall).
    Road-fill barriers on stream lines are cut at the model resolution.
    """

    def __init__(self, demdir, source="cache", local_folder=None, tmpdir=None,
                 max_rise_m=8.0, max_len_m=150.0, log=None):
        self.demdir, self.source, self.tmpdir = demdir, source, tmpdir
        self.max_rise, self.max_len = max_rise_m, max_len_m
        self.vrt = None
        if source == "local" and local_folder:
            tiles = terrain.list_local_tiles(local_folder)
            if tiles:
                # Grok audit 2026-11-07 finding 3.2 (Screening 0.18.16): a bare gdal.BuildVRT
                # dropped every tile in another CRS than the first one's and mosaicked feet
                # beside metres; terrain_cache.local_mosaic (tool 2's repair) converts feet
                # tiles and warps mixed CRSs to EPSG:5070. Named by the tile list, so a
                # changed local DEM folder gets a new mosaic (the fixed name was reused
                # whatever the folder then held). Storage can only go up on a mixed folder:
                # the tiles that were silently missing are now terrain.
                from .terrain_cache import local_mosaic
                self.vrt = os.path.join(tmpdir or demdir,
                                        "_terrain_mosaic_{}.vrt".format(mosaic_key(tiles)))
                with _lock:
                    if not os.path.exists(self.vrt):
                        local_mosaic(tiles, self.vrt, log)

    def _cached(self, dam_id):
        p = os.path.join(self.demdir, f"dam_{dam_id}.tif") if self.demdir else None
        return p if p and os.path.exists(p) else None

    def _covers(self, path, ext):
        ds = gdal_open(path); gt = ds.GetGeoTransform()
        x0, y1 = gt[0], gt[3]
        x1, y0 = x0 + ds.RasterXSize * gt[1], y1 + ds.RasterYSize * gt[5]
        return x0 <= ext[0] + 1 and y0 <= ext[1] + 1 and x1 >= ext[2] - 1 and y1 >= ext[3] - 1

    def load(self, dam_id, center, half, cell, streams=(), protect_lines=(), roads=None,
             condition=True, log=None, cancel=None):
        """The conditioned terrain over the box of `half` around `center`. `log` and `cancel` go to the 3DEP
        download (its waits for a busy service are logged and can be stopped); tool 7 passes the dam's own log
        list, because this runs on a pool thread where the tool's feedback must not be touched."""
        x0 = np.floor((center[0] - half) / cell) * cell
        y0 = np.floor((center[1] - half) / cell) * cell
        n = int(np.ceil(2 * half / cell))
        ext = (x0, y0, x0 + n * cell, y0 + n * cell)
        src = self._cached(dam_id)
        if src is None or not self._covers(src, ext):
            if self.source == "3dep":
                tmp = os.path.join(self.tmpdir or self.demdir, "_3dep")
                src_list = terrain.fetch_3dep(ext, max(cell, 1.0), tmp, f"x{dam_id}_{int(half)}",
                                              log=log, cancel=cancel)
                src = GS.checked(gdal.BuildVRT("", src_list), "mosaicking the 3DEP tiles")
            elif self.vrt:
                src = self.vrt
            elif src is None:
                raise FileNotFoundError("no cached DEM (tool 2) and no terrain source for a larger clip")
        # 0.17.35: averaged from the full-resolution cells, never the source's overviews
        ds = gdal.Warp("", src, **no_overviews(gdal, dict(
            format="MEM", dstSRS=ALBERS, outputBounds=ext, width=n, height=n,
            resampleAlg="average", srcNodata=-9999, dstNodata=-9999,
            outputType=gdal.GDT_Float32)))
        if ds is None:
            raise RuntimeError("GDAL could not warp the terrain for dam {} ({})".format(
                dam_id, _gdal_msg() or "no message"))
        dem = ds.GetRasterBand(1).ReadAsArray().astype("float64")
        dem[~np.isfinite(dem)] = gu.NODATA
        dem[dem < -1000] = gu.NODATA
        gt = ds.GetGeoTransform()
        if condition and streams:
            prot = gu.dilate(gu.rasterize_lines(protect_lines, gt, dem.shape), 2) if protect_lines else None
            rmask = gu.dilate(gu.rasterize_lines(roads, gt, dem.shape), 2) if roads else None
            dem, _info = hydrocond.breach_barriers(dem, streams, gt, protect=prot, roads=rmask,
                                                   max_rise_m=self.max_rise, max_len_m=self.max_len)
        return dem, gt


def load_cached_clip(loader, dam_id, streams=(), protect_lines=()):
    """The tool-2 clip on its own grid (no re-centring), conditioned."""
    path = loader._cached(dam_id)
    if not path:
        raise FileNotFoundError("no cached DEM (tool 2)")
    dem, gt = read_tif(path)
    dem[~np.isfinite(dem)] = gu.NODATA
    if streams:
        prot = gu.dilate(gu.rasterize_lines(protect_lines, gt, dem.shape), 2) if protect_lines else None
        dem, _ = hydrocond.breach_barriers(dem, streams, gt, protect=prot,
                                           max_rise_m=loader.max_rise, max_len_m=loader.max_len)
    return dem, gt


def warp_to_grid(path_or_layer_source, gt, shape, resample="near"):
    ds = gdal.Warp("", path_or_layer_source, format="MEM", dstSRS=ALBERS,
                   outputBounds=(gt[0], gt[3] + shape[0] * gt[5], gt[0] + shape[1] * gt[1], gt[3]),
                   width=shape[1], height=shape[0], resampleAlg=resample,
                   outputType=gdal.GDT_Float32)
    if ds is None:
        raise RuntimeError("GDAL could not warp {} to the model grid ({})".format(
            path_or_layer_source, _gdal_msg() or "no message"))
    return ds.GetRasterBand(1).ReadAsArray().astype("float64")


def geom_parts(g):
    """(kind, parts) of a geometry in its current CRS, multi-part aware:
    'point' -> [(x, y), ...]; 'line' -> [[(x, y), ...], ...] (parts with >= 2 vertices);
    'polygon' -> [exterior ring [(x, y), ...], ...] (interior rings ignored). (None, []) when
    empty or of another type."""
    if g is None or g.isEmpty():
        return None, []
    t = g.type()
    multi = g.isMultipart()
    if t == GEOM_POINT:
        pts = g.asMultiPoint() if multi else [g.asPoint()]
        return "point", [(p.x(), p.y()) for p in pts]
    if t == GEOM_LINE:
        lines = g.asMultiPolyline() if multi else [g.asPolyline()]
        return "line", [[(p.x(), p.y()) for p in ln] for ln in lines if len(ln) >= 2]
    if t == GEOM_POLYGON:
        polys = g.asMultiPolygon() if multi else [g.asPolygon()]
        return "polygon", [[(p.x(), p.y()) for p in rings[0]] for rings in polys
                           if rings and len(rings[0]) >= 3]
    return None, []


def rep_point(g):
    """(x, y) representing a feature: the point itself, the mean of a MultiPoint's points,
    else the centroid. None when empty."""
    kind, parts = geom_parts(g)
    if kind == "point" and parts:
        return (sum(p[0] for p in parts) / len(parts), sum(p[1] for p in parts) / len(parts))
    if g is None or g.isEmpty():
        return None
    c = g.centroid().asPoint()
    return (c.x(), c.y())


def albers_parts(feature, transform):
    """geom_parts of a feature's geometry transformed to EPSG:5070."""
    g = feature.geometry()
    if g is None or g.isEmpty():
        return None, []
    g.transform(transform)
    return geom_parts(g)


# ------------------------------------------------------------------ DWR dugouts (0.17.54) --
DUGOUT_KEYS = ("DUGOUTS", "DUGOUT_POLYS", "DUGOUT_BUF_FT")


def dugout_params(add, what):
    """The optional DWR dugout inputs of tools 1 and 16 (filled from the suite folder's dwr_dugouts
    and dwr_dugout_polygons; empty = no change). `what` ends the point layer's label."""
    from qgis.core import QgsProcessingParameterFeatureSource, QgsProcessingParameterNumber
    from ..compat import SRC_POINT, SRC_POLYGON, NUM_DOUBLE, set_advanced
    from ..core import dugouts as dg
    add(QgsProcessingParameterFeatureSource(
        "DUGOUTS", "DWR dugouts (points, optional; empty = none) - " + what, [SRC_POINT], optional=True))
    add(QgsProcessingParameterFeatureSource(
        "DUGOUT_POLYS", "DWR dugout polygons (optional; empty = none)", [SRC_POLYGON], optional=True))
    add(set_advanced(QgsProcessingParameterNumber(
        "DUGOUT_BUF_FT", "A place within this distance of a DWR dugout point is that dugout (ft; YOUR "
        "value; 0 = polygons only)", NUM_DOUBLE, dg.DEFAULT_BUFFER_FT, minValue=0, maxValue=1000)))


def _sid(f, names, fid):
    for n in ("structure_id", "STRUCTURE_ID", "structure", "struct_id"):
        if n in names and f[n] not in (None, ""):
            v = f[n]
            try:
                if float(v) == int(float(v)):
                    v = int(float(v))
            except (TypeError, ValueError):
                pass
            return str(v)
    return "fid {}".format(fid)


def dugout_index(alg, params, context):
    """A core.dugouts.DugoutIndex (EPSG:5070 m) of the tool's DWR dugout inputs, or None when
    both are empty."""
    from ..core import dugouts as dg
    pts_src = alg.parameterAsSource(params, "DUGOUTS", context) if params.get("DUGOUTS") else None
    pol_src = alg.parameterAsSource(params, "DUGOUT_POLYS", context) if params.get("DUGOUT_POLYS") else None
    if pts_src is None and pol_src is None:
        return None
    buf_ft = params.get("DUGOUT_BUF_FT")
    buf_m = (alg.parameterAsDouble(params, "DUGOUT_BUF_FT", context) if buf_ft not in (None, "")
             else dg.DEFAULT_BUFFER_FT) * FT
    pts, polys, above = [], [], {}
    for src, out in ((pts_src, pts), (pol_src, polys)):
        if src is None:
            continue
        tr = to_albers(src)
        names = src.fields().names()
        ag = next((n for n in ("storage_above_grade_acft", "storage_ab") if n in names), None)
        for f in src.getFeatures():
            kind, parts = albers_parts(f, tr)
            sid = _sid(f, names, f.id())
            if ag and f[ag] not in (None, ""):
                try:
                    above.setdefault(sid, float(f[ag]))
                except (TypeError, ValueError):
                    pass
            if kind == "point" and out is pts:
                pts.extend((sid, x, y) for x, y in parts)
            elif kind == "polygon" and out is polys and parts:
                polys.append((sid, parts))
    return dg.DugoutIndex(pts, polys, buf_m, above_grade_af=above)


def midcrest_on_dem(verts, arr, gt, original_xy=None):
    """v0.17.56 (damsuite 1.18.2, PierreD 2026-10-28): the dam point at mid-crest - the dam
    line's midpoint by length, the highest DEM point on the perpendicular profile +-25 m
    (damsuite.midcrest) - on a cached dam DEM (arr with NaN no-data, its north-up geotransform,
    the line in the DEM's CRS). The record (xy, z_m, z_ft, moved_m, original_xy, ...) or None
    (no line, no DEM data there, or an error)."""
    if not verts or len(verts) < 2 or arr is None or gt is None:
        return None
    try:
        return MC.midcrest([(float(x), float(y)) for x, y in verts],
                           MC.bilinear(np.asarray(arr, float), tuple(gt)),
                           original_xy=original_xy)
    except Exception:                                    # noqa - an extra; never stop a tool
        return None


def dam_line_index(lines, lid):
    """{structure id (int): [features]} of a DWR dam-line layer by its id field ({} without)."""
    out = {}
    if lines is not None and lid and lid in lines.fields().names():
        for f in lines.getFeatures():
            try:
                out.setdefault(int(f[lid]), []).append(f)
            except (TypeError, ValueError):
                continue
    return out


def dam_line_verts(lines, by_id, dam_id, g_alb, l2a, a2l, match_m):
    """The vertices (EPSG:5070) of a dam's line: by its DWR structure id ("DWR-<n>") when the
    index has it, else the nearest line within match_m of the dam point (g_alb, a QgsGeometry
    in EPSG:5070); the longest part of a multi-line. (verts, how) or (None, why)."""
    cands = []
    sid = None
    if str(dam_id).startswith("DWR-"):
        try:
            sid = int(str(dam_id)[4:])
        except ValueError:
            sid = None
    how = "DWR structure id"
    if sid is not None and sid in by_id:
        for f in by_id[sid]:
            lg = f.geometry(); lg.transform(l2a)
            cands.append((lg.distance(g_alb), lg))
    elif lines is not None:
        pt = g_alb.asPoint()
        box = a2l.transformBoundingBox(QgsRectangle(pt.x() - match_m, pt.y() - match_m,
                                                    pt.x() + match_m, pt.y() + match_m))
        for f in lines.getFeatures(QgsFeatureRequest().setFilterRect(box)):
            lg = f.geometry(); lg.transform(l2a)
            d = lg.distance(g_alb)
            if d <= match_m:
                cands.append((d, lg))
        how = "nearest dam line"
    if not cands:
        return None, "no dam line within {:.0f} m".format(match_m)
    lg = min(cands, key=lambda c: c[0])[1]
    parts = lg.asMultiPolyline() if lg.isMultipart() else [lg.asPolyline()]
    part = max(parts, key=lambda pl: len(pl))
    return [(p.x(), p.y()) for p in part], how
