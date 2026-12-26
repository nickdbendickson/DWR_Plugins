"""0.84.0: a Review tab decision survives a rerun of the step that writes its layer. A moved breach point went back to
the automatic point at the next run in order (the stamp on 3_dams_storage makes step 4 out of date), and an
exclusion or a pond type was lost when step 1 or 16 ran again. Every tool's run now puts the logged decisions back
into the layers it wrote, before its manifest is recorded, and warns of one it cannot put back.

    PYTHONPATH=tests/qgis_mock:<parent of the plugin> python3 tests/test_review_survives_rerun.py
"""
import os
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import _gpkg  # noqa: E402
from qgis.core import QgsProcessingContext, QgsProcessingFeedback  # noqa: E402
from nd_dam_screening import provider  # noqa: E402
from nd_dam_screening.core import review as rv, workflow as wf  # noqa: E402

base = tempfile.mkdtemp(prefix="revrerun_")
work = os.path.join(base, "w")
os.makedirs(work)
DAM = [("dam_id", "TEXT"), ("name", "TEXT"), ("pond_type", "TEXT")]
BP = [("dam_id", "TEXT"), ("flow_az", "REAL"), ("dir_conf", "TEXT"), ("dir_method", "TEXT")]
AUTO = {"DWR-1": (100.0, 200.0), "DWR-2": (1100.0, 200.0), "DWR-3": (2100.0, 200.0)}


def dams(step, ids):
    p = wf.path(work, step, "OUT")
    _gpkg.write(p, {"dams": ("Point", DAM, [(("Point", (float(i), 0.0)), {"dam_id": d, "pond_type": "embankment pond"})
                                             for i, d in enumerate(ids)])})
    return p


def points(step, pts):
    p = wf.path(work, step, "OUTP")
    _gpkg.write(p, {"bp": ("Point", BP, [(("Point", xy), {"dam_id": d, "flow_az": 90.0, "dir_conf": "medium",
                                                          "dir_method": "dam line"}) for d, xy in pts.items()])})
    return p


def tool(write):
    """A tool of the provider (wrapped as every tool is) whose run is `write()` -> {output: path}."""
    class Tool(object):
        def name(self):
            return "stand_in"

        def processAlgorithm(self, params, context, feedback):
            return write()
    fb = QgsProcessingFeedback()
    provider._with_manifest(Tool)().processAlgorithm({}, QgsProcessingContext(), fb)
    return fb


def row(path, did):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    try:
        t = con.execute("SELECT table_name FROM gpkg_contents").fetchone()[0]
        r = con.execute('SELECT * FROM "{}" WHERE dam_id = ?'.format(t), (did,)).fetchone()
        return dict(r, xy=rv._gpkg_point_xy(r["geom"])) if r else None
    finally:
        con.close()


try:
    ids = sorted(AUTO)
    d1, d3, b4 = dams("1", ids), dams("3", ids), points("4", AUTO)

    # a run with no decision yet leaves the layers alone
    fb = tool(lambda: {"OUTP": points("4", AUTO)})
    assert row(b4, "DWR-1")["xy"] == AUTO["DWR-1"] and "rev_decision" not in row(d1, "DWR-1") and not fb.warnings

    rv.decide(work, "DWR-1", "move_breach", "350.5, 420.25", "JD")
    rv.decide(work, "DWR-2", "exclude", "", "JD", "breached in 2019")
    assert row(b4, "DWR-1")["xy"] == (350.5, 420.25)

    # 1. step 4 runs again: the reviewed point, not the automatic one
    fb = tool(lambda: {"OUTP": points("4", AUTO)})
    r = row(b4, "DWR-1")
    assert r["xy"] == (350.5, 420.25), ("the breach point went back to the automatic one", r["xy"])
    assert r["dir_conf"] == "reviewed" and r["dir_method"] == "reviewer", r
    assert row(b4, "DWR-3")["xy"] == AUTO["DWR-3"] and row(b4, "DWR-3")["dir_conf"] == "medium"
    assert not fb.warnings, fb.warnings
    # the manifest was written after that: the step is not out of date by its own output
    from nd_dam_screening.core import manifest as mf
    m = mf.read(mf.manifest_path_for(b4))
    assert m["outputs"]["OUTP"]["sha256"] == mf._digest(b4)["sha256"]

    # 2. steps 1 and 3 run again: the dam stays excluded, with who and why
    for step in ("1", "3"):
        tool(lambda: {"OUT": dams(step, ids)})
        r = row(wf.path(work, step, "OUT"), "DWR-2")
        assert r["rev_decision"] == "exclude" and r["rev_by"] == "JD" and r["rev_note"] == "breached in 2019", (step, r)
        assert row(wf.path(work, step, "OUT"), "DWR-3")["rev_decision"] is None

    # 3. an accept after a move keeps the moved point; a note after an exclusion keeps the exclusion
    rv.decide(work, "DWR-1", "accept", "", "JD")
    rv.decide(work, "DWR-2", "note", "", "AB", "see the 2024 imagery")
    assert row(d1, "DWR-2")["rev_decision"] == "exclude" and row(d1, "DWR-2")["rev_note"] == "see the 2024 imagery"
    tool(lambda: {"OUTP": points("4", AUTO)})
    tool(lambda: {"OUT": dams("1", ids)})
    assert row(b4, "DWR-1")["xy"] == (350.5, 420.25)
    assert row(d1, "DWR-1")["rev_decision"] == "accept" and row(d1, "DWR-2")["rev_decision"] == "exclude"
    assert rv.excluded_ids(work) == ["DWR-2"]

    # 4. the pond type, in step 16's layer and in the merged one
    dams("16", ["POND-1"])
    rv.decide(work, "POND-1", "set_type", "dugout", "JD")
    for step in ("16", "18"):
        tool(lambda: {"OUT": dams(step, ["POND-1"])})
        r = row(wf.path(work, step, "OUT"), "POND-1")
        assert r["pond_type"] == "dugout" and r["rev_decision"] == "set_type", (step, r)
    for step in ("16", "18"):
        os.remove(wf.path(work, step, "OUT"))
    fb = tool(lambda: {"OUT": dams("1", ids)})

    # 5. what cannot be put back is said. The pond is gone:
    assert any("POND-1" in w and "pond type set by the reviewer" in w and "not in" in w for w in fb.warnings), fb.warnings
    #    the dam is gone from the new breach points
    fb = tool(lambda: {"OUTP": points("4", {"DWR-3": AUTO["DWR-3"]})})
    assert any("DWR-1" in w and "breach point" in w for w in fb.warnings), fb.warnings
    #    the reviewer's point is more than 5 km from where the dam is now: not used, and the dam is flagged
    fb = tool(lambda: {"OUTP": points("4", dict(AUTO, **{"DWR-1": (90000.0, 200.0)}))})
    r = row(b4, "DWR-1")
    assert r["xy"] == (90000.0, 200.0) and r["dir_conf"] == "low" and "not applied" in r["dir_method"], r
    assert any("DWR-1" in w and "refused" in w for w in fb.warnings), fb.warnings
    #    a layer that cannot be written
    def broken():
        p = wf.path(work, "4", "OUTP")
        with open(p, "w") as fh:
            fh.write("x")
        return {"OUTP": p}
    fb = tool(broken)
    assert any("4_breach_points.gpkg" in w for w in fb.warnings), fb.warnings

    # 6. a file of the same name outside a work folder with a log is not touched
    other = os.path.join(base, "other")
    os.makedirs(other)
    shutil.copyfile(points("4", AUTO), os.path.join(other, "4_breach_points.gpkg"))
    fb = tool(lambda: {"OUTP": os.path.join(other, "4_breach_points.gpkg")})
    assert row(os.path.join(other, "4_breach_points.gpkg"), "DWR-1")["xy"] == AUTO["DWR-1"] and not fb.warnings
    print("OK (review decisions survive a rerun)")
finally:
    shutil.rmtree(base, ignore_errors=True)
