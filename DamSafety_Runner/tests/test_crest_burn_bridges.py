"""The crest burn and the breakline step leave the bridges of the culvert inventory open.

A bare-earth DEM has no bridge deck, so the highest 1 m ground in a road cell beside a bridge is
the road bank, and burning it closes the opening. The list of known bridges held only the
STRUCTURES layer's and the SARP / USGS points typed bridge: an NBI / NDDOT bridge record was not in
it. The last tests run a whole dam with the stand-ins of test_crest_burn_flood_ground."""
from unittest import mock

import numpy as np

from nd_breach_runner.core import boann_breaklines as bls
from nd_breach_runner.core import culvert_guess as cg
from nd_breach_runner.core import structures as sm
from nd_breach_runner.core import workflow as wf
from nd_breach_runner.core.units import FT
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_breakline_culvert_bridge import _culvert, _road
from nd_breach_runner.tests.test_crest_burn_flood_ground import (ROAD, _Fine, _folder, _raised,
                                                                 _run)


def _nbi(x, y, design="02", span_m=10.0, spans=3, length_m=40.0, no="0009117200", under="5"):
    return cg.inventory_record({"STRUCTURE_NUMBER_008": no, "STRUCTURE_TYPE_043B": design,
                                "MAX_SPAN_LEN_MT_048": span_m, "MAIN_UNIT_SPANS_045": spans,
                                "STRUCTURE_LEN_MT_049": length_m, "SERVICE_UND_042B": under},
                               (x, y))


def _nddot(x, y, design="Stringer", length_ft=100.0):
    return cg.inventory_record({"BRIDGE_ID": "6-35.187", "DESIGNMAINDESC": design, "CULVERT": "",
                                "TOTAL_SPANS": 2, "LENGTH_ENG": length_ft}, (x, y))


def _points(inventory, structures=(), **k):
    st = wf.RunSettings(**k)
    st.culvert_inventory, st.structures = list(inventory), list(structures)
    return [(x, y, round(h, 2)) for x, y, h in wf._bridge_points(st)]


@test
def inventory_bridges_are_left_open_over_their_whole_opening():
    assert _points([_nbi(1, 2)]) == [(1.0, 2.0, 20.0)]              # the structure length, 40 m
    assert _points([_nbi(1, 2, length_m=None)]) == [(1.0, 2.0, 15.0)]           # 3 x 10 m
    assert _points([_nddot(1, 2)]) == [(1.0, 2.0, round(50.0 * FT, 2))]
    # no width recorded: the bridge still counts, with the cells next to its point
    assert _points([_nbi(1, 2, span_m=None, length_m=None)]) == [(1.0, 2.0, 0.0)]
    assert _points([_nddot(1, 2, length_ft=None)]) == [(1.0, 2.0, 0.0)]
    # a culvert record is no bridge; a SARP point typed bridge is one, as before
    assert _points([_nbi(1, 2, design="19"), _nddot(1, 2, design="Culvert")]) == []
    sarp = cg.inventory_record({"sarpid": "s1", "crossingtype": "Bridge"}, (5, 6))
    assert _points([sarp]) == [(5.0, 6.0, 0.0)]


@test
def a_bridge_of_the_users_structures_counts_where_the_user_has_it():
    def line(kind, name):
        return sm.Structure(kind, np.array([[290.0, 0.0], [310.0, 0.0]]), 12.0, 3.0, name=name)
    name = "NBI 0009117200 (149TH AVE SE over CREEK)"
    assert _points([_nbi(1, 2)], [line("bridge", name)]) == [(300.0, 0.0, 10.0)]
    assert _points([_nbi(1, 2)], [line("culvert", name)]) == []     # the user made it a culvert
    for other in ("NBI 0009117201 (A over B)", "NBI 19117200", "my bridge"):
        assert (1.0, 2.0, 20.0) in _points([_nbi(1, 2)], [line("bridge", other)]), other
    # with both inventories loaded the NDDOT record of that bridge goes too, another one stays
    both = [_nbi(1, 2), _nddot(4, 2), _nddot(40, 2)]
    assert _points(both, [line("bridge", name)]) == [(40.0, 2.0, 15.24), (300.0, 0.0, 10.0)]


@test
def a_bridge_over_a_road_or_railway_only_is_not_an_opening():
    for under in ("1", "2", "3", "4", 2, 2.0):
        assert _points([_nbi(1, 2, under=under)]) == [], under
    for under in ("5", "6", "7", "8", "9", "0", "", None):      # 9 is relief for a waterway
        assert _points([_nbi(1, 2, under=under)]) == [(1.0, 2.0, 20.0)], under


@test
def a_users_culvert_replaces_the_inventory_bridge_at_it():
    def user(x, **k):
        rec, err = cg.user_record(dict({"span_ft": 6, "rise_ft": 4, "name": "new box"}, **k),
                                  (x, 2.0))
        assert not err, err
        return [rec]
    b = [(1.0, 2.0, 20.0)]
    assert _points([_nbi(1, 2)], user_culverts=user(50.0)) == []          # within 20 + 30 m
    assert _points([_nbi(1, 2)], user_culverts=user(52.0)) == b
    # not modelled: it replaces nothing
    assert _points([_nbi(1, 2)], user_culverts=user(1.0), culvert_burn_matched=False) == b


@test
def the_breakline_step_keeps_an_inventory_bridge_open_and_still_closes_a_culvert_cut():
    line = [("road", _road(x1=400.0, cuts=[(100.0, 6.0, 6.8), (300.0, 6.0, 6.8)]))]
    links = [_culvert(100.0, name="at the bridge"), _culvert(300.0, name="on its own")]
    _out, rec = bls.bridge_culvert_cuts(line, links, _points([_nbi(110.0, 50.0)]))
    assert [r["culvert"] for r in rec] == ["on its own"], rec
    _out, rec = bls.bridge_culvert_cuts(line, links, _points([_nbi(110.0, 50.0, design="19")]))
    assert len(rec) == 2, rec


AT = (500.0, 300.0)              # on the road, 300 m from the traced channel


@test
@_folder
def crest_burn_keeps_the_road_open_at_an_inventory_bridge(out):
    shut = _raised(_run(out + "a", _Fine()).passes[-1].ground)
    now = _raised(_run(out + "b", _Fine(), culvert_inventory=[_nbi(*AT)]).passes[-1].ground)
    # within half the opening and 1.5 cells (20 + 75 m) of the point; the road stays otherwise
    assert not (now & ~shut).any() and now.any()
    assert int((shut & ~now).sum()) == 4, (int(shut.sum()), int(now.sum()))


@test
@_folder
def crest_burn_a_flood_that_closed_the_bridges_is_not_resumed(out):
    k = {"culvert_inventory": [_nbi(*AT)]}
    with mock.patch.object(wf, "_inventory_bridges", lambda st: []):       # the rule before
        old = _run(out, _Fine(), **k)
        assert old.folders == ["lisflood"] and _run(out, _Fine(), **k).folders == []
    new = _run(out, _Fine(), **k)
    assert new.folders == ["lisflood"] and any("left the bridges" in m for m in new.logs)
    assert _raised(new.passes[-1].ground).sum() < _raised(old.passes[-1].ground).sum()
    assert _run(out, _Fine(), **k).folders == []                # and that one is resumed


@test
@_folder
def a_run_leaves_the_users_culvert_where_the_user_gave_it(out):
    """Placing moves it onto the road. The bridge test of the next run with these settings (a
    sensitivity case, a Monte Carlo sample) measures from the given point, as this run's did."""
    given = (525.0, 347.0)                                   # 53 m from the bridge; 47 m once placed
    rec, err = cg.user_record({"span_ft": 6, "rise_ft": 4, "name": "new box"}, given)
    assert not err, err
    r = _run(out, _Fine(), culvert_inventory=[_nbi(*AT)], user_culverts=[rec])
    assert r.rep["user_culverts"]["placed"] == 1, r.rep["user_culverts"]
    assert (rec["x"], rec["y"]) == given, rec


@test
def only_a_run_that_uses_the_inventory_bridges_has_them_in_its_key():
    def key(inventory, **k):
        st = wf.RunSettings(**k)
        st.culvert_inventory = inventory
        return wf.key_settings(st).get("inventory_bridges")
    at, line = [_nbi(1, 2)], [("road", [(0.0, 0.0), (9.0, 0.0)])]
    assert key(at, road_lines=ROAD) == [[1.0, 2.0, 20.0]]
    assert key(at, crest_burn=False, boann_breaklines=line) == [[1.0, 2.0, 20.0]]
    assert key(at) is None and key(at, road_lines=ROAD, crest_burn=False) is None
    assert key([_nbi(1, 2, design="19")], road_lines=ROAD) is None
