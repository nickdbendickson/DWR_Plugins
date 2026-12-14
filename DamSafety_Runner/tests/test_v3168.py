"""3.168.0: easier one-dam setup (the 2026-12-14 walk of Start here, the wizard, a run and
Classify in a running QGIS).

* the wizard fills Dam ID as DWR-<number>, passes the scan's dam lines, the engine and the
  Final run tick, and says when the cell is finer than the DEM;
* the sample dam's 6 h quick try headlines QUICK TRY, not FAIL, when only the clock cap set
  the extent / spreading checks off;
* the dam search matches the NID ID and the DWR number;
* the Boann ACC wording no longer calls it LISFLOOD-FP's scheme.

No QGIS, no model run."""
import os
import shutil
import tempfile

from nd_breach_runner import wizard_logic as wl
from nd_breach_runner.core import lisflood, run_health as rh, workflow
from nd_breach_runner.tests.registry import test


@test
def v3168_dwr_dam_id_names_the_folder_like_the_sample():
    for v in (2801, "2801", "02801", 2801.0, "2801.0", "DWR-2801", "dwr_2801"):
        assert wl.dwr_dam_id(v) == "DWR-2801", v
    assert wl.dwr_dam_id("ND00199") == "ND00199"
    assert wl.dwr_dam_id(None) == ""


@test
def v3168_wizard_passes_dam_lines_engine_and_final_run():
    a = wl.default_answers()
    a.update(dam={"DAM_ID": "DWR-2801"}, dem_id="dem", dams_folder="/d",
             dam_lines="/pack/dwr/DWR_dam_lines.gpkg", structure_id=2801, engine=2,
             final_run=True)
    p = wl.build_rundam_params(a)
    assert p["DAM_LINES"] == "/pack/dwr/DWR_dam_lines.gpkg"
    assert p["STRUCTURE_ID"] == "2801"
    assert p["FLOOD_ENGINE"] == 2 and p["FINAL_RUN"] is True
    b = wl.default_answers()
    b.update(dam={"DAM_ID": "X"}, dem_id="dem")
    q = wl.build_rundam_params(b)
    assert "DAM_LINES" not in q and "FINAL_RUN" not in q and q["FLOOD_ENGINE"] == 1


@test
def v3168_engine_choices_are_the_tool_engines():
    from nd_breach_runner import algorithms as alg
    for i, label in wl.ENGINE_CHOICES:
        assert 0 <= i < len(alg.FLOOD_ENGINES_TEXT), i
        word = label.split(",")[0].split(" (")[0]
        assert word.split()[0] in alg.FLOOD_ENGINES_TEXT[i], (i, label, alg.FLOOD_ENGINES_TEXT[i])


@test
def v3168_dem_cell_note_only_when_the_cell_is_finer_than_the_dem():
    assert wl.dem_cell_note(10, 4).startswith("The DEM has 10 m cells")
    assert "6 times" in wl.dem_cell_note(10, 4)
    assert wl.dem_cell_note(1, 4) == "" and wl.dem_cell_note(4, 4) == ""
    assert wl.dem_cell_note(None, 4) == "" and wl.dem_cell_note(0, 4) == ""


def _health(statuses):
    return {"status": "fail" if "fail" in statuses.values() else "warn",
            "checks": [{"name": n, "status": s, "text": "t"} for n, s in statuses.items()]}


@test
def v3168_quick_try_headline_only_for_clock_cap_checks():
    h = _health({"volume balance": "pass", "extent": "fail", "spreading": "warn"})
    assert "QUICK TRY" in rh.card_line(h, quick_try=True)
    assert "QUICK TRY" not in rh.card_line(h)
    banner = rh.banner_lines(h, quick_try=True)
    if banner:
        assert banner[0] == rh.QUICK_TRY_HEAD and "NOT RELIABLE" not in "\n".join(banner)
    worse = _health({"volume balance": "fail", "extent": "fail"})
    assert "QUICK TRY" not in rh.card_line(worse, quick_try=True)
    assert rh.QUICK_TRY_HEAD not in rh.banner_lines(worse, quick_try=True)


@test
def v3168_quick_try_is_the_sample_folder_and_a_short_clock():
    class St(object):
        sim_max_hr = 6.0
    tmp = tempfile.mkdtemp()
    try:
        model = os.path.join(tmp, "DWR-2801", "model")
        os.makedirs(model)
        assert not workflow._quick_try(model, St())
        open(os.path.join(tmp, "DWR-2801", "sample.json"), "w").write("{}")
        assert workflow._quick_try(model, St())
        St.sim_max_hr = 48.0
        assert not workflow._quick_try(model, St())
    finally:
        shutil.rmtree(tmp)


@test
def v3168_dam_search_matches_nid_id_and_dwr_number():
    from nd_breach_runner import suite_dams as SD
    assert SD.name_matches("absar", "Absaraka Dam", 2801)
    assert SD.name_matches("2801", "Absaraka Dam", 2801.0)
    assert SD.name_matches("dwr-2801", "Absaraka Dam", "2801")
    assert SD.name_matches("nd00199", "Absaraka Dam", 2801, "ND00199")
    assert not SD.name_matches("280", "Absaraka Dam", 2801)
    assert not SD.name_matches("zzz", "Absaraka Dam", 2801, "ND00199")


@test
def v3168_boann_acc_is_not_called_lisflood_fp_scheme():
    for t in (lisflood.engine_label(lisflood.GPU_EXE), lisflood.describe_exe(lisflood.GPU_EXE)):
        assert "NOT LISFLOOD-FP" in t and "8.3's ACC" not in t, t
    import inspect
    src = inspect.getsource(workflow)
    assert "confirm a final hazard classification with a LISFLOOD-FP run" not in src
    assert "Run now" in wl.finish_text({}) and "Open the tool" in wl.finish_text({"open_tool": 1})


@test
def v3168_every_runner_result_has_a_style():
    """Core 1.23.0: WSE, model terrain, the DEM edits and the polygon layers were grey or one
    colour; each now has a style (an elevation is stretched over the layer's own range)."""
    from nd_breach_runner import suite_styles as SS
    want = {"WSE (Max).tif": SS.DYNAMIC_WSE, "Baseline WSE (Max).tif": SS.DYNAMIC_WSE,
            "Model Terrain (LISFLOOD).tif": SS.DYNAMIC_TERRAIN,
            "DWR-2801_dem_edits.tif": "dem_edits.qml",
            "Flood Polygons (Max Depth).geojson": "depth_classes.qml",
            "Velocity Polygons.geojson": "velocity_classes.qml",
            "Arrival Zones.geojson": "arrival_zones.qml",
            "Water Body Mask.geojson": "water_mask.qml",
            "Breach Products.gpkg|layername=arrival_zones": "arrival_zones.qml",
            "Breach Products.gpkg|layername=flow_path": "flow_path.qml",
            "Breach Products.gpkg|layername=max_depth_classes": "depth_classes.qml",
            "Breach Products.gpkg|layername=dem_edits": "dem_edits_areas.qml",
            "0_data_package.gpkg|layername=arrival_zones": None}
    for name, qml in want.items():
        assert SS.style_for_path("/d/DWR-2801/" + name) == qml, (name, SS.style_for_path(name))
        if qml and not qml.startswith("dynamic:"):
            assert qml in SS.available(), qml


@test
@test
def v3168_nid_dam_id_finds_its_structure_id():
    """Bugbot on #748: a NID Dam ID (ND00199) is looked up in the DWR dams, as the batch does."""
    from nd_breach_runner.core import dwr_lines
    assert [k for k, _h in dwr_lines.structure_ids("ND00199", nid_lookup=lambda n: "2801")] == ["2801"]
    assert dwr_lines.id_field_of(["fid", "Structure_"]) == "Structure_"


@test
def v3168_quick_try_report_end_to_end_from_the_sample_folder():
    """The sample's report as run_dam writes it: _quick_try(model_dir, st) decides (a sample.json
    beside the model folder and a clock of 6 h or less), the run report records it as
    quick_try, and render_report headlines QUICK TRY instead of "NOT RELIABLE FOR A SUBMITTAL"
    when only the extent and spreading checks fail. A report with a real problem, or from a
    folder that is not the sample, keeps FAIL. (run_dam itself is not run here.)"""
    import copy
    from nd_breach_runner.tests.test_culvert_match import _MIN_REPORT

    class St(object):
        sim_max_hr = 6.0

    def report(**kw):
        r = copy.deepcopy(_MIN_REPORT)
        r["cut_off"] = {"reason": "duration cap"}
        r["lisflood_runs"][0]["spread"] = {"still_spreading": True}
        r.update(kw)
        r["health"] = rh.assess(r)
        return r

    tmp = tempfile.mkdtemp()
    try:
        model = os.path.join(tmp, "DWR-2801", "_breach_model")
        os.makedirs(model)
        open(os.path.join(tmp, "DWR-2801", "sample.json"), "w").write("{}")
        quick = workflow._quick_try(model, St())
        assert quick is True
        md = workflow.render_report(report(quick_try=quick))
        assert "QUICK TRY" in md and "NOT RELIABLE FOR A SUBMITTAL" not in md, md[:600]
        assert "extent" in md.split("## Result")[0], md[:600]
        # the same flood in a folder that is not the sample, or with a long clock: FAIL as before
        other = os.path.join(tmp, "DWR-9999", "_breach_model")
        os.makedirs(other)
        md = workflow.render_report(report(quick_try=workflow._quick_try(other, St())))
        assert "QUICK TRY" not in md and "NOT RELIABLE FOR A SUBMITTAL" in md, md[:600]
        St.sim_max_hr = 48.0
        md = workflow.render_report(report(quick_try=workflow._quick_try(model, St())))
        assert "QUICK TRY" not in md and "NOT RELIABLE FOR A SUBMITTAL" in md, md[:600]
        # a real problem in a sample run is still a FAIL: mass balance off
        St.sim_max_hr = 6.0
        r = report(quick_try=True)
        r["lisflood_runs"][0]["stats"]["max_volume_error_pct"] = 3.0
        r["health"] = rh.assess(r)
        md = workflow.render_report(r)
        assert "QUICK TRY" not in md and "NOT RELIABLE FOR A SUBMITTAL" in md, md[:600]
        # the health status itself stays fail: only its wording changes
        assert report(quick_try=True)["health"]["status"] == "fail"
    finally:
        shutil.rmtree(tmp)
