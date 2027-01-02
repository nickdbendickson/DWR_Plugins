"""2.18.54: restored 911 points (H1, #113) and the DWR-8278 inventory follow-ups
(Docs & QA 2026-10-21, items 4-10): duplicates of a site already counted, 911 points
with non-dwelling evidence, the Notes reason, the class-rests-on-lone-points judgment
item, the model-edge check of a raster with a no-data ring (Runner ANUGA mesh / LISFLOOD
grid), co-located 911 + NSI points snapped together, and the near-limit M3 anchor test.

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Hazard/tests/test_restored_911.py

Needs PyQGIS (inits a headless QgsApplication) and GDAL.
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HAZARD = os.path.dirname(HERE)
ROOT = os.path.dirname(HAZARD)
sys.path.insert(0, ROOT)

from qgis.core import QgsApplication  # noqa: E402
_app = QgsApplication([], False)
_app.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/home/box/miniforge3/envs/qgis334"), True)
_app.initQgis()

import numpy as np  # noqa: E402
from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature, QgsField,
    QgsGeometry, QgsPointXY, QgsRasterLayer, QgsRectangle,
)

from DamSafety_Hazard import structures as ST  # noqa: E402
from DamSafety_Hazard import classification as CL  # noqa: E402
from DamSafety_Hazard import boundary as BND  # noqa: E402
from DamSafety_Hazard import scenarios as SC  # noqa: E402
from DamSafety_Hazard.compat import FT_STRING, FT_INT, WKB_POLYGON, WKB_POINT  # noqa: E402
from DamSafety_Hazard.helpers import create_memory_layer, RasterSampler  # noqa: E402

CRS = QgsCoordinateReferenceSystem("EPSG:5070")
CTX = QgsCoordinateTransformContext()
X0, Y0 = 100000.0, 2600000.0
FT = 0.3048


def _layer(kind, name, fields, rows):
    lyr = create_memory_layer(name, kind, CRS, [QgsField(n, t) for n, t in fields])
    feats = []
    for geom, attrs in rows:
        f = QgsFeature(lyr.fields())
        if kind == WKB_POLYGON:
            f.setGeometry(QgsGeometry.fromRect(QgsRectangle(*geom)))
        else:
            f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(*geom)))
        f.setAttributes(list(attrs))
        feats.append(f)
    lyr.dataProvider().addFeatures(feats)
    lyr.updateExtents()
    return lyr


FEMA = [("BUILD_ID", FT_INT), ("OCC_CLS", FT_STRING), ("PRIM_OCC", FT_STRING),
        ("PROP_ADDR", FT_STRING), ("PROP_ZIP", FT_STRING)]
NSI = [("fd_id", FT_INT), ("occtype", FT_STRING), ("bldgtype", FT_STRING)]
NENA = [("Site_NGUID", FT_STRING), ("Add_Number", FT_INT), ("St_Name", FT_STRING),
        ("St_PosTyp", FT_STRING), ("St_PosDir", FT_STRING), ("Placement", FT_STRING),
        ("Place_Type", FT_STRING), ("NOTES", FT_STRING)]


def _house(x, y, addr, n=1, w=12.0):
    return ((x, y, x + w, y + w), (n, "Residential", "Single Family Dwelling", addr, "58000"))


def _by_nguid(structs, nguid):
    for r in structs:
        if any(s.get("nguid") == nguid for s in r["sources"]):
            return r
    raise AssertionError("no structure with 911 point " + nguid)


def _wet(structs, depth=6.0):
    for r in structs:
        r["outcome"], r["max_depth"] = ST.OUT_PROBABLE, depth
        r["zone"] = ST.CLASS_HIGH


def test_nondwelling_911_points_are_unverified():
    fema = _layer(WKB_POLYGON, "FEMA_Structures", FEMA, [_house(X0, Y0, "1 FAR RD")])
    pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA, [
        ((X0 + 900, Y0), ("A", 3520, "153RD", "AVE", "SE", "Unknown", "Unknown",
                          "added April 2024, WBI Energy is building a natural gas "
                          "transmission line station")),
        ((X0 + 1300, Y0), ("B", 0, "83RD", "AVE", "SE", "Unknown", "Unknown", "")),
        ((X0 + 1700, Y0), ("C", 1255, "SOUTHPORT", "LOOP", "", "Parcel", "Unknown", "")),
        ((X0 + 2100, Y0), ("D", 3550, "153RD", "AVE", "SE", "Unknown", "Unknown", "")),
    ])
    structs = ST.build_inventory(fema, [("NDGISHUB", pts)], CRS, CTX)
    for g, why in (("A", "non-residential use"), ("B", "address number 0")):
        r = _by_nguid(structs, g)
        assert r.get("lone_address"), g
        assert r["habitable"] == "Unverified", (g, r["habitable"], r.get("site_note"))
        notes = "; ".join(ST.structure_notes(r))
        assert why in notes and "not counted" in notes, (g, notes)
    # review (#134 finding 3): Placement=Parcel alone is flagged, still counted
    c = _by_nguid(structs, "C")
    assert c.get("lone_address") and c["habitable"] == "Yes" and c["persons"] > 0, c
    notes = "; ".join(ST.structure_notes(c))
    assert "Placement=Parcel (parcel centroid, not the building) - counted; verify" in notes, \
        notes
    d = _by_nguid(structs, "D")
    assert d["habitable"] == "Yes" and d["persons"] > 0
    notes = "; ".join(ST.structure_notes(d))
    assert "911 point with no building (H1 default)" in notes, notes      # item 6


def test_restored_point_of_a_counted_site_is_not_counted_again():
    # HEC-RAS tier2 #761 / #733: the FEMA outline carries the address, the NSI RES1 record
    # is on it; the 911 point sits on a shop 105 ft away that has no outline
    fema = _layer(WKB_POLYGON, "FEMA_Structures", FEMA,
                  [_house(X0, Y0, "3210 150TH AVENUE SOUTHEAST"),
                   _house(X0 + 2000, Y0, "9 OTHER RD", n=2)])
    nsi = _layer(WKB_POINT, "NSI_points", NSI, [((X0 + 6, Y0 + 6), (103945889, "RES1-1SWB", "W")),
                                                ((X0 + 2600, Y0), (5, "RES1-1SNB", "W")),
                                                ((X0 + 3600, Y0), (6, "RES1-1SNB", "W"))])
    pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA, [
        ((X0 + 12 + 105 * FT + 40, Y0 + 6), ("E", 3210, "150TH", "AVE", "SE", "Unknown",
                                              "Unknown", "")),
        # NSI RES 120 ft away, no address match -> the same site
        ((X0 + 2600 + 120 * FT, Y0), ("F", 77, "ELM", "ST", "", "Unknown", "Unknown", "")),
        # NSI RES 120 ft away that has its own (other) 911 address -> another house
        ((X0 + 3600, Y0 + 0.2), ("G0", 80, "OAK", "ST", "", "Structure", "Residence", "")),
        ((X0 + 3600 + 120 * FT, Y0), ("G", 82, "OAK", "ST", "", "Unknown", "Unknown", "")),
    ])
    structs = ST.build_inventory(fema, [("NSI", nsi), ("NDGISHUB", pts)], CRS, CTX)
    host = [r for r in structs if r["footprint"] and r["habitable"] == "Yes"
            and any((s.get("nsi") or {}).get("fd_id") == 103945889 for s in r["sources"])]
    assert host, [(r["id"], r["habitable"]) for r in structs]
    e = _by_nguid(structs, "E")
    assert e.get("lone_address") and e.get("dwelling_extra"), (e.get("dup_cands"), e["habitable"])
    assert e["persons"] == 0 and "same site as structure {}".format(host[0]["id"]) in \
        "; ".join(ST.structure_notes(e)), ST.structure_notes(e)
    f = _by_nguid(structs, "F")
    assert f.get("dwelling_extra") and "NSI residential" in f["persons_basis"], f
    g = _by_nguid(structs, "G")
    assert not g.get("dwelling_extra") and g["persons"] > 0, (g.get("dup_cands"), g["persons"])
    # TM 11 counts the site once
    _wet(structs)
    tm = CL.classify_tm11(structs, [])
    assert tm["lij"] == sum(r["persons"] for r in structs if r["habitable"] == "Yes"
                            and not r.get("dwelling_extra"))
    # reinterpret() keeps the duplicate
    ST.reinterpret(structs)
    assert _by_nguid(structs, "E").get("dwelling_extra")


def _flood(rec, depth, zone=None, zone_mobile=None):
    """The record as evaluate_structures leaves it: sampled at its own place."""
    none = {"has_vel": False, "loc": None, "margin_high": None, "margin_judg": None}
    rec["max_depth"] = depth
    rec["_types"] = None if depth is None else {
        ST.TYPE_HOUSE: dict(none, zone=zone),
        ST.TYPE_MOBILE: dict(none, zone=zone if zone_mobile is None else zone_mobile)}
    ST.apply_type(rec)


def _site(points, occtype="RES1-1SNB", units=1):
    """One NSI residential structure at X0 and 911 points at (feet east, number, guid)."""
    nsi = _layer(WKB_POINT, "NSI_points", NSI, [((X0, Y0), (5 + i, occtype, "W"))
                                                for i in range(units)])
    pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA, [
        ((X0 + ft * FT, Y0), (guid, number, "ELM", "ST", "", "Unknown", "Unknown", ""))
        for ft, number, guid in points])
    fema = _layer(WKB_POLYGON, "FEMA_Structures", FEMA, [_house(X0 + 9000, Y0, "1 FAR RD")])
    structs = ST.build_inventory(fema, [("NSI", nsi), ("NDGISHUB", pts)], CRS, CTX)
    for r in structs:
        _flood(r, None)
    host = [r for r in structs if any(s.get("nsi") for s in r["sources"])]
    assert len(host) == 1, host
    return structs, host[0]


def test_flooded_911_point_of_a_drier_house_is_the_one_counted():
    # the house (NSI point) is dry, its 911 address 120 ft away floods 8 ft deep in the high
    # danger zone: one dwelling, and it is lost
    structs, host = _site([(120, 77, "F")])
    f = _by_nguid(structs, "F")
    assert f["dup_of"][0] == host["id"], f.get("dup_cands")
    base = SC.snapshot(structs)
    _flood(f, 8.0, ST.CLASS_HIGH)
    SC.restore(structs, SC.snapshot(structs))          # as the pipeline does per scenario
    nd, tm = CL.classify_nd(structs, [], []), CL.classify_tm11(structs, [])
    assert (nd["cls"], nd["counts"]["habitable_probable"], tm["lij"]) == ("High", 1, 3), \
        (nd["cls"], nd["counts"], tm["lij"])
    n_host, n_f = ("; ".join(ST.structure_notes(r)) for r in (host, f))
    assert "same site as structure {}".format(host["id"]) in n_f and "not counted" not in n_f \
        and "counted here, once" in n_f, n_f
    assert "structure {} (its 911 address point, flooded worse)".format(f["id"]) in n_host
    assert host["persons"] == 0 and f["persons"] == 3 and "per dwelling" in f["persons_basis"]
    # the item that names the 911 points the class rests on: without the point, the dry house
    CL.extra_criteria(nd, structs, {}, {})
    msg = CL.lone_point_judgment(nd, tm, structs, [], [])
    assert "ND High (without them Low)" in msg and "TM 11 Significant" in msg, msg
    # the next scenario floods neither: the house counts again, nothing is left behind
    SC.restore(structs, base)
    assert f["dwelling_extra"] and not host.get("dwelling_extra") and host["persons"] == 3
    assert not host.get("dwelling_note") and "not counted again" in f["site_note"]
    # the house flooded as badly, or worse: it stays the one counted
    for depth, zone in ((8.0, ST.CLASS_HIGH), (3.0, ST.CLASS_HIGH), (3.0, ST.CLASS_JUDGMENT)):
        _flood(host, 8.0, ST.CLASS_HIGH)
        _flood(f, depth, zone)
        ST.settle_dwellings(structs)
        assert f["dwelling_extra"] and not host.get("dwelling_extra"), (depth, zone)
        assert CL.classify_tm11(structs, [])["lij"] == 3
    # less severely flooded house (judgment zone): lives in jeopardy at the worse place
    _flood(host, 3.0, ST.CLASS_JUDGMENT)
    _flood(f, 8.0, ST.CLASS_HIGH)
    ST.settle_dwellings(structs)
    tm = CL.classify_tm11(structs, [])
    assert (tm["lij_structures_high"], tm["lij_structures_judgment"]) == (3, 0), tm
    # new settings re-read the records, whichever was counted
    ST.reinterpret(structs, persons_per_dwelling=4)
    assert host["persons"] == 4 and not host.get("dwelling_extra") and f["persons"] == 0
    ST.settle_dwellings(structs)
    assert CL.classify_tm11(structs, [])["lij"] == 4


def test_flooded_911_point_and_the_increment_of_the_breach():
    # the point floods High with and without the breach, the house only with it: the breach is
    # charged with the house; everything counted once, the dwelling is at its worse place
    structs, host = _site([(120, 77, "F")])
    f = _by_nguid(structs, "F")
    _flood(f, 8.0, ST.CLASS_HIGH)
    base = SC.snapshot(structs)
    _flood(host, 3.0, ST.CLASS_JUDGMENT)
    ST.settle_dwellings(structs)
    assert host.get("dwelling_extra")
    SC.mark_structures_incremental(structs, base)
    ST.settle_dwellings(structs)
    assert f["incremental"] is False and host["incremental"] is True
    view = SC.incremental_view(structs, [], [])[0]
    assert CL.classify_tm11(view, [])["lij_structures_judgment"] == 3
    total = CL.classify_tm11(ST.settle_dwellings(structs, copies=True, total=True), [])
    assert (total["lij_structures_high"], total["lij_structures_judgment"]) == (3, 0), total
    assert not host.get("dwelling_extra") and host["persons"] == 3     # the records: as before


def test_flooded_911_point_in_the_sensitivity_table():
    # the scaled floods decide again: 1.5 x the depth puts the point in the high danger zone
    from DamSafety_Hazard import sensitivity as SE
    structs, host = _site([(120, 77, "F")])
    f = _by_nguid(structs, "F")
    for r, d in ((host, 3.6), (f, 3.5)):
        r["_dv"] = (np.array([d]), None)
        _flood(r, d, ST.CLASS_JUDGMENT)
    host["_dv"] = None                             # (its cells were not kept: stays as it is)
    ST.settle_dwellings(structs)
    assert f["dwelling_extra"]
    opts = {"one_d": False, "near_ft": 0.0, "borderline_higher": False, "incremental": False,
            "chunk_cells": 1000, "max_changes": 10}
    scaled = SE._scale_structures(structs, 3.0, 1.0, opts)[0]
    tm = CL.classify_tm11(scaled, [])
    assert (tm["lij_structures_high"], tm["lij_structures_judgment"]) == (3, 0), tm
    assert f["dwelling_extra"] and f["persons"] == 0 and host["persons"] == 3   # only read


def test_flooded_911_point_counts_when_the_rule_leaves_its_house_out():
    # habitable_rule "reviewed" counts 911 points and reviewed structures only: the NSI house
    # does not count, so its 911 address must
    from DamSafety_Hazard import dvchart as DVC
    structs, host = _site([(120, 77, "F")])
    for r in (host, _by_nguid(structs, "F")):
        _flood(r, 8.0, ST.CLASS_HIGH)
    ST.settle_dwellings(structs)
    ruled = DVC.structs_for_rule(structs, DVC.RULE_REVIEWED)
    assert CL.classify_tm11(ruled, [])["lij"] == 3
    assert CL.classify_nd(ruled, [], [])["cls"] == "High"
    t = DVC.tally(structs)
    assert t["wet_structures"] == 1 and t[DVC.YES] == 1 and t["differs"] == 0, t


def test_a_house_stands_for_one_911_address_only():
    # two addresses within 150 ft of one NSI house: the nearer is that house, the other is a
    # home of its own - it used to vanish
    structs, host = _site([(130, 79, "FAR"), (60, 77, "NEAR")])
    near, far = _by_nguid(structs, "NEAR"), _by_nguid(structs, "FAR")
    assert near["dwelling_extra"] and not far.get("dwelling_extra") and far["persons"] == 3, \
        (near.get("dup_of"), far.get("dup_of"))
    for r in (near, far):
        _flood(r, 8.0, ST.CLASS_HIGH)
    ST.settle_dwellings(structs)
    assert CL.classify_tm11(structs, [])["lij"] == 6
    # the same address twice is one home, and a two-unit building has room for two addresses
    for points, units in (([(60, 77, "NEAR"), (130, 77, "FAR")], 1),
                          ([(60, 77, "NEAR"), (130, 79, "FAR")], 2)):
        structs, host = _site(points, "RES3A" if units > 1 else "RES1-1SNB", units)
        assert _by_nguid(structs, "NEAR")["dwelling_extra"], units
        assert _by_nguid(structs, "FAR")["dwelling_extra"], units


def test_911_point_of_a_mobile_home_is_judged_as_one():
    structs, host = _site([(120, 77, "F")], occtype="RES2")
    f = _by_nguid(structs, "F")
    assert host["acer_type"] == ST.TYPE_MOBILE and f["dup_of"][0] == host["id"]
    _flood(f, 2.0, ST.CLASS_LOW, zone_mobile=ST.CLASS_HIGH)
    ST.settle_dwellings(structs)
    assert f["acer_type"] == ST.TYPE_MOBILE and "as structure" in f["type_basis"], f["acer_type"]
    assert CL.classify_nd(structs, [], [])["cls"] == "High"


def _parcel(buildings, points, nsi=(), sheds=()):
    """FEMA outlines (feet east of X0, width in m), 911 points, NSI homes and FEMA sheds (feet
    east) of one parcel, 1 FARM RD; every 911 point dry, every outline 4 ft deep in the high danger zone."""
    fema = _layer(WKB_POLYGON, "FEMA_Structures", FEMA,
                  [_house(X0 + ft * FT, Y0, "1 FARM RD", n=i + 1, w=w)
                   for i, (ft, w) in enumerate(buildings)]
                  + [_house(X0 + 5000, Y0, "9 OTHER RD", n=99)]
                  + [((X0 + ft * FT, Y0, X0 + ft * FT + 3, Y0 + 3),
                      (50, "Utility and Misc", "Shed", "1 FARM RD", "58000")) for ft in sheds])
    homes = _layer(WKB_POINT, "NSI_points", NSI, [
        ((X0 + ft * FT + 3, Y0 + 3), (i + 1, "RES1-1SNB", "W")) for i, ft in enumerate(nsi)])
    pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA, [
        ((X0 + ft * FT, Y0 + 3), ("P{}".format(i), 1, "FARM", "RD", "", "Parcel", "Unknown", ""))
        for i, ft in enumerate(points)])
    structs = ST.build_inventory(fema, [("NSI", homes), ("NDGISHUB", pts)], CRS, CTX)
    for r in structs:
        wet = r["footprint"] and r["geom"].boundingBox().xMinimum() < X0 + 4000
        _flood(r, 4.0 if wet else None, ST.CLASS_HIGH if wet else None)
    ST.settle_dwellings(structs)
    return structs


def test_lone_911_point_is_not_the_main_building_of_its_parcel():
    # the house floods 4 ft deep, its 911 point in the driveway stays dry. 100-150 ft away
    # the point joined the parcel, became its main building and the house an outbuilding
    w = 12.0 / FT
    for ft in (90, 99, 101, 120, 149, 151, 160):
        structs = _parcel([(0, 12.0)], [w + ft], nsi=[0])
        house = structs[0]
        assert not house.get("site_anchor") and house["habitable"] == "Yes", (ft, house)
        tm = CL.classify_tm11(structs, [])
        assert CL.classify_nd(structs, [], [])["cls"] == "High" and tm["lij"] == 3, (ft, tm)
    # a shed (no point is moved onto it) between the two: the point is within 100 ft of it
    structs = _parcel([(0, 12.0)], [w + 130], nsi=[0], sheds=[w + 60])
    p = _by_nguid(structs, "P0")
    assert not p["footprint"] and not p.get("lone_address"), p
    assert structs[0]["habitable"] == "Yes" and structs[2]["habitable"] != "Yes", structs
    # two homes on the parcel: both stay homes
    structs = _parcel([(0, 12.0), (200, 12.0)], [200 + w + 120], nsi=[0, 200])
    assert [r["habitable"] for r in structs[:2]] == ["Yes", "Yes"], structs[:2]
    # ... and one of them with its own 911 address is still the main building
    structs = _parcel([(0, 12.0), (200, 12.0)], [10, 200 + w + 120], nsi=[0, 200])
    assert structs[0]["habitable"] == "Yes", structs[0]
    assert (structs[1].get("site_anchor") or {}).get("ids") == [1], structs[1]
    # a garage no source calls a home: the point is the home that counts
    structs = _parcel([(0, 7.0)], [7.0 / FT + 120])
    p = _by_nguid(structs, "P0")
    assert structs[0]["habitable"] != "Yes" and p["habitable"] == "Yes" and p["persons"] == 3
    # a parcel whose only record is the point
    p = _by_nguid(_parcel([], [0]), "P0")
    assert p.get("lone_address") and p["habitable"] == "Yes" and p["persons"] == 3, p


def test_class_resting_on_lone_points_is_a_judgment_item():
    fema = _layer(WKB_POLYGON, "FEMA_Structures", FEMA, [_house(X0, Y0, "1 FAR RD")])
    pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA, [
        ((X0 + 900, Y0), ("H", 3550, "153RD", "AVE", "SE", "Unknown", "Unknown", ""))])
    structs = ST.build_inventory(fema, [("NDGISHUB", pts)], CRS, CTX)
    for r in structs:
        if r.get("lone_address"):
            r["outcome"], r["max_depth"], r["zone"] = ST.OUT_PROBABLE, 8.17, ST.CLASS_HIGH
        else:
            r["outcome"], r["max_depth"], r["zone"] = ST.OUT_DRY, None, None
    nd = CL.classify_nd(structs, [], [])
    tm = CL.classify_tm11(structs, [])
    CL.extra_criteria(nd, structs, {}, {})
    msg = CL.lone_point_judgment(nd, tm, structs, [], [])
    assert nd["cls"] == "High" and msg, (nd["cls"], msg)
    assert "rests on 1 911 address point" in msg and "3550 153RD AVE SE" in msg, msg
    assert msg in nd["judgment"] and msg in tm["notes"]
    # nothing said when the class does not depend on them
    nd2 = CL.classify_nd([], [], [])
    assert CL.lone_point_judgment(nd2, CL.classify_tm11([], []), [], [], []) == ""


def test_colocated_911_and_nsi_points_snap_together():
    # DWR-8278 9250 56th Ave SW: 911 + NSI 0.2 m apart, 35 ft from the outline
    fema = _layer(WKB_POLYGON, "FEMA_Structures", FEMA, [_house(X0, Y0, "9250 56TH AVE SW")])
    px = X0 + 12 + 35 * FT

    def run(px):
        nsi = _layer(WKB_POINT, "NSI_points", NSI, [((px + 0.2, Y0 + 6), (1, "AGR1", "W"))])
        pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA, [
            ((px, Y0 + 6), ("K", 9250, "56TH", "AVE", "SW", "Unknown", "Unknown", ""))])
        return ST.build_inventory(fema, [("NSI", nsi), ("NDGISHUB", pts)], CRS, CTX)
    structs = run(px)
    k = _by_nguid(structs, "K")
    assert not k["footprint"] and "NSI" in k["families"], [(r["id"], r["families"])
                                                         for r in structs]
    # within the shortest reach (20 ft) both go onto the outline
    structs = run(X0 + 12 + 20 * FT)
    k = _by_nguid(structs, "K")
    assert k["footprint"] and "NSI" in k["families"], [(r["id"], r["families"])
                                                     for r in structs]


def test_m3_anchor_near_its_limit_is_flagged():
    fema = _layer(WKB_POLYGON, "FEMA_Structures", FEMA,
                  [_house(X0, Y0, "9250 56TH AVE SW"), _house(X0 + 30, Y0, "9250 56TH AVE SW")])
    nsi = _layer(WKB_POINT, "NSI_points", NSI, [((X0 + 36, Y0 + 6), (2, "RES1-1SNB", "W"))])

    def run(ft):
        pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA, [
            ((X0 - ft * FT, Y0 + 6), ("M", 9250, "56TH", "AVE", "SW", "Unknown", "Unknown",
                                      ""))])
        return ST.build_inventory(fema, [("NSI", nsi), ("NDGISHUB", pts)], CRS, CTX)
    structs = run(29.4)
    anchor = _by_nguid(structs, "M")
    other = [r for r in structs if r is not anchor][0]
    assert other.get("site_anchor") and other["habitable"] == "Unverified", other
    assert other.get("site_near") and abs(other["site_near"]["moved_ft"] - 29.4) < 0.1
    notes = "; ".join(ST.structure_notes(other))
    assert "site-anchor limit" in notes and "probably an outbuilding" in notes, notes  # 9, 10
    other["outcome"], other["max_depth"] = ST.OUT_JUDGMENT, 5.27
    j = ST.inventory_judgment(structs)
    assert any("near-threshold" in x and "29.4 ft" in x for x in j), j
    # far from the limit: no flag
    structs = run(15.0)
    assert not any(r.get("site_near") for r in structs)


def _tif(path, arr, x0, y0, cell):
    ds = gdal.GetDriverByName("GTiff").Create(path, arr.shape[1], arr.shape[0], 1,
                                              gdal.GDT_Float32)
    ds.SetGeoTransform((x0, cell, 0.0, y0 + cell * arr.shape[0], 0.0, -cell))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(5070)
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).SetNoDataValue(-9999.0)
    ds.GetRasterBand(1).WriteArray(arr)
    ds = None


def _run_folder(final, depth_name="Depth (Max).tif", shape=(20, 20)):
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, "_breach_model", "anuga"))
    os.makedirs(os.path.join(tmp, "_breach_model", "lisflood"))
    with open(os.path.join(tmp, "_breach_model", "run_report.json"), "w") as fh:
        json.dump({"summary": {"final_model": final},
                   "outputs": {"final": {"depth": "/elsewhere/" + depth_name}}}, fh)
    # mesh: x0+80 .. x0+720 (cells 2..17 of a 40 m grid), raster ring stays no-data
    with open(os.path.join(tmp, "_breach_model", "anuga", "mesh_boundary.csv"), "w") as fh:
        fh.write("x,y\n")
        for x, y in ((80, 80), (720, 80), (720, 720), (80, 720)):
            fh.write("{},{}\n".format(X0 + x, Y0 + y))
    with open(os.path.join(tmp, "_breach_model", "lisflood", "run.dem.asc"), "w") as fh:
        fh.write("ncols {}\nnrows {}\nxllcorner 0\nyllcorner 0\ncellsize 40\n"
                 "NODATA_value -9999\n".format(shape[1], shape[0]))
    arr = np.full(shape, -9999.0, dtype=np.float32)
    arr[2:18, 2:18] = 1.0
    arr[2:18, 17] = 8.4                       # the last valid column is wet to 8.4 ft
    path = os.path.join(tmp, depth_name)
    _tif(path, arr, X0, Y0, 40.0)
    return path


def _check(path):
    smp = RasterSampler(QgsRasterLayer(path, "d"))
    try:
        return BND.check(smp, CRS, CTX, depth_path=path)
    finally:
        smp.close()


def test_model_edge_with_nodata_ring():
    # ANUGA: the mesh boundary is found and its wet edge reported (anuga_structures)
    path = _run_folder("ANUGA")
    assert BND.runner_domain(path)[0] == "mesh"
    res = _check(path)
    assert res["flagged"] and res["wet"] > 0 and "ANUGA mesh" in res["method"], res
    assert res["max_depth"] >= 8.3, res.get("max_depth")
    # not a Runner result: the ring has no data -> "NOT checked", a judgment item
    os.remove(os.path.join(os.path.dirname(path), "_breach_model", "run_report.json"))
    res = _check(path)
    assert res.get("unchecked") and res["flagged"] and not res["wet"], res
    assert "NOT checked" in BND.describe(res) and "NOT checked" in BND.judgment_text(res)
    # LISFLOOD-FP final on its own grid: a no-data edge cell is dry and was checked
    path = _run_folder("LISFLOOD-FP")
    assert BND.runner_domain(path, 20, 20) == ("grid", None)
    res = _check(path)
    assert not res["flagged"] and res["checked"] == 76 and not res.get("unchecked"), res
    assert "LISFLOOD-FP model grid" in BND.describe(res) and "may end inside" not in \
        BND.describe(res)
    # another raster than the Runner's final one: no domain
    assert BND.runner_domain(os.path.join(os.path.dirname(path), "other.tif")) is None


def test_nondwelling_keywords_and_for_new():
    # review (#134 finding 4)
    caught = ["added October 2022 per City of Casselton for new Dairy Queen",
              "new shop", "lift station", "church parking", "grain bins", "temporary address",
              "for the new Casey's", "for new car wash"]
    kept = ["added August 2023 for new residence", "for new home", "for a new house",
            "for new construction", "", "split from 1250", "Parkway Dr addition"]
    for t in caught:
        assert ST.nondwelling_note(t), t
    for t in kept:
        assert not ST.nondwelling_note(t), t


NENA_D = NENA + [("DateUpdate", FT_STRING)]
MSF = [("height", FT_STRING), ("confidence", FT_STRING)]


def test_no_microsoft_footprint_within_300_ft():
    # Docs & QA #721 rule: a lone 911 point with no Microsoft footprint within 300 ft is
    # unverified unless its 911 record is newer than the footprint imagery
    from DamSafety_Hazard import footprints as FP
    ms = _layer(WKB_POLYGON, "MS_building_footprints", MSF,
                [((X0, Y0, X0 + 12, Y0 + 12), ("4", "-1"))])
    pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA_D, [
        # #721: 1,271 ft away, record 2022-04-13
        ((X0 + 12 + 1271 * FT, Y0), ("F1", 3550, "153RD", "AVE", "SE", "Unknown", "Unknown",
                                     "", "2022-04-13")),
        # newer than the imagery: stays counted
        ((X0 + 6, Y0 + 12 + 900 * FT), ("F2", 1103, "RIVER", "RD", "", "Parcel", "Unknown",
                                         "", "2025-11-06")),
        # 250 ft from a footprint: not this rule (H1 default)
        ((X0 + 6, Y0 - 250 * FT), ("F3", 3259, "RIVER PLACE", "DR", "N", "Unknown",
                                   "Unknown", "", "2021-08-23")),
        # placed on a structure (no outline yet): not this rule
        ((X0 - 1000 * FT, Y0), ("F4", 3217, "RIVER PLACE", "DR", "N", "Structure",
                                "Unknown", "", "2021-08-23")),
    ])
    structs = ST.build_inventory([(FP.MS_FAMILY, ms)], [("NDGISHUB", pts)], CRS, CTX)
    f1 = _by_nguid(structs, "F1")
    assert f1.get("lone_address") and f1.get("ms_none_within"), f1
    assert f1["habitable"] == "Unverified" and f1["persons"] == 0, f1["habitable"]
    n1 = "; ".join(ST.structure_notes(f1))
    assert "no building within 300 ft in Microsoft footprints" in n1 and \
        "assumed " + ST.MS_IMAGERY_ASSUMED_DATE in n1 and "2022-04-13" in n1, n1
    f2 = _by_nguid(structs, "F2")
    assert f2["habitable"] == "Yes" and f2["persons"] > 0, f2["habitable"]
    n2 = "; ".join(ST.structure_notes(f2))
    assert "possibly built after the footprint imagery" in n2 and "Placement=Parcel" in n2, n2
    f3 = _by_nguid(structs, "F3")
    assert f3["habitable"] == "Yes" and not f3.get("ms_none_within"), f3
    n3 = "; ".join(ST.structure_notes(f3))           # review 2: both distances said
    assert "within 100 ft" in n3 and "a Microsoft footprint is within 300 ft, so the " \
        "no-building rule does not apply" in n3, n3
    f4 = _by_nguid(structs, "F4")
    assert f4["habitable"] == "Yes", f4["habitable"]
    # the footprint's own capture dates win over the assumed date
    ms2 = _layer(WKB_POLYGON, "MS_building_footprints", MSF + [("capture_dates_range",
                                                                 FT_STRING)],
                 [((X0, Y0, X0 + 12, Y0 + 12), ("4", "-1", "5/1/2023-6/30/2023"))])
    s2 = ST.build_inventory([(FP.MS_FAMILY, ms2)], [("NDGISHUB", pts)], CRS, CTX)
    f2b = _by_nguid(s2, "F2")
    assert "captured 5/1/2023-6/30/2023" in "; ".join(ST.structure_notes(f2b))
    # without Microsoft footprints the rule does not apply
    fema = _layer(WKB_POLYGON, "FEMA_Structures", FEMA, [_house(X0, Y0, "1 FAR RD")])
    s3 = ST.build_inventory(fema, [("NDGISHUB", pts)], CRS, CTX)
    assert _by_nguid(s3, "F1")["habitable"] == "Yes"


def test_imagery_date_setting_and_dropped_point_judgment():
    # review 2 (Docs & QA should-fix): the assumed imagery date is a settings key, shown in
    # DATA SOURCES / judgment items, and a wet High / Judgment point the rule drops is named
    # with the class it would count toward
    from DamSafety_Hazard import footprints as FP
    r = ST.mobile_rules_from_cfg({})
    assert r["ms_imagery_assumed_date"] == ST.MS_IMAGERY_ASSUMED_DATE == "2022-12-31"
    assert ST.mobile_rules_from_cfg({"ms_imagery_assumed_date": "2021-08-22"})[
        "ms_imagery_assumed_date"] == "2021-08-22"
    assert ST.mobile_rules_from_cfg({"ms_imagery_assumed_date": "soon"})[
        "ms_imagery_assumed_date"] == "2022-12-31"
    ms = _layer(WKB_POLYGON, "MS_building_footprints", MSF,
                [((X0, Y0, X0 + 12, Y0 + 12), ("4", "-1"))])
    pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA_D, [
        ((X0 + 12 + 1271 * FT, Y0), ("K", 3550, "153RD", "AVE", "SE", "Unknown", "Unknown",
                                     "", "2022-04-13"))])
    structs = ST.build_inventory([(FP.MS_FAMILY, ms)], [("NDGISHUB", pts)], CRS, CTX)
    k = _by_nguid(structs, "K")
    assert k["habitable"] == "Unverified" and k.get("ms_dropped"), k.get("ms_dropped")
    line = ST.ms_rule_source_line(structs)
    assert line.startswith("Lone 911 points: 1 not counted by the 300 ft no-building rule") \
        and "ASSUMED 2022-12-31 (setting ms_imagery_assumed_date" in line \
        and "from 2022-04-13 to 2022-04-13" in line, line
    for r in structs:
        if r is k:
            r["outcome"], r["max_depth"], r["zone"] = ST.OUT_PROBABLE, 8.17, ST.CLASS_HIGH
        else:
            r["outcome"], r["max_depth"], r["zone"] = ST.OUT_DRY, None, None
    nd = CL.classify_nd(structs, [], [])
    tm = CL.classify_tm11(structs, [])
    msg = CL.ms_rule_judgment(nd, tm, structs, [], [])
    assert "structure {} (3550 153RD AVE SE, 8.2 ft, High zone, 911 record 2022-04-13, imagery 2022-12-31)".format(
        k["id"]) in msg, msg
    assert "Counted, they would give ND High" in msg and "now ND " + nd["cls"] in msg, msg
    assert msg in nd["judgment"] and msg in tm["notes"]
    assert k["habitable"] == "Unverified"                       # the copy, not the record
    # an earlier imagery date counts it again (the setting reaches reinterpret)
    ST.reinterpret(structs, **ST.mobile_rules_from_cfg({"ms_imagery_assumed_date": "2021-08-22"}))
    assert k["habitable"] == "Yes" and not k.get("ms_dropped"), k["habitable"]
    assert "possibly built after" in "; ".join(ST.structure_notes(k))
    assert ST.ms_rule_source_line(structs).startswith(          # review 3: kept ones too
        "Lone 911 points: 0 not counted by the 300 ft no-building rule (no Microsoft footprint "
        "within 300 ft and the 911 record not newer than the imagery); 1 counted as possibly "
        "built after the imagery.")
    nd3 = CL.classify_nd([], [], [])
    assert "1 counted as possibly built after the imagery" in CL.ms_rule_judgment(
        nd3, CL.classify_tm11([], []), structs, [], [])

def test_record_dates():
    import datetime
    assert ST.parse_record_date(1649862040000) == datetime.date(2022, 4, 13)
    assert ST.parse_record_date("2022-04-13T15:00:40") == datetime.date(2022, 4, 13)
    assert ST.parse_record_date("4/13/2022") == datetime.date(2022, 4, 13)
    assert ST.parse_record_date("") is None and ST.parse_record_date(None) is None


def test_colocated_groups_do_not_chain_two_houses():
    # review (#134 finding 5): NSI-A <-> 911 <-> NSI-B, 25 ft each side, 50 ft apart
    m = 30 * FT
    a = ({}, QgsPointXY(X0, Y0), "NSI")
    p = ({}, QgsPointXY(X0 + 26 * FT, Y0), "NDGISHUB")
    b = ({}, QgsPointXY(X0 + 50 * FT, Y0), "NSI")
    group_of, groups = ST._colocated_groups([a, p, b], m)
    assert group_of[0] != group_of[2], groups
    assert group_of[1] == group_of[2], groups            # the 911 point joins the nearer one
    # a 911 + NSI + FEMA-point trio of one building still forms one group
    c = ({}, QgsPointXY(X0 + 5 * FT, Y0), "NDGISHUB")
    d = ({}, QgsPointXY(X0 + 10 * FT, Y0), "OSM")
    group_of, groups = ST._colocated_groups([a, c, d], m)
    assert len(set(group_of.values())) == 1, groups


def test_lij_from_lone_points_is_always_listed():
    # review (#134 nit 8): the class does not rest on the lone point, but its LIJ is listed
    fema = _layer(WKB_POLYGON, "FEMA_Structures", FEMA,
                  [_house(X0 + 40 * i, Y0, "{} MAIN ST".format(i), n=i + 1) for i in range(5)])
    nsi = _layer(WKB_POINT, "NSI_points", NSI, [((X0 + 40 * i + 6, Y0 + 6), (i + 1, "RES1-1SNB", "W"))
                                                for i in range(5)])
    pts = _layer(WKB_POINT, "NDGISHUB_address_points", NENA, [
        ((X0 + 3000, Y0), ("L", 3550, "153RD", "AVE", "SE", "Unknown", "Unknown", ""))])
    structs = ST.build_inventory(fema, [("NSI", nsi), ("NDGISHUB", pts)], CRS, CTX)
    _wet(structs, 8.0)
    assert sum(1 for r in structs if r["habitable"] == "Yes") == 6, \
        [(r["id"], r["habitable"]) for r in structs]
    nd = CL.classify_nd(structs, [], [])
    tm = CL.classify_tm11(structs, [])
    msg = CL.lone_point_judgment(nd, tm, structs, [], [])
    assert msg.startswith("LIJ ") and "(zone-weighted) from 1 911 address point(s) with no " \
        "building (3 persons" in msg, msg
    assert msg in nd["judgment"] and msg in tm["notes"]


def main():
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception:
                fails += 1
                import traceback
                traceback.print_exc()
                print("FAIL", name)
    sys.stdout.flush()
    os._exit(1 if fails else 0)


if __name__ == "__main__":
    main()
