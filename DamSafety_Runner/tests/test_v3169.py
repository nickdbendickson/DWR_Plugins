"""Runner 3.169.0: the first domain is sized from the breach volume and goes on past the trace's
end in the flow direction, max_extent_mi caps the first domain too, a flagged edge moves out in
proportion to the volume that left through it, the single-dam command line 'run' reads
layers.dam_lines as 'batch' does, the breach can go to the maximum section (breach_site "toe") or
the highest crest ("highest"), and 'batch' honours dam.inflow_point / dam.breach_point for one dam.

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
def v3169_first_domain_from_the_breach_volume_absaraka():
    r = D.first_domain(ABSARAKA_ACFT * ACFT, max_extent_mi=40.0)
    # 1,612.6 ac-ft over 0.4 ft = 4,031 ac (the Absaraka runs flooded 4,177 to 4,377 ac at 0.1 ft)
    assert abs(r["area_ac"] - 4031.5) < 1.0, r
    assert abs(r["reach_mi"] - 25.1) < 0.1, r           # sqrt(area x 100)
    assert abs(r["length_mi"] - 45.2) < 0.1 and abs(r["half_width_mi"] - 7.7) < 0.05, r
    assert not r["capped"] and "1,613 ac-ft" in r["basis"] and "0.4 ft" in r["basis"], r
    # the three Absaraka runs: 16 mi / 6.1 mi lost 13 to 21 % east; 48 mi / 8 mi (a trace of 48 mi,
    # a domain of 39.9 x 24.5 mi) held the flood, which reached 23.9 mi east of the dam. This
    # estimate is longer than the 16 mi runs and a little shorter than the 48 mi run, with a
    # half-width of 7.7 mi next to the run's 8 mi (the domain then goes on past the trace).
    assert 16.0 < r["length_mi"] < 48.0 and 6.1 < r["half_width_mi"] < 8.0
    # deterministic
    assert D.first_domain(ABSARAKA_ACFT * ACFT, max_extent_mi=40.0) == r


@test
def v3169_first_domain_floors_grows_with_volume_and_is_held_to_the_cap():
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
def v3169_a_size_the_user_gave_is_never_replaced():
    v = ABSARAKA_ACFT * ACFT
    # nothing left out: as written, nothing estimated
    L, W, info = D.resolve_first_domain(_St(initial_length_mi=16.0, half_width_mi=6.1), v)
    assert (L, W, info) == (16.0, 6.1, None)
    # a number kept, the other estimated
    L, W, info = D.resolve_first_domain(
        _St(initial_length_mi=48.0, half_width_mi=8.0, half_width_auto=True), v)
    assert L == 48.0 and abs(W - 7.7) < 0.05 and info["length_from"] == "setting" \
        and info["half_width_from"] == "estimate", (L, W, info)
    L, W, info = D.resolve_first_domain(_St(initial_length_auto=True, half_width_mi=8.0), v)
    assert abs(L - 45.2) < 0.1 and W == 8.0 and info["half_width_from"] == "setting"
    # both left out
    L, W, info = D.resolve_first_domain(_St(initial_length_auto=True, half_width_auto=True), v)
    assert abs(L - 45.2) < 0.1 and abs(W - 7.7) < 0.05 and info["used_length_mi"] == L
    # the library's settings never estimate unless told to
    from nd_breach_runner.core import workflow
    s = workflow.RunSettings()
    assert s.initial_length_auto is False and s.half_width_auto is False
    assert s.proportional_growth is True


# ------------------------------------------------------------- the first domain's cap ----------
@test
def v3169_cap_bounds_holds_the_dam_and_the_trace_and_leaves_small_domains_alone():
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
def v3169_the_first_domain_obeys_max_extent_in_a_run():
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
def v3169_an_unsized_first_domain_is_estimated_in_a_run():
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
def v3169_a_flagged_edge_moves_out_with_the_volume_that_left_through_it():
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
def v3169_growth_stops_at_the_cap_instead_of_past_it():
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
def v3169_growth_in_a_run_is_proportional_and_stops_at_the_cap():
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
def v3169_cli_leaves_the_first_domain_to_the_estimate_unless_set():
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
def v3169_run_reads_layers_dam_lines_like_batch():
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


# ------------------------------------------- the first domain goes on along the flow -----------
# the Absaraka run-4 trace (ND00199, 48 mi, a 168 h Boann run), a vertex every 3 mi, metres from
# the dam. The flood front reached the domain's north edge, 15 km north and 6 km east of the
# trace's end, the way the trace was heading there.
ABS_TRACE = [(20, -40), (2780, -910), (5330, -2860), (6950, -4900), (9800, -6700), (13370, -8800),
             (16370, -10000), (19850, -10900), (21680, -12400), (22850, -11980), (25040, -10480),
             (25730, -8140), (28520, -6400), (31520, -5680), (34220, -5530), (35870, -4420),
             (37280, -2050)]
ABS_FRONT_NORTH_M = 5217700.0 - 5204618.4        # run 4: the north edge the front reached


def _densify(pts, step=100.0):
    out = []
    for a, b in zip(pts[:-1], pts[1:]):
        n = max(1, int(np.hypot(b[0] - a[0], b[1] - a[1]) // step))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n)]
    return out + [pts[-1]]


def _cut(path, length_m):
    out, acc = [path[0]], 0.0
    for a, b in zip(path[:-1], path[1:]):
        seg = float(np.hypot(b[0] - a[0], b[1] - a[1]))
        if acc + seg >= length_m:
            t = (length_m - acc) / seg
            out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            return out, length_m
        out.append(b)
        acc += seg
    return out, acc


@test
def v3169_the_first_domain_goes_on_past_the_trace_end_in_the_flow_direction():
    full = _densify([(float(x), float(y)) for x, y in ABS_TRACE])
    r = D.first_domain(ABSARAKA_ACFT * ACFT, max_extent_mi=40.0)
    # the sampled trace is the chords of the 3 mi samples, 28 mi long (the traced path is 48 mi:
    # it winds); take it as a trace of the length that was asked for
    path, plen = full, sum(np.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(full[:-1], full[1:]))
    L = plen
    cs = 10.0
    b, info = D.first_bounds(path, (0.0, 0.0), r["half_width_mi"] * MILE, L, plen, cs)
    # the old box: the trace and the dam, a half-width all round
    xs, ys = [p[0] for p in path], [p[1] for p in path]
    W = r["half_width_mi"] * MILE
    old = (min(xs + [0.0]) - W, min(ys + [0.0]) - W, max(xs) + W, max(ys + [0.0]) + W)
    assert all(abs(u - v) <= cs for u, v in zip(info["bounds_plain"], old)), (info, old)
    # the tail: a quarter of the length, straight on in the trace's last 3 mi heading
    h = info["heading"]
    assert abs(info["tail_mi"] - 0.25 * L / MILE) < 0.01, info
    assert abs(np.hypot(*h) - 1.0) < 1e-3 and h[0] > 0.3 and h[1] > 0.3, h     # on to the NE
    te = info["tail_end"]
    assert abs(np.hypot(te[0] - path[-1][0], te[1] - path[-1][1]) - 0.25 * L) < 5.0, te
    assert abs((te[0] - path[-1][0]) / (0.25 * L) - h[0]) < 0.01
    # the flood that reached 15 km beyond the trace end is inside, with room to spare
    assert b[3] > old[3] and b[2] > old[2], (b, old)
    assert b[3] >= ABS_FRONT_NORTH_M + 3000.0, (b[3], ABS_FRONT_NORTH_M)
    assert old[3] < ABS_FRONT_NORTH_M, "the 3.167.0 box did not reach the front"
    # the side the flow runs away from (west) is not given the whole buffer
    assert info["upstream_sides"] == ["W"], info
    assert abs(info["buffer_mi"]["W"] - 2.0) < 0.01 and abs(info["buffer_mi"]["N"] - W / MILE) < 0.01
    assert b[0] > old[0] + 0.5 * W, (b[0], old[0])
    assert b[0] <= -2.0 * MILE + cs                                        # 2 mi west of the dam
    # on the cell lattice
    assert all(abs(v / cs - round(v / cs)) < 1e-9 for v in b)
    # inside the largest domain once the cap has had its say, and the dam and the end of the trace
    bc, cut = D.cap_bounds(b, 40.0 * MILE, [(0.0, 0.0)], path + info["tail_points"], cs, 1000.0)
    assert max(bc[2] - bc[0], bc[3] - bc[1]) <= 40.0 * MILE + 1e-6
    assert bc[0] <= 0.0 <= bc[2] and bc[1] <= 0.0 <= bc[3]
    assert bc[3] >= ABS_FRONT_NORTH_M + 3000.0 and bc[2] >= path[-1][0], bc
    # deterministic
    assert D.first_bounds(path, (0.0, 0.0), W, L, plen, cs)[0] == b


@test
def v3169_the_tail_is_left_out_where_there_is_no_flow_direction():
    cs = 10.0
    W = 3.0 * MILE
    # a trace that stopped at a pit (under 0.9 of the length asked for): nothing to go on along
    path = [(float(x), 0.0) for x in range(0, 8000, 100)]
    b, info = D.first_bounds(path, (0.0, 0.0), W, 40000.0, 7900.0, cs)
    assert info["tail_mi"] == 0.0 and info["tail_end"] is None and info["tail_points"] == []
    assert info["heading"] is None
    # a path of one point, and no length asked for
    assert D.trace_tail([(0.0, 0.0)], 0.0, 1000.0) == ([], None)
    assert D.trace_tail(path, 7900.0, 0.0) == ([], None)
    assert D.trace_tail(path, 7900.0, 8000.0, tail_fraction=0.0) == ([], None)
    # a trace of the length asked for goes on east: the tail is on the x axis
    tail, h = D.trace_tail(path, 7900.0, 8000.0)
    assert abs(h[0] - 1.0) < 1e-9 and abs(h[1]) < 1e-9, h
    assert abs(tail[-1][0] - (7900.0 + 2000.0)) < 1e-6 and abs(tail[-1][1]) < 1e-9, tail[-1]
    # a flow straight east: only the west side is short; a flow to the south-west: east and north
    b, info = D.first_bounds(path, (0.0, 0.0), W, 8000.0, 7900.0, cs)
    assert info["upstream_sides"] == ["W"]
    sw = [(-float(t), -float(t)) for t in range(0, 8000, 100)]
    b2, info2 = D.first_bounds(sw, (0.0, 0.0), W, 11000.0, 11000.0, cs)
    assert sorted(info2["upstream_sides"]) == ["E", "N"], info2
    # a flow that bends: the dam to the end is mostly NE, 30 degrees off north: only S and W
    # are short when the cosine is at least 0.5 (north: 0.87, east: 0.5)
    ne = [(0.5 * t, 0.866 * t) for t in range(0, 8000, 100)]
    _b3, info3 = D.first_bounds(ne, (0.0, 0.0), W, 8000.0, 8000.0, cs)
    assert sorted(info3["upstream_sides"]) == ["S", "W"], info3
    # upstream_fraction 1 (or None): the buffer all round, as terrain.path_bounds
    from nd_breach_runner.core import terrain
    bq, iq = D.first_bounds(path, (0.0, 0.0), W, 8000.0, 7900.0, cs, tail_fraction=0.0,
                            upstream_fraction=1.0)
    assert bq == terrain.path_bounds(path + [(0.0, 0.0)], W, snap=cs) and iq["upstream_sides"] == []


@test
def v3169_a_sized_domain_is_carried_on_in_a_run_and_a_given_length_is_not():
    tmp = tempfile.mkdtemp()
    try:
        rep, logs = _run_dam(tmp, initial_length_auto=True, half_width_auto=True,
                             max_extent_mi=3.0, max_iterations=1)
        fd = rep["first_domain"]
        co = fd["carried_on"]
        assert co["tail_mi"] > 0.0 and co["heading"] is not None and "tail_points" not in co, co
        assert any(l.startswith("First domain carried on") for l in logs), logs
        assert len(fd["bounds_plain"]) == 4
        # a length in the settings: the box round the trace as before
        rep2, logs2 = _run_dam(tmp, initial_length_mi=0.5, half_width_mi=0.3, max_iterations=1)
        assert "first_domain" not in rep2
        assert not any(l.startswith("First domain carried on") for l in logs2)
        # only the half-width left out: the length is the setting's, the box is as before
        rep3, logs3 = _run_dam(tmp, initial_length_mi=0.5, half_width_auto=True, max_iterations=1)
        assert "carried_on" not in rep3["first_domain"], rep3["first_domain"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------- where the breach goes on a dam line ----------
# An Absaraka-like dam line (ND00199, 394 m, 15 vertices; offset to a local origin): the 27 ft
# main embankment at the outlet (stations 93-160 m), the highest crest on the line at the south-west
# end (35 m), and a long 4-8 ft dike to the north that holds the line's length midpoint (197 m).
ABS_LINE = [(293.43, 518.42), (313.37, 522.62), (321.06, 525.75), (326.06, 529.29),
            (363.11, 574.54), (375.62, 587.58), (400.98, 619.14), (404.94, 626.17),
            (406.43, 726.0), (405.97, 806.51), (404.5, 812.44), (402.15, 816.05),
            (388.27, 831.46), (379.17, 844.81), (374.27, 848.6)]
ABS_TOE = (407.5, 584.5)                       # the lowest ground below the main embankment
ABS_PROPOSED_BREACH = (386.4, 601.5)           # the maximum section's crest
ABS_HIGHEST = (326.2, 529.4)                   # the highest crest on the line
ABS_CREST_FT = [(0, 1067.7), (20, 1070.5), (35, 1071.62), (60, 1070.3), (93, 1070.6),
                (130, 1070.83), (160, 1070.2), (200, 1070.1), (260, 1070.0), (340, 1068.5),
                (394, 1067.8)]



def _abs_dem(x, y):
    """z(x, y) metres, numpy arrays or scalars: a ridge along ABS_LINE (crest from ABS_CREST_FT by
    station, side slopes 0.4 m per m) on level ground at 320 m."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    best, sta, cum = np.full(x.shape, 1e18), np.zeros(x.shape), 0.0
    for a, b in zip(ABS_LINE[:-1], ABS_LINE[1:]):
        vx, vy = b[0] - a[0], b[1] - a[1]
        L = float(np.hypot(vx, vy))
        t = np.clip(((x - a[0]) * vx + (y - a[1]) * vy) / (L * L), 0.0, 1.0)
        d = np.hypot(a[0] + t * vx - x, a[1] + t * vy - y)
        closer = d < best
        best, sta = np.where(closer, d, best), np.where(closer, cum + t * L, sta)
        cum += L
    crest = np.interp(sta, [s for s, _z in ABS_CREST_FT], [z * 0.3048 for _s, z in ABS_CREST_FT])
    return np.maximum(320.0, crest - 0.4 * best)


def _near(xy, want, tol):
    return float(np.hypot(xy[0] - want[0], xy[1] - want[1])) <= tol


@test
def v3169_foot_station_and_toe_site_on_a_dam_line():
    from nd_breach_runner.damsuite import midcrest as mc
    line = [(0.0, 0.0), (100.0, 100.0), (100.0, 300.0)]           # a 141 m main run and a 200 m dike
    assert abs(mc.foot_station(line, (60.0, 40.0)) - np.hypot(50, 50)) < 1e-6
    assert abs(mc.foot_station(line, (130.0, 200.0)) - (np.hypot(100, 100) + 100.0)) < 1e-6
    assert mc.foot_station([(0.0, 0.0)], (1.0, 1.0)) is None
    assert mc.toe_site([(0.0, 0.0)], lambda x, y: 1.0, (1.0, 1.0)) is None
    assert mc.highest_site([(0.0, 0.0)], lambda x, y: 1.0) is None
    # a ridge 3 m high along the line: the length midpoint (171 m along) is on the dike
    def z(x, y):
        d = min(_seg_dist(x, y, a, b) for a, b in zip(line[:-1], line[1:]))
        return 100.0 + max(0.0, 3.0 - 0.5 * d) + (0.5 if y < 70.0 else 0.0)   # the main run higher
    mid = mc.midcrest(line, z)
    assert mid["xy"][0] > 99.0 and mid["xy"][1] > 110.0, mid                     # on the dike (y > 100)
    rec = mc.toe_site(line, z, (80.0, 40.0))
    assert rec["site"] == "toe" and not rec["at_edge"] and "maximum section" in rec["note"], rec
    assert _near(rec["xy"], (60.0, 60.0), 1.0) and abs(rec["z_m"] - 103.5) < 1e-6, rec
    assert abs(rec["station_m"] - 84.9) < 0.2
    assert mc.summary_line(rec).startswith("Dam point: breach at the maximum section"), \
        mc.summary_line(rec)
    hi = mc.highest_site(line, z)
    assert hi["site"] == "highest" and hi["xy"][1] < 70.5 and abs(hi["z_m"] - 103.5) < 1e-6, hi
    assert "highest crest on the dam line" in hi["note"]


def _seg_dist(x, y, a, b):
    vx, vy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((x - a[0]) * vx + (y - a[1]) * vy) / (vx * vx + vy * vy)))
    return float(np.hypot(a[0] + t * vx - x, a[1] + t * vy - y))


@test
def v3169_absaraka_like_breach_sites():
    from nd_breach_runner.damsuite import midcrest as mc
    zfn = lambda x, y: float(_abs_dem(x, y))
    mid = mc.midcrest(ABS_LINE, zfn, avoid_dip=True)
    # the length midpoint is 197 m along: on the north dike, 4 to 8 ft lower than the main section
    assert mid["xy"][1] > 650.0 and abs(mid["xy"][0] - 405.0) < 3.0, mid
    assert mid["z_ft"] < 1070.3, mid
    toe = mc.toe_site(ABS_LINE, zfn, ABS_TOE)
    assert _near(toe["xy"], ABS_PROPOSED_BREACH, 3.0), toe["xy"]
    assert 120.0 < toe["station_m"] < 140.0 and toe["z_ft"] > 1070.7, toe
    hi = mc.highest_site(ABS_LINE, zfn)
    assert _near(hi["xy"], ABS_HIGHEST, 3.0) and abs(hi["z_ft"] - 1071.62) < 0.15, hi
    # three different places on one line
    assert not _near(toe["xy"], mid["xy"], 50.0) and not _near(toe["xy"], hi["xy"], 50.0)


@test
def v3169_breach_site_in_the_workflow():
    import types
    from nd_breach_runner.core import workflow
    from nd_breach_runner.tests.synthetic import SyntheticTerrain
    terr = SyntheticTerrain(_abs_dem)
    dam = types.SimpleNamespace(crest_line_xy=list(ABS_LINE), _point_original=None)
    # 3.192.0: the default is "main"; place_midcrest puts it at the length midpoint first and
    # the run moves it to the maximum section once the toe inflow is placed (as "toe")
    st = workflow.RunSettings()
    assert st.breach_site == "main"
    xy0, rec0 = workflow.place_midcrest(dam, st, (400.0, 600.0), terr.read, 1.0)
    assert xy0[1] > 650.0 and rec0["moved"] and "site" not in rec0, (xy0, rec0)
    # highest: the highest crest on the line
    st = workflow.RunSettings(breach_site="highest")
    xy1, rec1 = workflow.place_midcrest(dam, st, (400.0, 600.0), terr.read, 1.0)
    assert _near(xy1, ABS_HIGHEST, 8.0) and rec1["site"] == "highest" and rec1["moved"], (xy1, rec1)
    # ... but a breach position on the line wins over every site
    st = workflow.RunSettings(breach_site="highest")
    st.breach_xy = (386.0, 601.0)
    xy2, rec2 = workflow.place_midcrest(dam, st, (386.0, 601.0), terr.read, 1.0)
    assert xy2 == (386.0, 601.0) and rec2["moved"] is False, (xy2, rec2)
    # toe: the dam point at the crest opposite the toe inflow, after the inflow is placed
    warnings, logs, report = [], [], {"dam_point": {}}
    st = workflow.RunSettings(breach_site="toe")
    xy3, ts = workflow._toe_breach_site(dam, st, xy0, ABS_TOE, terr, 10.0, report, warnings,
                                        logs.append)
    assert ts is not None and _near(xy3, ABS_PROPOSED_BREACH, 3.0), (xy3, ts)
    assert report["dam_xy"] == [xy3[0], xy3[1]] and "toe_site" in report["dam_point"], report
    assert not any(k.startswith("_") for k in report["dam_point"]["toe_site"]), report
    assert logs and logs[0].startswith("Dam point: breach at the maximum section"), logs
    # no line: the point stays
    d2 = types.SimpleNamespace(crest_line_xy=None)
    assert workflow._toe_breach_site(d2, st, xy0, ABS_TOE, terr, 10.0, {}, warnings, logs.append) \
        == (xy0, None)
    # no DEM data on the line: the point stays and a warning says so
    class Empty(object):
        def read(self, bounds, cell):
            g = terr.read(bounds, cell)
            g.data[:] = np.nan
            return g
    w2 = []
    assert workflow._toe_breach_site(dam, st, xy0, ABS_TOE, Empty(), 10.0, {}, w2, logs.append) \
        == (xy0, None) and w2 and "toe" in w2[0], w2
    # "midcrest" (the old default) is left out of the report's settings and the run key
    assert "breach_site" not in workflow.RunSettings(breach_site="midcrest").as_dict()
    assert workflow.RunSettings().as_dict()["breach_site"] == "main"
    assert workflow.RunSettings(breach_site="toe").as_dict()["breach_site"] == "toe"


@test
def v3169_cli_breach_site_and_breach_point():
    from nd_breach_runner.tests import test_cli as tc
    c = tc.cli()
    with tc.Tmp() as d:
        p, cfg = tc.base_config(d)
        opts = c.build_parser().parse_args(["preflight", p, "--lisflood", "builtin"])
        cfg["model"].update({"breach_site": "toe"})
        tc.dump(p, cfg)
        assert c.build_settings(c.load_config(p), opts, need_models=False).breach_site == "toe"
        cfg["model"]["breach_site"] = "highest"
        tc.dump(p, cfg)
        assert c.build_settings(c.load_config(p), opts, need_models=False).breach_site == "highest"
        cfg["model"].pop("breach_site")
        tc.dump(p, cfg)
        assert c.build_settings(c.load_config(p), opts, need_models=False).breach_site == "main"
        cfg["model"]["breach_site"] = "middle"
        tc.dump(p, cfg)
        try:
            c.build_settings(c.load_config(p), opts, need_models=False)
        except c.CliError as e:
            assert "breach_site" in str(e), e
        else:
            raise AssertionError("an unknown breach_site was accepted")
    t = json.loads(c.template_text())
    assert t["model"]["breach_site"] == "main" and t["dam"]["breach_point"] is None
    # dam.breach_point reaches the run as st.breach_xy (the dam point is not moved to mid-crest)
    with tc.Tmp() as d:
        p, cfg = tc.base_config(d)
        cfg["dam"]["breach_point"] = [10.0, 20.0]
        cfg["scenario"] = {"type": "sunny"}
        tc.dump(p, cfg)
        seen = []

        def fake_run_dam(dam, dam_xy, st, *a, **k):
            seen.append((tuple(st.breach_xy) if st.breach_xy is not None else None, a[4:5]))
            res = tc._FakeResult(dam.dam_id)
            res.folder, res.final, res.increment = d, {}, {}
            return res
        keep = c.workflow.run_dam
        c.workflow.run_dam = fake_run_dam
        try:
            code, out, err = tc.run_cli("run", p, "--lisflood", "builtin")
        finally:
            c.workflow.run_dam = keep
        assert code == 0 and seen and np.allclose(seen[0][0], (10.0, 20.0)), (code, seen, err)


@test
def v3169_batch_honours_dam_inflow_point_for_one_dam():
    from nd_breach_runner.tests import test_cli as tc
    c = tc.cli()

    def go(n_dams, inflow=True, breach=True):
        with tc.Tmp() as d:
            p, cfg = tc.base_config(d)
            cfg["dam"] = {"point": None}
            if inflow:
                cfg["dam"]["inflow_point"] = [150.0, 20.0]
            if breach:
                cfg["dam"]["breach_point"] = [10.0, 20.0]
            cfg["batch"] = {"crs": None}
            cfg["scenario"] = {"type": "sunny"}
            tc.dump(p, cfg)
            table = os.path.join(d, "dams.csv")
            with open(table, "w") as f:
                f.write("NIDID,Dam Name,Dam Height (ft),Max Storage (acre-feet),Surface Area "
                        "(acres),Top of Dam (ft),x,y\n")
                for k in range(n_dams):
                    f.write("C{},Dam {},25,20,4,1850,{},0\n".format(k + 1, k + 1, 100.0 * k))
            exe = os.path.join(d, "lisflood")
            with open(exe, "w") as f:
                f.write("x")
            calls = []

            def fake_run_dam(dam, dam_xy, st, terrain, writer, folder, inflow_xy, *a, **k):
                calls.append((dam.dam_id, None if inflow_xy is None else tuple(inflow_xy),
                              None if st.breach_xy is None else tuple(st.breach_xy)))
                return tc._FakeResult(dam.dam_id)
            keep = c.workflow.run_dam
            c.workflow.run_dam = fake_run_dam
            try:
                code, out, err = tc.run_cli("batch", table, p, "--lisflood", exe)
            finally:
                c.workflow.run_dam = keep
            return calls, out + err
    # one dam: the point is used, as "run" uses it (it was dropped: inflow_xy was None)
    calls, text = go(1)
    assert len(calls) == 1 and np.allclose(calls[0][1], (150.0, 20.0)), calls
    assert np.allclose(calls[0][2], (10.0, 20.0)), calls
    # no point in the config: nothing changes
    calls, text = go(1, inflow=False, breach=False)
    assert calls[0][1:] == (None, None), calls
    # two dams: one point cannot serve both, so none uses it, and the log says so
    calls, text = go(2)
    assert [x[1:] for x in calls] == [(None, None), (None, None)], calls
    assert "dam.inflow_point / dam.breach_point are one point" in text, text


# ------------------------------------------------------------ Bugbot findings on #750 ----------
_DOMAIN_KEYS = ("initial_length_auto", "half_width_auto", "first_domain_depth_ft",
                "proportional_growth", "expand_max_step_factor")


@test
def v3169_new_settings_stay_out_of_the_run_key_at_their_defaults():
    from nd_breach_runner.core import workflow
    st = workflow.RunSettings()
    assert all(k in st.as_dict() for k in _DOMAIN_KEYS), "the report still lists them"
    key = workflow.key_settings(st)
    assert not [k for k in _DOMAIN_KEYS if k in key], key
    # so a default run's key is the one from before 3.169.0: the same settings without the five
    # attributes (what a RunSettings of 3.168.0 had) give the same key dict and the same hash
    old = workflow.RunSettings()
    for k in _DOMAIN_KEYS:
        delattr(old, k)
    assert not [k for k in _DOMAIN_KEYS if k in old.as_dict()]
    assert workflow.key_settings(old) == key
    assert workflow._hash(workflow.run_key_parts(None, (0.0, 0.0), old, {}, None)) == \
        workflow._hash(workflow.run_key_parts(None, (0.0, 0.0), st, {}, None))
    # each one is in the key once it is changed (a different domain or growth is a different run)
    base = workflow._hash(workflow.run_key_parts(None, (0.0, 0.0), st, {}, None))
    for k, v in (("initial_length_auto", True), ("half_width_auto", True),
                 ("first_domain_depth_ft", 0.8), ("proportional_growth", False),
                 ("expand_max_step_factor", 3.0)):
        s2 = workflow.RunSettings(**{k: v})
        assert k in workflow.key_settings(s2), k
        assert workflow._hash(workflow.run_key_parts(None, (0.0, 0.0), s2, {}, None)) != base, k


@test
def v3169_a_short_trace_gets_the_shorter_upstream_buffer():
    cs, W = 10.0, 3.0 * MILE
    # a trace that stopped at a pit (no tail): east of the dam, so west is upstream
    path = [(float(x), 0.0) for x in range(0, 8000, 100)]
    b, info = D.first_bounds(path, (0.0, 0.0), W, 40000.0, 7900.0, cs)
    assert info["tail_points"] == [] and info["upstream_sides"] == ["W"], info
    assert abs(info["buffer_mi"]["W"] - 2.0) < 0.01 and info["buffer_mi"]["E"] > 2.9, info
    assert b[0] > -W + 1000.0, b                     # not the whole buffer west of the dam
    # south-west flow, no tail: east and north are upstream
    sw = [(-float(t), -float(t)) for t in range(0, 8000, 100)]
    _b, info2 = D.first_bounds(sw, (0.0, 0.0), W, 40000.0, 11000.0, cs)
    assert info2["tail_points"] == [] and sorted(info2["upstream_sides"]) == ["E", "N"], info2
    # a trace of the length asked for (with a tail) is unchanged
    _b3, info3 = D.first_bounds(path, (0.0, 0.0), W, 8000.0, 7900.0, cs)
    assert info3["tail_points"] and info3["upstream_sides"] == ["W"]


@test
def v3169_breach_site_highest_falls_back_to_midcrest_on_an_older_core():
    import types
    from nd_breach_runner.core import workflow
    from nd_breach_runner.tests.synthetic import SyntheticTerrain
    terr = SyntheticTerrain(_abs_dem)
    dam = types.SimpleNamespace(crest_line_xy=list(ABS_LINE), _point_original=None)
    mid_xy, mid = workflow.place_midcrest(dam, workflow.RunSettings(), (400.0, 600.0),
                                          terr.read, 1.0)
    mc = workflow.mcmod
    saved = mc.highest_site
    try:
        del mc.highest_site
        xy, rec = workflow.place_midcrest(dam, workflow.RunSettings(breach_site="highest"),
                                          (400.0, 600.0), terr.read, 1.0)
    finally:
        mc.highest_site = saved
    assert xy == mid_xy and rec["moved"] and "warning" not in rec, (xy, rec)
    assert "site" not in rec and "newer DamSafety Core" in rec["site_fallback"], rec
    assert "site_fallback" not in mid
    # with the function there, it is used
    xy2, rec2 = workflow.place_midcrest(dam, workflow.RunSettings(breach_site="highest"),
                                        (400.0, 600.0), terr.read, 1.0)
    assert rec2["site"] == "highest" and "site_fallback" not in rec2 and xy2 != mid_xy


@test
def v3169_growth_mi_is_the_distance_the_edge_moved_after_the_cap():
    mi = MILE
    b = (0.0, 0.0, 20.0 * mi, 10.0 * mi)
    steps = {"E": 9.8 * mi, "N": 1.0 * mi}
    nb, capped, moved = D.grow_bounds(b, steps, 26.0 * mi, 10.0)
    got = D.applied_steps(b, nb, steps)
    assert capped and set(got) == {"E", "N"}
    assert abs(got["E"] - (nb[2] - b[2])) < 1e-9 and got["E"] < 6.1 * mi, got   # not the 9.8 asked
    assert abs(got["N"] - 1.0 * mi) < 1e-9, got                                  # other axis whole
    assert steps == {"E": 9.8 * mi, "N": 1.0 * mi}, "the request itself is not changed"
    nb2, _c, _m = D.grow_bounds(b, {"W": 2.0 * mi, "S": 1.0 * mi}, None, 10.0)
    assert D.applied_steps(b, nb2, {"W": 2.0 * mi, "S": 1.0 * mi}) == {"W": 2.0 * mi, "S": 1.0 * mi}
    full = (0.0, 0.0, 26.0 * mi, 10.0 * mi)
    nb3, _c, moved3 = D.grow_bounds(full, {"E": 3.0 * mi}, 26.0 * mi, 10.0)
    assert not moved3 and D.applied_steps(full, nb3, {"E": 3.0 * mi}) == {"E": 0.0}


@test
def v3169_growth_in_a_run_logs_what_the_cap_left():
    tmp = tempfile.mkdtemp()
    try:
        rep, logs = _run_dam(tmp, max_extent_mi=2.0, max_iterations=6)
        runs = rep["lisflood_runs"]
        grew = 0
        for a, b in zip(runs[:-1], runs[1:]):
            g = a.get("growth_mi")
            if not g:
                continue
            dw = b["size_mi"][0] - a["size_mi"][0]
            dh = b["size_mi"][1] - a["size_mi"][1]
            assert abs(sum(v for e, v in g.items() if e in "WE") - dw) < 0.06, (g, dw, a, b)
            assert abs(sum(v for e, v in g.items() if e in "NS") - dh) < 0.06, (g, dh, a, b)
            grew += 1
        assert grew, runs
        assert all(max(r["size_mi"]) <= 2.0 + 1e-6 for r in runs)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
