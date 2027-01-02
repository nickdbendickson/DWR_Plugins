"""v3.7.0: a proposed embankment from dam.json is raised onto the grid the models read,
and the top-of-dam check looks for that crest rather than the highest hillside."""
import os
import tempfile

import numpy as np

from nd_breach_runner.core import conditioning as cond
from nd_breach_runner.core import workflow
from nd_breach_runner.core.grid import Grid
from nd_breach_runner.core.proposed import PHRASE, crest_check
from nd_breach_runner.tests.registry import test

FT = 0.3048


def _valley():
    n, cell = 80, 2.0
    x0, y0 = 20.0, 180.0
    xs = x0 + (np.arange(n) + 0.5) * cell
    ys = y0 - (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, ys)
    z = 100.0 + ((Y - 100.0) / 30.0) ** 2 * 8.0 + ((X - 100.0) / 40.0) ** 2 * 6.0
    # a hillside higher than the design crest, inside the old 30 m check
    z[38, 42] = 130.0
    g = Grid(z, x0, y0, cell)
    return g, X, Y


def _spec():
    return {
        "phrase": PHRASE, "crs": "EPSG:5070",
        "line_xy": [[100.0, 40.0], [100.0, 160.0]],
        "line_lonlat": [[-100.5, 46.9], [-100.4, 47.1]],
        "crest_m": 104.0, "crest_width_m": 12 * FT,
        "us_slope_h": 3.0, "ds_slope_h": 3.0, "upstream": "left",
        "crest_len_m": 40.0, "rim_kind": "contained",
    }


@test
def proposed_embankment_is_inserted_and_idempotent():
    g, X, Y = _valley()
    raw = g.data.copy()
    ed = cond.Edits(embankments=[cond.EmbankmentInsert(_spec())])
    out, _init, counts = ed.apply(g)
    assert counts["embankments:proposed embankment"] > 0
    assert np.array_equal(g.data, raw)          # the grid passed in is not the output
    z = out.masked()
    breach = (100.0, 100.0)
    crest_ft, err = crest_check(z, X, Y, breach, 104.0, 12 * FT)
    assert err is None and abs(crest_ft - 104.0 / FT) < 0.02, (crest_ft, err)
    # the hillside spike is still there, and it is not what the check reports
    assert np.nanmax(z) >= 130.0
    again, _, counts2 = cond.Edits(embankments=[cond.EmbankmentInsert(_spec())]).apply(out)
    assert counts2["embankments:proposed embankment"] == 0
    assert np.nanmax(np.abs(again.masked() - z)) < 1e-4


@test
def proposed_record_sets_the_edit_and_the_crest_length():
    d = tempfile.mkdtemp(prefix="propdam_")
    from nd_breach_runner.damsuite import dam_record as dr
    rec = dr.DamRecord(d)
    rec.set_many({"dam_id": "PROP-1", "height_ft": 13.1, "top_of_dam_ft": 341.2,
                  "dam_length_ft": 131.2, "storage_acft": 1.2}, "ndscreen", "0.14.0", note=PHRASE)
    rec.extra["proposed_embankment"] = _spec()
    rec.save()
    from nd_breach_runner.core import breach as br
    dam = br.DamData(dam_id="PROP-1", dam_height_ft=13.1, storage_top_acft=1.2,
                     top_of_dam_ft=341.2)
    st = workflow.RunSettings()
    warnings = []
    workflow.attach_proposed(st, d, dam, warnings, lambda m: None)
    assert st.edits is not None and len(st.edits.embankments) == 1
    assert abs(dam.crest_length_ft - 40.0 / FT) < 0.01
    assert PHRASE in warnings
    # an ordinary run does not grow a proposed key
    plain = workflow.RunSettings()
    assert "proposed" not in plain.as_dict()
    assert "embankments" not in workflow.key_settings(workflow.RunSettings(edits=cond.Edits()))["edits"]
    os_cleanup = d
    import shutil
    shutil.rmtree(os_cleanup)


@test
def sensitivity_and_monte_carlo_leave_the_dam_folders_run_alone():
    """Their base runs go to Sensitivity/Base and Probabilistic/Base, and every run still has
    the proposed embankment that only the dam folder's dam.json names."""
    from nd_breach_runner.core import probabilistic as pm
    from nd_breach_runner.core import sensitivity as sens
    from nd_breach_runner.damsuite import dam_record as dr
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    from nd_breach_runner.tests.test_v320 import _dam, _settings, fake_models
    d = tempfile.mkdtemp(prefix="propdam_")
    rec = dr.DamRecord(d)
    rec.extra["proposed_embankment"] = dict(
        _spec(), line_xy=[[0.0, -150.0], [0.0, 150.0]],
        crest_m=1850.0 * FT, crest_width_m=60.0)       # wider than the fake run's 50 m cells
    rec.save()
    keep = {"Depth (Max).tif": "the run of record", "Arrival Time.tif": "the run of record",
            os.path.join("_breach_model", "run_report.json"): "{}"}
    os.makedirs(os.path.join(d, "_breach_model"))
    for name, text in keep.items():
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
    with open(os.path.join(d, "dam.json"), "rb") as f:
        record = f.read()
    seen, run_dam = [], workflow.run_dam

    def watched(dam, xy, st, terrain_src, writer, folder, *a, **k):
        r = run_dam(dam, xy, st, terrain_src, writer, folder, *a, **k)
        seen.append((os.path.relpath(folder, d).replace(os.sep, "/"),
                     len(st.edits.embankments) if st.edits else 0, PHRASE in r.warnings))
        return r
    def settings():
        st = _settings(max_iterations=1, products=False)
        st.dam_record = {}                       # as the tools set it: run_dam writes dam.json
        return st
    workflow.run_dam = watched
    try:
        for _again in range(2):
            with fake_models():
                out = sens.run_sensitivity(
                    _dam(), (0.0, 0.0), settings(),
                    SyntheticTerrain(), npy_writer, d, cell_check=False,
                    cases=[sens.Case("Width x0.7", sens.GROUP_WIDTH, width_factor=0.7)])
                pm.run_probabilistic(
                    _dam(), (0.0, 0.0), settings(),
                    SyntheticTerrain(), npy_writer, d, spec=pm.ProbSpec(), n=pm.MIN_RUNS, seed=7)
    finally:
        workflow.run_dam = run_dam
    runs = ["Probabilistic/Runs/run_001", "Probabilistic/Runs/run_002"]      # reused the 2nd time
    base = ["Sensitivity/Base", "Sensitivity/Width_x0.7", "Probabilistic/Base"]
    assert pm.MIN_RUNS == 2 and [x[0] for x in seen] == base + runs + base, seen
    assert all(n == 1 and phrase for _f, n, phrase in seen), seen
    assert out.base.final["depth"].startswith(os.path.join(d, "Sensitivity", "Base"))
    assert PHRASE in out.warnings
    for name, text in keep.items():
        with open(os.path.join(d, name)) as f:
            assert f.read() == text, name
    with open(os.path.join(d, "dam.json"), "rb") as f:
        assert f.read() == record
    assert sorted(os.listdir(d)) == ["Arrival Time.tif", "Depth (Max).tif", "Probabilistic",
                                     "Sensitivity", "_breach_model", "dam.json"]
    for sub in ("Sensitivity", "Probabilistic"):
        assert not os.path.exists(os.path.join(d, sub, "Base", "dam.json")), sub


@test
def nested_near_dam_run_has_the_proposed_embankment():
    """Its runs go to Nested/, without the dam.json that names the embankment; the stand-in dam
    of the downstream run is not the proposed one (no design crest to check there)."""
    from nd_breach_runner.core import nested
    from nd_breach_runner.damsuite import dam_record as dr
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer
    from nd_breach_runner.tests.test_v320 import _dam, _settings
    d = tempfile.mkdtemp(prefix="propdam_")
    rec = dr.DamRecord(d)
    rec.extra["proposed_embankment"] = dict(
        _spec(), line_xy=[[0.0, -150.0], [0.0, 150.0]], crest_m=1850.0 * FT, crest_width_m=60.0)
    rec.save()
    wet = np.full((40, 150), 2.0)
    t = np.array([0.0, 1800.0, 7200.0])

    class Fine(object):
        plan, grid, base_si = object(), Grid(wet, -100.0, 200.0, 10.0, np.nan, ""), None
        final_si = {"depth": wet}
        gauges, gauges_base = {"interface": (t, np.array([0.0, 200.0, 0.0]))}, {}
        warnings, final, summary, t_ref_hr = [], {}, {}, 0.0

    class Stop(Exception):
        pass
    seen, run_dam = [], workflow.run_dam

    def watched(dam, xy, st, *a, **k):
        seen.append(st)
        if len(seen) == 2:
            raise Stop()
        return Fine
    workflow.run_dam = watched
    st = _settings()
    try:
        nested.run_nested(_dam(), (0.0, 0.0), st, SyntheticTerrain(), npy_writer, d,
                          fine_cell_m=10.0, reach_mi=0.8)
        raise AssertionError("no downstream run")
    except Stop:
        pass
    finally:
        workflow.run_dam = run_dam
    near, down = seen
    assert near.proposed["phrase"] == PHRASE and len(near.edits.embankments) == 1
    assert down.proposed is None
