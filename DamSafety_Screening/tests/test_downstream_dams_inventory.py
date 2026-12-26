"""0.84.0: step 8's ND 5.3 check of downstream dams uses the whole dam inventory. It knew only the dams of step 7's
layer, so a one-dam run (and a dam at the edge of a county run) could flood a High dam and come out Low, with nothing
said.

Tool 8 through the QGIS mock on a small flood grid: a High dam of the DWR or NID inventory reached, the dam itself and
dams already in the layer not counted twice, a dam that no longer stands, no inventory; and the layers the window hands
to steps 8 and 9.

    python3 DamSafety_Screening/tests/test_downstream_dams_inventory.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import numpy as np  # noqa: E402
import _gpkg  # noqa: E402
from qgis.core import QgsGeometry, QgsPointXY, QgsProcessingContext, QgsProcessingFeedback, make_layer  # noqa: E402
from nd_dam_screening.algorithms import _common as cm  # noqa: E402
from nd_dam_screening.algorithms.hazard_classification import HazardClassification  # noqa: E402
from nd_dam_screening.core import workflow as wf  # noqa: E402

GT = (500000.0, 10.0, 0.0, 1700400.0, 0.0, -10.0)                     # 40 x 40 cells, wet in rows 10-30


def pt(r, c):
    return QgsGeometry.fromPointXY(QgsPointXY(GT[0] + (c + 0.5) * 10.0, GT[3] - (r + 0.5) * 10.0))


work = tempfile.mkdtemp(prefix="ddi_")
dtif, vtif = os.path.join(work, "d.tif"), os.path.join(work, "v.tif")
wet = np.zeros((40, 40))
wet[10:31, :] = 0.6
cm.write_tif(dtif, wet, GT)
cm.write_tif(vtif, np.full((40, 40), 0.5), GT)
DWR = [("structure_id", "int"), ("national_id", "string"), ("hazard_class", "string"), ("status", "string")]
NID = [("NIDID", "string"), ("HAZARD_POTENTIAL", "string")]
SIM = [("dam_id", "string"), ("nid_id", "string"), ("haz_existing", "string"), ("sim_status", "string"),
       ("depth_tif", "string"), ("vel_tif", "string")]


def tool8(sim=((12, 2, "DWR-1", "", "Low"),), dwr=None, nid=None):
    """{dam: row} of tool 8; sim: (row, col, dam id, NID id, class), dwr: (row, col, id, NID id, class, status),
    nid: (row, col, id, class)."""
    ctx, fb = QgsProcessingContext(), QgsProcessingFeedback()
    p = {"CRIT": 2, "SIM": ctx.add(make_layer(SIM, [(pt(r, c), dict(
        dam_id=d, nid_id=n, haz_existing=h, sim_status="ok", depth_tif=dtif, vel_tif=vtif))
        for r, c, d, n, h in sim], "point", "sim"))}
    if dwr is not None:
        p["ALL_DAMS"] = ctx.add(make_layer(DWR, [(pt(r, c), dict(
            structure_id=i, national_id=n, hazard_class=h, status=s)) for r, c, i, n, h, s in dwr], "point", "dwr"))
    if nid is not None:
        p["ALL_DAMS_NID"] = ctx.add(make_layer(NID, [(pt(r, c), dict(NIDID=i, HAZARD_POTENTIAL=h))
                                                     for r, c, i, h in nid], "point", "nid"))
    res = HazardClassification().run_mock(p, ctx, fb)
    out = ctx.layers[res["OUT"]]
    imp = [f["kind"] for f in ctx.layers[res["IMP"]].getFeatures()]
    return {f["dam_id"]: {k: f[k] for k in out.fields().names()} for f in out.getFeatures()}, imp


ME, HIGH = (12, 2, 1, "ND00001", "Low", "Intact"), (25, 30, 7, "ND00007", "High", "Intact")
try:
    # the county run's answer: both dams in step 7's layer
    two = ((12, 2, "DWR-1", "", "Low"), (25, 30, "DWR-7", "ND00007", "High"))
    assert tool8(two)[0]["DWR-1"]["hz_class"] == "High"

    # 1. one dam in the layer, the High one in the inventory: the same class
    r, imp = tool8(dwr=[ME, HIGH])
    r = r["DWR-1"]
    assert r["hz_class"] == "High" and "DWR-7 (High)" in r["hz_reason"], (r["hz_class"], r["hz_reason"])
    assert imp == ["dam"] and "1 other dam(s)" in r["hz_notes"] and not r["hz_gaps"] and r["hz_conf"] == "medium"
    assert "2 dams" in r["hz_dams"], r["hz_dams"]

    # 2. a dam in both is counted once; the dam itself never, whatever its record's number or place
    rows, imp = tool8(two, dwr=[ME, HIGH])
    assert "1 other dam(s)" in rows["DWR-1"]["hz_notes"] and imp == ["dam", "dam"], (rows, imp)
    for own in ((25, 30, 1, "", "High", "Intact"), (13, 4, 99, "", "High", "Intact")):
        r = tool8(dwr=[own])[0]["DWR-1"]
        assert r["hz_class"] == "Low" and not r["hz_gaps"], (own, r)
    r = tool8(dwr=[ME], nid=[(25, 30, "ND00001", "High")])[0]["DWR-1"]
    assert r["hz_class"] == "Low", r["hz_reason"]
    r = tool8(dwr=[(12, 2, 1, "", "Low", "Intact")], nid=[(25, 30, "ND00001", "High")])[0]["DWR-1"]
    assert r["hz_class"] == "Low", r["hz_reason"]            # no NID ID in the DWR record: by place, as step 1 pairs them

    # 3. a dam only the NID has; the NID record of a DWR dam is not a second dam
    r = tool8(dwr=[ME], nid=[(25, 30, "ND00500", "High")])[0]["DWR-1"]
    assert r["hz_class"] == "High" and "NID-ND00500" in r["hz_reason"], r["hz_reason"]
    r = tool8(dwr=[ME, HIGH], nid=[(25, 31, "ND00007", "High")])[0]["DWR-1"]
    assert "1 other dam(s)" in r["hz_notes"], r["hz_notes"]

    # 4. a class that cannot be read is a gap, taken as Medium (as for the layer's own dams); a dam that no longer
    #    stands is not counted, and said
    r = tool8(dwr=[ME, (25, 30, 8, "", "", "Intact")])[0]["DWR-1"]
    assert r["hz_class"] == "Medium" and "DWR-8" in r["hz_gaps"], r
    r = tool8(dwr=[ME, (25, 30, 9, "", "High", "Breached")])[0]["DWR-1"]
    assert r["hz_class"] == "Low" and "DWR-9" in r["hz_notes"] and "Breached" in r["hz_notes"], r["hz_notes"]
    assert tool8(dwr=[ME, (25, 30, 9, "", "High", "Unknown")])[0]["DWR-1"]["hz_class"] == "High"

    # 5. no inventory (or an empty one): said in the result, and a class below High goes to review
    for kw in ({}, {"dwr": []}):
        r = tool8(**kw)[0]["DWR-1"]
        assert "5.3" in r["hz_gaps"] and "not checked" in r["hz_gaps"], r["hz_gaps"]
        assert r["hz_conf"] == "review" and "5.3" in r["hz_notes"] and "not checked" in r["hz_dams"], r
    assert "1 other dam" in tool8(two)[0]["DWR-1"]["hz_gaps"]
    assert tool8(two)[0]["DWR-1"]["hz_conf"] == "medium"                      # High already: nothing can raise it

    # 6. the window: steps 8 and 9 get the inventory step 1 read, in a one-dam run too
    dwr_g = _gpkg.write(os.path.join(work, "dwr.gpkg"), {"dwr_dams": (
        "POINT", [("structure_id", "INTEGER"), ("hazard", "TEXT")], [])})
    S = {"dwr": dwr_g, "nid": "nid_layer", "only_ids": "DWR-1"}
    for step in ("8", "9"):
        d = wf.defaults(step, work, S)
        assert d["ALL_DAMS"] == dwr_g and d["ALL_DAMS_CLS"] == "hazard" and d["ALL_DAMS_ID"] == "structure_id", d
        assert d["ALL_DAMS_NID"] == "nid_layer"
        d = wf.defaults(step, work, dict(S, field_map={"DWR_HZ": "my_haz", "DWR_ID": "my_id"}))
        assert d["ALL_DAMS_CLS"] == "my_haz" and d["ALL_DAMS_ID"] == "my_id"
        d = wf.defaults(step, work, {})
        assert not [k for k in d if k.startswith("ALL_DAMS")]
    print("OK (the 5.3 check of downstream dams uses the whole inventory)")
finally:
    shutil.rmtree(work, ignore_errors=True)
