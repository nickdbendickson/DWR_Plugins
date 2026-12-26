"""Hazard classification (ND Dam Safety Standards REG_05.2026 Sec. 5.2 / 5.3) from flood rasters.

The rules are core/nd_hazard.py (shared, byte-identical, with ND Dam Breach Runner); this tool
samples the rasters, converts m and m/s to ft and ft/s (core/hazard.py adapter) and writes
the result per dam."""
import numpy as np
from qgis.core import (QgsProcessingParameterFeatureSource,
                       QgsProcessingParameterField, QgsProcessingParameterFile,
                       QgsProcessingParameterNumber, QgsProcessingParameterFeatureSink,
                       QgsProcessingParameterEnum, QgsProcessingParameterString,
                       QgsProcessingParameterBoolean,
                       QgsFields, QgsField, QgsFeature, QgsGeometry,
                       QgsPointXY, QgsFeatureRequest, QgsRectangle,
                       QgsProcessingException)

import os

from ..core import hazard as hz, gridutil as gu
from ..core import nd_hazard as nh
from ..core import damrecord_io as dri, handoff as ho, inventory as inv
from ..core import receptor_dump as RD
from ..core import road_aadt as RA
from ..core.more_layers import pick, layer_name
from . import _common as cm
from ..damsuite import structure_flags as SF
from ..compat import (FILE_FOLDER, FT_DOUBLE, FT_INT, FT_STRING, NUM_DOUBLE, SRC_LINE, SRC_POINT, SRC_POLYGON, WKB_POINT)
from ._common import UnitAlgorithm

NEW = [("hz_class", FT_STRING), ("hz_conf", FT_STRING),
       ("hz_reason", FT_STRING), ("n_bldg_wet", FT_INT),
       ("n_bldg_lethal", FT_INT), ("n_road_wet", FT_INT),
       ("n_rail_wet", FT_INT), ("hz_criterion", FT_STRING),
       ("hz_notes", FT_STRING), ("hz_vs_existing", FT_STRING),
       ("audit", FT_STRING), ("hz_basis", FT_STRING),
       ("hz_border", FT_STRING), ("hz_gaps", FT_STRING),
       ("hz_chart", FT_STRING),
       # 0.58.0: the counts roads without AADT took from the traffic layers, and the review flag
       # when the class is lower than it would be without them
       ("hz_aadt", FT_STRING), ("hz_aadt_review", FT_STRING),
       # 0.84.0: which dams the 5.3 check of downstream dams knew
       ("hz_dams", FT_STRING)]
OWN_DAM_M = 150.0              # an inventory dam this close to the dam is the dam itself (as tool 6)
SAME_DAM_M = 1600.0 * 0.3048   # a NID dam this close to a DWR one without a shared NID ID is that dam (tool 1)
NOT_STANDING = ("removed", "breached", "not built", "submerged")      # inventory statuses of no dam to fail
# enum order = hz.METHODS: ND charts (default), ND 1D 2 ft, ND conservative all wet,
# then the two comparison-only criteria
CRIT_LABELS = [hz.METHOD_LABELS[m] for m in hz.METHODS]


class HazardClassification(UnitAlgorithm):
    def name(self): return "hazardclassification"
    def displayName(self): return "8 - Hazard classification"
    def group(self): return "Dam screening"
    def groupId(self): return "dams"
    def createInstance(self): return HazardClassification()

    def shortHelpString(self):
        return ("Overlays the flood rasters on what ND Dam Safety Standards REG_05.2026 Sections 5.2 / 5.3 "
                "list and classifies each dam with core/nd_hazard.py - the same module, byte for byte, "
                "as ND Dam Breach Runner, sampled the same way, so both plugins give a dam the same "
                "class from the same flood.\n"
                "CHECKED: habitable structures (5.2.1.1), roads (5.2.1.2), railroads (5.2.1.3), lifeline "
                "facilities (5.2.2) and the other dams that this dam's flood reaches (5.3 cascading): those of the "
                "input layer and, 0.84.0, of the whole inventory (ALL_DAMS, ALL_DAMS_NID; a one-dam run has no "
                "other dam in its layer). An inventory dam with status Removed, Breached, Not Built or Submerged is "
                "named in hz_notes, not counted. Without an inventory hz_gaps and hz_dams say what was not checked, "
                "and a class below High gets hz_conf = review. HIGH: potentially lethal to occupants of a habitable structure; "
                "interstate or AADT > 2,000; >= 10 trains a day or an active passenger line; a High "
                "dam reached downstream. MEDIUM: a habitable structure inundated at any depth "
                "(economic loss); a US / State highway (5.2.1.2(b), any AADT), AADT 500-2,000 or sole access to an occupied location; any other "
                "railroad; a lifeline facility inundated; a Medium (or unclassified) dam reached. "
                "LOW: only uninhabited buildings, private or AADT < 500 local / county roads, or nothing of these is "
                "reached. A habitable structure in the charts' judgment zone is MEDIUM by rule (not "
                "potentially lethal). Borderline results take the higher class (5.3): an unknown "
                "velocity counts as potentially lethal (hz_border = yes when every "
                "governing finding is borderline or rests on an assumption).\n"
                "LETHALITY (default): the ACER TM 11 depth-velocity charts (ND Fig. 5.1 houses, 5.2 "
                "mobile homes) - they must be digitized and checked first; the chart file shipped is "
                "NOT, so this method stops with a message until then. Until then use the conservative "
                "'every inundated habitable structure' method. The 2 ft rule is allowed only for 1D "
                "models (5.2.1.1) and these floods are 2D. COMPARISON ONLY, not the ND authority: "
                "FEMA/Feinberg thresholds (DSS-WISE HCOM) and your own curve CSV (velocity_ms,depth_m).\n"
                "SAMPLING (as the runner): points - the cell under the point; polygons - the deepest cell "
                "whose centre is inside each part's exterior ring (the cell under the centroid when none "
                "is), with the largest velocity over the wet cells; lines - every half cell, the deepest. "
                "Multi-part features use their deepest part with the largest velocity over their wet parts / "
                "points (TM 11 practice: peak depth with peak velocity, even from different cells); DV (Feinberg) "
                "= that peak depth x peak wet velocity, never a DV raster. Rasters are m and m/s, converted to ft and "
                "ft/s. ANY DEPTH: from 0.03048 m (0.1 ft, the runner's WET_FT).\n"
                "HABITABLE: a tool-0 'habitable' yes/no field wins; otherwise every structure is "
                "habitable unless its occupancy texts name an uninhabited building (the editable "
                "word list: barn, shed, garage, silo, grain bin, outbuilding, well pad \u2026). Mobile "
                "homes (Fig. 5.2): 'mobile' / 'manufactured' / 'trailer' / NSI RES2. ROADS: a missing, "
                "zero or NaN AADT is unknown - the 'unknown AADT' class you choose (default Medium), "
                "listed in hz_gaps; interstate from I-94 / I 94 / IH-29 / 'Interstate' / TIGER 'I', or (0.58.0) a "
                "F_SYSTEM / FUNC_SYS 1 or ROUTE_SIGNING 2 field, or an NG9-1-1 SHIELD I with a route number in "
                "SHIELD_LBL (the interstate system as the Hazard plugin reads it: an NG9-1-1 'RAMP' or 'EXIT 63'). "
                "Same for a railroad without a train count.\n"
                "TRAFFIC COUNTS (0.58.0, as the Runner): an overtopped road with no AADT of its own (the "
                "pack's NG9-1-1 roads have none) first takes the count of the traffic line it runs along "
                "(HPMS, ND county roads: at least 30% of its overtopped length within 30 m, the same "
                "direction) or of an NDDOT count station within 30 m (core/aadt_join.py, the Runner's file). "
                "Read from AADT_LAYERS, else the HPMS_ND_<year>, NDDOT_traffic_counts and ND_county_roads "
                "GeoPackages next to the roads file, plus the ROADS_MORE files. A higher count on the same road "
                "wins over a lower one (another line it runs along, one named as the road, or a station on it: "
                "newest year, then the higher count); a station counts only on the overtopped part and on this "
                "road; an interstate (FUNC_SYS 1 too) is never matched, and an NG9-1-1 SHIELD I / EXIT road "
                "is never lowered by a count. A road that matches "
                "nothing keeps the 'unknown AADT' class. hz_aadt lists the counts taken (the impacted "
                "features' aadt_src says where each road's count came from); hz_aadt_review (and hz_conf "
                "= review) marks a dam whose class is LOWER than it would be without them.\n"
                "OUTPUT: hz_class, hz_basis (method), hz_border, hz_gaps, hz_chart (chart status and "
                "the first 12 characters of the chart file's SHA-256). Dams cleared by triage are LOW "
                "(hz_conf = triage). For audited dams, 'audit' says whether the 2D model agreed. "
                "Screening only: the official classification is the Department's.\n"
                "DAM RECORDS (optional, v0.9): with a Dams folder, every dam that already has a "
                "folder there (<Dams folder>/<dam ID>/, e.g. made by tool 7b or ND Dam Hazard) gets "
                "a 'screened' status in its dam.json (the suite's shared dam record): the triage "
                "result (clear / needs 2D / not run), hz_class, hz_border and hz_gaps, plus the dam's "
                "ID, name, NID ID, DWR number, height and existing class where the record has none. "
                "No folder is created; a value another tool wrote is never overwritten.\n"
                "INCREMENTAL (v0.11, off by default): with tool 7's no-breach baseline (BASELINE), "
                "structures, roads, railroads and lifelines count as inundated by the breach only where "
                "the INCREMENTAL depth (<dam>_<scenario>_incr_depth.tif = breach depth - no-breach "
                "baseline depth) meets the depth threshold; the velocity (and depth x velocity) still "
                "come from the breach run. hz_basis says 'incremental vs no-breach baseline (ambient X "
                "cfs)'; a dam without the baseline raster is classified from the breach flood and gets "
                "a data gap. A screening approximation of ND's flood-scenario comparison (the real "
                "design-flood routing is the Runner's / the engineer's); the 5.3 check of other dams "
                "reached uses the same incremental depth.")

    def initAlgorithm(self, config=None):
        P = self.addParameter
        pt, ln, pg = SRC_POINT, SRC_LINE, SRC_POLYGON
        F = lambda key, label, parent, default=None: P(QgsProcessingParameterField(
            key, label, defaultValue=default, parentLayerParameterName=parent, optional=True))
        P(QgsProcessingParameterFeatureSource("SIM", "Simulation results (tool 7)", [pt]))
        F("DAM_CLASS", "Dams: existing hazard class field (5.3 cascading; DWR hazard_cla also found)",
          "SIM", "haz_existing")
        P(QgsProcessingParameterFeatureSource("ALL_DAMS", "All dams with their hazard class, for the 5.3 check of "
                                              "downstream dams (the DWR dams)", [pt], optional=True))
        F("ALL_DAMS_CLS", "All dams: hazard class field", "ALL_DAMS", "hazard_class")
        F("ALL_DAMS_ID", "All dams: structure id field", "ALL_DAMS", "structure_id")
        P(QgsProcessingParameterFeatureSource("ALL_DAMS_NID", "All dams: the NID dams too (those the DWR layer does "
                                              "not have)", [pt], optional=True))
        P(QgsProcessingParameterFeatureSource("BLD", "Structures (points or polygons)", [pg, pt], optional=True))
        F("OCC", "Structures: occupancy class field", "BLD", "OCC_CLS")
        F("PRIM", "Structures: primary occupancy field (also finds manufactured homes)", "BLD", "PRIM_OCC")
        P(QgsProcessingParameterString("UNINHABITED", "Structures: occupancy words that mark an UNINHABITED "
                                       "building (everything else, blank or unknown is habitable)",
                                       defaultValue=", ".join(nh.UNINHABITED_KEYWORDS)))
        P(QgsProcessingParameterFeatureSource("ROADS", "Roads (lines)", [ln], optional=True))
        F("ROAD_AADT", "Roads: AADT field", "ROADS", "aadt")
        F("ROAD_CLASS", "Roads: class / route field (interstate: I-94, I 94, IH-29, Interstate, TIGER 'I')",
          "ROADS", "road_class")
        F("R_SOLE", "Roads: sole access to an occupied location field (yes/no)", "ROADS", "sole_access")
        P(QgsProcessingParameterEnum("UNKNOWN_AADT", "Class of an overtopped road with no AADT (a data gap)",
                                     list(nh.CLASSES), defaultValue=nh.CLASSES.index(nh.Settings().unknown_aadt)))
        P(QgsProcessingParameterFeatureSource("RAIL", "Railroads (lines)", [ln], optional=True))
        F("RAIL_TRAINS", "Railroads: trains per day field", "RAIL", "trains_day")
        F("RAIL_PAX", "Railroads: passenger field (FRA PASSNGR or yes/no)", "RAIL", "PASSNGR")
        P(QgsProcessingParameterString("PAXCODES", "Passenger codes counted as an active passenger line",
                                       defaultValue=", ".join(hz.PAX_CODES)))
        P(QgsProcessingParameterEnum("UNKNOWN_TRAINS", "Class of an overtopped railroad with no trains a "
                                     "day (a data gap; at least Medium)", list(nh.CLASSES),
                                     defaultValue=nh.CLASSES.index(nh.MEDIUM)))
        P(QgsProcessingParameterFeatureSource("LIFELINES", "Lifeline facilities: utilities, emergency response "
                                              "and care (points or polygons)", [pg, pt], optional=True))
        F("L_KIND", "Lifelines: kind of facility field", "LIFELINES", "kind")
        P(QgsProcessingParameterString(
            "ROADS_MORE", "More road GeoPackages, separated by ;; (county roads and any other individual file)",
            defaultValue="", optional=True))
        P(QgsProcessingParameterString(
            "LIFE_MORE", "More lifeline GeoPackages, separated by ;; (nursing, care, assisted living)",
            defaultValue="", optional=True))
        P(QgsProcessingParameterString(
            "BLD_MORE", "More structure GeoPackages, separated by ;; (address points, USA Structures)",
            defaultValue="", optional=True))
        # 0.58.0: traffic counts for roads without one (defaults: a saved run of an older version still runs)
        P(QgsProcessingParameterBoolean("AADT_JOIN", cm.AADT_JOIN_LABEL, defaultValue=True))
        P(QgsProcessingParameterString("AADT_LAYERS", cm.AADT_LAYERS_LABEL, defaultValue="", optional=True))
        P(QgsProcessingParameterFile("DAMS_FOLDER", "Dams folder: add a 'screened' status to dam.json of "
                                     "the dams that have a folder there (optional)",
                                     behavior=FILE_FOLDER, optional=True))
        P(QgsProcessingParameterEnum("CRIT", "Lethality at habitable structures (ND 5.2.1.1)", CRIT_LABELS,
                                     defaultValue=0))
        P(QgsProcessingParameterFile("CHART_FILE", "Digitized ACER TM 11 chart file (.json; empty = "
                                     "core/acer_tm11_charts.json)", extension="json", optional=True))
        P(QgsProcessingParameterFile("CURVE", "Depth-velocity curve CSV (comparison-only curve criterion)",
                                     extension="csv", optional=True))
        P(QgsProcessingParameterNumber("MIND_FT", "Structures, lifelines, dams: inundated from a depth of (ft; ND "
                                       "says 'any depth' - the starting value 0.1 ft is YOUR allowance for "
                                       "model noise)", NUM_DOUBLE, hz.DEFAULT_WET_FT,
                                       minValue=hz.MIN_WET_FT))
        P(QgsProcessingParameterNumber("RDEP_FT", "Roads/railroads: overtopped from a depth of (ft; ND 'any depth' - "
                                       "the starting value 0.1 ft is YOUR allowance for model noise)",
                                       NUM_DOUBLE, hz.DEFAULT_WET_FT, minValue=hz.MIN_WET_FT))
        P(cm.hide(QgsProcessingParameterNumber("MIND", "(before 0.11) inundated from a depth of (m)",
                                               NUM_DOUBLE, hz.DEFAULT_WET_M,
                                               minValue=hz.MIN_WET_M, optional=True)))
        P(cm.hide(QgsProcessingParameterNumber("RDEP", "(before 0.11) overtopped from a depth of (m)",
                                               NUM_DOUBLE, hz.DEFAULT_WET_M,
                                               minValue=hz.MIN_WET_M, optional=True)))
        P(QgsProcessingParameterNumber("RULE", "ND 1D rule: lethal depth at structures (ft; 1D models only)",
                                       NUM_DOUBLE, 2.0, minValue=0.1))
        # 0.18.6 (GUI check 2026-11-04): short label, the detail in the help (950 px wide)
        inc = QgsProcessingParameterBoolean("INCREMENTAL", "Count impacts from the INCREMENTAL depth",
                                            defaultValue=False)
        if hasattr(inc, "setHelp"):
            inc.setHelp("Count impacts from the INCREMENTAL depth: breach minus the tool-7 no-breach "
                        "baseline (a screening approximation of ND's flood-scenario comparison).")
        P(inc)
        P(QgsProcessingParameterFeatureSink("OUT", "Dams with hazard classification", SRC_POINT))
        P(QgsProcessingParameterFeatureSink("IMP", "Impacted features", SRC_POINT))

    @staticmethod
    def _grid(dtif, vtif, dvtif, itif=None):
        """Sampling grid: depth from `itif` (the incremental raster) when given, else `dtif`;
        velocity and depth x velocity always from the breach run."""
        d, gt = cm.read_tif(dtif)
        v, _ = cm.read_tif(vtif)
        dv = cm.read_tif(dvtif)[0] if dvtif else None
        if itif:
            inc, igt = cm.read_tif(itif)
            if inc.shape != d.shape or any(abs(a - b) > 1e-6 for a, b in zip(igt, gt)):
                raise QgsProcessingException(f"{itif}: not on the grid of {dtif}")
            # a nodata incremental cell is not dry: keep the breach depth there
            inc_ok = np.isfinite(inc) & (inc > gu.NODATA + 1)
            d = np.where(inc_ok, np.clip(inc, 0.0, None), d)
        try:
            g = hz.Grid(d, v, gt, gu.NODATA, dv)
        except AssertionError as e:
            raise QgsProcessingException(f"{dtif}: {e}")
        return g, QgsRectangle(*g.extent)

    @staticmethod
    def incr_path(f, get):
        """The incremental-depth raster of a tool-7 result: the incr_tif field, else derived from
        depth_tif (<base>_depth.tif -> <base>_incr_depth.tif).  None when neither exists."""
        p = get(f, "incr_tif")
        if p and os.path.exists(str(p)):
            return str(p)
        d = str(get(f, "depth_tif") or "")
        if d.endswith("_depth.tif"):
            p = d[:-len("_depth.tif")] + "_incr_depth.tif"
            if os.path.exists(p):
                return p
        return None

    def _inventory(self, params, context):
        """[(dam id as tool 1 writes it, NID id, (x, y) in EPSG:5070, hazard class, status)] of ALL_DAMS and the dams
        only ALL_DAMS_NID has."""
        out, by_nid, free, xy = [], {}, set(), np.empty((0, 2))
        for key, tag in (("ALL_DAMS", "DWR"), ("ALL_DAMS_NID", "NID")):
            src = self.parameterAsSource(params, key, context)
            if src is None:
                continue
            chosen = {} if tag == "NID" else {r: self.parameterAsString(params, key + "_" + n, context) or None
                                              for r, n in (("ID", "ID"), ("HZ", "CLS"))}
            fld, _notes = inv.resolve_fields(chosen, list(src.fields().names()),
                                             inv.DWR_ALIASES if tag == "DWR" else inv.NID_ALIASES, tag)
            fld = {**dict.fromkeys(inv.NID_DEFAULTS), **fld}
            ta = cm.to_albers(src)
            for i, f in enumerate(src.getFeatures()):
                g = f.geometry()
                if g is None or g.isEmpty():
                    continue
                g.transform(ta)
                p = cm.rep_point(g)
                if p is None:
                    continue
                a = inv.standardize(lambda n, _f=f: _f[n], fld, False, tag, i)
                nid_id = str((a["nidref"] if tag == "DWR" else a["id"]) or "").strip().upper()
                if tag == "NID":            # the DWR record of the same dam stands (tool 1): by NID ID, else by place
                    k = by_nid.get(nid_id)
                    if k is None and len(xy):
                        dist = np.hypot(xy[:, 0] - p[0], xy[:, 1] - p[1])
                        j = int(np.argmin(dist))
                        k = j if dist[j] <= SAME_DAM_M and j in free else None
                    if k is not None:
                        free.discard(k)
                        if not out[k][3]:
                            out[k] = out[k][:3] + (str(a["hz"] or ""),) + out[k][4:]
                        continue
                elif nid_id:
                    by_nid[nid_id] = len(out)
                out.append(("{}-{}".format(tag, a["id"]), nid_id, p, str(a["hz"] or ""), str(a["status"] or "")))
            if tag == "DWR":
                xy = np.array([o[2] for o in out], float).reshape(-1, 2)
                free = {i for i, o in enumerate(out) if not o[1]}
        return out

    def processAlgorithm(self, params, context, feedback):
        sim = self.parameterAsSource(params, "SIM", context)
        bld = self.parameterAsSource(params, "BLD", context)
        roads = self.parameterAsSource(params, "ROADS", context)
        rail = self.parameterAsSource(params, "RAIL", context)
        life = self.parameterAsSource(params, "LIFELINES", context)
        S = lambda k: self.parameterAsString(params, k, context) or None
        uninhabited = hz.words(S("UNINHABITED")) or nh.UNINHABITED_KEYWORDS
        paxcodes = hz.words(S("PAXCODES")) or hz.PAX_CODES
        crit = hz.METHODS[self.parameterAsEnum(params, "CRIT", context)]
        unknown_aadt = nh.CLASSES[self.parameterAsEnum(params, "UNKNOWN_AADT", context)]
        unknown_trains = nh.CLASSES[self.parameterAsEnum(params, "UNKNOWN_TRAINS", context)]
        curve_p = S("CURVE")
        if crit == hz.COMPARISON_CURVE and not curve_p:
            raise QgsProcessingException("The curve criterion needs a curve CSV")
        curve = hz.load_curve(curve_p) if curve_p and crit == hz.COMPARISON_CURVE else None
        charts = None
        if crit == nh.LETHALITY_CHARTS:
            try:
                charts = hz.load_ready_charts(S("CHART_FILE"))
            except nh.ChartsNotDigitized as e:
                raise QgsProcessingException(str(e))
            except (OSError, ValueError) as e:
                raise QgsProcessingException("Could not read the chart file {}: {}".format(
                    S("CHART_FILE") or nh.CHART_FILE, e))
            feedback.pushInfo("ACER TM 11 charts: {} (status {}, digitized by {}, checked by {}, "
                              "SHA-256 {})".format(charts.path, charts.status, charts.digitized_by or "-",
                                                   charts.checked_by or "-", charts.sha256[:12]))
        mind, mind_ft, _s1 = cm.feet_or_legacy(self, params, context, "MIND_FT", "MIND", hz.DEFAULT_WET_FT)
        rdep, rdep_ft, _s2 = cm.feet_or_legacy(self, params, context, "RDEP_FT", "RDEP", hz.DEFAULT_WET_FT)
        feedback.pushInfo("Inundated from {:.2f} ft ({:.4f} m) at structures / lifelines / dams, {:.2f} ft "
                          "({:.4f} m) on roads and railroads".format(mind_ft, mind, rdep_ft, rdep))
        if min(mind, rdep) < hz.MIN_WET_M:
            raise QgsProcessingException("The wet depths must be at least {} m (0.01 ft): a dry cell reads 0"
                                         .format(hz.MIN_WET_M))
        wet_m = min(mind, rdep)          # nd_hazard's wet_ft; both thresholds are applied here too
        wet_ft = wet_m / hz.M_PER_FT
        rule_ft = self.parameterAsDouble(params, "RULE", context)
        incremental = self.parameterAsBool(params, "INCREMENTAL", context)
        basis = hz.METHOD_LABELS[crit]
        feedback.pushInfo("Basis: {}; lethality: {}".format(nh.POLICY, basis))
        if incremental:
            feedback.pushInfo("Incremental: impacts counted where the breach adds depth over tool 7's no-breach "
                              "baseline (screening approximation of ND's flood-scenario comparison).")
        if crit == nh.LETHALITY_1D:
            feedback.reportError("Warning: " + hz.ONE_D_WARNING)
        if crit in hz.COMPARISON:
            feedback.reportError("Lethality: {}. ND 5.2.1.1 uses the ACER TM 11 charts; use these "
                                 "classes for comparison only.".format(basis))

        # fields: the layer's own spelling of the named field when it has it (0.18.0: matched
        # ignoring case, so a layer with AADT is found by the default 'aadt'); tool-0 standard
        # fields otherwise. Ported from nd_dam_screening's pick(); named pfield so the imported
        # more_layers.pick (the extra-layer logic below) stays in scope.
        def pfield(src, f):
            if not f or src is None:
                return None
            nm = src.fields().names()
            if f in nm:
                return f
            low = {n.lower(): n for n in nm}
            hit = low.get(str(f).lower())
            if hit:
                feedback.pushInfo("Field '{}' found as '{}' (case ignored).".format(f, hit))
            return hit
        has = lambda src, f: bool(pfield(src, f))
        occ = pfield(bld, S("OCC"))
        prim = pfield(bld, S("PRIM"))
        f_hab = "habitable" if has(bld, "habitable") else None
        f_mob = "mobile" if has(bld, "mobile") else None
        if bld is not None and occ is None and prim is None and f_hab is None:
            feedback.pushInfo("Structures: no occupancy or habitable field - every structure is habitable "
                              "(5.2.1.1, 5.3).")
        f_aadt = pfield(roads, S("ROAD_AADT"))
        f_rcls = pfield(roads, S("ROAD_CLASS"))
        f_sole = pfield(roads, S("R_SOLE"))
        primary_roads_no_aadt = roads is not None and f_aadt is None
        f_trn = pfield(rail, S("RAIL_TRAINS"))
        f_pax = pfield(rail, S("RAIL_PAX")) or pfield(rail, "passenger")
        f_kind = pfield(life, S("L_KIND"))
        f_dcls = pfield(sim, S("DAM_CLASS")) or pfield(sim, "hazard_cla")

        names = sim.fields().names()
        get = lambda f, k, c=None: cm.fval(f, names, k, c)
        dams_folder = S("DAMS_FOLDER")
        version = dri.plugin_version()
        n_records = 0
        fields, put = cm.extend_fields(sim.fields(), NEW)
        sink, dest = self.parameterAsSink(params, "OUT", context, fields, sim.wkbType(), sim.sourceCrs())
        ifields = QgsFields()
        for n, t in (("dam_id", FT_STRING), ("kind", FT_STRING), ("depth_m", FT_DOUBLE),
                     ("vel_ms", FT_DOUBLE), ("dv_m2s", FT_DOUBLE), ("lethal", FT_STRING),
                     ("level", FT_STRING), ("aadt_src", FT_STRING)):     # aadt_src: 0.58.0, roads
            ifields.append(QgsField(n, t))
        isink, idest = self.parameterAsSink(params, "IMP", context, ifields, WKB_POINT, cm.albers())
        tf = lambda src: (cm.to_albers(src), cm.from_albers(src)) if src is not None else (None, None)
        tb, fb = tf(bld)
        tr, fr = tf(roads)
        tl, fl = tf(rail)
        tt, ft_ = tf(life)

        def _names(src):
            try:
                return list(src.fields().names())
            except Exception:
                return []

        def _open(text, label):
            layers, bad = [], []
            try:
                from ..core.more_layers import open_uris
                layers, bad = open_uris(text)
            except Exception as e:
                feedback.reportError("Extra {} files were not opened: {}".format(label, e))
            for lyr in layers:
                feedback.pushInfo("Extra {}: {} ({})".format(label, layer_name(lyr), lyr.source()))
            for uri in bad:
                feedback.reportError("Could not open extra {} file: {}".format(label, uri))
            return layers

        def _road_cols(src):
            nms = _names(src)
            return (pick(nms, S("ROAD_AADT") or "", "aadt", "AADT"),
                    pick(nms, S("ROAD_CLASS") or "", "road_class", "RoadClass",
                          "FUNCTIONAL_CLASS", "functional_class"),
                    pick(nms, S("R_SOLE") or "", "sole_access"))

        def _bld_cols(src):
            nms = _names(src)
            hab = next((n for n in nms if str(n).lower() == "habitable"), None)
            mob = next((n for n in nms if str(n).lower() == "mobile"), None)
            return (pick(nms, S("OCC") or "", "OCC_CLS", "occtype", "occ_cls"),
                    pick(nms, S("PRIM") or "", "PRIM_OCC", "prim_occ"), hab, mob)

        def _life_col(src):
            return pick(_names(src), S("L_KIND") or "", "kind", "FACNAME", "facname", "NAME", "name")

        extra_roads = [(ly, *tf(ly), *_road_cols(ly), layer_name(ly) + ":")
                       for ly in _open(S("ROADS_MORE"), "roads")]
        extra_life = [(ly, *tf(ly), _life_col(ly), layer_name(ly) + ":")
                      for ly in _open(S("LIFE_MORE"), "lifelines")]
        extra_bld = [(ly, *tf(ly), *_bld_cols(ly), layer_name(ly) + ":")
                     for ly in _open(S("BLD_MORE"), "structures")]
        # 0.58.0: traffic counts for the roads without one (core/road_aadt.py, the Runner's aadt_join)
        join = None
        if self.parameterAsBool(params, "AADT_JOIN", context) and (roads is not None or extra_roads):
            apaths = RA.sources(S("AADT_LAYERS"), cm.layer_path(params, "ROADS"), S("ROADS_MORE"))
            if apaths:
                join = cm.aadt_join(apaths)
                feedback.pushInfo("Traffic counts for roads without AADT (the traffic line a road runs along, "
                                  "else a count station within {:.0f} m): {}".format(
                                      join.max_m, ", ".join(os.path.basename(p) for p in apaths)))
            else:
                feedback.pushInfo("Traffic counts: no AADT layer given (AADT_LAYERS) or found next to the roads "
                                  "file; roads without AADT keep the 'unknown AADT' class.")
        if primary_roads_no_aadt and not any(cols[3] for cols in extra_roads) and not join:
            feedback.reportError("Roads: no AADT field - every overtopped road is a data gap classified "
                                 "{} by assumption.".format(unknown_aadt))
        elif primary_roads_no_aadt and not join:
            feedback.pushInfo("The primary roads layer has no AADT. AADT is read from the extra road "
                              "files. An overtopped road from the primary layer is still a data gap "
                              "classified {}.".format(unknown_aadt))
        elif primary_roads_no_aadt:
            feedback.pushInfo("The primary roads layer has no AADT: an overtopped road takes the count it "
                              "matches in the traffic layers; one that matches none is a data gap classified "
                              "{} by assumption.".format(unknown_aadt))
        n_aadt_review, said = 0, set()
        total = sim.featureCount() or 1
        tally, n_gaps, n_border = {}, 0, 0
        chart_txt = hz.chart_text(charts)

        # all dams of the input layer, for 5.3 cascading (points in EPSG:5070)
        t_sim = cm.to_albers(sim)
        others = []
        for f in sim.getFeatures():
            g = f.geometry()
            if g is None or g.isEmpty():
                continue
            g.transform(t_sim)
            p = cm.rep_point(g)
            if p is not None:
                others.append((str(get(f, "dam_id") or f.id()), p,
                               str(get(f, f_dcls) or "") if f_dcls else ""))
        # 0.84.0: and the inventory's (a one-dam run, or the edge of a county run, has the others only there)
        inventory, known = self._inventory(params, context), set()
        for f in sim.getFeatures():
            known |= {str(get(f, k) or "").strip().upper() for k in ("dam_id", "nid_id")} - {""}
        n_layer = len(others)
        others = [o + ("",) for o in others] + [(oid, p, ocls, st or "-") for oid, nid_id, p, ocls, st in inventory
                                                if oid.upper() not in known and nid_id not in known]
        oxy = np.array([o[1] for o in others], float).reshape(-1, 2)
        if inventory:
            feedback.pushInfo("Downstream dams (ND 5.3): checked against the {:,} dams of the inventory.".format(
                len(inventory)))
        else:
            feedback.pushWarning("Downstream dams (ND 5.3): no dam inventory given (ALL_DAMS, ALL_DAMS_NID): only the "
                                 "dams of this layer are known, and dams outside it are not checked.")

        for i, f in enumerate(sim.getFeatures()):
            if feedback.isCanceled(): break
            feedback.setProgress(100 * i / total)
            dam_id = str(get(f, "dam_id") or f.id())
            a = cm.blank_attrs(fields, f)
            res = {k: None for k, _ in NEW}
            res.update({"hz_criterion": crit, "hz_basis": basis, "hz_chart": chart_txt})
            status = str(get(f, "sim_status") or get(f, "status") or "")
            dtif, vtif = get(f, "depth_tif"), get(f, "vel_tif")
            flag_e, flag_why = cm.flagged(f, names)
            if flag_e:
                # 0.17.26: a flagged structure (damsuite/structure_flags.py, e.g. a road fill over
                # backwater): no breach hazard is computed; the class of record stands
                res.update({"hz_class": flag_e.get("hazard"), "hz_conf": "flagged",
                            "hz_reason": flag_why,
                            "n_bldg_wet": 0, "n_bldg_lethal": 0, "n_road_wet": 0, "n_rail_wet": 0,
                            "hz_border": "no", "hz_gaps": "",
                            "hz_notes": "{}: breach analysis not applicable; hazard {} from the {}, "
                                        "not computed (docs/Flagged_structures.md)".format(
                                            SF.label(flag_e), flag_e.get("hazard"), flag_e.get("hazard_source"))})
            elif status == "excluded" or cm.excluded(f, names)[0]:
                # 0.13: the Review tab excluded this dam: no class, the reason recorded
                res.update({"hz_class": "", "hz_conf": "excluded",
                            "hz_reason": cm.excluded(f, names)[1] or "excluded by review",
                            "n_bldg_wet": 0, "n_bldg_lethal": 0, "n_road_wet": 0, "n_rail_wet": 0,
                            "hz_border": "no", "hz_gaps": "",
                            "hz_notes": "excluded by the reviewer (Review tab); not classified"})
            elif status == "noflood":
                # tool 16: a pond / dugout with no water above the natural ground. Nothing leaves the
                # pond, so nothing downstream is reached: Low, by the same reasoning as a triage clear
                res.update({"hz_class": "Low", "hz_conf": "no flood",
                            "hz_reason": "no breach flood: " + str(get(f, "no_flood_why") or
                                                                    "no water above the natural ground"),
                            "n_bldg_wet": 0, "n_bldg_lethal": 0, "n_road_wet": 0, "n_rail_wet": 0,
                            "hz_border": "no", "hz_gaps": "",
                            "hz_notes": "pond / dugout: a breach releases only water above the natural "
                                        "ground and there is none (screening, from the LiDAR)"})
            elif status == "triage":
                res.update({"hz_class": "Low", "hz_conf": "triage",
                            "hz_reason": "triage: " + str(get(f, "tri_reason") or "nothing inside the envelope"),
                            "n_bldg_wet": 0, "n_bldg_lethal": 0, "n_road_wet": 0, "n_rail_wet": 0,
                            "hz_border": "no", "hz_gaps": ""})
                if get(f, "tri_aadt"):          # 0.58.0: the clear rests on matched traffic counts
                    res["hz_aadt_review"] = str(get(f, "tri_aadt"))
                    n_aadt_review += 1
            elif status not in ("ok", "cached") or not dtif or not vtif:
                res.update({"hz_class": "NoData", "hz_conf": "none",
                            "hz_notes": "no simulation result: " + str(get(f, "sim_notes") or get(f, "notes") or "")})
            else:
                notes, extra_gaps = [], []
                itif = None
                if incremental:
                    itif = self.incr_path(f, get)
                    if itif:
                        cfs = get(f, "base_cfs", float)
                        res["hz_basis"] = basis + "; incremental vs no-breach baseline (ambient {} cfs)".format(
                            f"{cfs:g}" if cfs is not None else "unknown")
                        notes.append("incremental depth (breach minus no-breach baseline) used for the impacts; "
                                     "screening approximation of ND's flood-scenario comparison")
                    else:
                        extra_gaps.append("no no-breach baseline raster for this dam (tool 7 BASELINE off or "
                                          "incr_depth.tif missing): classified from the breach flood")
                grid, ext = self._grid(dtif, vtif, get(f, "dv_tif"), itif)
                s_in, r_in, t_in, l_in, d_in = [], [], [], [], []
                where = {}                           # (kind, id) -> ((x, y), sample, label)

                def feats(src, fback):
                    return src.getFeatures(QgsFeatureRequest().setFilterRect(fback.transformBoundingBox(ext)))

                if bld is not None:
                    for b in feats(bld, fb):
                        kind, parts = cm.albers_parts(b, tb)
                        s = grid.sample(kind, parts, wet_ft, structure=True) if parts else None
                        if s and s.get("nodata_flag") == "nodata_dry_review":
                            extra_gaps.append(
                                "structure on a NoData cell scored dry (centre_nodata_dry; "
                                "nodata_dry_review) - verify")
                        if not s or s["depth_m"] < mind:
                            continue
                        hab = hz.is_habitable(b[occ] if occ else None, b[prim] if prim else None,
                                              flag=b[f_hab] if f_hab else None, uninhabited=uninhabited)
                        mob = hz.is_mobile(b[f_mob] if f_mob else None, b[prim] if prim else None,
                                           b[occ] if occ else None)
                        sid = str(b.id())
                        s_in.append(dict(s, id=sid, mobile=mob, habitable=hab))
                        where[("structure", sid)] = ((s["x"], s["y"]), s, ("mobile home" if mob else "structure")
                                                     if hab else "uninhabited building")
                for src, tfm, fback, occ_f, prim_f, hab_f, mob_f, prefix in extra_bld:
                    for b in feats(src, fback):
                        kind, parts = cm.albers_parts(b, tfm)
                        s = grid.sample(kind, parts, wet_ft, structure=True) if parts else None
                        if s and s.get("nodata_flag") == "nodata_dry_review":
                            extra_gaps.append(
                                "structure on a NoData cell scored dry (centre_nodata_dry; "
                                "nodata_dry_review) - verify")
                        if not s or s["depth_m"] < mind:
                            continue
                        hab = hz.is_habitable(b[occ_f] if occ_f else None, b[prim_f] if prim_f else None,
                                              flag=b[hab_f] if hab_f else None, uninhabited=uninhabited)
                        mob = hz.is_mobile(b[mob_f] if mob_f else None, b[prim_f] if prim_f else None,
                                           b[occ_f] if occ_f else None)
                        sid = prefix + str(b.id())
                        s_in.append(dict(s, id=sid, mobile=mob, habitable=hab))
                        where[("structure", sid)] = ((s["x"], s["y"]), s, ("mobile home" if mob else "structure")
                                                     if hab else "uninhabited building")

                road_parts = {}                      # 0.58.0: overtopped roads without AADT -> line parts

                def lines(src, tfm, fback, kind, out, attrs, prefix=""):
                    for r in feats(src, fback):
                        k, parts = cm.albers_parts(r, tfm)
                        s = grid.sample("line" if k == "line" else k, parts, wet_ft) if parts else None
                        if s and s["depth_m"] >= rdep:
                            rid = prefix + str(r.id())
                            rec = {"id": rid, "depth_m": s["depth_m"], "x": s["x"], "y": s["y"]}
                            rec.update(attrs(r))
                            out.append(rec)
                            where[(kind, rid)] = ((s["x"], s["y"]), s, kind)
                            if kind == "road" and k == "line" and nh.aadt_value(rec.get("aadt")) is None:
                                road_parts[rid] = parts

                def _rname(r):
                    # 0.17.38: the road's name (and an ND NG9-1-1 SHIELD code), so a US / State
                    # highway named only there ('HIGHWAY 23', 'US 2', SHIELD USHY / STHY) counts
                    # at least Medium (5.2.1.2(b)), as in the Runner
                    try:
                        low = {n.lower(): n for n in r.fields().names()}
                    except Exception:                       # noqa  (never fails the tool)
                        return ""
                    got = ""
                    for n in ("name", "fullname", "full_name", "road_name", "rte_name", "route_name"):
                        v = r[low[n]] if n in low else None
                        if v is not None and str(v) not in ("", "NULL"):
                            got = str(v)
                            break
                    sh = r[low["shield"]] if "shield" in low else None
                    if sh is not None and str(sh).strip().upper() in ("USHY", "STHY"):
                        got = (got + " " + str(sh).strip()).strip()
                    return got

                # isys (0.58.0): a piece of the interstate system its name does not show (FUNC_SYS 1: 'RAMP',
                # 'EXIT 63'), rated Interstate as the Hazard plugin does; ishield: an NG9-1-1 SHIELD I / EXIT
                # road outside it, which a matched count never lowers
                if roads is not None:
                    lines(roads, tr, fr, "road", r_in, lambda r: {
                        "name": _rname(r),
                        "aadt": r[f_aadt] if f_aadt else None,
                        "road_class": str(r[f_rcls]) if f_rcls and r[f_rcls] is not None else "",
                        "sole_access": nh.yes_no(r[f_sole]) is True if f_sole else False,
                        "isys": cm.interstate_system(r), "ishield": cm.interstate_shield(r)})
                for src, tfm, fback, fa, frc, fs, prefix in extra_roads:
                    lines(src, tfm, fback, "road", r_in, lambda r, fa=fa, frc=frc, fs=fs: {
                        "name": _rname(r),
                        "aadt": r[fa] if fa else None,
                        "road_class": str(r[frc]) if frc and r[frc] is not None else "",
                        "sole_access": nh.yes_no(r[fs]) is True if fs else False,
                        "isys": cm.interstate_system(r), "ishield": cm.interstate_shield(r)}, prefix)
                if rail is not None:
                    lines(rail, tl, fl, "railroad", t_in, lambda r: {
                        "trains_per_day": r[f_trn] if f_trn else None,
                        "passenger": hz.rail_passenger(r[f_pax], paxcodes) if f_pax else False})
                if life is not None:
                    for L in feats(life, ft_):
                        kind, parts = cm.albers_parts(L, tt)
                        s = grid.sample(kind, parts, wet_ft) if parts else None
                        if s and s["depth_m"] >= mind:
                            lid = str(L.id())
                            l_in.append({"id": lid, "depth_m": s["depth_m"], "x": s["x"], "y": s["y"],
                                         "kind": str(L[f_kind] or "") if f_kind else ""})
                            where[("lifeline", lid)] = ((s["x"], s["y"]), s, "lifeline")
                for src, tfm, fback, kind_f, prefix in extra_life:
                    for L in feats(src, fback):
                        kind, parts = cm.albers_parts(L, tfm)
                        s = grid.sample(kind, parts, wet_ft) if parts else None
                        if s and s["depth_m"] >= mind:
                            lid = prefix + str(L.id())
                            l_in.append({"id": lid, "depth_m": s["depth_m"], "x": s["x"], "y": s["y"],
                                         "kind": str(L[kind_f] or "") if kind_f else ""})
                            where[("lifeline", lid)] = ((s["x"], s["y"]), s, "lifeline")
                gone = []
                if len(oxy):
                    x0, y0, x1, y1 = grid.extent
                    own = f.geometry()
                    own.transform(t_sim)
                    own = cm.rep_point(own)
                    inside = np.nonzero((oxy[:, 0] >= x0) & (oxy[:, 0] < x1) & (oxy[:, 1] > y0) &
                                        (oxy[:, 1] <= y1))[0]
                    for k in inside:
                        oid, (x, y), ocls, st = others[k]
                        if oid == dam_id or st and own is not None and np.hypot(x - own[0], y - own[1]) <= OWN_DAM_M:
                            continue
                        dd, vv = grid.point(x, y)
                        if dd is not None and dd >= mind:
                            if st.strip().lower() in NOT_STANDING:
                                gone.append("{} ({})".format(oid, st))
                                continue
                            d_in.append(hz.nd_downstream_dam(oid, ocls, dd))
                            where[("dam", oid)] = ((x, y), {"depth_m": dd, "vel_ms": vv, "dv_m2s": None},
                                                   "dam")

                # 0.58.0: an overtopped road without AADT takes the count of the traffic line it runs along
                # (or the count station on it) where the water crosses it; an interstate is High anyway
                st8 = nh.Settings(unknown_aadt=unknown_aadt)
                lvl = lambda r, aadt: nh.road_class(hz.nd_road(
                    r["id"], r["depth_m"], aadt, r.get("road_class", ""),
                    sole_access=r.get("sole_access", False), name=r.get("name", ""),
                    interstate_system=r.get("isys", False)), st8)[0]
                interstate = lambda r: r.get("isys") or hz.is_interstate(r.get("road_class", ""), r.get("name", ""))
                joined, kept, tried = {}, {}, 0
                if join and road_parts:
                    wet = RA.wet_test(grid.depth, grid.x0, grid.y_top, grid.cell, rdep)
                    for r in r_in:
                        if r["id"] not in road_parts or interstate(r):
                            continue
                        tried += 1
                        # where the water crosses it (else next to the point found overtopped), by its name
                        m = join.match(road_parts[r["id"]], is_wet=wet, name=r.get("name", ""), at=(r["x"], r["y"]))
                        if m and r.get("ishield") and nh.RANK[lvl(r, m["aadt"])] < nh.RANK[lvl(r, None)]:
                            kept[r["id"]] = m           # SHIELD I / EXIT: not lowered by a count
                        elif m:
                            joined[r["id"]] = m
                    for e in join.errors:
                        if e not in said:
                            said.add(e)
                            feedback.reportError("Traffic counts: {} was not read (left out)".format(e))
                r_cls = [dict(r, aadt=joined[r["id"]]["aadt"], aadt_src=joined[r["id"]]["text"])
                         if r["id"] in joined else r for r in r_in]
                r_name = {r["id"]: str(r.get("name") or "").strip() for r in r_in if r["id"] in joined or r["id"] in kept}

                def rlabel(rid):
                    """'road 12 (87TH ST NW)': the impacted feature's id and, when it has one, its name."""
                    return "road {}{}".format(rid, " ({})".format(r_name[rid]) if r_name.get(rid) else "")
                for rid, m in kept.items():
                    feedback.pushInfo("dam {}: {}: interstate shield (SHIELD I / EXIT): the matched {} would "
                                      "lower it; not used".format(dam_id, rlabel(rid), m["text"]))

                def classify(roads_in):
                    return hz.classify_nd(s_in, roads_in, t_in, method=crit, wet_m=wet_m, rule_depth_ft=rule_ft,
                                          unknown_aadt=unknown_aadt, charts=charts, curve=curve,
                                          lifelines=l_in, downstream_dams=d_in, unknown_trains=unknown_trains)
                try:
                    c = classify(r_cls)
                    c0 = classify(r_in) if joined else c        # the class without the matched counts
                except nh.ChartsNotDigitized as e:
                    raise QgsProcessingException(str(e))
                aadt_review = ""
                if joined:
                    for fnd in c.findings:
                        if fnd.kind == "road" and fnd.id in joined:
                            fnd.reason += " [count from {}]".format(RA.source_label(joined[fnd.id]["source"]))
                    for rid, m in joined.items():
                        feedback.pushInfo("dam {}: {}: {}".format(dam_id, rlabel(rid), m["text"]))
                    if nh.RANK[c.hazard_class] < nh.RANK[c0.hazard_class]:
                        # one entry per road: an NG9-1-1 street cut into segments that took one count is listed once
                        items = [(r_name.get(r["id"]), r["id"], "{} ({} instead of {})".format(
                                     joined[r["id"]]["text"], lvl(r, r["aadt"]), lvl(r, None)))
                                 for r in r_cls if r["id"] in joined
                                 and nh.RANK[lvl(r, r["aadt"])] < nh.RANK[lvl(r, None)]]
                        aadt_review = RA.review_text("Class", c.hazard_class,
                                                     "it would be " + c0.hazard_class, items)
                        n_aadt_review += 1
                        feedback.pushWarning("dam {}: {}".format(dam_id, aadt_review))
                if RD.folder():                     # known-class benchmark fixtures (off by default)
                    try:
                        RD.write(dam_id, {"method": crit, "wet_m": wet_m, "rule_depth_ft": rule_ft,
                                          "unknown_aadt": unknown_aadt, "unknown_trains": unknown_trains,
                                          "struct_min_m": mind, "road_min_m": rdep,
                                          "incremental": bool(itif)},
                                 s_in, r_cls, t_in, l_in, d_in,
                                 result={"hz_class": c.hazard_class, "governing": hz.governing_summary(c),
                                         "counts": dict(c.counts), "data_gaps": list(c.data_gaps),
                                         "borderline_raised": bool(c.borderline_raised)},
                                 extra={"sim": {k: get(f, k) for k in ("sim_engine", "edge_flag", "store_af",
                                                                       "height_m", "peak_cms")}})
                    except Exception as e:              # a fixture must never stop the classification
                        feedback.pushWarning("dam {}: receptor dump not written: {}".format(dam_id, e))
                by_id = {r["id"]: r for r in r_cls}

                def aadt_src(rid):
                    """Where the road's count came from (the impacted features' aadt_src)."""
                    r = by_id.get(rid) or {}
                    if rid in joined:
                        return joined[rid]["text"]
                    if nh.aadt_value(r.get("aadt")) is not None:
                        return "own AADT field"
                    if r.get("isys") and not hz.is_interstate(r.get("road_class", ""), r.get("name", "")):
                        return ("no AADT; interstate system (F_SYSTEM / FUNC_SYS 1, ROUTE_SIGNING 2 or SHIELD I + route "
                                "number; High whatever its count)")
                    if interstate(r):
                        return "no AADT; interstate (High whatever its count)"
                    if rid in kept:
                        return ("no AADT; interstate shield (SHIELD I / EXIT), so not lowered by the matched "
                                + kept[rid]["text"])
                    if join:
                        return "no AADT; no traffic count matched within {:.0f} m".format(join.max_m)
                    return "no AADT; no traffic layer"

                for fnd in c.findings:
                    w = where.get((fnd.kind, fnd.id))
                    if w is None:
                        continue
                    lethal = "n/a"
                    if fnd.kind == "structure" and w[2] != "uninhabited building":
                        lethal = ("YES (judgment zone, 5.3; old option)" if fnd.zone == nh.ZONE_JUDGMENT else
                                  "YES (borderline, 5.3)" if fnd.borderline else "YES") \
                            if fnd.level == nh.HIGH else \
                            ("no (judgment zone, MEDIUM by rule)" if fnd.zone == nh.ZONE_JUDGMENT
                             else "no")
                    it = QgsFeature(ifields)
                    it.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(w[0][0], w[0][1])))
                    it.setAttributes([dam_id, w[2], w[1]["depth_m"], w[1].get("vel_ms"), w[1].get("dv_m2s"),
                                      lethal, fnd.level, aadt_src(fnd.id) if fnd.kind == "road" else None])
                    isink.addFeature(it)

                cls = c.hazard_class
                n_other = n_layer - 1
                if inventory:
                    known_dams = "inventory: {:,} dams".format(len(inventory))
                else:
                    known_dams = "not checked: no dam inventory given" + (
                        "; only the {} other dam(s) of this layer were".format(n_other) if n_other > 0 else "")
                    extra_gaps.append("downstream dams (5.3) " + known_dams)
                if gone:
                    notes.append("reached but not counted as downstream dams (5.3), by their inventory status: "
                                 + ", ".join(gone))
                if bld is None and not extra_bld:
                    notes.append("no structure layer supplied - structures not assessed")
                if crit == nh.LETHALITY_1D:
                    notes.append("1D rule on a 2D result (5.2.1.1 allows it only for 1D models)")
                conf = "medium"
                if str(get(f, "edge_flag")) == "YES":
                    conf = "review"; notes.append("flood reached terrain edge; impacts may be missed")
                if not inventory and cls != nh.HIGH:
                    conf = "review"
                    notes.append("downstream dams (5.3) " + known_dams)
                if aadt_review:
                    conf = "review"
                    notes.append("class {} rests on matched traffic counts (without them {}; hz_aadt_review)".format(
                        c.hazard_class, c0.hazard_class))
                eng = str(get(f, "sim_engine") or get(f, "solver") or "")
                if "acc" in eng and cls != "Low":
                    notes.append("ACC velocities near the breach may be unreliable")
                if crit == hz.COMPARISON_FEINBERG and "upper bound" in str(get(f, "dv_kind") or ""):
                    notes.append("depth x velocity is an upper bound (ACC engine)")
                if c.borderline_raised:
                    notes.append("borderline: the higher class was assigned (ND 5.3)")
                if c.counts["downstream_dams"]:
                    notes.append("{} other dam(s) reached by the flood (5.3 cascading)".format(
                        c.counts["downstream_dams"]))
                notes += [n for n in c.notes if "Engineer" in n]
                res.update({"hz_class": cls, "hz_conf": conf, "hz_reason": hz.governing_summary(c),
                            "n_bldg_wet": c.counts["habitable_wet"],
                            "n_bldg_lethal": int(c.counts["habitable_lethal"]),
                            "n_road_wet": c.counts["roads_overtopped"],
                            "n_rail_wet": c.counts["railroads_overtopped"],
                            "hz_notes": hz.limit_text(notes),
                            "hz_border": "yes" if c.borderline_raised else "no",
                            "hz_gaps": hz.limit_text(list(c.data_gaps) + extra_gaps),
                            "hz_aadt": hz.limit_text(["{} of {} overtopped road(s) without AADT matched".format(
                                len(joined), tried)] + RA.grouped([(r_name.get(k), k, m["text"])
                                                                   for k, m in joined.items()])[0])
                            if tried else None,
                            "hz_aadt_review": aadt_review or None, "hz_dams": known_dams})
                n_gaps += bool(c.data_gaps or extra_gaps)
                n_border += bool(c.borderline_raised)
                for gap in (list(c.data_gaps) + extra_gaps)[:20]:
                    feedback.pushInfo(f"dam {dam_id}: data gap: {gap}")
                if str(get(f, "tri_audit") or "") == "yes":
                    res["audit"] = "agree" if cls == "Low" else "mismatch"
            if res["hz_class"] is not None:
                res["hz_vs_existing"] = hz.compare_existing(res["hz_class"], get(f, f_dcls) if f_dcls else None)
                tally[res["hz_class"]] = tally.get(res["hz_class"], 0) + 1
            for k, _ in NEW:
                put(a, k, res[k])
            out = QgsFeature(fields); out.setGeometry(f.geometry()); out.setAttributes(a)
            sink.addFeature(out)
            if dams_folder:
                dfold = os.path.join(dams_folder, ho.safe_name(dam_id))
                if os.path.isdir(dfold):
                    attrs = {n: get(f, n) for n in names}
                    attrs.update({k: res[k] for k in ("hz_class", "hz_border", "hz_gaps", "hz_aadt_review")})
                    if status == "noflood":      # recorded as a triage clear with its reason
                        attrs["tri_result"] = "clear"
                        attrs["tri_reason"] = res["hz_reason"]
                    try:
                        jpath, jlog = dri.write(dfold, dri.tool8_values(attrs, f_dcls),
                                                dri.screening_result(attrs, "tool 8"), version,
                                                create=False)
                        n_records += bool(jpath)
                        for line in jlog:
                            feedback.pushInfo("dam {}: {}".format(dam_id, line))
                    except Exception as e:      # a record must never stop the classification
                        feedback.reportError("dam {}: dam.json not written: {}".format(dam_id, e))
                    try:                        # 0.11: the model-chain manifest for this dam
                        from ..core import manifest as mf
                        rasters = {"depth": get(f, "depth_tif"), "velocity": get(f, "vel_tif"),
                                   "dv": get(f, "dv_tif"), "arrival": get(f, "arrive_tif"),
                                   "increment": get(f, "incr_tif")}
                        mp = mf.dam_manifest(dfold, dam_id, rasters, res, params, version)
                        if mp:
                            feedback.pushInfo("dam {}: screening manifest {}".format(dam_id, mp))
                    except Exception as e:      # noqa
                        feedback.reportError("dam {}: screening manifest not written: {}".format(dam_id, e))
        if dams_folder:
            feedback.pushInfo("dam records (dam.json) updated: {} (dams with a folder in {})".format(
                n_records, dams_folder))
        feedback.pushInfo("classes: " + ", ".join(f"{k} {v}" for k, v in sorted(tally.items())))
        feedback.pushInfo(f"dams with data gaps: {n_gaps}; borderline raised (ND 5.3): {n_border}")
        if join:
            feedback.pushInfo("traffic counts: {}; {} file read(s) by area; dams whose class is lower because of "
                              "a matched count (hz_aadt_review, to review): {}".format(join.summary(), join.reads,
                                                                                       n_aadt_review))
        feedback.pushInfo("Screening classification; the official classification is made by the ND "
                          "Department of Water Resources.")
        return {"OUT": dest, "IMP": idest}
