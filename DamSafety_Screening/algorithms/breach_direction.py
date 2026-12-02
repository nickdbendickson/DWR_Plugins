"""Match each dam to its dam line; derive breach point and flow direction."""
import os

import numpy as np
from qgis.core import (QgsProcessingParameterFeatureSource,
                       QgsProcessingParameterFile, QgsProcessingParameterField,
                       QgsProcessingParameterFeatureSink,
                       QgsFields, QgsField,
                       QgsFeature, QgsGeometry, QgsPointXY, QgsCoordinateTransform,
                       QgsCoordinateReferenceSystem, QgsProject, QgsFeatureRequest,
                       QgsRectangle)
import math

from ..core import breach_dir as bd
from ..compat import (FILE_FOLDER, FT_DOUBLE, FT_INT, FT_LONGLONG, FT_STRING, SRC_LINE, SRC_POINT, SRC_POLYGON, WKB_LINESTRING, WKB_POINT)
from . import _common as cm
from ._common import UnitAlgorithm

PT_FIELDS = [("dam_id", FT_STRING), ("name", FT_STRING),
             ("line_fid", FT_LONGLONG), ("n_lines", FT_INT),
             ("crest_len_m", FT_DOUBLE), ("dam_az", FT_DOUBLE),
             ("flow_az", FT_DOUBLE), ("dir_method", FT_STRING),
             ("dir_conf", FT_STRING), ("brch_method", FT_STRING),
             ("height_m", FT_DOUBLE), ("notes", FT_STRING)]
# 0.17.56 (damsuite 1.18.2): the dam point at mid-crest of the dam line (damsuite.midcrest) -
# tool 4's own extra fields (tools 17/18 build their breach points on PT_FIELDS by position);
# the Runner hand-off uses mc_x / mc_y (EPSG:5070) as the dam point when set
MC_FIELDS = [("mc_x", FT_DOUBLE), ("mc_y", FT_DOUBLE), ("mc_z_m", FT_DOUBLE),
             ("mc_moved_m", FT_DOUBLE)]


class BreachDirection(UnitAlgorithm):
    DAMS, LINES, WB, DEMDIR, MATCH, OUTP, OUTL, ARROW = (
        "DAMS", "LINES", "WB", "DEMDIR", "MATCH", "OUTP", "OUTL", "ARROW")

    def name(self): return "breachdirection"
    def displayName(self): return "4 - Breach point and flow direction"
    def group(self): return "Dam screening"
    def groupId(self): return "dams"
    def createInstance(self): return BreachDirection()

    def shortHelpString(self):
        return ("Matches each dam to its dam line (by structure id first: a DWR number or a "
                "Finder id such as FIND-3BCA9743, including find_id / finder_id, then by "
                "distance and name), works out which side is downstream "
                "(away from the reservoir; terrain is the cross-check), and places the breach "
                "where the ground at the downstream toe is lowest, i.e. where the embankment "
                "is tallest. Outputs a breach point layer and a direction-arrow line layer so "
                "you can check every dam visually. dir_conf = low means the reservoir and the "
                "terrain disagreed; those dams need a manual look. Dams with no dam line fall "
                "back to 'flow away from the reservoir centroid' (dir_method = centroid, "
                "conf = low). Without cached terrain the breach goes to the line point nearest "
                "the inventory location.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.DAMS, "Standardized dams", [SRC_POINT]))
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.LINES, "DWR dam lines", [SRC_LINE],
            defaultValue="dams_linear_features"))
        self.addParameter(QgsProcessingParameterField(
            "LID", "Dam lines: structure ID field (joins to the DWR structure ID; primary match)",
            defaultValue="structure_id", parentLayerParameterName=self.LINES, optional=True))
        self.addParameter(QgsProcessingParameterField(
            "LNAME", "Dam lines: dam name field (fallback only; the DWR export has none)",
            parentLayerParameterName=self.LINES, optional=True))
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.WB, "NHD HR waterbodies (polygons)", [SRC_POLYGON],
            optional=True))
        self.addParameter(QgsProcessingParameterFile(
            self.DEMDIR, "Folder of cached dam DEMs (optional)",
            behavior=FILE_FOLDER, optional=True))
        cm.distance_params(self.addParameter, "MATCH_FT", self.MATCH,
                           "Max distance from dam point to its dam line (ft)", 1000.0, min_ft=3.0)
        cm.distance_params(self.addParameter, "ARROW_FT", self.ARROW,
                           "Direction arrow length (ft)", 800.0, min_ft=30.0)
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUTP, "Breach points", SRC_POINT))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.OUTL, "Flow direction arrows", SRC_LINE))

    @staticmethod
    def _dem_fn(path):
        if not path or not os.path.exists(path):
            return None
        ds = cm.gdal_open(path)
        arr = ds.GetRasterBand(1).ReadAsArray().astype("float64")
        nd = ds.GetRasterBand(1).GetNoDataValue()
        if nd is not None:
            arr[arr == nd] = np.nan
        gt = ds.GetGeoTransform()

        def fn(x, y):
            c = int((x - gt[0]) / gt[1]); r = int((y - gt[3]) / gt[5])
            if 0 <= r < arr.shape[0] and 0 <= c < arr.shape[1]:
                return float(arr[r, c])
            return None
        return fn

    @staticmethod
    def _midcrest(verts, path, ref):
        """0.17.56: the mid-crest record (damsuite.midcrest) of the dam line on the cached dam
        DEM, or None (no DEM, no data there)."""
        if not path or not os.path.exists(path):
            return None
        try:
            ds = cm.gdal_open(path)
            arr = ds.GetRasterBand(1).ReadAsArray().astype("float64")
            nd = ds.GetRasterBand(1).GetNoDataValue()
            if nd is not None:
                arr[arr == nd] = np.nan
            gt = ds.GetGeoTransform()
            ds = None
        except Exception:                                # noqa - an extra; never stop the tool
            return None
        return cm.midcrest_on_dem(verts, arr, gt, ref)

    def processAlgorithm(self, params, context, feedback):
        dams = self.parameterAsSource(params, self.DAMS, context)
        lines = self.parameterAsSource(params, self.LINES, context)
        wbs = self.parameterAsSource(params, self.WB, context)
        demdir = self.parameterAsString(params, self.DEMDIR, context)
        lname = self.parameterAsString(params, "LNAME", context) or None
        lid = self.parameterAsString(params, "LID", context) or None
        match = cm.distance_m(self, params, context, "MATCH_FT", self.MATCH, 1000.0)
        arrow = cm.distance_m(self, params, context, "ARROW_FT", self.ARROW, 800.0)

        alb = QgsCoordinateReferenceSystem("EPSG:5070")
        pf = QgsFields()
        for n, t in PT_FIELDS + MC_FIELDS: pf.append(QgsField(n, t))
        lf = QgsFields()
        for n, t in (("dam_id", FT_STRING), ("flow_az", FT_DOUBLE),
                     ("dir_conf", FT_STRING)): lf.append(QgsField(n, t))
        sp, dp = self.parameterAsSink(params, self.OUTP, context, pf, WKB_POINT, alb)
        sl, dl = self.parameterAsSink(params, self.OUTL, context, lf, WKB_LINESTRING, alb)

        prj = QgsProject.instance()
        d2a = QgsCoordinateTransform(dams.sourceCrs(), alb, prj)
        l2a = QgsCoordinateTransform(lines.sourceCrs(), alb, prj)
        a2l = QgsCoordinateTransform(alb, lines.sourceCrs(), prj)
        if wbs is not None:
            w2a = QgsCoordinateTransform(wbs.sourceCrs(), alb, prj)
            a2w = QgsCoordinateTransform(alb, wbs.sourceCrs(), prj)
        names = dams.fields().names()
        total = dams.featureCount() or 1
        stats = {"line": 0, "fallback": 0, "none": 0, "low": 0, "by_id": 0, "mid": 0}

        # index dam lines by structure id once (about 10k lines; cheap).
        # 0.70.0: the same key as the Runner (a DWR number or PREFIX-8HEX), and find_id /
        # finder_id as well as the chosen field, so a Finder line is not dropped.
        by_id = {}
        line_names = lines.fields().names()
        id_fields = bd.id_fields_present(line_names, lid)
        if id_fields:
            for lf_ in lines.getFeatures():
                vals = []
                for n in id_fields:
                    try:
                        vals.append(lf_[n])
                    except Exception:                    # noqa: BLE001 - a missing value is no id
                        vals.append(None)
                for k in bd.line_structure_keys(vals):
                    by_id.setdefault(k, []).append(lf_)
            feedback.pushInfo(f"indexed {sum(len(v) for v in by_id.values())} dam lines "
                              f"by {', '.join(id_fields)} ({len(by_id)} structures)")

        for i, f in enumerate(dams.getFeatures()):
            if feedback.isCanceled(): break
            feedback.setProgress(100 * i / total)
            dam_id = str(f["dam_id"]) if "dam_id" in names else str(f.id())
            name = str(f["name"]) if "name" in names and f["name"] else ""
            h = f["height_m"] if "height_m" in names else None
            h = float(h) if h not in (None, "") else None
            g = f.geometry(); g.transform(d2a); pt = g.asPoint(); ref = (pt.x(), pt.y())

            # --- matching dam line(s) ------------------------------------
            cands, named, by_id_used = [], [], False
            sid = bd.structure_key(dam_id)
            if sid and sid in by_id:
                for lf_ in by_id[sid]:
                    lg = lf_.geometry(); lg.transform(l2a)
                    cands.append((lg.distance(g), lf_.id(), lg, None))
                cands.sort(key=lambda c: c[0])
                by_id_used = True
            else:
                box = a2l.transformBoundingBox(
                    QgsRectangle(pt.x() - match, pt.y() - match, pt.x() + match, pt.y() + match))
                for lf_ in lines.getFeatures(QgsFeatureRequest().setFilterRect(box)):
                    lg = lf_.geometry(); lg.transform(l2a)
                    d = lg.distance(g)
                    if d <= match:
                        cands.append((d, lf_.id(), lg, lf_[lname] if lname else None))
                cands.sort(key=lambda c: c[0])
                named = [c for c in cands if bd.names_match(c[3], name)] if (name and lname) else []
                if named:
                    cands = named        # same-name lines first: dike/spillway lines drop out

            # --- reservoir + terrain helpers -----------------------------
            wgeoms = []
            if wbs is not None:
                rb = a2w.transformBoundingBox(QgsRectangle(
                    pt.x() - 1000, pt.y() - 1000, pt.x() + 1000, pt.y() + 1000))
                for w in wbs.getFeatures(QgsFeatureRequest().setFilterRect(rb)):
                    wg = w.geometry(); wg.transform(w2a); wgeoms.append(wg)
            def _water(x, y, _g=wgeoms):
                p = QgsGeometry.fromPointXY(QgsPointXY(x, y))
                return min(w.distance(p) for w in _g)
            water_fn = _water if wgeoms else None
            dem_path = os.path.join(demdir, f"dam_{dam_id}.tif") if demdir else None
            dem_fn = self._dem_fn(dem_path)
            mc_vals = [None] * len(MC_FIELDS)

            notes, res = [], None
            if cands:
                lg = cands[0][2]
                parts = lg.asMultiPolyline() if lg.isMultipart() else [lg.asPolyline()]
                part = max(parts, key=lambda pl: len(pl))
                verts = [(p.x(), p.y()) for p in part]
                if by_id_used:
                    stats["by_id"] += 1
                    if cands[0][0] > 300:
                        notes.append(f"ID-matched dam line is {cands[0][0]:.0f} m from the "
                                     "inventory point; check the location")
                    if len(cands) > 1:
                        notes.append(f"{len(cands)} lines share this structure ID; nearest used")
                elif named:
                    notes.append("dam line chosen by name match")
                elif len(cands) > 1:
                    notes.append(f"{len(cands)} dam lines within {match:.0f} m; nearest used")
                res = bd.resolve_breach(verts, ref, water_fn, dem_fn, h)
                mc = self._midcrest(verts, dem_path, ref)
                if mc is not None:
                    mc_vals = [round(mc["xy"][0], 3), round(mc["xy"][1], 3),
                               round(mc["z_m"], 3), round(mc["moved_m"], 2)]
                    stats["mid"] += 1
                    if mc.get("review"):     # damsuite 1.18.2: highest point at the profile edge
                        notes.append("REVIEW mid-crest: " + mc["review"])
                else:
                    notes.append("dam point not moved to mid-crest (no cached DEM across the "
                                 "dam line's midpoint)")
                if res["ok"]:
                    stats["line"] += 1
                else:
                    notes.append(res["reason"])
                    res = None

            if res is None:                      # no usable dam line
                cen = None
                if wgeoms:
                    near = min(wgeoms, key=lambda w: w.distance(g))
                    c = near.centroid().asPoint(); cen = (c.x(), c.y())
                az = bd.fallback_direction(ref, cen) if cen else None
                if az is None:
                    stats["none"] += 1
                    o = QgsFeature(pf); o.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(*ref)))
                    o.setAttributes([dam_id, name, None, len(cands), None, None, None, "none",
                                     "none", "none", h, "; ".join(notes + ["no direction"])]
                                    + mc_vals)
                    sp.addFeature(o); continue
                stats["fallback"] += 1
                b = math.radians(az)
                res = {"ok": True, "breach": ref, "flow_az": az, "axis_az": None,
                       "length_m": None, "dir_method": "centroid", "dir_conf": "low",
                       "breach_method": "dam point", "notes": ["no dam line; centroid method"],
                       "down": (math.sin(b), math.cos(b))}
            if res["dir_conf"] == "low": stats["low"] += 1

            bx, by = res["breach"]; dx, dy = res["down"]
            o = QgsFeature(pf)
            o.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(bx, by)))
            o.setAttributes([dam_id, name, cands[0][1] if cands else None, len(cands),
                             res["length_m"], res["axis_az"], res["flow_az"], res["dir_method"],
                             res["dir_conf"], res["breach_method"], h,
                             "; ".join(notes + res["notes"])] + mc_vals)
            sp.addFeature(o)
            a = QgsFeature(lf)
            a.setGeometry(QgsGeometry.fromPolylineXY(
                [QgsPointXY(bx, by), QgsPointXY(bx + dx * arrow, by + dy * arrow)]))
            a.setAttributes([dam_id, res["flow_az"], res["dir_conf"]])
            sl.addFeature(a)

        feedback.pushInfo(f"dam line used: {stats['line']} ({stats['by_id']} by structure ID), centroid fallback: "
                          f"{stats['fallback']}, no direction: {stats['none']}, "
                          f"low confidence (review): {stats['low']}; dam point at mid-crest: "
                          f"{stats['mid']}")
        return {self.OUTP: dp, self.OUTL: dl}
