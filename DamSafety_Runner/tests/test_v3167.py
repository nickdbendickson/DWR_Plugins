"""Runner 3.167.0: the first domain is sized from the breach volume, max_extent_mi caps the first
domain too, a flagged edge moves out in proportion to the volume that left through it, and the
single-dam command line 'run' reads layers.dam_lines as 'batch' does.

Absaraka ND00199 (Boann ACC, 1,613 ac-ft): runs started on 16 mi / 6.1 mi grew 3 mi per edge per
pass, took 98 and 164 min on 2 and 3 passes and still lost 20.8 % and 13 % of the volume east;
a run started on 48 mi / 8 mi finished in one 61 min pass with every edge dry. Tiny synthetic
inputs only; the end-to-end tests use the built-in screening engine on the synthetic valley."""
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import domain_sizing as D
from nd_breach_runner.core.units import ACFT, MILE
from nd_breach_runner.tests.registry import test

ABSARAKA_ACFT = 1612.59          # run_report.json hydrograph.volume_acft of the three Absaraka runs


class _St(object):
    """The settings the sizing reads."""
    def __init__(self, **kw):
        self.initial_length_mi, self.half_width_mi, self.max_extent_mi = 4.0, 1.0, 40.0
        self.initial_length_auto = self.half_width_auto = False
        self.first_domain_depth_ft = D.DEPTH_FT
        self.__dict__.update(kw)


# ------------------------------------------------------------------ the first domain ----------
@test
def v3167_first_domain_from_the_breach_volume_absaraka():
    r = D.first_domain(ABSARAKA_ACFT * ACFT, max_extent_mi=40.0)
    # 1,612.6 ac-ft over 0.4 ft = 4,031 ac (the Absaraka runs flooded 4,177 to 4,377 ac at 0.1 ft)
    assert abs(r["area_ac"] - 4031.5) < 1.0, r
    assert abs(r["reach_mi"] - 25.1) < 0.1, r           # sqrt(area x 100)
    assert abs(r["length_mi"] - 37.6) < 0.1 and abs(r["half_width_mi"] - 7.5) < 0.05, r
    assert not r["capped"] and "1,613 ac-ft" in r["basis"] and "0.4 ft" in r["basis"], r
    # the three Absaraka runs: 16 mi / 6.1 mi lost 13 to 21 % east; 48 mi / 8 mi (a trace of 48 mi,
    # a domain of 39.9 x 24.5 mi) held the flood, which reached 23.9 mi east of the dam. This
    # estimate is longer than the 16 mi runs and a little shorter than the 48 mi run, with a
    # half-width of 7.5 mi next to the run's 8 mi.
    assert 16.0 < r["length_mi"] < 48.0 and 6.1 < r["half_width_mi"] < 8.0
    # deterministic
    assert D.first_domain(ABSARAKA_ACFT * ACFT, max_extent_mi=40.0) == r


@test
def v3167_first_domain_floors_grows_with_volume_and_is_held_to_the_cap():
    tiny = D.first_domain(7.0 * ACFT, max_extent_mi=20.0)          # DWR-4031: 7 ac-ft
    assert tiny["length_mi"] == 4.0 and tiny["half_width_mi"] == 1.0, tiny      # the dialog's floor
    assert D.first_domain(0.0)["length_mi"] == 4.0 and D.first_domain(None)["length_mi"] == 4.0
    prev = 0.0
    for v in (50.0, 100.0, 375.0, 756.0):
        r = D.first_domain(v * ACFT)
        assert r["length_mi"] > prev and r["half_width_mi"] >= 1.0, (v, r)
        prev = r["length_mi"]
    # a shallower nominal depth, a bigger area, a longer reach
    assert (D.first_domain(375 * ACFT, depth_ft=0.2)["length_mi"]
            > D.first_domain(375 * ACFT, depth_ft=0.4)["length_mi"]
            > D.first_domain(375 * ACFT, depth_ft=1.0)["length_mi"])
    big = D.first_domain(ABSARAKA_ACFT * ACFT, max_extent_mi=20.0)  # the default cap
    assert big["capped"] and big["length_mi"] == 25.0 and big["half_width_mi"] == 6.0, big
    assert "held to the largest domain" in big["basis"]


@test
def v3167_a_size_the_user_gave_is_never_replaced():
    v = ABSARAKA_ACFT * ACFT
    # nothing left out: as written, nothing estimated
    L, W, info = D.resolve_first_domain(_St(initial_length_mi=16.0, half_width_mi=6.1), v)
    assert (L, W, info) == (16.0, 6.1, None)
    # a number kept, the other estimated
    L, W, info = D.resolve_first_domain(
        _St(initial_length_mi=48.0, half_width_mi=8.0, half_width_auto=True), v)
    assert L == 48.0 and abs(W - 7.5) < 0.05 and info["length_from"] == "setting" \
        and info["half_width_from"] == "estimate", (L, W, info)
    L, W, info = D.resolve_first_domain(_St(initial_length_auto=True, half_width_mi=8.0), v)
    assert abs(L - 37.6) < 0.1 and W == 8.0 and info["half_width_from"] == "setting"
    # both left out
    L, W, info = D.resolve_first_domain(_St(initial_length_auto=True, half_width_auto=True), v)
    assert abs(L - 37.6) < 0.1 and abs(W - 7.5) < 0.05 and info["used_length_mi"] == L
    # the library's settings never estimate unless told to
    from nd_breach_runner.core import workflow
    s = workflow.RunSettings()
    assert s.initial_length_auto is False and s.half_width_auto is False
    assert s.proportional_growth is True


# ------------------------------------------------------------- the first domain's cap ----------
@test
def v3167_cap_bounds_holds_the_dam_and_the_trace_and_leaves_small_domains_alone():
    cap = 40.0 * MILE
    cs = 10.0
    dam, inflow = (622352.0, 5204572.0), (622485.0, 5204660.0)
    # a trace that winds 43 mi east and south: with 8 mi each side the domain would be 59 mi wide
    path = [(622485.0 + t * 70000.0, 5204660.0 - t * 12000.0 - 4000.0 * np.sin(6 * t))
            for t in np.linspace(0, 1, 400)]
    xs = [p[0] for p in path]
    ys = [p[1] for p in path]
    W = 8.0 * MILE
    b0 = (min(xs) - W, min(ys + [dam[1]]) - W, max(xs) + W, max(ys + [dam[1]]) + W)
    b0 = tuple(np.floor(np.array(b0) / cs) * cs)
    assert (b0[2] - b0[0]) > cap, "the test domain must be over the cap"
    b, cut = D.cap_bounds(b0, cap, [dam, inflow], path, cs, 0.05 * cap)
    assert cut == ["E-W"], cut
    assert b[2] - b[0] <= cap + 1e-6 and b[2] - b[0] >= cap - cs - 1e-6, b[2] - b[0]
    assert b[1] == b0[1] and b[3] == b0[3]                      # the other axis was in the cap
    assert b[0] <= dam[0] - 0.05 * cap + 1e-6, "the dam keeps its margin on the upstream side"
    assert b[0] >= b0[0] and b[2] <= b0[2], "a window inside the original domain"
    assert (b[0] - b0[0]) % cs == 0, "on the cell lattice"
    # the window holds the downstream trace as far as the cap allows
    inside = sum(1 for x in xs if b[0] <= x <= b[2])
    assert inside >= 0.7 * len(xs), inside
    # both axes over
    b2, cut2 = D.cap_bounds((0.0, 0.0, 100000.0, 90000.0), 50000.0, [(10000.0, 5000.0)],
                            [(10000.0 + i * 500.0, 5000.0 + i * 400.0) for i in range(100)], 10.0,
                            1000.0)
    assert cut2 == ["E-W", "N-S"] and b2[2] - b2[0] == 50000.0 and b2[3] - b2[1] == 50000.0, b2
    assert b2[0] <= 9000.0 and b2[1] <= 4000.0, b2
    # within the cap, or no cap: the bounds come back as given
    assert D.cap_bounds(b0, 100.0 * MILE, [dam], path, cs, 0.0) == (tuple(map(float, b0)), [])
    assert D.cap_bounds(b0, 0, [dam], path, cs, 0.0)[1] == []
    assert D.cap_bounds(b0, None, [dam], path, cs, 0.0)[1] == []
    # deterministic
    assert D.cap_bounds(b0, cap, [dam, inflow], path, cs, 0.05 * cap) == (b, cut)


def _run_dam(tmp, **kw):
    """run_dam on the synthetic valley with the built-in engine (a few seconds); the report."""
    from nd_breach_runner.core import breach as br
    from nd_breach_runner.core import lisflood as lf
    from nd_breach_runner.core import workflow
    from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer, valley
    d = dict(cell_size_m=20.0, initial_length_mi=0.5, half_width_mi=0.3, max_extent_mi=6.0,
             expand_step_mi=0.25, max_iterations=6, lisflood_exe=lf.BUILTIN_EXE, threads=1)
    d.update(kw)
    st = workflow.RunSettings(**d)
    dm = br.DamData(dam_id="T1", dam_height_ft=25.0, storage_top_acft=500.0, top_of_dam_ft=1850.0,
                    surface_area_top_ac=60.0)
    logs = []
    r = workflow.run_dam(dm, (0.0, 0.0), st, SyntheticTerrain(valley), npy_writer,
                         os.path.join(tmp, "T1"), None, lambda *a: None, logs.append)
    with open(r.report_json) as fh:
        return json.load(fh), logs


@test
def v3167_the_first_domain_obeys_max_extent_in_a_run():
    tmp = tempfile.mkdtemp()
    try:
        # a 3 mi trace with a 1 mi half-width is a 5 mi domain; the cap is 1 mi
        rep, logs = _run_dam(tmp, initial_length_mi=3.0, half_width_mi=1.0, max_extent_mi=1.0,
                             max_iterations=2)
        first = rep["lisflood_runs"][0]
        assert max(first["size_mi"]) <= 1.0, first["size_mi"]
        assert rep["first_domain_cut_to_max_extent"]["axes"] == ["E-W", "N-S"], rep
        warns = " ".join(rep["warnings"])
        assert "The first domain was cut to the largest domain (1 mi" in warns, warns
        assert "it would have been 5 mi" in warns, warns
        b = first["bounds"]                       # the dam (0, 0) and the inflow point are inside
        assert b[0] < 0.0 < b[2] and b[1] < 0.0 < b[3], b
        assert len(rep["lisflood_runs"]) == 1 and "TRUNCATED" in warns, warns     # no room to grow
        # the cap off (0): as before, the 5 mi domain
        rep0, _l = _run_dam(tmp, initial_length_mi=3.0, half_width_mi=1.0, max_extent_mi=0,
                            max_iterations=1)
        assert max(rep0["lisflood_runs"][0]["size_mi"]) > 3.0, rep0["lisflood_runs"][0]["size_mi"]
        assert "first_domain_cut_to_max_extent" not in rep0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@test
def v3167_an_unsized_first_domain_is_estimated_in_a_run():
    tmp = tempfile.mkdtemp()
    try:
        rep, logs = _run_dam(tmp, initial_length_auto=True, half_width_auto=True,
                             max_extent_mi=3.0, max_iterations=1)
        fd = rep["first_domain"]
        assert fd["length_from"] == "estimate" and fd["half_width_from"] == "estimate", fd
        assert fd["volume_acft"] > 400.0 and fd["capped"], fd     # 500 ac-ft on a 3 mi cap
        assert fd["length_mi"] == 3.75 and fd["half_width_mi"] == 0.9, fd
        assert max(rep["lisflood_runs"][0]["size_mi"]) <= 3.0
        assert any(l.startswith("First domain sized from the breach volume") for l in logs), logs
        # a size given: nothing estimated, no entry
        rep2, _l = _run_dam(tmp, initial_length_mi=0.5, half_width_mi=0.3, max_iterations=1)
        assert "first_domain" not in rep2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------------ growth --------------
@test
def v3167_a_flagged_edge_moves_out_with_the_volume_that_left_through_it():
    step = 3.0 * MILE
    dam = (0.0, 0.0)
    # Absaraka run 2, pass 1: the east edge 14.6 mi from the dam took 22.7 % of the volume;
    # the flood went on to 23.9 mi (9.3 mi more) -> 9.8 mi
    V = ABSARAKA_ACFT * ACFT
    b = (-12.9 * MILE, -8.7 * MILE, 14.6 * MILE, 8.7 * MILE)
    s = D.growth_steps(["E"], b, dam, step, V, {"E": 0.227 * V})
    assert abs(s["E"] / MILE - 9.8) < 0.2, s["E"] / MILE
    # pass 2: 20.8 % through an edge 17.6 mi out -> the 15 mi ceiling is not reached, > the old 3 mi
    b2 = (-12.9 * MILE, -8.7 * MILE, 17.6 * MILE, 8.7 * MILE)
    s2 = D.growth_steps(["E"], b2, dam, step, V, {"E": 0.208 * V})
    assert 3.0 < s2["E"] / MILE < 15.0, s2
    # little leaving: the fixed step (the floor); an edge the depth rule flagged with nothing
    # known to have left: the fixed step; a huge share: the ceiling (5 x the step)
    assert D.growth_steps(["E"], b, dam, step, V, {"E": 0.01 * V})["E"] == step
    assert D.growth_steps(["E", "N"], b, dam, step, V, {})["N"] == step
    assert D.growth_steps(["E"], b, dam, step, V, None)["E"] == step
    assert D.growth_steps(["E"], b, dam, step, V, {"E": 0.9 * V})["E"] == 5.0 * step
    assert D.growth_steps(["E"], b, dam, step, V, {"E": 0.9 * V}, max_step_factor=2.0)["E"] \
        == 2.0 * step
    # each edge by its own share, measured from its own distance to the dam
    two = D.growth_steps(["E", "S"], b, dam, step, V, {"E": 0.3 * V, "S": 0.05 * V})
    assert two["E"] > two["S"] >= step
    # in proportion: a bigger share never moves an edge less
    prev = 0.0
    for f in (0.02, 0.05, 0.1, 0.2, 0.3, 0.5):
        e = D.growth_steps(["E"], b, dam, step, V, {"E": f * V})["E"]
        assert e >= prev
        prev = e
    # where the volume came from: the share of each edge x what left the model
    ev = D.edge_volumes({"E": 0.7, "N": 0.3, "S": 0.0, "W": 0.0}, 100.0, 20.0, V)
    assert abs(ev["E"] - 70.0 * ACFT) < 1e-6 and abs(ev["N"] - 30.0 * ACFT) < 1e-6, ev
    ev = D.edge_volumes({"E": 1.0, "N": 0.0, "S": 0.0, "W": 0.0}, None, 20.0, V)
    assert abs(ev["E"] - 0.2 * V) < 1e-6, ev
    assert D.edge_volumes({"E": 1.0}, 0.0, 0.0, V) == {} and D.edge_volumes({}, 5.0, 1.0, V) == {}


@test
def v3167_growth_stops_at_the_cap_instead_of_past_it():
    mi = MILE
    b = (0.0, 0.0, 20.0 * mi, 10.0 * mi)
    nb, capped, moved = D.grow_bounds(b, {"E": 3.0 * mi}, 26.0 * mi, 10.0)
    assert nb[2] == 23.0 * mi and not capped and moved
    nb, capped, moved = D.grow_bounds(b, {"E": 9.8 * mi}, 26.0 * mi, 10.0)
    assert capped and moved and 25.99 * mi < nb[2] - nb[0] <= 26.0 * mi, nb         # to the cap
    assert nb[1] == b[1] and nb[3] == b[3]
    # two edges of one axis share what room is left in proportion to their steps
    nb, capped, moved = D.grow_bounds(b, {"E": 6.0 * mi, "W": 3.0 * mi}, 26.0 * mi, 10.0)
    assert capped and nb[2] - nb[0] <= 26.0 * mi and (nb[2] - b[2]) > 2 * (b[0] - nb[0]) * 0.99
    # already at the cap: nothing moves (the loop stops, as it did when the next domain was over)
    full = (0.0, 0.0, 26.0 * mi, 10.0 * mi)
    nb, capped, moved = D.grow_bounds(full, {"E": 3.0 * mi}, 26.0 * mi, 10.0)
    assert nb == full and capped and not moved
    # no cap: the whole step; a step on the other axis is not held by this one
    nb, capped, moved = D.grow_bounds(full, {"E": 3.0 * mi, "N": 1.0 * mi}, None, 10.0)
    assert nb[2] == 29.0 * mi and nb[3] == 11.0 * mi and not capped
    nb, capped, moved = D.grow_bounds(full, {"E": 3.0 * mi, "N": 1.0 * mi}, 26.0 * mi, 10.0)
    assert nb[2] == full[2] and nb[3] == 11.0 * mi and moved


@test
def v3167_growth_in_a_run_is_proportional_and_stops_at_the_cap():
    tmp = tempfile.mkdtemp()
    try:
        rep, logs = _run_dam(tmp, max_extent_mi=2.0, max_iterations=6)
        runs = rep["lisflood_runs"]
        step_mi = 0.25
        assert runs[0]["edges_over_tolerance"] == ["E"], runs[0]
        g = runs[0]["growth_mi"]["E"]
        assert g > step_mi and g <= 5 * step_mi + 1e-9, g          # a share of 89 %: the ceiling
        assert runs[0]["edge_volume_pct"]["E"] > 50.0, runs[0]["edge_volume_pct"]
        assert max(runs[-1]["size_mi"]) <= 2.0, runs[-1]["size_mi"]  # never past the cap
        # fewer passes than the fixed step takes to get as far
        fixed, _l = _run_dam(tmp, max_extent_mi=2.0, max_iterations=6, proportional_growth=False)
        assert "growth_mi" not in fixed["lisflood_runs"][0]
        grown = lambda r: max(max(x["size_mi"]) for x in r["lisflood_runs"])
        assert len(runs) <= len(fixed["lisflood_runs"]) and grown(rep) >= grown(fixed) - 0.3
        assert any(l.startswith("Edges move out: E ") and "% of the breach volume left through it" in l
                   for l in logs), logs
        assert any(l.endswith("; extending.") for l in logs), logs
        warns = " ".join(rep["warnings"])
        assert "TRUNCATED" in warns and "(2 mi)" in warns, warns
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ the command line ----------
@test
def v3167_cli_leaves_the_first_domain_to_the_estimate_unless_set():
    from nd_breach_runner.tests import test_cli as tc
    c = tc.cli()
    with tc.Tmp() as d:
        p, cfg = tc.base_config(d)
        opts = c.build_parser().parse_args(["preflight", p, "--lisflood", "builtin"])

        def settings(**model):
            cfg["model"] = dict({"cell_size_m": 20.0, "max_iterations": 1, "threads": 1}, **model)
            tc.dump(p, cfg)
            return c.build_settings(c.load_config(p), opts, need_models=False)
        st = settings()                                       # both left out
        assert st.initial_length_auto and st.half_width_auto, st.__dict__
        assert st.initial_length_mi == 4.0 and st.half_width_mi == 1.0     # the floors
        st = settings(initial_length_mi=None, half_width_mi=None)          # null = left out
        assert st.initial_length_auto and st.half_width_auto
        assert st.initial_length_mi == 4.0 and st.half_width_mi == 1.0
        st = settings(initial_length_mi=48.0, half_width_mi=8.0)           # as written
        assert not st.initial_length_auto and not st.half_width_auto
        assert st.initial_length_mi == 48.0 and st.half_width_mi == 8.0
        st = settings(initial_length_mi=4.0)                               # 4 is a number
        assert not st.initial_length_auto and st.half_width_auto and st.initial_length_mi == 4.0
        st = settings(half_width_mi=2.5, first_domain_depth_ft=1.0, proportional_growth=False,
                      expand_max_step_factor=2.0)
        assert st.half_width_mi == 2.5 and not st.half_width_auto and st.initial_length_auto
        assert st.first_domain_depth_ft == 1.0 and st.proportional_growth is False
        assert st.expand_max_step_factor == 2.0
        # the template still has the dialog's explicit 4 / 1: a template config is as written
        t = json.loads(c.template_text())
        assert t["model"]["initial_length_mi"] == 4.0 and t["model"]["half_width_mi"] == 1.0
        assert "first domain is sized from the breach volume" in t["model"]["_help"]


@test
def v3167_run_reads_layers_dam_lines_like_batch():
    from nd_breach_runner.tests import test_cli as tc
    from nd_breach_runner.tests import test_dwr_line_batch as TB
    c = tc.cli()
    own = [(205.0, -80.0), (205.0, 80.0)]
    root = tempfile.mkdtemp(prefix="ndbr_run_dl_")
    try:
        pack = TB._pack(root)

        def go(d, layers=None, batch=None, dam_id="DWR-2645", pack_on=False):
            p, cfg = tc.base_config(d)
            cfg["dem"]["crs"] = "EPSG:{}".format(TB.SRS)
            cfg["dam"].update({"dam_id": dam_id, "point": [200.0, 0.0]})
            cfg["scenario"] = {"type": "sunny"}
            if layers:
                cfg["layers"] = layers
            if batch:
                cfg["batch"] = batch
            tc.dump(p, cfg)
            calls = []

            def fake_run_dam(dam, dam_xy, st, *a, **k):
                calls.append({"xy": tuple(map(float, dam_xy)),
                              "line": getattr(dam, "crest_line_xy", None),
                              "info": getattr(dam, "_dam_line_info", None)})
                res = tc._FakeResult(dam.dam_id)
                res.folder, res.final, res.increment = d, {}, {}
                return res
            keep = c.workflow.run_dam
            c.workflow.run_dam = fake_run_dam
            ctx = TB._active_pack(pack) if pack_on else TB._no_pack()
            try:
                with ctx:
                    code, out, err = tc.run_cli("run", p, "--lisflood", "builtin")
            finally:
                c.workflow.run_dam = keep
            return code, calls, out, err

        # layers.dam_lines: the dam's line is the dam line, the point goes to its centre
        with tc.Tmp() as d:
            gj = os.path.join(d, "lines.geojson")
            tc.dump(gj, tc.fc([{"type": "Feature", "properties": {"structure_id": 2645},
                                "geometry": {"type": "LineString", "coordinates": own}}]))
            code, calls, out, err = go(d, layers={"dam_lines": gj})
        assert code == 0 and len(calls) == 1, (code, out, err)
        assert calls[0]["line"] == own and np.allclose(calls[0]["xy"], (205.0, 0.0)), calls
        assert "DWR dam lines: layers.dam_lines" in out, out
        assert "structure 2645" in out, out
        # batch.use_dwr_lines false turns it off for run as for batch
        with tc.Tmp() as d:
            gj = os.path.join(d, "lines.geojson")
            tc.dump(gj, tc.fc([{"type": "Feature", "properties": {"structure_id": 2645},
                                "geometry": {"type": "LineString", "coordinates": own}}]))
            code, calls, out, err = go(d, layers={"dam_lines": gj},
                                       batch={"use_dwr_lines": False})
        assert code == 0 and calls[0]["line"] is None and calls[0]["xy"] == (200.0, 0.0), calls
        # a layer with another dam's line: not used, the point stays
        with tc.Tmp() as d:
            gj = os.path.join(d, "lines.geojson")
            tc.dump(gj, tc.fc([{"type": "Feature", "properties": {"structure_id": 9999},
                                "geometry": {"type": "LineString", "coordinates": own}}]))
            code, calls, out, err = go(d, layers={"dam_lines": gj})
        assert code == 0 and calls[0]["line"] is None and calls[0]["xy"] == (200.0, 0.0), calls
        # no layer: 'run' is as before even where an offline pack holds the dam's line (the
        # pack is the batch's source only)
        with tc.Tmp() as d:
            code, calls, out, err = go(d, pack_on=True)
        assert code == 0 and calls[0]["line"] is None and calls[0]["xy"] == (200.0, 0.0), calls
        assert "DWR dam lines" not in out, out
    finally:
        shutil.rmtree(root, ignore_errors=True)
