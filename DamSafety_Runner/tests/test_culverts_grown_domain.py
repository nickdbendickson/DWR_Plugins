"""3.211.0: a domain that grows gets the culverts of the ground it adds.

Inventory and user culverts were placed once, inside the first domain. A culvert farther down was
left out of every pass, so its road stood as a wall in the added ground. These tests run a whole
dam whose flood leaves the first domain; only the flood engine is stood in for
(test_grok31_outflow_extend._sheet). Two roads on 3 m of fill cross the valley, one in the first
domain and one beyond it, each with an inventory culvert off the traced flow path."""
import json
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import workflow as wf
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.synthetic import SyntheticTerrain, npy_writer, valley
from nd_breach_runner.tests.test_grok31_outflow_extend import _sheet
from nd_breach_runner.tests.test_inventory_culverts_off_path import _nbi
from nd_breach_runner.tests.test_v320 import _dam, _settings

NEAR, FAR, Y = 825.0, 2925.0, 225.0       # on cell centres; the first domain ends at x = 2,400 m
FILL_M = 3.0
ROADS = [[(x, -690.0), (x, 690.0)] for x in (NEAR, FAR)]


def _ground(x, y):
    """The valley with the two road fills."""
    z = valley(x, y)                       # narrower than the 12 m barrel, as a road is
    for r in (NEAR, FAR):
        z = np.where(np.abs(x - r) < 5.0, z + FILL_M, z)
    return z


def _inventory():
    return [_nbi("111", NEAR + 5.0, Y), _nbi("222", FAR + 5.0, Y)]


def _run(folder, inventory=None, logs=None, depth_ft=2.0, after=None, **k):
    """(report, the ground of each pass). The sheet is over the edge tolerance, so the domain
    grows once (max_iterations 2)."""
    grounds = []

    def paint(dem):
        grounds.append(dem)
        if after is not None:
            after(len(grounds))
        X, Y_ = np.meshgrid(dem.x_centers(), dem.y_centers())
        return np.where((X > 0) & (np.abs(Y_) < 300), depth_ft * 0.3048, np.nan)
    k.setdefault("culvert_burn_matched", True)
    k.setdefault("road_lines", ROADS)
    st = _settings(culvert_inventory=_inventory() if inventory is None else inventory, **k)
    with _sheet(depth_ft * 0.3048, 30.0, paint=paint):
        r = wf.run_dam(_dam(), (0.0, 0.0), st, SyntheticTerrain(_ground), npy_writer, folder,
                       log=None if logs is None else logs.append)
    with open(r.report_json, encoding="utf-8") as f:
        return json.load(f), grounds


def _cut_m(dem, x):
    """How far the run's ground at the culvert is below the road fill there."""
    c, r = int((x - dem.x0) / dem.dx), int((dem.y0 - Y) / dem.dx)
    return float(_ground(dem.x_centers()[c], dem.y_centers()[r])) - float(dem.data[r, c])


def _modelled(rep):
    return sorted(s["name"].split(" (")[0] for s in rep.get("structures_used") or [])


class _Folder:
    def __enter__(self):
        self.path = tempfile.mkdtemp(prefix="ndbr_culv_grown_")
        return self.path

    def __exit__(self, *a):
        shutil.rmtree(self.path, ignore_errors=True)


@test
def grown_domain_cuts_the_inventory_culvert_in_the_added_ground():
    with _Folder() as tmp:
        logs = []
        rep, g = _run(tmp, logs=logs)
        assert len(rep["lisflood_runs"]) == 2 and len(g) == 2, rep["lisflood_runs"]
        first, last = g
        assert first.x0 + first.data.shape[1] * first.dx < FAR, "the far road is beyond pass 1"
        assert _cut_m(first, NEAR) > 1.0 and _cut_m(last, NEAR) > 1.0
        assert _cut_m(last, FAR) > 1.0, "the far culvert is open in the pass that reaches it"
        assert _modelled(rep) == ["NBI 111", "NBI 222"], _modelled(rep)
        assert sorted(m["source"] for m in rep["culvert_matches"]) == ["NBI 111", "NBI 222"]
        assert any("larger domain: 2 (was 1)" in m for m in logs), logs
        # the report speaks of the last domain only
        took = [w for w in rep["warnings"] if "took their size from an inventory record" in w]
        assert len(took) == 1 and took[0].startswith("2 culvert"), took
        with open(os.path.join(tmp, "_breach_model", "culvert_candidates.csv"),
                  encoding="utf-8") as f:
            txt = f.read()
        assert "NBI 111" in txt and "NBI 222" in txt, txt


@test
def grown_domain_has_the_culverts_a_first_domain_of_that_size_has():
    keys = ("structures_used", "culvert_matches", "culvert_inventory_off_path", "structures")
    with _Folder() as a, _Folder() as b:
        grown, g = _run(a)
        whole, h = _run(b, initial_length_mi=2.5)
        assert h[0].x0 + h[0].data.shape[1] * h[0].dx > FAR
        for k in keys:
            assert grown.get(k) == whole.get(k), (k, grown.get(k), whole.get(k))


@test
def grown_domain_places_a_user_culvert_in_the_added_ground():
    from nd_breach_runner.core import culvert_guess as cg
    with _Folder() as tmp:
        user = [cg.user_record({"id": "far", "span_ft": 10.0, "rise_ft": 6.0}, (FAR + 5.0, Y))[0]]
        rep, g = _run(tmp, inventory=[], user_culverts=user)
        assert len(g) == 2 and _cut_m(g[-1], FAR) > 1.0
        assert rep["user_culverts"]["placed"] == 1, rep["user_culverts"]


@test
def grown_domain_keeps_the_users_own_structures_once():
    from nd_breach_runner.core import structures as sm
    with _Folder() as tmp:
        own = sm.Structure(name="own", kind=sm.KIND_CULVERT, width_m=3.0, height_m=2.0,
                           line=[(NEAR - 40.0, -Y), (NEAR + 40.0, -Y)])
        rep, _g = _run(tmp, structures=[own])
        assert _modelled(rep) == ["NBI 111", "NBI 222", "own"], _modelled(rep)


@test
def grown_domain_resumed_between_passes_has_the_added_culverts():
    from nd_breach_runner.core import lisflood as lf
    with _Folder() as tmp:
        def stop(n):
            if n == 2:
                raise lf.Cancelled("cancelled")
        try:
            _run(tmp, after=stop, resume=True)
            raise AssertionError("the second pass was to be cancelled")
        except lf.Cancelled:
            pass
        rep, g = _run(tmp, resume=True)
        assert len(g) == 1, "only the second pass runs again"
        assert _cut_m(g[0], FAR) > 1.0 and _modelled(rep) == ["NBI 111", "NBI 222"]


@test
def finished_flood_from_before_keeps_the_culverts_it_ran_with():
    with _Folder() as tmp:
        _run(tmp, resume=True)
        p = os.path.join(tmp, "_breach_model", wf.STATE_FILE)
        with open(p, encoding="utf-8") as f:
            s = json.load(f)
        assert s["lisflood_done"] and s["culvert_bounds"] == s["final_bounds"]
        # as 3.208.0 left it: the far culvert was not in that flood, so it is not reported
        del s["culvert_bounds"]
        with open(p, "w", encoding="utf-8") as f:
            json.dump(s, f)
        rep, _g = _run(tmp, resume=True)
        assert _modelled(rep) == ["NBI 111"], _modelled(rep)
        s["culvert_bounds"] = s["final_bounds"]
        with open(p, "w", encoding="utf-8") as f:
            json.dump(s, f)
        rep, _g = _run(tmp, resume=True)
        assert _modelled(rep) == ["NBI 111", "NBI 222"], _modelled(rep)


@test
def resumed_older_checkpoint_drops_the_smaller_domains_culvert_warning():
    from nd_breach_runner.core import lisflood as lf
    with _Folder() as tmp:
        def stop(n):
            if n == 2:
                raise lf.Cancelled("cancelled")
        try:
            _run(tmp, after=stop, resume=True)
            raise AssertionError("the second pass was to be cancelled")
        except lf.Cancelled:
            pass
        p = os.path.join(tmp, "_breach_model", wf.STATE_FILE)
        with open(p, encoding="utf-8") as f:
            s = json.load(f)
        # as 3.210.0 left it: the first domain's count, and no culvert_bounds
        took = "culvert guess(es) took their size"
        assert sum(took in w for w in s["warnings"]) == 1, s["warnings"]
        s["warnings"] = [w.replace("2 " + took, "1 " + took) for w in s["warnings"]] + ["kept 7"]
        s.pop("culvert_bounds", None)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(s, f)
        rep, _g = _run(tmp, resume=True)
        now = [w for w in rep["warnings"] if took in w]
        assert len(now) == 1 and now[0].startswith("2 "), now
        assert "kept 7" in rep["warnings"], "the other checkpoint warnings stay"


@test
def grown_domain_without_structures_leaves_none_of_the_smaller_domains():
    from nd_breach_runner.core import structures as sm
    names = ("culverts.geojson", "culvert_candidates.csv", "structures.json")
    with _Folder() as tmp:
        st, rep = _settings(structures=[]), {}

        def place(bounds):
            if bounds == "first":
                st.structures = [sm.Structure(name="c", kind=sm.KIND_CULVERT, width_m=3.0,
                                              height_m=2.0, line=[(0.0, 0.0), (9.0, 0.0)])]
                for n in names[:2]:
                    open(os.path.join(tmp, n), "w").close()
        culverts = wf._DomainCulverts(st, [], rep, place, tmp)
        assert culverts.place("first") == 1
        wf._record_structures(st, rep, tmp)
        assert rep["structures_used"] and all(os.path.exists(os.path.join(tmp, n)) for n in names)
        assert culverts.place("grown") == 0
        wf._record_structures(st, rep, tmp)
        assert not rep and not any(os.path.exists(os.path.join(tmp, n)) for n in names), rep
