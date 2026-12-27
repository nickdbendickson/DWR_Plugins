"""DamSafety Hazard Lite: hmax / vmax at every 911-addressed structure, road and railroad the breach
flood reaches, and the ND hazard class from ND Dam Safety Standards REG_05.2026 Section 5.2.

Only GDAL / OGR and numpy, so it runs inside QGIS and from plain Python.

Inputs
  depth, velocity   breach-run maximum rasters (ft and ft/s; metres are converted)
  address points    ND NG9-1-1 site / structure address points (one point = one habitable site)
  outlines          FEMA USA Structures footprints; the outline holding (or nearest to) the
                    address point is sampled, every cell it touches
  roads             ND NG9-1-1 road centerlines; AADT from the nearest NDDOT count station
                    on the same named road
  railroads         NARN rail lines; trains/day from FRA grade crossings of the same railroad
  crown (0.1.1)     a road / rail stretch counts as overtopped only where WSE (Max) is above
                    the 1 m DEM on the centreline (bridge / notch cuts of the run read on the
                    approaches); found next to the depth raster in a Runner result (WSE (Max).tif,
                    _breach_model/run_report.json, structures.json) or given; without them the
                    depth raster, noted. No arrival raster here: only the 0.1 ft rule.
                    0.5.0: a sample on a bridge counts only when the water reaches the deck
                    or approach crown; channel water is 'under bridge, dry deck'.

Rules (REG_05.2026 Section 5.2, as used by the ND Dam Hazard plugin)
  High    habitable structure in the high danger zone of Fig. 5.1 (houses) / 5.2 (mobile
          homes) [5.2.1.1]; the judgment zone is ND MEDIUM by rule (0.1.2, PierreD: any house in
          the judgment zone is Medium; houses above the high line drive High). The old
          "count the judgment zone as High" setting stays as an option, off by default
          overtopped Interstate or road with AADT > 2,000 [5.2.1.2]
          inundated passenger line or freight line with >= 10 trains/day [5.2.1.3]
  Medium  habitable structure in the judgment zone, by rule [5.2.1.1]; habitable structure
          inundated to any degree [5.2.2]; overtopped US / State highway or
          a road with AADT 500 - 2,000 [5.2.1.2]; any other inundated railroad [5.2.1.3]
  Low     a public road with no count (assumed Low pending a real count; verify traffic)
          [5.2.1.2]; none of the above
"""
import csv
import math
import os
import re

import numpy as np
from osgeo import gdal, ogr, osr

from . import tm11
from DamSafety_Core.damsuite import nodata_sample as NDS

# audit R3 (2026-11-07): no gdal.UseExceptions() / ogr.UseExceptions() at import. The call is
# process-wide in the GDAL bindings QGIS ships, so a plugin that makes it when QGIS loads it
# changes GDAL for QGIS and every other plugin (code written for the default mode checks
# `if ds is None` and meets an exception instead; shared/damsuite/gdalsafe.py). The opens and
# creates below go through _checked(), which raises the RuntimeError GDAL's exception mode
# would raise, with GDAL's own message, when GDAL returns None - the same behaviour in both
# modes, without touching the process setting.


def _checked(result, what):
    """`result` of gdal.Open / ogr.Open / Create / Warp; RuntimeError "<what> failed: <GDAL
    message>" when it is None (the default GDAL mode), as the exception mode raises."""
    if result is None:
        try:
            msg = (gdal.GetLastErrorMsg() or "").strip()
        except Exception:                                    # noqa
            msg = ""
        raise RuntimeError("{} failed{}".format(what, ": " + msg if msg else ""))
    return result



def _metadata_version():
    """0.1.4 (GUI check 2026-11-04): the version comes from metadata.txt, so the window title and
    the report cannot fall behind it again (the title said 0.1.2 while metadata.txt said 0.1.3)."""
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "metadata.txt")
        with open(path, encoding="utf-8") as f:
            m = re.search(r"^version\s*=\s*(\S+)", f.read(), re.M)
        return m.group(1) if m else "?"
    except OSError:
        return "?"


VERSION = _metadata_version()
REF = "ND Dam Safety Standards Policy REG_05.2026 (effective 04/01/2026), Section 5.2"
WET_FT = 0.1               # inundated "to any degree": the suite's consequence depth
OUTLINE_SNAP_FT = 30.0     # address point outside every outline: nearest outline this close
NO_OUTLINE_RADIUS_FT = 20.0
AADT_SEARCH_FT = 5280.0    # NDDOT station on the same road, this close to the stretch
STATION_SNAP_FT = 150.0    # a station belongs to the road it sits on
RAIL_SEARCH_FT = 3 * 5280.0
AADT_HIGH, AADT_MEDIUM, TRAINS_HIGH = 2000, 500, 10
FT = 3.28084

PACK_FILES = {
    "address": "structures/NDGISHUB_address_points.gpkg",
    "outlines": "structures/USA_Structures.gpkg",
    "roads": "roads/ND_roads_NG911.gpkg",
    "counts": "roads/NDDOT_traffic_counts.gpkg",
    "rail": "railroads/NARN_rail_lines.gpkg",
    "crossings": "railroads/FRA_grade_crossings.gpkg",
}


def pack_paths(pack):
    return {k: os.path.join(pack, v) for k, v in PACK_FILES.items()}


# ----------------------------------------------------------------- rasters --
class Grid:
    """Depth and velocity maxima on one grid (velocity resampled onto depth's grid if needed)."""

    def __init__(self, depth_path, vel_path, metres=False):
        ds = _checked(gdal.Open(depth_path), "opening the depth raster " + str(depth_path))
        self.gt = ds.GetGeoTransform()
        self.nx, self.ny = ds.RasterXSize, ds.RasterYSize
        self.srs = osr.SpatialReference(wkt=ds.GetProjection())
        self.srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        self.depth = self._read(ds)
        vs = _checked(gdal.Open(vel_path), "opening the velocity raster " + str(vel_path))
        if vs.GetGeoTransform() != self.gt or (vs.RasterXSize, vs.RasterYSize) != (self.nx, self.ny):
            vs = _checked(gdal.Warp("", vs, format="MEM", outputBounds=self.bounds(), width=self.nx,
                                    height=self.ny, dstSRS=self.srs.ExportToWkt(),
                                    resampleAlg="near"), "resampling the velocity raster")
        self.vel = self._read(vs)
        if metres:
            self.depth *= FT
            self.vel *= FT
        self.cell = abs(self.gt[1])
        self.unit_ft = FT * self.srs.GetLinearUnits()     # raster CRS unit -> ft

    @staticmethod
    def _read(ds):
        b = ds.GetRasterBand(1)
        a = b.ReadAsArray().astype(np.float64)
        nd = b.GetNoDataValue()
        if nd is not None:
            a[a == nd] = np.nan
        a[np.isfinite(a) & (a < 0)] = 0.0
        return a

    def cell_m(self):
        """Larger cell side in metres (CRS linear units; geographic metres-per-degree)."""
        dx, dy = abs(self.gt[1]), abs(self.gt[5])
        wkt = self.srs.ExportToWkt() if self.srs is not None else ""
        mid_x = self.gt[0] + self.nx * self.gt[1] / 2.0
        mid_y = self.gt[3] + self.ny * self.gt[5] / 2.0
        return NDS.cell_size_m_from_wkt(dx, dy, wkt=wkt, mid_x=mid_x, mid_y=mid_y)

    def bounds(self):
        x0, y1 = self.gt[0], self.gt[3]
        return x0, y1 + self.gt[5] * self.ny, x0 + self.gt[1] * self.nx, y1

    def wet_bounds(self):
        rows, cols = np.nonzero(self.depth >= WET_FT)
        x0, dx, _, y0, _, dy = self.gt
        return (x0 + cols.min() * dx, y0 + (rows.max() + 1) * dy,
                x0 + (cols.max() + 1) * dx, y0 + rows.min() * dy)

    def at(self, xs, ys):
        """Depth and velocity at points (nearest cell; NaN off the grid or NoData)."""
        c = np.floor((np.asarray(xs) - self.gt[0]) / self.gt[1]).astype(int)
        r = np.floor((np.asarray(ys) - self.gt[3]) / self.gt[5]).astype(int)
        ok = (c >= 0) & (c < self.nx) & (r >= 0) & (r < self.ny)
        d, v = np.full(len(c), np.nan), np.full(len(c), np.nan)
        d[ok], v[ok] = self.depth[r[ok], c[ok]], self.vel[r[ok], c[ok]]
        return d, v

    def fill_nodata_points(self, xs, ys, d, v):
        """Apply the 20 m NoData-receptor rule to point samples (in place). Returns flags."""
        policy = NDS.nodata_policy(self.cell_m())
        flags = [None] * len(d)
        for i in range(len(d)):
            if not NDS.is_nodata(d[i]):
                continue
            # off the grid (at() set NaN for ok=False): do not flag, leave dry
            c = int(np.floor((xs[i] - self.gt[0]) / self.gt[1]))
            r = int(np.floor((ys[i] - self.gt[3]) / self.gt[5]))
            if not (0 <= c < self.nx and 0 <= r < self.ny):
                d[i] = 0.0
                v[i] = 0.0
                continue
            depths, vels = [], []
            for rr, cc in NDS.neighbourhood_rc(r, c, self.ny, self.nx):
                depths.append(self.depth[rr, cc])
                vels.append(self.vel[rr, cc])
            peak = NDS.peak_wet_cells(depths, vels)
            decided = NDS.resolve_nodata(True, peak, policy)
            flags[i] = decided["flag"]
            if decided["flag"] == NDS.FLAG_NEIGHBOURHOOD:
                d[i] = decided["depth"]
                if decided["velocity"] is not None:
                    v[i] = decided["velocity"]
            else:
                d[i] = 0.0 if not np.isfinite(d[i]) else d[i]
        return flags

    def under(self, geom):
        """Depth and velocity of every cell the polygon touches."""
        x0, x1, y0, y1 = geom.GetEnvelope()
        c0 = max(int(math.floor((x0 - self.gt[0]) / self.gt[1])), 0)
        c1 = min(int(math.floor((x1 - self.gt[0]) / self.gt[1])) + 1, self.nx)
        r0 = max(int(math.floor((y1 - self.gt[3]) / self.gt[5])), 0)
        r1 = min(int(math.floor((y0 - self.gt[3]) / self.gt[5])) + 1, self.ny)
        if c1 <= c0 or r1 <= r0:
            return np.zeros(0), np.zeros(0)
        mem = gdal.GetDriverByName("MEM").Create("", c1 - c0, r1 - r0, 1, gdal.GDT_Byte)
        mem.SetGeoTransform((self.gt[0] + c0 * self.gt[1], self.gt[1], 0,
                             self.gt[3] + r0 * self.gt[5], 0, self.gt[5]))
        lyr_ds = ogr.GetDriverByName("Memory").CreateDataSource("")
        lyr = lyr_ds.CreateLayer("g", self.srs)
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetGeometry(geom)
        lyr.CreateFeature(f)
        gdal.RasterizeLayer(mem, [1], lyr, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
        m = mem.GetRasterBand(1).ReadAsArray().astype(bool)
        return self.depth[r0:r1, c0:c1][m], self.vel[r0:r1, c0:c1][m]


# ------------------------------------------------------------------ vectors --
def _open(path):
    path, _, name = path.partition("|layername=")
    ds = _checked(ogr.Open(path), "opening " + str(path))
    lyr = ds.GetLayerByName(name) if name else ds.GetLayer(0)
    if lyr is None:
        raise RuntimeError("no layer {} in {}".format(name or 0, path))
    return ds, lyr


def _transform(src, dst):
    src = src.Clone()
    src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return osr.CoordinateTransformation(src, dst)


def read_layer(path, grid, bounds, fields, pad_ft=0.0):
    """Features of a layer inside `bounds` (grid CRS) padded by pad_ft, in the grid CRS."""
    ds, lyr = _open(path)
    lsrs = lyr.GetSpatialRef()
    pad = pad_ft / grid.unit_ft
    x0, y0, x1, y1 = bounds[0] - pad, bounds[1] - pad, bounds[2] + pad, bounds[3] + pad
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
        ring.AddPoint_2D(x, y)
    box = ogr.Geometry(ogr.wkbPolygon)
    box.AddGeometry(ring)
    to_l, to_g = _transform(grid.srs, lsrs), _transform(lsrs, grid.srs)
    fbox = box.Clone()
    fbox.Transform(to_l)
    lyr.SetSpatialFilter(fbox)
    names = [lyr.GetLayerDefn().GetFieldDefn(i).GetName() for i in range(lyr.GetLayerDefn().GetFieldCount())]
    have = {n.lower(): n for n in names}
    out = []
    for f in lyr:
        g = f.GetGeometryRef()
        if g is None:
            continue
        g = g.Clone()
        g.Transform(to_g)
        if not g.Intersects(box):
            continue
        out.append((g, {k: f.GetField(have[k.lower()]) if k.lower() in have else None for k in fields}))
    return out


def _txt(v):
    return "" if v is None else str(v).strip()


# --------------------------------------------------------------- structures --
RESIDENTIAL_PLACE = ("RESIDENCE", "MOBILE HOME", "SINGLE FAMILY", "MULTI-FAMILY",
                     "MULTI - FAMILY", "DUPLEX", "APARTMENT")
# 0.4.0: the 911 Place_Type spellings DamSafety Hazard reads as a mobile home (its
# structures.PLACE_TYPES, kind _PT_MOBILE). A copy, because Hazard Lite installs without
# DamSafety Hazard; tests/test_core.py compares the two.
MOBILE_PLACE = {
    "mobile home", "mobile residence", "manufactured home", "trailer", "mobile homes",
    "mobile home park", "mobile home court", "mobile home community", "mobile home parks",
    "trailer park", "trailer court", "trailer home", "trailer house", "manufactured homes",
    "manufactured housing", "manufactured home park", "manufactured home community",
    "manufactured housing community", "mhp"}


def is_mobile_place(value):
    """A 911 Place_Type that means a mobile home (read as Hazard's place_type_info does)."""
    return " ".join(re.sub(r"[_\-/]+", " ", str(value).lower()).split()) in MOBILE_PLACE


def structures(grid, bounds, address_path, outline_path, judgment_high=False, exclude_ag=True):
    pts = read_layer(address_path, grid, bounds, ["ADDRESS", "Place_Type", "Site_NGUID", "Unit"])
    outl = read_layer(outline_path, grid, bounds, ["BUILD_ID", "PRIM_OCC", "OCC_CLS"],
                      pad_ft=OUTLINE_SNAP_FT)
    # spatial lookup: outlines by grid tile
    tile = 200.0 / grid.unit_ft
    index = {}
    for i, (g, _) in enumerate(outl):
        x0, x1, y0, y1 = g.GetEnvelope()
        for tx in range(int(x0 // tile), int(x1 // tile) + 1):
            for ty in range(int(y0 // tile), int(y1 // tile) + 1):
                index.setdefault((tx, ty), []).append(i)
    snap = OUTLINE_SNAP_FT / grid.unit_ft
    sites = {}      # key -> dict
    for g, a in pts:
        if _txt(a["Place_Type"]).upper() == "LOT":
            continue                                    # vacant lot, not a structure
        x, y = g.GetX(), g.GetY()
        best, bd = None, snap
        for tx in range(int((x - snap) // tile), int((x + snap) // tile) + 1):
            for ty in range(int((y - snap) // tile), int((y + snap) // tile) + 1):
                for i in index.get((tx, ty), ()):
                    d = outl[i][0].Distance(g)
                    if d < bd or (d == 0 and best is None):
                        best, bd = i, d
        key = ("o", best) if best is not None else ("p", a["Site_NGUID"] or id(g))
        s = sites.get(key)
        if s is None:
            if best is not None:
                geom, occ = outl[best][0], _txt(outl[best][1]["PRIM_OCC"])
                occ_cls = _txt(outl[best][1]["OCC_CLS"])
                how = "outline (point inside)" if bd * grid.unit_ft < 1 else "outline (nearest, {:.0f} ft)".format(bd * grid.unit_ft)
            else:
                geom, occ, occ_cls = g.Buffer(NO_OUTLINE_RADIUS_FT / grid.unit_ft, 8), "", ""
                how = "no outline: {:.0f} ft circle".format(NO_OUTLINE_RADIUS_FT)
            s = sites[key] = {"geom": geom, "addresses": [], "occ": occ, "occ_cls": occ_cls,
                              "how": how, "build_id": outl[best][1]["BUILD_ID"] if best is not None else None,
                              "place": set()}
        s["addresses"].append(_txt(a["ADDRESS"]) + (" #" + _txt(a["Unit"]) if _txt(a["Unit"]) else ""))
        s["place"].add(_txt(a["Place_Type"]).upper())
    out = []
    excluded_ag = 0
    for s in sites.values():
        d, v = grid.under(s["geom"])
        sampling, nodata_flag = NDS.SAMPLING_CENTRE, None
        wet_peak = float(np.nanmax(d)) if len(d) and np.isfinite(d).any() else None
        if wet_peak is None or wet_peak < WET_FT:
            if len(d) and np.isfinite(d).any():
                continue                       # finite dry (including 0): do not fill
            cpt = s["geom"].Centroid()
            dd = np.array([np.nan])
            vv = np.array([np.nan])
            flags = grid.fill_nodata_points(np.array([cpt.GetX()]), np.array([cpt.GetY()]), dd, vv)
            nodata_flag = flags[0]
            if nodata_flag == NDS.FLAG_NEIGHBOURHOOD and np.isfinite(dd[0]) and dd[0] >= WET_FT:
                d, v = dd, vv
                sampling = NDS.SAMPLING_NEIGHBOURHOOD
            elif nodata_flag == NDS.FLAG_DRY_REVIEW:
                sampling = NDS.SAMPLING_CENTRE_NODATA_DRY
                # listed dry for review
                d, v = np.array([0.0]), np.array([np.nan])
            else:
                continue
        kind = "mobile" if ("MANUFACTURED" in s["occ"].upper() or any(
            is_mobile_place(p) for p in s["place"])) else "house"
        # FEMA Agriculture outlines (barns, sheds, bins) are out-buildings under 5.2.1.1 unless the
        # 911 point or the occupancy marks a dwelling. Excluded by default (exclude_ag).
        is_ag = "AGRICULTURE" in (s["occ"].upper() + " " + s["occ_cls"].upper())
        residential = kind == "mobile" or any(p in RESIDENTIAL_PLACE for p in s["place"])
        if exclude_ag and is_ag and not residential:
            excluded_ag += 1
            continue
        if nodata_flag == NDS.FLAG_DRY_REVIEW:
            zone, gd, gv, nd = tm11.LOW, 0.0, None, "Low"
        else:
            zone, gd, gv = peak_zone(kind, d, v)
            if zone == tm11.HIGH or (zone == tm11.JUDGMENT and judgment_high):
                nd = "High"
            else:
                nd = "Medium"
        c = s["geom"].Centroid()
        how = s["how"]
        note = NDS.note_for_flag(nodata_flag, grid.cell_m())
        if note:
            how = (how + "; " if how else "") + note
        hmax = float(np.nanmax(d)) if len(d) and np.isfinite(d).any() else 0.0
        out.append({"geom": s["geom"], "x": c.GetX(), "y": c.GetY(),
                    "address": "; ".join(sorted(set(s["addresses"])))[:250],
                    "units": len(s["addresses"]), "build_id": s["build_id"], "occupancy": s["occ"],
                    "place_type": ", ".join(sorted(p for p in s["place"] if p)), "matched": how, "chart": "Fig. 5.2 mobile home" if kind == "mobile" else "Fig. 5.1 house",
                    "cells": len(d), "hmax_ft": round(hmax, 2), "vmax_fps": (round(float(np.nanmax(v)), 2) if np.isfinite(v).any() else None),
                    "gov_depth_ft": round(gd, 2), "gov_vel_fps": None if gv is None else round(gv, 2),
                    "velocity_unknown": gv is None,
                    "zone": tm11.ZONE_NAMES[zone], "nd_class": nd,
                    "sampling": sampling, "nodata_flag": nodata_flag})
    out.sort(key=lambda r: (-{"High": 2, "Judgment": 1, "Low": 0}[r["zone"]], -r["hmax_ft"]))
    return out, excluded_ag



def peak_zone(kind, d, v):
    """(zone, depth ft, velocity ft/s) a structure is classified on: its peak depth with the
    peak velocity over its wet cells (depth >= WET_FT), even when they come from different
    cells (PierreD, 2026-11-01, TM 11 practice, option C). Never less severe than any one wet
    cell (dry cells, depth < WET_FT, are not read). When no wet cell has a velocity (all NaN)
    the zone is read on depth alone and the velocity is None (velocity unknown, flagged in the
    summary as the Screening Feinberg path does); a dry cell's velocity is never used."""
    d = np.asarray(d, dtype=float)
    v = np.asarray(v, dtype=float)
    dpk = float(np.nanmax(d))
    wet = (d >= WET_FT) & np.isfinite(v)
    vpk = float(v[wet].max()) if wet.any() else None     # None: velocity unknown
    zone = int(tm11.zones(kind, [dpk], [0.0 if vpk is None else vpk])[0])
    wet = d >= WET_FT                  # the floor reads the wet cells only, as the pair does
    if wet.any():
        cells = tm11.zones(kind, d[wet], np.where(np.isfinite(v[wet]), v[wet], 0.0))
        zone = max(zone, int(cells.max()))
    return zone, dpk, vpk

# --------------------------------------------------- centreline crown (0.1.1) --
CROWN_STEP_M = 1.0        # centreline read at 1 m steps
CROWN_EXTEND_M = 60.0     # and this far past each end of a wet stretch (the cut approaches)
CUT_BUFFER_M = 5.0
CUT_KINDS = ("bridge", "notch")   # culverts are buried: the DEM is the road over them
BASIS_CROWN = "WSE - 1 m centreline crown"
BASIS_GRID = "depth raster (no crown check)"
DECISION_UNDER_BRIDGE = "under bridge, dry deck"
BRIDGE_MATCH_FT = 200.0
BRIDGE_SNAP_FT = 50.0
OPENING_GRADE = 0.2
DEG_M = 111320.0


class _Points:
    """A raster read at points of another CRS (nearest cell, small windows, nodata -> NaN)."""

    def __init__(self, path, srs, scale=1.0):
        self.ds = _checked(gdal.Open(path), "opening " + str(path))
        self.gt = self.ds.GetGeoTransform()
        self.band = self.ds.GetRasterBand(1)
        self.nd = self.band.GetNoDataValue()
        self.scale = scale
        own = osr.SpatialReference(wkt=self.ds.GetProjection())
        own.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        self.tf = None if own.IsSame(srs) else osr.CoordinateTransformation(srs, own)

    def __call__(self, xs, ys):
        xs, ys = np.asarray(xs, float), np.asarray(ys, float)
        if self.tf is not None and len(xs):
            t = np.array(self.tf.TransformPoints(np.c_[xs, ys].tolist()))
            xs, ys = t[:, 0], t[:, 1]
        out = np.full(len(xs), np.nan)
        if not len(xs):
            return out
        c = np.floor((xs - self.gt[0]) / self.gt[1]).astype(int)
        r = np.floor((ys - self.gt[3]) / self.gt[5]).astype(int)
        ok = (c >= 0) & (c < self.ds.RasterXSize) & (r >= 0) & (r < self.ds.RasterYSize)
        if ok.any():
            c0, c1, r0, r1 = c[ok].min(), c[ok].max(), r[ok].min(), r[ok].max()
            a = self.band.ReadAsArray(int(c0), int(r0), int(c1 - c0 + 1),
                                      int(r1 - r0 + 1)).astype(float)
            v = a[r[ok] - r0, c[ok] - c0]
            if self.nd is not None:
                v[v == self.nd] = np.nan
            v[v <= -9990.0] = np.nan
            out[ok] = v * self.scale
        return out


def _json(path):
    import json
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _dem_z_to_m(rep):
    if rep.get("dem_z_to_m"):
        return float(rep["dem_z_to_m"])
    note = str(rep.get("dem_elevation_units") or "").strip().lower()
    return 1200.0 / 3937.0 if note.startswith("us survey feet") else 0.3048 \
        if note.startswith("feet") else 1.0 if note.startswith(("metres", "meters")) else None


def _relocate_in_folder(path, folder):
    """`path` recorded on another computer, found under `folder`: the longest tail of the path
    (split at '/' and '\\') that exists there, else None (Runner relocate_in_folder)."""
    parts = [p for p in re.split(r"[\\/]+", str(path or "")) if p and not p.endswith(":")]
    for i in range(len(parts)):
        cand = os.path.join(folder, *parts[i:])
        if os.path.isfile(cand):
            return cand
    return None


def open_crown(grid, depth_path, wse=None, dem=None, dem_z_to_m=None, structures=None,
               metres=False):
    """(crown source dict or None, note). Unset inputs are taken from a Runner result next to
    the depth raster (WSE (Max).tif, _breach_model/run_report.json, structures.json)."""
    folder = os.path.dirname(os.path.abspath(depth_path))
    bm = os.path.join(folder, "_breach_model")
    rep = _json(os.path.join(bm, "run_report.json"))
    rep = rep if isinstance(rep, dict) else {}
    wse = wse or os.path.join(folder, "WSE (Max).tif")
    if not os.path.isfile(wse):
        return None, "no WSE (Max) raster"
    if not dem:
        dem = ((rep.get("settings") or {}).get("input_files") or {}).get("DEM")
        if dem and not os.path.exists(dem):
            # a run folder copied from another computer (or moved): the recorded DEM looked
            # for under the dam folder, as the Runner's road_dem_of (Runner 3.10.90, #198)
            dem = _relocate_in_folder(dem, folder) or dem
        if dem_z_to_m is None:
            dem_z_to_m = _dem_z_to_m(rep) if rep else None
    if not dem or not os.path.exists(dem):
        return None, "no 1 m DEM ({})".format(dem or "none given or recorded")
    if dem_z_to_m is None:
        return None, "the DEM's elevation unit is not recorded"
    if not grid.srs.IsProjected():
        return None, "the depth raster CRS is not projected"
    unit_m = float(grid.srs.GetLinearUnits() or 1.0)
    if structures is None:
        structures = _json(os.path.join(bm, "structures.json")) or []
    cuts, note = [], ""
    wsrs = None
    if rep.get("work_crs"):
        wsrs = osr.SpatialReference()
        wsrs.SetFromUserInput(str(rep["work_crs"]))
        wsrs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    tf = osr.CoordinateTransformation(wsrs, grid.srs) \
        if wsrs is not None and not wsrs.IsSame(grid.srs) else None
    cell = float((rep.get("settings") or {}).get("cell_size_m") or 30.0)
    for st in structures if isinstance(structures, list) else []:
        if not isinstance(st, dict) or str(st.get("kind", "")).lower() not in CUT_KINDS:
            continue
        try:
            line = np.asarray(st.get("line"), float).reshape(-1, 2)
            if tf is not None:
                line = np.array(tf.TransformPoints(line.tolist()))[:, :2]
            w = float(st.get("width_m") or 1.0) * max(1, int(st.get("barrels") or 1)) * 1.1
        except (TypeError, ValueError):
            continue
        if len(line) and np.isfinite(line).all():
            cuts.append((line, (0.5 * max(cell, w) + CUT_BUFFER_M) / unit_m))
    try:
        mx, my = _ground_scales(grid)
        src = {"wse": _Points(wse, grid.srs, FT if metres else 1.0),
               "dem": _Points(dem, grid.srs, dem_z_to_m * FT), "cuts": cuts, "unit_m": unit_m,
               "ground_mx": mx, "ground_my": my}
    except Exception as ex:                                     # noqa - reported
        return None, "WSE / DEM could not be opened ({})".format(ex)
    return src, "centreline crown check: {} - 1 m DEM {}, {} bridge / notch cut(s){}".format(
        os.path.basename(wse), os.path.basename(dem), len(cuts), note)


def _seg_dist(xs, ys, line):
    best = np.full(len(xs), np.inf)
    for (x0, y0), (x1, y1) in zip(line[:-1], line[1:]) if len(line) > 1 else [(line[0], line[0])]:
        dx, dy = x1 - x0, y1 - y0
        L2 = dx * dx + dy * dy
        t = np.clip(((xs - x0) * dx + (ys - y0) * dy) / L2, 0, 1) if L2 > 0 else 0.0
        best = np.minimum(best, np.hypot(xs - (x0 + t * dx), ys - (y0 + t * dy)))
    return best


def _grid_lat(grid):
    try:
        b = grid.bounds()
        lat = 0.5 * (b[1] + b[3])
        if grid.srs is not None and grid.srs.IsProjected():
            geo = osr.SpatialReference()
            geo.ImportFromEPSG(4326)
            geo.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            tf = osr.CoordinateTransformation(grid.srs, geo)
            lat = tf.TransformPoint(0.5 * (b[0] + b[2]), lat)[1]
        return float(lat)
    except Exception:
        return 45.0


def _ground_scales(grid):
    """(mx, my) ground metres per CRS unit. Geographic and Web Mercator are scaled."""
    lat = _grid_lat(grid)
    c = max(0.2, abs(math.cos(math.radians(lat))))
    srs = grid.srs
    if srs is not None and srs.IsGeographic():
        return DEG_M * c, DEG_M
    u = float(srs.GetLinearUnits() or 1.0) if srs is not None else 1.0
    auth = ""
    try:
        auth = (srs.GetAuthorityName() or "") + ":" + (srs.GetAuthorityCode() or "")
    except Exception:
        pass
    wkt = (srs.ExportToWkt() if srs is not None else "").lower()
    # Transverse_Mercator (UTM) is not Web Mercator: only Pseudo/Web Mercator is scaled.
    if auth.upper() in ("EPSG:3857", "EPSG:900913", "EPSG:102100", "EPSG:102113",
                        "EPSG:3785") or "pseudo-mercator" in wkt or "pseudo mercator" in wkt \
            or "web mercator" in wkt:
        return u * c, u * c
    return u, u


def _metres_per_unit(grid):
    """Metres per grid CRS unit (x). Prefer `_ground_scales` for distances."""
    return _ground_scales(grid)[0]


def _bridge_radius(unit_m, span_ft=None):
    half_ft = BRIDGE_MATCH_FT
    try:
        span = float(span_ft)
        if span == span and span > 0:
            half_ft = max(half_ft, 0.5 * span + 30.0)
    except (TypeError, ValueError):
        pass
    return (half_ft * 0.3048) / float(unit_m or 1.0)


def _scales(unit_m, scales):
    if scales is not None:
        return float(scales[0]), float(scales[1])
    u = float(unit_m or 1.0)
    return u, u


def _line_snaps(b, unit_m, line_xy, xs, ys, scales=None):
    mx, my = _scales(unit_m, scales)
    snap_m = BRIDGE_SNAP_FT * 0.3048
    bx, by = float(b["x"]) * mx, float(b["y"]) * my
    def _d(px, py):
        px, py = np.asarray(px, float) * mx, np.asarray(py, float) * my
        if not len(px):
            return float("inf")
        if len(px) == 1:
            return float(np.hypot(px[0] - bx, py[0] - by))
        best = float("inf")
        for i in range(len(px) - 1):
            x0, y0, x1, y1 = px[i], py[i], px[i + 1], py[i + 1]
            dx, dy = x1 - x0, y1 - y0
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 <= 0 else max(0.0, min(1.0, ((bx - x0) * dx + (by - y0) * dy) / L2))
            best = min(best, float(np.hypot(x0 + t * dx - bx, y0 + t * dy - by)))
        return best
    if line_xy is not None and len(line_xy):
        d = _d(line_xy[:, 0], line_xy[:, 1])
    elif len(xs):
        d = _d(xs, ys)
    else:
        return False
    return bool(d <= snap_m + 1e-9)


def stretch_on_bridge(xs, ys, bridges, carries, unit_m=1.0, line_xy=None, scales=None):
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    mx, my = _scales(unit_m, scales)
    want = str(carries or "").lower()
    for b in bridges or []:
        kind = str(b.get("carries") or "any").lower()
        if kind not in (want, "any", ""):
            continue
        if not _line_snaps(b, unit_m, line_xy, xs, ys, scales):
            continue
        r_m = _bridge_radius(1.0, b.get("span_ft"))
        d = np.hypot((xs - float(b["x"])) * mx, (ys - float(b["y"])) * my)
        if np.any(d <= r_m + 1e-9):
            return True
    return False


def cuts_for_bridges(bridges, carries, unit_m=1.0, line_xy=None, scales=None):
    out = []
    mx, my = _scales(unit_m, scales)
    want = str(carries or "").lower()
    dummy = np.zeros(0)
    for b in bridges or []:
        kind = str(b.get("carries") or "any").lower()
        if kind not in (want, "any", ""):
            continue
        if line_xy is not None and not _line_snaps(b, unit_m, line_xy, dummy, dummy, scales):
            continue
        r_m = _bridge_radius(1.0, b.get("span_ft"))
        r = r_m / max(min(mx, my), 1e-12)
        out.append((np.array([[float(b["x"]), float(b["y"])]]), float(r)))
    return out


def _along_ground_m(xs, ys, mx, my):
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    if len(xs) < 2:
        return np.zeros(len(xs))
    return np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(xs) * mx, np.diff(ys) * my))])


def _rail_opening_mask(s_m, z_ft):
    """Bare-earth openings on a rail profile. `s_m` is along-line ground metres, `z_ft`
    elevation in feet. At least 1.5 m below the ground within 40 m on both sides, with a
    side steeper than OPENING_GRADE (a gentle sag is not a bridge)."""
    z = np.asarray(z_ft, float) * 0.3048
    s = np.asarray(s_m, float)
    n = len(z)
    mask = np.zeros(n, bool)
    if n < 3:
        return mask
    cand = np.zeros(n, bool)
    for i in range(n):
        if not np.isfinite(z[i]):
            continue
        left = (s >= s[i] - 40.0) & (s < s[i] - 1.0) & np.isfinite(z)
        right = (s <= s[i] + 40.0) & (s > s[i] + 1.0) & np.isfinite(z)
        if not left.any() or not right.any():
            continue
        if z[i] <= min(np.max(z[left]), np.max(z[right])) - 1.5:
            cand[i] = True
    i = 0
    while i < n:
        if not cand[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and cand[j + 1]:
            j += 1
        a, b = max(0, i - 5), min(n - 1, j + 5)
        steep = False
        for k in range(a, b):
            ds = s[k + 1] - s[k]
            if ds > 0 and np.isfinite(z[k]) and np.isfinite(z[k + 1]):
                if abs(z[k + 1] - z[k]) / ds > OPENING_GRADE:
                    steep = True
                    break
        if steep:
            mask[max(0, i - 5):min(n, j + 6)] = True
        i = j + 1
    return mask


def load_mapped_bridges(grid, layers):
    """OSM railroad / road bridges and NBI bridges from the pack (optional layers)."""
    out = []
    unit_m = _metres_per_unit(grid)
    roads = layers.get("roads") or ""
    rail = layers.get("rail") or ""
    pack_guess = []
    for p in (layers.get("nbi"), layers.get("osm_crossings"), layers.get("osm")):
        if p:
            pack_guess.append(p)
    for base in (os.path.dirname(roads), os.path.dirname(os.path.dirname(roads or rail or "")),
                 os.path.dirname(rail)):
        if not base:
            continue
        pack_guess.extend([
            os.path.join(base, "NBI_bridges.gpkg"),
            os.path.join(base, "OSM_crossings.gpkg"),
            os.path.join(base, "roads", "NBI_bridges.gpkg"),
            os.path.join(base, "roads", "OSM_crossings.gpkg"),
        ])
    seen = set()
    for path in pack_guess:
        path = (path or "").partition("|")[0]
        if not path or path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        ds = ogr.Open(path)
        if ds is None:
            continue
        lyr = ds.GetLayer(0)
        if lyr is None:
            continue
        defn = lyr.GetLayerDefn()
        names = [defn.GetFieldDefn(i).GetName().lower() for i in range(defn.GetFieldCount())]
        nbi = "structure_number_008" in names
        src = osr.SpatialReference(wkt=lyr.GetSpatialRef().ExportToWkt()) if lyr.GetSpatialRef() else None
        if src is not None:
            src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        tf = None
        if src is not None and not src.IsSame(grid.srs):
            tf = osr.CoordinateTransformation(src, grid.srs)
        for feat in lyr:
            g = feat.GetGeometryRef()
            if g is None:
                continue
            try:
                x, y = g.Centroid().GetX(), g.Centroid().GetY()
            except Exception:
                continue
            if tf is not None:
                x, y, _z = tf.TransformPoint(x, y)
            if nbi:
                typ = str(feat.GetField("structure_type_043b") or feat.GetField("STRUCTURE_TYPE_043B") or "").lstrip("0")
                if typ == "19":
                    continue
                on = str(feat.GetField("service_on_042a") or feat.GetField("SERVICE_ON_042A") or "").lstrip("0")
                carries = "rail" if on == "2" else "road"
                span = feat.GetField("structure_len_mt_049") or feat.GetField("STRUCTURE_LEN_MT_049")
                try:
                    span_ft = float(span) * 3.280839895 if span else None
                except (TypeError, ValueError):
                    span_ft = None
            else:
                cat = str(feat.GetField("category") or feat.GetField("CATEGORY") or "").lower()
                if "culvert" in cat or "ford" in cat:
                    continue
                if "bridge" not in cat:
                    continue
                rail_tag = str(feat.GetField("railway") or feat.GetField("RAILWAY") or "")
                carries = "rail" if (rail_tag or "rail" in cat) else "road"
                span_ft = None
            out.append({"x": float(x), "y": float(y), "carries": carries, "span_ft": span_ft,
                        "radius": _bridge_radius(unit_m, span_ft)})
        ds = None
    return out


def crown_check(src, pts, cum, s0, s1, extra_cuts=(), rail=False):
    """Centreline check of the wet stretch s0..s1 (along-line distance) of the line `pts`:
    {basis, overtop_ft, crown_ft, wse_ft, freeboard_ft, n_cut} at the least-freeboard point,
    or None when no wet point has both a crown and a WSE."""
    u = src["unit_m"]
    ext = CROWN_EXTEND_M / u
    s = np.arange(max(0.0, s0 - ext), min(cum[-1], s1 + ext) + 1e-9, CROWN_STEP_M / u)
    if not len(s):
        return None
    xs, ys = np.interp(s, cum, pts[:, 0]), np.interp(s, cum, pts[:, 1])
    z = src["dem"](xs, ys)
    cut = np.zeros(len(s), bool)
    for line, half in list(src["cuts"]) + list(extra_cuts or []):
        cut |= _seg_dist(xs, ys, line) <= half
    rail_opening = False
    if rail:
        mx = float(src.get("ground_mx") or u)
        my = float(src.get("ground_my") or u)
        om = _rail_opening_mask(_along_ground_m(xs, ys, mx, my), z)
        rail_opening = bool(om.any())
        cut |= om
    if cut.any():
        # a bridge / notch opening: read the crown on the approaches (a straight deck)
        good = ~cut & np.isfinite(z)
        z = np.where(cut, np.interp(s, s[good], z[good]) if good.any() else np.nan, z)
    wet = (s >= s0 - 1e-9) & (s <= s1 + 1e-9)
    w = src["wse"](xs[wet], ys[wet])
    fb = z[wet] - w
    ok = np.isfinite(fb)
    if not ok.any():
        return None
    k = int(np.flatnonzero(ok)[np.argmin(fb[ok])])
    return {"basis": BASIS_CROWN, "overtop_ft": round(max(0.0, -float(fb[k])), 2),
            "crown_ft": round(float(z[wet][k]), 2), "wse_ft": round(float(w[k]), 2),
            "freeboard_ft": round(float(fb[k]), 2), "n_cut": int((cut & wet).sum()),
            "rail_opening": rail_opening}


# ------------------------------------------------------------- lines -------
def _parts(g):
    if g.GetGeometryCount() and ogr.GT_Flatten(g.GetGeometryType()) in (ogr.wkbMultiLineString,):
        return [g.GetGeometryRef(i) for i in range(g.GetGeometryCount())]
    return [g]


def wet_stretches(grid, g, crown=None, crown_note="", checked=None, bridges=None,
                  carries="road"):
    """Contiguous runs of a line with depth >= WET_FT: length, hmax, vmax and the hmax spot.
    0.1.1: with a crown source (open_crown), a run counts only where the WSE is above the
    centreline crown (hmax_ft = that overtopping; grid_hmax_ft the raster's); every wet run
    goes to `checked` with its decision. 0.5.0: a stretch on a bridge counts only when the
    water reaches the deck or approach crown."""
    step = grid.cell / 2.0
    res = []
    for part in _parts(g):
        pts = np.array(part.GetPoints())[:, :2] if part.GetPointCount() > 1 else None
        if pts is None:
            continue
        seg = np.hypot(*np.diff(pts, axis=0).T)
        cum = np.concatenate([[0], np.cumsum(seg)])
        if cum[-1] <= 0:
            continue
        s = np.arange(0, cum[-1] + step, step).clip(max=cum[-1])
        xs, ys = np.interp(s, cum, pts[:, 0]), np.interp(s, cum, pts[:, 1])
        d, v = grid.at(xs, ys)
        flags = grid.fill_nodata_points(xs, ys, d, v)
        wet = np.isfinite(d) & (d >= WET_FT)
        if not wet.any():
            continue
        edges = np.flatnonzero(np.diff(np.concatenate([[0], wet.astype(int), [0]])))
        for a, b in zip(edges[::2], edges[1::2]):
            k = a + int(np.argmax(d[a:b]))
            st = {"x": float(xs[k]), "y": float(ys[k]),
                  "length_ft": round(max(b - a, 1) * step * grid.unit_ft),
                  "hmax_ft": round(float(np.nanmax(d[a:b])), 2),
                  "vmax_fps": round(float(np.nanmax(v[a:b])), 2),
                  "xs": xs[a:b], "ys": ys[a:b]}
            st["grid_hmax_ft"] = st["hmax_ft"]
            run_flags = [f for f in flags[a:b] if f]
            if NDS.FLAG_NEIGHBOURHOOD in run_flags:
                st["sampling"] = NDS.SAMPLING_NEIGHBOURHOOD
                st["nodata_flag"] = NDS.FLAG_NEIGHBOURHOOD
            elif NDS.FLAG_DRY_REVIEW in flags:
                st["sampling"] = NDS.SAMPLING_CENTRE_NODATA_DRY
                st["nodata_flag"] = NDS.FLAG_DRY_REVIEW
            else:
                st["sampling"] = NDS.SAMPLING_CENTRE
                st["nodata_flag"] = None
            note = NDS.note_for_flag(st.get("nodata_flag"), grid.cell_m()) or ""
            st.update({"depth_basis": BASIS_GRID, "crown_ft": None, "wse_ft": None,
                       "freeboard_ft": None, "decision": "counted",
                       "check_note": (note + ("; " + crown_note if crown_note else "")) if note
                       else crown_note})
            scales = _ground_scales(grid)
            unit_m = scales[0]
            on_bridge = stretch_on_bridge(xs[a:b], ys[a:b], bridges, carries, unit_m,
                                          line_xy=pts, scales=scales)
            extra = cuts_for_bridges(bridges, carries, unit_m, line_xy=pts, scales=scales)
            rail_opening = False
            if crown is not None and carries == "rail":
                # openings need the dry approaches; keep only openings that touch this wet stretch
                zs = crown["dem"](xs, ys)
                om = _rail_opening_mask(_along_ground_m(xs, ys, scales[0], scales[1]), zs)
                rail_opening = bool(om[a:b].any()) if len(om) >= b else bool(om.any())
            if crown is None and on_bridge:
                st["decision"] = DECISION_UNDER_BRIDGE
                st["check_note"] = ("under bridge, dry deck: mapped bridge and no WSE / 1 m DEM "
                                    "to compare the deck - not counted as inundation; verify")
            elif crown is not None:
                lo = 0.5 * (s[a] + s[a - 1]) if a > 0 else s[a]
                hi = 0.5 * (s[b - 1] + s[b]) if b < len(s) else s[b - 1]
                c = crown_check(crown, pts, cum, lo, hi, extra_cuts=extra,
                                rail=(carries == "rail"))
                if c is None:
                    if on_bridge or rail_opening:
                        st["decision"] = DECISION_UNDER_BRIDGE
                        st["check_note"] = "under bridge, dry deck: no crown / WSE on the centreline"
                    else:
                        st["check_note"] = "no wet centreline point with both a 1 m crown and a WSE"
                else:
                    st.update({"depth_basis": c["basis"], "crown_ft": c["crown_ft"],
                               "wse_ft": c["wse_ft"], "freeboard_ft": c["freeboard_ft"],
                               "check_note": "bridge / notch cut read on its approaches"
                               if c["n_cut"] else ""})
                    if c["overtop_ft"] > 0:
                        st["hmax_ft"] = c["overtop_ft"]
                    else:
                        st["decision"] = (DECISION_UNDER_BRIDGE
                                          if (on_bridge or c.get("rail_opening"))
                                          else "skipped: WSE not above the centreline crown")
                        if st["decision"] == DECISION_UNDER_BRIDGE:
                            st["check_note"] = "under bridge, dry deck"
            if checked is not None:
                checked.append(st)
            if st["decision"] == "counted":
                res.append(st)
    return res


def _near(items, x, y, maxd):
    best, bd = None, maxd
    for it in items:
        d = math.hypot(it["x"] - x, it["y"] - y)
        if d < bd:
            best, bd = it, d
    return best, bd


# 0.3.0: the road and rail texts are read by the same rules as the Runner
# (core/nd_hazard.interstate_from_text / us_state_highway_from_text / passenger_from_value) and the
# Hazard plugin (linear.road_class / nd_road_class / nd_rail_class). Before 0.3.0 any name with
# HIGHWAY or HWY in it was a US / State highway here, so 'COUNTY HIGHWAY 12', 'Co Hwy 12' and
# 'Highway Ave' were Medium where Hazard has them Low; a bare NG9-1-1 'USHY' / 'STHY' shield was
# a local road; any PASSNGR code (also T, tourist) made a line a passenger line; and an AADT of 0
# was a count. Parity test: tests/test_core.py (rule_parity_checks).
_INTERSTATE = re.compile(r"\b(?:i|ih|interstate)\s*-?\s*\d+", re.I)
_INTERSTATE_CLASS = re.compile(r"interstate\Z", re.I)
_US_STATE = re.compile(r"\b(?:u\.?\s?s\.?|nd|state|north\s+dakota)\s*(?:hwy|highway|route|rte)?"
                       r"\s*-?\s*\d+|\b(?:hwy|highway)\s*-?\s*\d+", re.I)
_LOCAL_PREFIX = re.compile(r"\b(?:county|cnty|co|township|twp)\.?\s*(?:road|rd)?\s*$", re.I)
US_STATE_CODES = ("u", "s", "ushy", "sthy", "trunk", "trunk_link")
_SHIELD_TOKEN = re.compile(r"(?<![a-z0-9])(?:ushy|sthy)(?![a-z0-9])", re.I)


def interstate_from_text(text):
    """'Interstate 94', 'I-94', 'I 94', 'I94', 'IH-29', 'BUS Interstate 94', the TIGER route
    type 'I', or a class text that is only the word Interstate. Not 'Interstate Ave'."""
    t = str(text or "").strip()
    return t.upper() == "I" or bool(_INTERSTATE_CLASS.match(t)) or bool(_INTERSTATE.search(t))


def us_state_highway_from_text(text):
    """A US or State highway name (REG_05.2026 5.2.1.2(b)): 'US 2', 'ND 23', 'State Hwy 22',
    'Highway 23', the NG9-1-1 shields USHY / STHY. Never an interstate, and never a county or
    township highway ('County Highway 12', 'Co Hwy 12') or a street named Highway Ave."""
    t = str(text or "").strip()
    if not t:
        return False
    if t.lower() in US_STATE_CODES or _SHIELD_TOKEN.search(t):
        return True
    for m in _US_STATE.finditer(t):
        if not _LOCAL_PREFIX.search(t[:m.start()]):
            return True
    return False


def passenger_from_value(v, codes=("A", "B", "C")):
    """FRA / NARN PASSNGR code A, B or C (Amtrak, commuter), or yes / true / 1. 'T' (tourist)
    and 'X' are not passenger service."""
    t = str(v or "").strip()
    if t.upper() in codes:
        return True
    return t.lower() in ("y", "yes", "true", "1")


def _counted(aadt):
    """A positive count, or None (missing, NaN, zero or negative is no count)."""
    try:
        x = float(aadt)
    except (TypeError, ValueError):
        return None
    return int(x) if x == x and x > 0 else None


def road_rule(name, aadt):
    """(ND class, basis, verify) of an overtopped public road, REG_05.2026 5.2.1.2."""
    aadt = _counted(aadt)
    if interstate_from_text(name):
        return "High", "Interstate", False
    if aadt is not None and aadt > AADT_HIGH:
        return "High", "AADT {:,} > 2,000".format(aadt), False
    if us_state_highway_from_text(name):
        return "Medium", "US / State highway" + ("" if aadt is not None else
                                                 "; no AADT - High if > 2,000"), aadt is None
    if aadt is not None and aadt >= AADT_MEDIUM:
        return "Medium", "AADT {:,} (500 - 2,000)".format(aadt), False
    if aadt is not None:
        return "Low", "AADT {:,} < 500".format(aadt), False
    # Same rule as Hazard linear.nd_road_class and the Runner: a public road with no count is
    # Low pending a real count (nd_hazard unknown_aadt = Low).
    return "Low", "no AADT found - assumed Low for a public road, pending a real count (verify traffic)", True


def rail_rule(passenger, trains):
    """(ND class, basis, verify) of an inundated railroad, REG_05.2026 5.2.1.3."""
    if passenger_from_value(passenger):
        return "High", "passenger line", False
    if trains is not None and trains >= TRAINS_HIGH:
        return "High", "{} trains/day >= 10".format(trains), False
    if trains is not None and trains > 0:
        return "Medium", "{} trains/day".format(trains), False
    return "Medium", "trains/day unknown - High if >= 10 or passenger (verify)", True


def roads(grid, bounds, roads_path, counts_path, crown=None, crown_note="", checked=None,
          bridges=None):
    pad = AADT_SEARCH_FT
    lines = read_layer(roads_path, grid, bounds, ["FULL_NAME", "RoadClass"], pad_ft=pad)
    stations = []
    for g, a in read_layer(counts_path, grid, bounds, ["station_id", "name", "aadt", "aadt_year"], pad_ft=pad):
        if a["aadt"] is None:
            continue
        # the road the station sits on
        best, bd = None, STATION_SNAP_FT / grid.unit_ft
        for lg, la in lines:
            d = lg.Distance(g)
            if d < bd:
                best, bd = la, d
        stations.append({"x": g.GetX(), "y": g.GetY(), "aadt": int(a["aadt"]), "year": a["aadt_year"],
                         "id": a["station_id"], "road": _txt(best["FULL_NAME"]).upper() if best else None})
    out = []
    for g, a in lines:
        name, rc = _txt(a["FULL_NAME"]).upper(), _txt(a["RoadClass"])
        if rc in ("Walkway", "Trail", "Parking Lot", "Alley"):
            continue
        for st in wet_stretches(grid, g, crown, crown_note, checked, bridges, "road"):
            same = [s for s in stations if name and s["road"] == name]
            stn, sd = _near(same, st["x"], st["y"], AADT_SEARCH_FT / grid.unit_ft)
            aadt = _counted(stn["aadt"]) if stn else None
            cls, why, verify = road_rule(name, aadt)
            st.update({"road": name or "(unnamed)", "road_class": rc, "aadt": aadt,
                       "aadt_year": stn["year"] if stn else None, "station": stn["id"] if stn else None,
                       "station_ft": round(sd * grid.unit_ft) if stn else None,
                       "nd_class": cls, "basis": why, "verify": verify})
            out.append(st)
    return out


def railroads(grid, bounds, rail_path, crossings_path, crown=None, crown_note="", checked=None,
              bridges=None):
    lines = read_layer(rail_path, grid, bounds, ["RROWNER1", "SUBDIV", "PASSNGR", "NET"])
    xings = []
    for g, a in read_layer(crossings_path, grid, bounds,
                           ["CrossingID", "RailroadCode", "TotalDaylightThruTrains",
                            "TotalNighttimeThruTrains", "TotalSwitchingTrains"], pad_ft=RAIL_SEARCH_FT):
        t = [a[k] for k in ("TotalDaylightThruTrains", "TotalNighttimeThruTrains", "TotalSwitchingTrains")]
        if all(v is None for v in t):
            continue
        xings.append({"x": g.GetX(), "y": g.GetY(), "rr": _txt(a["RailroadCode"]).upper(),
                      "trains": sum(int(v or 0) for v in t), "id": a["CrossingID"]})
    out = []
    for g, a in lines:
        if _txt(a["NET"]).upper() in ("A", "R", "T"):
            continue                                    # abandoned / removed / trail
        owner = _txt(a["RROWNER1"]).upper()
        for st in wet_stretches(grid, g, crown, crown_note, checked, bridges, "rail"):
            near = [c for c in xings if c["rr"] == owner and c["trains"] > 0 and
                    math.hypot(c["x"] - st["x"], c["y"] - st["y"]) * grid.unit_ft <= RAIL_SEARCH_FT]
            trains = max((c["trains"] for c in near), default=None)
            cls, why, verify = rail_rule(_txt(a["PASSNGR"]), trains)
            st.update({"railroad": owner, "subdivision": _txt(a["SUBDIV"]), "trains_day": trains,
                       "nd_class": cls, "basis": why, "verify": verify})
            out.append(st)
    return out


# ------------------------------------------------------------ classification --
def classify(structs, rds, rails, judgment_high=False):
    reasons = []
    hi = [s for s in structs if s["zone"] == "High"]
    jz = [s for s in structs if s["zone"] == "Judgment"]
    if hi:
        reasons.append(("High", "5.2.1.1", "{} habitable structure(s) in the high danger zone".format(len(hi))))
    if jz:
        # 0.1.2 (PierreD, 2026-11-03): ND puts judgment-zone houses at MEDIUM by rule, as Hazard
        # does; counting them as High is the old conservative option, off by default
        reasons.append(("High" if judgment_high else "Medium", "5.2.1.1",
                        "{} habitable structure(s) in the judgment zone{}".format(
                            len(jz), " - counted as High (old conservative option)" if judgment_high else
                            " - ND MEDIUM by rule (judgment-zone houses are Medium, not probable "
                            "loss of life)")))
    for items, sec, what in ((rds, "5.2.1.2", "overtopped road stretch(es)"),
                             (rails, "5.2.1.3", "inundated railroad stretch(es)")):
        for cls in ("High", "Medium"):
            n = [r for r in items if r["nd_class"] == cls]
            if n:
                names = sorted({r.get("road") or "{} {}".format(r["railroad"], r["subdivision"]).strip() for r in n})
                reasons.append((cls, sec, "{} {} - {}: {}".format(len(n), what, n[0]["basis"] if len(n) == 1 else
                                                                   "see table", ", ".join(names[:6]))))
    if structs:
        reasons.append(("Medium", "5.2.2", "{} habitable structure(s) inundated (>= {} ft)".format(len(structs), WET_FT)))
    rank = {"Low": 0, "Judgment": 0, "Medium": 1, "High": 2}
    cls = max((r[0] for r in reasons), key=rank.get, default="Low")
    if rank[cls] == 0:
        cls = "Low"
    verify = []
    nr = sum(r["verify"] for r in rds)
    if nr:
        verify.append("{} overtopped road stretch(es) with no NDDOT count on the same road".format(nr))
    nl = sum(r["verify"] for r in rails)
    if nl:
        verify.append("{} rail stretch(es) with trains/day unknown".format(nl))
    nv = sum(bool(s.get("velocity_unknown")) for s in structs)
    if nv:
        verify.append("{} structure(s) with velocity unknown at every wet cell: zone read on depth "
                      "alone (verify the velocity)".format(nv))
    no_outline = sum(s["matched"].startswith("no outline") for s in structs)
    if no_outline:
        verify.append("{} inundated address point(s) with no outline (sampled on a {:.0f} ft circle)".format(
            no_outline, NO_OUTLINE_RADIUS_FT))
    verify.append("Not screened here (engineer review, REG_05.2026 5.2 / 5.3): sole-access roads, lifeline "
                  "facilities, imminent future development, dams in series")
    return cls, reasons, verify


# ------------------------------------------------------------------ outputs --
def _write_gpkg(path, name, srs, rows, geom_type, fields):
    drv = ogr.GetDriverByName("GPKG")
    ds = _checked(drv.Open(path, 1) if os.path.exists(path) else drv.CreateDataSource(path),
                  "writing " + str(path))
    if ds.GetLayerByName(name):
        ds.DeleteLayer(name)
    lyr = ds.CreateLayer(name, srs, geom_type)
    for f, t in fields:
        lyr.CreateField(ogr.FieldDefn(f, t))
    for r in rows:
        feat = ogr.Feature(lyr.GetLayerDefn())
        for f, _ in fields:
            if r.get(f) is not None:
                feat.SetField(f, r[f])
        if "geom" in r and geom_type == ogr.wkbMultiPolygon:
            feat.SetGeometry(ogr.ForceToMultiPolygon(r["geom"]))
        else:
            p = ogr.Geometry(ogr.wkbPoint)
            p.AddPoint_2D(r["x"], r["y"])
            feat.SetGeometry(p)
        lyr.CreateFeature(feat)
    ds = None


def _write_csv(path, rows, cols):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow(["" if r.get(c) is None else r[c] for c in cols])


S_COLS = ["address", "units", "occupancy", "place_type", "matched", "chart", "cells", "hmax_ft", "vmax_fps",
          "gov_depth_ft", "gov_vel_fps", "velocity_unknown", "zone", "nd_class", "build_id"]
CHECK_COLS = ["depth_basis", "grid_hmax_ft", "crown_ft", "wse_ft", "freeboard_ft", "check_note"]
R_COLS = ["road", "road_class", "length_ft", "hmax_ft", "vmax_fps", "aadt", "aadt_year", "station",
          "station_ft", "nd_class", "basis"] + CHECK_COLS
L_COLS = ["railroad", "subdivision", "length_ft", "hmax_ft", "vmax_fps", "trains_day", "nd_class",
          "basis"] + CHECK_COLS
K_COLS = ["line", "x", "y", "length_ft", "grid_hmax_ft", "decision", "depth_basis", "crown_ft", "wse_ft",
          "freeboard_ft", "check_note"]


def run(depth, velocity, out_dir, layers, metres=False, judgment_high=False, exclude_ag=True,
        dam_name="", log=print, wse=None, dem=None, dem_z_to_m=None, cut_structures=None,
        crown_check=True):
    os.makedirs(out_dir, exist_ok=True)
    grid = Grid(depth, velocity, metres)
    bounds = grid.wet_bounds()
    log("Flooded extent {:.1f} x {:.1f} mi".format((bounds[2] - bounds[0]) * grid.unit_ft / 5280,
                                                   (bounds[3] - bounds[1]) * grid.unit_ft / 5280))
    s, excluded_ag = structures(grid, bounds, layers["address"], layers["outlines"], judgment_high,
                                exclude_ag)
    log("Structures inundated: {}{}".format(len(s), " (excluded {} FEMA agricultural out-building(s))"
                                            .format(excluded_ag) if excluded_ag else ""))
    crown, cnote = (open_crown(grid, depth, wse, dem, dem_z_to_m, cut_structures, metres)
                    if crown_check else (None, "turned off"))
    log("Roads / rail: " + (cnote if crown is not None else
                            "depth raster, no centreline crown check: " + cnote))
    if crown is None:
        cnote = "depth raster, no crown check: " + cnote
    checked_r, checked_l = [], []
    bridges = load_mapped_bridges(grid, layers)
    r = roads(grid, bounds, layers["roads"], layers["counts"], crown, cnote, checked_r, bridges)
    log("Road stretches overtopped: {} (of {} wet)".format(len(r), len(checked_r)))
    l = railroads(grid, bounds, layers["rail"], layers["crossings"], crown, cnote, checked_l,
                  bridges)
    log("Rail stretches inundated: {} (of {} wet)".format(len(l), len(checked_l)))
    cls, reasons, verify = classify(s, r, l, judgment_high)
    if excluded_ag:
        verify.append("{} inundated FEMA agricultural out-building(s) were excluded (5.2.1.1 "
                      "out-buildings); confirm none is a regularly occupied shop or farmhouse".format(excluded_ag))

    gpkg = os.path.join(out_dir, "hazard_lite.gpkg")
    if os.path.exists(gpkg):
        os.remove(gpkg)
    S, R, I = ogr.OFTString, ogr.OFTReal, ogr.OFTInteger
    _write_gpkg(gpkg, "structures", grid.srs, s, ogr.wkbMultiPolygon,
                [(c, R if c.endswith(("_ft", "_fps")) else I if c in ("units", "cells", "build_id", "velocity_unknown") else S)
                 for c in S_COLS])
    _write_gpkg(gpkg, "road_spots", grid.srs, r, ogr.wkbPoint,
                [(c, R if c.endswith(("_ft", "_fps")) else I if c in ("aadt", "aadt_year", "station_ft") else S)
                 for c in R_COLS])
    _write_gpkg(gpkg, "rail_spots", grid.srs, l, ogr.wkbPoint,
                [(c, R if c.endswith(("_ft", "_fps")) else I if c == "trains_day" else S) for c in L_COLS])
    _write_csv(os.path.join(out_dir, "structures.csv"), s, S_COLS)
    _write_csv(os.path.join(out_dir, "roads.csv"), r, R_COLS)
    _write_csv(os.path.join(out_dir, "railroads.csv"), l, L_COLS)
    _write_csv(os.path.join(out_dir, "line_crown_check.csv"),
               [dict(x, line="road") for x in checked_r] + [dict(x, line="rail")
                                                            for x in checked_l], K_COLS)

    md = ["# ND hazard class: **{}**".format(cls.upper()), "",
          "{}  ".format(dam_name) if dam_name else "",
          "Basis: {}. DamSafety Hazard Lite {}. Screening result; the engineer of record classifies the dam.".format(REF, VERSION),
          "", "| Class | Section | Reason |", "|---|---|---|"]
    md += ["| {} | {} | {} |".format(*x) for x in reasons] or ["| Low | 5.2 | nothing inundated |"]
    md += ["", "Roads / rail overtopping: {} (every wet stretch and why: line_crown_check.csv)."
           .format(cnote)]
    if verify:
        md += ["", "**Verify:**", ""] + ["- " + v for v in verify]
    md += ["", "## Structures (911 address points on their outline)", "",
           "| Address | Chart | hmax ft | vmax ft/s | Zone | Class |", "|---|---|---|---|---|---|"]
    md += ["| {address} | {chart} | {hmax_ft} | {vmax_fps} | {zone} | {nd_class} |".format(**x) for x in s[:60]]
    if len(s) > 60:
        md.append("| ... {} more in structures.csv | | | | | |".format(len(s) - 60))
    md += ["", "## Roads (NDDOT AADT)", "", "| Road | AADT | hmax ft | vmax ft/s | Length ft | Class |",
           "|---|---|---|---|---|---|"]
    md += ["| {} | {} | {} | {} | {} | {} |".format(x["road"], "-" if x["aadt"] is None else "{:,}".format(x["aadt"]),
                                                  x["hmax_ft"], x["vmax_fps"], x["length_ft"], x["nd_class"])
           for x in sorted(r, key=lambda x: (x["nd_class"] != "High", x["nd_class"] != "Medium", -x["hmax_ft"]))[:60]]
    md += ["", "## Railroads", "", "| Railroad | Trains/day | hmax ft | vmax ft/s | Length ft | Class |",
           "|---|---|---|---|---|---|"]
    md += ["| {} {} | {} | {} | {} | {} | {} |".format(x["railroad"], x["subdivision"],
                                                     "-" if x["trains_day"] is None else x["trains_day"],
                                                     x["hmax_ft"], x["vmax_fps"], x["length_ft"], x["nd_class"]) for x in l]
    with open(os.path.join(out_dir, "hazard_summary.md"), "w") as fh:
        fh.write("\n".join(md) + "\n")
    log("ND hazard class: {}".format(cls))
    return {"class": cls, "reasons": reasons, "verify": verify, "structures": s, "roads": r, "rail": l,
            "gpkg": gpkg, "line_checks": checked_r + checked_l, "crown_note": cnote}
